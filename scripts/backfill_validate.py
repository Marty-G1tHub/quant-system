#!/usr/bin/env python
"""交叉验证：把各来源 staging 数据合并为“已确认/被排除”两类，落到 final.sqlite，并输出差异率 JSON。

规则（宁缺毋滥，不插值、不猜测）：
- 日线：新浪（klc 或 JSON）与腾讯不复权日 K 的 OHLC 在 0.005 元内一致，且成交量（统一为“股”）一致
  → confirmed；任一不一致 → conflict，排除并记录；仅单源有 → single_source，排除并记录。
- 停牌：交易日历内、上市区间内，新浪与腾讯均无该日 K 线 → 推断停牌；再与东财停牌事件、库内 BaoStock tradestatus 比对并记录差异率。
- ST：ftshare 风险警示区间；与库内 BaoStock isST（重叠窗口）及深交所简称变更（深市）比对。
- 复权因子：新浪 hfq 因子为主，与 ftshare adj 因子、东财除权除息日比对。
- 指数：新浪/腾讯/ftshare 三源，至少两源一致才 confirmed。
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
    default_main_db,
    workspace_root,
)

ROOT = workspace_root()
XC = ROOT / "staging" / "xcheck.sqlite"
FT = ROOT / "staging" / "ft_backfill.sqlite"
FINAL = ROOT / "staging" / "final.sqlite"
MAIN_DB = default_main_db()
WINDOW_START = "2023-10-01"
PRICE_TOL = 0.005
VOL_REL_TOL = 0.01
VOL_ABS_TOL = 200.0  # 腾讯量以“手”取整，±1 手=100 股，容许 2 手
TURNOVER_TOL = 0.0051 / 100  # 腾讯换手率为 % 两位小数（四舍五入 ±0.005%），比较用小数口径


def code6(sym: str) -> str:
    return sym.split(".")[0]


def load_calendar(xc: sqlite3.Connection) -> list[str]:
    cal = pd.read_sql("SELECT trade_date FROM calendar ORDER BY 1", xc)["trade_date"].tolist()
    return cal


def ensure_calendar(xc: sqlite3.Connection) -> None:
    xc.execute("CREATE TABLE IF NOT EXISTS calendar(trade_date TEXT PRIMARY KEY, source TEXT)")
    if xc.execute("SELECT count(*) FROM calendar").fetchone()[0] == 0:
        import akshare as ak

        days = [str(x)[:10] for x in ak.tool_trade_date_hist_sina()["trade_date"]]
        xc.executemany("INSERT OR REPLACE INTO calendar VALUES(?,'sina_calendar')", [(d,) for d in days])
        xc.commit()


def tx_to_shares(t: pd.DataFrame) -> pd.DataFrame:
    """腾讯量：用 成交额(万→元)/(量×收盘) 逐行判定单位（≈100=手，≈1=股），与项目 normalize 同一规则。"""
    from quant_system.data.normalize import normalize_volume_to_shares

    f = pd.DataFrame({"volume": t["vol_lots"], "amount": t["amount_wan"] * 1e4, "close": t["close"]})
    out = normalize_volume_to_shares(f)
    t = t.copy()
    t["tx_volume"] = out["volume"].to_numpy()
    t["tx_amount"] = f["amount"].to_numpy()
    return t


def daily_validate(xc, fin, end_date: str, window_start: str, ft=None) -> dict:
    s = pd.read_sql("SELECT * FROM sina_daily WHERE trade_date>=? AND trade_date<=?", xc, params=(window_start, end_date))
    t = pd.read_sql("SELECT * FROM tx_daily WHERE trade_date>=? AND trade_date<=?", xc, params=(window_start, end_date))
    t = tx_to_shares(t)
    try:
        to = pd.read_sql("SELECT symbol, trade_date, turnover_pct tx_turnover_pct FROM tx_turnover", xc)
        t = t.merge(to, on=["symbol", "trade_date"], how="left")
    except Exception:  # noqa: BLE001  表不存在 → 换手率全部缺失
        pass
    m = s.merge(t, on=["symbol", "trade_date"], how="outer", suffixes=("_s", "_t"), indicator=True)
    both = m["_merge"] == "both"
    ok_px = pd.Series(True, index=m.index)
    for k in ("open", "high", "low", "close"):
        ok_px &= (m[f"{k}_s"] - m[f"{k}_t"]).abs() <= PRICE_TOL
    vdiff = (m["volume"] - m["tx_volume"]).abs()
    ok_vol = vdiff <= np.maximum(VOL_ABS_TOL, VOL_REL_TOL * m["volume"].abs())
    m["verdict"] = np.where(~both, np.where(m["_merge"] == "left_only", "single_sina", "single_tencent"),
                            np.where(ok_px & ok_vol, "confirmed", "conflict"))
    m["why"] = np.where(m["verdict"] == "conflict", np.where(~ok_px, "OHLC不一致", "成交量不一致"), "")
    # 第三源（ftshare 快照日）反证：新浪=腾讯但 ftshare 收盘/成交量不一致 → 排除（宁缺毋滥）
    if ft is not None:
        f = pd.read_sql("SELECT trade_code symbol, trade_date, close close_ft, volume volume_ft, turnover amount_ft, "
                        "turnover_rate turnover_ft FROM ft_daily", ft)
        m = m.merge(f, on=["symbol", "trade_date"], how="left")
    else:
        m = m.assign(close_ft=np.nan, volume_ft=np.nan, amount_ft=np.nan, turnover_ft=np.nan)
    both = m["_merge"] == "both"
    has_ft = m["close_ft"].notna()
    ft_bad = has_ft & (((m["close_s"] - m["close_ft"]).abs() > PRICE_TOL)
                       | ((m["volume"] - m["volume_ft"]).abs() > np.maximum(VOL_ABS_TOL, VOL_REL_TOL * m["volume"].abs())))
    third_conflict = (m["verdict"] == "confirmed") & ft_bad
    m.loc[third_conflict, "verdict"] = "conflict_third"
    m.loc[third_conflict, "why"] = "新浪=腾讯但ftshare不一致"
    # 成交额：只写两源一致的值。klc 有精确成交额（元）→ 与腾讯（万元取整）一致才保留；
    # JSON 回退无成交额 → 仅当腾讯与 ftshare 一致时取 ftshare（元）；其余置空（缺失），不单源写入。
    amt_tol = np.maximum(5000.0, 0.002 * m["amount"].abs())
    s_ok = m["amount"].notna() & m["tx_amount"].notna() & ((m["amount"] - m["tx_amount"]).abs() <= amt_tol)
    f_ok = m["amount"].isna() & m["amount_ft"].notna() & m["tx_amount"].notna() & (
        (m["amount_ft"] - m["tx_amount"]).abs() <= np.maximum(5000.0, 0.002 * m["amount_ft"].abs()))
    m["final_amount"] = np.where(s_ok, m["amount"], np.where(f_ok, m["amount_ft"], np.nan))
    m["amount_src"] = np.where(s_ok, "sina=tencent", np.where(f_ok, "tencent=ftshare",
                               np.where(m["amount"].notna(), "missing_amount_conflict", "missing_single_source")))
    # 换手率（小数）：新浪 klc 与腾讯（%，两位小数）一致才保留；JSON 行用腾讯与 ftshare 一致时的 ftshare 值；否则置空
    if "tx_turnover_pct" not in m.columns:
        m["tx_turnover_pct"] = np.nan
    tq = m["tx_turnover_pct"] / 100.0
    to_s = m["turnover"].notna() & tq.notna() & ((m["turnover"] - tq).abs() <= TURNOVER_TOL)
    to_f = ~to_s & m["turnover"].isna() & m["turnover_ft"].notna() & tq.notna() & ((m["turnover_ft"] - tq).abs() <= TURNOVER_TOL)
    m["final_turnover"] = np.where(to_s, m["turnover"], np.where(to_f, m["turnover_ft"], np.nan))
    m["turnover_src"] = np.where(to_s, "sina=tencent", np.where(to_f, "tencent=ftshare", "missing"))
    conf = m[m["verdict"] == "confirmed"]
    # 成交额次级比对（两源都有时）
    cmp = conf[conf["amount"].notna()]
    amt_bad = ((cmp["amount"] - cmp["tx_amount"]).abs() > np.maximum(5000.0, 0.002 * cmp["amount"].abs())).sum()
    res = {
        "sina_rows": int(len(s)), "tencent_rows": int(len(t)),
        "both": int(both.sum()),
        "confirmed": int((m["verdict"] == "confirmed").sum()),
        "conflict": int((m["verdict"] == "conflict").sum()),
        "single_sina": int((m["verdict"] == "single_sina").sum()),
        "single_tencent": int((m["verdict"] == "single_tencent").sum()),
        "conflict_rate_of_both": float((m["verdict"] == "conflict").sum() / max(1, both.sum())),
        "amount_mismatch_in_confirmed": int(amt_bad),
        "amount_compared": int(len(cmp)),
        "json_fallback_rows_confirmed": int((conf["via"] == "json").sum()),
        "conflict_third_ftshare": int(third_conflict.sum()),
        "ft_overlap_rows_checked": int((has_ft & both).sum()),
        "confirmed_amount_src": {k: int(v) for k, v in conf["amount_src"].value_counts().items()},
        "confirmed_turnover_src": {k: int(v) for k, v in conf["turnover_src"].value_counts().items()},
    }
    keep = m[["symbol", "trade_date", "open_s", "high_s", "low_s", "close_s", "volume", "final_amount",
              "final_turnover", "via", "amount_src", "turnover_src", "verdict", "why"]].rename(
        columns={"open_s": "open", "high_s": "high", "low_s": "low", "close_s": "close", "final_amount": "amount",
                 "final_turnover": "turnover"})
    keep.to_sql("bars_checked", fin, if_exists="replace", index=False)
    return res


def third_source_compare(fin, ft: sqlite3.Connection) -> dict:
    """已确认行与第三来源（库内既有 BaoStock/腾讯行、ftshare 快照日）比对，只统计，不改值。"""
    conf = pd.read_sql("SELECT * FROM bars_checked WHERE verdict='confirmed'", fin)
    conf["code"] = conf["symbol"].map(code6)
    db = sqlite3.connect(f"file:{MAIN_DB}?mode=ro", uri=True)
    d = pd.read_sql("SELECT symbol code, trade_date, close, volume, amount, data_source FROM daily_bars", db)
    d["volume_sh"] = d["volume"]
    from quant_system.data.normalize import normalize_volume_to_shares

    d = d.assign(close=d["close"]).pipe(lambda x: x.assign(volume_sh=normalize_volume_to_shares(x)["volume"]))
    j = conf.merge(d, on=["code", "trade_date"], suffixes=("", "_db"))
    out = {"db_overlap_rows": int(len(j))}
    if len(j):
        out["db_close_diff_rate"] = float(((j["close"] - j["close_db"]).abs() > PRICE_TOL).mean())
        out["db_volume_diff_rate"] = float(
            ((j["volume"] - j["volume_sh"]).abs() > np.maximum(VOL_ABS_TOL, VOL_REL_TOL * j["volume"])).mean())
        out["db_by_source"] = {
            k: {"rows": int(len(g)), "close_diff": int(((g["close"] - g["close_db"]).abs() > PRICE_TOL).sum()),
                "volume_diff": int(((g["volume"] - g["volume_sh"]).abs()
                                    > np.maximum(VOL_ABS_TOL, VOL_REL_TOL * g["volume"])).sum())}
            for k, g in j.groupby("data_source")}
        out["db_diff_examples"] = j[(j["close"] - j["close_db"]).abs() > PRICE_TOL].head(10)[
            ["symbol", "trade_date", "close", "close_db", "data_source"]].to_dict("records")
    f = pd.read_sql("SELECT trade_code symbol, trade_date, close, volume, turnover amount FROM ft_daily", ft)
    jf = conf.merge(f, on=["symbol", "trade_date"], suffixes=("", "_ft"))
    out["ft_overlap_rows"] = int(len(jf))
    if len(jf):
        out["ft_close_diff_rate"] = float(((jf["close"] - jf["close_ft"]).abs() > PRICE_TOL).mean())
        out["ft_volume_diff_rate"] = float(
            ((jf["volume"] - jf["volume_ft"]).abs() > np.maximum(VOL_ABS_TOL, VOL_REL_TOL * jf["volume"])).mean())
        ca = jf[jf["amount"].notna()]
        out["ft_amount_diff_rate"] = float(
            ((ca["amount"] - ca["amount_ft"]).abs() > np.maximum(5000.0, 0.002 * ca["amount"])).mean())
        out["ft_diff_examples"] = jf[(jf["close"] - jf["close_ft"]).abs() > PRICE_TOL].head(10)[
            ["symbol", "trade_date", "close", "close_ft"]].to_dict("records")
    return out


def _symbol_info(xc) -> pd.DataFrame:
    u = pd.read_sql("SELECT code, exchange, name, list_date, delist_date, source FROM uni_lists", xc)
    u["symbol"] = u["code"] + "." + u["exchange"]
    u["active"] = u["delist_date"].isna()
    return u.drop_duplicates("symbol", keep="first").set_index("symbol")


def suspension_validate(xc, fin, end_date: str, window_start: str) -> dict:
    """停牌推断：上市区间内的交易日，新浪与腾讯均无 K 线 → 停牌（两源一致）；仅一源有 → 未知。"""
    cal = [d for d in load_calendar(xc) if window_start <= d <= end_date]
    s = pd.read_sql("SELECT symbol, trade_date FROM sina_daily WHERE trade_date BETWEEN ? AND ?", xc, params=(window_start, end_date))
    t = pd.read_sql("SELECT symbol, trade_date FROM tx_daily WHERE trade_date BETWEEN ? AND ?", xc, params=(window_start, end_date))
    ok_syms = {r[0] for r in xc.execute("SELECT key FROM xlog WHERE task='sina' AND status IN ('ok','empty')")} & \
        {r[0] for r in xc.execute("SELECT key FROM xlog WHERE task='tx' AND status IN ('ok','empty')")}
    s = s[s.symbol.isin(ok_syms)]
    t = t[t.symbol.isin(ok_syms)]
    # 新浪 klc 偶有停牌日 0 成交量的占位行（腾讯无该日）→ 视为无成交，不算“有 K 线”
    zero = pd.read_sql("SELECT symbol, trade_date FROM sina_daily WHERE volume=0 AND trade_date BETWEEN ? AND ?", xc,
                       params=(window_start, end_date))
    zero_set = set(zip(zero.symbol, zero.trade_date, strict=True))
    if zero_set:
        s = s[[(a_, b_) not in zero_set for a_, b_ in zip(s.symbol, s.trade_date, strict=True)]]
    # 东财停牌事件（先算，用于退市前尾段停牌的三方确认）
    tfp = pd.read_sql("SELECT code, start_date, end_date, period FROM em_tfp", xc)
    ev = set()
    caldays = np.array(cal)
    for r in tfp.itertuples():
        e = r.end_date if isinstance(r.end_date, str) and r.end_date else cal[-1]
        for d in caldays[(caldays >= r.start_date) & (caldays <= e)]:
            ev.add((r.code, str(d)))
    sset = s.groupby("symbol")["trade_date"].apply(set).to_dict()
    tset = t.groupby("symbol")["trade_date"].apply(set).to_dict()
    info = _symbol_info(xc)
    first_day = cal[0]
    rows, unk = [], []
    for sym in sorted(set(sset) | set(tset)):
        a, b = sset.get(sym, set()), tset.get(sym, set())
        present = a | b
        if not present:
            continue
        lo = min(present)
        li = info["list_date"].get(sym) if sym in info.index else None
        if li and li > first_day:
            start = max(li, lo) if li <= lo else lo
        elif li and li <= first_day:
            start = first_day
        else:
            start = lo
        last = max(present)
        active = bool(info["active"].get(sym, False)) if sym in info.index else False
        end = cal[-1] if active else last
        dl = info["delist_date"].get(sym) if sym in info.index else None
        for d in cal:
            if not active and isinstance(dl, str) and last < d < dl and (code6(sym), d) in ev:
                # 已退市股：最后一根 K 线之后、终止上市日之前，两源均无 K 线且东财停牌事件覆盖 → 停牌（三方一致）
                rows.append((sym, d, 1, "both_absent+em_tfp_pre_delist"))
                continue
            if d < start or d > end:
                continue
            if d in a and d in b:
                continue
            if d not in a and d not in b:
                rows.append((sym, d, 1, "both_sources_absent"))
            else:
                unk.append((sym, d, "only_sina" if d in a else "only_tencent"))
    df = pd.DataFrame(rows, columns=["symbol", "trade_date", "is_suspended", "basis"])
    df.to_sql("susp_inferred", fin, if_exists="replace", index=False)
    pd.DataFrame(unk, columns=["symbol", "trade_date", "basis"]).to_sql("susp_unknown", fin, if_exists="replace", index=False)
    # 与东财停牌事件比对
    inferred = {(code6(a), b) for a, b in zip(df.symbol, df.trade_date, strict=True)}
    hit = len(inferred & ev)
    # EM 事件日里，该股票在我们覆盖范围内且有 K 线（部分时段停牌或日内停牌）
    in_scope_ev = {x for x in ev if x[0] in {code6(x_) for x_ in sset}}
    ev_absent = len(in_scope_ev & inferred)
    res = {
        "calendar_days": len(cal),
        "inferred_suspended_symbol_days": int(len(df)),
        "unknown_one_source_only_days": int(len(unk)),
        "em_event_symbol_days_in_scope": len(in_scope_ev),
        "em_events_total": int(len(tfp)),
        "inferred_covered_by_em_events": hit,
        "inferred_coverage_by_em_rate": hit / max(1, len(inferred)),
        "em_event_days_absent_in_both_sources_rate": ev_absent / max(1, len(in_scope_ev)),
        "note": "东财事件仅为部分覆盖(含短停/盘中停牌)；用于校验精度而非完整性",
        "sina_zero_volume_rows_treated_absent": len(zero_set),
        "pre_delist_em_confirmed_days": int((df["basis"] == "both_absent+em_tfp_pre_delist").sum()),
    }
    # 与库内 BaoStock tradestatus（universe_daily.is_suspended）比对：重叠窗口内的混淆矩阵
    db = sqlite3.connect(f"file:{MAIN_DB}?mode=ro", uri=True)
    d = pd.read_sql("SELECT symbol code, trade_date, is_suspended FROM universe_daily WHERE source LIKE 'baostock%' "
                    "AND halt_known=1 AND is_listed=1", db)
    if len(d):
        dd = d.assign(mine=[(c, t_) in inferred for c, t_ in zip(d.code, d.trade_date, strict=True)])
        covered_syms = {code6(x) for x in sset}
        dd = dd[dd.code.isin(covered_syms)]
        res["baostock_overlap_rows"] = int(len(dd))
        res["baostock_suspended"] = int((dd.is_suspended == 1).sum())
        res["mine_suspended_in_overlap"] = int(dd.mine.sum())
        res["both_suspended"] = int(((dd.is_suspended == 1) & dd.mine).sum())
        res["only_baostock_suspended"] = int(((dd.is_suspended == 1) & ~dd.mine).sum())
        res["only_mine_suspended"] = int(((dd.is_suspended == 0) & dd.mine).sum())
        ob = dd[(dd.is_suspended == 1) & ~dd.mine]
        unk_set = {(code6(a_), b_) for a_, b_, _ in unk}
        res["only_baostock_examples"] = [
            {"code": c_, "trade_date": t_, "one_source_only": (c_, t_) in unk_set, "em_tfp": (c_, t_) in ev}
            for c_, t_ in zip(ob.code, ob.trade_date, strict=True)][:60]
    return res


ST_TYPES = ("ST", "*ST", "PT")


def _name_is_st(n: str) -> bool:
    n = str(n or "").strip().upper().replace("＊", "*")
    return n.startswith(("ST", "*ST", "S*ST", "SST"))


def st_validate(xc, fin, ft, end_date: str, window_start: str) -> dict:
    cal = [d for d in load_calendar(xc) if window_start <= d <= end_date]
    caldays = np.array(cal)
    n = len(cal)
    st = pd.read_sql("SELECT symbol, st_type, start_date, end_date FROM ft_st WHERE st_type IN ('ST','*ST','PT')", ft)

    def ymd(x):
        return f"{x[:4]}-{x[4:6]}-{x[6:8]}" if isinstance(x, str) and len(x) >= 8 else None

    arr_incl: dict[str, np.ndarray] = {}
    arr_excl: dict[str, np.ndarray] = {}
    for r in st.itertuples():
        a, b = ymd(r.start_date), ymd(r.end_date)
        m1 = caldays >= a
        m2 = m1.copy()
        if b:
            m1 &= caldays <= b
            m2 &= caldays < b
        arr_incl.setdefault(r.symbol, np.zeros(n, bool))
        arr_excl.setdefault(r.symbol, np.zeros(n, bool))
        arr_incl[r.symbol] |= m1
        arr_excl[r.symbol] |= m2
    # 库内 BaoStock isST
    db = sqlite3.connect(f"file:{MAIN_DB}?mode=ro", uri=True)
    d = pd.read_sql("SELECT symbol code, trade_date, is_st FROM universe_daily WHERE source LIKE 'baostock%' "
                    "AND st_known=1 AND is_listed=1", db)
    idx = {x: i for i, x in enumerate(cal)}
    info = _symbol_info(xc)
    code_to_sym = {code6(s_): s_ for s_ in info.index}
    out: dict = {"ft_st_symbols": len(arr_incl)}
    for name, arrs in (("end_inclusive", arr_incl), ("end_exclusive", arr_excl)):
        agree = tot = 0
        by_ex: dict[str, list[int]] = {}
        for code, g in d.groupby("code"):
            sym = code_to_sym.get(code)
            if sym is None:
                continue
            a = arrs.get(sym, np.zeros(n, bool))
            for td, v in zip(g.trade_date, g.is_st, strict=True):
                i = idx.get(td)
                if i is None:
                    continue
                tot += 1
                ok = int(a[i]) == int(v)
                agree += ok
                e = by_ex.setdefault(sym.split(".")[1], [0, 0])
                e[0] += ok
                e[1] += 1
        out[f"db_agreement_{name}"] = agree / max(1, tot)
        out[f"db_compared_{name}"] = tot
        out[f"db_by_exchange_{name}"] = {k: {"agree": v[0], "n": v[1]} for k, v in by_ex.items()}
    use_incl = out["db_agreement_end_inclusive"] >= out["db_agreement_end_exclusive"]
    out["chosen_convention"] = "end_inclusive" if use_incl else "end_exclusive"
    arrs = arr_incl if use_incl else arr_excl
    # 深交所简称变更（深市）
    rn = pd.read_sql("SELECT change_date, code, before, after FROM szse_rename ORDER BY change_date", xc)
    rn_arr: dict[str, np.ndarray] = {}
    for code, g in rn.groupby("code"):
        a = np.zeros(n, bool)
        g = g.sort_values("change_date")
        cur = _name_is_st(g.iloc[0]["before"])
        prev_i = 0
        for r in g.itertuples():
            i = int(np.searchsorted(caldays, r.change_date, side="left"))
            a[prev_i:i] = cur
            cur = _name_is_st(r.after)
            prev_i = i
        a[prev_i:] = cur
        rn_arr[code] = a
    agree = tot = 0
    dis_examples = []
    for sym, a in arrs.items():
        if not sym.endswith(".SZ") or code6(sym) not in rn_arr:
            continue
        b = rn_arr[code6(sym)]
        agree += int((a == b).sum())
        tot += n
        if (a != b).any() and len(dis_examples) < 8:
            dis_examples.append({"symbol": sym, "diff_days": int((a != b).sum())})
    # 仅 ft 有 ST 记录的深市股 + 简称变更里有过 ST 的深市股，才比较（避免大量“从未 ST”的平凡一致）
    out["szse_rename_agreement_on_st_symbols"] = agree / max(1, tot)
    out["szse_rename_compared_symbol_days"] = tot
    out["szse_rename_disagree_examples"] = dis_examples
    # 汇总：每个（symbol, day）的 ft 判定，及分歧标记（深市：ft 与简称变更不一致 → 未知）
    rows = []
    for sym, a in arrs.items():
        days = caldays[a]
        for dd in days:
            rows.append((sym, str(dd), 1))
    pd.DataFrame(rows, columns=["symbol", "trade_date", "is_st"]).to_sql("st_ft_days", fin, if_exists="replace", index=False)
    dis = []
    for sym, a in arrs.items():
        if sym.endswith(".SZ") and code6(sym) in rn_arr:
            b = rn_arr[code6(sym)]
            for i in np.where(a != b)[0]:
                dis.append((sym, cal[i], int(a[i]), int(b[i])))
    for code, b in rn_arr.items():
        sym = code_to_sym.get(code)
        if sym and sym.endswith(".SZ") and sym not in arrs and b.any():
            for i in np.where(b)[0]:
                dis.append((sym, cal[i], 0, 1))
    ddf = pd.DataFrame(dis, columns=["symbol", "trade_date", "ft_is_st", "szse_is_st"])
    # 深交所简称变更表只记“改名”，退市后名称不再变化 → 退市日之后的“仍为 ST”不是分歧，剔除
    dl = info["delist_date"].to_dict()
    keep = [not (isinstance(dl.get(sy), str) and td > dl[sy]) for sy, td in zip(ddf.symbol, ddf.trade_date, strict=True)]
    out["szse_disagree_after_delist_excluded"] = int(len(ddf) - sum(keep))
    ddf = ddf[keep]
    ddf.to_sql("st_disagree_szse", fin, if_exists="replace", index=False)
    out["szse_disagree_symbol_days"] = len(ddf)
    out["szse_disagree_symbols"] = int(ddf["symbol"].nunique())
    out["szse_disagree_ft_not_st_szse_st"] = int(((ddf.ft_is_st == 0) & (ddf.szse_is_st == 1)).sum())
    out["szse_disagree_ft_st_szse_not"] = int(((ddf.ft_is_st == 1) & (ddf.szse_is_st == 0)).sum())
    return out


def factor_validate(xc, fin, ft, end_date: str, window_start: str) -> dict:
    h = pd.read_sql("SELECT symbol, trade_date, hfq_factor FROM sina_hfq ORDER BY symbol, trade_date", xc)
    h["trade_date"] = h["trade_date"].str[:10]
    ev = []
    for sym, g in h.groupby("symbol"):
        g = g.reset_index(drop=True)
        prev = g["hfq_factor"].shift(1)
        m = (g["trade_date"] >= window_start) & prev.notna() & ((g["hfq_factor"] / prev - 1).abs() > 1e-9)
        for r in g[m].itertuples():
            ev.append((sym, r.trade_date, float(r.hfq_factor), float(g["hfq_factor"][r.Index - 1])))
    e = pd.DataFrame(ev, columns=["symbol", "effective_date", "hfq_factor", "prev_factor"])
    e["event_ratio"] = e["hfq_factor"] / e["prev_factor"]
    # ftshare：adj_factor 单日因子（≠1 的日子为除权事件）
    fa = pd.read_sql("SELECT trade_date, symbol, adj_factor, ex_adj_factor FROM ft_adj WHERE adj_factor<>1", ft)
    fa["trade_date"] = fa["trade_date"].str[:10]
    ftmin, ftmax = "2026-02-24", "2026-10-26"
    e_in = e[(e.effective_date >= ftmin) & (e.effective_date <= ftmax)]
    j = e_in.merge(fa, left_on=["symbol", "effective_date"], right_on=["symbol", "trade_date"], how="outer", indicator=True)
    both = j[j["_merge"] == "both"]
    ratio_ok = ((both["event_ratio"] / both["adj_factor"] - 1).abs() < 1e-3)
    syms_ft = set(pd.read_sql("SELECT DISTINCT symbol FROM ft_adj", ft)["symbol"])
    j_left = j[(j["_merge"] == "left_only") & j["symbol"].isin(syms_ft)]
    j_right = j[(j["_merge"] == "right_only") & j["symbol"].isin(set(h.symbol))]
    # 东财除权除息日
    em = pd.read_sql("SELECT code, ex_date FROM em_fhps WHERE ex_date IS NOT NULL AND progress LIKE '%实施%'", xc)
    emset = {(r.code, r.ex_date) for r in em.itertuples()}
    e["em_match"] = [(code6(a), b) in emset for a, b in zip(e.symbol, e.effective_date, strict=True)]
    okpairs = {(a, b) for a, b in zip(both[ratio_ok].symbol, both[ratio_ok].effective_date, strict=True)}
    badpairs = {(a, b) for a, b in zip(both[~ratio_ok].symbol, both[~ratio_ok].effective_date, strict=True)}
    e["ft_match"] = [(a, b) in okpairs for a, b in zip(e.symbol, e.effective_date, strict=True)]
    e["ft_ratio_conflict"] = [(a, b) in badpairs for a, b in zip(e.symbol, e.effective_date, strict=True)]
    # 东财比例复核：理论因子 = 前收 / ((前收 - 每股派息) / (1 + 每股送转))，与新浪事件比值一致（容许除权参考价 0.01 元取整）
    emq = pd.read_sql("SELECT code, ex_date, cash_per10, bonus_total FROM em_fhps WHERE ex_date IS NOT NULL "
                      "AND progress LIKE '%实施%'", xc)
    emq = emq.groupby(["code", "ex_date"]).agg(cash=("cash_per10", lambda x: x.fillna(0).sum()),
                                                bonus=("bonus_total", lambda x: x.fillna(0).sum())).to_dict("index")
    # 价格一致性：复权后单日涨跌幅应在涨跌停范围内（用已确认的新浪日线收盘）
    px = pd.read_sql("SELECT symbol, trade_date, close FROM bars_checked WHERE verdict='confirmed'", fin)
    pxm = px.set_index(["symbol", "trade_date"])["close"]
    cal = load_calendar(xc)
    prevd = dict(zip(cal[1:], cal[:-1], strict=True))
    cons, adjret = [], []
    for r in e.itertuples():
        pd_ = prevd.get(r.effective_date)
        c1 = pxm.get((r.symbol, r.effective_date))
        c0 = pxm.get((r.symbol, pd_)) if pd_ else None
        if c1 is None or c0 is None or c0 <= 0:
            cons.append(None)
            adjret.append(None)
            continue
        ar = c1 * r.event_ratio / c0 - 1
        adjret.append(ar)
        cons.append(bool(abs(ar) <= 0.31))  # 北交所/科创/创业板上限 30%/20%，取宽松 31% 仅排除明显错误
    e["adj_return"] = adjret
    e["price_consistent"] = cons
    theo, em_ok = [], []
    for r in e.itertuples():
        q = emq.get((code6(r.symbol), r.effective_date))
        pd_ = prevd.get(r.effective_date)
        c0 = pxm.get((r.symbol, pd_)) if pd_ else None
        if q is None or c0 is None or c0 <= 0:
            theo.append(None)
            em_ok.append(False)
            continue
        ref = (c0 - q["cash"] / 10.0) / (1.0 + q["bonus"] / 10.0)
        th = c0 / ref if ref > 0 else None
        theo.append(th)
        em_ok.append(bool(th is not None and abs(r.event_ratio / th - 1) <= max(1e-3, 0.0051 / ref)))
    e["em_theo_ratio"] = theo
    e["em_ratio_match"] = em_ok
    # 仅“日期+比例”均有第二来源确认的事件才可写库：ft 比例一致 → confirmed_ft；东财除权日且比例一致 → confirmed_em；
    # ft 比例冲突 → conflict_ft；其余（含仅价格合理）均不写。
    e["status"] = np.where(e.ft_match, "confirmed_ft", np.where(e.ft_ratio_conflict, "conflict_ft",
                           np.where(e.em_match & e.em_ratio_match, "confirmed_em",
                                    np.where(e.em_match, "em_date_only_ratio_mismatch",
                                             np.where(e.price_consistent.fillna(False).astype(bool),
                                                      "price_consistent_only", "unconfirmed")))))
    e.to_sql("factor_events", fin, if_exists="replace", index=False)
    return {
        "sina_hfq_symbols": int(h.symbol.nunique()),
        "sina_events_in_window": int(len(e)),
        "events_status": e.status.value_counts().to_dict(),
        "ft_overlap_window": [ftmin, ftmax],
        "sina_events_in_ft_window": int(len(e_in)),
        "ft_events_in_window": int(len(fa[(fa.trade_date >= ftmin) & (fa.trade_date <= ftmax)])),
        "matched_both": int(len(both)),
        "matched_ratio_within_0.1pct": int(ratio_ok.sum()),
        "sina_only_in_ft_window": int(len(j_left)),
        "ft_only_in_window": int(len(j_right)),
        "em_exdate_hit_rate_of_sina_events": float(e.em_match.mean()) if len(e) else None,
        "em_exdates_in_window": int(len([1 for c, d in emset if d >= window_start])),
        "price_consistent_rate": float(pd.Series(cons).dropna().astype(bool).mean()) if len(e) else None,
        "price_checked_events": int(pd.Series(cons).notna().sum()),
    }


def index_validate(xc, fin, window_start: str, end_date: str) -> dict:
    cols = ["open", "high", "low", "close", "volume"]
    s = pd.read_sql("SELECT * FROM idx_sina WHERE trade_date BETWEEN ? AND ?", xc, params=(window_start, end_date))
    t = pd.read_sql("SELECT * FROM idx_tx WHERE trade_date BETWEEN ? AND ?", xc, params=(window_start, end_date))
    f = pd.read_sql("SELECT * FROM idx_ft WHERE trade_date BETWEEN ? AND ?", xc, params=(window_start, end_date))
    t = t.assign(volume=t["vol_lots"] * 100, tx_amount=t["amount_wan"] * 1e4)[["code", "trade_date", *cols, "tx_amount"]]
    f = f.rename(columns={"turnover": "amount"})[["code", "trade_date", *cols, "amount"]]
    s = s[["code", "trade_date", *cols]]
    m = (s.add_suffix("_s").rename(columns={"code_s": "code", "trade_date_s": "trade_date"})
         .merge(t.add_suffix("_t").rename(columns={"code_t": "code", "trade_date_t": "trade_date"}),
                on=["code", "trade_date"], how="outer")
         .merge(f.add_suffix("_f").rename(columns={"code_f": "code", "trade_date_f": "trade_date"}),
                on=["code", "trade_date"], how="outer"))
    sf = (m["close_s"] - m["close_f"]).abs() <= 0.011
    st_ = (m["close_s"] - m["close_t"]).abs() <= 0.011
    tf = (m["close_t"] - m["close_f"]).abs() <= 0.011
    m["votes"] = sf.astype(int) + st_.astype(int) + tf.astype(int)
    m["verdict"] = np.where(m["votes"] >= 1, "confirmed", "unconfirmed")
    # 取值：优先新浪（与 ftshare 或腾讯一致时）；否则取被另两源之一印证者
    use_s = sf | st_
    for k in cols:
        m[k] = np.where(use_s, m[f"{k}_s"], m[f"{k}_t"])
    # 成交额：取腾讯（万元×1e4）。ftshare turnover 对深市指数口径不同（深证成指/创业板指仅约 0.4~0.5 倍），
    # 仅在沪市指数上用于交叉验证；深市指数以库内 BaoStock 重叠窗口交叉验证腾讯。
    m["amount"] = m["tx_amount_t"]
    m["amount_vs_tx_rel"] = (m["amount_f"] - m["tx_amount_t"]).abs() / m["amount_f"].abs()
    out = {
        "rows": int(len(m)), "confirmed": int((m.verdict == "confirmed").sum()),
        "all_three_agree": int((m.votes == 3).sum()),
        "unconfirmed": int((m.verdict != "confirmed").sum()),
        "amount_ft_vs_tx_rel_gt_0.1pct_SH_only": int(((m["amount_vs_tx_rel"] > 0.001) & m["code"].str.endswith(".SH")).sum()),
        "amount_ft_vs_tx_rel_gt_0.1pct_SZ_only": int(((m["amount_vs_tx_rel"] > 0.001) & m["code"].str.endswith(".SZ")).sum()),
    }
    keep = m[["code", "trade_date", "open", "high", "low", "close", "volume", "amount", "votes", "verdict"]]
    keep.to_sql("idx_checked", fin, if_exists="replace", index=False)
    db = sqlite3.connect(f"file:{MAIN_DB}?mode=ro", uri=True)
    d = pd.read_sql("SELECT symbol, trade_date, close, volume, amount FROM index_bars", db)
    mp = {"000001": "000001.SH", "399001": "399001.SZ", "399006": "399006.SZ", "000300": "000300.SH", "000852": "000852.SH"}
    d["code"] = d.symbol.map(mp)
    j = keep.merge(d, on=["code", "trade_date"], suffixes=("", "_db"))
    out["db_overlap_rows"] = int(len(j))
    bad = j[(j.close - j.close_db).abs() > 0.011]
    out["db_close_diff_rows"] = int(len(bad))
    out["db_close_diff_examples"] = bad.head(10)[["code", "trade_date", "close", "close_db"]].to_dict("records")
    ab = j[(j.amount - j.amount_db).abs() > 0.01 * j.amount_db.abs()]
    out["db_amount_diff_rows_by_code"] = ab.groupby("code").size().to_dict()
    out["db_volume_diff_rows_by_code"] = j[(j.volume - j.volume_db).abs() > 0.01 * j.volume].groupby("code").size().to_dict()
    vb = j[(j.volume - j.volume_db).abs() > 0.01 * j.volume]
    out["db_volume_diff_rows"] = int(len(vb))
    out["db_volume_diff_examples"] = vb.head(5)[["code", "trade_date", "volume", "volume_db"]].to_dict("records")
    return out


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--end", default="2026-10-27")
    p.add_argument("--stage", default="daily", choices=["daily", "third", "susp", "st", "factor", "index", "all"])
    a = p.parse_args(argv)
    xc = sqlite3.connect(XC, timeout=120)
    ensure_calendar(xc)
    fin = sqlite3.connect(FINAL, timeout=120)
    ft = sqlite3.connect(FT)
    res: dict = {}
    stages = ["daily", "third", "susp", "st", "factor", "index"] if a.stage == "all" else [a.stage]
    fn = {
        "daily": lambda: daily_validate(xc, fin, a.end, WINDOW_START, ft),
        "third": lambda: third_source_compare(fin, ft),
        "susp": lambda: suspension_validate(xc, fin, a.end, WINDOW_START),
        "st": lambda: st_validate(xc, fin, ft, a.end, WINDOW_START),
        "factor": lambda: factor_validate(xc, fin, ft, a.end, WINDOW_START),
        "index": lambda: index_validate(xc, fin, WINDOW_START, a.end),
    }
    for k in stages:
        res[k] = fn[k]()
    print(json.dumps(res, ensure_ascii=False, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
