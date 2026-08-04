from __future__ import annotations

from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

from quant_system.clock import iso_now
from quant_system.database import Database
from quant_system.exceptions import DataProviderError
from quant_system.jobs.tasks import update_reference_data
from quant_system.settings import load_settings


class _Providers:
    def __init__(self, fail_mapping: bool = False) -> None:
        self.fail_mapping = fail_mapping

    def call(self, method: str, *args, **kwargs) -> pd.DataFrame:
        del args, kwargs
        metadata = {"data_source": ["fixture"], "fetched_at": [iso_now()]}
        if method == "get_stock_basic":
            return pd.DataFrame(
                {
                    "symbol": ["600001"],
                    "name": ["测试股份"],
                    "exchange": ["SH"],
                    "list_date": [date(2000, 1, 1)],
                    "delist_date": [None],
                    "security_type": ["stock"],
                    "status": ["active"],
                    "is_st": [0],
                    **metadata,
                }
            )
        if method == "get_index_bars":
            return pd.DataFrame(
                {
                    "symbol": ["000001"],
                    "trade_date": [date(2026, 7, 27)],
                    "open": [3500.0],
                    "high": [3520.0],
                    "low": [3490.0],
                    "close": [3510.0],
                    "volume": [1.0],
                    "amount": [2.0],
                    **metadata,
                }
            )
        if method == "get_sector_mapping":
            if self.fail_mapping:
                raise DataProviderError("fixture mapping unavailable")
            return pd.DataFrame(
                {
                    "symbol": ["600001"],
                    "stock_name": ["测试股份"],
                    "sector_code": ["BK001"],
                    "sector_name": ["测试行业"],
                    "sector_type": ["industry"],
                    "effective_date": [date(2026, 7, 27)],
                    "classification": ["fixture"],
                    **metadata,
                }
            )
        if method == "get_sector_strength":
            return pd.DataFrame(
                {
                    "sector_code": ["BK001"],
                    "sector_name": ["测试行业"],
                    "sector_type": ["industry"],
                    "change_pct": [1.2],
                    "up_count": [10],
                    "down_count": [2],
                    "limit_up_count": [1],
                    **metadata,
                }
            )
        raise AssertionError(method)


def test_reference_data_job_populates_required_dimensions(tmp_path: Path) -> None:
    database = Database(tmp_path / "reference.db")
    settings = load_settings().model_copy(deep=True)
    settings.data["index_symbols"] = ["000001"]
    database.initialize(settings.root / "migrations")
    context = SimpleNamespace(settings=settings, database=database, providers=_Providers())

    result = update_reference_data(context)

    assert result["stock_basic"] == 1
    assert result["index_bars"] == 1
    assert result["sectors"] == 1
    assert result["stock_sector_mapping"] == 1
    assert result["sector_mapping_coverage"] == 1.0
    assert database.fetch_one("SELECT name,is_st FROM stock_basic WHERE symbol='600001'") == {
        "name": "测试股份",
        "is_st": 0,
    }
    assert database.fetch_one("SELECT COUNT(*) AS n FROM index_bars") == {"n": 1}
    assert database.fetch_one("SELECT COUNT(*) AS n FROM sectors") == {"n": 1}
    assert database.fetch_one("SELECT COUNT(*) AS n FROM stock_sector_mapping") == {"n": 1}


def test_reference_data_uses_fresh_cached_mapping(tmp_path: Path) -> None:
    database = Database(tmp_path / "reference-cache.db")
    settings = load_settings().model_copy(deep=True)
    settings.data["index_symbols"] = ["000001"]
    database.initialize(settings.root / "migrations")
    initial = SimpleNamespace(
        settings=settings,
        database=database,
        providers=_Providers(),
    )
    update_reference_data(initial)
    fallback = SimpleNamespace(
        settings=settings,
        database=database,
        providers=_Providers(fail_mapping=True),
    )

    result = update_reference_data(fallback)

    assert result["sector_mapping_from_cache"] is True
    event = database.fetch_one(
        "SELECT severity,check_name FROM data_quality_events ORDER BY id DESC LIMIT 1"
    )
    assert event == {
        "severity": "WARNING",
        "check_name": "sector_mapping_live_fallback",
    }
