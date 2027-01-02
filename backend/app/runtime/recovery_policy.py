"""Checkpoint dispatch and receipt decisions for recovery."""

from pathlib import Path
import sqlite3
from typing import Any

from app.errors import ApiProblem
from app.features.study_history.timeline import formal_assessment_event_id, get_formal_assessment
from app.runtime.anchor_operations import ANCHOR_TOOL, check_anchor_payload
from app.runtime.assessments import FORMAL_ASSESSMENT_TOOL, latest_formal_answer
from app.runtime.tool_outcomes import RECOVERABLE_READ_TOOLS, authorize_tool_dispatch


RESUMABLE_DETAILS = frozenset({
    "anchor_receipt_available", "anchor_commit_not_found",
    "research_receipt_available", "research_commit_not_found",
    "assessment_receipt_available", "assessment_commit_not_found",
})
RECOVERY_MESSAGES = {
    "admission_interrupted": "The accepted turn did not reach a matching checkpoint. Check the transcript before sending again.",
    "incompatible_checkpoint": "The saved workflow or scope no longer matches the session. Start a new turn.",
    "unknown_commit": "The last operation may have changed saved work. Review saved work before starting a new turn.",
    "anchor_receipt_available": "The Teaching Anchor change was saved. Resume to recover its original result.",
    "anchor_commit_not_found": "No Teaching Anchor change committed. Resume to continue the original operation.",
    "research_receipt_available": "The verified Knowledge Packs were saved. Resume to recover the saved result.",
    "research_commit_not_found": "The verified Knowledge Packs have not been saved. Resume to finish activation.",
    "assessment_receipt_available": "The assessment was recorded. Resume to recover the original receipt.",
    "assessment_commit_not_found": "The assessment has not been recorded. Resume to grade the same answer.",
    "operation_unavailable": "This checkpoint has no matching anchor operation. Check saved anchors before retrying.",
    "legacy_research_review": "This Research checkpoint predates verified activation. Start a new Research turn.",
    "deadline_seconds": "The recovered run exhausted its original active-time allowance.",
    "terminal_checkpoint": "The previous run ended before its checkpoint settled. Start a new turn.",
    "recovery_unavailable": "The checkpoint could not be recovered safely. Check the transcript and saved work.",
}


def _pending_tool_calls(state: dict[str, Any]) -> list[dict]:
    messages = state.get("messages") or []
    return (getattr(messages[-1], "tool_calls", None) or []) if messages else []


def legacy_anchor_pending(mode: str, snapshot: Any) -> bool:
    # Learn only dispatches prepared anchors on the serial route.
    return (
        mode == "learn"
        and "tools" in (getattr(snapshot, "next", None) or ())
        and any(call["name"] == ANCHOR_TOOL for call in _pending_tool_calls(snapshot.values))
    )


def legacy_research_pending(mode: str, snapshot: Any) -> bool:
    if mode != "research" or not getattr(snapshot, "next", None):
        return False
    state = getattr(snapshot, "values", None) or {}
    return state.get("activation_version") is None and state.get("activation_scope") is None


def is_safe_read(db_path: Path, state: dict[str, Any], nodes: tuple[str, ...]) -> bool:
    if nodes in {("model",), ("check_readiness",), ("check_completion",)}:
        return True
    if nodes != ("tools",):
        return False
    calls = _pending_tool_calls(state)
    return bool(calls) and all(
        call["name"] in RECOVERABLE_READ_TOOLS
        and not authorize_tool_dispatch(
            db_path, state, tool_name=call["name"], tool_registered=True,
            allowed_tool_names=RECOVERABLE_READ_TOOLS, args=call["args"],
        )
        for call in calls
    )


def assessment_recovery_detail(
    con: sqlite3.Connection, state: dict[str, Any], nodes: tuple[str, ...], *, run_id: str,
) -> str | None:
    if nodes == ("dispatch_serial_tool",):
        calls = next(
            (message.tool_calls for message in reversed(state["messages"]) if getattr(message, "tool_calls", None)),
            [],
        )
        cursor = state.get("tool_cursor")
        if not isinstance(cursor, int) or not 0 <= cursor < len(calls):
            return None
        calls = [calls[cursor]]
    elif nodes == ("tools",) and state.get("interaction_run_id") == run_id:
        calls = _pending_tool_calls(state)
    else:
        return None
    if not calls or any(call["name"] != FORMAL_ASSESSMENT_TOOL for call in calls):
        return None
    task = latest_formal_answer(state)
    if task is None or (task.session_id, task.subject_id, task.run_id) != (
        state.get("session_id"), state.get("subject_id"), run_id,
    ):
        return None
    try:
        get_formal_assessment(con, task.session_id, formal_assessment_event_id(task.session_id, task.id))
    except ApiProblem as exc:
        if exc.code != "ASSESSMENT_NOT_FOUND":
            raise
        return "assessment_commit_not_found"
    return "assessment_receipt_available"


def anchor_recovery_detail(
    con: sqlite3.Connection, state: dict[str, Any], nodes: tuple[str, ...], run_id: str,
) -> str:
    if nodes != ("dispatch_serial_tool",):
        return "unknown_commit"
    cursor = state.get("tool_cursor")
    operation = (state.get("anchor_operations") or {}).get(str(cursor))
    if not operation or operation.get("run_id") != run_id or not isinstance(cursor, int):
        return "unknown_commit"
    calls = next(
        (message.tool_calls for message in reversed(state["messages"]) if getattr(message, "tool_calls", None)),
        [],
    )
    if not 0 <= cursor < len(calls) or calls[cursor]["name"] != ANCHOR_TOOL:
        return "unknown_commit"
    try:
        check_anchor_payload(operation, calls[cursor]["args"])
    except ApiProblem:
        return "unknown_commit"
    result = con.execute(
        """SELECT result_json FROM study_operations
           WHERE run_id = ? AND slot = ? AND subject_id = ? AND action = ? AND payload_digest = ?""",
        (run_id, operation["slot"], operation["subject_id"], operation["action"], operation["payload_digest"]),
    ).fetchone()
    if result is None:
        return "unknown_commit"
    return "anchor_receipt_available" if result["result_json"] is not None else "anchor_commit_not_found"
