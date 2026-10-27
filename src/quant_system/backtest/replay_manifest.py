"""Immutable replay input manifest and fingerprint helpers (P1-3)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Any

from quant_system import __version__
from quant_system.exceptions import BacktestCapabilityError, DataProviderError


@dataclass(frozen=True)
class ReplayManifest:
    """Frozen inventory of inputs allowed during one replay run."""

    mode: str
    start_date: str
    end_date: str
    universe_version: str
    minute_data_hashes: tuple[str, ...]
    corporate_action_version: str
    config_hash: str
    software_version: str
    schema_version: int
    allow_network_providers: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    def to_payload(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["minute_data_hashes"] = list(self.minute_data_hashes)
        return payload

    @property
    def replay_manifest_hash(self) -> str:
        encoded = json.dumps(
            self.to_payload(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def build_replay_manifest(
    *,
    mode: str,
    start: date,
    end: date,
    universe_version: str,
    minute_data_hashes: list[str] | tuple[str, ...],
    corporate_action_version: str,
    config_hash: str,
    schema_version: int,
    allow_network_providers: bool = False,
    extra: dict[str, Any] | None = None,
) -> ReplayManifest:
    mode_text = mode if isinstance(mode, str) else str(mode)
    return ReplayManifest(
        mode=mode_text,
        start_date=start.isoformat(),
        end_date=end.isoformat(),
        universe_version=universe_version,
        minute_data_hashes=tuple(sorted(minute_data_hashes)),
        corporate_action_version=corporate_action_version,
        config_hash=config_hash,
        software_version=__version__,
        schema_version=int(schema_version),
        allow_network_providers=bool(allow_network_providers),
        extra=dict(extra or {}),
    )


def event_stream_hash(events: list[dict[str, Any]]) -> str:
    """Hash a sorted, canonical list of execution-related events."""

    normalized = sorted(
        events,
        key=lambda item: (
            str(item.get("event_time") or ""),
            str(item.get("event_type") or ""),
            str(item.get("client_order_id") or ""),
            str(item.get("sequence") or 0),
        ),
    )
    encoded = json.dumps(normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


class FrozenProviderGuard:
    """Wraps a callable provider so network-like fetches fail during replay."""

    def __init__(self, manifest: ReplayManifest) -> None:
        self.manifest = manifest
        self._closed = False

    def close_network(self) -> None:
        self._closed = True

    def guard(self, name: str, function: Callable[..., Any]) -> Callable[..., Any]:
        def _wrapped(*args: Any, **kwargs: Any) -> Any:
            if self._closed and not self.manifest.allow_network_providers:
                raise DataProviderError(
                    f"REPLAY_NETWORK_FORBIDDEN: 回放期间禁止外部 Provider 调用 ({name})"
                )
            return function(*args, **kwargs)

        return _wrapped

    def assert_ready_for_intraday(self, minute_bar_count: int) -> None:
        if self.manifest.mode == "INTRADAY_REALISTIC" and minute_bar_count <= 0:
            raise BacktestCapabilityError(
                "INTRADAY_CANONICAL_DATA_UNAVAILABLE: minute_bars 为空，拒绝回放"
            )
