"""Request clarity assessment and LangGraph interrupt() clarification node."""

from datetime import datetime, timezone
import re
from typing import Any

from langgraph.types import interrupt

from app.graph.state import ScoutState
from app.nodes.intake import parse_hiring_text
from app.utils.location import (
    currency_for_country,
    infer_country_code,
    normalize_explicit_country,
)

_VAGUE_ROLES = frozenset(
    {
        "engineer",
        "engineering",
        "tech",
        "technology",
        "it",
        "software",
        "data",
        "analytics",
        "developer",
        "programmer",
        "analyst",
        "manager",
        "jobs",
        "job",
        "role",
        "roles",
        "person",
        "staff",
        "specialist",
        "associate",
        "consultant",
        "data person",
        "tech person",
        "engineering roles",
        "engineering jobs",
    }
)


def is_role_specific(job_role: str | None) -> bool:
    """Return True only when job_role identifies a concrete target occupation."""
    if not job_role:
        return False
    cleaned = re.sub(r"\s+", " ", job_role.strip().lower())
    if len(cleaned) < 3 or cleaned in _VAGUE_ROLES:
        return False
    tokens = cleaned.split()
    if len(tokens) == 1 and cleaned in _VAGUE_ROLES:
        return False
    if all(tok in {"engineering", "data", "tech", "it", "person", "people", "jobs", "roles", "staff"} for tok in tokens):
        return False
    return True


def evaluate_clarity(normalized_request: dict[str, Any]) -> tuple[bool, list[str], list[str]]:
    """Determine whether normalized_request has enough specificity to search cleanly.

    Returns:
        (is_clear, questions, question_keys)
    """
    questions: list[str] = []
    keys: list[str] = []

    job_role = normalized_request.get("job_role")
    location = normalized_request.get("location")
    work_mode = normalized_request.get("work_mode")

    if not is_role_specific(job_role):
        questions.append(
            "What specific job title or role should I search for (for example, Data Analyst, Backend Engineer, or DevOps Engineer)?"
        )
        keys.append("job_role")

    has_location_scope = bool(location and str(location).strip()) or work_mode == "remote"
    if not has_location_scope:
        questions.append(
            "Which city and country should I search in, or should this be a remote search?"
        )
        keys.append("location")
    elif not normalized_request.get("country"):
        questions.append(
            "Which country should I search in (for example, India 'in' or United States 'us')?"
        )
        keys.append("country")

    # Only add a helpful optional question when the request is already ambiguous and < 3 questions
    if questions and len(questions) < 3 and not normalized_request.get("seniority") and not work_mode:
        questions.append(
            "Optional: Do you have a preferred seniority level (e.g., Junior, Mid, Senior) or work mode (onsite, hybrid, remote)?"
        )
        keys.append("preferences")

    return (len(questions) == 0, questions[:3], keys[:3])


def assess_clarity(state: ScoutState) -> dict[str, Any]:
    """Assess whether the normalized hiring request is clear enough for search planning."""
    normalized = dict(state.get("normalized_request") or {})
    attempts = int(state.get("clarification_attempts") or 0)
    max_attempts = int(state.get("max_clarification_attempts") or 3)

    is_clear, questions, keys = evaluate_clarity(normalized)
    existing_notes = list(state.get("run_notes") or [])
    meta = dict(state.get("checkpoint_metadata") or {})
    meta["updated_at"] = datetime.now(timezone.utc).isoformat()
    meta["last_node"] = "assess_clarity"

    if is_clear:
        return {
            "is_request_clear": True,
            "clarification_questions": [],
            "clarification_question_keys": [],
            "workflow_status": "clear_to_plan",
            "run_notes": [*existing_notes, "Clarity check passed; proceeding to search planning."],
            "checkpoint_metadata": meta,
        }

    if attempts >= max_attempts:
        return {
            "is_request_clear": False,
            "clarification_questions": questions,
            "clarification_question_keys": keys,
            "workflow_status": "clarification_limit_reached",
            "run_notes": [
                *existing_notes,
                f"Stopped after {attempts} clarification round(s); request remained ambiguous.",
            ],
            "checkpoint_metadata": meta,
        }

    return {
        "is_request_clear": False,
        "clarification_questions": questions,
        "clarification_question_keys": keys,
        "workflow_status": "needs_clarification",
        "run_notes": [
            *existing_notes,
            f"Request ambiguous; prepared {len(questions)} clarification question(s).",
        ],
        "checkpoint_metadata": meta,
    }


def route_clarity(state: ScoutState) -> str:
    """Conditional edge routing after assess_clarity."""
    if state.get("is_request_clear"):
        return "clear"
    if state.get("workflow_status") == "clarification_limit_reached":
        return "clarification_limit"
    return "ambiguous"


def _merge_answers_into_request(
    normalized: dict[str, Any],
    answers: Any,
    question_keys: list[str],
    questions: list[str],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Merge human clarification answers into normalized_request safely."""
    updated = dict(normalized)
    recorded_pair: dict[str, Any] = {}

    def apply_key_value(key: str, raw_val: Any) -> None:
        val = str(raw_val or "").strip()
        if not val:
            return
        recorded_pair[key] = val

        if key == "job_role":
            parsed = parse_hiring_text(val)
            updated["job_role"] = parsed["job_role"] or val
            if parsed.get("seniority") and not updated.get("seniority"):
                updated["seniority"] = parsed["seniority"]
            if parsed.get("location") and not updated.get("location"):
                updated["location"] = parsed["location"]
                updated["country"] = parsed["country"]
                if updated.get("country") and not updated.get("currency"):
                    updated["currency"] = currency_for_country(updated["country"])
            if parsed.get("work_mode") and not updated.get("work_mode"):
                updated["work_mode"] = parsed["work_mode"]
        elif key == "location":
            if val.lower() == "remote":
                updated["work_mode"] = "remote"
                updated["location"] = None
            else:
                parsed = parse_hiring_text(f"role in {val}") if " in " not in val.lower() else parse_hiring_text(val)
                loc_val = parsed.get("location") or val
                updated["location"] = loc_val
                updated["country"] = infer_country_code(loc_val, updated.get("country"))
                if updated.get("country") and not updated.get("currency"):
                    updated["currency"] = currency_for_country(updated["country"])
                if parsed.get("work_mode"):
                    updated["work_mode"] = parsed["work_mode"]
        elif key == "country":
            norm_country = normalize_explicit_country(val)
            if norm_country:
                updated["country"] = norm_country
                if not updated.get("currency"):
                    updated["currency"] = currency_for_country(norm_country)
        elif key == "preferences":
            parsed = parse_hiring_text(val)
            if parsed.get("seniority"):
                updated["seniority"] = parsed["seniority"]
            if parsed.get("work_mode"):
                updated["work_mode"] = parsed["work_mode"]
            if parsed.get("employment_type"):
                updated["employment_type"] = parsed["employment_type"]
            if parsed.get("currency"):
                updated["currency"] = parsed["currency"]
            if not any(parsed.get(k) for k in ("seniority", "work_mode", "employment_type", "currency")):
                updated["notes"] = f"{updated['notes']}; {val}" if updated.get("notes") else val
        elif key in {"seniority", "work_mode", "employment_type", "currency", "industry"}:
            updated[key] = val.upper() if key == "currency" else val.lower() if key == "work_mode" else val

    if isinstance(answers, dict):
        for k, v in answers.items():
            if k in {"job_role", "location", "preferences", "seniority", "work_mode", "employment_type", "currency", "country", "industry"}:
                apply_key_value(k, v)
            elif str(k).isdigit() and int(str(k)) < len(question_keys):
                apply_key_value(question_keys[int(str(k))], v)
            elif k in questions:
                idx = questions.index(k)
                if idx < len(question_keys):
                    apply_key_value(question_keys[idx], v)
    elif isinstance(answers, list):
        for idx, val in enumerate(answers):
            if idx < len(question_keys):
                apply_key_value(question_keys[idx], val)
    elif isinstance(answers, str):
        text = answers.strip()
        recorded_pair["response"] = text
        if len(question_keys) == 1:
            apply_key_value(question_keys[0], text)
        else:
            parsed = parse_hiring_text(text)
            if parsed.get("job_role"):
                updated["job_role"] = parsed["job_role"]
            if parsed.get("location"):
                updated["location"] = parsed["location"]
                updated["country"] = parsed["country"]
            if parsed.get("work_mode"):
                updated["work_mode"] = parsed["work_mode"]
            if parsed.get("seniority"):
                updated["seniority"] = parsed["seniority"]
            if parsed.get("currency"):
                updated["currency"] = parsed["currency"]

    return updated, recorded_pair


def clarify_request(state: ScoutState) -> dict[str, Any]:
    """Pause execution via LangGraph interrupt() and resume with Command(resume=...)."""
    questions = list(state.get("clarification_questions") or [])
    question_keys = list(state.get("clarification_question_keys") or [])
    attempts = int(state.get("clarification_attempts") or 0) + 1
    normalized = dict(state.get("normalized_request") or {})

    human_answers = interrupt(
        {
            "type": "clarification_request",
            "attempt": attempts,
            "questions": questions,
            "question_keys": question_keys,
            "current_request": normalized,
        }
    )

    updated_request, recorded_pair = _merge_answers_into_request(
        normalized=normalized,
        answers=human_answers,
        question_keys=question_keys,
        questions=questions,
    )

    now_iso = datetime.now(timezone.utc).isoformat()
    existing_answers = list(state.get("user_answers") or [])
    existing_history = list(state.get("clarification_history") or [])
    existing_notes = list(state.get("run_notes") or [])
    meta = dict(state.get("checkpoint_metadata") or {})
    meta["updated_at"] = now_iso
    meta["last_node"] = "clarify_request"

    history_entry = {
        "attempt": attempts,
        "questions": questions,
        "answers": recorded_pair or human_answers,
        "resumed_at": now_iso,
    }

    return {
        "normalized_request": updated_request,
        "clarification_attempts": attempts,
        "user_answers": [*existing_answers, recorded_pair or {"raw": human_answers}],
        "clarification_history": [*existing_history, history_entry],
        "workflow_status": "clarification_received",
        "run_notes": [
            *existing_notes,
            f"Received clarification round {attempts}; re-evaluating request clarity.",
        ],
        "checkpoint_metadata": meta,
    }
