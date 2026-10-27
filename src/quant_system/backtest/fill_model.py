from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from enum import StrEnum

from quant_system.constants import LOT_SIZE, Side
from quant_system.data.market_point import MarketDataPoint, ValidationResult, ValidationStatus


class FillStatus(StrEnum):
    UNFILLED = "UNFILLED"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    DATA_BLOCKED = "DATA_BLOCKED"


@dataclass(frozen=True)
class ReplayOrder:
    client_order_id: str
    symbol: str
    side: Side
    quantity: int
    limit_price: float
    submitted_at: datetime
    already_filled: int = 0

    @property
    def remaining_quantity(self) -> int:
        return max(0, self.quantity - self.already_filled)


@dataclass(frozen=True)
class FillResult:
    status: FillStatus
    filled_quantity: int
    fill_price: float | None
    reason_code: str
    slippage: float
    market_data_hash: str


@dataclass(frozen=True)
class ConservativeFillModel:
    participation_rate: float = 0.05
    slippage_rate: float = 0.0005
    limit_queue_participation_multiplier: float = 0.10

    def evaluate(
        self,
        order: ReplayOrder,
        point: MarketDataPoint,
        validation: ValidationResult,
    ) -> FillResult:
        """Conservatively match a limit order against one observable bar."""

        market_hash = point.market_data_hash
        if not validation.valid:
            return FillResult(
                FillStatus.DATA_BLOCKED,
                0,
                None,
                validation.reason_codes[0] if validation.reason_codes else "DATA_INVALID",
                0.0,
                market_hash,
            )
        if order.symbol != point.symbol:
            return FillResult(FillStatus.DATA_BLOCKED, 0, None, "SYMBOL_MISMATCH", 0.0, market_hash)
        # event_time is bar end; bars ending at or before submit are not yet usable.
        if point.event_time <= order.submitted_at:
            return FillResult(
                FillStatus.UNFILLED,
                0,
                None,
                "BAR_NOT_AVAILABLE_AT_SUBMIT",
                0.0,
                market_hash,
            )
        if order.quantity <= 0 or order.quantity % LOT_SIZE:
            return FillResult(
                FillStatus.DATA_BLOCKED, 0, None, "INVALID_ORDER_LOT", 0.0, market_hash
            )
        if order.remaining_quantity <= 0:
            return FillResult(FillStatus.FILLED, 0, None, "ALREADY_FILLED", 0.0, market_hash)
        if point.suspension_status != "TRADING":
            return FillResult(FillStatus.UNFILLED, 0, None, "SUSPENDED", 0.0, market_hash)
        locked_at_limit = _locked_adverse_limit(order.side, point)
        if locked_at_limit:
            reason = "LIMIT_UP_QUEUE_BLOCKED" if order.side == Side.BUY else "LIMIT_DOWN_BLOCKED"
            return FillResult(FillStatus.UNFILLED, 0, None, reason, 0.0, market_hash)
        if order.side == Side.BUY and point.low > order.limit_price + 1e-9:
            return FillResult(
                FillStatus.UNFILLED, 0, None, "BUY_LIMIT_NOT_REACHED", 0.0, market_hash
            )
        if order.side == Side.SELL and point.high < order.limit_price - 1e-9:
            return FillResult(
                FillStatus.UNFILLED, 0, None, "SELL_LIMIT_NOT_REACHED", 0.0, market_hash
            )

        multiplier = (
            self.limit_queue_participation_multiplier
            if _touches_adverse_limit(order.side, point)
            else 1.0
        )
        available = math.floor(point.volume * self.participation_rate * multiplier / LOT_SIZE)
        available *= LOT_SIZE
        filled = min(order.remaining_quantity, available)
        if filled <= 0:
            return FillResult(
                FillStatus.UNFILLED, 0, None, "INSUFFICIENT_BAR_VOLUME", 0.0, market_hash
            )
        reference = (
            min(max(point.open, point.low), order.limit_price)
            if order.side == Side.BUY
            else max(min(point.open, point.high), order.limit_price)
        )
        slipped = reference * (
            1 + self.slippage_rate if order.side == Side.BUY else 1 - self.slippage_rate
        )
        if order.side == Side.BUY:
            price = min(order.limit_price, max(point.low, slipped))
        else:
            price = max(order.limit_price, min(point.high, slipped))
        price = _adverse_tick_price(price, point.price_tick, order.side)
        price = (
            min(order.limit_price, price)
            if order.side == Side.BUY
            else max(order.limit_price, price)
        )
        slippage = abs(price - reference) / reference if reference > 0 else 0.0
        status = (
            FillStatus.FILLED if filled == order.remaining_quantity else FillStatus.PARTIALLY_FILLED
        )
        return FillResult(status, filled, price, "BAR_MATCHED", slippage, market_hash)


def _locked_adverse_limit(side: Side, point: MarketDataPoint) -> bool:
    if side == Side.BUY and point.theoretical_limit_up is not None:
        return point.low >= point.theoretical_limit_up - point.price_tick / 2
    if side == Side.SELL and point.theoretical_limit_down is not None:
        return point.high <= point.theoretical_limit_down + point.price_tick / 2
    return False


def _touches_adverse_limit(side: Side, point: MarketDataPoint) -> bool:
    if side == Side.BUY and point.theoretical_limit_up is not None:
        return point.high >= point.theoretical_limit_up - point.price_tick / 2
    if side == Side.SELL and point.theoretical_limit_down is not None:
        return point.low <= point.theoretical_limit_down + point.price_tick / 2
    return False


VALID_RESULT = ValidationResult(ValidationStatus.VALID, ())


def _adverse_tick_price(price: float, tick: float, side: Side) -> float:
    tick_value = Decimal(str(tick))
    rounding = ROUND_CEILING if side == Side.BUY else ROUND_FLOOR
    units = (Decimal(str(price)) / tick_value).to_integral_value(rounding=rounding)
    return float(units * tick_value)
