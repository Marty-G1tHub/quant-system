from __future__ import annotations

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from quant_system.constants import OrderStatus
from quant_system.database import Database
from quant_system.exceptions import OrderStateError
from quant_system.execution import OrderStateMachine


def _database(tmp_path: Path) -> Database:
    database = Database(tmp_path / "orders.db")
    database.initialize(Path(__file__).parents[2] / "migrations")
    database.execute(
        "INSERT INTO orders(order_id,client_order_id,trade_date,symbol,side,order_type,"
        "quantity,limit_price,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (
            "order-1",
            "client-1",
            "2026-08-03",
            "600001",
            "BUY",
            "LIMIT",
            1_000,
            10.0,
            "CREATED",
            "2026-08-03T14:30:00+08:00",
            "2026-08-03T14:30:00+08:00",
        ),
    )
    return database


def _time(minute: int) -> datetime:
    return datetime(2026, 8, 3, 14, minute, tzinfo=ZoneInfo("Asia/Shanghai"))


def test_order_lifecycle_records_append_only_events(tmp_path: Path) -> None:
    database = _database(tmp_path)
    machine = OrderStateMachine(database)
    machine.bootstrap("client-1", _time(30))
    machine.transition("client-1", OrderStatus.RISK_CHECKED, _time(30))
    machine.transition("client-1", OrderStatus.SUBMITTED, _time(31))
    machine.transition("client-1", OrderStatus.ACKNOWLEDGED, _time(31))
    partial = machine.transition(
        "client-1",
        OrderStatus.PARTIALLY_FILLED,
        _time(32),
        filled_quantity=400,
        average_price=9.99,
    )
    filled = machine.transition(
        "client-1",
        OrderStatus.FILLED,
        _time(33),
        filled_quantity=1_000,
        average_price=9.98,
    )

    assert partial["remaining_quantity"] == 600
    assert filled["remaining_quantity"] == 0
    events = database.fetch_all(
        "SELECT sequence_no,to_state,filled_quantity FROM order_events ORDER BY sequence_no"
    )
    assert [row["to_state"] for row in events] == [
        "CREATED",
        "RISK_CHECKED",
        "SUBMITTED",
        "ACKNOWLEDGED",
        "PARTIALLY_FILLED",
        "FILLED",
    ]


def test_retrying_same_state_is_idempotent(tmp_path: Path) -> None:
    database = _database(tmp_path)
    machine = OrderStateMachine(database)
    machine.bootstrap("client-1", _time(30))
    machine.transition("client-1", OrderStatus.RISK_CHECKED, _time(30))
    machine.transition("client-1", OrderStatus.RISK_CHECKED, _time(31))

    assert database.fetch_one("SELECT COUNT(*) AS n FROM order_events") == {"n": 2}


def test_illegal_transition_and_overfill_are_rejected(tmp_path: Path) -> None:
    database = _database(tmp_path)
    machine = OrderStateMachine(database)
    machine.bootstrap("client-1", _time(30))

    with pytest.raises(OrderStateError, match="非法订单状态转换"):
        machine.transition("client-1", OrderStatus.FILLED, _time(31), filled_quantity=1_000)

    machine.transition("client-1", OrderStatus.RISK_CHECKED, _time(31))
    machine.transition("client-1", OrderStatus.SUBMITTED, _time(32))
    with pytest.raises(OrderStateError, match="超过委托数量"):
        machine.transition("client-1", OrderStatus.FILLED, _time(33), filled_quantity=1_100)


def test_terminal_order_cannot_be_reopened(tmp_path: Path) -> None:
    database = _database(tmp_path)
    machine = OrderStateMachine(database)
    machine.bootstrap("client-1", _time(30))
    machine.transition("client-1", OrderStatus.RISK_CHECKED, _time(30))
    machine.transition("client-1", OrderStatus.REJECTED, _time(31))

    with pytest.raises(OrderStateError, match="终态订单不可转换"):
        machine.transition("client-1", OrderStatus.SUBMITTED, _time(32))
