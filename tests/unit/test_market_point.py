from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from quant_system.data.market_point import (
    MarketDataPoint,
    SessionPhase,
    ValidationStatus,
    validate_market_point,
    validate_market_sequence,
)

TZ = ZoneInfo("Asia/Shanghai")


def point() -> MarketDataPoint:
    event = datetime(2026, 8, 3, 14, 25, tzinfo=TZ)
    return MarketDataPoint(
        symbol="600000",
        exchange="SH",
        board="MAIN",
        trade_date=date(2026, 8, 3),
        event_time=event,
        receive_time=event + timedelta(seconds=1),
        source="fixture",
        previous_close=10.0,
        open=10.50,
        high=10.80,
        low=10.40,
        close=10.70,
        volume=1_000_000,
        amount=10_650_000,
        raw_price=True,
        adjusted_price=None,
        theoretical_limit_up=11.0,
        theoretical_limit_down=9.0,
        price_tick=0.01,
        suspension_status="TRADING",
        listing_days=1000,
        stale_seconds=1,
        session_phase=SessionPhase.AFTERNOON,
    )


def test_valid_point_has_stable_hash() -> None:
    value = point()
    result = validate_market_point(
        value,
        decision_time=value.receive_time,
        source_limit_up=11.0,
        source_limit_down=9.0,
    )
    assert result.status == ValidationStatus.VALID
    assert value.market_data_hash == point().market_data_hash


def test_future_receive_and_adjusted_trading_price_are_rejected() -> None:
    value = replace(point(), raw_price=False)
    result = validate_market_point(value, decision_time=value.event_time)
    assert result.status == ValidationStatus.INVALID
    assert "RECEIVED_AFTER_DECISION" in result.reason_codes
    assert "NON_RAW_PRICE_FOR_TRADING" in result.reason_codes


def test_limit_mismatch_tick_and_ohlc_return_structured_codes() -> None:
    value = replace(point(), close=10.705, high=10.60)
    result = validate_market_point(
        value,
        decision_time=value.receive_time,
        source_limit_up=10.90,
    )
    assert "CLOSE_NOT_TICK_ALIGNED" in result.reason_codes
    assert "OHLC_HIGH_INCONSISTENT" in result.reason_codes
    assert "SOURCE_LIMIT_UP_MISMATCH" in result.reason_codes


def test_duplicate_and_out_of_order_sequence_are_rejected() -> None:
    first = point()
    earlier = replace(
        first,
        event_time=first.event_time - timedelta(minutes=1),
        receive_time=first.receive_time - timedelta(minutes=1),
    )
    result = validate_market_sequence(
        [first, first, earlier], decision_time=first.receive_time + timedelta(minutes=1)
    )
    assert "DUPLICATE_MARKET_EVENT" in result.reason_codes
    assert "MARKET_EVENT_OUT_OF_ORDER" in result.reason_codes


def test_symbol_market_rule_and_no_limit_phase_are_checked() -> None:
    value = replace(point(), exchange="SZ", board="STAR")
    result = validate_market_point(
        value,
        decision_time=value.receive_time,
        price_limit_expected=False,
    )
    assert "EXCHANGE_SYMBOL_MISMATCH" in result.reason_codes
    assert "BOARD_SYMBOL_MISMATCH" in result.reason_codes
    assert "UNEXPECTED_PRICE_LIMIT_IN_NO_LIMIT_PHASE" in result.reason_codes
