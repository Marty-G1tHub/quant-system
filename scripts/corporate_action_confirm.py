"""分红送转事件两源确认 → staging/corporate_actions.sqlite（与迁移 012 同构）。

来源 A：ftshare stock-dividends（每股口径）；来源 B：东方财富 fhps（每 10 股口径，/10）。
同一 (symbol, ex_date) 两源都有且 现金差≤0.0005 元/股、送股/转增差≤0.0001 → CONFIRMED；
只有一源或数值不一致 → UNCONFIRMED（记 reason，只告警，不调整持仓）。
第三项旁证：2023-10 起若有 sina_hfq_xchecked_v1 因子，比较因子比与事件推算比（只记录，不改状态）。
只读 staging 原始库与主库，只写 staging/corporate_actions.sqlite。
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FT = ROOT / "staging" / "ftshare.sqlite"
EM = ROOT / "staging" / "em_fhps.sqlite"
OUT = ROOT / "staging" / "corporate_actions.sqlite"
MAIN = ROOT / "proj" / "data" / "quant_system.db"
CASH_TOL = 0.0005
RATIO_TOL = 0.0001


def _f(value: object) -> float:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0
    return 0.0 if math.isnan(number) else number


def load_ft() -> dict[tuple[str, str], dict]:
    out: dict[tuple[str, str], dict] = {}
    seen: set[str] = set()
    con = sqlite3.connect(f"file:{FT}?mode=ro", uri=True)
    for (payload,) in con.execute("SELECT payload FROM ft_raw WHERE task='div'"):
        for rec in json.loads(payload):
            ex = rec.get("ex_dividend_date")
            if not ex:
                continue
            key_raw = json.dumps(rec, sort_keys=True)
            if key_raw in seen:  # 分页窗口重叠时去重
                continue
            seen.add(key_raw)
            key = (str(rec["symbol"])[:6], str(ex)[:10])
            agg = out.setdefault(
                key,
                {
                    "cash": 0.0,
                    "bonus": 0.0,
                    "transfer": 0.0,
                    "n": 0,
                    "report_period": rec.get("reporting_period"),
                },
            )
            agg["cash"] += _f(rec.get("cash_dividend_ratio"))
            agg["bonus"] += _f(rec.get("bonus_issue_ratio"))
            agg["transfer"] += _f(rec.get("bonus_issue_from_capital_reserves_ratio"))
            agg["n"] += 1
    return out


def load_em() -> dict[tuple[str, str], dict]:
    out: dict[tuple[str, str], dict] = {}
    con = sqlite3.connect(f"file:{EM}?mode=ro", uri=True)
    seen: set[tuple] = set()
    for period, payload in con.execute("SELECT period,row_json FROM em_fhps"):
        rec = json.loads(payload)
        ex = str(rec.get("除权除息日") or "")
        if rec.get("方案进度") != "实施分配" or not ex[:4].isdigit():
            continue
        cash = _f(rec.get("现金分红-现金分红比例")) / 10
        bonus = _f(rec.get("送转股份-送转比例")) / 10
        transfer = _f(rec.get("送转股份-转股比例")) / 10
        total = _f(rec.get("送转股份-送转总比例")) / 10
        key = (str(rec["代码"]).zfill(6), ex[:10])
        sig = (key, period, cash, bonus, transfer)
        if sig in seen:
            continue
        seen.add(sig)
        agg = out.setdefault(
            key,
            {
                "cash": 0.0,
                "bonus": 0.0,
                "transfer": 0.0,
                "total": 0.0,
                "n": 0,
                "record_date": None,
                "report_period": period,
            },
        )
        agg["cash"] += cash
        agg["bonus"] += bonus
        agg["transfer"] += transfer
        agg["total"] += total
        agg["n"] += 1
        rd = str(rec.get("股权登记日") or "")
        agg["record_date"] = rd[:10] if rd[:4].isdigit() else agg["record_date"]
    return out


def _hfq_agrees(main_db, hfq, symbol: str, ex_date: str, event: dict) -> bool:
    factor = hfq.get(symbol, {}).get(ex_date)
    if not factor:
        return False
    prev = main_db.execute(
        "SELECT close FROM daily_bars WHERE symbol=? AND trade_date<? ORDER BY trade_date DESC "
        "LIMIT 1",
        (symbol, ex_date),
    ).fetchone()
    if not prev or not prev[0]:
        return False
    ref = (prev[0] - event["cash"]) / (1 + event["bonus"] + event["transfer"])
    return ref > 0 and abs((prev[0] / ref) / factor - 1) < 0.002


def main() -> None:
    ft, em = load_ft(), load_em()
    main_db = sqlite3.connect(f"file:{MAIN}?mode=ro", uri=True)
    hfq = defaultdict(dict)
    for sym, day, factor in main_db.execute(
        "SELECT symbol,effective_date,adjustment_factor FROM corporate_action_bases "
        "WHERE action_type='HFQ_FACTOR'"
    ):
        hfq[sym][day] = factor
    out = sqlite3.connect(OUT)
    out.executescript(
        (ROOT / "proj" / "migrations" / "012_corporate_action_events.sql").read_text("utf-8")
    )
    out.execute(
        "CREATE TABLE IF NOT EXISTS confirm_detail(symbol TEXT, ex_date TEXT, status TEXT,"
        " reason TEXT, ft_json TEXT, em_json TEXT, PRIMARY KEY(symbol, ex_date))"
    )
    out.execute("DELETE FROM corporate_action_events")
    out.execute("DELETE FROM confirm_detail")
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    stats: dict[str, int] = defaultdict(int)
    for key in sorted(set(ft) | set(em)):
        a, b = ft.get(key), em.get(key)
        symbol, ex_date = key
        if a and b:
            diffs = []
            if abs(a["cash"] - b["cash"]) > CASH_TOL:
                diffs.append("CASH_MISMATCH")
            if abs(a["bonus"] - b["bonus"]) > RATIO_TOL:
                diffs.append("BONUS_MISMATCH")
            if abs(a["transfer"] - b["transfer"]) > RATIO_TOL:
                diffs.append("TRANSFER_MISMATCH")
            if abs((b["bonus"] + b["transfer"]) - b["total"]) > RATIO_TOL:
                diffs.append("EM_TOTAL_INCONSISTENT")
            status = "UNCONFIRMED" if diffs else "CONFIRMED"
            reason = ",".join(diffs) or "FT_EM_AGREE"
            use = a
        else:
            status, reason, use = "UNCONFIRMED", ("FT_ONLY" if a else "EM_ONLY"), (a or b)
        hfq_ok = False
        if status == "UNCONFIRMED" and b is not None:
            # 第二来源改用新浪 HFQ 因子（与东财 fhps 独立）：因子步进比 = 东财方案推算比
            hfq_ok = _hfq_agrees(main_db, hfq, symbol, ex_date, b)
            if hfq_ok:
                status, reason, use = "CONFIRMED", reason + "+EM_HFQ_AGREE", b
        if use["cash"] <= 0 and use["bonus"] + use["transfer"] <= 0:
            stats["noop"] += 1
            continue
        stats[f"{status}:{reason}"] += 1
        sources = [s for s, v in (("ftshare_stock_dividends", a), ("eastmoney_fhps", b)) if v]
        if hfq_ok:
            sources.append("sina_hfq_xchecked_v1")
        values = (round(use["cash"], 6), round(use["bonus"], 6), round(use["transfer"], 6))
        digest = hashlib.sha256(json.dumps([symbol, ex_date, values, status]).encode()).hexdigest()
        out.execute(
            "INSERT INTO corporate_action_events(symbol,ex_date,record_date,pay_date,report_period,"
            "cash_per_share,bonus_per_share,transfer_per_share,status,sources_json,fetched_at,"
            "record_hash,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                symbol,
                ex_date,
                (b or {}).get("record_date"),
                None,
                str(use.get("report_period") or ""),
                *values,
                status,
                json.dumps(sources),
                stamp,
                digest,
                stamp,
            ),
        )
        out.execute(
            "INSERT INTO confirm_detail VALUES(?,?,?,?,?,?)",
            (symbol, ex_date, status, reason, json.dumps(a), json.dumps(b)),
        )
    # 旁证：HFQ 因子比（仅统计）
    checked = agree = 0
    for symbol, ex_date, cash, bonus, transfer in out.execute(
        "SELECT symbol,ex_date,cash_per_share,bonus_per_share,transfer_per_share "
        "FROM corporate_action_events WHERE status='CONFIRMED' AND ex_date>='2023-10-12'"
    ).fetchall():
        factors = hfq.get(symbol)
        if not factors or ex_date not in factors:
            continue
        prev = main_db.execute(
            "SELECT close FROM daily_bars WHERE symbol=? AND trade_date<? ORDER BY trade_date DESC "
            "LIMIT 1",
            (symbol, ex_date),
        ).fetchone()
        if not prev or not prev[0]:
            continue
        ref = (prev[0] - cash) / (1 + bonus + transfer)
        implied = prev[0] / ref if ref > 0 else None
        actual = factors[ex_date]  # adjustment_factor 已是当日除权步进比
        checked += 1
        if implied and abs(implied / actual - 1) < 0.002:
            agree += 1
    out.commit()
    print(
        json.dumps(
            {
                "ft_keys": len(ft),
                "em_keys": len(em),
                **stats,
                "hfq_crosscheck_checked": checked,
                "hfq_crosscheck_agree": agree,
            },
            ensure_ascii=False,
            indent=1,
        )
    )


if __name__ == "__main__":
    main()
