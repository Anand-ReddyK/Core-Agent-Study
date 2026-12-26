"""Learner Memory Learning Records: validation, numbering, supersession, and reads."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any
import re
import sqlite3
import uuid

from app.db import dump_json, load_json, utc_now_iso
from app.domain.mission import (
    mission_changed,
    mission_fields,
    mission_is_defined,
    render_mission_markdown,
)
from app.errors import ApiProblem

RECORD_TYPES = (
    "understanding",
    "prior_knowledge",
    "misconception_correction",
    "mission_change",
    "synthesis",
)
RECORD_SOURCES = ("agent", "learner_requested", "mission_change")
CONFIRMED_MISSION_FLOWS = ("subject_update", "mission_update", "subject_edit")

_MAX_TITLE = 120
_MAX_TEXT = 600
_SLUG_RE = re.compile(r"[^a-z0-9]+")


class LearningRecordError(Exception):
    """Structured Learning Record validation or lookup failure."""

    def __init__(self, code: str, message: str, *, field: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.field = field


def _clean_text(value: Any, *, field: str, required: bool, code: str, max_length: int) -> str:
    if value is None:
        text = ""
    elif not isinstance(value, str):
        raise LearningRecordError("VALIDATION_ERROR", f"{field} must be a string.", field=field)
    else:
        text = value.strip()
    if required and not text:
        raise LearningRecordError(code, f"{field} is required.", field=field)
    if len(text) > max_length:
        raise LearningRecordError(
            "VALIDATION_ERROR",
            f"{field} must be at most {max_length} characters.",
            field=field,
        )
    return text


def slugify(value: str) -> str:
    slug = _SLUG_RE.sub("-", value.strip().lower()).strip("-")
    return slug[:80].strip("-") or "record"


def _clean_ids(value: Iterable[str] | None, *, field: str) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (str, bytes)):
        raise LearningRecordError(
            "VALIDATION_ERROR", f"{field} must be a list of identifiers.", field=field
        )
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise LearningRecordError(
                "VALIDATION_ERROR",
                f"{field} must contain non-empty string identifiers.",
                field=field,
            )
        identifier = item.strip()
        if identifier not in seen:
            seen.add(identifier)
            cleaned.append(identifier)
    return cleaned


def _json_object(value: Any, *, field: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise LearningRecordError("VALIDATION_ERROR", f"{field} must be a JSON object.", field=field)
    return dict(value)


def _ensure_subject(con: sqlite3.Connection, subject_id: str) -> sqlite3.Row:
    row = con.execute("SELECT * FROM subjects WHERE id = ?", (subject_id,)).fetchone()
    if row is None:
        raise LearningRecordError(
            "SUBJECT_NOT_FOUND",
            f"Subject '{subject_id}' not found",
            field="subject_id",
        )
    return row


def _validate_mission_change_details(
    subject_row: sqlite3.Row,
    *,
    provenance: dict[str, Any],
    data: dict[str, Any],
) -> None:
    mission_snapshot = data.get("mission")
    if not isinstance(mission_snapshot, dict):
        raise LearningRecordError(
            "MISSION_SNAPSHOT_REQUIRED",
            "mission_change records require a Mission snapshot in data.mission.",
            field="data",
        )
    flow = provenance.get("flow")
    if flow not in CONFIRMED_MISSION_FLOWS:
        raise LearningRecordError(
            "MISSION_CHANGE_REQUIRES_CONFIRMATION",
            "mission_change records are created only by a confirmed Subject Mission/edit flow.",
            field="provenance",
        )
    if data.get("flow") != flow:
        raise LearningRecordError(
            "MISSION_CHANGE_REQUIRES_CONFIRMATION",
            "mission_change data.flow must match the confirmed flow.",
            field="data",
        )
    previous_snapshot = data.get("previous_mission")
    if not isinstance(previous_snapshot, dict):
        raise LearningRecordError(
            "MISSION_PREVIOUS_SNAPSHOT_REQUIRED",
            "mission_change records require the previous Mission in data.previous_mission.",
            field="data",
        )
    if not mission_changed(previous_snapshot, mission_snapshot):
        raise LearningRecordError(
            "MISSION_CHANGE_UNCHANGED",
            "mission_change records require a Mission that actually changed.",
            field="data",
        )
    committed = load_json(subject_row["goal_json"], {})
    if mission_fields(mission_snapshot) != mission_fields(committed):
        raise LearningRecordError(
            "MISSION_SNAPSHOT_MISMATCH",
            "mission_change Mission snapshot does not match the Subject's committed Mission.",
            field="data",
        )


def _validate_references(
    con: sqlite3.Connection,
    subject_id: str,
    *,
    evidence_ids: list[str],
    session_ids: list[str],
    subtopic_ids: list[str],
    outcome_ids: list[str],
) -> None:
    referenced_subtopics = set(subtopic_ids)

    for subtopic_id in subtopic_ids:
        row = con.execute(
            "SELECT id FROM subtopics WHERE id = ? AND subject_id = ?",
            (subtopic_id, subject_id),
        ).fetchone()
        if row is None:
            raise LearningRecordError(
                "INVALID_SUBTOPIC",
                f"Subtopic '{subtopic_id}' not found in subject '{subject_id}'",
                field="subtopic_ids",
            )

    if outcome_ids:
        valid_outcomes: set[str] = set()
        for row in con.execute(
            "SELECT outcomes_json FROM subtopics WHERE subject_id = ?", (subject_id,)
        ).fetchall():
            outcomes = load_json(row["outcomes_json"], {})
            if isinstance(outcomes, dict):
                valid_outcomes.update(
                    str(key).strip()
                    for key, value in outcomes.items()
                    if isinstance(key, str) and key.strip() and value is not None
                )
        for outcome_id in outcome_ids:
            if outcome_id not in valid_outcomes:
                raise LearningRecordError(
                    "INVALID_OUTCOME",
                    f"Intended Outcome '{outcome_id}' not found in subject '{subject_id}'",
                    field="outcome_ids",
                )

    for session_id in session_ids:
        row = con.execute(
            "SELECT id FROM sessions WHERE id = ? AND subject_id = ?",
            (session_id, subject_id),
        ).fetchone()
        if row is None:
            raise LearningRecordError(
                "INVALID_SESSION",
                f"Session '{session_id}' not found in subject '{subject_id}'",
                field="session_ids",
            )

    for evidence_id in evidence_ids:
        row = con.execute(
            "SELECT evidence_id, subtopic_id FROM assessment_evidence WHERE evidence_id = ? AND subject_id = ?",
            (evidence_id, subject_id),
        ).fetchone()
        if row is None:
            raise LearningRecordError(
                "INVALID_EVIDENCE",
                f"Evidence '{evidence_id}' not found in subject '{subject_id}'",
                field="evidence_ids",
            )
        if referenced_subtopics and row["subtopic_id"] not in referenced_subtopics:
            raise LearningRecordError(
                "INVALID_EVIDENCE",
                (
                    f"Evidence '{evidence_id}' belongs to subtopic '{row['subtopic_id']}' "
                    "which is not referenced by this record"
                ),
                field="evidence_ids",
            )


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    number = int(row["record_number"])
    slug = str(row["slug"])
    provenance = load_json(row["provenance_json"], {})
    data = load_json(row["data_json"], {})
    return {
        "id": row["id"],
        "subject_id": row["subject_id"],
        "record_number": number,
        "slug": slug,
        "display_number": f"{number:04d}",
        "display_id": f"{number:04d}-{slug}",
        "title": row["title"],
        "what_learned": row["what_learned"],
        "teaching_implication": row["teaching_implication"],
        "evidence_ids": load_json(row["evidence_ids_json"], []),
        "session_ids": load_json(row["session_ids_json"], []),
        "subtopic_ids": load_json(row["subtopic_ids_json"], []),
        "outcome_ids": load_json(row["outcome_ids_json"], []),
        "record_type": row["record_type"],
        "source": row["source"],
        "status": row["status"],
        "superseded_by_id": row["superseded_by_id"],
        "supersedes_id": row["supersedes_id"],
        "author": row["author"],
        "provenance": provenance if isinstance(provenance, dict) else {},
        "data": data if isinstance(data, dict) else {},
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _record_summary(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": record["id"],
        "record_number": record["record_number"],
        "display_number": record["display_number"],
        "display_id": record["display_id"],
        "slug": record["slug"],
        "title": record["title"],
        "status": record["status"],
    }


def create_learning_record(
    con: sqlite3.Connection,
    subject_id: str,
    *,
    title: str,
    what_learned: str,
    teaching_implication: str,
    slug: str | None = None,
    record_type: str = "understanding",
    source: str = "agent",
    evidence_ids: Iterable[str] | None = None,
    session_ids: Iterable[str] | None = None,
    subtopic_ids: Iterable[str] | None = None,
    outcome_ids: Iterable[str] | None = None,
    author: str = "agent",
    provenance: dict[str, Any] | None = None,
    data: dict[str, Any] | None = None,
    supersedes_id: str | None = None,
    allow_mission_change: bool = True,
    require_support: bool = False,
    misconception_id: str | None = None,
    resolution: str | None = None,
    now_iso: str | None = None,
) -> dict[str, Any]:
    """Validate and persist one Learning Record atomically.

    Superseding creates a new numbered record and marks the prior active record
    superseded with a forward link in the same transaction.
    """
    subject_row = _ensure_subject(con, subject_id)
    if not allow_mission_change:
        if record_type == "mission_change":
            raise LearningRecordError(
                "MISSION_CHANGE_REQUIRES_CONFIRMATION",
                (
                    "Mission-change records are created only by the confirmed Subject "
                    "Mission/edit flow; do not bypass confirmation through this tool."
                ),
                field="record_type",
            )
        if source == "mission_change":
            raise LearningRecordError(
                "MISSION_CHANGE_REQUIRES_CONFIRMATION",
                (
                    "Mission-change records are created only by the confirmed Subject "
                    "Mission/edit flow; source='mission_change' is not allowed here."
                ),
                field="source",
            )
    cleaned_title = _clean_text(
        title, field="title", required=True, code="TITLE_REQUIRED", max_length=_MAX_TITLE
    )
    cleaned_what = _clean_text(
        what_learned,
        field="what_learned",
        required=True,
        code="WHAT_LEARNED_REQUIRED",
        max_length=_MAX_TEXT,
    )
    cleaned_implication = _clean_text(
        teaching_implication,
        field="teaching_implication",
        required=True,
        code="TEACHING_IMPLICATION_REQUIRED",
        max_length=_MAX_TEXT,
    )
    if record_type not in RECORD_TYPES:
        raise LearningRecordError(
            "INVALID_RECORD_TYPE",
            f"record_type must be one of: {', '.join(RECORD_TYPES)}",
            field="record_type",
        )
    if source not in RECORD_SOURCES:
        raise LearningRecordError(
            "INVALID_SOURCE",
            f"source must be one of: {', '.join(RECORD_SOURCES)}",
            field="source",
        )
    if record_type == "mission_change" and source != "mission_change":
        raise LearningRecordError(
            "INVALID_SOURCE",
            "record_type 'mission_change' requires source 'mission_change'.",
            field="source",
        )
    if source == "mission_change" and record_type != "mission_change":
        raise LearningRecordError(
            "INVALID_RECORD_TYPE",
            "source 'mission_change' requires record_type 'mission_change'.",
            field="record_type",
        )
    cleaned_author = _clean_text(
        author, field="author", required=False, code="VALIDATION_ERROR", max_length=120
    ) or "agent"
    cleaned_provenance = _json_object(provenance, field="provenance")
    cleaned_data = _json_object(data, field="data")
    clean_misconception = _clean_text(
        misconception_id,
        field="misconception_id",
        required=False,
        code="VALIDATION_ERROR",
        max_length=120,
    )
    clean_resolution = _clean_text(
        resolution,
        field="resolution",
        required=False,
        code="RESOLUTION_REQUIRED",
        max_length=_MAX_TEXT,
    )
    if record_type == "misconception_correction":
        if not clean_misconception:
            raise LearningRecordError(
                "VALIDATION_ERROR",
                "misconception_id is required for record_type 'misconception_correction'.",
                field="misconception_id",
            )
        if not clean_resolution:
            raise LearningRecordError(
                "RESOLUTION_REQUIRED",
                "resolution is required to resolve a misconception.",
                field="resolution",
            )
        cleaned_data = {
            **cleaned_data,
            "misconception_id": clean_misconception,
            "resolution": clean_resolution,
        }
    elif clean_misconception:
        raise LearningRecordError(
            "INVALID_RECORD_TYPE",
            "misconception_id requires record_type='misconception_correction'.",
            field="record_type",
        )
    elif clean_resolution:
        raise LearningRecordError(
            "VALIDATION_ERROR",
            "resolution requires misconception_id.",
            field="misconception_id",
        )
    if record_type == "mission_change":
        _validate_mission_change_details(
            subject_row,
            provenance=cleaned_provenance,
            data=cleaned_data,
        )
    cleaned_evidence = _clean_ids(evidence_ids, field="evidence_ids")
    cleaned_sessions = _clean_ids(session_ids, field="session_ids")
    cleaned_subtopics = _clean_ids(subtopic_ids, field="subtopic_ids")
    cleaned_outcomes = _clean_ids(outcome_ids, field="outcome_ids")
    if slug is not None and not isinstance(slug, str):
        raise LearningRecordError("VALIDATION_ERROR", "slug must be a string.", field="slug")
    cleaned_slug = slugify(slug if slug and slug.strip() else cleaned_title)
    prior_id = supersedes_id.strip() if isinstance(supersedes_id, str) else None
    if supersedes_id is not None and not prior_id:
        raise LearningRecordError(
            "VALIDATION_ERROR", "supersedes_id must be a non-empty identifier.", field="supersedes_id"
        )

    _validate_references(
        con,
        subject_id,
        evidence_ids=cleaned_evidence,
        session_ids=cleaned_sessions,
        subtopic_ids=cleaned_subtopics,
        outcome_ids=cleaned_outcomes,
    )
    if require_support and not cleaned_evidence and not cleaned_sessions:
        raise LearningRecordError(
            "SUPPORTING_EVIDENCE_REQUIRED",
            "A Learning Record requires at least one validated evidence_id or session_id.",
            field="evidence_ids",
        )

    nested = con.in_transaction
    savepoint = "create_learning_record"
    if nested:
        con.execute(f"SAVEPOINT {savepoint}")
    else:
        con.execute("BEGIN IMMEDIATE")
    try:
        prior_row = None
        if prior_id is not None:
            prior_row = con.execute(
                "SELECT * FROM learning_records WHERE id = ? AND subject_id = ?",
                (prior_id, subject_id),
            ).fetchone()
            if prior_row is None:
                raise LearningRecordError(
                    "LEARNING_RECORD_NOT_FOUND",
                    f"Learning Record '{prior_id}' not found in subject '{subject_id}'",
                    field="supersedes_id",
                )
            if prior_row["status"] == "superseded":
                raise LearningRecordError(
                    "ALREADY_SUPERSEDED",
                    f"Learning Record '{prior_id}' is already superseded.",
                    field="supersedes_id",
                )

        next_number = int(
            con.execute(
                "SELECT COALESCE(MAX(record_number), 0) + 1 FROM learning_records WHERE subject_id = ?",
                (subject_id,),
            ).fetchone()[0]
        )
        record_id = f"lr-{uuid.uuid4().hex[:12]}"
        now = now_iso or utc_now_iso()
        con.execute(
            """
            INSERT INTO learning_records (
                id, subject_id, record_number, slug, title,
                what_learned, teaching_implication,
                evidence_ids_json, session_ids_json, subtopic_ids_json, outcome_ids_json,
                record_type, source, status, superseded_by_id, supersedes_id,
                author, provenance_json, data_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', NULL, ?, ?, ?, ?, ?, ?)
            """,
            (
                record_id,
                subject_id,
                next_number,
                cleaned_slug,
                cleaned_title,
                cleaned_what,
                cleaned_implication,
                dump_json(cleaned_evidence),
                dump_json(cleaned_sessions),
                dump_json(cleaned_subtopics),
                dump_json(cleaned_outcomes),
                record_type,
                source,
                prior_id,
                cleaned_author,
                dump_json(cleaned_provenance),
                dump_json(cleaned_data),
                now,
                now,
            ),
        )
        if prior_id is not None:
            con.execute(
                """
                UPDATE learning_records
                SET status = 'superseded', superseded_by_id = ?, updated_at = ?
                WHERE id = ? AND subject_id = ?
                """,
                (record_id, now, prior_id, subject_id),
            )
        if not nested:
            con.commit()
        else:
            con.execute(f"RELEASE SAVEPOINT {savepoint}")
    except Exception:
        if not nested:
            con.rollback()
        else:
            con.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
            con.execute(f"RELEASE SAVEPOINT {savepoint}")
        raise

    row = con.execute("SELECT * FROM learning_records WHERE id = ?", (record_id,)).fetchone()
    return _row_to_dict(row)


def list_learning_records(
    con: sqlite3.Connection,
    subject_id: str,
    *,
    subtopic_id: str | None = None,
    outcome_id: str | None = None,
) -> list[dict[str, Any]]:
    _ensure_subject(con, subject_id)
    rows = con.execute(
        """
        SELECT * FROM learning_records
        WHERE subject_id = ?
        ORDER BY record_number ASC, id ASC
        """,
        (subject_id,),
    ).fetchall()
    records = [_row_to_dict(row) for row in rows]
    if subtopic_id is not None:
        records = [record for record in records if subtopic_id in record["subtopic_ids"]]
    if outcome_id is not None:
        records = [record for record in records if outcome_id in record["outcome_ids"]]
    return records


def get_learning_record(
    con: sqlite3.Connection,
    subject_id: str,
    record_id: str,
) -> dict[str, Any]:
    _ensure_subject(con, subject_id)
    row = con.execute(
        "SELECT * FROM learning_records WHERE id = ? AND subject_id = ?",
        (record_id, subject_id),
    ).fetchone()
    if row is None:
        raise LearningRecordError(
            "LEARNING_RECORD_NOT_FOUND",
            f"Learning Record '{record_id}' not found in subject '{subject_id}'",
            field="record_id",
        )
    return _row_to_dict(row)


def get_learning_record_detail(
    con: sqlite3.Connection,
    subject_id: str,
    record_id: str,
) -> dict[str, Any]:
    record = get_learning_record(con, subject_id, record_id)
    rows = con.execute(
        "SELECT * FROM learning_records WHERE subject_id = ? ORDER BY record_number ASC",
        (subject_id,),
    ).fetchall()
    by_id = {str(row["id"]): _row_to_dict(row) for row in rows}
    superseded_by = (
        by_id.get(str(record["superseded_by_id"])) if record["superseded_by_id"] else None
    )
    supersedes = by_id.get(str(record["supersedes_id"])) if record["supersedes_id"] else None

    oldest = record
    seen = {str(record["id"])}
    while oldest["supersedes_id"] and str(oldest["supersedes_id"]) in by_id:
        parent_id = str(oldest["supersedes_id"])
        if parent_id in seen:
            break
        seen.add(parent_id)
        oldest = by_id[parent_id]
    chain: list[dict[str, Any]] = []
    cursor: dict[str, Any] | None = oldest
    chain_seen: set[str] = set()
    while cursor is not None and str(cursor["id"]) not in chain_seen:
        chain_seen.add(str(cursor["id"]))
        chain.append(_record_summary(cursor))
        next_id = cursor["superseded_by_id"]
        cursor = by_id.get(str(next_id)) if next_id else None

    return {
        **record,
        "superseded_by": _record_summary(superseded_by) if superseded_by else None,
        "supersedes": _record_summary(supersedes) if supersedes else None,
        "chain": chain,
    }


def resolve_misconception(
    con: sqlite3.Connection,
    subject_id: str,
    misconception_id: str,
    *,
    resolution: str,
    learning_record_id: str,
    now_iso: str | None = None,
) -> dict[str, Any]:
    """Mark an open misconception resolved with its resolution note and Learning Record link."""
    _ensure_subject(con, subject_id)
    clean_id = (misconception_id or "").strip() if isinstance(misconception_id, str) else ""
    if not clean_id:
        raise LearningRecordError(
            "MISCONCEPTION_NOT_FOUND", "misconception_id is required.", field="misconception_id"
        )
    clean_resolution = _clean_text(
        resolution,
        field="resolution",
        required=True,
        code="RESOLUTION_REQUIRED",
        max_length=_MAX_TEXT,
    )
    record_ref = (learning_record_id or "").strip() if isinstance(learning_record_id, str) else ""
    if not record_ref:
        raise LearningRecordError(
            "LEARNING_RECORD_NOT_FOUND",
            "learning_record_id is required to resolve a misconception.",
            field="learning_record_id",
        )
    row = con.execute(
        "SELECT * FROM misconceptions WHERE id = ? AND subject_id = ?",
        (clean_id, subject_id),
    ).fetchone()
    if row is None:
        raise LearningRecordError(
            "MISCONCEPTION_NOT_FOUND",
            f"Misconception '{clean_id}' not found in subject '{subject_id}'",
            field="misconception_id",
        )
    if row["status"] == "resolved":
        raise LearningRecordError(
            "MISCONCEPTION_ALREADY_RESOLVED",
            f"Misconception '{clean_id}' is already resolved.",
            field="misconception_id",
        )
    record = con.execute(
        "SELECT * FROM learning_records WHERE id = ? AND subject_id = ?",
        (record_ref, subject_id),
    ).fetchone()
    if record is None:
        raise LearningRecordError(
            "LEARNING_RECORD_NOT_FOUND",
            f"Learning Record '{record_ref}' not found in subject '{subject_id}'",
            field="learning_record_id",
        )
    if record["status"] != "active":
        raise LearningRecordError(
            "LEARNING_RECORD_NOT_ACTIVE",
            f"Learning Record '{record_ref}' is not active.",
            field="learning_record_id",
        )
    if record["record_type"] != "misconception_correction":
        raise LearningRecordError(
            "INVALID_MISCONCEPTION_RECORD",
            "A resolved misconception must link to a misconception_correction Learning Record.",
            field="learning_record_id",
        )
    record_subtopics = load_json(record["subtopic_ids_json"], [])
    if (
        isinstance(record_subtopics, list)
        and record_subtopics
        and row["subtopic_id"] not in record_subtopics
    ):
        raise LearningRecordError(
            "MISCONCEPTION_SUBTOPIC_MISMATCH",
            (
                f"Misconception '{clean_id}' belongs to subtopic '{row['subtopic_id']}' "
                "which is not referenced by the linked Learning Record"
            ),
            field="misconception_id",
        )
    now = now_iso or utc_now_iso()
    updated = con.execute(
        """
        UPDATE misconceptions
        SET status = 'resolved', resolved_at = ?, resolution = ?,
            learning_record_id = ?, updated_at = ?
        WHERE id = ? AND subject_id = ? AND status = 'open'
        """,
        (now, clean_resolution, record_ref, now, clean_id, subject_id),
    )
    if updated.rowcount != 1:
        raise LearningRecordError(
            "MISCONCEPTION_ALREADY_RESOLVED",
            f"Misconception '{clean_id}' is already resolved.",
            field="misconception_id",
        )
    return {
        "id": clean_id,
        "subject_id": subject_id,
        "subtopic_id": str(row["subtopic_id"]),
        "text": str(row["text"]),
        "status": "resolved",
        "remediation": row["remediation"],
        "resolution": clean_resolution,
        "resolved_at": now,
        "learning_record_id": record_ref,
        "created_at": str(row["created_at"]),
        "updated_at": now,
    }


def _summarize_mission_shift(previous: dict[str, Any], proposed: dict[str, Any]) -> str:
    previous_fields = mission_fields(previous)
    proposed_fields = mission_fields(proposed)
    parts: list[str] = []
    if previous_fields["why"] != proposed_fields["why"]:
        parts.append(
            f"Mission why shifted from '{previous_fields['why'] or 'not yet recorded'}' "
            f"to '{proposed_fields['why'] or 'not yet recorded'}'."
        )
    labels = {
        "success_looks_like": "Success looks like",
        "constraints": "Constraints",
        "out_of_scope": "Out of scope",
    }
    for field, label in labels.items():
        if previous_fields[field] != proposed_fields[field]:
            if proposed_fields[field]:
                parts.append(f"{label} now includes: {'; '.join(proposed_fields[field])}.")
            else:
                parts.append(f"{label} is now empty.")
    if not parts:
        parts.append("Mission fields were confirmed with updated direction.")
    text = " ".join(parts)
    return text if len(text) <= _MAX_TEXT else text[: _MAX_TEXT - 1].rstrip() + "…"


def record_confirmed_mission_change(
    con: sqlite3.Connection,
    subject_id: str,
    *,
    previous_goal: dict[str, Any],
    proposed_goal: dict[str, Any],
    flow: str,
    failure_message: str,
    edit_id: str | None = None,
    now_iso: str | None = None,
) -> dict[str, Any] | None:
    """Record a confirmed Mission shift, or no-op when the Mission is unchanged."""
    if not mission_changed(previous_goal, proposed_goal):
        return None
    try:
        return create_mission_change_record(
            con,
            subject_id,
            previous_goal=previous_goal,
            proposed_goal=proposed_goal,
            flow=flow,
            edit_id=edit_id,
            now_iso=now_iso,
        )
    except (LearningRecordError, sqlite3.Error) as exc:
        raise ApiProblem(
            500,
            "MISSION_RECORD_WRITE_FAILED",
            failure_message,
        ) from exc


def create_mission_change_record(
    con: sqlite3.Connection,
    subject_id: str,
    *,
    previous_goal: dict[str, Any],
    proposed_goal: dict[str, Any],
    flow: str,
    edit_id: str | None = None,
    now_iso: str | None = None,
) -> dict[str, Any] | None:
    """Persist the Learning Record for a confirmed Subject Mission shift."""
    proposed_fields = mission_fields(proposed_goal)
    previous_fields = mission_fields(previous_goal)
    cleared = not mission_is_defined(proposed_goal)
    if cleared:
        title = "Mission shift: Mission cleared"
        teaching_implication = (
            "The Subject Mission was cleared; future teaching should not assume the previous "
            "success criteria, constraints, or out-of-scope exclusions until a new Mission is confirmed."
        )
    else:
        why = proposed_fields["why"] or "updated Mission"
        title = f"Mission shift: {why}"
        teaching_implication = (
            "Future teaching follows the updated Mission: prioritize the new success criteria, "
            "respect constraints, and keep out-of-scope material excluded."
        )
    if len(title) > _MAX_TITLE:
        title = title[: _MAX_TITLE - 1].rstrip() + "…"
    provenance: dict[str, Any] = {"flow": flow, "subject_id": subject_id}
    if edit_id:
        provenance["edit_id"] = edit_id
    data: dict[str, Any] = {
        "flow": flow,
        "mission": proposed_fields,
        "previous_mission": previous_fields,
        "mission_markdown": render_mission_markdown(proposed_goal),
    }
    if edit_id:
        data["edit_id"] = edit_id
    prior_row = con.execute(
        """
        SELECT id FROM learning_records
        WHERE subject_id = ? AND record_type = 'mission_change' AND status = 'active'
        ORDER BY record_number DESC
        LIMIT 1
        """,
        (subject_id,),
    ).fetchone()
    supersedes_id = str(prior_row["id"]) if prior_row is not None else None
    return create_learning_record(
        con,
        subject_id,
        title=title,
        what_learned=_summarize_mission_shift(previous_goal, proposed_goal),
        teaching_implication=teaching_implication,
        record_type="mission_change",
        source="mission_change",
        author="mission_flow",
        provenance=provenance,
        data=data,
        supersedes_id=supersedes_id,
        now_iso=now_iso,
    )
