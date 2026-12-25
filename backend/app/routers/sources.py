"""REST endpoints for Subject-scoped Source registry management."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from app.db import connect_db, load_json, utc_now_iso
from app.domain.resource_reads import invalidate_source_read_provenance
from app.routers.common import (
    cleanup_orphan_sources,
    ensure_subject_exists,
    get_db_path,
    replace_list_rows,
)
from app.schemas import SourceCreate, SourceResponse, SourceUpdate

router = APIRouter(prefix="/api/subjects/{subject_id}/sources", tags=["sources"])


def _fetch_source_children(
    con: sqlite3.Connection,
    source_ids: list[str],
) -> tuple[
    dict[str, list[str]],
    dict[str, list[str]],
    dict[str, list[str]],
    dict[str, list[str]],
]:
    apis: dict[str, list[str]] = {}
    capabilities: dict[str, list[str]] = {}
    topics: dict[str, list[str]] = {}
    subjects: dict[str, list[str]] = {}
    if not source_ids:
        return apis, capabilities, topics, subjects

    placeholders = ",".join("?" for _ in source_ids)
    for r in con.execute(
        f"SELECT source_id, api FROM source_apis WHERE source_id IN ({placeholders}) ORDER BY source_id ASC, position ASC",
        source_ids,
    ).fetchall():
        apis.setdefault(r["source_id"], []).append(r["api"])
    for r in con.execute(
        f"SELECT source_id, capability FROM source_capabilities WHERE source_id IN ({placeholders}) ORDER BY source_id ASC, position ASC",
        source_ids,
    ).fetchall():
        capabilities.setdefault(r["source_id"], []).append(r["capability"])
    for r in con.execute(
        f"SELECT source_id, topic FROM source_topics WHERE source_id IN ({placeholders}) ORDER BY source_id ASC, position ASC",
        source_ids,
    ).fetchall():
        topics.setdefault(r["source_id"], []).append(r["topic"])
    for r in con.execute(
        f"SELECT source_id, subject_id FROM source_subjects WHERE source_id IN ({placeholders}) ORDER BY source_id ASC, position ASC, subject_id ASC",
        source_ids,
    ).fetchall():
        subjects.setdefault(r["source_id"], []).append(r["subject_id"])
    return apis, capabilities, topics, subjects


def _build_source_response(
    row: sqlite3.Row,
    apis: dict[str, list[str]],
    capabilities: dict[str, list[str]],
    topics: dict[str, list[str]],
    subjects: dict[str, list[str]],
) -> SourceResponse:
    sid = row["id"]
    meta = load_json(row["data_json"], {})
    local_path = meta.get("local_path") if isinstance(meta, dict) else None
    return SourceResponse(
        id=sid,
        authority_type=row["authority_type"],
        evidence_quality=row["evidence_quality"],
        status=row["status"],
        title=row["title"],
        url=row["url"],
        local_path=local_path,
        accessed_at=row["accessed_at"],
        reviewed_at=row["reviewed_at"],
        review_by=row["review_by"],
        implementation=row["implementation"],
        license_name=row["license_name"],
        legacy=bool(row["legacy"]),
        apis=apis.get(sid, []),
        capabilities=capabilities.get(sid, []),
        topics=topics.get(sid, []),
        subject_ids=subjects.get(sid, []),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _row_to_source(con: sqlite3.Connection, row: sqlite3.Row) -> SourceResponse:
    apis, capabilities, topics, subjects = _fetch_source_children(con, [row["id"]])
    return _build_source_response(row, apis, capabilities, topics, subjects)


def _ensure_source_linked(con: sqlite3.Connection, subject_id: str, source_id: str) -> sqlite3.Row:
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
            status_code=404,
            detail=f"Source '{source_id}' not linked to subject '{subject_id}'",
        )
    return row


@router.get("", response_model=list[SourceResponse])
def list_sources(subject_id: str, db_path: Path = Depends(get_db_path)) -> list[SourceResponse]:
    with closing(connect_db(db_path)) as con:
        ensure_subject_exists(con, subject_id)
        rows = con.execute(
            """
            SELECT s.* FROM sources s
            JOIN source_subjects ss ON ss.source_id = s.id
            WHERE ss.subject_id = ?
            ORDER BY ss.position ASC, s.id ASC
            """,
            (subject_id,),
        ).fetchall()
        apis, capabilities, topics, subjects = _fetch_source_children(con, [r["id"] for r in rows])
        return [_build_source_response(row, apis, capabilities, topics, subjects) for row in rows]


@router.post("", response_model=SourceResponse, status_code=status.HTTP_201_CREATED)
def create_or_attach_source(
    subject_id: str,
    payload: SourceCreate,
    db_path: Path = Depends(get_db_path),
) -> SourceResponse:
    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            ensure_subject_exists(con, subject_id)
            existing = con.execute("SELECT * FROM sources WHERE id = ?", (payload.id,)).fetchone()
            next_pos = int(
                con.execute(
                    "SELECT COALESCE(MAX(position), -1) + 1 FROM source_subjects WHERE subject_id = ?",
                    (subject_id,),
                ).fetchone()[0]
            )
            if existing is not None:
                if not payload.attach_existing:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"Source '{payload.id}' already exists; pass attach_existing=true to link it",
                    )
                con.execute(
                    "INSERT OR IGNORE INTO source_subjects (source_id, subject_id, position) VALUES (?, ?, ?)",
                    (payload.id, subject_id, next_pos),
                )
                return _row_to_source(con, existing)

            if payload.authority_type is None or payload.evidence_quality is None:
                raise HTTPException(
                    status_code=422,
                    detail="authority_type and evidence_quality are required when creating a new source",
                )
            con.execute(
                """
                INSERT INTO sources (
                    id, authority_type, evidence_quality, status, title, url,
                    accessed_at, reviewed_at, review_by, implementation,
                    license_name, legacy, data_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    payload.id,
                    payload.authority_type,
                    payload.evidence_quality,
                    payload.status,
                    payload.title,
                    payload.url,
                    payload.accessed_at,
                    payload.reviewed_at,
                    payload.review_by,
                    payload.implementation,
                    payload.license_name,
                    int(payload.legacy),
                    json.dumps({"local_path": payload.local_path} if payload.local_path else {}),
                    now_iso,
                    now_iso,
                ),
            )
            replace_list_rows(con, "source_apis", "source_id", payload.id, "api", payload.apis)
            replace_list_rows(
                con, "source_capabilities", "source_id", payload.id, "capability", payload.capabilities
            )
            replace_list_rows(con, "source_topics", "source_id", payload.id, "topic", payload.topics)
            con.execute(
                "INSERT INTO source_subjects (source_id, subject_id, position) VALUES (?, ?, ?)",
                (payload.id, subject_id, next_pos),
            )
            created = con.execute("SELECT * FROM sources WHERE id = ?", (payload.id,)).fetchone()
            return _row_to_source(con, created)


@router.patch("/{source_id}", response_model=SourceResponse)
def update_source(
    subject_id: str,
    source_id: str,
    payload: SourceUpdate,
    update_shared: bool = Query(default=False),
    db_path: Path = Depends(get_db_path),
) -> SourceResponse:
    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            ensure_subject_exists(con, subject_id)
            row = _ensure_source_linked(con, subject_id, source_id)
            linked_count = int(
                con.execute(
                    "SELECT COUNT(*) FROM source_subjects WHERE source_id = ?",
                    (source_id,),
                ).fetchone()[0]
            )
            if linked_count > 1 and not update_shared:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"Source '{source_id}' is shared across {linked_count} subjects; "
                        "pass ?update_shared=true to update it everywhere"
                    ),
                )
            updates = payload.model_dump(exclude_unset=True)
            data_meta = load_json(row["data_json"], {})
            if not isinstance(data_meta, dict):
                data_meta = {}

            def _location_value(value: object) -> str | None:
                if not isinstance(value, str):
                    return None
                cleaned = value.strip()
                return cleaned or None

            previous_url = _location_value(row["url"])
            previous_local_path = _location_value(data_meta.get("local_path"))
            if "local_path" in updates:
                if updates["local_path"]:
                    data_meta["local_path"] = updates["local_path"]
                else:
                    data_meta.pop("local_path", None)
            next_url = _location_value(updates.get("url", row["url"]))
            next_local_path = _location_value(data_meta.get("local_path"))
            location_changed = (
                previous_url != next_url or previous_local_path != next_local_path
            )
            con.execute(
                """
                UPDATE sources
                SET authority_type = ?, evidence_quality = ?, status = ?, title = ?, url = ?,
                    accessed_at = ?, reviewed_at = ?, review_by = ?, implementation = ?,
                    license_name = ?, legacy = ?, data_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    updates.get("authority_type", row["authority_type"]),
                    updates.get("evidence_quality", row["evidence_quality"]),
                    updates.get("status", row["status"]),
                    updates.get("title", row["title"]),
                    updates.get("url", row["url"]),
                    updates.get("accessed_at", row["accessed_at"]),
                    updates.get("reviewed_at", row["reviewed_at"]),
                    updates.get("review_by", row["review_by"]),
                    updates.get("implementation", row["implementation"]),
                    updates.get("license_name", row["license_name"]),
                    int(bool(updates["legacy"])) if "legacy" in updates else row["legacy"],
                    json.dumps(data_meta, ensure_ascii=False),
                    now_iso,
                    source_id,
                ),
            )
            if location_changed:
                invalidate_source_read_provenance(con, source_id, now_iso=now_iso)
            if "apis" in updates and payload.apis is not None:
                replace_list_rows(con, "source_apis", "source_id", source_id, "api", payload.apis)
            if "capabilities" in updates and payload.capabilities is not None:
                replace_list_rows(
                    con, "source_capabilities", "source_id", source_id, "capability", payload.capabilities
                )
            if "topics" in updates and payload.topics is not None:
                replace_list_rows(con, "source_topics", "source_id", source_id, "topic", payload.topics)
            updated = con.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
            return _row_to_source(con, updated)


@router.delete("/{source_id}", status_code=status.HTTP_204_NO_CONTENT)
def unlink_or_delete_source(
    subject_id: str,
    source_id: str,
    db_path: Path = Depends(get_db_path),
) -> Response:
    with closing(connect_db(db_path)) as con:
        with con:
            ensure_subject_exists(con, subject_id)
            _ensure_source_linked(con, subject_id, source_id)
            con.execute(
                "DELETE FROM resources WHERE subject_id = ? AND source_id = ?",
                (subject_id, source_id),
            )
            con.execute(
                """
                DELETE FROM glossary_sources
                WHERE source_id = ?
                  AND term_id IN (SELECT id FROM glossary_terms WHERE subject_id = ?)
                """,
                (source_id, subject_id),
            )
            con.execute(
                "DELETE FROM source_subjects WHERE subject_id = ? AND source_id = ?",
                (subject_id, source_id),
            )
            cleanup_orphan_sources(con)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
