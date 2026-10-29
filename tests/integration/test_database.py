import sqlite3
from pathlib import Path

import pytest

from quant_system.database import Database


def test_migration_and_wal(tmp_path: Path) -> None:
    database = Database(tmp_path / "integration.db")
    database.initialize(Path(__file__).parents[2] / "migrations")
    database.initialize(Path(__file__).parents[2] / "migrations")
    assert database.writable()
    tables = {
        row["name"]
        for row in database.fetch_all("SELECT name FROM sqlite_master WHERE type='table'")
    }
    assert {
        "daily_bars",
        "signals",
        "orders",
        "trades",
        "positions",
        "job_runs",
        "copilot_reasoning_runs",
        "intelligence_evidence",
        "copilot_feedback",
        "backtest_runs",
        "paper_account_resets",
        "strategy_decisions",
        "allocation_decisions",
        "order_events",
        "exit_plans",
        "exit_decisions",
        "exit_attempts",
        "minute_bars",
        "market_data_validations",
        "replay_orders",
        "replay_fills",
        "minute_bar_staging",
    }.issubset(tables)
    copilot_sql = database.fetch_one(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='copilot_reasoning_runs'"
    )
    assert copilot_sql and "execution_authority = 'NONE'" in copilot_sql["sql"]
    assert database.fetch_one("PRAGMA journal_mode")["journal_mode"].lower() == "wal"
    versions = database.fetch_all("SELECT version FROM schema_migrations ORDER BY version")
    assert versions == [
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
    sector_columns = {row["name"] for row in database.fetch_all("PRAGMA table_info(sectors)")}
    assert {"constituent_count", "quote_coverage", "aggregation_method"}.issubset(sector_columns)


def test_failed_migration_is_rolled_back_atomically(tmp_path: Path) -> None:
    migration_dir = tmp_path / "migrations"
    migration_dir.mkdir()
    (migration_dir / "001_broken.sql").write_text(
        "CREATE TABLE partial_table(id INTEGER);\nTHIS IS INVALID SQL;",
        encoding="utf-8",
    )
    database = Database(tmp_path / "atomic.db")

    with pytest.raises(sqlite3.Error):
        database.initialize(migration_dir)

    assert (
        database.fetch_one(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='partial_table'"
        )
        is None
    )


def test_migration_runner_registers_version_in_same_transaction(tmp_path: Path) -> None:
    migration_dir = tmp_path / "migrations"
    migration_dir.mkdir()
    (migration_dir / "001_without_version_row.sql").write_text(
        "CREATE TABLE migrated_table(id INTEGER PRIMARY KEY);",
        encoding="utf-8",
    )
    database = Database(tmp_path / "registered.db")

    database.initialize(migration_dir)
    database.initialize(migration_dir)

    assert database.fetch_one("SELECT version FROM schema_migrations") == {"version": 1}
    assert database.fetch_one(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='migrated_table'"
    ) == {"name": "migrated_table"}
