from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from quant_system.data.providers.sina_minute_provider import SinaMinuteProvider
from quant_system.exceptions import DataQualityError

PAYLOAD = [
    {
        "day": "2026-08-03 14:25:00",
        "open": "9.600",
        "high": "9.630",
        "low": "9.590",
        "close": "9.620",
        "volume": "100000",
        "amount": "961000.0",
    },
    {
        "day": "2026-08-03 14:30:00",
        "open": "9.620",
        "high": "9.650",
        "low": "9.610",
        "close": "9.640",
        "volume": "120000",
        "amount": "1156000.0",
    },
]


def test_sina_minute_normalizes_verified_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = SinaMinuteProvider()
    monkeypatch.setattr(provider, "_request", lambda *_: PAYLOAD)
    timezone = ZoneInfo("Asia/Shanghai")
    frame = provider.get_minute_bars(
        "600000",
        datetime(2026, 8, 3, 14, 20, tzinfo=timezone),
        datetime(2026, 8, 3, 14, 30, tzinfo=timezone),
    )
    assert len(frame) == 2
    assert frame.iloc[0]["event_time"].isoformat() == "2026-08-03T14:25:00+08:00"
    assert frame.iloc[0]["bar_time_semantics"] == "END"
    assert frame.iloc[0]["raw_price"] == 1
    assert frame.iloc[0]["volume"] == 100000


def test_sina_minute_rejects_ohlc_corruption(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = SinaMinuteProvider()
    broken = [{**PAYLOAD[0], "high": "9.500"}]
    monkeypatch.setattr(provider, "_request", lambda *_: broken)
    with pytest.raises(DataQualityError, match="OHLC"):
        provider.get_minute_bars(
            "600000",
            datetime(2026, 8, 3, 14, 20),
            datetime(2026, 8, 3, 14, 30),
        )


def test_sina_minute_rejects_dates_outside_retained_history(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = SinaMinuteProvider()
    monkeypatch.setattr(provider, "_request", lambda *_: PAYLOAD)
    with pytest.raises(DataQualityError, match="可用历史不足"):
        provider.get_minute_bars(
            "600000",
            datetime(2026, 1, 1),
            datetime(2026, 1, 2),
        )


def test_sina_minute_requires_monotonic_unique_events(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = SinaMinuteProvider()
    monkeypatch.setattr(provider, "_request", lambda *_: [PAYLOAD[1], PAYLOAD[0]])
    with pytest.raises(DataQualityError, match="时间倒序"):
        provider.get_minute_bars(
            "600000",
            datetime(2026, 8, 3, 14, 20),
            datetime(2026, 8, 3, 14, 35),
        )


def test_sina_minute_numeric_output_is_not_object(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = SinaMinuteProvider()
    monkeypatch.setattr(provider, "_request", lambda *_: PAYLOAD)
    frame = provider.get_minute_bars(
        "600000", datetime(2026, 8, 3, 14, 20), datetime(2026, 8, 3, 14, 35)
    )
    assert pd.api.types.is_numeric_dtype(frame["close"])
