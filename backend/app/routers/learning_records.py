"""Read-only REST endpoints for Subject-scoped Learning Records."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

from fastapi import APIRouter, Depends, Query

from app.db import connect_db
from app.domain.learning_records import (
    LearningRecordError,
    get_learning_record_detail,
    list_learning_records,
)
from app.errors import ApiProblem
from app.routers.common import get_db_path
from app.schemas import LearningRecordDetailResponse, LearningRecordResponse

router = APIRouter(
    prefix="/api/subjects/{subject_id}/learning-records",
    tags=["learning-records"],
)


def _error_to_problem(exc: LearningRecordError) -> ApiProblem:
    status_code = 404 if exc.code in ("SUBJECT_NOT_FOUND", "LEARNING_RECORD_NOT_FOUND") else 400
    return ApiProblem(status_code, exc.code, exc.message, field=exc.field)


@router.get("", response_model=list[LearningRecordResponse])
def list_learning_records_endpoint(
    subject_id: str,
    subtopic_id: str | None = Query(default=None),
    outcome_id: str | None = Query(default=None),
    db_path: Path = Depends(get_db_path),
) -> list[dict[str, object]]:
    with closing(connect_db(db_path)) as con:
        try:
            return list_learning_records(
                con, subject_id, subtopic_id=subtopic_id, outcome_id=outcome_id
            )
        except LearningRecordError as exc:
            raise _error_to_problem(exc) from exc


@router.get("/{record_id}", response_model=LearningRecordDetailResponse)
def get_learning_record_endpoint(
    subject_id: str,
    record_id: str,
    db_path: Path = Depends(get_db_path),
) -> dict[str, object]:
    with closing(connect_db(db_path)) as con:
        try:
            return get_learning_record_detail(con, subject_id, record_id)
        except LearningRecordError as exc:
            raise _error_to_problem(exc) from exc
