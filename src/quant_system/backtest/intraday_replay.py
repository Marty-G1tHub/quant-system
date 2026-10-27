"""Frozen INTRADAY_REALISTIC: VALID minute_bars only, optional TailLimit entry.

Day-by-day capital: one ReplayBroker across the range; morning T+1 sells then
14:25 decision / 14:30 buys sized from live cash/positions. No network.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

from quant_system.backtest.entry_decision import (
    PlannedOrder,
    build_snapshots_from_decision_bars,
    decide_tail_limit_orders,
    decision_clock,
    load_replay_features,
    submit_clock,
)
from quant_system.backtest.fill_model import ConservativeFillModel
from quant_system.backtest.modes import BacktestMode, prepare_intraday_replay
from quant_system.backtest.replay_manifest import event_stream_hash
from quant_system.broker.base import OrderRequest
from quant_system.broker.replay import ReplayBroker
from quant_system.constants import MarketRegime, Side
from quant_system.data.market_point import (
    MarketDataPoint,
    market_point_from_mapping,
    validate_market_point,
)
from quant_system.database import Database
from quant_system.exceptions import BacktestCapabilityError

# Re-export for existing tests/importers.
__all__ = ["PlannedOrder", "run_frozen_intraday_replay"]


def run_frozen_intraday_replay(
    database: Database,
    *,
    start: date,
    end: date,
    initial_cash: float,
    paper_config: dict[str, Any],
    config_hash: str,
    schema_version: int,
    output_dir: Path,
    order_plan: list[PlannedOrder] | None = None,
    participation_rate: float = 0.05,
    universe_version: str = "none",
    corporate_action_version: str = "none",
    entry_strategy: str = "none_skeleton",
    strategy_config: dict[str, Any] | None = None,
    regime: MarketRegime | str = MarketRegime.NEUTRAL,
    strategy_id: str = "tail_limit_relay_v1",
) -> dict[str, Any]:
    """Replay only VALID minute_bars already in SQLite under a frozen manifest."""

    if start > end:
        raise ValueError("start 不得晚于 end")
    rows = database.fetch_all(
        "SELECT * FROM minute_bars WHERE validation_status='VALID' "
        "AND trade_date>=? AND trade_date<=? ORDER BY event_time,symbol",
        (start.isoformat(), end.isoformat()),
    )
    if not rows:
        raise BacktestCapabilityError(
            "INTRADAY_CANONICAL_DATA_UNAVAILABLE:区间内无 VALID minute_bars；"
            "未执行 DAILY_PROXY 降级。"
        )

    points: list[MarketDataPoint] = []
    hashes: list[str] = []
    for row in rows:
        mapping = dict(row)
        mapping["raw_price"] = bool(int(row["raw_price"]))
        point = market_point_from_mapping(mapping)
        validation = validate_market_point(point, decision_time=point.receive_time)
        if not validation.valid:
            raise BacktestCapabilityError(
                "INTRADAY_INVALID_STORED_BAR:"
                f"{point.symbol}:{point.event_time.isoformat()}:"
                f"{','.join(validation.reason_codes)}"
            )
        points.append(point)
        hashes.append(point.market_data_hash)

    manifest, guard = prepare_intraday_replay(
        start=start,
        end=end,
        config_hash=config_hash,
        schema_version=schema_version,
        validated_minute_rows=len(points),
        universe_version=universe_version,
        minute_data_hashes=hashes,
        corporate_action_version=corporate_action_version,
    )
    assert not guard.manifest.allow_network_providers

    entry_audits: list[dict[str, Any]] = []
    effective_entry = str(entry_strategy or "none_skeleton")
    broker = ReplayBroker(
        initial_cash,
        paper_config,
        ConservativeFillModel(
            participation_rate=float(participation_rate),
            slippage_rate=float(paper_config.get("slippage_rate", 0.0005)),
        ),
    )
    broker.connect()

    events: list[dict[str, Any]] = []
    fill_events = 0
    orders_planned = 0
    orders_submitted = 0

    if effective_entry == "tail_limit":
        if not strategy_config:
            raise BacktestCapabilityError(
                "ENTRY_STRATEGY_CONFIG_MISSING:entry_strategy=tail_limit 需要 strategy_config"
            )
        regime_value = (
            regime if isinstance(regime, MarketRegime) else MarketRegime(str(regime))
        )
        trade_dates = sorted({point.trade_date for point in points})
        names = {
            str(row["symbol"]): str(row["name"])
            for row in database.fetch_all("SELECT symbol,name FROM stock_basic")
        }
        fill_events, orders_planned, orders_submitted, entry_audits = _run_tail_limit_days(
            database,
            broker,
            points=points,
            trade_dates=trade_dates,
            names=names,
            strategy_config=strategy_config,
            regime=regime_value,
            strategy_id=strategy_id,
            events=events,
        )
    else:
        effective_entry = "none_skeleton"
        plan = list(order_plan or [])
        plan.sort(key=lambda item: item.submitted_at)
        orders_planned = len(plan)
        plan_index = 0
        for point in points:
            trades_before = len(broker.get_trades())
            results = broker.advance(point)
            events.append(_market_event(point, len(events)))
            for fill in results:
                events.append(_fill_event(fill, point, len(events)))
            fill_events += max(0, len(broker.get_trades()) - trades_before)
            while plan_index < len(plan) and plan[plan_index].submitted_at <= point.receive_time:
                order = plan[plan_index]
                placed = _place(broker, order, point)
                orders_submitted += 1
                events.append(_order_event(order, placed, len(events)))
                plan_index += 1

    stream_hash = event_stream_hash(events)
    account = broker.get_account()
    note = (
        "冻结 VALID 分钟：跨日单账户；开盘 T+1 可卖优先平仓，14:25 决策/14:30 买入按实时现金仓位；"
        "关网；非生产实盘声明"
        if effective_entry == "tail_limit"
        else "骨架回放：冻结 VALID 分钟事件；未调用 TailLimit 进场逻辑"
    )
    payload = {
        "mode": BacktestMode.INTRADAY_REALISTIC.value,
        "status": "SUCCESS",
        "daily_proxy": False,
        "intraday_realistic": True,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "bars_processed": len(points),
        "fills": fill_events,
        "orders_planned": orders_planned,
        "orders_submitted": orders_submitted,
        "replay_manifest_hash": manifest.replay_manifest_hash,
        "event_stream_hash": stream_hash,
        "account": account,
        "positions": broker.get_positions(),
        "trades": broker.get_trades(),
        "network_providers_allowed": False,
        "entry_strategy": effective_entry,
        "entry_audits": entry_audits,
        "capital_consistent_multi_day": effective_entry == "tail_limit",
        "note": note,
        # UI-compatible metric aliases
        "trade_count": len(broker.get_trades()),
        "total_return": float(account.get("equity", initial_cash)) / float(initial_cash) - 1.0,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    report_name = (
        "intraday_replay_tail_limit.json"
        if effective_entry == "tail_limit"
        else "intraday_replay_skeleton.json"
    )
    report_path = output_dir / report_name
    report_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    # Minimal CSV for dashboard attach-names path
    trades = broker.get_trades()
    if trades:
        import csv

        trade_path = output_dir / "trades.csv"
        fieldnames = sorted({key for row in trades for key in row})
        with trade_path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(trades)
    metrics_path = output_dir / "metrics.json"
    metrics_path.write_text(
        json.dumps(
            {
                "total_return": payload["total_return"],
                "trade_count": payload["trade_count"],
                "fills": fill_events,
                "bars_processed": len(points),
                "daily_proxy": False,
                "intraday_realistic": True,
                "capital_consistent_multi_day": payload["capital_consistent_multi_day"],
                "replay_manifest_hash": manifest.replay_manifest_hash,
                "event_stream_hash": stream_hash,
                "entry_strategy": effective_entry,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    payload["output_dir"] = str(output_dir.resolve())
    payload["report_path"] = str(report_path.resolve())
    return payload


def _run_tail_limit_days(
    database: Database,
    broker: ReplayBroker,
    *,
    points: list[MarketDataPoint],
    trade_dates: list[date],
    names: dict[str, str],
    strategy_config: dict[str, Any],
    regime: MarketRegime,
    strategy_id: str,
    events: list[dict[str, Any]],
) -> tuple[int, int, int, list[dict[str, Any]]]:
    """Walk each session with open sells then 14:30 buys using live account state."""

    fill_events = 0
    orders_planned = 0
    orders_submitted = 0
    audits: list[dict[str, Any]] = []
    by_day: dict[date, list[MarketDataPoint]] = {}
    for point in points:
        by_day.setdefault(point.trade_date, []).append(point)

    for trade_date in trade_dates:
        day_points = by_day[trade_date]
        pending: list[PlannedOrder] = []
        sells_placed = False
        buys_decided = False
        buy_audit: dict[str, Any] = {
            "trade_date": trade_date.isoformat(),
            "decision_time": decision_clock(trade_date).isoformat(),
            "submit_time": submit_clock(trade_date).isoformat(),
            "candidate_count": 0,
            "order_count": 0,
            "sell_order_count": 0,
            "symbols": [],
            "reason_codes": [],
            "universe_pit_enforced": True,
            "capital_source": "live_replay_broker",
        }

        for index, point in enumerate(day_points):
            trades_before = len(broker.get_trades())
            results = broker.advance(point)
            events.append(_market_event(point, len(events)))
            for fill in results:
                events.append(_fill_event(fill, point, len(events)))
            # Count only new trade rows (not UNFILLED evaluate polls).
            fill_events += max(0, len(broker.get_trades()) - trades_before)

            # First bar: submit T+1 sellable exits (clock + all-symbol unlock already applied).
            if index == 0 and not sells_placed:
                sell_orders = _build_open_sell_orders(
                    broker, trade_date=trade_date, market_point=point, strategy_id=strategy_id
                )
                buy_audit["sell_order_count"] = len(sell_orders)
                for order in sell_orders:
                    orders_planned += 1
                    placed = _place(broker, order, point)
                    orders_submitted += 1
                    events.append(_order_event(order, placed, len(events)))
                sells_placed = True

            # After 14:25 decision clock, size buys from current account once.
            if (
                not buys_decided
                and point.receive_time >= decision_clock(trade_date)
            ):
                account = broker.get_account()
                positions = broker.get_positions()
                held = {str(item.get("symbol")) for item in positions if int(item.get("quantity") or 0) > 0}
                symbol_values = {
                    str(item.get("symbol")): float(
                        item.get("market_value")
                        or float(item.get("quantity") or 0)
                        * float(item.get("market_price") or item.get("average_cost") or 0)
                    )
                    for item in positions
                }
                try:
                    snapshots = build_snapshots_from_decision_bars(
                        day_points, trade_date=trade_date, names=names
                    )
                    symbols = snapshots["symbol"].astype(str).tolist()
                    prior = database.fetch_one(
                        "SELECT trade_date FROM trade_calendar WHERE is_open=1 AND trade_date<? "
                        "ORDER BY trade_date DESC LIMIT 1",
                        (trade_date.isoformat(),),
                    )
                    if prior is None:
                        raise BacktestCapabilityError(
                            f"ENTRY_FEATURES_NO_PRIOR_SESSION:{trade_date.isoformat()}"
                        )
                    completed_through = date.fromisoformat(str(prior["trade_date"]))
                    features = load_replay_features(
                        database,
                        symbols,
                        completed_through=completed_through,
                        trading_rules=strategy_config.get("trading_rules"),
                    )
                    decision = decide_tail_limit_orders(
                        trade_date=trade_date,
                        snapshots=snapshots,
                        features=features,
                        strategy_config=strategy_config,
                        initial_cash=float(account.get("equity") or 0),
                        cash=float(account.get("cash") or 0),
                        equity=float(account.get("equity") or 0),
                        market_value=float(account.get("market_value") or 0),
                        position_count=len(positions),
                        symbol_market_values=symbol_values,
                        held_symbols=held,
                        regime=regime,
                        strategy_id=strategy_id,
                        database=database,
                        enforce_universe_pit=True,
                        as_of=decision_clock(trade_date),
                    )
                    pending = list(decision.orders)
                    orders_planned += len(pending)
                    buy_audit["candidate_count"] = len(decision.candidates)
                    buy_audit["order_count"] = len(decision.orders)
                    buy_audit["symbols"] = [item.symbol for item in decision.orders]
                    buy_audit["reason_codes"] = list(decision.reason_codes)
                except BacktestCapabilityError as exc:
                    message = str(exc)
                    buy_audit["reason_codes"] = [message]
                    buys_decided = True
                    audits.append(buy_audit)
                    # Hard data gates must still fail the whole run (not soft-skip).
                    if message.startswith(
                        (
                            "ENTRY_UNIVERSE_PIT_UNAVAILABLE",
                            "ENTRY_UNIVERSE_PIT_DATABASE_MISSING",
                            "ENTRY_FEATURES_UNAVAILABLE",
                            "ENTRY_FEATURES_NO_PRIOR_SESSION",
                            "ENTRY_DECISION_NO_VISIBLE_1425_BARS",
                        )
                    ):
                        raise
                    continue
                buys_decided = True
                audits.append(buy_audit)

            # Submit queued buys when receive time reaches planned submit (14:30).
            still: list[PlannedOrder] = []
            for order in pending:
                if order.submitted_at <= point.receive_time:
                    placed = _place(broker, order, point)
                    orders_submitted += 1
                    events.append(_order_event(order, placed, len(events)))
                else:
                    still.append(order)
            pending = still

        # Session end: cancel residual open orders so cash/sellable reservations do not leak.
        canceled = broker.cancel_all()
        if canceled:
            buy_audit["session_end_canceled_orders"] = canceled
        if not buys_decided:
            buy_audit["reason_codes"] = ["NO_DECISION_CLOCK_REACHED"]
            audits.append(buy_audit)

    return fill_events, orders_planned, orders_submitted, audits


def _build_open_sell_orders(
    broker: ReplayBroker,
    *,
    trade_date: date,
    market_point: MarketDataPoint,
    strategy_id: str,
) -> list[PlannedOrder]:
    """Sell sellable lots at the first bar of the day (T+1 open path)."""

    orders: list[PlannedOrder] = []
    submit_at = market_point.receive_time
    for position in broker.get_positions():
        symbol = str(position.get("symbol") or "")
        sellable = int(position.get("sellable_quantity") or 0)
        if sellable <= 0 or not symbol:
            continue
        # Prefer each position's last market price; fall back to session bar / cost.
        mark = float(position.get("market_price") or 0)
        if mark <= 0 and market_point.symbol == symbol:
            mark = float(market_point.close)
        if mark <= 0:
            mark = float(position.get("average_cost") or 0)
        if mark <= 0:
            continue
        # Sell limit slightly below mark so first bar can match conservatively.
        limit_price = round(mark * 0.995, 2)
        orders.append(
            PlannedOrder(
                client_order_id=f"{trade_date.isoformat()}:{strategy_id}:{symbol}:SELL:open",
                symbol=symbol,
                side=Side.SELL,
                quantity=sellable,
                limit_price=max(limit_price, 0.01),
                submitted_at=submit_at,
            )
        )
    return orders


def _place(broker: ReplayBroker, order: PlannedOrder, point: MarketDataPoint) -> dict[str, Any]:
    request = OrderRequest(
        order.client_order_id,
        None,
        order.symbol,
        order.side,
        order.quantity,
        order.limit_price,
        market_price=(
            point.close if point.symbol == order.symbol else order.limit_price
        ),
    )
    return broker.place_order(request)


def _market_event(point: MarketDataPoint, sequence: int) -> dict[str, Any]:
    return {
        "event_type": "MarketBar",
        "event_time": point.event_time.isoformat(),
        "client_order_id": "",
        "symbol": point.symbol,
        "market_data_hash": point.market_data_hash,
        "sequence": sequence,
    }


def _fill_event(fill: dict[str, Any], point: MarketDataPoint, sequence: int) -> dict[str, Any]:
    return {
        "event_type": "Fill",
        "event_time": point.event_time.isoformat(),
        "client_order_id": str(fill.get("client_order_id") or fill.get("order_id") or ""),
        "symbol": str(fill.get("symbol") or point.symbol),
        "status": fill.get("status"),
        "sequence": sequence,
    }


def _order_event(order: PlannedOrder, placed: dict[str, Any], sequence: int) -> dict[str, Any]:
    return {
        "event_type": "OrderSubmitted",
        "event_time": order.submitted_at.isoformat(),
        "client_order_id": order.client_order_id,
        "symbol": order.symbol,
        "side": order.side.value,
        "status": placed.get("status"),
        "sequence": sequence,
    }
