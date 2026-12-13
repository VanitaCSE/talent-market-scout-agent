"""Focused tests for country/currency resolution, clarification, and responsive UI markup."""

from pathlib import Path

from fastapi.testclient import TestClient

from app.config.settings import Settings
from app.nodes.intake import normalize_hiring_request
from app.nodes.search_planning import SearchPlan, build_search_plan
from app.utils.location import currency_for_country, infer_country_code, normalize_explicit_country
from app.web.app import create_app


def _make_client(tmp_path: Path) -> TestClient:
    env_file = tmp_path / ".env"
    env_file.write_text("", encoding="utf-8")
    settings = Settings(_env_file=env_file, APP_ALLOW_LIVE=False)
    return TestClient(create_app(settings=settings))


def test_country_inference_does_not_default_us_or_unknown_to_india() -> None:
    """US locations resolve to 'us', Bengaluru to 'in', and unknown cities return None."""
    assert infer_country_code("Bengaluru") == "in"
    assert infer_country_code("Texas") == "us"
    assert infer_country_code("Austin, TX") == "us"
    assert infer_country_code("Boise, ID") == "us"
    assert infer_country_code("London") == "gb"
    assert infer_country_code("Springfield") is None
    assert normalize_explicit_country("United States") == "us"
    assert normalize_explicit_country("India") == "in"
    assert currency_for_country("us") == "USD"
    assert currency_for_country("in") == "INR"


def test_texas_and_bengaluru_country_currency_combinations(tmp_path: Path) -> None:
    """Verify Bengaluru+IN+INR, Texas+US+USD, and explicit unusual Texas+India combinations."""
    # 1. Bengaluru + India + INR
    in_req = normalize_hiring_request({"job_role": "Data Analyst", "location": "Bengaluru", "country": "India"})
    assert in_req["country"] == "in"
    assert in_req["currency"] == "INR"

    # 2. Texas + United States + USD (even when country omitted)
    us_inferred = normalize_hiring_request({"job_role": "Data Analyst", "location": "Texas"})
    assert us_inferred["country"] == "us"
    assert us_inferred["currency"] == "USD"

    us_explicit = normalize_hiring_request(
        {"job_role": "Data Analyst", "location": "Texas", "country": "United States"}
    )
    assert us_explicit["country"] == "us"
    assert us_explicit["currency"] == "USD"

    # 3. Unusual explicit combination: Texas + India must NOT be silently rewritten to 'us'
    unusual = normalize_hiring_request({"job_role": "Data Analyst", "location": "Texas", "country": "in"})
    assert unusual["location"] == "Texas"
    assert unusual["country"] == "in"
    assert unusual["currency"] == "INR"
    plan = build_search_plan(unusual)
    assert isinstance(plan, SearchPlan)
    assert plan.location == "Texas"
    assert plan.country_code == "in"
    assert any("Explicitly targeting country='in' for location='Texas'" in a for a in plan.search_assumptions)

    # Full offline web API runs verify distinct INR vs USD salary outputs without conversion
    with _make_client(tmp_path) as client:
        res_in = client.post(
            "/api/runs",
            json={"job_role": "Data Analyst", "location": "Bengaluru", "country": "in", "mode": "offline"},
        ).json()
        assert res_in["status"] == "completed"
        assert res_in["normalized_request"]["country"] == "in"
        assert res_in["normalized_request"]["currency"] == "INR"
        assert res_in["talent_market_brief"]["salary_insights"]["groups"][0]["currency"] == "INR"

        res_us = client.post(
            "/api/runs",
            json={"job_role": "Data Analyst", "location": "Texas", "mode": "offline"},
        ).json()
        assert res_us["status"] == "completed"
        assert res_us["normalized_request"]["country"] == "us"
        assert res_us["normalized_request"]["currency"] == "USD"
        assert res_us["talent_market_brief"]["salary_insights"]["groups"][0]["currency"] == "USD"

        res_unusual = client.post(
            "/api/runs",
            json={"job_role": "Data Analyst", "location": "Texas", "country": "India", "mode": "offline"},
        ).json()
        assert res_unusual["status"] == "completed"
        assert res_unusual["normalized_request"]["location"] == "Texas"
        assert res_unusual["normalized_request"]["country"] == "in"
        assert res_unusual["normalized_request"]["currency"] == "INR"


def test_missing_or_unrecognizable_country_triggers_clarification_and_invalid_fails_422(
    tmp_path: Path,
) -> None:
    """Unknown location without country pauses for country clarification; invalid country returns 422."""
    with _make_client(tmp_path) as client:
        bad = client.post(
            "/api/runs",
            json={"job_role": "Data Analyst", "location": "Springfield", "country": "atlantis", "mode": "offline"},
        )
        assert bad.status_code == 422

        paused = client.post(
            "/api/runs",
            json={"job_role": "Data Analyst", "location": "Springfield", "mode": "offline"},
        )
        assert paused.status_code == 200
        p_body = paused.json()
        assert p_body["status"] == "requires_clarification"
        assert p_body["interrupted"] is True
        assert "country" in p_body["clarification_question_keys"]

        tid = p_body["thread_id"]
        resumed = client.post(
            f"/api/runs/{tid}/resume",
            json={"answers": {"country": "United States"}},
        )
        assert resumed.status_code == 200
        r_body = resumed.json()
        assert r_body["thread_id"] == tid
        assert r_body["status"] == "completed"
        assert r_body["normalized_request"]["location"] == "Springfield"
        assert r_body["normalized_request"]["country"] == "us"
        assert r_body["normalized_request"]["currency"] == "USD"
        assert r_body["talent_market_brief"]["salary_insights"]["groups"][0]["currency"] == "USD"


def test_web_ui_includes_country_selector_and_responsive_grid_rules(tmp_path: Path) -> None:
    """Served HTML includes explicit country selection, table wrappers, and minmax(0, 1fr)."""
    with _make_client(tmp_path) as client:
        html = client.get("/").text
        assert 'id="country"' in html
        assert '<option value="us">United States (US)</option>' in html
        assert '<option value="in">India (IN)</option>' in html
        assert "grid-template-columns: minmax(0, 1fr);" in html
        assert "class=\"table-wrap\"" in html
        assert "min-width: 0;" in html
