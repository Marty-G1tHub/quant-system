CREATE TABLE IF NOT EXISTS backtest_runs(
    backtest_id TEXT PRIMARY KEY,
    requested_start TEXT,
    requested_end TEXT,
    status TEXT NOT NULL CHECK(status IN ('RUNNING','SUCCESS','FAILED')),
    initial_cash REAL NOT NULL,
    metrics_json TEXT,
    output_dir TEXT,
    input_start TEXT,
    input_end TEXT,
    input_rows INTEGER,
    input_symbols INTEGER,
    error TEXT,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    timezone TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_backtest_runs_started ON backtest_runs(started_at DESC);

CREATE TABLE IF NOT EXISTS paper_account_resets(
    reset_id TEXT PRIMARY KEY,
    reset_at TEXT NOT NULL,
    initial_cash REAL NOT NULL,
    backup_path TEXT NOT NULL,
    deleted_counts_json TEXT NOT NULL,
    timezone TEXT NOT NULL
);

