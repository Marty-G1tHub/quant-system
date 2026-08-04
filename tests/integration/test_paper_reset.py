from pathlib import Path

import pytest

from quant_system.broker.reset import reset_paper_account
from quant_system.jobs.context import build_context
from quant_system.settings import load_settings


def _context(tmp_path: Path):
    root = Path(__file__).parents[2]
    settings = load_settings(root)
    app = settings.app.model_copy(
        update={
            "database_path": tmp_path / "paper.db",
            "paths": settings.app.paths.model_copy(
                update={"backups": tmp_path / "backups", "runtime": tmp_path / "runtime"}
            ),
        }
    )
    isolated = settings.model_copy(update={"app": app})
    isolated.ensure_directories()
    context = build_context(isolated)
    context.database.initialize(root / "migrations")
    context.database.execute(
        "INSERT INTO signals(signal_id,trade_date,strategy_id,symbol,side,score,status,"
        "signal_version,expires_at,payload_json,created_at,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            "s1",
            "2026-07-31",
            "test",
            "600000",
            "BUY",
            80,
            "CREATED",
            "v1",
            "2026-07-31T14:45:00+08:00",
            "{}",
            "2026-07-31T14:25:00+08:00",
            "2026-07-31T14:25:00+08:00",
        ),
    )
    context.database.execute(
        "INSERT INTO system_settings(key,value,updated_at) VALUES(?,?,?)",
        ("paper_cash", "988186.8325479802", "2026-07-29T09:28:41+08:00"),
    )
    return context


def test_reset_paper_backs_up_and_seeds_fresh_cash(tmp_path: Path) -> None:
    context = _context(tmp_path)
    with pytest.raises(ValueError):
        reset_paper_account(context, "wrong")
    result = reset_paper_account(context, "RESET-PAPER")
    assert Path(result["backup"]).is_file()
    assert result["deleted_counts"]["signals"] == 1
    assert context.database.fetch_one("SELECT COUNT(*) AS n FROM signals")["n"] == 0
    account = context.database.fetch_one(
        "SELECT cash,equity,market_value,data_source FROM account_snapshots ORDER BY id DESC LIMIT 1"
    )
    assert account == {
        "cash": 1_000_000.0,
        "equity": 1_000_000.0,
        "market_value": 0.0,
        "data_source": "paper_reset",
    }
    cash_setting = context.database.fetch_one(
        "SELECT value,updated_at FROM system_settings WHERE key='paper_cash'"
    )
    assert cash_setting == {
        "value": "1000000.0",
        "updated_at": result["reset_at"],
    }
    assert context.database.fetch_one("SELECT COUNT(*) AS n FROM paper_account_resets")["n"] == 1
