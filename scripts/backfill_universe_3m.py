"""Run ~3 month full-market universe_daily backfill (BaoStock free sources)."""

from __future__ import annotations

import json
import sys
from datetime import date, timedelta
from pathlib import Path

# project root on path when run as script
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from quant_system.clock import today
from quant_system.jobs.context import build_context
from quant_system.jobs.tasks import backfill_universe_pit, update_calendar, update_reference_data
from quant_system.monitoring.logging import configure_logging
from quant_system.settings import load_settings


def main() -> int:
    settings = load_settings(ROOT)
    configure_logging(
        settings.resolve(settings.app.paths.logs),
        str(settings.logging.get("level", "INFO")),
        int(settings.logging.get("retention_days", 30)),
    )
    context = build_context(settings)
    end = today()
    start = end - timedelta(days=92)  # ~3 calendar months
    print(json.dumps({"phase": "plan", "start": start.isoformat(), "end": end.isoformat()}, ensure_ascii=False))

    print(json.dumps({"phase": "update_calendar"}, ensure_ascii=False))
    cal = update_calendar(context)
    print(json.dumps({"phase": "update_calendar_done", "result_keys": list(cal.keys())}, ensure_ascii=False, default=str))

    print(json.dumps({"phase": "update_reference_data"}, ensure_ascii=False))
    try:
        ref = update_reference_data(context)
        print(
            json.dumps(
                {"phase": "update_reference_done", "keys": list(ref.keys()) if isinstance(ref, dict) else type(ref).__name__},
                ensure_ascii=False,
                default=str,
            )
        )
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"phase": "update_reference_warn", "error": f"{type(exc).__name__}:{exc}"}, ensure_ascii=False))

    dry = backfill_universe_pit(context, start, end, dry_run=True)
    print(json.dumps({"phase": "dry_run", **dry}, ensure_ascii=False, default=str))

    print(json.dumps({"phase": "backfill_start"}, ensure_ascii=False))
    report = backfill_universe_pit(
        context,
        start,
        end,
        fetch_daily_status=True,
        dry_run=False,
        chunk_size=100,
        resume=True,
    )
    out = (
        settings.resolve(settings.app.paths.reports)
        / "audit"
        / "v0.4.0-dev"
        / f"BACKFILL_UNIVERSE_3M_{end.isoformat()}.json"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    print(json.dumps({"phase": "backfill_done", "report_path": str(out), **{k: report.get(k) for k in (
        "trade_days", "membership_symbols", "processed_symbols", "universe_rows",
        "status_error_count", "already_complete_symbols", "chunks_done",
    )}}, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
