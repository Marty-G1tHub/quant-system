from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from quant_system.backtest.fill_model import ConservativeFillModel
from quant_system.broker.base import OrderRequest
from quant_system.broker.replay import ReplayBroker
from quant_system.constants import OrderStatus, Side
from quant_system.data.market_point import MarketDataPoint, SessionPhase

TZ = ZoneInfo("Asia/Shanghai")
FEES = {
    "commission_rate": 0.0003,
    "minimum_commission": 5.0,
    "stamp_tax_rate_sell": 0.0005,
    "transfer_fee_rate": 0.00001,
}


def point(day: int, hour: int, minute: int, *, price: float = 10.0) -> MarketDataPoint:
    event = datetime(2026, 8, day, hour, minute, tzinfo=TZ)
    return MarketDataPoint(
        "600000",
        "SH",
        "MAIN",
        date(2026, 8, day),
        event,
        event + timedelta(seconds=1),
        "fixture",
        10.0,
        price,
        price + 0.10,
        price - 0.10,
        price,
        100_000,
        price * 100_000,
        True,
        None,
        11.0,
        9.0,
        0.01,
        "TRADING",
        500,
        1,
        SessionPhase.AFTERNOON if hour >= 13 else SessionPhase.MORNING,
    )


def broker() -> ReplayBroker:
    value = ReplayBroker(1_000_000, FEES, ConservativeFillModel(participation_rate=1.0))
    value.connect()
    return value


def test_replay_broker_is_idempotent_and_enforces_t_plus_one() -> None:
    value = broker()
    value.advance(point(3, 14, 29))
    request = OrderRequest("buy-1", None, "600000", Side.BUY, 1000, 10.20)
    first = value.place_order(request)
    duplicate = value.place_order(request)
    assert first["order_id"] == duplicate["order_id"]
    value.advance(point(3, 14, 30))
    assert value.get_orders()[0]["status"] == OrderStatus.FILLED.value
    same_day_sell = value.place_order(
        OrderRequest("sell-same-day", None, "600000", Side.SELL, 1000, 9.80)
    )
    assert same_day_sell["status"] == OrderStatus.REJECTED.value
    assert same_day_sell["reason_code"] == "INSUFFICIENT_SELLABLE_QUANTITY"

    value.advance(point(4, 9, 25))
    next_day_sell = value.place_order(
        OrderRequest("sell-next-day", None, "600000", Side.SELL, 1000, 9.80)
    )
    assert next_day_sell["status"] == OrderStatus.SUBMITTED.value
    value.advance(replace(point(4, 9, 26), session_phase=SessionPhase.OPEN_AUCTION))
    assert value.get_positions() == []
    assert len(value.get_trades()) == 2


def test_replay_rejects_out_of_order_events() -> None:
    value = broker()
    value.advance(point(3, 14, 30))
    try:
        value.advance(point(3, 14, 29))
    except ValueError as exc:
        assert str(exc) == "REPLAY_EVENT_OUT_OF_ORDER"
    else:
        raise AssertionError("out-of-order event must fail")


def test_replay_reserves_cash_across_active_buy_orders() -> None:
    value = broker()
    value.advance(point(3, 14, 29))
    first = value.place_order(OrderRequest("buy-a", None, "600000", Side.BUY, 90_000, 10.0))
    second = value.place_order(OrderRequest("buy-b", None, "600000", Side.BUY, 20_000, 10.0))
    assert first["status"] == OrderStatus.SUBMITTED.value
    assert second["status"] == OrderStatus.REJECTED.value
    assert second["reason_code"] == "INSUFFICIENT_CASH"


def test_replay_reserves_sellable_quantity_across_active_orders() -> None:
    value = broker()
    value.advance(point(3, 14, 29))
    value.place_order(OrderRequest("buy", None, "600000", Side.BUY, 1000, 10.20))
    value.advance(point(3, 14, 30))
    value.advance(point(4, 9, 25))
    first = value.place_order(OrderRequest("sell-a", None, "600000", Side.SELL, 1000, 9.80))
    second = value.place_order(OrderRequest("sell-b", None, "600000", Side.SELL, 100, 9.80))
    assert first["status"] == OrderStatus.SUBMITTED.value
    assert second["status"] == OrderStatus.REJECTED.value
    assert second["reason_code"] == "INSUFFICIENT_SELLABLE_QUANTITY"
