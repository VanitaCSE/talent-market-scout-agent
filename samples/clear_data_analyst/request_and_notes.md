# Sample Run Deliverable: Clear Request (`clear_data_analyst`)

> **Mode:** OFFLINE MOCK PROVIDER (`mock_offline_provider`, `is_synthetic_data: true`) — NOT real Adzuna market data.

## Original Request

```json
{
  "job_role": "Data Analyst",
  "location": "Bengaluru, India",
  "country": "in",
  "seniority": null,
  "work_mode": "hybrid",
  "currency": "INR",
  "days_back": 30,
  "notes": "Focus on SQL, Python, and dashboarding."
}
```

## Clarification Questions

- **None** (request was clear on role and location; LangGraph skipped `clarify_request`).

## Execution Summary & Run Notes

- **Thread ID:** `sample-clear-data-analyst`
- **Final Status:** `completed` (`workflow_status=completed`)
- **Hiring Outlook:** `Competitive` — Active multi-employer demand (12 eligible postings across 4 employers, 9 disclosing pay; candidate supply unmeasured) suggests balanced hiring competition.
- **Confidence:** `MODERATE` (65/100)

### Run Trace Notes

- Intake normalized request: role='Data Analyst', location='Bengaluru, India', work_mode='hybrid'.
- Clarity check passed; proceeding to search planning.
- Search plan ready: role='Data Analyst', location='Bengaluru, India', country='in', days_back=30.
- Fetch attempt 1 (mode=direct_provider) via 'mock_offline_provider' returned 12 posting(s) across 1 query variant(s).
- Quality assessment on 12 posting(s): demand_eligible=12, salary_eligible=9, skills_eligible=12, duplicates=0, high_risk_or_review=0, irrelevant=0.
- Sufficiency met on attempt 1: 12 eligible posting(s) (target >= 5).
- Deterministic analytics completed across 1 chunk(s): demand_eligible=12, salary_status=available, top_skills=[Communication, Python, AWS, Docker, SQL].
- Talent market brief generated (confidence=MODERATE, narrative_mode=deterministic_template).
