from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class Evidence(BaseModel):
    """Structured, source-bound evidence safe for the reasoning layer."""

    model_config = ConfigDict(extra="forbid")
    evidence_type: str
    title: str
    value: dict[str, Any]
    source_table: str
    source_record_id: str | None = None
    data_source: str
    trust_score: float = Field(ge=0, le=1)
    freshness_status: Literal["CURRENT", "HISTORICAL", "DEGRADED"]


class Hypothesis(BaseModel):
    """A falsifiable market scenario, never an executable order."""

    model_config = ConfigDict(extra="forbid")
    name: str
    support_score: float = Field(ge=0, le=1)
    evidence: list[str]
    confirmation: list[str]
    invalidation: list[str]
    rule_response: list[str]


class CopilotReasoning(BaseModel):
    """Auditable advisory output with execution authority permanently disabled."""

    model_config = ConfigDict(extra="forbid")
    trade_date: str
    as_of_time: str
    engine_name: str
    engine_version: str
    input_hash: str
    config_hash: str
    stance: Literal["OPPORTUNITY_WATCH", "WAIT", "DEFENSIVE", "SYSTEM_HALT"]
    market_regime: Literal["RISK_ON", "NEUTRAL", "RISK_OFF", "HALT"]
    confidence: float = Field(ge=0, le=1)
    advisory_only: Literal[True] = True
    execution_authority: Literal["NONE"] = "NONE"
    requires_human_confirmation: Literal[True] = True
    summary: str
    evidence: list[Evidence]
    hypotheses: list[Hypothesis]
    recommended_actions: list[str]
    prohibited_actions: list[str]
    limitations: list[str]
    status: Literal["COMPLETE", "HALTED"]
