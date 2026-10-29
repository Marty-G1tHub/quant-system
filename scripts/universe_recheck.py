"""复核 universe_daily 中 ST/停牌状态未知的行 → staging/universe_recheck.sqlite（只写 staging）。

ST（两源一致才改为已知）：
- 来源 A：ftshare stock-st-history 区间（ST/*ST/PT/退市整理期）；
- 来源 B：新浪曾用名（无日期，只能说明「是否曾带 ST/*ST/PT/退 名称」）。
- A 无任何区间 且 B 成功且从未带风险名称 → is_st=0、st_known=1（ST_NEG_FT_SINA）。
- 日期严格落在 A 的区间内部（不含首尾边界日） 且 B 曾带风险名称 → is_st=1、st_known=1（ST_POS_FT_SINA）。
- 其余（只有一源、两源矛盾、边界日、B 抓取失败）→ 保持未知。
停牌：当日主库有新浪+腾讯两源一致日线且成交量>0 → is_suspended=0、halt_known=1（BAR_TWO_SOURCE）；
当日两源均无日线且 ftshare 全天停牌名单包含该股 → is_suspended=1、halt_known=1（FT_SUSP_NO_BAR）；
否则保持未知（ftshare 停牌只算一源，且其早年覆盖未知）。
"""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MAIN = ROOT / "proj" / "data" / "quant_system.db"
FT = ROOT / "staging" / "ftshare.sqlite"
NAMES = ROOT / "staging" / "name_hist.sqlite"
OUT = ROOT / "staging" / "universe_recheck.sqlite"


def risky_name(name: str) -> bool:
    text = str(name).strip().upper().replace("＊", "*")
    return "ST" in text or "退" in text or text.startswith("PT")


def _iso(value: object) -> str | None:
    if value in (None, "", 0):
        return None
    text = str(value)
    return f"{text[:4]}-{text[4:6]}-{text[6:8]}" if text.isdigit() else text[:10]


def main() -> None:
    intervals: dict[str, list[tuple[str, str | None]]] = defaultdict(list)
    ft_symbols: set[str] = set()
    ft = sqlite3.connect(f"file:{FT}?mode=ro", uri=True)
    for (payload,) in ft.execute("SELECT payload FROM ft_raw WHERE task='st'"):
        for rec in json.loads(payload):
            intervals[str(rec["symbol"])[:6]].append(
                (_iso(rec.get("start_date")), _iso(rec.get("end_date")))
            )
    ok_batches = ft.execute(
        "SELECT COUNT(*) FROM fetch_log WHERE task='st' AND status='ok'"
    ).fetchone()[0]
    all_batches = ft.execute("SELECT COUNT(*) FROM fetch_log WHERE task='st'").fetchone()[0]
    # 只有 st 任务全部 ok，才能把「无区间」解读为「从未 ST」
    if ok_batches != all_batches or ok_batches == 0:
        raise SystemExit(f"ftshare st 未全部成功：{ok_batches}/{all_batches}")
    # ftshare 全天停牌名单（仅 fetch_log ok 的交易日）
    susp_days = {
        _iso(k)
        for (k,) in ft.execute("SELECT qkey FROM fetch_log WHERE task='susp' AND status='ok'")
    }
    full_day_susp: set[tuple[str, str]] = set()
    for key, payload in ft.execute("SELECT qkey,payload FROM ft_raw WHERE task='susp'"):
        for rec in json.loads(payload):
            if rec.get("suspension_type") == "full-day":
                full_day_susp.add((str(rec["symbol"])[:6], _iso(key)))
    main_db = sqlite3.connect(f"file:{MAIN}?mode=ro", uri=True)
    ft_symbols = {r[0][:6] for r in main_db.execute("SELECT symbol FROM stock_basic")}
    names = {}
    nh = sqlite3.connect(f"file:{NAMES}?mode=ro", uri=True)
    for symbol, status, names_json in nh.execute("SELECT symbol,status,names_json FROM name_hist"):
        if status == "ok":
            names[symbol] = any(risky_name(n) for n in json.loads(names_json))
    out = sqlite3.connect(OUT)
    out.execute("DROP TABLE IF EXISTS proposal")
    out.execute(
        "CREATE TABLE proposal(id INTEGER PRIMARY KEY, trade_date TEXT, symbol TEXT,"
        " is_st INTEGER, st_known INTEGER, is_suspended INTEGER, halt_known INTEGER,"
        " is_tradable INTEGER, reason_codes_json TEXT, old_json TEXT)"
    )
    stats: dict[str, int] = defaultdict(int)
    rows = main_db.execute(
        "SELECT u.id,u.trade_date,u.symbol,u.is_listed,u.is_st,u.st_known,u.is_suspended,"
        "u.halt_known,u.is_tradable,u.reason_codes_json,"
        "EXISTS(SELECT 1 FROM daily_bars d WHERE d.symbol=u.symbol AND d.trade_date=u.trade_date "
        "AND d.data_source LIKE '%xcheck%' AND d.volume>0),"
        "EXISTS(SELECT 1 FROM daily_bars d WHERE d.symbol=u.symbol AND d.trade_date=u.trade_date) "
        "FROM universe_daily u WHERE u.st_known=0 OR u.halt_known=0"
    ).fetchall()
    for (
        rid,
        day,
        symbol,
        listed,
        is_st,
        st_known,
        susp,
        halt_known,
        tradable,
        reasons_json,
        has_bar,
        any_bar,
    ) in rows:
        reasons = [r for r in json.loads(reasons_json or "[]")]
        new = {"is_st": is_st, "st_known": st_known, "is_suspended": susp, "halt_known": halt_known}
        if not st_known:
            spans = intervals.get(symbol, [])
            hist = names.get(symbol)
            if symbol in ft_symbols and not spans and hist is False:
                new.update(is_st=0, st_known=1)
                tag = "ST_NEG_FT_SINA"
            elif hist is True and any(s and s < day and (e is None or day < e) for s, e in spans):
                new.update(is_st=1, st_known=1)
                tag = "ST_POS_FT_SINA"
            else:
                tag = "ST_STILL_UNKNOWN:" + (
                    "SINA_MISSING" if hist is None else "FT_SINA_DISAGREE_OR_BOUNDARY"
                )
            stats[tag] += 1
            if new["st_known"]:
                reasons = [r for r in reasons if r != "HISTORICAL_ST_UNKNOWN"] + [tag]
        if not halt_known:
            ft_susp = (symbol, day) in full_day_susp
            if has_bar:
                if ft_susp:
                    stats["HALT_CONFLICT_BAR_VS_FT_SUSP"] += 1
                new.update(is_suspended=0, halt_known=1)
                stats["HALT_BAR_TWO_SOURCE"] += 1
                reasons = [r for r in reasons if r != "HISTORICAL_HALT_UNKNOWN"] + [
                    "HALT_BAR_TWO_SOURCE"
                ]
            elif ft_susp and not any_bar and listed and day in susp_days:
                # 新浪、腾讯均无当日日线 + ftshare 全天停牌名单 → 两源一致停牌
                new.update(is_suspended=1, halt_known=1)
                stats["HALT_FT_SUSP_NO_BAR"] += 1
                reasons = [r for r in reasons if r != "HISTORICAL_HALT_UNKNOWN"] + [
                    "HALT_FT_SUSP_NO_BAR"
                ]
            else:
                stats["HALT_STILL_UNKNOWN"] += 1
        if new == {
            "is_st": is_st,
            "st_known": st_known,
            "is_suspended": susp,
            "halt_known": halt_known,
        }:
            continue
        new_tradable = (
            int(bool(listed) and not new["is_suspended"]) if new["halt_known"] else tradable
        )
        out.execute(
            "INSERT INTO proposal VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                rid,
                day,
                symbol,
                new["is_st"],
                new["st_known"],
                new["is_suspended"],
                new["halt_known"],
                new_tradable,
                json.dumps(reasons, ensure_ascii=False),
                json.dumps([is_st, st_known, susp, halt_known, tradable]),
            ),
        )
        stats["rows_changed"] += 1
    out.commit()
    stats["rows_checked"] = len(rows)
    stats["generated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")  # type: ignore[assignment]
    print(json.dumps(stats, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
