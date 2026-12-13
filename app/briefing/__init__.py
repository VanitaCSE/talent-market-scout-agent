"""Evidence-backed Talent Market Brief generation and report rendering package."""

from app.briefing.confidence import assess_confidence
from app.briefing.evidence import build_evidence_references
from app.briefing.generator import (
    TalentMarketBriefGenerator,
    classify_hiring_outlook,
    validate_narrative_against_analytics,
)
from app.briefing.renderer import render_brief_json, render_brief_markdown

__all__ = [
    "TalentMarketBriefGenerator",
    "assess_confidence",
    "build_evidence_references",
    "classify_hiring_outlook",
    "render_brief_json",
    "render_brief_markdown",
    "validate_narrative_against_analytics",
]
