from __future__ import annotations

from copy import deepcopy

from quant_system.settings import load_settings
from quant_system.strategy.exit_engine import (
    ExitAction,
    ExitEngine,
    ExitMarket,
    ExitPhase,
    ExitPosition,
)


def _config() -> dict[str, object]:
    return deepcopy(load_settings().exit.model_dump())


def _position(**overrides: object) -> ExitPosition:
    values: dict[str, object] = {
        "symbol": "600001",
        "quantity": 1_000,
        "sellable_quantity": 1_000,
        "average_cost": 10.0,
        "holding_trading_days": 1,
    }
    values.update(overrides)
    return ExitPosition(**values)  # type: ignore[arg-type]


def test_default_configuration_reproduces_open_auction_full_exit() -> None:
    decision = ExitEngine(_config()).evaluate(
        _position(), ExitMarket(10.1, 9.0), ExitPhase.AUCTION_PLAN
    )

    assert decision.action == ExitAction.SELL
    assert decision.quantity == 1_000
    assert decision.reason_code == "OPEN_AUCTION_BASELINE"


def test_t1_suspension_and_limit_down_block_before_exit_rules() -> None:
    engine = ExitEngine(_config())

    t1 = engine.evaluate(
        _position(holding_trading_days=0, sellable_quantity=0),
        ExitMarket(10.0, 9.0),
        ExitPhase.AUCTION_PLAN,
    )
    suspended = engine.evaluate(
        _position(), ExitMarket(10.0, 9.0, suspended=True), ExitPhase.AUCTION_PLAN
    )
    limit_down = engine.evaluate(_position(), ExitMarket(9.0, 9.0), ExitPhase.AUCTION_PLAN)

    assert [t1.reason_code, suspended.reason_code, limit_down.reason_code] == [
        "T1_NOT_SELLABLE",
        "SUSPENDED",
        "LIMIT_DOWN_BLOCKED",
    ]
    assert all(item.action == ExitAction.BLOCKED for item in (t1, suspended, limit_down))


def test_hard_stop_has_priority_over_take_profit_and_time_exit() -> None:
    config = _config()
    config["fixed_stop"]["enabled"] = True  # type: ignore[index]
    config["fixed_take_profit"]["enabled"] = True  # type: ignore[index]
    decision = ExitEngine(config).evaluate(
        _position(holding_trading_days=5),
        ExitMarket(9.5, 9.0),
        ExitPhase.CONTINUOUS,
    )

    assert decision.reason_code == "FIXED_STOP_TRIGGERED"
    assert decision.priority == 3


def test_partial_exit_rounds_down_without_overselling() -> None:
    config = _config()
    config["mode"] = "PARTIAL_EXIT"
    config["partial_exit"]["enabled"] = True  # type: ignore[index]
    decision = ExitEngine(config).evaluate(
        _position(quantity=950, sellable_quantity=950),
        ExitMarket(10.5, 9.0),
        ExitPhase.CONTINUOUS,
    )

    assert decision.reason_code == "PARTIAL_TAKE_PROFIT_TRIGGERED"
    assert decision.quantity == 400
    assert 0 < decision.quantity <= 950


def test_trailing_stop_uses_only_persisted_highest_and_current_price() -> None:
    config = _config()
    config["mode"] = "TRAILING_STOP"
    config["trailing_stop"]["enabled"] = True  # type: ignore[index]
    engine = ExitEngine(config)
    activation = engine.evaluate(_position(), ExitMarket(10.5, 9.0), ExitPhase.CONTINUOUS)
    triggered = engine.evaluate(
        _position(
            highest_tradable_price=activation.highest_tradable_price,
            trailing_activated=activation.trailing_activated,
        ),
        ExitMarket(10.2, 9.0),
        ExitPhase.CONTINUOUS,
    )

    assert activation.action == ExitAction.HOLD
    assert activation.trailing_activated is True
    assert activation.highest_tradable_price == 10.5
    assert triggered.reason_code == "TRAILING_STOP_TRIGGERED"


def test_optional_exit_features_are_disabled_by_default() -> None:
    config = _config()
    config["mode"] = "TIME_EXIT"
    decision = ExitEngine(config).evaluate(_position(), ExitMarket(9.5, 9.0), ExitPhase.CONTINUOUS)

    assert decision.action == ExitAction.HOLD
    assert decision.reason_code == "NO_EXIT_TRIGGER"
