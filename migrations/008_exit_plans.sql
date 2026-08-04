CREATE TABLE IF NOT EXISTS exit_plans(
    plan_id TEXT PRIMARY KEY,
    decision_id TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    symbol TEXT NOT NULL,
    mode TEXT NOT NULL,
    total_quantity INTEGER NOT NULL,
    remaining_quantity INTEGER NOT NULL,
    reference_price REAL,
    limit_price REAL,
    limit_down REAL,
    status TEXT NOT NULL,
    retry_count INTEGER NOT NULL DEFAULT 0,
    active_order_id TEXT,
    reason_code TEXT NOT NULL,
    rule_version TEXT NOT NULL,
    config_hash TEXT NOT NULL,
    planned_at TEXT NOT NULL,
    submitted_at TEXT,
    result_checked_at TEXT,
    next_retry_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    timezone TEXT NOT NULL,
    FOREIGN KEY(decision_id) REFERENCES strategy_decisions(decision_id),
    FOREIGN KEY(active_order_id) REFERENCES orders(order_id),
    UNIQUE(trade_date,symbol)
);
CREATE INDEX IF NOT EXISTS idx_exit_plans_status
ON exit_plans(trade_date,status,next_retry_at);

CREATE TABLE IF NOT EXISTS exit_decisions(
    exit_decision_id TEXT PRIMARY KEY,
    plan_id TEXT NOT NULL,
    decision_time TEXT NOT NULL,
    phase TEXT NOT NULL,
    action TEXT NOT NULL,
    priority INTEGER NOT NULL,
    quantity INTEGER NOT NULL,
    reference_price REAL,
    estimated_net_return REAL,
    highest_tradable_price REAL,
    trailing_activated INTEGER NOT NULL DEFAULT 0,
    reason_code TEXT NOT NULL,
    market_data_hash TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY(plan_id) REFERENCES exit_plans(plan_id),
    UNIQUE(plan_id,decision_time,phase)
);

CREATE TABLE IF NOT EXISTS exit_attempts(
    attempt_id TEXT PRIMARY KEY,
    plan_id TEXT NOT NULL,
    attempt_no INTEGER NOT NULL,
    phase TEXT NOT NULL,
    client_order_id TEXT NOT NULL UNIQUE,
    order_id TEXT,
    requested_quantity INTEGER NOT NULL,
    filled_quantity INTEGER NOT NULL DEFAULT 0,
    remaining_quantity INTEGER NOT NULL,
    limit_price REAL,
    quote_event_time TEXT,
    quote_receive_time TEXT,
    status TEXT NOT NULL,
    reason_code TEXT NOT NULL,
    submitted_at TEXT,
    checked_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(plan_id) REFERENCES exit_plans(plan_id),
    FOREIGN KEY(order_id) REFERENCES orders(order_id),
    UNIQUE(plan_id,attempt_no)
);
CREATE INDEX IF NOT EXISTS idx_exit_attempts_plan
ON exit_attempts(plan_id,attempt_no,status);

ALTER TABLE positions ADD COLUMN highest_tradable_price REAL;
ALTER TABLE positions ADD COLUMN holding_trading_days INTEGER NOT NULL DEFAULT 0;
ALTER TABLE positions ADD COLUMN trailing_activated INTEGER NOT NULL DEFAULT 0;
ALTER TABLE positions ADD COLUMN partial_exit_completed INTEGER NOT NULL DEFAULT 0;
ALTER TABLE positions ADD COLUMN exit_state TEXT;
ALTER TABLE positions ADD COLUMN last_exit_attempt_at TEXT;
