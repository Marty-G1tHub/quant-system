"""Point-in-time universe contract helpers (P1-4).

Tables: universe_daily, corporate_action_bases, sector_membership_history.
Filling tables with true historical data is a separate data task; this module
enforces access rules so current stock_basic cannot silently backfill history.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from typing import Any

from quant_system.database import Database


class UniverseReasonCode(StrEnum):
    UNIVERSE_NOT_POINT_IN_TIME = "UNIVERSE_NOT_POINT_IN_TIME"
    HISTORICAL_ST_UNKNOWN = "HISTORICAL_ST_UNKNOWN"
    HISTORICAL_HALT_UNKNOWN = "HISTORICAL_HALT_UNKNOWN"
    HISTORICAL_BOARD_UNKNOWN = "HISTORICAL_BOARD_UNKNOWN"
    CORPORATE_ACTION_BASE_MISSING = "CORPORATE_ACTION_BASE_MISSING"
    UNIVERSE_COVERAGE_INSUFFICIENT = "UNIVERSE_COVERAGE_INSUFFICIENT"
    UNIVERSE_FETCHED_AFTER_ASOF = "UNIVERSE_FETCHED_AFTER_ASOF"
    SYMBOL_NOT_LISTED_ON_DATE = "SYMBOL_NOT_LISTED_ON_DATE"
    SYMBOL_DELISTED_ON_DATE = "SYMBOL_DELISTED_ON_DATE"
    UNIVERSE_ROW_MISSING = "UNIVERSE_ROW_MISSING"
    BACKFILL_FROM_CURRENT_FORBIDDEN = "BACKFILL_FROM_CURRENT_FORBIDDEN"
    SYMBOL_ST_BLOCKED = "SYMBOL_ST_BLOCKED"
    SYMBOL_SUSPENDED_BLOCKED = "SYMBOL_SUSPENDED_BLOCKED"
    SYMBOL_NOT_TRADABLE = "SYMBOL_NOT_TRADABLE"
    UNIVERSE_DAY_EMPTY = "UNIVERSE_DAY_EMPTY"


@dataclass(frozen=True)
class UniverseAccessResult:
    allowed: bool
    reason_codes: tuple[str, ...]
    row: dict[str, Any] | None = None


def record_hash(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def forbid_current_basic_backfill(
    *,
    source: str,
    trade_dates: list[date],
    used_current_stock_basic_snapshot: bool,
) -> UniverseAccessResult:
    """Reject using today's stock_basic as the sole history for many dates."""

    if used_current_stock_basic_snapshot and len(trade_dates) > 1:
        return UniverseAccessResult(
            False,
            (UniverseReasonCode.BACKFILL_FROM_CURRENT_FORBIDDEN.value,),
        )
    if used_current_stock_basic_snapshot and source.lower() in {"stock_basic_current", "current"}:
        return UniverseAccessResult(
            False,
            (UniverseReasonCode.UNIVERSE_NOT_POINT_IN_TIME.value,),
        )
    return UniverseAccessResult(True, ())


def evaluate_universe_row(
    row: dict[str, Any] | None,
    *,
    trade_date: date,
    as_of: datetime,
    require_st_known: bool = True,
    require_halt_known: bool = True,
) -> UniverseAccessResult:
    """Decide whether a PIT row is usable at as_of for trade_date."""

    if row is None:
        return UniverseAccessResult(
            False,
            (UniverseReasonCode.UNIVERSE_ROW_MISSING.value,),
        )
    reasons: list[str] = []
    fetched_at = _parse_dt(row.get("fetched_at"))
    if fetched_at is not None and fetched_at > as_of:
        reasons.append(UniverseReasonCode.UNIVERSE_FETCHED_AFTER_ASOF.value)
    if int(row.get("is_listed") or 0) != 1:
        reasons.append(UniverseReasonCode.SYMBOL_NOT_LISTED_ON_DATE.value)
    delist = row.get("delist_date")
    if delist:
        try:
            if date.fromisoformat(str(delist)[:10]) <= trade_date:
                reasons.append(UniverseReasonCode.SYMBOL_DELISTED_ON_DATE.value)
        except ValueError:
            reasons.append(UniverseReasonCode.UNIVERSE_NOT_POINT_IN_TIME.value)
    list_date = row.get("list_date")
    if list_date:
        try:
            if date.fromisoformat(str(list_date)[:10]) > trade_date:
                reasons.append(UniverseReasonCode.SYMBOL_NOT_LISTED_ON_DATE.value)
        except ValueError:
            reasons.append(UniverseReasonCode.UNIVERSE_NOT_POINT_IN_TIME.value)
    st_known_raw = row.get("st_known")
    st_known_flag = 1 if st_known_raw is None else int(st_known_raw)
    if require_st_known and st_known_flag != 1:
        reasons.append(UniverseReasonCode.HISTORICAL_ST_UNKNOWN.value)
    halt_known_raw = row.get("halt_known")
    halt_known_flag = 1 if halt_known_raw is None else int(halt_known_raw)
    if require_halt_known and halt_known_flag != 1:
        reasons.append(UniverseReasonCode.HISTORICAL_HALT_UNKNOWN.value)
    board = str(row.get("board") or "").strip()
    if not board or board.upper() == "UNKNOWN":
        reasons.append(UniverseReasonCode.HISTORICAL_BOARD_UNKNOWN.value)
    if reasons:
        return UniverseAccessResult(False, tuple(reasons), dict(row))
    return UniverseAccessResult(True, (), dict(row))


def load_universe_row(
    database: Database,
    *,
    trade_date: date,
    symbol: str,
    as_of: datetime,
    source: str | None = None,
) -> UniverseAccessResult:
    # Load candidate row first; evaluate_universe_row enforces fetched_at <= as_of
    # so late-fetched history is rejected with an explicit reason, not silent miss.
    if source:
        row = database.fetch_one(
            "SELECT * FROM universe_daily WHERE trade_date=? AND symbol=? AND source=? "
            "ORDER BY fetched_at DESC LIMIT 1",
            (trade_date.isoformat(), symbol, source),
        )
    else:
        row = database.fetch_one(
            "SELECT * FROM universe_daily WHERE trade_date=? AND symbol=? "
            "ORDER BY fetched_at DESC LIMIT 1",
            (trade_date.isoformat(), symbol),
        )
    return evaluate_universe_row(row, trade_date=trade_date, as_of=as_of)


def coverage_gate(
    *,
    expected_symbols: int,
    resolved_symbols: int,
    minimum_ratio: float = 0.99,
) -> UniverseAccessResult:
    if expected_symbols <= 0:
        return UniverseAccessResult(
            False,
            (UniverseReasonCode.UNIVERSE_COVERAGE_INSUFFICIENT.value,),
        )
    ratio = resolved_symbols / expected_symbols
    if ratio < minimum_ratio:
        return UniverseAccessResult(
            False,
            (UniverseReasonCode.UNIVERSE_COVERAGE_INSUFFICIENT.value,),
        )
    return UniverseAccessResult(True, ())


@dataclass(frozen=True)
class UniverseFilterResult:
    """Outcome of filtering TailLimit candidates through universe_daily."""

    allowed_symbols: tuple[str, ...]
    rejections: tuple[dict[str, Any], ...]
    day_row_count: int
    gate_active: bool


def count_universe_day_rows(
    database: Database,
    *,
    trade_date: date,
    source: str | None = None,
) -> int:
    if source:
        row = database.fetch_one(
            "SELECT COUNT(*) AS n FROM universe_daily WHERE trade_date=? AND source=?",
            (trade_date.isoformat(), source),
        )
    else:
        row = database.fetch_one(
            "SELECT COUNT(*) AS n FROM universe_daily WHERE trade_date=?",
            (trade_date.isoformat(),),
        )
    return int(row["n"] if row else 0)


def filter_symbols_for_tail_limit(
    database: Database,
    symbols: list[str] | tuple[str, ...],
    *,
    trade_date: date,
    as_of: datetime,
    source: str | None = None,
    require_st_known: bool = True,
    require_halt_known: bool = True,
    block_st: bool = True,
    block_suspended: bool = True,
) -> UniverseFilterResult:
    """Keep only symbols that pass universe_daily access + tradable/ST/halt rules.

    Used as TailLimit candidate pre-filter. Does not invent rows when missing.
    """

    day_count = count_universe_day_rows(database, trade_date=trade_date, source=source)
    allowed: list[str] = []
    rejections: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in symbols:
        symbol = str(raw).strip()
        if not symbol or symbol in seen:
            continue
        seen.add(symbol)
        access = load_universe_row(
            database,
            trade_date=trade_date,
            symbol=symbol,
            as_of=as_of,
            source=source,
        )
        # Re-evaluate with explicit known-flag requirements (load uses defaults).
        if access.row is not None:
            access = evaluate_universe_row(
                access.row,
                trade_date=trade_date,
                as_of=as_of,
                require_st_known=require_st_known,
                require_halt_known=require_halt_known,
            )
        if not access.allowed:
            rejections.append(
                {
                    "symbol": symbol,
                    "reason_codes": list(access.reason_codes),
                }
            )
            continue
        row = access.row or {}
        extra: list[str] = []
        if block_st and int(row.get("is_st") or 0) == 1:
            extra.append(UniverseReasonCode.SYMBOL_ST_BLOCKED.value)
        if block_suspended and int(row.get("is_suspended") or 0) == 1:
            extra.append(UniverseReasonCode.SYMBOL_SUSPENDED_BLOCKED.value)
        if int(row.get("is_tradable") or 0) != 1:
            extra.append(UniverseReasonCode.SYMBOL_NOT_TRADABLE.value)
        if int(row.get("is_listed") or 0) != 1:
            extra.append(UniverseReasonCode.SYMBOL_NOT_LISTED_ON_DATE.value)
        if extra:
            rejections.append({"symbol": symbol, "reason_codes": extra})
            continue
        allowed.append(symbol)
    return UniverseFilterResult(
        tuple(allowed),
        tuple(rejections),
        day_count,
        gate_active=day_count > 0,
    )


def _parse_dt(value: Any) -> datetime | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
