#!/usr/bin/env python
"""ftshare（带 key）原样抓取 → staging/ftshare.sqlite。只写 staging，不碰主库。

ftshare 只算一个来源：这里只保存接口原样 JSON，后续校验脚本必须找到第二个来源一致才进主库。
- 单进程串行，默认 1.0s/次；HTTP 429 → 停（--wait-quota 时每 30 分钟 1 次小请求探测恢复）。
- 幂等续跑：fetch_log 中 status=ok 的 (task,key) 跳过。分页行数必须等于接口声明 total，否则 incomplete。
- 日志不含 key（客户端已脱敏）。

用法：ftshare_fetch.py run [--tasks st,codechg,bse,sw,div,limitlist,susp,stklimit] [--start 2010-01-01]
      ftshare_fetch.py progress
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sqlite3
import sys
import time
from pathlib import Path

_p = Path(__file__).resolve()
_src = next((c / "src" for c in _p.parents if (c / "src" / "quant_system").is_dir()), None)
if _src is not None and str(_src) not in sys.path:
    sys.path.insert(0, str(_src))
from quant_system.workspace_paths import (  # noqa: E402
    default_main_db,
    staging_dir,
)

sys.path.insert(0, str(Path(__file__).parent))
from ftshare_client import FtClient, QuotaExhausted  # noqa: E402

DB = staging_dir() / "ftshare.sqlite"
MAIN = default_main_db()
D = "api/v1/market/data/"
ALL_TASKS = "st,codechg,bse,sw,div,limitlist,susp,stklimit"

SCHEMA = """
CREATE TABLE IF NOT EXISTS ft_raw(task TEXT, qkey TEXT, page INTEGER, payload TEXT, fetched_at TEXT,
 PRIMARY KEY(task, qkey, page));
CREATE TABLE IF NOT EXISTS fetch_log(task TEXT, qkey TEXT, status TEXT, rows INTEGER, total INTEGER,
 note TEXT, fetched_at TEXT, PRIMARY KEY(task, qkey));
CREATE TABLE IF NOT EXISTS call_log(day TEXT PRIMARY KEY, calls INTEGER);
"""


def now() -> str:
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).isoformat(timespec="seconds")


class Runner:
    def __init__(self, db: Path, interval: float, wait_quota: bool):
        db.parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(db)
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.executescript(SCHEMA)
        self.cli = FtClient(min_interval=interval)
        self.wait_quota = wait_quota

    def done(self, task: str, key: str) -> bool:
        r = self.con.execute(
            "SELECT status FROM fetch_log WHERE task=? AND qkey=?", (task, key)
        ).fetchone()
        return bool(r and r[0] == "ok")

    def _count_call(self) -> None:
        self.con.execute(
            "INSERT INTO call_log VALUES(?,1) ON CONFLICT(day) DO UPDATE SET calls=calls+1",
            (dt.date.today().isoformat(),),
        )

    def get(self, path: str, **params):
        while True:
            try:
                self._count_call()
                return self.cli.get(D + path, **params)
            except QuotaExhausted as e:
                if not self.wait_quota:
                    raise
                print(f"{now()} 限流/额度：{e}；30 分钟后探测", flush=True)
                self.con.commit()
                time.sleep(1800)

    def save(self, task, key, pages: list, status, rows, total, note=""):
        ts = now()
        self.con.execute("DELETE FROM ft_raw WHERE task=? AND qkey=?", (task, key))
        self.con.executemany(
            "INSERT INTO ft_raw VALUES(?,?,?,?,?)",
            [(task, key, i, json.dumps(p, ensure_ascii=False), ts) for i, p in enumerate(pages)],
        )
        self.con.execute(
            "INSERT OR REPLACE INTO fetch_log VALUES(?,?,?,?,?,?,?)",
            (task, key, status, rows, total, note, ts),
        )
        self.con.commit()

    def single(self, task, key, path, **params):
        """非分页接口：data 为 list 或 {total, items}。"""
        if self.done(task, key):
            return None
        code, j = self.get(path, **params)
        if code != 200:
            self.save(task, key, [], "failed", 0, 0, self.cli.redact(j.get("message")))
            return None
        data = j.get("data")
        if isinstance(data, dict):
            items = data.get("items") or data.get("records") or []
            total = data.get("total", data.get("total_items", len(items)))
        else:
            items, total = data or [], len(data or [])
        status = "ok" if len(items) == total else "incomplete"
        self.save(task, key, [items], status, len(items), total)
        return items

    def paged(self, task, key, path, page_size, **params):
        if self.done(task, key):
            return None
        pages, rows, page, n_pages, total = [], 0, 1, 1, 0
        while page <= n_pages:
            code, j = self.get(path, page=page, page_size=page_size, **params)
            if code != 200 or not isinstance(j.get("data"), dict):
                self.save(task, key, [], "failed", 0, 0, self.cli.redact(j.get("message")))
                return None
            d = j["data"]
            items = d.get("records") if "records" in d else d.get("items", [])
            total = d.get("total", d.get("total_items", 0))
            n_pages = d.get("pages", d.get("total_pages", 0)) or 0
            pages.append(items or [])
            rows += len(items or [])
            if not items:
                break
            page += 1
        status = "ok" if rows == total else "incomplete"
        self.save(task, key, pages, status, rows, total)
        return pages


def symbols_from_main() -> list[str]:
    con = sqlite3.connect(f"file:{MAIN}?mode=ro", uri=True)
    out = []
    for sym, exch in con.execute("SELECT symbol, exchange FROM stock_basic"):
        code = str(sym)[:6]
        suffix = {"SH": "SH", "SSE": "SH", "SZ": "SZ", "SZSE": "SZ", "BJ": "BJ", "BSE": "BJ"}.get(
            str(exch).upper()
        )
        if suffix is None:
            suffix = "SH" if code[0] in "69" else "BJ" if code[0] in "48" else "SZ"
        out.append(f"{code}.{suffix}")
    return sorted(set(out))


def trading_days(start: str, end: str) -> list[str]:
    import akshare as ak

    days = ak.tool_trade_date_hist_sina()["trade_date"]
    return sorted((str(x) for x in days if start <= str(x) <= end), reverse=True)


def run(a) -> int:
    r = Runner(a.db, a.interval, a.wait_quota)
    tasks = a.tasks.split(",")
    end = min(a.end, dt.date.today().isoformat())
    if "st" in tasks:
        syms = symbols_from_main()
        for i in range(0, len(syms), 50):
            b = syms[i : i + 50]
            r.single("st", f"{b[0]}..{b[-1]}", "stock-st-history", symbol=",".join(b))
        print(now(), "st done", len(syms), flush=True)
    if "codechg" in tasks:
        r.single("codechg_timeline", "all", "stk_code_change_timeline")
        syms = symbols_from_main()
        for i in range(0, len(syms), 50):
            b = syms[i : i + 50]
            r.single("codechg", f"{b[0]}..{b[-1]}", "stk-code-change", trade_code=",".join(b))
        print(now(), "codechg done", flush=True)
    if "bse" in tasks:
        r.paged("bse_mapping", "all", "bse-mapping", 500)
    if "sw" in tasks:
        day = a.sw_date.replace("-", "")
        codes = []
        for level in (1, 2, 3):
            pages = r.paged(
                "sw_overview", f"{day}_L{level}", "sw-industry/overview", 500, date=day, level=level
            )
            if pages is None:
                row = r.con.execute(
                    "SELECT payload FROM ft_raw WHERE task='sw_overview' AND qkey=?",
                    (f"{day}_L{level}",),
                ).fetchall()
                pages = [json.loads(p[0]) for p in row]
            codes += [x["industryCode"] for p in pages for x in p]
        for code in codes:
            r.single("sw_hist", code, "sw-industry/constituent-history", industry_code=code)
        print(now(), "sw done", len(codes), flush=True)
    if "div" in tasks:
        y, m = int(a.div_start[:4]), 1
        months = []
        while (y, m) <= (int(end[:4]), int(end[5:7])):
            months.append((y, m))
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        for y, m in reversed(months):
            first = dt.date(y, m, 1)
            last = dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1)
            r.paged(
                "div",
                f"{y:04d}{m:02d}",
                "stock-dividends",
                200,
                since_date=first.strftime("%Y%m%d"),
                until_date=last.strftime("%Y%m%d"),
            )
        print(now(), "div done", flush=True)
    days = trading_days(a.start, end) if {"limitlist", "susp", "stklimit"} & set(tasks) else []
    for day in days:  # 新到旧，三类按天交替，任何时刻中断都能续跑
        k = day.replace("-", "")
        if "limitlist" in tasks:
            for t in ("up", "down", "up_break"):
                r.single(f"limitlist_{t}", k, "limit-list", limit_type=t, trade_date=k)
        if "susp" in tasks:
            r.paged("susp", k, "suspension-list", 200, trade_date=k)
        if "stklimit" in tasks:
            r.paged("stklimit", k, "stk-limit", 1000, trade_date=k)
        if day.endswith("-01") or day[8:] in ("10", "20"):
            print(now(), "day", day, f"calls={r.cli.calls} err={r.cli.errors}", flush=True)
    print(now(), "ALL DONE", f"calls={r.cli.calls} err={r.cli.errors}", flush=True)
    return 0


def progress(a) -> int:
    con = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    for row in con.execute(
        "SELECT task,status,count(*),sum(rows),min(qkey),max(qkey) FROM fetch_log GROUP BY 1,2 ORDER BY 1"
    ):
        print(*row)
    print("calls/day", con.execute("SELECT * FROM call_log ORDER BY day").fetchall())
    return 0


def main(argv=None) -> int:
    import socket
    # akshare/urllib 请求缺省无超时，曾导致进程卡死在 socket 上；统一兜底 60 秒
    socket.setdefaulttimeout(60)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("cmd", choices=["run", "progress"])
    p.add_argument("--db", type=Path, default=DB)
    p.add_argument("--tasks", default=ALL_TASKS)
    p.add_argument("--start", default="2010-01-01")
    p.add_argument("--end", default=dt.date.today().isoformat())
    p.add_argument("--div-start", default="2005-01")
    p.add_argument("--sw-date", default="2026-10-27")
    p.add_argument("--interval", type=float, default=1.0)
    p.add_argument("--wait-quota", action="store_true")
    a = p.parse_args(argv)
    try:
        return run(a) if a.cmd == "run" else progress(a)
    except QuotaExhausted as e:
        print(f"{now()} 额度/限流，已停止（可续跑）：{e}", flush=True)
        return 3


if __name__ == "__main__":
    sys.exit(main())
