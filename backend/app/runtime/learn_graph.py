"""Knowledge-Pack-gated `learn` LangGraph agent with deterministic Topic Context."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from typing import Annotated, Any, TypedDict
import asyncio
import uuid

from langchain_core.messages import AIMessage, BaseMessage, SystemMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.prebuilt import ToolNode, tools_condition

from app.db import connect_db
from app.domain.knowledge_packs import check_learn_readiness
from app.domain.providers import get_provider_record, provider_secrets
from app.errors import ApiProblem
from app.features.live_study.diagnostics import (
    capture_opening_learn_prompt,
    serialize_tool_schemas,
)
from app.runtime.chat_graph import ModelResolver
from app.runtime.live_verification import consume_verification_pointers, peek_verification_pointers
from app.runtime.session_prefix import ensure_frozen_prefix
from app.runtime.streaming import emit_stage, emit_tool_activity
from app.runtime.study_tools import (
    build_study_tools,
    resolve_session_subject_and_targets,
)


class LearnState(TypedDict, total=False):
    """Checkpointed state for the `learn` interactive teaching graph."""

    messages: Annotated[list[BaseMessage], add_messages]
    provider_id: str
    model_id: str
    session_id: str
    subject_id: str
    target_subtopic_ids: list[str]
    pack_missing_readiness: dict[str, Any] | None
    verification_pointers: list[dict[str, Any]]
    frozen_prefix: str


def _format_verification_pointer_lines(pointers: list[dict[str, Any]] | None) -> str:
    if not pointers:
        return ""
    lines: list[str] = []
    for pointer in pointers:
        if not isinstance(pointer, dict):
            continue
        instruction = str(pointer.get("pointer") or pointer.get("note") or "").strip()
        if not instruction:
            continue
        status = str(pointer.get("status") or "caution").strip()
        details: list[str] = []
        note = str(pointer.get("note") or "").strip()
        if note and note != instruction:
            details.append(f"note: {note}")
        claim_id = pointer.get("claim_id")
        if isinstance(claim_id, str) and claim_id.strip():
            details.append(f"claim_id: {claim_id.strip()}")
        source_ids = pointer.get("source_ids")
        if isinstance(source_ids, list) and source_ids:
            details.append(f"sources: {', '.join(str(s) for s in source_ids if str(s).strip())}")
        locator = pointer.get("locator")
        if locator not in (None, "", [], {}):
            details.append(f"locator: {locator}")
        suffix = f" ({'; '.join(details)})" if details else ""
        lines.append(f"- [{status}] {instruction}{suffix}")
    if not lines:
        return ""
    return (
        "\n\n## Live Verification Corrections From Previous Turn\n"
        "The live verifier flagged claims in your previous assistant turn against the active "
        "Knowledge Pack. Address these corrective pointers transparently in this turn before continuing:\n"
        + "\n".join(lines)
    )


def _format_pack_missing_message(readiness: dict[str, Any]) -> str:
    missing = readiness.get("missing_subtopics") or []
    if not missing:
        return (
            "Cannot start teaching (`pack_missing`): no target subtopic is selected for this learn session. "
            "Select a target subtopic and run Topic-batch `research` for its Topic first so teaching stays "
            "grounded in an active Knowledge Pack."
        )
    topic_title = str(readiness.get("topic_title") or missing[0].get("topic_title") or "this topic")
    labels = ", ".join(f"{item.get('title') or item.get('id')} (`{item.get('id')}`)" for item in missing)
    return (
        f"Cannot teach ungrounded content (`pack_missing`): active Knowledge Pack missing or expired for {labels}. "
        f"Run Topic-batch `research` for Topic **{topic_title}** first, then resume this `learn` session."
    )


def build_learn_graph(
    checkpointer: BaseCheckpointSaver | None,
    *,
    db_path: Path,
    model_resolver: ModelResolver | None = None,
) -> CompiledStateGraph:
    """Compile the Knowledge-Pack-gated `learn` LangGraph agent."""
    tools = build_study_tools(
        db_path,
        model_resolver=model_resolver,
        include_topic_context=False,
        include_resource_agent=True,
    )

    async def check_readiness_node(state: LearnState) -> dict[str, Any]:
        with closing(connect_db(db_path)) as con:
            subject_id, targets = resolve_session_subject_and_targets(
                con,
                str(state.get("subject_id") or ""),
                list(state.get("target_subtopic_ids") or []),
                str(state.get("session_id") or ""),
            )
            if not targets:
                readiness: dict[str, Any] = {
                    "ready": False,
                    "code": "pack_missing",
                    "reason": "no_target_subtopic",
                    "subject_id": subject_id,
                    "subtopic_id": None,
                    "topic_id": None,
                    "topic_title": None,
                    "missing_subtopics": [],
                    "sibling_unpacked": [],
                }
            else:
                try:
                    readiness = check_learn_readiness(con, subject_id, targets)
                except ApiProblem as exc:
                    readiness = {
                        "ready": False,
                        "code": "pack_missing",
                        "reason": exc.code,
                        "subject_id": subject_id,
                        "subtopic_id": targets[0],
                        "topic_id": None,
                        "topic_title": None,
                        "missing_subtopics": [{"id": targets[0], "title": targets[0]}],
                        "sibling_unpacked": [],
                    }

        if not readiness.get("ready"):
            call_id = f"gate-{uuid.uuid4().hex[:8]}"
            msg = _format_pack_missing_message(readiness)
            await emit_stage(
                "pack_gate",
                "Knowledge Pack Gate",
                "error",
                detail="pack_missing",
            )
            await emit_tool_activity(
                phase="end",
                call_id=call_id,
                name="check_learn_readiness",
                input_data={"subject_id": subject_id, "targets": targets},
                output_data=readiness,
                status="error",
            )
            return {
                "subject_id": subject_id,
                "target_subtopic_ids": targets,
                "pack_missing_readiness": readiness,
                "messages": [AIMessage(content=msg)],
            }

        await emit_stage("pack_gate", "Knowledge Pack Gate", "done")
        pointers = peek_verification_pointers(db_path, str(state.get("session_id") or ""))
        frozen_prefix = state.get("frozen_prefix")
        if not frozen_prefix:
            frozen_prefix = ensure_frozen_prefix(
                db_path,
                str(state.get("session_id") or ""),
                mode="learn",
                subject_id=subject_id,
                target_ids=targets,
            )
        return {
            "subject_id": subject_id,
            "target_subtopic_ids": targets,
            "pack_missing_readiness": None,
            "verification_pointers": pointers,
            "frozen_prefix": frozen_prefix,
        }

    def route_after_gate(state: LearnState) -> str:
        if state.get("pack_missing_readiness"):
            return END
        return "model"

    async def call_model(state: LearnState) -> dict[str, Any]:
        if model_resolver is None:
            raise RuntimeError("Model resolver is required to execute learn graph.")
        session_id = str(state.get("session_id") or "")
        frozen_prefix = state.get("frozen_prefix")
        if not frozen_prefix:
            with closing(connect_db(db_path)) as con:
                subject_id, targets = resolve_session_subject_and_targets(
                    con,
                    str(state.get("subject_id") or ""),
                    list(state.get("target_subtopic_ids") or []),
                    session_id,
                )
            frozen_prefix = ensure_frozen_prefix(
                db_path,
                session_id,
                mode="learn",
                subject_id=subject_id,
                target_ids=targets,
            )
        correction_block = _format_verification_pointer_lines(
            list(state.get("verification_pointers") or [])
        )
        sys_prompt = frozen_prefix + correction_block
        transcript_messages = list(state.get("messages") or [])
        messages = [SystemMessage(content=sys_prompt), *transcript_messages]
        model = model_resolver(
            str(state["provider_id"]),
            str(state["model_id"]),
            session_id,
        )
        prior_types = {
            str(getattr(message, "type", "") or getattr(message, "role", "")).lower()
            for message in transcript_messages
        }
        if session_id and not (prior_types & {"ai", "assistant", "tool"}):
            provider = get_provider_record(db_path, str(state.get("provider_id") or ""))
            await asyncio.to_thread(
                capture_opening_learn_prompt,
                db_path,
                session_id=session_id,
                messages=messages,
                provider_id=str(state.get("provider_id") or ""),
                model_id=str(state.get("model_id") or ""),
                secrets=provider_secrets(provider),
                tool_schemas=serialize_tool_schemas(tools),
                frozen_prefix=frozen_prefix,
                tail_corrections=correction_block,
            )
        runnable: Any = model.bind_tools(tools) if hasattr(model, "bind_tools") else model
        response = await runnable.ainvoke(messages)
        pointer_ids = [
            str(pointer.get("id") or "")
            for pointer in list(state.get("verification_pointers") or [])
            if isinstance(pointer, dict) and str(pointer.get("id") or "").strip()
        ]
        if pointer_ids and session_id:
            await asyncio.to_thread(
                consume_verification_pointers,
                db_path,
                session_id,
                pointer_ids,
            )
        return {"messages": [response], "frozen_prefix": frozen_prefix}

    builder = StateGraph(LearnState)
    builder.add_node("check_readiness", check_readiness_node)
    builder.add_node("model", call_model)
    builder.add_node("tools", ToolNode(tools))
    builder.add_edge(START, "check_readiness")
    builder.add_conditional_edges(
        "check_readiness",
        route_after_gate,
        {"model": "model", END: END},
    )
    builder.add_conditional_edges(
        "model",
        tools_condition,
        {"tools": "tools", END: END},
    )
    builder.add_edge("tools", "model")
    return builder.compile(checkpointer=checkpointer)
