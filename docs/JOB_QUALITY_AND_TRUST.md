# Job Posting Quality, Risk Assessment, and Analysis Eligibility

## 1. Why Job Data May Be Unreliable

Public job aggregator APIs collect listings from thousands of company career pages, staffing agencies, and partner feeds. Because aggregation is broad, raw postings frequently contain:
- **Incomplete metadata:** Missing employer names, missing salary bands, or truncated descriptions.
- **Duplicates:** The same job reposted across multiple job boards, UTM-tagged URLs, or title search queries.
- **Stale listings:** Old vacancies that remain indexed after positions are filled.
- **Estimated salaries:** Aggregator-predicted figures (such as Adzuna's `salary_is_predicted=1`) rather than employer-disclosed compensation.
- **Suspicious or abusive listings:** Occasional scam postings asking candidates for registration fees, bank details, or OTPs.

---

## 2. Why API Retrieval Does Not Guarantee Authenticity

Connecting to an official API like Adzuna ensures **authorized, structured, terms-compliant data retrieval**—it does **not** mean the API provider independently verifies the legal identity or intent of every employer on every listing.

Therefore, every `JobQualityAssessment.provenance` record explicitly sets:
```python
employer_verified_by_provider = False
```
and logs an informational limitation (`UNVERIFIED_EMPLOYER_LIMITATION`) rather than assuming an API-fetched posting is automatically trustworthy.

---

## 3. Suspicious vs. Incomplete vs. Confirmed Fraud

A core design rule of `app/quality/` is **never conflating missing data with fraud**:

| Category | Example Signal | Risk Classification | Meaning |
| :--- | :--- | :--- | :--- |
| **Data Quality Issue** | Missing employer (`+10`), missing description (`+10`), invalid URL (`+15`) | `LOW` or `MEDIUM` (`PARTIAL`) | Incomplete metadata; do not label fraudulent |
| **Freshness Issue** | Posted >45 days ago (`+5`) | `LOW` (`STALE`) | Old listing; not proof of scam |
| **Duplicate Posting** | Same canonical URL or cross-provider match (`+0`) | `LOW` (`DUPLICATE`) | Exclude duplicate from counts; keep canonical record |
| **Unverified Employer** | Standard aggregator listing (`+0`) | `LOW` | Verification limitation, not fraud evidence |
| **Suspicious Posting** | Fee/deposit request (`+45`), OTP/password request (`+50`), IP host (`+25`) | `REVIEW_REQUIRED` or `HIGH` (`SUSPICIOUS`) | Strong red flags; exclude pending human review |

Notice that **no automated heuristic declares "confirmed fraud"**—the highest automated tier (`HIGH` / `REVIEW_REQUIRED`) routes listings to human review and excludes them from market statistics.

---

## 4. Quality Checks Implemented (`app/quality/`)

1. **Provenance (`content_checks.py`):** Verifies `source`, `source_job_id`, URL presence, and `retrieved_at`.
2. **Offline URL Checks (`url_checks.py`):** Checks syntax, HTTPS vs. HTTP, raw IP hosts, `@` userinfo phishing tricks, link shorteners, punycode/suspicious path keywords, and domain mismatches against a claimed employer website (skipping known ATS/aggregator domains). Never visits URLs or treats HTTPS alone as proof of safety.
3. **Employer & Content Checks (`content_checks.py`):** Flags missing/short descriptions, repeated generic boilerplate across a batch, senior-vs-fresher contradictions, payment/deposit demands, OTP/password requests, and implausible income claims.
4. **Salary Checks (`content_checks.py`):** Distinguishes missing salary (`INFO`), zero/negative raw figures (`WARNING`), inverted `min > max` raw ranges (`WARNING`), missing period/currency, currency mismatches, implausible annual bounds, and provider-predicted salaries (`PREDICTED_SALARY`, kept separate from employer-disclosed pay).
5. **Date & Freshness Checks (`content_checks.py`):** Configurable `stale_days` threshold (default `45`), unparseable raw date strings, future dates (`> +24h`), and explicit closure text.
6. **Duplicate Detection (`duplicate_checks.py`):** Clusters duplicates by exact `(source, source_job_id)`, canonicalized URL (stripping `utm_*`/`fbclid`/`gclid`), and cross-provider composite matching (`title` + `company` + `location` + description fingerprint or Jaccard similarity `>= 0.80`). Two different vacancies at different companies, different locations, or distinct teams are **never** merged by title alone.

---

## 5. Transparent Risk Scoring

`risk_score` (0–100) is the capped sum of explainable rule `score_delta` weights:
- **0–14 (`LOW`)**: Clean or minor informational limitations (e.g., missing salary, unverified employer).
- **15–34 (`MEDIUM`)**: Multiple metadata gaps or weak warnings (e.g., missing employer + missing description).
- **35–59 or 1 `HIGH` signal (`REVIEW_REQUIRED`)**: Requires human review before trusting.
- **>= 60 or >= 2 `HIGH` signals (`HIGH`)**: Strong scam/phishing indicators; excluded immediately.

**Important:** `risk_score` is a deterministic triage heuristic, **not** a statistically calibrated probability of fraud. An LLM is never used as the sole authority for fraud decisions.

---

## 6. Granular Market Analysis Eligibility (`AnalysisEligibility`)

Rather than a crude all-or-nothing filter, each posting gets separate eligibility booleans:

- **Demand (`eligibility.demand`):** Included if NOT duplicate, NOT `HIGH`/`REVIEW_REQUIRED`, and NOT stale (when `exclude_stale_from_analysis=True`).
- **Skills (`eligibility.skills`):** Included if `demand` is True and title/description text exists—even when salary is missing.
- **Salary (`eligibility.salary`):** Included ONLY if `demand` is True, `salary_is_disclosed=True` (excluding `salary_is_predicted=True`), positive valid range exists, and no blocking salary quality flags exist.

Missing employer details add a disclosure limitation but do **not** discard demand, skills, or valid disclosed salary evidence.

---

## 7. Limitations & Why Human Review Remains Essential

- Keyword/regex rules can miss novel scam phrasing or occasionally trigger false positives on unusual wording.
- Domain checks cannot inspect private employer HR systems without live verification.
- Therefore, `REVIEW_REQUIRED` and `HIGH` flags exist to protect automated analytics while leaving final fraud determinations to human reviewers.

---

## 8. Interview Explanation Summary

> "Before computing market averages, our `app/quality` layer separates data quality, staleness, duplicates, and scam risk into transparent rules. A posting missing salary or employer isn't treated as fake—it stays usable for demand and skills with documented limitations—while duplicates and high-risk OTP/payment listings are excluded from metrics and routed for human review."
