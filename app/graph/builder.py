"""LangGraph StateGraph assembly for the Talent Market Scout workflow."""

from typing import Any, Literal

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph

from app.graph.checkpointer import create_memory_checkpointer
from app.graph.state import ScoutState
from app.nodes.analytics import analyse_market
from app.nodes.brief import make_generate_brief_node
from app.nodes.clarification import assess_clarity, clarify_request, route_clarity
from app.nodes.fetch_postings import make_fetch_postings_node
from app.nodes.intake import intake_request
from app.nodes.quality import deduplicate_and_quality
from app.nodes.search_control import assess_sufficiency, broaden_search, route_sufficiency
from app.nodes.search_planning import plan_search
from app.services.job_providers.base import JobProvider


def build_scout_graph(
    provider: JobProvider | None = None,
    checkpointer: BaseCheckpointSaver | None = None,
    chat_model: Any | None = None,
    fetch_mode: Literal["direct_provider", "llm_tool_calling"] | None = None,
    narrative_model: Any | None = None,
    enable_llm_narrative: bool = False,
) -> Any:
    """Compile the Talent Market Scout LangGraph StateGraph with checkpointing.

    Workflow:
        START -> intake_request -> assess_clarity
            (ambiguous) -> clarify_request [interrupt] -> assess_clarity
            (clarification_limit) -> END
            (clear) -> plan_search -> fetch_postings -> deduplicate_and_quality
                    -> assess_sufficiency
                        (broaden) -> broaden_search -> fetch_postings
                        (sufficient | retry_limit_reached) -> analyse_market -> generate_brief -> END
    """
    builder = StateGraph(ScoutState)

    builder.add_node("intake_request", intake_request)
    builder.add_node("assess_clarity", assess_clarity)
    builder.add_node("clarify_request", clarify_request)
    builder.add_node("plan_search", plan_search)
    builder.add_node(
        "fetch_postings",
        make_fetch_postings_node(
            provider=provider,
            chat_model=chat_model,
            fetch_mode=fetch_mode,
        ),
    )
    builder.add_node("deduplicate_and_quality", deduplicate_and_quality)
    builder.add_node("assess_sufficiency", assess_sufficiency)
    builder.add_node("broaden_search", broaden_search)
    builder.add_node("analyse_market", analyse_market)
    builder.add_node(
        "generate_brief",
        make_generate_brief_node(
            narrative_model=narrative_model,
            enable_llm_narrative=enable_llm_narrative,
        ),
    )

    builder.add_edge(START, "intake_request")
    builder.add_edge("intake_request", "assess_clarity")

    builder.add_conditional_edges(
        "assess_clarity",
        route_clarity,
        {
            "clear": "plan_search",
            "ambiguous": "clarify_request",
            "clarification_limit": END,
        },
    )
    builder.add_edge("clarify_request", "assess_clarity")

    builder.add_edge("plan_search", "fetch_postings")
    builder.add_edge("fetch_postings", "deduplicate_and_quality")
    builder.add_edge("deduplicate_and_quality", "assess_sufficiency")

    builder.add_conditional_edges(
        "assess_sufficiency",
        route_sufficiency,
        {
            "sufficient": "analyse_market",
            "broaden": "broaden_search",
            "retry_limit_reached": "analyse_market",
        },
    )
    builder.add_edge("broaden_search", "fetch_postings")
    builder.add_edge("analyse_market", "generate_brief")
    builder.add_edge("generate_brief", END)

    active_checkpointer = checkpointer or create_memory_checkpointer()
    return builder.compile(checkpointer=active_checkpointer)
