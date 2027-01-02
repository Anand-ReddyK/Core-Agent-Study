"""Durable receipts for revision-bound Builder decisions."""

import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

from app.db import connect_db, dump_json, load_json
from app.errors import ApiProblem
from app.progress import BuilderProgressSnapshot
from app.runtime.run_claims import claim_scoped_run


def pending_builder_continuation(con: sqlite3.Connection, draft_id: str) -> sqlite3.Row | None:
    return con.execute(
        """
        SELECT proposal_id FROM subject_builder_continuations
        WHERE draft_id = ? AND completed_at IS NULL
        """,
        (draft_id,),
    ).fetchone()


def latest_builder_decision(con: sqlite3.Connection, draft_id: str) -> sqlite3.Row | None:
    return con.execute(
        """
        SELECT proposal_id, outcome_json, completed_at FROM subject_builder_continuations
        WHERE draft_id = ? ORDER BY rowid DESC LIMIT 1
        """,
        (draft_id,),
    ).fetchone()


def _load_continuation_outcome(db_path: Path, draft_id: str, proposal_id: str) -> dict[str, Any] | None:
    """Read the authoritative receipt inside runtime ownership; None means completed."""
    with closing(connect_db(db_path)) as con:
        row = con.execute(
            """
            SELECT outcome_json, completed_at FROM subject_builder_continuations
            WHERE draft_id = ? AND proposal_id = ?
            """,
            (draft_id, proposal_id),
        ).fetchone()
    if row is None:
        raise ApiProblem(404, "CONTINUATION_NOT_FOUND", "This Builder decision was not found.")
    return load_json(row["outcome_json"], {}) if row["completed_at"] is None else None


def builder_continuation_pending(state: Mapping[str, Any], proposal_id: str) -> bool:
    continuation = state["continuation"]
    if continuation and continuation["proposal_id"] == proposal_id:
        return True
    if any(item["id"] == proposal_id and item["resolved_at"] for item in state["proposals"]):
        return False
    raise ApiProblem(404, "CONTINUATION_NOT_FOUND", "This Builder decision was not found.")


@contextmanager
def claim_builder_turn(
    db_path: Path, draft_id: str, continuation_id: str | None,
) -> Iterator[dict[str, Any] | None]:
    if continuation_id is None:
        with claim_scoped_run(
            db_path, f"builder-chat-{draft_id}",
            conflict=ApiProblem(409, "BUILDER_TURN_ACTIVE", "This draft already has a Builder turn in progress."),
        ):
            yield None
    else:
        with claim_scoped_run(
            db_path, f"builder-decision-{continuation_id}",
            conflict=ApiProblem(409, "CONTINUATION_ACTIVE", "This Builder decision is already continuing."),
        ):
            yield _load_continuation_outcome(db_path, draft_id, continuation_id)


def require_unchanged_decision(
    con: sqlite3.Connection, draft_id: str, expected_decision: str | None,
) -> None:
    receipt = latest_builder_decision(con, draft_id)
    if (receipt["proposal_id"] if receipt else None) != expected_decision:
        raise ApiProblem(409, "CONTINUATION_PENDING", "A proposal decision superseded this Builder turn.")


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
    progress: BuilderProgressSnapshot | None,
) -> None:
    outcome = {
        "decision": decision,
        "proposal_id": proposal["id"],
        "proposal_revision": proposal["proposal_revision"],
        "section": proposal["section"],
        "summary": proposal["summary"][:500],
        "feedback": feedback,
        "objective": progress.objective if progress else None,
        "remaining_tasks": [
            task.id for task in progress.remaining_tasks(exclude_review=decision == "accept")
        ] if progress else [],
    }
    con.execute(
        """
        INSERT INTO subject_builder_continuations (proposal_id, draft_id, request_json, outcome_json)
        VALUES (?, ?, ?, ?)
        """,
        (proposal["id"], draft_id, request_json, dump_json(outcome)),
    )
