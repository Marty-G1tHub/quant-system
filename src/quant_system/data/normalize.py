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


# ---------------------------------------------------------------------------
# 成交量单位归一（统一为“股”）
# ---------------------------------------------------------------------------
# 各数据源的成交量单位并不一致：BaoStock 为“股”；AKShare 东财接口实际为“手”；
# 腾讯 qt.gtimg.cn 对主板/创业板返回“手”，但对科创板（688/689）返回“股”。
# 单位混用会让 volume_ma5/volume_ratio 等特征、以及回测里的成交量参与率上限偏差 100 倍。
# 这里用 “成交额 ÷ (成交量 × 价格)” 自校准：约等于 100 说明单位是手，约等于 1 说明是股。

LOT_SIZE = 100
_LOT_RATIO_RANGE = (50.0, 200.0)
_SHARE_RATIO_RANGE = (0.5, 2.0)


def _is_star_symbol(symbol: str) -> bool:
    return str(symbol).startswith(("688", "689"))


def volume_to_shares(
    volume: float | None,
    amount: float | None,
    price: float | None,
    symbol: str,
) -> float | None:
    """把一条行情的成交量换算成“股”。无法判断时按“板块默认单位”处理。"""

    if volume is None or pd.isna(volume):
        return None
    volume = float(volume)
    if volume <= 0:
        return volume
    if amount is not None and price is not None and not pd.isna(amount) and not pd.isna(price):
        amount_value, price_value = float(amount), float(price)
        if amount_value > 0 and price_value > 0:
            ratio = amount_value / (volume * price_value)
            if _LOT_RATIO_RANGE[0] <= ratio <= _LOT_RATIO_RANGE[1]:
                return volume * LOT_SIZE
            if _SHARE_RATIO_RANGE[0] <= ratio <= _SHARE_RATIO_RANGE[1]:
                return volume
    # 无法自校准（缺成交额或比值异常）：腾讯口径下科创板为股，其余为手
    return volume if _is_star_symbol(symbol) else volume * LOT_SIZE


def normalize_volume_to_shares(frame: pd.DataFrame, price_column: str = "close") -> pd.DataFrame:
    """逐行把 DataFrame 的 ``volume`` 统一成“股”，用 amount/price 自校准。

    仅在 amount 与价格有效且比值接近 100 时才放大；比值接近 1 的行原样保留，
    因此对已经是“股”的数据（BaoStock、科创板腾讯）是幂等的。无法判断的行保持原值，
    由数据质量门（``daily_volume_unit_mismatch``）单独报警，而不是静默猜测。
    """

    if frame.empty or not {"volume", "amount", price_column}.issubset(frame.columns):
        return frame
    result = frame.copy()
    volume = pd.to_numeric(result["volume"], errors="coerce")
    amount = pd.to_numeric(result["amount"], errors="coerce")
    price = pd.to_numeric(result[price_column], errors="coerce")
    valid = (volume > 0) & (amount > 0) & (price > 0)
    ratio = amount / (volume * price)
    is_lot = valid & ratio.between(*_LOT_RATIO_RANGE)
    result["volume"] = volume.where(~is_lot, volume * LOT_SIZE)
    return result


def volume_unit_mismatch_mask(frame: pd.DataFrame, price_column: str = "close") -> pd.Series:
    """返回“成交量×价格 与 成交额 既不像股也不像手”的行掩码（可疑数据）。"""

    if frame.empty or not {"volume", "amount", price_column}.issubset(frame.columns):
        return pd.Series(False, index=frame.index)
    volume = pd.to_numeric(frame["volume"], errors="coerce")
    amount = pd.to_numeric(frame["amount"], errors="coerce")
    price = pd.to_numeric(frame[price_column], errors="coerce")
    valid = (volume > 0) & (amount > 0) & (price > 0)
    ratio = amount / (volume * price)
    plausible = ratio.between(0.7, 1.4)
    return valid & ~plausible
