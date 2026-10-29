#!/usr/bin/env python
"""第二轮数据入库：只写两源（及以上）一致的数据；默认拒绝运行，必须 --apply 且先对副本干跑。

步骤（--steps，逗号分隔）：
  migrate     应用 012/013/014 迁移（幂等）
  calendar    2010-01-04~2023-09-28 交易日（新浪指数=腾讯指数=两源日线出现日）
  bars        2010~2023-10-08 两源一致日线（不覆盖既有行；换手率无第二来源 → 空）
  index       2010~2023 两源一致指数日线（成交量两源差>1% → 空；成交额单源 → 空）
  factors     2010~2023 新浪后复权跳变 = 已确认分红送转事件理论比例 → HFQ_FACTOR
  corp        公司行为事件（只写 CONFIRMED：ftshare 与东财一致）
  universe    universe_recheck 提案（ST/停牌由两源确认的行）回写 universe_daily
  rulefix     既有 is_st=1 却标 MAIN 规则的行改为 MAIN_ST
  limits      daily_price_limits（昨收两源 + 规则 = ftshare）及 daily_bars.pct_change（仅空值）
  codes       证券代码变更（只写 CONFIRMED）
  limitpool   涨停池（ftshare 涨停 + 两源收盘=确认涨停价）；封板时间/炸板次数仅在与东财一致时写
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

from quant_system.clock import iso_now
from quant_system.data.bar_audit import audit_daily_bars
from quant_system.data.universe_pit import record_hash
from quant_system.database import Database

ST = Path("/workspace/stock-bot/staging")
MIG = Path(__file__).resolve().parents[1] / "migrations"
SRC = {"klc": "sina_klc+tencent_xcheck_v1", "json": "sina_json+tencent_xcheck_v1"}
SRC_INDEX = "sina+tencent_xcheck_v1"
SRC_HFQ = "sina_hfq_xchecked_ca_v1"
SRC_LIMITPOOL = "ftshare_limitlist+sina_tencent_xcheck_v1"
INDEX_MAP = {
    "000001.SH": "000001",
    "399001.SZ": "399001",
    "399006.SZ": "399006",
    "000300.SH": "000300",
    "000852.SH": "000852",
    "000016.SH": "000016",
    "000905.SH": "000905",
}


def ro(name: str) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{ST / name}?mode=ro", uri=True)


def is_a_share(code: str, ex: str) -> bool:
    if ex == "SH":
        return code.startswith(("60", "68"))
    if ex == "SZ":
        return code.startswith(("00", "30"))
    return ex == "BJ" and code.startswith(("4", "8", "92"))


def count(db: Database, sql: str) -> int:
    return db.fetch_one(sql)["n"]


def step_migrate(db, rep):
    db.initialize(MIG)
    rep["migrate"] = [
        r["version"] for r in db.fetch_all("SELECT version FROM schema_migrations ORDER BY 1")
    ]


def step_calendar(db, rep):
    vr = json.loads(Path("/workspace/stock-bot/logs/hist2010_validate_report.json").read_text())
    if not vr["calendar"]["calendar_confirmed"]:
        raise RuntimeError("2010~2023 交易日历未通过两源一致校验，停止")
    fin = ro("hist2010_final.sqlite")
    days = pd.read_sql("SELECT trade_date FROM calendar_checked", fin).trade_date.tolist()
    now = iso_now()
    b = count(db, "SELECT COUNT(*) n FROM trade_calendar")
    db.executemany(
        "INSERT OR IGNORE INTO trade_calendar(trade_date,is_open,data_source,fetched_at) VALUES(?,?,?,?)",
        [(d, 1, "sina_index+tencent_index_xcheck", now) for d in days],
    )
    rep["calendar"] = {
        "candidates": len(days),
        "inserted": count(db, "SELECT COUNT(*) n FROM trade_calendar") - b,
    }


def step_bars(db, rep):
    fin = ro("hist2010_final.sqlite")
    b = pd.read_sql("SELECT * FROM bars_checked WHERE verdict='confirmed'", fin)
    b["code"] = b.symbol.str[:6]
    b = b[[is_a_share(c, s[-2:]) for c, s in zip(b.code, b.symbol, strict=True)]]
    o, h, lo, c = b["open"], b["high"], b["low"], b["close"]
    bad = (
        (b[["open", "high", "low", "close"]] <= 0).any(axis=1)
        | (h < pd.concat([o, c, lo], axis=1).max(axis=1) - 1e-9)
        | (lo > pd.concat([o, c, h], axis=1).min(axis=1) + 1e-9)
        | (b["volume"] < 0)
        | (b["amount"] < 0)
        | b.duplicated(["code", "trade_date"], keep=False)
    )
    rep["bars_audit"] = audit_daily_bars(
        b.drop(columns=["symbol"]).rename(columns={"code": "symbol"})
    ).to_dict()
    b = b[~bad]
    now = iso_now()
    rows = [
        (
            r.code,
            r.trade_date,
            r.open,
            r.high,
            r.low,
            r.close,
            r.volume,
            None if pd.isna(r.amount) else r.amount,
            None,
            None,
            1,
            "raw",
            SRC.get(r.via, SRC["json"]),
            now,
        )
        for r in b.itertuples()
    ]
    before = count(db, "SELECT COUNT(*) n FROM daily_bars")
    db.executemany(
        "INSERT INTO daily_bars(symbol,trade_date,open,high,low,close,volume,amount,turnover,pct_change,raw_price,"
        "adjustment,data_source,fetched_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(symbol,trade_date,adjustment) DO NOTHING",
        rows,
    )
    rep["bars"] = {
        "candidates": len(rows),
        "excluded_by_audit": int(bad.sum()),
        "inserted": count(db, "SELECT COUNT(*) n FROM daily_bars") - before,
        "amount_null": int(b.amount.isna().sum()),
    }


def step_index(db, rep):
    k = pd.read_sql(
        "SELECT * FROM idx_checked WHERE verdict='confirmed'", ro("hist2010_final.sqlite")
    )
    k = k[k.code.isin(INDEX_MAP)]
    now = iso_now()
    rows = [
        (
            INDEX_MAP[r.code],
            r.trade_date,
            r.open,
            r.high,
            r.low,
            r.close,
            None if pd.isna(r.volume) else r.volume,
            None,
            SRC_INDEX,
            now,
        )
        for r in k.itertuples()
    ]
    before = count(db, "SELECT COUNT(*) n FROM index_bars")
    db.executemany(
        "INSERT OR IGNORE INTO index_bars(symbol,trade_date,open,high,low,close,volume,amount,data_source,fetched_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?)",
        rows,
    )
    rep["index"] = {
        "candidates": len(rows),
        "inserted": count(db, "SELECT COUNT(*) n FROM index_bars") - before,
        "volume_null": int(k.volume.isna().sum()),
    }


def step_factors(db, rep):
    fin = ro("hist2010_final.sqlite")
    e = pd.read_sql("SELECT * FROM factor_events WHERE status='confirmed_ca'", fin)
    cal = pd.read_sql("SELECT trade_date FROM calendar_checked ORDER BY 1", fin).trade_date.tolist()
    prevd = dict(zip(cal[1:], cal[:-1], strict=True))
    px = pd.read_sql(
        "SELECT symbol, trade_date, close FROM bars_checked WHERE verdict='confirmed'", fin
    )
    pxm = dict(zip(zip(px.symbol, px.trade_date, strict=True), px.close, strict=True))
    now = iso_now()
    rows = []
    for r in e.itertuples():
        rp = pxm.get((r.symbol, prevd.get(r.effective_date)))
        payload = {
            "symbol": r.symbol[:6],
            "effective_date": r.effective_date,
            "action_type": "HFQ_FACTOR",
            "factor": r.event_ratio,
            "source": SRC_HFQ,
        }
        rows.append(
            (
                r.symbol[:6],
                r.effective_date,
                "HFQ_FACTOR",
                None if rp is None else float(rp),
                float(r.event_ratio),
                SRC_HFQ,
                now,
                record_hash(payload),
                json.dumps(
                    {
                        "status": r.status,
                        "theo_ratio": r.theo_ratio,
                        "cum_hfq": r.hfq_factor,
                        "prev_cum_hfq": r.prev_factor,
                    },
                    ensure_ascii=False,
                ),
                now,
            )
        )
    q = "SELECT COUNT(*) n FROM corporate_action_bases WHERE action_type='HFQ_FACTOR'"
    before = count(db, q)
    db.executemany(
        "INSERT INTO corporate_action_bases(symbol,effective_date,action_type,raw_prev_close,adjustment_factor,source,"
        "fetched_at,record_hash,reason_codes_json,created_at) VALUES(?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(symbol,effective_date,action_type,source) DO NOTHING",
        rows,
    )
    allst = pd.read_sql("SELECT status, COUNT(*) n FROM factor_events GROUP BY 1", fin)
    rep["factors"] = {
        "candidates": len(rows),
        "inserted": count(db, q) - before,
        "by_status": dict(zip(allst.status, allst.n.astype(int), strict=True)),
    }


def step_corp(db, rep):
    ev = pd.read_sql(
        "SELECT * FROM corporate_action_events WHERE status='CONFIRMED'",
        ro("corporate_actions.sqlite"),
    )
    cols = [
        "symbol",
        "ex_date",
        "record_date",
        "pay_date",
        "report_period",
        "cash_per_share",
        "bonus_per_share",
        "transfer_per_share",
        "status",
        "sources_json",
        "fetched_at",
        "record_hash",
        "created_at",
    ]
    q = "SELECT COUNT(*) n FROM corporate_action_events"
    before = count(db, q)
    db.executemany(
        f"INSERT INTO corporate_action_events({','.join(cols)}) VALUES({','.join('?' * len(cols))}) "
        "ON CONFLICT(symbol,ex_date) DO NOTHING",
        ev[cols].itertuples(index=False, name=None),
    )
    rep["corp"] = {"candidates": len(ev), "inserted": count(db, q) - before}


def step_universe(db, rep):
    p = pd.read_sql("SELECT * FROM proposal", ro("universe_recheck.sqlite"))
    con = db.connect()
    cols = [
        "id",
        "trade_date",
        "symbol",
        "is_listed",
        "is_tradable",
        "is_st",
        "is_suspended",
        "st_known",
        "halt_known",
        "board",
        "list_date",
        "delist_date",
        "limit_rule_version",
        "source",
        "effective_at",
        "fetched_at",
        "reason_codes_json",
    ]
    upd, skipped, rule_changed = [], 0, 0
    ids = p.id.tolist()
    cur = {}
    for i in range(0, len(ids), 50000):
        chunk = ids[i : i + 50000]
        for r in con.execute(
            f"SELECT {','.join(cols)} FROM universe_daily WHERE id IN ({','.join('?' * len(chunk))})",
            chunk,
        ):
            cur[r[0]] = dict(zip(cols, r, strict=True))
    now = iso_now()
    for r in p.itertuples():
        row = cur.get(r.id)
        if row is None or row["trade_date"] != r.trade_date or row["symbol"] != r.symbol:
            skipped += 1
            continue
        new = dict(row)
        new.update(
            is_st=int(r.is_st),
            st_known=int(r.st_known),
            is_suspended=int(r.is_suspended),
            halt_known=int(r.halt_known),
            is_tradable=int(r.is_tradable),
        )
        # 只在主板普通/ST 两种规则之间切换（其他板块 ST 与否涨跌幅相同；新股/S 股规则不动）
        fixed = _st_rule(row["limit_rule_version"], new["is_st"])
        if fixed != row["limit_rule_version"]:
            rule_changed += 1
            new["limit_rule_version"] = fixed
        payload = {k: new[k] for k in cols if k not in ("id", "reason_codes_json")}
        upd.append(
            (
                new["is_tradable"],
                new["is_st"],
                new["is_suspended"],
                new["st_known"],
                new["halt_known"],
                new["limit_rule_version"],
                record_hash(payload),
                r.reason_codes_json,
                r.id,
            )
        )
    db.executemany(
        "UPDATE universe_daily SET is_tradable=?,is_st=?,is_suspended=?,st_known=?,halt_known=?,limit_rule_version=?,"
        "record_hash=?,reason_codes_json=? WHERE id=?",
        upd,
    )
    rep["universe"] = {
        "proposals": len(p),
        "updated": len(upd),
        "skipped_id_mismatch": skipped,
        "limit_rule_changed": rule_changed,
        "applied_at": now,
    }


def _st_rule(rule: str, is_st: int) -> str:
    if rule == "MAIN" and is_st:
        return "MAIN_ST"
    if rule == "MAIN_ST" and not is_st:
        return "MAIN"
    return rule


def step_rulefix(db, rep):
    """既有行 is_st=1 但规则仍为 MAIN（BaoStock 来源写入时未按 ST 定规则）→ 改为 MAIN_ST，并重算 record_hash。"""
    cols = [
        "id",
        "trade_date",
        "symbol",
        "is_listed",
        "is_tradable",
        "is_st",
        "is_suspended",
        "st_known",
        "halt_known",
        "board",
        "list_date",
        "delist_date",
        "limit_rule_version",
        "source",
        "effective_at",
        "fetched_at",
    ]
    rows = db.fetch_all(
        f"SELECT {','.join(cols)} FROM universe_daily WHERE is_st=1 AND limit_rule_version='MAIN'"
    )
    upd = []
    for r in rows:
        r = dict(r)
        r["limit_rule_version"] = "MAIN_ST"
        upd.append(("MAIN_ST", record_hash({k: r[k] for k in cols if k != "id"}), r["id"]))
    db.executemany("UPDATE universe_daily SET limit_rule_version=?, record_hash=? WHERE id=?", upd)
    rep["rulefix"] = {
        "updated": len(upd),
        "by_source": pd.Series([r["source"] for r in rows]).value_counts().to_dict()
        if rows
        else {},
    }


def step_limits(db, rep):
    pl = pd.read_sql("SELECT * FROM daily_price_limits", ro("price_limits.sqlite"))
    ok = pl[(pl.pre_status == "PRE_CONFIRMED") & (pl.limit_status == "LIMIT_CONFIRMED")]
    now = iso_now()
    src = json.dumps(
        {
            "pre_close": "sina=tencent 两源上一收盘(除权日按新浪复权步进因子换算)=ftshare pre_close",
            "limits": "交易所规则计算=ftshare up/down_limit",
        },
        ensure_ascii=False,
    )
    rows = []
    for r in ok.itertuples():
        payload = {
            "symbol": r.symbol,
            "trade_date": r.trade_date,
            "pre_close": r.expected_pre,
            "up": r.rule_up,
            "down": r.rule_down,
            "rule": r.rule_name,
        }
        rows.append(
            (
                r.symbol,
                r.trade_date,
                r.expected_pre,
                r.rule_up,
                r.rule_down,
                r.rule_name,
                src,
                record_hash(payload),
                now,
            )
        )
    q = "SELECT COUNT(*) n FROM daily_price_limits"
    before = count(db, q)
    db.executemany(
        "INSERT INTO daily_price_limits(symbol,trade_date,pre_close,up_limit,down_limit,rule_name,sources_json,"
        "record_hash,created_at) VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(symbol,trade_date) DO NOTHING",
        rows,
    )
    pc = pl[(pl.pre_status == "PRE_CONFIRMED") & pl["pct_change"].notna()]
    con = db.connect()
    nb = con.total_changes
    con.executemany(
        "UPDATE daily_bars SET pct_change=? WHERE symbol=? AND trade_date=? AND adjustment='raw' AND pct_change IS NULL",
        [(float(r.pct_change), r.symbol, r.trade_date) for r in pc.itertuples()],
    )
    con.commit()
    rep["limits"] = {
        "limit_candidates": len(rows),
        "limit_inserted": count(db, q) - before,
        "pct_candidates": len(pc),
        "pct_updated": con.total_changes - nb,
        "not_written_by_status": {
            f"{a}/{b}": int(n)
            for (a, b), n in pl[~pl.index.isin(ok.index)]
            .groupby(["pre_status", "limit_status"])
            .size()
            .items()
        },
    }


def step_codes(db, rep):
    cc = pd.read_sql(
        "SELECT * FROM security_code_changes WHERE status='CONFIRMED'", ro("code_changes.sqlite")
    )
    q = "SELECT COUNT(*) n FROM security_code_changes"
    before = count(db, q)
    cols = list(cc.columns)
    db.executemany(
        f"INSERT INTO security_code_changes({','.join(cols)}) VALUES({','.join('?' * len(cols))}) "
        "ON CONFLICT(old_symbol,new_symbol) DO NOTHING",
        cc.itertuples(index=False, name=None),
    )
    rep["codes"] = {"candidates": len(cc), "inserted": count(db, q) - before}


def step_limitpool(db, rep):
    c = pd.read_sql("SELECT * FROM candidate", ro("limit_pool.sqlite"))
    now = iso_now()
    rows = []
    for r in c.itertuples():
        sc = r.seal_confirmed == 1
        rows.append(
            (
                r.symbol,
                r.trade_date,
                r.name,
                r.close,
                r.pct_change,
                r.amount,
                None,
                None,
                r.ft_first_seal_time if sc else None,
                None,
                int(r.ft_break_count) if sc else None,
                None,
                None if pd.isna(r.consecutive_count) else int(r.consecutive_count),
                None,
                SRC_LIMITPOOL + ("+eastmoney_seal" if sc else ""),
                now,
            )
        )
    q = "SELECT COUNT(*) n FROM limit_up_records"
    before = count(db, q)
    db.executemany(
        "INSERT OR IGNORE INTO limit_up_records(symbol,trade_date,name,latest_price,pct_change,amount,turnover,"
        "seal_amount,first_seal_time,last_seal_time,break_count,limit_stats,consecutive_count,industry,data_source,"
        "fetched_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        rows,
    )
    rep["limitpool"] = {
        "candidates": len(rows),
        "inserted": count(db, q) - before,
        "seal_fields_written": int((c.seal_confirmed == 1).sum()),
    }


STEPS = {
    "migrate": step_migrate,
    "calendar": step_calendar,
    "bars": step_bars,
    "index": step_index,
    "factors": step_factors,
    "corp": step_corp,
    "universe": step_universe,
    "rulefix": step_rulefix,
    "limits": step_limits,
    "codes": step_codes,
    "limitpool": step_limitpool,
}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", type=Path, required=True)
    p.add_argument("--apply", action="store_true")
    p.add_argument("--steps", default=",".join(STEPS))
    p.add_argument("--report", type=Path, required=True)
    a = p.parse_args(argv)
    if not a.apply:
        print("拒绝运行：请先对数据库副本 --apply 干跑；生产库须先备份。", file=sys.stderr)
        return 2
    db = Database(a.db)
    rep: dict = {"db": str(a.db), "started": datetime.now().isoformat(timespec="seconds")}
    for s in a.steps.split(","):
        STEPS[s](db, rep)
        print(s, json.dumps(rep.get(s), ensure_ascii=False, default=str)[:800], flush=True)
        a.report.write_text(json.dumps(rep, ensure_ascii=False, indent=2, default=str))
    now = iso_now()
    db.executemany(
        "INSERT INTO data_quality_events(event_time,trade_date,provider,severity,check_name,details_json,created_at) "
        "VALUES(?,?,?,?,?,?,?)",
        [
            (
                now,
                None,
                "public_backfill",
                "INFO",
                "round2_load",
                json.dumps(
                    {k: v for k, v in rep.items() if k != "bars_audit"},
                    ensure_ascii=False,
                    default=str,
                ),
                now,
            )
        ],
    )
    rep["finished"] = datetime.now().isoformat(timespec="seconds")
    a.report.write_text(json.dumps(rep, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
