"""Historical universe_daily backfill (BaoStock membership + day flags)."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from quant_system.data.universe_backfill import (
    SOURCE_BAOSTOCK_MEMBERSHIP_STATUS,
    membership_from_stock_basic_rows,
    write_historical_universe_days,
)
from quant_system.data.universe_pit import UniverseReasonCode, evaluate_universe_row
from quant_system.database import Database
from quant_system.exceptions import DataQualityError

TZ = ZoneInfo("Asia/Shanghai")


def _db(tmp_path: Path) -> Database:
    database = Database(tmp_path / "pit.db")
    database.initialize(Path(__file__).resolve().parents[2] / "migrations")
    return database


def test_membership_includes_delisted_codes() -> None:
    rows = membership_from_stock_basic_rows(
        [
            {
                "symbol": "600000",
                "name": "浦发银行",
                "list_date": "1999-11-10",
                "delist_date": None,
                "security_type": "stock",
            },
            {
                "symbol": "000001",
                "name": "退市示例",
                "list_date": "2000-01-01",
                "delist_date": "2020-06-01",
                "security_type": "stock",
            },
            {
                "symbol": "510300",
                "name": "ETF",
                "list_date": "2012-01-01",
                "delist_date": None,
                "security_type": "etf",
            },
        ]
    )
    symbols = {row["symbol"] for row in rows}
    assert "600000" in symbols
    assert "000001" in symbols
    assert "510300" not in symbols


def test_write_historical_days_with_daily_status(tmp_path: Path) -> None:
    database = _db(tmp_path)
    membership = [
        {
            "symbol": "600000",
            "name": "浦发银行",
            "list_date": "1999-11-10",
            "delist_date": None,
        },
        {
            "symbol": "000002",
            "name": "历史退市",
            "list_date": "2001-01-01",
            "delist_date": "2024-01-01",
        },
    ]
    status = {
        ("600000", "2025-06-03"): {"is_st": 0, "is_suspended": 0},
        ("600000", "2025-06-04"): {"is_st": 0, "is_suspended": 1},
    }
    report = write_historical_universe_days(
        database,
        trade_dates=[date(2025, 6, 3), date(2025, 6, 4)],
        membership_rows=membership,
        daily_status=status,
        source=SOURCE_BAOSTOCK_MEMBERSHIP_STATUS,
        fetched_at=datetime(2026, 8, 5, 12, 0, tzinfo=TZ),
    )
    assert report["universe_rows"] == 2  # only 600000 listed on both days; 000002 delisted 2024
    assert report["source"] == SOURCE_BAOSTOCK_MEMBERSHIP_STATUS

    row = database.fetch_one(
        "SELECT * FROM universe_daily WHERE trade_date=? AND symbol=? AND source=?",
        ("2025-06-04", "600000", SOURCE_BAOSTOCK_MEMBERSHIP_STATUS),
    )
    assert row is not None
    assert int(row["is_suspended"]) == 1
    assert int(row["halt_known"]) == 1
    assert int(row["st_known"]) == 1

    # Reconstructed fetched_at is trade_date 14:20; 14:15 still too early for that stamp.
    access_early = evaluate_universe_row(
        dict(row),
        trade_date=date(2025, 6, 4),
        as_of=datetime(2025, 6, 4, 14, 15, tzinfo=TZ),
    )
    assert access_early.allowed is False
    assert UniverseReasonCode.UNIVERSE_FETCHED_AFTER_ASOF.value in access_early.reason_codes
    # 14:25 TailLimit decision time is after reconstructed 14:20 availability.
    access_ok = evaluate_universe_row(
        dict(row),
        trade_date=date(2025, 6, 4),
        as_of=datetime(2025, 6, 4, 14, 25, tzinfo=TZ),
    )
    assert access_ok.allowed is True


def test_forbid_observed_source_name_for_history(tmp_path: Path) -> None:
    database = _db(tmp_path)
    with pytest.raises(DataQualityError, match="BACKFILL_FROM_CURRENT_FORBIDDEN"):
        write_historical_universe_days(
            database,
            trade_dates=[date(2025, 1, 2)],
            membership_rows=[{"symbol": "600000", "name": "x", "list_date": "2000-01-01"}],
            source="observed_asof_local",
        )


def test_unknown_status_marks_st_halt_unknown(tmp_path: Path) -> None:
    database = _db(tmp_path)
    write_historical_universe_days(
        database,
        trade_dates=[date(2025, 6, 3)],
        membership_rows=[
            {"symbol": "600000", "name": "浦发银行", "list_date": "1999-11-10"}
        ],
        daily_status=None,
        source=SOURCE_BAOSTOCK_MEMBERSHIP_STATUS,
        fetched_at=datetime(2025, 6, 3, 16, 0, tzinfo=TZ),
    )
    row = database.fetch_one(
        "SELECT * FROM universe_daily WHERE symbol='600000' AND trade_date='2025-06-03'"
    )
    assert int(row["st_known"]) == 0
    assert int(row["halt_known"]) == 0
    access = evaluate_universe_row(
        dict(row),
        trade_date=date(2025, 6, 3),
        as_of=datetime(2025, 6, 3, 16, 0, tzinfo=TZ),
    )
    assert access.allowed is False
    assert UniverseReasonCode.HISTORICAL_ST_UNKNOWN.value in access.reason_codes
