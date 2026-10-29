from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from datetime import date
from typing import Any

import pandas as pd

from quant_system.clock import today
from quant_system.constants import MarketRegime
from quant_system.strategy.st_rule import classify_row, entry_block_reason
from quant_system.strategy.trading_rules import limit_prices, price_limit_rule


def _finite_number(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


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


class TailLimitStrategy:
    """用于验证系统的可解释尾盘涨停接力基线，不构成收益承诺。"""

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
        symbol, name = str(row.get("symbol", "")), str(row.get("name", ""))
        if (
            not symbol
            or symbol in blacklist
            or str(row.get("status") or "active").lower() != "active"
        ):
            return None
        # ST 硬规则：ST / *ST / 退市整理 / 状态未知一律不进入候选（exclude_st 默认 true）。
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
        previous = _finite_number(row.get("prev_close"))
        amount = _finite_number(row.get("amount"))
        turnover = _finite_number(row.get("turnover"))
        data_time = row.get("event_time")
        data_source = row.get("data_source")
        if not isinstance(data_time, str) or not data_time.strip():
            return None
        if not isinstance(data_source, str) or not data_source.strip():
            return None
        if price <= 0 or previous <= 0 or int(_finite_number(row.get("is_suspended"))):
            return None
        if amount < float(self.config["minimum_amount"]):
            return None
        list_date_value = row.get("list_date")
        try:
            parsed_list_date = (
                date.fromisoformat(str(list_date_value)[:10])
                if list_date_value is not None and not pd.isna(list_date_value)
                else None
            )
        except ValueError:
            return None
        rule = price_limit_rule(
            symbol,
            name,
            as_of_date,
            parsed_list_date,
            int(listing_days),
            self.config.get("trading_rules"),
        )
        theoretical, _ = limit_prices(previous, rule)
        if theoretical is None:
            return None
        source_limit = _finite_number(row.get("limit_up"))
        warnings: list[str] = []
        if source_limit and abs(source_limit - theoretical) > 0.011:
            warnings.append("数据源涨停价与本地规则不一致")
            return None
        distance = price / theoretical if theoretical else 0
        high = _finite_number(row.get("high"), price)
        low = _finite_number(row.get("low"), price)
        high_ratio = high / theoretical if theoretical else 0
        if distance < float(self.config["near_limit_ratio"]) and high_ratio < 0.995:
            return None
        if abs(high - low) < 0.001 and turnover < float(self.config["one_word_max_turnover"]):
            warnings.append("一字涨停，成交概率低")
            return None
        weights = self.config["weights"]
        trend = min(
            float(weights["trend"]),
            max(0.0, (_finite_number(row.get("return_20d")) + 0.05) * 100),
        )
        price_action = min(float(weights["price_action"]), max(0.0, (distance - 0.95) * 500))
        liquidity = min(
            float(weights["liquidity"]), 8 + min(8, amount / 200_000_000) + min(4, turnover / 5)
        )
        sector = min(
            float(weights["sector"]),
            max(0.0, 7.5 + _finite_number(row.get("sector_change_pct"))),
        )
        quality = min(float(weights["quality"]), 10.0 if pd.notna(row.get("ma20")) else 3.0)
        market = (
            float(weights["market"])
            if regime == MarketRegime.RISK_ON
            else float(weights["market"]) * 0.6
        )
        risk_penalty = 0.0
        volatility = _finite_number(row.get("volatility20"))
        drawdown = _finite_number(row.get("max_drawdown20"))
        gap = abs(_finite_number(row.get("gap")))
        consecutive = int(_finite_number(row.get("consecutive_limit_ups")))
        if volatility > 0.65:
            risk_penalty += 8
            warnings.append("波动率过高")
        if drawdown < -0.15:
            risk_penalty += 6
            warnings.append("近期回撤较大")
        if gap > 0.08:
            risk_penalty += 8
            warnings.append("极端跳空")
        if consecutive > int(self.config["max_consecutive_limit_ups"]):
            risk_penalty += 15
            warnings.append("连板高度风险")
        scores = {
            "market": market,
            "trend": trend,
            "price_action": price_action,
            "liquidity": liquidity,
            "sector": sector,
            "quality": quality,
            "risk_penalty": -risk_penalty,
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
        reasons = ["接近或触及理论涨停价", "成交额满足阈值", f"市场状态 {regime.value}"]
        auto_order_allowed = risk_penalty < 30.0
        return Candidate(
            symbol,
            name,
            round(total, 2),
            {key: round(value, 2) for key, value in scores.items()},
            reasons,
            warnings,
            theoretical,
            price,
            position,
            auto_order_allowed,
            data_time,
            data_source,
        )
