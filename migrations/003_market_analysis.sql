CREATE TABLE IF NOT EXISTS market_intraday_snapshots(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_date TEXT NOT NULL,
    as_of_time TEXT NOT NULL,
    market_session TEXT NOT NULL,
    indices_json TEXT NOT NULL,
    universe_count INTEGER NOT NULL CHECK(universe_count >= 0),
    quoted_count INTEGER NOT NULL CHECK(quoted_count >= 0),
    up_count INTEGER NOT NULL CHECK(up_count >= 0),
    down_count INTEGER NOT NULL CHECK(down_count >= 0),
    flat_count INTEGER NOT NULL CHECK(flat_count >= 0),
    limit_up_count INTEGER NOT NULL CHECK(limit_up_count >= 0),
    limit_down_count INTEGER NOT NULL CHECK(limit_down_count >= 0),
    advancing_ratio REAL,
    median_change_pct REAL,
    total_amount REAL,
    amount_change_pct REAL,
    quote_coverage REAL NOT NULL CHECK(quote_coverage >= 0 AND quote_coverage <= 1),
    source_lag_seconds REAL,
    quality_status TEXT NOT NULL,
    source_status_json TEXT NOT NULL,
    data_source TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    timezone TEXT NOT NULL DEFAULT 'Asia/Shanghai',
    UNIQUE(trade_date, as_of_time, data_source)
);

CREATE INDEX IF NOT EXISTS idx_market_intraday_trade_asof
ON market_intraday_snapshots(trade_date, as_of_time DESC);

CREATE INDEX IF NOT EXISTS idx_market_intraday_quality
ON market_intraday_snapshots(trade_date, quality_status);

CREATE TABLE IF NOT EXISTS market_analysis_results(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_date TEXT NOT NULL,
    analysis_type TEXT NOT NULL CHECK(analysis_type IN ('REALTIME', 'EOD')),
    as_of_time TEXT NOT NULL,
    market_snapshot_id INTEGER,
    analysis_version TEXT NOT NULL,
    regime TEXT NOT NULL CHECK(regime IN ('RISK_ON', 'NEUTRAL', 'RISK_OFF', 'HALT')),
    score REAL NOT NULL,
    confidence REAL NOT NULL CHECK(confidence >= 0 AND confidence <= 1),
    headline TEXT NOT NULL,
    summary TEXT NOT NULL,
    metrics_json TEXT NOT NULL,
    reasons_json TEXT NOT NULL,
    risks_json TEXT NOT NULL,
    quality_json TEXT NOT NULL,
    source_status_json TEXT NOT NULL,
    is_actionable INTEGER NOT NULL CHECK(is_actionable IN (0, 1)),
    data_source TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    timezone TEXT NOT NULL DEFAULT 'Asia/Shanghai',
    FOREIGN KEY(market_snapshot_id) REFERENCES market_intraday_snapshots(id),
    UNIQUE(trade_date, analysis_type, as_of_time, analysis_version)
);

CREATE INDEX IF NOT EXISTS idx_market_analysis_trade_type_asof
ON market_analysis_results(trade_date, analysis_type, as_of_time DESC);

CREATE INDEX IF NOT EXISTS idx_market_analysis_regime
ON market_analysis_results(trade_date, regime);

CREATE TABLE IF NOT EXISTS sector_rotation_snapshots(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_date TEXT NOT NULL,
    as_of_time TEXT NOT NULL,
    analysis_type TEXT NOT NULL CHECK(analysis_type IN ('REALTIME', 'EOD')),
    sector_code TEXT NOT NULL,
    sector_name TEXT NOT NULL,
    sector_type TEXT NOT NULL,
    rank_no INTEGER NOT NULL CHECK(rank_no > 0),
    change_pct REAL,
    advancing_ratio REAL,
    up_count INTEGER,
    down_count INTEGER,
    flat_count INTEGER,
    limit_up_count INTEGER,
    constituent_count INTEGER,
    quote_coverage REAL CHECK(quote_coverage IS NULL OR (quote_coverage >= 0 AND quote_coverage <= 1)),
    total_amount REAL,
    amount_change_pct REAL,
    momentum_score REAL,
    rotation_signal TEXT,
    metrics_json TEXT NOT NULL,
    quality_json TEXT NOT NULL,
    data_source TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    timezone TEXT NOT NULL DEFAULT 'Asia/Shanghai',
    UNIQUE(trade_date, as_of_time, analysis_type, sector_type, sector_code)
);

CREATE INDEX IF NOT EXISTS idx_sector_rotation_trade_scope_rank
ON sector_rotation_snapshots(trade_date, analysis_type, as_of_time DESC, rank_no);

CREATE INDEX IF NOT EXISTS idx_sector_rotation_sector_history
ON sector_rotation_snapshots(sector_code, trade_date DESC, as_of_time DESC);

CREATE TABLE IF NOT EXISTS market_daily_summaries(
    trade_date TEXT PRIMARY KEY,
    as_of_time TEXT NOT NULL,
    analysis_result_id INTEGER,
    market_regime TEXT NOT NULL CHECK(market_regime IN ('RISK_ON', 'NEUTRAL', 'RISK_OFF', 'HALT')),
    score REAL NOT NULL,
    confidence REAL NOT NULL CHECK(confidence >= 0 AND confidence <= 1),
    core_indices_json TEXT NOT NULL,
    universe_count INTEGER NOT NULL CHECK(universe_count >= 0),
    advancing_ratio REAL,
    up_count INTEGER NOT NULL CHECK(up_count >= 0),
    down_count INTEGER NOT NULL CHECK(down_count >= 0),
    flat_count INTEGER NOT NULL CHECK(flat_count >= 0),
    limit_up_count INTEGER NOT NULL CHECK(limit_up_count >= 0),
    limit_down_count INTEGER NOT NULL CHECK(limit_down_count >= 0),
    total_amount REAL,
    amount_change_pct REAL,
    leading_sectors_json TEXT NOT NULL,
    lagging_sectors_json TEXT NOT NULL,
    headline TEXT NOT NULL,
    summary TEXT NOT NULL,
    metrics_json TEXT NOT NULL,
    reasons_json TEXT NOT NULL,
    risks_json TEXT NOT NULL,
    quality_json TEXT NOT NULL,
    source_status_json TEXT NOT NULL,
    is_complete INTEGER NOT NULL CHECK(is_complete IN (0, 1)),
    report_path TEXT,
    data_source TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    timezone TEXT NOT NULL DEFAULT 'Asia/Shanghai',
    FOREIGN KEY(analysis_result_id) REFERENCES market_analysis_results(id)
);

CREATE INDEX IF NOT EXISTS idx_market_daily_regime
ON market_daily_summaries(market_regime, trade_date DESC);

INSERT OR IGNORE INTO schema_migrations(version,applied_at)
VALUES(3,datetime('now'));
