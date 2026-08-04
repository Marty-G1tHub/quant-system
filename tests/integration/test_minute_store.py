from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from quant_system.data.market_point import (
    MarketDataPoint,
    SessionPhase,
    validate_market_point,
)
from quant_system.data.minute_store import MinuteBarStore
from quant_system.database import Database
from quant_system.exceptions import DataQualityError


def test_minute_store_is_append_only_and_audited(tmp_path: Path) -> None:
    database = Database(tmp_path / "minute.db")
    database.initialize(Path(__file__).parents[2] / "migrations")
    event = datetime(2026, 8, 3, 14, 25, tzinfo=ZoneInfo("Asia/Shanghai"))
    point = MarketDataPoint(
        "600000",
        "SH",
        "MAIN",
        date(2026, 8, 3),
        event,
        event + timedelta(seconds=1),
        "fixture",
        10.0,
        10.5,
        10.6,
        10.4,
        10.5,
        100_000,
        1_050_000,
        True,
        None,
        11.0,
        9.0,
        0.01,
        "TRADING",
        500,
        1,
        SessionPhase.AFTERNOON,
    )
    validation = validate_market_point(point, decision_time=point.receive_time)
    store = MinuteBarStore(database)
    store.insert(point, validation, decision_time=point.receive_time)
    assert database.fetch_one("SELECT COUNT(*) AS n FROM minute_bars")["n"] == 1
    audit = database.fetch_one("SELECT * FROM market_data_validations")
    assert audit is not None and audit["market_data_hash"] == point.market_data_hash
    with pytest.raises(DataQualityError, match="DUPLICATE_MARKET_EVENT"):
        store.insert(point, validation, decision_time=point.receive_time)
