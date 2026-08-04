CREATE TABLE IF NOT EXISTS copilot_reasoning_runs(
    reasoning_id TEXT PRIMARY KEY,
    trade_date TEXT NOT NULL,
    as_of_time TEXT NOT NULL,
    engine_name TEXT NOT NULL,
    engine_version TEXT NOT NULL,
    input_hash TEXT NOT NULL,
    config_hash TEXT NOT NULL,
    stance TEXT NOT NULL CHECK(stance IN ('OPPORTUNITY_WATCH','WAIT','DEFENSIVE','SYSTEM_HALT')),
    market_regime TEXT NOT NULL CHECK(market_regime IN ('RISK_ON','NEUTRAL','RISK_OFF','HALT')),
    confidence REAL NOT NULL CHECK(confidence >= 0 AND confidence <= 1),
    advisory_only INTEGER NOT NULL CHECK(advisory_only = 1),
    execution_authority TEXT NOT NULL CHECK(execution_authority = 'NONE'),
    requires_human_confirmation INTEGER NOT NULL CHECK(requires_human_confirmation = 1),
    summary TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    hypotheses_json TEXT NOT NULL,
    recommended_actions_json TEXT NOT NULL,
    prohibited_actions_json TEXT NOT NULL,
    limitations_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('COMPLETE','HALTED')),
    report_path TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    timezone TEXT NOT NULL DEFAULT 'Asia/Shanghai',
    UNIQUE(trade_date,as_of_time,engine_version,input_hash)
);

CREATE INDEX IF NOT EXISTS idx_copilot_reasoning_trade_asof
ON copilot_reasoning_runs(trade_date,as_of_time DESC);

CREATE TABLE IF NOT EXISTS intelligence_evidence(
    evidence_id TEXT PRIMARY KEY,
    reasoning_id TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    as_of_time TEXT NOT NULL,
    evidence_type TEXT NOT NULL,
    title TEXT NOT NULL,
    value_json TEXT NOT NULL,
    source_table TEXT NOT NULL,
    source_record_id TEXT,
    data_source TEXT NOT NULL,
    trust_score REAL NOT NULL CHECK(trust_score >= 0 AND trust_score <= 1),
    freshness_status TEXT NOT NULL CHECK(freshness_status IN ('CURRENT','HISTORICAL','DEGRADED')),
    content_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY(reasoning_id) REFERENCES copilot_reasoning_runs(reasoning_id)
);

CREATE INDEX IF NOT EXISTS idx_intelligence_evidence_reasoning
ON intelligence_evidence(reasoning_id,evidence_type);

CREATE INDEX IF NOT EXISTS idx_intelligence_evidence_trade
ON intelligence_evidence(trade_date,as_of_time DESC);

CREATE TABLE IF NOT EXISTS copilot_feedback(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reasoning_id TEXT NOT NULL,
    review_date TEXT NOT NULL,
    outcome_json TEXT NOT NULL,
    lessons_json TEXT NOT NULL,
    human_rating INTEGER CHECK(human_rating IS NULL OR (human_rating >= 1 AND human_rating <= 5)),
    created_at TEXT NOT NULL,
    FOREIGN KEY(reasoning_id) REFERENCES copilot_reasoning_runs(reasoning_id)
);

CREATE INDEX IF NOT EXISTS idx_copilot_feedback_reasoning
ON copilot_feedback(reasoning_id,review_date DESC);

