"""Search planning node and structured SearchPlan schema."""

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.graph.state import ScoutState
from app.utils.location import (
    currency_for_country,
    infer_country_code,
    normalize_explicit_country,
)


class SearchPlan(BaseModel):
    """Structured search plan preserving user constraints and broadening rules."""

    primary_role: str = Field(..., min_length=1)
    title_variants: list[str] = Field(default_factory=list)
    location: str | None = None
    country_code: str = Field(default="in", min_length=2, max_length=2)
    work_mode: Literal["onsite", "hybrid", "remote", "unspecified"] = "unspecified"
    seniority: str | None = None
    employment_type: str | None = None
    days_back: int = Field(default=30, ge=1, le=365)
    max_results: int = Field(default=50, ge=1, le=100)
    max_pages: int = Field(default=2, ge=1, le=5)
    keywords: list[str] = Field(default_factory=list)
    broadening_strategy: list[str] = Field(default_factory=list)
    search_assumptions: list[str] = Field(default_factory=list)
    user_constraints: dict[str, Any] = Field(default_factory=dict)


# Strictly meaning-preserving synonym variants; never alters core discipline or seniority.
_SAFE_TITLE_VARIANTS: dict[str, list[str]] = {
    "data analyst": ["Business Data Analyst", "Reporting Analyst"],
    "backend engineer": ["Backend Developer", "Server-Side Engineer"],
    "python backend engineer": ["Python Developer", "Backend Python Engineer"],
    "frontend engineer": ["Frontend Developer", "UI Engineer"],
    "full stack engineer": ["Full Stack Developer"],
    "software engineer": ["Software Developer"],
    "devops engineer": ["Site Reliability Engineer", "Platform Engineer"],
    "data engineer": ["Analytics Engineer", "ETL Developer"],
    "machine learning engineer": ["ML Engineer", "Applied AI Engineer"],
}


def get_safe_title_variants(role: str) -> list[str]:
    """Return meaning-preserving synonyms for a role without changing seniority or discipline."""
    lowered = role.strip().lower()
    for base_role, variants in _SAFE_TITLE_VARIANTS.items():
        if lowered == base_role:
            return variants
        if lowered.endswith(" " + base_role):
            prefix = role[: len(role) - len(base_role)].strip()
            return [f"{prefix} {v}" for v in variants]
    return []


def build_search_plan(normalized_request: dict[str, Any]) -> SearchPlan:
    """Create a SearchPlan from a clear normalized_request."""
    primary_role = str(normalized_request.get("job_role") or "").strip()
    if not primary_role:
        raise ValueError("Cannot build SearchPlan without a non-empty job_role.")

    seniority = normalized_request.get("seniority")
    full_query_role = (
        f"{seniority} {primary_role}".strip()
        if seniority and seniority.lower() not in primary_role.lower()
        else primary_role
    )

    raw_wm = str(normalized_request.get("work_mode") or "unspecified").lower()
    work_mode: Literal["onsite", "hybrid", "remote", "unspecified"] = (
        raw_wm if raw_wm in {"onsite", "hybrid", "remote"} else "unspecified"  # type: ignore[assignment]
    )

    location = normalized_request.get("location")
    raw_country = normalized_request.get("country")
    country = (
        normalize_explicit_country(str(raw_country))
        if raw_country
        else infer_country_code(location)
    )
    if not country:
        raise ValueError("Cannot build SearchPlan without a determined 2-letter country code.")
    days_back = int(normalized_request.get("days_back") or 30)
    max_results = min(50, max(1, int(normalized_request.get("max_results") or 50)))
    employment_type = normalized_request.get("employment_type")

    keywords = [full_query_role]
    if work_mode == "remote":
        keywords.append("remote")
    if normalized_request.get("industry"):
        keywords.append(str(normalized_request["industry"]))

    assumptions: list[str] = [
        f"Initial search targets '{full_query_role}' within the last {days_back} days."
    ]
    if work_mode == "remote" and not location:
        assumptions.append(
            f"No city specified for remote search; targeting country='{country}'."
        )
    inferred_from_loc = infer_country_code(location) if location else None
    if inferred_from_loc and inferred_from_loc != country:
        assumptions.append(
            f"Explicitly targeting country='{country}' for location='{location}' as requested."
        )
    req_currency = normalized_request.get("currency")
    default_curr = currency_for_country(country)
    if req_currency and default_curr and req_currency != default_curr:
        assumptions.append(
            f"Preserving explicit currency='{req_currency}' alongside country='{country}' without currency conversion."
        )

    user_constraints = {
        "job_role": primary_role,
        "location": location,
        "country": country,
        "work_mode": work_mode,
        "seniority": seniority,
        "employment_type": employment_type,
        "currency": normalized_request.get("currency"),
        "allow_location_expansion": bool(normalized_request.get("allow_location_expansion", False)),
    }

    broadening_strategy = [
        "Retry 1: Add meaning-preserving title variants and expand date window from 30 to 60 days.",
        "Retry 2: Expand date window to 90 days and fetch additional pages (preserve explicit city constraint unless expansion is explicitly permitted).",
    ]

    return SearchPlan(
        primary_role=full_query_role,
        title_variants=[full_query_role],
        location=location,
        country_code=country,
        work_mode=work_mode,
        seniority=seniority,
        employment_type=employment_type,
        days_back=days_back,
        max_results=max_results,
        max_pages=2,
        keywords=keywords,
        broadening_strategy=broadening_strategy,
        search_assumptions=assumptions,
        user_constraints=user_constraints,
    )


def plan_search(state: ScoutState) -> dict[str, Any]:
    """LangGraph node building the initial SearchPlan from normalized_request."""
    normalized = dict(state.get("normalized_request") or {})
    plan = build_search_plan(normalized)

    existing_notes = list(state.get("run_notes") or [])
    meta = dict(state.get("checkpoint_metadata") or {})
    meta["updated_at"] = datetime.now(timezone.utc).isoformat()
    meta["last_node"] = "plan_search"

    return {
        "search_plan": plan.model_dump(),
        "workflow_status": "planned",
        "run_notes": [
            *existing_notes,
            f"Search plan ready: role='{plan.primary_role}', location={plan.location!r}, "
            f"country='{plan.country_code}', days_back={plan.days_back}.",
        ],
        "checkpoint_metadata": meta,
    }
