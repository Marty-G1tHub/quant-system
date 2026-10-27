from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from quant_system.backtest.fill_model import (
    VALID_RESULT,
    ConservativeFillModel,
    FillStatus,
    ReplayOrder,
)
from quant_system.constants import Side
from quant_system.data.market_point import MarketDataPoint, SessionPhase

TZ = ZoneInfo("Asia/Shanghai")


def bar() -> MarketDataPoint:
    event = datetime(2026, 8, 3, 14, 31, tzinfo=TZ)
    return MarketDataPoint(
        "600000",
        "SH",
        "MAIN",
        date(2026, 8, 3),
        event,
        event + timedelta(seconds=1),
        "fixture",
        10.0,
        10.80,
        10.90,
        10.70,
        10.85,
        10_000,
        108_500,
        True,
        None,
        11.0,
        9.0,
        0.01,
        "TRADING",
        500,
        1,
        SessionPhase.AFTERNOON,
    )


def order(side: Side = Side.BUY, quantity: int = 1000) -> ReplayOrder:
    return ReplayOrder(
        "client-1",
        "600000",
        side,
        quantity,
        10.90 if side == Side.BUY else 10.70,
        bar().event_time - timedelta(minutes=1),
    )


def test_volume_participation_causes_partial_fill() -> None:
    result = ConservativeFillModel(participation_rate=0.05).evaluate(
        order(quantity=1000), bar(), VALID_RESULT
    )
    assert result.status == FillStatus.PARTIALLY_FILLED
    assert result.filled_quantity == 500
    assert result.fill_price is not None and result.fill_price <= 10.90


def test_fill_price_rounds_against_trader_to_valid_tick() -> None:
    value = replace(bar(), open=10.0, high=10.1, low=9.9, close=10.0)
    buy_result = ConservativeFillModel(slippage_rate=0.0005).evaluate(
        replace(order(), limit_price=10.20), value, VALID_RESULT
    )
    sell_result = ConservativeFillModel(slippage_rate=0.0005).evaluate(
        replace(order(Side.SELL), limit_price=9.80), value, VALID_RESULT
    )
    assert buy_result.fill_price == 10.01
    assert sell_result.fill_price == 9.99


def test_locked_limit_up_buy_and_limit_down_sell_are_not_filled() -> None:
    locked_up = replace(bar(), open=11.0, high=11.0, low=11.0, close=11.0)
    buy = replace(order(), limit_price=11.0)
    buy_result = ConservativeFillModel().evaluate(buy, locked_up, VALID_RESULT)
    assert buy_result.status == FillStatus.UNFILLED
    assert buy_result.reason_code == "LIMIT_UP_QUEUE_BLOCKED"

    locked_down = replace(bar(), open=9.0, high=9.0, low=9.0, close=9.0)
    sell = replace(order(Side.SELL), limit_price=9.0)
    sell_result = ConservativeFillModel().evaluate(sell, locked_down, VALID_RESULT)
    assert sell_result.status == FillStatus.UNFILLED
    assert sell_result.reason_code == "LIMIT_DOWN_BLOCKED"


def test_unobservable_and_invalid_data_never_fill() -> None:
    future_order = replace(order(), submitted_at=bar().event_time + timedelta(seconds=1))
    result = ConservativeFillModel().evaluate(future_order, bar(), VALID_RESULT)
    assert result.reason_code == "BAR_NOT_AVAILABLE_AT_SUBMIT"
    assert result.filled_quantity == 0


def test_order_at_bar_end_cannot_use_that_bar() -> None:
    same_end = replace(order(), submitted_at=bar().event_time)
    result = ConservativeFillModel().evaluate(same_end, bar(), VALID_RESULT)
    assert result.reason_code == "BAR_NOT_AVAILABLE_AT_SUBMIT"
    assert result.filled_quantity == 0
