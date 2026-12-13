"""Sample scenario registry and verification checks for offline/live CLI runs."""

from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Any

_DEFAULT_SAMPLES_PATH = Path(__file__).resolve().parents[2] / "samples" / "sample_requests.json"


@dataclass(frozen=True)
class SampleScenario:
    """Reproducible hiring-request scenario with expected HITL and output assertions."""

    name: str
    description: str
    expected_flow: str
    request: dict[str, Any]
    expects_clarification: bool
    default_clarification_answers: dict[str, Any] = field(default_factory=dict)
    expected_preserved_location: str | None = None


def load_sample_scenarios(path: Path = _DEFAULT_SAMPLES_PATH) -> dict[str, SampleScenario]:
    """Load scenarios from samples/sample_requests.json into typed definitions."""
    raw_data = json.loads(path.read_text(encoding="utf-8"))
    scenarios: dict[str, SampleScenario] = {}
    for entry in raw_data.get("samples", []):
        name = str(entry["id"])
        scenarios[name] = SampleScenario(
            name=name,
            description=str(entry.get("description") or ""),
            expected_flow=str(entry.get("expected_flow") or ""),
            request=dict(entry.get("request") or {}),
            expects_clarification=bool(entry.get("expects_clarification", False)),
            default_clarification_answers=dict(entry.get("default_clarification_answers") or {}),
            expected_preserved_location=entry.get("expected_preserved_location"),
        )
    return scenarios


def verify_scenario_outcome(scenario: SampleScenario, result: Any) -> list[str]:
    """Verify completed scenario outcome meets all expected structural checks."""
    failures: list[str] = []
    if result.interrupted:
        failures.append("Workflow finished still interrupted.")
    if result.status not in {"completed", "completed_with_warnings"}:
        failures.append(f"Unexpected final runner status '{result.status}'.")
    if scenario.expected_preserved_location:
        actual_loc = str((result.normalized_request or {}).get("location") or "")
        if scenario.expected_preserved_location.lower() not in actual_loc.lower():
            failures.append(
                f"Expected preserved location containing '{scenario.expected_preserved_location}', got '{actual_loc}'."
            )
    if not result.analytics_report:
        failures.append("Missing analytics_report in final state.")
    if not result.talent_market_brief:
        failures.append("Missing talent_market_brief in final state.")
    if not result.report_json:
        failures.append("Missing report_json in final state.")
    else:
        try:
            json.loads(result.report_json)
        except json.JSONDecodeError as exc:
            failures.append(f"Invalid report_json: {exc}")
    if not result.report_markdown or "## 1. Executive Summary" not in result.report_markdown:
        failures.append("Missing or malformed report_markdown in final state.")
    return failures
