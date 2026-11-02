"""Build TailLimit entry orders from frozen 14:25 inputs (no network).

Used by INTRADAY event-stream replay. Live paper still uses generate_signals;
this module reuses the same TailLimitStrategy + PositionAllocator semantics.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

from quant_system.constants import MarketRegime, Side
from quant_system.data.market_point import MarketDataPoint
from quant_system.data.universe_pit import (
    UniverseReasonCode,
    filter_symbols_for_tail_limit,
)
from quant_system.data.visibility import is_visible_at_decision
from quant_system.database import Database
from quant_system.exceptions import BacktestCapabilityError
from quant_system.features import compute_features
from quant_system.strategy.position_allocator import (
    AllocationAccount,
    AllocationCandidate,
    AllocationLimits,
    AllocationMode,
    PositionAllocator,
)
from quant_system.strategy.registry import build_strategy
from quant_system.strategy.tail_limit import Candidate

TZ = ZoneInfo("Asia/Shanghai")


@dataclass(frozen=True)
class PlannedOrder:
    client_order_id: str
    symbol: str
    side: Side
    quantity: int
    limit_price: float
    submitted_at: datetime


@dataclass(frozen=True)
class EntryDecisionResult:
    trade_date: date
    decision_time: datetime
    submit_time: datetime
    candidates: tuple[Candidate, ...]
    orders: tuple[PlannedOrder, ...]
    reason_codes: tuple[str, ...]


def decision_clock(trade_date: date) -> datetime:
    return datetime.combine(trade_date, time(14, 25), tzinfo=TZ)


def submit_clock(trade_date: date) -> datetime:
    return datetime.combine(trade_date, time(14, 30), tzinfo=TZ)


def build_snapshots_from_decision_bars(
    points: list[MarketDataPoint],
    *,
    trade_date: date,
    decision_time: datetime | None = None,
    names: dict[str, str] | None = None,
) -> pd.DataFrame:
    """One snapshot row per symbol from the last bar visible at 14:25."""

    clock = decision_time or decision_clock(trade_date)
    name_map = names or {}
    chosen: dict[str, MarketDataPoint] = {}
    for point in points:
        if point.trade_date != trade_date:
            continue
        visibility = is_visible_at_decision(
            event_time=point.event_time,
            receive_time=point.receive_time,
            decision_time=clock,
        )
        if not visibility.visible:
            continue
        # Prefer last bar ending at/before 14:25 among visible ones.
        previous = chosen.get(point.symbol)
        if previous is None or point.event_time >= previous.event_time:
            chosen[point.symbol] = point
    if not chosen:
        raise BacktestCapabilityError(
            "ENTRY_DECISION_NO_VISIBLE_1425_BARS:"
            f"trade_date={trade_date.isoformat()};decision={clock.isoformat()}"
        )
    rows: list[dict[str, Any]] = []
    for symbol, point in sorted(chosen.items()):
        rows.append(
            {
                "symbol": symbol,
                "name": name_map.get(symbol, symbol),
                "price": float(point.close),
                "prev_close": float(point.previous_close),
                "high": float(point.high),
                "low": float(point.low),
                "amount": float(point.amount),
                "turnover": float(point.turnover or 0.0),
                "pct_change": (
                    (float(point.close) / float(point.previous_close) - 1.0) * 100.0
                    if point.previous_close > 0
                    else 0.0
                ),
                "is_suspended": 0 if point.suspension_status == "TRADING" else 1,
                "event_time": point.event_time.isoformat(),
                "data_source": point.source,
                "limit_up": point.theoretical_limit_up,
            }
        )
    return pd.DataFrame(rows)


def load_replay_features(
    database: Database,
    symbols: list[str],
    *,
    completed_through: date,
    trading_rules: dict[str, Any] | None = None,
) -> pd.DataFrame:
    """Compute latest features from raw daily_bars already in SQLite (network-off)."""

    if not symbols:
        return pd.DataFrame(columns=["symbol"])
    placeholders = ",".join("?" for _ in symbols)
    bars = pd.DataFrame(
        database.fetch_all(
            f"SELECT * FROM daily_bars WHERE symbol IN ({placeholders}) "
            "AND adjustment='raw' AND trade_date<=? ORDER BY symbol,trade_date",
            (*symbols, completed_through.isoformat()),
        )
    )
    if bars.empty:
        raise BacktestCapabilityError(
            "ENTRY_FEATURES_UNAVAILABLE:区间日线为空，无法在冻结回放中计算特征；"
            "未执行 DAILY_PROXY 降级。"
        )
    basic = pd.DataFrame(
        database.fetch_all(
            f"SELECT symbol,name,list_date,status,is_st FROM stock_basic "
            f"WHERE symbol IN ({placeholders})",
            tuple(symbols),
        )
    )
    if not basic.empty:
        bars = bars.merge(basic, on="symbol", how="left")
    calendar = [
        row["trade_date"]
        for row in database.fetch_all(
            "SELECT trade_date FROM trade_calendar WHERE is_open=1 AND trade_date<=? "
            "ORDER BY trade_date",
            (completed_through.isoformat(),),
        )
    ]
    if calendar and "list_date" in bars.columns:
        calendar_dates = pd.to_datetime(calendar, errors="coerce").values.astype("datetime64[D]")
        trade_values = pd.to_datetime(bars["trade_date"], errors="coerce").values.astype(
            "datetime64[D]"
        )
        parsed_list = pd.to_datetime(bars["list_date"], errors="coerce")
        list_values = parsed_list.values.astype("datetime64[D]")
        valid = ~pd.isna(parsed_list)
        ages = pd.Series(pd.NA, index=bars.index, dtype="Int64")
        if valid.any():
            ages.loc[valid] = calendar_dates.searchsorted(
                trade_values[valid], side="right"
            ) - calendar_dates.searchsorted(list_values[valid], side="left")
        bars["listing_trading_days"] = ages
    features = compute_features(bars, trading_rules)
    latest = features.sort_values("trade_date").groupby("symbol", as_index=False).tail(1)
    # Sector strength may be absent in frozen history; default neutral 0.
    if "sector_change_pct" not in latest.columns:
        latest["sector_change_pct"] = 0.0
    else:
        latest["sector_change_pct"] = pd.to_numeric(
            latest["sector_change_pct"], errors="coerce"
        ).fillna(0.0)
    missing = [symbol for symbol in symbols if symbol not in set(latest["symbol"].astype(str))]
    if missing:
        raise BacktestCapabilityError(
            "ENTRY_FEATURES_UNAVAILABLE:缺少特征 "
            + ",".join(missing[:20])
            + (f"...(+{len(missing) - 20})" if len(missing) > 20 else "")
        )
    return latest


def decide_tail_limit_orders(
    *,
    trade_date: date,
    snapshots: pd.DataFrame,
    features: pd.DataFrame,
    strategy_config: dict[str, Any],
    initial_cash: float,
    regime: MarketRegime = MarketRegime.NEUTRAL,
    submit_time: datetime | None = None,
    blacklist: set[str] | None = None,
    strategy_id: str = "tail_limit_relay_v1",
    database: Database | None = None,
    enforce_universe_pit: bool = False,
    universe_source: str | None = None,
    as_of: datetime | None = None,
    cash: float | None = None,
    equity: float | None = None,
    market_value: float | None = None,
    position_count: int | None = None,
    symbol_market_values: dict[str, float] | None = None,
    daily_new_exposure_value: float = 0.0,
    held_symbols: set[str] | None = None,
) -> EntryDecisionResult:
    """Run shared TailLimit + allocator and map to 14:30 PlannedOrders.

    When ``enforce_universe_pit`` is True, ``database`` must contain
    ``universe_daily`` rows for the trade date; candidates are pre-filtered.
    Pass live ``cash``/``equity``/positions for multi-day capital consistency.
    """

    decision_time = decision_clock(trade_date)
    submit_at = submit_time or submit_clock(trade_date)
    reasons: list[str] = []
    if snapshots.empty:
        reasons.append("EMPTY_SNAPSHOTS")
        return EntryDecisionResult(
            trade_date, decision_time, submit_at, (), (), tuple(reasons)
        )

    working = snapshots.copy()
    if enforce_universe_pit:
        if database is None:
            raise BacktestCapabilityError(
                "ENTRY_UNIVERSE_PIT_DATABASE_MISSING:enforce_universe_pit 需要 database"
            )
        pit_as_of = as_of or decision_time
        symbols = working["symbol"].astype(str).tolist()
        filtered = filter_symbols_for_tail_limit(
            database,
            symbols,
            trade_date=trade_date,
            as_of=pit_as_of,
            source=universe_source,
        )
        if filtered.day_row_count <= 0:
            raise BacktestCapabilityError(
                "ENTRY_UNIVERSE_PIT_UNAVAILABLE:"
                f"{UniverseReasonCode.UNIVERSE_DAY_EMPTY.value}:"
                f"trade_date={trade_date.isoformat()};"
                "tail_limit 要求 universe_daily 已回填或观察写入；未执行 DAILY_PROXY 降级。"
            )
        for item in filtered.rejections:
            codes = ",".join(item["reason_codes"])
            reasons.append(f"UNIVERSE_PIT_REJECT:{item['symbol']}:{codes}")
        allowed = set(filtered.allowed_symbols)
        working = working[working["symbol"].astype(str).isin(allowed)].copy()
        if working.empty:
            reasons.append("UNIVERSE_PIT_FILTERED_ALL")
            return EntryDecisionResult(
                trade_date, decision_time, submit_at, (), (), tuple(reasons)
            )

    held = held_symbols or set()
    if held and not working.empty:
        blocked = working[working["symbol"].astype(str).isin(held)]
        for symbol in blocked["symbol"].astype(str).tolist():
            reasons.append(f"ALREADY_HELD:{symbol}")
        working = working[~working["symbol"].astype(str).isin(held)].copy()
        if working.empty:
            reasons.append("ALL_CANDIDATES_ALREADY_HELD")
            return EntryDecisionResult(
                trade_date, decision_time, submit_at, (), (), tuple(reasons)
            )

    config = dict(strategy_config)
    position_settings = dict(config.get("position") or {})
    strategy = build_strategy(config)
    candidates = strategy.select(
        working,
        features,
        regime,
        blacklist=blacklist,
        as_of_date=trade_date,
    )
    cash_value = float(initial_cash if cash is None else cash)
    equity_value = float(initial_cash if equity is None else equity)
    market_value_value = float(0.0 if market_value is None else market_value)
    position_count_value = int(0 if position_count is None else position_count)
    account = AllocationAccount(
        equity=equity_value,
        cash=cash_value,
        market_value=market_value_value,
        position_count=position_count_value,
        daily_new_exposure_value=float(daily_new_exposure_value),
        symbol_market_values=dict(symbol_market_values or {}),
    )
    limits = AllocationLimits(
        max_holdings=int(position_settings.get("max_holdings", config.get("max_candidates", 3))),
        per_symbol_target=float(position_settings.get("per_symbol_target", 0.3)),
        per_symbol_absolute_max=float(position_settings.get("per_symbol_absolute_max", 0.35)),
        max_total_exposure=float(position_settings.get("max_total_exposure", 0.9)),
        min_cash_ratio=float(position_settings.get("min_cash_ratio", 0.1)),
        max_new_exposure_ratio=float(position_settings.get("max_new_exposure_ratio", 0.6)),
        neutral_multiplier=float(position_settings.get("neutral_multiplier", 0.5)),
        risk_off_multiplier=float(position_settings.get("risk_off_multiplier", 0.0)),
        # Match config/risk.yaml / live generate_signals floor (¥2000), not a weaker 1000.
        minimum_order_value=float(position_settings.get("minimum_order_value", 2000.0)),
    )
    mode_text = str(position_settings.get("allocation_mode", AllocationMode.RANK_PRIORITY.value))
    allocations = PositionAllocator.allocate(
        [
            AllocationCandidate(item.symbol, item.total_score, item.current_price)
            for item in candidates
            if item.auto_order_allowed
        ],
        account,
        limits,
        regime,
        mode=AllocationMode(mode_text),
        block_new_entries=False,
    )
    by_symbol = {item.symbol: item for item in allocations}
    orders: list[PlannedOrder] = []
    for candidate in candidates:
        if not candidate.auto_order_allowed:
            reasons.append(f"AUTO_ORDER_BLOCKED:{candidate.symbol}")
            continue
        allocation = by_symbol.get(candidate.symbol)
        quantity = int(allocation.rounded_quantity) if allocation else 0
        if quantity <= 0:
            reasons.append(f"ZERO_QUANTITY:{candidate.symbol}")
            continue
        limit_price = round(
            min(candidate.current_price * 1.001, candidate.theoretical_limit - 0.01),
            2,
        )
        client_order_id = f"{trade_date.isoformat()}:{strategy_id}:{candidate.symbol}:BUY:v1"
        orders.append(
            PlannedOrder(
                client_order_id=client_order_id,
                symbol=candidate.symbol,
                side=Side.BUY,
                quantity=quantity,
                limit_price=limit_price,
                submitted_at=submit_at,
            )
        )
    if not candidates:
        reasons.append("NO_CANDIDATES")
    return EntryDecisionResult(
        trade_date,
        decision_time,
        submit_at,
        tuple(candidates),
        tuple(orders),
        tuple(reasons),
    )


def build_order_plan_for_trade_dates(
    database: Database,
    points: list[MarketDataPoint],
    *,
    trade_dates: list[date],
    strategy_config: dict[str, Any],
    initial_cash: float,
    regime: MarketRegime = MarketRegime.NEUTRAL,
    trading_rules: dict[str, Any] | None = None,
    strategy_id: str = "tail_limit_relay_v1",
    enforce_universe_pit: bool = True,
    universe_source: str | None = None,
) -> tuple[list[PlannedOrder], list[dict[str, Any]]]:
    """Per trade date: 14:25 snapshots + prior-session features → 14:30 orders."""

    names = {
        str(row["symbol"]): str(row["name"])
        for row in database.fetch_all("SELECT symbol,name FROM stock_basic")
    }
    all_orders: list[PlannedOrder] = []
    audits: list[dict[str, Any]] = []
    for trade_date in trade_dates:
        day_points = [point for point in points if point.trade_date == trade_date]
        if not day_points:
            raise BacktestCapabilityError(
                f"ENTRY_DECISION_NO_MINUTE_POINTS:{trade_date.isoformat()}"
            )
        snapshots = build_snapshots_from_decision_bars(
            day_points, trade_date=trade_date, names=names
        )
        symbols = snapshots["symbol"].astype(str).tolist()
        # Features use completed prior sessions only (no same-day look-ahead).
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
            trading_rules=trading_rules or strategy_config.get("trading_rules"),
        )
        decision = decide_tail_limit_orders(
            trade_date=trade_date,
            snapshots=snapshots,
            features=features,
            strategy_config=strategy_config,
            initial_cash=initial_cash,
            regime=regime,
            strategy_id=strategy_id,
            database=database,
            enforce_universe_pit=enforce_universe_pit,
            universe_source=universe_source,
            as_of=decision_clock(trade_date),
        )
        all_orders.extend(decision.orders)
        audits.append(
            {
                "trade_date": trade_date.isoformat(),
                "decision_time": decision.decision_time.isoformat(),
                "submit_time": decision.submit_time.isoformat(),
                "candidate_count": len(decision.candidates),
                "order_count": len(decision.orders),
                "symbols": [item.symbol for item in decision.orders],
                "reason_codes": list(decision.reason_codes),
                "universe_pit_enforced": enforce_universe_pit,
            }
        )
    return all_orders, audits
