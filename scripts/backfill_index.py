#!/usr/bin/env python
"""指数日线抓取到 staging：新浪 / 腾讯 / ftshare 三源（原样保存，量额单位在列名里标注）。

- sina: akshare.stock_zh_index_daily，量=股(指数成交量,与 ftshare 同口径)，无成交额。
- tx:   newfqkline，量=手、额=万元。
- ft:   ftshare index-candlesticks（Day/none），量与新浪同口径，额=元；接口限制单次窗口≤12个自然月，按年分段拉。
"""
from __future__ import annotations

import argparse
import datetime as dt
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
INDEXES = {  # 项目内 5 个 + 3 个常用基准；键=ftshare 代码
    "000001.SH": "sh000001", "000300.SH": "sh000300", "000852.SH": "sh000852",
    "399001.SZ": "sz399001", "399006.SZ": "sz399006",
    "000905.SH": "sh000905", "000016.SH": "sh000016", "000688.SH": "sh000688",
}
DB = staging_dir() / "xcheck.sqlite"
UA = {"User-Agent": "Mozilla/5.0"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS idx_sina(code TEXT, trade_date TEXT, open REAL, high REAL, low REAL, close REAL, volume REAL, PRIMARY KEY(code,trade_date));
CREATE TABLE IF NOT EXISTS idx_tx(code TEXT, trade_date TEXT, open REAL, close REAL, high REAL, low REAL, vol_lots REAL, amount_wan REAL, PRIMARY KEY(code,trade_date));
CREATE TABLE IF NOT EXISTS idx_ft(code TEXT, trade_date TEXT, open REAL, high REAL, low REAL, close REAL, volume REAL, turnover REAL, PRIMARY KEY(code,trade_date));
"""


def ms(d: dt.date) -> int:
    return int(dt.datetime(d.year, d.month, d.day, tzinfo=dt.timezone(dt.timedelta(hours=8))).timestamp() * 1000)


def main(argv=None):
    import akshare as ak

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", type=Path, default=DB)
    p.add_argument("--start", default="2023-10-01")
    p.add_argument("--end", default="2026-10-27")
    p.add_argument("--no-ft", action="store_true", help="不请求 ftshare（ftshare 抓取进程在跑时必须加，保持串行）")
    a = p.parse_args(argv)
    con = sqlite3.connect(a.db, timeout=60)
    con.executescript(SCHEMA)
    s = requests.Session()
    for code, pf in INDEXES.items():
        d = ak.stock_zh_index_daily(pf)
        rows = [(code, str(r.date), r.open, r.high, r.low, r.close, r.volume) for r in d.itertuples()
                if a.start <= str(r.date) <= a.end]
        con.executemany("INSERT OR REPLACE INTO idx_sina VALUES(?,?,?,?,?,?,?)", rows)
        print(code, "sina", len(rows), flush=True)
        time.sleep(0.5)
        # 腾讯单次最多 2000 根，按 6 个自然年分段
        rows = []
        seg0 = dt.date.fromisoformat(a.start)
        seg_end = dt.date.fromisoformat(a.end)
        while seg0 <= seg_end:
            seg1 = min(seg_end, dt.date(seg0.year + 6, 1, 1) - dt.timedelta(days=1))
            j = s.get("https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get",
                      params={"param": f"{pf},day,{seg0},{seg1},2000,"}, headers=UA, timeout=30).json()
            day = ((j.get("data") or {}).get(pf) or {}).get("day") or []
            rows += [(code, r[0], float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5]), float(r[8]))
                     for r in day if a.start <= r[0] <= a.end]
            seg0 = seg1 + dt.timedelta(days=1)
            time.sleep(0.5)
        con.executemany("INSERT OR REPLACE INTO idx_tx VALUES(?,?,?,?,?,?,?,?)", rows)
        print(code, "tx", len(rows), flush=True)
        time.sleep(0.5)
        if a.no_ft:
            con.commit()
            continue
        y0 = dt.date.fromisoformat(a.start)
        end = dt.date.fromisoformat(a.end)
        n = 0
        while y0 <= end:
            y1 = min(end, y0 + dt.timedelta(days=330))
            for att in range(4):
                try:
                    j = s.get("https://market.ft.tech/gateway/api/v1/market/data/index-candlesticks",
                              params={"symbol": code, "interval_unit": "Day", "adjust_kind": "none",
                                      "since_ts_millis": ms(y0), "until_ts_millis": ms(y1 + dt.timedelta(days=1)),
                                      "limit": 500}, headers=UA, timeout=40).json()
                    if j.get("code") == 200:
                        break
                except Exception:  # noqa: BLE001
                    pass
                time.sleep(3 * 2**att)
            else:
                print(code, "ft failed", y0, flush=True)
                y0 = y1 + dt.timedelta(days=1)
                continue
            rows = []
            for r in j["data"]:
                day = dt.datetime.fromtimestamp(r["ts_millis"] / 1000, dt.timezone(dt.timedelta(hours=8))).date().isoformat()
                rows.append((code, day, float(r["open"]), float(r["high"]), float(r["low"]), float(r["close"]),
                             float(r["volume"]), float(r["turnover"])))
            con.executemany("INSERT OR REPLACE INTO idx_ft VALUES(?,?,?,?,?,?,?,?)", rows)
            n += len(rows)
            y0 = y1 + dt.timedelta(days=1)
            time.sleep(0.6)
        print(code, "ft", n, flush=True)
        con.commit()


if __name__ == "__main__":
    sys.exit(main())
