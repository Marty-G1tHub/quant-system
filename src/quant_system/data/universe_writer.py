"""Write *observed* point-in-time universe rows for a single trade date.

This is forward accumulation only:
- One call writes at most one ``trade_date``.
- Rows are tagged with observation time and source.
- Never expands a single stock_basic snapshot across many historical dates.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any

from quant_system.clock import iso_now, now
from quant_system.data.universe_pit import (
    UniverseReasonCode,
    forbid_current_basic_backfill,
    record_hash,
)
from quant_system.database import Database
from quant_system.exceptions import DataQualityError
from quant_system.strategy.trading_rules import price_limit_rule


def write_observed_universe_day(
    database: Database,
    *,
    trade_date: date,
    observation_time: datetime | None = None,
    trading_rules: dict[str, Any] | None = None,
    source: str = "observed_asof_local",
    allow_multi_date_backfill: bool = False,
) -> dict[str, Any]:
    """Snapshot local tables as the PIT view for ``trade_date`` only.

    Uses ``stock_basic`` + same-day snapshots for suspension hints. ST/halt known
    flags reflect *observation of this day*, not reconstructed history.
    """

    if allow_multi_date_backfill:
        raise DataQualityError(
            f"{UniverseReasonCode.BACKFILL_FROM_CURRENT_FORBIDDEN.value}:"
            "write_observed_universe_day 禁止多日倒填开关"
        )
    gate = forbid_current_basic_backfill(
        source=source,
        trade_dates=[trade_date],
        used_current_stock_basic_snapshot=False,
    )
    if not gate.allowed:
        raise DataQualityError(",".join(gate.reason_codes))

    observed_at = observation_time or now()
    created_at = iso_now()
    trade_date_text = trade_date.isoformat()
    basics = database.fetch_all(
        "SELECT symbol,name,list_date,delist_date,status,is_st,data_source,fetched_at "
        "FROM stock_basic WHERE security_type IS NULL OR security_type='stock' "
        "OR security_type='' OR security_type='1'"
    )
    if not basics:
        # Fallback: any row if security_type filter too strict on legacy data
        basics = database.fetch_all(
            "SELECT symbol,name,list_date,delist_date,status,is_st,data_source,fetched_at "
            "FROM stock_basic"
        )
    if not basics:
        raise DataQualityError("stock_basic 为空，无法写入当日 universe_daily")

    suspend_rows = database.fetch_all(
        "SELECT symbol,is_suspended FROM intraday_snapshots "
        "WHERE trade_date=? AND id IN ("
        "SELECT MAX(id) FROM intraday_snapshots WHERE trade_date=? GROUP BY symbol"
        ")",
        (trade_date_text, trade_date_text),
    )
    suspend_map = {str(row["symbol"]): int(row["is_suspended"] or 0) for row in suspend_rows}

    universe_rows: list[tuple[Any, ...]] = []
    for item in basics:
        symbol = str(item["symbol"])
        name = str(item.get("name") or "")
        list_date = _date_or_none(item.get("list_date"))
        delist_date = _date_or_none(item.get("delist_date"))
        status = str(item.get("status") or "").lower()
        is_listed = 1 if status == "active" else 0
        if list_date is not None and list_date > trade_date:
            is_listed = 0
        if delist_date is not None and delist_date <= trade_date:
            is_listed = 0
        halt_known = 1 if symbol in suspend_map else 0
        is_suspended = suspend_map.get(symbol, 0)
        is_st = int(item.get("is_st") or 0)
        # Observed on this day only — do not claim multi-year ST history.
        st_known = 1
        listing_days = None
        if list_date is not None and list_date <= trade_date:
            listing_days = max(1, (trade_date - list_date).days)
        rule = price_limit_rule(
            symbol,
            name,
            trade_date,
            list_date,
            listing_days,
            trading_rules,
        )
        board = _board(symbol)
        reason_codes: list[str] = []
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
            "effective_at": observed_at.isoformat(timespec="seconds"),
            "fetched_at": observed_at.isoformat(timespec="seconds"),
        }
        universe_rows.append(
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
                observed_at.isoformat(timespec="seconds"),
                observed_at.isoformat(timespec="seconds"),
                record_hash(payload),
                json.dumps(reason_codes, ensure_ascii=False),
                created_at,
            )
        )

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
        universe_rows,
    )

    sector_count = _write_sector_membership_asof(
        database,
        trade_date=trade_date,
        observed_at=observed_at,
        source=source,
        created_at=created_at,
    )
    action_count = _write_prev_close_bases(
        database,
        trade_date=trade_date,
        observed_at=observed_at,
        source=source,
        created_at=created_at,
    )
    return {
        "trade_date": trade_date_text,
        "universe_rows": len(universe_rows),
        "sector_membership_rows": sector_count,
        "corporate_action_rows": action_count,
        "source": source,
        "observed_at": observed_at.isoformat(timespec="seconds"),
        "survivorship_bias": True,
        "note": "仅写入观察日快照，不消除历史幸存者偏差",
    }


def _write_sector_membership_asof(
    database: Database,
    *,
    trade_date: date,
    observed_at: datetime,
    source: str,
    created_at: str,
) -> int:
    """Append sector membership effective_from=trade_date when mapping is known as-of today."""

    mappings = database.fetch_all(
        "SELECT symbol,sector_code,effective_date,data_source,fetched_at "
        "FROM stock_sector_mapping WHERE effective_date<=?",
        (trade_date.isoformat(),),
    )
    if not mappings:
        return 0
    # latest mapping per symbol as of trade_date
    latest: dict[str, dict[str, Any]] = {}
    for row in mappings:
        symbol = str(row["symbol"])
        previous = latest.get(symbol)
        if previous is None or str(row["effective_date"]) >= str(previous["effective_date"]):
            latest[symbol] = dict(row)
    rows: list[tuple[Any, ...]] = []
    for symbol, row in latest.items():
        sector_id = str(row["sector_code"])
        payload = {
            "symbol": symbol,
            "sector_id": sector_id,
            "effective_from": trade_date.isoformat(),
            "source": source,
        }
        rows.append(
            (
                symbol,
                sector_id,
                None,
                trade_date.isoformat(),
                None,
                source,
                observed_at.isoformat(timespec="seconds"),
                record_hash(payload),
                "[]",
                created_at,
            )
        )
    database.executemany(
        "INSERT INTO sector_membership_history("
        "symbol,sector_id,sector_name,effective_from,effective_to,source,fetched_at,"
        "record_hash,reason_codes_json,created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(symbol,sector_id,effective_from,source) DO UPDATE SET "
        "fetched_at=excluded.fetched_at,record_hash=excluded.record_hash,"
        "created_at=excluded.created_at",
        rows,
    )
    return len(rows)


def _write_prev_close_bases(
    database: Database,
    *,
    trade_date: date,
    observed_at: datetime,
    source: str,
    created_at: str,
) -> int:
    """Record raw previous-close bases from same-day snapshots when available."""

    snaps = database.fetch_all(
        "SELECT symbol,prev_close FROM intraday_snapshots "
        "WHERE trade_date=? AND id IN ("
        "SELECT MAX(id) FROM intraday_snapshots WHERE trade_date=? GROUP BY symbol"
        ") AND prev_close IS NOT NULL AND prev_close>0",
        (trade_date.isoformat(), trade_date.isoformat()),
    )
    if not snaps:
        return 0
    rows: list[tuple[Any, ...]] = []
    for row in snaps:
        symbol = str(row["symbol"])
        prev_close = float(row["prev_close"])
        payload = {
            "symbol": symbol,
            "effective_date": trade_date.isoformat(),
            "action_type": "PREV_CLOSE_BASE",
            "raw_prev_close": prev_close,
            "source": source,
        }
        rows.append(
            (
                symbol,
                trade_date.isoformat(),
                "PREV_CLOSE_BASE",
                prev_close,
                None,
                source,
                observed_at.isoformat(timespec="seconds"),
                record_hash(payload),
                "[]",
                created_at,
            )
        )
    database.executemany(
        "INSERT INTO corporate_action_bases("
        "symbol,effective_date,action_type,raw_prev_close,adjustment_factor,source,"
        "fetched_at,record_hash,reason_codes_json,created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(symbol,effective_date,action_type,source) DO UPDATE SET "
        "raw_prev_close=excluded.raw_prev_close,fetched_at=excluded.fetched_at,"
        "record_hash=excluded.record_hash,created_at=excluded.created_at",
        rows,
    )
    return len(rows)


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
