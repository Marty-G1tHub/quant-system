from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import TYPE_CHECKING, Any

from quant_system.clock import iso_now
from quant_system.copilot.engine import build_copilot_reasoning
from quant_system.copilot.report import generate_copilot_report

if TYPE_CHECKING:
    from quant_system.jobs.context import AppContext


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def run_copilot(context: AppContext, target: date) -> dict[str, Any]:
    """Generate and persist a read-only Trading Copilot reasoning cycle."""

    reasoning = build_copilot_reasoning(context.database, context.settings, target)
    identity = f"{reasoning.trade_date}|{reasoning.as_of_time}|{reasoning.engine_version}|{reasoning.input_hash}"
    reasoning_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32]
    timestamp = iso_now()
    context.database.execute(
        "INSERT INTO copilot_reasoning_runs(reasoning_id,trade_date,as_of_time,engine_name,"
        "engine_version,input_hash,config_hash,stance,market_regime,confidence,advisory_only,"
        "execution_authority,requires_human_confirmation,summary,evidence_json,hypotheses_json,"
        "recommended_actions_json,prohibited_actions_json,limitations_json,status,report_path,"
        "created_at,updated_at,timezone) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(reasoning_id) DO UPDATE SET confidence=excluded.confidence,"
        "summary=excluded.summary,evidence_json=excluded.evidence_json,"
        "hypotheses_json=excluded.hypotheses_json,recommended_actions_json=excluded.recommended_actions_json,"
        "prohibited_actions_json=excluded.prohibited_actions_json,limitations_json=excluded.limitations_json,"
        "status=excluded.status,updated_at=excluded.updated_at",
        (
            reasoning_id,
            reasoning.trade_date,
            reasoning.as_of_time,
            reasoning.engine_name,
            reasoning.engine_version,
            reasoning.input_hash,
            reasoning.config_hash,
            reasoning.stance,
            reasoning.market_regime,
            reasoning.confidence,
            1,
            "NONE",
            1,
            reasoning.summary,
            _dump([item.model_dump(mode="json") for item in reasoning.evidence]),
            _dump([item.model_dump(mode="json") for item in reasoning.hypotheses]),
            _dump(reasoning.recommended_actions),
            _dump(reasoning.prohibited_actions),
            _dump(reasoning.limitations),
            reasoning.status,
            None,
            timestamp,
            timestamp,
            "Asia/Shanghai",
        ),
    )
    evidence_rows = []
    for item in reasoning.evidence:
        value_json = _dump(item.value)
        content_hash = hashlib.sha256(value_json.encode("utf-8")).hexdigest()
        evidence_id = hashlib.sha256(
            f"{reasoning_id}|{item.evidence_type}|{item.source_table}|{item.source_record_id}|{content_hash}".encode()
        ).hexdigest()[:32]
        evidence_rows.append(
            (
                evidence_id,
                reasoning_id,
                reasoning.trade_date,
                reasoning.as_of_time,
                item.evidence_type,
                item.title,
                value_json,
                item.source_table,
                item.source_record_id,
                item.data_source,
                item.trust_score,
                item.freshness_status,
                content_hash,
                timestamp,
            )
        )
    context.database.executemany(
        "INSERT INTO intelligence_evidence(evidence_id,reasoning_id,trade_date,as_of_time,"
        "evidence_type,title,value_json,source_table,source_record_id,data_source,trust_score,"
        "freshness_status,content_hash,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(evidence_id) DO UPDATE SET trust_score=excluded.trust_score,"
        "freshness_status=excluded.freshness_status,value_json=excluded.value_json",
        evidence_rows,
    )
    report = generate_copilot_report(
        reasoning, context.settings.resolve(context.settings.app.paths.reports)
    )
    context.database.execute(
        "UPDATE copilot_reasoning_runs SET report_path=?,updated_at=? WHERE reasoning_id=?",
        (str(report), iso_now(), reasoning_id),
    )
    context.notifier.notify(
        "copilot_completed",
        f"Trading Copilot 完成: {reasoning.stance} / 执行权限 NONE",
        reasoning_id=reasoning_id,
        report=str(report),
    )
    return {
        "reasoning_id": reasoning_id,
        "trade_date": reasoning.trade_date,
        "as_of_time": reasoning.as_of_time,
        "stance": reasoning.stance,
        "market_regime": reasoning.market_regime,
        "confidence": reasoning.confidence,
        "status": reasoning.status,
        "evidence_count": len(reasoning.evidence),
        "hypothesis_count": len(reasoning.hypotheses),
        "advisory_only": True,
        "execution_authority": "NONE",
        "requires_human_confirmation": True,
        "report": str(report),
    }
