"""Bulk BaoStock daily ST/halt fetch with a single login session."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable
from datetime import date
from typing import Any

import pandas as pd

from quant_system.data.normalize import baostock_code, normalize_symbol
from quant_system.exceptions import DataProviderError


def fetch_daily_status_flags_bulk(
    symbols: Iterable[str],
    start: date,
    end: date,
    *,
    sleep_seconds: float = 0.05,
    on_progress: Callable[[int, int, str, str], None] | None = None,
) -> tuple[dict[tuple[str, str], dict[str, Any]], list[str]]:
    """Return {(symbol, trade_date_iso): {is_st, is_suspended}} for many symbols.

    One BaoStock login for the whole batch. Errors are collected per symbol.
    """

    try:
        import baostock as bs
    except ImportError as exc:
        raise DataProviderError(
            "未安装 BaoStock，请执行 pip install -r requirements.txt"
        ) from exc

    symbol_list = [str(item).strip() for item in symbols if str(item).strip()]
    total = len(symbol_list)
    daily_status: dict[tuple[str, str], dict[str, Any]] = {}
    errors: list[str] = []

    login = bs.login()
    if login.error_code != "0":
        raise DataProviderError(f"BaoStock 登录失败 {login.error_code}: {login.error_msg}")
    try:
        for index, symbol in enumerate(symbol_list, start=1):
            try:
                provider_code = baostock_code(symbol)
                result = bs.query_history_k_data_plus(
                    provider_code,
                    "date,code,isST,tradestatus",
                    start_date=start.isoformat(),
                    end_date=end.isoformat(),
                    frequency="d",
                    adjustflag="3",
                )
                rows: list[list[str]] = []
                while result.error_code == "0" and result.next():
                    rows.append(result.get_row_data())
                if result.error_code != "0":
                    errors.append(f"{symbol}:{result.error_code}:{result.error_msg}")
                    if on_progress:
                        on_progress(index, total, symbol, "error")
                    continue
                if not rows:
                    if on_progress:
                        on_progress(index, total, symbol, "empty")
                    continue
                frame = pd.DataFrame(rows, columns=result.fields)
                norm = normalize_symbol(symbol)
                for _, row in frame.iterrows():
                    day = str(row["date"])[:10]
                    is_st = int(float(row["isST"] or 0))
                    trade_status = int(float(row["tradestatus"] if row["tradestatus"] != "" else 1))
                    daily_status[(norm, day)] = {
                        "is_st": is_st,
                        "is_suspended": 1 if trade_status == 0 else 0,
                    }
                if on_progress:
                    on_progress(index, total, symbol, "ok")
            except Exception as exc:  # noqa: BLE001 — continue batch
                errors.append(f"{symbol}:{type(exc).__name__}:{exc}")
                if on_progress:
                    on_progress(index, total, symbol, "exception")
            if sleep_seconds > 0:
                time.sleep(sleep_seconds)
    finally:
        bs.logout()
    return daily_status, errors
