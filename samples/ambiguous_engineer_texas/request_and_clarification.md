# Sample Run Deliverable: Ambiguous Request (`ambiguous_engineer_texas`)

> **Mode:** OFFLINE MOCK PROVIDER (`mock_offline_provider`, `is_synthetic_data: true`) — NOT real Adzuna market data.

## Original Request

```json
{
  "job_role": "Engineer",
  "location": "Texas",
  "country": "us",
  "seniority": null,
  "work_mode": null,
  "currency": "USD",
  "days_back": 30
}
```

## Actual LangGraph Clarification Questions Asked (`interrupt()`)

1. What specific job title or role should I search for (for example, Data Analyst, Backend Engineer, or DevOps Engineer)?
2. Optional: Do you have a preferred seniority level (e.g., Junior, Mid, Senior) or work mode (onsite, hybrid, remote)?

## Example User Answers Supplied (`Command(resume=...)`)

```json
{
  "job_role": "Backend Software Engineer",
  "preferences": "senior, hybrid"
}
```

## Final Normalized Request & Preserved Constraints

- **Final Normalized Role:** `Backend Software Engineer`
- **Preserved Location:** `Texas`
- **Country Code:** `us`
- **Work Mode:** `hybrid`
- **Seniority:** `senior`
- **Thread ID:** `sample-ambiguous-engineer-texas`
- **Hiring Outlook:** `Competitive` — Active multi-employer demand (12 eligible postings across 4 employers, 9 disclosing pay; candidate supply unmeasured) suggests balanced hiring competition.
- **Confidence:** `MODERATE` (65/100)

### Run Trace Notes

- Intake normalized request: role='Engineer', location='Texas', work_mode=None.
- Request ambiguous; prepared 2 clarification question(s).
- Received clarification round 1; re-evaluating request clarity.
- Clarity check passed; proceeding to search planning.
- Search plan ready: role='senior Backend Software Engineer', location='Texas', country='us', days_back=30.
- Fetch attempt 1 (mode=direct_provider) via 'mock_offline_provider' returned 12 posting(s) across 1 query variant(s).
- Quality assessment on 12 posting(s): demand_eligible=12, salary_eligible=9, skills_eligible=12, duplicates=0, high_risk_or_review=0, irrelevant=0.
- Sufficiency met on attempt 1: 12 eligible posting(s) (target >= 5).
- Deterministic analytics completed across 1 chunk(s): demand_eligible=12, salary_status=available, top_skills=[Communication, Python, AWS, Docker, SQL].
- Talent market brief generated (confidence=MODERATE, narrative_mode=deterministic_template).
