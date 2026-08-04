from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from quant_system.database import Database
from quant_system.jobs import tasks
from quant_system.settings import load_settings


class _MinuteManager:
    def __init__(self, *_: object, **__: object) -> None:
        return

    def call(self, *_: object, **__: object) -> pd.DataFrame:
        event = datetime(2026, 8, 3, 14, 25, tzinfo=ZoneInfo("Asia/Shanghai"))
        return pd.DataFrame(
            [
                {
                    "symbol": "600000",
                    "trade_date": date(2026, 8, 3),
                    "event_time": event,
                    "source_time": "2026-08-03 14:25:00",
                    "interval_seconds": 300,
                    "bar_time_semantics": "END",
                    "open": 10.0,
                    "high": 10.1,
                    "low": 9.9,
                    "close": 10.0,
                    "volume": 100000.0,
                    "amount": 1000000.0,
                    "raw_price": 1,
                    "data_source": "sina_minute",
                }
            ]
        )


def test_update_minute_data_is_staging_only_and_idempotent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = load_settings(Path(__file__).parents[2])
    database = Database(tmp_path / "minute-job.db")
    database.initialize(Path(__file__).parents[2] / "migrations")
    context = SimpleNamespace(settings=settings, database=database)
    monkeypatch.setattr(tasks, "ProviderManager", _MinuteManager)

    first = tasks.update_minute_data(context, ["600000"], 10)  # type: ignore[arg-type]
    second = tasks.update_minute_data(context, ["600000"], 10)  # type: ignore[arg-type]

    assert first["inserted_rows"] == 1
    assert second["inserted_rows"] == 0
    assert second["duplicate_rows"] == 1
    assert first["usable_for_live_orders"] is False
    row = database.fetch_one("SELECT * FROM minute_bar_staging")
    assert row is not None
    assert row["validation_status"] == "RAW_UNVALIDATED"
    assert row["receive_time_quality"] == "FETCH_TIME_NOT_ORIGINAL"
