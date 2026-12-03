#!/usr/bin/env python
"""交易所公开名单抓取到 staging（上交所/深交所/北交所 在市名单 + 沪深终止上市名单）。

只保存接口原样字段：代码、简称、上市日期、终止上市日期。不推断缺失值。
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
SCHEMA = """CREATE TABLE IF NOT EXISTS uni_lists(code TEXT, exchange TEXT, name TEXT, list_date TEXT, delist_date TEXT,
 board_hint TEXT, source TEXT, PRIMARY KEY(code, source));"""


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


def main(argv=None):
    import akshare as ak

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", type=Path, default=DB)
    a = p.parse_args(argv)
    con = sqlite3.connect(a.db, timeout=60)
    con.execute(SCHEMA)
    rows = []
    for board in ("主板A股", "科创板"):
        df = retry(lambda b=board: ak.stock_info_sh_name_code(b))
        rows += [(r.证券代码, "SH", r.证券简称, d(r.上市日期), None, board, "sse_active") for r in df.itertuples()]
    df = retry(lambda: ak.stock_info_sz_name_code("A股列表"))
    rows += [(r.A股代码, "SZ", r.A股简称, d(r.A股上市日期), None, r.板块, "szse_active") for r in df.itertuples()]
    df = retry(lambda: ak.stock_info_bj_name_code())
    rows += [(r.证券代码, "BJ", r.证券简称, d(r.上市日期), None, "北交所", "bse_active") for r in df.itertuples()]
    df = retry(lambda: ak.stock_info_sh_delist("全部"))
    rows += [(r.公司代码, "SH", r.公司简称, d(r.上市日期), d(r.暂停上市日期), "", "sse_delisted") for r in df.itertuples()]
    df = retry(lambda: ak.stock_info_sz_delist("终止上市公司"))
    rows += [(r.证券代码, "SZ", r.证券简称, d(r.上市日期), d(r.终止上市日期), "", "szse_delisted") for r in df.itertuples()]
    con.executemany("INSERT OR REPLACE INTO uni_lists VALUES(?,?,?,?,?,?,?)", rows)
    con.commit()
    for r in con.execute("SELECT source,count(*) FROM uni_lists GROUP BY 1"):
        print(r)


if __name__ == "__main__":
    sys.exit(main())
