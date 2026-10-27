from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from quant_system.constants import MarketRegime, Side
from quant_system.database import Database
from quant_system.risk import RiskEngine
from quant_system.settings import load_settings

CONFIG = {
    "minimum_order_value": 2_000.0,
    "minimum_available_cash": 10_000.0,
    "data_max_age_seconds": 180,
    "max_daily_orders": 10,
    "max_new_exposure_ratio": 0.60,
    "max_daily_turnover_ratio": 1.0,
    "max_daily_loss_ratio": 0.03,
    "max_drawdown_halt": 0.12,
    "max_chase_ratio": 0.005,
    "max_slippage_ratio": 0.01,
    "position": {
        "max_holdings": 3,
        "per_symbol_absolute_max": 0.35,
        "max_total_exposure": 0.90,
    },
}
NOW = datetime(2026, 7, 27, 14, 30, tzinfo=ZoneInfo("Asia/Shanghai"))


def _decision(**state: object):
    return RiskEngine.evaluate_constraints(
        CONFIG,
        Side.BUY,
        1_000,
        20.0,
        {"cash": 500_000.0, "market_value": 200_000.0, "equity": 1_000_000.0},
        MarketRegime.NEUTRAL,
        NOW,
        NOW,
        **state,
    )


def test_position_and_account_limits_allow_safe_order() -> None:
    decision = _decision(
        current_symbol_value=100_000.0,
        position_count=2,
        daily_buy_value=100_000.0,
        daily_turnover_value=100_000.0,
        opening_equity=1_000_000.0,
        peak_equity=1_000_000.0,
        quote_price=20.0,
    )

    assert decision.allowed is True


def test_account_limits_reject_unsafe_order() -> None:
    decision = _decision(
        current_symbol_value=340_000.0,
        position_count=3,
        daily_buy_value=590_000.0,
        daily_turnover_value=990_000.0,
        opening_equity=1_040_000.0,
        peak_equity=1_200_000.0,
        quote_price=19.0,
    )

    assert decision.allowed is False
    assert "单只股票仓位超过绝对上限" in decision.reasons
    assert "超过单日最大新增仓位" in decision.reasons
    assert "超过单日最大成交金额" in decision.reasons
    assert "达到单日最大亏损" in decision.reasons
    assert "达到最大回撤熔断线" in decision.reasons
    assert "超过最大追价比例" in decision.reasons
    assert "超过最大允许滑点" in decision.reasons


def test_sell_quantity_must_not_exceed_sellable() -> None:
    decision = RiskEngine.evaluate_constraints(
        CONFIG,
        Side.SELL,
        1_000,
        20.0,
        {"cash": 50_000.0, "market_value": 20_000.0, "equity": 70_000.0},
        MarketRegime.NEUTRAL,
        NOW,
        NOW,
        available_quantity=900,
    )

    assert decision.allowed is False
    assert "委托数量超过 T+1 可卖数量" in decision.reasons


def test_evaluate_order_uses_trade_date_and_quote_price(tmp_path: Path) -> None:
    settings = load_settings()
    database = Database(tmp_path / "risk-order.db")
    database.initialize(settings.root / "migrations")
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    engine = RiskEngine(database, CONFIG, runtime)
    trade_day = date(2026, 5, 8)
    # Over-chase vs quote on historical day should fail (not skip chase when quote day ≠ today).
    decision = engine.evaluate_order(
        "600000",
        Side.BUY,
        1_000,
        20.5,
        {"cash": 500_000.0, "market_value": 0.0, "equity": 1_000_000.0},
        MarketRegime.NEUTRAL,
        NOW,
        "hist:600000:BUY:1",
        trade_date=trade_day,
        evaluation_time=NOW,
        quote_price=20.0,
    )
    assert decision.allowed is False
    assert any("追价" in reason for reason in decision.reasons)
    event = database.fetch_one(
        "SELECT trade_date FROM risk_events WHERE order_id=?",
        ("hist:600000:BUY:1",),
    )
    assert event is not None
    assert event["trade_date"] == trade_day.isoformat()


def _sell(quantity: int, available: int, **state: object):
    return RiskEngine.evaluate_constraints(
        CONFIG,
        Side.SELL,
        quantity,
        20.0,
        {"cash": 50_000.0, "market_value": 20_000.0, "equity": 70_000.0},
        MarketRegime.NEUTRAL,
        NOW,
        NOW,
        available_quantity=available,
        **state,
    )


def test_circuit_breakers_block_buy_but_never_block_sell() -> None:
    """单日亏损/回撤熔断只能停止开新仓，不能把止损卖出也拦下。"""

    breaker = {"opening_equity": 100_000.0, "peak_equity": 120_000.0}
    assert _sell(500, 500, **breaker).allowed is True


def test_sell_can_liquidate_odd_lot_and_small_position() -> None:
    # 清仓零股：一次性卖出全部 50 股，金额 1000 元也不被“最低金额”拦截
    assert _sell(50, 50).allowed is True
    # 250 股持仓一笔全卖
    assert _sell(250, 250).allowed is True


def test_sell_partial_odd_lot_is_rejected() -> None:
    decision = _sell(150, 250)
    assert decision.allowed is False
    assert any("100 股整数手" in reason for reason in decision.reasons)


def test_buy_still_requires_lot_and_minimum_value() -> None:
    small = RiskEngine.evaluate_constraints(
        CONFIG,
        Side.BUY,
        50,
        20.0,
        {"cash": 500_000.0, "market_value": 0.0, "equity": 500_000.0},
        MarketRegime.NEUTRAL,
        NOW,
        NOW,
    )
    assert small.allowed is False
    assert "委托金额低于最低有效金额" in small.reasons
