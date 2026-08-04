from __future__ import annotations

import hashlib
import json
import math
from datetime import date
from typing import Any, Literal, cast

from quant_system.clock import now, parse_datetime
from quant_system.copilot.models import CopilotReasoning, Evidence, Hypothesis
from quant_system.database import Database
from quant_system.exceptions import DataQualityError
from quant_system.settings import Settings


def _json(raw: Any, default: Any) -> Any:
    if not isinstance(raw, str):
        return raw if raw is not None else default
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return default


def _number(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    return result if math.isfinite(result) else default


def _market_source(database: Database, target: date) -> dict[str, Any]:
    target_text = target.isoformat()
    summary = database.fetch_one(
        "SELECT * FROM market_daily_summaries WHERE trade_date=? AND is_complete=1",
        (target_text,),
    )
    if summary:
        summary["analysis_type"] = "EOD"
        summary["regime"] = summary.get("market_regime")
        summary["id"] = summary.get("analysis_result_id")
        return summary

    cutoff = now().isoformat() if target == now().date() else f"{target_text}T23:59:59+08:00"
    realtime = database.fetch_one(
        "SELECT * FROM market_analysis_results WHERE trade_date=? "
        "AND julianday(as_of_time)<=julianday(?) "
        "ORDER BY as_of_time DESC,id DESC LIMIT 1",
        (target_text, cutoff),
    )
    if realtime:
        return realtime
    raise DataQualityError(f"{target_text} 没有可供 Copilot 使用的时点市场分析")


def _memory(database: Database, target: date, days: int) -> dict[str, Any]:
    rows = database.fetch_all(
        "SELECT trade_date,market_regime,score,confidence,advancing_ratio,total_amount "
        "FROM market_daily_summaries WHERE trade_date<=? AND is_complete=1 "
        "ORDER BY trade_date DESC LIMIT ?",
        (target.isoformat(), days),
    )
    regimes = [str(row["market_regime"]) for row in rows]
    scores = [_number(row.get("score")) for row in rows]
    risk_days = sum(item in {"RISK_OFF", "HALT"} for item in regimes)
    return {
        "sample_days": len(rows),
        "average_score": round(sum(scores) / len(scores), 2) if scores else None,
        "risk_off_or_halt_days": risk_days,
        "latest_regimes": regimes[:5],
    }


def _evidence(
    database: Database, source: dict[str, Any], target: date, settings: Settings
) -> list[Evidence]:
    metrics = _json(source.get("metrics_json"), {})
    quality = _json(source.get("quality_json"), {})
    reasons = _json(source.get("reasons_json"), [])
    risks = _json(source.get("risks_json"), [])
    as_of = str(source["as_of_time"])
    confidence = max(0.0, min(1.0, _number(source.get("confidence"))))
    quality_status = str(quality.get("status") or "UNKNOWN")
    base_trust = confidence if quality_status == "GOOD" else min(confidence, 0.5)
    source_table = (
        "market_daily_summaries"
        if source.get("analysis_type") == "EOD"
        else "market_analysis_results"
    )
    source_id = str(source.get("id") or target.isoformat())
    data_source = str(source.get("data_source") or "unknown")
    items = [
        Evidence(
            evidence_type="MARKET_STATE",
            title="市场状态与质量门",
            value={
                "regime": source.get("regime"),
                "score": _number(source.get("score")),
                "confidence": confidence,
                "quality": quality_status,
                "reasons": reasons,
                "risks": risks,
            },
            source_table=source_table,
            source_record_id=source_id,
            data_source=data_source,
            trust_score=base_trust,
            freshness_status="CURRENT",
        ),
        Evidence(
            evidence_type="MARKET_BREADTH",
            title="市场宽度",
            value={
                "up_ratio": _number(
                    metrics.get("market_up_ratio"), _number(source.get("advancing_ratio"))
                ),
                "up_count": int(_number(metrics.get("up_count"), _number(source.get("up_count")))),
                "down_count": int(
                    _number(metrics.get("down_count"), _number(source.get("down_count")))
                ),
                "median_change_pct": _number(metrics.get("market_median_change_pct")),
            },
            source_table=source_table,
            source_record_id=source_id,
            data_source=data_source,
            trust_score=base_trust,
            freshness_status="CURRENT",
        ),
        Evidence(
            evidence_type="TREND_LIQUIDITY_SENTIMENT",
            title="趋势、量能与短线情绪",
            value={
                "index_5d_return_pct": metrics.get("index_5d_return_pct"),
                "index_20d_return_pct": metrics.get("index_20d_return_pct"),
                "market_amount": metrics.get("market_amount") or source.get("total_amount"),
                "amount_to_20d_ratio": metrics.get("market_amount_to_20d_ratio"),
                "limit_up_count": int(
                    _number(metrics.get("limit_up_count"), _number(source.get("limit_up_count")))
                ),
                "limit_down_count": int(
                    _number(
                        metrics.get("limit_down_count"), _number(source.get("limit_down_count"))
                    )
                ),
                "broken_limit_rate": metrics.get("broken_limit_rate"),
            },
            source_table=source_table,
            source_record_id=source_id,
            data_source=data_source,
            trust_score=base_trust,
            freshness_status="CURRENT",
        ),
    ]

    sectors = database.fetch_all(
        "SELECT sector_code,sector_name,rank_no,change_pct,advancing_ratio,limit_up_count "
        "FROM sector_rotation_snapshots WHERE trade_date=? AND analysis_type=? "
        "AND julianday(as_of_time)<=julianday(?) ORDER BY as_of_time DESC,rank_no LIMIT 10",
        (target.isoformat(), str(source.get("analysis_type") or "REALTIME"), as_of),
    )
    if sectors:
        items.append(
            Evidence(
                evidence_type="SECTOR_ROTATION",
                title="领先行业与扩散",
                value={"leaders": sectors},
                source_table="sector_rotation_snapshots",
                source_record_id=f"{target.isoformat()}:{as_of}",
                data_source="local_market_aggregate",
                trust_score=base_trust,
                freshness_status="CURRENT",
            )
        )

    account = database.fetch_one(
        "SELECT trade_date,event_time,equity,cash,market_value,drawdown,data_source "
        "FROM account_snapshots WHERE trade_date<=? AND julianday(event_time)<=julianday(?) "
        "ORDER BY event_time DESC,id DESC LIMIT 1",
        (target.isoformat(), as_of),
    )
    if account:
        items.append(
            Evidence(
                evidence_type="ACCOUNT_STATE",
                title="账户风险状态",
                value=account,
                source_table="account_snapshots",
                source_record_id=str(account.get("event_time")),
                data_source=str(account.get("data_source") or "local"),
                trust_score=1.0,
                freshness_status=(
                    "CURRENT" if account.get("trade_date") == target.isoformat() else "HISTORICAL"
                ),
            )
        )

    memory = _memory(database, target, settings.copilot.memory_trade_days)
    items.append(
        Evidence(
            evidence_type="SYSTEM_MEMORY",
            title="近期市场状态记忆",
            value=memory,
            source_table="market_daily_summaries",
            source_record_id=f"through:{target.isoformat()}",
            data_source="local_sqlite",
            trust_score=1.0,
            freshness_status="HISTORICAL",
        )
    )
    return items


def _hypotheses(regime: str, metrics: dict[str, Any], evidence: list[Evidence]) -> list[Hypothesis]:
    up_ratio = _number(metrics.get("market_up_ratio"))
    broken = _number(metrics.get("broken_limit_rate"))
    names = [item.title for item in evidence]
    continuation_support = 0.72 if regime == "RISK_ON" else 0.55 if regime == "NEUTRAL" else 0.30
    if up_ratio >= 0.65:
        continuation_support += 0.08
    if broken >= 0.45:
        continuation_support -= 0.10
    continuation_support = max(0.05, min(0.95, continuation_support))
    hypotheses = [
        Hypothesis(
            name="基准情景：当前市场状态延续",
            support_score=continuation_support,
            evidence=names[:4],
            confirmation=["核心指数与市场宽度方向保持一致", "领先行业上涨比例维持且成交质量未恶化"],
            invalidation=[
                "市场宽度跌破 40%",
                "MarketRegime 降为 RISK_OFF 或 HALT",
                "数据质量门降级",
            ],
            rule_response=["仅继续运行现有确定性候选筛选", "仓位仍由 MarketRegime 与风险引擎计算"],
        ),
        Hypothesis(
            name="强化情景：资金扩散推动风险偏好上升",
            support_score=max(0.05, min(0.9, 0.35 + max(up_ratio - 0.5, 0))),
            evidence=["市场宽度", "领先行业与扩散", "趋势、量能与短线情绪"],
            confirmation=[
                "上涨家数比例高于 65%",
                "行业上涨扩散且炸板率下降",
                "成交额相对历史基线改善",
            ],
            invalidation=[
                "指数上涨但市场宽度持续收缩",
                "炸板率快速上升",
                "领先行业仅由少数权重股驱动",
            ],
            rule_response=["允许策略按原阈值评估候选", "禁止因主观乐观提高单股或总仓位上限"],
        ),
        Hypothesis(
            name="风险情景：情绪背离后快速退潮",
            support_score=max(0.05, min(0.9, 0.25 + broken * 0.6 + max(0.5 - up_ratio, 0))),
            evidence=["趋势、量能与短线情绪", "市场宽度", "账户风险状态"],
            confirmation=["炸板率高于 45%", "上涨家数明显下降", "指数与个股方向背离"],
            invalidation=["市场宽度和行业扩散同步改善", "跌停数量维持低位且量能健康"],
            rule_response=["切换为降低风险或禁止新增仓位", "保留撤单、对账和必要平仓"],
        ),
    ]
    return hypotheses


def build_copilot_reasoning(
    database: Database, settings: Settings, target: date
) -> CopilotReasoning:
    """Build a deterministic, point-in-time Copilot opinion without execution authority."""

    if not settings.copilot.enabled:
        raise DataQualityError("Trading Copilot 已在配置中关闭")
    source = _market_source(database, target)
    as_of = str(source["as_of_time"])
    if parse_datetime(as_of).date() != target:
        raise DataQualityError("Copilot 输入时点与目标交易日不一致")
    evidence = _evidence(database, source, target, settings)
    minimum_trust = settings.copilot.minimum_evidence_trust
    weak = [item.title for item in evidence if item.trust_score < minimum_trust]
    metrics = _json(source.get("metrics_json"), {})
    regime = str(source.get("regime") or source.get("market_regime") or "HALT")
    confidence = max(0.0, min(1.0, _number(source.get("confidence"))))
    quality = _json(source.get("quality_json"), {})
    halted = regime == "HALT" or str(quality.get("status")) == "HALT" or bool(weak)
    stance = {
        "RISK_ON": "OPPORTUNITY_WATCH",
        "NEUTRAL": "WAIT",
        "RISK_OFF": "DEFENSIVE",
        "HALT": "SYSTEM_HALT",
    }.get(regime, "SYSTEM_HALT")
    if halted:
        stance = "SYSTEM_HALT"
    stance_value = cast(Literal["OPPORTUNITY_WATCH", "WAIT", "DEFENSIVE", "SYSTEM_HALT"], stance)
    regime_value = cast(
        Literal["RISK_ON", "NEUTRAL", "RISK_OFF", "HALT"],
        regime if regime in {"RISK_ON", "NEUTRAL", "RISK_OFF", "HALT"} else "HALT",
    )
    normalized = {
        "trade_date": target.isoformat(),
        "as_of_time": as_of,
        "engine_version": settings.copilot.engine_version,
        "evidence": [item.model_dump(mode="json") for item in evidence],
    }
    input_hash = hashlib.sha256(
        json.dumps(normalized, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()
    hypotheses = _hypotheses(regime, metrics, evidence)[: settings.copilot.max_hypotheses]
    summary_map = {
        "OPPORTUNITY_WATCH": "市场证据偏积极，可继续调用既有规则评估候选，但 Copilot 不拥有下单权。",
        "WAIT": "市场证据中性，优先等待确认并降低风险预算。",
        "DEFENSIVE": "市场证据偏弱，建议停止新增风险敞口并保留必要退出能力。",
        "SYSTEM_HALT": "证据质量或系统状态未通过门槛，停止形成可执行方向判断。",
    }
    recommended = {
        "OPPORTUNITY_WATCH": [
            "继续运行确定性候选过滤和评分",
            "用实时快照再次确认价格、流动性与信号有效期",
        ],
        "WAIT": ["缩减策略风险预算", "等待市场宽度、量能和行业扩散形成一致确认"],
        "DEFENSIVE": ["禁止新增仓位", "执行对账、撤单和符合规则的保护性退出"],
        "SYSTEM_HALT": ["停止新增仓位", "修复数据质量或系统状态后重新生成认知报告"],
    }[stance]
    limitations = [
        "当前为确定性认知引擎，不使用外部大模型，也不宣称预测价格方向",
        "公开免费数据可能延迟、缺失或发生字段变更",
        "历史股票名称与 ST 状态并非完整逐日快照，历史解释存在边界",
        "情景支持分是启发式证据强度，不是统计概率或收益承诺",
    ]
    if weak:
        limitations.append("低于可信度阈值的证据：" + "、".join(weak))
    return CopilotReasoning(
        trade_date=target.isoformat(),
        as_of_time=as_of,
        engine_name=settings.copilot.engine_name,
        engine_version=settings.copilot.engine_version,
        input_hash=input_hash,
        config_hash=settings.config_hash,
        stance=stance_value,
        market_regime=regime_value,
        confidence=confidence,
        summary=summary_map[stance],
        evidence=evidence,
        hypotheses=hypotheses,
        recommended_actions=recommended,
        prohibited_actions=[
            "Copilot 不得生成、提交、修改或重复发送任何委托",
            "不得绕过 KILL_SWITCH、交易窗口、T+1、账户权限或风险引擎",
            "不得因自然语言结论提高配置中的仓位、追价或滑点上限",
        ],
        limitations=limitations,
        status="HALTED" if halted else "COMPLETE",
    )
