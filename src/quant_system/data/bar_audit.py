"""日线数据体检：只读、纯函数，用于发现会让回测失真的数据问题。

覆盖：OHLC 自洽、非正数、重复键、成交量单位（手/股）、复权/除权跳变、
超出理论涨跌停区间的收盘价、样本稀疏度。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from quant_system.data.normalize import volume_unit_mismatch_mask


@dataclass
class BarAuditReport:
    rows: int = 0
    symbols: int = 0
    issues: dict[str, int] = field(default_factory=dict)
    examples: dict[str, list[str]] = field(default_factory=dict)
    sparse_symbols: int = 0
    median_rows_per_symbol: float = 0.0

    def add(self, name: str, mask: pd.Series, frame: pd.DataFrame, limit: int = 5) -> None:
        count = int(mask.sum())
        if not count:
            return
        self.issues[name] = count
        sample = frame.loc[mask, ["symbol", "trade_date"]].head(limit)
        self.examples[name] = [f"{r.symbol}@{r.trade_date}" for r in sample.itertuples()]

    def to_dict(self) -> dict[str, Any]:
        return {
            "rows": self.rows,
            "symbols": self.symbols,
            "median_rows_per_symbol": self.median_rows_per_symbol,
            "sparse_symbols_lt_60_rows": self.sparse_symbols,
            "issues": self.issues,
            "examples": self.examples,
        }


def audit_daily_bars(bars: pd.DataFrame, max_daily_move: float = 0.31) -> BarAuditReport:
    """对日线 DataFrame（symbol, trade_date, open/high/low/close/volume/amount）做体检。

    ``max_daily_move`` 取 30%（北交所上限）再留一点余量；超过它又不是新股首日的
    相邻交易日收盘价跳变，大概率是未复权的除权跳变或脏数据。
    """

    report = BarAuditReport()
    if bars.empty:
        return report
    frame = bars.copy()
    for column in ("open", "high", "low", "close", "volume", "amount"):
        frame[column] = pd.to_numeric(frame.get(column), errors="coerce")
    frame["trade_date"] = frame["trade_date"].astype(str)
    frame = frame.sort_values(["symbol", "trade_date"]).reset_index(drop=True)
    report.rows = len(frame)
    report.symbols = int(frame["symbol"].nunique())
    counts = frame.groupby("symbol").size()
    report.median_rows_per_symbol = float(counts.median())
    report.sparse_symbols = int((counts < 60).sum())

    report.add("duplicate_key", frame.duplicated(["symbol", "trade_date"], keep=False), frame)
    report.add(
        "non_positive_price",
        (frame[["open", "high", "low", "close"]] <= 0).any(axis=1),
        frame,
    )
    top = frame[["open", "close", "low"]].max(axis=1)
    bottom = frame[["open", "close", "high"]].min(axis=1)
    report.add("ohlc_inconsistent", (frame["high"] < top - 1e-9) | (frame["low"] > bottom + 1e-9), frame)
    report.add("negative_volume_or_amount", (frame["volume"] < 0) | (frame["amount"] < 0), frame)
    report.add("volume_unit_mismatch", volume_unit_mismatch_mask(frame), frame)
    previous_close = frame.groupby("symbol")["close"].shift(1)
    move = (frame["close"] / previous_close - 1).abs()
    report.add("close_jump_beyond_limit_unadjusted_or_dirty", move > max_daily_move, frame)
    return report
