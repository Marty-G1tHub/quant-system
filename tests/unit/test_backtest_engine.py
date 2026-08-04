from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from quant_system.backtest import run_daily_proxy_backtest
from quant_system.backtest.engine import _consecutive_loss_days
from quant_system.strategy.trading_rules import limit_prices, price_limit_rule


def _bars(*, next_open_at_limit: bool = False) -> pd.DataFrame:
    dates = pd.bdate_range("2026-01-05", periods=30)
    closes = [10.0 + index * 0.04 for index in range(30)]
    signal_index = 25
    previous = closes[signal_index - 1]
    limit_up, _ = limit_prices(
        previous, price_limit_rule("600001", "测试股份", dates[signal_index].date())
    )
    closes[signal_index] = round(limit_up * 0.995, 2)
    closes[signal_index + 1] = round(closes[signal_index] * 1.02, 2)
    rows: list[dict[str, object]] = []
    for index, trade_date in enumerate(dates):
        prior = closes[index - 1] if index else closes[index]
        close = closes[index]
        pct_change = (close / prior - 1) * 100 if index else 0.0
        high = max(close, prior * 1.02)
        low = min(close, prior * 0.99)
        if index == signal_index:
            high = limit_up
        open_price = prior * 1.002
        if next_open_at_limit and index == signal_index + 1:
            open_price, _ = limit_prices(
                prior,
                price_limit_rule("600001", "测试股份", trade_date.date()),
            )
        rows.append(
            {
                "symbol": "600001",
                "name": "测试股份",
                "trade_date": trade_date.date(),
                "open": open_price,
                "high": high,
                "low": low,
                "close": close,
                "volume": 20_000_000,
                "amount": 250_000_000,
                "turnover": 3.0,
                "pct_change": pct_change,
                "data_source": "fixture",
            }
        )
    return pd.DataFrame(rows)


def _strategy() -> dict[str, object]:
    return {
        "minimum_score": 0.0,
        "minimum_listing_days": 20,
        "minimum_amount": 1.0,
        "near_limit_ratio": 0.985,
        "position": {
            "max_holdings": 3,
            "per_symbol_target": 0.30,
            "per_symbol_absolute_max": 0.35,
            "max_total_exposure": 0.90,
            "min_cash_ratio": 0.10,
            "neutral_multiplier": 0.50,
            "risk_off_multiplier": 0.0,
        },
    }


def test_backtest_signals_after_close_buys_next_open_and_sells_one_day_later(
    tmp_path: Path,
) -> None:
    metrics = run_daily_proxy_backtest(
        _bars(),
        tmp_path,
        100_000.0,
        strategy_config=_strategy(),
        risk_config={"minimum_available_cash": 0.0, "minimum_order_value": 100.0},
    )

    trades = pd.read_csv(tmp_path / "trades.csv")
    equity = pd.read_csv(tmp_path / "equity.csv")
    assert metrics["trade_count"] == 1
    assert pd.Timestamp(trades.loc[0, "entry_date"]) > pd.Timestamp(trades.loc[0, "signal_date"])
    assert pd.Timestamp(trades.loc[0, "exit_date"]) > pd.Timestamp(trades.loc[0, "entry_date"])
    assert trades.loc[0, "holding_days"] == 1
    assert len(equity) == 30
    assert equity.loc[0, "equity"] == pytest.approx(100_000.0)
    assert abs(float(metrics["annualized_return"])) < 10.0
    assert (tmp_path / "monthly_returns.csv").exists()
    assert (tmp_path / "risk_rejections.csv").exists()
    assert metrics["lookahead_free"] is True
    assert metrics["entry_timing"] == "D+1交易日开盘"


def test_limit_up_buy_is_recorded_as_unfilled(tmp_path: Path) -> None:
    metrics = run_daily_proxy_backtest(
        _bars(next_open_at_limit=True),
        tmp_path,
        100_000.0,
        strategy_config=_strategy(),
        risk_config={"minimum_available_cash": 0.0, "minimum_order_value": 100.0},
    )

    unfilled = pd.read_csv(tmp_path / "unfilled.csv")
    assert metrics["trade_count"] == 0
    assert "AT_LIMIT_UP" in set(unfilled["reason"])
    payload = json.loads((tmp_path / "metrics.json").read_text(encoding="utf-8"))
    assert payload["daily_proxy"] is True
    assert payload["trading_days"] == 30


def test_consecutive_loss_days_uses_latest_equity_path() -> None:
    records = [{"equity": 101_000.0}, {"equity": 100_000.0}]
    assert _consecutive_loss_days(records, 100_000.0, 99_000.0) == 2
    assert _consecutive_loss_days(records, 100_000.0, 100_500.0) == 0


def test_next_day_post_open_fields_cannot_change_pending_order_fill(tmp_path: Path) -> None:
    baseline = _bars()
    altered = baseline.copy()
    signal_index = 25
    next_day = altered.index[signal_index + 1]
    altered.loc[next_day, ["high", "low", "close", "volume", "amount", "turnover"]] = [
        500.0,
        0.01,
        400.0,
        999_999_999,
        999_999_999_999.0,
        99.0,
    ]
    first_dir = tmp_path / "baseline"
    second_dir = tmp_path / "altered"

    for frame, folder in ((baseline, first_dir), (altered, second_dir)):
        run_daily_proxy_backtest(
            frame,
            folder,
            100_000.0,
            strategy_config=_strategy(),
            risk_config={"minimum_available_cash": 0.0, "minimum_order_value": 100.0},
        )

    first = pd.read_csv(first_dir / "trades.csv").iloc[0]
    second = pd.read_csv(second_dir / "trades.csv").iloc[0]
    assert first["signal_date"] == second["signal_date"]
    assert first["entry_date"] == second["entry_date"]
    assert first["entry"] == pytest.approx(second["entry"])
    assert first["quantity"] == second["quantity"]
