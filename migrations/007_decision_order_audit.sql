CREATE TABLE IF NOT EXISTS strategy_decisions(
    decision_id TEXT PRIMARY KEY,
    trade_date TEXT NOT NULL,
    strategy_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    purpose TEXT NOT NULL,
    decision_time TEXT NOT NULL,
    market_data_hash TEXT NOT NULL,
    config_hash TEXT NOT NULL,
    rule_version TEXT NOT NULL,
    status TEXT NOT NULL,
    reason_code TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    timezone TEXT NOT NULL,
    UNIQUE(trade_date,strategy_id,symbol,side,purpose,market_data_hash,config_hash)
);
CREATE INDEX IF NOT EXISTS idx_strategy_decisions_date
ON strategy_decisions(trade_date,strategy_id,status);

CREATE TABLE IF NOT EXISTS allocation_decisions(
    allocation_id TEXT PRIMARY KEY,
    decision_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    rank_no INTEGER NOT NULL,
    requested_weight REAL NOT NULL,
    risk_scaled_weight REAL NOT NULL,
    cash_scaled_weight REAL NOT NULL,
    rounded_weight REAL NOT NULL,
    rounded_quantity INTEGER NOT NULL,
    allocated_value REAL NOT NULL,
    unallocated_cash REAL NOT NULL,
    reason_codes_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY(decision_id) REFERENCES strategy_decisions(decision_id),
    UNIQUE(decision_id,symbol)
);

ALTER TABLE orders ADD COLUMN decision_id TEXT;
ALTER TABLE orders ADD COLUMN remaining_quantity INTEGER NOT NULL DEFAULT 0;
ALTER TABLE orders ADD COLUMN acknowledged_at TEXT;
ALTER TABLE orders ADD COLUMN attempt_no INTEGER NOT NULL DEFAULT 1;
ALTER TABLE orders ADD COLUMN quote_event_time TEXT;
ALTER TABLE orders ADD COLUMN quote_receive_time TEXT;
ALTER TABLE orders ADD COLUMN rule_version TEXT;
ALTER TABLE orders ADD COLUMN config_hash TEXT;
ALTER TABLE orders ADD COLUMN reason_code TEXT;
UPDATE orders
SET remaining_quantity = MAX(0, quantity - filled_quantity)
WHERE remaining_quantity = 0 AND quantity > filled_quantity;
CREATE INDEX IF NOT EXISTS idx_orders_decision ON orders(decision_id,status);

CREATE TABLE IF NOT EXISTS order_events(
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id TEXT NOT NULL,
    client_order_id TEXT NOT NULL,
    sequence_no INTEGER NOT NULL,
    from_state TEXT,
    to_state TEXT NOT NULL,
    event_time TEXT NOT NULL,
    broker_order_id TEXT,
    filled_quantity INTEGER NOT NULL,
    remaining_quantity INTEGER NOT NULL,
    average_price REAL,
    reason_code TEXT NOT NULL,
    details_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY(order_id) REFERENCES orders(order_id),
    UNIQUE(order_id,sequence_no)
);
CREATE INDEX IF NOT EXISTS idx_order_events_client
ON order_events(client_order_id,event_time,sequence_no);
