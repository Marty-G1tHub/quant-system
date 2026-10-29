from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from quant_system.database import Database

MIGRATIONS = Path(__file__).parents[2] / "migrations"


def _columns(database: Database, table: str) -> set[str]:
    return {row["name"] for row in database.fetch_all(f"PRAGMA table_info({table})")}


def _indexes(database: Database, table: str) -> set[str]:
    return {row["name"] for row in database.fetch_all(f"PRAGMA index_list({table})")}


def test_market_analysis_migration_is_idempotent_and_uses_wal(tmp_path: Path) -> None:
    database = Database(tmp_path / "market-analysis.db")

    database.initialize(MIGRATIONS)
    database.initialize(MIGRATIONS)

    assert database.fetch_one("PRAGMA journal_mode") == {"journal_mode": "wal"}
    assert database.fetch_all("SELECT version FROM schema_migrations ORDER BY version") == [
        {"version": 1},
        {"version": 2},
        {"version": 3},
        {"version": 4},
        {"version": 5},
        {"version": 6},
        {"version": 7},
        {"version": 8},
        {"version": 9},
        {"version": 10},
        {"version": 11},
        {"version": 12},
        {"version": 13},
        {"version": 14},
    ]
    tables = {
        row["name"]
        for row in database.fetch_all("SELECT name FROM sqlite_master WHERE type='table'")
    }
    assert {
        "market_intraday_snapshots",
        "market_analysis_results",
        "sector_rotation_snapshots",
        "market_daily_summaries",
    }.issubset(tables)


def test_market_analysis_tables_expose_provenance_quality_and_time_fields(
    tmp_path: Path,
) -> None:
    database = Database(tmp_path / "market-columns.db")
    database.initialize(MIGRATIONS)

    common = {
        "trade_date",
        "as_of_time",
        "data_source",
        "fetched_at",
        "created_at",
        "updated_at",
        "timezone",
    }
    assert common | {
        "indices_json",
        "quote_coverage",
        "source_lag_seconds",
        "quality_status",
        "source_status_json",
    } <= _columns(database, "market_intraday_snapshots")
    assert common | {
        "analysis_type",
        "regime",
        "metrics_json",
        "reasons_json",
        "risks_json",
        "quality_json",
        "source_status_json",
    } <= _columns(database, "market_analysis_results")
    assert common | {
        "analysis_type",
        "sector_code",
        "rank_no",
        "metrics_json",
        "quality_json",
    } <= _columns(database, "sector_rotation_snapshots")
    assert common | {
        "core_indices_json",
        "leading_sectors_json",
        "lagging_sectors_json",
        "metrics_json",
        "quality_json",
        "source_status_json",
        "report_path",
    } <= _columns(database, "market_daily_summaries")


def test_market_analysis_indexes_and_unique_event_keys(tmp_path: Path) -> None:
    database = Database(tmp_path / "market-keys.db")
    database.initialize(MIGRATIONS)

    assert "idx_market_intraday_trade_asof" in _indexes(database, "market_intraday_snapshots")
    assert "idx_market_analysis_trade_type_asof" in _indexes(database, "market_analysis_results")
    assert "idx_sector_rotation_trade_scope_rank" in _indexes(database, "sector_rotation_snapshots")
    assert "idx_market_daily_regime" in _indexes(database, "market_daily_summaries")

    snapshot = (
        "2026-07-28",
        "2026-07-28T14:25:00+08:00",
        "OPEN",
        "{}",
        5200,
        5100,
        3000,
        2000,
        100,
        80,
        5,
        3000 / 5100,
        0.4,
        900_000_000_000.0,
        5.0,
        5100 / 5200,
        12.0,
        "GOOD",
        "{}",
        "tencent",
        "2026-07-28T14:25:12+08:00",
        "2026-07-28T14:25:12+08:00",
        "2026-07-28T14:25:12+08:00",
        "Asia/Shanghai",
    )
    snapshot_sql = """
        INSERT INTO market_intraday_snapshots(
            trade_date, as_of_time, market_session, indices_json,
            universe_count, quoted_count, up_count, down_count, flat_count,
            limit_up_count, limit_down_count, advancing_ratio,
            median_change_pct, total_amount, amount_change_pct, quote_coverage,
            source_lag_seconds, quality_status, source_status_json, data_source,
            fetched_at, created_at, updated_at, timezone
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
    """
    database.execute(snapshot_sql, snapshot)
    with pytest.raises(sqlite3.IntegrityError):
        database.execute(snapshot_sql, snapshot)

    snapshot_row = database.fetch_one(
        "SELECT id FROM market_intraday_snapshots WHERE trade_date=?",
        ("2026-07-28",),
    )
    assert snapshot_row is not None
    analysis = (
        "2026-07-28",
        "REALTIME",
        "2026-07-28T14:25:00+08:00",
        snapshot_row["id"],
        "0.3.0",
        "NEUTRAL",
        55.0,
        0.9,
        "震荡偏强",
        "市场宽度中性偏强。",
        "{}",
        "[]",
        "[]",
        "{}",
        "{}",
        1,
        "tencent+local",
        "2026-07-28T14:25:12+08:00",
        "2026-07-28T14:25:12+08:00",
        "2026-07-28T14:25:12+08:00",
        "Asia/Shanghai",
    )
    analysis_sql = """
        INSERT INTO market_analysis_results(
            trade_date, analysis_type, as_of_time, market_snapshot_id,
            analysis_version, regime, score, confidence, headline, summary,
            metrics_json, reasons_json, risks_json, quality_json,
            source_status_json, is_actionable, data_source, fetched_at,
            created_at, updated_at, timezone
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
    """
    database.execute(analysis_sql, analysis)
    with pytest.raises(sqlite3.IntegrityError):
        database.execute(analysis_sql, analysis)

    sector = (
        "2026-07-28",
        "2026-07-28T14:25:00+08:00",
        "REALTIME",
        "IND-BANK",
        "银行",
        "INDUSTRY",
        1,
        1.2,
        0.8,
        32,
        8,
        0,
        2,
        40,
        1.0,
        30_000_000_000.0,
        8.0,
        88.0,
        "LEADING",
        "{}",
        "{}",
        "local_aggregation",
        "2026-07-28T14:25:12+08:00",
        "2026-07-28T14:25:12+08:00",
        "2026-07-28T14:25:12+08:00",
        "Asia/Shanghai",
    )
    sector_sql = """
        INSERT INTO sector_rotation_snapshots(
            trade_date, as_of_time, analysis_type, sector_code, sector_name,
            sector_type, rank_no, change_pct, advancing_ratio, up_count,
            down_count, flat_count, limit_up_count, constituent_count,
            quote_coverage, total_amount, amount_change_pct, momentum_score,
            rotation_signal, metrics_json, quality_json, data_source,
            fetched_at, created_at, updated_at, timezone
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
    """
    database.execute(sector_sql, sector)
    with pytest.raises(sqlite3.IntegrityError):
        database.execute(sector_sql, sector)

    summary = (
        "2026-07-28",
        "2026-07-28T15:10:00+08:00",
        "NEUTRAL",
        55.0,
        0.9,
        "{}",
        5200,
        0.55,
        2800,
        2200,
        200,
        70,
        8,
        950_000_000_000.0,
        3.5,
        "[]",
        "[]",
        "震荡上行",
        "市场宽度中性偏强。",
        "{}",
        "[]",
        "[]",
        "{}",
        "{}",
        1,
        "tencent+local",
        "2026-07-28T15:10:10+08:00",
        "2026-07-28T15:10:10+08:00",
        "2026-07-28T15:10:10+08:00",
        "Asia/Shanghai",
    )
    summary_sql = """
        INSERT INTO market_daily_summaries(
            trade_date, as_of_time, market_regime, score, confidence,
            core_indices_json, universe_count, advancing_ratio, up_count,
            down_count, flat_count, limit_up_count, limit_down_count,
            total_amount, amount_change_pct, leading_sectors_json,
            lagging_sectors_json, headline, summary, metrics_json,
            reasons_json, risks_json, quality_json, source_status_json,
            is_complete, data_source, fetched_at, created_at, updated_at,
            timezone
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
    """
    database.execute(summary_sql, summary)
    with pytest.raises(sqlite3.IntegrityError):
        database.execute(summary_sql, summary)
