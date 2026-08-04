from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime, time
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from quant_system.analysis.models import (
    AnalysisType,
    DataQualitySummary,
    MarketAnalysisResult,
    MarketScoreBreakdown,
    QualityStatus,
    SectorPerformance,
)
from quant_system.analysis.narrative import build_realtime_narrative
from quant_system.constants import TIMEZONE, MarketRegime

_TZ = ZoneInfo(TIMEZONE)
_CORE_INDICES = ("000001", "399001", "399006", "000300", "000852")
_TIME_COLUMNS = ("source_time", "source_timestamp", "event_time", "quote_time", "fetched_at")
_SYMBOL_COLUMNS = ("symbol", "code", "index_code", "代码")
_DATE_COLUMNS = ("trade_date", "date", "日期")
MetricValue = float | int | str | bool | None


def analyze_realtime_market(
    index_snapshots: pd.DataFrame,
    stock_snapshots: pd.DataFrame,
    sector_snapshots: pd.DataFrame,
    history: pd.DataFrame | None,
    config: dict[str, Any],
    as_of: datetime,
) -> MarketAnalysisResult:
    """Analyze a market snapshot using only records observable by ``as_of``.

    The function performs no network, database or filesystem I/O. Input frames are
    copied before filtering, so callers can safely reuse their normalized data.
    """

    return _analyze_market(
        index_snapshots=index_snapshots,
        stock_snapshots=stock_snapshots,
        sector_snapshots=sector_snapshots,
        history=history,
        config=config,
        as_of=_local_datetime(as_of),
        analysis_type=AnalysisType.REALTIME,
        enforce_intraday_freshness=True,
    )


def _analyze_market(
    *,
    index_snapshots: pd.DataFrame,
    stock_snapshots: pd.DataFrame,
    sector_snapshots: pd.DataFrame,
    history: pd.DataFrame | None,
    config: dict[str, Any],
    as_of: datetime,
    analysis_type: AnalysisType,
    enforce_intraday_freshness: bool,
) -> MarketAnalysisResult:
    index_data, index_future = _filter_as_of(index_snapshots, as_of)
    stock_data, stock_future = _filter_as_of(stock_snapshots, as_of)
    sector_data, sector_future = _filter_as_of(sector_snapshots, as_of)
    index_data = _latest_per_symbol(index_data)
    stock_data = _latest_per_symbol(stock_data)

    index_metrics = _index_metrics(index_data, history, as_of)
    stock_metrics = _stock_metrics(stock_data)
    liquidity_metrics = _liquidity_metrics(stock_data, history, as_of, analysis_type)
    sectors = _sector_performance(sector_data)
    sector_metrics = _sector_metrics(sectors)
    quality = _quality_summary(
        index_data=index_data,
        stock_data=stock_data,
        sector_data=sector_data,
        history=history,
        as_of=as_of,
        config=config,
        dropped_future_rows=index_future + stock_future + sector_future,
        enforce_intraday_freshness=enforce_intraday_freshness,
    )

    metrics: dict[str, MetricValue] = {
        **index_metrics,
        **stock_metrics,
        **liquidity_metrics,
        **sector_metrics,
        "stock_coverage_ratio": quality.stock_coverage_ratio,
        "core_index_count": quality.core_index_count,
        "max_lag_seconds": quality.max_lag_seconds,
    }
    scores = _score_market(metrics, config)
    total_score = _weighted_total(scores, config)
    regime = _regime(total_score, quality, config)
    summary, reasons, narrative_warnings = build_realtime_narrative(regime, metrics, quality.status)
    warnings = list(narrative_warnings)
    warnings.extend(quality.issues)
    if quality.dropped_future_rows:
        warnings.append(f"已丢弃 {quality.dropped_future_rows} 条超过分析截止时间的记录")
    if bool(index_metrics.get("history_sample_insufficient")):
        warnings.append("主要指数历史样本不足 20 日，趋势分项降低置信度")
    confidence = _confidence(quality, metrics, history)
    top_count = int(_setting(config, "sector_top_count", 5, "display"))
    top = tuple(sectors[:top_count])
    bottom = tuple(reversed(sectors[-top_count:])) if sectors else ()
    return MarketAnalysisResult(
        analysis_type=analysis_type,
        trade_date=_result_trade_date(index_data, stock_data, as_of.date()),
        as_of=as_of,
        regime=regime,
        score=total_score,
        confidence=confidence,
        summary=summary,
        reasons=reasons,
        warnings=tuple(_unique(warnings)),
        metrics=metrics,
        scores=scores,
        data_quality=quality,
        top_sectors=top,
        bottom_sectors=bottom,
        allow_strategy_evaluation=quality.status != QualityStatus.HALT
        and regime not in {MarketRegime.RISK_OFF, MarketRegime.HALT},
    )


def _filter_as_of(frame: pd.DataFrame, as_of: datetime) -> tuple[pd.DataFrame, int]:
    data = frame.copy()
    if data.empty:
        return data, 0
    column = _first_column(data, _TIME_COLUMNS)
    if column is None:
        data["__analysis_time"] = pd.NaT
        return data, 0
    parsed = data[column].map(_parse_timestamp)
    future = parsed.notna() & (parsed > pd.Timestamp(as_of))
    data = data.loc[~future].copy()
    data["__analysis_time"] = parsed.loc[~future]
    return data, int(future.sum())


def _latest_per_symbol(frame: pd.DataFrame) -> pd.DataFrame:
    if frame.empty:
        return frame.copy()
    column = _first_column(frame, _SYMBOL_COLUMNS)
    if column is None:
        return frame.copy()
    result = frame.copy()
    result["__analysis_symbol"] = result[column].map(_symbol_digits)
    if "__analysis_time" in result:
        result = result.sort_values("__analysis_time", na_position="first")
    return result.drop_duplicates("__analysis_symbol", keep="last")


def _index_metrics(
    frame: pd.DataFrame, history: pd.DataFrame | None, as_of: datetime
) -> dict[str, MetricValue]:
    changes = _change_pct(frame)
    usable = changes.dropna()
    avg_change = float(usable.mean()) if not usable.empty else 0.0
    median_change = float(usable.median()) if not usable.empty else 0.0
    amplitudes = _amplitude_pct(frame)
    ma20_ratio, return_5d, volatility, insufficient = _index_history_metrics(frame, history, as_of)
    return {
        "index_avg_change_pct": round(avg_change, 4),
        "index_median_change_pct": round(median_change, 4),
        "index_positive_ratio": round(float((usable > 0).mean()), 6) if not usable.empty else 0.0,
        "index_above_ma20_ratio": ma20_ratio,
        "index_5d_return_pct": return_5d,
        "market_volatility_20d": volatility,
        "index_avg_amplitude_pct": (
            round(float(amplitudes.dropna().mean()), 4) if amplitudes.notna().any() else None
        ),
        "history_sample_insufficient": insufficient,
    }


def _stock_metrics(frame: pd.DataFrame) -> dict[str, MetricValue]:
    changes = _change_pct(frame)
    prices = _number(frame, ("price", "current_price", "close", "最新价"))
    usable = changes[changes.notna() & prices.gt(0)]
    stock_count = int(usable.size)
    up_count = int((usable > 0).sum())
    down_count = int((usable < 0).sum())
    flat_count = stock_count - up_count - down_count

    limit_up = _limit_flag(frame, side="up") & changes.notna() & prices.gt(0)
    limit_down = _limit_flag(frame, side="down") & changes.notna() & prices.gt(0)
    broken = _broken_limit_flag(frame) & changes.notna() & prices.gt(0)
    touched = limit_up | broken
    broken_rate = float(broken.sum() / touched.sum()) if int(touched.sum()) else 0.0
    return {
        "usable_stock_count": stock_count,
        "up_count": up_count,
        "down_count": down_count,
        "flat_count": flat_count,
        "market_up_ratio": round(up_count / stock_count, 6) if stock_count else 0.0,
        "market_mean_change_pct": round(float(usable.mean()), 4) if stock_count else 0.0,
        "market_median_change_pct": round(float(usable.median()), 4) if stock_count else 0.0,
        "limit_up_count": int(limit_up.sum()),
        "broken_limit_count": int(broken.sum()),
        "limit_down_count": int(limit_down.sum()),
        "broken_limit_rate": round(broken_rate, 6),
    }


def _liquidity_metrics(
    frame: pd.DataFrame,
    history: pd.DataFrame | None,
    as_of: datetime,
    analysis_type: AnalysisType,
) -> dict[str, MetricValue]:
    amounts = _number(frame, ("amount", "turnover", "turnover_amount", "成交额"))
    current_amount = float(amounts[amounts >= 0].sum())
    progress = 1.0 if analysis_type == AnalysisType.EOD else _session_progress(as_of.time())
    projected = current_amount / progress if progress > 0 else current_amount
    daily_amounts = _historical_daily_amounts(history, as_of.date())
    mean_5d = float(daily_amounts.tail(5).mean()) if len(daily_amounts) >= 5 else None
    mean_20d = float(daily_amounts.tail(20).mean()) if len(daily_amounts) >= 20 else None
    ratio_5d = projected / mean_5d if mean_5d and mean_5d > 0 else None
    ratio_20d = current_amount / mean_20d if mean_20d and mean_20d > 0 else None
    return {
        "market_amount": round(current_amount, 2),
        "projected_market_amount": round(projected, 2),
        "market_amount_5d": round(mean_5d, 2) if mean_5d is not None else None,
        "market_amount_20d": round(mean_20d, 2) if mean_20d is not None else None,
        "projected_amount_to_5d_ratio": round(ratio_5d, 6) if ratio_5d is not None else None,
        "market_amount_to_20d_ratio": round(ratio_20d, 6) if ratio_20d is not None else None,
        "session_progress": round(progress, 6),
    }


def _sector_performance(frame: pd.DataFrame) -> list[SectorPerformance]:
    if frame.empty:
        return []
    changes = _number(frame, ("change_pct", "pct_change", "涨跌幅"))
    code_column = _first_column(frame, ("sector_code", "code", "板块代码"))
    name_column = _first_column(frame, ("sector_name", "name", "板块名称"))
    up_ratios = _sector_up_ratio(frame)
    limits = _number(frame, ("limit_up_count", "涨停家数")).fillna(0)
    amount_ratios = _number(frame, ("amount_ratio", "amount_change_ratio", "成交额变化倍数"))
    rank_changes = _number(frame, ("rank_change", "intraday_rank_change", "排名变化"))
    rows: list[SectorPerformance] = []
    ordering = changes.sort_values(ascending=False, na_position="last").index
    for rank, row_index in enumerate(ordering, start=1):
        change = changes.loc[row_index]
        if pd.isna(change):
            continue
        code = str(frame.loc[row_index, code_column]) if code_column else str(row_index)
        name = str(frame.loc[row_index, name_column]) if name_column else code
        up_ratio = up_ratios.loc[row_index]
        amount_ratio = amount_ratios.loc[row_index]
        rank_change = rank_changes.loc[row_index]
        rows.append(
            SectorPerformance(
                sector_code=code,
                sector_name=name,
                change_pct=round(float(change), 4),
                up_ratio=None if pd.isna(up_ratio) else round(float(up_ratio), 6),
                limit_up_count=int(limits.loc[row_index]),
                amount_ratio=None if pd.isna(amount_ratio) else round(float(amount_ratio), 6),
                rank=rank,
                rank_change=None if pd.isna(rank_change) else int(rank_change),
            )
        )
    return rows


def _sector_metrics(sectors: list[SectorPerformance]) -> dict[str, MetricValue]:
    if not sectors:
        return {
            "sector_count": 0,
            "sector_positive_ratio": None,
            "sector_median_change_pct": None,
            "sector_median_up_ratio": None,
            "sector_limit_up_count": 0,
        }
    changes = [item.change_pct for item in sectors]
    up_ratios = [item.up_ratio for item in sectors if item.up_ratio is not None]
    return {
        "sector_count": len(sectors),
        "sector_positive_ratio": round(sum(value > 0 for value in changes) / len(changes), 6),
        "sector_median_change_pct": round(float(np.median(changes)), 4),
        "sector_median_up_ratio": (round(float(np.median(up_ratios)), 6) if up_ratios else None),
        "sector_limit_up_count": sum(item.limit_up_count for item in sectors),
    }


def _quality_summary(
    *,
    index_data: pd.DataFrame,
    stock_data: pd.DataFrame,
    sector_data: pd.DataFrame,
    history: pd.DataFrame | None,
    as_of: datetime,
    config: dict[str, Any],
    dropped_future_rows: int,
    enforce_intraday_freshness: bool,
) -> DataQualitySummary:
    prices = _number(stock_data, ("price", "current_price", "close", "最新价"))
    changes = _change_pct(stock_data)
    usable_count = int((prices.gt(0) & changes.notna()).sum())
    expected_count = int(_setting(config, "expected_stock_count", usable_count, "quality"))
    count_coverage = usable_count / expected_count if expected_count > 0 else 0.0
    explicit_coverage = _explicit_coverage(stock_data)
    coverage = (
        min(count_coverage, explicit_coverage) if explicit_coverage is not None else count_coverage
    )
    coverage = min(1.0, max(0.0, coverage))

    expected_symbols = tuple(
        str(value)
        for value in _setting(config, "core_index_symbols", list(_CORE_INDICES), "quality")
    )
    observed = _observed_index_symbols(index_data)
    core_count = len({_symbol_digits(value) for value in expected_symbols}.intersection(observed))
    expected_core_count = len(expected_symbols)
    timestamps = _timestamps(index_data) + _timestamps(stock_data)
    lag_values = [max(0.0, (as_of - value).total_seconds()) for value in timestamps]
    max_lag = max(lag_values) if lag_values else None
    sources = _data_sources((index_data, stock_data, sector_data))
    issues: list[str] = []
    hard_failure = False
    any_market_data = not index_data.empty or not stock_data.empty
    if not any_market_data:
        issues.append("所有市场数据源均无可用数据")
        hard_failure = True
    min_coverage = float(_setting(config, "min_stock_coverage", 0.95, "quality"))
    if coverage < min_coverage:
        issues.append(f"全市场有效行情覆盖率 {coverage:.1%} 低于 {min_coverage:.1%}")
        hard_failure = True
    if core_count < expected_core_count:
        issues.append(f"核心指数仅 {core_count}/{expected_core_count} 个可用")
        hard_failure = True

    during_session = _in_trading_session(as_of.time())
    if enforce_intraday_freshness and during_session:
        max_lag_seconds = float(_setting(config, "max_lag_seconds", 120.0, "quality"))
        if max_lag is None:
            issues.append("交易时段行情缺少源端时间戳")
            hard_failure = True
        elif max_lag > max_lag_seconds:
            issues.append(f"行情最大延迟 {max_lag:.0f} 秒，超过 {max_lag_seconds:.0f} 秒")
            hard_failure = True
        timestamp_dates = {value.date() for value in timestamps}
        if timestamp_dates and as_of.date() not in timestamp_dates:
            issues.append("交易时段最新行情不属于当日")
            hard_failure = True
    if sector_data.empty:
        issues.append("行业强度数据缺失，行业分项按中性处理")
    if history is None or history.empty:
        issues.append("历史基线缺失，趋势和量能分项降低置信度")
    if dropped_future_rows:
        issues.append("输入包含超过分析截止时间的记录")

    if hard_failure:
        status = QualityStatus.HALT
    elif issues:
        status = QualityStatus.DEGRADED
    else:
        status = QualityStatus.GOOD
    return DataQualitySummary(
        status=status,
        stock_coverage_ratio=round(float(coverage), 6),
        core_index_count=core_count,
        expected_core_index_count=expected_core_count,
        max_lag_seconds=round(max_lag, 3) if max_lag is not None else None,
        usable_stock_count=usable_count,
        dropped_future_rows=dropped_future_rows,
        data_sources=sources,
        issues=tuple(issues),
    )


def _score_market(metrics: dict[str, MetricValue], config: dict[str, Any]) -> MarketScoreBreakdown:
    index_change = _metric_float(metrics, "index_avg_change_pct")
    above_ma20 = _metric_optional_float(metrics, "index_above_ma20_ratio")
    trend = 50.0 + index_change * 8.0
    if above_ma20 is not None:
        trend += (above_ma20 - 0.5) * 40.0

    up_ratio = _metric_float(metrics, "market_up_ratio")
    median_change = _metric_float(metrics, "market_median_change_pct")
    breadth = up_ratio * 90.0 + 5.0 + median_change * 5.0

    amount_ratio = _metric_optional_float(metrics, "projected_amount_to_5d_ratio")
    liquidity = 50.0 if amount_ratio is None else 50.0 + (amount_ratio - 1.0) * 50.0

    usable_count = max(1, int(_metric_float(metrics, "usable_stock_count")))
    limit_up = _metric_float(metrics, "limit_up_count")
    limit_down = _metric_float(metrics, "limit_down_count")
    broken_rate = _metric_float(metrics, "broken_limit_rate")
    sentiment = 50.0 + (limit_up - limit_down) / usable_count * 800.0 - broken_rate * 25.0

    sector_positive = _metric_optional_float(metrics, "sector_positive_ratio")
    sector_change = _metric_optional_float(metrics, "sector_median_change_pct")
    sector = 50.0
    if sector_positive is not None:
        sector = sector_positive * 90.0 + 5.0
    if sector_change is not None:
        sector += sector_change * 5.0
    return MarketScoreBreakdown(
        trend=_clamp(trend),
        breadth=_clamp(breadth),
        liquidity=_clamp(liquidity),
        sentiment=_clamp(sentiment),
        sector=_clamp(sector),
    )


def _weighted_total(scores: MarketScoreBreakdown, config: dict[str, Any]) -> float:
    defaults = {
        "trend": 25.0,
        "breadth": 25.0,
        "liquidity": 20.0,
        "sentiment": 20.0,
        "sector": 10.0,
    }
    weights = {
        key: float(_setting(config, key, default, "weights")) for key, default in defaults.items()
    }
    denominator = sum(max(0.0, value) for value in weights.values())
    if denominator <= 0:
        raise ValueError("市场分析权重总和必须大于 0")
    weighted = (
        scores.trend * max(0.0, weights["trend"])
        + scores.breadth * max(0.0, weights["breadth"])
        + scores.liquidity * max(0.0, weights["liquidity"])
        + scores.sentiment * max(0.0, weights["sentiment"])
        + scores.sector * max(0.0, weights["sector"])
    )
    return round(weighted / denominator, 2)


def _regime(score: float, quality: DataQualitySummary, config: dict[str, Any]) -> MarketRegime:
    if quality.status == QualityStatus.HALT:
        return MarketRegime.HALT
    risk_on = float(_setting(config, "risk_on_score", 68.0, "thresholds"))
    neutral = float(_setting(config, "neutral_score", 45.0, "thresholds"))
    if risk_on <= neutral:
        raise ValueError("risk_on_score 必须大于 neutral_score")
    if score >= risk_on:
        return MarketRegime.RISK_ON
    if score >= neutral:
        return MarketRegime.NEUTRAL
    return MarketRegime.RISK_OFF


def _confidence(
    quality: DataQualitySummary,
    metrics: dict[str, MetricValue],
    history: pd.DataFrame | None,
) -> float:
    if not quality.data_sources:
        return 0.0
    core_ratio = quality.core_index_count / max(1, quality.expected_core_index_count)
    freshness = 1.0
    if quality.max_lag_seconds is None:
        freshness = 0.5
    elif quality.max_lag_seconds > 120:
        freshness = max(0.0, 1.0 - (quality.max_lag_seconds - 120.0) / 600.0)
    sector_factor = 1.0 if int(_metric_float(metrics, "sector_count")) > 0 else 0.5
    history_factor = 1.0 if history is not None and not history.empty else 0.0
    value = (
        quality.stock_coverage_ratio * 0.45
        + core_ratio * 0.2
        + freshness * 0.15
        + sector_factor * 0.1
        + history_factor * 0.1
    )
    return round(_clamp(value * 100.0) / 100.0, 4)


def _index_history_metrics(
    current: pd.DataFrame,
    history: pd.DataFrame | None,
    as_of: datetime,
) -> tuple[float | None, float | None, float | None, bool]:
    if history is None or history.empty:
        return None, None, None, True
    date_column = _first_column(history, _DATE_COLUMNS)
    symbol_column = _first_column(history, _SYMBOL_COLUMNS)
    if date_column is None or symbol_column is None:
        return None, None, None, True
    data = history.copy()
    asset_column = _first_column(data, ("asset_type", "record_type", "security_type"))
    if asset_column is not None:
        asset_types = data[asset_column].astype(str).str.upper()
        data = data.loc[asset_types.isin({"INDEX", "IDX", "指数"})].copy()
    dates = pd.to_datetime(data[date_column], errors="coerce").dt.date
    data = data.loc[dates < as_of.date()].copy()
    data["__history_date"] = dates.loc[data.index]
    data["__history_symbol"] = data[symbol_column].map(_symbol_digits)
    closes = _number(data, ("close", "price", "current_price", "收盘"))
    data["__history_close"] = closes
    current_prices = _number(current, ("price", "current_price", "close", "最新价"))
    current_symbols = _observed_index_symbol_series(current)
    above: list[bool] = []
    returns_5d: list[float] = []
    volatilities: list[float] = []
    sufficient = 0
    for row_index, symbol in current_symbols.items():
        series = (
            data.loc[data["__history_symbol"] == symbol]
            .sort_values("__history_date")["__history_close"]
            .dropna()
        )
        current_price = current_prices.loc[row_index]
        if len(series) >= 20 and pd.notna(current_price) and current_price > 0:
            sufficient += 1
            above.append(float(current_price) > float(series.tail(20).mean()))
            base_5d = float(series.iloc[-5])
            if base_5d > 0:
                returns_5d.append((float(current_price) / base_5d - 1.0) * 100.0)
            returns = series.tail(21).pct_change().dropna()
            if not returns.empty:
                volatilities.append(float(returns.std(ddof=0)))
    ratio = sum(above) / len(above) if above else None
    return_5d = float(np.mean(returns_5d)) if returns_5d else None
    volatility = float(np.mean(volatilities)) if volatilities else None
    expected = max(1, len(current_symbols))
    return (
        round(ratio, 6) if ratio is not None else None,
        round(return_5d, 4) if return_5d is not None else None,
        round(volatility, 6) if volatility is not None else None,
        sufficient < expected,
    )


def _historical_daily_amounts(history: pd.DataFrame | None, cutoff: date) -> pd.Series:
    if history is None or history.empty:
        return pd.Series(dtype="float64")
    date_column = _first_column(history, _DATE_COLUMNS)
    if date_column is None:
        return pd.Series(dtype="float64")
    data = history.copy()
    asset_column = _first_column(data, ("asset_type", "record_type", "security_type"))
    if asset_column is not None:
        asset_types = data[asset_column].astype(str).str.upper()
        data = data.loc[asset_types.isin({"STOCK", "EQUITY", "股票"})].copy()
    dates = pd.to_datetime(data[date_column], errors="coerce").dt.date
    amounts = _number(data, ("amount", "turnover", "turnover_amount", "成交额"))
    valid = dates.notna() & (dates < cutoff) & amounts.notna() & amounts.ge(0)
    if not valid.any():
        return pd.Series(dtype="float64")
    values = pd.DataFrame({"date": dates.loc[valid], "amount": amounts.loc[valid]})
    return values.groupby("date", sort=True)["amount"].sum()


def _change_pct(frame: pd.DataFrame) -> pd.Series:
    direct = _number(frame, ("pct_change", "change_pct", "pct_chg", "涨跌幅"))
    if direct.notna().any():
        return direct
    prices = _number(frame, ("price", "current_price", "close", "最新价"))
    previous = _number(frame, ("prev_close", "pre_close", "previous_close", "昨收"))
    return (prices / previous.where(previous > 0) - 1.0) * 100.0


def _amplitude_pct(frame: pd.DataFrame) -> pd.Series:
    high = _number(frame, ("high", "high_price", "最高"))
    low = _number(frame, ("low", "low_price", "最低"))
    previous = _number(frame, ("prev_close", "pre_close", "previous_close", "昨收"))
    return (high - low) / previous.where(previous > 0) * 100.0


def _limit_flag(frame: pd.DataFrame, *, side: str) -> pd.Series:
    boolean_names = (
        ("is_limit_up", "limit_up_flag", "是否涨停")
        if side == "up"
        else ("is_limit_down", "limit_down_flag", "是否跌停")
    )
    explicit = _boolean(frame, boolean_names)
    price = _number(frame, ("price", "current_price", "close", "最新价"))
    limit_names = (
        ("limit_up", "limit_up_price", "涨停价")
        if side == "up"
        else ("limit_down", "limit_down_price", "跌停价")
    )
    limit_price = _number(frame, limit_names)
    derived = price.notna() & limit_price.gt(0) & ((price - limit_price).abs() <= 0.001)
    return explicit | derived


def _broken_limit_flag(frame: pd.DataFrame) -> pd.Series:
    explicit = _boolean(frame, ("is_broken_limit", "broken_limit", "是否炸板"))
    high = _number(frame, ("high", "high_price", "最高"))
    price = _number(frame, ("price", "current_price", "close", "最新价"))
    limit_price = _number(frame, ("limit_up", "limit_up_price", "涨停价"))
    derived = (
        high.notna()
        & limit_price.gt(0)
        & (high >= limit_price - 0.001)
        & (price < limit_price - 0.001)
    )
    return explicit | derived


def _sector_up_ratio(frame: pd.DataFrame) -> pd.Series:
    direct = _number(frame, ("up_ratio", "rise_ratio", "上涨比例"))
    if direct.notna().any():
        return direct
    up_count = _number(frame, ("up_count", "上涨家数"))
    total = _number(frame, ("constituent_count", "stock_count", "成分股数"))
    return up_count / total.where(total > 0)


def _number(frame: pd.DataFrame, names: Iterable[str]) -> pd.Series:
    column = _first_column(frame, names)
    if column is None:
        return pd.Series(np.nan, index=frame.index, dtype="float64")
    return pd.to_numeric(frame[column], errors="coerce")


def _boolean(frame: pd.DataFrame, names: Iterable[str]) -> pd.Series:
    column = _first_column(frame, names)
    if column is None:
        return pd.Series(False, index=frame.index, dtype="bool")
    truthy = {"1", "true", "yes", "y", "是"}
    return frame[column].map(lambda value: str(value).strip().lower() in truthy).fillna(False)


def _observed_index_symbols(frame: pd.DataFrame) -> set[str]:
    return set(_observed_index_symbol_series(frame).dropna().astype(str))


def _observed_index_symbol_series(frame: pd.DataFrame) -> pd.Series:
    column = _first_column(frame, _SYMBOL_COLUMNS)
    if column is not None:
        return frame[column].map(_symbol_digits)
    name_column = _first_column(frame, ("name", "index_name", "名称"))
    if name_column is None:
        return pd.Series("", index=frame.index, dtype="object")
    names = {
        "上证指数": "000001",
        "深证成指": "399001",
        "创业板指": "399006",
        "沪深300": "000300",
        "中证1000": "000852",
    }
    return frame[name_column].map(lambda value: names.get(str(value).replace(" ", ""), ""))


def _explicit_coverage(frame: pd.DataFrame) -> float | None:
    values = _number(frame, ("coverage_ratio", "quote_coverage", "stock_coverage_ratio"))
    valid = values[(values >= 0) & (values <= 1)]
    return float(valid.min()) if not valid.empty else None


def _timestamps(frame: pd.DataFrame) -> list[datetime]:
    if "__analysis_time" not in frame:
        return []
    result: list[datetime] = []
    for value in frame["__analysis_time"].dropna():
        timestamp = pd.Timestamp(value)
        result.append(timestamp.to_pydatetime())
    return result


def _data_sources(frames: Iterable[pd.DataFrame]) -> tuple[str, ...]:
    sources: set[str] = set()
    has_data = False
    for frame in frames:
        if frame.empty:
            continue
        has_data = True
        column = _first_column(frame, ("data_source", "source"))
        if column is not None:
            sources.update(str(value) for value in frame[column].dropna().unique() if str(value))
    if has_data and not sources:
        sources.add("UNKNOWN")
    return tuple(sorted(sources))


def _result_trade_date(index_data: pd.DataFrame, stock_data: pd.DataFrame, fallback: date) -> date:
    for frame in (stock_data, index_data):
        column = _first_column(frame, _DATE_COLUMNS)
        if column is not None:
            values = pd.to_datetime(frame[column], errors="coerce").dropna()
            if not values.empty:
                return date.fromisoformat(str(values.max())[:10])
        timestamps = _timestamps(frame)
        if timestamps:
            return max(timestamps).date()
    return fallback


def _session_progress(value: time) -> float:
    minutes = value.hour * 60 + value.minute + value.second / 60.0
    if minutes < 570:
        return 0.0
    if minutes <= 690:
        return (minutes - 570.0) / 240.0
    if minutes < 780:
        return 0.5
    if minutes <= 900:
        return (120.0 + minutes - 780.0) / 240.0
    return 1.0


def _in_trading_session(value: time) -> bool:
    return time(9, 30) <= value <= time(11, 30) or time(13, 0) <= value <= time(15, 0)


def _local_datetime(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=_TZ)
    return value.astimezone(_TZ)


def _parse_timestamp(value: object) -> pd.Timestamp:
    try:
        parsed = pd.Timestamp(value)
    except (TypeError, ValueError):
        return pd.NaT
    if pd.isna(parsed):
        return pd.NaT
    if parsed.tzinfo is None:
        return parsed.tz_localize(_TZ)
    return parsed.tz_convert(_TZ)


def _symbol_digits(value: object) -> str:
    digits = "".join(character for character in str(value) if character.isdigit())
    return digits[-6:].zfill(6) if digits else ""


def _first_column(frame: pd.DataFrame, names: Iterable[str]) -> str | None:
    return next((name for name in names if name in frame.columns), None)


def _setting(config: dict[str, Any], key: str, default: Any, section: str | None = None) -> Any:
    if section:
        nested = config.get(section)
        if isinstance(nested, dict) and key in nested:
            return nested[key]
    return config.get(key, default)


def _metric_float(metrics: dict[str, MetricValue], key: str) -> float:
    value = metrics.get(key)
    return float(value) if isinstance(value, (int, float)) else 0.0


def _metric_optional_float(metrics: dict[str, MetricValue], key: str) -> float | None:
    value = metrics.get(key)
    return float(value) if isinstance(value, (int, float)) else None


def _clamp(value: float) -> float:
    return round(min(100.0, max(0.0, value)), 2)


def _unique(items: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(item for item in items if item))
