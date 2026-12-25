"""Domain rules for Subject-scoped Resources, Resource Gaps, and verified reads."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import closing
from pathlib import Path
import sqlite3
import uuid

from app.db import connect_db, utc_now_iso
from app.domain.knowledge_packs import list_subject_active_pack_cited_source_ids
from app.domain.resource_reads import (
    inherit_resource_provenance_tx,
    source_location_from_row,
    store_verified_read_tx,
)
from app.domain.sources import detach_source_if_unused
from app.errors import ApiProblem
from app.runtime.acquisition import (
    AcquisitionError,
    _EXCERPT_CHAR_LIMIT,
    fetch_url_markdown,
    read_local_document,
)


class ResourceDomainError(Exception):
    """Resource/Gap rule failure with HTTP status and user-facing detail."""

    def __init__(
        self,
        status_code: int,
        detail: str,
        *,
        code: str | None = None,
        field: str | None = None,
        extra: dict[str, object] | None = None,
    ) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.code = code
        self.field = field
        self.extra = extra


_WISDOM_NOTE_ERROR = "Community opt-out note is only allowed for wisdom resources."
_OPEN_GAP_RESOLVER_ERROR = "Open resource gaps cannot have a resolving resource."


def _require_subject(con: sqlite3.Connection, subject_id: str) -> sqlite3.Row:
    row = con.execute("SELECT * FROM subjects WHERE id = ?", (subject_id,)).fetchone()
    if row is None:
        raise ResourceDomainError(
            status_code=404,
            detail=f"Subject '{subject_id}' not found",
        )
    return row


def fetch_resource(
    con: sqlite3.Connection,
    subject_id: str,
    resource_id: str,
) -> sqlite3.Row:
    row = con.execute(
        "SELECT * FROM resources WHERE id = ? AND subject_id = ?",
        (resource_id, subject_id),
    ).fetchone()
    if row is None:
        raise ResourceDomainError(
            status_code=404,
            detail=f"Resource '{resource_id}' not found in subject '{subject_id}'",
        )
    return row


def fetch_gap(
    con: sqlite3.Connection,
    subject_id: str,
    gap_id: str,
) -> sqlite3.Row:
    row = con.execute(
        "SELECT * FROM resource_gaps WHERE id = ? AND subject_id = ?",
        (gap_id, subject_id),
    ).fetchone()
    if row is None:
        raise ResourceDomainError(
            status_code=404,
            detail=f"Resource gap '{gap_id}' not found in subject '{subject_id}'",
        )
    return row


def ensure_source_linked(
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
        raise ResourceDomainError(
            status_code=400,
            detail=f"Source '{source_id}' is not linked to subject '{subject_id}'",
        )
    return row


def ensure_gap_resolver(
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
        raise ResourceDomainError(
            status_code=400,
            detail=f"Resource '{resource_id}' not found in subject '{subject_id}'",
        )


def _validate_opt_out_note(kind: str, note: str | None) -> None:
    if kind != "wisdom" and note is not None:
        raise ResourceDomainError(status_code=422, detail=_WISDOM_NOTE_ERROR)


def _ensure_wisdom_does_not_ground_pack(
    con: sqlite3.Connection,
    subject_id: str,
    source_id: str,
) -> None:
    if source_id not in list_subject_active_pack_cited_source_ids(con, subject_id):
        return
    raise ResourceDomainError(
        status_code=409,
        detail=(
            f"Source '{source_id}' is cited by an active Knowledge Pack in subject "
            f"'{subject_id}'; Wisdom resources cannot ground factual pack claims."
        ),
    )


def list_resources(
    con: sqlite3.Connection,
    subject_id: str,
    *,
    include_archived: bool,
) -> list[tuple[sqlite3.Row, sqlite3.Row | None]]:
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
    return [(row, source_rows.get(str(row["source_id"]))) for row in rows]


def get_resource(
    con: sqlite3.Connection,
    subject_id: str,
    resource_id: str,
) -> tuple[sqlite3.Row, sqlite3.Row | None]:
    row = fetch_resource(con, subject_id, resource_id)
    source = con.execute(
        "SELECT * FROM sources WHERE id = ?", (row["source_id"],)
    ).fetchone()
    return row, source


def create_resource(
    con: sqlite3.Connection,
    subject_id: str,
    *,
    source_id: str,
    kind: str,
    annotation: str,
    when_to_use: str | None,
    community_opt_out_note: str | None,
    order_index: int | None,
    archived: bool,
    now_iso: str,
) -> sqlite3.Row:
    source_row = ensure_source_linked(con, subject_id, source_id)
    _validate_opt_out_note(kind, community_opt_out_note)
    if kind == "wisdom":
        _ensure_wisdom_does_not_ground_pack(con, subject_id, source_id)
    if order_index is None:
        next_order = int(
            con.execute(
                "SELECT COALESCE(MAX(order_index), -1) + 1 FROM resources WHERE subject_id = ?",
                (subject_id,),
            ).fetchone()[0]
        )
    else:
        next_order = order_index
    resource_id = f"res-{uuid.uuid4().hex[:12]}"
    try:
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
                source_id,
                kind,
                annotation,
                when_to_use,
                community_opt_out_note,
                next_order,
                int(archived),
                now_iso,
                now_iso,
            ),
        )
    except sqlite3.IntegrityError as exc:
        raise ResourceDomainError(
            status_code=409,
            detail=(
                f"Resource for source '{source_id}' already exists in subject "
                f"'{subject_id}'"
            ),
        ) from exc
    inherit_resource_provenance_tx(
        con,
        resource_id,
        subject_id,
        source_row,
        now_iso=now_iso,
    )
    return fetch_resource(con, subject_id, resource_id)


def update_resource(
    con: sqlite3.Connection,
    subject_id: str,
    resource_id: str,
    updates: Mapping[str, object],
    *,
    now_iso: str,
) -> sqlite3.Row:
    row = fetch_resource(con, subject_id, resource_id)
    old_source_id = str(row["source_id"])
    source_id = (
        str(updates["source_id"])
        if "source_id" in updates and updates["source_id"] is not None
        else old_source_id
    )
    kind = (
        str(updates["kind"])
        if "kind" in updates and updates["kind"] is not None
        else str(row["kind"])
    )
    source_changed = source_id != old_source_id
    source_row = ensure_source_linked(con, subject_id, source_id)

    note_provided = "community_opt_out_note" in updates
    raw_note = updates.get("community_opt_out_note") if note_provided else row["community_opt_out_note"]
    note = str(raw_note) if isinstance(raw_note, str) else None
    if kind == "knowledge":
        if note_provided and note is not None:
            raise ResourceDomainError(status_code=422, detail=_WISDOM_NOTE_ERROR)
        note = None
    else:
        _validate_opt_out_note(kind, note)

    if kind == "wisdom" and (row["kind"] != "wisdom" or source_changed):
        _ensure_wisdom_does_not_ground_pack(con, subject_id, source_id)

    order_value = (
        updates["order_index"]
        if "order_index" in updates and updates["order_index"] is not None
        else row["order_index"]
    )
    archived_value = (
        int(bool(updates["archived"]))
        if "archived" in updates and updates["archived"] is not None
        else row["archived"]
    )
    try:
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
                kind,
                updates.get("annotation", row["annotation"]),
                updates["when_to_use"]
                if "when_to_use" in updates
                else row["when_to_use"],
                note,
                order_value,
                archived_value,
                None if source_changed else row["read_excerpt"],
                None if source_changed else row["read_excerpt_fetched_at"],
                None if source_changed else row["read_excerpt_checksum"],
                now_iso,
                resource_id,
                subject_id,
            ),
        )
    except sqlite3.IntegrityError as exc:
        raise ResourceDomainError(
            status_code=409,
            detail=f"Resource for source '{source_id}' already exists in subject '{subject_id}'",
        ) from exc

    if source_changed:
        inherit_resource_provenance_tx(
            con,
            resource_id,
            subject_id,
            source_row,
            now_iso=now_iso,
        )
        detach_source_if_unused(con, subject_id, old_source_id)
    return fetch_resource(con, subject_id, resource_id)


def delete_resource(
    con: sqlite3.Connection,
    subject_id: str,
    resource_id: str,
) -> None:
    row = fetch_resource(con, subject_id, resource_id)
    source_id = str(row["source_id"])
    con.execute(
        "DELETE FROM resources WHERE id = ? AND subject_id = ?",
        (resource_id, subject_id),
    )
    detach_source_if_unused(con, subject_id, source_id)


async def read_resource(
    db_path: Path,
    subject_id: str,
    resource_id: str,
    *,
    http_transport: object | None,
    allowed_roots: Sequence[Path] | None,
) -> tuple[sqlite3.Row, sqlite3.Row | None]:
    with closing(connect_db(db_path)) as con:
        _require_subject(con, subject_id)
        resource = fetch_resource(con, subject_id, resource_id)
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
                http_transport=http_transport,
                max_chars=_EXCERPT_CHAR_LIMIT,
            )
            excerpt = str(page.get("markdown") or "")[:_EXCERPT_CHAR_LIMIT]
        elif local_path:
            doc = read_local_document(
                local_path,
                allowed_roots=allowed_roots,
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
            _require_subject(con, subject_id)
            resource_now = fetch_resource(con, subject_id, resource_id)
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
            updated = fetch_resource(con, subject_id, resource_id)
            return updated, source_now


def list_gaps(con: sqlite3.Connection, subject_id: str) -> list[sqlite3.Row]:
    return con.execute(
        """
        SELECT * FROM resource_gaps
        WHERE subject_id = ?
        ORDER BY order_index ASC, created_at ASC, id ASC
        """,
        (subject_id,),
    ).fetchall()


def create_gap(
    con: sqlite3.Connection,
    subject_id: str,
    *,
    title: str,
    description: str,
    status: str,
    resolving_resource_id: str | None,
    order_index: int | None,
    now_iso: str,
) -> sqlite3.Row:
    if status == "open" and resolving_resource_id is not None:
        raise ResourceDomainError(status_code=422, detail=_OPEN_GAP_RESOLVER_ERROR)
    if status == "covered":
        ensure_gap_resolver(con, subject_id, resolving_resource_id)
    if order_index is None:
        next_order = int(
            con.execute(
                "SELECT COALESCE(MAX(order_index), -1) + 1 FROM resource_gaps WHERE subject_id = ?",
                (subject_id,),
            ).fetchone()[0]
        )
    else:
        next_order = order_index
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
            title,
            description,
            status,
            resolving_resource_id,
            next_order,
            now_iso,
            now_iso,
        ),
    )
    return fetch_gap(con, subject_id, gap_id)


def update_gap(
    con: sqlite3.Connection,
    subject_id: str,
    gap_id: str,
    updates: Mapping[str, object],
    *,
    now_iso: str,
) -> sqlite3.Row:
    row = fetch_gap(con, subject_id, gap_id)
    status_value = updates.get("status", row["status"])
    if "resolving_resource_id" in updates:
        resolver = updates["resolving_resource_id"]
    else:
        resolver = row["resolving_resource_id"]
    if status_value == "open":
        if resolver is not None and "resolving_resource_id" in updates:
            raise ResourceDomainError(status_code=422, detail=_OPEN_GAP_RESOLVER_ERROR)
        resolver = None
    else:
        ensure_gap_resolver(con, subject_id, resolver if isinstance(resolver, str) else None)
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
    return fetch_gap(con, subject_id, gap_id)


def delete_gap(
    con: sqlite3.Connection,
    subject_id: str,
    gap_id: str,
) -> None:
    fetch_gap(con, subject_id, gap_id)
    con.execute(
        "DELETE FROM resource_gaps WHERE id = ? AND subject_id = ?",
        (gap_id, subject_id),
    )
