"""5 分钟线两源采集（新浪 + 腾讯）→ staging/minute.sqlite。未加入定时任务，需手动运行。

- 只保留「已收完」的 bar：交易日 < 今天，或今天且当前时间 ≥ 15:05（新浪会返回未走完的当前 bar）。
- 两源 OHLC 差 ≤0.005 且成交量（统一为股，腾讯手×100）相对差 ≤1% 或绝对差 ≤200 股 → confirmed；
  高低一致、开/收只差 1 个价位 → boundary_tick_diff（边界成交归属不同，单列、不算一致）；
  其余记 conflict，均不推进主库。
- 新浪最多约 1970 根（约 2 个月），腾讯约 320 根（约 7 个交易日），只能收盘后滚动采集，补不了远期历史。
- 实测（2026-10-29，000001/600000/300750）：腾讯 5 分钟高低价常与新浪不同（疑为快照采样），
  高价股几乎全不一致，所以免费 5 分钟线目前无法两源确认，只留 staging 供研究，不用于回测成交。
- 串行，每个请求间隔 --sleep 秒（默认 1.0）。
用法：minute_collect.py --symbols 000001,600000 [--sleep 1.0]
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "staging" / "minute.sqlite"
TZ = ZoneInfo("Asia/Shanghai")
SINA = "https://quotes.sina.cn/cn/api/jsonp_v2.php/var%20_m=/CN_MarketDataService.getKLineData"
TX = "https://ifzq.gtimg.cn/appstock/app/kline/mkline"
SCHEMA = """
CREATE TABLE IF NOT EXISTS raw_5m(source TEXT, symbol TEXT, bar_end TEXT, open REAL, high REAL,
 low REAL, close REAL, volume_shares REAL, amount REAL, fetched_at TEXT,
 PRIMARY KEY(source, symbol, bar_end));
CREATE TABLE IF NOT EXISTS checked_5m(symbol TEXT, bar_end TEXT, status TEXT, detail TEXT,
 PRIMARY KEY(symbol, bar_end));
"""


def market(symbol: str) -> str:
    if symbol.startswith("6"):
        return "sh" + symbol
    if symbol.startswith(("0", "3")):
        return "sz" + symbol
    if symbol.startswith(("4", "8", "92")):
        return "bj" + symbol
    raise ValueError(symbol)


def complete(bar_end: str, now: datetime) -> bool:
    day = bar_end[:10]
    today = now.strftime("%Y-%m-%d")
    return day < today or (day == today and now.strftime("%H:%M") >= "15:05")


def fetch_sina(symbol: str) -> list[tuple]:
    r = requests.get(
        SINA,
        params={"symbol": market(symbol), "scale": "5", "ma": "no", "datalen": "1970"},
        headers={"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn/"},
        timeout=15,
    )
    r.raise_for_status()
    m = re.search(r"\((\[.*\])\)", r.text, re.S)
    rows = json.loads(m.group(1)) if m else []
    return [
        (
            x["day"],
            float(x["open"]),
            float(x["high"]),
            float(x["low"]),
            float(x["close"]),
            float(x["volume"]),
            float(x["amount"]),
        )
        for x in rows
    ]


def fetch_tx(symbol: str) -> list[tuple]:
    key = market(symbol)
    r = requests.get(TX, params={"param": f"{key},m5,,320"}, timeout=15)
    r.raise_for_status()
    rows = (r.json().get("data") or {}).get(key, {}).get("m5") or []
    out = []
    for t, o, c, h, low, v, *_ in rows:
        end = f"{t[:4]}-{t[4:6]}-{t[6:8]} {t[8:10]}:{t[10:12]}:00"
        out.append((end, float(o), float(h), float(low), float(c), round(float(v) * 100), None))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", required=True)
    ap.add_argument("--sleep", type=float, default=1.0)
    a = ap.parse_args()
    con = sqlite3.connect(OUT)
    con.executescript(SCHEMA)
    stats: dict[str, int] = {}
    for symbol in [s.strip() for s in a.symbols.split(",") if s.strip()]:
        for source, fn in (("sina", fetch_sina), ("tencent", fetch_tx)):
            now = datetime.now(TZ)
            try:
                rows = [r for r in fn(symbol) if complete(r[0], now)]
            except (requests.RequestException, ValueError, KeyError) as exc:
                stats[f"{source}_failed"] = stats.get(f"{source}_failed", 0) + 1
                print(symbol, source, "failed", type(exc).__name__)
                rows = []
            con.executemany(
                "INSERT OR REPLACE INTO raw_5m VALUES(?,?,?,?,?,?,?,?,?,?)",
                [(source, symbol, *r, now.isoformat(timespec="seconds")) for r in rows],
            )
            time.sleep(a.sleep)
        con.execute("DELETE FROM checked_5m WHERE symbol=?", (symbol,))
        both = con.execute(
            "SELECT bar_end, s.open,s.high,s.low,s.close,s.volume_shares, t.open,t.high,t.low,t.close,"
            "t.volume_shares FROM raw_5m s JOIN raw_5m t USING(symbol,bar_end) "
            "WHERE s.source='sina' AND t.source='tencent' AND symbol=?",
            (symbol,),
        ).fetchall()
        for bar_end, *v in both:
            price_ok = all(abs(v[i] - v[i + 5]) <= 0.005 for i in range(4))
            dv = abs(v[4] - v[9])
            vol_ok = dv <= 200 or dv <= 0.01 * max(v[4], v[9])
            hl_ok = all(abs(v[i] - v[i + 5]) <= 0.005 for i in (1, 2))
            oc_tick = all(abs(v[i] - v[i + 5]) <= 0.0105 for i in (0, 3))
            if price_ok and vol_ok:
                status = "confirmed"
            elif hl_ok and oc_tick and vol_ok:
                # 两家对 bar 边界成交的归属不同，开/收盘常差 1 个最小价位：单列，不当作一致
                status = "boundary_tick_diff"
            else:
                status = "conflict"
            stats[status] = stats.get(status, 0) + 1
            con.execute(
                "INSERT INTO checked_5m VALUES(?,?,?,?)", (symbol, bar_end, status, json.dumps(v))
            )
        con.commit()
    print(json.dumps(stats, ensure_ascii=False))


if __name__ == "__main__":
    main()
