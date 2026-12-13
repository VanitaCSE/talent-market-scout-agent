# Talent Market Brief Generation & Report Rendering

## 1. Overview & Architecture

The **Brief Generation & Rendering Layer** (`app/schemas/output.py`, `app/briefing/`, `app/services/report_renderer.py`, `app/nodes/brief.py`) converts deterministic `MarketAnalyticsResult` data into a validated, evidence-backed `TalentMarketBrief` and renders both **machine-readable JSON** and **recruiter-ready Markdown**.

Factual numbers, confidence levels, exclusion counts, and evidence pointers remain strictly controlled by Python and Pydantic. Optional Groq narrative assistance only drafts concise explanatory prose, which must pass strict numeric/claim validation (`validate_narrative_against_analytics`) before acceptance.

---

## 2. `TalentMarketBrief` Schema (`app/schemas/output.py`)

| Section / Field | Pydantic Model | Contents |
| :--- | :--- | :--- |
| `metadata` | `ReportMetadata` | `report_version`, `generated_at`, `requested_role`, `requested_location`, `work_mode`, `data_source`, `is_synthetic_data`, `total_retrieved_postings`, `unique_eligible_postings`, `analytics_reference_time`, `narrative_mode`, `narrative_fallback_reason`. |
| `executive_summary` | `ExecutiveSummarySection` | Concise 2–3 sentence `summary`, request overview, targets, volume totals, observations, key limitations. |
| `hiring_outlook` | `HiringOutlookSection` | Demand-side outlook rating (`Favourable` / `Competitive` / `Hard to fill`), single-line explanation explicitly noting candidate supply is unmeasured, and evidence basis. |
| `demand_insights` | `DemandInsightsSection` | Role, location, work-mode, employment-type, and role-location distributions + interpretation. |
| `salary_insights` | `SalaryInsightsSection` | Disclosed coverage, missing/predicted/invalid exclusions, currency/period-separated `SalaryGroupStats`, insufficiency notice & warnings. |
| `skills_insights` | `SkillsInsightsSection` | Top requested skills, separated `technical_skills` vs `non_technical_skills`, `attention_skills`, and catalog limitations. |
| `employer_insights` | `EmployerInsightsSection` | Known vs unknown employers, top hiring advertisers, `by_employer_and_location`, and explicit scope disclaimer prohibiting growth claims. |
| `recency_insights` | `RecencyInsightsSection` | `within_7_days`, `days_8_to_30`, `within_30_days`, `older_than_30_days`, `missing_date`, `future_dated`, and timestamp bounds. |
| `data_quality_and_confidence` | `DataQualityAndConfidenceSection` | `ConfidenceAssessment`, quality exclusion counts, missing-data rates, sample/source limitations, and explicit `unknown_or_unavailable` list. |
| `insights` | `list[MarketInsight]` | Confidence-tagged key findings (`High` / `Medium` / `Low`), `supporting_postings`, and calculation evidence. |
| `recommendation_summary` | `HiringRecommendationSummary` | Suggested job title, salary band (or explicit insufficient-data notice), and top skills grounded in observed postings. |
| `recommendations` | `list[RecommendationItem]` | Actionable TA/recruiter recommendations cleanly separated from `observed_evidence_basis` and `caveat_or_unknown`. |
| `run_notes` | `RunNotesSection` | Original request, clarifying questions asked, user answers supplied, search assumptions, raw vs deduplicated posting counts, retries, and limitations. |
| `evidence_references` | `list[EvidenceReference]` | Subset-filtered traceable pointers (`metric_name`, `actual_value`, `supporting_postings`, `data_source`, `source_posting_ids`). |

---

## 3. Confidence Methodology (`app/briefing/confidence.py`)

`assess_confidence()` computes a rule-based `LOW`, `MODERATE`, or `HIGH` evidence-coverage rating plus a `0–100` coverage index (explicitly disclaimed as **not** a statistically validated market prediction):

1. **Sample Size Gate:**
   - `0` eligible postings → `LOW` (score `0` or `10`).
   - `< 5` eligible postings → always capped at `LOW`.
   - `5–24` eligible postings → capped at `MODERATE`.
   - `25+` eligible postings → eligible for `HIGH` if quality/disclosure gates pass.
2. **Salary Disclosure Coverage:** `0` disclosed records or `> 60%` missing salary deducts points and caps confidence at `MODERATE`.
3. **Data Quality & Completeness:** Elevated missing-employer rates (`> 30%`), exclusion shares (`> 40%`), or missing/future dates deduct points and cap at `MODERATE`.
4. **Source & Collection Constraints:** Recorded `search_errors` or `is_synthetic_data=True` prevent `HIGH` confidence and record explicit limitations.

---

## 4. Evidence Traceability (`app/briefing/evidence.py`)

`build_evidence_references()` attaches `EvidenceReference` objects for key factual metrics (`total_retrieved_postings`, `unique_eligible_demand_postings`, `top_observed_role`, `top_observed_location`, per-group `salary_median_<CURRENCY>_<PERIOD>` or unavailable notice, `top_requested_skill`, `top_observed_employer`, `postings_within_30_days`), each including `actual_value`, `supporting_postings`, `data_source`, and sample `source:source_job_id` trace IDs.

---

## 5. Optional Groq Narrative Assistance & Deterministic Fallback (`app/briefing/generator.py`)

- **Default / Offline Safe:** `TalentMarketBriefGenerator` uses deterministic Python templates by default (`narrative_mode="deterministic_template"`), requiring zero LLM API calls.
- **Groq Assisted Mode:** When enabled with an active Groq model, the model receives only serialized `MarketAnalyticsResult` data and drafts `NarrativeDraft` prose fields.
- **Anti-Hallucination Guard:** `validate_narrative_against_analytics()` checks every extracted numeric token against grounded numbers in `MarketAnalyticsResult` and rejects forbidden claims (e.g., `"proves company growth"`, `"statistically validated"`).
- **Resilient Fallback:** Any missing Groq key, non-Groq provider setting, network/timeout failure, malformed response, or rejected narrative automatically triggers fallback to deterministic templates (`narrative_mode="deterministic_fallback"`, recorded in `narrative_fallback_reason`) without failing the workflow or losing `analytics_report`.

---

## 6. JSON & Markdown Renderers (`app/briefing/renderer.py`, `app/services/report_renderer.py`)

- **`render_brief_json(brief)`:** Serializes `TalentMarketBrief` with `model_dump_json(indent=2)` and stable field names.
- **`render_brief_markdown(brief)`:** Produces readable headings, Report Metadata table, Demand/Salary/Skills/Employer/Recency/Confidence/Evidence Markdown tables, separated Advisory Recommendations vs. Observed Facts, explicit `Insufficient Compensation Notice` when unavailable, and a prominent synthetic-data banner whenever `metadata.is_synthetic_data=True`.

---

## 7. Known Limitations

- Single-aggregator snapshots represent active API postings only and exclude confidential or unadvertised openings.
- Multi-currency and multi-period salaries remain separated without speculative FX conversions.
- Skill detection covers curated dictionary terms and documented synonyms only.
