"""DAILY_PROXY 回测接入时点股票池 + ST 硬规则。"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

from quant_system.backtest import run_daily_proxy_backtest
from quant_system.backtest.pit_universe import (
    REASON_HALT_UNKNOWN,
    REASON_NOT_LISTED,
    REASON_ROW_MISSING,
    REASON_ST,
    REASON_ST_UNKNOWN,
    REASON_SUSPENDED,
    PitUniverse,
)

sys.path.insert(0, str(Path(__file__).parent))
from test_backtest_engine import _bars, _strategy  # noqa: E402

RISK = {"minimum_available_cash": 0.0, "minimum_order_value": 100.0}


def _universe(bars: pd.DataFrame, **overrides_by_index: dict[str, object]) -> pd.DataFrame:
    rows = []
    for index, trade_date in enumerate(sorted(bars["trade_date"].unique())):
        row = {
            "trade_date": trade_date,
            "symbol": "600001",
            "is_listed": 1,
            "is_st": 0,
            "is_suspended": 0,
            "st_known": 1,
            "halt_known": 1,
            "delist_date": None,
            "fetched_at": f"{trade_date}T14:20:00+08:00",
        }
        row.update(overrides_by_index.get(f"d{index}", {}))
        rows.append(row)
    return pd.DataFrame(rows)


def test_reason_codes() -> None:
    frame = pd.DataFrame(
        [
            {
                "trade_date": "2026-01-05",
                "symbol": "000001",
                "is_listed": 1,
                "is_st": 0,
                "is_suspended": 0,
                "st_known": 1,
                "halt_known": 1,
                "delist_date": None,
            },
            {
                "trade_date": "2026-01-05",
                "symbol": "000002",
                "is_listed": 0,
                "is_st": 0,
                "is_suspended": 0,
                "st_known": 1,
                "halt_known": 1,
                "delist_date": "2026-01-01",
            },
            {
                "trade_date": "2026-01-05",
                "symbol": "000003",
                "is_listed": 1,
                "is_st": 0,
                "is_suspended": 0,
                "st_known": 0,
                "halt_known": 1,
                "delist_date": None,
            },
            {
                "trade_date": "2026-01-05",
                "symbol": "000004",
                "is_listed": 1,
                "is_st": 0,
                "is_suspended": 0,
                "st_known": 1,
                "halt_known": 0,
                "delist_date": None,
            },
            {
                "trade_date": "2026-01-05",
                "symbol": "000005",
                "is_listed": 1,
                "is_st": 0,
                "is_suspended": 1,
                "st_known": 1,
                "halt_known": 1,
                "delist_date": None,
            },
            {
                "trade_date": "2026-01-05",
                "symbol": "000006",
                "is_listed": 1,
                "is_st": 1,
                "is_suspended": 0,
                "st_known": 1,
                "halt_known": 1,
                "delist_date": None,
            },
        ]
    )
    pit = PitUniverse.from_frame(frame)
    day = pd.Timestamp("2026-01-05").date()
    assert pit.reason(day, "000001", "平安银行") is None
    assert pit.reason(day, "000001", "*ST平安") == REASON_ST
    assert pit.reason(day, "000002") == REASON_NOT_LISTED
    assert pit.reason(day, "000003") == REASON_ST_UNKNOWN
    assert pit.reason(day, "000003", exclude_st=False) is None
    assert pit.reason(day, "000004") == REASON_HALT_UNKNOWN
    assert pit.reason(day, "000005") == REASON_SUSPENDED
    assert pit.reason(day, "000006") == REASON_ST
    assert pit.reason(day, "000009") == REASON_ROW_MISSING
    assert pit.delisted_symbols == frozenset({"000002"})


def test_backtest_with_full_pit_universe_reports_pit_and_trades(tmp_path: Path) -> None:
    bars = _bars()
    metrics = run_daily_proxy_backtest(
        bars,
        tmp_path,
        100_000.0,
        strategy_config=_strategy(),
        risk_config=RISK,
        universe=_universe(bars),
    )
    assert metrics["trade_count"] == 1
    assert metrics["point_in_time_universe"] is True
    assert metrics["survivorship_bias"] is False
    assert metrics["pit_unknown_status_excluded"] == 0
    assert metrics["exclude_st"] is True


def test_backtest_without_universe_keeps_honest_flags(tmp_path: Path) -> None:
    metrics = run_daily_proxy_backtest(
        _bars(), tmp_path, 100_000.0, strategy_config=_strategy(), risk_config=RISK
    )
    assert metrics["point_in_time_universe"] is False
    assert metrics["survivorship_bias"] is True


def test_signal_day_st_in_pit_blocks_entry(tmp_path: Path) -> None:
    bars = _bars()
    metrics = run_daily_proxy_backtest(
        bars,
        tmp_path,
        100_000.0,
        strategy_config=_strategy(),
        risk_config=RISK,
        universe=_universe(bars, d25={"is_st": 1}),
    )
    assert metrics["trade_count"] == 0
    assert metrics["pit_excluded_counts"][REASON_ST] == 1


def test_signal_day_unknown_status_is_excluded_and_counted(tmp_path: Path) -> None:
    bars = _bars()
    metrics = run_daily_proxy_backtest(
        bars,
        tmp_path,
        100_000.0,
        strategy_config=_strategy(),
        risk_config=RISK,
        universe=_universe(bars, d25={"st_known": 0}),
    )
    assert metrics["trade_count"] == 0
    assert metrics["pit_unknown_status_excluded"] == 1


def test_turns_st_before_entry_blocks_buy(tmp_path: Path) -> None:
    bars = _bars()
    metrics = run_daily_proxy_backtest(
        bars,
        tmp_path,
        100_000.0,
        strategy_config=_strategy(),
        risk_config=RISK,
        universe=_universe(bars, d26={"is_st": 1}),
    )
    rejections = pd.read_csv(tmp_path / "risk_rejections.csv")
    assert metrics["trade_count"] == 0
    assert rejections["reasons"].str.contains("ST_BLOCKED").any()


def test_holding_that_turns_st_can_still_be_sold(tmp_path: Path) -> None:
    bars = _bars()
    metrics = run_daily_proxy_backtest(
        bars,
        tmp_path,
        100_000.0,
        strategy_config=_strategy(),
        risk_config=RISK,
        universe=_universe(bars, d27={"is_st": 1}),
    )
    assert metrics["trade_count"] == 1


def test_missing_universe_day_is_fail_closed(tmp_path: Path) -> None:
    bars = _bars()
    universe = _universe(bars)
    universe = universe[universe["trade_date"] != sorted(bars["trade_date"].unique())[25]]
    metrics = run_daily_proxy_backtest(
        bars,
        tmp_path,
        100_000.0,
        strategy_config=_strategy(),
        risk_config=RISK,
        universe=universe,
    )
    assert metrics["trade_count"] == 0
    assert metrics["point_in_time_universe"] is False
    assert metrics["pit_signal_days_missing_universe"] == 1
