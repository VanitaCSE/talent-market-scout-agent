"""Pydantic request and response schemas for the Talent Market Scout FastAPI API."""

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from app.utils.location import normalize_explicit_country

WebRunStatus = Literal[
    "completed",
    "requires_clarification",
    "completed_with_warnings",
    "failed",
]


class CreateRunRequest(BaseModel):
    """Payload submitted from web UI or HTTP client to start a scout run."""

    job_role: str = Field(..., min_length=1, max_length=120)
    location: str | None = Field(default=None, max_length=120)
    country: str | None = Field(default=None, max_length=64)
    seniority: str | None = Field(default=None, max_length=60)
    work_mode: Literal["onsite", "hybrid", "remote"] | None = None
    currency: str | None = Field(default=None, max_length=10)
    days_back: int = Field(default=30, ge=1, le=365)
    max_results: int = Field(default=25, ge=1, le=50)
    mode: Literal["offline", "live"] = "offline"
    provider_mode: Literal["auto", "direct_provider", "llm_tool_calling"] = "auto"
    use_llm_narrative: bool = False
    notes: str | None = Field(default=None, max_length=500)

    @field_validator("job_role")
    @classmethod
    def _clean_role(cls, val: str) -> str:
        cleaned = val.strip()
        if not cleaned:
            raise ValueError("job_role must not be empty.")
        return cleaned

    @field_validator("country")
    @classmethod
    def _clean_country(cls, val: str | None) -> str | None:
        if val is None or not val.strip():
            return None
        normalized = normalize_explicit_country(val)
        if not normalized:
            raise ValueError(
                "Unsupported or invalid country. Use a 2-letter ISO code (e.g., 'in', 'us') "
                "or country name (e.g., 'India', 'United States')."
            )
        return normalized

    @field_validator("currency")
    @classmethod
    def _clean_currency(cls, val: str | None) -> str | None:
        if val is None or not val.strip():
            return None
        cleaned = val.strip().upper()
        if len(cleaned) != 3 or not cleaned.isalpha():
            raise ValueError("currency must be a 3-letter ISO code (e.g., 'INR', 'USD').")
        return cleaned


class ResumeRunRequest(BaseModel):
    """Clarification answers submitted to resume an interrupted LangGraph thread."""

    answers: dict[str, Any] | list[str] | str


class RunStateResponse(BaseModel):
    """Unified JSON response describing the current state of a scout thread."""

    thread_id: str
    status: WebRunStatus
    workflow_status: str
    interrupted: bool
    mode: Literal["offline", "live"]
    provider_mode: str = "direct_provider"
    actual_provider: str = "none"
    is_synthetic_data: bool = True
    data_source_label: str
    clarification_questions: list[str] = Field(default_factory=list)
    clarification_question_keys: list[str] = Field(default_factory=list)
    normalized_request: dict[str, Any] = Field(default_factory=dict)
    search_attempt: int = 0
    adzuna_http_requests_count: int = 0
    pages_retrieved: int = 0
    retrieved_count: int = 0
    deduplicated_count: int = 0
    eligible_counts: dict[str, int] = Field(default_factory=dict)
    target_eligible_postings: int | None = None
    target_reached: bool | None = None
    is_partial_retrieval: bool = False
    retrieval_stop_reason: str = ""
    exclusions_summary: dict[str, int] = Field(default_factory=dict)
    talent_market_brief: dict[str, Any] | None = None
    has_json_report: bool = False
    has_markdown_report: bool = False
    warnings: list[str] = Field(default_factory=list)
    error_message: str | None = None


class BasicHealthResponse(BaseModel):
    """Lightweight Render liveness probe response."""

    status: Literal["ok"] = "ok"


class HealthResponse(BaseModel):
    """Readiness and non-secret boolean deployment status."""

    status: Literal["ready"] = "ready"
    checkpointer_backend: Literal["postgres", "memory"]
    durable_persistence_configured: bool
    app_allow_live: bool
    live_adzuna_ready: bool
    live_groq_ready: bool
    public_live_max_results: int
