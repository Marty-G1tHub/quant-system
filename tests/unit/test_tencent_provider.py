from datetime import date

import pandas as pd

from quant_system.data.providers.tencent_provider import TencentProvider


def test_parse_tencent_snapshot() -> None:
    line = (
        'v_sz002208="51~合肥城建~002208~13.60~12.36~12.13~691395~0~0~'
        + "~" * 21
        + "20260724161445~1.24~10.03~13.60~12.06~13.60/691395/907429592~691395~90743~8.61"
        + "~" * 11
        + '0.85~";'
    )
    result = TencentProvider._parse_line(line)
    assert result is not None
    assert result["symbol"] == "002208"
    assert result["trade_date"].isoformat() == "2026-07-24"
    assert result["amount"] == 907429592.0
    assert result["pct_change"] == "10.03"
    assert result["market_code"] == "sz002208"


def test_core_index_query_preserves_explicit_exchange(monkeypatch) -> None:
    provider = TencentProvider()
    lines = []
    for market_code, symbol, name in (
        ("sh000001", "000001", "上证指数"),
        ("sz399001", "399001", "深证成指"),
    ):
        fields = [""] * 50
        fields[1] = name
        fields[2] = symbol
        fields[3] = "3000.00"
        fields[4] = "2970.00"
        fields[5] = "2980.00"
        fields[30] = "20260728143000"
        fields[32] = "1.01"
        fields[33] = "3010.00"
        fields[34] = "2960.00"
        fields[35] = "3000/1/123456789"
        fields[36] = "123"
        lines.append(f'v_{market_code}="{"~".join(fields)}";')
    monkeypatch.setattr(provider, "_request_market_codes", lambda _codes: "\n".join(lines))

    result = provider.get_market_index_snapshot(["sh000001", "sz399001"])

    assert result["market_code"].tolist() == ["sh000001", "sz399001"]
    assert result["amount"].tolist() == [123456789.0, 123456789.0]


def test_market_snapshot_allows_partial_coverage(monkeypatch) -> None:
    provider = TencentProvider()
    partial = pd.DataFrame(
        {
            "symbol": ["000001"],
            "price": [10.0],
            "pct_change": [1.0],
        }
    )
    monkeypatch.setattr(provider, "_snapshot_frame", lambda *_args, **kwargs: partial)

    assert len(provider.get_market_snapshot(["000001", "000002"])) == 1


def test_tencent_builds_local_sector_strength(monkeypatch) -> None:
    provider = TencentProvider()
    mapping = pd.DataFrame(
        {
            "symbol": ["000001", "000002", "000003"],
            "sector_code": ["CSRC_J66"] * 3,
            "sector_name": ["货币金融服务"] * 3,
            "sector_type": ["industry"] * 3,
        }
    )
    snapshots = pd.DataFrame(
        {
            "symbol": ["000001", "000002", "000003"],
            "trade_date": [date(2026, 7, 27)] * 3,
            "price": [11.0, 10.0, 9.0],
            "pct_change": [1.0, 0.0, -1.0],
            "limit_up": [11.0, 11.0, 11.0],
            "is_suspended": [0, 0, 0],
        }
    )
    monkeypatch.setattr(provider, "_snapshot_frame", lambda *_args, **_kwargs: snapshots)

    result = provider.get_sector_strength(
        mapping,
        expected_trade_date=date(2026, 7, 27),
        min_quote_coverage=1.0,
        min_constituents=3,
    )

    assert result.iloc[0]["sector_code"] == "CSRC_J66"
    assert result.iloc[0]["change_pct"] == 0.0
    assert result.iloc[0]["data_source"] == "tencent_local_aggregate"
