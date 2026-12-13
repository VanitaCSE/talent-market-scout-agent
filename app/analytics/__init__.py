"""Deterministic, quality-aware talent market analytics engine."""

from app.analytics.engine import MarketAnalyticsEngine
from app.analytics.models import (
    AnalysisMetadata,
    DemandAnalysis,
    EmployerAnalysis,
    MarketAnalyticsResult,
    RecencyAnalysis,
    SalaryAnalysis,
    SalaryGroupStats,
    SkillFrequency,
    SkillsAnalysis,
    SourceAndEligibilityCounts,
)
from app.analytics.skills import DEFAULT_SKILL_CATALOG, SkillRule

__all__ = [
    "AnalysisMetadata",
    "DEFAULT_SKILL_CATALOG",
    "DemandAnalysis",
    "EmployerAnalysis",
    "MarketAnalyticsEngine",
    "MarketAnalyticsResult",
    "RecencyAnalysis",
    "SalaryAnalysis",
    "SalaryGroupStats",
    "SkillFrequency",
    "SkillRule",
    "SkillsAnalysis",
    "SourceAndEligibilityCounts",
]
