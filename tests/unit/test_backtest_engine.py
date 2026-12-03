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
        "name": "tail_limit_relay_v1",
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


def _run(frame: pd.DataFrame, folder: Path, **broker: object) -> dict[str, object]:
    return run_daily_proxy_backtest(
        frame,
        folder,
        100_000.0,
        strategy_config=_strategy(),
        risk_config={"minimum_available_cash": 0.0, "minimum_order_value": 100.0},
        broker_config=dict(broker),
    )


def test_suspended_entry_day_is_unfilled(tmp_path: Path) -> None:
    frame = _bars()
    entry_index = frame.index[26]
    frame.loc[entry_index, "volume"] = 0
    metrics = _run(frame, tmp_path)

    unfilled = pd.read_csv(tmp_path / "unfilled.csv")
    assert "SUSPENDED" in set(unfilled["reason"])
    assert metrics["trade_count"] == 0


def test_participation_cap_limits_entry_quantity(tmp_path: Path) -> None:
    baseline_dir = tmp_path / "base"
    capped_dir = tmp_path / "capped"
    _run(_bars(), baseline_dir)
    frame = _bars()
    # 信号日(索引25)的成交量决定 D+1 可成交的容量：压到 20000 股、参与率 5% => 最多 1000 股
    frame.loc[frame.index[25], "volume"] = 20_000
    metrics = _run(frame, capped_dir)

    base_qty = int(pd.read_csv(baseline_dir / "trades.csv").loc[0, "quantity"])
    capped = pd.read_csv(capped_dir / "trades.csv")
    assert base_qty > 1_000
    assert int(capped.loc[0, "quantity"]) == 1_000
    assert metrics["capacity_limited_count"] >= 1
    assert (capped_dir / "capacity_limited.csv").exists()


def test_participation_cap_can_be_disabled(tmp_path: Path) -> None:
    frame = _bars()
    frame.loc[frame.index[25], "volume"] = 20_000
    _run(_bars(), tmp_path / "a")
    base = pd.read_csv(tmp_path / "a" / "trades.csv")
    _run(frame, tmp_path / "b", participation_rate=0)
    off = pd.read_csv(tmp_path / "b" / "trades.csv")
    assert int(off.loc[0, "quantity"]) == int(base.loc[0, "quantity"])


def test_partial_sell_keeps_remainder_and_prorates_fees(tmp_path: Path) -> None:
    frame = _bars()
    # 买入日(索引26)成交量很小 => 次日(27)卖出容量受限，只能分批卖出
    frame.loc[frame.index[26], "volume"] = 30_000
    _run(frame, tmp_path)
    trades = pd.read_csv(tmp_path / "trades.csv")
    first = trades.iloc[0]
    assert len(trades) >= 2
    assert int(first["quantity"]) == 1_500
    total_entry_fees = trades["entry_fees"].sum()
    assert total_entry_fees > 0
    assert trades["quantity"].sum() > int(first["quantity"])


def test_annualization_uses_number_of_return_periods(tmp_path: Path) -> None:
    metrics = _run(_bars(), tmp_path)
    expected = (1 + float(metrics["total_return"])) ** (252 / int(metrics["trading_days"])) - 1
    assert float(metrics["annualized_return"]) == pytest.approx(expected)


def test_metrics_include_statistical_credibility_fields(tmp_path: Path) -> None:
    metrics = _run(_bars(), tmp_path)
    low, high = metrics["win_rate_ci95"]
    assert 0.0 <= low <= high <= 1.0
    assert "probabilistic_sharpe_ratio" in metrics
    assert any("笔交易" in text for text in metrics["sample_warnings"])
