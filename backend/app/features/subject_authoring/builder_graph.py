"""LangGraph wrapper for conversational Subject Builder turns.

The graph itself has one node that runs the existing turn logic; wrapping it
lets Draft/Edit streaming use the shared SSE/LangGraph runtime (stage events,
sanitization, error mapping, done frames) without introducing study-session
rows or fake sessions. Durable draft/message state remains in Subject Draft
tables.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any, TypedDict

import httpx
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.features.subject_authoring.builder import run_builder_turn
from app.runtime.chat_graph import ModelResolver
from app.runtime.streaming import emit_stage


class BuilderTurnState(TypedDict, total=False):
    """Input/output state for one Builder turn graph run."""

    draft_id: str
    message: str | None
    action: str | None
    use_web_search: bool | None
    local_paths: list[str] | None
    provider_id: str
    model_id: str
    result: dict[str, Any]


def build_builder_turn_graph(
    checkpointer: BaseCheckpointSaver | None,
    *,
    db_path: Path,
    model_resolver: ModelResolver,
    http_transport: httpx.AsyncBaseTransport | None = None,
    allowed_roots: Sequence[str | Path] | None = None,
    builder_trace: Any | None = None,
) -> CompiledStateGraph:
    """Build a single-turn Builder graph backed by the persisted Subject Draft."""

    async def builder_turn(state: BuilderTurnState) -> dict[str, Any]:
        await emit_stage(
            "builder",
            "Subject Builder",
            "running",
            "Preparing the next Builder turn...",
        )
        result = await run_builder_turn(
            db_path,
            str(state.get("draft_id") or ""),
            model_resolver=model_resolver,
            provider_id=str(state.get("provider_id") or ""),
            model_id=str(state.get("model_id") or ""),
            message=state.get("message"),
            action=state.get("action"),
            use_web_search=state.get("use_web_search"),
            local_paths=state.get("local_paths"),
            http_transport=http_transport,
            allowed_roots=allowed_roots,
            on_stage=emit_stage,
            run_trace=builder_trace,
            run_id=getattr(builder_trace, "run_id", None),
        )
        return {"result": result}

    builder = StateGraph(BuilderTurnState)
    builder.add_node("builder_turn", builder_turn)
    builder.add_edge(START, "builder_turn")
    builder.add_edge("builder_turn", END)
    return builder.compile(checkpointer=checkpointer)
