from datetime import date, timedelta
from pathlib import Path

import pytest

from quant_system.data.provider_manager import ProviderManager
from quant_system.data.providers.akshare_provider import AkShareProvider
from quant_system.data.providers.baostock_provider import BaoStockProvider
from quant_system.data.providers.tencent_provider import TencentProvider


@pytest.mark.network
def test_public_history_with_production_fallback(tmp_path: Path) -> None:
    end = date.today()
    manager = ProviderManager(
        [AkShareProvider(), BaoStockProvider()],
        tmp_path / "cache",
        max_retries=1,
        retry_base=0,
        min_interval=0,
    )
    frame = manager.call("get_daily_bars", "000001", end - timedelta(days=30), end)
    assert not frame.empty
    assert {"symbol", "trade_date", "open", "close", "data_source", "fetched_at"}.issubset(
        frame.columns
    )


@pytest.mark.network
def test_tencent_candidate_snapshot() -> None:
    frame = TencentProvider().get_intraday_snapshot(["000001", "600000"])
    assert set(frame["symbol"]) == {"000001", "600000"}
    assert (frame["data_source"] == "tencent").all()
    assert frame["event_time"].notna().all()
