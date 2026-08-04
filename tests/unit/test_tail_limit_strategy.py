from datetime import datetime

import pandas as pd

from quant_system.constants import MarketRegime
from quant_system.settings import load_settings
from quant_system.strategy.tail_limit import TailLimitStrategy


def test_soft_warning_does_not_automatically_block_order() -> None:
    config = {
        "minimum_score": 50,
        "max_candidates": 3,
        "exclude_bse": True,
        "minimum_amount": 100_000_000,
        "near_limit_ratio": 0.985,
        "one_word_max_turnover": 0.5,
        "max_consecutive_limit_ups": 5,
        "minimum_listing_days": 60,
        "weights": {
            "market": 15,
            "trend": 15,
            "price_action": 25,
            "liquidity": 20,
            "sector": 15,
            "quality": 10,
        },
        "position": {
            "per_symbol_target": 0.3,
            "per_symbol_absolute_max": 0.35,
            "neutral_multiplier": 0.5,
        },
    }
    snapshots = pd.DataFrame(
        [
            {
                "symbol": "002879",
                "name": "长缆科技",
                "price": 18.05,
                "prev_close": 16.41,
                "high": 18.05,
                "low": 16.50,
                "amount": 500_000_000,
                "turnover": 10,
                "pct_change": 9.99,
                "is_suspended": 0,
                "event_time": datetime.now().astimezone().isoformat(),
                "data_source": "fixture",
            }
        ]
    )
    features = pd.DataFrame(
        [
            {
                "symbol": "002879",
                "return_20d": 0.2,
                "ma20": 15.0,
                "volatility20": 0.8,
                "max_drawdown20": -0.05,
                "gap": 0.02,
                "listing_trading_days": 100,
                "status": "active",
                "is_st": 0,
            }
        ]
    )
    candidates = TailLimitStrategy(config).select(snapshots, features, MarketRegime.NEUTRAL)
    assert len(candidates) == 1
    assert "波动率过高" in candidates[0].warnings
    assert candidates[0].auto_order_allowed is True


def test_non_finite_critical_price_is_rejected() -> None:
    snapshots = pd.DataFrame(
        [
            {
                "symbol": "600000",
                "name": "浦发银行",
                "price": float("nan"),
                "prev_close": 10.0,
                "high": 11.0,
                "low": 10.0,
                "amount": 500_000_000,
                "turnover": 10.0,
                "is_suspended": 0,
                "event_time": "2026-07-29T14:25:00+08:00",
                "data_source": "fixture",
            }
        ]
    )
    features = pd.DataFrame(
        [
            {
                "symbol": "600000",
                "listing_trading_days": 100,
                "status": "active",
                "is_st": 0,
            }
        ]
    )

    result = TailLimitStrategy(load_settings().strategy).select(
        snapshots,
        features,
        MarketRegime.NEUTRAL,
    )

    assert result == []


def test_missing_source_event_time_is_rejected() -> None:
    snapshots = pd.DataFrame(
        [
            {
                "symbol": "600000",
                "name": "浦发银行",
                "price": 10.95,
                "prev_close": 10.0,
                "high": 11.0,
                "low": 10.0,
                "amount": 500_000_000,
                "turnover": 10.0,
                "is_suspended": 0,
                "event_time": None,
                "data_source": "fixture",
            }
        ]
    )
    features = pd.DataFrame(
        [
            {
                "symbol": "600000",
                "listing_trading_days": 100,
                "status": "active",
                "is_st": 0,
            }
        ]
    )

    result = TailLimitStrategy(load_settings().strategy).select(
        snapshots,
        features,
        MarketRegime.NEUTRAL,
    )

    assert result == []
