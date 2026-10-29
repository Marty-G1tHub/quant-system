"""ST 硬规则：ST、*ST、退市整理期一律视为 ST；状态未知按 ST 处理（fail-closed）。

规则（Marty 2026-10-29）：ST 股默认不碰、不交易（配置 ``exclude_st``，默认 true）。
- 名称含 ``ST``（含 ``*ST``、``SST``、``S*ST``）或含 ``退``（退市整理期）视为 ST；
- ``is_st`` 为真视为 ST；``is_st`` 缺失 / NaN，或 ``st_known`` 明确为 0 视为 UNKNOWN；
- 买入 / 新开仓 / 加仓：ST 与 UNKNOWN 都拒绝；
- 卖出：已有持仓变成 ST 后允许卖出，不受此规则限制。
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from datetime import date
from typing import Any, Literal

StStatus = Literal["ST", "NOT_ST", "UNKNOWN"]

ST_BLOCKED_REASON = "ST_BLOCKED"
ST_UNKNOWN_REASON = "ST_STATUS_UNKNOWN"


def _missing(value: Any) -> bool:
    if value is None:
        return True
    try:
        return bool(math.isnan(float(value)))
    except (TypeError, ValueError):
        return False


def name_marks_st(name: Any) -> bool:
    """名称是否显示 ST / *ST / 退市整理（"退"）。名称缺失返回 False（由其它字段决定）。"""

    if _missing(name):
        return False
    text = str(name).strip().upper().replace("＊", "*")
    return "ST" in text or "退" in text


def classify_st(
    name: Any = None,
    is_st: Any = None,
    st_known: Any = None,
    status: Any = None,
) -> StStatus:
    """把一只股票当日的 ST 状态归为 ST / NOT_ST / UNKNOWN。"""

    if name_marks_st(name):
        return "ST"
    if not _missing(status) and str(status).strip().lower() in {
        "delisting",
        "delisting_arrangement",
        "退市整理",
    }:
        return "ST"
    if not _missing(is_st):
        try:
            flagged = bool(int(float(is_st)))
        except (TypeError, ValueError):
            flagged = str(is_st).strip().lower() in {"true", "yes", "y", "st"}
        if flagged:
            return "ST"
    if not _missing(st_known):
        try:
            known = bool(int(float(st_known)))
        except (TypeError, ValueError):
            known = False
        if not known:
            return "UNKNOWN"
    if _missing(is_st):
        return "UNKNOWN"
    return "NOT_ST"


def classify_row(row: Mapping[str, Any]) -> StStatus:
    return classify_st(
        row.get("name"), row.get("is_st"), row.get("st_known"), row.get("st_status_hint")
    )


def entry_block_reason(status: StStatus, exclude_st: bool = True) -> str | None:
    """买入方向：返回拒绝原因码；允许返回 None。卖出方向不要调用本函数。"""

    if not exclude_st:
        return None
    if status == "ST":
        return ST_BLOCKED_REASON
    if status == "UNKNOWN":
        return ST_UNKNOWN_REASON
    return None


def lookup_st_status(
    fetch_one: Callable[[str, tuple[Any, ...]], Mapping[str, Any] | None],
    symbol: str,
    trade_date: date | str,
) -> tuple[StStatus, str]:
    """实盘 / Paper 下单前查询 ST 状态，返回 (状态, 依据)。

    依据优先级：当日 universe_daily（st_known=1）→ stock_basic 当前 is_st / 名称；都没有则 UNKNOWN。
    名称以 stock_basic 当前名称为准（下单日即当日，当前名称就是当日名称）。
    """

    day = trade_date.isoformat() if isinstance(trade_date, date) else str(trade_date)
    code = str(symbol).split(".")[0]
    basic = None
    try:
        basic = fetch_one(
            "SELECT name,is_st,status FROM stock_basic WHERE symbol=? OR symbol=? LIMIT 1",
            (symbol, code),
        )
    except Exception:  # noqa: BLE001 - 表缺失时按未知处理
        basic = None
    name = basic["name"] if basic else None
    if name_marks_st(name):
        return "ST", "stock_basic.name"
    universe = None
    try:
        universe = fetch_one(
            "SELECT is_st,st_known FROM universe_daily WHERE trade_date=? "
            "AND (symbol=? OR symbol=?) ORDER BY fetched_at DESC,id DESC LIMIT 1",
            (day, symbol, code),
        )
    except Exception:  # noqa: BLE001
        universe = None
    if universe is not None:
        status = classify_st(name, universe["is_st"], universe["st_known"])
        if status != "UNKNOWN":
            return status, "universe_daily"
    if basic is not None:
        status = classify_st(name, basic["is_st"], None, basic["status"])
        return status, "stock_basic"
    return "UNKNOWN", "missing"
