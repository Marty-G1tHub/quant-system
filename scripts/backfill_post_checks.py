#!/usr/bin/env python
"""补数写库后的只读数据质量检查（不修改任何数据）。输出 JSON 到 stdout。"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path


def q(con: sqlite3.Connection, sql: str, *args):
    return [tuple(r) for r in con.execute(sql, args).fetchall()]


def checks(con: sqlite3.Connection) -> dict:
    new = "data_source LIKE '%xcheck%'"
    out: dict = {"integrity": q(con, "PRAGMA integrity_check")[0][0]}
    out["counts"] = {t: q(con, f"SELECT count(*) FROM {t}")[0][0] for t in (
        "daily_bars", "index_bars", "corporate_action_bases", "universe_daily", "stock_basic",
        "trade_calendar", "data_quality_events")}
    out["daily_bars_by_source"] = q(con, "SELECT data_source, count(*), count(DISTINCT symbol), min(trade_date), max(trade_date) FROM daily_bars GROUP BY 1")
    out["daily_ohlc_violation"] = q(con, "SELECT count(*) FROM daily_bars WHERE low>min(open,close)+1e-9 OR high<max(open,close)-1e-9 OR low<=0 OR open<=0")[0][0]
    out["daily_negative_volume_or_amount"] = q(con, "SELECT count(*) FROM daily_bars WHERE volume<0 OR amount<0")[0][0]
    out["daily_dup_pk"] = q(con, "SELECT count(*) FROM (SELECT 1 FROM daily_bars GROUP BY symbol,trade_date,adjustment HAVING count(*)>1)")[0][0]
    out["new_rows_amount_null"] = q(con, f"SELECT count(*) FROM daily_bars WHERE {new} AND amount IS NULL")[0][0]
    out["new_rows_turnover_null"] = q(con, f"SELECT count(*) FROM daily_bars WHERE {new} AND turnover IS NULL")[0][0]
    out["daily_bars_outside_open_calendar"] = q(con, "SELECT count(*) FROM daily_bars d LEFT JOIN trade_calendar c ON c.trade_date=d.trade_date AND c.is_open=1 WHERE d.trade_date>='2023-10-09' AND c.trade_date IS NULL")[0][0]
    out["calendar"] = q(con, "SELECT min(trade_date), max(trade_date), sum(is_open), count(*) FROM trade_calendar")[0]
    out["universe_dup_date_symbol_source"] = q(con, "SELECT count(*) FROM (SELECT 1 FROM universe_daily GROUP BY trade_date,symbol,source HAVING count(*)>1)")[0][0]
    out["universe_by_source"] = q(con, "SELECT source, count(*), min(trade_date), max(trade_date), sum(st_known=0), sum(halt_known=0) FROM universe_daily GROUP BY 1")
    out["universe_dates_with_multiple_sources"] = q(con, "SELECT count(*) FROM (SELECT trade_date FROM universe_daily GROUP BY trade_date HAVING count(DISTINCT source)>1)")[0][0]
    out["universe_pairs_in_multiple_sources"] = q(con, "SELECT count(*) FROM (SELECT 1 FROM universe_daily GROUP BY trade_date,symbol HAVING count(DISTINCT source)>1)")[0][0]
    out["hfq_factor"] = q(con, "SELECT count(*), count(DISTINCT symbol), min(effective_date), max(effective_date), sum(adjustment_factor<=0 OR adjustment_factor IS NULL) FROM corporate_action_bases WHERE action_type='HFQ_FACTOR'")[0]
    out["hfq_by_source"] = q(con, "SELECT source, count(*) FROM corporate_action_bases WHERE action_type='HFQ_FACTOR' GROUP BY 1")
    out["index_bars"] = q(con, "SELECT symbol, count(*), min(trade_date), max(trade_date) FROM index_bars GROUP BY 1")
    out["index_ohlc_violation"] = q(con, "SELECT count(*) FROM index_bars WHERE low>min(open,close)+1e-9 OR high<max(open,close)-1e-9 OR low<=0")[0][0]
    out["index_repaired_rows_now"] = q(con, "SELECT symbol, trade_date, close, volume, data_source FROM index_bars WHERE (symbol LIKE '000001%' AND trade_date='2025-08-01') OR trade_date='2026-08-11'")
    out["stock_basic_by_exchange"] = q(con, "SELECT exchange, count(*), sum(delist_date IS NOT NULL) FROM stock_basic GROUP BY 1")
    out["dq_events"] = q(con, "SELECT check_name, severity, count(*), min(created_at), max(created_at) FROM data_quality_events GROUP BY 1,2")
    return out


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", type=Path, default=Path("data/quant_system.db"))
    a = p.parse_args(argv)
    con = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    print(json.dumps(checks(con), ensure_ascii=False, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
