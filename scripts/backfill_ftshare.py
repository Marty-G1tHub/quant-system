#!/usr/bin/env python
"""ftshare 公开网关历史数据抓取（只写 staging SQLite，不碰主库）。

设计原则（对应「宁慢勿错、不要幻觉」）：
- 只保存接口原样返回的字段，不插值、不补零；缺失就是缺失。
- 串行 + 最小间隔限速；超时/5xx/限流自动退避重试；全部失败则写入 fetch_log 标记 failed，下次续跑。
- 幂等可续跑：fetch_log 里 status=ok 的 (task,key) 直接跳过；表主键去重（INSERT OR REPLACE）。
- 一个交易日的分页总行数必须等于接口声明的 total，否则标记 incomplete，不入「完成」。

子命令：daily（全市场日K快照）/ adj（复权因子）/ st（ST 区间）/ status（状态变更）/ progress
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import sqlite3
import sys
import time
from pathlib import Path

import requests

_p = Path(__file__).resolve()
_src = next((c / "src" for c in _p.parents if (c / "src" / "quant_system").is_dir()), None)
if _src is not None and str(_src) not in sys.path:
    sys.path.insert(0, str(_src))
from quant_system.workspace_paths import staging_dir  # noqa: E402

BASE = "https://market.ft.tech/gateway/api/v1/market/data"
UA = "Mozilla/5.0 (quant-system data-backfill; polite, serial)"
DEFAULT_DB = staging_dir() / "ft_backfill.sqlite"
MIN_INTERVAL = 0.6

SCHEMA = """
CREATE TABLE IF NOT EXISTS ft_daily(
 trade_date TEXT, trade_code TEXT, open REAL, high REAL, low REAL, close REAL,
 volume REAL, turnover REAL, turnover_rate REAL, ts_millis INTEGER, fetched_at TEXT,
 PRIMARY KEY(trade_date, trade_code));
CREATE TABLE IF NOT EXISTS ft_adj(
 trade_date TEXT, symbol TEXT, adj_factor REAL, ex_adj_factor REAL, fetched_at TEXT,
 PRIMARY KEY(trade_date, symbol));
CREATE TABLE IF NOT EXISTS ft_st(
 symbol TEXT, st_type TEXT, st_name TEXT, start_date TEXT, end_date TEXT, delist_end INTEGER,
 reason TEXT, publish_date TEXT, fetched_at TEXT, PRIMARY KEY(symbol, st_type, start_date));
CREATE TABLE IF NOT EXISTS ft_status(
 trade_code TEXT, name TEXT, change_date TEXT, change_type TEXT, change_details TEXT, fetched_at TEXT,
 PRIMARY KEY(trade_code, change_date, change_type));
CREATE TABLE IF NOT EXISTS fetch_log(
 task TEXT, key TEXT, status TEXT, rows INTEGER, total INTEGER, note TEXT, fetched_at TEXT,
 PRIMARY KEY(task, key));
"""


def now_iso() -> str:
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).isoformat(timespec="seconds")


class QuotaExhausted(RuntimeError):
    """匿名每日配额用尽（HTTP 429）。不绕过，等待配额恢复。"""


class Client:
    def __init__(self, min_interval: float = MIN_INTERVAL, retries: int = 5):
        self.s = requests.Session()
        self.s.headers["User-Agent"] = UA
        self.min_interval = min_interval
        self.retries = retries
        self._last = 0.0
        self.calls = 0
        self.errors = 0

    def get(self, path: str, **params):
        """返回 (code, payload)。400 业务错误原样返回；网络/5xx/503 限流退避重试。"""
        last_err = "unknown"
        for attempt in range(self.retries):
            wait = self.min_interval - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            self.calls += 1
            try:
                r = self.s.get(f"{BASE}/{path}", params=params, timeout=45)
                if r.status_code == 200 or r.status_code == 400:
                    j = r.json()
                    if j.get("code") in (200, 400):
                        return j["code"], j
                    last_err = f"code={j.get('code')} {str(j)[:120]}"
                elif r.status_code == 429:
                    raise QuotaExhausted(f"HTTP 429 匿名配额用尽: {r.text[:160]}")
                else:
                    last_err = f"http {r.status_code}"
            except (requests.RequestException, ValueError) as e:
                last_err = f"{type(e).__name__}: {str(e)[:100]}"
            self.errors += 1
            time.sleep(min(60, 3 * 2**attempt))
        raise RuntimeError(f"请求失败 {path} {params}: {last_err}")


def connect(db: Path) -> sqlite3.Connection:
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    return con


def logged_ok(con, task, key) -> bool:
    r = con.execute("SELECT status FROM fetch_log WHERE task=? AND key=?", (task, key)).fetchone()
    return bool(r and r[0] in ("ok", "closed"))


def log(con, task, key, status, rows, total, note=""):
    con.execute(
        "INSERT OR REPLACE INTO fetch_log VALUES(?,?,?,?,?,?,?)",
        (task, key, status, rows, total, note, now_iso()),
    )
    con.commit()


def paged(cli: Client, path: str, page_size: int, **params):
    """拉全部分页，返回 (records, total)。pages 以接口声明为准。"""
    recs, page, total, pages = [], 1, None, 1
    while page <= pages:
        code, j = cli.get(path, page=page, page_size=page_size, **params)
        if code != 200 or not j.get("data"):
            return None, j.get("message")
        d = j["data"]
        total, pages = d["total"], d["pages"]
        recs.extend(d["records"])
        if not d["records"]:
            break
        page += 1
    return recs, total


def trading_days(start: str, end: str) -> list[str]:
    import akshare as ak

    d = ak.tool_trade_date_hist_sina()["trade_date"]
    out = sorted(str(x) for x in d if start <= str(x) <= end)
    return out


def cmd_daily(a):
    con, cli = connect(a.db), Client()
    days = trading_days(a.start, a.end)
    if a.newest_first:
        days = days[::-1]
    for day in days:
        key = day.replace("-", "")
        if logged_ok(con, "daily", day):
            continue
        recs, total = paged(cli, "stock-candlesticks-daily", 500, trade_date=key)
        if recs is None:
            log(con, "daily", day, "closed", 0, 0, f"非交易日或无数据: {total}")
            print(day, "无数据", total, flush=True)
            continue
        ok = len(recs) == total and len({r["trade_code"] for r in recs}) == total
        ts = now_iso()
        con.executemany(
            "INSERT OR REPLACE INTO ft_daily VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            [
                (day, r["trade_code"], float(r["open"]), float(r["high"]), float(r["low"]),
                 float(r["close"]), float(r["volume"]), float(r["turnover"]),
                 r.get("turnover_rate"), r.get("ts_millis"), ts)
                for r in recs
            ],
        )
        log(con, "daily", day, "ok" if ok else "incomplete", len(recs), total)
        print(day, len(recs), total, "ok" if ok else "INCOMPLETE", f"calls={cli.calls} err={cli.errors}", flush=True)


def cmd_adj(a):
    con, cli = connect(a.db), Client()
    days = trading_days(a.start, a.end)
    if a.newest_first:
        days = days[::-1]
    for day in days:
        if logged_ok(con, "adj", day):
            continue
        recs, total = paged(cli, "stock-adjust-factor", 2000, trade_date=day.replace("-", ""))
        if recs is None:
            log(con, "adj", day, "closed", 0, 0, f"无数据: {total}")
            print(day, "无数据", total, flush=True)
            continue
        ok = len(recs) == total
        ts = now_iso()
        con.executemany(
            "INSERT OR REPLACE INTO ft_adj VALUES(?,?,?,?,?)",
            [(day, r["symbol"], r["adj_factor"], r["ex_adj_factor"], ts) for r in recs],
        )
        log(con, "adj", day, "ok" if ok else "incomplete", len(recs), total)
        print(day, len(recs), total, "ok" if ok else "INCOMPLETE", flush=True)


def _symbols_from_daily(con) -> list[str]:
    """ft 快照代码 ∪ 交易所名单（在市 + 窗口内退市），保证包含窗口内退市股。"""
    out = {r[0] for r in con.execute("SELECT DISTINCT trade_code FROM ft_daily")}
    x = staging_dir() / "xcheck.sqlite"
    if x.exists():
        xc = sqlite3.connect(x)
        with contextlib.suppress(sqlite3.OperationalError):
            out |= {f"{c}.{e}" for c, e in xc.execute(
                "SELECT code, exchange FROM uni_lists WHERE delist_date IS NULL OR delist_date >= '2023-10-01'")}
    return sorted(out)


def wait_quota(cli: Client, poll_seconds: int = 1800) -> None:
    """每 30 分钟用 1 次极小请求探测配额是否恢复（不抢跑、不绕过限流）。"""
    while True:
        try:
            cli.get("stock-st-history", symbol="600000.SH")
            return
        except QuotaExhausted:
            print(f"{now_iso()} 配额未恢复，{poll_seconds}s 后再探测", flush=True)
            time.sleep(poll_seconds)


def cmd_st(a):
    con, cli = connect(a.db), Client()
    if a.wait_quota:
        wait_quota(cli)
    syms = _symbols_from_daily(con)
    for i in range(0, len(syms), 50):
        batch = syms[i : i + 50]
        key = f"{batch[0]}..{batch[-1]}"
        if logged_ok(con, "st", key):
            continue
        code, j = cli.get("stock-st-history", symbol=",".join(batch))
        if code != 200:
            log(con, "st", key, "failed", 0, 0, str(j.get("message")))
            continue
        ts = now_iso()
        con.executemany(
            "INSERT OR REPLACE INTO ft_st VALUES(?,?,?,?,?,?,?,?,?)",
            [(r["symbol"], r["st_type"], r["st_name"], str(r["start_date"]),
              None if r["end_date"] is None else str(r["end_date"]), int(bool(r["delist_end"])),
              r.get("reason"), None if r.get("publish_date") is None else str(r["publish_date"]), ts)
             for r in j["data"]],
        )
        log(con, "st", key, "ok", len(j["data"]), len(batch))
        print("st", key, len(j["data"]), flush=True)


def cmd_status(a):
    con, cli = connect(a.db), Client()
    for sym in _symbols_from_daily(con):
        if logged_ok(con, "status", sym):
            continue
        code, j = cli.get("stk-status-change", trade_code=sym)
        if code != 200:
            log(con, "status", sym, "failed", 0, 0, str(j.get("message")))
            continue
        ts = now_iso()
        con.executemany(
            "INSERT OR REPLACE INTO ft_status VALUES(?,?,?,?,?,?)",
            [(r["trade_code"], r["name"], r["change_date"], r["change_type"], r["change_details"], ts)
             for r in j["data"]],
        )
        log(con, "status", sym, "ok", len(j["data"]), len(j["data"]))
    print("status done", flush=True)


def cmd_progress(a):
    con = connect(a.db)
    for t, s, n, rows in con.execute("SELECT task,status,count(*),sum(rows) FROM fetch_log GROUP BY 1,2"):
        print(f"{t:8s} {s:11s} keys={n} rows={rows}")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("cmd", choices=["daily", "adj", "st", "status", "progress"])
    p.add_argument("--db", type=Path, default=DEFAULT_DB)
    p.add_argument("--start", default="2023-10-27")
    p.add_argument("--end", default=dt.date.today().isoformat())
    p.add_argument("--newest-first", action=argparse.BooleanOptionalAction, default=True)
    p.add_argument("--wait-quota", action="store_true", help="配额用尽时按 30 分钟间隔探测，恢复后再继续")
    a = p.parse_args(argv)
    try:
        return _dispatch(a)
    except QuotaExhausted as e:
        print(f"配额用尽，已停止（进度已落库，可续跑）：{e}", flush=True)
        return 3


def _dispatch(a):
    {"daily": cmd_daily, "adj": cmd_adj, "st": cmd_st, "status": cmd_status, "progress": cmd_progress}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
