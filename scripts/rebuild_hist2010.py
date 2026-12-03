"""Rebuild a readable copy of a damaged staging hist2010.sqlite.

Used after a box reboot left the SQLite xlog tree / tx_daily index inconsistent.
Copies readable rows with a full table scan into a new file, then drops xlog
rows whose recorded counts no longer match, so fetchers can resume.

Default paths resolve via QUANT_WORKSPACE_ROOT (see workspace_paths).
This script never writes the main database.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

_p = Path(__file__).resolve()
_src = next((c / "src" for c in _p.parents if (c / "src" / "quant_system").is_dir()), None)
if _src is not None and str(_src) not in sys.path:
    sys.path.insert(0, str(_src))
from quant_system.workspace_paths import logs_dir, staging_dir  # noqa: E402


def rebuild(src_path: Path, dst_path: Path, report_path: Path) -> dict:
    src = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True)
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    dst = sqlite3.connect(dst_path)
    dst.execute("pragma journal_mode=wal")
    rep: dict = {}
    for name, sql in src.execute("select name, sql from sqlite_master where type='table'").fetchall():
        dst.execute(sql)
        cols = len(src.execute(f'select * from "{name}" limit 1').description)
        ph = ",".join("?" * cols)
        n = err = 0
        cur = src.execute(f'select * from "{name}" not indexed')
        while True:
            try:
                batch = cur.fetchmany(50000)
            except sqlite3.DatabaseError as e:
                err += 1
                rep[name + "_error"] = str(e)
                break
            if not batch:
                break
            dst.executemany(f'insert or replace into "{name}" values({ph})', batch)
            n += len(batch)
        dst.commit()
        rep[name] = {
            "read": n,
            "kept": dst.execute(f'select count(*) from "{name}"').fetchone()[0],
        }
        print(name, rep[name], flush=True)
    fix = {"tx": "tx_daily", "sina": "sina_daily"}
    dropped: dict[str, int] = {}
    for task, tbl in fix.items():
        keycol = dst.execute(f"select * from {tbl} limit 1").description[0][0]
        have = dict(dst.execute(f"select {keycol}, count(*) from {tbl} group by 1").fetchall())
        bad = [
            k
            for k, r in dst.execute(
                "select key, rows from xlog where task=? and status='ok'", (task,)
            )
            if have.get(k, 0) != r
        ]
        dst.executemany("delete from xlog where task=? and key=?", [(task, k) for k in bad])
        dropped[task] = len(bad)
    dst.commit()
    rep["xlog_ok_mismatch_dropped"] = dropped
    rep["integrity"] = dst.execute("pragma integrity_check").fetchone()[0]
    rep["xlog"] = dst.execute("select task,status,count(*) from xlog group by 1,2").fetchall()
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(rep, ensure_ascii=False, default=str, indent=1), encoding="utf-8")
    print(json.dumps(rep, ensure_ascii=False, default=str))
    return rep


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--src", type=Path, default=staging_dir() / "hist2010.sqlite")
    p.add_argument("--dst", type=Path, default=staging_dir() / "hist2010_rebuilt.sqlite")
    p.add_argument("--report", type=Path, default=logs_dir() / "hist2010" / "rebuild_report.json")
    a = p.parse_args(argv)
    rebuild(a.src, a.dst, a.report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
