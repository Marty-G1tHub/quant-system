from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

from quant_system.broker.paper import PaperBroker
from quant_system.clock import iso_now, now
from quant_system.database import Database
from quant_system.jobs.tasks import execute_buy
from quant_system.settings import load_settings


def _seed_non_st_basic(database: Database, *symbols: str) -> None:
    """ST 硬规则下买入需要明确的非 ST 状态：给测试用股票写入 stock_basic（is_st=0）。"""

    for symbol in symbols:
        database.execute(
            "INSERT OR IGNORE INTO stock_basic(symbol,name,exchange,list_date,security_type,"
            "status,is_st,data_source,fetched_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (
                symbol,
                f"测试{symbol}",
                "SH" if symbol.startswith("6") else "SZ",
                "2010-01-01",
                "stock",
                "active",
                0,
                "test",
                "2026-01-01T00:00:00+08:00",
            ),
        )


def _context(tmp_path: Path):
    settings = load_settings().model_copy(deep=True)
    settings.app.paths.runtime = tmp_path / "runtime"
    database = Database(tmp_path / "buy-scope.db")
    database.initialize(settings.root / "migrations")
    _seed_non_st_basic(
        database, "000001", "600000", "600001", "600010", "600011", "600012", "600013", "600099"
    )
    broker = PaperBroker(database, settings.broker["paper"], settings.app.initial_cash)
    database.execute(
        "INSERT INTO market_regimes(trade_date,as_of_time,regime,score,reasons_json,"
        "created_at) VALUES(?,?,?,?,?,?)",
        (date.today().isoformat(), iso_now(), "NEUTRAL", 0.0, "[]", iso_now()),
    )
    return SimpleNamespace(
        settings=settings,
        database=database,
        broker=broker,
        notifier=SimpleNamespace(notify=lambda *args, **kwargs: None),
    )


def _insert_signal(
    database: Database,
    signal_id: str,
    symbol: str,
    *,
    created_at: str | None = None,
) -> None:
    created = created_at or iso_now()
    database.execute(
        "INSERT INTO signals(signal_id,trade_date,strategy_id,symbol,side,score,quantity,"
        "limit_price,status,signal_version,expires_at,payload_json,created_at,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            signal_id,
            date.today().isoformat(),
            "tail_limit_relay_v1",
            symbol,
            "BUY",
            80.0,
            300,
            10.0,
            "CREATED",
            "v1",
            now().replace(hour=14, minute=45).isoformat(),
            "{}",
            created,
            created,
        ),
    )


def _insert_snapshot(
    database: Database,
    symbol: str,
    *,
    price: float = 10.0,
    limit_up: float = 10.78,
    suspended: int = 0,
    event_time: str | None = None,
    fetched_at: str | None = None,
) -> None:
    quote_time = event_time or iso_now()
    fetch_time = fetched_at or quote_time
    database.execute(
        "INSERT INTO intraday_snapshots(symbol,event_time,trade_date,name,price,prev_close,"
        "open,high,low,volume,amount,turnover,pct_change,volume_ratio,limit_up,limit_down,"
        "is_suspended,data_source,fetched_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            symbol,
            quote_time,
            date.today().isoformat(),
            "测试股份",
            price,
            9.8,
            9.9,
            10.1,
            9.8,
            1_000_000,
            10_000_000,
            1.0,
            2.04,
            1.2,
            limit_up,
            8.82,
            suspended,
            "fixture",
            fetch_time,
        ),
    )


def test_execute_buy_only_consumes_selected_signal_ids(tmp_path: Path) -> None:
    context = _context(tmp_path)
    _insert_signal(context.database, "selected", "600000")
    _insert_signal(context.database, "unrelated", "000001")
    _insert_snapshot(context.database, "600000")

    result = execute_buy(
        context,
        ignore_expiry=True,
        simulation_as_of=True,
        signal_ids=["selected"],
        snapshot_trade_date=date.today(),
    )

    assert result["selected_signal_ids"] == ["selected"]
    assert result["orders"] == 1
    assert context.database.fetch_one("SELECT status FROM signals WHERE signal_id='unrelated'") == {
        "status": "CREATED"
    }


def test_execute_buy_rejects_missing_snapshot(tmp_path: Path) -> None:
    context = _context(tmp_path)
    _insert_signal(context.database, "missing-quote", "600001")

    result = execute_buy(
        context,
        ignore_expiry=True,
        simulation_as_of=True,
        signal_ids=["missing-quote"],
        snapshot_trade_date=date.today(),
    )

    assert result["orders"] == 0
    assert context.database.fetch_one(
        "SELECT status FROM signals WHERE signal_id='missing-quote'"
    ) == {"status": "RISK_REJECTED"}
    event = context.database.fetch_one(
        "SELECT rule_name,allowed,details_json FROM risk_events ORDER BY id DESC LIMIT 1"
    )
    assert event is not None
    assert event["rule_name"] == "missing_buy_snapshot"
    assert event["allowed"] == 0
    assert json.loads(event["details_json"])["snapshot_trade_date"] == date.today().isoformat()


def test_execute_buy_rejects_suspended_or_limit_up_quote(
    tmp_path: Path,
) -> None:
    context = _context(tmp_path)
    _insert_signal(context.database, "suspended", "600010")
    _insert_signal(context.database, "limit-up", "600011")
    _insert_snapshot(context.database, "600010", suspended=1)
    _insert_snapshot(context.database, "600011", price=10.78, limit_up=10.78)

    result = execute_buy(
        context,
        ignore_expiry=True,
        simulation_as_of=True,
        signal_ids=["suspended", "limit-up"],
        snapshot_trade_date=date.today(),
    )

    assert result["orders"] == 0
    statuses = context.database.fetch_all("SELECT signal_id,status FROM signals ORDER BY signal_id")
    assert statuses == [
        {"signal_id": "limit-up", "status": "RISK_REJECTED"},
        {"signal_id": "suspended", "status": "RISK_REJECTED"},
    ]
    assert context.database.fetch_one(
        "SELECT COUNT(*) AS n FROM risk_events WHERE rule_name='buy_execution_gate'"
    ) == {"n": 2}


def test_execute_buy_ignores_future_snapshot(tmp_path: Path) -> None:
    context = _context(tmp_path)
    _insert_signal(context.database, "future-quote", "600012")
    future = (now() + timedelta(minutes=5)).isoformat()
    _insert_snapshot(
        context.database,
        "600012",
        event_time=future,
        fetched_at=future,
    )

    result = execute_buy(
        context,
        ignore_expiry=True,
        simulation_as_of=True,
        signal_ids=["future-quote"],
        snapshot_trade_date=date.today(),
    )

    assert result["orders"] == 0
    assert context.database.fetch_one(
        "SELECT status FROM signals WHERE signal_id='future-quote'"
    ) == {"status": "RISK_REJECTED"}
    assert context.database.fetch_one(
        "SELECT COUNT(*) AS n FROM risk_events WHERE rule_name='missing_buy_snapshot'"
    ) == {"n": 1}


def test_execute_buy_does_not_consume_future_signal(tmp_path: Path) -> None:
    context = _context(tmp_path)
    future = (now() + timedelta(minutes=5)).isoformat()
    _insert_signal(context.database, "future-signal", "600013", created_at=future)
    _insert_snapshot(context.database, "600013")

    result = execute_buy(
        context,
        ignore_expiry=True,
        simulation_as_of=True,
        snapshot_trade_date=date.today(),
    )

    assert result["orders"] == 0
    assert result["selected_signal_ids"] == []
    assert context.database.fetch_one(
        "SELECT status FROM signals WHERE signal_id='future-signal'"
    ) == {"status": "CREATED"}


def test_execute_buy_blocks_when_held_position_has_no_fresh_quote(tmp_path: Path) -> None:
    context = _context(tmp_path)
    context.database.execute(
        "INSERT INTO positions(symbol,quantity,sellable_quantity,average_cost,market_price,"
        "market_value,unrealized_pnl,last_buy_date,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
        ("600099", 100, 100, 10.0, 10.0, 1000.0, 0.0, "2026-07-28", iso_now()),
    )
    _insert_signal(context.database, "new-position", "600013")
    _insert_snapshot(context.database, "600013")

    result = execute_buy(
        context,
        ignore_expiry=True,
        simulation_as_of=True,
        signal_ids=["new-position"],
        snapshot_trade_date=date.today(),
    )

    assert result["orders"] == 0
    assert result["blocked_positions"] == [{"symbol": "600099", "reason": "缺少当日持仓行情"}]
    assert context.database.fetch_one(
        "SELECT rule_name,allowed FROM risk_events ORDER BY id DESC LIMIT 1"
    ) == {"rule_name": "stale_position_quotes", "allowed": 0}
