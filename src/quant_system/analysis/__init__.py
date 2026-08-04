"""Explainable, side-effect-free market analysis engines."""

from quant_system.analysis.market_eod import analyze_eod_market
from quant_system.analysis.market_realtime import analyze_realtime_market
from quant_system.analysis.models import (
    DataQualitySummary,
    MarketAnalysisResult,
    MarketScoreBreakdown,
    SectorPerformance,
)

__all__ = [
    "DataQualitySummary",
    "MarketAnalysisResult",
    "MarketScoreBreakdown",
    "SectorPerformance",
    "analyze_eod_market",
    "analyze_realtime_market",
]
