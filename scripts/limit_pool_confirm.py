"""涨停池两源确认 → staging/limit_pool.sqlite（只写 staging）。

来源 A：ftshare limit-list(limit_type=up) 当日 status='limit_up'（收盘封住涨停）。
来源 B：主库两源（新浪+腾讯）收盘价 == staging/price_limits.sqlite 中 LIMIT_CONFIRMED 的涨停价。
两者一致 → CONFIRMED，写入候选（字段只取两源可证的：收盘、涨跌幅、成交额、连板数）。
封单额、首封/末封时间、开板次数仅 ftshare 单源；若主库已有东财（akshare）同日记录且一致，
才在 seal_confirmed 中标记，否则候选行中这些字段保持 NULL。
当天（盘中、尚未收盘）的 limit-list 不参与。
"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MAIN = ROOT / "proj" / "data" / "quant_system.db"
FT = ROOT / "staging" / "ftshare.sqlite"
LIMITS = ROOT / "staging" / "price_limits.sqlite"
OUT = ROOT / "staging" / "limit_pool.sqlite"
TOL = 0.0051


def _iso(key: str) -> str:
    return f"{key[:4]}-{key[4:6]}-{key[6:8]}"


def _hhmmss(text: str | None) -> str | None:
    return text.replace(":", "") if text else None


def main() -> None:
    today = datetime.now().strftime("%Y%m%d")
    ft = sqlite3.connect(f"file:{FT}?mode=ro", uri=True)
    lim = sqlite3.connect(f"file:{LIMITS}?mode=ro", uri=True)
    db = sqlite3.connect(f"file:{MAIN}?mode=ro", uri=True)
    up_days = {
        k
        for (k,) in ft.execute(
            "SELECT qkey FROM fetch_log WHERE task='limitlist_up' AND status='ok' AND qkey<?",
            (today,),
        )
    }
    ft_up: dict[tuple[str, str], dict] = {}
    for key, payload in ft.execute("SELECT qkey,payload FROM ft_raw WHERE task='limitlist_up'"):
        if key not in up_days:
            continue
        for item in json.loads(payload):
            if item.get("status") == "limit_up" and item.get("ready", True):
                ft_up[(str(item["symbol"])[:6], _iso(key))] = item
    # 只比对 ftshare 与涨跌停价两边都覆盖的交易日
    limit_days = {d for (d,) in lim.execute("SELECT DISTINCT trade_date FROM daily_price_limits")}
    days = sorted(_iso(k) for k in up_days if _iso(k) in limit_days)
    derived: dict[tuple[str, str], tuple] = {}
    for row in lim.execute(
        "SELECT symbol,trade_date,close,ft_up,pct_change FROM daily_price_limits "
        "WHERE limit_status='LIMIT_CONFIRMED' AND ft_up IS NOT NULL"
    ):
        if row[1] in days and abs(row[2] - row[3]) <= TOL:
            derived[(row[0], row[1])] = row
    checked = {
        (s, d)
        for s, d in lim.execute(
            "SELECT symbol,trade_date FROM daily_price_limits WHERE limit_status='LIMIT_CONFIRMED'"
        )
    }
    names = dict(db.execute("SELECT symbol,name FROM stock_basic"))
    em = {
        (r[0], r[1]): r
        for r in db.execute(
            "SELECT symbol,trade_date,first_seal_time,last_seal_time,break_count "
            "FROM limit_up_records WHERE data_source='akshare'"
        )
    }
    stats: Counter[str] = Counter()
    conflicts = []
    confirmed: set[tuple[str, str]] = set()
    for k in set(ft_up) | set(derived):
        if k[1] not in days:
            continue
        a, b = k in ft_up, k in derived
        if a and b:
            confirmed.add(k)
            stats["CONFIRMED"] += 1
        elif a and k not in checked:
            stats["FT_ONLY_LIMIT_UNCHECKED"] += 1
        else:
            stats["CONFLICT_FT_ONLY" if a else "CONFLICT_CLOSE_ONLY"] += 1
            conflicts.append((k[0], k[1], "ft_only" if a else "close_only"))
    # 连板数：从首个覆盖日起向前连续均被确认才计数，链条触及覆盖起点则未知
    index = {d: i for i, d in enumerate(days)}
    rows = []
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    for sym, day in sorted(confirmed, key=lambda x: (x[1], x[0])):
        n, i = 1, index[day]
        while i - 1 >= 0 and (sym, days[i - 1]) in confirmed:
            n, i = n + 1, i - 1
        consecutive = n if i > 0 else None
        if i > 0 and (sym, days[i - 1]) not in checked:
            consecutive = None  # 前一日状态未经两源确认
        item, d = ft_up[(sym, day)], derived[(sym, day)]
        amount = db.execute(
            "SELECT amount FROM daily_bars WHERE symbol=? AND trade_date=? AND "
            "data_source LIKE '%xcheck%'",
            (sym, day),
        ).fetchone()
        seal_ok = None
        e = em.get((sym, day))
        if e:
            seal_ok = int(
                e[2] == _hhmmss(item.get("first_limit_up_time"))
                and e[4] == item.get("limit_up_break_count")
            )
            stats["EM_OVERLAP_SEAL_MATCH" if seal_ok else "EM_OVERLAP_SEAL_DIFF"] += 1
        rows.append(
            (
                sym,
                day,
                names.get(sym),
                d[2],
                d[4],
                amount[0] if amount else None,
                consecutive,
                seal_ok,
                _hhmmss(item.get("first_limit_up_time")),
                item.get("limit_up_break_count"),
                item.get("limit_up_seal_value"),
                "ftshare_limitlist+xcheck_close_at_confirmed_up_limit",
                now,
            )
        )
    out = sqlite3.connect(OUT)
    out.executescript(
        "DROP TABLE IF EXISTS candidate; DROP TABLE IF EXISTS conflict;"
        "CREATE TABLE candidate(symbol TEXT, trade_date TEXT, name TEXT, close REAL,"
        " pct_change REAL, amount REAL, consecutive_count INTEGER, seal_confirmed INTEGER,"
        " ft_first_seal_time TEXT, ft_break_count INTEGER, ft_seal_value TEXT,"
        " data_source TEXT, built_at TEXT, PRIMARY KEY(symbol, trade_date));"
        "CREATE TABLE conflict(symbol TEXT, trade_date TEXT, kind TEXT);"
    )
    out.executemany("INSERT INTO candidate VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    out.executemany("INSERT INTO conflict VALUES(?,?,?)", conflicts)
    out.commit()
    stats["days"] = len(days)
    stats["consecutive_known"] = sum(1 for r in rows if r[6] is not None)
    print(json.dumps(stats, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
