"""新浪公司资料「曾用名」（akshare stock_info_change_name）→ staging/name_hist.sqlite。

只用于 ST 历史的第二来源：曾用名没有日期，只能确认「是否曾经带 ST/*ST/退 名称」。
串行、每只间隔 2 秒，断点续跑。只读主库（取待核查代码），只写 staging。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STAGING = ROOT / "staging" / "name_hist.sqlite"
MAIN = ROOT / "proj" / "data" / "quant_system.db"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sleep", type=float, default=2.0)
    args = parser.parse_args()
    import akshare as ak

    main_db = sqlite3.connect(f"file:{MAIN}?mode=ro", uri=True)
    symbols = [
        r[0]
        for r in main_db.execute(
            "SELECT DISTINCT symbol FROM universe_daily WHERE st_known=0 OR halt_known=0 "
            "ORDER BY symbol"
        )
    ]
    main_db.close()
    con = sqlite3.connect(STAGING)
    con.execute(
        "CREATE TABLE IF NOT EXISTS name_hist(symbol TEXT PRIMARY KEY, status TEXT,"
        " names_json TEXT, note TEXT, fetched_at TEXT)"
    )
    done = {
        r[0] for r in con.execute("SELECT symbol FROM name_hist WHERE status IN ('ok','empty')")
    }
    for symbol in symbols:
        if symbol in done:
            continue
        stamp = datetime.now().astimezone().isoformat(timespec="seconds")
        try:
            frame = ak.stock_info_change_name(symbol=symbol)
            names = [] if frame is None or frame.empty else [str(x) for x in frame["name"]]
            status, note = ("ok" if names else "empty"), ""
        except Exception as exc:  # noqa: BLE001 - 记录失败，不猜测
            names, status, note = [], "failed", f"{type(exc).__name__}: {str(exc)[:160]}"
        con.execute(
            "INSERT OR REPLACE INTO name_hist VALUES(?,?,?,?,?)",
            (symbol, status, json.dumps(names, ensure_ascii=False), note, stamp),
        )
        con.commit()
        print(symbol, status, len(names), flush=True)
        time.sleep(args.sleep)


if __name__ == "__main__":
    main()
