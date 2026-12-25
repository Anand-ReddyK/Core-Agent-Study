"""REST endpoints for Subject-scoped Resources, Resource Gaps, and verified reads."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
import sqlite3
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status

from app.db import connect_db, load_json, utc_now_iso
from app.domain.resource_reads import (
    inherit_resource_provenance_tx,
    resource_read_fields,
    source_location_from_row,
    store_verified_read_tx,
)
from app.errors import ApiProblem
from app.routers.common import (
    cleanup_orphan_sources,
    ensure_subject_exists,
    get_allowed_doc_roots,
    get_db_path,
)
from app.runtime.acquisition import (
    AcquisitionError,
    _EXCERPT_CHAR_LIMIT,
    fetch_url_markdown,
    read_local_document,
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


def _ensure_source_linked(
    con: sqlite3.Connection,
    subject_id: str,
    source_id: str,
) -> sqlite3.Row:
    row = con.execute(
        """
        SELECT s.* FROM sources s
        JOIN source_subjects ss ON ss.source_id = s.id
        WHERE ss.subject_id = ? AND s.id = ?
        """,
        (subject_id, source_id),
    ).fetchone()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Source '{source_id}' is not linked to subject '{subject_id}'",
        )
    return row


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


def _source_row_for_resource(
    con: sqlite3.Connection,
    row: sqlite3.Row,
) -> sqlite3.Row | None:
    return con.execute(
        "SELECT * FROM sources WHERE id = ?", (row["source_id"],)
    ).fetchone()


def _resource_response(con: sqlite3.Connection, row: sqlite3.Row) -> ResourceResponse:
    return _row_to_resource(row, _source_row_for_resource(con, row))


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


def _fetch_resource(
    con: sqlite3.Connection,
    subject_id: str,
    resource_id: str,
    *,
    status_code: int = status.HTTP_404_NOT_FOUND,
) -> sqlite3.Row:
    row = con.execute(
        "SELECT * FROM resources WHERE id = ? AND subject_id = ?",
        (resource_id, subject_id),
    ).fetchone()
    if row is None:
        raise HTTPException(
            status_code=status_code,
            detail=f"Resource '{resource_id}' not found in subject '{subject_id}'",
        )
    return row


def _fetch_gap(
    con: sqlite3.Connection,
    subject_id: str,
    gap_id: str,
    *,
    status_code: int = status.HTTP_404_NOT_FOUND,
) -> sqlite3.Row:
    row = con.execute(
        "SELECT * FROM resource_gaps WHERE id = ? AND subject_id = ?",
        (gap_id, subject_id),
    ).fetchone()
    if row is None:
        raise HTTPException(
            status_code=status_code,
            detail=f"Resource gap '{gap_id}' not found in subject '{subject_id}'",
        )
    return row


def _ensure_gap_resolver(
    con: sqlite3.Connection,
    subject_id: str,
    resource_id: str | None,
) -> None:
    if resource_id is None:
        return
    row = con.execute(
        "SELECT id FROM resources WHERE id = ? AND subject_id = ?",
        (resource_id, subject_id),
    ).fetchone()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Resource '{resource_id}' not found in subject '{subject_id}'",
        )


def _subject_source_in_use(
    con: sqlite3.Connection,
    subject_id: str,
    source_id: str,
) -> bool:
    if con.execute(
        "SELECT 1 FROM resources WHERE subject_id = ? AND source_id = ? LIMIT 1",
        (subject_id, source_id),
    ).fetchone():
        return True
    if con.execute(
        """
        SELECT 1 FROM glossary_sources gs
        JOIN glossary_terms gt ON gt.id = gs.term_id
        WHERE gt.subject_id = ? AND gs.source_id = ?
        LIMIT 1
        """,
        (subject_id, source_id),
    ).fetchone():
        return True
    for row in con.execute(
        "SELECT source_ids_json FROM subtopics WHERE subject_id = ?",
        (subject_id,),
    ).fetchall():
        source_ids = load_json(row["source_ids_json"], [])
        if isinstance(source_ids, list) and source_id in source_ids:
            return True
    for row in con.execute(
        """
        SELECT kpc.source_ids_json FROM knowledge_pack_claims kpc
        JOIN knowledge_packs kp ON kp.pack_id = kpc.pack_id
        WHERE kp.subject_id = ?
        """,
        (subject_id,),
    ).fetchall():
        source_ids = load_json(row["source_ids_json"], [])
        if isinstance(source_ids, list) and source_id in source_ids:
            return True
    return False


@router.get("", response_model=list[ResourceResponse])
def list_resources(
    subject_id: str,
    include_archived: bool = Query(default=False),
    db_path: Path = Depends(get_db_path),
) -> list[ResourceResponse]:
    with closing(connect_db(db_path)) as con:
        ensure_subject_exists(con, subject_id)
        where = "WHERE subject_id = ?"
        params: list[object] = [subject_id]
        if not include_archived:
            where += " AND archived = 0"
        rows = con.execute(
            f"""
            SELECT * FROM resources {where}
            ORDER BY order_index ASC, created_at ASC, id ASC
            """,
            params,
        ).fetchall()
        source_ids = {str(row["source_id"]) for row in rows}
        source_rows: dict[str, sqlite3.Row] = {}
        if source_ids:
            placeholders = ",".join("?" for _ in source_ids)
            for source_row in con.execute(
                f"SELECT * FROM sources WHERE id IN ({placeholders})",
                sorted(source_ids),
            ).fetchall():
                source_rows[str(source_row["id"])] = source_row
        return [
            _row_to_resource(row, source_rows.get(str(row["source_id"])))
            for row in rows
        ]


@router.get("/{resource_id}", response_model=ResourceResponse)
def get_resource(
    subject_id: str,
    resource_id: str,
    db_path: Path = Depends(get_db_path),
) -> ResourceResponse:
    with closing(connect_db(db_path)) as con:
        ensure_subject_exists(con, subject_id)
        return _resource_response(con, _fetch_resource(con, subject_id, resource_id))


@router.post("", response_model=ResourceResponse, status_code=status.HTTP_201_CREATED)
def create_resource(
    subject_id: str,
    payload: ResourceCreate,
    db_path: Path = Depends(get_db_path),
) -> ResourceResponse:
    now_iso = utc_now_iso()
    try:
        with closing(connect_db(db_path)) as con:
            with con:
                ensure_subject_exists(con, subject_id)
                source_row = _ensure_source_linked(con, subject_id, payload.source_id)
                if payload.order_index is None:
                    next_order = int(
                        con.execute(
                            "SELECT COALESCE(MAX(order_index), -1) + 1 FROM resources WHERE subject_id = ?",
                            (subject_id,),
                        ).fetchone()[0]
                    )
                else:
                    next_order = payload.order_index
                resource_id = f"res-{uuid.uuid4().hex[:12]}"
                con.execute(
                    """
                    INSERT INTO resources (
                        id, subject_id, source_id, kind, annotation, when_to_use,
                        community_opt_out_note, order_index, archived, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        resource_id,
                        subject_id,
                        payload.source_id,
                        payload.kind,
                        payload.annotation,
                        payload.when_to_use,
                        payload.community_opt_out_note,
                        next_order,
                        int(payload.archived),
                        now_iso,
                        now_iso,
                    ),
                )
                inherit_resource_provenance_tx(
                    con,
                    resource_id,
                    subject_id,
                    source_row,
                    now_iso=now_iso,
                )
                created = con.execute(
                    "SELECT * FROM resources WHERE id = ?", (resource_id,)
                ).fetchone()
                return _resource_response(con, created)
    except sqlite3.IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Resource for source '{payload.source_id}' already exists in subject "
                f"'{subject_id}'"
            ),
        ) from exc


@router.patch("/{resource_id}", response_model=ResourceResponse)
def update_resource(
    subject_id: str,
    resource_id: str,
    payload: ResourceUpdate,
    db_path: Path = Depends(get_db_path),
) -> ResourceResponse:
    now_iso = utc_now_iso()
    try:
        with closing(connect_db(db_path)) as con:
            with con:
                ensure_subject_exists(con, subject_id)
                row = _fetch_resource(con, subject_id, resource_id)
                updates = payload.model_dump(exclude_unset=True)
                source_id = updates.get("source_id", row["source_id"])
                source_changed = source_id != row["source_id"]
                source_row = _ensure_source_linked(con, subject_id, source_id)
                con.execute(
                    """
                    UPDATE resources
                    SET source_id = ?, kind = ?, annotation = ?, when_to_use = ?,
                        community_opt_out_note = ?, order_index = ?, archived = ?,
                        read_excerpt = ?, read_excerpt_fetched_at = ?, read_excerpt_checksum = ?,
                        updated_at = ?
                    WHERE id = ? AND subject_id = ?
                    """,
                    (
                        source_id,
                        updates.get("kind", row["kind"]),
                        updates.get("annotation", row["annotation"]),
                        updates["when_to_use"]
                        if "when_to_use" in updates
                        else row["when_to_use"],
                        updates["community_opt_out_note"]
                        if "community_opt_out_note" in updates
                        else row["community_opt_out_note"],
                        updates.get("order_index", row["order_index"])
                        if "order_index" in updates and updates["order_index"] is not None
                        else row["order_index"],
                        int(bool(updates["archived"]))
                        if "archived" in updates and updates["archived"] is not None
                        else row["archived"],
                        None if source_changed else row["read_excerpt"],
                        None if source_changed else row["read_excerpt_fetched_at"],
                        None if source_changed else row["read_excerpt_checksum"],
                        now_iso,
                        resource_id,
                        subject_id,
                    ),
                )
                if source_changed:
                    inherit_resource_provenance_tx(
                        con,
                        resource_id,
                        subject_id,
                        source_row,
                        now_iso=now_iso,
                    )
                updated = _fetch_resource(con, subject_id, resource_id)
                return _resource_response(con, updated)
    except sqlite3.IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Resource for source '{source_id}' already exists in subject '{subject_id}'",
        ) from exc


@router.delete("/{resource_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_resource(
    subject_id: str,
    resource_id: str,
    db_path: Path = Depends(get_db_path),
) -> Response:
    with closing(connect_db(db_path)) as con:
        with con:
            ensure_subject_exists(con, subject_id)
            row = _fetch_resource(con, subject_id, resource_id)
            source_id = row["source_id"]
            con.execute(
                "DELETE FROM resources WHERE id = ? AND subject_id = ?",
                (resource_id, subject_id),
            )
            if not _subject_source_in_use(con, subject_id, source_id):
                con.execute(
                    "DELETE FROM source_subjects WHERE subject_id = ? AND source_id = ?",
                    (subject_id, source_id),
                )
                cleanup_orphan_sources(con)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{resource_id}/read", response_model=ResourceResponse)
async def read_resource(
    subject_id: str,
    resource_id: str,
    request: Request,
    db_path: Path = Depends(get_db_path),
) -> ResourceResponse:
    with closing(connect_db(db_path)) as con:
        ensure_subject_exists(con, subject_id)
        resource = _fetch_resource(con, subject_id, resource_id)
        source = con.execute(
            "SELECT * FROM sources WHERE id = ?", (resource["source_id"],)
        ).fetchone()
        if source is None:
            raise ApiProblem(
                404,
                "SOURCE_NOT_FOUND",
                f"Source '{resource['source_id']}' not found.",
                field="source_id",
            )
        location = source_location_from_row(source)
        source_url = location["url"]
        local_path = location["local_path"]

    excerpt = ""
    try:
        if source_url:
            page = await fetch_url_markdown(
                source_url,
                http_transport=getattr(request.app.state, "http_transport", None),
                max_chars=_EXCERPT_CHAR_LIMIT,
            )
            excerpt = str(page.get("markdown") or "")[:_EXCERPT_CHAR_LIMIT]
        elif local_path:
            doc = read_local_document(
                local_path,
                allowed_roots=get_allowed_doc_roots(request) or None,
                max_chars=_EXCERPT_CHAR_LIMIT,
            )
            excerpt = str(doc.get("text") or "")[:_EXCERPT_CHAR_LIMIT]
        else:
            raise ApiProblem(
                422,
                "RESOURCE_SOURCE_LOCATION_MISSING",
                f"Source '{resource['source_id']}' has no URL or local_path to read.",
                field="source_id",
            )
    except AcquisitionError as exc:
        raise ApiProblem(
            502,
            "RESOURCE_READ_FAILED",
            exc.message,
            field="source_id",
            extra={"acquisition_error": exc.to_dict()},
        ) from exc

    if not excerpt.strip():
        raise ApiProblem(
            502,
            "RESOURCE_READ_FAILED",
            f"Reading source '{resource['source_id']}' returned no usable content.",
            field="source_id",
        )

    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            ensure_subject_exists(con, subject_id)
            resource_now = _fetch_resource(con, subject_id, resource_id)
            source_now = con.execute(
                "SELECT * FROM sources WHERE id = ?", (resource_now["source_id"],)
            ).fetchone()
            if source_now is None:
                raise ApiProblem(
                    404,
                    "SOURCE_NOT_FOUND",
                    f"Source '{resource_now['source_id']}' not found.",
                    field="source_id",
                )
            current_location = source_location_from_row(source_now)
            if current_location != location:
                raise ApiProblem(
                    409,
                    "SOURCE_LOCATION_CHANGED",
                    (
                        f"Source '{resource_now['source_id']}' location changed while "
                        "reading; retry the read."
                    ),
                    field="source_id",
                )
            store_verified_read_tx(
                con,
                resource_id,
                str(resource_now["source_id"]),
                location=current_location,
                excerpt=excerpt,
                fetched_at=now_iso,
                now_iso=now_iso,
            )
            updated = _fetch_resource(con, subject_id, resource_id)
            return _resource_response(con, updated)


@gaps_router.get("", response_model=list[ResourceGapResponse])
def list_resource_gaps(
    subject_id: str,
    db_path: Path = Depends(get_db_path),
) -> list[ResourceGapResponse]:
    with closing(connect_db(db_path)) as con:
        ensure_subject_exists(con, subject_id)
        rows = con.execute(
            """
            SELECT * FROM resource_gaps
            WHERE subject_id = ?
            ORDER BY order_index ASC, created_at ASC, id ASC
            """,
            (subject_id,),
        ).fetchall()
        return [_row_to_gap(row) for row in rows]


@gaps_router.get("/{gap_id}", response_model=ResourceGapResponse)
def get_resource_gap(
    subject_id: str,
    gap_id: str,
    db_path: Path = Depends(get_db_path),
) -> ResourceGapResponse:
    with closing(connect_db(db_path)) as con:
        ensure_subject_exists(con, subject_id)
        return _row_to_gap(_fetch_gap(con, subject_id, gap_id))


@gaps_router.post("", response_model=ResourceGapResponse, status_code=status.HTTP_201_CREATED)
def create_resource_gap(
    subject_id: str,
    payload: ResourceGapCreate,
    db_path: Path = Depends(get_db_path),
) -> ResourceGapResponse:
    if payload.status == "open" and payload.resolving_resource_id is not None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Open resource gaps cannot have a resolving resource.",
        )
    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            ensure_subject_exists(con, subject_id)
            if payload.status == "covered":
                _ensure_gap_resolver(con, subject_id, payload.resolving_resource_id)
            if payload.order_index is None:
                next_order = int(
                    con.execute(
                        "SELECT COALESCE(MAX(order_index), -1) + 1 FROM resource_gaps WHERE subject_id = ?",
                        (subject_id,),
                    ).fetchone()[0]
                )
            else:
                next_order = payload.order_index
            gap_id = f"gap-{uuid.uuid4().hex[:12]}"
            con.execute(
                """
                INSERT INTO resource_gaps (
                    id, subject_id, title, description, status,
                    resolving_resource_id, order_index, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    gap_id,
                    subject_id,
                    payload.title,
                    payload.description,
                    payload.status,
                    payload.resolving_resource_id,
                    next_order,
                    now_iso,
                    now_iso,
                ),
            )
            return _row_to_gap(_fetch_gap(con, subject_id, gap_id))


@gaps_router.patch("/{gap_id}", response_model=ResourceGapResponse)
def update_resource_gap(
    subject_id: str,
    gap_id: str,
    payload: ResourceGapUpdate,
    db_path: Path = Depends(get_db_path),
) -> ResourceGapResponse:
    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            ensure_subject_exists(con, subject_id)
            row = _fetch_gap(con, subject_id, gap_id)
            updates = payload.model_dump(exclude_unset=True)
            status_value = updates.get("status", row["status"])
            if "resolving_resource_id" in updates:
                resolver = updates["resolving_resource_id"]
            else:
                resolver = row["resolving_resource_id"]
            if status_value == "open":
                if resolver is not None and "resolving_resource_id" in updates:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail="Open resource gaps cannot have a resolving resource.",
                    )
                resolver = None
            else:
                _ensure_gap_resolver(con, subject_id, resolver)
            order_value = (
                updates["order_index"]
                if "order_index" in updates and updates["order_index"] is not None
                else row["order_index"]
            )
            con.execute(
                """
                UPDATE resource_gaps
                SET title = ?, description = ?, status = ?, resolving_resource_id = ?,
                    order_index = ?, updated_at = ?
                WHERE id = ? AND subject_id = ?
                """,
                (
                    updates.get("title", row["title"]),
                    updates.get("description", row["description"]),
                    status_value,
                    resolver,
                    order_value,
                    now_iso,
                    gap_id,
                    subject_id,
                ),
            )
            return _row_to_gap(_fetch_gap(con, subject_id, gap_id))


@gaps_router.delete("/{gap_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_resource_gap(
    subject_id: str,
    gap_id: str,
    db_path: Path = Depends(get_db_path),
) -> Response:
    with closing(connect_db(db_path)) as con:
        with con:
            ensure_subject_exists(con, subject_id)
            _fetch_gap(con, subject_id, gap_id)
            con.execute(
                "DELETE FROM resource_gaps WHERE id = ? AND subject_id = ?",
                (gap_id, subject_id),
            )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
