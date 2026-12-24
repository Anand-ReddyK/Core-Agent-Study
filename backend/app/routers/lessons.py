"""REST endpoints for Lesson Page retrieval, manual refresh, and static HTML export."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
import re

from fastapi import APIRouter, Depends, Response

from app.db import connect_db, load_json
from app.domain.lesson_pages import (
    REASON_MANUAL_REFRESH,
    generate_and_save_lesson_page,
    get_lesson_page,
    list_lesson_pages,
    render_lesson_page_html,
)
from app.errors import ApiProblem
from app.features.study_history.timeline import record_lesson_page_event
from app.routers.common import ensure_subject_exists, get_db_path
from app.schemas import LessonPageListItemResponse, LessonPageResponse

router = APIRouter(prefix="/api/lessons", tags=["lessons"])
subject_router = APIRouter(
    prefix="/api/subjects/{subject_id}/lessons",
    tags=["lessons"],
)


def _export_filename(subtopic_id: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", subtopic_id).strip("-") or "lesson"
    return f"lesson-{safe}.html"


@subject_router.get("", response_model=list[LessonPageListItemResponse])
def list_lesson_pages_route(
    subject_id: str,
    db_path: Path = Depends(get_db_path),
) -> list[dict]:
    with closing(connect_db(db_path)) as con:
        ensure_subject_exists(con, subject_id)
        return list_lesson_pages(con, subject_id)


@router.get("/{subtopic_id}", response_model=LessonPageResponse)
def get_lesson_page_route(
    subtopic_id: str,
    db_path: Path = Depends(get_db_path),
) -> dict:
    with closing(connect_db(db_path)) as con:
        page = get_lesson_page(con, subtopic_id)
    if page is None:
        raise ApiProblem(
            404,
            "LESSON_PAGE_NOT_FOUND",
            f"No Lesson Page found for subtopic '{subtopic_id}'.",
        )
    return page


@router.post("/{subtopic_id}/refresh", response_model=LessonPageResponse)
def refresh_lesson_page_route(
    subtopic_id: str,
    db_path: Path = Depends(get_db_path),
) -> dict:
    with closing(connect_db(db_path)) as con:
        page = generate_and_save_lesson_page(
            con,
            subtopic_id,
            generated_reason=REASON_MANUAL_REFRESH,
        )
        subject_id = str(page.get("subject_id") or "")
        rows = con.execute(
            """
            SELECT id, targets_json FROM sessions
            WHERE subject_id = ? AND status IN ('active', 'paused')
            """,
            (subject_id,),
        ).fetchall()
    open_session_ids = [
        str(row["id"])
        for row in rows
        if isinstance(targets := load_json(row["targets_json"], []), list)
        and subtopic_id in {str(item) for item in targets}
    ]
    for session_id in open_session_ids:
        record_lesson_page_event(
            db_path,
            session_id=session_id,
            subject_id=subject_id,
            page=page,
        )
    return page


@router.get("/{subtopic_id}/export")
def export_lesson_page_route(
    subtopic_id: str,
    db_path: Path = Depends(get_db_path),
) -> Response:
    with closing(connect_db(db_path)) as con:
        page = get_lesson_page(con, subtopic_id)
    if page is None:
        raise ApiProblem(
            404,
            "LESSON_PAGE_NOT_FOUND",
            f"No Lesson Page found for subtopic '{subtopic_id}'.",
        )
    html = render_lesson_page_html(page)
    return Response(
        content=html,
        media_type="text/html; charset=utf-8",
        headers={
            "Content-Disposition": (
                f'attachment; filename="{_export_filename(subtopic_id)}"'
            )
        },
    )
