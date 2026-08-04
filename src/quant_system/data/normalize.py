from __future__ import annotations

from datetime import datetime
from typing import Any

import pandas as pd

from quant_system.clock import iso_now
from quant_system.exceptions import DataQualityError


def normalize_symbol(value: Any) -> str:
    text = str(value).upper().replace("SH", "").replace("SZ", "").replace("BJ", "")
    text = text.replace(".", "")
    digits = "".join(item for item in text if item.isdigit())
    if not digits:
        raise DataQualityError(f"非法股票代码: {value}")
    if len(digits) < 6:
        digits = digits.zfill(6)
    if len(digits) != 6:
        raise DataQualityError(f"非法股票代码: {value}")
    return digits


def exchange_of(symbol: str) -> str:
    code = normalize_symbol(symbol)
    if code.startswith(("6", "9")):
        return "SH"
    if code.startswith(("8", "4")) or code.startswith("92"):
        return "BJ"
    return "SZ"


def baostock_code(symbol: str) -> str:
    code = normalize_symbol(symbol)
    return f"{exchange_of(code).lower()}.{code}"


def add_metadata(frame: pd.DataFrame, source: str) -> pd.DataFrame:
    value = frame.copy()
    value["data_source"] = source
    value["fetched_at"] = iso_now()
    return value


def require_columns(frame: pd.DataFrame, columns: set[str], context: str) -> None:
    missing = columns.difference(frame.columns)
    if missing:
        raise DataQualityError(
            f"{context} 字段变化，缺少: {sorted(missing)}；实际: {list(frame.columns)}"
        )
    if frame.empty:
        raise DataQualityError(f"{context} 返回空数据")


def numeric(frame: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    value = frame.copy()
    for column in columns:
        if column in value:
            value[column] = pd.to_numeric(value[column], errors="coerce")
    return value


def parse_event_time(value: Any) -> str:
    parsed = pd.to_datetime(value, errors="coerce")
    if pd.isna(parsed):
        raise DataQualityError(f"无法解析源端事件时间: {value!r}")
    return datetime.fromtimestamp(parsed.timestamp()).astimezone().isoformat(timespec="seconds")
