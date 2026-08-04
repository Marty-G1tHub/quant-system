from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from quant_system.copilot.feedback import review_copilot_reasoning, review_pending_copilot
from quant_system.copilot.job import run_copilot
from quant_system.database import Database
from quant_system.exceptions import DataQualityError
from quant_system.settings import load_settings
from quant_system.web.app import copilot_payload


class _Notifier:
    def notify(self, *_args, **_kwargs) -> None:
        return None


def _context(tmp_path: Path) -> SimpleNamespace:
    settings = load_settings().model_copy(deep=True)
    settings.app.paths.reports = tmp_path / "reports"
    database = Database(tmp_path / "copilot.db")
    database.initialize(Path(__file__).parents[2] / "migrations")
    return SimpleNamespace(settings=settings, database=database, notifier=_Notifier())


def _seed_market(database: Database, target: date) -> None:
    timestamp = f"{target.isoformat()}T15:00:00+08:00"
    metrics = {
        "market_up_ratio": 0.68,
        "market_median_change_pct": 1.2,
        "index_5d_return_pct": 2.4,
        "index_20d_return_pct": 4.8,
        "market_amount": 1_200_000_000_000,
        "market_amount_to_20d_ratio": 1.08,
        "limit_up_count": 72,
        "limit_down_count": 4,
        "broken_limit_rate": 0.24,
        "up_count": 3500,
        "down_count": 1500,
    }
    database.execute(
        "INSERT INTO market_daily_summaries(trade_date,as_of_time,market_regime,score,"
        "confidence,core_indices_json,universe_count,advancing_ratio,up_count,down_count,"
        "flat_count,limit_up_count,limit_down_count,total_amount,leading_sectors_json,"
        "lagging_sectors_json,headline,summary,metrics_json,reasons_json,risks_json,"
        "quality_json,source_status_json,is_complete,data_source,fetched_at,created_at,"
        "updated_at,timezone) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            target.isoformat(),
            timestamp,
            "RISK_ON",
            72.0,
            0.91,
            "[]",
            5200,
            0.68,
            3500,
            1500,
            200,
            72,
            4,
            1_200_000_000_000,
            "[]",
            "[]",
            "市场偏强",
            "市场偏强，可评估候选",
            json.dumps(metrics),
            json.dumps(["市场宽度偏强"]),
            json.dumps(["免费数据可能延迟"]),
            json.dumps({"status": "GOOD"}),
            json.dumps([{"provider": "fixture", "ok": True}]),
            1,
            "fixture",
            timestamp,
            timestamp,
            timestamp,
            "Asia/Shanghai",
        ),
    )
    database.execute(
        "INSERT INTO sector_rotation_snapshots(trade_date,as_of_time,analysis_type,"
        "sector_code,sector_name,sector_type,rank_no,change_pct,advancing_ratio,up_count,"
        "down_count,flat_count,limit_up_count,constituent_count,quote_coverage,total_amount,"
        "momentum_score,rotation_signal,metrics_json,quality_json,data_source,fetched_at,"
        "created_at,updated_at,timezone) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            target.isoformat(),
            timestamp,
            "EOD",
            "I1",
            "软件服务",
            "industry",
            1,
            3.2,
            0.8,
            80,
            20,
            0,
            5,
            100,
            1.0,
            30_000_000_000,
            82.0,
            "LEADING",
            "{}",
            json.dumps({"analysis_quality": "GOOD"}),
            "fixture",
            timestamp,
            timestamp,
            timestamp,
            "Asia/Shanghai",
        ),
    )


def test_copilot_is_advisory_auditable_and_idempotent(tmp_path: Path) -> None:
    context = _context(tmp_path)
    target = date(2026, 7, 31)
    _seed_market(context.database, target)

    first = run_copilot(context, target)
    second = run_copilot(context, target)

    assert first["reasoning_id"] == second["reasoning_id"]
    assert first["advisory_only"] is True
    assert first["execution_authority"] == "NONE"
    assert first["requires_human_confirmation"] is True
    assert Path(first["report"]).is_file()
    assert context.database.fetch_one("SELECT COUNT(*) AS n FROM copilot_reasoning_runs") == {
        "n": 1
    }
    assert context.database.fetch_one("SELECT COUNT(*) AS n FROM intelligence_evidence") == {
        "n": first["evidence_count"]
    }
    assert context.database.fetch_one("SELECT COUNT(*) AS n FROM orders") == {"n": 0}
    assert context.database.fetch_one("SELECT COUNT(*) AS n FROM signals") == {"n": 0}

    payload = copilot_payload(context.database, target.isoformat())
    reasoning = payload["reasoning"]
    assert reasoning and reasoning["execution_authority"] == "NONE"
    assert reasoning["report_available"] is True
    assert len(reasoning["hypotheses"]) == 3
    assert all(item["invalidation"] for item in reasoning["hypotheses"])


def test_copilot_feedback_uses_only_next_completed_session_and_is_append_only(
    tmp_path: Path,
) -> None:
    context = _context(tmp_path)
    first_day = date(2026, 7, 30)
    next_day = date(2026, 7, 31)
    _seed_market(context.database, first_day)
    reasoning = run_copilot(context, first_day)

    with pytest.raises(DataQualityError, match="不能提前生成"):
        review_copilot_reasoning(context.database, reasoning["reasoning_id"], first_day)

    _seed_market(context.database, next_day)
    first = review_copilot_reasoning(context.database, reasoning["reasoning_id"], next_day)
    second = review_copilot_reasoning(context.database, reasoning["reasoning_id"], next_day)

    assert first["feedback_id"] == second["feedback_id"]
    assert first["source_trade_date"] == next_day.isoformat()
    assert first["outcome"]["observation_window"] == "NEXT_COMPLETED_TRADING_DAY"
    assert first["outcome"]["execution_authority"] == "NONE"
    assert context.database.fetch_one("SELECT COUNT(*) AS n FROM copilot_feedback") == {"n": 1}
    assert context.database.fetch_one("SELECT COUNT(*) AS n FROM orders") == {"n": 0}
    assert context.database.fetch_one("SELECT COUNT(*) AS n FROM signals") == {"n": 0}
    assert review_pending_copilot(context.database, next_day) == []

    payload = copilot_payload(context.database, first_day.isoformat())
    feedback = payload["reasoning"]["feedback"]
    assert len(feedback) == 1
    assert feedback[0]["review_type"] == "AUTOMATIC"
    assert feedback[0]["outcome"]["observed_trade_date"] == next_day.isoformat()
