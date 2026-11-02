from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from datetime import date, datetime, time
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

from quant_system.clock import today
from quant_system.constants import MarketRegime
from quant_system.strategy.st_rule import classify_row, entry_block_reason

_SHANGHAI = ZoneInfo("Asia/Shanghai")


def _finite_number(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _finite_or_none(value: Any) -> float | None:
    number = _finite_number(value, default=float("nan"))
    return None if not math.isfinite(number) else number


@dataclass(frozen=True)
class Candidate:
    symbol: str
    name: str
    total_score: float
    scores: dict[str, float]
    reasons: list[str]
    warnings: list[str]
    theoretical_limit: float
    current_price: float
    recommended_position: float
    auto_order_allowed: bool
    data_time: str
    data_source: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ChipAbsorptionTailStrategy:
    """
    底部筹码承接 + 尾盘确认选股（订单流思路的可量化代理版）。

    与 TailLimitStrategy（涨停接力）不同：本策略寻找大跌后横盘、
    现价贴近筹码峰、套牢比例偏高、VWAP 走平且尾盘站稳支撑的标的。

    无 Level-2 时“大单”只能弱代理，结果会带 warnings，不假装已验证。
    """

    def __init__(self, config: dict[str, Any]) -> None:
        self.config = config

    def select(
        self,
        snapshots: pd.DataFrame,
        latest_features: pd.DataFrame,
        regime: MarketRegime,
        blacklist: set[str] | None = None,
        as_of_date: date | None = None,
    ) -> list[Candidate]:
        if regime in {MarketRegime.RISK_OFF, MarketRegime.HALT}:
            return []
        blacklist = blacklist or set()
        merged = snapshots.merge(
            latest_features, on="symbol", how="left", suffixes=("", "_feature")
        )
        results: list[Candidate] = []
        for row in merged.to_dict(orient="records"):
            candidate = self._score(row, regime, blacklist, as_of_date or today())
            if candidate and candidate.total_score >= float(self.config["minimum_score"]):
                results.append(candidate)
        results.sort(key=lambda item: (-item.total_score, item.symbol))
        return results[: int(self.config["max_candidates"])]

    def _score(
        self,
        row: dict[str, Any],
        regime: MarketRegime,
        blacklist: set[str],
        as_of_date: date,
    ) -> Candidate | None:
        del as_of_date  # 日频规则不依赖本地涨跌停价；保留签名与基线策略一致
        symbol, name = str(row.get("symbol", "")), str(row.get("name", ""))
        if (
            not symbol
            or symbol in blacklist
            or str(row.get("status") or "active").lower() != "active"
        ):
            return None
        if entry_block_reason(classify_row(row), bool(self.config.get("exclude_st", True))):
            return None
        listing_days = row.get("listing_trading_days")
        if listing_days is None or pd.isna(listing_days):
            return None
        if int(listing_days) < int(self.config.get("minimum_listing_days", 60)):
            return None
        if self.config.get("exclude_bse", True) and symbol.startswith(("8", "4", "92")):
            return None

        price = _finite_number(row.get("price"))
        open_price = _finite_number(row.get("open"), price)
        low = _finite_number(row.get("low"), price)
        amount = _finite_number(row.get("amount"))
        data_time = row.get("event_time")
        data_source = row.get("data_source")
        if not isinstance(data_time, str) or not data_time.strip():
            return None
        if not isinstance(data_source, str) or not data_source.strip():
            return None
        if price <= 0 or open_price <= 0 or int(_finite_number(row.get("is_suspended"))):
            return None
        if amount < float(self.config["minimum_amount"]):
            return None
        if not self._is_tail_session(data_time):
            return None

        return_60d = _finite_or_none(row.get("return_60d"))
        amplitude_10d = _finite_or_none(row.get("amplitude_10d"))
        if amplitude_10d is None:
            amplitude_10d = _finite_or_none(row.get("amplitude"))
        loss_ratio = _finite_or_none(row.get("chip_loss_ratio"))
        dist_to_peak = _finite_or_none(row.get("chip_dist_to_peak"))
        peak_price = _finite_or_none(row.get("chip_peak_price"))
        avg_cost = _finite_or_none(row.get("chip_avg_cost"))
        vwap_flat_std = _finite_or_none(row.get("vwap_flat_std"))
        daily_vwap = _finite_or_none(row.get("daily_vwap"))
        session_vwap = _finite_or_none(row.get("session_vwap"))
        vwap = session_vwap if session_vwap is not None else daily_vwap

        min_drawdown = float(self.config.get("min_return_60d", -0.25))
        max_amplitude = float(self.config.get("max_amplitude_10d", 0.18))
        min_loss_ratio = float(self.config.get("min_chip_loss_ratio", 0.55))
        max_peak_dist = float(self.config.get("max_abs_dist_to_peak", 0.08))
        max_vwap_flat = float(self.config.get("max_vwap_flat_std", 0.02))

        # 缺关键筹码/结构字段 → 不进候选（宁缺毋滥，不猜）
        if (
            return_60d is None
            or amplitude_10d is None
            or loss_ratio is None
            or dist_to_peak is None
            or vwap_flat_std is None
            or vwap is None
            or peak_price is None
        ):
            return None
        if return_60d > min_drawdown:
            return None
        if amplitude_10d > max_amplitude:
            return None
        if loss_ratio < min_loss_ratio:
            return None
        if abs(dist_to_peak) > max_peak_dist:
            return None
        if vwap_flat_std > max_vwap_flat:
            return None
        if price < vwap:
            return None
        if price < open_price * float(self.config.get("min_close_vs_open", 0.995)):
            return None
        # 支撑用靠近现价的筹码峰；平均成本常在上方套牢区，不能当支撑，否则底部形态全被误杀
        support = peak_price
        haircut = float(self.config.get("support_cost_haircut", 0.98))
        if avg_cost is not None and avg_cost <= price * 1.02:
            support = max(support, avg_cost * haircut)
        if low < support * float(self.config.get("max_intraday_break_support", 0.97)):
            return None

        warnings: list[str] = ["Level-2 大单未验证，仅用尾盘价量弱代理"]
        large_order_proxy = _finite_number(row.get("tail_volume_ratio"), 1.0)
        if large_order_proxy < float(self.config.get("min_tail_volume_ratio", 0.8)):
            warnings.append("尾盘量能偏弱")
            return None

        weights = self.config["weights"]
        structure = min(
            float(weights["structure"]),
            max(0.0, (-return_60d - 0.2) * 80) + max(0.0, (max_amplitude - amplitude_10d) * 100),
        )
        chips = min(
            float(weights["chips"]),
            max(0.0, (loss_ratio - 0.5) * 80)
            + max(0.0, (max_peak_dist - abs(dist_to_peak)) * 200),
        )
        equilibrium = min(
            float(weights["equilibrium"]),
            max(0.0, (max_vwap_flat - vwap_flat_std) / max_vwap_flat * float(weights["equilibrium"])),
        )
        tail = min(
            float(weights["tail"]),
            max(0.0, (price / vwap - 1.0) * 500) + max(0.0, (price / open_price - 1.0) * 200),
        )
        market = (
            float(weights["market"])
            if regime == MarketRegime.RISK_ON
            else float(weights["market"]) * 0.6
        )
        quality = min(
            float(weights["quality"]),
            10.0 if math.isfinite(_finite_number(row.get("chip_concentration"), float("nan"))) else 3.0,
        )
        scores = {
            "market": market,
            "structure": structure,
            "chips": chips,
            "equilibrium": equilibrium,
            "tail": tail,
            "quality": quality,
        }
        total = max(0.0, min(100.0, sum(scores.values())))
        multiplier = (
            1.0
            if regime == MarketRegime.RISK_ON
            else float(self.config["position"]["neutral_multiplier"])
        )
        position = min(
            float(self.config["position"]["per_symbol_target"]) * multiplier,
            float(self.config["position"]["per_symbol_absolute_max"]),
        )
        reasons = [
            "大跌后横盘结构",
            f"套牢比例约 {loss_ratio:.0%}",
            "贴近筹码峰且 VWAP 走平",
            "尾盘站上 VWAP/支撑",
            f"市场状态 {regime.value}",
        ]
        # 无 L2 时不允许自动下单
        auto_order_allowed = False
        return Candidate(
            symbol,
            name,
            round(total, 2),
            {key: round(value, 2) for key, value in scores.items()},
            reasons,
            warnings,
            0.0,
            price,
            position,
            auto_order_allowed,
            data_time,
            data_source,
        )

    def _is_tail_session(self, event_time: str) -> bool:
        start = time(
            int(self.config.get("tail_start_hour", 14)),
            int(self.config.get("tail_start_minute", 30)),
        )
        try:
            parsed = datetime.fromisoformat(event_time)
        except ValueError:
            return False
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=_SHANGHAI)
        local = parsed.astimezone(_SHANGHAI).time()
        return local >= start
