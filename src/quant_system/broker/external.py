from __future__ import annotations

import importlib
import os
import subprocess
from collections.abc import Callable
from typing import Any, cast

from quant_system.broker.base import Broker, OrderRequest
from quant_system.constants import Side
from quant_system.database import Database
from quant_system.exceptions import LiveTradingSafetyError
from quant_system.risk.kill_switch import read_kill_switches
from quant_system.settings import Settings


def _process_running(process_name: str) -> bool:
    """Check an exact Windows executable name without starting or importing a client."""

    if os.name != "nt" or not process_name.strip():
        return False
    try:
        completed = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {process_name.strip()}", "/FO", "CSV", "/NH"],
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    raw = completed.stdout or b""
    output = raw.decode("utf-8", errors="ignore")
    if process_name.lower() not in output.lower():
        output = raw.decode("gb18030", errors="ignore")
    return completed.returncode == 0 and process_name.lower() in output.lower()


def live_readiness(
    settings: Settings, *, allow_sell: bool = False, query_only: bool = False
) -> dict[str, Any]:
    """Return every generic live-trading safety condition without importing the adapter."""

    live = settings.broker.get("live", {})
    runtime = settings.resolve(settings.app.paths.runtime)
    process_name = str(live.get("client_process_name") or "").strip()
    require_process = bool(live.get("require_client_process", True))
    kill_switches = read_kill_switches(runtime)
    switch_allows_action = query_only or (
        not kill_switches.blocks_all_orders and (allow_sell or not kill_switches.blocks_new_entries)
    )
    conditions = {
        "broker_mode_live": str(settings.broker.get("mode", "paper")).lower() == "live",
        "app_live_trading": bool(settings.app.live_trading),
        "live_adapter_enabled": bool(live.get("enabled")),
        "environment_confirmed": os.getenv("QUANT_LIVE_CONFIRM", "").strip().upper() == "YES",
        "account_environment_matches": bool(str(live.get("account_id") or "").strip())
        and os.getenv("QUANT_LIVE_ACCOUNT_ID", "").strip()
        == str(live.get("account_id") or "").strip(),
        "confirmation_lock_exists": (runtime / "live_trading.lock").is_file(),
        "adapter_module_configured": bool(str(live.get("adapter_module") or "").strip()),
        "adapter_factory_configured": bool(str(live.get("adapter_factory") or "").strip()),
        "client_process_running": (not require_process)
        or (bool(process_name) and _process_running(process_name)),
        "kill_switch_allows_action": switch_allows_action,
    }
    return {
        "ready": all(conditions.values()),
        "conditions": conditions,
        "kill_switch": kill_switches.blocks_new_entries,
        "kill_switches": kill_switches.to_dict(),
        "allow_sell": allow_sell,
        "adapter_module": str(live.get("adapter_module") or ""),
        "client_process_name": process_name,
    }


class ExternalLiveBroker(Broker):
    """Fail-closed gateway for a separately installed broker/client adapter.

    The configured factory is imported only after all static safety checks pass. It must
    accept keyword arguments ``database`` and ``settings`` and return a ``Broker``.
    """

    def __init__(self, database: Database, settings: Settings) -> None:
        self.database = database
        self.settings = settings
        self._implementation: Broker | None = None

    @property
    def connected(self) -> bool:
        return bool(self._implementation and self._implementation.connected)

    def _assert_ready(self, *, allow_sell: bool = False) -> None:
        readiness = live_readiness(self.settings, allow_sell=allow_sell)
        if readiness["ready"]:
            return
        failed = [name for name, ok in readiness["conditions"].items() if not ok]
        raise LiveTradingSafetyError("实盘安全门未满足: " + ", ".join(failed))

    def _load_implementation(self) -> Broker:
        if self._implementation is not None:
            return self._implementation
        # Connecting is read-only and must remain possible during KILL_SWITCH so that
        # positions can be queried, orders cancelled, and necessary exits submitted.
        readiness = live_readiness(self.settings, query_only=True)
        if not readiness["ready"]:
            failed = [name for name, ok in readiness["conditions"].items() if not ok]
            raise LiveTradingSafetyError("实盘安全门未满足: " + ", ".join(failed))
        live = self.settings.broker["live"]
        module_name = str(live["adapter_module"])
        factory_name = str(live["adapter_factory"])
        try:
            module = importlib.import_module(module_name)
            factory = cast(Callable[..., object], getattr(module, factory_name))
            implementation = factory(database=self.database, settings=dict(live))
        except (ImportError, AttributeError, TypeError) as exc:
            raise LiveTradingSafetyError(
                f"无法加载实盘适配器 {module_name}.{factory_name}: {exc}"
            ) from exc
        if not isinstance(implementation, Broker):
            raise LiveTradingSafetyError("实盘适配器工厂必须返回 Broker 实例")
        self._implementation = implementation
        return implementation

    def _broker(self) -> Broker:
        if self._implementation is None:
            raise LiveTradingSafetyError("实盘适配器尚未连接")
        return self._implementation

    def connect(self) -> None:
        broker = self._load_implementation()
        broker.connect()
        health = broker.health_check()
        configured = str(self.settings.broker["live"].get("account_id") or "")
        actual = str(health.get("account_id") or "")
        if not bool(health.get("ok")) or actual != configured:
            broker.disconnect()
            self._implementation = None
            raise LiveTradingSafetyError("实盘账户连接失败或账户 ID 与配置不一致")

    def disconnect(self) -> None:
        if self._implementation is not None:
            self._implementation.disconnect()

    def health_check(self) -> dict[str, Any]:
        readiness = live_readiness(self.settings)
        if self._implementation is None:
            return {"broker": "external_live", "ok": False, "readiness": readiness}
        health = self._implementation.health_check()
        return {**health, "broker": "external_live", "readiness": readiness}

    def get_account(self) -> dict[str, float]:
        return self._broker().get_account()

    def get_positions(self) -> list[dict[str, Any]]:
        return self._broker().get_positions()

    def get_orders(self) -> list[dict[str, Any]]:
        return self._broker().get_orders()

    def get_trades(self) -> list[dict[str, Any]]:
        return self._broker().get_trades()

    def place_order(self, request: OrderRequest) -> dict[str, Any]:
        self._assert_ready(allow_sell=request.side == Side.SELL)
        return self._broker().place_order(request)

    def cancel_order(self, order_id: str) -> bool:
        return self._broker().cancel_order(order_id)

    def cancel_all(self) -> int:
        return self._broker().cancel_all()

    def sync_account(self) -> dict[str, float]:
        return self._broker().sync_account()
