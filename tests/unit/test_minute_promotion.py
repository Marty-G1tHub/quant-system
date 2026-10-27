from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from quant_system.data.minute_promotion import (
    PromotionReason,
    evaluate_symbol_day_promotion,
    promote_minute_staging,
)
from quant_system.database import Database

TZ = ZoneInfo("Asia/Shanghai")


def _db(tmp_path: Path) -> Database:
    database = Database(tmp_path / "promo.db")
    database.initialize(Path(__file__).resolve().parents[2] / "migrations")
    database.execute(
        "INSERT INTO trade_calendar(trade_date,is_open,data_source,fetched_at) VALUES(?,?,?,?)",
        ("2026-08-03", 1, "fixture", "2026-08-03T00:00:00+08:00"),
    )
    database.execute(
        "INSERT INTO trade_calendar(trade_date,is_open,data_source,fetched_at) VALUES(?,?,?,?)",
        ("2026-08-04", 1, "fixture", "2026-08-04T00:00:00+08:00"),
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


def _insert_bar(
    database: Database,
    *,
    event_time: str,
    trade_date: str,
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
            1000,
            10150,
            1,
            "fixture",
            "RAW_UNVALIDATED",
            receive,
            "Asia/Shanghai",
        ),
    )


def test_fetch_time_not_original_is_rejected(tmp_path: Path) -> None:
    database = _db(tmp_path)
    _insert_bar(
        database,
        event_time="2026-08-03T14:25:00+08:00",
        trade_date="2026-08-03",
        receive_quality="FETCH_TIME_NOT_ORIGINAL",
    )
    _insert_bar(
        database,
        event_time="2026-08-03T14:35:00+08:00",
        trade_date="2026-08-03",
        receive_quality="FETCH_TIME_NOT_ORIGINAL",
    )
    _insert_bar(
        database,
        event_time="2026-08-04T09:35:00+08:00",
        trade_date="2026-08-04",
        receive_quality="FETCH_TIME_NOT_ORIGINAL",
    )
    result = evaluate_symbol_day_promotion(
        database,
        symbol="600000",
        trade_date=date(2026, 8, 3),
        now_value=datetime(2026, 8, 4, 16, 0, tzinfo=TZ),
    )
    assert result.eligible is False
    assert PromotionReason.RECEIVE_TIME_NOT_TRUSTED.value in result.reason_codes


def test_trusted_complete_symbol_day_can_promote(tmp_path: Path) -> None:
    database = _db(tmp_path)
    _insert_bar(
        database,
        event_time="2026-08-03T14:25:00+08:00",
        trade_date="2026-08-03",
    )
    _insert_bar(
        database,
        event_time="2026-08-03T14:35:00+08:00",
        trade_date="2026-08-03",
    )
    _insert_bar(
        database,
        event_time="2026-08-04T09:35:00+08:00",
        trade_date="2026-08-04",
    )
    evaluation = evaluate_symbol_day_promotion(
        database,
        symbol="600000",
        trade_date=date(2026, 8, 3),
        now_value=datetime(2026, 8, 4, 16, 0, tzinfo=TZ),
    )
    assert evaluation.eligible is True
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


def test_untrusted_receive_can_promote_when_explicitly_allowed(tmp_path: Path) -> None:
    database = _db(tmp_path)
    _insert_bar(
        database,
        event_time="2026-08-03T14:25:00+08:00",
        trade_date="2026-08-03",
        receive_quality="FETCH_TIME_NOT_ORIGINAL",
        receive_offset_seconds=3600,
    )
    _insert_bar(
        database,
        event_time="2026-08-03T14:35:00+08:00",
        trade_date="2026-08-03",
        receive_quality="FETCH_TIME_NOT_ORIGINAL",
        receive_offset_seconds=3600,
    )
    _insert_bar(
        database,
        event_time="2026-08-04T09:35:00+08:00",
        trade_date="2026-08-04",
        receive_quality="FETCH_TIME_NOT_ORIGINAL",
        receive_offset_seconds=3600,
    )
    blocked = evaluate_symbol_day_promotion(
        database,
        symbol="600000",
        trade_date=date(2026, 8, 3),
        now_value=datetime(2026, 8, 4, 16, 0, tzinfo=TZ),
        require_trusted_receive_time=True,
    )
    assert blocked.eligible is False
    allowed = evaluate_symbol_day_promotion(
        database,
        symbol="600000",
        trade_date=date(2026, 8, 3),
        now_value=datetime(2026, 8, 4, 16, 0, tzinfo=TZ),
        require_trusted_receive_time=False,
    )
    assert allowed.eligible is True
    report = promote_minute_staging(
        database,
        symbols=["600000"],
        trade_dates=[date(2026, 8, 3)],
        require_trusted_receive_time=False,
    )
    assert report.promoted_rows == 2
    row = database.fetch_one(
        "SELECT receive_time,source,validation_codes_json FROM minute_bars "
        "WHERE symbol='600000' AND event_time LIKE '2026-08-03T14:25%'"
    )
    assert row is not None
    assert "receive_reconstructed" in str(row["source"])
    assert "RECEIVE_TIME_RECONSTRUCTED" in str(row["validation_codes_json"])


def test_missing_execution_bar_blocks_promotion(tmp_path: Path) -> None:
    database = _db(tmp_path)
    _insert_bar(
        database,
        event_time="2026-08-03T14:25:00+08:00",
        trade_date="2026-08-03",
    )
    _insert_bar(
        database,
        event_time="2026-08-04T09:35:00+08:00",
        trade_date="2026-08-04",
    )
    result = evaluate_symbol_day_promotion(
        database,
        symbol="600000",
        trade_date=date(2026, 8, 3),
        now_value=datetime(2026, 8, 4, 16, 0, tzinfo=TZ),
    )
    assert result.eligible is False
    assert PromotionReason.MISSING_1430_EXECUTION_BAR.value in result.reason_codes
