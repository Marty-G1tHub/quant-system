#!/usr/bin/env python
"""把经 backfill_validate.py 双源（及以上）交叉验证通过的数据写入 quant_system.db。

原则（宁慢勿错、不得幻觉）：
- 只写 verdict=confirmed 的日线；单源/冲突行不写，只统计；
- 不覆盖库内既有日线（ON CONFLICT DO NOTHING），重叠部分只比对并记录差异；
- 指数：库内既有行只在“与三源一致值明显不符”（价格污染/成交量单位）时修复，并把旧值写入 data_quality_events；
- 复权因子事件写成新 action_type=HFQ_FACTOR，不改动既有 PREV_CLOSE_BASE；仅写 confirmed_ft/confirmed_em（日期与比例均经第二来源确认）；
- universe_daily 用项目的 write_historical_universe_days，新来源标签，仅写入库内覆盖稀疏的日期；
- 默认干跑（不写库）：必须加 --apply 才写，且 --apply 前请先用 backup_db_snapshot.py 备份。
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from datetime import date, datetime
from pathlib import Path

import pandas as pd

_p = Path(__file__).resolve()
_src = next((c / "src" for c in _p.parents if (c / "src" / "quant_system").is_dir()), None)
if _src is not None and str(_src) not in sys.path:
    sys.path.insert(0, str(_src))
from quant_system.workspace_paths import (  # noqa: E402
    logs_dir,
    staging_dir,
)

from quant_system.clock import iso_now
from quant_system.data.bar_audit import audit_daily_bars
from quant_system.data.universe_backfill import write_historical_universe_days
from quant_system.data.universe_pit import record_hash
from quant_system.database import Database

STAGING = staging_dir()
WINDOW_START = "2023-10-09"
SRC_BARS_JSON = "sina_json+tencent_xcheck_v1"
SRC_BARS_KLC = "sina_klc+tencent_xcheck_v1"
SRC_INDEX = "sina+tencent+ftshare_xcheck_v1"
SRC_HFQ = "sina_hfq_xchecked_v1"
SRC_UNIVERSE = "public_exchange_lists_st_halt_v1"
SRC_BASIC = "exchange_lists"
SRC_CAL = "sina_calendar"
INDEX_MAP = {"000001.SH": "000001", "399001.SZ": "399001", "399006.SZ": "399006",
             "000300.SH": "000300", "000852.SH": "000852", "000016.SH": "000016", "000905.SH": "000905"}
ST_PREFIX = re.compile(r"^(S\*ST|\*ST|SST|ST|退市整理|\*ST)\s*", re.IGNORECASE)


def is_a_share(sym: str) -> bool:
    """A 股（含北交所）；排除 B 股/基金/债券等。sym 形如 600000.SH。"""
    code, ex = sym.split(".")
    if ex == "SH":
        return code.startswith(("60", "68"))
    if ex == "SZ":
        return code.startswith(("00", "30"))
    if ex == "BJ":
        return code.startswith(("4", "8", "92"))
    return False


def base_name(name: str) -> str:
    return ST_PREFIX.sub("", (name or "").strip())


def log_event(db: Database, check: str, details: dict, severity: str = "INFO", trade_date: str | None = None) -> None:
    now = iso_now()
    db.executemany(
        "INSERT INTO data_quality_events(event_time,trade_date,provider,severity,check_name,details_json,created_at) "
        "VALUES(?,?,?,?,?,?,?)",
        [(now, trade_date, "public_backfill", severity, check, json.dumps(details, ensure_ascii=False, default=str), now)],
    )


def load_universe(xc: sqlite3.Connection) -> pd.DataFrame:
    u = pd.read_sql("SELECT code, exchange, name, list_date, delist_date, source FROM uni_lists", xc)
    u["symbol"] = u["code"] + "." + u["exchange"]
    u = u[u["symbol"].map(is_a_share)].drop_duplicates("symbol", keep="first")
    return u.reset_index(drop=True)


def step_calendar(db: Database, xc: sqlite3.Connection, fin: sqlite3.Connection, report: dict) -> None:
    cal = pd.read_sql("SELECT trade_date FROM calendar WHERE trade_date BETWEEN ? AND '2026-10-27'", xc, params=(WINDOW_START,))
    idx_days = set(pd.read_sql("SELECT DISTINCT trade_date FROM idx_checked", fin)["trade_date"])
    mine = set(cal["trade_date"])
    report["calendar"] = {"sina_days": len(mine), "index_days": len(idx_days),
                          "only_in_calendar": sorted(mine - idx_days)[:10], "only_in_index": sorted(idx_days - mine)[:10]}
    if mine != idx_days:
        raise RuntimeError(f"交易日历与指数交易日不一致：{report['calendar']}")
    existing = {r["trade_date"] for r in db.fetch_all("SELECT trade_date FROM trade_calendar WHERE is_open=1")}
    overlap = [d for d in mine if d in existing]
    report["calendar"]["db_overlap_days_agree"] = len(overlap)
    conflict = sorted(d for d in existing if WINDOW_START <= d <= "2026-10-27" and d not in mine)
    report["calendar"]["db_open_days_missing_in_sina"] = conflict[:10]
    new = sorted(d for d in mine if d not in existing)
    now = iso_now()
    db.executemany("INSERT OR IGNORE INTO trade_calendar(trade_date,is_open,data_source,fetched_at) VALUES(?,?,?,?)",
                   [(d, 1, SRC_CAL, now) for d in new])
    report["calendar"]["inserted"] = len(new)


def step_stock_basic(db: Database, uni: pd.DataFrame, report: dict) -> None:
    have = {r["symbol"] for r in db.fetch_all("SELECT symbol FROM stock_basic")}
    now = iso_now()
    rows = []
    for r in uni.itertuples():
        if r.code in have:
            continue
        rows.append((r.code, r.name, r.exchange, r.list_date, r.delist_date, "stock",
                     "delisted" if isinstance(r.delist_date, str) and r.delist_date else "active", 0, SRC_BASIC, now))
    db.executemany("INSERT OR IGNORE INTO stock_basic(symbol,name,exchange,list_date,delist_date,security_type,status,is_st,"
                   "data_source,fetched_at) VALUES(?,?,?,?,?,?,?,?,?,?)", rows)
    report["stock_basic"] = {"inserted": len(rows), "by_exchange": pd.Series([x[2] for x in rows]).value_counts().to_dict()}


def step_daily_bars(db: Database, fin: sqlite3.Connection, uni: pd.DataFrame, report: dict) -> pd.DataFrame:
    b = pd.read_sql("SELECT * FROM bars_checked WHERE verdict='confirmed' AND trade_date>=?", fin, params=(WINDOW_START,))
    b = b[b["symbol"].map(is_a_share)]
    b["code"] = b["symbol"].str[:6]
    o, h, lo, c = b["open"], b["high"], b["low"], b["close"]
    bad = ((b[["open", "high", "low", "close"]] <= 0).any(axis=1)
           | (h < pd.concat([o, c, lo], axis=1).max(axis=1) - 1e-9)
           | (lo > pd.concat([o, c, h], axis=1).min(axis=1) + 1e-9)
           | (b["volume"] < 0) | (b["amount"] < 0) | b.duplicated(["code", "trade_date"], keep=False))
    rep = audit_daily_bars(b.drop(columns=["symbol"]).rename(columns={"code": "symbol"}))
    report["bars_audit_pre_write"] = rep.to_dict()
    report["bars_rows_excluded_by_audit"] = int(bad.sum())
    b = b[~bad]
    existing = pd.read_sql("SELECT symbol, trade_date, close, volume FROM daily_bars", db.connect())
    m = b.merge(existing, left_on=["code", "trade_date"], right_on=["symbol", "trade_date"], how="inner", suffixes=("", "_db"))
    vol_cmp = m["volume_db"].where(m["volume_db"].notna())
    report["bars_overlap_with_db"] = {
        "rows": int(len(m)),
        "close_diff_gt_0.005": int(((m["close"] - m["close_db"]).abs() > 0.005).sum()),
        "volume_diff_gt_1pct_or_200": int(((m["volume"] - vol_cmp).abs() > pd.concat([vol_cmp.abs() * 0.01, pd.Series(200.0, index=m.index)], axis=1).max(axis=1)).sum()),
        "volume_diff_ratio_100_lots_vs_shares": int((((m["volume"] / vol_cmp) - 100).abs() < 1).sum()),
    }
    now = iso_now()
    rows = []
    for r in b.itertuples():
        rows.append((r.code, r.trade_date, r.open, r.high, r.low, r.close, r.volume, None if pd.isna(r.amount) else r.amount,
                     None if pd.isna(r.turnover) else r.turnover * 100.0, None, 1, "raw",
                     SRC_BARS_KLC if r.via == "klc" else SRC_BARS_JSON, now))
    before = db.fetch_one("SELECT COUNT(*) n FROM daily_bars")["n"]
    db.executemany(
        "INSERT INTO daily_bars(symbol,trade_date,open,high,low,close,volume,amount,turnover,pct_change,raw_price,adjustment,"
        "data_source,fetched_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(symbol,trade_date,adjustment) DO NOTHING", rows)
    after = db.fetch_one("SELECT COUNT(*) n FROM daily_bars")["n"]
    report["daily_bars"] = {"candidate_rows": len(rows), "inserted": after - before, "skipped_existing": len(rows) - (after - before)}
    return b


def step_index(db: Database, fin: sqlite3.Connection, report: dict) -> None:
    k = pd.read_sql("SELECT * FROM idx_checked WHERE verdict='confirmed' AND trade_date>=?", fin, params=(WINDOW_START,))
    k = k[k["code"].isin(INDEX_MAP)]
    now = iso_now()
    ex = pd.read_sql("SELECT * FROM index_bars", db.connect())
    ex["code"] = ex["symbol"].map({v: kk for kk, v in INDEX_MAP.items()})
    j = k.merge(ex, on=["code", "trade_date"], how="left", suffixes=("", "_db"))
    repairs = []
    close_bad = j["close_db"].notna() & ((j["close"] - j["close_db"]).abs() > 0.011)
    lots = j["volume_db"].notna() & ((j["volume"] / j["volume_db"] - 100).abs() < 1.0)
    for r in j[close_bad | lots].itertuples():
        old = {c: getattr(r, f"{c}_db") for c in ("open", "high", "low", "close", "volume", "amount")}
        repairs.append((r.code, r.trade_date, "close_contaminated" if close_bad.loc[r.Index] else "volume_lots_vs_shares", old))
    vol_other = int((j["volume_db"].notna() & ~close_bad & ~lots & ((j["volume"] - j["volume_db"]).abs() > 0.01 * j["volume"].abs())).sum())
    new = j[j["close_db"].isna()]
    rows = [(INDEX_MAP[r.code], r.trade_date, r.open, r.high, r.low, r.close, r.volume, r.amount, SRC_INDEX, now)
            for r in new.itertuples()]
    before = db.fetch_one("SELECT COUNT(*) n FROM index_bars")["n"]
    db.executemany("INSERT OR IGNORE INTO index_bars(symbol,trade_date,open,high,low,close,volume,amount,data_source,fetched_at) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?)", rows)
    after = db.fetch_one("SELECT COUNT(*) n FROM index_bars")["n"]
    for code, td, why, old in repairs:
        r = k[(k.code == code) & (k.trade_date == td)].iloc[0]
        if why == "close_contaminated":
            db.execute("UPDATE index_bars SET open=?,high=?,low=?,close=?,volume=?,amount=?,data_source=?,fetched_at=? WHERE symbol=? AND trade_date=?",
                       (r.open, r.high, r.low, r.close, r.volume, r.amount, SRC_INDEX + "_repair", now, INDEX_MAP[code], td))
        else:
            db.execute("UPDATE index_bars SET volume=?,data_source=data_source||'+volume_fixed',fetched_at=? WHERE symbol=? AND trade_date=?",
                       (r.volume, now, INDEX_MAP[code], td))
        log_event(db, "index_bar_repair", {"symbol": INDEX_MAP[code], "reason": why, "old": old,
                                           "new_volume": float(r.volume), "new_close": float(r.close),
                                           "basis": "新浪/腾讯/ftshare 三源一致"}, "WARN", td)
    report["index_bars"] = {"inserted": after - before, "repaired": [(c, t, w) for c, t, w, _ in repairs],
                            "volume_diff_other_flagged_not_overwritten": vol_other}
    if vol_other:
        log_event(db, "index_volume_definition_diff", {"rows": vol_other, "note": "主要为创业板指(399006)：库内 BaoStock 成交量与三源一致值恒差约3%；未覆盖，仅标记"}, "WARN")


def step_factors(db: Database, fin: sqlite3.Connection, report: dict) -> None:
    e = pd.read_sql("SELECT * FROM factor_events WHERE status IN ('confirmed_ft','confirmed_em')", fin)
    e = e[e["symbol"].map(is_a_share)]
    px = pd.read_sql("SELECT symbol, trade_date, close FROM bars_checked WHERE verdict='confirmed'", fin)
    cal = pd.read_sql("SELECT DISTINCT trade_date FROM bars_checked ORDER BY trade_date", fin)["trade_date"].tolist()
    prev = dict(zip(cal[1:], cal[:-1], strict=True))
    pxm = px.set_index(["symbol", "trade_date"])["close"].to_dict()
    now = iso_now()
    rows = []
    for r in e.itertuples():
        raw_prev = pxm.get((r.symbol, prev.get(r.effective_date)))
        payload = {"symbol": r.symbol[:6], "effective_date": r.effective_date, "action_type": "HFQ_FACTOR", "factor": r.event_ratio, "source": SRC_HFQ}
        rows.append((r.symbol[:6], r.effective_date, "HFQ_FACTOR", None if raw_prev is None else float(raw_prev), float(r.event_ratio), SRC_HFQ,
                     now, record_hash(payload),
                     json.dumps({"status": r.status, "cum_hfq": r.hfq_factor, "prev_cum_hfq": r.prev_factor,
                                 "adj_return": None if pd.isna(r.adj_return) else float(r.adj_return)}, ensure_ascii=False), now))
    before = db.fetch_one("SELECT COUNT(*) n FROM corporate_action_bases WHERE action_type='HFQ_FACTOR'")["n"]
    db.executemany("INSERT INTO corporate_action_bases(symbol,effective_date,action_type,raw_prev_close,adjustment_factor,source,fetched_at,"
                   "record_hash,reason_codes_json,created_at) VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(symbol,effective_date,action_type,source) DO NOTHING", rows)
    after = db.fetch_one("SELECT COUNT(*) n FROM corporate_action_bases WHERE action_type='HFQ_FACTOR'")["n"]
    allev = pd.read_sql("SELECT status, COUNT(*) n FROM factor_events GROUP BY status", fin)
    report["hfq_factor_events"] = {"inserted": after - before, "by_status_all": dict(zip(allev.status, allev.n, strict=True)),
                                   "not_written": int(allev[~allev.status.isin(["confirmed_ft", "confirmed_em"])].n.sum())}


def step_universe(db: Database, fin: sqlite3.Connection, uni: pd.DataFrame, report: dict) -> None:
    cal = pd.read_sql("SELECT trade_date FROM trade_calendar WHERE is_open=1 AND trade_date BETWEEN ? AND '2026-10-27' ORDER BY 1", db.connect(),
                      params=(WINDOW_START,))["trade_date"].tolist()
    mine_n = len(uni)
    cov = pd.read_sql("SELECT trade_date, COUNT(DISTINCT symbol) n FROM universe_daily GROUP BY 1", db.connect()).set_index("trade_date")["n"].to_dict()
    todo = [d for d in cal if cov.get(d, 0) < 0.5 * mine_n]
    skipped_dense = [d for d in cal if d not in set(todo)]
    exist_pairs = {(r["trade_date"], r["symbol"]) for r in db.fetch_all("SELECT trade_date,symbol FROM universe_daily WHERE source<>?", (SRC_UNIVERSE,))}
    st = pd.read_sql("SELECT symbol, trade_date FROM st_ft_days", fin)
    st_set = {(a[:6], b) for a, b in zip(st.symbol, st.trade_date, strict=True)}
    susp = pd.read_sql("SELECT symbol, trade_date FROM susp_inferred", fin)
    susp_set = {(a[:6], b) for a, b in zip(susp.symbol, susp.trade_date, strict=True)}
    unk = pd.read_sql("SELECT symbol, trade_date FROM susp_unknown", fin)
    unk_set = {(a[:6], b) for a, b in zip(unk.symbol, unk.trade_date, strict=True)}
    bars = pd.read_sql("SELECT symbol, trade_date FROM bars_checked WHERE verdict='confirmed'", fin)
    both_present = {(a[:6], b) for a, b in zip(bars.symbol, bars.trade_date, strict=True)}
    dis = pd.read_sql("SELECT symbol, trade_date FROM st_disagree_szse", fin)
    dis_set = {(a[:6], b) for a, b in zip(dis.symbol, dis.trade_date, strict=True)}
    members = [{"symbol": r.code, "name": r.name, "list_date": r.list_date, "delist_date": r.delist_date, "exchange": r.exchange}
               for r in uni.itertuples()]
    total_rows = known_both = unk_halt_rows = unk_st_rows = 0
    for td in todo:
        status, mem = {}, []
        for m in members:
            code = m["symbol"]
            if (td, code) in exist_pairs:
                continue
            key = (code, td)
            st_ok = m["exchange"] != "BJ" and key not in dis_set
            halt_ok = key in susp_set or (key in both_present and key not in unk_set)
            st_flag = key in st_set
            nm = ("*ST" if st_flag else "") + base_name(m["name"])
            mem.append({**m, "name": nm})
            if st_ok and halt_ok:
                status[(code, td)] = {"is_st": int(st_flag), "is_suspended": int(key in susp_set)}
            else:
                unk_halt_rows += int(not halt_ok)
                unk_st_rows += int(not st_ok)
        res = write_historical_universe_days(db, trade_dates=[date.fromisoformat(td)], membership_rows=mem, daily_status=status,
                                             source=SRC_UNIVERSE)
        total_rows += res["universe_rows"]
        known_both += len(status)
    report["universe_daily"] = {"dates_written": len(todo), "dates_skipped_dense_existing": len(skipped_dense),
                                "rows_written": total_rows, "rows_with_full_status": known_both,
                                "rows_halt_unknown_or_not_listed_in_range": unk_halt_rows, "rows_st_unknown": unk_st_rows,
                                "source": SRC_UNIVERSE}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", type=Path, default=Path("data/quant_system.db"))
    p.add_argument("--apply", action="store_true", help="实际写库（默认仅提示：请对 --db 的副本运行以干跑）")
    p.add_argument("--steps", default="calendar,basic,bars,index,factors,universe")
    p.add_argument("--report", type=Path, default=logs_dir() / "backfill_load_report.json")
    a = p.parse_args(argv)
    if not a.apply:
        print("干跑模式：请把 --db 指向数据库副本并加 --apply；对生产库必须先备份再 --apply。", file=sys.stderr)
        return 2
    xc = sqlite3.connect(STAGING / "xcheck.sqlite")
    fin = sqlite3.connect(STAGING / "final.sqlite")
    db = Database(a.db)
    uni = load_universe(xc)
    report: dict = {"db": str(a.db), "started": datetime.now().isoformat(timespec="seconds"), "universe_symbols": int(len(uni))}
    steps = a.steps.split(",")
    if "calendar" in steps:
        step_calendar(db, xc, fin, report)
    if "basic" in steps:
        step_stock_basic(db, uni, report)
    if "bars" in steps:
        step_daily_bars(db, fin, uni, report)
    if "index" in steps:
        step_index(db, fin, report)
    if "factors" in steps:
        step_factors(db, fin, report)
    if "universe" in steps:
        step_universe(db, fin, uni, report)
    log_event(db, "public_backfill_load", {k: v for k, v in report.items() if k != "bars_audit_pre_write"})
    a.report.parent.mkdir(parents=True, exist_ok=True)
    a.report.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
