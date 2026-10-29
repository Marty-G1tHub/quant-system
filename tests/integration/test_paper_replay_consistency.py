from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from quant_system.backtest.fill_model import ConservativeFillModel
from quant_system.broker.base import OrderRequest
from quant_system.broker.paper import PaperBroker
from quant_system.broker.replay import ReplayBroker
from quant_system.constants import Side
from quant_system.data.market_point import MarketDataPoint, SessionPhase
from quant_system.database import Database

TZ = ZoneInfo("Asia/Shanghai")
CONFIG = {
    "commission_rate": 0.0003,
    "minimum_commission": 5.0,
    "stamp_tax_rate_sell": 0.0005,
    "transfer_fee_rate": 0.00001,
    "slippage_rate": 0.0005,
    "partial_fill_ratio": 1.0,
    "reject_buy_at_limit": True,
    "reject_sell_at_limit": True,
}


def point(day: int, hour: int, minute: int, price: float = 10.0) -> MarketDataPoint:
    event = datetime(2026, 8, day, hour, minute, tzinfo=TZ)
    return MarketDataPoint(
        "600000",
        "SH",
        "MAIN",
        event.date(),
        event,
        event,
        "fixture",
        10.0,
        price,
        price + 0.10,
        price - 0.10,
        price,
        1_000_000,
        price * 1_000_000,
        True,
        None,
        11.0,
        9.0,
        0.01,
        "TRADING",
        500,
        0,
        SessionPhase.AFTERNOON if hour >= 13 else SessionPhase.MORNING,
    )


def _seed_non_st_basic(database: Database, *symbols: str) -> None:
    """ST 硬规则下买入需要明确的非 ST 状态：给测试用股票写入 stock_basic（is_st=0）。"""

    for symbol in symbols:
        database.execute(
            "INSERT OR IGNORE INTO stock_basic(symbol,name,exchange,list_date,security_type,"
            "status,is_st,data_source,fetched_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (
                symbol,
                f"测试{symbol}",
                "SH" if symbol.startswith("6") else "SZ",
                "2010-01-01",
                "stock",
                "active",
                0,
                "test",
                "2026-01-01T00:00:00+08:00",
            ),
        )


def test_paper_and_replay_same_events_have_identical_cash_and_fills(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = Database(tmp_path / "paper.db")
    database.initialize(Path(__file__).parents[2] / "migrations")
    _seed_non_st_basic(database, "600000")
    paper = PaperBroker(database, CONFIG.copy(), 1_000_000)
    replay = ReplayBroker(
        1_000_000,
        CONFIG.copy(),
        ConservativeFillModel(participation_rate=1.0, slippage_rate=0.0005),
    )
    paper.connect()
    replay.connect()

    monkeypatch.setattr("quant_system.broker.paper.today", lambda: date(2026, 8, 3))
    replay.advance(point(3, 14, 30))
    buy = OrderRequest("same-buy", None, "600000", Side.BUY, 1000, 10.20, market_price=10.0)
    paper_buy = paper.place_order(buy)
    replay.place_order(buy)
    replay_buy = replay.advance(point(3, 14, 35))[0]

    assert paper_buy["average_price"] == replay_buy["average_price"] == 10.01
    assert paper.get_account()["cash"] == pytest.approx(replay.get_account()["cash"])
    assert paper.get_positions()[0]["average_cost"] == pytest.approx(
        replay.get_positions()[0]["average_cost"]
    )

    monkeypatch.setattr("quant_system.broker.paper.today", lambda: date(2026, 8, 4))
    database.execute("UPDATE positions SET sellable_quantity=quantity WHERE symbol=?", ("600000",))
    replay.advance(point(4, 9, 30))
    sell = OrderRequest("same-sell", None, "600000", Side.SELL, 1000, 9.80, market_price=10.0)
    paper_sell = paper.place_order(sell)
    replay.place_order(sell)
    replay_sell = replay.advance(point(4, 9, 35))[0]

    assert paper_sell["average_price"] == replay_sell["average_price"] == 9.99
    assert paper.get_positions() == replay.get_positions() == []
    assert paper.get_account()["cash"] == pytest.approx(replay.get_account()["cash"])
    paper_trades = paper.get_trades()
    replay_trades = replay.get_trades()
    assert len(paper_trades) == len(replay_trades) == 2
    assert sum(float(row["commission"]) for row in paper_trades) == pytest.approx(
        sum(float(row["commission"]) for row in replay_trades)
    )
