from __future__ import annotations

from dataclasses import dataclass

from quant_system.broker.base import Broker
from quant_system.broker.external import ExternalLiveBroker
from quant_system.broker.paper import PaperBroker
from quant_system.data.provider_manager import ProviderManager
from quant_system.data.providers import AkShareProvider, BaoStockProvider, TencentProvider
from quant_system.database import Database
from quant_system.exceptions import ConfigurationError
from quant_system.notification import ConsoleNotifier, FileNotifier, NotificationManager
from quant_system.settings import Settings


@dataclass
class AppContext:
    settings: Settings
    database: Database
    providers: ProviderManager
    broker: Broker
    notifier: NotificationManager


def build_broker(settings: Settings, database: Database) -> Broker:
    mode = str(settings.broker.get("mode", "paper")).strip().lower()
    if mode == "paper":
        if settings.app.live_trading:
            raise ConfigurationError("broker.mode=paper 与 LIVE_TRADING=true 冲突，禁止混用")
        return PaperBroker(database, settings.broker["paper"], settings.app.initial_cash)
    if mode == "live":
        return ExternalLiveBroker(database, settings)
    raise ConfigurationError(f"不支持 broker.mode={mode!r}")


def build_context(settings: Settings) -> AppContext:
    database = Database(settings.database_path)
    provider_registry = {
        "akshare": AkShareProvider(),
        "baostock": BaoStockProvider(),
        "tencent": TencentProvider(),
    }
    configured_order = [
        str(settings.data["primary_provider"]),
        *(str(item) for item in settings.data["fallback_providers"]),
        *provider_registry,
    ]
    provider_order = list(dict.fromkeys(configured_order))
    providers = ProviderManager(
        [provider_registry[name] for name in provider_order],
        settings.resolve(settings.app.paths.cache),
        int(settings.data["max_retries"]),
        float(settings.data["retry_base_seconds"]),
        float(settings.data["minimum_request_interval_seconds"]),
        float(settings.data["request_timeout_seconds"]),
        int(settings.data["cache_ttl_seconds"]),
    )
    broker = build_broker(settings, database)
    notifier = NotificationManager(
        [
            ConsoleNotifier(),
            FileNotifier(settings.resolve(settings.app.paths.runtime) / "notifications.jsonl"),
        ]
    )
    return AppContext(settings, database, providers, broker, notifier)
