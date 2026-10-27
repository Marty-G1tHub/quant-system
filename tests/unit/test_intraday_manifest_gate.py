from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from quant_system.backtest.modes import BacktestMode, prepare_intraday_replay, run_backtest_mode
from quant_system.exceptions import BacktestCapabilityError


def test_prepare_intraday_requires_validated_minutes() -> None:
    with pytest.raises(BacktestCapabilityError, match="INTRADAY_CANONICAL_DATA_UNAVAILABLE"):
        prepare_intraday_replay(
            start=date(2026, 6, 1),
            end=date(2026, 8, 1),
            config_hash="cfg",
            schema_version=11,
            validated_minute_rows=0,
        )


def test_run_backtest_mode_intraday_never_falls_back_to_daily(tmp_path) -> None:
    with pytest.raises(BacktestCapabilityError) as exc:
        run_backtest_mode(
            BacktestMode.INTRADAY_REALISTIC,
            pd.DataFrame(),
            tmp_path,
            1_000_000.0,
            start=date(2026, 6, 1),
            end=date(2026, 8, 1),
            config_hash="cfg",
            schema_version=11,
            validated_minute_rows=0,
        )
    message = str(exc.value)
    assert "DAILY_PROXY" in message
    assert "replay_manifest_hash=" in message
