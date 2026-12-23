"""REST endpoints for Lesson Page retrieval, manual refresh, and static HTML export."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
import re

from fastapi import APIRouter, Depends, Response

from app.db import connect_db
from app.domain.lesson_pages import (
    REASON_MANUAL_REFRESH,
    ensure_lesson_page,
    refresh_lesson_page,
    render_lesson_page_html,
)
from app.routers.common import get_db_path
from app.schemas import LessonPageResponse

router = APIRouter(prefix="/api/lessons", tags=["lessons"])


def _export_filename(subtopic_id: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", subtopic_id).strip("-") or "lesson"
    return f"lesson-{safe}.html"


@router.get("/{subtopic_id}", response_model=LessonPageResponse)
def get_lesson_page_route(
    subtopic_id: str,
    db_path: Path = Depends(get_db_path),
) -> dict:
    with closing(connect_db(db_path)) as con:
        return ensure_lesson_page(con, subtopic_id)


@router.post("/{subtopic_id}/refresh", response_model=LessonPageResponse)
def refresh_lesson_page_route(
    subtopic_id: str,
    db_path: Path = Depends(get_db_path),
) -> dict:
    with closing(connect_db(db_path)) as con:
        return refresh_lesson_page(
            con,
            subtopic_id,
            generated_reason=REASON_MANUAL_REFRESH,
        )


@router.post("/{subtopic_id}/generate", response_model=LessonPageResponse)
def generate_lesson_page_route(
    subtopic_id: str,
    db_path: Path = Depends(get_db_path),
) -> dict:
    with closing(connect_db(db_path)) as con:
        return refresh_lesson_page(
            con,
            subtopic_id,
            generated_reason=REASON_MANUAL_REFRESH,
        )


@router.get("/{subtopic_id}/export")
def export_lesson_page_route(
    subtopic_id: str,
    db_path: Path = Depends(get_db_path),
) -> Response:
    with closing(connect_db(db_path)) as con:
        page = ensure_lesson_page(con, subtopic_id)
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
