#!/usr/bin/env python
"""2010-01-01 ~ 2023-10-08 历史段交叉验证（只读 staging 原始库，结果写 staging/hist2010_final.sqlite）。

- 日线：新浪 vs 腾讯，复用 backfill_validate.daily_validate（按年分块，ft=None）；
  该段无腾讯换手率 → turnover 全部置空（单源不写）。
- 交易日历：新浪指数日线与腾讯指数日线（上证指数）的交易日集合必须完全一致，且与日线出现日期一致。
- 指数：新浪 vs 腾讯 OHLC 差 ≤0.011 才确认；成交量两源差 ≤1% 才保留，否则置空；成交额只有腾讯一源 → 置空。
- 复权因子：新浪后复权因子的跳变日；与 staging/corporate_actions.sqlite 中 CONFIRMED（ftshare=东财）事件
  同日且理论比例一致 → confirmed_ca；其余不写。
- 第三源（third）：ftshare stk-limit 昨收对照两源确认的前一日收盘（除权日跳过），不一致 → conflict_third。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd

_p = Path(__file__).resolve()
_src = next((c / "src" for c in _p.parents if (c / "src" / "quant_system").is_dir()), None)
if _src is not None and str(_src) not in sys.path:
    sys.path.insert(0, str(_src))
from quant_system.workspace_paths import (  # noqa: E402
    logs_dir,
    staging_dir,
)

sys.path.insert(0, str(Path(__file__).resolve().parent))
from backfill_validate import daily_validate  # noqa: E402

ST = staging_dir()
START, END = "2010-01-01", "2023-10-08"
IDX_TOL = 0.011


def stage_daily(xc, fin) -> dict:
    fin.execute("DROP TABLE IF EXISTS bars_checked")
    tot: dict = {}
    for y in range(int(START[:4]), int(END[:4]) + 1):
        s, e = max(START, f"{y}-01-01"), min(END, f"{y}-12-31")
        tmp = sqlite3.connect(":memory:")
        r = daily_validate(xc, tmp, e, s, None)
        pd.read_sql("SELECT * FROM bars_checked", tmp).to_sql(
            "bars_checked", fin, if_exists="append", index=False
        )
        tmp.close()
        for k, v in r.items():
            if isinstance(v, int):
                tot[k] = tot.get(k, 0) + v
            elif isinstance(v, dict):
                d = tot.setdefault(k, {})
                for kk, vv in v.items():
                    d[kk] = d.get(kk, 0) + vv
        print(y, r["confirmed"], r["conflict"], r["single_sina"], r["single_tencent"], flush=True)
    fin.execute("CREATE INDEX IF NOT EXISTS ix_bc ON bars_checked(symbol, trade_date)")
    fin.commit()
    tot["conflict_rate_of_both"] = tot["conflict"] / max(1, tot["both"])
    return tot


def stage_calendar_index(idx, fin) -> dict:
    s = pd.read_sql(
        "SELECT * FROM idx_sina WHERE trade_date BETWEEN ? AND ?", idx, params=(START, END)
    )
    t = pd.read_sql(
        "SELECT * FROM idx_tx WHERE trade_date BETWEEN ? AND ?", idx, params=(START, END)
    )
    ds = set(s[s.code == "000001.SH"].trade_date)
    dt_ = set(t[t.code == "000001.SH"].trade_date)
    bar_days = set(
        pd.read_sql(
            "SELECT trade_date FROM bars_checked WHERE verdict='confirmed' GROUP BY 1 HAVING COUNT(*)>=100",
            fin,
        ).trade_date
    )
    res = {
        "sina_days": len(ds),
        "tx_days": len(dt_),
        "bar_days_ge100": len(bar_days),
        "sina_not_tx": sorted(ds - dt_)[:5],
        "tx_not_sina": sorted(dt_ - ds)[:5],
        "idx_not_bars": sorted(ds - bar_days)[:5],
        "bars_not_idx": sorted(bar_days - ds)[:5],
    }
    cal_ok = ds == dt_ == bar_days
    res["calendar_confirmed"] = cal_ok
    pd.DataFrame({"trade_date": sorted(ds & dt_ & bar_days)}).to_sql(
        "calendar_checked", fin, if_exists="replace", index=False
    )
    m = s.merge(t, on=["code", "trade_date"], suffixes=("_s", "_t"))
    ok = np.ones(len(m), bool)
    for k in ("open", "high", "low", "close"):
        ok &= (m[f"{k}_s"] - m[f"{k}_t"]).abs().to_numpy() <= IDX_TOL
    tv = m["vol_lots"] * 100
    vol_ok = (m["volume"] - tv).abs() <= 0.01 * m["volume"].abs()
    m["verdict"] = np.where(ok, "confirmed", "conflict")
    m["volume_final"] = np.where(vol_ok, m["volume"], np.nan)
    keep = m[
        ["code", "trade_date", "open_s", "high_s", "low_s", "close_s", "volume_final", "verdict"]
    ].rename(
        columns={
            "open_s": "open",
            "high_s": "high",
            "low_s": "low",
            "close_s": "close",
            "volume_final": "volume",
        }
    )
    keep["amount"] = np.nan
    keep.to_sql("idx_checked", fin, if_exists="replace", index=False)
    res["index"] = {
        c: {
            "rows": int(len(g)),
            "confirmed": int((g.verdict == "confirmed").sum()),
            "volume_kept": int(g.volume.notna().sum()),
        }
        for c, g in keep.groupby("code")
    }
    res["index_conflicts"] = keep[keep.verdict != "confirmed"][
        ["code", "trade_date"]
    ].values.tolist()
    return res


def stage_factor(xc, fin) -> dict:
    h = pd.read_sql(
        "SELECT symbol, substr(trade_date,1,10) trade_date, hfq_factor FROM sina_hfq ORDER BY symbol, trade_date",
        xc,
    )
    h = h.drop_duplicates(["symbol", "trade_date"])
    h["prev"] = h.groupby("symbol")["hfq_factor"].shift(1)
    e = h[
        (h.trade_date >= START)
        & (h.trade_date <= END)
        & h.prev.notna()
        & ((h.hfq_factor / h.prev - 1).abs() > 1e-9)
    ].copy()
    e = e.rename(columns={"trade_date": "effective_date", "prev": "prev_factor"})
    e["event_ratio"] = e.hfq_factor / e.prev_factor
    ca = sqlite3.connect(f"file:{ST / 'corporate_actions.sqlite'}?mode=ro", uri=True)
    ev = pd.read_sql(
        "SELECT symbol, ex_date, cash_per_share c, bonus_per_share b, transfer_per_share t, status "
        "FROM corporate_action_events WHERE ex_date BETWEEN ? AND ?",
        ca,
        params=(START, END),
    )
    evm = {(r.symbol, r.ex_date): r for r in ev.itertuples()}
    cal = pd.read_sql("SELECT trade_date FROM calendar_checked ORDER BY 1", fin).trade_date.tolist()
    prevd = dict(zip(cal[1:], cal[:-1], strict=True))
    px = pd.read_sql(
        "SELECT symbol, trade_date, close FROM bars_checked WHERE verdict='confirmed'", fin
    )
    pxm = dict(zip(zip(px.symbol, px.trade_date, strict=True), px.close, strict=True))
    st, th_l, why = [], [], []
    for r in e.itertuples():
        q = evm.get((r.symbol[:6], r.effective_date))
        c0 = pxm.get((r.symbol, prevd.get(r.effective_date)))
        if q is None:
            st.append("no_event")
            th_l.append(None)
            why.append("")  # noqa: E702
            continue
        if c0 is None or c0 <= 0:
            st.append("event_no_prev_close")
            th_l.append(None)
            why.append(q.status)  # noqa: E702
            continue
        ref = (c0 - q.c) / (1 + q.b + q.t)
        th = c0 / ref if ref > 0 else None
        th_l.append(th)
        ok = th is not None and abs(r.event_ratio / th - 1) <= max(1e-3, 0.0051 / ref)
        if ok and q.status == "CONFIRMED":
            st.append("confirmed_ca")
        elif ok:
            st.append("ratio_ok_event_unconfirmed")
        else:
            st.append("ratio_mismatch")
        why.append(q.status)
    e["theo_ratio"], e["status"], e["event_status"] = th_l, st, why
    e.to_sql("factor_events", fin, if_exists="replace", index=False)
    return {
        "sina_hfq_symbols": int(h.symbol.nunique()),
        "events": int(len(e)),
        "status": e.status.value_counts().to_dict(),
    }


def stage_third(xc, fin) -> dict:
    """第三源：ftshare stk-limit 的 pre_close（D 日昨收）对照两源确认的 D-1 收盘。

    除权除息日（新浪 hfq 跳变日 ∪ 公司行为 ex_date）昨收会被交易所调整 → 跳过不比。
    非除权日差 >0.006 → 该 D-1 行改为 conflict_third（不写库）。只读 ftshare，不发请求。
    """
    ft = sqlite3.connect(f"file:{ST / 'ftshare.sqlite'}?mode=ro", uri=True)
    cal = pd.read_sql("SELECT trade_date FROM calendar_checked ORDER BY 1", fin).trade_date.tolist()
    prevd = dict(zip(cal[1:], cal[:-1], strict=True))
    recs = []
    for key, payload in ft.execute(
        "SELECT qkey, payload FROM ft_raw WHERE task='stklimit' AND qkey BETWEEN ? AND ?",
        (START.replace("-", ""), END.replace("-", "")),
    ):
        d = f"{key[:4]}-{key[4:6]}-{key[6:8]}"
        pdd = prevd.get(d)
        if pdd is None:
            continue
        for r in json.loads(payload):
            if r.get("instrument_type", "stock") != "stock" or r.get("pre_close") in (None, ""):
                continue
            recs.append((str(r["ts_code"]), d, pdd, float(r["pre_close"])))
    f = pd.DataFrame(recs, columns=["symbol", "d", "trade_date", "ft_pre"]).drop_duplicates(
        ["symbol", "d"]
    )
    h = pd.read_sql("SELECT symbol, substr(trade_date,1,10) d FROM sina_hfq", xc)
    ca = sqlite3.connect(f"file:{ST / 'corporate_actions.sqlite'}?mode=ro", uri=True)
    ev = pd.read_sql("SELECT symbol, ex_date d FROM corporate_action_events", ca)
    exd = set(zip(h.symbol.str[:6], h.d, strict=True)) | set(
        zip(ev.symbol.str[:6], ev.d, strict=True)
    )
    px = pd.read_sql(
        "SELECT rowid rid, symbol, trade_date, close FROM bars_checked WHERE verdict='confirmed'",
        fin,
    )
    m = f.merge(px, on=["symbol", "trade_date"], how="inner")
    m["is_ex"] = [(a[:6], b) in exd for a, b in zip(m.symbol, m.d, strict=True)]
    m["diff"] = (m.close - m.ft_pre).abs()
    cmp_ = m[~m.is_ex]
    bad = cmp_[cmp_["diff"] > 0.006]
    if len(bad):
        fin.executemany(
            "UPDATE bars_checked SET verdict='conflict_third' WHERE rowid=?",
            [(int(x),) for x in bad.rid],
        )
        fin.commit()
    pd.DataFrame(bad[["symbol", "trade_date", "close", "ft_pre"]]).to_sql(
        "third_conflicts", fin, if_exists="replace", index=False
    )
    return {
        "ft_records": len(f),
        "overlap_confirmed": len(m),
        "skipped_ex_date": int(m.is_ex.sum()),
        "compared": len(cmp_),
        "agree": int((cmp_["diff"] <= 0.006).sum()),
        "conflict_third": len(bad),
        "ft_without_confirmed_prev": len(f) - len(m),
        "sample": bad.head(10)[["symbol", "trade_date", "close", "ft_pre"]].values.tolist(),
    }


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--stages", default="daily,calendar,third,factor")
    p.add_argument(
        "--report",
        type=Path,
        default=logs_dir() / "hist2010_validate_report.json",
    )
    a = p.parse_args(argv)
    xc = sqlite3.connect(f"file:{ST / 'hist2010.sqlite'}?mode=ro", uri=True)
    idx = sqlite3.connect(f"file:{ST / 'idx2010.sqlite'}?mode=ro", uri=True)
    fin = sqlite3.connect(ST / "hist2010_final.sqlite")
    rep = json.loads(a.report.read_text()) if a.report.exists() else {}
    for s in a.stages.split(","):
        rep[s] = {
            "daily": lambda: stage_daily(xc, fin),
            "calendar": lambda: stage_calendar_index(idx, fin),
            "third": lambda: stage_third(xc, fin),
            "factor": lambda: stage_factor(xc, fin),
        }[s]()
        a.report.write_text(json.dumps(rep, ensure_ascii=False, indent=2, default=str))
        print(s, json.dumps(rep[s], ensure_ascii=False, default=str)[:1500], flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
