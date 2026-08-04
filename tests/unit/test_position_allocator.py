from __future__ import annotations

import pytest

from quant_system.constants import MarketRegime
from quant_system.strategy.position_allocator import (
    AllocationAccount,
    AllocationCandidate,
    AllocationLimits,
    AllocationMode,
    PositionAllocator,
)


def _candidates() -> list[AllocationCandidate]:
    return [
        AllocationCandidate("600001", 90.0, 10.0),
        AllocationCandidate("600002", 80.0, 10.0),
        AllocationCandidate("600003", 70.0, 10.0),
    ]


def _account(**overrides: float | int) -> AllocationAccount:
    values: dict[str, float | int] = {
        "equity": 1_000_000.0,
        "cash": 1_000_000.0,
        "market_value": 0.0,
        "position_count": 0,
    }
    values.update(overrides)
    return AllocationAccount(**values)  # type: ignore[arg-type]


def _limits() -> AllocationLimits:
    return AllocationLimits(
        max_holdings=3,
        per_symbol_target=0.30,
        per_symbol_absolute_max=0.35,
        max_total_exposure=0.90,
        min_cash_ratio=0.10,
        max_new_exposure_ratio=0.60,
        neutral_multiplier=0.50,
        risk_off_multiplier=0.0,
        minimum_order_value=2_000.0,
    )


def test_rank_priority_caps_daily_new_exposure_at_sixty_percent() -> None:
    decisions = PositionAllocator.allocate(
        _candidates(), _account(), _limits(), MarketRegime.RISK_ON
    )

    assert [item.rounded_quantity for item in decisions] == [30_000, 30_000, 0]
    assert sum(item.allocated_value for item in decisions) == pytest.approx(600_000.0)
    assert "PORTFOLIO_BUDGET_SCALED" in decisions[2].reason_codes


def test_equal_scale_distributes_shared_budget_across_three_candidates() -> None:
    decisions = PositionAllocator.allocate(
        _candidates(),
        _account(),
        _limits(),
        MarketRegime.RISK_ON,
        mode=AllocationMode.EQUAL_SCALE,
    )

    assert [item.rounded_quantity for item in decisions] == [20_000, 20_000, 20_000]
    assert sum(item.allocated_value for item in decisions) == pytest.approx(600_000.0)


def test_neutral_market_halves_each_target() -> None:
    decisions = PositionAllocator.allocate(
        _candidates(), _account(), _limits(), MarketRegime.NEUTRAL
    )

    assert [item.rounded_quantity for item in decisions] == [15_000, 15_000, 15_000]
    assert sum(item.allocated_value for item in decisions) == pytest.approx(450_000.0)


@pytest.mark.parametrize("regime", [MarketRegime.RISK_OFF, MarketRegime.HALT])
def test_risk_off_and_halt_allocate_nothing(regime: MarketRegime) -> None:
    decisions = PositionAllocator.allocate(_candidates(), _account(), _limits(), regime)

    assert all(item.rounded_quantity == 0 for item in decisions)
    assert all(f"MARKET_REGIME_{regime.value}" in item.reason_codes for item in decisions)


def test_cash_reserve_and_lot_rounding_are_enforced() -> None:
    candidates = [AllocationCandidate("600001", 90.0, 10.03)]
    decisions = PositionAllocator.allocate(
        candidates,
        _account(cash=150_000.0),
        _limits(),
        MarketRegime.RISK_ON,
    )

    assert decisions[0].rounded_quantity == 4_900
    assert decisions[0].allocated_value == pytest.approx(49_147.0)
    assert decisions[0].unallocated_cash == pytest.approx(853.0)
    assert "LOT_ROUNDED_DOWN" in decisions[0].reason_codes
