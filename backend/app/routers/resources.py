"""REST endpoints for Subject-scoped Resources, Resource Gaps, and verified reads."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status

from app.db import connect_db, utc_now_iso
from app.domain import resources as resource_domain
from app.domain.resource_reads import resource_read_fields
from app.domain.resources import ResourceDomainError
from app.routers.common import (
    ensure_subject_exists,
    get_allowed_doc_roots,
    get_db_path,
)
from app.schemas import (
    ResourceCreate,
    ResourceGapCreate,
    ResourceGapResponse,
    ResourceGapUpdate,
    ResourceResponse,
    ResourceUpdate,
)

router = APIRouter(prefix="/api/subjects/{subject_id}/resources", tags=["resources"])
gaps_router = APIRouter(prefix="/api/subjects/{subject_id}/resource-gaps", tags=["resource-gaps"])


def _domain_error_to_http(exc: ResourceDomainError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.detail)


def _row_to_resource(
    row: sqlite3.Row,
    source_row: sqlite3.Row | None = None,
) -> ResourceResponse:
    excerpt, fetched_at, checksum = resource_read_fields(row, source_row)
    return ResourceResponse(
        id=row["id"],
        subject_id=row["subject_id"],
        source_id=row["source_id"],
        kind=row["kind"],
        annotation=row["annotation"],
        when_to_use=row["when_to_use"],
        community_opt_out_note=row["community_opt_out_note"],
        read_excerpt=excerpt,
        read_excerpt_fetched_at=fetched_at,
        read_excerpt_checksum=checksum,
        order_index=int(row["order_index"]),
        archived=bool(row["archived"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _resource_response(con: sqlite3.Connection, row: sqlite3.Row) -> ResourceResponse:
    source_row = con.execute(
        "SELECT * FROM sources WHERE id = ?", (row["source_id"],)
    ).fetchone()
    return _row_to_resource(row, source_row)


def _row_to_gap(row: sqlite3.Row) -> ResourceGapResponse:
    return ResourceGapResponse(
        id=row["id"],
        subject_id=row["subject_id"],
        title=row["title"],
        description=row["description"],
        status=row["status"],
        resolving_resource_id=row["resolving_resource_id"],
        order_index=int(row["order_index"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


@router.get("", response_model=list[ResourceResponse])
def list_resources(
    subject_id: str,
    include_archived: bool = Query(default=False),
    db_path: Path = Depends(get_db_path),
) -> list[ResourceResponse]:
    with closing(connect_db(db_path)) as con:
        ensure_subject_exists(con, subject_id)
        pairs = resource_domain.list_resources(
            con, subject_id, include_archived=include_archived
        )
        return [_row_to_resource(row, source) for row, source in pairs]


@router.get("/{resource_id}", response_model=ResourceResponse)
def get_resource(
    subject_id: str,
    resource_id: str,
    db_path: Path = Depends(get_db_path),
) -> ResourceResponse:
    with closing(connect_db(db_path)) as con:
        ensure_subject_exists(con, subject_id)
        try:
            row, source = resource_domain.get_resource(con, subject_id, resource_id)
        except ResourceDomainError as exc:
            raise _domain_error_to_http(exc) from exc
        return _row_to_resource(row, source)


@router.post("", response_model=ResourceResponse, status_code=status.HTTP_201_CREATED)
def create_resource(
    subject_id: str,
    payload: ResourceCreate,
    db_path: Path = Depends(get_db_path),
) -> ResourceResponse:
    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        try:
            with con:
                ensure_subject_exists(con, subject_id)
                row = resource_domain.create_resource(
                    con,
                    subject_id,
                    source_id=payload.source_id,
                    kind=payload.kind,
                    annotation=payload.annotation,
                    when_to_use=payload.when_to_use,
                    community_opt_out_note=payload.community_opt_out_note,
                    order_index=payload.order_index,
                    archived=payload.archived,
                    now_iso=now_iso,
                )
                return _resource_response(con, row)
        except ResourceDomainError as exc:
            raise _domain_error_to_http(exc) from exc


@router.patch("/{resource_id}", response_model=ResourceResponse)
def update_resource(
    subject_id: str,
    resource_id: str,
    payload: ResourceUpdate,
    db_path: Path = Depends(get_db_path),
) -> ResourceResponse:
    now_iso = utc_now_iso()
    updates = payload.model_dump(exclude_unset=True)
    with closing(connect_db(db_path)) as con:
        try:
            with con:
                ensure_subject_exists(con, subject_id)
                row = resource_domain.update_resource(
                    con,
                    subject_id,
                    resource_id,
                    updates,
                    now_iso=now_iso,
                )
                return _resource_response(con, row)
        except ResourceDomainError as exc:
            raise _domain_error_to_http(exc) from exc


@router.delete("/{resource_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_resource(
    subject_id: str,
    resource_id: str,
    db_path: Path = Depends(get_db_path),
) -> Response:
    with closing(connect_db(db_path)) as con:
        try:
            with con:
                ensure_subject_exists(con, subject_id)
                resource_domain.delete_resource(con, subject_id, resource_id)
        except ResourceDomainError as exc:
            raise _domain_error_to_http(exc) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{resource_id}/read", response_model=ResourceResponse)
async def read_resource(
    subject_id: str,
    resource_id: str,
    request: Request,
    db_path: Path = Depends(get_db_path),
) -> ResourceResponse:
    try:
        row, source = await resource_domain.read_resource(
            db_path,
            subject_id,
            resource_id,
            http_transport=getattr(request.app.state, "http_transport", None),
            allowed_roots=get_allowed_doc_roots(request) or None,
        )
    except ResourceDomainError as exc:
        raise _domain_error_to_http(exc) from exc
    return _row_to_resource(row, source)


@gaps_router.get("", response_model=list[ResourceGapResponse])
def list_resource_gaps(
    subject_id: str,
    db_path: Path = Depends(get_db_path),
) -> list[ResourceGapResponse]:
    with closing(connect_db(db_path)) as con:
        ensure_subject_exists(con, subject_id)
        return [_row_to_gap(row) for row in resource_domain.list_gaps(con, subject_id)]


@gaps_router.get("/{gap_id}", response_model=ResourceGapResponse)
def get_resource_gap(
    subject_id: str,
    gap_id: str,
    db_path: Path = Depends(get_db_path),
) -> ResourceGapResponse:
    with closing(connect_db(db_path)) as con:
        ensure_subject_exists(con, subject_id)
        try:
            row = resource_domain.fetch_gap(con, subject_id, gap_id)
        except ResourceDomainError as exc:
            raise _domain_error_to_http(exc) from exc
        return _row_to_gap(row)


@gaps_router.post("", response_model=ResourceGapResponse, status_code=status.HTTP_201_CREATED)
def create_resource_gap(
    subject_id: str,
    payload: ResourceGapCreate,
    db_path: Path = Depends(get_db_path),
) -> ResourceGapResponse:
    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        try:
            with con:
                ensure_subject_exists(con, subject_id)
                row = resource_domain.create_gap(
                    con,
                    subject_id,
                    title=payload.title,
                    description=payload.description,
                    status=payload.status,
                    resolving_resource_id=payload.resolving_resource_id,
                    order_index=payload.order_index,
                    now_iso=now_iso,
                )
                return _row_to_gap(row)
        except ResourceDomainError as exc:
            raise _domain_error_to_http(exc) from exc


@gaps_router.patch("/{gap_id}", response_model=ResourceGapResponse)
def update_resource_gap(
    subject_id: str,
    gap_id: str,
    payload: ResourceGapUpdate,
    db_path: Path = Depends(get_db_path),
) -> ResourceGapResponse:
    now_iso = utc_now_iso()
    updates = payload.model_dump(exclude_unset=True)
    with closing(connect_db(db_path)) as con:
        try:
            with con:
                ensure_subject_exists(con, subject_id)
                row = resource_domain.update_gap(
                    con,
                    subject_id,
                    gap_id,
                    updates,
                    now_iso=now_iso,
                )
                return _row_to_gap(row)
        except ResourceDomainError as exc:
            raise _domain_error_to_http(exc) from exc


@gaps_router.delete("/{gap_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_resource_gap(
    subject_id: str,
    gap_id: str,
    db_path: Path = Depends(get_db_path),
) -> Response:
    with closing(connect_db(db_path)) as con:
        try:
            with con:
                ensure_subject_exists(con, subject_id)
                resource_domain.delete_gap(con, subject_id, gap_id)
        except ResourceDomainError as exc:
            raise _domain_error_to_http(exc) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)
