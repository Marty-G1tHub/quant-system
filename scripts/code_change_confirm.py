"""证券代码变更两源确认 → staging/code_changes.sqlite（只写 staging）。

来源 A：ftshare bse-mapping（新旧代码）+ stk-code-change 时间线（生效日、旧码末个交易日）。
来源 B：券商转载的北交所官方对照表——国金证券「北交所第二批存量股票新旧代码对照表」PDF（242 只）
        与 4 家券商公告一致的首批 6 只试点名单（staging/raw/）；生效日来自券商公告：
        试点 2025-05-06，其余 2025-10-09。
新旧代码与生效日两源都一致 → CONFIRMED；非北交所的变更以上市公司实施公告为第二来源，生效日须与 ftshare 新代码首日一致，否则 UNCONFIRMED（不用于改写历史）。
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FT = ROOT / "staging" / "ftshare.sqlite"
RAW = ROOT / "staging" / "raw"
OUT = ROOT / "staging" / "code_changes.sqlite"
GJZQ = "https://www.gjzq.com.cn/upload/file/202509/北交所第二批存量股票新旧代码对照表2529017042.pdf"
NOTICE_1009 = [
    "https://www.tfzq.com/1972922256149561345.html",
    "https://www.nesc.cn/main/a/20250930/80888.shtml",
]


def _items(ft: sqlite3.Connection, task: str) -> list[dict]:
    out: list[dict] = []
    for (payload,) in ft.execute("SELECT payload FROM ft_raw WHERE task=?", (task,)):
        data = json.loads(payload)
        out.extend(data.get("items", []) if isinstance(data, dict) else data)
    return out


def _iso(text: str | None) -> str | None:
    return f"{text[:4]}-{text[4:6]}-{text[6:8]}" if text and len(text) == 8 else text


def main() -> None:
    ft = sqlite3.connect(f"file:{FT}?mode=ro", uri=True)
    ft_map = {i["old_code"]: i for i in _items(ft, "bse_mapping")}
    timeline = {(i["old_code"], i["new_code"]): i for i in _items(ft, "codechg_timeline")}
    batch2 = dict(
        re.findall(
            r"\b((?:43|8[3-7])\d{4})\s+(920\d{3})\b", (RAW / "gjzq_bse_batch2.txt").read_text()
        )
    )
    pilot = json.loads((RAW / "bse_pilot6_from_broker_notices.json").read_text())
    ext: dict[str, tuple[str, str, list[str]]] = {
        old: (new, "2025-10-09", [GJZQ, *NOTICE_1009]) for old, new in batch2.items()
    }
    for old, new in pilot["pairs"]:
        ext[old] = (new, pilot["effective_date"], pilot["sources"])
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    rows, stats = [], {"CONFIRMED": 0, "UNCONFIRMED": 0, "date_from_ft_timeline": 0}
    for old in sorted(set(ft_map) | set(ext)):
        ftr = ft_map.get(old)
        new = (ftr or {}).get("new_code") or ext[old][0]
        tl = timeline.get((old, new))
        ft_date = _iso(tl["new_first_trade_dt"]) if tl else None
        e = ext.get(old)
        ok = bool(ftr and e and ftr["new_code"] == e[0] and (ft_date is None or ft_date == e[1]))
        status = "CONFIRMED" if ok else "UNCONFIRMED"
        stats[status] += 1
        stats["date_from_ft_timeline"] += int(ft_date is not None and ok)
        sources = {
            "ftshare": ["bse-mapping"] + (["stk-code-change"] if tl else []),
            "broker_copy_of_bse_table": e[2] if e else [],
        }
        rec = [
            old,
            new,
            (ftr or {}).get("stock_name"),
            e[1] if e else ft_date,
            _iso(tl["old_last_trade_dt"]) if tl else None,
            status,
        ]
        rows.append(
            (
                *rec,
                json.dumps(sources, ensure_ascii=False),
                hashlib.sha256(json.dumps(rec).encode()).hexdigest(),
                now,
            )
        )
    ann = json.loads((RAW / "non_bse_code_changes_from_announcements.json").read_text())
    ann_map = {(p["old"], p["new"]): p for p in ann["pairs"]}
    for (old, new), tl in timeline.items():
        if new.startswith("920"):
            continue
        a = ann_map.get((old, new))
        first_day = _iso(tl["new_first_trade_dt"])
        ok = bool(a and a["effective_date"] == first_day)
        status = "CONFIRMED" if ok else "UNCONFIRMED"
        rec = [
            old,
            new,
            tl.get("stock_name"),
            first_day,
            _iso(tl["old_last_trade_dt"]),
            status,
        ]
        stats[status] += 1
        rows.append(
            (
                *rec,
                json.dumps(
                    {"ftshare": ["stk-code-change"], "announcements": a["sources"] if a else []},
                    ensure_ascii=False,
                ),
                hashlib.sha256(json.dumps(rec).encode()).hexdigest(),
                now,
            )
        )
    out = sqlite3.connect(OUT)
    out.executescript((ROOT / "proj" / "migrations" / "014_security_code_changes.sql").read_text())
    out.execute("DELETE FROM security_code_changes")
    out.executemany("INSERT INTO security_code_changes VALUES(?,?,?,?,?,?,?,?,?)", rows)
    out.commit()
    print(json.dumps(stats, ensure_ascii=False))


if __name__ == "__main__":
    main()
