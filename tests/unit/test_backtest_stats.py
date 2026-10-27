from __future__ import annotations

import math

import numpy as np
import pytest

from quant_system.backtest.stats import (
    deflated_sharpe_ratio,
    expected_max_sharpe,
    minimum_track_record_length,
    probabilistic_sharpe_ratio,
    sample_size_warnings,
    wilson_interval,
)


def test_wilson_interval_known_values_and_small_sample_width() -> None:
    low, high = wilson_interval(8, 10)
    assert low == pytest.approx(0.490, abs=0.005)
    assert high == pytest.approx(0.943, abs=0.005)
    # 同样 80% 胜率，样本越大区间越窄
    wide = wilson_interval(8, 10)
    narrow = wilson_interval(800, 1000)
    assert (narrow[1] - narrow[0]) < (wide[1] - wide[0]) / 5
    assert wilson_interval(0, 0) == (0.0, 1.0)
    with pytest.raises(ValueError):
        wilson_interval(11, 10)


def test_psr_is_half_for_zero_mean_and_high_for_strong_edge() -> None:
    rng = np.random.default_rng(7)
    noise = rng.normal(0.0, 0.01, 500)
    noise = noise - noise.mean()
    assert probabilistic_sharpe_ratio(noise) == pytest.approx(0.5, abs=1e-6)
    strong = rng.normal(0.002, 0.01, 500)
    assert probabilistic_sharpe_ratio(strong) > 0.99
    assert math.isnan(probabilistic_sharpe_ratio([0.01, 0.02]))
    assert math.isnan(probabilistic_sharpe_ratio([0.01] * 10))


def test_dsr_penalises_more_trials() -> None:
    rng = np.random.default_rng(11)
    returns = rng.normal(0.001, 0.01, 250)
    single = deflated_sharpe_ratio(returns, trials=1, sharpe_variance_across_trials=0.01)
    many = deflated_sharpe_ratio(returns, trials=100, sharpe_variance_across_trials=0.01)
    assert many < single
    assert expected_max_sharpe(1, 0.01) == 0.0
    assert expected_max_sharpe(100, 0.01) > expected_max_sharpe(10, 0.01) > 0


def test_minimum_track_record_length_decreases_with_stronger_edge() -> None:
    rng = np.random.default_rng(3)
    weak = rng.normal(0.0005, 0.01, 1000)
    strong = rng.normal(0.003, 0.01, 1000)
    assert minimum_track_record_length(strong) < minimum_track_record_length(weak)
    assert minimum_track_record_length(-np.abs(weak)) == math.inf


def test_sample_size_warnings_are_in_chinese_and_only_when_needed() -> None:
    warnings = sample_size_warnings(trade_count=5, trading_days=30)
    assert len(warnings) == 2
    assert "仅 5 笔交易" in warnings[0]
    assert sample_size_warnings(trade_count=60, trading_days=500) == []
