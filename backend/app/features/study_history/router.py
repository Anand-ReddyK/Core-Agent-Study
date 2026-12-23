"""REST endpoint for the durable study session timeline."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.db import connect_db
from app.errors import ApiProblem
from app.features.study_history.timeline import list_session_timeline
from app.routers.common import get_db_path

router = APIRouter(prefix="/api/sessions", tags=["study-history"])


class StudyTimelineEventResponse(BaseModel):
    id: str
    session_id: str
    subject_id: str
    position: int
    kind: str
    status: str = ""
    subtopic_id: str | None = None
    subtopic_title: str = ""
    artifact_id: str | None = None
    title: str = ""
    proposed_score: float | None = None
    recorded_score: float | None = None
    mastery: float | None = None
    rationale: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: str
    updated_at: str


class StudyTimelineResponse(BaseModel):
    session_id: str
    events: list[StudyTimelineEventResponse] = Field(default_factory=list)


@router.get("/{session_id}/timeline", response_model=StudyTimelineResponse)
def get_session_timeline(
    session_id: str,
    db_path: Path = Depends(get_db_path),
) -> StudyTimelineResponse:
    with closing(connect_db(db_path)) as con:
        exists = con.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone()
    if exists is None:
        raise ApiProblem(404, "SESSION_NOT_FOUND", f"Session '{session_id}' not found")
    events = list_session_timeline(db_path, session_id)
    if events is None:
        raise ApiProblem(404, "SESSION_NOT_FOUND", f"Session '{session_id}' not found")
    return StudyTimelineResponse(
        session_id=session_id,
        events=[StudyTimelineEventResponse(**event) for event in events],
    )
