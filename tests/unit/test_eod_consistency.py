from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace

from quant_system.database import Database
from quant_system.jobs import tasks


def _database(tmp_path: Path) -> Database:
    database = Database(tmp_path / "eod.db")
    database.initialize(Path(__file__).parents[2] / "migrations")
    return database


def _insert_summary(database: Database, target: date, *, complete: bool) -> None:
    timestamp = f"{target.isoformat()}T15:00:00+08:00"
    report_path = database.path.parent / "market_review.html"
    report_path.write_text("report", encoding="utf-8")
    database.execute(
        "INSERT INTO market_daily_summaries("
        "trade_date,as_of_time,market_regime,score,confidence,core_indices_json,"
        "universe_count,advancing_ratio,up_count,down_count,flat_count,limit_up_count,"
        "limit_down_count,total_amount,leading_sectors_json,lagging_sectors_json,headline,"
        "summary,metrics_json,reasons_json,risks_json,quality_json,source_status_json,"
        "is_complete,report_path,data_source,fetched_at,created_at,updated_at,timezone"
        ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            target.isoformat(),
            timestamp,
            "RISK_OFF",
            36.69,
            0.925,
            "[]",
            5202,
            0.45,
            2300,
            2700,
            202,
            68,
            55,
            2_000_000_000_000.0,
            "[]",
            "[]",
            "盘后复盘",
            "市场环境偏弱",
            "{}",
            "[]",
            "[]",
            json.dumps(
                {
                    "status": "GOOD",
                    "stock_coverage_ratio": 1.0,
                    "core_index_count": 5,
                    "expected_core_index_count": 5,
                }
            ),
            json.dumps([{"provider": "fixture", "ok": True}]),
            int(complete),
            str(report_path),
            "fixture",
            timestamp,
            timestamp,
            timestamp,
            "Asia/Shanghai",
        ),
    )


def test_complete_eod_summary_is_reused_with_full_result(tmp_path: Path) -> None:
    database = _database(tmp_path)
    target = date(2026, 7, 28)
    _insert_summary(database, target, complete=True)

    result = tasks.ensure_market_eod(SimpleNamespace(database=database), target)

    assert result["reused"] is True
    assert result["quality"] == "GOOD"
    assert result["coverage"] == 1.0
    assert result["core_indices"] == "5/5"
    assert result["regime"] == "RISK_OFF"


def test_incomplete_eod_summary_is_rebuilt(tmp_path: Path, monkeypatch) -> None:
    database = _database(tmp_path)
    target = date(2026, 7, 28)
    _insert_summary(database, target, complete=False)
    rebuilt = {"trade_date": target.isoformat(), "reused": False}
    monkeypatch.setattr(tasks, "run_market_eod", lambda _context, _target: rebuilt)

    result = tasks.ensure_market_eod(SimpleNamespace(database=database), target)

    assert result == rebuilt
