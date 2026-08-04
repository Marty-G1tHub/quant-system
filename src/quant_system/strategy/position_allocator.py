from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from enum import StrEnum
from math import floor

from quant_system.constants import LOT_SIZE, MarketRegime


class AllocationMode(StrEnum):
    RANK_PRIORITY = "RANK_PRIORITY"
    EQUAL_SCALE = "EQUAL_SCALE"


@dataclass(frozen=True)
class AllocationCandidate:
    symbol: str
    score: float
    price: float


@dataclass(frozen=True)
class AllocationAccount:
    equity: float
    cash: float
    market_value: float
    position_count: int
    daily_new_exposure_value: float = 0.0
    symbol_market_values: Mapping[str, float] | None = None


@dataclass(frozen=True)
class AllocationLimits:
    max_holdings: int
    per_symbol_target: float
    per_symbol_absolute_max: float
    max_total_exposure: float
    min_cash_ratio: float
    max_new_exposure_ratio: float
    neutral_multiplier: float
    risk_off_multiplier: float
    minimum_order_value: float = 0.0


@dataclass(frozen=True)
class AllocationDecision:
    symbol: str
    score: float
    requested_weight: float
    risk_scaled_weight: float
    cash_scaled_weight: float
    rounded_weight: float
    rounded_quantity: int
    allocated_value: float
    unallocated_cash: float
    reason_codes: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        value = asdict(self)
        value["reason_codes"] = list(self.reason_codes)
        return value


class PositionAllocator:
    """Allocate a shared daily entry budget without broker or database side effects."""

    @staticmethod
    def allocate(
        candidates: Sequence[AllocationCandidate],
        account: AllocationAccount,
        limits: AllocationLimits,
        regime: MarketRegime,
        *,
        mode: AllocationMode = AllocationMode.RANK_PRIORITY,
        block_new_entries: bool = False,
    ) -> list[AllocationDecision]:
        ordered = sorted(candidates, key=lambda item: (-item.score, item.symbol))
        if not ordered:
            return []
        if account.equity <= 0:
            return _blocked(ordered, "INVALID_ACCOUNT_EQUITY")
        if block_new_entries:
            return _blocked(ordered, "NEW_ENTRIES_BLOCKED")
        if regime in {MarketRegime.RISK_OFF, MarketRegime.HALT}:
            return _blocked(ordered, f"MARKET_REGIME_{regime.value}")

        multiplier = limits.neutral_multiplier if regime == MarketRegime.NEUTRAL else 1.0
        requested_weight = limits.per_symbol_target
        scaled_weight = min(
            requested_weight * multiplier,
            limits.per_symbol_absolute_max,
        )
        remaining_slots = max(0, limits.max_holdings - account.position_count)
        eligible = ordered[:remaining_slots]
        excluded = ordered[remaining_slots:]
        minimum_cash = account.equity * limits.min_cash_ratio
        cash_budget = max(0.0, account.cash - minimum_cash)
        new_budget = max(
            0.0,
            account.equity * limits.max_new_exposure_ratio - account.daily_new_exposure_value,
        )
        total_budget = max(
            0.0,
            account.equity * limits.max_total_exposure - account.market_value,
        )
        remaining_budget = min(cash_budget, new_budget, total_budget)
        initial_budget = remaining_budget
        values = account.symbol_market_values or {}
        decisions: list[AllocationDecision] = []

        equal_target = (
            min(account.equity * scaled_weight, initial_budget / len(eligible))
            if mode == AllocationMode.EQUAL_SCALE and eligible
            else None
        )
        for candidate in eligible:
            reasons: list[str] = []
            if candidate.price <= 0:
                decisions.append(
                    _decision(
                        candidate,
                        requested_weight,
                        scaled_weight,
                        0.0,
                        0,
                        account.equity,
                        remaining_budget,
                        ("INVALID_PRICE",),
                    )
                )
                continue
            symbol_room = max(
                0.0,
                account.equity * limits.per_symbol_absolute_max
                - float(values.get(candidate.symbol, 0.0)),
            )
            target_value = (
                equal_target if equal_target is not None else account.equity * scaled_weight
            )
            constrained_value = min(target_value, symbol_room, remaining_budget)
            if constrained_value + 1e-9 < target_value:
                reasons.append("PORTFOLIO_BUDGET_SCALED")
            quantity = floor(constrained_value / candidate.price / LOT_SIZE) * LOT_SIZE
            allocated_value = quantity * candidate.price
            if quantity <= 0 or allocated_value + 1e-9 < limits.minimum_order_value:
                quantity = 0
                allocated_value = 0.0
                reasons.append("BELOW_MINIMUM_ORDER")
            elif allocated_value + candidate.price * LOT_SIZE <= constrained_value + 1e-9:
                raise AssertionError("整手取整计算错误")
            if quantity > 0 and allocated_value + 1e-9 < constrained_value:
                reasons.append("LOT_ROUNDED_DOWN")
            remaining_budget = max(0.0, remaining_budget - allocated_value)
            decisions.append(
                _decision(
                    candidate,
                    requested_weight,
                    scaled_weight,
                    constrained_value / account.equity,
                    quantity,
                    account.equity,
                    remaining_budget,
                    tuple(reasons or ["ALLOCATED"]),
                )
            )

        decisions.extend(
            _decision(
                candidate,
                requested_weight,
                scaled_weight,
                0.0,
                0,
                account.equity,
                remaining_budget,
                ("MAX_HOLDINGS_REACHED",),
            )
            for candidate in excluded
        )
        return decisions


def _decision(
    candidate: AllocationCandidate,
    requested_weight: float,
    risk_scaled_weight: float,
    cash_scaled_weight: float,
    quantity: int,
    equity: float,
    unallocated_cash: float,
    reason_codes: tuple[str, ...],
) -> AllocationDecision:
    value = quantity * max(0.0, candidate.price)
    return AllocationDecision(
        symbol=candidate.symbol,
        score=candidate.score,
        requested_weight=requested_weight,
        risk_scaled_weight=risk_scaled_weight,
        cash_scaled_weight=cash_scaled_weight,
        rounded_weight=value / equity if equity > 0 else 0.0,
        rounded_quantity=quantity,
        allocated_value=value,
        unallocated_cash=unallocated_cash,
        reason_codes=reason_codes,
    )


def _blocked(
    candidates: Sequence[AllocationCandidate], reason_code: str
) -> list[AllocationDecision]:
    return [
        _decision(candidate, 0.0, 0.0, 0.0, 0, 0.0, 0.0, (reason_code,)) for candidate in candidates
    ]
