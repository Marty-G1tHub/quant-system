ALTER TABLE copilot_feedback ADD COLUMN review_type TEXT NOT NULL DEFAULT 'AUTOMATIC'
CHECK(review_type IN ('AUTOMATIC','HUMAN'));
ALTER TABLE copilot_feedback ADD COLUMN evaluation_version TEXT NOT NULL DEFAULT 'copilot_feedback_v1';
ALTER TABLE copilot_feedback ADD COLUMN source_trade_date TEXT;
ALTER TABLE copilot_feedback ADD COLUMN outcome_status TEXT NOT NULL DEFAULT 'INCONCLUSIVE'
CHECK(outcome_status IN ('SUPPORTED','INVALIDATED','INCONCLUSIVE'));
ALTER TABLE copilot_feedback ADD COLUMN outcome_hash TEXT;

CREATE UNIQUE INDEX IF NOT EXISTS uq_copilot_feedback_automatic
ON copilot_feedback(reasoning_id,review_date,review_type,evaluation_version)
WHERE review_type='AUTOMATIC';

CREATE INDEX IF NOT EXISTS idx_copilot_feedback_source_trade_date
ON copilot_feedback(source_trade_date,review_type);
