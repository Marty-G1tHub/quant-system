"""Backfill universe_daily for 2026-10-28..2026-11-04 via BaoStock PIT."""
from __future__ import annotations
import json, sys
from datetime import date
from pathlib import Path
_p = Path(__file__).resolve()
_repo = next(c for c in _p.parents if (c / "src" / "quant_system").is_dir())
sys.path.insert(0, str(_repo / "src"))
from quant_system.workspace_paths import logs_dir, project_root  # noqa: E402
from quant_system.jobs.context import build_context  # noqa: E402
from quant_system.jobs.tasks import backfill_universe_pit  # noqa: E402
from quant_system.monitoring.logging import configure_logging  # noqa: E402
from quant_system.settings import load_settings  # noqa: E402

ROOT = project_root()

def main():
    settings = load_settings(ROOT)
    configure_logging(settings.resolve(settings.app.paths.logs), str(settings.logging.get("level", "INFO")), 30)
    ctx = build_context(settings)
    start, end = date(2026,10,28), date(2026,11,4)
    dry = backfill_universe_pit(ctx, start, end, dry_run=True)
    print(json.dumps({"dry": dry}, ensure_ascii=False, default=str))
    rep = backfill_universe_pit(ctx, start, end, fetch_daily_status=True, dry_run=False, chunk_size=100, resume=True)
    out = logs_dir() / "incr_20261105" / "universe_window_report.json"
    out.write_text(json.dumps(rep, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps({k: rep.get(k) for k in ("trade_days","membership_symbols","processed_symbols","universe_rows","status_error_count","already_complete_symbols","chunks_done")}, ensure_ascii=False, default=str))

if __name__ == "__main__":
    raise SystemExit(main() or 0)
