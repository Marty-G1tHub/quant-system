from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd

from quant_system.analysis import analyze_eod_market, analyze_realtime_market
from quant_system.analysis.models import AnalysisType, QualityStatus
from quant_system.constants import MarketRegime

TZ = ZoneInfo("Asia/Shanghai")
AS_OF = datetime(2026, 7, 28, 14, 25, tzinfo=TZ)
CORE_INDICES = ["sh000001", "sz399001", "sz399006", "sh000300", "sh000852"]


def _indices(event_time: datetime = AS_OF - timedelta(seconds=30)) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "symbol": CORE_INDICES,
            "name": ["上证指数", "深证成指", "创业板指", "沪深300", "中证1000"],
            "price": [3250.0, 10600.0, 2200.0, 4000.0, 6500.0],
            "prev_close": [3200.0, 10450.0, 2160.0, 3940.0, 6400.0],
            "pct_change": [1.56, 1.44, 1.85, 1.52, 1.56],
            "high": [3260.0, 10650.0, 2210.0, 4010.0, 6520.0],
            "low": [3195.0, 10420.0, 2150.0, 3930.0, 6390.0],
            "source_time": [event_time.isoformat()] * 5,
            "data_source": ["TENCENT"] * 5,
        }
    )


def _stocks(event_time: datetime = AS_OF - timedelta(seconds=30)) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    for index in range(20):
        pct_change = 2.0 if index < 16 else -1.0
        previous = 10.0
        price = previous * (1 + pct_change / 100)
        limit_up = 11.0
        high = price + 0.1
        if index == 0:
            price = limit_up
            pct_change = 10.0
            high = limit_up
        if index == 1:
            high = limit_up
        rows.append(
            {
                "symbol": f"{index + 1:06d}",
                "price": price,
                "prev_close": previous,
                "pct_change": pct_change,
                "high": high,
                "low": previous * 0.99,
                "amount": 100_000_000.0,
                "limit_up": limit_up,
                "limit_down": 9.0,
                "source_time": event_time.isoformat(),
                "data_source": "TENCENT",
            }
        )
    return pd.DataFrame(rows)


def _sectors(trade_date: str = "2026-07-28") -> pd.DataFrame:
    return pd.DataFrame(
        {
            "trade_date": [trade_date] * 4,
            "sector_code": ["A", "B", "C", "D"],
            "sector_name": ["电子", "计算机", "银行", "煤炭"],
            "change_pct": [2.5, 1.5, 0.5, -0.5],
            "up_count": [8, 7, 6, 3],
            "constituent_count": [10, 10, 10, 10],
            "limit_up_count": [2, 1, 0, 0],
            "amount_ratio": [1.5, 1.3, 1.0, 0.8],
            "data_source": ["LOCAL_AGGREGATION"] * 4,
        }
    )


def _history(days: int = 25) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    start = AS_OF.date() - timedelta(days=days + 5)
    dates = pd.bdate_range(start=start, periods=days)
    for index, symbol in enumerate(CORE_INDICES):
        for offset, trade_date in enumerate(dates):
            rows.append(
                {
                    "trade_date": trade_date.date().isoformat(),
                    "symbol": symbol,
                    "close": 2800.0 + index * 500 + offset * 5,
                    "amount": 0.0,
                    "asset_type": "INDEX",
                    "data_source": "BAOSTOCK",
                }
            )
    for index in range(20):
        for trade_date in dates:
            rows.append(
                {
                    "trade_date": trade_date.date().isoformat(),
                    "symbol": f"{index + 1:06d}",
                    "close": 10.0,
                    "amount": 80_000_000.0,
                    "asset_type": "STOCK",
                    "data_source": "BAOSTOCK",
                }
            )
    return pd.DataFrame(rows)


def _config(expected_stock_count: int = 20) -> dict[str, object]:
    return {
        "quality": {
            "expected_stock_count": expected_stock_count,
            "min_stock_coverage": 0.95,
            "max_lag_seconds": 120,
        },
        "thresholds": {"risk_on_score": 68, "neutral_score": 45},
    }


def test_realtime_analysis_is_explainable_and_does_not_mutate_inputs() -> None:
    indices = _indices()
    stocks = _stocks()
    sectors = _sectors()

    result = analyze_realtime_market(indices, stocks, sectors, _history(), _config(), AS_OF)

    assert result.analysis_type == AnalysisType.REALTIME
    assert result.regime == MarketRegime.RISK_ON
    assert result.data_quality.status == QualityStatus.GOOD
    assert result.data_quality.core_index_count == 5
    assert result.data_quality.stock_coverage_ratio == 1.0
    assert result.metrics["market_up_ratio"] == 0.8
    assert result.metrics["market_mean_change_pct"] == 1.8
    assert result.metrics["limit_up_count"] == 1
    assert result.metrics["broken_limit_count"] == 1
    assert result.top_sectors[0].sector_name == "电子"
    assert result.bottom_sectors[0].sector_name == "煤炭"
    assert 0.0 <= result.confidence <= 1.0
    assert len(result.reasons) >= 3
    assert result.allow_strategy_evaluation is True
    assert "__analysis_time" not in indices
    assert "__analysis_time" not in stocks
    assert result.to_dict()["regime"] == "RISK_ON"


def test_one_tick_away_from_limit_is_not_counted_as_closed_limit() -> None:
    stocks = _stocks()
    stocks.loc[0, ["price", "pct_change", "high"]] = [10.99, 9.9, 10.99]
    stocks.loc[19, ["price", "pct_change", "low"]] = [9.01, -9.9, 9.01]

    result = analyze_realtime_market(_indices(), stocks, _sectors(), _history(), _config(), AS_OF)

    assert result.metrics["limit_up_count"] == 0
    assert result.metrics["limit_down_count"] == 0


def test_low_market_coverage_forces_halt() -> None:
    result = analyze_realtime_market(
        _indices(), _stocks().iloc[:18], _sectors(), _history(), _config(), AS_OF
    )

    assert result.regime == MarketRegime.HALT
    assert result.data_quality.status == QualityStatus.HALT
    assert result.data_quality.stock_coverage_ratio == 0.9
    assert result.allow_strategy_evaluation is False
    assert any("覆盖率" in warning for warning in result.warnings)


def test_stale_realtime_quotes_force_halt_during_session() -> None:
    stale_time = AS_OF - timedelta(minutes=5)
    result = analyze_realtime_market(
        _indices(stale_time),
        _stocks(stale_time),
        _sectors(),
        _history(),
        _config(),
        AS_OF,
    )

    assert result.regime == MarketRegime.HALT
    assert result.data_quality.max_lag_seconds == 300.0
    assert any("延迟" in issue for issue in result.data_quality.issues)


def test_future_rows_are_excluded_from_realtime_analysis() -> None:
    future = _stocks(AS_OF + timedelta(minutes=1)).iloc[[0]].copy()
    future["symbol"] = "999999"
    stocks = pd.concat([_stocks(), future], ignore_index=True)

    result = analyze_realtime_market(_indices(), stocks, _sectors(), _history(), _config(), AS_OF)

    assert result.data_quality.dropped_future_rows == 1
    assert result.data_quality.usable_stock_count == 20
    assert any("超过分析截止时间" in warning for warning in result.warnings)


def test_all_sources_empty_force_halt_without_directional_claim() -> None:
    empty = pd.DataFrame()
    result = analyze_realtime_market(empty, empty, empty, None, _config(), AS_OF)

    assert result.regime == MarketRegime.HALT
    assert result.confidence == 0.0
    assert result.data_quality.data_sources == ()
    assert "暂停形成方向性结论" in result.summary


def test_index_breadth_divergence_is_disclosed() -> None:
    stocks = _stocks()
    stocks["pct_change"] = [-1.0] * 15 + [1.0] * 5
    stocks["price"] = 10.0 * (1 + stocks["pct_change"] / 100)
    result = analyze_realtime_market(_indices(), stocks, _sectors(), _history(), _config(), AS_OF)

    assert any("权重拉动背离" in warning for warning in result.warnings)


def test_eod_uses_latest_completed_day_and_excludes_future_day() -> None:
    today = AS_OF.date().isoformat()
    tomorrow = (AS_OF.date() + timedelta(days=1)).isoformat()
    index_today = _indices().drop(columns="source_time").assign(trade_date=today)
    stocks_today = _stocks().drop(columns="source_time").assign(trade_date=today)
    index_future = index_today.assign(trade_date=tomorrow)
    stocks_future = stocks_today.assign(trade_date=tomorrow)

    result = analyze_eod_market(
        pd.concat([index_today, index_future], ignore_index=True),
        pd.concat([stocks_today, stocks_future], ignore_index=True),
        _sectors(),
        _history(),
        _config(),
        AS_OF.replace(hour=16),
    )

    assert result.analysis_type == AnalysisType.EOD
    assert result.trade_date == AS_OF.date()
    assert result.metrics["analysis_trade_date"] == today
    assert result.metrics["eod_future_rows_excluded"] == 25
    assert result.metrics["index_20d_return_pct"] is not None
    assert result.summary.startswith("盘后复盘：")


def test_eod_before_close_cannot_use_current_daily_bar() -> None:
    previous = (AS_OF.date() - timedelta(days=1)).isoformat()
    today = AS_OF.date().isoformat()
    indices = pd.concat(
        [
            _indices().drop(columns="source_time").assign(trade_date=previous),
            _indices().drop(columns="source_time").assign(trade_date=today),
        ],
        ignore_index=True,
    )
    stocks = pd.concat(
        [
            _stocks().drop(columns="source_time").assign(trade_date=previous),
            _stocks().drop(columns="source_time").assign(trade_date=today),
        ],
        ignore_index=True,
    )

    result = analyze_eod_market(
        indices,
        stocks,
        _sectors(previous),
        _history(),
        _config(),
        AS_OF.replace(hour=14),
    )

    assert result.trade_date.isoformat() == previous
    assert result.metrics["analysis_trade_date"] == previous
