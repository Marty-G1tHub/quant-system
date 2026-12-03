#!/usr/bin/env python
"""第二/第三数据源抓取（仅写 staging，用于交叉验证 ftshare 主数据）。

- tencent：proxy.finance.qq.com newfqkline 不复权日K（全市场，含已退市）。量单位=手，额单位=万元，原样保存。
- sina：akshare.stock_zh_a_daily（klc，量=股、额=元，不复权）+ hfq 复权因子，仅抽样；退市股 klc 不可用时
  回退新浪 JSON K 线（量=股，无成交额，最多 1023 根）。
全部串行限速、可续跑（xlog 记录）。失败只记录原因，不填值。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import random
import re
import sqlite3
import sys
import time
import warnings
from pathlib import Path

import requests

_p = Path(__file__).resolve()
_src = next((c / "src" for c in _p.parents if (c / "src" / "quant_system").is_dir()), None)
if _src is not None and str(_src) not in sys.path:
    sys.path.insert(0, str(_src))
from quant_system.workspace_paths import staging_dir  # noqa: E402

warnings.filterwarnings("ignore")
UA = {"User-Agent": "Mozilla/5.0"}
TX = "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get"
SINA_JSON = "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData"
FT_DB = staging_dir() / "ft_backfill.sqlite"
DB = staging_dir() / "xcheck.sqlite"

SCHEMA = """
CREATE TABLE IF NOT EXISTS tx_daily(symbol TEXT, trade_date TEXT, open REAL, close REAL, high REAL, low REAL,
 vol_lots REAL, amount_wan REAL, PRIMARY KEY(symbol, trade_date));
CREATE TABLE IF NOT EXISTS sina_daily(symbol TEXT, trade_date TEXT, open REAL, high REAL, low REAL, close REAL,
 volume REAL, amount REAL, turnover REAL, via TEXT, PRIMARY KEY(symbol, trade_date));
CREATE TABLE IF NOT EXISTS sina_hfq(symbol TEXT, trade_date TEXT, hfq_factor REAL, PRIMARY KEY(symbol, trade_date));
CREATE TABLE IF NOT EXISTS tx_turnover(symbol TEXT, trade_date TEXT, turnover_pct REAL, PRIMARY KEY(symbol, trade_date));
CREATE TABLE IF NOT EXISTS xlog(task TEXT, key TEXT, status TEXT, rows INTEGER, note TEXT, at TEXT, PRIMARY KEY(task,key));
"""


def prefix(code: str) -> str:
    num, ex = code.split(".")
    return ex.lower() + num


def connect(p: Path):
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p, timeout=60)
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    return con


def done(con, task, key):
    return con.execute("SELECT 1 FROM xlog WHERE task=? AND key=? AND status IN ('ok','empty')", (task, key)).fetchone()


def xlog(con, task, key, status, rows, note=""):
    con.execute("INSERT OR REPLACE INTO xlog VALUES(?,?,?,?,?,?)",
                (task, key, status, rows, note, dt.datetime.now().isoformat(timespec="seconds")))
    con.commit()


def symbols(ft_db: Path, db: Path = DB, since: str = "2023-10-01") -> list[str]:
    """全市场代码 = 交易所在市名单 ∪ 窗口内终止上市名单（delist>=since）∪ ftshare 快照中出现过的代码（含已更名的旧北交所代码）。"""
    out: set[str] = set()
    c = sqlite3.connect(db)
    try:
        for code, ex in c.execute(
            "SELECT code, exchange FROM uni_lists WHERE delist_date IS NULL OR delist_date >= ?", (since,)
        ):
            out.add(f"{code}.{ex}")
    except sqlite3.OperationalError:
        pass
    if ft_db.exists():
        f = sqlite3.connect(ft_db)
        out |= {r[0] for r in f.execute("SELECT DISTINCT trade_code FROM ft_daily")}
    return sorted(out)


MAIN_DB = Path(__file__).resolve().parents[1] / "data" / "quant_system.db"


def main_db_symbols(start: str, main_db: Path = MAIN_DB) -> list[str]:
    """主库 stock_basic 中的 A 股（含已退市）：未退市或退市日 >= start。只读打开主库。"""
    c = sqlite3.connect(f"file:{main_db}?mode=ro", uri=True)
    rows = c.execute(
        "SELECT symbol, exchange FROM stock_basic WHERE security_type='stock' AND (delist_date IS NULL OR delist_date >= ?)",
        (start,),
    ).fetchall()
    return sorted(f"{s}.{e}" for s, e in rows)


def resolve_symbols(a) -> list[str]:
    if getattr(a, "symbols_from", "ft") == "main":
        return main_db_symbols(a.start)
    return symbols(a.ft_db, a.db)


def year_windows(start: str, end: str, years: int = 4) -> list[tuple[str, str]]:
    """把 [start,end] 切成不超过 years 年的窗口（腾讯单次最多 2000 根）。"""
    s, e = dt.date.fromisoformat(start), dt.date.fromisoformat(end)
    out = []
    while s <= e:
        nxt = min(e, dt.date(s.year + years, 1, 1) - dt.timedelta(days=1))
        out.append((s.isoformat(), nxt.isoformat()))
        s = nxt + dt.timedelta(days=1)
    return out


def sample_symbols(ft_db: Path, n: int, seed: int = 20261027) -> list[str]:
    """分层抽样：窗口内提前消失（退市/终止）的全部 + 各板块随机。种子固定可复现。"""
    c = sqlite3.connect(ft_db)
    last = {s: d for s, d in c.execute("SELECT trade_code, max(trade_date) FROM ft_daily GROUP BY 1")}
    maxd = max(last.values())
    gone = sorted(s for s, d in last.items() if d < maxd)
    live = sorted(set(last) - set(gone))
    rng = random.Random(seed)
    bj = [s for s in live if s.endswith(".BJ")]
    rest = [s for s in live if not s.endswith(".BJ")]
    pick = set(gone[: n // 3]) | set(rng.sample(bj, min(len(bj), n // 8)))
    pick |= set(rng.sample(rest, min(len(rest), n - len(pick))))
    return sorted(pick)


def _fetch_tx_once(cli: requests.Session, code: str, start: str, end: str):
    r = cli.get(TX, params={"param": f"{prefix(code)},day,{start},{end},2000,"}, headers=UA, timeout=30)
    j = r.json()
    d = (j.get("data") or {}).get(prefix(code))
    if not d:
        return None
    return d.get("day") or []


def fetch_tx(cli: requests.Session, code: str, start: str, end: str, sleep: float = 0.3):
    """按 4 年窗口分段抓取并按日期去重；任何一段异常即整体抛出（不留半截数据）。"""
    seen: dict[str, list] = {}
    got_any = False
    wins = year_windows(start, end)
    for i, (ws, we) in enumerate(wins):
        rows = _fetch_tx_once(cli, code, ws, we)
        if rows is not None:
            got_any = True
            for r in rows:
                if ws <= r[0] <= we:
                    seen[r[0]] = r
        if i + 1 < len(wins):
            time.sleep(sleep)
    if not got_any:
        return None
    return [seen[k] for k in sorted(seen)]


def cmd_tx(a):
    con = connect(a.db)
    s = requests.Session()
    syms = resolve_symbols(a)
    si, sn = map(int, a.shard.split("/"))
    syms = syms[si::sn]
    for code in syms:
        if done(con, "tx", code):
            continue
        rows = None
        for att in range(4):
            try:
                rows = fetch_tx(s, code, a.start, a.end)
                break
            except Exception as e:  # noqa: BLE001
                note = f"{type(e).__name__}: {str(e)[:80]}"
                time.sleep(3 * 2**att)
        else:
            xlog(con, "tx", code, "failed", 0, note)
            continue
        if not rows:
            xlog(con, "tx", code, "empty", 0, "接口无K线")
        else:
            con.executemany(
                "INSERT OR REPLACE INTO tx_daily VALUES(?,?,?,?,?,?,?,?)",
                [(code, r[0], float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5]),
                  float(r[8]) if len(r) > 8 and r[8] not in ("", None) else None) for r in rows],
            )
            xlog(con, "tx", code, "ok", len(rows))
        time.sleep(a.sleep)


def cmd_tx_turnover(a):
    """补抓腾讯日 K 第 8 列换手率（%，两位小数），仅用于与新浪 klc 换手率逐行交叉验证；只处理 tx 已 ok 的代码。"""
    con = connect(a.db)
    s = requests.Session()
    syms = [r[0] for r in con.execute("SELECT key FROM xlog WHERE task='tx' AND status='ok' ORDER BY key")]
    si, sn = map(int, a.shard.split("/"))
    for code in syms[si::sn]:
        if done(con, "tx_to", code):
            continue
        rows = None
        note = ""
        for att in range(4):
            try:
                rows = fetch_tx(s, code, a.start, a.end)
                break
            except Exception as e:  # noqa: BLE001
                note = f"{type(e).__name__}: {str(e)[:80]}"
                time.sleep(3 * 2**att)
        else:
            xlog(con, "tx_to", code, "failed", 0, note)
            continue
        vals = [(code, r[0], float(r[7])) for r in (rows or [])
                if a.start <= r[0] <= a.end and len(r) > 7 and r[7] not in ("", None)]
        con.executemany("INSERT OR REPLACE INTO tx_turnover VALUES(?,?,?)", vals)
        xlog(con, "tx_to", code, "ok" if vals else "empty", len(vals))
        time.sleep(a.sleep)


def sina_json(cli, code):
    r = cli.get(SINA_JSON, params={"symbol": prefix(code), "scale": 240, "ma": "no", "datalen": 1023},
                headers=UA, timeout=30)
    t = r.text.strip()
    if not t or t == "null":
        return []
    return json.loads(re.sub(r"([{,])(\w+):", r'\1"\2":', t))


def cmd_sina(a):
    import akshare as ak

    con = connect(a.db)
    s = requests.Session()
    syms = sample_symbols(a.ft_db, a.n) if a.n > 0 else resolve_symbols(a)
    si, sn = map(int, a.shard.split("/"))
    syms = syms[si::sn]
    for code in syms:
        if done(con, "sina", code):
            continue
        pfx = prefix(code)
        start, end = a.start.replace("-", ""), a.end.replace("-", "")
        via, df = "klc", None
        try:
            df = ak.stock_zh_a_daily(pfx, start, end, "")
        except Exception as e:  # noqa: BLE001
            note = f"klc {type(e).__name__}: {str(e)[:60]}"
        if df is None or len(df) == 0:
            via = "json"
            try:
                js = sina_json(s, code)
            except Exception as e:  # noqa: BLE001
                xlog(con, "sina", code, "failed", 0, f"{note}; json {type(e).__name__}")
                continue
            rows = [(code, r["day"], float(r["open"]), float(r["high"]), float(r["low"]), float(r["close"]),
                     float(r["volume"]), None, None, via) for r in js if start <= r["day"].replace("-", "") <= end]
        else:
            rows = [(code, str(r.date), r.open, r.high, r.low, r.close, r.volume, r.amount, r.turnover, via)
                    for r in df.itertuples()]
        con.executemany("INSERT OR REPLACE INTO sina_daily VALUES(?,?,?,?,?,?,?,?,?,?)", rows)
        try:
            f = ak.stock_zh_a_daily(pfx, adjust="hfq-factor")
            con.executemany("INSERT OR REPLACE INTO sina_hfq VALUES(?,?,?)",
                            [(code, str(r.date), float(r.hfq_factor)) for r in f.itertuples()])
        except Exception as e:  # noqa: BLE001
            xlog(con, "sina_hfq", code, "failed", 0, f"{type(e).__name__}: {str(e)[:60]}")
        xlog(con, "sina", code, "ok" if rows else "empty", len(rows), via)
        time.sleep(a.sleep)


def cmd_retry(a):
    """重试 xlog 中 failed/empty 的条目（sina 日线、sina_hfq、tx）；每只最多 a.tries 次指数退避。
    仍失败/仍为空的保留原状态并在 note 记“retry×N 仍失败/仍为空”，不填值（缺失即缺失）。"""
    import akshare as ak

    con = connect(a.db)
    s = requests.Session()
    todo = con.execute("SELECT task, key, status FROM xlog WHERE status IN ('failed','empty') ORDER BY task, key").fetchall()
    if a.task:
        todo = [t for t in todo if t[0] == a.task]
    if a.keys:
        want = set(a.keys.split(","))
        todo = [t for t in todo if t[1] in want]
    start, end = a.start.replace("-", ""), a.end.replace("-", "")
    for task, code, old in todo:
        pfx = prefix(code)
        status, rows_n, note = old, 0, ""
        for att in range(a.tries):
            try:
                if task == "tx":
                    rows = fetch_tx(s, code, a.start, a.end) or []
                    if rows:
                        con.executemany(
                            "INSERT OR REPLACE INTO tx_daily VALUES(?,?,?,?,?,?,?,?)",
                            [(code, r[0], float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5]),
                              float(r[8]) if len(r) > 8 and r[8] not in ("", None) else None) for r in rows])
                    status, rows_n, note = ("ok" if rows else "empty"), len(rows), "retry"
                elif task == "sina":
                    via, df = "klc", None
                    try:
                        df = ak.stock_zh_a_daily(pfx, start, end, "")
                    except Exception as e:  # noqa: BLE001
                        note = f"klc {type(e).__name__}"
                    if df is None or len(df) == 0:
                        via = "json"
                        js = sina_json(s, code)
                        rows = [(code, r["day"], float(r["open"]), float(r["high"]), float(r["low"]), float(r["close"]),
                                 float(r["volume"]), None, None, via) for r in js
                                if start <= r["day"].replace("-", "") <= end]
                    else:
                        rows = [(code, str(r.date), r.open, r.high, r.low, r.close, r.volume, r.amount, r.turnover, via)
                                for r in df.itertuples()]
                    con.executemany("INSERT OR REPLACE INTO sina_daily VALUES(?,?,?,?,?,?,?,?,?,?)", rows)
                    status, rows_n, note = ("ok" if rows else "empty"), len(rows), f"retry {via}"
                elif task == "sina_hfq":
                    f = ak.stock_zh_a_daily(pfx, adjust="hfq-factor")
                    con.executemany("INSERT OR REPLACE INTO sina_hfq VALUES(?,?,?)",
                                    [(code, str(r.date), float(r.hfq_factor)) for r in f.itertuples()])
                    status, rows_n, note = "ok", len(f), "retry"
                break
            except Exception as e:  # noqa: BLE001
                status, note = "failed", f"retry×{att + 1} 仍失败 {type(e).__name__}: {str(e)[:60]}"
                time.sleep(3 * 2**att)
        if status == "empty":
            note = f"retry×{a.tries if note == '' else 1} 仍为空 {note}".strip()
        xlog(con, task, code, status, rows_n, note)
        print(task, code, old, "->", status, rows_n, note, flush=True)
        time.sleep(a.sleep)


def cmd_sina_klc(a):
    """对 sina_daily 中 via=json 的代码（JSON 回退最多 1023 根，早段只有腾讯单源）单进程串行补抓新浪 klc。
    klc 有数据 → INSERT OR REPLACE（via=klc，同日 JSON 行被 klc 行取代）；klc 仍为空/失败 → 保留原 JSON 行，
    xlog(task=sina_klc) 记 empty/failed，不填值。可续跑。"""
    import akshare as ak

    con = connect(a.db)
    syms = [r[0] for r in con.execute("SELECT DISTINCT symbol FROM sina_daily WHERE via='json' ORDER BY 1")]
    start, end = a.start.replace("-", ""), a.end.replace("-", "")
    print(f"sina_klc 目标 {len(syms)} 只", flush=True)
    for code in syms:
        if done(con, "sina_klc", code):
            continue
        df, note = None, ""
        for att in range(a.tries):
            try:
                df = ak.stock_zh_a_daily(prefix(code), start, end, "")
                note = ""
                break
            except Exception as e:  # noqa: BLE001
                note = f"klc×{att + 1} {type(e).__name__}: {str(e)[:60]}"
                time.sleep(3 * 2**att)
        if note:
            xlog(con, "sina_klc", code, "failed", 0, note)
        elif df is None or len(df) == 0:
            xlog(con, "sina_klc", code, "empty", 0, "klc 无K线，保留 JSON 行")
        else:
            rows = [(code, str(r.date), r.open, r.high, r.low, r.close, r.volume, r.amount, r.turnover, "klc")
                    for r in df.itertuples()]
            con.executemany("INSERT OR REPLACE INTO sina_daily VALUES(?,?,?,?,?,?,?,?,?,?)", rows)
            xlog(con, "sina_klc", code, "ok", len(rows), "klc 取代 JSON")
        print(code, con.execute("SELECT status, rows, note FROM xlog WHERE task='sina_klc' AND key=?", (code,)).fetchone(),
              flush=True)
        time.sleep(a.sleep)


def main(argv=None):
    import socket
    # akshare/urllib 请求缺省无超时，曾导致进程卡死在 socket 上；统一兜底 60 秒
    socket.setdefaulttimeout(60)
    # requests 显式 timeout=None 时不受 socket 默认超时约束（akshare 不传 timeout）→ 给 Session.request 补默认超时
    if not getattr(requests.Session.request, "_default_timeout", False):
        _orig_request = requests.Session.request

        def _request_with_timeout(self, method, url, **kw):
            if kw.get("timeout") is None:
                kw["timeout"] = (15, 60)
            return _orig_request(self, method, url, **kw)

        _request_with_timeout._default_timeout = True
        requests.Session.request = _request_with_timeout
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("cmd", choices=["tx", "sina", "retry", "tx_turnover", "sina_klc", "progress"])
    p.add_argument("--db", type=Path, default=DB)
    p.add_argument("--ft-db", type=Path, default=FT_DB)
    p.add_argument("--start", default="2023-10-01")
    p.add_argument("--end", default="2026-10-27")
    p.add_argument("--n", type=int, default=500, help="抽样数；0=全市场")
    p.add_argument("--sleep", type=float, default=0.5)
    p.add_argument("--shard", default="0/1", help="i/n：只处理第 i 份（并行但限速）")
    p.add_argument("--tries", type=int, default=3, help="retry：每只最多重试次数")
    p.add_argument("--task", default="", help="retry：只重试该 task（sina/sina_hfq/tx）")
    p.add_argument("--keys", default="", help="retry：只重试这些代码（逗号分隔）")
    p.add_argument("--symbols-from", choices=["ft", "main"], default="ft",
                   help="ft=交易所名单∪ftshare 快照（第一轮）；main=主库 stock_basic 含已退市（向前扩展）")
    a = p.parse_args(argv)
    if a.cmd == "progress":
        con = connect(a.db)
        for r in con.execute("SELECT task,status,count(*),sum(rows) FROM xlog GROUP BY 1,2"):
            print(r)
        return
    {"tx": cmd_tx, "sina": cmd_sina, "retry": cmd_retry, "tx_turnover": cmd_tx_turnover, "sina_klc": cmd_sina_klc}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
