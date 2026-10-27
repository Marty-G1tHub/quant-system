from __future__ import annotations

from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from quant_system.broker.paper import PaperBroker
from quant_system.clock import iso_now, today
from quant_system.database import Database
from quant_system.execution import morning_exit
from quant_system.jobs import tasks
from quant_system.settings import load_settings


class _Notifier:
    def __init__(self) -> None:
        self.events: list[str] = []

    def notify(self, event: str, *_args, **_kwargs) -> None:
        self.events.append(event)


def _context(tmp_path: Path):
    settings = load_settings().model_copy(deep=True)
    settings.app.paths.runtime = tmp_path / "runtime"
    database = Database(tmp_path / "sell.db")
    database.initialize(Path(__file__).parents[2] / "migrations")
    broker = PaperBroker(database, settings.broker["paper"], settings.app.initial_cash)
    broker.connect()
    database.execute(
        "INSERT INTO trade_calendar(trade_date,is_open,data_source,fetched_at) VALUES(?,?,?,?)",
        (today().isoformat(), 1, "fixture", iso_now()),
    )
    database.execute(
        "INSERT INTO positions(symbol,quantity,sellable_quantity,average_cost,market_price,"
        "market_value,unrealized_pnl,last_buy_date,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
        ("600000", 100, 100, 10.0, 10.0, 1000.0, 0.0, "2000-01-01", iso_now()),
    )
    return SimpleNamespace(
        settings=settings,
        database=database,
        broker=broker,
        notifier=_Notifier(),
    )


def _insert_quote(
    context,
    *,
    price: float,
    limit_down: float,
    suspended: int = 0,
    event_time: str | None = None,
    fetched_at: str | None = None,
) -> None:
    quote_time = event_time or iso_now()
    fetch_time = fetched_at or quote_time
    context.database.execute(
        "INSERT INTO intraday_snapshots(symbol,event_time,trade_date,name,price,prev_close,"
        "open,high,low,volume,amount,turnover,pct_change,volume_ratio,limit_up,limit_down,"
        "is_suspended,data_source,fetched_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            "600000",
            quote_time,
            today().isoformat(),
            "浦发银行",
            price,
            10.0,
            price,
            price,
            price,
            100_000.0,
            price * 100_000.0,
            1.0,
            0.0,
            1.0,
            12.0,
            limit_down,
            suspended,
            "fixture",
            fetch_time,
        ),
    )


def _phase_time(hour: int, minute: int, second: int = 0) -> datetime:
    current = datetime.now(ZoneInfo("Asia/Shanghai"))
    return current.replace(hour=hour, minute=minute, second=second, microsecond=0)


def test_execute_sell_does_not_submit_retroactive_auction_order(
    tmp_path: Path, monkeypatch
) -> None:
    context = _context(tmp_path)
    # Pin after auction windows so dispatcher never retroactively submits 09:15 orders.
    phase_time = _phase_time(11, 0, 0)
    _insert_quote(
        context,
        price=9.5,
        limit_down=8.0,
        event_time=phase_time.isoformat(),
        fetched_at=phase_time.isoformat(),
    )
    monkeypatch.setattr(tasks, "update_snapshot", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(tasks, "now", lambda: phase_time)
    monkeypatch.setattr(morning_exit, "now", lambda: phase_time)

    result = tasks.execute_sell(context)

    assert result.get("status") != "SKIPPED"
    assert result["orders"] == 0
    assert context.database.fetch_one("SELECT COUNT(*) AS n FROM orders") == {"n": 0}
    assert context.database.fetch_one("SELECT quantity FROM positions") == {"quantity": 100}


def test_execute_sell_plan_records_limit_down_block(tmp_path: Path, monkeypatch) -> None:
    context = _context(tmp_path)
    phase_time = _phase_time(9, 10, 30)
    _insert_quote(
        context,
        price=8.0,
        limit_down=8.0,
        event_time=phase_time.replace(second=0).isoformat(),
        fetched_at=phase_time.replace(second=0).isoformat(),
    )
    monkeypatch.setattr(tasks, "update_snapshot", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(tasks, "now", lambda: phase_time)
    monkeypatch.setattr(morning_exit, "now", lambda: phase_time)

    result = tasks.execute_sell(context)

    assert result["orders"] == 0
    assert context.database.fetch_one("SELECT status FROM exit_plans") == {
        "status": "LIMIT_DOWN_BLOCKED"
    }
    assert context.database.fetch_one("SELECT quantity FROM positions WHERE symbol='600000'") == {
        "quantity": 100
    }


def test_execute_sell_plan_ignores_future_quote(tmp_path: Path, monkeypatch) -> None:
    context = _context(tmp_path)
    phase_time = _phase_time(9, 10, 30)
    future = phase_time.replace(year=phase_time.year + 1).isoformat()
    _insert_quote(
        context,
        price=9.5,
        limit_down=8.0,
        event_time=future,
        fetched_at=future,
    )
    monkeypatch.setattr(tasks, "update_snapshot", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(tasks, "now", lambda: phase_time)
    monkeypatch.setattr(morning_exit, "now", lambda: phase_time)

    result = tasks.execute_sell(context)

    assert result["orders"] == 0
    assert context.database.fetch_one("SELECT status,reason_code FROM exit_plans") == {
        "status": "DATA_ERROR",
        "reason_code": "DATA_BLOCKED",
    }
    assert context.database.fetch_one("SELECT quantity FROM positions WHERE symbol='600000'") == {
        "quantity": 100
    }
