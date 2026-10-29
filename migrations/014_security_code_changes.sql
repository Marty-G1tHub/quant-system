-- 证券代码变更（如北交所存量股 83/87/43 → 920）。status='CONFIRMED' 需两源一致（新旧代码与生效日）。
CREATE TABLE IF NOT EXISTS security_code_changes(
    old_symbol TEXT NOT NULL,
    new_symbol TEXT NOT NULL,
    name TEXT,
    effective_date TEXT,
    old_last_trade_date TEXT,
    status TEXT NOT NULL CHECK(status IN ('CONFIRMED','UNCONFIRMED')),
    sources_json TEXT NOT NULL,
    record_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(old_symbol, new_symbol)
);
CREATE INDEX IF NOT EXISTS idx_security_code_changes_new ON security_code_changes(new_symbol);
