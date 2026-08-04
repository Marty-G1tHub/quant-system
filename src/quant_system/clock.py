from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

from quant_system.constants import TIMEZONE


def now() -> datetime:
    """返回带 Asia/Shanghai 时区的当前时间。"""
    return datetime.now(ZoneInfo(TIMEZONE))


def today() -> date:
    return now().date()


def iso_now() -> str:
    return now().isoformat(timespec="seconds")


def parse_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=ZoneInfo(TIMEZONE))
