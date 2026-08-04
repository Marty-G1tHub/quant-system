from __future__ import annotations

import hashlib
import json
import logging
import multiprocessing
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

import pandas as pd

from quant_system.clock import iso_now, today
from quant_system.exceptions import DataProviderError, DataQualityError


class ProviderLike(Protocol):
    name: str

    def health_check(self) -> dict[str, Any]: ...


def _provider_process_target(
    connection: Any,
    function: Callable[..., pd.DataFrame],
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
) -> None:
    try:
        connection.send((True, function(*args, **kwargs), ""))
    except Exception as exc:
        connection.send((False, None, f"{type(exc).__name__}: {exc!r}"))
    finally:
        connection.close()


class ProviderManager:
    """按优先级调用数据源，带退避、节流、磁盘缓存和显式失败。"""

    CACHEABLE_METHODS = {
        "get_trade_calendar",
        "get_stock_universe",
        "get_stock_basic",
        "get_sector_mapping",
        "get_daily_bars",
        "get_index_bars",
    }

    def __init__(
        self,
        providers: list[ProviderLike],
        cache_dir: Path,
        max_retries: int = 3,
        retry_base: float = 1.0,
        min_interval: float = 0.5,
        request_timeout: float = 20.0,
        cache_ttl_seconds: int = 300,
    ) -> None:
        if not providers:
            raise ValueError("至少需要一个数据源")
        self.providers = providers
        self.cache_dir = cache_dir
        self.max_retries = max_retries
        self.retry_base = retry_base
        self.min_interval = min_interval
        if request_timeout <= 0:
            raise ValueError("request_timeout 必须大于 0")
        self.request_timeout = request_timeout
        if cache_ttl_seconds < 0:
            raise ValueError("cache_ttl_seconds 不得小于 0")
        self.cache_ttl_seconds = cache_ttl_seconds
        self._last_call: dict[str, float] = {}
        self.logger = logging.getLogger("data")

    def _invoke(
        self,
        function: Callable[..., pd.DataFrame],
        timeout_seconds: float,
        *args: Any,
        **kwargs: Any,
    ) -> pd.DataFrame:
        process_context = multiprocessing.get_context("spawn")
        parent_connection, child_connection = process_context.Pipe(duplex=False)
        worker = process_context.Process(
            target=_provider_process_target,
            args=(child_connection, function, args, kwargs),
            daemon=True,
            name="data-provider-call",
        )
        try:
            worker.start()
            child_connection.close()
            if not parent_connection.poll(timeout_seconds):
                worker.terminate()
                worker.join(timeout=5)
                if worker.is_alive():
                    worker.kill()
                    worker.join(timeout=5)
                raise TimeoutError(f"数据接口调用超过 {timeout_seconds:.1f} 秒并已终止")
            succeeded, payload, error = parent_connection.recv()
            worker.join(timeout=5)
        except TimeoutError:
            raise
        except (EOFError, OSError, RuntimeError, TypeError) as exc:
            if worker.is_alive():
                worker.terminate()
                worker.join(timeout=5)
            raise DataProviderError(f"数据接口隔离进程失败: {exc!r}") from exc
        finally:
            parent_connection.close()
            child_connection.close()
        if not succeeded:
            raise DataProviderError(error)
        return payload

    def _throttle(self, provider: str) -> None:
        elapsed = time.monotonic() - self._last_call.get(provider, 0.0)
        if elapsed < self.min_interval:
            time.sleep(self.min_interval - elapsed)
        self._last_call[provider] = time.monotonic()

    def _cache_path(
        self,
        provider: str,
        method: str,
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
    ) -> Path:
        payload = json.dumps(
            {"args": args, "kwargs": kwargs},
            ensure_ascii=False,
            sort_keys=True,
            default=str,
        ).encode("utf-8")
        digest = hashlib.sha256(payload).hexdigest()[:20]
        return self.cache_dir / "provider_cache" / provider / f"{method}_{digest}.json"

    @staticmethod
    def _write_cache(path: Path, frame: pd.DataFrame) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        frame.to_json(
            temporary,
            orient="table",
            date_format="iso",
            force_ascii=False,
            index=False,
        )
        temporary.replace(path)

    def _read_fresh_cache(self, path: Path) -> pd.DataFrame | None:
        if self.cache_ttl_seconds <= 0 or not path.exists():
            return None
        age_seconds = time.time() - path.stat().st_mtime
        if age_seconds < 0 or age_seconds > self.cache_ttl_seconds:
            return None
        try:
            frame = pd.read_json(path, orient="table")
        except (OSError, ValueError, TypeError) as exc:
            self.logger.error("provider cache unreadable path=%s error=%r", path, exc)
            return None
        if not isinstance(frame, pd.DataFrame) or frame.empty:
            self.logger.error("provider cache invalid path=%s", path)
            return None
        return frame

    def call(
        self,
        method: str,
        *args: Any,
        allow_empty: bool = False,
        provider_names: list[str] | None = None,
        max_attempts: int | None = None,
        timeout_seconds: float | None = None,
        allow_cache: bool = True,
        **kwargs: Any,
    ) -> pd.DataFrame:
        attempts = self.max_retries if max_attempts is None else max_attempts
        timeout = self.request_timeout if timeout_seconds is None else timeout_seconds
        if attempts <= 0:
            raise ValueError("max_attempts 必须大于 0")
        if timeout <= 0:
            raise ValueError("timeout_seconds 必须大于 0")
        providers = self.providers
        if provider_names is not None:
            by_name = {provider.name: provider for provider in self.providers}
            unknown = [name for name in provider_names if name not in by_name]
            if unknown:
                raise ValueError(f"未知数据源: {unknown}")
            providers = [by_name[name] for name in provider_names]
        failures: list[dict[str, str]] = []
        cache_paths: list[tuple[str, Path]] = []
        for provider in providers:
            fn: Callable[..., pd.DataFrame] = getattr(provider, method)
            cache_path = self._cache_path(provider.name, method, args, kwargs)
            if allow_cache and method in self.CACHEABLE_METHODS:
                cache_paths.append((provider.name, cache_path))
            for attempt in range(1, attempts + 1):
                try:
                    self._throttle(provider.name)
                    frame = self._invoke(fn, timeout, *args, **kwargs)
                    if not isinstance(frame, pd.DataFrame):
                        raise DataQualityError(f"{provider.name}.{method} 返回类型不是 DataFrame")
                    if frame.empty and not allow_empty:
                        raise DataQualityError(f"{provider.name}.{method} 返回空数据")
                    self.logger.info(
                        "provider success method=%s rows=%s",
                        method,
                        len(frame),
                        extra={"source": provider.name},
                    )
                    if allow_cache and method in self.CACHEABLE_METHODS:
                        try:
                            self._write_cache(cache_path, frame)
                        except (OSError, ValueError, TypeError) as exc:
                            self.logger.error(
                                "provider cache write failed path=%s error=%r", cache_path, exc
                            )
                    return frame
                except (
                    DataProviderError,
                    DataQualityError,
                    TimeoutError,
                    OSError,
                    ValueError,
                    KeyError,
                ) as exc:
                    failures.append(
                        {"provider": provider.name, "attempt": str(attempt), "error": repr(exc)}
                    )
                    self.logger.warning(
                        "provider failure method=%s attempt=%s error=%r",
                        method,
                        attempt,
                        exc,
                        extra={"source": provider.name},
                    )
                    if attempt < attempts:
                        time.sleep(self.retry_base * (2 ** (attempt - 1)))
        for provider_name, cache_path in cache_paths:
            cached = self._read_fresh_cache(cache_path)
            if cached is not None:
                self.logger.warning(
                    "provider cache fallback method=%s rows=%s path=%s",
                    method,
                    len(cached),
                    cache_path,
                    extra={"source": provider_name},
                )
                return cached
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        evidence = self.cache_dir / f"provider_failure_{method}_{today().isoformat()}.json"
        evidence.write_text(
            json.dumps(
                {"method": method, "time": iso_now(), "failures": failures},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        raise DataProviderError(f"所有数据源均失败: {method}; 证据: {evidence}")

    def health_check(self) -> list[dict[str, Any]]:
        results = []
        for provider in self.providers:
            try:
                results.append(provider.health_check())
            except Exception as exc:
                results.append({"provider": provider.name, "ok": False, "error": repr(exc)})
        return results
