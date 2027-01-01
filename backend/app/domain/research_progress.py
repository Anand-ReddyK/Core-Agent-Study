"""Durable Research milestone state; packs and acquisition results live in their existing stores."""

from collections.abc import Callable
from contextlib import closing
from pathlib import Path
import sqlite3

from pydantic import TypeAdapter

from app.db import connect_db, dump_json, load_json
from app.errors import ApiProblem
from app.progress import OrderedProgressTask, ProgressOwner, ProgressRevision, ProgressSnapshot, ProgressStatus, ProgressTask

_TASKS = TypeAdapter(list[ProgressTask])


def _snapshot(row: sqlite3.Row) -> ProgressSnapshot:
    return ProgressSnapshot(
        owner=ProgressOwner(
            kind="research",
            run_id=row["run_id"],
            session_id=row["session_id"],
            subject_id=row["subject_id"],
            turn_id=row["turn_id"],
        ),
        objective=row["objective"],
        revision=row["revision"],
        tasks=[
            OrderedProgressTask(**task.model_dump(), order=index)
            for index, task in enumerate(_TASKS.validate_json(row["milestones_json"]))
        ],
    )


def list_research_progress(con: sqlite3.Connection, session_id: str) -> list[ProgressSnapshot]:
    rows = con.execute(
        """SELECT * FROM research_batch_progress
           WHERE session_id = ? ORDER BY sequence DESC""",
        (session_id,),
    )
    return [_snapshot(row) for row in rows]


def _load_batch(con: sqlite3.Connection, session_id: str, run_id: str) -> sqlite3.Row | None:
    return con.execute(
        "SELECT * FROM research_batch_progress WHERE session_id = ? AND run_id = ?",
        (session_id, run_id),
    ).fetchone()


def read_activation_receipt(
    con: sqlite3.Connection, session_id: str, run_id: str,
) -> dict | None:
    row = _load_batch(con, session_id, run_id)
    return load_json(row["activation_json"], None) if row is not None else None


def record_activation(
    con: sqlite3.Connection, session_id: str, run_id: str, result: dict,
) -> None:
    written = con.execute(
        """UPDATE research_batch_progress SET activation_json = ?
           WHERE session_id = ? AND run_id = ? AND activation_json IS NULL""",
        (dump_json(result), session_id, run_id),
    )
    if written.rowcount != 1:
        raise ValueError("The Research batch receipt could not be saved.")


def mark_activation(
    tasks: list[ProgressTask], status: ProgressStatus, reason: str | None = None,
) -> list[ProgressTask]:
    activation = ProgressTask(
        id="activate", label="Save verified Knowledge Packs", required=True,
        depends_on=["validate"], status=status, reason=reason,
    )
    return [
        *(task for task in tasks if task.id != activation.id),
        next((task for task in tasks if task.id == activation.id and task.status == "completed"), activation),
    ]


def start_research_progress(
    db_path: Path, *, owner: ProgressOwner, objective: str,
) -> ProgressSnapshot | None:
    tasks = [
        ProgressTask(id="discover", label="Discover sources", status="in_progress", required=False),
        ProgressTask(id="read", label="Read source material", status="not_started", required=True),
        ProgressTask(id="draft", label="Draft Knowledge Packs", status="not_started", required=True),
        ProgressTask(
            id="validate", label="Validate initial drafts", status="not_started",
            required=True, depends_on=["read", "draft"],
        ),
    ]
    with closing(connect_db(db_path)) as con, con:
        result = con.execute(
            """INSERT INTO research_batch_progress
               (run_id, session_id, subject_id, turn_id, objective, revision, milestones_json)
               VALUES (?, ?, ?, ?, ?, 1, ?) ON CONFLICT(run_id) DO NOTHING RETURNING *""",
            (
                owner.run_id, owner.session_id, owner.subject_id, owner.turn_id,
                objective, _TASKS.dump_json(tasks).decode(),
            ),
        ).fetchone()
        return _snapshot(result) if result is not None else None


def update_research_milestones(
    con: sqlite3.Connection,
    session_id: str,
    run_id: str,
    change: Callable[[list[ProgressTask]], list[ProgressTask]],
    *,
    refresh: bool = False,
) -> ProgressSnapshot | None:
    """Apply one Research transition under the caller's workbench write transaction."""
    row = _load_batch(con, session_id, run_id)
    if row is None:
        return None
    previous = _TASKS.validate_json(row["milestones_json"])
    tasks = change(previous)
    if tasks == previous and not refresh:
        return None
    by_id = {task.id: task for task in tasks}
    for position, old in enumerate(previous):
        if old.status == "completed" and (position >= len(tasks) or tasks[position] != old):
            raise ValueError(f"Completed Research milestone changed: {old.id}")
    for task in tasks:
        if task.status == "completed" and any(
            by_id[dependency].status != "completed" for dependency in task.depends_on
        ):
            raise ValueError(f"Research milestone has unfulfilled dependencies: {task.id}")
    updated = con.execute(
        """UPDATE research_batch_progress SET revision = revision + 1, milestones_json = ?
           WHERE sequence = ? RETURNING *""",
        (_TASKS.dump_json(tasks).decode(), row["sequence"]),
    ).fetchone()
    return _snapshot(updated)


def read_research_progress_revision(db_path: Path, session_id: str, run_id: str) -> int | None:
    with closing(connect_db(db_path)) as con:
        row = _load_batch(con, session_id, run_id)
    return row["revision"] if row is not None else None


def require_research_progress_revision(
    db_path: Path, session_id: str, run_id: str, expected: ProgressRevision | None, review_revision: object,
) -> None:
    if (
        expected is None
        or expected.run_id != run_id
        or expected.model_dump() != review_revision
        or read_research_progress_revision(db_path, session_id, run_id) != expected.revision
    ):
        raise ApiProblem(409, "STALE_PROGRESS", "Research progress changed. Reload before submitting review.")
