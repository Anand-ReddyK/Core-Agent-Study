"""Conversational two-lane `coach` LangGraph agent for the Recommendation Board."""

from __future__ import annotations

from contextlib import closing
import hashlib
import json
from pathlib import Path
from typing import Annotated, Any, TypedDict

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.prebuilt import ToolNode, ToolRuntime, tools_condition
from langgraph.types import interrupt

from app.db import connect_db
from app.domain.coach_signals import (
    compute_coach_signals,
    get_recommendation_board,
    normalize_board_item,
    save_recommendation_board,
)
from app.runtime.chat_graph import ModelResolver
from app.errors import ApiProblem
from app.progress import ProgressOwner, two_step_progress
from app.runtime._llm_json import extract_json_payload, extract_text_content
from app.runtime.streaming import emit_progress

COACH_THREAD_ID = "coach-board"

COACH_SYSTEM_PROMPT = """You are the study coach for a personal multi-Subject learning workbench.

Your job is to help the learner prioritize their active two-lane **Recommendation Board**:
1. **Priority / Must-Do**: urgent goals, approaching deadlines, overdue reviews in non-hobby Subjects, and weak blocking subtopics.
2. **Been a While / Gentle Nudge**: neglected low-urgency or hobby Subjects, kept separate so hobbies never crowd out urgent goals.

Rules:
- Call `get_study_signals` before proposing changes if you have not inspected current signals.
- For an explicitly multi-step request that compares options and then replaces the board, use `compare_study_options` instead of `get_study_signals`. Do not use it for routine recommendations or simple edits.
- When updating recommendations, call `update_recommendation_board` once with the full replacement `priority_items`, `nudge_items`, `coach_note`, and a short `reason`. It saves immediately. If it reports a stale board, explain that a newer edit was kept.
- Keep responses concise, practical, and encouraging. Never mention internal tool names or implementation details.
- Each item must have: `id`, `subject_id`, `subject_title`, `action` (`learn`|`revise`|`interview`|`flashcards`|`research`), `title`, `reason`, `urgency`, and optional `subtopic_id`, `subtopic_title`, `estimated_minutes`.
"""


class CoachState(TypedDict, total=False):
    """Checkpointed state for the cross-subject coach agent thread."""

    messages: Annotated[list[BaseMessage], add_messages]
    provider_id: str
    model_id: str
    thread_id: str
    board_run_id: str
    expected_board_revision: int


def parse_legacy_board_decision(value: Any) -> tuple[str, dict[str, Any]]:
    payload = value if isinstance(value, dict) else {}
    raw = (payload.get("decision") or payload.get("action")) if isinstance(value, dict) else value
    decision = raw.strip().lower() if isinstance(raw, str) else ""
    if decision in {"approve", "approved", "accept", "yes", "ok"}:
        return "approve", payload
    if decision in {"reject", "rejected", "dismiss", "cancel", "no"}:
        return "reject", payload
    if isinstance(value, dict) and decision in {"edit", "edited", "override", "update"}:
        return "edit", payload
    raise ApiProblem(422, "INVALID_BOARD_DECISION", "Choose an explicit action for the pending board update.")


def build_coach_tools(db_path: Path) -> list[Any]:
    """Create direct SQLite-backed tools for the coach agent."""

    def load_options() -> dict[str, Any]:
        with closing(connect_db(db_path)) as con:
            return {**compute_coach_signals(con), "board": get_recommendation_board(con)}

    @tool
    def get_study_signals() -> dict[str, Any]:
        """Read the current board and deterministic urgency, cadence, due cards and prerequisite signals."""
        return load_options()

    @tool
    def compare_study_options() -> dict[str, Any]:
        """Collect urgency and cadence trade-offs before a requested comparison and board replacement."""
        return load_options()

    @tool
    def update_recommendation_board(
        priority_items: list[dict[str, Any]],
        nudge_items: list[dict[str, Any]],
        coach_note: str,
        runtime: ToolRuntime,
        reason: str = "",
    ) -> dict[str, Any]:
        """Save the complete replacement for the current two-lane Recommendation Board."""
        run_id = runtime.state.get("board_run_id")
        if run_id:
            return commit_board(
                f"{run_id}:{runtime.tool_call_id}", priority_items, nudge_items, coach_note,
                expected_revision=runtime.state["expected_board_revision"],
            )

        # The original tools node must still consume its saved interrupt on resume.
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

        current_board.pop("revision", None)
        resume_val = interrupt(
            {
                "kind": "recommendation_board_update",
                "proposed_board": proposed_board,
                "current_board": current_board,
                "reason": str(reason or "").strip(),
            }
        )

        legacy = resume_val.get("legacy_interrupt") if isinstance(resume_val, dict) else None
        decision, payload = parse_legacy_board_decision(resume_val["value"] if legacy else resume_val)
        if decision == "reject":
            return {"status": "rejected", "committed": False}
        if not legacy:
            return {"status": "stale", "committed": False, "code": "STALE_BOARD"}

        proposed_board = legacy["payload"]["proposed_board"]
        proposed_priority = proposed_board["priority_items"]
        proposed_nudge = proposed_board["nudge_items"]
        final_priority = payload.get("priority_items", proposed_priority) if decision == "edit" else proposed_priority
        final_nudge = payload.get("nudge_items", proposed_nudge) if decision == "edit" else proposed_nudge
        final_note = payload.get("coach_note", proposed_board["coach_note"]) if decision == "edit" else proposed_board["coach_note"]

        return commit_board(
            f"legacy:{legacy['interrupt_id']}:{runtime.tool_call_id}",
            final_priority, final_nudge, final_note,
            legacy_board=legacy["payload"].get("current_board") or {},
        )

    def commit_board(
        operation_id: str,
        priority: list[dict[str, Any]],
        nudges: list[dict[str, Any]],
        note: str,
        *,
        expected_revision: int | None = None,
        legacy_board: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        digest = hashlib.sha256(
            json.dumps([priority, nudges, note], sort_keys=True).encode(),
        ).hexdigest()
        try:
            with closing(connect_db(db_path)) as con:
                saved = save_recommendation_board(
                    con, priority_items=priority, nudge_items=nudges, coach_note=note,
                    expected_revision=expected_revision, legacy_board=legacy_board,
                    operation=(operation_id, digest),
                )
        except ApiProblem as exc:
            return {"status": "stale", "committed": False, "code": exc.code, "message": exc.message}
        except ValueError as exc:
            return {"status": "invalid", "committed": False, "message": str(exc)}
        committed_revision = saved.pop("committed_revision")
        result = {
            "status": "updated", "committed": True, "board": saved,
            "receipt_id": operation_id, "committed_revision": committed_revision,
        }
        if legacy_board is None:
            result["automatic"] = True
        return result

    return [get_study_signals, compare_study_options, update_recommendation_board]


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
        if run_id := state.get("board_run_id"):
            start = next(i for i in reversed(range(len(state["messages"])))
                         if isinstance(state["messages"][i], HumanMessage))
            outputs = {
                msg.name: msg for msg in state["messages"][start + 1:] if isinstance(msg, ToolMessage)
            }
            board_result = outputs.get("update_recommendation_board")
            stage = None
            if "compare_study_options" in outputs and board_result:
                result = extract_json_payload(extract_text_content(board_result), expect_dict=True) or {}
                saved = result.get("committed") is True
                stage = (3, ("completed", "completed" if saved else "blocked"))
            elif "compare_study_options" in outputs:
                stage = (2, ("completed", "in_progress"))
            elif any(call["name"] == "compare_study_options" for call in response.tool_calls):
                stage = (1, ("in_progress", "not_started"))
            if stage:
                await emit_progress(two_step_progress(
                    ProgressOwner(kind="coach", run_id=run_id),
                    "Compare study options and update the board",
                    ("Compare study options", "Save recommendations"),
                    *stage,
                ))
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
