"""LangGraph StateGraph construction, routing logic, and checkpointer wiring."""

from typing import Any

from app.graph.checkpointer import create_memory_checkpointer
from app.graph.state import ScoutState

__all__ = ["ScoutState", "build_scout_graph", "create_memory_checkpointer"]


def __getattr__(name: str) -> Any:
    if name == "build_scout_graph":
        from app.graph.builder import build_scout_graph

        return build_scout_graph
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
