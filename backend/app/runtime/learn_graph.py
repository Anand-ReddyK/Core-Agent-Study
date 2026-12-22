"""Knowledge-Pack-gated `learn` LangGraph agent with deterministic Topic Context."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from typing import Annotated, Any, TypedDict
import uuid

from langchain_core.messages import AIMessage, BaseMessage, SystemMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.prebuilt import ToolNode, tools_condition

from app.db import connect_db
from app.domain.knowledge_packs import check_learn_readiness
from app.domain.topic_context import load_topic_context
from app.errors import ApiProblem
from app.runtime.chat_graph import ModelResolver
from app.runtime.streaming import emit_stage, emit_tool_activity
from app.runtime.study_tools import build_study_tools, resolve_session_subject_and_targets


class LearnState(TypedDict, total=False):
    """Checkpointed state for the `learn` interactive teaching graph."""

    messages: Annotated[list[BaseMessage], add_messages]
    provider_id: str
    model_id: str
    session_id: str
    subject_id: str
    target_subtopic_ids: list[str]
    pack_missing_readiness: dict[str, Any] | None


def _build_learn_system_prompt(contexts_text: str, *, subject_title: str, goal: dict[str, Any], milestones: list[dict[str, Any]]) -> str:
    purpose = str(goal.get("purpose") or "Master the target subtopic").strip()
    urgency = str(goal.get("urgency") or "medium").strip()
    target_depth = str(goal.get("target_depth") or "practical").strip()
    milestone_lines = [
        f"- {m.get('label') or m.get('id')} (target level {m.get('default_level', 2)}/4)"
        + (f": {m['description']}" if m.get("description") else "")
        for m in milestones
        if isinstance(m, dict)
    ]
    milestones_block = "\n".join(milestone_lines) if milestone_lines else "- No explicit milestones configured."

    return (
        f"You are the `learn` interactive teaching agent for the Subject **{subject_title}**.\n"
        f"Subject Goal: {purpose} (urgency={urgency}, target_depth={target_depth})\n"
        "Mastery Milestones:\n"
        f"{milestones_block}\n\n"
        "## Teaching Rules\n"
        "- Ground every claim strictly in the active **Knowledge Pack** loaded below. Do not invent ungrounded facts; flag anything outside the pack scope.\n"
        "- Teach interactively one step at a time: connect to prerequisites, build the mechanism clearly, and check understanding.\n"
        "- When you explain using a concrete example, scenario, or analogy, persist it with `save_teaching_anchor` so future `revise` sessions can reuse the exact mental model.\n"
        "- Update concise study notes with `upsert_note`, create targeted flashcards with `create_flashcard`, and record key terminology with `add_glossary_term`.\n"
        "- Diagnostic or preview checks are **non-scoring** (`context=\"diagnostic\"`).\n"
        "- Route any scored assessment check through `record_assessment`, which pauses via `interrupt()` for learner confirmation before committing.\n\n"
        "## Deterministic Topic Context\n"
        f"{contexts_text}"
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
    tools = build_study_tools(db_path)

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
        return {
            "subject_id": subject_id,
            "target_subtopic_ids": targets,
            "pack_missing_readiness": None,
        }

    def route_after_gate(state: LearnState) -> str:
        if state.get("pack_missing_readiness"):
            return END
        return "model"

    async def call_model(state: LearnState) -> dict[str, Any]:
        if model_resolver is None:
            raise RuntimeError("Model resolver is required to execute learn graph.")
        session_id = str(state.get("session_id") or "")
        with closing(connect_db(db_path)) as con:
            subject_id, targets = resolve_session_subject_and_targets(
                con,
                str(state.get("subject_id") or ""),
                list(state.get("target_subtopic_ids") or []),
                session_id,
            )
            contexts = [load_topic_context(con, subject_id, sid) for sid in targets]

        first = contexts[0]
        sys_prompt = _build_learn_system_prompt(
            "\n\n---\n\n".join(ctx.to_prompt_text() for ctx in contexts),
            subject_title=str(first.subject["title"]),
            goal=first.subject.get("goal") if isinstance(first.subject.get("goal"), dict) else {},
            milestones=first.subject.get("milestones") if isinstance(first.subject.get("milestones"), list) else [],
        )
        model = model_resolver(str(state["provider_id"]), str(state["model_id"]), session_id)
        runnable: Any = model.bind_tools(tools) if hasattr(model, "bind_tools") else model
        messages = [SystemMessage(content=sys_prompt), *list(state.get("messages") or [])]
        response = await runnable.ainvoke(messages)
        return {"messages": [response]}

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
