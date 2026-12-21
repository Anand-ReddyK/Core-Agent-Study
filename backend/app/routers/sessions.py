"""REST endpoints for deterministic study session lifecycle management."""

from contextlib import closing
from pathlib import Path
import sqlite3
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.db import connect_db, utc_now_iso
from app.routers.common import dump_json, ensure_subject_exists, get_db_path, load_json
from app.schemas import SessionCreate, SessionResponse, SessionStatus, SessionUpdate

router = APIRouter(prefix="/api/sessions", tags=["sessions"])


def _row_to_session(row: sqlite3.Row) -> SessionResponse:
    return SessionResponse(
        id=row["id"],
        subject_id=row["subject_id"],
        mode=row["mode"],
        targets=load_json(row["targets_json"], []),
        status=row["status"],
        provider_id=row["provider_id"],
        model_id=row["model_id"],
        thread_id=row["thread_id"],
        started_at=row["started_at"],
        ended_at=row["ended_at"],
        closed_at=row["closed_at"],
        active_seconds=float(row["active_seconds"]),
        wall_seconds=float(row["wall_seconds"]),
        summary=row["summary"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _transition(
    db_path: Path,
    session_id: str,
    *,
    allowed_from: set[str],
    target_status: str,
    close: bool = False,
) -> SessionResponse:
    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            row = con.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found")
            current = str(row["status"])
            if current not in allowed_from:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Cannot transition session '{session_id}' from '{current}' to '{target_status}'",
                )
            if close:
                con.execute(
                    """
                    UPDATE sessions
                    SET status = ?, ended_at = COALESCE(ended_at, ?), closed_at = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (target_status, now_iso, now_iso, now_iso, session_id),
                )
            else:
                con.execute(
                    "UPDATE sessions SET status = ?, updated_at = ? WHERE id = ?",
                    (target_status, now_iso, session_id),
                )
            updated = con.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
            return _row_to_session(updated)


@router.get("", response_model=list[SessionResponse])
def list_sessions(
    subject_id: str | None = Query(default=None),
    session_status: SessionStatus | None = Query(default=None, alias="status"),
    db_path: Path = Depends(get_db_path),
) -> list[SessionResponse]:
    clauses: list[str] = []
    params: list[object] = []
    if subject_id is not None:
        clauses.append("subject_id = ?")
        params.append(subject_id)
    if session_status is not None:
        clauses.append("status = ?")
        params.append(session_status)
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with closing(connect_db(db_path)) as con:
        rows = con.execute(
            f"SELECT * FROM sessions {where_sql} ORDER BY started_at DESC, id DESC",
            params,
        ).fetchall()
        return [_row_to_session(row) for row in rows]


@router.post("", response_model=SessionResponse, status_code=status.HTTP_201_CREATED)
def create_session(payload: SessionCreate, db_path: Path = Depends(get_db_path)) -> SessionResponse:
    now_iso = utc_now_iso()
    session_id = payload.id or f"sess-{uuid.uuid4().hex[:12]}"
    try:
        with closing(connect_db(db_path)) as con:
            with con:
                ensure_subject_exists(con, payload.subject_id)
                con.execute(
                    """
                    INSERT INTO sessions (
                        id, subject_id, mode, targets_json, status,
                        provider_id, model_id, thread_id,
                        started_at, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, 'active', ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        session_id,
                        payload.subject_id,
                        payload.mode,
                        dump_json(payload.targets),
                        payload.provider_id,
                        payload.model_id,
                        session_id,
                        now_iso,
                        now_iso,
                        now_iso,
                    ),
                )
                row = con.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
                return _row_to_session(row)
    except sqlite3.IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Session '{session_id}' already exists",
        ) from exc


@router.get("/{session_id}", response_model=SessionResponse)
def get_session(session_id: str, db_path: Path = Depends(get_db_path)) -> SessionResponse:
    with closing(connect_db(db_path)) as con:
        row = con.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found")
        return _row_to_session(row)


@router.patch("/{session_id}", response_model=SessionResponse)
def update_session(
    session_id: str,
    payload: SessionUpdate,
    db_path: Path = Depends(get_db_path),
) -> SessionResponse:
    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            row = con.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found")
            updates = payload.model_dump(exclude_unset=True)
            con.execute(
                """
                UPDATE sessions
                SET mode = ?, targets_json = ?, summary = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    updates.get("mode", row["mode"]),
                    dump_json(updates["targets"]) if "targets" in updates and payload.targets is not None else row["targets_json"],
                    updates["summary"] if "summary" in updates else row["summary"],
                    now_iso,
                    session_id,
                ),
            )
            updated = con.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
            return _row_to_session(updated)


@router.post("/{session_id}/pause", response_model=SessionResponse)
def pause_session(session_id: str, db_path: Path = Depends(get_db_path)) -> SessionResponse:
    return _transition(db_path, session_id, allowed_from={"active"}, target_status="paused")


@router.post("/{session_id}/resume", response_model=SessionResponse)
def resume_session(session_id: str, db_path: Path = Depends(get_db_path)) -> SessionResponse:
    return _transition(db_path, session_id, allowed_from={"paused"}, target_status="active")


@router.post("/{session_id}/close", response_model=SessionResponse)
def close_session(session_id: str, db_path: Path = Depends(get_db_path)) -> SessionResponse:
    return _transition(
        db_path,
        session_id,
        allowed_from={"active", "paused"},
        target_status="closed",
        close=True,
    )
