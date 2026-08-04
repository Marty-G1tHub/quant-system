from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from quant_system.broker.base import OrderRequest
from quant_system.broker.paper import PaperBroker
from quant_system.clock import iso_now, now, parse_datetime
from quant_system.constants import LOT_SIZE, OrderStatus, Side
from quant_system.risk.kill_switch import read_kill_switches
from quant_system.strategy.exit_engine import (
    ExitAction,
    ExitEngine,
    ExitMarket,
    ExitPhase,
    ExitPosition,
)

if TYPE_CHECKING:
    from quant_system.jobs.context import AppContext

ACTIVE_PLAN_STATES = {"PLANNED", "SUBMITTED", "UNFILLED", "PARTIALLY_FILLED"}


class MorningExitWorkflow:
    """Persist and resume the four opening-auction exit phases."""

    def __init__(self, context: AppContext) -> None:
        self.context = context
        self.database = context.database
        self.exit_config = context.settings.exit.model_dump()
        self.rule_version = "rules:" + _hash_payload(context.settings.trading_rules)[:16]

    def plan(self, as_of: datetime | None = None) -> dict[str, Any]:
        evaluation_time = as_of or now()
        self.context.broker.connect()
        self.context.broker.sync_account()
        results: list[dict[str, Any]] = []
        for position in self.context.broker.get_positions():
            symbol = str(position["symbol"])
            sellable = int(position.get("sellable_quantity") or 0)
            quantity = sellable // LOT_SIZE * LOT_SIZE
            plan_id = _stable_id("exit-plan", evaluation_time.date().isoformat(), symbol)
            existing = self.database.fetch_one(
                "SELECT * FROM exit_plans WHERE plan_id=?", (plan_id,)
            )
            if existing:
                results.append(existing)
                continue
            quote = self._quote(symbol, evaluation_time)
            holding_days = self._holding_days(position, evaluation_time)
            market = ExitMarket(
                price=float((quote or {}).get("price") or position.get("market_price") or 0.0),
                limit_down=_optional_float((quote or {}).get("limit_down")),
                suspended=bool((quote or {}).get("is_suspended")),
                validation_status=self._validation_status(quote, evaluation_time),
            )
            decision = ExitEngine(self.exit_config).evaluate(
                ExitPosition(
                    symbol=symbol,
                    quantity=int(position.get("quantity") or 0),
                    sellable_quantity=quantity,
                    average_cost=float(position.get("average_cost") or 0.0),
                    holding_trading_days=holding_days,
                    highest_tradable_price=_optional_float(position.get("highest_tradable_price")),
                    trailing_activated=bool(position.get("trailing_activated")),
                    partial_exit_completed=bool(position.get("partial_exit_completed")),
                ),
                market,
                ExitPhase.AUCTION_PLAN,
                estimated_sell_fee_rate=self._estimated_fee_rate(),
            )
            market_hash = _hash_payload(quote or {"symbol": symbol, "missing": True})
            decision_id = _stable_id(
                "exit-decision", evaluation_time.date().isoformat(), symbol, market_hash
            )
            plan_status = _plan_status(decision.action, decision.reason_code)
            limit_price = self._protective_sell_price(market.price, market.limit_down)
            timestamp = evaluation_time.isoformat()
            with self.database.transaction() as connection:
                connection.execute(
                    "INSERT OR IGNORE INTO strategy_decisions(decision_id,trade_date,strategy_id,"
                    "symbol,side,purpose,decision_time,market_data_hash,config_hash,rule_version,"
                    "status,reason_code,payload_json,created_at,timezone) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        decision_id,
                        evaluation_time.date().isoformat(),
                        self.context.settings.app.strategy_id,
                        symbol,
                        Side.SELL.value,
                        "MORNING_EXIT",
                        timestamp,
                        market_hash,
                        self.context.settings.config_hash,
                        self.rule_version,
                        plan_status,
                        decision.reason_code,
                        json.dumps(decision.to_dict(), ensure_ascii=False, sort_keys=True),
                        timestamp,
                        self.context.settings.app.timezone,
                    ),
                )
                connection.execute(
                    "INSERT INTO exit_plans(plan_id,decision_id,trade_date,symbol,mode,total_quantity,"
                    "remaining_quantity,reference_price,limit_price,limit_down,status,retry_count,"
                    "reason_code,rule_version,config_hash,planned_at,created_at,updated_at,timezone) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        plan_id,
                        decision_id,
                        evaluation_time.date().isoformat(),
                        symbol,
                        self.exit_config["mode"],
                        decision.quantity,
                        decision.quantity,
                        market.price if market.price > 0 else None,
                        limit_price,
                        market.limit_down,
                        plan_status,
                        0,
                        decision.reason_code,
                        self.rule_version,
                        self.context.settings.config_hash,
                        timestamp,
                        timestamp,
                        timestamp,
                        self.context.settings.app.timezone,
                    ),
                )
                connection.execute(
                    "INSERT INTO exit_decisions(exit_decision_id,plan_id,decision_time,phase,action,"
                    "priority,quantity,reference_price,estimated_net_return,highest_tradable_price,"
                    "trailing_activated,reason_code,market_data_hash,payload_json,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        _stable_id("exit-event", plan_id, timestamp, ExitPhase.AUCTION_PLAN.value),
                        plan_id,
                        timestamp,
                        ExitPhase.AUCTION_PLAN.value,
                        decision.action.value,
                        decision.priority,
                        decision.quantity,
                        decision.reference_price,
                        decision.estimated_net_return,
                        decision.highest_tradable_price,
                        int(decision.trailing_activated),
                        decision.reason_code,
                        market_hash,
                        json.dumps(decision.to_dict(), ensure_ascii=False, sort_keys=True),
                        timestamp,
                    ),
                )
            created = self.database.fetch_one(
                "SELECT * FROM exit_plans WHERE plan_id=?", (plan_id,)
            )
            if created:
                results.append(created)
        return {"phase": "PLAN", "plans": len(results), "details": results}

    def submit(self, as_of: datetime | None = None) -> dict[str, Any]:
        evaluation_time = as_of or now()
        if self._kill_all_orders():
            return {"phase": "SUBMIT", "orders": 0, "blocked": "KILL_ALL_ORDERS"}
        self.context.broker.connect()
        plans = self.database.fetch_all(
            "SELECT * FROM exit_plans WHERE trade_date=? AND status='PLANNED' ORDER BY symbol",
            (evaluation_time.date().isoformat(),),
        )
        orders: list[dict[str, Any]] = []
        for plan in plans:
            if int(plan["remaining_quantity"]) <= 0:
                continue
            symbol = str(plan["symbol"])
            quote = self._quote(symbol, evaluation_time)
            validation = self._validation_status(quote, evaluation_time)
            if validation != "VALID":
                self._update_plan_block(plan["plan_id"], "DATA_ERROR", validation, evaluation_time)
                continue
            if bool((quote or {}).get("is_suspended")):
                self._update_plan_block(plan["plan_id"], "SUSPENDED", "SUSPENDED", evaluation_time)
                continue
            price = float((quote or {}).get("price") or 0.0)
            limit_down = _optional_float((quote or {}).get("limit_down"))
            if limit_down is not None and price <= limit_down + 0.001:
                self._update_plan_block(
                    plan["plan_id"], "LIMIT_DOWN_BLOCKED", "LIMIT_DOWN_BLOCKED", evaluation_time
                )
                continue
            limit_price = self._protective_sell_price(price, limit_down)
            attempt_no = int(plan["retry_count"])
            client_order_id = f"{plan['decision_id']}:auction:{attempt_no}"
            order = self.context.broker.place_order(
                OrderRequest(
                    client_order_id,
                    None,
                    symbol,
                    Side.SELL,
                    int(plan["remaining_quantity"]),
                    limit_price,
                    market_price=price,
                    order_type="OPEN_AUCTION",
                    suspended=False,
                    limit_down=limit_down,
                )
            )
            self._record_attempt(
                plan,
                order,
                attempt_no,
                "AUCTION",
                limit_price,
                quote,
                evaluation_time,
            )
            orders.append(order)
        return {"phase": "SUBMIT", "orders": len(orders), "details": orders}

    def check(self, as_of: datetime | None = None) -> dict[str, Any]:
        evaluation_time = as_of or now()
        self.context.broker.connect()
        plans = self.database.fetch_all(
            "SELECT * FROM exit_plans WHERE trade_date=? AND status IN ('SUBMITTED','PARTIALLY_FILLED') "
            "ORDER BY symbol",
            (evaluation_time.date().isoformat(),),
        )
        results: list[dict[str, Any]] = []
        for plan in plans:
            order = self.database.fetch_one(
                "SELECT * FROM orders WHERE order_id=?", (plan["active_order_id"],)
            )
            if not order:
                self._update_plan_block(
                    plan["plan_id"], "DATA_ERROR", "ORDER_NOT_FOUND", evaluation_time
                )
                continue
            if isinstance(self.context.broker, PaperBroker):
                quote = self._quote(str(plan["symbol"]), evaluation_time)
                validation = self._validation_status(quote, evaluation_time)
                if validation != "VALID":
                    self._update_plan_block(
                        plan["plan_id"], "DATA_ERROR", validation, evaluation_time
                    )
                    continue
                order = self.context.broker.match_open_auction_order(
                    str(order["order_id"]),
                    float((quote or {}).get("price") or 0.0),
                    suspended=bool((quote or {}).get("is_suspended")),
                    limit_down=_optional_float((quote or {}).get("limit_down")),
                    event_time=evaluation_time.isoformat(),
                )
            status, reason = _result_state(order)
            remaining = max(0, int(order["quantity"]) - int(order["filled_quantity"]))
            self.database.execute(
                "UPDATE exit_plans SET status=?,remaining_quantity=?,reason_code=?,"
                "result_checked_at=?,next_retry_at=?,updated_at=? WHERE plan_id=?",
                (
                    status,
                    remaining,
                    reason,
                    evaluation_time.isoformat(),
                    (
                        evaluation_time.isoformat()
                        if status in {"UNFILLED", "PARTIALLY_FILLED"}
                        else None
                    ),
                    iso_now(),
                    plan["plan_id"],
                ),
            )
            self.database.execute(
                "UPDATE exit_attempts SET filled_quantity=?,remaining_quantity=?,status=?,"
                "reason_code=?,checked_at=?,updated_at=? WHERE order_id=?",
                (
                    int(order["filled_quantity"]),
                    remaining,
                    status,
                    reason,
                    evaluation_time.isoformat(),
                    iso_now(),
                    order["order_id"],
                ),
            )
            results.append({"plan_id": plan["plan_id"], "status": status, "order": order})
        self.context.broker.sync_account()
        return {"phase": "CHECK", "checked": len(results), "details": results}

    def fallback(self, as_of: datetime | None = None) -> dict[str, Any]:
        evaluation_time = as_of or now()
        if self._kill_all_orders():
            return {"phase": "FALLBACK", "orders": 0, "blocked": "KILL_ALL_ORDERS"}
        self.context.broker.connect()
        plans = self.database.fetch_all(
            "SELECT * FROM exit_plans WHERE trade_date=? AND status IN "
            "('UNFILLED','PARTIALLY_FILLED','DATA_ERROR') ORDER BY symbol",
            (evaluation_time.date().isoformat(),),
        )
        results: list[dict[str, Any]] = []
        for plan in plans:
            next_attempt = int(plan["retry_count"]) + 1
            if next_attempt > int(self.exit_config["max_exit_retries"]):
                self._update_plan_block(
                    plan["plan_id"], "MANUAL_REQUIRED", "MAX_RETRIES_REACHED", evaluation_time
                )
                continue
            quote = self._quote(str(plan["symbol"]), evaluation_time)
            validation = self._validation_status(quote, evaluation_time)
            if validation != "VALID":
                self._update_plan_block(plan["plan_id"], "DATA_ERROR", validation, evaluation_time)
                continue
            price = float((quote or {}).get("price") or 0.0)
            limit_down = _optional_float((quote or {}).get("limit_down"))
            if bool((quote or {}).get("is_suspended")):
                self._update_plan_block(plan["plan_id"], "SUSPENDED", "SUSPENDED", evaluation_time)
                continue
            if limit_down is not None and price <= limit_down + 0.001:
                self._update_plan_block(
                    plan["plan_id"], "LIMIT_DOWN_BLOCKED", "LIMIT_DOWN_BLOCKED", evaluation_time
                )
                continue
            if plan.get("active_order_id"):
                self.context.broker.cancel_order(str(plan["active_order_id"]))
            latest_position = self.database.fetch_one(
                "SELECT sellable_quantity FROM positions WHERE symbol=?", (plan["symbol"],)
            )
            remaining = min(
                int(plan["remaining_quantity"]),
                int((latest_position or {}).get("sellable_quantity") or 0),
            )
            remaining = remaining // LOT_SIZE * LOT_SIZE
            if remaining <= 0:
                self._update_plan_block(
                    plan["plan_id"], "FILLED", "NO_REMAINING_POSITION", evaluation_time
                )
                continue
            limit_price = self._protective_sell_price(price, limit_down)
            client_order_id = f"{plan['decision_id']}:fallback:{next_attempt}"
            order = self.context.broker.place_order(
                OrderRequest(
                    client_order_id,
                    None,
                    str(plan["symbol"]),
                    Side.SELL,
                    remaining,
                    limit_price,
                    market_price=price,
                    order_type="LIMIT",
                    limit_down=limit_down,
                )
            )
            self._record_attempt(
                plan,
                order,
                next_attempt,
                "CONTINUOUS",
                limit_price,
                quote,
                evaluation_time,
            )
            status, reason = _result_state(order)
            order_remaining = max(0, int(order["quantity"]) - int(order["filled_quantity"]))
            self.database.execute(
                "UPDATE exit_plans SET status=?,remaining_quantity=?,retry_count=?,reason_code=?,"
                "result_checked_at=?,next_retry_at=?,updated_at=? WHERE plan_id=?",
                (
                    status,
                    order_remaining,
                    next_attempt,
                    reason,
                    evaluation_time.isoformat(),
                    (
                        (evaluation_time + timedelta(minutes=1)).isoformat()
                        if status in {"UNFILLED", "PARTIALLY_FILLED"}
                        else None
                    ),
                    iso_now(),
                    plan["plan_id"],
                ),
            )
            results.append({"plan_id": plan["plan_id"], "status": status, "order": order})
        self.context.broker.sync_account()
        return {"phase": "FALLBACK", "orders": len(results), "details": results}

    def _record_attempt(
        self,
        plan: dict[str, Any],
        order: dict[str, Any],
        attempt_no: int,
        phase: str,
        limit_price: float,
        quote: dict[str, Any] | None,
        evaluation_time: datetime,
    ) -> None:
        status, reason = _result_state(order)
        remaining = max(0, int(order["quantity"]) - int(order["filled_quantity"]))
        timestamp = evaluation_time.isoformat()
        with self.database.transaction() as connection:
            connection.execute(
                "UPDATE orders SET decision_id=?,remaining_quantity=?,quote_event_time=?,"
                "quote_receive_time=?,rule_version=?,config_hash=?,attempt_no=? WHERE order_id=?",
                (
                    plan["decision_id"],
                    remaining,
                    (quote or {}).get("event_time"),
                    (quote or {}).get("fetched_at"),
                    self.rule_version,
                    self.context.settings.config_hash,
                    attempt_no + 1,
                    order["order_id"],
                ),
            )
            connection.execute(
                "INSERT OR IGNORE INTO exit_attempts(attempt_id,plan_id,attempt_no,phase,"
                "client_order_id,order_id,requested_quantity,filled_quantity,remaining_quantity,"
                "limit_price,quote_event_time,quote_receive_time,status,reason_code,submitted_at,"
                "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    _stable_id("exit-attempt", plan["plan_id"], str(attempt_no)),
                    plan["plan_id"],
                    attempt_no,
                    phase,
                    order["client_order_id"],
                    order["order_id"],
                    int(order["quantity"]),
                    int(order["filled_quantity"]),
                    remaining,
                    limit_price,
                    (quote or {}).get("event_time"),
                    (quote or {}).get("fetched_at"),
                    status,
                    reason,
                    timestamp,
                    timestamp,
                    timestamp,
                ),
            )
            connection.execute(
                "UPDATE exit_plans SET status=?,remaining_quantity=?,active_order_id=?,"
                "limit_price=?,reason_code=?,submitted_at=?,updated_at=? WHERE plan_id=?",
                (
                    status,
                    remaining,
                    order["order_id"],
                    limit_price,
                    reason,
                    timestamp,
                    timestamp,
                    plan["plan_id"],
                ),
            )

    def _update_plan_block(
        self, plan_id: str, status: str, reason: str, evaluation_time: datetime
    ) -> None:
        self.database.execute(
            "UPDATE exit_plans SET status=?,reason_code=?,result_checked_at=?,updated_at=? "
            "WHERE plan_id=?",
            (status, reason, evaluation_time.isoformat(), iso_now(), plan_id),
        )

    def _quote(self, symbol: str, evaluation_time: datetime) -> dict[str, Any] | None:
        return self.database.fetch_one(
            "SELECT * FROM intraday_snapshots WHERE symbol=? AND trade_date=? "
            "AND julianday(event_time)<=julianday(?) AND julianday(fetched_at)<=julianday(?) "
            "ORDER BY event_time DESC,id DESC LIMIT 1",
            (
                symbol,
                evaluation_time.date().isoformat(),
                evaluation_time.isoformat(),
                evaluation_time.isoformat(),
            ),
        )

    def _validation_status(self, quote: dict[str, Any] | None, evaluation_time: datetime) -> str:
        if not quote:
            return "MISSING_QUOTE"
        try:
            event_time = parse_datetime(str(quote["event_time"]))
        except (KeyError, ValueError):
            return "INVALID_EVENT_TIME"
        age = (evaluation_time - event_time).total_seconds()
        if age < 0:
            return "FUTURE_QUOTE"
        if age > int(self.context.settings.risk["data_max_age_seconds"]):
            return "STALE_QUOTE"
        if float(quote.get("price") or 0.0) <= 0:
            return "INVALID_PRICE"
        return "VALID"

    def _holding_days(self, position: dict[str, Any], evaluation_time: datetime) -> int:
        last_buy = position.get("last_buy_date")
        if not last_buy:
            return 1 if int(position.get("sellable_quantity") or 0) > 0 else 0
        row = self.database.fetch_one(
            "SELECT COUNT(*) AS n FROM trade_calendar WHERE is_open=1 AND trade_date>? "
            "AND trade_date<=?",
            (str(last_buy), evaluation_time.date().isoformat()),
        )
        return int((row or {}).get("n") or 0)

    def _protective_sell_price(self, price: float, limit_down: float | None) -> float:
        if price <= 0:
            return 0.0
        protected = price * (1 - float(self.exit_config["max_exit_slippage_pct"]))
        if limit_down is not None:
            protected = max(protected, limit_down)
        return round(protected + 1e-9, 2)

    def _estimated_fee_rate(self) -> float:
        paper = self.context.settings.broker.get("paper", {})
        return (
            float(paper.get("commission_rate", 0.0))
            + float(paper.get("stamp_tax_rate_sell", 0.0))
            + float(paper.get("transfer_fee_rate", 0.0))
        )

    def _kill_all_orders(self) -> bool:
        runtime = self.context.settings.resolve(self.context.settings.app.paths.runtime)
        return read_kill_switches(runtime).blocks_all_orders


def _result_state(order: dict[str, Any]) -> tuple[str, str]:
    status = str(order.get("status") or "UNKNOWN")
    reason = str(order.get("reason_code") or order.get("message") or status)
    if status == OrderStatus.FILLED.value:
        return "FILLED", reason
    if status == OrderStatus.PARTIALLY_FILLED.value:
        return "PARTIALLY_FILLED", reason
    if status in {OrderStatus.REJECTED.value, OrderStatus.RISK_REJECTED.value}:
        return "REJECTED", reason
    if status == OrderStatus.SUSPENDED.value:
        return "SUSPENDED", reason
    if status == OrderStatus.LIMIT_DOWN_BLOCKED.value:
        return "LIMIT_DOWN_BLOCKED", reason
    if status == OrderStatus.DATA_BLOCKED.value:
        return "DATA_ERROR", reason
    return "SUBMITTED" if order.get("order_type") == "OPEN_AUCTION" else "UNFILLED", reason


def _plan_status(action: ExitAction, reason_code: str) -> str:
    if action == ExitAction.SELL:
        return "PLANNED"
    if action == ExitAction.HOLD:
        return "HOLDING"
    return {
        "SUSPENDED": "SUSPENDED",
        "LIMIT_DOWN_BLOCKED": "LIMIT_DOWN_BLOCKED",
        "DATA_BLOCKED": "DATA_ERROR",
    }.get(reason_code, "T1_BLOCKED")


def _hash_payload(payload: Any) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _stable_id(*parts: str) -> str:
    return uuid.uuid5(uuid.NAMESPACE_URL, ":".join(parts)).hex


def _optional_float(value: Any) -> float | None:
    return float(value) if value is not None else None
