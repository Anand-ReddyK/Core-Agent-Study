"""REST endpoints for Subject-scoped Knowledge Packs and learn readiness checks."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, Depends, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.db import connect_db
from app.domain.knowledge_packs import (
    check_learn_readiness,
    commit_research_batch,
    get_pack_detail,
    list_subject_pack_statuses,
    list_subject_source_ids,
    list_subject_wisdom_source_ids,
    pack_preconditions,
    restore_pack_revision,
    validate_pack_draft,
)
from app.errors import ApiProblem, api_error_response
from app.routers.common import ensure_subject_exists, ensure_subtopic_in_subject, get_db_path

router = APIRouter(prefix="/api/subjects/{subject_id}", tags=["knowledge-packs"])


class RestoreRequest(BaseModel):
    expected_revision: int = Field(ge=1, strict=True)


@router.post("/knowledge-packs/{subtopic_id}/revisions/{revision}/restore")
def restore_knowledge_pack(
    subject_id: str,
    subtopic_id: str,
    revision: int,
    body: RestoreRequest,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    with closing(connect_db(db_path)) as con, con:
        con.execute("BEGIN IMMEDIATE")
        ensure_subtopic_in_subject(con, subject_id, subtopic_id, status_code=404)
        restore_pack_revision(con, subject_id, subtopic_id, revision, body.expected_revision)
        return get_pack_detail(con, subject_id, subtopic_id)


@router.get("/knowledge-packs")
def list_knowledge_packs(
    subject_id: str,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    with closing(connect_db(db_path)) as con:
        ensure_subject_exists(con, subject_id)
        items = list_subject_pack_statuses(con, subject_id)
    packed_count = sum(1 for item in items if item["has_active_pack"])
    total = len(items)
    return {
        "subject_id": subject_id,
        "total_subtopics": total,
        "packed_count": packed_count,
        "missing_count": total - packed_count,
        "items": items,
    }


@router.get("/knowledge-packs/{subtopic_id}")
def get_knowledge_pack(
    subject_id: str,
    subtopic_id: str,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    with closing(connect_db(db_path)) as con:
        ensure_subject_exists(con, subject_id)
        ensure_subtopic_in_subject(con, subject_id, subtopic_id, status_code=404)
        detail = get_pack_detail(con, subject_id, subtopic_id)
    if detail is None:
        raise ApiProblem(
            404,
            "PACK_NOT_FOUND",
            f"No Knowledge Pack found for subtopic '{subtopic_id}'.",
        )
    return detail


@router.put("/knowledge-packs/{subtopic_id}", response_model=None)
def upsert_knowledge_pack(
    subject_id: str,
    subtopic_id: str,
    body: dict[str, Any] = Body(...),
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any] | JSONResponse:
    draft = dict(body)
    body_subtopic = draft.get("subtopic_id")
    if body_subtopic is not None and str(body_subtopic).strip() != subtopic_id:
        return api_error_response(
            400,
            "PACK_VALIDATION_ERROR",
            f"Body subtopic_id '{body_subtopic}' does not match path '{subtopic_id}'.",
            field="subtopic_id",
            extra={
                "validation_errors": [
                    f"Body subtopic_id '{body_subtopic}' does not match path '{subtopic_id}'."
                ]
            },
        )
    draft["subtopic_id"] = subtopic_id
    expected_revision = draft.pop("expected_revision", None)

    candidate_sources = draft.pop("candidate_sources", None)
    if candidate_sources is None and isinstance(draft.get("sources"), list):
        source_objs = [s for s in draft["sources"] if isinstance(s, dict)]
        if source_objs:
            candidate_sources = source_objs
            draft["sources"] = [
                str(s.get("id")).strip() for s in draft["sources"] if isinstance(s, dict) and s.get("id")
            ] + [s for s in draft["sources"] if isinstance(s, str)]
    sources_to_commit = candidate_sources if isinstance(candidate_sources, list) else []

    with closing(connect_db(db_path)) as con, con:
        con.execute("BEGIN IMMEDIATE")
        ensure_subject_exists(con, subject_id)
        ensure_subtopic_in_subject(con, subject_id, subtopic_id, status_code=404)
        current = pack_preconditions(con, subject_id, [subtopic_id])[subtopic_id]
        if expected_revision is not None and (
            type(expected_revision) is not int or expected_revision != current["latest_revision"]
        ):
            raise ApiProblem(409, "STALE_PACK_REVISION", "The Knowledge Pack changed. Reload it before saving.")
        valid_source_ids = list_subject_source_ids(con, subject_id) | {
            str(s.get("id")).strip()
            for s in sources_to_commit
            if isinstance(s, dict) and s.get("id")
        }
        errors = validate_pack_draft(
            draft,
            valid_source_ids=valid_source_ids,
            wisdom_source_ids=list_subject_wisdom_source_ids(con, subject_id),
        )
        if errors:
            return api_error_response(
                400,
                "PACK_VALIDATION_ERROR",
                "Knowledge Pack draft failed validation.",
                extra={"validation_errors": errors},
            )
        commit_research_batch(
            con,
            subject_id,
            packs=[draft],
            sources=sources_to_commit,
            author=str(draft.get("author") or "agent:manual-draft"),
            reviewer_identity="user:manual-edit",
            review_note="manual edit",
        )
        detail = get_pack_detail(con, subject_id, subtopic_id)
    if detail is None:
        raise ApiProblem(
            500,
            "PACK_COMMIT_ERROR",
            f"Knowledge Pack for subtopic '{subtopic_id}' could not be loaded after commit.",
        )
    return detail


@router.get("/readiness")
def get_subject_readiness(
    subject_id: str,
    mode: str = Query(default="learn"),
    target: list[str] = Query(default=[]),
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    normalized_mode = mode.strip().lower()
    with closing(connect_db(db_path)) as con:
        ensure_subject_exists(con, subject_id)
        if normalized_mode == "learn":
            return check_learn_readiness(con, subject_id, target)
    return {
        "ready": True,
        "code": None,
        "subject_id": subject_id,
        "missing_subtopics": [],
        "sibling_unpacked": [],
    }
