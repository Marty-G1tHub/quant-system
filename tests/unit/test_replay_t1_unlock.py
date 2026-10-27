"""ReplayBroker T+1 unlock applies to all holdings on any later-day bar."""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

from quant_system.backtest.fill_model import ConservativeFillModel
from quant_system.broker.base import OrderRequest
from quant_system.broker.replay import ReplayBroker
from quant_system.constants import Side
from quant_system.data.market_point import MarketDataPoint, SessionPhase

TZ = ZoneInfo("Asia/Shanghai")
PAPER = {
    "commission_rate": 0.0003,
    "minimum_commission": 5.0,
    "stamp_tax_rate_sell": 0.0005,
    "transfer_fee_rate": 0.00001,
    "slippage_rate": 0.0005,
}


def _bar(symbol: str, day: date, hour: int, minute: int, price: float = 10.0) -> MarketDataPoint:
    event = datetime(day.year, day.month, day.day, hour, minute, tzinfo=TZ)
    return MarketDataPoint(
        symbol,
        "SH" if symbol.startswith("6") else "SZ",
        "MAIN",
        day,
        event,
        event,
        "fixture",
        price,
        price,
        price + 0.1,
        price - 0.1,
        price,
        100_000,
        price * 100_000,
        True,
        None,
        price * 1.1,
        price * 0.9,
        0.01,
        "TRADING",
        500,
        0,
        SessionPhase.AFTERNOON if hour >= 13 else SessionPhase.MORNING,
        300,
        None,
    )


def test_t1_unlock_all_holdings_on_any_symbol_bar() -> None:
    broker = ReplayBroker(1_000_000.0, PAPER, ConservativeFillModel())
    broker.connect()
    d0 = date(2026, 8, 3)
    d1 = date(2026, 8, 4)
    # Buy 600000 on d0
    bar0 = _bar("600000", d0, 14, 35)
    broker.advance(bar0)
    broker.place_order(
        OrderRequest("buy-1", None, "600000", Side.BUY, 100, 10.2, market_price=10.0)
    )
    broker.advance(_bar("600000", d0, 14, 40, 10.1))
    assert broker.get_positions()
    assert int(broker.get_positions()[0]["sellable_quantity"]) == 0
    # Next day first bar is a *different* symbol — should still unlock 600000
    broker.advance(_bar("000001", d1, 9, 35, 11.0))
    pos = next(p for p in broker.get_positions() if p["symbol"] == "600000")
    assert int(pos["sellable_quantity"]) == 100
