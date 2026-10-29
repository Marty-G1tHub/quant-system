"""只读盘点主库数据覆盖度与精度（第二轮补数前）。输出 JSON 到 stdout。"""
from __future__ import annotations

import json
import sqlite3
import sys


def q(con, sql, args=()):
    return [list(r) for r in con.execute(sql, args).fetchall()]


def main(db: str) -> None:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    o: dict = {}
    o["calendar"] = q(con, "SELECT min(trade_date), max(trade_date), sum(is_open), count(*), "
                      "max(CASE WHEN is_open=1 AND trade_date<=date('now','localtime') THEN trade_date END) FROM trade_calendar")
    o["daily_range"] = q(con, "SELECT min(trade_date), max(trade_date), count(*), count(DISTINCT symbol) FROM daily_bars")
    o["daily_by_year"] = q(con, "SELECT substr(trade_date,1,4) y, count(*), count(DISTINCT symbol) FROM daily_bars GROUP BY y")
    o["daily_adjustment"] = q(con, "SELECT adjustment, raw_price, count(*) FROM daily_bars GROUP BY 1,2")
    o["daily_nulls"] = q(con, "SELECT sum(amount IS NULL), sum(turnover IS NULL), sum(pct_change IS NULL), "
                         "sum(volume=0), sum(abs(close*100-round(close*100))>1e-6) FROM daily_bars")
    o["index_range"] = q(con, "SELECT symbol, min(trade_date), max(trade_date), count(*), sum(amount IS NULL) FROM index_bars GROUP BY 1")
    o["universe_range"] = q(con, "SELECT min(trade_date), max(trade_date), count(DISTINCT trade_date), count(*) FROM universe_daily")
    o["universe_by_year"] = q(con, "SELECT substr(trade_date,1,4) y, count(*), count(DISTINCT trade_date), sum(st_known=0), "
                              "sum(halt_known=0), sum(is_st), sum(is_suspended) FROM universe_daily GROUP BY y")
    o["universe_limit_rule"] = q(con, "SELECT limit_rule_version, count(*) FROM universe_daily GROUP BY 1 ORDER BY 2 DESC")
    # 退市股
    o["stock_basic_status"] = q(con, "SELECT exchange, security_type, status, count(*), sum(delist_date IS NOT NULL), "
                                "sum(list_date IS NULL) FROM stock_basic GROUP BY 1,2,3")
    o["delisted_by_year"] = q(con, "SELECT substr(delist_date,1,4) y, count(*) FROM stock_basic WHERE delist_date IS NOT NULL GROUP BY y")
    o["delisted_with_bars"] = q(con, """SELECT substr(s.delist_date,1,4) y, count(*),
        sum(EXISTS(SELECT 1 FROM daily_bars d WHERE d.symbol=s.symbol)),
        sum(EXISTS(SELECT 1 FROM daily_bars d WHERE d.symbol=s.symbol AND d.trade_date>=date(s.delist_date,'-30 day')))
        FROM stock_basic s WHERE s.delist_date IS NOT NULL GROUP BY y""")
    o["daily_symbol_samples"] = q(con, "SELECT symbol FROM daily_bars GROUP BY symbol LIMIT 3")
    o["stock_basic_samples"] = q(con, "SELECT symbol, exchange, security_type, status, list_date, delist_date FROM stock_basic LIMIT 3")
    # 应有 vs 实有：2023-10 后上市中的 A 股是否都有 K 线
    o["listed_no_bars"] = q(con, """SELECT exchange, count(*) FROM stock_basic s
        WHERE (s.delist_date IS NULL OR s.delist_date>'2023-10-09') AND (s.list_date IS NULL OR s.list_date<='2026-10-27')
        AND NOT EXISTS(SELECT 1 FROM daily_bars d WHERE d.symbol=s.symbol) GROUP BY 1""")
    # 复权
    o["corp_actions"] = q(con, "SELECT action_type, source, count(*), count(DISTINCT symbol), min(effective_date), max(effective_date) "
                          "FROM corporate_action_bases GROUP BY 1,2")
    # 涨跌停/涨停池/分钟
    o["intraday_snapshots"] = q(con, "SELECT min(trade_date), max(trade_date), count(DISTINCT trade_date), count(DISTINCT symbol), "
                                "sum(limit_up IS NULL), count(*) FROM intraday_snapshots")
    o["limit_up_records"] = q(con, "SELECT min(trade_date), max(trade_date), count(DISTINCT trade_date), count(*), "
                              "sum(first_seal_time IS NULL), sum(consecutive_count IS NULL), group_concat(DISTINCT data_source) FROM limit_up_records")
    o["minute_bars"] = q(con, "SELECT count(*) FROM minute_bars")
    # 行业/板块
    o["sectors"] = q(con, "SELECT sector_type, data_source, count(*) FROM sectors GROUP BY 1,2")
    o["sector_membership_history"] = q(con, "SELECT source, count(*), count(DISTINCT symbol), min(effective_from), max(effective_from), "
                                       "sum(effective_to IS NULL) FROM sector_membership_history GROUP BY 1")
    o["stock_sector_mapping"] = q(con, "SELECT data_source, count(*), count(DISTINCT symbol), min(effective_date), max(effective_date) "
                                  "FROM stock_sector_mapping GROUP BY 1")
    print(json.dumps(o, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "data/quant_system.db")
