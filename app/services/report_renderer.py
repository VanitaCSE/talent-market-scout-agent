"""Compatibility re-exports for JSON and Markdown TalentMarketBrief rendering."""

from app.briefing.renderer import render_brief_json, render_brief_markdown

__all__ = ["render_brief_json", "render_brief_markdown"]
