from datetime import date
from decimal import Decimal

from quant_system.strategy.trading_rules import limit_prices, price_limit_rule


def test_main_board_rounding() -> None:
    rule = price_limit_rule("600000", "浦发银行", date(2026, 7, 22))
    assert rule.name == "MAIN"
    assert limit_prices(10.01, rule) == (11.01, 9.01)


def test_board_rules() -> None:
    assert price_limit_rule("300001", "特锐德", date(2026, 1, 1)).ratio == Decimal("0.20")
    assert price_limit_rule("301200", "大族数控", date(2026, 1, 1)).ratio == Decimal("0.20")
    assert price_limit_rule("688001", "华兴源创", date(2026, 1, 1)).ratio == Decimal("0.20")
    assert price_limit_rule("830001", "示例", date(2026, 1, 1)).ratio == Decimal("0.30")
    assert price_limit_rule("600001", "ST示例", date(2026, 1, 1)).ratio == Decimal("0.05")
    assert price_limit_rule("301001", "ST示例", date(2026, 1, 1)).ratio == Decimal("0.20")


def test_registration_ipo_uses_trading_day_stage() -> None:
    listing = date(2026, 7, 27)
    no_limit = price_limit_rule("601234", "示例", date(2026, 8, 3), listing, 5)
    assert not no_limit.has_price_limit
    assert limit_prices(10.0, no_limit) == (None, None)
    normal = price_limit_rule("601234", "示例", date(2026, 8, 4), listing, 6)
    assert limit_prices(10.0, normal) == (11.0, 9.0)


def test_bse_only_listing_first_day_has_no_limit() -> None:
    listing = date(2026, 7, 27)
    assert not price_limit_rule("920001", "示例", listing, listing, 1).has_price_limit
    assert price_limit_rule("920001", "示例", date(2026, 7, 28), listing, 2).ratio == Decimal(
        "0.30"
    )


def test_legacy_ipo_first_day_has_asymmetric_limits() -> None:
    listing = date(2022, 1, 4)
    rule = price_limit_rule("001234", "示例", listing, listing, 1)
    assert rule.name == "LEGACY_IPO_FIRST_DAY"
    assert limit_prices(10.0, rule) == (14.4, 6.4)


def test_main_board_st_limit_changes_from_2026_07_06() -> None:
    """沪深主板 ST/*ST 涨跌幅自 2026-07-06 起由 5% 调整为 10%。"""

    before = price_limit_rule("600001", "ST示例", date(2026, 7, 3))
    after = price_limit_rule("600001", "*ST示例", date(2026, 7, 6))
    assert before.ratio == Decimal("0.05")
    assert after.ratio == Decimal("0.10")
    assert limit_prices(10.0, after) == (11.0, 9.0)
    # 创业板/科创板 ST 本来就是 20%，北交所 ST 是 30%，不受主板调整影响
    assert price_limit_rule("300001", "ST示例", date(2026, 8, 1)).ratio == Decimal("0.20")
    assert price_limit_rule("688001", "*ST示例", date(2026, 8, 1)).ratio == Decimal("0.20")
    assert price_limit_rule("830001", "ST示例", date(2026, 8, 1)).ratio == Decimal("0.30")


def test_star_cdr_689_uses_star_limit() -> None:
    rule = price_limit_rule("689009", "九号公司", date(2026, 8, 1))
    assert rule.name == "STAR"
    assert rule.ratio == Decimal("0.20")


def test_st_detection_is_prefix_based() -> None:
    assert price_limit_rule("600001", "ASTRA示例", date(2026, 1, 1)).name == "MAIN"
    assert price_limit_rule("600001", "S*ST示例", date(2026, 1, 1)).name == "MAIN_ST"


def test_chinext_302_segment_uses_chinext_rule() -> None:
    # 300114→302132（中航成飞）2025-02-17 启用，适用创业板 20%（深交所公告 + ftshare stk-limit）。
    rule = price_limit_rule("302132", "中航成飞", date(2026, 9, 23), date(2010, 8, 27), 3900)
    assert rule.name == "CHINEXT"
    assert limit_prices(59.95, rule) == (71.94, 47.96)


def test_unreformed_s_share_keeps_five_percent_after_st_reform() -> None:
    # S佳通：未股改股票 ±5%（上证发〔2014〕3号），2026-07-06 后仍为 5%。
    rule = price_limit_rule("600182", "S佳通", date(2026, 9, 23), date(1999, 5, 7), 6000)
    assert rule.name == "MAIN_UNREFORMED_S"
    assert limit_prices(12.78, rule) == (13.42, 12.14)
    # 简称以 ST 开头的不是未股改股票
    assert price_limit_rule("600000", "ST样例", date(2026, 9, 23)).name == "MAIN_ST"
    # 改革前 S*ST 仍为 5%
    old = price_limit_rule("600092", "S*ST精密", date(2007, 3, 1), date(1990, 1, 1), 3000)
    assert old.ratio is not None and float(old.ratio) == 0.05
