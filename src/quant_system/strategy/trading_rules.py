from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

DEFAULT_RULES: dict[str, Any] = {
    "tick_size": 0.01,
    "main_ratio": 0.10,
    "main_st_ratio": 0.05,
    # 未股改股票（简称冠以“S”，如 S佳通）涨跌幅 ±5%（上证发〔2014〕3号）；
    # 2026-07-06 新交易规则实施后仍为 ±5%（不随 ST 调整为 10%）。
    "unreformed_s_ratio": 0.05,
    # 2026-07-06 起沪深主板风险警示股票（ST/*ST）涨跌幅由 5% 调整为 10%
    # （上证发〔2026〕41号《上海证券交易所交易规则（2026年修订）》及深交所同步修订）。
    "main_st_ratio_after_reform": 0.10,
    "main_st_reform_date": "2026-07-06",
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
    # 688 为科创板普通股票，689 为科创板存托凭证（CDR，例如 689009），均适用 20% 涨跌幅。
    if symbol.startswith(("688", "689")):
        return "STAR"
    # 302 为创业板新代码段（如 300114→302132 中航成飞，2025-02-17 启用，适用创业板规则）。
    if symbol.startswith(("300", "301", "302")):
        return "CHINEXT"
    return "MAIN"


def _is_risk_warning(name: str) -> bool:
    """名称带 ST / *ST（含 S*ST、SST 历史写法）前缀才视为风险警示股票。

    旧实现用 ``"ST" in name`` 做子串匹配，名称中任意位置出现 ST 字母都会被误判。
    """

    normalized = str(name or "").strip().upper().replace("＊", "*")
    return normalized.startswith(("ST", "*ST", "S*ST", "SST"))


def _is_unreformed_s(name: str) -> bool:
    """简称以“S”开头、但不是 ST 风险警示前缀的未股改股票（如 S佳通）。"""

    normalized = str(name or "").strip().upper()
    return normalized.startswith("S") and not normalized.startswith("ST")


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
    if _is_risk_warning(name):
        st_ratio_key = (
            "main_st_ratio_after_reform"
            if trade_date >= date.fromisoformat(str(rules["main_st_reform_date"]))
            else "main_st_ratio"
        )
        st_rule = PriceLimitRule("MAIN_ST", _decimal(rules, st_ratio_key), tick=tick)
        if _is_unreformed_s(name):
            unreformed = _decimal(rules, "unreformed_s_ratio")
            if unreformed < st_rule.ratio:  # type: ignore[operator]
                return PriceLimitRule("MAIN_UNREFORMED_S", unreformed, tick=tick)
        return st_rule
    if _is_unreformed_s(name):
        return PriceLimitRule("MAIN_UNREFORMED_S", _decimal(rules, "unreformed_s_ratio"), tick=tick)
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
