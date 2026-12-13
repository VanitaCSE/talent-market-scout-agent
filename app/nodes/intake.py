"""Request intake and deterministic hiring-request normalization node."""

from datetime import datetime, timezone
import re
from typing import Any

from app.graph.state import ScoutState
from app.utils.location import infer_country_code

_LOCATION_SPLIT_RE = re.compile(r"\b(?:in|at|near)\s+([^.;]+)", re.IGNORECASE)
_WORK_MODE_RE = re.compile(r"\b(remote|hybrid|on[- ]?site)\b", re.IGNORECASE)
_SENIORITY_RE = re.compile(
    r"\b(intern|entry[- ]level|junior|mid[- ]level|senior|sr\.?|lead|staff|principal|director)\b",
    re.IGNORECASE,
)
_CURRENCY_RE = re.compile(r"\b(INR|USD|GBP|EUR|CAD|AUD|SGD|CHF|PLN)\b", re.IGNORECASE)
_EMPLOYMENT_RE = re.compile(r"\b(full[- ]?time|part[- ]?time|contract|permanent)\b", re.IGNORECASE)
_PREFIX_NOISE_RE = re.compile(
    r"^(?:please\s+)?(?:find|search(?:\s+for)?|look(?:ing)?\s+for|scout|hire|need|get)\s+",
    re.IGNORECASE,
)
_SUFFIX_NOISE_RE = re.compile(r"\b(?:jobs?|roles?|positions?|openings?|vacancies)\b\.?$", re.IGNORECASE)

_CURRENCY_BY_COUNTRY: dict[str, str] = {
    "in": "INR",
    "gb": "GBP",
    "us": "USD",
    "ca": "CAD",
    "au": "AUD",
    "sg": "SGD",
    "de": "EUR",
    "fr": "EUR",
    "nl": "EUR",
}


def parse_hiring_text(text: str) -> dict[str, Any]:
    """Extract structured hiring attributes from a free-text request string."""
    cleaned = text.strip()
    work_mode = None
    wm_match = _WORK_MODE_RE.search(cleaned)
    if wm_match:
        raw_wm = wm_match.group(1).lower().replace("-", "").replace(" ", "")
        work_mode = "onsite" if raw_wm == "onsite" else raw_wm

    currency = None
    cur_match = _CURRENCY_RE.search(cleaned)
    if cur_match:
        currency = cur_match.group(1).upper()

    seniority = None
    sen_match = _SENIORITY_RE.search(cleaned)
    if sen_match:
        seniority = sen_match.group(1).strip()

    employment_type = None
    emp_match = _EMPLOYMENT_RE.search(cleaned)
    if emp_match:
        employment_type = emp_match.group(1).lower().replace(" ", "_").replace("-", "_")

    location = None
    loc_match = _LOCATION_SPLIT_RE.search(cleaned)
    role_part = cleaned
    if loc_match:
        loc_candidate = loc_match.group(1).strip(" .,")
        # Strip trailing currency token from location if present
        loc_candidate = _CURRENCY_RE.sub("", loc_candidate).strip(" .,")
        if loc_candidate:
            location = loc_candidate
        role_part = cleaned[: loc_match.start()].strip()

    role_part = _PREFIX_NOISE_RE.sub("", role_part).strip()
    role_part = _WORK_MODE_RE.sub("", role_part).strip()
    role_part = _CURRENCY_RE.sub("", role_part).strip()
    role_part = _SUFFIX_NOISE_RE.sub("", role_part).strip(" .,")
    if seniority and role_part.lower().startswith(seniority.lower() + " "):
        role_part = role_part[len(seniority) :].strip()

    country = infer_country_code(location)
    if currency is None and location:
        currency = _CURRENCY_BY_COUNTRY.get(country)

    return {
        "job_role": role_part or None,
        "location": location,
        "country": country if location else None,
        "work_mode": work_mode,
        "seniority": seniority,
        "employment_type": employment_type,
        "currency": currency,
        "raw_text": cleaned,
    }


def normalize_hiring_request(raw: dict[str, Any] | str) -> dict[str, Any]:
    """Normalize either a dict payload or free-text prompt into a uniform dictionary."""
    if isinstance(raw, str):
        parsed = parse_hiring_text(raw)
        return {
            "job_role": parsed["job_role"],
            "location": parsed["location"],
            "country": parsed["country"],
            "work_mode": parsed["work_mode"],
            "seniority": parsed["seniority"],
            "employment_type": parsed["employment_type"],
            "days_back": 30,
            "industry": None,
            "currency": parsed["currency"],
            "notes": None,
            "raw_text": parsed["raw_text"],
            "allow_location_expansion": False,
        }

    job_role = str(raw.get("job_role") or raw.get("role") or "").strip() or None
    location = str(raw.get("location") or "").strip() or None
    explicit_country = str(raw.get("country") or "").strip() or None
    country = infer_country_code(location, explicit_country) if (location or explicit_country) else None

    work_mode_raw = str(raw.get("work_mode") or "").strip().lower() or None
    if work_mode_raw == "on-site":
        work_mode_raw = "onsite"

    seniority = str(raw.get("seniority") or "").strip() or None
    employment_type = str(raw.get("employment_type") or "").strip() or None
    industry = str(raw.get("industry") or "").strip() or None
    currency = str(raw.get("currency") or "").strip().upper() or None
    if currency is None and country:
        currency = _CURRENCY_BY_COUNTRY.get(country)
    notes = str(raw.get("notes") or "").strip() or None

    raw_days = raw.get("days_back", 30)
    try:
        days_back = max(1, min(365, int(raw_days)))
    except (TypeError, ValueError):
        days_back = 30

    max_results_val: int | None = None
    if raw.get("max_results") is not None:
        try:
            max_results_val = max(1, min(50, int(raw["max_results"])))
        except (TypeError, ValueError):
            max_results_val = None

    return {
        "job_role": job_role,
        "location": location,
        "country": country,
        "work_mode": work_mode_raw,
        "seniority": seniority,
        "employment_type": employment_type,
        "days_back": days_back,
        "max_results": max_results_val,
        "industry": industry,
        "currency": currency,
        "notes": notes,
        "raw_text": str(raw.get("raw_text") or "").strip() or None,
        "allow_location_expansion": bool(raw.get("allow_location_expansion", False)),
    }


def intake_request(state: ScoutState) -> dict[str, Any]:
    """Initialize normalized request, retry bounds, and audit metadata."""
    raw_request = state["original_request"]
    normalized = normalize_hiring_request(raw_request)
    now_iso = datetime.now(timezone.utc).isoformat()

    existing_notes = list(state.get("run_notes") or [])
    existing_meta = dict(state.get("checkpoint_metadata") or {})
    existing_meta.setdefault("started_at", now_iso)
    existing_meta["updated_at"] = now_iso
    existing_meta["last_node"] = "intake_request"

    return {
        "normalized_request": normalized,
        "is_request_clear": False,
        "clarification_questions": [],
        "clarification_question_keys": [],
        "user_answers": list(state.get("user_answers") or []),
        "clarification_history": list(state.get("clarification_history") or []),
        "clarification_attempts": int(state.get("clarification_attempts") or 0),
        "max_clarification_attempts": int(state.get("max_clarification_attempts") or 3),
        "search_attempt": int(state.get("search_attempt") or 0),
        "max_retries": int(state.get("max_retries") if state.get("max_retries") is not None else 2),
        "min_postings_target": int(state.get("min_postings_target") or 10),
        "retrieved_postings": list(state.get("retrieved_postings") or []),
        "search_errors": list(state.get("search_errors") or []),
        "run_notes": [
            *existing_notes,
            f"Intake normalized request: role={normalized.get('job_role')!r}, "
            f"location={normalized.get('location')!r}, work_mode={normalized.get('work_mode')!r}.",
        ],
        "workflow_status": "intake",
        "checkpoint_metadata": existing_meta,
    }
