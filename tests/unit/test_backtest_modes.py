from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from quant_system.backtest import BacktestMode, run_backtest_mode
from quant_system.exceptions import BacktestCapabilityError


def test_intraday_mode_never_silently_degrades_to_daily_proxy(tmp_path: Path) -> None:
    with pytest.raises(BacktestCapabilityError, match="未执行 DAILY_PROXY 降级"):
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


def test_backtest_mode_values_are_unambiguous() -> None:
    assert BacktestMode.DAILY_PROXY.value == "DAILY_PROXY"
    assert BacktestMode.INTRADAY_REALISTIC.value == "INTRADAY_REALISTIC"
