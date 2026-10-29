from __future__ import annotations

import uuid
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import Any

from quant_system.broker.base import Broker, OrderRequest
from quant_system.clock import iso_now, now, today
from quant_system.constants import LOT_SIZE, OrderStatus, Side
from quant_system.database import Database
from quant_system.strategy.st_rule import lookup_st_status


class PaperBroker(Broker):
    def __init__(self, database: Database, config: dict[str, Any], initial_cash: float) -> None:
        self.database = database
        self.config = config
        self.initial_cash = initial_cash
        self._connected = False

    @property
    def connected(self) -> bool:
        return self._connected

    def connect(self) -> None:
        row = self.database.fetch_one("SELECT value FROM system_settings WHERE key='paper_cash'")
        if row is None:
            self.database.execute(
                "INSERT INTO system_settings(key,value,updated_at) VALUES(?,?,?)",
                ("paper_cash", str(self.initial_cash), iso_now()),
            )
        self._connected = True

    def disconnect(self) -> None:
        self._connected = False

    def health_check(self) -> dict[str, Any]:
        return {
            "broker": "paper",
            "ok": self.connected and self.database.writable(),
            "live": False,
        }

    def _cash(self, connection: Any | None = None) -> float:
        if connection is None:
            row = self.database.fetch_one(
                "SELECT value FROM system_settings WHERE key='paper_cash'"
            )
        else:
            raw = connection.execute(
                "SELECT value FROM system_settings WHERE key='paper_cash'"
            ).fetchone()
            row = dict(raw) if raw else None
        return float(row["value"]) if row else self.initial_cash

    def get_account(self) -> dict[str, float]:
        market_value_row = self.database.fetch_one(
            "SELECT COALESCE(SUM(market_value),0) AS value FROM positions"
        )
        market_value = float(market_value_row["value"] if market_value_row else 0)
        cash = self._cash()
        return {
            "cash": cash,
            "frozen_cash": 0.0,
            "market_value": market_value,
            "equity": cash + market_value,
        }

    def get_positions(self) -> list[dict[str, Any]]:
        return self.database.fetch_all("SELECT * FROM positions ORDER BY symbol")

    def get_orders(self) -> list[dict[str, Any]]:
        return self.database.fetch_all("SELECT * FROM orders ORDER BY created_at DESC")

    def get_trades(self) -> list[dict[str, Any]]:
        return self.database.fetch_all("SELECT * FROM trades ORDER BY event_time DESC")

    def _fees(self, side: Side, value: float) -> tuple[float, float, float]:
        commission = max(
            value * float(self.config["commission_rate"]), float(self.config["minimum_commission"])
        )
        stamp = value * float(self.config["stamp_tax_rate_sell"]) if side == Side.SELL else 0.0
        transfer = value * float(self.config["transfer_fee_rate"])
        return commission, stamp, transfer

    def place_order(self, request: OrderRequest) -> dict[str, Any]:
        if not self.connected:
            raise RuntimeError("PaperBroker 未连接")
        order_id = f"P-{uuid.uuid4().hex[:16]}"
        with self.database.transaction() as connection:
            existing_row = connection.execute(
                "SELECT * FROM orders WHERE client_order_id=?", (request.client_order_id,)
            ).fetchone()
            if existing_row:
                return dict(existing_row)
            status, message = self._validate(request, connection)
            timestamp = iso_now()
            if status == OrderStatus.REJECTED:
                connection.execute(
                    "INSERT INTO orders(order_id,client_order_id,signal_id,trade_date,symbol,side,"
                    "order_type,quantity,limit_price,remaining_quantity,status,message,reason_code,"
                    "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        order_id,
                        request.client_order_id,
                        request.signal_id,
                        today().isoformat(),
                        request.symbol,
                        request.side.value,
                        request.order_type,
                        request.quantity,
                        request.limit_price,
                        request.quantity,
                        status.value,
                        message,
                        "BROKER_REJECTED",
                        timestamp,
                        timestamp,
                    ),
                )
                self._append_order_event(
                    connection,
                    order_id,
                    request.client_order_id,
                    None,
                    status,
                    0,
                    request.quantity,
                    None,
                    "BROKER_REJECTED",
                    timestamp,
                )
                result = connection.execute(
                    "SELECT * FROM orders WHERE order_id=?", (order_id,)
                ).fetchone()
                return dict(result) if result else {}
            if request.order_type == "OPEN_AUCTION":
                connection.execute(
                    "INSERT INTO orders(order_id,client_order_id,signal_id,trade_date,symbol,side,"
                    "order_type,quantity,limit_price,filled_quantity,remaining_quantity,status,"
                    "message,reason_code,created_at,updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        order_id,
                        request.client_order_id,
                        request.signal_id,
                        today().isoformat(),
                        request.symbol,
                        request.side.value,
                        request.order_type,
                        request.quantity,
                        request.limit_price,
                        0,
                        request.quantity,
                        OrderStatus.SUBMITTED.value,
                        "模拟集合竞价委托已提交，等待结果检查",
                        "AUCTION_SUBMITTED",
                        timestamp,
                        timestamp,
                    ),
                )
                self._append_order_event(
                    connection,
                    order_id,
                    request.client_order_id,
                    None,
                    OrderStatus.SUBMITTED,
                    0,
                    request.quantity,
                    None,
                    "AUCTION_SUBMITTED",
                    timestamp,
                )
                result = connection.execute(
                    "SELECT * FROM orders WHERE order_id=?", (order_id,)
                ).fetchone()
                return dict(result) if result else {}
            fill_ratio = max(0.0, min(1.0, float(self.config["partial_fill_ratio"])))
            filled = int(request.quantity * fill_ratio) // LOT_SIZE * LOT_SIZE
            status = (
                OrderStatus.FILLED
                if filled == request.quantity
                else (OrderStatus.PARTIALLY_FILLED if filled else OrderStatus.SUBMITTED)
            )
            slip = float(self.config["slippage_rate"])
            reference_price = request.market_price or request.limit_price
            slipped_price = reference_price * (1 + slip if request.side == Side.BUY else 1 - slip)
            price = _adverse_tick_price(
                (
                    min(request.limit_price, slipped_price)
                    if request.side == Side.BUY
                    else max(request.limit_price, slipped_price)
                ),
                request.price_tick,
                request.side,
            )
            price = (
                min(request.limit_price, price)
                if request.side == Side.BUY
                else max(request.limit_price, price)
            )
            value = filled * price
            commission, stamp, transfer = self._fees(request.side, value)
            connection.execute(
                "INSERT INTO orders(order_id,client_order_id,signal_id,trade_date,symbol,side,"
                "order_type,quantity,limit_price,filled_quantity,remaining_quantity,average_price,"
                "status,message,reason_code,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    order_id,
                    request.client_order_id,
                    request.signal_id,
                    today().isoformat(),
                    request.symbol,
                    request.side.value,
                    request.order_type,
                    request.quantity,
                    request.limit_price,
                    filled,
                    request.quantity - filled,
                    price if filled else None,
                    status.value,
                    "模拟成交",
                    "PAPER_MATCHED" if filled else "PAPER_UNFILLED",
                    timestamp,
                    timestamp,
                ),
            )
            self._append_order_event(
                connection,
                order_id,
                request.client_order_id,
                None,
                status,
                filled,
                request.quantity - filled,
                price if filled else None,
                "PAPER_MATCHED" if filled else "PAPER_UNFILLED",
                timestamp,
            )
            if filled:
                trade_id = f"T-{uuid.uuid4().hex[:16]}"
                connection.execute(
                    "INSERT INTO trades(trade_id,order_id,broker_trade_id,trade_date,event_time,symbol,side,quantity,price,commission,stamp_tax,transfer_fee,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        trade_id,
                        order_id,
                        trade_id,
                        today().isoformat(),
                        timestamp,
                        request.symbol,
                        request.side.value,
                        filled,
                        price,
                        commission,
                        stamp,
                        transfer,
                        timestamp,
                    ),
                )
                self._apply_fill(
                    connection,
                    request,
                    filled,
                    price,
                    commission + stamp + transfer,
                    timestamp,
                )
            result = connection.execute(
                "SELECT * FROM orders WHERE order_id=?", (order_id,)
            ).fetchone()
            return dict(result) if result else {}

    def match_open_auction_order(
        self,
        order_id: str,
        market_price: float,
        *,
        suspended: bool = False,
        limit_down: float | None = None,
        event_time: str | None = None,
    ) -> dict[str, Any]:
        """Resolve a previously submitted Paper opening-auction order."""

        if not self.connected:
            raise RuntimeError("PaperBroker 未连接")
        timestamp = event_time or iso_now()
        with self.database.transaction() as connection:
            raw = connection.execute(
                "SELECT * FROM orders WHERE order_id=?", (order_id,)
            ).fetchone()
            if raw is None:
                raise RuntimeError(f"模拟集合竞价订单不存在: {order_id}")
            order = dict(raw)
            if str(order["order_type"]) != "OPEN_AUCTION":
                raise RuntimeError("仅 OPEN_AUCTION 订单可执行集合竞价结果检查")
            if str(order["status"]) not in {
                OrderStatus.SUBMITTED.value,
                OrderStatus.ACKNOWLEDGED.value,
                OrderStatus.PARTIALLY_FILLED.value,
            }:
                return order
            remaining = int(order["quantity"]) - int(order["filled_quantity"])
            target_status = OrderStatus.SUBMITTED
            reason_code = "AUCTION_PRICE_NOT_REACHED"
            filled_now = 0
            fill_price: float | None = None
            if suspended:
                target_status = OrderStatus.SUSPENDED
                reason_code = "SUSPENDED"
            elif market_price <= 0:
                target_status = OrderStatus.DATA_BLOCKED
                reason_code = "INVALID_AUCTION_PRICE"
            elif (
                limit_down is not None
                and market_price <= limit_down + 0.001
                and bool(self.config["reject_sell_at_limit"])
            ):
                target_status = OrderStatus.LIMIT_DOWN_BLOCKED
                reason_code = "LIMIT_DOWN_BLOCKED"
            elif Side(str(order["side"])) == Side.SELL and market_price + 1e-9 >= float(
                order["limit_price"]
            ):
                ratio = max(0.0, min(1.0, float(self.config["partial_fill_ratio"])))
                filled_now = int(remaining * ratio) // LOT_SIZE * LOT_SIZE
                if filled_now > 0:
                    request = OrderRequest(
                        str(order["client_order_id"]),
                        order.get("signal_id"),
                        str(order["symbol"]),
                        Side.SELL,
                        remaining,
                        float(order["limit_price"]),
                        market_price=market_price,
                        order_type="OPEN_AUCTION",
                        limit_down=limit_down,
                    )
                    slip = float(self.config["slippage_rate"])
                    fill_price = _adverse_tick_price(
                        max(float(order["limit_price"]), market_price * (1 - slip)),
                        0.01,
                        Side.SELL,
                    )
                    value = filled_now * fill_price
                    commission, stamp, transfer = self._fees(Side.SELL, value)
                    trade_id = f"T-{uuid.uuid4().hex[:16]}"
                    connection.execute(
                        "INSERT INTO trades(trade_id,order_id,broker_trade_id,trade_date,event_time,"
                        "symbol,side,quantity,price,commission,stamp_tax,transfer_fee,created_at) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            trade_id,
                            order_id,
                            trade_id,
                            today().isoformat(),
                            timestamp,
                            order["symbol"],
                            Side.SELL.value,
                            filled_now,
                            fill_price,
                            commission,
                            stamp,
                            transfer,
                            timestamp,
                        ),
                    )
                    self._apply_fill(
                        connection,
                        request,
                        filled_now,
                        fill_price,
                        commission + stamp + transfer,
                        timestamp,
                    )
                    target_status = (
                        OrderStatus.FILLED
                        if filled_now == remaining
                        else OrderStatus.PARTIALLY_FILLED
                    )
                    reason_code = "AUCTION_FILLED" if filled_now == remaining else "AUCTION_PARTIAL"
            cumulative = int(order["filled_quantity"]) + filled_now
            new_remaining = int(order["quantity"]) - cumulative
            old_average = float(order["average_price"] or 0.0)
            average = (
                (old_average * int(order["filled_quantity"]) + (fill_price or 0.0) * filled_now)
                / cumulative
                if cumulative
                else None
            )
            connection.execute(
                "UPDATE orders SET filled_quantity=?,remaining_quantity=?,average_price=?,status=?,"
                "message=?,reason_code=?,updated_at=? WHERE order_id=?",
                (
                    cumulative,
                    new_remaining,
                    average,
                    target_status.value,
                    reason_code,
                    reason_code,
                    timestamp,
                    order_id,
                ),
            )
            self._append_order_event(
                connection,
                order_id,
                str(order["client_order_id"]),
                OrderStatus(str(order["status"])),
                target_status,
                cumulative,
                new_remaining,
                average,
                reason_code,
                timestamp,
            )
            result = connection.execute(
                "SELECT * FROM orders WHERE order_id=?", (order_id,)
            ).fetchone()
            return dict(result) if result else {}

    @staticmethod
    def _append_order_event(
        connection: Any,
        order_id: str,
        client_order_id: str,
        from_state: OrderStatus | None,
        to_state: OrderStatus,
        filled_quantity: int,
        remaining_quantity: int,
        average_price: float | None,
        reason_code: str,
        event_time: str,
    ) -> None:
        sequence = connection.execute(
            "SELECT COALESCE(MAX(sequence_no),0)+1 AS value FROM order_events WHERE order_id=?",
            (order_id,),
        ).fetchone()["value"]
        connection.execute(
            "INSERT INTO order_events(order_id,client_order_id,sequence_no,from_state,to_state,"
            "event_time,broker_order_id,filled_quantity,remaining_quantity,average_price,"
            "reason_code,details_json,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                order_id,
                client_order_id,
                sequence,
                from_state.value if from_state else None,
                to_state.value,
                event_time,
                order_id,
                filled_quantity,
                remaining_quantity,
                average_price,
                reason_code,
                "{}",
                event_time,
            ),
        )

    def _validate(self, request: OrderRequest, connection: Any) -> tuple[OrderStatus, str]:
        if request.quantity <= 0 or request.quantity % LOT_SIZE:
            return OrderStatus.REJECTED, "数量不是 100 股整数手"
        if request.price_tick <= 0 or not _tick_aligned(request.limit_price, request.price_tick):
            return OrderStatus.REJECTED, "委托价格不符合最小价格单位"
        if request.suspended:
            return OrderStatus.REJECTED, "停牌无法成交"
        if request.side == Side.BUY:
            if bool(self.config.get("exclude_st", True)):
                st_status, st_basis = lookup_st_status(
                    lambda sql, params: connection.execute(sql, params).fetchone(),
                    request.symbol,
                    today(),
                )
                if st_status == "ST":
                    return (
                        OrderStatus.REJECTED,
                        f"ST_BLOCKED:ST/*ST/退市整理股票禁止买入（{st_basis}）",
                    )
                if st_status != "NOT_ST":
                    return (
                        OrderStatus.REJECTED,
                        f"ST_STATUS_UNKNOWN:ST 状态未知按 ST 处理（{st_basis}）",
                    )
            if (
                request.limit_up
                and request.limit_price >= request.limit_up
                and bool(self.config["reject_buy_at_limit"])
            ):
                return OrderStatus.REJECTED, "涨停价附近模拟不可成交"
            value = request.quantity * request.limit_price
            fees = sum(self._fees(request.side, value))
            reserved_rows = connection.execute(
                "SELECT remaining_quantity,limit_price FROM orders WHERE side=? "
                "AND status IN (?,?,?)",
                (
                    Side.BUY.value,
                    OrderStatus.SUBMITTED.value,
                    OrderStatus.ACKNOWLEDGED.value,
                    OrderStatus.PARTIALLY_FILLED.value,
                ),
            ).fetchall()
            reserved = sum(
                int(row["remaining_quantity"]) * float(row["limit_price"])
                + sum(
                    self._fees(
                        Side.BUY,
                        int(row["remaining_quantity"]) * float(row["limit_price"]),
                    )
                )
                for row in reserved_rows
            )
            if value + fees > self._cash(connection) - reserved:
                return OrderStatus.REJECTED, "可用资金不足"
        else:
            raw_position = connection.execute(
                "SELECT sellable_quantity FROM positions WHERE symbol=?", (request.symbol,)
            ).fetchone()
            position = dict(raw_position) if raw_position else None
            reserved_row = connection.execute(
                "SELECT COALESCE(SUM(remaining_quantity),0) AS quantity FROM orders "
                "WHERE symbol=? AND side=? AND status IN (?,?,?)",
                (
                    request.symbol,
                    Side.SELL.value,
                    OrderStatus.SUBMITTED.value,
                    OrderStatus.ACKNOWLEDGED.value,
                    OrderStatus.PARTIALLY_FILLED.value,
                ),
            ).fetchone()
            reserved = int(reserved_row["quantity"] if reserved_row else 0)
            if not position or int(position["sellable_quantity"]) - reserved < request.quantity:
                return OrderStatus.REJECTED, "T+1 可卖数量不足"
            if (
                request.limit_down
                and request.limit_price <= request.limit_down
                and bool(self.config["reject_sell_at_limit"])
            ):
                return OrderStatus.REJECTED, "跌停价附近模拟不可成交"
        return OrderStatus.SUBMITTING, "通过"

    def _apply_fill(
        self,
        connection: Any,
        request: OrderRequest,
        quantity: int,
        price: float,
        fees: float,
        now: str,
    ) -> None:
        cash = self._cash(connection)
        position = connection.execute(
            "SELECT * FROM positions WHERE symbol=?", (request.symbol,)
        ).fetchone()
        if request.side == Side.BUY:
            old_quantity = int(position["quantity"]) if position else 0
            old_cost = float(position["average_cost"]) if position else 0.0
            new_quantity = old_quantity + quantity
            average = (old_quantity * old_cost + quantity * price + fees) / new_quantity
            connection.execute(
                "INSERT INTO positions(symbol,quantity,sellable_quantity,average_cost,market_price,market_value,unrealized_pnl,last_buy_date,updated_at) VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(symbol) DO UPDATE SET quantity=excluded.quantity,average_cost=excluded.average_cost,market_price=excluded.market_price,market_value=excluded.market_value,unrealized_pnl=excluded.unrealized_pnl,last_buy_date=excluded.last_buy_date,updated_at=excluded.updated_at",
                (
                    request.symbol,
                    new_quantity,
                    int(position["sellable_quantity"]) if position else 0,
                    average,
                    price,
                    new_quantity * price,
                    new_quantity * (price - average),
                    today().isoformat(),
                    now,
                ),
            )
            new_cash = cash - quantity * price - fees
        else:
            old_quantity = int(position["quantity"])
            new_quantity = old_quantity - quantity
            average = float(position["average_cost"])
            if new_quantity:
                connection.execute(
                    "UPDATE positions SET quantity=?,sellable_quantity=sellable_quantity-?,market_price=?,market_value=?,unrealized_pnl=?,updated_at=? WHERE symbol=?",
                    (
                        new_quantity,
                        quantity,
                        price,
                        new_quantity * price,
                        new_quantity * (price - average),
                        now,
                        request.symbol,
                    ),
                )
            else:
                connection.execute("DELETE FROM positions WHERE symbol=?", (request.symbol,))
            new_cash = cash + quantity * price - fees
        connection.execute(
            "INSERT INTO system_settings(key,value,updated_at) VALUES('paper_cash',?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at",
            (str(new_cash), now),
        )

    def cancel_order(self, order_id: str) -> bool:
        timestamp = iso_now()
        with self.database.transaction() as connection:
            raw = connection.execute(
                "SELECT * FROM orders WHERE order_id=? AND status IN (?,?,?,?)",
                (
                    order_id,
                    OrderStatus.SUBMITTED.value,
                    OrderStatus.ACKNOWLEDGED.value,
                    OrderStatus.PARTIALLY_FILLED.value,
                    OrderStatus.CANCEL_PENDING.value,
                ),
            ).fetchone()
            if raw is None:
                return False
            order = dict(raw)
            connection.execute(
                "UPDATE orders SET status=?,reason_code=?,updated_at=? WHERE order_id=?",
                (OrderStatus.CANCELED.value, "USER_OR_WORKFLOW_CANCEL", timestamp, order_id),
            )
            self._append_order_event(
                connection,
                order_id,
                str(order["client_order_id"]),
                OrderStatus(str(order["status"])),
                OrderStatus.CANCELED,
                int(order["filled_quantity"]),
                int(order["quantity"]) - int(order["filled_quantity"]),
                _optional_float(order.get("average_price")),
                "USER_OR_WORKFLOW_CANCEL",
                timestamp,
            )
            return True

    def cancel_all(self) -> int:
        rows = self.database.fetch_all(
            "SELECT order_id FROM orders WHERE status IN (?,?,?,?)",
            (
                OrderStatus.SUBMITTED.value,
                OrderStatus.ACKNOWLEDGED.value,
                OrderStatus.PARTIALLY_FILLED.value,
                OrderStatus.CANCEL_PENDING.value,
            ),
        )
        return sum(self.cancel_order(str(row["order_id"])) for row in rows)

    def sync_account(self) -> dict[str, float]:
        evaluation_time = now()
        current_day = today().isoformat()
        for position in self.get_positions():
            snapshot = self.database.fetch_one(
                "SELECT price FROM intraday_snapshots WHERE symbol=? AND trade_date<=? "
                "AND price>0 AND julianday(event_time)<=julianday(?) "
                "AND julianday(fetched_at)<=julianday(?) "
                "ORDER BY trade_date DESC,event_time DESC,id DESC LIMIT 1",
                (
                    position["symbol"],
                    current_day,
                    evaluation_time.isoformat(),
                    evaluation_time.isoformat(),
                ),
            )
            if not snapshot:
                continue
            price = float(snapshot["price"])
            quantity = int(position["quantity"])
            average_cost = float(position["average_cost"])
            self.database.execute(
                "UPDATE positions SET market_price=?,market_value=?,unrealized_pnl=?,updated_at=? "
                "WHERE symbol=?",
                (
                    price,
                    quantity * price,
                    quantity * (price - average_cost),
                    iso_now(),
                    position["symbol"],
                ),
            )
        self.database.execute(
            "UPDATE positions SET sellable_quantity=quantity,updated_at=? WHERE last_buy_date<?",
            (iso_now(), current_day),
        )
        account = self.get_account()
        previous = self.database.fetch_one(
            "SELECT equity FROM account_snapshots WHERE trade_date<? "
            "AND julianday(event_time)<=julianday(?) "
            "ORDER BY trade_date DESC,event_time DESC,id DESC LIMIT 1",
            (current_day, evaluation_time.isoformat()),
        )
        peak = self.database.fetch_one(
            "SELECT MAX(equity) AS equity FROM account_snapshots "
            "WHERE julianday(event_time)<=julianday(?)",
            (evaluation_time.isoformat(),),
        )
        previous_equity = float(previous["equity"]) if previous else account["equity"]
        historical_peak = (
            float(peak["equity"]) if peak and peak.get("equity") is not None else account["equity"]
        )
        equity_peak = max(historical_peak, account["equity"])
        daily_pnl = account["equity"] - previous_equity
        drawdown = (
            max(0.0, (equity_peak - account["equity"]) / equity_peak) if equity_peak > 0 else 0.0
        )
        self.database.execute(
            "INSERT INTO account_snapshots(event_time,trade_date,cash,frozen_cash,market_value,equity,daily_pnl,drawdown,data_source,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                iso_now(),
                current_day,
                account["cash"],
                0.0,
                account["market_value"],
                account["equity"],
                daily_pnl,
                drawdown,
                "paper_mark_to_market",
                iso_now(),
            ),
        )
        return account


def _optional_float(value: Any) -> float | None:
    return float(value) if value is not None else None


def _adverse_tick_price(price: float, tick: float, side: Side) -> float:
    if tick <= 0:
        raise ValueError("price_tick 必须大于 0")
    rounding = ROUND_CEILING if side == Side.BUY else ROUND_FLOOR
    tick_value = Decimal(str(tick))
    units = (Decimal(str(price)) / tick_value).to_integral_value(rounding=rounding)
    return float(units * tick_value)


def _tick_aligned(price: float, tick: float) -> bool:
    units = Decimal(str(price)) / Decimal(str(tick))
    return units == units.to_integral_value()
