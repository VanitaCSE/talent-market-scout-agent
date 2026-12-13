"""Reproducible generator for Joveo assessment deliverables under samples/."""

import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.cli.offline_provider import OfflineMockJobProvider
from app.cli.samples import load_sample_scenarios, verify_scenario_outcome
from app.runner import TalentMarketScoutRunner
from app.schemas.output import TalentMarketBrief


def _write_clear_deliverable(out_dir: Path) -> None:
    scenarios = load_sample_scenarios()
    sc = scenarios["clear_data_analyst"]
    runner = TalentMarketScoutRunner(provider=OfflineMockJobProvider())
    res = runner.start_request(sc.request, thread_id="sample-clear-data-analyst", min_postings_target=5)

    assert res.interrupted is False
    failures = verify_scenario_outcome(sc, res)
    assert not failures, f"Clear sample verification failed: {failures}"
    assert res.report_json and res.report_markdown

    brief = TalentMarketBrief.model_validate_json(res.report_json)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "brief.json").write_text(res.report_json, encoding="utf-8")
    (out_dir / "brief.md").write_text(res.report_markdown, encoding="utf-8")

    notes_lines = [
        "# Sample Run Deliverable: Clear Request (`clear_data_analyst`)",
        "",
        "> **Mode:** OFFLINE MOCK PROVIDER (`mock_offline_provider`, `is_synthetic_data: true`) — NOT real Adzuna market data.",
        "",
        "## Original Request",
        "",
        "```json",
        json.dumps(sc.request, indent=2),
        "```",
        "",
        "## Clarification Questions",
        "",
        "- **None** (request was clear on role and location; LangGraph skipped `clarify_request`).",
        "",
        "## Execution Summary & Run Notes",
        "",
        f"- **Thread ID:** `{res.thread_id}`",
        f"- **Final Status:** `{res.status}` (`workflow_status={res.workflow_status}`)",
        f"- **Hiring Outlook:** `{brief.hiring_outlook.rating}` — {brief.hiring_outlook.explanation}",
        f"- **Confidence:** `{brief.data_quality_and_confidence.confidence.level}` ({brief.data_quality_and_confidence.confidence.score}/100)",
        "",
        "### Run Trace Notes",
        "",
        *[f"- {n}" for n in res.run_notes],
        "",
    ]
    (out_dir / "request_and_notes.md").write_text("\n".join(notes_lines), encoding="utf-8")


def _write_ambiguous_deliverable(out_dir: Path) -> None:
    scenarios = load_sample_scenarios()
    sc = scenarios["ambiguous_engineer_texas"]
    runner = TalentMarketScoutRunner(provider=OfflineMockJobProvider())
    paused = runner.start_request(
        sc.request, thread_id="sample-ambiguous-engineer-texas", min_postings_target=5
    )
    assert paused.interrupted is True
    questions_asked = list(paused.clarification_questions)
    assert questions_asked

    resumed = runner.resume_request(
        "sample-ambiguous-engineer-texas",
        answers=sc.default_clarification_answers,
    )
    assert resumed.interrupted is False
    failures = verify_scenario_outcome(sc, resumed)
    assert not failures, f"Ambiguous sample verification failed: {failures}"
    assert resumed.report_json and resumed.report_markdown

    brief = TalentMarketBrief.model_validate_json(resumed.report_json)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "brief.json").write_text(resumed.report_json, encoding="utf-8")
    (out_dir / "brief.md").write_text(resumed.report_markdown, encoding="utf-8")

    clarify_lines = [
        "# Sample Run Deliverable: Ambiguous Request (`ambiguous_engineer_texas`)",
        "",
        "> **Mode:** OFFLINE MOCK PROVIDER (`mock_offline_provider`, `is_synthetic_data: true`) — NOT real Adzuna market data.",
        "",
        "## Original Request",
        "",
        "```json",
        json.dumps(sc.request, indent=2),
        "```",
        "",
        "## Actual LangGraph Clarification Questions Asked (`interrupt()`)",
        "",
        *[f"{idx}. {q}" for idx, q in enumerate(questions_asked, start=1)],
        "",
        "## Example User Answers Supplied (`Command(resume=...)`)",
        "",
        "```json",
        json.dumps(sc.default_clarification_answers, indent=2),
        "```",
        "",
        "## Final Normalized Request & Preserved Constraints",
        "",
        f"- **Final Normalized Role:** `{resumed.normalized_request.get('job_role')}`",
        f"- **Preserved Location:** `{resumed.normalized_request.get('location')}`",
        f"- **Country Code:** `{resumed.normalized_request.get('country')}`",
        f"- **Work Mode:** `{resumed.normalized_request.get('work_mode')}`",
        f"- **Seniority:** `{resumed.normalized_request.get('seniority')}`",
        f"- **Thread ID:** `{resumed.thread_id}`",
        f"- **Hiring Outlook:** `{brief.hiring_outlook.rating}` — {brief.hiring_outlook.explanation}",
        f"- **Confidence:** `{brief.data_quality_and_confidence.confidence.level}` ({brief.data_quality_and_confidence.confidence.score}/100)",
        "",
        "### Run Trace Notes",
        "",
        *[f"- {n}" for n in resumed.run_notes],
        "",
    ]
    (out_dir / "request_and_clarification.md").write_text("\n".join(clarify_lines), encoding="utf-8")


def main() -> int:
    samples_root = ROOT / "samples"
    _write_clear_deliverable(samples_root / "clear_data_analyst")
    _write_ambiguous_deliverable(samples_root / "ambiguous_engineer_texas")
    print("Generated samples/clear_data_analyst/ and samples/ambiguous_engineer_texas/ cleanly.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
