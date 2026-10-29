"""DAILY_PROXY 回测的时点（PIT）股票池过滤。

每个信号日只允许当日 universe_daily 中“已上市、非停牌、ST/停牌状态已知”的股票进入选股；
退市股在退市前的交易日照常参与（输入 bars 需包含退市股，主库 daily_bars 即包含）。
状态未知一律排除并计数（fail-closed，不猜测）。ST 硬规则见 quant_system.strategy.st_rule。
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import pandas as pd

from quant_system.strategy.st_rule import name_marks_st

REASON_ROW_MISSING = "PIT_ROW_MISSING"
REASON_NOT_LISTED = "PIT_NOT_LISTED"
REASON_HALT_UNKNOWN = "PIT_HALT_UNKNOWN"
REASON_ST_UNKNOWN = "PIT_ST_UNKNOWN"
REASON_SUSPENDED = "PIT_SUSPENDED"
REASON_ST = "PIT_ST"
UNKNOWN_REASONS = frozenset({REASON_ROW_MISSING, REASON_HALT_UNKNOWN, REASON_ST_UNKNOWN})

UNIVERSE_COLUMNS = (
    "trade_date",
    "symbol",
    "is_listed",
    "is_st",
    "is_suspended",
    "st_known",
    "halt_known",
    "delist_date",
)


def _code(symbol: Any) -> str:
    return str(symbol).split(".")[0]


def _flag(value: Any) -> int | None:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


@dataclass
class PitUniverse:
    """按交易日索引的 universe_daily 视图。"""

    by_day: dict[date, dict[str, dict[str, Any]]]
    delisted_symbols: frozenset[str]
    excluded: Counter[str] = field(default_factory=Counter)
    signal_days: int = 0
    signal_days_missing: int = 0
    listed_without_bar: int = 0
    listed_rows_checked: int = 0

    @classmethod
    def from_frame(cls, frame: pd.DataFrame) -> PitUniverse:
        missing = [column for column in UNIVERSE_COLUMNS if column not in frame.columns]
        if missing and set(missing) - {"delist_date"}:
            raise ValueError(f"universe 缺少字段: {missing}")
        data = frame.copy()
        if "delist_date" not in data:
            data["delist_date"] = None
        sort_keys = [key for key in ("fetched_at", "id") if key in data.columns]
        if sort_keys:
            data = data.sort_values(sort_keys, kind="stable")
        data["trade_date"] = pd.to_datetime(data["trade_date"], errors="raise").dt.date
        data["symbol"] = data["symbol"].map(_code)
        # 同一 (日, 股票) 多来源时取 fetched_at 最新的一条（与 load_universe_row 一致）
        data = data.drop_duplicates(["trade_date", "symbol"], keep="last")
        by_day: dict[date, dict[str, dict[str, Any]]] = {}
        for trade_date, group in data.groupby("trade_date", sort=False):
            by_day[trade_date] = {
                row["symbol"]: row for row in group[list(UNIVERSE_COLUMNS)].to_dict("records")
            }
        delisted = frozenset(
            data.loc[
                data["delist_date"].notna() & (data["delist_date"].astype(str) != ""), "symbol"
            ]
        )
        return cls(by_day=by_day, delisted_symbols=delisted)

    def has_day(self, trade_date: date) -> bool:
        return bool(self.by_day.get(trade_date))

    def row(self, trade_date: date, symbol: str) -> dict[str, Any] | None:
        return self.by_day.get(trade_date, {}).get(_code(symbol))

    def reason(
        self, trade_date: date, symbol: str, name: Any = None, *, exclude_st: bool = True
    ) -> str | None:
        """买入资格判定；返回排除原因码，允许返回 None。"""

        row = self.row(trade_date, symbol)
        if row is None:
            return REASON_ROW_MISSING
        if _flag(row.get("is_listed")) != 1:
            return REASON_NOT_LISTED
        if _flag(row.get("halt_known")) != 1:
            return REASON_HALT_UNKNOWN
        if _flag(row.get("is_suspended")) == 1:
            return REASON_SUSPENDED
        if exclude_st:
            if name_marks_st(name) or _flag(row.get("is_st")) == 1:
                return REASON_ST
            if _flag(row.get("st_known")) != 1 or _flag(row.get("is_st")) is None:
                return REASON_ST_UNKNOWN
        return None

    def st_status(self, trade_date: date, symbol: str, name: Any = None) -> str:
        """给下单前风控用的 ST/NOT_ST/UNKNOWN。"""

        if name_marks_st(name):
            return "ST"
        row = self.row(trade_date, symbol)
        if row is None or _flag(row.get("st_known")) != 1:
            return "UNKNOWN"
        flag = _flag(row.get("is_st"))
        if flag is None:
            return "UNKNOWN"
        return "ST" if flag == 1 else "NOT_ST"

    def filter_day(
        self, trade_date: date, day: pd.DataFrame, *, exclude_st: bool = True
    ) -> pd.DataFrame:
        """过滤信号日的候选输入，并把 PIT 的 is_st/st_known 写回行，供策略层二次校验。"""

        self.signal_days += 1
        if not self.has_day(trade_date):
            self.signal_days_missing += 1
            self.excluded[REASON_ROW_MISSING] += len(day)
            return day.iloc[0:0].copy()
        keep: list[bool] = []
        is_st: list[Any] = []
        st_known: list[Any] = []
        names = day["name"] if "name" in day else pd.Series([None] * len(day), index=day.index)
        for symbol, name in zip(day["symbol"], names, strict=True):
            reason = self.reason(trade_date, symbol, name, exclude_st=exclude_st)
            row = self.row(trade_date, symbol) or {}
            is_st.append(_flag(row.get("is_st")))
            st_known.append(_flag(row.get("st_known")))
            if reason:
                self.excluded[reason] += 1
            keep.append(reason is None)
        frame = day.copy()
        frame["is_st"] = is_st
        frame["st_known"] = st_known
        # 幸存者偏差检查：当日 PIT 显示上市且未停牌、但输入里没有日线的股票数
        bar_symbols = {_code(value) for value in day["symbol"]}
        for code, row in self.by_day[trade_date].items():
            if _flag(row.get("is_listed")) == 1 and _flag(row.get("is_suspended")) == 0:
                self.listed_rows_checked += 1
                if code not in bar_symbols:
                    self.listed_without_bar += 1
        return frame[pd.Series(keep, index=frame.index)].copy()

    def metrics(self, input_symbols: set[str]) -> dict[str, Any]:
        full = self.signal_days > 0 and self.signal_days_missing == 0
        gap_ratio = (
            self.listed_without_bar / self.listed_rows_checked if self.listed_rows_checked else 1.0
        )
        unknown = sum(self.excluded[reason] for reason in UNKNOWN_REASONS)
        return {
            "point_in_time_universe": full,
            # 只有 PIT 全覆盖且“当日上市未停牌却缺日线”的比例 ≤0.1% 时才认为无幸存者偏差
            "survivorship_bias": not (full and gap_ratio <= 0.001),
            "pit_signal_days": self.signal_days,
            "pit_signal_days_missing_universe": self.signal_days_missing,
            "pit_excluded_counts": dict(sorted(self.excluded.items())),
            "pit_unknown_status_excluded": unknown,
            "pit_listed_without_bar": self.listed_without_bar,
            "pit_listed_rows_checked": self.listed_rows_checked,
            "pit_listed_without_bar_ratio": round(gap_ratio, 6),
            "delisted_symbols_in_input": len(
                {_code(symbol) for symbol in input_symbols} & self.delisted_symbols
            ),
        }
