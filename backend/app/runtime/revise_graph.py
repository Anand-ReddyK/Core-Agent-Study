"""Anchor-continuity `revise` LangGraph agent backed by the Frozen Session Prefix."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from typing import Annotated, Any, TypedDict
import asyncio

from langchain_core.messages import BaseMessage, SystemMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.prebuilt import ToolNode, tools_condition

from app.db import connect_db
from app.domain.providers import get_provider_record, provider_secrets
from app.features.live_study.diagnostics import (
    capture_opening_prompt,
    serialize_prompt_messages,
    serialize_tool_schemas,
)
from app.runtime.chat_graph import ModelResolver
from app.runtime.assessments import assessment_tools_for_session, build_formal_assessment_tool, uses_formal_assessments
from app.runtime.study_questions import build_question_tool
from app.runtime.live_verification import (
    build_verification_tail_messages,
    consume_verification_pointers,
    format_verification_corrections,
    peek_verification_pointers,
)
from app.runtime.session_prefix import ensure_frozen_prefix, prefix_identity
from app.runtime.study_tools import (
    build_study_tools,
    resolve_session_subject_and_targets,
)


class ReviseState(TypedDict, total=False):
    """Checkpointed state for the `revise` spaced-retrieval graph."""

    messages: Annotated[list[BaseMessage], add_messages]
    provider_id: str
    model_id: str
    session_id: str
    subject_id: str
    target_subtopic_ids: list[str]
    verification_pointers: list[dict[str, Any]]
    frozen_prefix: str
    frozen_prefix_identity: str
    interaction_run_id: str


def build_revise_graph(
    checkpointer: BaseCheckpointSaver | None,
    *,
    db_path: Path,
    model_resolver: ModelResolver | None = None,
    http_transport: Any | None = None,
    allowed_roots: Any | None = None,
) -> CompiledStateGraph:
    """Compile the anchor-continuity `revise` LangGraph agent."""
    tools = build_study_tools(
        db_path,
        model_resolver=model_resolver,
        include_topic_context=False,
        include_resource_agent=True,
        http_transport=http_transport,
        allowed_roots=allowed_roots,
    )
    tools.extend([build_question_tool(db_path), build_formal_assessment_tool(db_path)])

    async def call_model(state: ReviseState) -> dict[str, Any]:
        if model_resolver is None:
            raise RuntimeError("Model resolver is required to execute revise graph.")
        session_id = str(state.get("session_id") or "")
        frozen_prefix = state.get("frozen_prefix")
        identity = prefix_identity(
            "revise",
            str(state.get("subject_id") or ""),
            list(state.get("target_subtopic_ids") or []),
        )
        if not frozen_prefix or state.get("frozen_prefix_identity") != identity:
            with closing(connect_db(db_path)) as con:
                subject_id, targets = resolve_session_subject_and_targets(
                    con,
                    str(state.get("subject_id") or ""),
                    list(state.get("target_subtopic_ids") or []),
                    session_id,
                )
            identity = prefix_identity("revise", subject_id, targets)
            frozen_prefix = ensure_frozen_prefix(
                db_path,
                session_id,
                mode="revise",
                subject_id=subject_id,
                target_ids=targets,
            )
        model = model_resolver(str(state["provider_id"]), str(state["model_id"]), session_id)
        transcript_messages = list(state.get("messages") or [])
        pointers = list(state.get("verification_pointers") or [])
        last_message = transcript_messages[-1] if transcript_messages else None
        last_type = str(getattr(last_message, "type", "") or "").lower()
        if last_message is None or last_type in {"human", "user"}:
            pointers = peek_verification_pointers(db_path, session_id)
        visible_tools = assessment_tools_for_session(tools, formal=uses_formal_assessments(db_path, session_id))
        runnable: Any = model.bind_tools(visible_tools) if hasattr(model, "bind_tools") else model
        messages = [
            SystemMessage(content=frozen_prefix),
            *transcript_messages,
            *build_verification_tail_messages(pointers),
        ]
        if session_id:
            provider = get_provider_record(db_path, str(state.get("provider_id") or ""))
            secret_values = provider_secrets(provider)
            prior_types = {
                str(getattr(message, "type", "") or getattr(message, "role", "")).lower()
                for message in transcript_messages
            }
            await asyncio.to_thread(
                capture_opening_prompt,
                db_path,
                session_id=session_id,
                messages=messages,
                provider_id=str(state.get("provider_id") or ""),
                model_id=str(state.get("model_id") or ""),
                secrets=secret_values,
                tool_schemas=serialize_tool_schemas(visible_tools),
                frozen_prefix=frozen_prefix,
                tail_corrections=format_verification_corrections(pointers),
                transcript=serialize_prompt_messages(
                    transcript_messages,
                    secrets=secret_values,
                ),
                capture_opening=not (prior_types & {"ai", "assistant", "tool"}),
            )
        response = await runnable.ainvoke(messages)
        pointer_ids = [
            str(pointer.get("id") or "")
            for pointer in pointers
            if isinstance(pointer, dict) and str(pointer.get("id") or "").strip()
        ]
        if pointer_ids and session_id:
            await asyncio.to_thread(
                consume_verification_pointers,
                db_path,
                session_id,
                pointer_ids,
            )
        return {
            "messages": [response],
            "frozen_prefix": frozen_prefix,
            "frozen_prefix_identity": identity,
            "verification_pointers": pointers,
        }

    builder = StateGraph(ReviseState)
    builder.add_node("model", call_model)
    builder.add_node("tools", ToolNode(tools))
    builder.add_edge(START, "model")
    builder.add_conditional_edges(
        "model",
        tools_condition,
        {"tools": "tools", END: END},
    )
    builder.add_edge("tools", "model")
    return builder.compile(checkpointer=checkpointer)
