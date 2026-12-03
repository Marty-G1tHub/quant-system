#!/usr/bin/env python
"""东财 datacenter 与深交所公开事件抓取到 staging：停牌事件、分红送转除权除息、深交所简称变更（带日期）。

原样落库，不推断。接口失败只记录，不填值。
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
import time
import warnings
from pathlib import Path

_p = Path(__file__).resolve()
_src = next((c / "src" for c in _p.parents if (c / "src" / "quant_system").is_dir()), None)
if _src is not None and str(_src) not in sys.path:
    sys.path.insert(0, str(_src))
from quant_system.workspace_paths import staging_dir  # noqa: E402

warnings.filterwarnings("ignore")
DB = staging_dir() / "xcheck.sqlite"
SCHEMA = """
CREATE TABLE IF NOT EXISTS em_tfp(code TEXT, name TEXT, start_date TEXT, end_date TEXT, period TEXT, reason TEXT,
 market TEXT, est_resume TEXT, PRIMARY KEY(code, start_date, reason));
CREATE TABLE IF NOT EXISTS em_fhps(report_date TEXT, code TEXT, name TEXT, bonus_total REAL, cash_per10 REAL,
 record_date TEXT, ex_date TEXT, progress TEXT, PRIMARY KEY(report_date, code, ex_date));
CREATE TABLE IF NOT EXISTS szse_rename(change_date TEXT, code TEXT, name_after TEXT, before TEXT, after TEXT,
 PRIMARY KEY(change_date, code, after));
"""


def retry(fn, n=4):
    for i in range(n):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001
            err = e
            time.sleep(5 * 2**i)
    raise err


def d(x):
    s = str(x)
    return None if s in ("NaT", "None", "nan", "") else s[:10]


def f(x):
    try:
        v = float(x)
        return None if v != v else v
    except (TypeError, ValueError):
        return None


def main(argv=None):
    import akshare as ak

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", type=Path, default=DB)
    p.add_argument("--since", default="2023-10-01")
    a = p.parse_args(argv)
    con = sqlite3.connect(a.db, timeout=60)
    con.executescript(SCHEMA)
    df = retry(lambda: ak.stock_tfp_em(a.since.replace("-", "")))
    con.executemany("INSERT OR REPLACE INTO em_tfp VALUES(?,?,?,?,?,?,?,?)",
                    [(r.代码, r.名称, d(r.停牌时间), d(r.停牌截止时间), r.停牌期限, r.停牌原因, r.所属市场, d(r.预计复牌时间))
                     for r in df.itertuples()])
    print("em_tfp", len(df))
    for rd in ("20230630", "20230930", "20231231", "20240331", "20240630", "20240930", "20241231",
               "20250331", "20250630", "20250930", "20251231", "20260331", "20260630"):
        try:
            df = retry(lambda r=rd: ak.stock_fhps_em(r))
        except Exception as e:  # noqa: BLE001
            print("em_fhps", rd, "FAILED", type(e).__name__)
            continue
        con.executemany(
            "INSERT OR REPLACE INTO em_fhps VALUES(?,?,?,?,?,?,?,?)",
            [(rd, str(x["代码"]), x["名称"], f(x["送转股份-送转总比例"]), f(x["现金分红-现金分红比例"]),
              d(x["股权登记日"]), d(x["除权除息日"]), x["方案进度"]) for _, x in df.iterrows()],
        )
        print("em_fhps", rd, len(df))
        time.sleep(1.5)
    df = retry(lambda: ak.stock_info_sz_change_name("简称变更"))
    con.executemany("INSERT OR REPLACE INTO szse_rename VALUES(?,?,?,?,?)",
                    [(d(r.变更日期), r.证券代码, r.证券简称, r.变更前简称, r.变更后简称) for r in df.itertuples()])
    print("szse_rename", len(df))
    con.commit()


if __name__ == "__main__":
    sys.exit(main())
