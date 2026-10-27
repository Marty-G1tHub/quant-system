"""只读体检 SQLite 里的 daily_bars（不写库）。

用法：python scripts/audit_daily_bars.py [--db data/quant_system.db] [--json]
数据库以 ``mode=ro`` 打开，任何写入都会被 SQLite 拒绝。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from quant_system.data.bar_audit import audit_daily_bars  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="data/quant_system.db")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args()
    uri = f"file:{Path(args.db).resolve().as_posix()}?mode=ro"
    with sqlite3.connect(uri, uri=True) as connection:
        bars = pd.read_sql_query(
            "SELECT symbol, trade_date, open, high, low, close, volume, amount "
            "FROM daily_bars WHERE adjustment = 'raw'",
            connection,
        )
    report = audit_daily_bars(bars).to_dict()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"日线 {report['rows']} 行 / {report['symbols']} 只；每只中位 {report['median_rows_per_symbol']} 行；"
              f"不足60行的股票 {report['sparse_symbols_lt_60_rows']} 只")
        for name, count in report["issues"].items():
            print(f"  [{name}] {count} 行，例：{', '.join(report['examples'][name])}")
        if not report["issues"]:
            print("  未发现结构性问题")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
