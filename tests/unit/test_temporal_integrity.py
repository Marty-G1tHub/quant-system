from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from quant_system.database import Database
from quant_system.jobs.market_analysis import _sector_mapping, latest_closed_trade_date
from quant_system.jobs.tasks import (
    _completed_daily_cutoff,
    _latest_features,
    _snapshots_as_of,
)

TZ = ZoneInfo("Asia/Shanghai")
AS_OF = datetime(2026, 7, 29, 14, 25, tzinfo=TZ)


@pytest.fixture
def database(tmp_path: Path) -> Database:
    value = Database(tmp_path / "temporal.db")
    value.initialize(Path(__file__).parents[2] / "migrations")
    return value


def _insert_snapshot(
    database: Database,
    *,
    event_time: str,
    fetched_at: str,
    price: float,
    trade_date: str = "2026-07-29",
    symbol: str = "600000",
) -> None:
    database.execute(
        "INSERT INTO intraday_snapshots(symbol,event_time,trade_date,name,price,prev_close,"
        "open,high,low,volume,amount,turnover,pct_change,volume_ratio,limit_up,limit_down,"
        "is_suspended,data_source,fetched_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            symbol,
            event_time,
            trade_date,
            "浦发银行",
            price,
            10.0,
            10.0,
            price,
            9.9,
            1000,
            10000,
            1.0,
            1.0,
            1.0,
            11.0,
            9.0,
            0,
            "fixture",
            fetched_at,
        ),
    )


def test_live_snapshot_query_excludes_future_event_and_late_fetch(database: Database) -> None:
    _insert_snapshot(
        database,
        event_time="2026-07-29T14:24:00+08:00",
        fetched_at="2026-07-29T14:24:01+08:00",
        price=10.1,
    )
    _insert_snapshot(
        database,
        event_time="2026-07-29T14:24:30+08:00",
        fetched_at="2026-07-29T14:26:00+08:00",
        price=88.0,
    )
    _insert_snapshot(
        database,
        event_time="2026-07-29T14:26:00+08:00",
        fetched_at="2026-07-29T14:24:30+08:00",
        price=99.0,
    )
    context = SimpleNamespace(database=database)

    result = _snapshots_as_of(
        context,
        date(2026, 7, 29),
        AS_OF,
        enforce_fetch_cutoff=True,
    )

    assert len(result) == 1
    assert result.iloc[0]["price"] == pytest.approx(10.1)
    assert result.iloc[0]["event_time"] == "2026-07-29T14:24:00+08:00"


def test_daily_features_stop_at_last_completed_session(database: Database) -> None:
    dates = [value.date() for value in pd.bdate_range(end="2026-07-28", periods=22)]
    dates.extend([date(2026, 7, 29), date(2026, 7, 30)])
    for index, trade_date in enumerate(dates):
        close = 1000.0 if trade_date > date(2026, 7, 28) else 10.0 + index * 0.1
        database.execute(
            "INSERT INTO daily_bars(symbol,trade_date,open,high,low,close,volume,amount,"
            "turnover,pct_change,raw_price,adjustment,data_source,fetched_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "600000",
                trade_date.isoformat(),
                close,
                close,
                close,
                close,
                1000,
                10000,
                1.0,
                0.0,
                1,
                "raw",
                "fixture",
                "2026-07-29T14:00:00+08:00",
            ),
        )
    context = SimpleNamespace(database=database)

    result = _latest_features(
        context,
        ["600000"],
        completed_through=date(2026, 7, 28),
        as_of_time=AS_OF,
        enforce_fetch_cutoff=True,
    )

    assert str(result.iloc[0]["trade_date"]) == "2026-07-28"
    assert result.iloc[0]["close"] < 20.0
    assert result.iloc[0]["ma20"] < 20.0


def test_completed_daily_cutoff_never_uses_current_bar_before_close(database: Database) -> None:
    database.executemany(
        "INSERT INTO trade_calendar(trade_date,is_open,data_source,fetched_at) VALUES(?,?,?,?)",
        [
            ("2026-07-28", 1, "fixture", AS_OF.isoformat()),
            ("2026-07-29", 1, "fixture", AS_OF.isoformat()),
        ],
    )
    context = SimpleNamespace(database=database)

    assert _completed_daily_cutoff(context, date(2026, 7, 29), AS_OF) == date(2026, 7, 28)
    assert _completed_daily_cutoff(
        context,
        date(2026, 7, 29),
        AS_OF.replace(hour=15, minute=0),
    ) == date(2026, 7, 29)


def test_latest_closed_date_fallback_ignores_future_snapshot(database: Database) -> None:
    _insert_snapshot(
        database,
        symbol="600001",
        trade_date="2026-07-28",
        event_time="2026-07-28T15:00:00+08:00",
        fetched_at="2026-07-28T15:01:00+08:00",
        price=10.0,
    )
    _insert_snapshot(
        database,
        symbol="600002",
        trade_date="2026-07-30",
        event_time="2026-07-30T15:00:00+08:00",
        fetched_at="2026-07-29T14:00:00+08:00",
        price=99.0,
    )
    context = SimpleNamespace(database=database)

    assert latest_closed_trade_date(context, AS_OF) == date(2026, 7, 28)


def test_sector_mapping_uses_only_effective_and_observable_rows(database: Database) -> None:
    database.executemany(
        "INSERT INTO sectors(sector_code,sector_name,sector_type,data_source,fetched_at) "
        "VALUES(?,?,?,?,?)",
        [
            ("OLD", "旧行业", "industry", "fixture", "2026-07-28T12:00:00+08:00"),
            ("FUT", "未来行业", "industry", "fixture", "2026-07-28T12:00:00+08:00"),
            ("LATE", "事后行业", "industry", "fixture", "2026-07-29T14:26:00+08:00"),
        ],
    )
    database.executemany(
        "INSERT INTO stock_sector_mapping(symbol,sector_code,effective_date,data_source,fetched_at) "
        "VALUES(?,?,?,?,?)",
        [
            ("600000", "OLD", "2026-07-28", "fixture", "2026-07-28T12:00:00+08:00"),
            ("600000", "FUT", "2026-07-30", "fixture", "2026-07-28T12:00:00+08:00"),
            ("600001", "LATE", "2026-07-28", "fixture", "2026-07-29T14:26:00+08:00"),
        ],
    )
    context = SimpleNamespace(database=database)

    result = _sector_mapping(
        context,
        AS_OF.date(),
        AS_OF,
        enforce_fetch_cutoff=True,
    )

    assert result[["symbol", "sector_code"]].to_dict(orient="records") == [
        {"symbol": "600000", "sector_code": "OLD"}
    ]
