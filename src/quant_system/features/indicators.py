from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from quant_system.data.normalize import normalize_volume_to_shares
from quant_system.features.chip_proxy import compute_chip_features
from quant_system.strategy.trading_rules import limit_prices, price_limit_rule


def rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(period, min_periods=period).mean()
    loss = -delta.clip(upper=0).rolling(period, min_periods=period).mean()
    relative = gain / loss.replace(0, np.nan)
    value = 100 - (100 / (1 + relative))
    return value.where(loss.ne(0), 100.0)


def atr(frame: pd.DataFrame, period: int = 14) -> pd.Series:
    previous = frame["close"].shift(1)
    true_range = pd.concat(
        [
            (frame["high"] - frame["low"]),
            (frame["high"] - previous).abs(),
            (frame["low"] - previous).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return true_range.rolling(period, min_periods=period).mean()


def rolling_max_drawdown(close: pd.Series, period: int = 20) -> pd.Series:
    return close.rolling(period, min_periods=period).apply(
        lambda values: float(np.min(values / np.maximum.accumulate(values) - 1.0)), raw=True
    )


def consecutive_limit_ups(limit_hits: pd.Series) -> pd.Series:
    values: list[int] = []
    run = 0
    for value in limit_hits.fillna(False).astype(bool):
        run = run + 1 if value else 0
        values.append(run)
    return pd.Series(values, index=limit_hits.index, dtype="int64")


def days_since_limit_up(limit_hits: pd.Series) -> pd.Series:
    result: list[float] = []
    distance: int | None = None
    for value in limit_hits.fillna(False).astype(bool):
        if value:
            distance = 0
        elif distance is not None:
            distance += 1
        result.append(float(distance) if distance is not None else np.nan)
    return pd.Series(result, index=limit_hits.index)


def _limit_hits(
    frame: pd.DataFrame,
    close: pd.Series,
    trading_rules: dict[str, Any] | None,
) -> pd.Series:
    previous = pd.to_numeric(frame.get("preclose", close.shift(1)), errors="coerce")
    hits: list[bool] = []
    for index, row in frame.iterrows():
        current = close.loc[index]
        prior = previous.loc[index]
        if pd.isna(current) or pd.isna(prior) or float(prior) <= 0:
            hits.append(False)
            continue
        trade_date = pd.Timestamp(row["trade_date"]).date()
        list_date_value = row.get("list_date")
        list_date = (
            pd.Timestamp(list_date_value).date()
            if list_date_value is not None and not pd.isna(list_date_value)
            else None
        )
        listing_days_value = row.get("listing_trading_days")
        listing_days = (
            int(listing_days_value)
            if listing_days_value is not None and not pd.isna(listing_days_value)
            else None
        )
        rule = price_limit_rule(
            str(row["symbol"]),
            str(row.get("name") or ""),
            trade_date,
            list_date,
            listing_days,
            trading_rules,
        )
        upper, _ = limit_prices(float(prior), rule)
        hits.append(upper is not None and float(current) >= upper - 0.001)
    return pd.Series(hits, index=frame.index, dtype="bool")


def compute_features(
    bars: pd.DataFrame, trading_rules: dict[str, Any] | None = None
) -> pd.DataFrame:
    """按 symbol/trade_date 计算确定性特征；不回填未来值。"""
    required = {"symbol", "trade_date", "open", "high", "low", "close", "volume", "amount"}
    missing = required.difference(bars.columns)
    if missing:
        raise ValueError(f"特征输入缺少字段: {sorted(missing)}")
    # 多数据源成交量单位不一致（手/股），先统一成“股”，避免 volume_ratio 等特征被 100 倍污染
    bars = normalize_volume_to_shares(bars)
    chunks: list[pd.DataFrame] = []
    for _, source in bars.sort_values(["symbol", "trade_date"]).groupby("symbol", sort=False):
        frame = source.copy()
        close = pd.to_numeric(frame["close"], errors="coerce")
        amount = pd.to_numeric(frame["amount"], errors="coerce")
        volume = pd.to_numeric(frame["volume"], errors="coerce")
        for period in (5, 10, 20):
            frame[f"ma{period}"] = close.rolling(period, min_periods=period).mean()
        frame["return_5d"] = close.pct_change(5, fill_method=None)
        frame["return_20d"] = close.pct_change(20, fill_method=None)
        frame["ma5_slope"] = frame["ma5"].pct_change(3, fill_method=None) / 3
        frame["ma20_slope"] = frame["ma20"].pct_change(5, fill_method=None) / 5
        frame["close_to_ma20"] = close / frame["ma20"] - 1
        frame["distance_to_20d_high"] = close / frame["high"].rolling(20, min_periods=20).max() - 1
        frame["rsi14"] = rsi(close)
        frame["roc10"] = close.pct_change(10, fill_method=None)
        frame["intraday_return"] = close / frame["open"] - 1
        frame["amount_ma5"] = amount.rolling(5, min_periods=5).mean()
        frame["amount_expansion"] = amount / frame["amount_ma5"]
        frame["volume_ma5"] = volume.rolling(5, min_periods=5).mean()
        frame["volume_ratio"] = volume / frame["volume_ma5"]
        frame["atr14"] = atr(frame)
        frame["volatility20"] = close.pct_change(fill_method=None).rolling(
            20, min_periods=20
        ).std() * np.sqrt(252)
        frame["max_drawdown20"] = rolling_max_drawdown(close)
        previous = close.shift(1)
        frame["amplitude"] = (frame["high"] - frame["low"]) / previous
        frame["gap"] = frame["open"] / previous - 1
        limit_hits = _limit_hits(frame, close, trading_rules)
        frame["consecutive_limit_ups"] = consecutive_limit_ups(limit_hits)
        frame["days_since_limit_up"] = days_since_limit_up(limit_hits)
        chunks.append(frame)
    base = pd.concat(chunks, ignore_index=True) if chunks else bars.copy()
    # 追加筹码/VWAP 代理特征（两策略共用；缺数据保持 NaN，不插值）
    return compute_chip_features(base)
