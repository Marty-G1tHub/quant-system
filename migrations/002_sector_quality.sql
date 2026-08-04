ALTER TABLE stock_sector_mapping ADD COLUMN fetched_at TEXT;
UPDATE stock_sector_mapping SET fetched_at=datetime('now') WHERE fetched_at IS NULL;

ALTER TABLE sectors ADD COLUMN constituent_count INTEGER;
ALTER TABLE sectors ADD COLUMN quote_coverage REAL;
ALTER TABLE sectors ADD COLUMN aggregation_method TEXT;

CREATE INDEX IF NOT EXISTS idx_sector_mapping_symbol_date
ON stock_sector_mapping(symbol,effective_date);

INSERT OR IGNORE INTO schema_migrations(version,applied_at) VALUES(2,datetime('now'));
