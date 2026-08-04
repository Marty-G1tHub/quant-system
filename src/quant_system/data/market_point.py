from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass
from datetime import date, datetime
from enum import StrEnum
from typing import Any


class ValidationStatus(StrEnum):
    VALID = "VALID"
    INVALID = "INVALID"


class SessionPhase(StrEnum):
    OPEN_AUCTION = "OPEN_AUCTION"
    MORNING = "MORNING"
    AFTERNOON = "AFTERNOON"
    CLOSE_AUCTION = "CLOSE_AUCTION"


@dataclass(frozen=True)
class MarketDataPoint:
    """Canonical unadjusted point-in-time market data used by replay and trading."""

    symbol: str
    exchange: str
    board: str
    trade_date: date
    event_time: datetime
    receive_time: datetime
    source: str
    previous_close: float
    open: float
    high: float
    low: float
    close: float
    volume: float
    amount: float
    raw_price: bool
    adjusted_price: float | None
    theoretical_limit_up: float | None
    theoretical_limit_down: float | None
    price_tick: float
    suspension_status: str
    listing_days: int | None
    stale_seconds: float
    session_phase: SessionPhase
    interval_seconds: int = 60
    turnover: float | None = None

    @property
    def market_data_hash(self) -> str:
        payload = asdict(self)
        payload["trade_date"] = self.trade_date.isoformat()
        payload["event_time"] = self.event_time.isoformat()
        payload["receive_time"] = self.receive_time.isoformat()
        payload["session_phase"] = self.session_phase.value
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ValidationResult:
    status: ValidationStatus
    reason_codes: tuple[str, ...]

    @property
    def valid(self) -> bool:
        return self.status == ValidationStatus.VALID


def validate_market_point(
    point: MarketDataPoint,
    *,
    decision_time: datetime,
    expected_trade_date: date | None = None,
    source_limit_up: float | None = None,
    source_limit_down: float | None = None,
    maximum_stale_seconds: float = 180.0,
    price_limit_expected: bool | None = None,
) -> ValidationResult:
    """Validate one point without mutating it; all failures are structured reason codes."""

    reasons: list[str] = []
    if point.event_time > decision_time:
        reasons.append("EVENT_AFTER_DECISION")
    if point.receive_time > decision_time:
        reasons.append("RECEIVED_AFTER_DECISION")
    if point.receive_time < point.event_time:
        reasons.append("RECEIVE_BEFORE_EVENT")
    if expected_trade_date is not None and point.trade_date != expected_trade_date:
        reasons.append("TRADE_DATE_MISMATCH")
    if point.event_time.date() != point.trade_date:
        reasons.append("EVENT_DATE_MISMATCH")
    if point.exchange.upper() != _exchange_for_symbol(point.symbol):
        reasons.append("EXCHANGE_SYMBOL_MISMATCH")
    if point.board.upper() != _board_for_symbol(point.symbol):
        reasons.append("BOARD_SYMBOL_MISMATCH")
    if point.previous_close <= 0 or not math.isfinite(point.previous_close):
        reasons.append("INVALID_PREVIOUS_CLOSE")
    if not point.raw_price:
        reasons.append("NON_RAW_PRICE_FOR_TRADING")
    if point.price_tick <= 0 or not math.isfinite(point.price_tick):
        reasons.append("INVALID_PRICE_TICK")
    for name, value in (
        ("OPEN", point.open),
        ("HIGH", point.high),
        ("LOW", point.low),
        ("CLOSE", point.close),
    ):
        if value <= 0 or not math.isfinite(value):
            reasons.append(f"INVALID_{name}")
        elif point.price_tick > 0 and not _is_tick_aligned(value, point.price_tick):
            reasons.append(f"{name}_NOT_TICK_ALIGNED")
    if point.high < max(point.open, point.low, point.close):
        reasons.append("OHLC_HIGH_INCONSISTENT")
    if point.low > min(point.open, point.high, point.close):
        reasons.append("OHLC_LOW_INCONSISTENT")
    if point.volume < 0 or point.amount < 0:
        reasons.append("NEGATIVE_VOLUME_OR_AMOUNT")
    if point.turnover is not None and point.turnover < 0:
        reasons.append("NEGATIVE_TURNOVER")
    if point.stale_seconds < 0:
        reasons.append("NEGATIVE_STALE_SECONDS")
    elif point.stale_seconds > maximum_stale_seconds:
        reasons.append("STALE_MARKET_DATA")
    if point.suspension_status not in {"TRADING", "SUSPENDED", "UNKNOWN"}:
        reasons.append("INVALID_SUSPENSION_STATUS")
    if point.suspension_status == "TRADING" and point.volume <= 0:
        reasons.append("TRADING_WITHOUT_VOLUME")
    _compare_limit(
        reasons, "LIMIT_UP", source_limit_up, point.theoretical_limit_up, point.price_tick
    )
    _compare_limit(
        reasons,
        "LIMIT_DOWN",
        source_limit_down,
        point.theoretical_limit_down,
        point.price_tick,
    )
    if (point.theoretical_limit_up is None) != (point.theoretical_limit_down is None):
        reasons.append("INCOMPLETE_PRICE_LIMIT_PAIR")
    if price_limit_expected is True and point.theoretical_limit_up is None:
        reasons.append("MISSING_EXPECTED_PRICE_LIMIT")
    if price_limit_expected is False and point.theoretical_limit_up is not None:
        reasons.append("UNEXPECTED_PRICE_LIMIT_IN_NO_LIMIT_PHASE")
    return ValidationResult(
        ValidationStatus.INVALID if reasons else ValidationStatus.VALID,
        tuple(dict.fromkeys(reasons)),
    )


def validate_market_sequence(
    points: list[MarketDataPoint], *, decision_time: datetime
) -> ValidationResult:
    """Reject duplicate/out-of-order events and any invalid constituent point."""

    reasons: list[str] = []
    seen: set[tuple[str, datetime, str]] = set()
    previous: tuple[str, datetime] | None = None
    for point in points:
        key = (point.symbol, point.event_time, point.source)
        if key in seen:
            reasons.append("DUPLICATE_MARKET_EVENT")
        seen.add(key)
        order_key = (point.symbol, point.event_time)
        if previous is not None and order_key < previous:
            reasons.append("MARKET_EVENT_OUT_OF_ORDER")
        previous = order_key
        result = validate_market_point(point, decision_time=decision_time)
        reasons.extend(result.reason_codes)
    return ValidationResult(
        ValidationStatus.INVALID if reasons else ValidationStatus.VALID,
        tuple(dict.fromkeys(reasons)),
    )


def market_point_from_mapping(row: dict[str, Any]) -> MarketDataPoint:
    """Parse database/provider data into the canonical strongly typed representation."""

    return MarketDataPoint(
        symbol=str(row["symbol"]),
        exchange=str(row["exchange"]),
        board=str(row["board"]),
        trade_date=date.fromisoformat(str(row["trade_date"])),
        event_time=datetime.fromisoformat(str(row["event_time"])),
        receive_time=datetime.fromisoformat(str(row["receive_time"])),
        source=str(row["source"]),
        previous_close=float(row["previous_close"]),
        open=float(row["open"]),
        high=float(row["high"]),
        low=float(row["low"]),
        close=float(row["close"]),
        volume=float(row["volume"]),
        amount=float(row["amount"]),
        raw_price=bool(row["raw_price"]),
        adjusted_price=_optional_float(row.get("adjusted_price")),
        theoretical_limit_up=_optional_float(row.get("theoretical_limit_up")),
        theoretical_limit_down=_optional_float(row.get("theoretical_limit_down")),
        price_tick=float(row["price_tick"]),
        suspension_status=str(row["suspension_status"]),
        listing_days=int(row["listing_days"]) if row.get("listing_days") is not None else None,
        stale_seconds=float(row.get("stale_seconds", 0.0)),
        session_phase=SessionPhase(str(row["session_phase"])),
        interval_seconds=int(row.get("interval_seconds", 60)),
        turnover=_optional_float(row.get("turnover")),
    )


def _is_tick_aligned(value: float, tick: float) -> bool:
    units = value / tick
    return math.isclose(units, round(units), abs_tol=1e-7)


def _compare_limit(
    reasons: list[str],
    name: str,
    source_value: float | None,
    theoretical_value: float | None,
    tick: float,
) -> None:
    if source_value is None or theoretical_value is None:
        return
    tolerance = max(tick, 1e-9) / 2
    if not math.isclose(source_value, theoretical_value, abs_tol=tolerance):
        reasons.append(f"SOURCE_{name}_MISMATCH")


def _optional_float(value: Any) -> float | None:
    return float(value) if value is not None else None


def _exchange_for_symbol(symbol: str) -> str:
    if symbol.startswith("6"):
        return "SH"
    if symbol.startswith(("4", "8", "92")):
        return "BJ"
    return "SZ"


def _board_for_symbol(symbol: str) -> str:
    if symbol.startswith("688"):
        return "STAR"
    if symbol.startswith(("300", "301")):
        return "CHINEXT"
    if symbol.startswith(("4", "8", "92")):
        return "BSE"
    return "MAIN"
