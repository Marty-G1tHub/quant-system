from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from quant_system.broker.base import OrderRequest
from quant_system.broker.paper import PaperBroker
from quant_system.clock import iso_now, today
from quant_system.constants import Side
from quant_system.database import Database

CONFIG = {
    "commission_rate": 0.0003,
    "minimum_commission": 5.0,
    "stamp_tax_rate_sell": 0.0005,
    "transfer_fee_rate": 0.00001,
    "slippage_rate": 0.0,
    "partial_fill_ratio": 1.0,
    "reject_buy_at_limit": True,
    "reject_sell_at_limit": True,
}


def broker(tmp_path: Path) -> PaperBroker:
    database = Database(tmp_path / "test.db")
    database.initialize(Path(__file__).parents[2] / "migrations")
    value = PaperBroker(database, CONFIG, 100_000)
    value.connect()
    return value


def test_idempotent_order_and_t_plus_one(tmp_path: Path) -> None:
    value = broker(tmp_path)
    request = OrderRequest("same", None, "600000", Side.BUY, 100, 10.0)
    first = value.place_order(request)
    second = value.place_order(request)
    assert first["order_id"] == second["order_id"]
    assert len(value.get_trades()) == 1
    sell = value.place_order(OrderRequest("sell", None, "600000", Side.SELL, 100, 10.2))
    assert sell["status"] == "REJECTED"


def test_reject_odd_lot(tmp_path: Path) -> None:
    value = broker(tmp_path)
    order = value.place_order(OrderRequest("odd", None, "600000", Side.BUY, 50, 10.0))
    assert order["status"] == "REJECTED"


def test_reject_price_not_aligned_to_tick(tmp_path: Path) -> None:
    value = broker(tmp_path)
    order = value.place_order(OrderRequest("bad-tick", None, "600000", Side.BUY, 100, 10.005))
    assert order["status"] == "REJECTED"


def test_fill_price_never_crosses_buy_protection_limit(tmp_path: Path) -> None:
    value = broker(tmp_path)
    value.config["slippage_rate"] = 0.01

    order = value.place_order(
        OrderRequest(
            "protected",
            None,
            "600000",
            Side.BUY,
            100,
            10.05,
            market_price=10.0,
        )
    )

    assert order["status"] == "FILLED"
    assert order["average_price"] == pytest.approx(10.05)


def test_slippage_price_is_rounded_to_adverse_tick(tmp_path: Path) -> None:
    value = broker(tmp_path)
    value.config["slippage_rate"] = 0.0005
    order = value.place_order(
        OrderRequest("tick", None, "600000", Side.BUY, 100, 10.20, market_price=10.0)
    )
    assert order["average_price"] == pytest.approx(10.01)


def test_concurrent_orders_cannot_overspend_paper_cash(tmp_path: Path) -> None:
    value = broker(tmp_path)
    requests = [
        OrderRequest("cash-a", None, "600000", Side.BUY, 6_000, 10.0),
        OrderRequest("cash-b", None, "000001", Side.BUY, 6_000, 10.0),
    ]

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(value.place_order, requests))

    assert sorted(result["status"] for result in results) == ["FILLED", "REJECTED"]
    assert len(value.get_trades()) == 1
    assert value.get_account()["cash"] >= 0


def test_sync_account_marks_positions_to_market_and_calculates_risk_metrics(
    tmp_path: Path,
) -> None:
    value = broker(tmp_path)
    database = value.database
    prior_day = today().isoformat()
    database.execute(
        "INSERT INTO account_snapshots(event_time,trade_date,cash,frozen_cash,market_value,"
        "equity,daily_pnl,drawdown,data_source,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (
            "2000-01-01T15:00:00+08:00",
            "2000-01-01",
            110_000.0,
            0.0,
            0.0,
            110_000.0,
            0.0,
            0.0,
            "fixture",
            iso_now(),
        ),
    )
    value.place_order(OrderRequest("mark", None, "600000", Side.BUY, 100, 10.0))
    database.execute(
        "INSERT INTO intraday_snapshots(symbol,event_time,trade_date,name,price,prev_close,"
        "open,high,low,volume,amount,turnover,pct_change,volume_ratio,limit_up,limit_down,"
        "is_suspended,data_source,fetched_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            "600000",
            iso_now(),
            prior_day,
            "浦发银行",
            12.0,
            10.0,
            10.0,
            12.0,
            10.0,
            1_000_000.0,
            12_000_000.0,
            1.0,
            20.0,
            1.0,
            12.0,
            8.0,
            0,
            "fixture",
            iso_now(),
        ),
    )

    account = value.sync_account()
    snapshot = database.fetch_one(
        "SELECT daily_pnl,drawdown,data_source FROM account_snapshots "
        "WHERE trade_date=? ORDER BY event_time DESC LIMIT 1",
        (prior_day,),
    )

    assert account["market_value"] == 1_200.0
    assert account["equity"] == pytest.approx(100_194.99)
    assert snapshot is not None
    assert snapshot["daily_pnl"] == pytest.approx(-9_805.01)
    assert snapshot["drawdown"] == pytest.approx((110_000.0 - 100_194.99) / 110_000.0)
    assert snapshot["data_source"] == "paper_mark_to_market"
