#!/usr/bin/env python
"""Incremental dual-source validate + load for a date window. Reuses backfill_validate rules."""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

_p = Path(__file__).resolve()
_repo = next(c for c in _p.parents if (c / "src" / "quant_system").is_dir())
sys.path.insert(0, str(_repo / "src"))
sys.path.insert(0, str(_repo / "scripts"))
from quant_system.workspace_paths import default_main_db, logs_dir, project_root  # noqa: E402

import backfill_validate as bv  # noqa: E402
import backfill_load as bl  # noqa: E402
from quant_system.clock import iso_now  # noqa: E402
from quant_system.database import Database  # noqa: E402
from quant_system.data.bar_audit import audit_daily_bars  # noqa: E402

ROOT = project_root()

TZ = ZoneInfo("Asia/Shanghai")
SRC_BARS_KLC = bl.SRC_BARS_KLC
SRC_BARS_JSON = bl.SRC_BARS_JSON
SRC_INDEX = bl.SRC_INDEX
INDEX_MAP = bl.INDEX_MAP


def table_window_stats(con: sqlite3.Connection, table: str, start: str) -> dict:
    try:
        n, mn, mx = con.execute(
            f"SELECT count(*), min(trade_date), max(trade_date) FROM {table} WHERE trade_date>=?",
            (start,),
        ).fetchone()
        return {"rows": n, "min": mn, "max": mx}
    except sqlite3.Error as e:
        return {"error": str(e)}


def load_bars_window(db: Database, fin: sqlite3.Connection, start: str, end: str, report: dict) -> None:
    b = pd.read_sql(
        "SELECT * FROM bars_checked WHERE verdict='confirmed' AND trade_date BETWEEN ? AND ?",
        fin,
        params=(start, end),
    )
    b = b[b["symbol"].map(bl.is_a_share)].copy()
    if b.empty:
        report["daily_bars"] = {"candidate_rows": 0, "inserted": 0}
        return
    b["code"] = b["symbol"].str[:6]
    o, h, lo, c = b["open"], b["high"], b["low"], b["close"]
    bad = (
        (b[["open", "high", "low", "close"]] <= 0).any(axis=1)
        | (h < pd.concat([o, c, lo], axis=1).max(axis=1) - 1e-9)
        | (lo > pd.concat([o, c, h], axis=1).min(axis=1) + 1e-9)
        | (b["volume"] < 0)
        | (b["amount"] < 0)
        | b.duplicated(["code", "trade_date"], keep=False)
    )
    report["bars_audit_pre_write"] = audit_daily_bars(
        b.drop(columns=["symbol"]).rename(columns={"code": "symbol"})
    ).to_dict()
    report["bars_rows_excluded_by_audit"] = int(bad.sum())
    b = b[~bad]
    # overlap sample vs existing (window only, not full table)
    existing = pd.read_sql(
        "SELECT symbol, trade_date, close, volume FROM daily_bars WHERE trade_date BETWEEN ? AND ?",
        db.connect(),
        params=(start, end),
    )
    m = b.merge(
        existing,
        left_on=["code", "trade_date"],
        right_on=["symbol", "trade_date"],
        how="inner",
        suffixes=("", "_db"),
    )
    report["bars_overlap_with_db"] = {
        "rows": int(len(m)),
        "close_diff_gt_0.005": int(((m["close"] - m["close_db"]).abs() > 0.005).sum()) if len(m) else 0,
    }
    now = iso_now()
    rows = []
    for r in b.itertuples():
        rows.append(
            (
                r.code,
                r.trade_date,
                r.open,
                r.high,
                r.low,
                r.close,
                r.volume,
                None if pd.isna(r.amount) else r.amount,
                None if pd.isna(getattr(r, "turnover", None)) else float(r.turnover) * 100.0,
                None,
                1,
                "raw",
                SRC_BARS_KLC if getattr(r, "via", "klc") == "klc" else SRC_BARS_JSON,
                now,
            )
        )
    before = db.fetch_one("SELECT COUNT(*) n FROM daily_bars")["n"]
    db.executemany(
        "INSERT INTO daily_bars(symbol,trade_date,open,high,low,close,volume,amount,turnover,pct_change,"
        "raw_price,adjustment,data_source,fetched_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(symbol,trade_date,adjustment) DO NOTHING",
        rows,
    )
    after = db.fetch_one("SELECT COUNT(*) n FROM daily_bars")["n"]
    report["daily_bars"] = {
        "candidate_rows": len(rows),
        "inserted": after - before,
        "skipped_existing": len(rows) - (after - before),
    }


def load_index_window(db: Database, fin: sqlite3.Connection, start: str, end: str, report: dict) -> None:
    k = pd.read_sql(
        "SELECT * FROM idx_checked WHERE verdict='confirmed' AND trade_date BETWEEN ? AND ?",
        fin,
        params=(start, end),
    )
    k = k[k["code"].isin(INDEX_MAP)]
    now = iso_now()
    rows = [
        (INDEX_MAP[r.code], r.trade_date, r.open, r.high, r.low, r.close, r.volume, r.amount, SRC_INDEX, now)
        for r in k.itertuples()
    ]
    before = db.fetch_one("SELECT COUNT(*) n FROM index_bars")["n"]
    db.executemany(
        "INSERT OR IGNORE INTO index_bars(symbol,trade_date,open,high,low,close,volume,amount,data_source,fetched_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?)",
        rows,
    )
    after = db.fetch_one("SELECT COUNT(*) n FROM index_bars")["n"]
    report["index_bars"] = {"candidate_rows": len(rows), "inserted": after - before}


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--db", type=Path, default=default_main_db())
    p.add_argument("--apply", action="store_true")
    p.add_argument("--start", default="2026-10-28")
    p.add_argument("--end", default="2026-11-04")
    p.add_argument(
        "--report",
        type=Path,
        default=logs_dir() / "incr_20261105" / "validate_load_report.json",
    )
    a = p.parse_args()

    xc = sqlite3.connect(bv.XC, timeout=120)
    bv.ensure_calendar(xc)
    if bv.FINAL.exists():
        bv.FINAL.unlink()
    fin = sqlite3.connect(bv.FINAL, timeout=120)

    report: dict = {
        "started_at": datetime.now(TZ).isoformat(timespec="seconds"),
        "window": {"start": a.start, "end": a.end},
        "validate": {},
        "load": {},
    }
    ro = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    report["before"] = {t: table_window_stats(ro, t, a.start) for t in (
        "daily_bars", "index_bars", "universe_daily", "daily_price_limits", "limit_up_records"
    )}

    report["validate"]["daily"] = bv.daily_validate(xc, fin, a.end, a.start, ft=None)
    report["validate"]["index"] = bv.index_validate(xc, fin, a.start, a.end)

    if not a.apply:
        report["load"]["dry_run"] = True
        report["load"]["confirmed_bars"] = fin.execute(
            "SELECT count(*) FROM bars_checked WHERE verdict='confirmed' AND trade_date BETWEEN ? AND ?",
            (a.start, a.end),
        ).fetchone()[0]
        report["load"]["confirmed_index"] = fin.execute(
            "SELECT count(*) FROM idx_checked WHERE verdict='confirmed' AND trade_date BETWEEN ? AND ?",
            (a.start, a.end),
        ).fetchone()[0]
    else:
        db = Database(a.db)
        load_bars_window(db, fin, a.start, a.end, report["load"])
        load_index_window(db, fin, a.start, a.end, report["load"])
        rw = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
        report["after"] = {t: table_window_stats(rw, t, a.start) for t in (
            "daily_bars", "index_bars", "universe_daily", "daily_price_limits", "limit_up_records"
        )}

    report["finished_at"] = datetime.now(TZ).isoformat(timespec="seconds")
    a.report.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
