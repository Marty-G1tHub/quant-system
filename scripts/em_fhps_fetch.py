"""东方财富分红送配（akshare stock_fhps_em）→ staging/em_fhps.sqlite。

按报告期（季末）逐期抓取，串行、期间隔 3 秒；断点续跑（已 ok 的期跳过）。
比例口径为「每 10 股」，在确认脚本里换算为每股。只写 staging，不碰主库。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import time
from datetime import date, datetime
from pathlib import Path

STAGING = Path(__file__).resolve().parents[2] / "staging" / "em_fhps.sqlite"


def periods(start_year: int, end: date) -> list[str]:
    out = []
    for year in range(start_year, end.year + 1):
        for md in ("0331", "0630", "0930", "1231"):
            if date(year, int(md[:2]), int(md[2:])) <= end:
                out.append(f"{year}{md}")
    return out[::-1]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--start-year", type=int, default=2005)
    parser.add_argument("--sleep", type=float, default=3.0)
    args = parser.parse_args()
    import akshare as ak

    STAGING.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(STAGING)
    con.execute(
        "CREATE TABLE IF NOT EXISTS em_fhps(period TEXT, symbol TEXT, name TEXT, row_json TEXT,"
        " fetched_at TEXT, PRIMARY KEY(period, symbol, row_json))"
    )
    con.execute(
        "CREATE TABLE IF NOT EXISTS em_fhps_log(period TEXT PRIMARY KEY, status TEXT, rows INTEGER,"
        " note TEXT, fetched_at TEXT)"
    )
    done = {r[0] for r in con.execute("SELECT period FROM em_fhps_log WHERE status='ok'")}
    for period in periods(args.start_year, date.today()):
        if period in done:
            continue
        stamp = datetime.now().astimezone().isoformat(timespec="seconds")
        try:
            frame = ak.stock_fhps_em(date=period)
        except Exception as exc:  # noqa: BLE001 - 记录失败，后续重跑
            con.execute(
                "INSERT OR REPLACE INTO em_fhps_log VALUES(?,?,?,?,?)",
                (period, "failed", 0, f"{type(exc).__name__}: {str(exc)[:200]}", stamp),
            )
            con.commit()
            print(period, "failed", type(exc).__name__, flush=True)
            time.sleep(args.sleep * 10)
            continue
        rows = 0
        if frame is not None and not frame.empty:
            for record in frame.to_dict(orient="records"):
                payload = json.dumps(record, ensure_ascii=False, default=str, sort_keys=True)
                con.execute(
                    "INSERT OR IGNORE INTO em_fhps VALUES(?,?,?,?,?)",
                    (period, str(record.get("代码")), str(record.get("名称")), payload, stamp),
                )
                rows += 1
        con.execute(
            "INSERT OR REPLACE INTO em_fhps_log VALUES(?,?,?,?,?)",
            (period, "ok", rows, "", stamp),
        )
        con.commit()
        print(period, "ok", rows, flush=True)
        time.sleep(args.sleep)


if __name__ == "__main__":
    main()
