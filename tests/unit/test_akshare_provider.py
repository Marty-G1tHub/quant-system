from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from quant_system.data.providers import akshare_provider
from quant_system.data.providers.akshare_provider import AkShareProvider
from quant_system.exceptions import DataQualityError


def test_limit_up_pool_rejects_current_date_before_auction(monkeypatch) -> None:
    current = datetime(2026, 7, 28, 0, 12, tzinfo=ZoneInfo("Asia/Shanghai"))
    monkeypatch.setattr(akshare_provider, "now", lambda: current)
    provider = AkShareProvider()

    with pytest.raises(DataQualityError, match="09:25 前"):
        provider.get_limit_up_pool(current.date())


def test_snapshot_rejects_outside_trading_window(monkeypatch) -> None:
    current = datetime(2026, 7, 29, 0, 49, tzinfo=ZoneInfo("Asia/Shanghai"))
    monkeypatch.setattr(akshare_provider, "now", lambda: current)

    with pytest.raises(DataQualityError, match="非交易窗口"):
        AkShareProvider().get_intraday_snapshot(["000001"])
