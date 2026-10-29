-- 公司行为（除权除息）事件：只有两源一致的事件 status='CONFIRMED' 才会调整持仓；
-- UNCONFIRMED 只告警、不调整。比例口径均为「每 1 股」（不是每 10 股）。
CREATE TABLE IF NOT EXISTS corporate_action_events(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL,
    ex_date TEXT NOT NULL,
    record_date TEXT,
    pay_date TEXT,
    report_period TEXT,
    cash_per_share REAL NOT NULL DEFAULT 0,
    bonus_per_share REAL NOT NULL DEFAULT 0,
    transfer_per_share REAL NOT NULL DEFAULT 0,
    status TEXT NOT NULL CHECK(status IN ('CONFIRMED','UNCONFIRMED')),
    sources_json TEXT NOT NULL DEFAULT '[]',
    fetched_at TEXT NOT NULL,
    record_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(symbol, ex_date)
);
CREATE INDEX IF NOT EXISTS idx_corporate_action_events_date
ON corporate_action_events(ex_date, symbol);

-- 模拟盘已应用的公司行为台账（幂等：同一持仓同一事件只应用一次）
CREATE TABLE IF NOT EXISTS corporate_action_applications(
    symbol TEXT NOT NULL,
    ex_date TEXT NOT NULL,
    quantity_before INTEGER NOT NULL,
    quantity_after INTEGER NOT NULL,
    average_cost_before REAL NOT NULL,
    average_cost_after REAL NOT NULL,
    cash_in REAL NOT NULL,
    tax REAL NOT NULL,
    details_json TEXT NOT NULL DEFAULT '{}',
    applied_at TEXT NOT NULL,
    PRIMARY KEY(symbol, ex_date)
);
