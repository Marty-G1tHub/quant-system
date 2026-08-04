from __future__ import annotations

import hashlib
import json
import math
from datetime import date
from typing import Any, Literal, cast

from quant_system.clock import iso_now
from quant_system.database import Database
from quant_system.exceptions import DataQualityError

EVALUATION_VERSION = "copilot_feedback_v1"
OutcomeStatus = Literal["SUPPORTED", "INVALIDATED", "INCONCLUSIVE"]


def _json(raw: Any, default: Any) -> Any:
    if not isinstance(raw, str):
        return raw if raw is not None else default
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return default


def _number(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _ratio(summary: dict[str, Any], metrics: dict[str, Any]) -> float | None:
    return _number(metrics.get("market_up_ratio") or summary.get("advancing_ratio"))


def _hypothesis_outcome(
    name: str,
    next_regime: str,
    next_ratio: float | None,
    score_delta: float | None,
) -> tuple[OutcomeStatus, list[str]]:
    if name.startswith("基准情景"):
        if next_regime in {"RISK_OFF", "HALT"} or (next_ratio is not None and next_ratio < 0.40):
            return "INVALIDATED", ["下一交易日市场进入防御状态或上涨比例低于 40%"]
        if next_regime in {"RISK_ON", "NEUTRAL"} and (score_delta is None or score_delta >= -5):
            return "SUPPORTED", ["下一交易日市场状态未明显恶化且评分降幅未超过 5 分"]
    elif name.startswith("强化情景"):
        if (
            next_ratio is not None
            and next_ratio >= 0.65
            and (score_delta is None or score_delta >= 0)
        ):
            return "SUPPORTED", ["下一交易日上涨比例达到 65% 且市场评分未下降"]
        if (next_ratio is not None and next_ratio < 0.50) or (
            score_delta is not None and score_delta <= -10
        ):
            return "INVALIDATED", ["下一交易日扩散不足或市场评分下降至少 10 分"]
    elif name.startswith("风险情景"):
        if (
            next_regime in {"RISK_OFF", "HALT"}
            or (next_ratio is not None and next_ratio < 0.40)
            or (score_delta is not None and score_delta <= -10)
        ):
            return "SUPPORTED", ["下一交易日出现防御状态、宽度收缩或评分显著下降"]
        if (
            next_regime == "RISK_ON"
            and next_ratio is not None
            and next_ratio >= 0.65
            and (score_delta is None or score_delta >= 0)
        ):
            return "INVALIDATED", ["下一交易日风险偏好与市场扩散同步改善"]
    return "INCONCLUSIVE", ["下一交易日观测未达到预设支持或证伪阈值"]


def review_copilot_reasoning(
    database: Database,
    reasoning_id: str,
    through_date: date,
) -> dict[str, Any]:
    """Append an objective next-session review without changing the original reasoning."""

    reasoning = database.fetch_one(
        "SELECT * FROM copilot_reasoning_runs WHERE reasoning_id=?", (reasoning_id,)
    )
    if not reasoning:
        raise DataQualityError(f"找不到 Copilot 认知记录: {reasoning_id}")
    next_summary = database.fetch_one(
        "SELECT * FROM market_daily_summaries WHERE trade_date>? AND trade_date<=? "
        "AND is_complete=1 ORDER BY trade_date LIMIT 1",
        (str(reasoning["trade_date"]), through_date.isoformat()),
    )
    if not next_summary:
        raise DataQualityError(
            f"{reasoning['trade_date']} 之后尚无完整交易日，不能提前生成后验结论"
        )
    baseline = database.fetch_one(
        "SELECT * FROM market_daily_summaries WHERE trade_date=? AND is_complete=1",
        (str(reasoning["trade_date"]),),
    )
    if not baseline:
        raise DataQualityError("原认知交易日缺少完整盘后摘要，无法统一口径复盘")

    base_metrics = _json(baseline.get("metrics_json"), {})
    next_metrics = _json(next_summary.get("metrics_json"), {})
    base_score = _number(baseline.get("score"))
    next_score = _number(next_summary.get("score"))
    score_delta = (
        round(next_score - base_score, 4)
        if base_score is not None and next_score is not None
        else None
    )
    base_ratio = _ratio(baseline, base_metrics)
    next_ratio = _ratio(next_summary, next_metrics)
    hypotheses = _json(reasoning.get("hypotheses_json"), [])
    results: list[dict[str, Any]] = []
    for hypothesis in hypotheses if isinstance(hypotheses, list) else []:
        name = str(hypothesis.get("name") or "未命名情景")
        status, reasons = _hypothesis_outcome(
            name, str(next_summary.get("market_regime")), next_ratio, score_delta
        )
        results.append(
            {
                "name": name,
                "original_support_score": hypothesis.get("support_score"),
                "status": status,
                "reasons": reasons,
            }
        )
    ranked = sorted(
        results,
        key=lambda item: float(item.get("original_support_score") or 0),
        reverse=True,
    )
    overall = cast(
        OutcomeStatus,
        ranked[0]["status"] if ranked else "INCONCLUSIVE",
    )
    outcome = {
        "observation_window": "NEXT_COMPLETED_TRADING_DAY",
        "reasoning_trade_date": reasoning["trade_date"],
        "observed_trade_date": next_summary["trade_date"],
        "baseline": {
            "regime": baseline.get("market_regime"),
            "score": base_score,
            "advancing_ratio": base_ratio,
        },
        "observed": {
            "regime": next_summary.get("market_regime"),
            "score": next_score,
            "advancing_ratio": next_ratio,
        },
        "changes": {
            "score_delta": score_delta,
            "advancing_ratio_delta": (
                round(next_ratio - base_ratio, 6)
                if base_ratio is not None and next_ratio is not None
                else None
            ),
        },
        "top_hypothesis_status": overall,
        "hypothesis_results": results,
        "execution_authority": "NONE",
    }
    lessons = [
        {
            "category": "CALIBRATION",
            "text": f"最高支持度情景的下一交易日结果为 {overall}；该结论只用于校准，不构成交易信号。",
        },
        {
            "category": "TEMPORAL_INTEGRITY",
            "text": "复盘仅使用原认知日之后首个已完成交易日的数据，未回写原始认知输入。",
        },
    ]
    outcome_json = json.dumps(outcome, ensure_ascii=False, sort_keys=True)
    lessons_json = json.dumps(lessons, ensure_ascii=False, sort_keys=True)
    outcome_hash = hashlib.sha256(outcome_json.encode("utf-8")).hexdigest()
    database.execute(
        "INSERT OR IGNORE INTO copilot_feedback(reasoning_id,review_date,outcome_json,"
        "lessons_json,human_rating,created_at,review_type,evaluation_version,"
        "source_trade_date,outcome_status,outcome_hash) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (
            reasoning_id,
            str(next_summary["trade_date"]),
            outcome_json,
            lessons_json,
            None,
            iso_now(),
            "AUTOMATIC",
            EVALUATION_VERSION,
            str(next_summary["trade_date"]),
            overall,
            outcome_hash,
        ),
    )
    row = database.fetch_one(
        "SELECT * FROM copilot_feedback WHERE reasoning_id=? AND review_date=? "
        "AND review_type='AUTOMATIC' AND evaluation_version=?",
        (reasoning_id, str(next_summary["trade_date"]), EVALUATION_VERSION),
    )
    if not row:
        raise RuntimeError("Copilot 后验记录写入失败")
    return {
        "feedback_id": int(row["id"]),
        "reasoning_id": reasoning_id,
        "review_date": row["review_date"],
        "source_trade_date": row["source_trade_date"],
        "outcome_status": row["outcome_status"],
        "evaluation_version": row["evaluation_version"],
        "outcome_hash": row["outcome_hash"],
        "outcome": _json(row["outcome_json"], {}),
        "lessons": _json(row["lessons_json"], []),
    }


def review_pending_copilot(database: Database, through_date: date) -> list[dict[str, Any]]:
    """Review every eligible reasoning run once its next complete session exists."""

    rows = database.fetch_all(
        "SELECT reasoning_id FROM copilot_reasoning_runs r WHERE trade_date<? "
        "AND NOT EXISTS(SELECT 1 FROM copilot_feedback f WHERE f.reasoning_id=r.reasoning_id "
        "AND f.review_type='AUTOMATIC' AND f.evaluation_version=?) ORDER BY trade_date",
        (through_date.isoformat(), EVALUATION_VERSION),
    )
    reviewed: list[dict[str, Any]] = []
    for row in rows:
        try:
            reviewed.append(
                review_copilot_reasoning(database, str(row["reasoning_id"]), through_date)
            )
        except DataQualityError:
            continue
    return reviewed
