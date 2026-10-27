from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from quant_system.data.universe_pit import UniverseReasonCode, load_universe_row
from quant_system.data.universe_writer import write_observed_universe_day
from quant_system.database import Database
from quant_system.exceptions import DataQualityError

TZ = ZoneInfo("Asia/Shanghai")


def _db(tmp_path: Path) -> Database:
    database = Database(tmp_path / "writer.db")
    database.initialize(Path(__file__).resolve().parents[2] / "migrations")
    return database


def test_write_observed_universe_day_single_date(tmp_path: Path) -> None:
    database = _db(tmp_path)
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
            "2026-08-04T10:00:00+08:00",
        ),
    )
    database.execute(
        "INSERT INTO intraday_snapshots(symbol,event_time,trade_date,name,price,prev_close,"
        "open,high,low,volume,amount,turnover,pct_change,volume_ratio,limit_up,limit_down,"
        "is_suspended,data_source,fetched_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            "600000",
            "2026-08-04T14:20:00+08:00",
            "2026-08-04",
            "浦发银行",
            10.0,
            9.9,
            10.0,
            10.1,
            9.9,
            1000,
            10000,
            1.0,
            1.0,
            1.0,
            10.89,
            8.91,
            0,
            "fixture",
            "2026-08-04T14:20:01+08:00",
        ),
    )
    result = write_observed_universe_day(
        database,
        trade_date=date(2026, 8, 4),
        observation_time=datetime(2026, 8, 4, 15, 5, tzinfo=TZ),
    )
    assert result["universe_rows"] == 1
    assert result["survivorship_bias"] is True
    assert result["corporate_action_rows"] == 1
    access = load_universe_row(
        database,
        trade_date=date(2026, 8, 4),
        symbol="600000",
        as_of=datetime(2026, 8, 4, 16, 0, tzinfo=TZ),
    )
    assert access.allowed is True
    assert access.row is not None
    assert access.row["halt_known"] == 1


def test_writer_refuses_multi_date_backfill_flag(tmp_path: Path) -> None:
    database = _db(tmp_path)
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
            "2026-08-04T10:00:00+08:00",
        ),
    )
    with pytest.raises(
        DataQualityError, match=UniverseReasonCode.BACKFILL_FROM_CURRENT_FORBIDDEN.value
    ):
        write_observed_universe_day(
            database,
            trade_date=date(2026, 8, 4),
            allow_multi_date_backfill=True,
        )
