"""LangChain @tool definitions exposed to LLM tool calling."""

from app.tools.jobs_search import (
    SearchJobsInput,
    SearchJobsToolOutput,
    build_search_jobs_tool,
    search_jobs,
)

__all__ = [
    "SearchJobsInput",
    "SearchJobsToolOutput",
    "build_search_jobs_tool",
    "search_jobs",
]
