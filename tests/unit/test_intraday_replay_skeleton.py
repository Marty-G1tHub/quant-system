"""Trusted fixture → promote → VALID minute_bars → frozen INTRADAY skeleton."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from quant_system.backtest.intraday_replay import PlannedOrder, run_frozen_intraday_replay
from quant_system.backtest.modes import BacktestMode, run_backtest_mode
from quant_system.constants import Side
from quant_system.data.minute_promotion import promote_minute_staging
from quant_system.database import Database
from quant_system.exceptions import BacktestCapabilityError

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


def _db(tmp_path: Path) -> Database:
    database = Database(tmp_path / "intraday_skel.db")
    database.initialize(Path(__file__).resolve().parents[2] / "migrations")
    for day in ("2026-08-03", "2026-08-04"):
        database.execute(
            "INSERT INTO trade_calendar(trade_date,is_open,data_source,fetched_at) "
            "VALUES(?,?,?,?)",
            (day, 1, "fixture", f"{day}T00:00:00+08:00"),
        )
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
    return database


def _insert_staging(
    database: Database,
    *,
    event_time: str,
    trade_date: str,
    volume: int = 100_000,
    receive_quality: str = "SOURCE_RECEIVE_TIME",
    receive_offset_seconds: int = 0,
) -> None:
    event = datetime.fromisoformat(event_time)
    receive = (event + timedelta(seconds=receive_offset_seconds)).isoformat()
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
            receive_quality,
            300,
            "END",
            10.1,
            10.2,
            10.0,
            10.15,
            volume,
            float(volume) * 10.15,
            1,
            "fixture",
            "RAW_UNVALIDATED",
            receive,
            "Asia/Shanghai",
        ),
    )


def _seed_trusted_symbol_day(database: Database) -> None:
    # 14:25 decision + 14:35 first usable execution after 14:30 submit + next-day exit.
    _insert_staging(
        database,
        event_time="2026-08-03T14:25:00+08:00",
        trade_date="2026-08-03",
    )
    _insert_staging(
        database,
        event_time="2026-08-03T14:35:00+08:00",
        trade_date="2026-08-03",
    )
    _insert_staging(
        database,
        event_time="2026-08-04T09:35:00+08:00",
        trade_date="2026-08-04",
    )


def test_empty_valid_bars_fail_closed(tmp_path: Path) -> None:
    database = _db(tmp_path)
    with pytest.raises(BacktestCapabilityError, match="INTRADAY_CANONICAL_DATA_UNAVAILABLE"):
        run_frozen_intraday_replay(
            database,
            start=date(2026, 8, 3),
            end=date(2026, 8, 3),
            initial_cash=1_000_000.0,
            paper_config=PAPER,
            config_hash="cfg",
            schema_version=11,
            output_dir=tmp_path / "out",
        )


def test_promote_then_frozen_replay_hashes_stable(tmp_path: Path) -> None:
    database = _db(tmp_path)
    _seed_trusted_symbol_day(database)
    report = promote_minute_staging(
        database,
        symbols=["600000"],
        trade_dates=[date(2026, 8, 3)],
        require_trusted_receive_time=True,
    )
    assert report.promoted_rows == 2
    assert database.fetch_one(
        "SELECT COUNT(*) AS n FROM minute_bars WHERE validation_status='VALID'"
    ) == {"n": 2}

    out1 = tmp_path / "r1"
    out2 = tmp_path / "r2"
    common = dict(
        start=date(2026, 8, 3),
        end=date(2026, 8, 3),
        initial_cash=1_000_000.0,
        paper_config=PAPER,
        config_hash="cfg-fixture",
        schema_version=11,
        universe_version="fixture-u",
        corporate_action_version="fixture-a",
    )
    first = run_frozen_intraday_replay(database, output_dir=out1, **common)
    second = run_frozen_intraday_replay(database, output_dir=out2, **common)

    assert first["status"] == "SUCCESS"
    assert first["mode"] == BacktestMode.INTRADAY_REALISTIC.value
    assert first["daily_proxy"] is False
    assert first["network_providers_allowed"] is False
    assert first["entry_strategy"] == "none_skeleton"
    assert first["bars_processed"] == 2
    assert first["fills"] == 0
    assert first["replay_manifest_hash"] == second["replay_manifest_hash"]
    assert first["event_stream_hash"] == second["event_stream_hash"]
    assert (out1 / "intraday_replay_skeleton.json").is_file()


def test_order_plan_fill_on_later_bar(tmp_path: Path) -> None:
    database = _db(tmp_path)
    _seed_trusted_symbol_day(database)
    promote_minute_staging(
        database,
        symbols=["600000"],
        trade_dates=[date(2026, 8, 3)],
        require_trusted_receive_time=True,
    )
    # After 14:25 bar is observable, submit; fill only on later 14:35 bar.
    submitted = datetime(2026, 8, 3, 14, 25, 0, tzinfo=TZ)
    result = run_frozen_intraday_replay(
        database,
        start=date(2026, 8, 3),
        end=date(2026, 8, 3),
        initial_cash=1_000_000.0,
        paper_config=PAPER,
        config_hash="cfg-fill",
        schema_version=11,
        output_dir=tmp_path / "fill",
        order_plan=[
            PlannedOrder(
                client_order_id="skel-buy-1",
                symbol="600000",
                side=Side.BUY,
                quantity=100,
                limit_price=10.30,
                submitted_at=submitted,
            )
        ],
        participation_rate=0.05,
    )
    assert result["orders_submitted"] == 1
    assert result["fills"] >= 1
    assert result["trades"]
    assert int(result["trades"][0]["quantity"]) == 100


def test_run_backtest_mode_with_database_uses_skeleton(tmp_path: Path) -> None:
    database = _db(tmp_path)
    _seed_trusted_symbol_day(database)
    promote_minute_staging(
        database,
        symbols=["600000"],
        trade_dates=[date(2026, 8, 3)],
        require_trusted_receive_time=True,
    )
    import pandas as pd

    result = run_backtest_mode(
        BacktestMode.INTRADAY_REALISTIC,
        pd.DataFrame(),
        tmp_path / "mode_out",
        1_000_000.0,
        start=date(2026, 8, 3),
        end=date(2026, 8, 3),
        config_hash="cfg",
        schema_version=11,
        validated_minute_rows=2,
        database=database,
        paper_config=PAPER,
    )
    assert result["status"] == "SUCCESS"
    assert result["bars_processed"] == 2
    assert result["entry_strategy"] == "none_skeleton"
