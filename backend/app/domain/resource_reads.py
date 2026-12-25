"""Canonical verified read provenance shared by Subject Builder and Resources.

Sources keep verified read provenance in ``data_json['read_provenance']``;
Resources mirror the bounded excerpt plus verified provenance in their own row
and ``data_json``. Excerpts only come from successful reads, match the Source's
current URL/local-path identity, and stay bounded by the acquisition excerpt
limit. Location changes invalidate stored excerpts instead of leaving stale
copies behind.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import closing
from pathlib import Path
import hashlib
import sqlite3
from typing import Any

from app.db import connect_db, dump_json, load_json, utc_now_iso
from app.runtime.acquisition import _EXCERPT_CHAR_LIMIT
from app.runtime.source_identity import read_provenance_maps, read_record_for_source

READ_PROVENANCE_KEY = "read_provenance"


def _clean_text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text or None


def source_location_from_row(
    row: sqlite3.Row | Mapping[str, Any],
    *,
    data_meta: Mapping[str, Any] | sqlite3.Row | None = None,
) -> dict[str, str | None]:
    if data_meta is None:
        raw = row["data_json"] if "data_json" in row.keys() else None
        data = load_json(raw, {}) if raw is not None else {}
    else:
        data = data_meta if isinstance(data_meta, Mapping) else load_json(data_meta["data_json"], {})
    local_path = data.get("local_path") if isinstance(data, Mapping) else None
    return {
        "url": _clean_text(row["url"]),
        "local_path": _clean_text(local_path),
    }


def source_location_from_mapping(source: Mapping[str, Any]) -> dict[str, str | None]:
    local_path = source.get("local_path")
    if local_path is None and isinstance(source.get("data"), Mapping):
        local_path = source["data"].get("local_path")
    if local_path is None and "data_json" in source:
        data = load_json(source["data_json"], {})
        if isinstance(data, Mapping):
            local_path = data.get("local_path")
    return {
        "url": _clean_text(source.get("url")),
        "local_path": _clean_text(local_path),
    }


def _record_location(record: Mapping[str, Any]) -> dict[str, str | None]:
    return {
        "url": _clean_text(record.get("url")),
        "local_path": _clean_text(record.get("local_path")),
    }


def _location_matches_current(
    current: Mapping[str, str | None],
    record: Mapping[str, Any],
) -> bool:
    if not (current.get("url") or current.get("local_path")):
        return False
    recorded = _record_location(record)
    if not (recorded["url"] or recorded["local_path"]):
        return False
    return recorded == {
        "url": _clean_text(current.get("url")),
        "local_path": _clean_text(current.get("local_path")),
    }


def excerpt_checksum(excerpt: str) -> str:
    return hashlib.sha256(excerpt.encode("utf-8")).hexdigest()


def build_read_provenance(
    excerpt: Any,
    *,
    location: Mapping[str, Any],
    fetched_at: Any,
) -> dict[str, Any] | None:
    if not isinstance(excerpt, str) or not excerpt.strip():
        return None
    bounded = excerpt[:_EXCERPT_CHAR_LIMIT]
    if not bounded.strip():
        return None
    fetched = _clean_text(fetched_at)
    if not fetched:
        return None
    return {
        "excerpt": bounded,
        "fetched_at": fetched,
        "checksum": excerpt_checksum(bounded),
        "url": _clean_text(location.get("url")),
        "local_path": _clean_text(location.get("local_path")),
    }


def _valid_provenance(
    record: Any,
    location: Mapping[str, str | None],
) -> dict[str, Any] | None:
    if not isinstance(record, Mapping):
        return None
    excerpt = record.get("excerpt")
    if not isinstance(excerpt, str) or not excerpt.strip():
        return None
    if len(excerpt) > _EXCERPT_CHAR_LIMIT:
        return None
    checksum = _clean_text(record.get("checksum"))
    if not checksum or checksum != excerpt_checksum(excerpt):
        return None
    fetched_at = _clean_text(record.get("fetched_at"))
    if not fetched_at:
        return None
    if not _location_matches_current(location, record):
        return None
    return {
        "excerpt": excerpt,
        "fetched_at": fetched_at,
        "checksum": checksum,
        "url": _clean_text(location.get("url")),
        "local_path": _clean_text(location.get("local_path")),
    }


def _raw_source_provenance(row: sqlite3.Row | Mapping[str, Any]) -> Any:
    data = load_json(row["data_json"], {})
    if not isinstance(data, Mapping):
        return None
    return data.get(READ_PROVENANCE_KEY)


def source_provenance_from_row(
    row: sqlite3.Row | Mapping[str, Any],
) -> dict[str, Any] | None:
    data = load_json(row["data_json"], {})
    if not isinstance(data, Mapping):
        return None
    location = source_location_from_row(row, data_meta=data)
    return _valid_provenance(data.get(READ_PROVENANCE_KEY), location)


def resource_read_fields(
    resource_row: sqlite3.Row | Mapping[str, Any],
    source_row: sqlite3.Row | Mapping[str, Any] | None,
) -> tuple[str | None, str | None, str | None]:
    """Return verified excerpt fields or nulls when stale/unverified."""
    if source_row is None:
        return None, None, None
    excerpt = resource_row["read_excerpt"]
    fetched_at = resource_row["read_excerpt_fetched_at"]
    checksum = resource_row["read_excerpt_checksum"]
    if (
        not isinstance(excerpt, str)
        or not excerpt.strip()
        or len(excerpt) > _EXCERPT_CHAR_LIMIT
        or not isinstance(fetched_at, str)
        or not fetched_at.strip()
        or not isinstance(checksum, str)
        or checksum != excerpt_checksum(excerpt)
    ):
        return None, None, None
    fetched_clean = fetched_at.strip()
    location = source_location_from_row(source_row)
    resource_data = load_json(resource_row["data_json"], {})
    own = (
        _valid_provenance(resource_data.get(READ_PROVENANCE_KEY), location)
        if isinstance(resource_data, Mapping)
        else None
    )
    if own is not None and (
        own["excerpt"] == excerpt
        and own["fetched_at"] == fetched_clean
        and own["checksum"] == checksum
    ):
        return excerpt, fetched_clean, checksum
    source_prov = source_provenance_from_row(source_row)
    if source_prov is not None and (
        source_prov["excerpt"] == excerpt
        and source_prov["fetched_at"] == fetched_clean
        and source_prov["checksum"] == checksum
    ):
        return excerpt, fetched_clean, checksum
    return None, None, None


def store_verified_read_tx(
    con: sqlite3.Connection,
    resource_id: str,
    source_id: str,
    *,
    location: Mapping[str, Any],
    excerpt: str,
    fetched_at: str,
    now_iso: str | None = None,
) -> dict[str, Any] | None:
    """Persist one verified excerpt onto both the Source and its Resource."""
    provenance = build_read_provenance(
        excerpt,
        location=location,
        fetched_at=fetched_at,
    )
    if provenance is None:
        return None
    _write_source_provenance_tx(con, source_id, provenance)
    apply_resource_provenance_tx(con, resource_id, provenance, now_iso=now_iso)
    return provenance


def _write_source_provenance_tx(
    con: sqlite3.Connection,
    source_id: str,
    provenance: Mapping[str, Any],
) -> None:
    row = con.execute("SELECT data_json FROM sources WHERE id = ?", (source_id,)).fetchone()
    if row is None:
        return
    data = load_json(row["data_json"], {})
    if not isinstance(data, dict):
        data = {}
    data[READ_PROVENANCE_KEY] = dict(provenance)
    con.execute(
        "UPDATE sources SET data_json = ? WHERE id = ?",
        (dump_json(data), source_id),
    )


def _clear_source_provenance_tx(con: sqlite3.Connection, source_id: str) -> None:
    row = con.execute("SELECT data_json FROM sources WHERE id = ?", (source_id,)).fetchone()
    if row is None:
        return
    data = load_json(row["data_json"], {})
    if not isinstance(data, dict) or READ_PROVENANCE_KEY not in data:
        return
    data.pop(READ_PROVENANCE_KEY, None)
    con.execute(
        "UPDATE sources SET data_json = ? WHERE id = ?",
        (dump_json(data), source_id),
    )


def clear_resource_provenance_tx(
    con: sqlite3.Connection,
    resource_id: str,
    *,
    now_iso: str | None = None,
) -> None:
    row = con.execute("SELECT * FROM resources WHERE id = ?", (resource_id,)).fetchone()
    if row is None:
        return
    data = load_json(row["data_json"], {})
    if not isinstance(data, dict):
        data = {}
    data.pop(READ_PROVENANCE_KEY, None)
    con.execute(
        """
        UPDATE resources
        SET read_excerpt = NULL, read_excerpt_fetched_at = NULL,
            read_excerpt_checksum = NULL, data_json = ?,
            updated_at = COALESCE(?, updated_at)
        WHERE id = ?
        """,
        (dump_json(data), now_iso, resource_id),
    )


def apply_resource_provenance_tx(
    con: sqlite3.Connection,
    resource_id: str,
    provenance: Mapping[str, Any],
    *,
    now_iso: str | None = None,
) -> None:
    row = con.execute("SELECT data_json FROM resources WHERE id = ?", (resource_id,)).fetchone()
    if row is None:
        return
    data = load_json(row["data_json"], {})
    if not isinstance(data, dict):
        data = {}
    data[READ_PROVENANCE_KEY] = dict(provenance)
    con.execute(
        """
        UPDATE resources
        SET read_excerpt = ?, read_excerpt_fetched_at = ?,
            read_excerpt_checksum = ?, data_json = ?,
            updated_at = COALESCE(?, updated_at)
        WHERE id = ?
        """,
        (
            provenance["excerpt"],
            provenance["fetched_at"],
            provenance["checksum"],
            dump_json(data),
            now_iso,
            resource_id,
        ),
    )


def invalidate_source_read_provenance(
    con: sqlite3.Connection,
    source_id: str,
    *,
    now_iso: str | None = None,
) -> None:
    """Drop canonical provenance and every linked Resource excerpt for a Source."""
    _clear_source_provenance_tx(con, source_id)
    rows = con.execute(
        "SELECT id, data_json, read_excerpt, read_excerpt_fetched_at, read_excerpt_checksum "
        "FROM resources WHERE source_id = ?",
        (source_id,),
    ).fetchall()
    for row in rows:
        if (
            row["read_excerpt"] is None
            and row["read_excerpt_fetched_at"] is None
            and row["read_excerpt_checksum"] is None
        ):
            data = load_json(row["data_json"], {})
            if not isinstance(data, dict) or READ_PROVENANCE_KEY not in data:
                continue
        clear_resource_provenance_tx(con, str(row["id"]), now_iso=now_iso)


def _sync_subject_resources_for_source_tx(
    con: sqlite3.Connection,
    subject_id: str,
    source_id: str,
    provenance: Mapping[str, Any],
    *,
    now_iso: str | None = None,
) -> None:
    rows = con.execute(
        "SELECT id FROM resources WHERE subject_id = ? AND source_id = ?",
        (subject_id, source_id),
    ).fetchall()
    for row in rows:
        apply_resource_provenance_tx(
            con, str(row["id"]), provenance, now_iso=now_iso
        )


def persist_builder_read_provenance_tx(
    con: sqlite3.Connection,
    subject_id: str,
    *,
    read_sources: Sequence[Mapping[str, Any]] | None,
    fetched_at: str | None = None,
    now_iso: str | None = None,
) -> None:
    """Persist successful Builder read provenance onto linked canonical Sources."""
    by_id, by_url = read_provenance_maps(
        [item for item in (read_sources or []) if isinstance(item, Mapping)]
    )
    source_rows = con.execute(
        """
        SELECT s.* FROM sources s
        JOIN source_subjects ss ON ss.source_id = s.id
        WHERE ss.subject_id = ?
        ORDER BY s.id ASC
        """,
        (subject_id,),
    ).fetchall()
    fallback_fetched = fetched_at or now_iso
    for source_row in source_rows:
        source_id = str(source_row["id"])
        location = source_location_from_row(source_row)
        source_mapping = {
            "id": source_id,
            "url": location["url"],
            "local_path": location["local_path"],
        }
        record = read_record_for_source(source_mapping, by_id, by_url)
        if record is not None and _location_matches_current(location, record):
            provenance = build_read_provenance(
                record.get("excerpt"),
                location=location,
                fetched_at=record.get("fetched_at") or fallback_fetched,
            )
            if provenance is not None:
                _write_source_provenance_tx(con, source_id, provenance)
                _sync_subject_resources_for_source_tx(
                    con, subject_id, source_id, provenance, now_iso=now_iso
                )
                continue
        # Stored provenance no longer matches a verified read for this Source
        # identity (for example after an edit changed its location).
        if _raw_source_provenance(source_row) is not None:
            invalidate_source_read_provenance(con, source_id, now_iso=now_iso)


def persist_builder_read_provenance_for_subject(
    db_path: Path,
    subject_id: str,
    *,
    read_sources: Sequence[Mapping[str, Any]] | None,
    fetched_at: str | None = None,
) -> None:
    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            persist_builder_read_provenance_tx(
                con,
                subject_id,
                read_sources=read_sources,
                fetched_at=fetched_at,
                now_iso=now_iso,
            )


def inherit_resource_provenance_tx(
    con: sqlite3.Connection,
    resource_id: str,
    resource_subject_id: str,
    source_row: sqlite3.Row,
    *,
    now_iso: str | None = None,
) -> None:
    """Populate a Resource from canonical Source provenance or Builder Draft reads."""
    source_id = str(source_row["id"])
    location = source_location_from_row(source_row)
    provenance = source_provenance_from_row(source_row)
    if provenance is None and _raw_source_provenance(source_row) is not None:
        invalidate_source_read_provenance(con, source_id, now_iso=now_iso)
    if provenance is None:
        source_mapping = {
            "id": source_id,
            "url": location["url"],
            "local_path": location["local_path"],
        }
        draft_rows = con.execute(
            """
            SELECT research_json, updated_at, created_at FROM subject_drafts
            WHERE created_subject_id = ? AND status IN ('created', 'applied')
            ORDER BY updated_at DESC, created_at DESC, rowid DESC
            """,
            (resource_subject_id,),
        ).fetchall()
        for draft_row in draft_rows:
            research = load_json(draft_row["research_json"], {})
            if not isinstance(research, Mapping):
                continue
            read_sources = research.get("read_sources")
            if not isinstance(read_sources, list):
                continue
            by_id, by_url = read_provenance_maps(
                [item for item in read_sources if isinstance(item, Mapping)]
            )
            record = read_record_for_source(source_mapping, by_id, by_url)
            if record is None or not _location_matches_current(location, record):
                continue
            provenance = build_read_provenance(
                record.get("excerpt"),
                location=location,
                fetched_at=(
                    record.get("fetched_at")
                    or research.get("fetched_at")
                    or draft_row["updated_at"]
                    or draft_row["created_at"]
                ),
            )
            if provenance is not None:
                _write_source_provenance_tx(con, source_id, provenance)
                break
    if provenance is not None:
        apply_resource_provenance_tx(con, resource_id, provenance, now_iso=now_iso)
    else:
        clear_resource_provenance_tx(con, resource_id, now_iso=now_iso)
