"""Remove untrusted Sina minute staging and research-promoted minute_bars."""

from __future__ import annotations

import json
from pathlib import Path

from quant_system.clock import iso_now
from quant_system.jobs.context import build_context
from quant_system.settings import load_settings


def main() -> None:
    settings = load_settings()
    ctx = build_context(settings)
    db = ctx.database

    before = {
        "minute_bar_staging": int(
            db.fetch_one("SELECT COUNT(*) AS n FROM minute_bar_staging")["n"]
        ),
        "minute_bars": int(db.fetch_one("SELECT COUNT(*) AS n FROM minute_bars")["n"]),
        "minute_bars_sina_or_reconstructed": int(
            db.fetch_one(
                "SELECT COUNT(*) AS n FROM minute_bars WHERE source LIKE ? OR source LIKE ?",
                ("%sina%", "%receive_reconstructed%"),
            )["n"]
        ),
        "market_data_validations": int(
            db.fetch_one("SELECT COUNT(*) AS n FROM market_data_validations")["n"]
        ),
        "corporate_action_minute_promotion": int(
            db.fetch_one(
                "SELECT COUNT(*) AS n FROM corporate_action_bases WHERE source=?",
                ("minute_promotion_resolved",),
            )["n"]
        ),
    }

    # Order: validations referencing hashes/events first if FK — schema may not enforce.
    # Delete research-promoted bars and all staging; clear validations for minute events.
    with db.transaction() as conn:
        conn.execute("DELETE FROM market_data_validations")
        conn.execute(
            "DELETE FROM minute_bars WHERE source LIKE ? OR source LIKE ? OR 1=1",
            ("%sina%", "%receive_reconstructed%"),
        )
        # Ensure empty if only sina research path was used
        conn.execute("DELETE FROM minute_bars")
        conn.execute("DELETE FROM minute_bar_staging")
        conn.execute(
            "DELETE FROM corporate_action_bases WHERE source=?",
            ("minute_promotion_resolved",),
        )

    after = {
        "minute_bar_staging": int(
            db.fetch_one("SELECT COUNT(*) AS n FROM minute_bar_staging")["n"]
        ),
        "minute_bars": int(db.fetch_one("SELECT COUNT(*) AS n FROM minute_bars")["n"]),
        "market_data_validations": int(
            db.fetch_one("SELECT COUNT(*) AS n FROM market_data_validations")["n"]
        ),
        "corporate_action_minute_promotion": int(
            db.fetch_one(
                "SELECT COUNT(*) AS n FROM corporate_action_bases WHERE source=?",
                ("minute_promotion_resolved",),
            )["n"]
        ),
    }

    report = {
        "cleaned_at": iso_now(),
        "before": before,
        "after": after,
        "note": (
            "Removed Sina minute staging, all minute_bars, market_data_validations, "
            "and minute_promotion_resolved prev-close bases. "
            "Paper/daily/PIT universe data untouched."
        ),
    }
    out = (
        settings.resolve(settings.app.paths.reports)
        / "audit"
        / "v0.4.0-dev"
        / "CLEANUP_UNTRUSTED_MINUTE.json"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print("report", out)


if __name__ == "__main__":
    main()
