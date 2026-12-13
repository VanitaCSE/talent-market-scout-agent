"""Backwards-compatible re-export package for deterministic market analytics."""

from app.analytics import (
    AnalysisMetadata,
    DEFAULT_SKILL_CATALOG,
    DemandAnalysis,
    EmployerAnalysis,
    MarketAnalyticsEngine,
    MarketAnalyticsResult,
    RecencyAnalysis,
    SalaryAnalysis,
    SalaryGroupStats,
    SkillFrequency,
    SkillRule,
    SkillsAnalysis,
    SourceAndEligibilityCounts,
)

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
