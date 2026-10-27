from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from quant_system.backtest.fill_model import (
    ConservativeFillModel,
    FillStatus,
    ReplayOrder,
)
from quant_system.broker.base import Broker, OrderRequest
from quant_system.constants import LOT_SIZE, OrderStatus, Side
from quant_system.data.market_point import MarketDataPoint, validate_market_point


@dataclass
class ReplayPosition:
    symbol: str
    quantity: int
    sellable_quantity: int
    average_cost: float
    last_buy_date: date
    market_price: float


class ReplayBroker(Broker):
    """Deterministic in-memory broker driven only by validated historical events."""

    def __init__(
        self,
        initial_cash: float,
        config: dict[str, Any],
        fill_model: ConservativeFillModel,
    ) -> None:
        if initial_cash <= 0:
            raise ValueError("initial_cash 必须大于 0")
        self.cash = float(initial_cash)
        self.config = config
        self.fill_model = fill_model
        self._connected = False
        self._clock: datetime | None = None
        self._orders: dict[str, dict[str, Any]] = {}
        self._client_orders: dict[str, str] = {}
        self._positions: dict[str, ReplayPosition] = {}
        self._trades: list[dict[str, Any]] = []

    @property
    def connected(self) -> bool:
        return self._connected

    def connect(self) -> None:
        self._connected = True

    def disconnect(self) -> None:
        self._connected = False

    def health_check(self) -> dict[str, Any]:
        return {"broker": "replay", "ok": self.connected, "live": False}

    def get_account(self) -> dict[str, float]:
        market_value = sum(p.quantity * p.market_price for p in self._positions.values())
        return {
            "cash": self.cash,
            "frozen_cash": 0.0,
            "market_value": market_value,
            "equity": self.cash + market_value,
        }

    def get_positions(self) -> list[dict[str, Any]]:
        return [vars(position).copy() for position in self._positions.values()]

    def get_orders(self) -> list[dict[str, Any]]:
        return [row.copy() for row in self._orders.values()]

    def get_trades(self) -> list[dict[str, Any]]:
        return [row.copy() for row in self._trades]

    def place_order(self, request: OrderRequest) -> dict[str, Any]:
        self._require_connected()
        existing_id = self._client_orders.get(request.client_order_id)
        if existing_id is not None:
            return self._orders[existing_id].copy()
        if self._clock is None:
            raise RuntimeError("ReplayBroker 尚未接收行情时钟")
        order_id = f"R-{uuid.uuid4().hex[:16]}"
        status = OrderStatus.SUBMITTED
        reason_code = "REPLAY_SUBMITTED"
        if request.quantity <= 0 or request.quantity % LOT_SIZE:
            status = OrderStatus.REJECTED
            reason_code = "INVALID_ORDER_LOT"
        elif request.side == Side.BUY:
            value = request.quantity * request.limit_price
            estimated_fees = sum(self._fees(Side.BUY, value))
            if value + estimated_fees > self.cash - self._reserved_buy_cash():
                status = OrderStatus.REJECTED
                reason_code = "INSUFFICIENT_CASH"
        elif request.side == Side.SELL:
            position = self._positions.get(request.symbol)
            available = (
                position.sellable_quantity - self._reserved_sell_quantity(request.symbol)
                if position is not None
                else 0
            )
            if request.quantity > available:
                status = OrderStatus.REJECTED
                reason_code = "INSUFFICIENT_SELLABLE_QUANTITY"
        row: dict[str, Any] = {
            "order_id": order_id,
            "client_order_id": request.client_order_id,
            "signal_id": request.signal_id,
            "symbol": request.symbol,
            "side": request.side.value,
            "quantity": request.quantity,
            "filled_quantity": 0,
            "remaining_quantity": request.quantity,
            "limit_price": request.limit_price,
            "average_price": None,
            "submitted_at": self._clock.isoformat(),
            "status": status.value,
            "reason_code": reason_code,
            "market_data_hash": None,
        }
        self._orders[order_id] = row
        self._client_orders[request.client_order_id] = order_id
        return row.copy()

    def advance(self, point: MarketDataPoint) -> list[dict[str, Any]]:
        """Advance observable time and match active orders against this one event."""

        self._require_connected()
        if self._clock is not None and point.receive_time < self._clock:
            raise ValueError("REPLAY_EVENT_OUT_OF_ORDER")
        self._clock = point.receive_time
        # T+1 unlock is session-date based for all holdings, not only the bar symbol
        # (multi-name streams may unlock A only after B's first bar otherwise).
        for held in self._positions.values():
            if held.last_buy_date < point.trade_date:
                held.sellable_quantity = held.quantity
        position = self._positions.get(point.symbol)
        if position is not None:
            position.market_price = point.close
        changed: list[dict[str, Any]] = []
        validation = validate_market_point(
            point,
            decision_time=point.receive_time,
            expected_trade_date=point.trade_date,
        )
        for row in self._orders.values():
            if row["symbol"] != point.symbol or row["status"] not in {
                OrderStatus.SUBMITTED.value,
                OrderStatus.PARTIALLY_FILLED.value,
            }:
                continue
            order = ReplayOrder(
                client_order_id=str(row["client_order_id"]),
                symbol=str(row["symbol"]),
                side=Side(str(row["side"])),
                quantity=int(row["quantity"]),
                limit_price=float(row["limit_price"]),
                submitted_at=datetime.fromisoformat(str(row["submitted_at"])),
                already_filled=int(row["filled_quantity"]),
            )
            result = self.fill_model.evaluate(order, point, validation)
            row["reason_code"] = result.reason_code
            row["market_data_hash"] = result.market_data_hash
            if result.status == FillStatus.DATA_BLOCKED:
                row["status"] = OrderStatus.DATA_BLOCKED.value
            elif result.filled_quantity > 0 and result.fill_price is not None:
                applied = self._apply_fill(
                    row, result.filled_quantity, result.fill_price, result.slippage
                )
                if applied:
                    row["status"] = (
                        OrderStatus.FILLED.value
                        if int(row["remaining_quantity"]) == 0
                        else OrderStatus.PARTIALLY_FILLED.value
                    )
            changed.append(row.copy())
        return changed

    def cancel_order(self, order_id: str) -> bool:
        row = self._orders.get(order_id)
        if row is None or row["status"] not in {
            OrderStatus.SUBMITTED.value,
            OrderStatus.PARTIALLY_FILLED.value,
        }:
            return False
        row["status"] = OrderStatus.CANCELED.value
        row["reason_code"] = "REPLAY_CANCELED"
        return True

    def cancel_all(self) -> int:
        return sum(self.cancel_order(order_id) for order_id in list(self._orders))

    def sync_account(self) -> dict[str, float]:
        return self.get_account()

    def _apply_fill(
        self, order: dict[str, Any], quantity: int, price: float, slippage: float
    ) -> bool:
        side = Side(str(order["side"]))
        value = quantity * price
        commission, stamp_tax, transfer_fee = self._fees(side, value)
        fees = commission + stamp_tax + transfer_fee
        symbol = str(order["symbol"])
        if side == Side.BUY:
            total = value + fees
            if total > self.cash + 1e-9:
                order["status"] = OrderStatus.REJECTED.value
                order["reason_code"] = "INSUFFICIENT_CASH_AFTER_FEES"
                return False
            self.cash -= total
            current = self._positions.get(symbol)
            if current is None:
                self._positions[symbol] = ReplayPosition(
                    symbol, quantity, 0, (value + fees) / quantity, self._clock_date(), price
                )
            else:
                combined_cost = current.average_cost * current.quantity + value + fees
                current.quantity += quantity
                current.average_cost = combined_cost / current.quantity
                current.last_buy_date = self._clock_date()
                current.market_price = price
        else:
            current = self._positions.get(symbol)
            if current is None or quantity > current.sellable_quantity:
                order["status"] = OrderStatus.RECONCILIATION_ERROR.value
                order["reason_code"] = "SELLABLE_QUANTITY_CHANGED"
                return False
            current.quantity -= quantity
            current.sellable_quantity -= quantity
            current.market_price = price
            self.cash += value - fees
            if current.quantity == 0:
                del self._positions[symbol]
        previous_filled = int(order["filled_quantity"])
        cumulative = previous_filled + quantity
        previous_average = float(order["average_price"] or 0.0)
        order["average_price"] = (
            previous_average * previous_filled + price * quantity
        ) / cumulative
        order["filled_quantity"] = cumulative
        order["remaining_quantity"] = int(order["quantity"]) - cumulative
        self._trades.append(
            {
                "trade_id": f"RF-{uuid.uuid4().hex[:16]}",
                "order_id": order["order_id"],
                "event_time": self._clock.isoformat() if self._clock else "",
                "symbol": symbol,
                "side": side.value,
                "quantity": quantity,
                "price": price,
                "commission": commission,
                "stamp_tax": stamp_tax,
                "transfer_fee": transfer_fee,
                "slippage": slippage,
                "market_data_hash": order["market_data_hash"],
            }
        )
        return True

    def _reserved_buy_cash(self) -> float:
        reserved = 0.0
        for row in self._orders.values():
            if row["side"] != Side.BUY.value or row["status"] not in {
                OrderStatus.SUBMITTED.value,
                OrderStatus.PARTIALLY_FILLED.value,
            }:
                continue
            value = int(row["remaining_quantity"]) * float(row["limit_price"])
            reserved += value + sum(self._fees(Side.BUY, value))
        return reserved

    def _reserved_sell_quantity(self, symbol: str) -> int:
        return sum(
            int(row["remaining_quantity"])
            for row in self._orders.values()
            if row["symbol"] == symbol
            and row["side"] == Side.SELL.value
            and row["status"] in {OrderStatus.SUBMITTED.value, OrderStatus.PARTIALLY_FILLED.value}
        )

    def _fees(self, side: Side, value: float) -> tuple[float, float, float]:
        commission = max(
            value * float(self.config["commission_rate"]),
            float(self.config["minimum_commission"]),
        )
        stamp_tax = value * float(self.config["stamp_tax_rate_sell"]) if side == Side.SELL else 0.0
        transfer_fee = value * float(self.config["transfer_fee_rate"])
        return commission, stamp_tax, transfer_fee

    def _clock_date(self) -> date:
        if self._clock is None:
            raise RuntimeError("ReplayBroker 时钟未初始化")
        return self._clock.date()

    def _require_connected(self) -> None:
        if not self.connected:
            raise RuntimeError("ReplayBroker 未连接")
