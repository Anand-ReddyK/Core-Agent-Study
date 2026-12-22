"""REST endpoints for Topic Context, Teaching Anchors, and Session Summaries."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
import sqlite3
from typing import Any
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field

from app.db import connect_db, utc_now_iso
from app.domain.topic_context import load_topic_context
from app.errors import ApiProblem
from app.routers.common import (
    ensure_subject_exists,
    ensure_subtopic_in_subject,
    get_db_path,
    make_model_resolver,
)
from app.runtime.session_summary import generate_and_save_session_summary, row_to_session_summary

router = APIRouter(tags=["continuity"])


class TeachingAnchorCreate(BaseModel):
    subtopic_id: str = Field(min_length=1)
    session_id: str | None = None
    title: str = Field(min_length=1)
    scenario: str = ""
    explanation_hook: str = ""
    mental_model: str = ""


class TeachingAnchorUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1)
    scenario: str | None = None
    explanation_hook: str | None = None
    mental_model: str | None = None


class SessionSummaryGenerateRequest(BaseModel):
    force: bool | None = None
    provider_id: str | None = None
    model_id: str | None = None


def _row_to_anchor(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "subject_id": str(row["subject_id"]),
        "subtopic_id": str(row["subtopic_id"]),
        "session_id": str(row["session_id"]) if row["session_id"] is not None else None,
        "title": str(row["title"]),
        "scenario": str(row["scenario"] or ""),
        "explanation_hook": str(row["explanation_hook"] or ""),
        "mental_model": str(row["mental_model"] or ""),
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
    }


@router.get("/api/subjects/{subject_id}/subtopics/{subtopic_id}/context")
def get_topic_context(
    subject_id: str,
    subtopic_id: str,
    summary_limit: int = Query(default=5, ge=0, le=50),
    include_prerequisites: bool = Query(default=True),
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    with closing(connect_db(db_path)) as con:
        ctx = load_topic_context(
            con,
            subject_id,
            subtopic_id,
            include_prerequisites=include_prerequisites,
            summary_limit=summary_limit,
        )
        return ctx.to_dict()


@router.get("/api/subjects/{subject_id}/teaching-anchors")
def list_teaching_anchors(
    subject_id: str,
    subtopic_id: str | None = Query(default=None),
    db_path: Path = Depends(get_db_path),
) -> list[dict[str, Any]]:
    with closing(connect_db(db_path)) as con:
        ensure_subject_exists(con, subject_id)
        if subtopic_id is not None:
            rows = con.execute(
                """
                SELECT * FROM teaching_anchors
                WHERE subject_id = ? AND subtopic_id = ?
                ORDER BY created_at ASC, id ASC
                """,
                (subject_id, subtopic_id),
            ).fetchall()
        else:
            rows = con.execute(
                """
                SELECT * FROM teaching_anchors
                WHERE subject_id = ?
                ORDER BY created_at ASC, id ASC
                """,
                (subject_id,),
            ).fetchall()
        return [_row_to_anchor(r) for r in rows]


@router.post("/api/subjects/{subject_id}/teaching-anchors", status_code=status.HTTP_201_CREATED)
def create_teaching_anchor(
    subject_id: str,
    payload: TeachingAnchorCreate,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    now_iso = utc_now_iso()
    anchor_id = f"anc-{uuid.uuid4().hex[:12]}"
    with closing(connect_db(db_path)) as con:
        with con:
            ensure_subject_exists(con, subject_id)
            ensure_subtopic_in_subject(con, subject_id, payload.subtopic_id, status_code=400)
            if payload.session_id is not None:
                sess = con.execute(
                    "SELECT id FROM sessions WHERE id = ? AND subject_id = ?",
                    (payload.session_id, subject_id),
                ).fetchone()
                if sess is None:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Session '{payload.session_id}' not found in subject '{subject_id}'",
                    )
            con.execute(
                """
                INSERT INTO teaching_anchors (
                    id, subject_id, subtopic_id, session_id,
                    title, scenario, explanation_hook, mental_model,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    anchor_id,
                    subject_id,
                    payload.subtopic_id,
                    payload.session_id,
                    payload.title.strip(),
                    payload.scenario,
                    payload.explanation_hook,
                    payload.mental_model,
                    now_iso,
                    now_iso,
                ),
            )
            row = con.execute("SELECT * FROM teaching_anchors WHERE id = ?", (anchor_id,)).fetchone()
            return _row_to_anchor(row)


@router.patch("/api/subjects/{subject_id}/teaching-anchors/{anchor_id}")
def update_teaching_anchor(
    subject_id: str,
    anchor_id: str,
    payload: TeachingAnchorUpdate,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    now_iso = utc_now_iso()
    updates = payload.model_dump(exclude_unset=True)
    with closing(connect_db(db_path)) as con:
        with con:
            ensure_subject_exists(con, subject_id)
            row = con.execute(
                "SELECT * FROM teaching_anchors WHERE id = ? AND subject_id = ?",
                (anchor_id, subject_id),
            ).fetchone()
            if row is None:
                raise ApiProblem(
                    404,
                    "TEACHING_ANCHOR_NOT_FOUND",
                    f"Teaching anchor '{anchor_id}' not found in subject '{subject_id}'.",
                )
            next_title = (
                str(updates["title"]).strip()
                if "title" in updates and updates["title"] is not None
                else str(row["title"])
            )
            if not next_title:
                raise HTTPException(status_code=422, detail="Teaching anchor title cannot be empty.")
            con.execute(
                """
                UPDATE teaching_anchors
                SET title = ?, scenario = ?, explanation_hook = ?, mental_model = ?, updated_at = ?
                WHERE id = ? AND subject_id = ?
                """,
                (
                    next_title,
                    updates["scenario"] if "scenario" in updates and updates["scenario"] is not None else row["scenario"],
                    (
                        updates["explanation_hook"]
                        if "explanation_hook" in updates and updates["explanation_hook"] is not None
                        else row["explanation_hook"]
                    ),
                    (
                        updates["mental_model"]
                        if "mental_model" in updates and updates["mental_model"] is not None
                        else row["mental_model"]
                    ),
                    now_iso,
                    anchor_id,
                    subject_id,
                ),
            )
            updated = con.execute("SELECT * FROM teaching_anchors WHERE id = ?", (anchor_id,)).fetchone()
            return _row_to_anchor(updated)


@router.delete("/api/subjects/{subject_id}/teaching-anchors/{anchor_id}")
def delete_teaching_anchor(
    subject_id: str,
    anchor_id: str,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    with closing(connect_db(db_path)) as con:
        with con:
            ensure_subject_exists(con, subject_id)
            cur = con.execute(
                "DELETE FROM teaching_anchors WHERE id = ? AND subject_id = ?",
                (anchor_id, subject_id),
            )
            if cur.rowcount == 0:
                raise ApiProblem(
                    404,
                    "TEACHING_ANCHOR_NOT_FOUND",
                    f"Teaching anchor '{anchor_id}' not found in subject '{subject_id}'.",
                )
    return {"deleted": True, "id": anchor_id}


@router.get("/api/subjects/{subject_id}/session-summaries")
def list_session_summaries(
    subject_id: str,
    subtopic_id: str | None = Query(default=None),
    session_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    db_path: Path = Depends(get_db_path),
) -> list[dict[str, Any]]:
    with closing(connect_db(db_path)) as con:
        ensure_subject_exists(con, subject_id)
        clauses = ["subject_id = ?"]
        params: list[object] = [subject_id]
        if subtopic_id is not None:
            clauses.append("subtopic_id = ?")
            params.append(subtopic_id)
        if session_id is not None:
            clauses.append("session_id = ?")
            params.append(session_id)
        params.append(limit)
        rows = con.execute(
            f"""
            SELECT * FROM session_summaries
            WHERE {' AND '.join(clauses)}
            ORDER BY created_at DESC, id DESC
            LIMIT ?
            """,
            params,
        ).fetchall()
        return [row_to_session_summary(r) for r in rows]


@router.get("/api/sessions/{session_id}/summary")
def get_session_summary(
    session_id: str,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    with closing(connect_db(db_path)) as con:
        session = con.execute("SELECT id FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if session is None:
            raise ApiProblem(404, "SESSION_NOT_FOUND", f"Session '{session_id}' not found")
        row = con.execute(
            """
            SELECT * FROM session_summaries
            WHERE session_id = ?
            ORDER BY created_at DESC, id DESC
            LIMIT 1
            """,
            (session_id,),
        ).fetchone()
        if row is None:
            raise ApiProblem(
                404,
                "SUMMARY_NOT_FOUND",
                f"No summary found for session '{session_id}'.",
            )
        return row_to_session_summary(row)


@router.post("/api/sessions/{session_id}/summary")
async def generate_session_summary(
    session_id: str,
    request: Request,
    force_query: bool | None = Query(default=None, alias="force"),
    payload: SessionSummaryGenerateRequest | None = None,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    effective_force = True
    if payload is not None and payload.force is not None:
        effective_force = payload.force
    elif force_query is not None:
        effective_force = force_query

    summary = await generate_and_save_session_summary(
        db_path,
        session_id,
        model_resolver=make_model_resolver(request, db_path),
        provider_id=payload.provider_id if payload is not None else None,
        model_id=payload.model_id if payload is not None else None,
        force=effective_force,
    )
    if summary is None:
        raise ApiProblem(
            409,
            "SUMMARY_UNAVAILABLE",
            f"Cannot generate a summary for session '{session_id}' (unsupported mode or no turns).",
        )
    return summary
