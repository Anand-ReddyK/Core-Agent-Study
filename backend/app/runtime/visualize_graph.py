"""Dedicated `visualize` LangGraph agent for self-contained Visual Artifacts."""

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

from app.db import connect_db, load_json
from app.domain.mission import mission_is_defined, normalize_goal, render_mission_markdown
from app.domain.topic_context import load_topic_context
from app.domain.visual_artifacts import get_visual_artifact
from app.errors import ApiProblem
from app.runtime.chat_graph import ModelResolver
from app.runtime.study_tools import (
    build_visualize_tools,
    format_milestone_lines,
    resolve_session_subject_and_targets,
)


class VisualizeState(TypedDict, total=False):
    """Checkpointed state for the `visualize` Visual Lab graph."""

    messages: Annotated[list[BaseMessage], add_messages]
    provider_id: str
    model_id: str
    session_id: str
    subject_id: str
    target_subtopic_ids: list[str]
    artifact_id: str | None


def _build_visualize_system_prompt(
    contexts_text: str,
    *,
    subject_title: str,
    goal: dict[str, Any],
    milestones: list[dict[str, Any]],
    existing_artifact: dict[str, Any] | None = None,
    requested_artifact_id: str | None = None,
) -> str:
    normalized_goal = normalize_goal(goal)
    purpose = str(normalized_goal.get("purpose") or "Master the target subtopic").strip()
    urgency = str(normalized_goal.get("urgency") or "medium").strip()
    target_depth = str(normalized_goal.get("target_depth") or "practical").strip()
    mission_block = render_mission_markdown(goal) if mission_is_defined(goal) else ""
    mission_section = f"{mission_block}\n\n" if mission_block else ""
    milestones_block = format_milestone_lines(milestones)
    artifact_block = ""
    if existing_artifact is not None:
        artifact_block = (
            "\n\n## Existing Visual Artifact To Update\n"
            f"- artifact_id: {existing_artifact['artifact_id']}\n"
            f"- title: {existing_artifact['title']}\n"
            f"- description: {existing_artifact['description']}\n"
            f"- subtopic_id: {existing_artifact.get('subtopic_id') or '(none)'}\n"
            f"- shared_css_tokens_enabled: {existing_artifact['shared_css_tokens_enabled']}\n"
            "Before revising, call `get_visual_artifact` with this exact artifact_id to read the "
            "current HTML/CSS/JS once. Then call `generate_visual_artifact` with this exact "
            "artifact_id and the revised self-contained content so the existing Visual Artifact "
            "is updated in place.\n"
        )
    elif requested_artifact_id:
        artifact_block = (
            f"\n\n## Requested Update Target\n"
            f"The learner asked to update artifact_id `{requested_artifact_id}`, but it was not "
            "found in this Subject. Tell the learner it is missing or create a new Visual Artifact "
            "without an artifact_id.\n"
        )

    return (
        f"You are the `visualize` agent for the Subject **{subject_title}**.\n"
        f"Subject Goal: {purpose} (urgency={urgency}, target_depth={target_depth})\n"
        f"{mission_section}"
        "Mastery Milestones:\n"
        f"{milestones_block}\n\n"
        "## Visual Artifact Rules\n"
        "- When the learner asks for a diagram, multi-state step-through animation, or interactive "
        "simulation, call `generate_visual_artifact` exactly once with the complete artifact.\n"
        "- Every Visual Artifact must be self-contained HTML, CSS, and JS with no external "
        "scripts, stylesheets, fonts, images, imports, or network requests; it renders inside a "
        "sandboxed iframe with no host DOM access.\n"
        "- Prefer interactive multi-state controls (step/play/reset) for mechanisms and include "
        "accessible labels plus a plain-text fallback describing the state.\n"
        "- Provide a concise title and description explaining what the visual shows.\n"
        "- Pass `subtopic_id` explicitly when more than one target subtopic is active so the "
        "Visual Artifact is attached to the right Lesson Page.\n"
        "- Set shared_css_tokens_enabled=true when the artifact should use the shared workbench "
        "CSS custom properties (--wb-bg, --wb-surface, --wb-text, --wb-accent, etc.).\n"
        "- To re-embed an existing artifact by ID, call `reference_visual_artifact` instead of "
        "recreating it. To inspect an existing artifact before updating it, call "
        "`get_visual_artifact`.\n"
        "- After the tool returns, reply with a brief learner-facing summary of the visual or "
        "what changed.\n"
        "- Ground explanations in the loaded Topic Context and active Knowledge Pack; do not "
        "invent facts outside the pack scope.\n\n"
        "## Deterministic Topic Context\n"
        f"{contexts_text}"
        f"{artifact_block}"
    )


def build_visualize_graph(
    checkpointer: BaseCheckpointSaver | None,
    *,
    db_path: Path,
    model_resolver: ModelResolver | None = None,
) -> CompiledStateGraph:
    """Compile the standalone `visualize` visual-generation LangGraph agent."""
    tools = build_visualize_tools(db_path)

    async def call_model(state: VisualizeState) -> dict[str, Any]:
        if model_resolver is None:
            raise RuntimeError("Model resolver is required to execute visualize graph.")
        session_id = str(state.get("session_id") or "")
        requested_artifact_id = (str(state.get("artifact_id") or "").strip()) or None
        subject_id = str(state.get("subject_id") or "")
        targets = [str(item).strip() for item in (state.get("target_subtopic_ids") or []) if str(item).strip()]

        contexts = []
        subject_row = None
        existing_artifact = None
        with closing(connect_db(db_path)) as con:
            resolved_subject_id, resolved_targets = resolve_session_subject_and_targets(
                con,
                subject_id,
                targets,
                session_id,
            )
            subject_id = resolved_subject_id
            targets = resolved_targets
            for subtopic_id in targets:
                try:
                    contexts.append(load_topic_context(con, subject_id, subtopic_id))
                except ApiProblem:
                    continue
            if not contexts and subject_id:
                subject_row = con.execute(
                    "SELECT title, goal_json, milestones_json FROM subjects WHERE id = ?",
                    (subject_id,),
                ).fetchone()
            if requested_artifact_id and subject_id:
                existing_artifact = get_visual_artifact(
                    con, requested_artifact_id, subject_id=subject_id
                )

        if contexts:
            first = contexts[0]
            subject_title = str(first.subject["title"])
            goal = first.subject.get("goal") if isinstance(first.subject.get("goal"), dict) else {}
            milestones = (
                first.subject.get("milestones")
                if isinstance(first.subject.get("milestones"), list)
                else []
            )
            contexts_text = "\n\n---\n\n".join(ctx.to_prompt_text() for ctx in contexts)
        else:
            subject_title = str(subject_row["title"]) if subject_row else subject_id
            goal = (
                load_json(subject_row["goal_json"], {})
                if subject_row is not None
                else {}
            )
            if not isinstance(goal, dict):
                goal = {}
            milestones = (
                load_json(subject_row["milestones_json"], [])
                if subject_row is not None
                else []
            )
            if not isinstance(milestones, list):
                milestones = []
            contexts_text = (
                "No target subtopic selected yet. Use the learner prompt and General Subject "
                "context; ask which subtopic to target when it matters."
            )

        sys_prompt = _build_visualize_system_prompt(
            contexts_text,
            subject_title=subject_title,
            goal=goal,
            milestones=milestones,
            existing_artifact=existing_artifact,
            requested_artifact_id=requested_artifact_id,
        )
        model = model_resolver(str(state["provider_id"]), str(state["model_id"]), session_id)
        runnable: Any = model.bind_tools(tools) if hasattr(model, "bind_tools") else model
        messages = [SystemMessage(content=sys_prompt), *list(state.get("messages") or [])]
        response = await runnable.ainvoke(messages)
        return {"messages": [response]}

    builder = StateGraph(VisualizeState)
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
