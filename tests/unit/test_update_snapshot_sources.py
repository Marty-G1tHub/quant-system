from __future__ import annotations

from datetime import date, datetime
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from quant_system.exceptions import DataProviderError
from quant_system.jobs import tasks
from quant_system.jobs.tasks import update_snapshot


@pytest.fixture(autouse=True)
def _fixed_observation_time(monkeypatch: pytest.MonkeyPatch) -> None:
    observed = datetime(2026, 7, 29, 14, 25, tzinfo=ZoneInfo("Asia/Shanghai"))
    monkeypatch.setattr(tasks, "now", lambda: observed)


def _frame(source: str) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "symbol": ["000001", "600000"],
            "event_time": ["2026-07-29T14:20:00+08:00"] * 2,
            "trade_date": ["2026-07-29"] * 2,
            "name": ["平安银行", "浦发银行"],
            "price": [11.2, 9.19],
            "prev_close": [11.1, 9.05],
            "open": [11.1, 9.12],
            "high": [11.2, 9.21],
            "low": [11.0, 9.04],
            "volume": [1000, 2000],
            "amount": [11200.0, 18380.0],
            "turnover": [0.5, 0.3],
            "pct_change": [0.9, 1.55],
            "volume_ratio": [1.0, 1.2],
            "limit_up": [12.21, 9.96],
            "limit_down": [9.99, 8.15],
            "is_suspended": [0, 0],
            "data_source": [source] * 2,
            "fetched_at": ["2026-07-29T14:20:01+08:00"] * 2,
        }
    )


class _Database:
    def __init__(self) -> None:
        self.quality_events = 0

    def fetch_all(self, _sql: str, _parameters: tuple[Any, ...] = ()) -> list[dict[str, str]]:
        return [{"symbol": "000001"}, {"symbol": "600000"}]

    def executemany(self, _sql: str, rows: list[tuple[Any, ...]]) -> int:
        return len(rows)

    def execute(self, _sql: str, _parameters: tuple[Any, ...]) -> int:
        self.quality_events += 1
        return 1


class _Providers:
    def __init__(self, fail_tencent: bool = False) -> None:
        self.fail_tencent = fail_tencent
        self.calls: list[tuple[str, list[str] | None]] = []

    def call(self, method: str, symbols: list[str] | None = None, **_kwargs: Any) -> pd.DataFrame:
        self.calls.append((method, symbols))
        if method == "get_market_snapshot":
            if self.fail_tencent:
                raise DataProviderError("腾讯不可用")
            return _frame("tencent")
        return _frame("akshare")


def _context(fail_tencent: bool = False) -> SimpleNamespace:
    return SimpleNamespace(
        database=_Database(),
        providers=_Providers(fail_tencent),
        settings=SimpleNamespace(
            data={
                "market_snapshot_timeout_seconds": 120,
                "candidate_snapshot_provider_order": ["tencent", "akshare"],
            },
            market=SimpleNamespace(minimum_stock_coverage=0.95),
        ),
    )


def test_full_snapshot_prefers_source_timestamped_tencent() -> None:
    context = _context()

    result = update_snapshot(context, limit_pool_date=date(2026, 7, 29), include_limit_pool=False)

    assert context.providers.calls[0][0] == "get_market_snapshot"
    assert result["snapshot_source"] == "tencent"
    assert result["snapshot_coverage"] == 1.0
    assert context.database.quality_events == 0


def test_full_snapshot_falls_back_to_akshare_with_audit_event() -> None:
    context = _context(fail_tencent=True)

    result = update_snapshot(context, limit_pool_date=date(2026, 7, 29), include_limit_pool=False)

    assert [call[0] for call in context.providers.calls] == [
        "get_market_snapshot",
        "get_intraday_snapshot",
    ]
    assert result["snapshot_source"] == "akshare"
    assert context.database.quality_events == 1


def test_full_snapshot_rejects_previous_trade_date_as_current() -> None:
    context = _context()
    original_call = context.providers.call

    def stale_tencent(method: str, symbols: list[str] | None = None, **kwargs: Any) -> pd.DataFrame:
        frame = original_call(method, symbols, **kwargs)
        if method == "get_market_snapshot":
            frame["trade_date"] = "2026-07-28"
        return frame

    context.providers.call = stale_tencent

    result = update_snapshot(context, limit_pool_date=date(2026, 7, 29), include_limit_pool=False)

    assert result["snapshot_source"] == "akshare"
    assert context.database.quality_events == 1


def test_candidate_snapshot_falls_back_when_primary_date_is_stale() -> None:
    context = _context()

    def candidate_call(
        method: str,
        _symbols: list[str] | None = None,
        **kwargs: Any,
    ) -> pd.DataFrame:
        assert method == "get_intraday_snapshot"
        provider = kwargs["provider_names"][0]
        frame = _frame(provider)
        if provider == "tencent":
            frame["trade_date"] = "2026-07-28"
        return frame

    context.providers.call = candidate_call

    result = update_snapshot(
        context,
        ["000001", "600000"],
        limit_pool_date=date(2026, 7, 29),
        include_limit_pool=False,
    )

    assert result["snapshot_source"] == "akshare"
    assert context.database.quality_events == 1


def test_snapshot_with_future_source_time_is_rejected_and_falls_back() -> None:
    context = _context()
    original_call = context.providers.call

    def future_tencent(
        method: str,
        symbols: list[str] | None = None,
        **kwargs: Any,
    ) -> pd.DataFrame:
        frame = original_call(method, symbols, **kwargs)
        if method == "get_market_snapshot":
            frame["event_time"] = "2026-07-29T14:26:00+08:00"
        return frame

    context.providers.call = future_tencent

    result = update_snapshot(
        context,
        limit_pool_date=date(2026, 7, 29),
        include_limit_pool=False,
    )

    assert result["snapshot_source"] == "akshare"
    assert context.database.quality_events == 1
