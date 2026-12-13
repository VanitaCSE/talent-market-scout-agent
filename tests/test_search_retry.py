"""Tests for conditional sufficiency routing and bounded search broadening."""

from app.nodes.search_control import assess_sufficiency, broaden_search, route_sufficiency


def test_sufficiency_triggers_retry_up_to_two_times_only() -> None:
    """Attempt 1 -> broaden, attempt 2 -> broaden, attempt 3 -> retry_limit_reached."""
    base = {
        "eligible_postings_demand": [{"id": "1"}],
        "min_postings_target": 5,
        "max_retries": 2,
        "run_notes": [],
    }

    a1 = assess_sufficiency({**base, "search_attempt": 1})
    assert a1["sufficiency_status"] == "broaden"
    assert route_sufficiency(a1) == "broaden"

    a2 = assess_sufficiency({**base, "search_attempt": 2})
    assert a2["sufficiency_status"] == "broaden"
    assert route_sufficiency(a2) == "broaden"

    a3 = assess_sufficiency({**base, "search_attempt": 3})
    assert a3["sufficiency_status"] == "retry_limit_reached"
    assert a3["workflow_status"] == "completed_with_insufficient_data"
    assert route_sufficiency(a3) == "retry_limit_reached"


def test_broaden_search_preserves_city_and_seniority_constraints() -> None:
    """Broadening adds safe variants and widens days_back without dropping explicit city."""
    plan = {
        "primary_role": "Senior Data Analyst",
        "title_variants": ["Senior Data Analyst"],
        "location": "Bengaluru, India",
        "country_code": "in",
        "days_back": 30,
        "max_pages": 2,
        "search_assumptions": [],
        "user_constraints": {
            "job_role": "Data Analyst",
            "location": "Bengaluru, India",
            "seniority": "Senior",
            "allow_location_expansion": False,
        },
    }

    retry1 = broaden_search({"search_plan": plan, "search_attempt": 1, "run_notes": []})
    plan1 = retry1["search_plan"]
    assert plan1["days_back"] == 60
    assert "Senior Business Data Analyst" in plan1["title_variants"]
    assert plan1["location"] == "Bengaluru, India"

    retry2 = broaden_search({"search_plan": plan1, "search_attempt": 2, "run_notes": []})
    plan2 = retry2["search_plan"]
    assert plan2["days_back"] == 90
    assert plan2["max_pages"] == 4
    assert plan2["location"] == "Bengaluru, India"
