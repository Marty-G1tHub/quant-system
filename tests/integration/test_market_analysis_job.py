from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from quant_system.database import Database
from quant_system.jobs import market_analysis
from quant_system.jobs.market_analysis import CollectedMarketData
from quant_system.settings import load_settings


class _Notifier:
    def notify(self, *_args, **_kwargs) -> None:
        return None


def _context(tmp_path: Path):
    settings = load_settings().model_copy(deep=True)
    settings.app.paths.reports = tmp_path / "reports"
    settings.app.paths.runtime = tmp_path / "runtime"
    database = Database(tmp_path / "market-job.db")
    database.initialize(Path(__file__).parents[2] / "migrations")
    return SimpleNamespace(settings=settings, database=database, notifier=_Notifier())


def _collected(as_of: datetime) -> CollectedMarketData:
    trade_date = as_of.date()
    stocks = pd.DataFrame(
        {
            "symbol": [f"60{value:04d}" for value in range(10)],
            "event_time": [as_of.isoformat()] * 10,
            "trade_date": [trade_date] * 10,
            "name": [f"股票{value}" for value in range(10)],
            "price": [10.0 + value / 10 for value in range(10)],
            "prev_close": [10.0] * 10,
            "open": [10.0] * 10,
            "high": [10.5] * 10,
            "low": [9.9] * 10,
            "volume": [100_000.0] * 10,
            "amount": [10_000_000.0] * 10,
            "turnover": [2.0] * 10,
            "pct_change": [1.0] * 7 + [-1.0] * 3,
            "volume_ratio": [1.2] * 10,
            "limit_up": [11.0] * 10,
            "limit_down": [9.0] * 10,
            "is_suspended": [0] * 10,
            "quote_coverage": [1.0] * 10,
            "data_source": ["fixture"] * 10,
            "fetched_at": [as_of.isoformat()] * 10,
        }
    )
    index_symbols = ["000001", "399001", "399006", "000300", "000852"]
    indices = pd.DataFrame(
        {
            "symbol": index_symbols,
            "market_code": ["sh000001", "sz399001", "sz399006", "sh000300", "sh000852"],
            "name": ["上证指数", "深证成指", "创业板指", "沪深300", "中证1000"],
            "event_time": [as_of.isoformat()] * 5,
            "trade_date": [trade_date] * 5,
            "price": [3000.0] * 5,
            "prev_close": [2970.0] * 5,
            "open": [2980.0] * 5,
            "high": [3010.0] * 5,
            "low": [2960.0] * 5,
            "amount": [100_000_000_000.0] * 5,
            "pct_change": [1.01] * 5,
            "data_source": ["fixture"] * 5,
            "fetched_at": [as_of.isoformat()] * 5,
        }
    )
    sectors = pd.DataFrame(
        {
            "sector_code": ["I1", "I2"],
            "sector_name": ["行业一", "行业二"],
            "sector_type": ["industry", "industry"],
            "change_pct": [1.5, -0.5],
            "up_count": [8, 3],
            "down_count": [2, 7],
            "flat_count": [0, 0],
            "limit_up_count": [1, 0],
            "constituent_count": [10, 10],
            "quote_coverage": [1.0, 1.0],
            "total_amount": [80_000_000.0, 60_000_000.0],
            "event_time": [as_of.isoformat()] * 2,
            "trade_date": [trade_date] * 2,
            "data_source": ["fixture"] * 2,
            "fetched_at": [as_of.isoformat()] * 2,
        }
    )
    history_rows = []
    for offset in range(25, 0, -1):
        history_date = trade_date - timedelta(days=offset)
        for symbol in index_symbols:
            history_rows.append(
                {
                    "symbol": symbol,
                    "trade_date": history_date,
                    "close": 2800.0 + offset,
                    "amount": None,
                    "asset_type": "INDEX",
                }
            )
        history_rows.append(
            {
                "symbol": "MARKET_TOTAL",
                "trade_date": history_date,
                "close": None,
                "amount": 900_000_000_000.0,
                "asset_type": "STOCK",
            }
        )
    return CollectedMarketData(
        trade_date=trade_date,
        as_of=as_of,
        market_session="AFTERNOON",
        universe_count=10,
        stocks=stocks,
        indices=indices,
        sectors=sectors,
        history=pd.DataFrame(history_rows),
        source_status=({"provider": "fixture", "ok": True},),
    )


def test_realtime_job_persists_idempotently(tmp_path: Path, monkeypatch) -> None:
    context = _context(tmp_path)
    as_of = datetime(2026, 7, 28, 14, 25, tzinfo=ZoneInfo("Asia/Shanghai"))
    collected = _collected(as_of)
    monkeypatch.setattr(market_analysis, "collect_market_data", lambda *_args, **_kwargs: collected)

    first = market_analysis.run_market_realtime(context, as_of)
    second = market_analysis.run_market_realtime(context, as_of)

    assert first["quality"] == second["quality"] == "GOOD"
    assert context.database.fetch_one("SELECT COUNT(*) AS n FROM market_intraday_snapshots") == {
        "n": 1
    }
    assert context.database.fetch_one("SELECT COUNT(*) AS n FROM market_analysis_results") == {
        "n": 1
    }
    assert context.database.fetch_one("SELECT COUNT(*) AS n FROM sector_rotation_snapshots") == {
        "n": 2
    }
    snapshot = context.database.fetch_one(
        "SELECT amount_change_pct FROM market_intraday_snapshots LIMIT 1"
    )
    analysis = context.database.fetch_one(
        "SELECT metrics_json FROM market_analysis_results LIMIT 1"
    )
    assert snapshot and analysis
    expected_ratio = json.loads(analysis["metrics_json"])["projected_amount_to_5d_ratio"]
    assert expected_ratio is not None
    assert snapshot["amount_change_pct"] == pytest.approx((expected_ratio - 1.0) * 100.0)


def test_eod_job_generates_report_and_upserts_summary(tmp_path: Path, monkeypatch) -> None:
    context = _context(tmp_path)
    target = date(2026, 7, 28)
    collected = _collected(datetime(2026, 7, 28, 15, 0, tzinfo=ZoneInfo("Asia/Shanghai")))
    monkeypatch.setattr(market_analysis, "collect_market_data", lambda *_args, **_kwargs: collected)

    first = market_analysis.run_market_eod(context, target)
    second = market_analysis.run_market_eod(context, target)

    assert first["quality"] == second["quality"] == "GOOD"
    assert Path(first["report"]).exists()
    assert (tmp_path / "reports" / target.isoformat() / "market_review.json").exists()
    assert (tmp_path / "reports" / target.isoformat() / "market_intraday.csv").exists()
    assert context.database.fetch_one("SELECT COUNT(*) AS n FROM market_daily_summaries") == {
        "n": 1
    }
    assert first["daily_bars"] == second["daily_bars"] == 10
    assert first["daily_bars_rejected"] == second["daily_bars_rejected"] == 0
    assert first["index_bars"] == second["index_bars"] == 5
    assert context.database.fetch_one("SELECT COUNT(*) AS n FROM daily_bars") == {"n": 10}
    assert context.database.fetch_one("SELECT COUNT(*) AS n FROM index_bars") == {"n": 5}
    daily_bar = context.database.fetch_one(
        "SELECT close,raw_price,adjustment,data_source FROM daily_bars WHERE symbol=?",
        ("600000",),
    )
    assert daily_bar == {
        "close": 10.0,
        "raw_price": 1,
        "adjustment": "raw",
        "data_source": "fixture",
    }
    row = context.database.fetch_one(
        "SELECT is_complete,report_path FROM market_daily_summaries WHERE trade_date=?",
        (target.isoformat(),),
    )
    assert row and row["is_complete"] == 1 and Path(row["report_path"]).exists()
    payload = json.loads(
        (tmp_path / "reports" / target.isoformat() / "market_review.json").read_text(
            encoding="utf-8"
        )
    )
    assert payload["summary"]["report_path"] == row["report_path"]


def test_price_limit_enrichment_recomputes_invalid_source_limits_and_uses_quote_name() -> None:
    target = date(2026, 7, 29)
    quotes = pd.DataFrame(
        {
            "symbol": ["000001", "688825"],
            "name": ["ST测试", "C长鑫"],
            "price": [10.5, 136.01],
            "prev_close": [10.0, 99.0],
            "high": [10.5, 138.0],
            "limit_up": [-1.0, -1.0],
            "limit_down": [-1.0, -1.0],
        }
    )
    universe = pd.DataFrame(
        {
            "symbol": ["000001", "688825"],
            "name": ["测试股份", "长鑫科技"],
            "list_date": [date(1998, 2, 25), target],
            "listing_trading_days": [6000, 1],
        }
    )

    enriched = market_analysis._enrich_price_limits(quotes, universe, target)

    st_row = enriched.loc[enriched["symbol"] == "000001"].iloc[0]
    # 2026-07-06 起主板 ST 涨跌幅为 10%（此前 5%）；测试日 2026-07-29 已在新规之后
    assert st_row["limit_up"] == pytest.approx(11.0)
    assert st_row["limit_down"] == pytest.approx(9.0)
    assert bool(st_row["is_limit_up"])
    new_stock = enriched.loc[enriched["symbol"] == "688825"].iloc[0]
    assert pd.isna(new_stock["limit_up"])
    assert pd.isna(new_stock["limit_down"])
    assert not bool(new_stock["is_limit_up"])
    assert not bool(new_stock["is_limit_down"])
