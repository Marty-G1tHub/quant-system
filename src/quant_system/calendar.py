from __future__ import annotations

from datetime import date, timedelta

from quant_system.clock import today
from quant_system.database import Database


def is_trade_day(database: Database, value: date) -> bool:
    row = database.fetch_one(
        "SELECT is_open FROM trade_calendar WHERE trade_date=?", (value.isoformat(),)
    )
    return bool(row and row["is_open"])


def previous_trade_day(database: Database, value: date) -> date | None:
    row = database.fetch_one(
        "SELECT trade_date FROM trade_calendar WHERE trade_date<? AND is_open=1 ORDER BY trade_date DESC LIMIT 1",
        (value.isoformat(),),
    )
    return date.fromisoformat(row["trade_date"]) if row else None


def bootstrap_window() -> tuple[date, date]:
    current = today()
    return current - timedelta(days=365 * 2), current + timedelta(days=365)
