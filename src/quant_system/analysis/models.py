from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, datetime
from enum import StrEnum
from typing import Any

from quant_system.constants import MarketRegime


class AnalysisType(StrEnum):
    """Supported immutable market-analysis result types."""

    REALTIME = "REALTIME"
    EOD = "EOD"


class QualityStatus(StrEnum):
    """Whether the input is fit for a directional market conclusion."""

    GOOD = "GOOD"
    DEGRADED = "DEGRADED"
    HALT = "HALT"


@dataclass(frozen=True)
class MarketScoreBreakdown:
    """Five explainable 0-100 component scores."""

    trend: float
    breadth: float
    liquidity: float
    sentiment: float
    sector: float


@dataclass(frozen=True)
class DataQualitySummary:
    """Evidence used by the market-analysis quality gate."""

    status: QualityStatus
    stock_coverage_ratio: float
    core_index_count: int
    expected_core_index_count: int
    max_lag_seconds: float | None
    usable_stock_count: int
    dropped_future_rows: int
    data_sources: tuple[str, ...]
    issues: tuple[str, ...]


@dataclass(frozen=True)
class SectorPerformance:
    """A normalized sector ranking row."""

    sector_code: str
    sector_name: str
    change_pct: float
    up_ratio: float | None
    limit_up_count: int
    amount_ratio: float | None
    rank: int
    rank_change: int | None


@dataclass(frozen=True)
class MarketAnalysisResult:
    """Serializable output shared by realtime, EOD, persistence and Web layers."""

    analysis_type: AnalysisType
    trade_date: date
    as_of: datetime
    regime: MarketRegime
    score: float
    confidence: float
    summary: str
    reasons: tuple[str, ...]
    warnings: tuple[str, ...]
    metrics: dict[str, float | int | str | bool | None]
    scores: MarketScoreBreakdown
    data_quality: DataQualitySummary
    top_sectors: tuple[SectorPerformance, ...]
    bottom_sectors: tuple[SectorPerformance, ...]
    allow_strategy_evaluation: bool

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-safe dictionary without changing the frozen result."""

        result = asdict(self)
        result["analysis_type"] = self.analysis_type.value
        result["trade_date"] = self.trade_date.isoformat()
        result["as_of"] = self.as_of.isoformat()
        result["regime"] = self.regime.value
        quality = result["data_quality"]
        quality["status"] = self.data_quality.status.value
        return result
