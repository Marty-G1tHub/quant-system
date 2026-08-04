from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from quant_system.backtest.intraday_coverage import (
    assess_intraday_coverage,
    require_intraday_coverage,
)
from quant_system.exceptions import BacktestCapabilityError


def rows() -> pd.DataFrame:
    values = []
    for day in (3, 4):
        for clock, phase in (
            ("09:25:00", "OPEN_AUCTION"),
            ("14:25:00", "AFTERNOON"),
            ("14:30:00", "AFTERNOON"),
            ("14:35:00", "AFTERNOON"),
        ):
            event = f"2026-08-{day:02d}T{clock}+08:00"
            values.append(
                {
                    "symbol": "600000",
                    "trade_date": f"2026-08-{day:02d}",
                    "event_time": event,
                    "receive_time": event,
                    "session_phase": phase,
                    "validation_status": "VALID",
                    "raw_price": 1,
                    "source": "fixture",
                    "open": 10,
                    "high": 10,
                    "low": 10,
                    "close": 10,
                    "volume": 10000,
                    "previous_close": 9.9,
                }
            )
    return pd.DataFrame(values)


def test_coverage_requires_signal_entry_and_following_exit() -> None:
    expected = pd.DataFrame({"symbol": ["600000"], "trade_date": [date(2026, 8, 3)]})
    report = require_intraday_coverage(rows(), expected, minimum_ratio=0.99)
    assert report.coverage_ratio == 1.0


def test_missing_next_day_exit_fails_closed() -> None:
    expected = pd.DataFrame({"symbol": ["600000"], "trade_date": [date(2026, 8, 3)]})
    frame = rows()
    frame = frame[~frame["event_time"].str.contains("2026-08-04T09:25")]
    report = assess_intraday_coverage(frame, expected, minimum_ratio=0.99)
    assert "MISSING_NEXT_DAY_EXIT_DATA" in report.reason_codes
    with pytest.raises(BacktestCapabilityError, match="coverage=0.0000"):
        require_intraday_coverage(frame, expected, minimum_ratio=0.99)


def test_receive_after_signal_cutoff_does_not_count() -> None:
    expected = pd.DataFrame({"symbol": ["600000"], "trade_date": [date(2026, 8, 3)]})
    frame = rows()
    mask = frame["event_time"].str.contains("2026-08-03T14:25")
    frame.loc[mask, "receive_time"] = "2026-08-03T14:25:01+08:00"
    with pytest.raises(BacktestCapabilityError, match="MISSING_1425_POINT_IN_TIME_DATA"):
        require_intraday_coverage(frame, expected, minimum_ratio=0.99)


def test_missing_required_columns_are_explicit() -> None:
    with pytest.raises(BacktestCapabilityError, match="INTRADAY_MISSING_COLUMNS"):
        assess_intraday_coverage(
            pd.DataFrame(),
            pd.DataFrame({"symbol": ["600000"], "trade_date": [date(2026, 8, 3)]}),
            minimum_ratio=0.99,
        )
