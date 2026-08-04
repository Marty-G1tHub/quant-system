CREATE TABLE IF NOT EXISTS minute_bars(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL,
    exchange TEXT NOT NULL,
    board TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    event_time TEXT NOT NULL,
    receive_time TEXT NOT NULL,
    interval_seconds INTEGER NOT NULL,
    session_phase TEXT NOT NULL,
    open REAL NOT NULL,
    high REAL NOT NULL,
    low REAL NOT NULL,
    close REAL NOT NULL,
    volume REAL NOT NULL,
    amount REAL NOT NULL,
    turnover REAL,
    previous_close REAL NOT NULL,
    raw_price INTEGER NOT NULL DEFAULT 1,
    adjusted_price REAL,
    theoretical_limit_up REAL,
    theoretical_limit_down REAL,
    price_tick REAL NOT NULL,
    suspension_status TEXT NOT NULL,
    listing_days INTEGER,
    stale_seconds REAL NOT NULL DEFAULT 0,
    validation_status TEXT NOT NULL,
    validation_codes_json TEXT NOT NULL DEFAULT '[]',
    source TEXT NOT NULL,
    source_record_id TEXT,
    fetched_at TEXT NOT NULL,
    timezone TEXT NOT NULL,
    UNIQUE(symbol,event_time,interval_seconds,source)
);
CREATE INDEX IF NOT EXISTS idx_minute_bars_replay
ON minute_bars(trade_date,symbol,event_time,validation_status);

CREATE TABLE IF NOT EXISTS market_data_validations(
    validation_id TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    event_time TEXT NOT NULL,
    receive_time TEXT NOT NULL,
    decision_time TEXT,
    source TEXT NOT NULL,
    status TEXT NOT NULL,
    reason_codes_json TEXT NOT NULL,
    market_data_hash TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    timezone TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_market_data_validations_lookup
ON market_data_validations(trade_date,symbol,status,event_time);

CREATE TABLE IF NOT EXISTS replay_orders(
    replay_order_id TEXT PRIMARY KEY,
    backtest_id TEXT NOT NULL,
    client_order_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    quantity INTEGER NOT NULL,
    filled_quantity INTEGER NOT NULL DEFAULT 0,
    remaining_quantity INTEGER NOT NULL,
    limit_price REAL NOT NULL,
    submitted_at TEXT NOT NULL,
    status TEXT NOT NULL,
    reason_code TEXT NOT NULL,
    average_price REAL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(backtest_id,client_order_id)
);
CREATE INDEX IF NOT EXISTS idx_replay_orders_status
ON replay_orders(backtest_id,status,submitted_at);

CREATE TABLE IF NOT EXISTS replay_fills(
    replay_fill_id TEXT PRIMARY KEY,
    replay_order_id TEXT NOT NULL,
    event_time TEXT NOT NULL,
    quantity INTEGER NOT NULL,
    price REAL NOT NULL,
    commission REAL NOT NULL,
    stamp_tax REAL NOT NULL,
    transfer_fee REAL NOT NULL,
    slippage REAL NOT NULL,
    reason_code TEXT NOT NULL,
    market_data_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY(replay_order_id) REFERENCES replay_orders(replay_order_id)
);
CREATE INDEX IF NOT EXISTS idx_replay_fills_order
ON replay_fills(replay_order_id,event_time);
