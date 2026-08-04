from __future__ import annotations

from quant_system.analysis.models import QualityStatus
from quant_system.constants import MarketRegime

MetricValue = float | int | str | bool | None


def build_realtime_narrative(
    regime: MarketRegime,
    metrics: dict[str, MetricValue],
    quality_status: QualityStatus,
) -> tuple[str, tuple[str, ...], tuple[str, ...]]:
    """Build deterministic Chinese market commentary from disclosed metrics."""

    if quality_status == QualityStatus.HALT:
        return (
            "实时行情未通过数据质量门，暂停形成方向性结论。",
            ("核心行情覆盖率、新鲜度或来源可用性不满足分析要求",),
            ("当前结果不可作为尾盘策略继续评估的市场依据",),
        )

    index_change = _float(metrics, "index_avg_change_pct")
    up_ratio = _float(metrics, "market_up_ratio")
    amount_ratio = _optional_float(metrics, "projected_amount_to_5d_ratio")
    limit_up = _int(metrics, "limit_up_count")
    limit_down = _int(metrics, "limit_down_count")
    broken_rate = _float(metrics, "broken_limit_rate")
    sector_positive = _optional_float(metrics, "sector_positive_ratio")

    reasons: list[str] = []
    warnings: list[str] = []
    if index_change >= 0.5:
        reasons.append(f"五大指数平均上涨 {index_change:.2f}%，指数趋势偏强")
    elif index_change <= -0.5:
        reasons.append(f"五大指数平均下跌 {abs(index_change):.2f}%，指数承压")
    else:
        reasons.append(f"五大指数平均涨跌 {index_change:.2f}%，整体震荡")

    reasons.append(f"全市场上涨家数占比 {up_ratio:.1%}")
    if amount_ratio is None:
        warnings.append("缺少可比的 5 日量能基线，量能分项保持中性")
    else:
        direction = "放大" if amount_ratio >= 1.0 else "收缩"
        reasons.append(f"预估全天成交额为 5 日均值的 {amount_ratio:.2f} 倍，量能{direction}")
    reasons.append(f"涨停 {limit_up} 家、跌停 {limit_down} 家，炸板率 {broken_rate:.1%}")
    if sector_positive is not None:
        reasons.append(f"上涨行业占比 {sector_positive:.1%}")

    if index_change > 0.3 and up_ratio < 0.4:
        warnings.append("指数上涨但上涨家数不足 40%，存在权重拉动背离")
    if index_change < -0.3 and up_ratio > 0.6:
        warnings.append("指数下跌但多数个股上涨，存在指数与市场宽度背离")
    if broken_rate >= 0.4:
        warnings.append("炸板率较高，短线情绪不稳定")

    label = {
        MarketRegime.RISK_ON: "市场环境偏强，可继续评估尾盘候选股。",
        MarketRegime.NEUTRAL: "市场环境中性，建议降低仓位并优先考察流动性。",
        MarketRegime.RISK_OFF: "市场环境偏弱，暂停新开仓。",
        MarketRegime.HALT: "系统处于暂停状态。",
    }[regime]
    return label, tuple(reasons[:6]), tuple(warnings)


def build_eod_narrative(
    regime: MarketRegime,
    metrics: dict[str, MetricValue],
    quality_status: QualityStatus,
) -> tuple[str, tuple[str, ...], tuple[str, ...]]:
    """Build deterministic after-close commentary including 5/20-day baselines."""

    summary, reasons, warnings = build_realtime_narrative(regime, metrics, quality_status)
    if quality_status == QualityStatus.HALT:
        return "收盘数据未通过完整性校验，不生成市场方向结论。", reasons, warnings

    extra: list[str] = []
    amount_20d = _optional_float(metrics, "market_amount_to_20d_ratio")
    index_5d = _optional_float(metrics, "index_5d_return_pct")
    index_20d = _optional_float(metrics, "index_20d_return_pct")
    if index_5d is not None:
        extra.append(f"主要指数近 5 日平均收益 {index_5d:.2f}%")
    if index_20d is not None:
        extra.append(f"主要指数近 20 日平均收益 {index_20d:.2f}%")
    if amount_20d is not None:
        extra.append(f"当日成交额为 20 日均值的 {amount_20d:.2f} 倍")
    return f"盘后复盘：{summary}", tuple((list(reasons) + extra)[:6]), warnings


def _float(metrics: dict[str, MetricValue], key: str) -> float:
    value = metrics.get(key)
    return float(value) if isinstance(value, (int, float)) else 0.0


def _optional_float(metrics: dict[str, MetricValue], key: str) -> float | None:
    value = metrics.get(key)
    return float(value) if isinstance(value, (int, float)) else None


def _int(metrics: dict[str, MetricValue], key: str) -> int:
    value = metrics.get(key)
    return int(value) if isinstance(value, (int, float)) else 0
