from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from quant_system.broker.paper import PaperBroker
from quant_system.database import Database
from quant_system.execution.morning_exit import MorningExitWorkflow
from quant_system.settings import load_settings


class _Notifier:
    def notify(self, *_args, **_kwargs) -> None:
        return None


def _at(hour: int, minute: int, second: int = 0) -> datetime:
    current = datetime.now(ZoneInfo("Asia/Shanghai"))
    return current.replace(hour=hour, minute=minute, second=second, microsecond=0)


def _context(tmp_path: Path, *, quantity: int = 200):
    settings = load_settings().model_copy(deep=True)
    settings.app.paths.runtime = tmp_path / "runtime"
    database = Database(tmp_path / "morning-exit.db")
    database.initialize(Path(__file__).parents[2] / "migrations")
    broker = PaperBroker(database, settings.broker["paper"], settings.app.initial_cash)
    broker.connect()
    trade_date = _at(9, 10).date()
    previous = trade_date - timedelta(days=1)
    database.executemany(
        "INSERT INTO trade_calendar(trade_date,is_open,data_source,fetched_at) VALUES(?,?,?,?)",
        [
            (previous.isoformat(), 1, "fixture", _at(8, 0).isoformat()),
            (trade_date.isoformat(), 1, "fixture", _at(8, 0).isoformat()),
        ],
    )
    database.execute(
        "INSERT INTO positions(symbol,quantity,sellable_quantity,average_cost,market_price,"
        "market_value,unrealized_pnl,last_buy_date,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
        (
            "600000",
            quantity,
            quantity,
            10.0,
            10.0,
            quantity * 10.0,
            0.0,
            previous.isoformat(),
            _at(8, 0).isoformat(),
        ),
    )
    return SimpleNamespace(
        settings=settings,
        database=database,
        broker=broker,
        notifier=_Notifier(),
    )


def _quote(context, event_time: datetime, price: float = 10.0, limit_down: float = 9.0) -> None:
    context.database.execute(
        "INSERT INTO intraday_snapshots(symbol,event_time,trade_date,name,price,prev_close,"
        "open,high,low,volume,amount,turnover,pct_change,volume_ratio,limit_up,limit_down,"
        "is_suspended,data_source,fetched_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            "600000",
            event_time.isoformat(),
            event_time.date().isoformat(),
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
            11.0,
            limit_down,
            0,
            "fixture",
            event_time.isoformat(),
        ),
    )


def test_auction_submission_does_not_equal_fill(tmp_path: Path) -> None:
    context = _context(tmp_path)
    workflow = MorningExitWorkflow(context)
    _quote(context, _at(9, 10))
    plan = workflow.plan(_at(9, 10, 30))
    _quote(context, _at(9, 16))
    submitted = workflow.submit(_at(9, 16, 30))

    assert plan["plans"] == 1
    assert submitted["orders"] == 1
    assert submitted["details"][0]["status"] == "SUBMITTED"
    assert context.database.fetch_one("SELECT COUNT(*) AS n FROM trades") == {"n": 0}
    assert context.database.fetch_one("SELECT status FROM exit_plans") == {"status": "SUBMITTED"}


def test_auction_check_fills_and_reconciles_position(tmp_path: Path) -> None:
    context = _context(tmp_path)
    workflow = MorningExitWorkflow(context)
    _quote(context, _at(9, 10))
    workflow.plan(_at(9, 10, 30))
    _quote(context, _at(9, 16))
    workflow.submit(_at(9, 16, 30))
    _quote(context, _at(9, 25), price=10.1)
    result = workflow.check(_at(9, 25, 5))

    assert result["details"][0]["status"] == "FILLED"
    assert context.database.fetch_one("SELECT COUNT(*) AS n FROM positions") == {"n": 0}
    assert context.database.fetch_one("SELECT COUNT(*) AS n FROM trades") == {"n": 1}
    assert context.database.fetch_one("SELECT remaining_quantity FROM exit_plans") == {
        "remaining_quantity": 0
    }


def test_limit_down_at_result_is_blocked_and_position_remains(tmp_path: Path) -> None:
    context = _context(tmp_path)
    workflow = MorningExitWorkflow(context)
    _quote(context, _at(9, 10))
    workflow.plan(_at(9, 10, 30))
    _quote(context, _at(9, 16))
    workflow.submit(_at(9, 16, 30))
    _quote(context, _at(9, 25), price=9.0, limit_down=9.0)
    result = workflow.check(_at(9, 25, 5))

    assert result["details"][0]["status"] == "LIMIT_DOWN_BLOCKED"
    assert context.database.fetch_one("SELECT quantity FROM positions") == {"quantity": 200}
    assert context.database.fetch_one("SELECT COUNT(*) AS n FROM trades") == {"n": 0}


def test_plan_and_submit_are_idempotent(tmp_path: Path) -> None:
    context = _context(tmp_path)
    workflow = MorningExitWorkflow(context)
    _quote(context, _at(9, 10))
    workflow.plan(_at(9, 10, 30))
    MorningExitWorkflow(context).plan(_at(9, 11))
    _quote(context, _at(9, 16))
    first = MorningExitWorkflow(context).submit(_at(9, 16, 30))
    second = MorningExitWorkflow(context).submit(_at(9, 17))

    assert first["orders"] == 1
    assert second["orders"] == 0
    assert context.database.fetch_one("SELECT COUNT(*) AS n FROM exit_plans") == {"n": 1}
    assert context.database.fetch_one("SELECT COUNT(*) AS n FROM orders") == {"n": 1}
    assert context.database.fetch_one("SELECT COUNT(*) AS n FROM exit_attempts") == {"n": 1}


def test_partial_auction_fill_only_fallbacks_remaining_quantity(tmp_path: Path) -> None:
    context = _context(tmp_path, quantity=400)
    context.broker.config["partial_fill_ratio"] = 0.5
    workflow = MorningExitWorkflow(context)
    _quote(context, _at(9, 10))
    workflow.plan(_at(9, 10, 30))
    _quote(context, _at(9, 16))
    workflow.submit(_at(9, 16, 30))
    _quote(context, _at(9, 25), price=10.1)
    checked = workflow.check(_at(9, 25, 5))
    context.broker.config["partial_fill_ratio"] = 1.0
    _quote(context, _at(9, 30), price=10.05)
    fallback = workflow.fallback(_at(9, 30, 5))

    assert checked["details"][0]["status"] == "PARTIALLY_FILLED"
    assert fallback["details"][0]["order"]["quantity"] == 200
    assert fallback["details"][0]["status"] == "FILLED"
    assert context.database.fetch_one("SELECT COUNT(*) AS n FROM positions") == {"n": 0}
    assert context.database.fetch_one("SELECT COUNT(*) AS n FROM trades") == {"n": 2}


def test_kill_all_orders_blocks_submission_but_not_planning(tmp_path: Path) -> None:
    context = _context(tmp_path)
    workflow = MorningExitWorkflow(context)
    _quote(context, _at(9, 10))
    workflow.plan(_at(9, 10, 30))
    runtime = context.settings.resolve(context.settings.app.paths.runtime)
    runtime.mkdir(parents=True, exist_ok=True)
    (runtime / "KILL_ALL_ORDERS").touch()

    result = workflow.submit(_at(9, 16, 30))

    assert result["blocked"] == "KILL_ALL_ORDERS"
    assert context.database.fetch_one("SELECT COUNT(*) AS n FROM orders") == {"n": 0}
