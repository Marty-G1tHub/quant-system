from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from quant_system.analysis.market_realtime import (
    _DATE_COLUMNS,
    _SYMBOL_COLUMNS,
    _analyze_market,
    _first_column,
    _number,
    _symbol_digits,
)
from quant_system.analysis.models import AnalysisType, MarketAnalysisResult
from quant_system.analysis.narrative import build_eod_narrative
from quant_system.constants import TIMEZONE

_TZ = ZoneInfo(TIMEZONE)


def analyze_eod_market(
    index_bars: pd.DataFrame,
    stock_bars: pd.DataFrame,
    sector_snapshots: pd.DataFrame,
    history: pd.DataFrame | None,
    config: dict[str, Any],
    as_of: datetime,
) -> MarketAnalysisResult:
    """Analyze the latest completed session without using a future daily bar.

    When called before 15:00, the current calendar day's daily bar is deliberately
    excluded. On weekends or holidays, the latest dated input on or before the
    cutoff is selected. No trading-calendar inference or I/O occurs here.
    """

    local_as_of = _local_datetime(as_of)
    cutoff_date = (
        local_as_of.date()
        if local_as_of.time() >= time(15, 0)
        else local_as_of.date() - timedelta(days=1)
    )
    target_date = _latest_available_date(
        (index_bars, stock_bars), cutoff_date, fallback=cutoff_date
    )
    index_day, index_future = _select_day(index_bars, target_date, local_as_of)
    stock_day, stock_future = _select_day(stock_bars, target_date, local_as_of)
    sector_day, sector_future = _select_day(sector_snapshots, target_date, local_as_of)
    input_cutoff = datetime.combine(target_date, time(15, 0), tzinfo=_TZ)
    result = _analyze_market(
        index_snapshots=index_day,
        stock_snapshots=stock_day,
        sector_snapshots=sector_day,
        history=history,
        config=config,
        as_of=input_cutoff,
        analysis_type=AnalysisType.EOD,
        enforce_intraday_freshness=False,
    )
    metrics = dict(result.metrics)
    metrics["analysis_trade_date"] = target_date.isoformat()
    metrics["index_20d_return_pct"] = _index_period_return(
        index_day, history, target_date, periods=20
    )
    metrics["eod_future_rows_excluded"] = index_future + stock_future + sector_future
    summary, reasons, warnings = build_eod_narrative(
        result.regime, metrics, result.data_quality.status
    )
    all_warnings = list(result.warnings)
    all_warnings.extend(warnings)
    if index_future + stock_future + sector_future:
        all_warnings.append("盘后分析已排除分析时点之后的日线或快照数据")
    return replace(
        result,
        trade_date=target_date,
        metrics=metrics,
        summary=summary,
        reasons=reasons,
        warnings=tuple(dict.fromkeys(all_warnings)),
    )


def _latest_available_date(
    frames: tuple[pd.DataFrame, ...], cutoff: date, *, fallback: date
) -> date:
    available: list[date] = []
    for frame in frames:
        dates = _frame_dates(frame)
        available.extend(value for value in dates.dropna() if value <= cutoff)
    return max(available) if available else fallback


def _select_day(frame: pd.DataFrame, target: date, as_of: datetime) -> tuple[pd.DataFrame, int]:
    if frame.empty:
        return frame.copy(), 0
    dates = _frame_dates(frame)
    if not dates.notna().any():
        return frame.copy(), 0
    future = dates > as_of.date()
    selected = frame.loc[(dates == target) & ~future].copy()
    return selected, int(future.sum())


def _frame_dates(frame: pd.DataFrame) -> pd.Series:
    if frame.empty:
        return pd.Series(dtype="object")
    column = _first_column(frame, _DATE_COLUMNS)
    if column is not None:
        return pd.to_datetime(frame[column], errors="coerce").dt.date
    time_column = _first_column(
        frame, ("source_time", "source_timestamp", "event_time", "quote_time", "fetched_at")
    )
    if time_column is not None:
        return pd.to_datetime(frame[time_column], errors="coerce").dt.date
    return pd.Series(pd.NaT, index=frame.index, dtype="object")


def _index_period_return(
    current: pd.DataFrame,
    history: pd.DataFrame | None,
    target_date: date,
    *,
    periods: int,
) -> float | None:
    if history is None or history.empty or current.empty:
        return None
    date_column = _first_column(history, _DATE_COLUMNS)
    history_symbol = _first_column(history, _SYMBOL_COLUMNS)
    current_symbol = _first_column(current, _SYMBOL_COLUMNS)
    if date_column is None or history_symbol is None or current_symbol is None:
        return None
    data = history.copy()
    asset_column = _first_column(data, ("asset_type", "record_type", "security_type"))
    if asset_column is not None:
        asset_types = data[asset_column].astype(str).str.upper()
        data = data.loc[asset_types.isin({"INDEX", "IDX", "指数"})].copy()
    dates = pd.to_datetime(data[date_column], errors="coerce").dt.date
    data = data.loc[dates < target_date].copy()
    data["__date"] = dates.loc[data.index]
    data["__symbol"] = data[history_symbol].map(_symbol_digits)
    data["__close"] = _number(data, ("close", "price", "current_price", "收盘"))
    current_prices = _number(current, ("close", "price", "current_price", "收盘"))
    returns: list[float] = []
    for row_index, raw_symbol in current[current_symbol].items():
        symbol = _symbol_digits(raw_symbol)
        series = data.loc[data["__symbol"] == symbol].sort_values("__date")["__close"].dropna()
        if len(series) < periods or pd.isna(current_prices.loc[row_index]):
            continue
        base = float(series.iloc[-periods])
        if base > 0:
            returns.append((float(current_prices.loc[row_index]) / base - 1.0) * 100.0)
    return round(float(np.mean(returns)), 4) if returns else None


def _local_datetime(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=_TZ)
    return value.astimezone(_TZ)
