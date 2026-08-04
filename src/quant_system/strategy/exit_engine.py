from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import StrEnum
from math import floor
from typing import Any

from quant_system.constants import LOT_SIZE


class ExitAction(StrEnum):
    HOLD = "HOLD"
    SELL = "SELL"
    BLOCKED = "BLOCKED"


class ExitPhase(StrEnum):
    AUCTION_PLAN = "AUCTION_PLAN"
    AUCTION_RESULT = "AUCTION_RESULT"
    CONTINUOUS = "CONTINUOUS"
    INTRADAY = "INTRADAY"


@dataclass(frozen=True)
class ExitPosition:
    symbol: str
    quantity: int
    sellable_quantity: int
    average_cost: float
    holding_trading_days: int
    highest_tradable_price: float | None = None
    trailing_activated: bool = False
    partial_exit_completed: bool = False


@dataclass(frozen=True)
class ExitMarket:
    price: float
    limit_down: float | None
    suspended: bool = False
    validation_status: str = "VALID"


@dataclass(frozen=True)
class ExitDecision:
    action: ExitAction
    symbol: str
    quantity: int
    reason_code: str
    priority: int
    reference_price: float | None
    estimated_net_return: float | None
    highest_tradable_price: float | None
    trailing_activated: bool

    def to_dict(self) -> dict[str, object]:
        value = asdict(self)
        value["action"] = self.action.value
        return value


class ExitEngine:
    """Make one deterministic exit decision from information available now."""

    def __init__(self, config: dict[str, Any]) -> None:
        self.config = config

    def evaluate(
        self,
        position: ExitPosition,
        market: ExitMarket,
        phase: ExitPhase,
        *,
        forced_reduce: bool = False,
        estimated_sell_fee_rate: float = 0.0,
    ) -> ExitDecision:
        if position.holding_trading_days < 1 or position.sellable_quantity <= 0:
            return self._result(position, ExitAction.BLOCKED, 0, "T1_NOT_SELLABLE", 1)
        if market.suspended:
            return self._result(position, ExitAction.BLOCKED, 0, "SUSPENDED", 1)
        if market.validation_status != "VALID" or market.price <= 0:
            return self._result(position, ExitAction.BLOCKED, 0, "DATA_BLOCKED", 1)
        highest = max(position.highest_tradable_price or market.price, market.price)
        if market.limit_down is not None and market.price <= market.limit_down + 1e-9:
            return self._result(
                position,
                ExitAction.BLOCKED,
                0,
                "LIMIT_DOWN_BLOCKED",
                1,
                highest=highest,
            )

        net_return = self._net_return(position, market.price, estimated_sell_fee_rate)
        if forced_reduce:
            return self._sell(
                position, "FORCED_RISK_REDUCTION", 2, market.price, net_return, highest
            )

        stop = self.config["fixed_stop"]
        if bool(stop["enabled"]) and net_return <= -float(stop["stop_loss_pct"]):
            return self._sell(
                position, "FIXED_STOP_TRIGGERED", 3, market.price, net_return, highest
            )

        take_profit = self.config["fixed_take_profit"]
        partial = self.config["partial_exit"]
        if (
            bool(partial["enabled"])
            and not position.partial_exit_completed
            and net_return >= float(partial["first_take_profit_pct"])
        ):
            quantity = self._partial_quantity(
                position.sellable_quantity, float(partial["first_exit_ratio"])
            )
            if quantity > 0:
                return self._sell(
                    position,
                    "PARTIAL_TAKE_PROFIT_TRIGGERED",
                    4,
                    market.price,
                    net_return,
                    highest,
                    quantity,
                )
        if bool(take_profit["enabled"]) and net_return >= float(take_profit["take_profit_pct"]):
            ratio = float(take_profit["exit_ratio"])
            quantity = (
                position.sellable_quantity
                if ratio >= 1.0
                else self._partial_quantity(position.sellable_quantity, ratio)
            )
            if quantity > 0:
                return self._sell(
                    position,
                    "FIXED_TAKE_PROFIT_TRIGGERED",
                    4,
                    market.price,
                    net_return,
                    highest,
                    quantity,
                )

        trailing = self.config["trailing_stop"]
        trailing_activated = position.trailing_activated
        if bool(trailing["enabled"]):
            highest_return = self._net_return(position, highest, estimated_sell_fee_rate)
            trailing_activated = trailing_activated or highest_return >= float(
                trailing["activation_profit_pct"]
            )
            drawdown = market.price / highest - 1 if highest > 0 else 0.0
            if trailing_activated and drawdown <= -float(trailing["trailing_drawdown_pct"]):
                return self._sell(
                    position,
                    "TRAILING_STOP_TRIGGERED",
                    5,
                    market.price,
                    net_return,
                    highest,
                    trailing_activated=True,
                )

        if position.holding_trading_days >= int(self.config["max_holding_trading_days"]):
            return self._sell(
                position,
                "MAX_HOLDING_TIME_EXIT",
                6,
                market.price,
                net_return,
                highest,
                trailing_activated=trailing_activated,
            )
        if self.config["mode"] == "OPEN_AUCTION_BASELINE" and phase == ExitPhase.AUCTION_PLAN:
            return self._sell(
                position,
                "OPEN_AUCTION_BASELINE",
                6,
                market.price,
                net_return,
                highest,
                trailing_activated=trailing_activated,
            )
        return self._result(
            position,
            ExitAction.HOLD,
            0,
            "NO_EXIT_TRIGGER",
            99,
            net_return,
            highest,
            trailing_activated,
            market.price,
        )

    def _net_return(
        self, position: ExitPosition, price: float, estimated_sell_fee_rate: float
    ) -> float:
        slippage = float(self.config["max_exit_slippage_pct"])
        net_price = price * (1 - slippage) * (1 - estimated_sell_fee_rate)
        return net_price / position.average_cost - 1 if position.average_cost > 0 else -1.0

    @staticmethod
    def _partial_quantity(sellable: int, ratio: float) -> int:
        target = floor(sellable * ratio / LOT_SIZE) * LOT_SIZE
        return min(sellable, max(0, target))

    def _sell(
        self,
        position: ExitPosition,
        reason: str,
        priority: int,
        reference_price: float,
        net_return: float,
        highest: float,
        quantity: int | None = None,
        *,
        trailing_activated: bool | None = None,
    ) -> ExitDecision:
        return self._result(
            position,
            ExitAction.SELL,
            position.sellable_quantity if quantity is None else quantity,
            reason,
            priority,
            net_return,
            highest,
            position.trailing_activated if trailing_activated is None else trailing_activated,
            reference_price,
        )

    @staticmethod
    def _result(
        position: ExitPosition,
        action: ExitAction,
        quantity: int,
        reason: str,
        priority: int,
        net_return: float | None = None,
        highest: float | None = None,
        trailing_activated: bool | None = None,
        reference_price: float | None = None,
    ) -> ExitDecision:
        return ExitDecision(
            action=action,
            symbol=position.symbol,
            quantity=quantity,
            reason_code=reason,
            priority=priority,
            reference_price=reference_price,
            estimated_net_return=net_return,
            highest_tradable_price=highest or position.highest_tradable_price,
            trailing_activated=(
                position.trailing_activated if trailing_activated is None else trailing_activated
            ),
        )
