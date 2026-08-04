from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Any

import pandas as pd

from quant_system.exceptions import BacktestCapabilityError


class BacktestMode(StrEnum):
    INTRADAY_REALISTIC = "INTRADAY_REALISTIC"
    DAILY_PROXY = "DAILY_PROXY"


def run_backtest_mode(
    mode: BacktestMode,
    bars: pd.DataFrame,
    output_dir: Path,
    initial_cash: float,
    **kwargs: Any,
) -> dict[str, Any]:
    """Dispatch without ever degrading an intraday request to the daily proxy."""

    if mode == BacktestMode.DAILY_PROXY:
        from quant_system.backtest.engine import run_daily_proxy_backtest

        return run_daily_proxy_backtest(bars, output_dir, initial_cash, **kwargs)
    raise BacktestCapabilityError(
        "INTRADAY_REALISTIC 尚未启用：当前数据库没有经过 event_time/receive_time "
        "完整性校验的分钟行情。系统拒绝自动降级为 DAILY_PROXY。"
    )
