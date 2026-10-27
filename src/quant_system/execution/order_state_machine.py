from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from quant_system.clock import iso_now
from quant_system.constants import OrderStatus
from quant_system.database import Database
from quant_system.exceptions import OrderStateError

TERMINAL_STATES = {
    OrderStatus.FILLED,
    OrderStatus.RISK_REJECTED,
    OrderStatus.CANCELED,
    OrderStatus.CANCELLED,
    OrderStatus.REJECTED,
    OrderStatus.EXPIRED,
    OrderStatus.SUSPENDED,
    OrderStatus.LIMIT_UP_BLOCKED,
    OrderStatus.LIMIT_DOWN_BLOCKED,
    OrderStatus.DATA_BLOCKED,
    OrderStatus.RECONCILIATION_ERROR,
}

ALLOWED_TRANSITIONS: dict[OrderStatus, set[OrderStatus]] = {
    OrderStatus.CREATED: {
        OrderStatus.RISK_CHECKED,
        OrderStatus.RISK_REJECTED,
        OrderStatus.REJECTED,
        OrderStatus.SUSPENDED,
        OrderStatus.LIMIT_UP_BLOCKED,
        OrderStatus.LIMIT_DOWN_BLOCKED,
        OrderStatus.DATA_BLOCKED,
    },
    OrderStatus.RISK_CHECKED: {
        OrderStatus.SUBMITTING,
        OrderStatus.SUBMITTED,
        OrderStatus.REJECTED,
        OrderStatus.DATA_BLOCKED,
    },
    OrderStatus.RISK_REJECTED: set(),
    OrderStatus.SUBMITTING: {
        OrderStatus.SUBMITTED,
        OrderStatus.ACKNOWLEDGED,
        OrderStatus.REJECTED,
        OrderStatus.UNKNOWN,
    },
    OrderStatus.SUBMITTED: {
        OrderStatus.ACKNOWLEDGED,
        OrderStatus.PARTIALLY_FILLED,
        OrderStatus.FILLED,
        OrderStatus.CANCEL_PENDING,
        OrderStatus.CANCELED,
        OrderStatus.CANCELLED,
        OrderStatus.REJECTED,
        OrderStatus.EXPIRED,
        OrderStatus.UNKNOWN,
        OrderStatus.RECONCILIATION_ERROR,
    },
    OrderStatus.ACKNOWLEDGED: {
        OrderStatus.PARTIALLY_FILLED,
        OrderStatus.FILLED,
        OrderStatus.CANCEL_PENDING,
        OrderStatus.CANCELED,
        OrderStatus.CANCELLED,
        OrderStatus.REJECTED,
        OrderStatus.EXPIRED,
        OrderStatus.UNKNOWN,
        OrderStatus.RECONCILIATION_ERROR,
    },
    OrderStatus.PARTIALLY_FILLED: {
        OrderStatus.PARTIALLY_FILLED,
        OrderStatus.FILLED,
        OrderStatus.CANCEL_PENDING,
        OrderStatus.CANCELED,
        OrderStatus.CANCELLED,
        OrderStatus.EXPIRED,
        OrderStatus.UNKNOWN,
        OrderStatus.RECONCILIATION_ERROR,
    },
    OrderStatus.CANCEL_PENDING: {
        OrderStatus.CANCELED,
        OrderStatus.CANCELLED,
        OrderStatus.PARTIALLY_FILLED,
        OrderStatus.FILLED,
        OrderStatus.UNKNOWN,
        OrderStatus.RECONCILIATION_ERROR,
    },
    OrderStatus.UNKNOWN: {
        OrderStatus.SUBMITTED,
        OrderStatus.ACKNOWLEDGED,
        OrderStatus.PARTIALLY_FILLED,
        OrderStatus.FILLED,
        OrderStatus.CANCELED,
        OrderStatus.CANCELLED,
        OrderStatus.REJECTED,
        OrderStatus.RECONCILIATION_ERROR,
    },
}


class OrderStateMachine:
    """Persist guarded order transitions as an append-only event stream."""

    def __init__(self, database: Database) -> None:
        self.database = database

    def bootstrap(self, client_order_id: str, event_time: datetime) -> dict[str, Any]:
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM orders WHERE client_order_id=?", (client_order_id,)
            ).fetchone()
            if row is None:
                raise OrderStateError(f"订单不存在: {client_order_id}")
            existing = connection.execute(
                "SELECT event_id FROM order_events WHERE order_id=? LIMIT 1", (row["order_id"],)
            ).fetchone()
            if existing is None:
                remaining = max(0, int(row["quantity"]) - int(row["filled_quantity"]))
                connection.execute(
                    "INSERT INTO order_events(order_id,client_order_id,sequence_no,from_state,"
                    "to_state,event_time,broker_order_id,filled_quantity,remaining_quantity,"
                    "average_price,reason_code,details_json,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        row["order_id"],
                        client_order_id,
                        1,
                        None,
                        row["status"],
                        event_time.isoformat(),
                        row["broker_order_id"],
                        int(row["filled_quantity"]),
                        remaining,
                        row["average_price"],
                        "LEGACY_BOOTSTRAP",
                        "{}",
                        iso_now(),
                    ),
                )
                connection.execute(
                    "UPDATE orders SET remaining_quantity=? WHERE order_id=?",
                    (remaining, row["order_id"]),
                )
            current = connection.execute(
                "SELECT * FROM orders WHERE order_id=?", (row["order_id"],)
            ).fetchone()
            return dict(current) if current else {}

    def transition(
        self,
        client_order_id: str,
        target: OrderStatus,
        event_time: datetime,
        *,
        filled_quantity: int | None = None,
        average_price: float | None = None,
        broker_order_id: str | None = None,
        reason_code: str = "STATE_UPDATED",
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM orders WHERE client_order_id=?", (client_order_id,)
            ).fetchone()
            if row is None:
                raise OrderStateError(f"订单不存在: {client_order_id}")
            current = OrderStatus(str(row["status"]))
            current_filled = int(row["filled_quantity"])
            next_filled = current_filled if filled_quantity is None else filled_quantity
            self._validate(current, target, int(row["quantity"]), current_filled, next_filled)
            if current == target and next_filled == current_filled:
                return dict(row)
            remaining = int(row["quantity"]) - next_filled
            sequence = connection.execute(
                "SELECT COALESCE(MAX(sequence_no),0)+1 AS value FROM order_events "
                "WHERE order_id=?",
                (row["order_id"],),
            ).fetchone()["value"]
            timestamp = event_time.isoformat()
            connection.execute(
                "INSERT INTO order_events(order_id,client_order_id,sequence_no,from_state,"
                "to_state,event_time,broker_order_id,filled_quantity,remaining_quantity,"
                "average_price,reason_code,details_json,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    row["order_id"],
                    client_order_id,
                    sequence,
                    current.value,
                    target.value,
                    timestamp,
                    broker_order_id or row["broker_order_id"],
                    next_filled,
                    remaining,
                    average_price if average_price is not None else row["average_price"],
                    reason_code,
                    json.dumps(details or {}, ensure_ascii=False, sort_keys=True),
                    iso_now(),
                ),
            )
            acknowledged_at = (
                timestamp
                if target == OrderStatus.ACKNOWLEDGED and row["acknowledged_at"] is None
                else row["acknowledged_at"]
            )
            connection.execute(
                "UPDATE orders SET status=?,filled_quantity=?,remaining_quantity=?,"
                "average_price=COALESCE(?,average_price),broker_order_id=COALESCE(?,broker_order_id),"
                "acknowledged_at=?,reason_code=?,updated_at=? WHERE order_id=?",
                (
                    target.value,
                    next_filled,
                    remaining,
                    average_price,
                    broker_order_id,
                    acknowledged_at,
                    reason_code,
                    iso_now(),
                    row["order_id"],
                ),
            )
            result = connection.execute(
                "SELECT * FROM orders WHERE order_id=?", (row["order_id"],)
            ).fetchone()
            return dict(result) if result else {}

    @staticmethod
    def _validate(
        current: OrderStatus,
        target: OrderStatus,
        quantity: int,
        current_filled: int,
        next_filled: int,
    ) -> None:
        if current in TERMINAL_STATES and target != current:
            raise OrderStateError(f"终态订单不可转换: {current.value}")
        allowed = ALLOWED_TRANSITIONS.get(current, set())
        if target != current and target not in allowed:
            raise OrderStateError(f"非法订单状态转换: {current.value} -> {target.value}")
        if next_filled < current_filled or next_filled < 0 or next_filled > quantity:
            raise OrderStateError("成交数量不得减少、为负或超过委托数量")
        if target == OrderStatus.PARTIALLY_FILLED and not 0 < next_filled < quantity:
            raise OrderStateError("部分成交状态要求 0 < filled_quantity < quantity")
        if target == OrderStatus.FILLED and next_filled != quantity:
            raise OrderStateError("全部成交状态要求 filled_quantity 等于 quantity")
