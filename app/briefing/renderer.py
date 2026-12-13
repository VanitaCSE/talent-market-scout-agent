"""JSON and human-readable Markdown rendering for validated TalentMarketBrief objects."""

from app.schemas.output import TalentMarketBrief


def render_brief_json(brief: TalentMarketBrief) -> str:
    """Serialize a validated TalentMarketBrief into indented machine-readable JSON."""
    return brief.model_dump_json(indent=2)


def _escape_md(text: object) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ").strip()


def _dict_table(mapping: dict[str, int], key_col: str, val_col: str) -> list[str]:
    if not mapping:
        return ["*No records observed.*"]
    lines = [f"| {key_col} | {val_col} |", "| :--- | ---: |"]
    for k, v in mapping.items():
        lines.append(f"| {_escape_md(k)} | {v} |")
    return lines


def render_brief_markdown(brief: TalentMarketBrief) -> str:
    """Render a validated TalentMarketBrief into a non-technical recruiter Markdown report."""
    meta = brief.metadata
    exec_sum = brief.executive_summary
    demand = brief.demand_insights
    sal = brief.salary_insights
    skills = brief.skills_insights
    emp = brief.employer_insights
    rec = brief.recency_insights
    dq = brief.data_quality_and_confidence
    conf = dq.confidence

    lines: list[str] = []
    if meta.is_synthetic_data:
        lines.extend(
            [
                "> **SYNTHETIC FIXTURE DEMONSTRATION — NOT REAL MARKET DATA**",
                "> The statistics below come from deterministic test fixtures, not live job postings.",
                "",
            ]
        )

    lines.extend(
        [
            f"# Talent Market Brief: {exec_sum.target_role} ({exec_sum.target_location})",
            "",
            "## Report Metadata",
            "",
            "| Field | Value |",
            "| :--- | :--- |",
            f"| Report Version | `{meta.report_version}` |",
            f"| Generated At (UTC) | `{meta.generated_at.isoformat()}` |",
            f"| Requested Role | {_escape_md(meta.requested_role)} |",
            f"| Requested Location | {_escape_md(meta.requested_location)} |",
            f"| Work Mode | {_escape_md(meta.work_mode or 'Unspecified')} |",
            f"| Data Source | `{_escape_md(meta.data_source)}` |",
            f"| Provider Total Matches | {meta.total_api_matches if meta.total_api_matches is not None else 'Unavailable (not supplied by provider)'} |",
            f"| Retrieved Postings | {meta.total_retrieved_postings} |",
            f"| Unique Postings After Deduplication | {meta.deduplicated_postings_count or brief.run_notes.deduplicated_count} |",
            f"| Unique Eligible (Relevant) Postings | {meta.unique_eligible_postings} |",
            *(
                [f"| Configured Retrieval Cap | {meta.configured_result_cap} |"]
                if meta.configured_result_cap is not None
                else []
            ),
            f"| Search Attempts / HTTP Requests / Pages | {meta.search_attempts} / {meta.http_requests_count} / {meta.pages_retrieved} |",
            *(
                [
                    f"| Eligible Target ({meta.target_eligible_postings}) Reached | {meta.target_reached} |"
                ]
                if meta.target_eligible_postings is not None
                else []
            ),
            f"| Partial Retrieval | {'Yes' if meta.is_partial_retrieval else 'No'} |",
            f"| Excluded Postings (Dup / Irrel / Stale / Risk) | {meta.duplicate_excluded_count} / {meta.irrelevant_excluded_count} / {meta.stale_excluded_count} / {meta.high_risk_excluded_count} |",
            *(
                [f"| Retrieval Stop Reason | {_escape_md(meta.retrieval_stop_reason)} |"]
                if meta.retrieval_stop_reason
                else []
            ),
            f"| Analytics Reference Time (UTC) | `{meta.analytics_reference_time.isoformat()}` |",
            f"| Narrative Mode | `{meta.narrative_mode}` |",
            "",
            *(
                [f"> **Retrieval Coverage:** {meta.retrieval_coverage_note}", ""]
                if meta.retrieval_coverage_note
                else []
            ),
            "## 1. Executive Summary",
            "",
            exec_sum.summary or exec_sum.request_overview,
            "",
            "**Main Market Observations:**",
            "",
        ]
    )
    for obs in exec_sum.main_observations:
        lines.append(f"- {obs}")

    lines.extend(["", "**Key Data Limitations:**", ""])
    if exec_sum.important_limitations:
        for lim in exec_sum.important_limitations:
            lines.append(f"- {lim}")
    else:
        lines.append("- None recorded beyond standard public-aggregator coverage.")

    if brief.insights:
        lines.extend(
            [
                "",
                "### Key Insights (Confidence-Tagged)",
                "",
                "| Finding | Confidence | Supporting Postings | Evidence |",
                "| :--- | :---: | ---: | :--- |",
            ]
        )
        for ins in brief.insights:
            lines.append(
                f"| {_escape_md(ins.finding)} | `{ins.confidence}` | {ins.supporting_postings} | `{_escape_md(ins.evidence)}` |"
            )

    outlook = brief.hiring_outlook
    lines.extend(
        [
            "",
            "## Hiring Outlook",
            "",
            f"**Rating:** `{outlook.rating}`",
            "",
            f"- **Explanation:** {outlook.explanation}",
            f"- **Observed Evidence Basis:** `{outlook.evidence_basis}`",
        ]
    )

    lines.extend(
        [
            "",
            "## 2. Job Demand Insights",
            "",
            f"*Status: `{demand.status}` | Retrieved: {demand.total_retrieved} | Unique Eligible: {demand.unique_eligible_count}*",
            "",
            demand.interpretation,
            "",
            "### Demand by Role",
            "",
            *_dict_table(demand.by_role, "Role Title", "Postings"),
            "",
            "### Demand by Location",
            "",
            *_dict_table(demand.by_location, "Location", "Postings"),
            "",
            "### Demand by Work Mode",
            "",
            *_dict_table(demand.by_work_mode, "Work Mode", "Postings"),
            "",
            "### Demand by Employment Type",
            "",
            *_dict_table(demand.by_employment_type, "Employment Type", "Postings"),
            "",
            "## 3. Salary Insights",
            "",
            (
                f"*Status: `{sal.status}` | Disclosed: {sal.disclosed_count} | "
                f"Missing/Ineligible: {sal.missing_or_ineligible_count} ({sal.missing_salary_pct:.1f}%)*"
            ),
            "",
            sal.interpretation,
            "",
        ]
    )
    if sal.insufficiency_notice:
        lines.append(f"> **Insufficient Compensation Notice:** {sal.insufficiency_notice}")
        lines.append("")
    if sal.missing_salary_warnings:
        lines.append("**Compensation Caveats & Exclusions:**")
        lines.append("")
        for warn in sal.missing_salary_warnings:
            lines.append(f"- {warn}")
        lines.append("")

    if sal.groups:
        lines.extend(
            [
                "| Currency | Period | Postings | Min | P25 | Median | Mean | P75 | Max |",
                "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for g in sal.groups:
            lines.append(
                f"| {g.currency} | {g.period} | {g.posting_count} | {g.min_salary:,.2f} | "
                f"{g.percentile_25:,.2f} | {g.median_salary:,.2f} | {g.mean_salary:,.2f} | "
                f"{g.percentile_75:,.2f} | {g.max_salary:,.2f} |"
            )
        lines.append("")

    lines.extend(
        [
            "## 4. Skills Insights",
            "",
            f"*Status: `{skills.status}` | Skills-Eligible Postings: {skills.eligible_posting_count}*",
            "",
            skills.interpretation,
            "",
        ]
    )
    if skills.most_requested_skills:
        lines.extend(
            [
                "| Skill | Category | Supporting Postings | Share (%) |",
                "| :--- | :--- | ---: | ---: |",
            ]
        )
        for sk in skills.most_requested_skills[:15]:
            lines.append(
                f"| {_escape_md(sk.skill)} | {_escape_md(sk.category)} | {sk.count} | {sk.percentage:.1f}% |"
            )
        lines.append("")
        tech_names = ", ".join(s.skill for s in skills.technical_skills[:8]) or "None observed"
        soft_names = ", ".join(s.skill for s in skills.non_technical_skills[:5]) or "None observed"
        lines.append(f"- **Observed Technical Skills:** {tech_names}")
        lines.append(f"- **Observed Non-Technical Skills:** {soft_names}")
        lines.append(
            f"- **Skills Worth Reviewing at Intake:** {', '.join(skills.attention_skills) or 'None'}"
        )
        lines.append("")
    else:
        lines.extend(["*No catalogued skills observed.*", ""])

    lines.extend(
        [
            "## 5. Employer Insights",
            "",
            (
                f"*Status: `{emp.status}` | Unique Known Employers: {emp.unique_known_employers} | "
                f"Unknown Employer Postings: {emp.unknown_employer_postings}*"
            ),
            "",
            emp.interpretation,
            "",
            f"> **Interpretation Scope:** {emp.scope_disclaimer}",
            "",
        ]
    )
    if emp.top_employers:
        lines.extend(["| Employer | Observed Postings |", "| :--- | ---: |"])
        for row in emp.top_employers:
            lines.append(f"| {_escape_md(row['employer'])} | {row['count']} |")
        lines.append("")
    else:
        lines.extend(["*No named employers available.*", ""])

    lines.extend(
        [
            "## 6. Posting Recency",
            "",
            f"*Status: `{rec.status}`*",
            "",
            rec.interpretation,
            "",
            "| Recency Bucket | Unique Postings |",
            "| :--- | ---: |",
            f"| Within last 7 days | {rec.within_7_days} |",
            f"| Days 8 to 30 | {rec.days_8_to_30} |",
            f"| Within last 30 days (total) | {rec.within_30_days} |",
            f"| Older than 30 days | {rec.older_than_30_days} |",
            f"| Missing publication date | {rec.missing_date} |",
            f"| Future-dated (> +24h) | {rec.future_dated} |",
            "",
            "## 7. Data Quality, Confidence & Evidence Traceability",
            "",
            f"**Confidence Level:** `{conf.level}` (Coverage Index: `{conf.score}/100`)",
            "",
            f"{conf.rationale}",
            "",
            f"*{conf.disclaimer}*",
            "",
            "| Confidence Factor | Status | Detail |",
            "| :--- | :--- | :--- |",
        ]
    )
    for factor in conf.factors:
        lines.append(
            f"| {_escape_md(factor.factor_name)} | `{factor.status}` | {_escape_md(factor.detail)} |"
        )

    lines.extend(
        [
            "",
            "### Quality Exclusions & Completeness",
            "",
            f"- **Duplicate postings excluded:** {dq.duplicate_exclusions}",
            f"- **High-risk / review-required postings excluded:** {dq.high_risk_and_review_exclusions}",
            f"- **Stale postings excluded from active demand:** {dq.stale_exclusions}",
            f"- **Off-role / location-mismatched postings excluded:** {dq.irrelevant_exclusions}",
            f"- **Missing or ineligible salary:** {dq.missing_salary_count} ({dq.missing_salary_pct:.1f}%)",
            f"- **Missing employer names:** {dq.missing_employer_postings}",
            f"- **Missing publication dates:** {dq.missing_publication_dates}",
            f"- **Future-dated postings isolated:** {dq.future_dated_postings}",
            "",
            "### Evidence Traceability",
            "",
            "| Metric | Actual Value | Supporting Postings | Data Source | Sample Posting IDs |",
            "| :--- | :--- | ---: | :--- | :--- |",
        ]
    )
    for ev in brief.evidence_references:
        sample_ids = ", ".join(ev.source_posting_ids) if ev.source_posting_ids else "—"
        lines.append(
            f"| `{_escape_md(ev.metric_name)}` | {_escape_md(ev.actual_value)} | "
            f"{ev.supporting_postings} | `{_escape_md(ev.data_source)}` | `{_escape_md(sample_ids)}` |"
        )

    lines.extend(["", "## 8. Recommendations (Advisory Guidance vs. Observed Facts)", ""])
    if brief.recommendation_summary is not None:
        rs = brief.recommendation_summary
        lines.extend(
            [
                "### Recommended Hiring Parameters",
                "",
                f"- **Suggested Job Title:** {rs.suggested_job_title}",
                f"- **Recommended Salary Band:** {rs.salary_band}",
                f"- **Most Relevant Skills:** {', '.join(rs.top_skills) if rs.top_skills else 'Insufficient skills data'}",
                f"- **Basis:** {rs.basis_note}",
                "",
            ]
        )
    for item in brief.recommendations:
        lines.append(f"### [{item.category}] {item.title}")
        lines.append(f"- **Recommendation:** {item.recommendation}")
        lines.append(f"- **Observed Evidence Basis:** {item.observed_evidence_basis}")
        if item.caveat_or_unknown:
            lines.append(f"- **Caveat / Unknown:** {item.caveat_or_unknown}")
        lines.append("")

    lines.extend(["## 9. Sources, Unknowns & Limitations", "", "**Unknown or Unavailable Data:**", ""])
    if dq.unknown_or_unavailable:
        for unk in dq.unknown_or_unavailable:
            lines.append(f"- {unk}")
    else:
        lines.append("- All primary sections had observed data available.")

    lines.extend(["", "**Sample, Source & Collection Limitations:**", ""])
    for lim in [*dq.sample_size_limitations, *dq.source_and_collection_limitations]:
        lines.append(f"- {lim}")
    if meta.narrative_fallback_reason:
        lines.append(f"- **LLM Fallback Notice:** {meta.narrative_fallback_reason}")

    rn = brief.run_notes
    lines.extend(
        [
            "",
            "## 10. Run Notes & Audit Trail",
            "",
            f"- **Provider Total Matches:** {rn.total_api_matches if rn.total_api_matches is not None else 'Unavailable'}",
            f"- **Raw Retrieved Postings:** {rn.raw_posting_count}",
            f"- **Deduplicated Postings:** {rn.deduplicated_count}",
            f"- **Relevant Retained Postings:** {rn.relevant_retained_count if rn.relevant_retained_count is not None else meta.unique_eligible_postings}",
            f"- **Duplicate Excluded Postings:** {rn.duplicate_excluded_count}",
            f"- **Irrelevant Excluded Postings:** {rn.irrelevant_excluded_count}",
            f"- **Stale Excluded Postings:** {rn.stale_excluded_count}",
            f"- **High-Risk/Review Excluded Postings:** {rn.high_risk_excluded_count}",
            *(
                [
                    f"- **Exclusion Reasons Breakdown:** {', '.join(f'{k}: {v}' for k, v in rn.exclusion_reasons_breakdown.items())}"
                ]
                if rn.exclusion_reasons_breakdown
                else []
            ),
            *(
                [f"- **Configured Retrieval Cap:** {rn.configured_result_cap}"]
                if rn.configured_result_cap is not None
                else []
            ),
            *(
                [f"- **Retrieval Coverage:** {rn.retrieval_coverage_note}"]
                if rn.retrieval_coverage_note
                else []
            ),
            f"- **Search Attempts:** {rn.search_attempts}",
            f"- **Search Broadening Retries:** {rn.retries}",
            f"- **Outbound HTTP Requests:** {rn.http_requests_count}",
            f"- **Pages Retrieved:** {rn.pages_retrieved}",
            *(
                [
                    f"- **Target ({rn.target_eligible_postings}) Reached:** {rn.target_reached}"
                ]
                if rn.target_eligible_postings is not None
                else []
            ),
            f"- **Partial Retrieval:** {rn.is_partial_retrieval}",
            *(
                [f"- **Retrieval Stop Reason:** {rn.retrieval_stop_reason}"]
                if rn.retrieval_stop_reason
                else []
            ),
            f"- **Clarifying Questions Asked:** {len(rn.clarifying_questions)}",
            f"- **Clarification Answer Rounds:** {len(rn.user_answers)}",
        ]
    )
    if rn.clarifying_questions:
        lines.append("- **Questions:** " + " | ".join(rn.clarifying_questions))
    if rn.search_assumptions:
        lines.append("- **Search Assumptions:** " + " | ".join(rn.search_assumptions))

    return "\n".join(lines).rstrip() + "\n"
