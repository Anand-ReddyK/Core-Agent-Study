"""REST endpoints for Subjects and atomic JSON Subject import."""

from contextlib import closing
from pathlib import Path
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.db import connect_db, session_is_non_empty_sql, utc_now_iso
from app.features.subject_authoring.subject_import import SubjectImportError, import_subject_tx
from app.routers.common import (
    cleanup_orphan_sources,
    dump_json,
    ensure_subject_exists,
    get_db_path,
    load_json,
)
from app.schemas import (
    MasteryMilestoneDef,
    StudyCadence,
    SubjectCreate,
    SubjectGoal,
    SubjectImportRequest,
    SubjectResponse,
    SubjectStats,
    SubjectUpdate,
)

router = APIRouter(prefix="/api/subjects", tags=["subjects"])


def _compute_stats_map(
    con: sqlite3.Connection,
    now_iso: str,
    subject_id: str | None = None,
) -> dict[str, SubjectStats]:
    where = "WHERE subject_id = ?" if subject_id is not None else ""
    where_and = "WHERE subject_id = ? AND" if subject_id is not None else "WHERE"
    params: tuple[object, ...] = (subject_id,) if subject_id is not None else ()

    topic_counts = {
        r["subject_id"]: int(r["cnt"])
        for r in con.execute(
            f"SELECT subject_id, COUNT(*) AS cnt FROM topics {where} GROUP BY subject_id",
            params,
        ).fetchall()
    }
    subtopic_counts = {
        r["subject_id"]: int(r["cnt"])
        for r in con.execute(
            f"SELECT subject_id, COUNT(*) AS cnt FROM subtopics {where} GROUP BY subject_id",
            params,
        ).fetchall()
    }
    notes_counts = {
        r["subject_id"]: int(r["cnt"])
        for r in con.execute(
            f"SELECT subject_id, COUNT(*) AS cnt FROM notes {where} GROUP BY subject_id",
            params,
        ).fetchall()
    }
    due_counts = {
        r["subject_id"]: int(r["cnt"])
        for r in con.execute(
            f"""
            SELECT subject_id, COUNT(*) AS cnt FROM flashcards
            {where_and} archived = 0 AND (due_at IS NULL OR due_at <= ?)
            GROUP BY subject_id
            """,
            (*params, now_iso),
        ).fetchall()
    }
    avg_mastery = {
        r["subject_id"]: round(float(r["avg_m"]), 4)
        for r in con.execute(
            f"""
            SELECT subject_id, AVG(mastery) AS avg_m FROM progress_subtopics
            {where_and} archived = 0
            GROUP BY subject_id
            """,
            params,
        ).fetchall()
        if r["avg_m"] is not None
    }
    non_empty_session = session_is_non_empty_sql("sessions")
    active_subjects = {
        r["subject_id"]
        for r in con.execute(
            f"SELECT DISTINCT subject_id FROM sessions {where_and} status = 'active' AND {non_empty_session}",
            params,
        ).fetchall()
    }

    latest_by_subject: dict[str, str] = {}
    for table, col in (
        ("sessions", "updated_at"),
        ("notes", "updated_at"),
        ("flashcards", "last_reviewed_at"),
        ("assessment_evidence", "timestamp"),
    ):
        extra_where = (
            f"{where_and} {non_empty_session}" if table == "sessions" else where
        )
        for r in con.execute(
            f"SELECT subject_id, MAX({col}) AS max_ts FROM {table} {extra_where} GROUP BY subject_id",
            params,
        ).fetchall():
            ts = r["max_ts"]
            if ts:
                sid = r["subject_id"]
                if sid not in latest_by_subject or ts > latest_by_subject[sid]:
                    latest_by_subject[sid] = ts

    all_ids = (
        {subject_id}
        if subject_id is not None
        else set(topic_counts)
        | set(subtopic_counts)
        | set(notes_counts)
        | set(due_counts)
        | set(avg_mastery)
        | set(active_subjects)
        | set(latest_by_subject)
    )
    return {
        sid: SubjectStats(
            topic_count=topic_counts.get(sid, 0),
            subtopic_count=subtopic_counts.get(sid, 0),
            notes_count=notes_counts.get(sid, 0),
            due_flashcard_count=due_counts.get(sid, 0),
            average_mastery=avg_mastery.get(sid, 0.0),
            has_active_session=sid in active_subjects,
            latest_activity_at=latest_by_subject.get(sid),
        )
        for sid in all_ids
    }


def _build_subject_response(row: sqlite3.Row, stats: SubjectStats) -> SubjectResponse:
    raw_goal = load_json(row["goal_json"], {})
    raw_cadence = load_json(row["cadence_json"], {})
    raw_milestones = load_json(row["milestones_json"], [])
    return SubjectResponse(
        id=row["id"],
        title=row["title"],
        description=row["description"],
        order_index=row["order_index"],
        goal=SubjectGoal.model_validate(raw_goal if isinstance(raw_goal, dict) else {}),
        cadence=StudyCadence.model_validate(raw_cadence if isinstance(raw_cadence, dict) else {}),
        milestones=[
            MasteryMilestoneDef.model_validate(item)
            for item in (raw_milestones if isinstance(raw_milestones, list) else [])
        ],
        stats=stats,
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _row_to_subject(con: sqlite3.Connection, row: sqlite3.Row, now_iso: str) -> SubjectResponse:
    stats = _compute_stats_map(con, now_iso, subject_id=row["id"]).get(row["id"], SubjectStats())
    return _build_subject_response(row, stats)


@router.get("", response_model=list[SubjectResponse])
def list_subjects(db_path: Path = Depends(get_db_path)) -> list[SubjectResponse]:
    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        rows = con.execute(
            "SELECT * FROM subjects ORDER BY order_index ASC, title ASC, id ASC"
        ).fetchall()
        stats_map = _compute_stats_map(con, now_iso)
        return [
            _build_subject_response(row, stats_map.get(row["id"], SubjectStats()))
            for row in rows
        ]


@router.post("", response_model=SubjectResponse, status_code=status.HTTP_201_CREATED)
def create_subject(
    payload: SubjectCreate,
    db_path: Path = Depends(get_db_path),
) -> SubjectResponse:
    now_iso = utc_now_iso()
    try:
        with closing(connect_db(db_path)) as con:
            with con:
                con.execute(
                    """
                    INSERT INTO subjects (
                        id, title, description, order_index,
                        goal_json, cadence_json, milestones_json,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        payload.id,
                        payload.title,
                        payload.description,
                        payload.order_index,
                        dump_json(payload.goal.model_dump()),
                        dump_json(payload.cadence.model_dump()),
                        dump_json([m.model_dump() for m in payload.milestones]),
                        now_iso,
                        now_iso,
                    ),
                )
                con.execute(
                    "INSERT INTO glossaries (subject_id, schema_version, updated_at) VALUES (?, 1, ?)",
                    (payload.id, now_iso),
                )
                row = ensure_subject_exists(con, payload.id)
                return _row_to_subject(con, row, now_iso)
    except sqlite3.IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Subject '{payload.id}' already exists",
        ) from exc


@router.post("/import", response_model=SubjectResponse, status_code=status.HTTP_201_CREATED)
def import_subject(
    payload: SubjectImportRequest,
    db_path: Path = Depends(get_db_path),
) -> SubjectResponse:
    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        try:
            with con:
                subject_id = import_subject_tx(con, payload, now_iso=now_iso)
                row = ensure_subject_exists(con, subject_id)
                return _row_to_subject(con, row, now_iso)
        except SubjectImportError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.get("/{subject_id}", response_model=SubjectResponse)
def get_subject(subject_id: str, db_path: Path = Depends(get_db_path)) -> SubjectResponse:
    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        row = ensure_subject_exists(con, subject_id)
        return _row_to_subject(con, row, now_iso)


@router.patch("/{subject_id}", response_model=SubjectResponse)
def update_subject(
    subject_id: str,
    payload: SubjectUpdate,
    db_path: Path = Depends(get_db_path),
) -> SubjectResponse:
    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            row = ensure_subject_exists(con, subject_id)
            updates = payload.model_dump(exclude_unset=True)
            title = updates.get("title", row["title"])
            description = updates.get("description", row["description"])
            order_index = updates.get("order_index", row["order_index"])
            goal_json = (
                dump_json(payload.goal.model_dump())
                if payload.goal is not None
                else row["goal_json"]
            )
            cadence_json = (
                dump_json(payload.cadence.model_dump())
                if payload.cadence is not None
                else row["cadence_json"]
            )
            milestones_json = (
                dump_json([m.model_dump() for m in payload.milestones])
                if payload.milestones is not None
                else row["milestones_json"]
            )
            con.execute(
                """
                UPDATE subjects
                SET title = ?, description = ?, order_index = ?,
                    goal_json = ?, cadence_json = ?, milestones_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    title,
                    description,
                    order_index,
                    goal_json,
                    cadence_json,
                    milestones_json,
                    now_iso,
                    subject_id,
                ),
            )
            updated = ensure_subject_exists(con, subject_id)
            return _row_to_subject(con, updated, now_iso)


@router.delete("/{subject_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_subject(subject_id: str, db_path: Path = Depends(get_db_path)) -> Response:
    with closing(connect_db(db_path)) as con:
        with con:
            ensure_subject_exists(con, subject_id)
            con.execute("DELETE FROM subjects WHERE id = ?", (subject_id,))
            cleanup_orphan_sources(con)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
