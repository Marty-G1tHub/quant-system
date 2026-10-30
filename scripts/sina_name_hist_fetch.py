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
    parser.add_argument(
        "--all",
        action="store_true",
        help="主库 stock_basic 全部代码（含已退市，供 2010~2023 段 ST 复核）",
    )
    args = parser.parse_args()
    import signal
    import socket

    def _alarm(signum, frame):
        raise TimeoutError("hard timeout 90s")

    signal.signal(signal.SIGALRM, _alarm)
    socket.setdefaulttimeout(60)  # akshare 请求无超时，防卡死
    import akshare as ak

    main_db = sqlite3.connect(f"file:{MAIN}?mode=ro", uri=True)
    sql = (
        "SELECT DISTINCT substr(symbol,1,6) FROM stock_basic ORDER BY 1"
        if args.all
        else "SELECT DISTINCT symbol FROM universe_daily WHERE st_known=0 OR halt_known=0 ORDER BY symbol"
    )
    symbols = [r[0] for r in main_db.execute(sql)]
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
        signal.alarm(90)  # 单只硬超时：socket 超时对慢速流无效，曾卡死 18 分钟
        try:
            frame = ak.stock_info_change_name(symbol=symbol)
            names = [] if frame is None or frame.empty else [str(x) for x in frame["name"]]
            status, note = ("ok" if names else "empty"), ""
        except Exception as exc:  # noqa: BLE001 - 记录失败，不猜测
            names, status, note = [], "failed", f"{type(exc).__name__}: {str(exc)[:160]}"
        finally:
            signal.alarm(0)
        con.execute(
            "INSERT OR REPLACE INTO name_hist VALUES(?,?,?,?,?)",
            (symbol, status, json.dumps(names, ensure_ascii=False), note, stamp),
        )
        con.commit()
        print(symbol, status, len(names), flush=True)
        time.sleep(args.sleep)


if __name__ == "__main__":
    main()
