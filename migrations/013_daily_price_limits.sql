-- 每日涨跌停价：只收录「昨收两源确认 + 交易所规则计算 = ftshare 涨跌停价」的行。
-- pre_close 来源：新浪+腾讯两源一致上一收盘（除权日用新浪复权步进因子换算），并与 ftshare pre_close 一致。
CREATE TABLE IF NOT EXISTS daily_price_limits(
    symbol TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    pre_close REAL NOT NULL,
    up_limit REAL,
    down_limit REAL,
    rule_name TEXT NOT NULL,
    sources_json TEXT NOT NULL,
    record_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(symbol, trade_date)
);
CREATE INDEX IF NOT EXISTS idx_daily_price_limits_date ON daily_price_limits(trade_date, symbol);
