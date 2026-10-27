from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from quant_system.data.universe_pit import (
    UniverseReasonCode,
    coverage_gate,
    evaluate_universe_row,
    filter_symbols_for_tail_limit,
    forbid_current_basic_backfill,
    load_universe_row,
    record_hash,
)
from quant_system.database import Database

TZ = ZoneInfo("Asia/Shanghai")
AS_OF = datetime(2026, 8, 3, 15, 0, tzinfo=TZ)


def _db(tmp_path: Path) -> Database:
    database = Database(tmp_path / "pit.db")
    database.initialize(Path(__file__).resolve().parents[2] / "migrations")
    return database


def _insert(
    database: Database,
    *,
    trade_date: str,
    symbol: str,
    is_listed: int = 1,
    is_tradable: int = 1,
    is_st: int = 0,
    is_suspended: int = 0,
    st_known: int = 1,
    halt_known: int = 1,
    board: str = "MAIN",
    list_date: str | None = "2010-01-01",
    delist_date: str | None = None,
    fetched_at: str = "2026-08-03T10:00:00+08:00",
) -> None:
    payload = {
        "trade_date": trade_date,
        "symbol": symbol,
        "is_listed": is_listed,
        "board": board,
        "list_date": list_date,
        "delist_date": delist_date,
    }
    database.execute(
        "INSERT INTO universe_daily("
        "trade_date,symbol,is_listed,is_tradable,is_st,is_suspended,st_known,halt_known,"
        "board,list_date,delist_date,limit_rule_version,source,effective_at,fetched_at,"
        "record_hash,reason_codes_json,created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            trade_date,
            symbol,
            is_listed,
            is_tradable,
            is_st,
            is_suspended,
            st_known,
            halt_known,
            board,
            list_date,
            delist_date,
            "MAIN_10",
            "fixture_pit",
            fetched_at,
            fetched_at,
            record_hash(payload),
            "[]",
            fetched_at,
        ),
    )


def test_not_listed_before_list_date(tmp_path: Path) -> None:
    database = _db(tmp_path)
    _insert(database, trade_date="2026-08-03", symbol="601001", list_date="2026-09-01")
    result = load_universe_row(database, trade_date=date(2026, 8, 3), symbol="601001", as_of=AS_OF)
    assert result.allowed is False
    assert UniverseReasonCode.SYMBOL_NOT_LISTED_ON_DATE.value in result.reason_codes


def test_delisted_after_delist_date_excluded(tmp_path: Path) -> None:
    database = _db(tmp_path)
    _insert(
        database,
        trade_date="2026-08-03",
        symbol="600001",
        delist_date="2026-08-01",
        is_listed=1,
    )
    result = load_universe_row(database, trade_date=date(2026, 8, 3), symbol="600001", as_of=AS_OF)
    assert result.allowed is False
    assert UniverseReasonCode.SYMBOL_DELISTED_ON_DATE.value in result.reason_codes


def test_unknown_st_not_defaulted_to_current(tmp_path: Path) -> None:
    database = _db(tmp_path)
    _insert(database, trade_date="2026-08-03", symbol="600000", st_known=0)
    result = load_universe_row(database, trade_date=date(2026, 8, 3), symbol="600000", as_of=AS_OF)
    assert result.allowed is False
    assert UniverseReasonCode.HISTORICAL_ST_UNKNOWN.value in result.reason_codes


def test_fetched_after_asof_rejected(tmp_path: Path) -> None:
    database = _db(tmp_path)
    _insert(
        database,
        trade_date="2026-08-03",
        symbol="600000",
        fetched_at="2026-08-04T18:00:00+08:00",
    )
    result = load_universe_row(database, trade_date=date(2026, 8, 3), symbol="600000", as_of=AS_OF)
    assert result.allowed is False
    assert UniverseReasonCode.UNIVERSE_FETCHED_AFTER_ASOF.value in result.reason_codes


def test_missing_row_is_not_current_state(tmp_path: Path) -> None:
    database = _db(tmp_path)
    result = load_universe_row(database, trade_date=date(2026, 8, 3), symbol="999999", as_of=AS_OF)
    assert result.allowed is False
    assert UniverseReasonCode.UNIVERSE_ROW_MISSING.value in result.reason_codes


def test_forbid_backfill_from_current_stock_basic() -> None:
    result = forbid_current_basic_backfill(
        source="stock_basic_current",
        trade_dates=[date(2026, 1, 1), date(2026, 1, 2)],
        used_current_stock_basic_snapshot=True,
    )
    assert result.allowed is False
    assert UniverseReasonCode.BACKFILL_FROM_CURRENT_FORBIDDEN.value in result.reason_codes


def test_coverage_gate_and_valid_row(tmp_path: Path) -> None:
    database = _db(tmp_path)
    _insert(database, trade_date="2026-08-03", symbol="600000")
    ok = load_universe_row(database, trade_date=date(2026, 8, 3), symbol="600000", as_of=AS_OF)
    assert ok.allowed is True
    assert coverage_gate(expected_symbols=10, resolved_symbols=9).allowed is False
    assert coverage_gate(expected_symbols=10, resolved_symbols=10).allowed is True


def test_evaluate_without_row_object() -> None:
    result = evaluate_universe_row(None, trade_date=date(2026, 8, 3), as_of=AS_OF)
    assert result.allowed is False


def test_filter_symbols_for_tail_limit_blocks_st_and_missing(tmp_path: Path) -> None:
    database = _db(tmp_path)
    _insert(database, trade_date="2026-08-03", symbol="600000")
    _insert(database, trade_date="2026-08-03", symbol="600001", is_st=1)
    _insert(database, trade_date="2026-08-03", symbol="600002", is_suspended=1, is_tradable=0)
    result = filter_symbols_for_tail_limit(
        database,
        ["600000", "600001", "600002", "999999"],
        trade_date=date(2026, 8, 3),
        as_of=AS_OF,
    )
    assert result.gate_active is True
    assert result.allowed_symbols == ("600000",)
    codes = {item["symbol"]: item["reason_codes"] for item in result.rejections}
    assert UniverseReasonCode.SYMBOL_ST_BLOCKED.value in codes["600001"]
    assert UniverseReasonCode.SYMBOL_SUSPENDED_BLOCKED.value in codes["600002"] or (
        UniverseReasonCode.SYMBOL_NOT_TRADABLE.value in codes["600002"]
    )
    assert UniverseReasonCode.UNIVERSE_ROW_MISSING.value in codes["999999"]
