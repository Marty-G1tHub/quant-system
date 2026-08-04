from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

from quant_system.clock import iso_now, today
from quant_system.database import Database
from quant_system.jobs.tasks import _effective_max_holdings, _loss_pause_active
from quant_system.settings import load_settings


def _context(tmp_path: Path) -> SimpleNamespace:
    settings = load_settings().model_copy(deep=True)
    database = Database(tmp_path / "risk-policy.db")
    database.initialize(settings.root / "migrations")
    return SimpleNamespace(settings=settings, database=database)


def _daily_report(database: Database, offset: int, pnl: float) -> None:
    trade_date = (today() - timedelta(days=offset)).isoformat()
    database.execute(
        "INSERT INTO strategy_daily_report(trade_date,strategy_id,regime,candidates_count,"
        "signals_count,orders_count,trades_count,pnl,metrics_json,created_at,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (trade_date, "test", "NEUTRAL", 0, 0, 1, 1, pnl, "{}", iso_now(), iso_now()),
    )


def test_low_win_rate_reduces_max_holdings_after_minimum_sample(tmp_path: Path) -> None:
    context = _context(tmp_path)
    for offset in range(1, 11):
        _daily_report(context.database, offset, 10.0 if offset <= 4 else -10.0)

    maximum, win_rate, sample = _effective_max_holdings(context)

    assert maximum == 1
    assert win_rate == 0.4
    assert sample == 10


def test_loss_pause_uses_configured_open_trading_days(tmp_path: Path) -> None:
    context = _context(tmp_path)
    context.settings.risk["loss_pause_days"] = 2
    for offset in range(3):
        trade_date = (today() + timedelta(days=offset)).isoformat()
        context.database.execute(
            "INSERT INTO trade_calendar(trade_date,is_open,data_source,fetched_at) "
            "VALUES(?,?,?,?)",
            (trade_date, 1, "fixture", iso_now()),
        )

    assert _loss_pause_active(context, consecutive_losses=3) is True
    setting = context.database.fetch_one(
        "SELECT value FROM system_settings WHERE key='loss_pause_until'"
    )
    assert setting == {"value": (today() + timedelta(days=1)).isoformat()}
