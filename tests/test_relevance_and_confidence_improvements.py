"""Regression tests for small-sample confidence/outlook, relevance filtering, and retrieval coverage."""

from datetime import datetime, timedelta, timezone
import json

from langchain_core.messages import AIMessage
import pytest

from app.analytics.engine import MarketAnalyticsEngine
from app.briefing.confidence import assess_confidence
from app.briefing.generator import TalentMarketBriefGenerator, classify_hiring_outlook
from app.briefing.renderer import render_brief_json, render_brief_markdown
from app.nodes.fetch_postings import make_fetch_postings_node
from app.nodes.quality import deduplicate_and_quality
from app.quality.trust_assessor import JobTrustAssessor
from app.schemas.job import JobPosting
from app.services.job_providers.base import JobProvider, JobSearchQuery, JobSearchResult


def _posting(
    idx: int,
    *,
    now: datetime,
    title: str = "Data Analyst",
    location: str | None = "Bengaluru, India",
    city: str | None = "Bengaluru",
    country: str | None = "IN",
    company: str | None = None,
    description: str | None = None,
    days_old: int = 3,
    with_salary: bool = False,
    salary_min: float | None = None,
    salary_max: float | None = None,
    employment_type: str | None = "full_time",
) -> JobPosting:
    desc = (
        description
        if description is not None
        else (
            f"Opportunity #{idx}: Analyze business and product datasets using SQL, Python, "
            "Excel, and Tableau dashboards; build reliable KPI reports and stakeholder insights."
        )
    )
    return JobPosting(
        source="adzuna",
        source_job_id=f"rel-conf-{idx}",
        title=title,
        company=company if company is not None else f"Employer {idx}",
        city=city,
        country=country,
        location=location,
        employment_type=employment_type,
        description=desc,
        salary_min=salary_min if salary_min is not None else (900000.0 if with_salary else None),
        salary_max=salary_max if salary_max is not None else (1400000.0 if with_salary else None),
        salary_currency="INR" if (with_salary or salary_min is not None) else None,
        salary_period="annual" if (with_salary or salary_min is not None) else None,
        salary_is_disclosed=with_salary or salary_min is not None,
        posted_at=now - timedelta(days=days_old),
        job_url=f"https://www.adzuna.in/details/{idx}",
    )


# ---------------------------------------------------------------------------
# Task 1: Confidence calibration and hiring outlook
# ---------------------------------------------------------------------------


def test_five_postings_zero_salaries_stays_low_confidence_and_not_hard_to_fill() -> None:
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    postings = [_posting(i, now=now, with_salary=False, days_old=2) for i in range(5)]
    analytics = MarketAnalyticsEngine().analyze(postings, reference_now=now)

    conf = assess_confidence(analytics, is_synthetic_data=False)
    outlook = classify_hiring_outlook(analytics)

    assert conf.level == "LOW"
    assert conf.score < 50
    assert outlook.rating == "Competitive"
    assert outlook.rating in {"Favourable", "Competitive", "Hard to fill"}
    assert "\n" not in outlook.explanation


def test_five_postings_with_several_disclosed_salaries_still_capped_low() -> None:
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    zero_sal = [_posting(i, now=now, with_salary=False) for i in range(5)]
    with_sal = [_posting(i + 10, now=now, with_salary=(i < 4)) for i in range(5)]

    conf_zero = assess_confidence(MarketAnalyticsEngine().analyze(zero_sal, reference_now=now))
    conf_with = assess_confidence(MarketAnalyticsEngine().analyze(with_sal, reference_now=now))

    # Five retrieved postings must not automatically become MODERATE even when salaries are disclosed
    assert conf_zero.level == "LOW"
    assert conf_with.level == "LOW"
    assert conf_with.score > conf_zero.score
    assert any(
        f.factor_name == "Salary Coverage" and f.status == "favorable" for f in conf_with.factors
    )


def test_larger_sample_with_consistent_evidence_achieves_high_confidence() -> None:
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    postings = [_posting(i, now=now, with_salary=True, days_old=(i % 10) + 1) for i in range(28)]
    analytics = MarketAnalyticsEngine().analyze(postings, reference_now=now)

    conf = assess_confidence(
        analytics,
        is_synthetic_data=False,
        total_api_matches=30,
        configured_result_cap=50,
    )
    outlook = classify_hiring_outlook(analytics, total_api_matches=30, configured_result_cap=50)

    assert conf.level == "HIGH"
    assert outlook.rating == "Favourable"


def test_small_capped_sample_with_large_api_pool_explains_coverage_and_avoids_hard_to_fill() -> None:
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    postings = [_posting(i, now=now, with_salary=False, days_old=4) for i in range(5)]
    analytics = MarketAnalyticsEngine().analyze(postings, reference_now=now)

    conf = assess_confidence(
        analytics,
        is_synthetic_data=False,
        total_api_matches=636,
        configured_result_cap=5,
    )
    outlook = classify_hiring_outlook(
        analytics,
        total_api_matches=636,
        configured_result_cap=5,
    )

    assert conf.level == "LOW"
    coverage_factors = [f for f in conf.factors if f.factor_name == "Retrieval Coverage"]
    assert coverage_factors
    assert coverage_factors[0].status == "limiting"
    assert "636" in coverage_factors[0].detail
    assert outlook.rating == "Competitive"
    assert "636" in outlook.explanation


def test_sparse_aging_single_employer_evidence_is_low_and_hard_to_fill() -> None:
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    stale_sparse = [
        _posting(i, now=now, with_salary=False, days_old=35, company="OnlyOne Corp")
        for i in range(6)
    ]
    analytics = MarketAnalyticsEngine().analyze(stale_sparse, reference_now=now)

    conf = assess_confidence(analytics, is_synthetic_data=False)
    outlook = classify_hiring_outlook(analytics)

    assert conf.level == "LOW"
    assert outlook.rating == "Hard to fill"


# ---------------------------------------------------------------------------
# Task 2: Conservative post-fetch role and location relevance filtering
# ---------------------------------------------------------------------------


def test_relevance_filter_rejects_irrelevant_roles_and_preserves_variants() -> None:
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    assessor = JobTrustAssessor(
        target_role="Data Analyst",
        title_variants=["Business Data Analyst", "Reporting Analyst"],
        target_location="Bengaluru",
        target_country="in",
    )
    postings = [
        _posting(1, now=now, title="Senior Data Analyst", with_salary=True),
        _posting(2, now=now, title="Business Intelligence Analyst", with_salary=True),
        _posting(3, now=now, title="Reporting Analyst", with_salary=True),
        _posting(
            4,
            now=now,
            title="Delivery Driver",
            with_salary=True,
            description="Deliver packages safely around city routes.",
        ),
        _posting(
            5,
            now=now,
            title="Registered Nurse",
            with_salary=True,
            description="Patient care and hospital shift coordination.",
        ),
    ]
    report = assessor.assess_batch(postings, reference_now=now)

    assert report.total_assessed == 5
    assert report.irrelevant_count == 2
    assert report.eligible_for_demand == 3
    assert report.assessments[0].quality_status == "VALID"
    assert report.assessments[1].quality_status == "VALID"
    assert report.assessments[2].quality_status == "VALID"
    assert report.assessments[3].quality_status == "IRRELEVANT"
    assert report.assessments[4].quality_status == "IRRELEVANT"
    assert any("Delivery Driver" in r for r in report.assessments[3].eligibility.exclusion_reasons)
    assert report.assessments[3].eligibility.demand is False
    assert report.assessments[3].eligibility.salary is False
    assert report.assessments[3].eligibility.skills is False


def test_relevance_filter_checks_location_and_allows_missing_optional_metadata() -> None:
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    assessor_in = JobTrustAssessor(
        target_role="Data Analyst",
        target_location="Bengaluru",
        target_country="in",
    )
    in_postings = [
        _posting(1, now=now, location="Bangalore, Karnataka", city="Bangalore", country="IN", with_salary=True),
        _posting(2, now=now, location=None, city=None, country=None, with_salary=True),
        _posting(3, now=now, location="Remote", city=None, country=None, employment_type="remote", with_salary=True),
        _posting(4, now=now, location="India", city=None, country="IN", with_salary=True),
        _posting(5, now=now, location="Mumbai, Maharashtra", city="Mumbai", country="IN", with_salary=True),
        _posting(6, now=now, location="London, UK", city="London", country="GB", with_salary=True),
    ]
    in_report = assessor_in.assess_batch(in_postings, reference_now=now)
    statuses = [a.quality_status for a in in_report.assessments]
    assert statuses[:4] == ["VALID", "VALID", "VALID", "VALID"]
    assert statuses[4] == "IRRELEVANT"
    assert statuses[5] == "IRRELEVANT"

    assessor_tx = JobTrustAssessor(
        target_role="Software Engineer",
        target_location="Texas",
        target_country="us",
    )
    tx_postings = [
        _posting(10, now=now, title="Backend Software Developer", location="Austin, TX", city="Austin", country="US", with_salary=True),
        _posting(11, now=now, title="Software Engineer", location="Chicago, IL", city="Chicago", country="US", with_salary=True),
    ]
    tx_report = assessor_tx.assess_batch(tx_postings, reference_now=now)
    assert tx_report.assessments[0].quality_status == "VALID"
    assert tx_report.assessments[1].quality_status == "IRRELEVANT"


def test_irrelevant_postings_do_not_inflate_demand_and_separate_eligibility_preserved() -> None:
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    assessor = JobTrustAssessor(
        target_role="Data Analyst",
        target_location="Bengaluru",
        target_country="in",
    )
    postings = [
        _posting(1, now=now, title="Data Analyst", with_salary=False),
        _posting(2, now=now, title="Data Analyst", with_salary=True),
        _posting(3, now=now, title="Truck Driver", with_salary=True, description="Commercial driving"),
    ]
    assessments = assessor.assess_batch(postings, reference_now=now).assessments
    result = MarketAnalyticsEngine().analyze(
        postings,
        assessments=assessments,
        reference_now=now,
        expected_currency="INR",
    )

    assert result.counts.total_retrieved == 3
    assert result.counts.irrelevant_excluded == 1
    assert result.counts.eligible_for_demand == 2
    assert result.counts.eligible_for_skills == 2
    assert result.counts.eligible_for_salary == 1
    assert "Truck Driver" not in result.demand.by_role


def test_deduplicate_and_quality_node_filters_off_role_and_off_location_items() -> None:
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    raw = [
        _posting(1, now=now, title="Data Analyst", location="Bengaluru").model_dump(mode="json"),
        _posting(2, now=now, title="Chef", location="Bengaluru", description="Kitchen prep").model_dump(mode="json"),
        _posting(3, now=now, title="Data Analyst", location="London, UK", city="London", country="GB").model_dump(mode="json"),
    ]
    state = {
        "normalized_request": {"job_role": "Data Analyst", "location": "Bengaluru", "country": "in", "currency": "INR"},
        "search_plan": {"primary_role": "Data Analyst", "title_variants": ["Reporting Analyst"], "location": "Bengaluru", "country_code": "in"},
        "retrieved_postings": raw,
        "run_notes": [],
        "checkpoint_metadata": {},
    }
    update = deduplicate_and_quality(state)  # type: ignore[arg-type]
    assert update["quality_report_summary"]["irrelevant_count"] == 2
    assert len(update["eligible_postings_demand"]) == 1


# ---------------------------------------------------------------------------
# Task 3: Retrieval coverage in JSON, Markdown, and LLM tool-calling metadata
# ---------------------------------------------------------------------------


def test_retrieval_coverage_is_consistent_in_json_and_markdown() -> None:
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    assessor = JobTrustAssessor(target_role="Data Analyst", target_location="Bengaluru", target_country="in")
    postings = [
        _posting(i, now=now, title="Data Analyst", with_salary=False) for i in range(4)
    ] + [
        _posting(99, now=now, title="Delivery Driver", description="Parcel delivery")
    ]
    assessments = assessor.assess_batch(postings, reference_now=now).assessments
    analytics = MarketAnalyticsEngine().analyze(postings, assessments=assessments, reference_now=now)
    gen = TalentMarketBriefGenerator()

    brief_capped = gen.generate(
        analytics=analytics,
        normalized_request={"job_role": "Data Analyst", "location": "Bengaluru"},
        data_source="adzuna",
        total_api_matches=636,
        configured_result_cap=5,
    )
    payload = json.loads(render_brief_json(brief_capped))
    md = render_brief_markdown(brief_capped)

    assert payload["metadata"]["total_api_matches"] == 636
    assert payload["metadata"]["total_retrieved_postings"] == 5
    assert payload["metadata"]["unique_eligible_postings"] == 4
    assert payload["metadata"]["relevant_retained_postings"] == 4
    assert payload["metadata"]["configured_result_cap"] == 5
    assert payload["data_quality_and_confidence"]["irrelevant_exclusions"] == 1
    assert "636" in payload["metadata"]["retrieval_coverage_note"]
    assert "| Provider Total Matches | 636 |" in md
    assert "| Retrieved Postings | 5 |" in md
    assert "| Unique Eligible (Relevant) Postings | 4 |" in md
    assert "| Configured Retrieval Cap | 5 |" in md
    assert payload["metadata"]["retrieval_coverage_note"] in md

    # Unavailable API match count must be stated explicitly without inventing a number
    brief_unavail = gen.generate(
        analytics=analytics,
        normalized_request={"job_role": "Data Analyst", "location": "Bengaluru"},
        data_source="adzuna",
        total_api_matches=None,
        configured_result_cap=5,
    )
    md_unavail = render_brief_markdown(brief_unavail)
    assert brief_unavail.metadata.total_api_matches is None
    assert "unavailable" in brief_unavail.metadata.retrieval_coverage_note.lower()
    assert "Unavailable (not supplied by provider)" in md_unavail


class _FakeToolProvider(JobProvider):
    @property
    def provider_name(self) -> str:
        return "adzuna"

    async def search(self, query: JobSearchQuery) -> JobSearchResult:
        now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
        return JobSearchResult(
            provider="adzuna",
            query=query,
            total_results=412,
            pages_fetched=1,
            postings=[_posting(1, now=now, title=query.query, location=query.location or "Bengaluru")],
        )


class _FakeBoundToolModel:
    def __init__(self) -> None:
        self._round = 0

    def bind_tools(self, tools, **kwargs):
        return self

    def invoke(self, messages):
        self._round += 1
        if self._round == 1:
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "search_jobs",
                        "args": {
                            "job_role": "Data Analyst",
                            "location": "Bengaluru",
                            "country": "in",
                            "results_per_page": 5,
                            "page": 1,
                        },
                        "id": "call_1",
                        "type": "tool_call",
                    }
                ],
            )
        return AIMessage(content="Fetched job postings.")


def test_fetch_postings_llm_tool_calling_propagates_total_api_results() -> None:
    node = make_fetch_postings_node(
        provider=_FakeToolProvider(),
        chat_model=_FakeBoundToolModel(),
        fetch_mode="llm_tool_calling",
    )
    state = {
        "search_plan": {
            "primary_role": "Data Analyst",
            "title_variants": ["Data Analyst"],
            "location": "Bengaluru",
            "country_code": "in",
            "max_results": 5,
            "max_pages": 1,
            "days_back": 30,
        },
        "search_attempt": 0,
        "retrieved_postings": [],
        "search_errors": [],
        "run_notes": [],
        "checkpoint_metadata": {},
    }
    update = node(state)  # type: ignore[arg-type]
    assert update["checkpoint_metadata"]["total_api_results"] == 412
    assert update["checkpoint_metadata"]["configured_result_cap"] == 5


def test_software_engineer_relevance_accepts_sw_variants_and_rejects_non_software_engineers() -> None:
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    assessor = JobTrustAssessor(
        target_role="Software Engineer",
        target_location="Bengaluru",
        target_country="in",
    )
    postings = [
        _posting(1, now=now, title="Backend Software Engineer", with_salary=True),
        _posting(2, now=now, title="Full Stack Developer", with_salary=True),
        _posting(
            3,
            now=now,
            title="Civil Engineer",
            with_salary=True,
            description="Structural site supervision and CAD blueprints for bridges.",
        ),
        _posting(
            4,
            now=now,
            title="Mechanical Engineer",
            with_salary=True,
            description="Thermal systems, HVAC design, and manufacturing tolerances.",
        ),
        _posting(
            5,
            now=now,
            title="Electrical Engineer",
            with_salary=True,
            description="High-voltage substation switchgear and PLC panel wiring.",
        ),
    ]
    report = assessor.assess_batch(postings, reference_now=now)

    assert report.total_assessed == 5
    assert report.irrelevant_count == 3
    assert report.eligible_for_demand == 2
    assert report.assessments[0].quality_status == "VALID"
    assert report.assessments[0].eligibility.demand is True
    assert report.assessments[1].quality_status == "VALID"
    assert report.assessments[1].eligibility.demand is True
    assert report.assessments[2].quality_status == "IRRELEVANT"
    assert report.assessments[3].quality_status == "IRRELEVANT"
    assert report.assessments[4].quality_status == "IRRELEVANT"
