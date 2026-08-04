from __future__ import annotations

from datetime import date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pandas as pd

from quant_system.jobs import market_analysis


def test_live_collection_uses_completion_time_without_advancing_explicit_cutoff(
    monkeypatch,
) -> None:
    timezone = ZoneInfo("Asia/Shanghai")
    started = datetime(2026, 7, 29, 9, 34, tzinfo=timezone)
    completed = started + timedelta(seconds=20)
    observed = started + timedelta(seconds=12)
    universe = pd.DataFrame([{"symbol": "000001", "name": "示例", "list_date": "1991-01-01"}])
    stocks = pd.DataFrame(
        [
            {
                "symbol": "000001",
                "trade_date": "2026-07-29",
                "price": 10.0,
                "pct_change": 0.1,
                "event_time": observed.isoformat(),
                "data_source": "fixture",
            }
        ]
    )
    indices = stocks.assign(symbol="000300")
    monkeypatch.setattr(market_analysis, "_active_universe", lambda *_args: universe)
    monkeypatch.setattr(
        market_analysis,
        "_stock_quotes",
        lambda *_args: (stocks, [{"provider": "fixture", "ok": True}]),
    )
    monkeypatch.setattr(
        market_analysis,
        "_index_quotes",
        lambda *_args: (indices, {"provider": "fixture-index", "ok": True}),
    )
    monkeypatch.setattr(market_analysis, "_sectors", lambda *_args, **_kwargs: pd.DataFrame())
    monkeypatch.setattr(market_analysis, "_history", lambda *_args: pd.DataFrame())
    clock_values = iter((started, completed))
    monkeypatch.setattr(market_analysis, "now", lambda: next(clock_values))
    context = SimpleNamespace()

    live = market_analysis.collect_market_data(context, date(2026, 7, 29), analysis_type="REALTIME")
    replay = market_analysis.collect_market_data(
        context,
        date(2026, 7, 29),
        analysis_type="REALTIME",
        requested_as_of=started,
    )

    assert live.as_of == completed
    assert live.as_of > observed
    assert replay.as_of == started
