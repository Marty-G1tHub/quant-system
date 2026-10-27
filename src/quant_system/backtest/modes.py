from __future__ import annotations

from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Any

import pandas as pd

from quant_system.backtest.replay_manifest import (
    FrozenProviderGuard,
    ReplayManifest,
    build_replay_manifest,
)
from quant_system.exceptions import BacktestCapabilityError


class BacktestMode(StrEnum):
    INTRADAY_REALISTIC = "INTRADAY_REALISTIC"
    DAILY_PROXY = "DAILY_PROXY"


def prepare_intraday_replay(
    *,
    start: date,
    end: date,
    config_hash: str,
    schema_version: int,
    validated_minute_rows: int,
    universe_version: str = "none",
    minute_data_hashes: list[str] | None = None,
    corporate_action_version: str = "none",
) -> tuple[ReplayManifest, FrozenProviderGuard]:
    """Build frozen manifest and close network providers before any replay work."""

    manifest = build_replay_manifest(
        mode=BacktestMode.INTRADAY_REALISTIC.value,
        start=start,
        end=end,
        universe_version=universe_version,
        minute_data_hashes=minute_data_hashes or [],
        corporate_action_version=corporate_action_version,
        config_hash=config_hash,
        schema_version=schema_version,
        allow_network_providers=False,
        extra={"validated_minute_rows": validated_minute_rows},
    )
    guard = FrozenProviderGuard(manifest)
    guard.close_network()
    if validated_minute_rows <= 0:
        raise BacktestCapabilityError(
            "INTRADAY_CANONICAL_DATA_UNAVAILABLE:"
            f"replay_manifest_hash={manifest.replay_manifest_hash};"
            "validated_rows=0;网络 Provider 已禁用；未执行 DAILY_PROXY 降级。"
        )
    return manifest, guard


def run_backtest_mode(
    mode: BacktestMode,
    bars: pd.DataFrame,
    output_dir: Path,
    initial_cash: float,
    **kwargs: Any,
) -> dict[str, Any]:
    """Dispatch without ever degrading an intraday request to the daily proxy."""

    if mode == BacktestMode.DAILY_PROXY:
        from quant_system.backtest.engine import run_daily_proxy_backtest

        return run_daily_proxy_backtest(bars, output_dir, initial_cash, **kwargs)

    start = kwargs.get("start")
    end = kwargs.get("end")
    if not isinstance(start, date) or not isinstance(end, date):
        raise BacktestCapabilityError(
            "INTRADAY_REALISTIC 需要明确的 start/end 交易日以构建 ReplayManifest"
        )
    validated_rows = int(kwargs.get("validated_minute_rows") or 0)
    manifest, _guard = prepare_intraday_replay(
        start=start,
        end=end,
        config_hash=str(kwargs.get("config_hash") or "unknown"),
        schema_version=int(kwargs.get("schema_version") or 0),
        validated_minute_rows=validated_rows,
        universe_version=str(kwargs.get("universe_version") or "none"),
        minute_data_hashes=list(kwargs.get("minute_data_hashes") or []),
        corporate_action_version=str(kwargs.get("corporate_action_version") or "none"),
    )

    # Skeleton path: VALID minute_bars already in SQLite (no TailLimit / no network).
    database = kwargs.get("database")
    if database is not None:
        from quant_system.backtest.intraday_replay import run_frozen_intraday_replay

        paper_config = dict(kwargs.get("paper_config") or {})
        return run_frozen_intraday_replay(
            database,
            start=start,
            end=end,
            initial_cash=float(initial_cash),
            paper_config=paper_config,
            config_hash=str(kwargs.get("config_hash") or "unknown"),
            schema_version=int(kwargs.get("schema_version") or 0),
            output_dir=output_dir,
            order_plan=kwargs.get("order_plan"),
            participation_rate=float(kwargs.get("participation_rate") or 0.05),
            universe_version=str(kwargs.get("universe_version") or "none"),
            corporate_action_version=str(kwargs.get("corporate_action_version") or "none"),
            entry_strategy=str(kwargs.get("entry_strategy") or "none_skeleton"),
            strategy_config=kwargs.get("strategy_config"),
            regime=kwargs.get("regime") or "NEUTRAL",
            strategy_id=str(kwargs.get("strategy_id") or "tail_limit_relay_v1"),
        )

    # Shared strategy event engine is not fully wired; fail closed after freeze checks.
    raise BacktestCapabilityError(
        "INTRADAY_REALISTIC_ENGINE_NOT_READY:"
        f"replay_manifest_hash={manifest.replay_manifest_hash};"
        f"validated_minute_rows={validated_rows};"
        "输入已冻结且禁止网络 Provider，但共享策略端到端回放引擎尚未接通；"
        "传入 database 可走冻结骨架回放；未执行 DAILY_PROXY 降级。"
    )
