from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from quant_system.broker.paper import PaperBroker
from quant_system.clock import iso_now, today
from quant_system.database import Database
from quant_system.jobs.tasks import reconcile
from quant_system.notification import NotificationManager
from quant_system.settings import load_settings


def _context(tmp_path: Path) -> SimpleNamespace:
    settings = load_settings().model_copy(deep=True)
    settings.app.paths.runtime = tmp_path / "runtime"
    database = Database(tmp_path / "reconcile.db")
    database.initialize(settings.root / "migrations")
    broker = PaperBroker(database, settings.broker["paper"], settings.app.initial_cash)
    return SimpleNamespace(
        settings=settings,
        database=database,
        broker=broker,
        notifier=NotificationManager([]),
    )


def test_reconcile_reports_matched_paper_ledger(tmp_path: Path) -> None:
    context = _context(tmp_path)

    result = reconcile(context)

    assert result["status"] == "MATCHED"
    assert result["issues"] == []
    assert not (tmp_path / "runtime" / "KILL_SWITCH").exists()


def test_reconcile_mismatch_creates_kill_switch(tmp_path: Path) -> None:
    context = _context(tmp_path)
    context.database.execute(
        "INSERT INTO orders(order_id,client_order_id,trade_date,symbol,side,order_type,quantity,"
        "limit_price,filled_quantity,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            "bad-order",
            "bad-client",
            today().isoformat(),
            "600000",
            "BUY",
            "LIMIT",
            100,
            10.0,
            100,
            "FILLED",
            iso_now(),
            iso_now(),
        ),
    )

    result = reconcile(context)

    assert result["status"] == "MISMATCH"
    assert "委托累计成交数量与成交明细不一致" in result["issues"]
    assert (tmp_path / "runtime" / "KILL_SWITCH").exists()
    assert context.database.fetch_one(
        "SELECT COUNT(*) AS n FROM risk_events WHERE rule_name='account_reconciliation'"
    ) == {"n": 1}
