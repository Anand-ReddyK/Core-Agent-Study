"""REST endpoints for Visual Artifact CRUD and standalone lookup."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from app.db import connect_db
from app.domain.visual_artifacts import (
    create_visual_artifact,
    delete_visual_artifact,
    get_visual_artifact,
    list_visual_artifacts,
    update_visual_artifact,
)
from app.routers.common import ensure_subject_exists, get_db_path
from app.schemas import VisualArtifactCreate, VisualArtifactResponse, VisualArtifactUpdate

subject_router = APIRouter(
    prefix="/api/subjects/{subject_id}/visual-artifacts",
    tags=["visual-artifacts"],
)
global_router = APIRouter(prefix="/api/visual-artifacts", tags=["visual-artifacts"])


def _artifact_or_404(
    con,
    subject_id: str,
    artifact_id: str,
) -> dict:
    artifact = get_visual_artifact(con, artifact_id, subject_id=subject_id)
    if artifact is None:
        raise HTTPException(
            status_code=404,
            detail=f"Visual artifact '{artifact_id}' not found in subject '{subject_id}'",
        )
    return artifact


@subject_router.get("", response_model=list[VisualArtifactResponse])
def list_subject_visual_artifacts(
    subject_id: str,
    subtopic_id: str | None = Query(default=None),
    q: str | None = Query(default=None),
    query: str | None = Query(default=None),
    db_path: Path = Depends(get_db_path),
) -> list[dict]:
    with closing(connect_db(db_path)) as con:
        ensure_subject_exists(con, subject_id)
        return list_visual_artifacts(
            con,
            subject_id,
            subtopic_id=subtopic_id,
            query=q if q is not None else query,
        )


@subject_router.post(
    "",
    response_model=VisualArtifactResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_subject_visual_artifact(
    subject_id: str,
    payload: VisualArtifactCreate,
    db_path: Path = Depends(get_db_path),
) -> dict:
    with closing(connect_db(db_path)) as con:
        ensure_subject_exists(con, subject_id)
        try:
            return create_visual_artifact(
                con,
                subject_id,
                title=payload.title,
                description=payload.description,
                subtopic_id=payload.subtopic_id,
                html_content=payload.html_content,
                css_content=payload.css_content,
                js_content=payload.js_content,
                shared_css_tokens_enabled=payload.shared_css_tokens_enabled,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@subject_router.get("/{artifact_id}", response_model=VisualArtifactResponse)
def get_subject_visual_artifact(
    subject_id: str,
    artifact_id: str,
    db_path: Path = Depends(get_db_path),
) -> dict:
    with closing(connect_db(db_path)) as con:
        ensure_subject_exists(con, subject_id)
        return _artifact_or_404(con, subject_id, artifact_id)


@subject_router.patch("/{artifact_id}", response_model=VisualArtifactResponse)
def update_subject_visual_artifact(
    subject_id: str,
    artifact_id: str,
    payload: VisualArtifactUpdate,
    db_path: Path = Depends(get_db_path),
) -> dict:
    with closing(connect_db(db_path)) as con:
        ensure_subject_exists(con, subject_id)
        updates = payload.model_dump(include=payload.model_fields_set)
        try:
            updated = update_visual_artifact(con, artifact_id, subject_id, updates)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if updated is None:
            _artifact_or_404(con, subject_id, artifact_id)
        return updated  # type: ignore[return-value]


@subject_router.delete(
    "/{artifact_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_subject_visual_artifact(
    subject_id: str,
    artifact_id: str,
    db_path: Path = Depends(get_db_path),
) -> Response:
    with closing(connect_db(db_path)) as con:
        ensure_subject_exists(con, subject_id)
        if not delete_visual_artifact(con, artifact_id, subject_id):
            _artifact_or_404(con, subject_id, artifact_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@global_router.get("/{artifact_id}", response_model=VisualArtifactResponse)
def get_visual_artifact_by_id(
    artifact_id: str,
    db_path: Path = Depends(get_db_path),
) -> dict:
    with closing(connect_db(db_path)) as con:
        artifact = get_visual_artifact(con, artifact_id)
        if artifact is None:
            raise HTTPException(
                status_code=404,
                detail=f"Visual artifact '{artifact_id}' not found",
            )
        return artifact
