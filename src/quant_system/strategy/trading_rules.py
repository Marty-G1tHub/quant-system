from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

DEFAULT_RULES: dict[str, Any] = {
    "tick_size": 0.01,
    "main_ratio": 0.10,
    "main_st_ratio": 0.05,
    "chinext_ratio_before_reform": 0.10,
    "chinext_ratio_after_reform": 0.20,
    "star_ratio": 0.20,
    "bse_ratio": 0.30,
    "chinext_reform_date": "2020-08-24",
    "main_registration_effective_date": "2023-04-10",
    "star_no_limit_days": 5,
    "chinext_no_limit_days": 5,
    "main_registration_no_limit_days": 5,
    "bse_no_limit_days": 1,
    "legacy_ipo_first_day_upper_ratio": 0.44,
    "legacy_ipo_first_day_lower_ratio": 0.36,
}


@dataclass(frozen=True)
class PriceLimitRule:
    name: str
    ratio: Decimal | None
    lower_ratio: Decimal | None = None
    tick: Decimal = Decimal("0.01")

    @property
    def has_price_limit(self) -> bool:
        return self.ratio is not None


def _decimal(config: dict[str, Any], key: str) -> Decimal:
    return Decimal(str(config[key]))


def _board(symbol: str) -> str:
    if symbol.startswith(("4", "8", "92")):
        return "BSE"
    if symbol.startswith("688"):
        return "STAR"
    if symbol.startswith(("300", "301")):
        return "CHINEXT"
    return "MAIN"


def price_limit_rule(
    symbol: str,
    name: str,
    trade_date: date,
    list_date: date | None = None,
    listing_trading_days: int | None = None,
    config: dict[str, Any] | None = None,
) -> PriceLimitRule:
    """Return the effective raw-price limit rule for one A-share session.

    ``listing_trading_days`` is one-based and must come from the trade calendar,
    not calendar-day subtraction or the truncated backtest sample.
    """

    rules = {**DEFAULT_RULES, **(config or {})}
    tick = _decimal(rules, "tick_size")
    board = _board(symbol)
    listing_days = listing_trading_days
    if listing_days is None and list_date == trade_date:
        listing_days = 1

    chinext_reform = date.fromisoformat(str(rules["chinext_reform_date"]))
    main_registration = date.fromisoformat(str(rules["main_registration_effective_date"]))

    no_limit_days = 0
    if board == "STAR":
        no_limit_days = int(rules["star_no_limit_days"])
    elif board == "CHINEXT" and (list_date or trade_date) >= chinext_reform:
        no_limit_days = int(rules["chinext_no_limit_days"])
    elif board == "BSE":
        no_limit_days = int(rules["bse_no_limit_days"])
    elif board == "MAIN" and list_date is not None and list_date >= main_registration:
        no_limit_days = int(rules["main_registration_no_limit_days"])
    if listing_days is not None and 1 <= listing_days <= no_limit_days:
        return PriceLimitRule("NEW_STOCK_NO_LIMIT", None, None, tick)

    if (
        board in {"MAIN", "CHINEXT"}
        and listing_days == 1
        and list_date is not None
        and list_date < main_registration
    ):
        return PriceLimitRule(
            "LEGACY_IPO_FIRST_DAY",
            _decimal(rules, "legacy_ipo_first_day_upper_ratio"),
            _decimal(rules, "legacy_ipo_first_day_lower_ratio"),
            tick,
        )

    if board == "BSE":
        return PriceLimitRule("BSE", _decimal(rules, "bse_ratio"), tick=tick)
    if board == "STAR":
        return PriceLimitRule("STAR", _decimal(rules, "star_ratio"), tick=tick)
    if board == "CHINEXT":
        ratio_key = (
            "chinext_ratio_after_reform"
            if trade_date >= chinext_reform
            else "chinext_ratio_before_reform"
        )
        return PriceLimitRule("CHINEXT", _decimal(rules, ratio_key), tick=tick)
    if "ST" in name.upper():
        return PriceLimitRule("MAIN_ST", _decimal(rules, "main_st_ratio"), tick=tick)
    return PriceLimitRule("MAIN", _decimal(rules, "main_ratio"), tick=tick)


def limit_prices(previous_close: float, rule: PriceLimitRule) -> tuple[float | None, float | None]:
    if previous_close <= 0:
        raise ValueError("previous_close 必须大于 0")
    if not rule.has_price_limit:
        return None, None
    previous = Decimal(str(previous_close))
    lower_ratio = rule.lower_ratio if rule.lower_ratio is not None else rule.ratio
    if rule.ratio is None or lower_ratio is None:
        raise ValueError("限价规则比例缺失")
    up = (previous * (Decimal("1") + rule.ratio)).quantize(rule.tick, rounding=ROUND_HALF_UP)
    down = (previous * (Decimal("1") - lower_ratio)).quantize(rule.tick, rounding=ROUND_HALF_UP)
    return float(up), float(down)
