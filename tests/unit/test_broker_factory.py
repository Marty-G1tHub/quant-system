from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from quant_system.broker.base import Broker, OrderRequest
from quant_system.broker.external import ExternalLiveBroker, live_readiness
from quant_system.broker.paper import PaperBroker
from quant_system.constants import Side
from quant_system.database import Database
from quant_system.exceptions import ConfigurationError, LiveTradingSafetyError
from quant_system.jobs.context import build_broker, build_context
from quant_system.jobs.tasks import smoke_test
from quant_system.settings import load_settings


def _settings() -> object:
    return load_settings().model_copy(deep=True)


def test_factory_uses_paper_by_default(tmp_path: Path) -> None:
    settings = _settings()

    broker = build_broker(settings, Database(tmp_path / "paper.db"))

    assert isinstance(broker, PaperBroker)
    assert broker.connected is False


def test_factory_rejects_unknown_mode(tmp_path: Path) -> None:
    settings = _settings()
    settings.broker["mode"] = "unsupported"

    with pytest.raises(ConfigurationError, match="不支持 broker.mode"):
        build_broker(settings, Database(tmp_path / "conflict.db"))


def test_factory_builds_live_gateway_without_importing_adapter(tmp_path: Path) -> None:
    settings = _settings()
    settings.app.live_trading = True
    settings.broker["mode"] = "live"

    broker = build_broker(settings, Database(tmp_path / "live.db"))

    assert isinstance(broker, ExternalLiveBroker)
    assert broker.connected is False


def test_factory_rejects_mixed_paper_and_live_flags(tmp_path: Path) -> None:
    settings = _settings()
    settings.app.live_trading = True

    with pytest.raises(ConfigurationError, match="禁止混用"):
        build_broker(settings, Database(tmp_path / "mixed.db"))


class _FakeLiveBroker(Broker):
    def __init__(self, account_id: str = "ACCOUNT-1") -> None:
        self._connected = False
        self.account_id = account_id
        self.requests: list[OrderRequest] = []

    @property
    def connected(self) -> bool:
        return self._connected

    def connect(self) -> None:
        self._connected = True

    def disconnect(self) -> None:
        self._connected = False

    def health_check(self) -> dict[str, Any]:
        return {"ok": self._connected, "account_id": self.account_id}

    def get_account(self) -> dict[str, float]:
        return {"cash": 100_000.0, "equity": 100_000.0, "market_value": 0.0}

    def get_positions(self) -> list[dict[str, Any]]:
        return []

    def get_orders(self) -> list[dict[str, Any]]:
        return []

    def get_trades(self) -> list[dict[str, Any]]:
        return []

    def place_order(self, request: OrderRequest) -> dict[str, Any]:
        self.requests.append(request)
        return {"client_order_id": request.client_order_id, "status": "SUBMITTED"}

    def cancel_order(self, order_id: str) -> bool:
        return True

    def cancel_all(self) -> int:
        return 0

    def sync_account(self) -> dict[str, float]:
        return self.get_account()


def _enable_live(settings: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    settings.app.live_trading = True
    settings.app.paths.runtime = tmp_path / "runtime"
    settings.broker["mode"] = "live"
    settings.broker["live"].update(
        {
            "enabled": True,
            "adapter_module": "fake_live_adapter",
            "adapter_factory": "create_broker",
            "account_id": "ACCOUNT-1",
            "require_client_process": False,
        }
    )
    settings.resolve(settings.app.paths.runtime).mkdir(parents=True, exist_ok=True)
    (settings.resolve(settings.app.paths.runtime) / "live_trading.lock").touch()
    monkeypatch.setenv("QUANT_LIVE_CONFIRM", "YES")
    monkeypatch.setenv("QUANT_LIVE_ACCOUNT_ID", "ACCOUNT-1")


def test_live_gateway_requires_all_safety_confirmations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings()
    settings.app.live_trading = True
    settings.broker["mode"] = "live"
    broker = ExternalLiveBroker(Database(tmp_path / "gate.db"), settings)

    readiness = live_readiness(settings)

    assert readiness["ready"] is False
    with pytest.raises(LiveTradingSafetyError, match="实盘安全门未满足"):
        broker.connect()


def test_live_gateway_loads_verified_broker_and_rechecks_kill_switch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings()
    _enable_live(settings, monkeypatch, tmp_path)
    implementation = _FakeLiveBroker()
    module = SimpleNamespace(create_broker=lambda **_: implementation)
    monkeypatch.setattr("quant_system.broker.external.importlib.import_module", lambda _: module)
    broker = ExternalLiveBroker(Database(tmp_path / "live.db"), settings)
    broker.connect()
    buy = OrderRequest("buy-1", None, "600000", Side.BUY, 100, 10.0)
    sell = OrderRequest("sell-1", None, "600000", Side.SELL, 100, 10.0)

    assert broker.connected is True
    assert broker.place_order(buy)["status"] == "SUBMITTED"
    (settings.resolve(settings.app.paths.runtime) / "KILL_SWITCH").touch()
    with pytest.raises(LiveTradingSafetyError, match="kill_switch_allows_action"):
        broker.place_order(buy)
    assert broker.place_order(sell)["status"] == "SUBMITTED"
    reconnect_under_kill = ExternalLiveBroker(Database(tmp_path / "kill.db"), settings)
    reconnect_under_kill.connect()
    assert reconnect_under_kill.connected is True

    (settings.resolve(settings.app.paths.runtime) / "KILL_SWITCH").unlink()
    (settings.resolve(settings.app.paths.runtime) / "KILL_ALL_ORDERS").touch()
    with pytest.raises(LiveTradingSafetyError, match="kill_switch_allows_action"):
        broker.place_order(sell)
    reconnect_under_kill_all = ExternalLiveBroker(Database(tmp_path / "kill-all.db"), settings)
    reconnect_under_kill_all.connect()
    assert reconnect_under_kill_all.connected is True


def test_live_gateway_rejects_connected_wrong_account(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings()
    _enable_live(settings, monkeypatch, tmp_path)
    module = SimpleNamespace(create_broker=lambda **_: _FakeLiveBroker("WRONG"))
    monkeypatch.setattr("quant_system.broker.external.importlib.import_module", lambda _: module)
    broker = ExternalLiveBroker(Database(tmp_path / "wrong.db"), settings)

    with pytest.raises(LiveTradingSafetyError, match="账户 ID"):
        broker.connect()


def test_smoke_test_refuses_non_paper_mode() -> None:
    context = SimpleNamespace(settings=SimpleNamespace(broker={"mode": "unsupported"}))

    with pytest.raises(ConfigurationError, match="Paper"):
        smoke_test(context)


def test_context_honors_configured_general_provider_order() -> None:
    settings = _settings()
    settings.data["primary_provider"] = "baostock"
    settings.data["fallback_providers"] = ["akshare"]

    context = build_context(settings)

    assert [provider.name for provider in context.providers.providers] == [
        "baostock",
        "akshare",
        "tencent",
    ]
