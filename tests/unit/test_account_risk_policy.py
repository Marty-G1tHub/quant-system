from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from quant_system.clock import iso_now, today
from quant_system.database import Database
from quant_system.jobs.tasks import (
    _account_risk_metrics,
    _effective_max_holdings,
    _loss_pause_active,
)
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


def test_historical_loss_pause_does_not_write_system_settings(tmp_path: Path) -> None:
    context = _context(tmp_path)
    context.settings.risk["loss_pause_days"] = 2
    as_of = date(2026, 5, 12)
    for offset in range(3):
        trade_date = (as_of + timedelta(days=offset)).isoformat()
        context.database.execute(
            "INSERT INTO trade_calendar(trade_date,is_open,data_source,fetched_at) "
            "VALUES(?,?,?,?)",
            (trade_date, 1, "fixture", iso_now()),
        )

    assert (
        _loss_pause_active(
            context, consecutive_losses=3, as_of_date=as_of, persist=False
        )
        is True
    )
    assert (
        context.database.fetch_one(
            "SELECT value FROM system_settings WHERE key='loss_pause_until'"
        )
        is None
    )


def test_account_risk_metrics_respects_as_of_date(tmp_path: Path) -> None:
    context = _context(tmp_path)
    # Three losses ending before 2026-05-10, then a win on 2026-05-11 (after as_of).
    for day, pnl in [
        (date(2026, 5, 7), -1.0),
        (date(2026, 5, 8), -1.0),
        (date(2026, 5, 9), -1.0),
        (date(2026, 5, 11), 10.0),
    ]:
        context.database.execute(
            "INSERT INTO strategy_daily_report(trade_date,strategy_id,regime,candidates_count,"
            "signals_count,orders_count,trades_count,pnl,metrics_json,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (day.isoformat(), "test", "NEUTRAL", 0, 0, 1, 1, pnl, "{}", iso_now(), iso_now()),
        )
    as_of_time = datetime(2026, 5, 10, 14, 30, tzinfo=ZoneInfo("Asia/Shanghai"))
    losses, _ = _account_risk_metrics(context, as_of_time, as_of_date=date(2026, 5, 10))
    assert losses == 3
