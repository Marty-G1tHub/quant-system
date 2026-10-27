"""Historical point-in-time universe backfill from free BaoStock sources.

Selected free sources (accurate for membership + day-level ST/halt):
1. BaoStock ``query_stock_basic`` — list/delist including delisted codes
   (membership reconstruction; better than current-active-only snapshot).
2. BaoStock daily K ``isST`` + ``tradestatus`` — same-day ST and suspension.

Not claimed:
- Full elimination of all survivorship bias (sector history still limited).
- Index constituent history (use CSI official products if needed later).
- Multi-day reverse-fill from today's stock_basic alone (forbidden).

Network is allowed only in the data job; INTRADAY replay stays offline.
"""

from __future__ import annotations

import json
from datetime import date, datetime, time
from typing import Any
from zoneinfo import ZoneInfo

from quant_system.clock import iso_now, now
from quant_system.data.universe_pit import (
    UniverseReasonCode,
    forbid_current_basic_backfill,
    record_hash,
)
from quant_system.database import Database
from quant_system.exceptions import DataQualityError
from quant_system.strategy.trading_rules import price_limit_rule

TZ = ZoneInfo("Asia/Shanghai")
SOURCE_BAOSTOCK_MEMBERSHIP_STATUS = "baostock_membership_status_v1"
# Historical reconstruction usable at TailLimit prep (before 14:25 decision).
# Same-day BaoStock isST/tradestatus is an approximation (true EOD leak risk noted in report).
RECONSTRUCTED_AVAILABLE_AT = time(14, 20)


def write_historical_universe_days(
    database: Database,
    *,
    trade_dates: list[date],
    membership_rows: list[dict[str, Any]],
    daily_status: dict[tuple[str, str], dict[str, Any]] | None = None,
    trading_rules: dict[str, Any] | None = None,
    source: str = SOURCE_BAOSTOCK_MEMBERSHIP_STATUS,
    fetched_at: datetime | None = None,
    require_daily_status: bool = False,
) -> dict[str, Any]:
    """Write multi-day universe_daily from prebuilt membership + optional day flags.

    ``membership_rows`` items need: symbol, name, list_date, delist_date (optional).
    ``daily_status`` keys are (symbol, trade_date_iso) → {is_st, is_suspended}.
    """

    if not trade_dates:
        raise DataQualityError("trade_dates 为空")
    gate = forbid_current_basic_backfill(
        source=source,
        trade_dates=trade_dates,
        used_current_stock_basic_snapshot=False,
    )
    if not gate.allowed:
        raise DataQualityError(",".join(gate.reason_codes))
    if source.lower() in {"stock_basic_current", "current", "observed_asof_local"}:
        raise DataQualityError(
            f"{UniverseReasonCode.BACKFILL_FROM_CURRENT_FORBIDDEN.value}:"
            "历史回填不得使用 observed/current 源名"
        )

    job_fetched_at = fetched_at or now()
    created_at = iso_now()
    status_map = daily_status or {}
    insert_rows: list[tuple[Any, ...]] = []
    days_written = 0
    unknown_st = 0
    unknown_halt = 0

    for trade_date in sorted(set(trade_dates)):
        trade_date_text = trade_date.isoformat()
        # Usable at 14:20 prep / 14:25 decision — not backfill wall-clock.
        day_available_at = datetime.combine(
            trade_date, RECONSTRUCTED_AVAILABLE_AT, tzinfo=TZ
        )
        day_count = 0
        for item in membership_rows:
            symbol = str(item["symbol"])
            name = str(item.get("name") or "")
            list_date = _date_or_none(item.get("list_date"))
            delist_date = _date_or_none(item.get("delist_date"))
            is_listed = 1
            if list_date is not None and list_date > trade_date:
                is_listed = 0
            if delist_date is not None and delist_date <= trade_date:
                is_listed = 0
            if is_listed == 0 and not bool(item.get("include_unlisted", False)):
                # Only write listed/tradable universe members for the day.
                continue

            key = (symbol, trade_date_text)
            day_flags = status_map.get(key)
            if day_flags is None:
                if require_daily_status:
                    raise DataQualityError(
                        f"{UniverseReasonCode.HISTORICAL_ST_UNKNOWN.value}:"
                        f"{symbol}:{trade_date_text}"
                    )
                is_st = 0
                is_suspended = 0
                st_known = 0
                halt_known = 0
                unknown_st += 1
                unknown_halt += 1
            else:
                is_st = int(day_flags.get("is_st") or 0)
                is_suspended = int(day_flags.get("is_suspended") or 0)
                st_known = 1
                halt_known = 1

            listing_days = None
            if list_date is not None and list_date <= trade_date:
                listing_days = max(1, (trade_date - list_date).days)
            rule = price_limit_rule(
                symbol, name, trade_date, list_date, listing_days, trading_rules
            )
            board = _board(symbol)
            reason_codes: list[str] = []
            if st_known == 0:
                reason_codes.append(UniverseReasonCode.HISTORICAL_ST_UNKNOWN.value)
            if halt_known == 0:
                reason_codes.append(UniverseReasonCode.HISTORICAL_HALT_UNKNOWN.value)
            payload = {
                "trade_date": trade_date_text,
                "symbol": symbol,
                "is_listed": is_listed,
                "is_tradable": 1 if is_listed and not is_suspended else 0,
                "is_st": is_st,
                "is_suspended": is_suspended,
                "st_known": st_known,
                "halt_known": halt_known,
                "board": board,
                "list_date": list_date.isoformat() if list_date else None,
                "delist_date": delist_date.isoformat() if delist_date else None,
                "limit_rule_version": rule.name,
                "source": source,
                "effective_at": day_available_at.isoformat(timespec="seconds"),
                "fetched_at": day_available_at.isoformat(timespec="seconds"),
            }
            insert_rows.append(
                (
                    trade_date_text,
                    symbol,
                    is_listed,
                    1 if is_listed and not is_suspended else 0,
                    is_st,
                    is_suspended,
                    st_known,
                    halt_known,
                    board,
                    list_date.isoformat() if list_date else None,
                    delist_date.isoformat() if delist_date else None,
                    rule.name,
                    source,
                    day_available_at.isoformat(timespec="seconds"),
                    day_available_at.isoformat(timespec="seconds"),
                    record_hash(payload),
                    json.dumps(reason_codes, ensure_ascii=False),
                    created_at,
                )
            )
            day_count += 1
        if day_count:
            days_written += 1

    if insert_rows:
        database.executemany(
            "INSERT INTO universe_daily("
            "trade_date,symbol,is_listed,is_tradable,is_st,is_suspended,st_known,halt_known,"
            "board,list_date,delist_date,limit_rule_version,source,effective_at,fetched_at,"
            "record_hash,reason_codes_json,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(trade_date,symbol,source) DO UPDATE SET "
            "is_listed=excluded.is_listed,is_tradable=excluded.is_tradable,is_st=excluded.is_st,"
            "is_suspended=excluded.is_suspended,st_known=excluded.st_known,"
            "halt_known=excluded.halt_known,board=excluded.board,list_date=excluded.list_date,"
            "delist_date=excluded.delist_date,limit_rule_version=excluded.limit_rule_version,"
            "effective_at=excluded.effective_at,fetched_at=excluded.fetched_at,"
            "record_hash=excluded.record_hash,reason_codes_json=excluded.reason_codes_json,"
            "created_at=excluded.created_at",
            insert_rows,
        )

    return {
        "source": source,
        "trade_dates": [d.isoformat() for d in sorted(set(trade_dates))],
        "days_with_rows": days_written,
        "universe_rows": len(insert_rows),
        "unknown_st_rows": unknown_st,
        "unknown_halt_rows": unknown_halt,
        "require_daily_status": require_daily_status,
        "survivorship_bias": unknown_st > 0 or unknown_halt > 0,
        "note": (
            "BaoStock 上市/退市边界 + 可选日线 isST/tradestatus；"
            "fetched_at=当日 14:20 重建可用时刻（供 14:25 决策；非回填墙钟）；"
            "同日 isST/tradestatus 为近似，存在轻度日终信息泄漏风险；"
            "无日线状态时 st_known/halt_known=0；非全市场指数成分历史。"
        ),
        "job_wall_time": job_fetched_at.isoformat(timespec="seconds"),
        "fetched_at_semantics": "trade_date_1420_reconstructed",
        "st_halt_same_day_approximation": True,
    }


def membership_from_stock_basic_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalize stock_basic-like rows for historical membership (includes delisted)."""

    result: list[dict[str, Any]] = []
    for row in rows:
        symbol = str(row.get("symbol") or "").strip()
        if not symbol:
            continue
        security_type = str(row.get("security_type") or "stock").lower()
        if security_type not in {"", "stock", "1", "none"}:
            continue
        result.append(
            {
                "symbol": symbol,
                "name": str(row.get("name") or ""),
                "list_date": row.get("list_date"),
                "delist_date": row.get("delist_date"),
            }
        )
    return result


def load_membership_from_local_basic(database: Database) -> list[dict[str, Any]]:
    rows = database.fetch_all(
        "SELECT symbol,name,list_date,delist_date,security_type,status FROM stock_basic"
    )
    return membership_from_stock_basic_rows([dict(row) for row in rows])


def filter_membership_for_window(
    membership_rows: list[dict[str, Any]],
    *,
    start: date,
    end: date,
) -> list[dict[str, Any]]:
    """Keep symbols that could be listed on any day in [start, end]."""

    kept: list[dict[str, Any]] = []
    for row in membership_rows:
        list_date = _date_or_none(row.get("list_date"))
        delist_date = _date_or_none(row.get("delist_date"))
        if list_date is not None and list_date > end:
            continue
        if delist_date is not None and delist_date <= start:
            continue
        kept.append(row)
    return kept


def symbols_already_complete(
    database: Database,
    *,
    symbols: list[str],
    trade_dates: list[date],
    source: str = SOURCE_BAOSTOCK_MEMBERSHIP_STATUS,
) -> set[str]:
    """Symbols with st_known=1 and halt_known=1 on every open day they should be listed.

    Conservative resume helper: requires a full known-status row count equal to
    trade_dates length for that symbol (slightly strict for late IPOs / early delists).
    """

    if not symbols or not trade_dates:
        return set()
    placeholders = ",".join("?" for _ in symbols)
    start = min(trade_dates).isoformat()
    end = max(trade_dates).isoformat()
    rows = database.fetch_all(
        f"SELECT symbol, COUNT(*) AS n FROM universe_daily "
        f"WHERE source=? AND trade_date>=? AND trade_date<=? "
        f"AND st_known=1 AND halt_known=1 AND symbol IN ({placeholders}) "
        f"GROUP BY symbol",
        (source, start, end, *symbols),
    )
    need = len(trade_dates)
    return {str(row["symbol"]) for row in rows if int(row["n"]) >= need}


def _board(symbol: str) -> str:
    if symbol.startswith(("4", "8", "92")):
        return "BSE"
    if symbol.startswith("688"):
        return "STAR"
    if symbol.startswith(("300", "301")):
        return "CHINEXT"
    return "MAIN"


def _date_or_none(value: Any) -> date | None:
    if value is None or value == "" or str(value).lower() in {"nat", "none", "null"}:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None
