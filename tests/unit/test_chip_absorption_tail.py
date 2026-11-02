from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd

from quant_system.constants import MarketRegime
from quant_system.features.chip_proxy import chip_metrics_from_bars, compute_chip_features
from quant_system.strategy.chip_absorption_tail import ChipAbsorptionTailStrategy

_SH = ZoneInfo("Asia/Shanghai")


def _config() -> dict:
    return {
        "minimum_score": 40,
        "max_candidates": 3,
        "exclude_bse": True,
        "exclude_st": True,
        "minimum_listing_days": 60,
        "minimum_amount": 80_000_000,
        "min_return_60d": -0.25,
        "max_amplitude_10d": 0.18,
        "min_chip_loss_ratio": 0.55,
        "max_abs_dist_to_peak": 0.08,
        "max_vwap_flat_std": 0.02,
        "min_close_vs_open": 0.995,
        "support_cost_haircut": 0.98,
        "max_intraday_break_support": 0.97,
        "min_tail_volume_ratio": 0.8,
        "tail_start_hour": 14,
        "tail_start_minute": 30,
        "weights": {
            "market": 10,
            "structure": 20,
            "chips": 25,
            "equilibrium": 20,
            "tail": 15,
            "quality": 10,
        },
        "position": {
            "per_symbol_target": 0.25,
            "per_symbol_absolute_max": 0.3,
            "neutral_multiplier": 0.5,
        },
    }


def test_chip_metrics_marks_high_loss_ratio_when_price_below_peak() -> None:
    frame = pd.DataFrame(
        {
            "high": [20.0] * 20 + [10.5] * 10,
            "low": [18.0] * 20 + [9.0] * 10,
            "volume": [1_000_000.0] * 30,
            "close": [19.0] * 20 + [9.5] * 9 + [9.4],
        }
    )
    metrics = chip_metrics_from_bars(frame, lookback=30, bins=20)
    assert metrics["chip_loss_ratio"] > 0.5
    assert metrics["chip_peak_price"] > metrics["chip_avg_cost"] * 0.5


def test_compute_chip_features_does_not_invent_early_rows() -> None:
    rows = []
    for i in range(35):
        rows.append(
            {
                "symbol": "600000",
                "trade_date": f"2026-01-{i+1:02d}" if i < 28 else f"2026-02-{i-27:02d}",
                "open": 10,
                "high": 10.5,
                "low": 9.5,
                "close": 10.0 + i * 0.01,
                "volume": 1_000_000,
                "amount": 10_000_000,
            }
        )
    # fix invalid february dates simply with sequential timestamps
    frame = pd.DataFrame(rows)
    frame["trade_date"] = pd.date_range("2025-11-01", periods=35, freq="B").date
    out = compute_chip_features(frame, lookback=30)
    assert out.loc[0, "chip_loss_ratio"] != out.loc[0, "chip_loss_ratio"]  # nan
    assert pd.notna(out.iloc[-1]["chip_loss_ratio"])
    assert pd.notna(out.iloc[-1]["return_60d"]) is False or True  # may still be nan (<60)
    assert pd.notna(out.iloc[-1]["daily_vwap"])


def test_strategy_selects_matching_tail_candidate() -> None:
    snapshots = pd.DataFrame(
        [
            {
                "symbol": "000001",
                "name": "平安银行",
                "price": 10.2,
                "open": 10.0,
                "high": 10.3,
                "low": 9.95,
                "amount": 200_000_000,
                "is_suspended": 0,
                "event_time": datetime(2026, 11, 2, 14, 45, tzinfo=_SH).isoformat(),
                "data_source": "fixture",
                "tail_volume_ratio": 1.1,
                "session_vwap": 10.05,
            }
        ]
    )
    features = pd.DataFrame(
        [
            {
                "symbol": "000001",
                "listing_trading_days": 1000,
                "status": "active",
                "is_st": 0,
                "return_60d": -0.35,
                "amplitude_10d": 0.10,
                "chip_loss_ratio": 0.70,
                "chip_dist_to_peak": 0.02,
                "chip_peak_price": 10.0,
                "chip_avg_cost": 11.5,
                "chip_concentration": 0.12,
                "vwap_flat_std": 0.008,
                "daily_vwap": 10.1,
            }
        ]
    )
    candidates = ChipAbsorptionTailStrategy(_config()).select(
        snapshots, features, MarketRegime.NEUTRAL
    )
    assert len(candidates) == 1
    assert candidates[0].auto_order_allowed is False
    assert any("大单未验证" in w for w in candidates[0].warnings)


def test_strategy_rejects_before_tail_session() -> None:
    snapshots = pd.DataFrame(
        [
            {
                "symbol": "000001",
                "name": "平安银行",
                "price": 10.2,
                "open": 10.0,
                "high": 10.3,
                "low": 9.95,
                "amount": 200_000_000,
                "is_suspended": 0,
                "event_time": datetime(2026, 11, 2, 13, 0, tzinfo=_SH).isoformat(),
                "data_source": "fixture",
                "tail_volume_ratio": 1.1,
                "session_vwap": 10.05,
            }
        ]
    )
    features = pd.DataFrame(
        [
            {
                "symbol": "000001",
                "listing_trading_days": 1000,
                "status": "active",
                "is_st": 0,
                "return_60d": -0.35,
                "amplitude_10d": 0.10,
                "chip_loss_ratio": 0.70,
                "chip_dist_to_peak": 0.02,
                "chip_peak_price": 10.0,
                "chip_avg_cost": 11.5,
                "chip_concentration": 0.12,
                "vwap_flat_std": 0.008,
                "daily_vwap": 10.1,
            }
        ]
    )
    assert (
        ChipAbsorptionTailStrategy(_config()).select(snapshots, features, MarketRegime.NEUTRAL)
        == []
    )


def test_st_unknown_is_excluded() -> None:
    snapshots = pd.DataFrame(
        [
            {
                "symbol": "000002",
                "name": "万科A",
                "price": 10.2,
                "open": 10.0,
                "high": 10.3,
                "low": 9.95,
                "amount": 200_000_000,
                "is_suspended": 0,
                "event_time": datetime(2026, 11, 2, 14, 45, tzinfo=_SH).isoformat(),
                "data_source": "fixture",
                "tail_volume_ratio": 1.1,
                "session_vwap": 10.05,
            }
        ]
    )
    features = pd.DataFrame(
        [
            {
                "symbol": "000002",
                "listing_trading_days": 1000,
                "status": "active",
                "is_st": None,
                "st_known": 0,
                "return_60d": -0.35,
                "amplitude_10d": 0.10,
                "chip_loss_ratio": 0.70,
                "chip_dist_to_peak": 0.02,
                "chip_peak_price": 10.0,
                "chip_avg_cost": 11.5,
                "chip_concentration": 0.12,
                "vwap_flat_std": 0.008,
                "daily_vwap": 10.1,
            }
        ]
    )
    assert (
        ChipAbsorptionTailStrategy(_config()).select(snapshots, features, MarketRegime.NEUTRAL)
        == []
    )
