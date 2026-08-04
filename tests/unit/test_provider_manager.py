import time
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from quant_system.data.provider_manager import ProviderManager
from quant_system.data.providers.base import DataProvider
from quant_system.exceptions import DataProviderError


class Fake(DataProvider):
    def __init__(self, name: str, fail: bool) -> None:
        self.name, self.fail = name, fail

    def _result(self) -> pd.DataFrame:
        if self.fail:
            raise DataProviderError("failed")
        return pd.DataFrame({"value": [1]})

    def health_check(self) -> dict[str, Any]:
        return {"ok": not self.fail}

    def get_trade_calendar(self, start: date, end: date) -> pd.DataFrame:
        return self._result()

    def get_stock_universe(self) -> pd.DataFrame:
        return self._result()

    def get_stock_basic(self) -> pd.DataFrame:
        return self._result()

    def get_sector_mapping(self, as_of: date | None = None) -> pd.DataFrame:
        return self._result()

    def get_daily_bars(self, symbol: str, start: date, end: date, adjust: str = "") -> pd.DataFrame:
        return self._result()

    def get_intraday_snapshot(self, symbols: list[str] | None = None) -> pd.DataFrame:
        return self._result()

    def get_index_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        return self._result()

    def get_limit_up_pool(self, trade_date: date) -> pd.DataFrame:
        return self._result()

    def get_sector_strength(self) -> pd.DataFrame:
        return self._result()


class Slow(Fake):
    def get_stock_universe(self) -> pd.DataFrame:
        time.sleep(8.0)
        return self._result()


def test_fallback(tmp_path: Path) -> None:
    manager = ProviderManager(
        [Fake("bad", True), Fake("good", False)],
        tmp_path,
        max_retries=1,
        retry_base=0,
        min_interval=0,
    )
    assert manager.call("get_stock_universe").iloc[0]["value"] == 1


def test_timeout_falls_back_to_next_provider(tmp_path: Path) -> None:
    manager = ProviderManager(
        [Slow("slow", False), Fake("good", False)],
        tmp_path,
        max_retries=1,
        retry_base=0,
        min_interval=0,
        # Windows "spawn" must import pandas in each isolated worker.  Five
        # seconds keeps the test about provider timeout instead of cold-start I/O.
        request_timeout=5.0,
    )

    assert manager.call("get_stock_universe").iloc[0]["value"] == 1


def test_explicit_provider_order_is_honored(tmp_path: Path) -> None:
    manager = ProviderManager(
        [Fake("first", True), Fake("second", False)],
        tmp_path,
        max_retries=1,
        retry_base=0,
        min_interval=0,
    )

    assert manager.call("get_stock_universe", provider_names=["second"]).iloc[0]["value"] == 1


def test_reference_method_uses_fresh_local_cache_after_source_failure(tmp_path: Path) -> None:
    provider = Fake("source", False)
    manager = ProviderManager(
        [provider],
        tmp_path,
        max_retries=1,
        retry_base=0,
        min_interval=0,
        cache_ttl_seconds=60,
    )
    assert manager.call("get_stock_universe").iloc[0]["value"] == 1

    provider.fail = True

    assert manager.call("get_stock_universe").iloc[0]["value"] == 1


def test_intraday_snapshot_never_uses_provider_cache(tmp_path: Path) -> None:
    provider = Fake("source", False)
    manager = ProviderManager(
        [provider],
        tmp_path,
        max_retries=1,
        retry_base=0,
        min_interval=0,
        cache_ttl_seconds=60,
    )
    assert manager.call("get_intraday_snapshot", ["000001"]).iloc[0]["value"] == 1
    provider.fail = True

    with pytest.raises(DataProviderError, match="所有数据源均失败"):
        manager.call("get_intraday_snapshot", ["000001"])
