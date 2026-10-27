-- P1-4: point-in-time universe, corporate actions, sector membership history.
-- Does NOT eliminate survivorship bias until tables are filled with true historical data.
-- Forbidden: backfilling all history from current stock_basic snapshot.

CREATE TABLE IF NOT EXISTS universe_daily(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_date TEXT NOT NULL,
    symbol TEXT NOT NULL,
    is_listed INTEGER NOT NULL CHECK(is_listed IN (0,1)),
    is_tradable INTEGER NOT NULL CHECK(is_tradable IN (0,1)),
    is_st INTEGER NOT NULL CHECK(is_st IN (0,1)),
    is_suspended INTEGER NOT NULL CHECK(is_suspended IN (0,1)),
    st_known INTEGER NOT NULL DEFAULT 1 CHECK(st_known IN (0,1)),
    halt_known INTEGER NOT NULL DEFAULT 1 CHECK(halt_known IN (0,1)),
    board TEXT NOT NULL,
    list_date TEXT,
    delist_date TEXT,
    limit_rule_version TEXT NOT NULL,
    source TEXT NOT NULL,
    effective_at TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    record_hash TEXT NOT NULL,
    reason_codes_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    UNIQUE(trade_date,symbol,source)
);
CREATE INDEX IF NOT EXISTS idx_universe_daily_date
ON universe_daily(trade_date,is_listed,is_tradable);
CREATE INDEX IF NOT EXISTS idx_universe_daily_symbol
ON universe_daily(symbol,trade_date);

CREATE TABLE IF NOT EXISTS corporate_action_bases(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL,
    effective_date TEXT NOT NULL,
    action_type TEXT NOT NULL,
    raw_prev_close REAL,
    adjustment_factor REAL,
    source TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    record_hash TEXT NOT NULL,
    reason_codes_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    UNIQUE(symbol,effective_date,action_type,source)
);
CREATE INDEX IF NOT EXISTS idx_corporate_action_bases_lookup
ON corporate_action_bases(symbol,effective_date);

CREATE TABLE IF NOT EXISTS sector_membership_history(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL,
    sector_id TEXT NOT NULL,
    sector_name TEXT,
    effective_from TEXT NOT NULL,
    effective_to TEXT,
    source TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    record_hash TEXT NOT NULL,
    reason_codes_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    UNIQUE(symbol,sector_id,effective_from,source)
);
CREATE INDEX IF NOT EXISTS idx_sector_membership_history_lookup
ON sector_membership_history(symbol,effective_from,effective_to);
