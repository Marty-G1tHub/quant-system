from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd


def _finite(value: Any, default: float = math.nan) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def daily_vwap(amount: pd.Series, volume: pd.Series) -> pd.Series:
    """用成交额/成交量近似日 VWAP；量或额无效时置空，不插值。"""
    amt = pd.to_numeric(amount, errors="coerce")
    vol = pd.to_numeric(volume, errors="coerce")
    out = amt / vol.replace(0, np.nan)
    return out.where(amt.gt(0) & vol.gt(0))


def vwap_flatness(vwap: pd.Series, window: int = 5) -> pd.Series:
    """近 window 日 VWAP 变化的标准差；越小越“走平”。缺数据则空。"""
    series = pd.to_numeric(vwap, errors="coerce")
    change = series.pct_change(fill_method=None)
    return change.rolling(window, min_periods=window).std()


def approximate_volume_profile(
    highs: np.ndarray,
    lows: np.ndarray,
    volumes: np.ndarray,
    bins: int = 40,
) -> tuple[np.ndarray, np.ndarray] | None:
    """
    用日线高低价把成交量均匀铺到价格区间，近似成交密集分布。
    这是公开日线可算的代理，不是 Level-2 真实筹码；无法计算时返回 None。
    """
    if highs.size == 0 or highs.size != lows.size or highs.size != volumes.size:
        return None
    valid = (
        np.isfinite(highs)
        & np.isfinite(lows)
        & np.isfinite(volumes)
        & (volumes > 0)
        & (highs >= lows)
        & (lows > 0)
    )
    if not np.any(valid):
        return None
    highs = highs[valid]
    lows = lows[valid]
    volumes = volumes[valid]
    price_min = float(np.min(lows))
    price_max = float(np.max(highs))
    if price_max <= price_min or bins < 4:
        return None
    edges = np.linspace(price_min, price_max, bins + 1)
    centers = (edges[:-1] + edges[1:]) / 2.0
    hist = np.zeros(bins, dtype=float)
    for high, low, volume in zip(highs, lows, volumes, strict=True):
        left = int(np.searchsorted(edges, low, side="right") - 1)
        right = int(np.searchsorted(edges, high, side="right") - 1)
        left = max(0, min(bins - 1, left))
        right = max(0, min(bins - 1, right))
        if right < left:
            left, right = right, left
        span = right - left + 1
        hist[left : right + 1] += float(volume) / span
    if hist.sum() <= 0:
        return None
    return centers, hist


def chip_metrics_from_bars(
    frame: pd.DataFrame,
    *,
    lookback: int = 30,
    bins: int = 40,
) -> dict[str, float]:
    """
    对单只股票最近 lookback 根日线估算：
    - avg_cost: 成交量加权均价（代理平均成本）
    - loss_ratio: 现价上方成交量占比（代理套牢比例）
    - peak_price: 成交最密集价位
    - dist_to_peak: 现价相对峰值的距离 (close/peak - 1)
    缺数据字段一律为 nan，不猜测。
    """
    empty = {
        "chip_avg_cost": math.nan,
        "chip_loss_ratio": math.nan,
        "chip_peak_price": math.nan,
        "chip_dist_to_peak": math.nan,
        "chip_concentration": math.nan,
    }
    if frame.empty or lookback < 5:
        return empty
    tail = frame.tail(lookback)
    close = _finite(tail.iloc[-1].get("close"))
    if not math.isfinite(close) or close <= 0:
        return empty
    profile = approximate_volume_profile(
        pd.to_numeric(tail["high"], errors="coerce").to_numpy(dtype=float),
        pd.to_numeric(tail["low"], errors="coerce").to_numpy(dtype=float),
        pd.to_numeric(tail["volume"], errors="coerce").to_numpy(dtype=float),
        bins=bins,
    )
    if profile is None:
        return empty
    centers, hist = profile
    total = float(hist.sum())
    avg_cost = float(np.dot(centers, hist) / total)
    loss_ratio = float(hist[centers > close].sum() / total)
    peak_idx = int(np.argmax(hist))
    peak_price = float(centers[peak_idx])
    # 集中度：最大峰值成交量 / 总量
    concentration = float(hist[peak_idx] / total)
    return {
        "chip_avg_cost": avg_cost,
        "chip_loss_ratio": loss_ratio,
        "chip_peak_price": peak_price,
        "chip_dist_to_peak": close / peak_price - 1.0 if peak_price > 0 else math.nan,
        "chip_concentration": concentration,
    }


def compute_chip_features(
    bars: pd.DataFrame,
    *,
    lookback: int = 30,
    bins: int = 40,
    flat_window: int = 5,
) -> pd.DataFrame:
    """按 symbol 追加筹码代理与 VWAP 走平特征；不回填未来值。"""
    required = {"symbol", "trade_date", "high", "low", "close", "volume", "amount"}
    missing = required.difference(bars.columns)
    if missing:
        raise ValueError(f"筹码特征输入缺少字段: {sorted(missing)}")
    chunks: list[pd.DataFrame] = []
    for _, source in bars.sort_values(["symbol", "trade_date"]).groupby("symbol", sort=False):
        frame = source.copy()
        close = pd.to_numeric(frame["close"], errors="coerce")
        prev = close.shift(1)
        frame["daily_vwap"] = daily_vwap(frame["amount"], frame["volume"])
        frame["vwap_flat_std"] = vwap_flatness(frame["daily_vwap"], window=flat_window)
        frame["return_60d"] = close.pct_change(60, fill_method=None)
        amp = (pd.to_numeric(frame["high"], errors="coerce") - pd.to_numeric(frame["low"], errors="coerce")) / prev
        frame["amplitude_10d"] = amp.rolling(10, min_periods=10).max()
        metrics_rows: list[dict[str, float]] = []
        for end in range(len(frame)):
            window = frame.iloc[max(0, end + 1 - lookback) : end + 1]
            if len(window) < lookback:
                metrics_rows.append(
                    {
                        "chip_avg_cost": math.nan,
                        "chip_loss_ratio": math.nan,
                        "chip_peak_price": math.nan,
                        "chip_dist_to_peak": math.nan,
                        "chip_concentration": math.nan,
                    }
                )
            else:
                metrics_rows.append(chip_metrics_from_bars(window, lookback=lookback, bins=bins))
        metrics = pd.DataFrame(metrics_rows, index=frame.index)
        frame = pd.concat([frame, metrics], axis=1)
        chunks.append(frame)
    return pd.concat(chunks, ignore_index=True) if chunks else bars.copy()
