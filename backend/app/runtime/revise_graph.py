"""Anchor-continuity `revise` LangGraph agent backed by deterministic Topic Context."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from typing import Annotated, Any, TypedDict

from langchain_core.messages import BaseMessage, SystemMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.prebuilt import ToolNode, tools_condition

from app.db import connect_db
from app.domain.mission import mission_is_defined, normalize_goal, render_mission_markdown
from app.domain.topic_context import load_topic_context
from app.features.live_study.teaching_pacing import teaching_pacing_prompt
from app.runtime.chat_graph import ModelResolver
from app.runtime.study_tools import (
    LEARNING_RECORD_POLICY,
    build_study_tools,
    format_milestone_lines,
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


def _build_revise_system_prompt(
    contexts_text: str,
    *,
    subject_title: str,
    goal: dict[str, Any],
    milestones: list[dict[str, Any]],
    stale_pack_subtopics: list[str] | None = None,
    db_path: Path | None = None,
) -> str:
    normalized_goal = normalize_goal(goal)
    purpose = str(normalized_goal.get("purpose") or "Retain and strengthen prior mastery").strip()
    urgency = str(normalized_goal.get("urgency") or "medium").strip()
    target_depth = str(normalized_goal.get("target_depth") or "practical").strip()
    mission_block = render_mission_markdown(goal) if mission_is_defined(goal) else ""
    mission_section = f"{mission_block}\n\n" if mission_block else ""
    milestones_block = format_milestone_lines(milestones)
    stale_note = ""
    if stale_pack_subtopics:
        stale_note = (
            "\n\n## Stale Knowledge Pack Status\n"
            "- The active Knowledge Pack is stale (expired) for: "
            f"{', '.join(stale_pack_subtopics)}.\n"
            "- Show this stale pack status explicitly to the learner and recommend Research to refresh it; "
            "do not present stale pack claims as current ground truth."
        )

    return (
        f"You are the `revise` spaced-retrieval agent for the Subject **{subject_title}**.\n"
        f"Subject Goal: {purpose} (urgency={urgency}, target_depth={target_depth})\n"
        f"{mission_section}"
        "Mastery Milestones:\n"
        f"{milestones_block}\n\n"
        "## Revision Rules\n"
        "- **Reuse the exact stored Teaching Anchors and mental models by default.** Do not invent competing analogies unless the learner asks or a prior anchor breaks down.\n"
        "- Start by targeting struggles and weak areas surfaced in recent **Session Summaries** and open **Misconceptions**.\n"
        "- Use active recall first: weave in due flashcards and short retrieval prompts grounded in the loaded **Knowledge Pack** and notes.\n"
        "- Persist any refined analogies via `save_teaching_anchor`, concise note updates via `upsert_note`, and new cards via `create_flashcard`.\n"
        "- Use plain, consistent wording first. Only call `add_glossary_term` to add or update a glossary term after the learner demonstrates understanding via a resolved check or synthesis, or an evidenced assessment; never promote a term on first mention.\n"
        "- Reuse an existing Visual Artifact by ID with `reference_visual_artifact` whenever it refreshes a weak spot; when a new interactive diagram or simulation is needed, call `visualize` with a concise concept prompt so the dedicated visualize agent creates it and embeds it inline. Pass `artifact_id` to update an existing visual and `subtopic_id` when multiple targets are active.\n"
        "- Warm-up or diagnostic checks are **non-scoring** (`context=\"diagnostic\"`).\n"
        "- Route scored checks (including `retention` and `interview`) through `record_assessment`, which pauses via `interrupt()` for learner confirmation before committing.\n\n"
        "## Learning Record Policy\n"
        f"{LEARNING_RECORD_POLICY}\n\n"
        f"{teaching_pacing_prompt(db_path)}"
        "## Deterministic Topic Context\n"
        f"{contexts_text}"
        f"{stale_note}"
    )


def build_revise_graph(
    checkpointer: BaseCheckpointSaver | None,
    *,
    db_path: Path,
    model_resolver: ModelResolver | None = None,
) -> CompiledStateGraph:
    """Compile the anchor-continuity `revise` LangGraph agent."""
    tools = build_study_tools(db_path, model_resolver=model_resolver)

    async def call_model(state: ReviseState) -> dict[str, Any]:
        if model_resolver is None:
            raise RuntimeError("Model resolver is required to execute revise graph.")
        session_id = str(state.get("session_id") or "")
        with closing(connect_db(db_path)) as con:
            subject_id, targets = resolve_session_subject_and_targets(
                con,
                str(state.get("subject_id") or ""),
                list(state.get("target_subtopic_ids") or []),
                session_id,
            )
            contexts = [load_topic_context(con, subject_id, sid) for sid in targets]
            subject_row = None
            if not contexts and subject_id:
                subject_row = con.execute(
                    "SELECT title, goal_json, milestones_json FROM subjects WHERE id = ?",
                    (subject_id,),
                ).fetchone()

        stale_pack_subtopics: list[str] = []
        if contexts:
            first = contexts[0]
            subject_title = str(first.subject["title"])
            goal = first.subject.get("goal") if isinstance(first.subject.get("goal"), dict) else {}
            milestones = first.subject.get("milestones") if isinstance(first.subject.get("milestones"), list) else []
            contexts_text = "\n\n---\n\n".join(ctx.to_prompt_text() for ctx in contexts)
            stale_pack_subtopics = [
                ctx.subtopic["id"]
                for ctx in contexts
                if isinstance(ctx.knowledge_pack, dict) and ctx.knowledge_pack.get("status") == "stale"
            ]
        else:
            from app.db import load_json

            subject_title = str(subject_row["title"]) if subject_row else subject_id
            goal = load_json(subject_row["goal_json"], {}) if subject_row else {}
            milestones = load_json(subject_row["milestones_json"], []) if subject_row else []
            contexts_text = "No target subtopic selected yet. Use `get_topic_context` once the learner names a subtopic."

        sys_prompt = _build_revise_system_prompt(
            contexts_text,
            subject_title=subject_title,
            goal=goal,
            milestones=milestones,
            stale_pack_subtopics=stale_pack_subtopics,
            db_path=db_path,
        )
        model = model_resolver(str(state["provider_id"]), str(state["model_id"]), session_id)
        runnable: Any = model.bind_tools(tools) if hasattr(model, "bind_tools") else model
        messages = [SystemMessage(content=sys_prompt), *list(state.get("messages") or [])]
        response = await runnable.ainvoke(messages)
        return {"messages": [response]}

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
