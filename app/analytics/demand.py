"""Deterministic demand-side aggregation helpers (role, location, work mode, type)."""

import re

from app.schemas.job import JobPosting

_REMOTE_RE = re.compile(r"\b(remote|work\s+from\s+home|wfh)\b", re.IGNORECASE)
_HYBRID_RE = re.compile(r"\bhybrid\b", re.IGNORECASE)
_ONSITE_RE = re.compile(r"\b(on[- ]?site|in[- ]?office)\b", re.IGNORECASE)
_WS_RE = re.compile(r"\s+")


def normalize_role_label(title: str) -> str:
    """Clean whitespace in a job title while preserving distinct role titles."""
    cleaned = _WS_RE.sub(" ", title.strip())
    return cleaned or "Unspecified Role"


def normalize_location_label(posting: JobPosting) -> str:
    """Return a clean location label from city or full location display."""
    raw = posting.city or posting.location or ""
    cleaned = _WS_RE.sub(" ", raw.strip())
    return cleaned if cleaned else "Unspecified"


def infer_work_mode(posting: JobPosting) -> str:
    """Infer work arrangement conservatively from posting metadata and text."""
    combined = " ".join(
        part for part in (posting.title, posting.location or "", posting.description or "") if part
    )
    if _HYBRID_RE.search(combined):
        return "hybrid"
    if _REMOTE_RE.search(combined):
        return "remote"
    if _ONSITE_RE.search(combined):
        return "onsite"
    return "unspecified"


def normalize_employment_type(posting: JobPosting) -> str:
    """Return normalized employment_type or 'unspecified'."""
    if not posting.employment_type:
        return "unspecified"
    cleaned = _WS_RE.sub(" ", posting.employment_type.strip().lower())
    return cleaned if cleaned else "unspecified"
