from __future__ import annotations

from dataclasses import dataclass

from quant_system.constants import MarketRegime


@dataclass(frozen=True)
class RegimeResult:
    regime: MarketRegime
    score: float
    reasons: list[str]


def classify_regime(
    metrics: dict[str, float | int | bool],
    *,
    max_drawdown_halt: float = 0.12,
    consecutive_loss_limit: int = 3,
) -> RegimeResult:
    if (
        bool(metrics.get("kill_switch"))
        or bool(metrics.get("all_data_sources_down"))
        or float(metrics.get("system_drawdown", 0)) >= max_drawdown_halt
    ):
        return RegimeResult(MarketRegime.HALT, -100.0, ["系统熔断、数据源不可用或回撤达到阈值"])
    if bool(metrics.get("loss_pause_active")):
        return RegimeResult(MarketRegime.RISK_OFF, -50.0, ["连续亏损后的暂停新开仓期"])
    score = 0.0
    reasons: list[str] = []
    if float(metrics.get("index_above_ma20_ratio", 0)) >= 0.67:
        score += 25
        reasons.append("主要指数多数高于 MA20")
    else:
        score -= 15
        reasons.append("主要指数趋势偏弱")
    up_ratio = float(metrics.get("market_up_ratio", 0.5))
    score += (up_ratio - 0.5) * 60
    if int(metrics.get("limit_down_count", 0)) >= 30:
        score -= 25
        reasons.append("跌停家数过多")
    if float(metrics.get("market_volatility", 0)) > 0.035:
        score -= 20
        reasons.append("市场波动率过高")
    if int(metrics.get("consecutive_loss_days", 0)) >= consecutive_loss_limit:
        return RegimeResult(
            MarketRegime.RISK_OFF,
            -50.0,
            [f"系统连续亏损达到{consecutive_loss_limit}日阈值"],
        )
    if score >= 20:
        regime = MarketRegime.RISK_ON
    elif score >= -15:
        regime = MarketRegime.NEUTRAL
    else:
        regime = MarketRegime.RISK_OFF
    return RegimeResult(regime, round(score, 2), reasons or ["市场指标中性"])
