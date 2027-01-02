"""Durable receipts for revision-bound Builder decisions."""

import sqlite3
from collections.abc import Mapping
from typing import Any

from app.db import dump_json
from app.errors import ApiProblem


def pending_builder_continuation(con: sqlite3.Connection, draft_id: str) -> sqlite3.Row | None:
    return con.execute(
        """
        SELECT proposal_id FROM subject_builder_continuations
        WHERE draft_id = ? AND completed_at IS NULL
        """,
        (draft_id,),
    ).fetchone()


def complete_builder_continuation_tx(
    con: sqlite3.Connection, draft_id: str, proposal_id: str, timestamp: str,
) -> None:
    completed = con.execute(
        """
        UPDATE subject_builder_continuations SET completed_at = ?
        WHERE draft_id = ? AND proposal_id = ? AND completed_at IS NULL
        """,
        (timestamp, draft_id, proposal_id),
    )
    if not completed.rowcount:
        raise ApiProblem(409, "CONTINUATION_NOT_PENDING", "This Builder continuation has already finished.")


def decision_already_recorded(
    con: sqlite3.Connection, proposal_id: str, request_json: str,
) -> bool:
    existing = con.execute(
        "SELECT request_json FROM subject_builder_continuations WHERE proposal_id = ?",
        (proposal_id,),
    ).fetchone()
    if existing is None:
        return False
    if existing["request_json"] != request_json:
        raise ApiProblem(409, "DECISION_ALREADY_RECORDED", "A different decision was already recorded.")
    return True


def record_builder_continuation_tx(
    con: sqlite3.Connection,
    draft_id: str,
    proposal: Mapping[str, Any],
    request_json: str,
    *,
    decision: str,
    feedback: str,
    progress: Mapping[str, Any],
) -> None:
    outcome = {
        "decision": decision,
        "proposal_id": proposal["id"],
        "proposal_revision": proposal["proposal_revision"],
        "section": proposal["section"],
        "summary": proposal["summary"][:500],
        "feedback": feedback,
        "objective": progress.get("objective"),
        "remaining_tasks": [
            task["id"] for task in progress.get("tasks", [])
            if task["required"] and task["status"] != "completed"
            and (decision != "accept" or task["id"] != "review")
        ],
    }
    con.execute(
        """
        INSERT INTO subject_builder_continuations (proposal_id, draft_id, request_json, outcome_json)
        VALUES (?, ?, ?, ?)
        """,
        (proposal["id"], draft_id, request_json, dump_json(outcome)),
    )
