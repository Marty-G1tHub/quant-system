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
  universe2010 2010~2023-10-08 universe_daily（成员=stock_basic 上市/退市日；ST=ftshare 区间与新浪曾用名一致；
              停牌=两源日线且量>0 → 未停牌，两源均无日线且 ftshare 全天停牌名单 → 停牌；其余标未知）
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
from quant_system.data.universe_pit import record_hash
from quant_system.database import Database

ST = staging_dir()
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
    vr = json.loads(logs_dir() / "hist2010_validate_report.json".read_text())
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


SRC_UNIVERSE2010 = "round2_hist2010_xcheck_v1"
NAMES_DB = "name_hist.sqlite"


def _risky_name(name: str) -> bool:
    text = str(name).strip().upper().replace("＊", "*")
    return "ST" in text or "退" in text or text.startswith("PT")


def _iso8(value) -> str | None:
    if value in (None, "", 0):
        return None
    text = str(value)
    return f"{text[:4]}-{text[4:6]}-{text[6:8]}" if text.isdigit() else text[:10]


def _base_name(name: str) -> str:
    """去掉现名中的 ST 前缀（与第一轮 backfill_load.ST_PREFIX 相同；保留 S 股前缀）。"""
    import re

    pat = re.compile(r"^(S\*ST|\*ST|SST|ST|退市整理|\*ST)\s*", re.IGNORECASE)
    return pat.sub("", (name or "").strip().replace("＊", "*"))


def step_universe2010(db, rep):
    """2010~2023-10-08 的 universe_daily（新来源标签，可重跑：同来源 upsert）。

    规则同 universe_recheck（两源一致才算已知），ST 与停牌分别判定，未知就标未知，不猜。
    """
    from collections import defaultdict
    from datetime import date

    from quant_system.data.universe_backfill import write_historical_universe_days

    fin = ro("hist2010_final.sqlite")
    days = pd.read_sql(
        "SELECT trade_date FROM calendar_checked ORDER BY 1", fin
    ).trade_date.tolist()
    con = db.connect()
    other = {
        r[0]
        for r in con.execute(
            "SELECT DISTINCT trade_date FROM universe_daily WHERE trade_date<=? AND source<>?",
            (days[-1], SRC_UNIVERSE2010),
        )
    }
    days = [d for d in days if d not in other]
    sb = pd.read_sql(
        "SELECT substr(symbol,1,6) code, exchange, name, list_date, delist_date FROM stock_basic",
        con,
    )
    sb = sb[[is_a_share(c, e) for c, e in zip(sb.code, sb.exchange, strict=True)]]
    sb = sb.drop_duplicates("code")
    members = [
        {
            "symbol": r.code,
            "name": _base_name(r.name),
            "list_date": None if pd.isna(r.list_date) else str(r.list_date)[:10],
            "delist_date": None if pd.isna(r.delist_date) else str(r.delist_date)[:10],
        }
        for r in sb.itertuples()
    ]
    # ST 来源 A：ftshare 区间（全部批次 ok 才能把「无区间」解读为「从未 ST」）
    ft = ro("ftshare.sqlite")
    ok_b, all_b = ft.execute(
        "SELECT SUM(status='ok'), COUNT(*) FROM fetch_log WHERE task='st'"
    ).fetchone()
    if not all_b or ok_b != all_b:
        raise RuntimeError(f"ftshare st 未全部成功：{ok_b}/{all_b}")
    spans: dict[str, list] = defaultdict(list)
    for (payload,) in ft.execute("SELECT payload FROM ft_raw WHERE task='st'"):
        for rec in json.loads(payload):
            spans[str(rec["symbol"])[:6]].append(
                (_iso8(rec.get("start_date")), _iso8(rec.get("end_date")))
            )
    # 停牌来源：ftshare 全天停牌名单（只用 fetch_log ok 且名单非空的交易日；早年空名单=无覆盖，不当作「无停牌」）
    ok_days = {
        _iso8(k)
        for (k,) in ft.execute("SELECT qkey FROM fetch_log WHERE task='susp' AND status='ok'")
    }
    full_susp: set = set()
    for key, payload in ft.execute("SELECT qkey,payload FROM ft_raw WHERE task='susp'"):
        if _iso8(key) not in ok_days:
            continue
        for rec in json.loads(payload):
            if rec.get("suspension_type") == "full-day":
                full_susp.add((str(rec["symbol"])[:6], _iso8(key)))
    # ST 来源 B：新浪曾用名（只用 status=ok）
    hist = {}
    for sym, status, nj in ro(NAMES_DB).execute("SELECT symbol,status,names_json FROM name_hist"):
        if status == "ok":
            hist[sym[:6]] = any(_risky_name(n) for n in json.loads(nj))
    raw = ro("hist2010.sqlite")
    cols = [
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
    st = defaultdict(int)
    by_year = defaultdict(list)
    for d in days:
        by_year[d[:4]].append(d)
    for y, ydays in sorted(by_year.items()):
        s, e = ydays[0], ydays[-1]
        conf = pd.read_sql(
            "SELECT symbol, trade_date FROM bars_checked WHERE verdict='confirmed' AND volume>0 "
            "AND trade_date BETWEEN ? AND ?",
            fin,
            params=(s, e),
        )
        conf_set = set(zip(conf.symbol.str[:6], conf.trade_date, strict=True))
        anyb = set()
        for t in ("sina_daily", "tx_daily"):
            for sym, td in raw.execute(
                f"SELECT symbol, trade_date FROM {t} WHERE trade_date BETWEEN ? AND ?", (s, e)
            ):
                anyb.add((sym[:6], td))
        for td in ydays:
            dd = date.fromisoformat(td)
            status, partial, mem = {}, [], []
            for m in members:
                code = m["symbol"]
                ld, xd = m["list_date"], m["delist_date"]
                if (ld and ld > td) or (xd and xd <= td):
                    continue
                sp = spans.get(code, [])
                h = hist.get(code)
                if not sp and h is False:
                    st_k, st_v, st_tag = 1, 0, "ST_NEG_FT_SINA"
                elif h is True and any(a and a < td and (b is None or td < b) for a, b in sp):
                    st_k, st_v, st_tag = 1, 1, "ST_POS_FT_SINA"
                else:
                    st_k, st_v, st_tag = 0, 0, None
                    st[
                        "st_unknown_" + ("sina_missing" if h is None else "disagree_or_boundary")
                    ] += 1
                key = (code, td)
                if key in conf_set:
                    h_k, h_v, h_tag = 1, 0, "HALT_BAR_TWO_SOURCE"
                elif key not in anyb and key in full_susp:
                    h_k, h_v, h_tag = 1, 1, "HALT_FT_SUSP_NO_BAR"
                else:
                    h_k, h_v, h_tag = 0, 0, None
                    st["halt_unknown"] += 1
                mem.append({**m, "name": ("*ST" if st_k and st_v else "") + m["name"]})
                if st_k and h_k:
                    status[(code, td)] = {"is_st": st_v, "is_suspended": h_v}
                elif st_k or h_k:
                    partial.append((code, st_k, st_v, st_tag, h_k, h_v, h_tag))
                st["st_pos" if st_k and st_v else ("st_neg" if st_k else "st_unk")] += 1
                st["halt_susp" if h_k and h_v else ("halt_open" if h_k else "halt_unk")] += 1
            res = write_historical_universe_days(
                db,
                trade_dates=[dd],
                membership_rows=mem,
                daily_status=status,
                source=SRC_UNIVERSE2010,
            )
            st["rows_written"] += res["universe_rows"]
            st["rows_full_status"] += len(status)
            upd = []
            for code, st_k, st_v, st_tag, h_k, h_v, h_tag in partial:
                r = con.execute(
                    f"SELECT {','.join(cols)}, reason_codes_json, id FROM universe_daily "
                    "WHERE trade_date=? AND symbol=? AND source=?",
                    (td, code, SRC_UNIVERSE2010),
                ).fetchone()
                row = dict(zip(cols + ["reason_codes_json", "id"], r, strict=True))
                reasons = json.loads(row["reason_codes_json"] or "[]")
                if st_k:
                    row.update(is_st=st_v, st_known=1)
                    reasons = [x for x in reasons if x != "HISTORICAL_ST_UNKNOWN"] + [st_tag]
                if h_k:
                    row.update(
                        is_suspended=h_v,
                        halt_known=1,
                        is_tradable=int(bool(row["is_listed"]) and not h_v),
                    )
                    reasons = [x for x in reasons if x != "HISTORICAL_HALT_UNKNOWN"] + [h_tag]
                payload = {k: row[k] for k in cols}
                upd.append(
                    (
                        row["is_tradable"],
                        row["is_st"],
                        row["is_suspended"],
                        row["st_known"],
                        row["halt_known"],
                        record_hash(payload),
                        json.dumps(reasons, ensure_ascii=False),
                        row["id"],
                    )
                )
            db.executemany(
                "UPDATE universe_daily SET is_tradable=?,is_st=?,is_suspended=?,st_known=?,halt_known=?,"
                "record_hash=?,reason_codes_json=? WHERE id=?",
                upd,
            )
            st["rows_partial_status"] += len(upd)
        print("universe2010", y, dict(st), flush=True)
    st["days"] = len(days)
    st["days_skipped_other_source"] = len(other)
    st["name_hist_ok_symbols"] = len(hist)
    st["source"] = SRC_UNIVERSE2010
    rep["universe2010"] = dict(st)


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
    "universe2010": step_universe2010,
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
