"""Conditional posting-sufficiency assessment and bounded search-broadening nodes."""

from datetime import datetime, timezone
from typing import Any

from app.graph.state import ScoutState, SufficiencyStatus
from app.nodes.search_planning import get_safe_title_variants


def assess_sufficiency(state: ScoutState) -> dict[str, Any]:
    """Decide whether retrieved eligible postings meet target or require bounded broadening."""
    eligible_count = len(state.get("eligible_postings_demand") or [])
    target = int(state.get("min_postings_target") or 10)
    search_attempt = int(state.get("search_attempt") or 1)
    max_retries = int(state.get("max_retries") if state.get("max_retries") is not None else 2)
    retries_used = max(0, search_attempt - 1)

    existing_notes = list(state.get("run_notes") or [])
    meta = dict(state.get("checkpoint_metadata") or {})
    meta["updated_at"] = datetime.now(timezone.utc).isoformat()
    meta["last_node"] = "assess_sufficiency"

    if eligible_count >= target:
        status: SufficiencyStatus = "sufficient"
        workflow_status = "completed"
        note = (
            f"Sufficiency met on attempt {search_attempt}: {eligible_count} eligible posting(s) "
            f"(target >= {target})."
        )
    elif meta.get("single_http_request_guard"):
        status = "retry_limit_reached"
        workflow_status = "completed_with_insufficient_data"
        note = (
            f"Single-HTTP-request guard active after attempt {search_attempt} "
            f"({eligible_count} < {target}); stopping without broadening or retrying."
        )
    elif retries_used < max_retries:
        status = "broaden"
        workflow_status = "broadening_needed"
        note = (
            f"Insufficient postings on attempt {search_attempt} ({eligible_count} < {target}); "
            f"triggering retry {retries_used + 1} of {max_retries}."
        )
    else:
        status = "retry_limit_reached"
        workflow_status = "completed_with_insufficient_data"
        note = (
            f"Insufficient postings after {search_attempt} attempt(s) ({eligible_count} < {target}); "
            f"maximum retries ({max_retries}) reached. Proceeding with available evidence and caveat."
        )

    return {
        "sufficiency_status": status,
        "workflow_status": workflow_status,
        "run_notes": [*existing_notes, note],
        "checkpoint_metadata": meta,
    }


def route_sufficiency(state: ScoutState) -> str:
    """Conditional edge routing after assess_sufficiency."""
    return str(state.get("sufficiency_status") or "retry_limit_reached")


def broaden_search(state: ScoutState) -> dict[str, Any]:
    """Apply controlled, constraint-preserving search broadening before retrying fetch."""
    plan = dict(state.get("search_plan") or {})
    search_attempt = int(state.get("search_attempt") or 1)
    retry_number = search_attempt  # attempt 1 -> retry 1; attempt 2 -> retry 2

    assumptions = list(plan.get("search_assumptions") or [])
    variants = list(plan.get("title_variants") or [])
    primary_role = str(plan.get("primary_role") or "")
    constraints = dict(plan.get("user_constraints") or {})
    changes: list[str] = []

    if retry_number == 1:
        # Step 1: Add strictly meaning-preserving title variants + widen date window to 60d
        safe_variants = get_safe_title_variants(str(constraints.get("job_role") or primary_role))
        seniority = constraints.get("seniority")
        for variant in safe_variants:
            candidate = (
                f"{seniority} {variant}".strip()
                if seniority and seniority.lower() not in variant.lower()
                else variant
            )
            if candidate not in variants:
                variants.append(candidate)
        if len(variants) > len(plan.get("title_variants") or []):
            changes.append(f"added safe title variants {variants[1:]}")

        current_days = int(plan.get("days_back") or 30)
        if current_days < 60:
            plan["days_back"] = 60
            changes.append(f"expanded date window from {current_days} to 60 days")
    else:
        # Step 2: Widen date window to 90d & increase max_pages; never silently drop an explicit city
        current_days = int(plan.get("days_back") or 60)
        if current_days < 90:
            plan["days_back"] = 90
            changes.append(f"expanded date window from {current_days} to 90 days")

        current_pages = int(plan.get("max_pages") or 2)
        if current_pages < 4:
            plan["max_pages"] = 4
            changes.append(f"increased max_pages from {current_pages} to 4")

        if plan.get("location") and constraints.get("allow_location_expansion"):
            old_loc = plan["location"]
            plan["location"] = None
            changes.append(f"cleared location '{old_loc}' per explicit allow_location_expansion=True")
        elif plan.get("location"):
            changes.append(f"preserved explicit city constraint '{plan['location']}'")

    plan["title_variants"] = variants
    change_summary = (
        f"Retry {retry_number} broadening: {', '.join(changes)}."
        if changes
        else f"Retry {retry_number} broadening: re-querying within constraints."
    )
    assumptions.append(change_summary)
    plan["search_assumptions"] = assumptions

    existing_notes = list(state.get("run_notes") or [])
    meta = dict(state.get("checkpoint_metadata") or {})
    meta["updated_at"] = datetime.now(timezone.utc).isoformat()
    meta["last_node"] = "broaden_search"

    return {
        "search_plan": plan,
        "workflow_status": "broadened",
        "run_notes": [*existing_notes, change_summary],
        "checkpoint_metadata": meta,
    }
