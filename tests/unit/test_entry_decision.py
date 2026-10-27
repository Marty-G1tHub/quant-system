"""TailLimit 14:25 decision → PlannedOrder for frozen replay."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from quant_system.backtest.entry_decision import (
    build_snapshots_from_decision_bars,
    decide_tail_limit_orders,
    load_replay_features,
    submit_clock,
)
from quant_system.backtest.intraday_replay import run_frozen_intraday_replay
from quant_system.constants import MarketRegime
from quant_system.data.market_point import MarketDataPoint, SessionPhase
from quant_system.data.minute_promotion import promote_minute_staging
from quant_system.database import Database
from quant_system.settings import load_settings

TZ = ZoneInfo("Asia/Shanghai")

PAPER = {
    "commission_rate": 0.0003,
    "minimum_commission": 5.0,
    "stamp_tax_rate_sell": 0.0005,
    "transfer_fee_rate": 0.00001,
    "slippage_rate": 0.0005,
    "partial_fill_ratio": 1.0,
    "reject_buy_at_limit": True,
    "reject_sell_at_limit": True,
}


def _strategy_config() -> dict:
    settings = load_settings()
    config = dict(settings.strategy)
    config["trading_rules"] = dict(settings.trading_rules)
    # Keep one slot for deterministic single-name fixture.
    config["max_candidates"] = 1
    return config


def test_decide_respects_held_symbols_and_live_cash() -> None:
    trade_date = date(2026, 8, 3)
    snapshots = pd.DataFrame(
        [
            {
                "symbol": "000001",
                "name": "平安银行",
                "price": 10.9,
                "prev_close": 10.0,
                "high": 10.95,
                "low": 10.2,
                "amount": 500_000_000,
                "turnover": 10.0,
                "pct_change": 9.0,
                "is_suspended": 0,
                "event_time": "2026-08-03T14:25:00+08:00",
                "data_source": "fixture",
                "limit_up": 11.0,
            }
        ]
    )
    features = pd.DataFrame(
        [
            {
                "symbol": "000001",
                "return_20d": 0.1,
                "ma20": 9.5,
                "volatility20": 0.3,
                "max_drawdown20": -0.05,
                "gap": 0.01,
                "consecutive_limit_ups": 0,
                "listing_trading_days": 2000,
                "list_date": "2010-01-04",
                "status": "active",
                "is_st": 0,
                "sector_change_pct": 3.0,
            }
        ]
    )
    blocked = decide_tail_limit_orders(
        trade_date=trade_date,
        snapshots=snapshots,
        features=features,
        strategy_config=_strategy_config(),
        initial_cash=1_000_000.0,
        cash=1_000_000.0,
        equity=1_000_000.0,
        held_symbols={"000001"},
        regime=MarketRegime.NEUTRAL,
    )
    assert not blocked.orders
    assert any("ALREADY_HELD" in code for code in blocked.reason_codes)


def test_decide_tail_limit_orders_maps_submit_at_1430() -> None:
    trade_date = date(2026, 8, 3)
    snapshots = pd.DataFrame(
        [
            {
                "symbol": "000001",
                "name": "平安银行",
                "price": 10.9,
                "prev_close": 10.0,
                "high": 10.95,
                "low": 10.2,
                "amount": 500_000_000,
                "turnover": 10.0,
                "pct_change": 9.0,
                "is_suspended": 0,
                "event_time": "2026-08-03T14:25:00+08:00",
                "data_source": "fixture",
                "limit_up": 11.0,
            }
        ]
    )
    features = pd.DataFrame(
        [
            {
                "symbol": "000001",
                "return_20d": 0.1,
                "ma20": 9.5,
                "volatility20": 0.3,
                "max_drawdown20": -0.05,
                "gap": 0.01,
                "consecutive_limit_ups": 0,
                "listing_trading_days": 2000,
                "list_date": "2010-01-04",
                "status": "active",
                "is_st": 0,
                "sector_change_pct": 3.0,
            }
        ]
    )
    result = decide_tail_limit_orders(
        trade_date=trade_date,
        snapshots=snapshots,
        features=features,
        strategy_config=_strategy_config(),
        initial_cash=1_000_000.0,
        regime=MarketRegime.NEUTRAL,
    )
    assert result.submit_time == submit_clock(trade_date)
    assert result.candidates
    assert result.orders
    order = result.orders[0]
    assert order.symbol == "000001"
    assert order.side.value == "BUY"
    assert order.quantity >= 100
    assert order.submitted_at == submit_clock(trade_date)
    assert "000001" in order.client_order_id


def test_build_snapshots_requires_visible_1425_bar() -> None:
    event = datetime(2026, 8, 3, 14, 25, tzinfo=TZ)
    point = MarketDataPoint(
        "600000",
        "SH",
        "MAIN",
        date(2026, 8, 3),
        event,
        event,  # receive == event → visible at 14:25
        "fixture",
        10.0,
        10.1,
        10.9,
        10.0,
        10.85,
        100_000,
        1_085_000,
        True,
        None,
        11.0,
        9.0,
        0.01,
        "TRADING",
        500,
        0,
        SessionPhase.AFTERNOON,
        300,
        None,
    )
    frame = build_snapshots_from_decision_bars(
        [point], trade_date=date(2026, 8, 3), names={"600000": "浦发银行"}
    )
    assert len(frame) == 1
    assert float(frame.iloc[0]["price"]) == 10.85


def _seed_db_for_tail_limit(tmp_path: Path) -> Database:
    database = Database(tmp_path / "entry.db")
    database.initialize(Path(__file__).resolve().parents[2] / "migrations")
    for day in ("2026-07-01", "2026-08-03", "2026-08-04"):
        database.execute(
            "INSERT INTO trade_calendar(trade_date,is_open,data_source,fetched_at) "
            "VALUES(?,?,?,?)",
            (day, 1, "fixture", f"{day}T00:00:00+08:00"),
        )
    # Enough open days for listing age searchsorted
    cursor = date(2026, 7, 2)
    while cursor < date(2026, 8, 3):
        if cursor.weekday() < 5:
            database.execute(
                "INSERT OR IGNORE INTO trade_calendar(trade_date,is_open,data_source,fetched_at) "
                "VALUES(?,?,?,?)",
                (cursor.isoformat(), 1, "fixture", f"{cursor.isoformat()}T00:00:00+08:00"),
            )
        cursor += timedelta(days=1)

    database.execute(
        "INSERT INTO stock_basic(symbol,name,exchange,list_date,delist_date,security_type,"
        "status,is_st,data_source,fetched_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (
            "600000",
            "浦发银行",
            "SH",
            "1999-11-10",
            None,
            "stock",
            "active",
            0,
            "fixture",
            "2026-08-03T00:00:00+08:00",
        ),
    )
    database.execute(
        "INSERT INTO corporate_action_bases("
        "symbol,effective_date,action_type,raw_prev_close,adjustment_factor,source,"
        "fetched_at,record_hash,reason_codes_json,created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?)",
        (
            "600000",
            "2026-08-03",
            "PREV_CLOSE_BASE",
            10.0,
            None,
            "fixture",
            "2026-08-03T15:00:00+08:00",
            "hash",
            "[]",
            "2026-08-03T15:00:00+08:00",
        ),
    )
    # Daily history for features (prior session ends 2026-08-03 calendar needs prior open day)
    base = 9.0
    d = date(2026, 7, 1)
    while d <= date(2026, 8, 1):
        if d.weekday() < 5:
            close = base + (d.day % 5) * 0.05
            database.execute(
                "INSERT INTO daily_bars(symbol,trade_date,open,high,low,close,volume,amount,"
                "turnover,pct_change,raw_price,adjustment,data_source,fetched_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    "600000",
                    d.isoformat(),
                    close - 0.05,
                    close + 0.1,
                    close - 0.1,
                    close,
                    1_000_000,
                    close * 1_000_000,
                    2.0,
                    1.0,
                    1,
                    "raw",
                    "fixture",
                    f"{d.isoformat()}T16:00:00+08:00",
                ),
            )
        d += timedelta(days=1)

    # Staging near-limit bars for promotion
    for event_time, trade_date in (
        ("2026-08-03T14:25:00+08:00", "2026-08-03"),
        ("2026-08-03T14:35:00+08:00", "2026-08-03"),
        ("2026-08-04T09:35:00+08:00", "2026-08-04"),
    ):
        event = datetime.fromisoformat(event_time)
        receive = event.isoformat()
        database.execute(
            "INSERT INTO minute_bar_staging(symbol,trade_date,event_time,source_time,"
            "source_received_at,receive_time_quality,interval_seconds,bar_time_semantics,"
            "open,high,low,close,volume,amount,raw_price,source,validation_status,created_at,timezone) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "600000",
                trade_date,
                event_time,
                event_time[:19].replace("T", " "),
                receive,
                "SOURCE_RECEIVE_TIME",
                300,
                "END",
                10.5,
                10.95,
                10.2,
                10.9,
                200_000,
                500_000_000,
                1,
                "fixture",
                "RAW_UNVALIDATED",
                receive,
                "Asia/Shanghai",
            ),
        )
    promote_minute_staging(
        database,
        symbols=["600000"],
        trade_dates=[date(2026, 8, 3)],
        require_trusted_receive_time=True,
    )
    return database


def _seed_universe_ok(database: Database, *, trade_date: str = "2026-08-03") -> None:
    from quant_system.data.universe_pit import record_hash

    payload = {
        "trade_date": trade_date,
        "symbol": "600000",
        "is_listed": 1,
        "board": "MAIN",
        "list_date": "1999-11-10",
        "delist_date": None,
    }
    fetched = f"{trade_date}T10:00:00+08:00"
    database.execute(
        "INSERT INTO universe_daily("
        "trade_date,symbol,is_listed,is_tradable,is_st,is_suspended,st_known,halt_known,"
        "board,list_date,delist_date,limit_rule_version,source,effective_at,fetched_at,"
        "record_hash,reason_codes_json,created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            trade_date,
            "600000",
            1,
            1,
            0,
            0,
            1,
            1,
            "MAIN",
            "1999-11-10",
            None,
            "MAIN_10",
            "fixture_pit",
            fetched,
            fetched,
            record_hash(payload),
            "[]",
            fetched,
        ),
    )


def test_frozen_replay_tail_limit_from_1425_decision(tmp_path: Path) -> None:
    database = _seed_db_for_tail_limit(tmp_path)
    _seed_universe_ok(database)
    features = load_replay_features(
        database,
        ["600000"],
        completed_through=date(2026, 8, 1),
        trading_rules=load_settings().trading_rules,
    )
    assert not features.empty

    result = run_frozen_intraday_replay(
        database,
        start=date(2026, 8, 3),
        end=date(2026, 8, 3),
        initial_cash=1_000_000.0,
        paper_config=PAPER,
        config_hash="cfg-tail",
        schema_version=11,
        output_dir=tmp_path / "out",
        entry_strategy="tail_limit",
        strategy_config=_strategy_config(),
        participation_rate=0.05,
    )
    assert result["entry_strategy"] == "tail_limit"
    assert result["entry_audits"]
    assert result["entry_audits"][0]["universe_pit_enforced"] is True
    assert result["network_providers_allowed"] is False
    assert "orders_planned" in result
    assert result["daily_proxy"] is False


def test_tail_limit_fails_closed_without_universe_daily(tmp_path: Path) -> None:
    import pytest

    from quant_system.exceptions import BacktestCapabilityError

    database = _seed_db_for_tail_limit(tmp_path)
    with pytest.raises(BacktestCapabilityError, match="ENTRY_UNIVERSE_PIT_UNAVAILABLE"):
        run_frozen_intraday_replay(
            database,
            start=date(2026, 8, 3),
            end=date(2026, 8, 3),
            initial_cash=1_000_000.0,
            paper_config=PAPER,
            config_hash="cfg-no-pit",
            schema_version=11,
            output_dir=tmp_path / "out2",
            entry_strategy="tail_limit",
            strategy_config=_strategy_config(),
        )


def test_universe_pit_rejects_st_before_select(tmp_path: Path) -> None:
    from quant_system.backtest.entry_decision import decide_tail_limit_orders
    from quant_system.data.universe_pit import record_hash

    database = _seed_db_for_tail_limit(tmp_path)
    trade_date = "2026-08-03"
    payload = {
        "trade_date": trade_date,
        "symbol": "600000",
        "is_listed": 1,
        "board": "MAIN",
        "list_date": "1999-11-10",
    }
    fetched = f"{trade_date}T10:00:00+08:00"
    database.execute(
        "INSERT INTO universe_daily("
        "trade_date,symbol,is_listed,is_tradable,is_st,is_suspended,st_known,halt_known,"
        "board,list_date,delist_date,limit_rule_version,source,effective_at,fetched_at,"
        "record_hash,reason_codes_json,created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            trade_date,
            "600000",
            1,
            1,
            1,  # ST
            0,
            1,
            1,
            "MAIN",
            "1999-11-10",
            None,
            "MAIN_10",
            "fixture_pit",
            fetched,
            fetched,
            record_hash(payload),
            "[]",
            fetched,
        ),
    )
    snapshots = pd.DataFrame(
        [
            {
                "symbol": "600000",
                "name": "ST浦发",
                "price": 10.9,
                "prev_close": 10.0,
                "high": 10.95,
                "low": 10.2,
                "amount": 500_000_000,
                "turnover": 10.0,
                "pct_change": 9.0,
                "is_suspended": 0,
                "event_time": "2026-08-03T14:25:00+08:00",
                "data_source": "fixture",
                "limit_up": 11.0,
            }
        ]
    )
    features = pd.DataFrame(
        [
            {
                "symbol": "600000",
                "return_20d": 0.1,
                "ma20": 9.5,
                "volatility20": 0.3,
                "max_drawdown20": -0.05,
                "gap": 0.01,
                "consecutive_limit_ups": 0,
                "listing_trading_days": 2000,
                "list_date": "1999-11-10",
                "status": "active",
                "is_st": 0,
                "sector_change_pct": 3.0,
            }
        ]
    )
    result = decide_tail_limit_orders(
        trade_date=date(2026, 8, 3),
        snapshots=snapshots,
        features=features,
        strategy_config=_strategy_config(),
        initial_cash=1_000_000.0,
        database=database,
        enforce_universe_pit=True,
        as_of=datetime(2026, 8, 3, 14, 25, tzinfo=TZ),
    )
    assert not result.candidates
    assert not result.orders
    assert any("SYMBOL_ST_BLOCKED" in code for code in result.reason_codes)
