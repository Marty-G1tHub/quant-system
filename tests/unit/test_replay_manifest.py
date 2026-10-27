from __future__ import annotations

from datetime import date

import pytest

from quant_system.backtest.replay_manifest import (
    FrozenProviderGuard,
    build_replay_manifest,
    event_stream_hash,
)
from quant_system.exceptions import BacktestCapabilityError, DataProviderError


def test_manifest_hash_is_deterministic() -> None:
    first = build_replay_manifest(
        mode="INTRADAY_REALISTIC",
        start=date(2026, 6, 1),
        end=date(2026, 8, 1),
        universe_version="uv1",
        minute_data_hashes=["b", "a"],
        corporate_action_version="ca1",
        config_hash="cfg",
        schema_version=11,
    )
    second = build_replay_manifest(
        mode="INTRADAY_REALISTIC",
        start=date(2026, 6, 1),
        end=date(2026, 8, 1),
        universe_version="uv1",
        minute_data_hashes=["a", "b"],
        corporate_action_version="ca1",
        config_hash="cfg",
        schema_version=11,
    )
    assert first.replay_manifest_hash == second.replay_manifest_hash
    assert len(first.replay_manifest_hash) == 64


def test_frozen_provider_blocks_network_after_close() -> None:
    manifest = build_replay_manifest(
        mode="INTRADAY_REALISTIC",
        start=date(2026, 6, 1),
        end=date(2026, 8, 1),
        universe_version="uv1",
        minute_data_hashes=["h1"],
        corporate_action_version="ca1",
        config_hash="cfg",
        schema_version=11,
    )
    guard = FrozenProviderGuard(manifest)

    def fetch() -> str:
        return "ok"

    wrapped = guard.guard("akshare.get_daily_bars", fetch)
    assert wrapped() == "ok"
    guard.close_network()
    with pytest.raises(DataProviderError, match="REPLAY_NETWORK_FORBIDDEN"):
        wrapped()


def test_assert_ready_requires_minute_bars() -> None:
    manifest = build_replay_manifest(
        mode="INTRADAY_REALISTIC",
        start=date(2026, 6, 1),
        end=date(2026, 8, 1),
        universe_version="uv1",
        minute_data_hashes=[],
        corporate_action_version="ca1",
        config_hash="cfg",
        schema_version=11,
    )
    guard = FrozenProviderGuard(manifest)
    with pytest.raises(BacktestCapabilityError, match="INTRADAY_CANONICAL_DATA_UNAVAILABLE"):
        guard.assert_ready_for_intraday(0)


def test_event_stream_hash_order_independent_after_sort() -> None:
    events_a = [
        {"event_type": "Fill", "event_time": "2026-08-03T14:35:00+08:00", "client_order_id": "1"},
        {
            "event_type": "OrderSubmitted",
            "event_time": "2026-08-03T14:30:00+08:00",
            "client_order_id": "1",
        },
    ]
    events_b = list(reversed(events_a))
    assert event_stream_hash(events_a) == event_stream_hash(events_b)
