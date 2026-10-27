import pandas as pd
import pytest

from quant_system.data.normalize import (
    normalize_volume_to_shares,
    volume_to_shares,
    volume_unit_mismatch_mask,
)
from quant_system.data.providers.tencent_provider import TencentProvider


def test_volume_to_shares_self_calibrates_lots_and_shares() -> None:
    # 手：10 元 × 1000 手 × 100 = 100 万元
    assert volume_to_shares(1000, 1_000_000, 10.0, "000001") == 100_000
    # 股：成交额 = 价格 × 股数
    assert volume_to_shares(100_000, 1_000_000, 10.0, "688001") == 100_000
    assert volume_to_shares(None, 1.0, 1.0, "000001") is None
    assert volume_to_shares(0, 1.0, 1.0, "000001") == 0


def test_volume_to_shares_fallback_when_amount_missing() -> None:
    assert volume_to_shares(1000, None, 10.0, "600000") == 100_000
    assert volume_to_shares(1000, None, 10.0, "688001") == 1000
    assert volume_to_shares(1000, None, 10.0, "689009") == 1000


def test_normalize_frame_is_idempotent_and_mixed_sources_align() -> None:
    frame = pd.DataFrame(
        {
            "symbol": ["000001", "000001", "688001"],
            "close": [10.0, 10.0, 50.0],
            "volume": [1000.0, 100_000.0, 20_000.0],
            "amount": [1_000_000.0, 1_000_000.0, 1_000_000.0],
        }
    )
    once = normalize_volume_to_shares(frame)
    assert once["volume"].tolist() == [100_000.0, 100_000.0, 20_000.0]
    twice = normalize_volume_to_shares(once)
    assert twice["volume"].tolist() == once["volume"].tolist()
    assert not volume_unit_mismatch_mask(once).any()


def test_unit_mismatch_mask_flags_garbage() -> None:
    frame = pd.DataFrame(
        {"close": [10.0], "volume": [12345.0], "amount": [999.0]},
    )
    assert volume_unit_mismatch_mask(frame).tolist() == [True]


@pytest.mark.parametrize(
    ("code", "volume_field", "expected"),
    [("600000", "1000", 100_000.0), ("688001", "100000", 100_000.0)],
)
def test_tencent_parse_line_normalizes_volume(code: str, volume_field: str, expected: float) -> None:
    fields = [""] * 60
    fields[0] = "1"
    fields[1] = "测试"
    fields[2] = code
    fields[3] = "10.00"
    fields[4] = "9.90"
    fields[5] = "9.95"
    fields[30] = "20260727150000"
    fields[32] = "1.01"
    fields[33] = "10.10"
    fields[34] = "9.90"
    fields[35] = "10.00/1000/1000000"
    fields[36] = volume_field
    prefix = "sh" if code.startswith("6") else "sz"
    line = f'v_{prefix}{code}="' + "~".join(fields) + '";'
    record = TencentProvider()._parse_line(line)
    assert record is not None
    assert record["volume"] == pytest.approx(expected)
