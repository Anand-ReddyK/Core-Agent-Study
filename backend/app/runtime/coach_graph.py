"""Conversational two-lane `coach` LangGraph agent for the Recommendation Board."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Annotated, Any, TypedDict

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import BaseMessage, SystemMessage
from langchain_core.tools import tool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.prebuilt import ToolNode, tools_condition
from langgraph.types import interrupt

from app.db import connect_db
from app.domain.coach_signals import (
    compute_coach_signals,
    get_recommendation_board,
    normalize_board_item,
    save_recommendation_board,
)

COACH_THREAD_ID = "coach-board"

COACH_SYSTEM_PROMPT = """You are the study coach for a personal multi-Subject learning workbench.

Your job is to help the learner prioritize their active two-lane **Recommendation Board**:
1. **Priority / Must-Do**: urgent goals, approaching deadlines, overdue reviews in non-hobby Subjects, and weak blocking subtopics.
2. **Been a While / Gentle Nudge**: neglected low-urgency or hobby Subjects, kept separate so hobbies never crowd out urgent goals.

Rules:
- Call `get_study_signals` before proposing changes if you have not inspected current signals.
- When proposing edits to the board (for example after the learner shares an upcoming interview, deadline, or wanting a lighter day), call `update_recommendation_board` with the full proposed `priority_items`, `nudge_items`, `coach_note`, and a short `reason`. The learner will approve, edit, or dismiss your proposal before it is saved.
- Keep responses concise, practical, and encouraging. Never mention internal tool names or implementation details.
- Each item must have: `id`, `subject_id`, `subject_title`, `action` (`learn`|`revise`|`interview`|`flashcards`|`research`), `title`, `reason`, `urgency`, and optional `subtopic_id`, `subtopic_title`, `estimated_minutes`.
"""

ModelResolver = Callable[[str, str, str], BaseChatModel]


class CoachState(TypedDict):
    """Checkpointed state for the cross-subject coach agent thread."""

    messages: Annotated[list[BaseMessage], add_messages]
    provider_id: str
    model_id: str
    thread_id: str


def _parse_resume_decision(value: Any) -> tuple[str, dict[str, Any]]:
    if isinstance(value, str):
        raw = value.strip().lower()
        if raw in {"approve", "approved", "accept", "yes", "ok"}:
            return "approve", {}
        if raw in {"reject", "rejected", "dismiss", "cancel", "no"}:
            return "reject", {}
        return "reject", {}
    if isinstance(value, dict):
        raw = str(value.get("decision") or value.get("action") or "approve").strip().lower()
        if raw in {"reject", "rejected", "dismiss", "cancel", "no"}:
            return "reject", value
        if raw in {"edit", "edited", "override", "update"}:
            return "edit", value
        return "approve", value
    return "reject", {}


def build_coach_tools(db_path: Path) -> list[Any]:
    """Create direct SQLite-backed tools for the coach agent."""

    @tool
    def get_study_signals() -> dict[str, Any]:
        """Compute deterministic per-Subject urgency, cadence gap, overdue flashcards, weak subtopics, and unlocked prerequisites."""
        with closing(connect_db(db_path)) as con:
            return compute_coach_signals(con)

    @tool
    def update_recommendation_board(
        priority_items: list[dict[str, Any]],
        nudge_items: list[dict[str, Any]],
        coach_note: str,
        reason: str = "",
    ) -> dict[str, Any]:
        """Propose an in-place update to the singleton two-lane Recommendation Board. Pauses for learner confirmation via interrupt()."""
        with closing(connect_db(db_path)) as con:
            subject_titles = {
                str(r["id"]): str(r["title"])
                for r in con.execute("SELECT id, title FROM subjects").fetchall()
            }
            current_board = get_recommendation_board(con)

        proposed_priority = [
            normalize_board_item(item, subject_titles=subject_titles, fallback_urgency="high")
            for item in priority_items
        ]
        proposed_nudge = [
            normalize_board_item(item, subject_titles=subject_titles, fallback_urgency="low")
            for item in nudge_items
        ]
        proposed_board = {
            "id": 1,
            "priority_items": proposed_priority,
            "nudge_items": proposed_nudge,
            "coach_note": str(coach_note or "").strip(),
        }

        resume_val = interrupt(
            {
                "kind": "recommendation_board_update",
                "type": "recommendation_board_update",
                "proposed_board": proposed_board,
                "current_board": current_board,
                "reason": str(reason or "").strip(),
            }
        )

        decision, payload = _parse_resume_decision(resume_val)
        if decision == "reject":
            return {
                "status": "rejected",
                "committed": False,
                "board": current_board,
            }

        final_priority = payload.get("priority_items", proposed_priority) if decision == "edit" else proposed_priority
        final_nudge = payload.get("nudge_items", proposed_nudge) if decision == "edit" else proposed_nudge
        final_note = payload.get("coach_note", proposed_board["coach_note"]) if decision == "edit" else proposed_board["coach_note"]

        with closing(connect_db(db_path)) as con:
            saved = save_recommendation_board(
                con,
                priority_items=list(final_priority),
                nudge_items=list(final_nudge),
                coach_note=str(final_note or ""),
            )
        return {
            "status": "updated",
            "committed": True,
            "board": saved,
        }

    return [get_study_signals, update_recommendation_board]


def build_coach_graph(
    checkpointer: BaseCheckpointSaver | None,
    *,
    db_path: Path,
    model_resolver: ModelResolver | None = None,
) -> CompiledStateGraph:
    """Build the compiled conversational coach LangGraph agent."""
    tools = build_coach_tools(db_path)

    async def call_model(state: CoachState) -> dict[str, Any]:
        if model_resolver is None:
            raise RuntimeError("Model resolver is required to execute coach graph.")
        model = model_resolver(
            state["provider_id"],
            state["model_id"],
            state["thread_id"],
        )
        runnable: Any = model
        if hasattr(model, "bind_tools"):
            runnable = model.bind_tools(tools)
        prompt_messages: list[BaseMessage] = [
            SystemMessage(content=COACH_SYSTEM_PROMPT),
            *state["messages"],
        ]
        response = await runnable.ainvoke(prompt_messages)
        return {"messages": [response]}

    builder = StateGraph(CoachState)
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
