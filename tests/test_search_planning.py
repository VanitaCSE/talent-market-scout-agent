"""Tests for structured SearchPlan generation and constraint preservation."""

from app.nodes.intake import intake_request
from app.nodes.search_planning import SearchPlan, plan_search


def test_search_plan_preserves_original_constraints() -> None:
    """City, seniority, work_mode, employment_type, and currency must stay intact."""
    state = intake_request(
        {
            "original_request": {
                "job_role": "Data Analyst",
                "location": "Bengaluru, India",
                "seniority": "Senior",
                "work_mode": "hybrid",
                "employment_type": "permanent",
                "currency": "INR",
                "days_back": 14,
            }
        }
    )
    planned = plan_search(state)
    plan = SearchPlan.model_validate(planned["search_plan"])

    assert plan.primary_role == "Senior Data Analyst"
    assert plan.location == "Bengaluru, India"
    assert plan.country_code == "in"
    assert plan.work_mode == "hybrid"
    assert plan.seniority == "Senior"
    assert plan.employment_type == "permanent"
    assert plan.days_back == 14
    assert plan.user_constraints["location"] == "Bengaluru, India"
    assert plan.user_constraints["seniority"] == "Senior"
    assert plan.user_constraints["currency"] == "INR"
