CREATE TABLE IF NOT EXISTS minute_bar_staging(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    event_time TEXT NOT NULL,
    source_time TEXT NOT NULL,
    source_received_at TEXT NOT NULL,
    receive_time_quality TEXT NOT NULL,
    interval_seconds INTEGER NOT NULL,
    bar_time_semantics TEXT NOT NULL,
    open REAL NOT NULL,
    high REAL NOT NULL,
    low REAL NOT NULL,
    close REAL NOT NULL,
    volume REAL NOT NULL,
    amount REAL NOT NULL,
    raw_price INTEGER NOT NULL,
    source TEXT NOT NULL,
    validation_status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    timezone TEXT NOT NULL,
    UNIQUE(symbol,event_time,interval_seconds,source)
);
CREATE INDEX IF NOT EXISTS idx_minute_bar_staging_lookup
ON minute_bar_staging(trade_date,symbol,event_time,source);
