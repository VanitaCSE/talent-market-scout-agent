# Deterministic Talent Market Analytics Engine

## 1. Overview & Design Principles

The **Talent Market Analytics Engine** (`app/analytics/`) transforms retrieved, quality-checked `JobPosting` records into an evidence-backed `MarketAnalyticsResult` using **pure Python calculations**. No LLM (Groq, Gemini, or OpenAI) is invoked to estimate or generate counts, percentiles, skill frequencies, employer totals, or recency metrics.

Core rules enforced across the engine:

1. **Zero LLM-generated statistics:** All numbers come deterministically from `JobPosting` fields and `JobQualityAssessment` eligibility flags.
2. **Quality-first cohort isolation:** Duplicate postings never inflate counts; `HIGH` and `REVIEW_REQUIRED` postings remain excluded pending human review (flagged as suspicious/unreviewed rather than confirmed fraud).
3. **Separate metric eligibility:** Missing salary never excludes a valid posting from demand, skills, or employer counts (`eligible_for_demand`, `eligible_for_skills` stay `True` while `eligible_for_salary` is `False`).
4. **Honest unavailability:** Zero eligible records produce explicit `"unavailable"` status and clear `unavailable_reason` / `warnings` rather than fabricated averages or zeros masquerading as market medians.
5. **No silent currency or period mixing:** Compensation statistics stay strictly grouped by `(currency, period)` unless an explicit verified conversion table is added in the future.

---

## 2. Module Architecture

| Module | Responsibility |
| :--- | :--- |
| `app/analytics/models.py` | Pydantic schemas (`AnalysisMetadata`, `SourceAndEligibilityCounts`, `DemandAnalysis`, `SalaryGroupStats`, `SalaryAnalysis`, `SkillFrequency`, `SkillsAnalysis`, `EmployerLocationCount`, `EmployerAnalysis`, `RecencyAnalysis`, `MarketAnalyticsResult`). |
| `app/analytics/demand.py` | `normalize_role_label`, `normalize_location_label`, `infer_work_mode`, and `normalize_employment_type`. |
| `app/analytics/salary.py` | `extract_posting_salary_points`, linear-interpolated `compute_percentile`, and currency/period-isolated `build_salary_analysis`. |
| `app/analytics/skills.py` | `SkillRule`, extensible `DEFAULT_SKILL_CATALOG` (23 curated rules), `SKILL_EXTRACTION_LIMITATIONS`, and word-boundary `extract_skills_for_posting`. |
| `app/analytics/employers.py` | Conservative `normalize_employer_name` (whitespace/punctuation cleanup without merging distinct companies). |
| `app/analytics/recency.py` | Timezone-aware UTC `classify_posting_recency` with injectable `reference_now`. |
| `app/analytics/chunking.py` | Associative `ChunkAccumulator`, `process_chunk`, and `merge_accumulators` with cross-chunk duplicate ID protection. |
| `app/analytics/engine.py` | `MarketAnalyticsEngine` orchestrating `JobTrustAssessor`, chunk slicing, merging, and final `MarketAnalyticsResult` assembly. |
| `app/analysis/__init__.py` | Re-exports analytics classes/functions for backward compatibility with Prompt 1 package layout. |
| `app/nodes/analytics.py` | LangGraph `analyse_market` node saving serialized `analytics_report` into `ScoutState`. |

---

## 3. Quality Gates & Metric Eligibility Cohorts

`MarketAnalyticsEngine.analyze()` expects global duplicate detection across the full batch before chunking (`JobTrustAssessor.assess_batch()` runs once when pre-computed `assessments` are not passed). Each posting enters one or more strictly defined cohorts:

- **`eligible_for_demand`** (`DemandAnalysis`, `EmployerAnalysis`): Unique, non-duplicate, non-`HIGH`/`REVIEW_REQUIRED`, non-stale postings (`stale_days=45` by default). Missing salary does **not** exclude a posting.
- **`eligible_for_skills`** (`SkillsAnalysis`): Same quality/freshness rules as demand, independently tracked in `eligible_for_skills`.
- **`eligible_for_salary`** (`SalaryAnalysis`): Subset of quality-eligible postings that also provide valid, positive, non-inverted, **employer-disclosed** (`salary_is_disclosed=True`, `salary_is_predicted=False`), currency-tagged, period-tagged salary bounds.
- **`RecencyAnalysis` cohort**: All unique, non-duplicate, non-`HIGH`/`REVIEW_REQUIRED` postings—intentionally including stale postings so `older_than_30_days` accurately reflects market freshness rather than hiding older ads.

---

## 4. Compensation Rules & Limitations (`app/analytics/salary.py`)

- **Midpoint basis:** Each posting contributes `(low + high) / 2.0` (if only one bound exists, both bounds use that disclosed value). `min_salary` and `max_salary` report the true lowest and highest disclosed bounds; `mean_salary`, `median_salary`, `percentile_25`, and `percentile_75` are computed from posting midpoints via linear interpolation (`compute_percentile`).
- **Strict exclusions:**
  - `salary_is_predicted=True` (provider ML estimates, e.g., Adzuna predicted salaries) is excluded and counted in `predicted_excluded_count`.
  - Non-positive values (`<= 0`), inverted bounds (`salary_min > salary_max`), missing currency, or missing/`"unknown"` period are excluded and counted in `invalid_salary_excluded_count`.
- **No silent conversions:** Postings in `INR/annual`, `USD/annual`, `USD/hourly`, and `INR/monthly` remain in separate `SalaryGroupStats` entries (`salary_normalization_applied=False`). When more than one group exists, a transparency limitation is added automatically.
- **Outliers:** Valid employer-disclosed values are retained without arbitrary trimming (`SalaryGroupStats.outlier_note`).

---

## 5. Skill Extraction & Limitations (`app/analytics/skills.py`)

- `DEFAULT_SKILL_CATALOG` contains 23 regex `SkillRule` definitions across **Programming**, **Web & Frameworks**, **Cloud & DevOps**, **Data & AI**, **Databases**, **BI & Visualization**, and **Soft Skills** (including Python, Java, JavaScript, TypeScript, SQL, R, React, Node.js, FastAPI, Django, AWS, Azure, GCP, Docker, Kubernetes, Machine Learning, Data Analysis, PostgreSQL, Pandas, Tableau, Power BI, Excel, and Communication).
- **Word-boundary & false-positive safety:** Negative lookaround guards prevent `Java` matching `JavaScript`, `Excel` matching `excellence`/`excellent`, or `Python` matching substrings. `R` requires uppercase `R` followed by context (`R programming`, `R Studio`, `R/`, `R,`, etc.).
- **Synonym merging & 1-count cap:** Variants like `Postgres`/`PostgreSQL`, `k8s`/`Kubernetes`, and `GCP`/`Google Cloud Platform` map to one canonical skill, counted at most **once per posting**.
- **Explicit limitation:** Dictionary rules match only catalogued terms and explicit synonyms; uncatalogued niche tools or abbreviated ads are not inferred.

---

## 6. Recency Definitions (`app/analytics/recency.py`)

`classify_posting_recency(posted_at, reference_now)` normalizes naive timestamps to UTC and classifies each posting into five mutually exclusive buckets:

- `within_7_days`: `age <= 7 days`
- `days_8_to_30`: `7 days < age <= 30 days` (`within_30_days = within_7_days + days_8_to_30`)
- `older_than_30_days`: `age > 30 days`
- `missing_date`: `posted_at is None` (never treated as recent)
- `future_dated`: `posted_at > reference_now + 24 hours` (isolated in counts and excluded from `earliest_posted_at` / `latest_posted_at`)

---

## 7. Chunking Strategy for 200+ Postings (`app/analytics/chunking.py`)

To support 200+ postings reliably without repeated full-list scans or parallel graph complexity:

1. Global duplicate clustering runs once via `JobTrustAssessor` (so cross-chunk duplicates remain linked to their single canonical posting).
2. `(JobPosting, JobQualityAssessment)` pairs are sliced into configurable `chunk_size` batches (default `100`).
3. Each slice produces an associative `ChunkAccumulator` via `process_chunk()`.
4. `merge_accumulators()` combines counters, distinct posting IDs (`seen_posting_ids` uniqueness check prevents cross-chunk double-counting), earliest/latest timestamps, and per-currency/period salary sample lists before computing global quantiles.
5. `tests/test_analytics_chunking.py` verifies over **260 deterministic synthetic fixture postings** that `chunk_size=37`, `chunk_size=100`, and `chunk_size=500` produce byte-for-byte identical metrics across every analytical dimension.

---

## 8. Running Analytics Tests & Fixture Demo

Run the targeted analytics suite, full regression suite, or deterministic 260-posting synthetic demo without consuming Adzuna or Groq API calls:

```bash
python -m pytest tests/test_analytics_*.py -v
python -m pytest -v
python scripts/demo_analytics.py
```

For downstream `TalentMarketBrief` confidence scoring, evidence traceability, optional Groq narrative validation/fallback, and JSON/Markdown rendering built on top of `MarketAnalyticsResult`, see [BRIEF_GENERATION.md](BRIEF_GENERATION.md).

Note: All test and demo datasets in `tests/test_analytics_*.py` and `scripts/demo_analytics.py` are explicitly labelled **synthetic deterministic fixtures**, never real market data.
