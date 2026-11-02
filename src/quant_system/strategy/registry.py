from __future__ import annotations

from typing import Any, Protocol

import pandas as pd

from quant_system.constants import MarketRegime
from quant_system.strategy.chip_absorption_tail import ChipAbsorptionTailStrategy
from quant_system.strategy.tail_limit import Candidate, TailLimitStrategy


class StrategyLike(Protocol):
    def select(
        self,
        snapshots: pd.DataFrame,
        latest_features: pd.DataFrame,
        regime: MarketRegime,
        blacklist: set[str] | None = None,
        as_of_date: Any = None,
    ) -> list[Candidate]:
        ...


_REGISTRY: dict[str, type] = {
    "tail_limit_relay_v1": TailLimitStrategy,
    "chip_absorption_tail_v1": ChipAbsorptionTailStrategy,
}


def strategy_names() -> list[str]:
    return sorted(_REGISTRY)


def build_strategy(config: dict[str, Any]) -> StrategyLike:
    """按 config["name"] 或 strategy_id 构造策略；未知名称直接报错，不静默回退。"""
    name = str(config.get("name") or config.get("strategy_id") or "").strip()
    if not name:
        raise ValueError("策略配置缺少 name / strategy_id")
    cls = _REGISTRY.get(name)
    if cls is None:
        known = ", ".join(strategy_names())
        raise ValueError(f"未知策略 {name!r}；已注册: {known}")
    return cls(config)
