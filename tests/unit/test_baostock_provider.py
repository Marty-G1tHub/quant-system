from __future__ import annotations

from contextlib import contextmanager
from datetime import date
from types import SimpleNamespace

import pandas as pd

from quant_system.data.providers.baostock_provider import BaoStockProvider


def test_baostock_sector_mapping_normalizes_csrc_code(monkeypatch) -> None:
    provider = BaoStockProvider()
    frame = pd.DataFrame(
        {
            "updateDate": ["2026-07-27", "2026-07-27"],
            "code": ["sh.600000", "sz.000001"],
            "code_name": ["浦发银行", "平安银行"],
            "industry": ["J66货币金融服务", "J66货币金融服务"],
            "industryClassification": ["证监会行业分类", "证监会行业分类"],
        }
    )

    @contextmanager
    def session():
        yield SimpleNamespace(query_stock_industry=lambda **_: object())

    monkeypatch.setattr(provider, "_session", session)
    monkeypatch.setattr(provider, "_frame", lambda _: frame)

    result = provider.get_sector_mapping(date(2026, 7, 27))

    assert set(result["symbol"]) == {"600000", "000001"}
    assert set(result["sector_code"]) == {"CSRC_J66"}
    assert set(result["sector_name"]) == {"货币金融服务"}
    assert set(result["data_source"]) == {"baostock"}


def test_baostock_basic_filters_non_stock_instruments(monkeypatch) -> None:
    provider = BaoStockProvider()
    frame = pd.DataFrame(
        {
            "code": ["sh.600000", "sh.000001"],
            "code_name": ["浦发银行", "上证指数"],
            "ipoDate": ["1999-11-10", "1991-07-15"],
            "outDate": ["", ""],
            "type": ["1", "2"],
            "status": ["1", "1"],
        }
    )

    @contextmanager
    def session():
        yield SimpleNamespace(query_stock_basic=lambda: object())

    monkeypatch.setattr(provider, "_session", session)
    monkeypatch.setattr(provider, "_frame", lambda _: frame)

    result = provider.get_stock_basic()

    assert result["symbol"].tolist() == ["600000"]
    assert result["status"].tolist() == ["active"]


def test_baostock_index_uses_index_exchange_prefix(monkeypatch) -> None:
    provider = BaoStockProvider()
    calls: list[str] = []

    def history(symbol, provider_code, *_args, **_kwargs):
        calls.append(provider_code)
        return pd.DataFrame({"symbol": [symbol]})

    monkeypatch.setattr(provider, "_history_bars", history)

    provider.get_index_bars("000001", date(2026, 1, 1), date(2026, 7, 27))
    provider.get_index_bars("399006", date(2026, 1, 1), date(2026, 7, 27))

    assert calls == ["sh.000001", "sz.399006"]
