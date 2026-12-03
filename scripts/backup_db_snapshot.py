#!/usr/bin/env python
"""用 SQLite 在线备份 API 生成带时间戳的一致性备份，并记录 sha256（同目录 .sha256 文件）。"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import sqlite3
import sys
from pathlib import Path

_p = Path(__file__).resolve()
_src = next((c / "src" for c in _p.parents if (c / "src" / "quant_system").is_dir()), None)
if _src is not None and str(_src) not in sys.path:
    sys.path.insert(0, str(_src))
from quant_system.workspace_paths import backups_dir  # noqa: E402


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def backup(src: Path, out_dir: Path, tag: str = "") -> tuple[Path, str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    dst = out_dir / f"{src.stem}.{ts}{('.' + tag) if tag else ''}.bak"
    s = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    d = sqlite3.connect(dst)
    with d:
        s.backup(d)
    s.close()
    ok = d.execute("PRAGMA integrity_check").fetchone()[0]
    d.close()
    if ok != "ok":
        raise RuntimeError(f"备份完整性检查失败: {ok}")
    digest = sha256_file(dst)
    (dst.parent / (dst.name + ".sha256")).write_text(f"{digest}  {dst.name}\n", encoding="utf-8")
    return dst, digest


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--src", type=Path, default=Path("data/quant_system.db"))
    p.add_argument("--out", type=Path, default=backups_dir())
    p.add_argument("--tag", default="")
    a = p.parse_args(argv)
    dst, digest = backup(a.src, a.out, a.tag)
    print(dst, digest, dst.stat().st_size)


if __name__ == "__main__":
    sys.exit(main())
