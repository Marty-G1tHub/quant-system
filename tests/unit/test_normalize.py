import pytest

from quant_system.data.normalize import (
    baostock_code,
    exchange_of,
    normalize_symbol,
    parse_event_time,
)
from quant_system.exceptions import DataQualityError


@pytest.mark.parametrize(
    ("raw", "expected"), [("SH600000", "600000"), ("000001.SZ", "000001"), (1, "000001")]
)
def test_normalize_symbol(raw: object, expected: str) -> None:
    assert normalize_symbol(raw) == expected


def test_exchange_and_baostock() -> None:
    assert exchange_of("688001") == "SH"
    assert exchange_of("300001") == "SZ"
    assert baostock_code("600000") == "sh.600000"


def test_bad_symbol() -> None:
    with pytest.raises(DataQualityError):
        normalize_symbol("abc")


def test_invalid_event_time_is_not_replaced_with_current_time() -> None:
    with pytest.raises(DataQualityError, match="无法解析源端事件时间"):
        parse_event_time("not-a-timestamp")
