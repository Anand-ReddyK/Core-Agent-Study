"""REST endpoints for assessment evidence and Subject mastery milestones."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from app.db import connect_db
from app.domain.evidence import (
    get_subject_milestone_progress,
    list_subject_evidence,
    record_assessment_evidence,
)
from app.routers.common import ensure_subject_exists, get_db_path

router = APIRouter(prefix="/api/subjects/{subject_id}", tags=["evidence"])


class AssessmentEvidenceCreate(BaseModel):
    subtopic_id: str = Field(min_length=1)
    score: float
    context: str = "interview"
    kind: str = "application"
    independence: str = "independent"
    unseen_scenario: bool | None = True
    follow_up: str = "handled"
    hints: int = 0
    concept: str | None = None
    concepts: list[str] | None = None
    answer_summary: str = ""
    session_id: str | None = None
    teaching_session_id: str | None = None
    teaching_timestamp: str | None = None
    timestamp: str | None = None


@router.get("/evidence")
def get_subject_evidence(
    subject_id: str,
    subtopic_id: str | None = Query(default=None),
    db_path: Path = Depends(get_db_path),
) -> list[dict[str, Any]]:
    with closing(connect_db(db_path)) as con:
        ensure_subject_exists(con, subject_id)
        return list_subject_evidence(con, subject_id, subtopic_id=subtopic_id)


@router.get("/milestones")
def get_subject_milestones(
    subject_id: str,
    db_path: Path = Depends(get_db_path),
) -> list[dict[str, Any]]:
    with closing(connect_db(db_path)) as con:
        ensure_subject_exists(con, subject_id)
        return get_subject_milestone_progress(con, subject_id)


@router.post("/evidence", status_code=status.HTTP_201_CREATED)
def create_subject_evidence(
    subject_id: str,
    payload: AssessmentEvidenceCreate,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    with closing(connect_db(db_path)) as con:
        ensure_subject_exists(con, subject_id)
        try:
            return record_assessment_evidence(
                con,
                subject_id=subject_id,
                subtopic_id=payload.subtopic_id,
                score=payload.score,
                context=payload.context,
                kind=payload.kind,
                independence=payload.independence,
                unseen_scenario=payload.unseen_scenario,
                follow_up=payload.follow_up,
                hints=payload.hints,
                concept=payload.concept,
                concepts=payload.concepts,
                answer_summary=payload.answer_summary,
                session_id=payload.session_id,
                teaching_session_id=payload.teaching_session_id,
                teaching_timestamp=payload.teaching_timestamp,
                timestamp=payload.timestamp,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
