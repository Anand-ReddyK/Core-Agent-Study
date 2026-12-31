"""Durable Research milestone state; packs and acquisition results live in their existing stores."""

from collections.abc import Callable, Sequence
from contextlib import closing
from pathlib import Path
import sqlite3
from typing import Literal

from pydantic import TypeAdapter

from app.db import connect_db
from app.errors import ApiProblem
from app.progress import OrderedProgressTask, ProgressOwner, ProgressRevision, ProgressSnapshot, ProgressTask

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
    refresh_at_revision: int | None = None,
) -> ProgressSnapshot | None:
    """Apply one Research transition under the caller's workbench write transaction."""
    row = _load_batch(con, session_id, run_id)
    if row is None:
        return None
    previous = _TASKS.validate_json(row["milestones_json"])
    tasks = change(previous)
    if tasks == previous and row["revision"] != refresh_at_revision:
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


def add_pack_reviews(
    milestones: list[ProgressTask], targets: Sequence[tuple[str, str]],
) -> list[ProgressTask]:
    known = {task.id for task in milestones}
    return [
        *milestones,
        *(
            ProgressTask(
                id=f"review:{target_id}", label=f"Review and save: {title}",
                status="not_started", required=True, depends_on=["read"],
            )
            for target_id, title in targets
            if f"review:{target_id}" not in known
        ),
    ]


def mark_pack_reviews(
    milestones: list[ProgressTask],
    outcome: Literal["in_progress", "blocked", "saved", "rejected"],
    target_ids: Sequence[str],
) -> list[ProgressTask]:
    """Use submitted pack order for unfinished checks; settle only from the review result."""
    reviews = {
        task.id: task for task in milestones if task.id.startswith("review:") and task.status != "completed"
    }
    selected = list(dict.fromkeys(f"review:{target_id}" for target_id in target_ids))
    if outcome == "in_progress":
        order = [key for key in selected if key in reviews]
        order.extend(key for key in reviews if key not in selected)
    else:
        order = list(reviews)

    updated = []
    for key in order:
        task = reviews[key]
        if outcome == "saved":
            status, reason = ("completed", None) if key in selected else (
                "skipped", "The approved batch omitted this target."
            )
        elif outcome == "rejected":
            status, reason = "skipped", "The learner rejected this batch."
        elif outcome == "blocked" and task.status == "in_progress":
            status, reason = "blocked", "The submitted batch could not be approved. See the review errors."
        elif outcome == "in_progress" and key in selected:
            status, reason = "in_progress", None
        else:
            updated.append(task)
            continue
        updated.append(task.model_copy(update={"status": status, "reason": reason}))

    remaining = iter(updated)
    return [next(remaining) if task.id in reviews else task for task in milestones]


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
