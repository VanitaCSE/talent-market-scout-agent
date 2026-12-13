"""Talent Market Brief generator with deterministic templates and optional Groq assistance."""

from collections.abc import Mapping
import json
import re
from typing import Any

from app.analytics.models import MarketAnalyticsResult, SkillFrequency
from app.briefing.confidence import assess_confidence
from app.briefing.evidence import build_evidence_references
from app.config.settings import Settings, get_settings
from app.schemas.job import JobPosting
from app.schemas.output import (
    DataQualityAndConfidenceSection,
    DemandInsightsSection,
    EmployerInsightsSection,
    ExecutiveSummarySection,
    HiringOutlookRating,
    HiringOutlookSection,
    HiringRecommendationSummary,
    InsightConfidenceTag,
    MarketInsight,
    NarrativeDraft,
    NarrativeMode,
    RecencyInsightsSection,
    RecommendationItem,
    ReportMetadata,
    RunNotesSection,
    SalaryInsightsSection,
    SkillsInsightsSection,
    TalentMarketBrief,
)

_NUMBER_RE = re.compile(r"\b\d+(?:,\d{3})*(?:\.\d+)?\b")
_FORBIDDEN_CLAIM_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bstatistically\s+validated\b", re.IGNORECASE),
    re.compile(r"\bproves?\s+(?:company|business|headcount)\s+growth\b", re.IGNORECASE),
    re.compile(r"\bguaranteed\s+hiring\b", re.IGNORECASE),
)
_SOFT_SKILL_CATEGORIES = frozenset({"Soft Skills"})


def _collect_grounded_numbers(analytics: MarketAnalyticsResult) -> set[float]:
    """Collect every legitimate numeric value present in MarketAnalyticsResult."""
    allowed: set[float] = {7.0, 24.0, 25.0, 30.0, 45.0, 50.0, 75.0, 100.0}

    def _add(val: int | float | None) -> None:
        if val is None:
            return
        num = float(val)
        allowed.add(num)
        allowed.add(round(num, 0))
        allowed.add(round(num, 1))
        allowed.add(round(num, 2))

    counts = analytics.counts
    for field_val in (
        counts.total_retrieved,
        counts.unique_non_duplicate,
        counts.duplicate_excluded,
        counts.stale_excluded,
        counts.high_risk_or_review_excluded,
        counts.eligible_for_demand,
        counts.eligible_for_salary,
        counts.eligible_for_skills,
    ):
        _add(field_val)

    for v in analytics.demand.by_role.values():
        _add(v)
    for v in analytics.demand.by_location.values():
        _add(v)
    for v in analytics.demand.by_work_mode.values():
        _add(v)
    for v in analytics.demand.by_employment_type.values():
        _add(v)

    sal = analytics.salary
    _add(sal.disclosed_count)
    _add(sal.missing_or_ineligible_count)
    _add(sal.missing_salary_pct)
    if counts.eligible_for_demand > 0:
        _add(100.0 - sal.missing_salary_pct)
        _add((sal.disclosed_count / counts.eligible_for_demand) * 100.0)
    _add(sal.predicted_excluded_count)
    _add(sal.invalid_salary_excluded_count)
    for g in sal.groups:
        for gv in (
            g.posting_count,
            g.min_salary,
            g.max_salary,
            g.mean_salary,
            g.median_salary,
            g.percentile_25,
            g.percentile_75,
            g.salary_range,
        ):
            _add(gv)

    _add(analytics.skills.eligible_posting_count)
    _add(analytics.skills.total_unique_skills_found)
    for sk in analytics.skills.skills:
        _add(sk.count)
        _add(sk.percentage)

    _add(analytics.employers.unique_known_employers)
    _add(analytics.employers.unknown_employer_postings)
    for emp_cnt in analytics.employers.postings_per_employer.values():
        _add(emp_cnt)

    rec = analytics.recency
    for rv in (
        rec.within_7_days,
        rec.within_30_days,
        rec.days_8_to_30,
        rec.older_than_30_days,
        rec.missing_date,
        rec.future_dated,
    ):
        _add(rv)

    return allowed


def validate_narrative_against_analytics(
    draft: NarrativeDraft,
    analytics: MarketAnalyticsResult,
) -> tuple[bool, str | None]:
    """Reject LLM narrative prose containing ungrounded numbers or forbidden claims."""
    grounded = _collect_grounded_numbers(analytics)
    texts = [
        *draft.executive_observations,
        draft.demand_interpretation,
        draft.salary_interpretation,
        draft.skills_interpretation,
        draft.employer_interpretation,
        draft.recency_interpretation,
    ]
    for block in texts:
        for pattern in _FORBIDDEN_CLAIM_PATTERNS:
            if pattern.search(block):
                return False, f"Unsupported claim pattern detected: '{pattern.pattern}'"

        for raw_num in _NUMBER_RE.findall(block):
            parsed = float(raw_num.replace(",", ""))
            if any(abs(parsed - g) <= 0.11 for g in grounded):
                continue
            return False, f"Ungrounded numeric value '{raw_num}' not present in analytics."

    return True, None


def _build_deterministic_narrative(
    analytics: MarketAnalyticsResult,
    requested_role: str,
    requested_location: str,
    is_synthetic_data: bool,
) -> NarrativeDraft:
    """Create purely template-based interpretations grounded strictly in analytics."""
    counts = analytics.counts
    prefix = "[SYNTHETIC FIXTURE DATA] " if is_synthetic_data else ""

    # Executive observations
    observations: list[str] = []
    if counts.eligible_for_demand == 0:
        if counts.total_retrieved == 0:
            observations.append(
                f"{prefix}Zero job postings were retrieved for '{requested_role}' ({requested_location}); "
                "insufficient evidence to assess demand (does not prove low market demand)."
            )
        else:
            observations.append(
                f"{prefix}Retrieved {counts.total_retrieved} posting(s) for '{requested_role}' ({requested_location}), "
                "but 0 remained eligible after duplicate, relevance, and quality filters."
            )
    else:
        observations.append(
            f"{prefix}Analyzed {counts.eligible_for_demand} unique quality-eligible posting(s) "
            f"out of {counts.total_retrieved} retrieved for {requested_role} ({requested_location})."
        )
        if analytics.demand.by_location:
            top_loc, top_loc_cnt = next(iter(analytics.demand.by_location.items()))
            observations.append(
                f"Highest observed posting volume appeared in {top_loc} ({top_loc_cnt} posting(s))."
            )
        if analytics.skills.skills:
            top_three = ", ".join(
                f"{s.skill} ({s.percentage:.1f}%)" for s in analytics.skills.skills[:3]
            )
            observations.append(f"Most frequently mentioned catalogued skills: {top_three}.")

    # Demand interpretation
    if analytics.demand.status == "unavailable":
        demand_interp = (
            "Demand breakdown is unavailable because 0 unique postings passed quality and "
            "freshness eligibility checks."
        )
    else:
        top_role, top_role_cnt = next(iter(analytics.demand.by_role.items()))
        top_loc, top_loc_cnt = next(iter(analytics.demand.by_location.items()))
        top_wm, top_wm_cnt = next(iter(analytics.demand.by_work_mode.items()))
        demand_interp = (
            f"Across {counts.eligible_for_demand} eligible posting(s), '{top_role}' led observed "
            f"role volume ({top_role_cnt}), '{top_loc}' led location volume ({top_loc_cnt}), "
            f"and '{top_wm}' was the most frequent work-mode tag ({top_wm_cnt})."
        )

    # Salary interpretation
    sal = analytics.salary
    if sal.status == "unavailable" or not sal.groups:
        salary_interp = (
            f"Salary benchmarks are unavailable ({sal.unavailable_reason or 'no disclosed data'}). "
            f"{sal.missing_salary_pct:.1f}% of eligible postings lacked valid disclosed salary."
        )
    elif len(sal.groups) == 1:
        g = sal.groups[0]
        salary_interp = (
            f"Based on {g.posting_count} employer-disclosed {g.currency}/{g.period} posting(s) "
            f"({100.0 - sal.missing_salary_pct:.1f}% coverage), observed median midpoint is "
            f"{g.currency} {g.median_salary:,.2f} (middle 50%: {g.percentile_25:,.2f}–"
            f"{g.percentile_75:,.2f}); {sal.missing_salary_pct:.1f}% lacked valid disclosed pay."
        )
    else:
        group_summaries = "; ".join(
            f"{g.currency}/{g.period}: median {g.median_salary:,.2f} (n={g.posting_count})"
            for g in sal.groups
        )
        salary_interp = (
            f"Multiple salary currencies or pay periods were kept separate without speculative "
            f"conversion: {group_summaries}."
        )

    # Skills interpretation
    sk = analytics.skills
    if sk.status == "unavailable" or not sk.skills:
        skills_interp = (
            "No catalogued skill frequencies could be reported from the current posting cohort."
        )
    else:
        leading = ", ".join(f"{s.skill} ({s.count}/{sk.eligible_posting_count})" for s in sk.skills[:5])
        skills_interp = (
            f"Identified {sk.total_unique_skills_found} unique catalogued skill(s) across "
            f"{sk.eligible_posting_count} posting(s); top mentions: {leading}."
        )

    # Employer interpretation
    emp = analytics.employers
    if emp.status == "unavailable":
        employer_interp = "Employer concentration is unavailable because 0 demand-eligible postings exist."
    else:
        top_part = ""
        if emp.top_employers:
            top_e = emp.top_employers[0]
            top_part = f" Most frequent named advertiser: {top_e['employer']} ({top_e['count']} posting(s))."
        employer_interp = (
            f"Observed {emp.unique_known_employers} distinct named employer(s) and "
            f"{emp.unknown_employer_postings} posting(s) with unknown employer names.{top_part} "
            "Counts reflect retrieved advertisements only, not confirmed headcount expansion."
        )

    # Recency interpretation
    rec = analytics.recency
    if rec.status == "unavailable":
        recency_interp = "Posting recency distribution is unavailable."
    else:
        recency_interp = (
            f"{rec.within_7_days} unique posting(s) appeared within 7 days and "
            f"{rec.within_30_days} within 30 days; {rec.older_than_30_days} were older than 30 days, "
            f"{rec.missing_date} lacked dates, and {rec.future_dated} were future-dated."
        )

    return NarrativeDraft(
        executive_observations=observations,
        demand_interpretation=demand_interp,
        salary_interpretation=salary_interp,
        skills_interpretation=skills_interp,
        employer_interpretation=employer_interp,
        recency_interpretation=recency_interp,
    )


def _build_retrieval_coverage_note(
    counts: Any,
    total_api_matches: int | None = None,
    configured_result_cap: int | None = None,
) -> str:
    """Build a factual summary separating API matches, retrieved rows, and relevant retained postings."""
    retrieved = counts.total_retrieved
    retained = counts.eligible_for_demand
    api_part = (
        f"Provider reported {total_api_matches} total matching posting(s)"
        if total_api_matches is not None
        else "Total provider match count is unavailable (not supplied by provider)"
    )
    cap_part = (
        f", constrained by a configured retrieval cap of {configured_result_cap} posting(s)"
        if configured_result_cap is not None and retrieved <= configured_result_cap
        and (total_api_matches is None or total_api_matches > configured_result_cap or retrieved >= configured_result_cap)
        else ""
    )
    exclusions: list[str] = []
    if getattr(counts, "duplicate_excluded", 0) > 0:
        exclusions.append(f"{counts.duplicate_excluded} duplicate")
    if getattr(counts, "irrelevant_excluded", 0) > 0:
        exclusions.append(f"{counts.irrelevant_excluded} irrelevant")
    if getattr(counts, "stale_excluded", 0) > 0:
        exclusions.append(f"{counts.stale_excluded} stale")
    if getattr(counts, "high_risk_or_review_excluded", 0) > 0:
        exclusions.append(f"{counts.high_risk_or_review_excluded} high-risk/review")
    excl_note = f" ({', '.join(exclusions)} excluded)" if exclusions else ""
    return (
        f"{api_part}; retrieved {retrieved} posting(s){cap_part}, and retained "
        f"{retained} unique relevant posting(s){excl_note}."
    )


def classify_hiring_outlook(
    analytics: MarketAnalyticsResult,
    total_api_matches: int | None = None,
    configured_result_cap: int | None = None,
) -> HiringOutlookSection:
    """Deterministically classify market outlook using a transparent demand-side heuristic.

    Note: Job postings measure employer demand only; candidate supply is unmeasured.
    Small or capped retrieval samples must not be labeled 'Hard to fill' solely due to
    retrieval caps or missing salary disclosures when fresh multi-employer activity exists.
    """
    counts = analytics.counts
    eligible = counts.eligible_for_demand
    known_emp = analytics.employers.unique_known_employers
    within_30 = analytics.recency.within_30_days
    older_30 = analytics.recency.older_than_30_days
    disclosed = analytics.salary.disclosed_count
    sample_capped = bool(
        (total_api_matches is not None and total_api_matches > counts.total_retrieved)
        or (configured_result_cap is not None and counts.total_retrieved >= configured_result_cap)
    )

    if eligible == 0:
        if counts.total_retrieved == 0:
            explanation = (
                f"Insufficient evidence: 0 postings were retrieved for the executed query "
                f"(candidate supply and market demand cannot be assessed from zero results)."
            )
        else:
            explanation = (
                f"Insufficient evidence: {counts.total_retrieved} posting(s) retrieved, but 0 remained "
                "eligible after relevance, duplicate, and quality checks (candidate supply is unmeasured)."
            )
        return HiringOutlookSection(
            rating="Insufficient evidence",
            explanation=explanation,
            evidence_basis=f"eligible_for_demand=0, total_retrieved={counts.total_retrieved}",
        )

    if eligible <= 5:
        hard_scarcity = older_30 > within_30 or (
            known_emp <= 1 and not (total_api_matches is not None and total_api_matches > counts.total_retrieved)
        )
        rating: HiringOutlookRating = "Hard to fill" if hard_scarcity else "Competitive"
        api_context = (
            f" within {total_api_matches} total API match(es)"
            if total_api_matches is not None
            else ""
        )
        pay_note = "no disclosed salaries" if disclosed == 0 else f"{disclosed} disclosed pay"
        return HiringOutlookSection(
            rating=rating,
            explanation=(
                f"Small-sample directional outlook ({eligible} relevant posting(s) across {known_emp} employer(s)"
                f"{api_context}, {pay_note}); {'aging/single-employer concentration suggests tighter sourcing' if hard_scarcity else 'bounded sample prevents Favourable classification'} and candidate supply is unmeasured."
            ),
            evidence_basis=(
                f"eligible_for_demand={eligible}, known_employers={known_emp}, "
                f"within_30d={within_30}, disclosed_salary={disclosed}"
                + (f", total_api_matches={total_api_matches}" if total_api_matches is not None else "")
            ),
        )

    fresh_share = within_30 / eligible
    if (
        (older_30 > within_30 and known_emp < 4)
        or (
            eligible < 10
            and (
                older_30 > within_30
                or (known_emp <= 2 and not (sample_capped and within_30 == eligible))
            )
        )
    ):
        return HiringOutlookSection(
            rating="Hard to fill",
            explanation=(
                f"Narrow or aging demand visibility ({eligible} eligible postings, {known_emp} known employer(s), "
                f"{within_30} within 30d; candidate supply unmeasured) indicates proactive sourcing is needed."
            ),
            evidence_basis=(
                f"eligible_for_demand={eligible}, known_employers={known_emp}, "
                f"within_30d={within_30}, older_than_30d={older_30}, disclosed_salary={disclosed}"
            ),
        )

    if (
        eligible >= 15
        and known_emp >= 5
        and analytics.employers.unknown_employer_postings <= eligible // 2
        and fresh_share >= 0.5
        and disclosed >= 1
        and counts.high_risk_or_review_excluded <= max(2, counts.total_retrieved // 5)
    ):
        return HiringOutlookSection(
            rating="Favourable",
            explanation=(
                f"Broad active employer demand ({eligible} eligible postings across {known_emp} employers, "
                f"{within_30} within 30d; candidate supply unmeasured) supports clear market benchmarking."
            ),
            evidence_basis=(
                f"eligible_for_demand={eligible}, known_employers={known_emp}, "
                f"within_30d={within_30}, disclosed_salary={disclosed}"
            ),
        )

    return HiringOutlookSection(
        rating="Competitive",
        explanation=(
            f"Active multi-employer demand ({eligible} eligible postings across {known_emp} employers, "
            f"{disclosed} disclosing pay; candidate supply unmeasured) suggests balanced hiring competition."
        ),
        evidence_basis=(
            f"eligible_for_demand={eligible}, known_employers={known_emp}, "
            f"within_30d={within_30}, disclosed_salary={disclosed}"
        ),
    )


def _tag_from_support(support: int, base_level: str) -> InsightConfidenceTag:
    """Assign High / Medium / Low confidence tag conservatively from support count."""
    if support <= 0 or support < 5:
        return "Low"
    if support >= 25 and base_level == "HIGH":
        return "High"
    return "Medium"


def _build_confidence_tagged_insights(
    analytics: MarketAnalyticsResult,
    overall_confidence: str,
) -> list[MarketInsight]:
    """Produce structured MarketInsight items where every finding has an explicit confidence tag."""
    counts = analytics.counts
    eligible = counts.eligible_for_demand
    items: list[MarketInsight] = []

    if eligible == 0:
        return [
            MarketInsight(
                finding="No eligible job postings remained after quality and duplicate filtering.",
                confidence="Low",
                supporting_postings=0,
                evidence=(
                    f"total_retrieved={counts.total_retrieved}, duplicates={counts.duplicate_excluded}, "
                    f"high_risk_or_review={counts.high_risk_or_review_excluded}, stale={counts.stale_excluded}"
                ),
            )
        ]

    # 1. Demand concentration insight
    top_loc, top_loc_cnt = (
        next(iter(analytics.demand.by_location.items()))
        if analytics.demand.by_location
        else ("Unspecified", 0)
    )
    items.append(
        MarketInsight(
            finding=f"Observed active demand across {eligible} eligible posting(s), led by '{top_loc}' ({top_loc_cnt}).",
            confidence=_tag_from_support(eligible, overall_confidence),
            supporting_postings=eligible,
            evidence=f"eligible_for_demand={eligible}, top_location='{top_loc}' ({top_loc_cnt})",
        )
    )

    # 2. Compensation insight
    sal = analytics.salary
    if sal.status == "available" and sal.groups:
        g0 = sal.groups[0]
        items.append(
            MarketInsight(
                finding=(
                    f"Disclosed {g0.currency}/{g0.period} median midpoint is {g0.currency} {g0.median_salary:,.2f} "
                    f"(middle 50%: {g0.percentile_25:,.2f}–{g0.percentile_75:,.2f})."
                ),
                confidence=_tag_from_support(g0.posting_count, overall_confidence),
                supporting_postings=g0.posting_count,
                evidence=(
                    f"disclosed={g0.posting_count}/{eligible} ({100.0 - sal.missing_salary_pct:.1f}% coverage), "
                    f"predicted_excluded={sal.predicted_excluded_count}"
                ),
            )
        )
    else:
        items.append(
            MarketInsight(
                finding="Compensation benchmarks are unavailable due to missing or predicted-only salary data.",
                confidence="Low",
                supporting_postings=0,
                evidence=f"disclosed_count=0/{eligible}, missing_pct={sal.missing_salary_pct:.1f}%",
            )
        )

    # 3. Skills insight
    if analytics.skills.skills:
        top_sk = analytics.skills.skills[0]
        items.append(
            MarketInsight(
                finding=f"Most frequently detected catalogued skill is '{top_sk.skill}' ({top_sk.percentage:.1f}%).",
                confidence=_tag_from_support(top_sk.count, overall_confidence),
                supporting_postings=top_sk.count,
                evidence=f"{top_sk.skill}: {top_sk.count}/{analytics.skills.eligible_posting_count} postings",
            )
        )

    # 4. Employer insight
    emp = analytics.employers
    if emp.unique_known_employers > 0:
        items.append(
            MarketInsight(
                finding=(
                    f"Postings span {emp.unique_known_employers} distinct named employer(s) "
                    f"({emp.unknown_employer_postings} unknown)."
                ),
                confidence=_tag_from_support(eligible, overall_confidence),
                supporting_postings=eligible,
                evidence=f"unique_known_employers={emp.unique_known_employers}, unknown={emp.unknown_employer_postings}",
            )
        )

    return items


def _build_recommendations(
    analytics: MarketAnalyticsResult,
    confidence_level: str,
) -> list[RecommendationItem]:
    """Generate practical TA/recruiter recommendations separated strictly from facts."""
    recs: list[RecommendationItem] = []

    # 1. Location & sourcing recommendation
    if analytics.demand.by_location:
        top_loc, top_cnt = next(iter(analytics.demand.by_location.items()))
        recs.append(
            RecommendationItem(
                category="sourcing_focus",
                title="Prioritize Sourcing Channels Where Postings Concentrate",
                recommendation=(
                    f"Consider anchoring initial candidate outreach in '{top_loc}' while reviewing "
                    "whether remote/hybrid flexibility matches client requisition priorities."
                ),
                observed_evidence_basis=(
                    f"Observed {top_cnt} of {analytics.counts.eligible_for_demand} eligible "
                    f"posting(s) tagged with location '{top_loc}'."
                ),
                caveat_or_unknown="Active API posting share may underrepresent direct referrals or unadvertised roles.",
            )
        )
    else:
        recs.append(
            RecommendationItem(
                category="sourcing_focus",
                title="Expand Search Parameters Before Launch",
                recommendation="Clarify alternative job titles or adjacent geographies before committing sourcing budget.",
                observed_evidence_basis=(
                    f"Only {analytics.counts.eligible_for_demand} unique eligible posting(s) observed."
                ),
                caveat_or_unknown="Insufficient active postings to confirm geographic concentration.",
            )
        )

    # 2. Skills screening recommendation
    if analytics.skills.skills:
        top_skills_str = ", ".join(
            f"{s.skill} ({s.percentage:.1f}%)" for s in analytics.skills.skills[:4]
        )
        recs.append(
            RecommendationItem(
                category="skills_screen",
                title="Align Intake Calibration with Frequently Observed Skills",
                recommendation=(
                    f"Use the leading observed skills ({', '.join(analytics.skills.top_skills[:4])}) "
                    "to separate must-have screening criteria from nice-to-have requirements with the hiring manager."
                ),
                observed_evidence_basis=(
                    f"Skills extracted from {analytics.skills.eligible_posting_count} posting(s): {top_skills_str}."
                ),
                caveat_or_unknown="Dictionary matching covers catalogued skills only; niche domain tools may not appear.",
            )
        )

    # 3. Compensation benchmark recommendation
    sal = analytics.salary
    if sal.status == "unavailable" or sal.disclosed_count < 3:
        recs.append(
            RecommendationItem(
                category="compensation_strategy",
                title="Collect Internal Compensation Bands Before Setting Offers",
                recommendation=(
                    "Do not rely solely on public posting salaries for offer calibration; pair "
                    "findings with HR compensation surveys and recruiter screen expectations."
                ),
                observed_evidence_basis=(
                    f"Only {sal.disclosed_count} posting(s) disclosed valid salary "
                    f"({sal.missing_salary_pct:.1f}% missing or ineligible)."
                ),
                caveat_or_unknown="Public job postings frequently omit employer compensation ranges.",
            )
        )
    else:
        g0 = sal.groups[0]
        recs.append(
            RecommendationItem(
                category="compensation_strategy",
                title="Benchmark Budget Against Disclosed Compensation Ranges with Disclosure Caveats",
                recommendation=(
                    f"Share the observed {g0.currency}/{g0.period} middle-50% range as a directional "
                    "reference while confirming candidate salary expectations during screening."
                ),
                observed_evidence_basis=(
                    f"{sal.disclosed_count} disclosed posting(s); {g0.currency}/{g0.period} "
                    f"median {g0.median_salary:,.2f}, P25–P75 {g0.percentile_25:,.2f}–{g0.percentile_75:,.2f}."
                ),
                caveat_or_unknown=f"{sal.missing_salary_pct:.1f}% of eligible postings omitted or withheld salary.",
            )
        )

    # 4. Data improvement recommendation
    recs.append(
        RecommendationItem(
            category="data_collection",
            title="Improve Evidence Coverage Where Confidence Is Constrained",
            recommendation=(
                "Supplement single-source results with additional authorized job providers or expanded "
                "date windows, and verify unknown-employer postings before outreach."
            ),
            observed_evidence_basis=(
                f"Current evidence confidence is {confidence_level}; "
                f"unknown_employer={analytics.employers.unknown_employer_postings}, "
                f"duplicates_excluded={analytics.counts.duplicate_excluded}."
            ),
            caveat_or_unknown="Single aggregator snapshot does not capture confidential or internal mobility requisitions.",
        )
    )
    return recs


class TalentMarketBriefGenerator:
    """Builds validated TalentMarketBrief instances from deterministic analytics output."""

    def __init__(
        self,
        settings: Settings | None = None,
        narrative_model: Any | None = None,
        use_llm_narrative: bool = False,
    ) -> None:
        self._settings = settings or get_settings()
        self._narrative_model = narrative_model
        self._use_llm_narrative = use_llm_narrative

    def generate(
        self,
        analytics: MarketAnalyticsResult,
        normalized_request: Mapping[str, Any] | None = None,
        eligible_demand_postings: list[JobPosting] | None = None,
        eligible_salary_postings: list[JobPosting] | None = None,
        data_source: str = "unknown",
        is_synthetic_data: bool = False,
        search_errors: list[str] | None = None,
        run_notes: list[str] | None = None,
        original_request: dict[str, Any] | str | None = None,
        clarifying_questions: list[str] | None = None,
        user_answers: list[dict[str, Any]] | None = None,
        search_assumptions: list[str] | None = None,
        deduplicated_count: int | None = None,
        retries: int = 0,
        total_api_matches: int | None = None,
        configured_result_cap: int | None = None,
        retrieval_outcome: str | None = None,
        retrieval_diagnostic: str | None = None,
        search_attempts: int | None = None,
        http_requests_count: int = 0,
        pages_retrieved: int = 0,
        target_eligible_postings: int | None = None,
        target_reached: bool | None = None,
        retrieval_stop_reason: str = "",
    ) -> TalentMarketBrief:
        """Transform deterministic analytics into a validated TalentMarketBrief."""
        req = dict(normalized_request or {})
        requested_role = str(req.get("job_role") or "Unspecified Role")
        seniority = str(req.get("seniority") or "").strip()
        display_role = (
            f"{seniority} {requested_role}".strip()
            if seniority and seniority.lower() not in requested_role.lower()
            else requested_role
        )
        requested_location = str(req.get("location") or "Unspecified Location")
        work_mode = req.get("work_mode")

        counts = analytics.counts
        confidence = assess_confidence(
            analytics=analytics,
            is_synthetic_data=is_synthetic_data,
            search_errors=search_errors,
            total_api_matches=total_api_matches,
            configured_result_cap=configured_result_cap,
        )
        retrieval_coverage_note = _build_retrieval_coverage_note(
            counts=counts,
            total_api_matches=total_api_matches,
            configured_result_cap=configured_result_cap,
        )

        # Deterministic baseline prose (always available)
        baseline_draft = _build_deterministic_narrative(
            analytics=analytics,
            requested_role=display_role,
            requested_location=requested_location,
            is_synthetic_data=is_synthetic_data,
        )
        active_draft = baseline_draft
        narrative_mode: NarrativeMode = "deterministic_template"
        fallback_reason: str | None = None

        if self._use_llm_narrative or self._narrative_model is not None:
            assisted_draft, mode_used, reason = self._try_groq_narrative(
                analytics=analytics,
                requested_role=display_role,
                requested_location=requested_location,
                is_synthetic_data=is_synthetic_data,
            )
            if assisted_draft is not None:
                active_draft = assisted_draft
            narrative_mode = mode_used
            fallback_reason = reason

        # Limitations & unknown-information assembly
        sample_limits: list[str] = []
        if counts.eligible_for_demand == 0:
            if retrieval_outcome in {"provider_error", "no_tool_call"}:
                sample_limits.append(
                    "Retrieval failed or did not complete a valid provider query; market brief lacks posting data."
                )
            elif counts.total_retrieved == 0:
                sample_limits.append(
                    "API retrieval returned 0 matching postings for the executed query constraints "
                    "(insufficient retrieved evidence does not prove low actual market demand)."
                )
            else:
                sample_limits.append(
                    f"Retrieved {counts.total_retrieved} posting(s), but 0 remained eligible after relevance, "
                    "duplicate, and quality filtering."
                )
            if retrieval_diagnostic:
                sample_limits.append(retrieval_diagnostic)
        elif counts.eligible_for_demand <= 5:
            sample_limits.append(
                f"Small sample size ({counts.eligible_for_demand} unique relevant posting(s)); "
                "results are directional only."
            )
        elif counts.eligible_for_demand < 25:
            sample_limits.append(
                f"Moderate sample size ({counts.eligible_for_demand} unique relevant posting(s)); "
                "25+ recommended for high coverage."
            )
        if total_api_matches is not None and total_api_matches > counts.total_retrieved:
            sample_limits.append(retrieval_coverage_note)
        elif configured_result_cap is not None and counts.total_retrieved >= configured_result_cap:
            sample_limits.append(retrieval_coverage_note)

        source_limits: list[str] = list(analytics.limitations)
        if is_synthetic_data:
            source_limits.insert(
                0,
                "Dataset is marked as SYNTHETIC FIXTURE DATA for testing/demonstration, not live job market findings.",
            )
        if search_errors:
            source_limits.append(f"Collection recorded {len(search_errors)} search/provider error(s).")
        if fallback_reason:
            source_limits.append(f"Narrative generation note: {fallback_reason}")

        unknowns: list[str] = []
        if analytics.salary.status == "unavailable":
            unknowns.append(
                analytics.salary.unavailable_reason
                or "Disclosed salary statistics are unavailable."
            )
        elif analytics.salary.missing_or_ineligible_count > 0:
            unknowns.append(
                f"Compensation unknown/ineligible for {analytics.salary.missing_or_ineligible_count} "
                f"eligible posting(s) ({analytics.salary.missing_salary_pct:.1f}%)."
            )
        if analytics.employers.unknown_employer_postings > 0:
            unknowns.append(
                f"Employer name missing/unknown on {analytics.employers.unknown_employer_postings} eligible posting(s)."
            )
        if analytics.recency.missing_date > 0:
            unknowns.append(
                f"Publication date missing on {analytics.recency.missing_date} unique posting(s)."
            )
        if not analytics.skills.skills:
            unknowns.append("No catalogued skills matched within eligible postings.")

        # Split technical vs non-technical skills cleanly
        tech_skills: list[SkillFrequency] = [
            s for s in analytics.skills.skills if s.category not in _SOFT_SKILL_CATEGORIES
        ]
        soft_skills: list[SkillFrequency] = [
            s for s in analytics.skills.skills if s.category in _SOFT_SKILL_CATEGORIES
        ]
        attention_skills = [s.skill for s in analytics.skills.skills[:5]]

        # Salary warnings & insufficiency notes
        salary_warnings: list[str] = []
        if analytics.salary.missing_or_ineligible_count > 0:
            salary_warnings.append(
                f"{analytics.salary.missing_salary_pct:.1f}% of demand-eligible postings "
                f"({analytics.salary.missing_or_ineligible_count}/{counts.eligible_for_demand}) "
                "lacked valid employer-disclosed salary."
            )
        if analytics.salary.predicted_excluded_count > 0:
            salary_warnings.append(
                f"Excluded {analytics.salary.predicted_excluded_count} provider-predicted salary record(s) to avoid synthetic estimates."
            )
        if len(analytics.salary.groups) > 1:
            salary_warnings.append(
                "Multiple currencies or salary periods detected; groups are reported separately without conversion."
            )

        insufficiency_notice: str | None = None
        if analytics.salary.status == "unavailable":
            insufficiency_notice = (
                analytics.salary.unavailable_reason
                or "Salary data is insufficient to compute compensation benchmarks."
            )
        elif analytics.salary.disclosed_count < 3:
            insufficiency_notice = (
                f"Only {analytics.salary.disclosed_count} valid disclosed salary posting(s); "
                "compensation statistics may not reflect the broader market."
            )

        hiring_outlook = classify_hiring_outlook(
            analytics,
            total_api_matches=total_api_matches,
            configured_result_cap=configured_result_cap,
        )
        evidence_refs = build_evidence_references(
            analytics=analytics,
            data_source=data_source,
            eligible_demand_postings=eligible_demand_postings,
            eligible_salary_postings=eligible_salary_postings,
            hiring_outlook=hiring_outlook,
        )
        recommendations = _build_recommendations(analytics, confidence.level)
        insights = _build_confidence_tagged_insights(analytics, confidence.level)
        resolved_attempts = (
            search_attempts if search_attempts is not None else (max(0, int(retries)) + 1)
        )
        resolved_target_reached = (
            target_reached
            if target_reached is not None
            else (
                counts.eligible_for_demand >= target_eligible_postings
                if target_eligible_postings is not None
                else None
            )
        )
        resolved_partial = bool(
            resolved_target_reached is False
            or (
                target_eligible_postings is not None
                and counts.eligible_for_demand < target_eligible_postings
            )
            or retrieval_outcome in {"provider_error", "http_request_budget_exhausted", "raw_posting_cap_reached"}
        )
        resolved_dedup_count = (
            deduplicated_count
            if deduplicated_count is not None
            else counts.unique_non_duplicate
        )
        structured_run_notes = RunNotesSection(
            original_request=original_request if original_request is not None else req,
            clarifying_questions=list(clarifying_questions or []),
            user_answers=list(user_answers or []),
            search_assumptions=list(search_assumptions or []),
            raw_posting_count=counts.total_retrieved,
            deduplicated_count=resolved_dedup_count,
            relevant_retained_count=counts.eligible_for_demand,
            duplicate_excluded_count=counts.duplicate_excluded,
            stale_excluded_count=counts.stale_excluded,
            high_risk_excluded_count=counts.high_risk_or_review_excluded,
            irrelevant_excluded_count=counts.irrelevant_excluded,
            exclusion_reasons_breakdown=dict(counts.exclusion_reasons_breakdown),
            total_api_matches=total_api_matches,
            configured_result_cap=configured_result_cap,
            search_attempts=resolved_attempts,
            http_requests_count=http_requests_count,
            pages_retrieved=pages_retrieved,
            target_eligible_postings=target_eligible_postings,
            target_reached=resolved_target_reached,
            is_partial_retrieval=resolved_partial,
            retrieval_stop_reason=retrieval_stop_reason,
            retrieval_coverage_note=retrieval_coverage_note,
            retries=max(0, int(retries)),
            limitations=[*sample_limits, *source_limits],
            execution_trace=list(run_notes or []),
        )

        combined_exec_limits = list(dict.fromkeys([*sample_limits, *source_limits]))[:5]
        overview_wm = f", work mode '{work_mode}'" if work_mode else ""
        synth_tag = " [SYNTHETIC FIXTURES]" if is_synthetic_data else ""
        request_overview = (
            f"Talent market brief{synth_tag} for '{display_role}' in '{requested_location}'"
            f"{overview_wm}, drawing on {counts.total_retrieved} retrieved posting(s) "
            f"from '{data_source}' ({counts.eligible_for_demand} unique eligible)."
        )

        # Build concise 2-3 sentence executive summary paragraph
        sal_grp = analytics.salary.groups[0] if analytics.salary.groups else None
        if counts.eligible_for_demand == 0:
            sentence_2 = (
                "Insufficient evidence to benchmark market demand, compensation, or skills because zero eligible "
                "postings were available after retrieval and quality filtering (this reflects limited query matches "
                "or retrieval failures rather than proven low market demand)."
            )
            sentence_3 = (
                f"Hiring outlook is {hiring_outlook.rating} ({confidence.level} confidence); "
                "no salary bands or catalogued skill frequencies are asserted without posting evidence."
            )
        else:
            sentence_2 = (
                f"Disclosed {sal_grp.currency}/{sal_grp.period} median salary is {sal_grp.currency} {sal_grp.median_salary:,.2f} "
                f"(middle 50%: {sal_grp.percentile_25:,.2f}–{sal_grp.percentile_75:,.2f} across {sal_grp.posting_count} posting(s))."
                if sal_grp is not None
                else "Disclosed employer compensation data is currently insufficient to establish a market salary band."
            )
            sentence_3 = (
                f"Hiring outlook is {hiring_outlook.rating} ({confidence.level} confidence); top catalogued skills include "
                f"{', '.join(analytics.skills.top_skills[:4]) or 'none matched'}."
            )
        exec_summary_text = f"{request_overview} {sentence_2} {sentence_3}"

        suggested_title = display_role
        salary_band = (
            f"{sal_grp.currency} {sal_grp.percentile_25:,.2f}–{sal_grp.percentile_75:,.2f} "
            f"({sal_grp.period} middle 50%, n={sal_grp.posting_count})"
            if sal_grp is not None
            else (
                "Unavailable — zero eligible postings retrieved; confirm compensation with internal HR bands"
                if counts.eligible_for_demand == 0
                else "Insufficient disclosed salary data — confirm compensation with internal HR bands"
            )
        )
        rec_summary = HiringRecommendationSummary(
            suggested_job_title=suggested_title,
            salary_band=salary_band,
            top_skills=list(analytics.skills.top_skills[:5]) if counts.eligible_for_demand > 0 else [],
            basis_note=(
                f"Grounded in {counts.eligible_for_demand} eligible posting(s); "
                f"{analytics.salary.disclosed_count} disclosed salary record(s)."
            ),
        )

        return TalentMarketBrief(
            metadata=ReportMetadata(
                requested_role=requested_role,
                requested_location=requested_location,
                work_mode=work_mode,
                data_source=data_source,
                is_synthetic_data=is_synthetic_data,
                total_api_matches=total_api_matches,
                total_retrieved_postings=counts.total_retrieved,
                deduplicated_postings_count=resolved_dedup_count,
                unique_eligible_postings=counts.eligible_for_demand,
                relevant_retained_postings=counts.eligible_for_demand,
                configured_result_cap=configured_result_cap,
                search_attempts=resolved_attempts,
                http_requests_count=http_requests_count,
                pages_retrieved=pages_retrieved,
                target_eligible_postings=target_eligible_postings,
                target_reached=resolved_target_reached,
                is_partial_retrieval=resolved_partial,
                retrieval_stop_reason=retrieval_stop_reason,
                retrieval_coverage_note=retrieval_coverage_note,
                duplicate_excluded_count=counts.duplicate_excluded,
                stale_excluded_count=counts.stale_excluded,
                high_risk_excluded_count=counts.high_risk_or_review_excluded,
                irrelevant_excluded_count=counts.irrelevant_excluded,
                exclusion_reasons_breakdown=dict(counts.exclusion_reasons_breakdown),
                analytics_reference_time=analytics.metadata.reference_now,
                narrative_mode=narrative_mode,
                narrative_fallback_reason=fallback_reason,
            ),
            executive_summary=ExecutiveSummarySection(
                summary=exec_summary_text,
                request_overview=request_overview,
                target_role=requested_role,
                target_location=requested_location,
                work_mode=work_mode,
                total_retrieved_postings=counts.total_retrieved,
                unique_eligible_postings=counts.eligible_for_demand,
                main_observations=active_draft.executive_observations,
                important_limitations=combined_exec_limits,
            ),
            hiring_outlook=hiring_outlook,
            demand_insights=DemandInsightsSection(
                status=analytics.demand.status,
                total_retrieved=analytics.demand.total_retrieved,
                unique_eligible_count=analytics.demand.unique_eligible_count,
                by_role=analytics.demand.by_role,
                by_location=analytics.demand.by_location,
                by_work_mode=analytics.demand.by_work_mode,
                by_employment_type=analytics.demand.by_employment_type,
                by_role_and_location=analytics.demand.by_role_and_location,
                interpretation=active_draft.demand_interpretation,
            ),
            salary_insights=SalaryInsightsSection(
                status=analytics.salary.status,
                disclosed_count=analytics.salary.disclosed_count,
                missing_or_ineligible_count=analytics.salary.missing_or_ineligible_count,
                missing_salary_pct=analytics.salary.missing_salary_pct,
                predicted_excluded_count=analytics.salary.predicted_excluded_count,
                invalid_salary_excluded_count=analytics.salary.invalid_salary_excluded_count,
                groups=analytics.salary.groups,
                insufficiency_notice=insufficiency_notice,
                missing_salary_warnings=salary_warnings,
                interpretation=active_draft.salary_interpretation,
            ),
            skills_insights=SkillsInsightsSection(
                status=analytics.skills.status,
                eligible_posting_count=analytics.skills.eligible_posting_count,
                most_requested_skills=analytics.skills.skills,
                technical_skills=tech_skills,
                non_technical_skills=soft_skills,
                attention_skills=attention_skills,
                limitations=analytics.skills.extraction_limitations,
                interpretation=active_draft.skills_interpretation,
            ),
            employer_insights=EmployerInsightsSection(
                status=analytics.employers.status,
                unique_known_employers=analytics.employers.unique_known_employers,
                unknown_employer_postings=analytics.employers.unknown_employer_postings,
                top_employers=analytics.employers.top_employers,
                by_employer_and_location=analytics.employers.by_employer_and_location,
                interpretation=active_draft.employer_interpretation,
            ),
            recency_insights=RecencyInsightsSection(
                status=analytics.recency.status,
                within_7_days=analytics.recency.within_7_days,
                within_30_days=analytics.recency.within_30_days,
                days_8_to_30=analytics.recency.days_8_to_30,
                older_than_30_days=analytics.recency.older_than_30_days,
                missing_date=analytics.recency.missing_date,
                future_dated=analytics.recency.future_dated,
                earliest_posted_at=analytics.recency.earliest_posted_at,
                latest_posted_at=analytics.recency.latest_posted_at,
                interpretation=active_draft.recency_interpretation,
            ),
            data_quality_and_confidence=DataQualityAndConfidenceSection(
                confidence=confidence,
                duplicate_exclusions=counts.duplicate_excluded,
                high_risk_and_review_exclusions=counts.high_risk_or_review_excluded,
                stale_exclusions=counts.stale_excluded,
                irrelevant_exclusions=counts.irrelevant_excluded,
                missing_salary_count=analytics.salary.missing_or_ineligible_count,
                missing_salary_pct=analytics.salary.missing_salary_pct,
                missing_employer_postings=analytics.employers.unknown_employer_postings,
                missing_publication_dates=analytics.recency.missing_date,
                future_dated_postings=analytics.recency.future_dated,
                exclusion_reasons_breakdown=counts.exclusion_reasons_breakdown,
                sample_size_limitations=sample_limits,
                source_and_collection_limitations=source_limits,
                unknown_or_unavailable=unknowns,
            ),
            recommendations=recommendations,
            recommendation_summary=rec_summary,
            insights=insights,
            run_notes=structured_run_notes,
            evidence_references=evidence_refs,
        )

    def _resolve_groq_model(self) -> tuple[Any | None, str | None]:
        """Resolve an injected narrative model or build Groq when explicitly configured."""
        if self._narrative_model is not None:
            return self._narrative_model, None
        if self._settings.llm_provider != "groq":
            return None, (
                f"LLM narrative skipped: active LLM_PROVIDER='{self._settings.llm_provider}' "
                "is not 'groq'; using deterministic fallback."
            )
        if not self._settings.has_groq_credentials():
            return None, "Groq credentials are not configured; using deterministic fallback."
        from app.services.llm.client import build_chat_model

        try:
            return build_chat_model(self._settings), None
        except Exception as exc:
            return None, f"Groq client unavailable ({type(exc).__name__}); using deterministic fallback."

    def _try_groq_narrative(
        self,
        analytics: MarketAnalyticsResult,
        requested_role: str,
        requested_location: str,
        is_synthetic_data: bool,
    ) -> tuple[NarrativeDraft | None, NarrativeMode, str | None]:
        """Invoke optional Groq narrative assistant, validate strictly, or fall back safely."""
        model, init_reason = self._resolve_groq_model()
        if model is None:
            return None, "deterministic_fallback", init_reason

        prompt_payload = {
            "requested_role": requested_role,
            "requested_location": requested_location,
            "is_synthetic_data": is_synthetic_data,
            "analytics": analytics.model_dump(mode="json"),
        }
        system_msg = (
            "You are a factual talent market analyst writing brief prose explanations for recruiters. "
            "Use ONLY exact numbers present in the provided JSON analytics. NEVER invent salaries, "
            "counts, percentages, hiring growth claims, or benchmarks. Keep each interpretation concise. "
            "Return valid JSON matching keys: executive_observations (list of strings), "
            "demand_interpretation, salary_interpretation, skills_interpretation, "
            "employer_interpretation, recency_interpretation."
        )
        messages = [
            {"role": "system", "content": system_msg},
            {"role": "user", "content": json.dumps(prompt_payload)},
        ]

        try:
            raw_draft: NarrativeDraft | None = None
            if hasattr(model, "with_structured_output"):
                structured_runner = model.with_structured_output(NarrativeDraft)
                result = structured_runner.invoke(messages)
                if isinstance(result, NarrativeDraft):
                    raw_draft = result
                elif isinstance(result, dict):
                    raw_draft = NarrativeDraft.model_validate(result)
            if raw_draft is None:
                response = model.invoke(messages)
                content = getattr(response, "content", response)
                if isinstance(content, NarrativeDraft):
                    raw_draft = content
                else:
                    parsed = json.loads(str(content))
                    raw_draft = NarrativeDraft.model_validate(parsed)

            is_valid, err_msg = validate_narrative_against_analytics(raw_draft, analytics)
            if not is_valid:
                return (
                    None,
                    "deterministic_fallback",
                    f"Rejected LLM narrative ({err_msg}); fell back to deterministic template.",
                )
            return raw_draft, "groq_assisted", None
        except Exception as exc:
            return (
                None,
                "deterministic_fallback",
                f"LLM narrative failed ({type(exc).__name__}); fell back to deterministic template.",
            )
