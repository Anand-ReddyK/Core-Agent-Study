"""AI-assisted edits for existing Subjects: live snapshots, staged diffs, and atomic apply.

Edit sessions reuse the persisted Subject Draft tables and Builder runtime. They
are stored in ``subject_drafts`` with status ``editing``/``applied`` and edit
metadata in ``research_json['edit']`` so no schema migration or second
conversation table is needed. Live Subjects remain untouched until Apply.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Any
import uuid

from app.db import connect_db, dump_json, load_json, utc_now_iso
from app.errors import ApiProblem
from app.features.subject_authoring.drafts import (
    _append_message_tx,
    _canonical_json,
    _fetch_draft_row,
    _load_draft_document,
    _read_provenance_maps,
    _read_record_for_source,
    _subject_response_for_id,
    apply_section_value,
    build_creation_handoff,
    load_draft_state,
    normalize_draft_document,
    save_handoff,
    scope_signature,
)
from app.features.subject_authoring.subject_import import (
    normalize_onboarding_draft,
    parse_subject_import_request,
    validate_subject_document_references,
)
from app.routers.common import dedupe_preserve_order, replace_list_rows
from app.schemas import SubjectImportRequest

_SOURCE_COMPARE_KEYS = (
    "id",
    "title",
    "url",
    "authority_type",
    "evidence_quality",
    "status",
    "accessed_at",
    "reviewed_at",
    "review_by",
    "implementation",
    "license_name",
    "legacy",
    "apis",
    "capabilities",
    "topics",
)
_SOURCE_META_KEYS = ("read", "local_path", "snippet", "kind", "provenance")
_SUBJECT_DIFF_LABELS = {
    "title": "Subject title",
    "description": "Description",
    "order_index": "Order index",
    "goal": "Subject Goal",
    "cadence": "Study Cadence",
    "milestones": "Mastery Milestones",
    "id": "Subject ID",
}


def _load_subject_snapshot(con: sqlite3.Connection, subject_id: str) -> tuple[dict[str, Any], str]:
    """Return the normalized live Subject document and a raw configuration fingerprint."""
    subject_row = con.execute("SELECT * FROM subjects WHERE id = ?", (subject_id,)).fetchone()
    if subject_row is None:
        raise ApiProblem(404, "SUBJECT_NOT_FOUND", f"Subject '{subject_id}' not found.")
    subject_raw = {
        "id": subject_row["id"],
        "title": subject_row["title"],
        "description": subject_row["description"],
        "order_index": int(subject_row["order_index"]),
        "goal": load_json(subject_row["goal_json"], {}),
        "cadence": load_json(subject_row["cadence_json"], {}),
        "milestones": load_json(subject_row["milestones_json"], []),
    }

    topic_rows = con.execute(
        "SELECT * FROM topics WHERE subject_id = ? ORDER BY order_index ASC, title ASC, id ASC",
        (subject_id,),
    ).fetchall()
    subtopic_rows = con.execute(
        "SELECT * FROM subtopics WHERE subject_id = ? ORDER BY topic_id ASC, order_index ASC, title ASC, id ASC",
        (subject_id,),
    ).fetchall()
    progress_map = {
        row["subtopic_id"]: row
        for row in con.execute(
            "SELECT subtopic_id, archived FROM progress_subtopics WHERE subject_id = ?",
            (subject_id,),
        ).fetchall()
    }
    prereq_map: dict[str, list[str]] = {}
    for row in con.execute(
        """
        SELECT p.subtopic_id, p.prerequisite_id
        FROM subtopic_prerequisites p
        JOIN subtopics s ON s.id = p.subtopic_id
        WHERE s.subject_id = ?
        ORDER BY p.subtopic_id ASC, p.position ASC, p.prerequisite_id ASC
        """,
        (subject_id,),
    ).fetchall():
        prereq_map.setdefault(row["subtopic_id"], []).append(row["prerequisite_id"])

    subtopics_by_topic: dict[str, list[dict[str, Any]]] = {}
    for row in subtopic_rows:
        subtopics_by_topic.setdefault(row["topic_id"], []).append(
            {
                "id": row["id"],
                "title": row["title"],
                "description": row["description"],
                "order_index": int(row["order_index"]),
                "tier": row["tier"],
                "outcomes": load_json(row["outcomes_json"], {}),
                "source_ids": load_json(row["source_ids_json"], []),
                "prerequisites": prereq_map.get(row["id"], []),
                "archived": bool(progress_map[row["id"]]["archived"])
                if row["id"] in progress_map
                else False,
            }
        )
    topics_raw = [
        {
            "id": row["id"],
            "title": row["title"],
            "description": row["description"],
            "order_index": int(row["order_index"]),
            "subtopics": subtopics_by_topic.get(row["id"], []),
        }
        for row in topic_rows
    ]

    source_rows = con.execute(
        """
        SELECT s.*, ss.position AS link_position
        FROM sources s
        JOIN source_subjects ss ON ss.source_id = s.id
        WHERE ss.subject_id = ?
        ORDER BY ss.position ASC, s.id ASC
        """,
        (subject_id,),
    ).fetchall()
    source_children: dict[str, dict[str, list[str]]] = {}
    for table, key, column in (
        ("source_apis", "apis", "api"),
        ("source_capabilities", "capabilities", "capability"),
        ("source_topics", "topics", "topic"),
    ):
        mapping: dict[str, list[str]] = {}
        for row in con.execute(
            f"""
            SELECT {table}.source_id, {table}.{column} AS value
            FROM {table}
            JOIN source_subjects ss ON ss.source_id = {table}.source_id
            WHERE ss.subject_id = ?
            ORDER BY {table}.source_id ASC, {table}.position ASC
            """,
            (subject_id,),
        ).fetchall():
            mapping.setdefault(row["source_id"], []).append(row["value"])
        source_children[key] = mapping
    sources_raw: list[dict[str, Any]] = []
    for row in source_rows:
        sid = row["id"]
        data = load_json(row["data_json"], {})
        if not isinstance(data, dict):
            data = {}
        entry: dict[str, Any] = {
            "id": sid,
            "authority_type": row["authority_type"],
            "evidence_quality": row["evidence_quality"],
            "status": row["status"],
            "title": row["title"],
            "url": row["url"],
            "accessed_at": row["accessed_at"],
            "reviewed_at": row["reviewed_at"],
            "review_by": row["review_by"],
            "implementation": row["implementation"],
            "license_name": row["license_name"],
            "legacy": bool(row["legacy"]),
            "apis": source_children["apis"].get(sid, []),
            "capabilities": source_children["capabilities"].get(sid, []),
            "topics": source_children["topics"].get(sid, []),
        }
        for key in _SOURCE_META_KEYS:
            if key in data:
                entry[key] = data[key]
        sources_raw.append(entry)

    doc = normalize_draft_document(
        subject_raw, topics_raw, sources_raw, previous_sources=sources_raw
    )
    fingerprint_payload = {
        "subject": subject_raw,
        "topics": topics_raw,
        "sources": sources_raw,
    }
    fingerprint = hashlib.sha256(
        _canonical_json(fingerprint_payload).encode("utf-8")
    ).hexdigest()
    return doc, fingerprint


def _load_edit_context(
    con: sqlite3.Connection,
    subject_id: str,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Load the latest handoff and read-source context for an existing Subject."""
    rows = con.execute(
        """
        SELECT * FROM subject_drafts
        WHERE created_subject_id = ? AND status IN ('created', 'applied')
        ORDER BY updated_at DESC, created_at DESC
        """,
        (subject_id,),
    ).fetchall()
    handoff: dict[str, Any] | None = None
    for row in rows:
        raw = load_json(row["handoff_json"], None) if row["handoff_json"] else None
        if isinstance(raw, dict):
            handoff = raw
            break
    read_by_key: dict[str, dict[str, Any]] = {}
    for row in reversed(rows):
        research = load_json(row["research_json"], {})
        if not isinstance(research, dict):
            continue
        for item in research.get("read_sources") or []:
            if not isinstance(item, Mapping):
                continue
            key = str(item.get("source_id") or item.get("id") or item.get("url") or "").strip()
            if key:
                read_by_key[key] = dict(item)
    if isinstance(handoff, dict):
        for src in handoff.get("sources") or []:
            if not isinstance(src, Mapping) or not src.get("read"):
                continue
            sid = str(src.get("id") or "").strip()
            if not sid or sid in read_by_key:
                continue
            entry = {
                "source_id": sid,
                "id": sid,
                "title": src.get("title") or sid,
                "url": src.get("url"),
                "excerpt": "",
            }
            read_by_key[sid] = entry
    return handoff, list(read_by_key.values())


def _mark_doc_sources_read(
    doc: dict[str, Any],
    read_sources: list[Mapping[str, Any]],
    handoff: Mapping[str, Any] | None,
) -> None:
    read_ids = {
        str(item.get("source_id") or item.get("id") or "").strip()
        for item in read_sources
        if isinstance(item, Mapping) and str(item.get("source_id") or item.get("id") or "").strip()
    }
    read_urls = {
        str(item.get("url")).strip()
        for item in read_sources
        if isinstance(item, Mapping) and isinstance(item.get("url"), str) and item["url"].strip()
    }
    if isinstance(handoff, Mapping):
        for src in handoff.get("sources") or []:
            if not isinstance(src, Mapping) or not src.get("read"):
                continue
            sid = str(src.get("id") or "").strip()
            url = str(src.get("url") or "").strip()
            if sid:
                read_ids.add(sid)
            if url:
                read_urls.add(url)
    for src in doc.get("sources") or []:
        if not isinstance(src, dict):
            continue
        sid = str(src.get("id") or "").strip()
        url = str(src.get("url") or "").strip()
        if (sid and sid in read_ids) or (url and url in read_urls):
            src["read"] = True


def create_edit_draft(
    db_path: Path,
    subject_id: str,
    *,
    provider_id: str | None = None,
    model_id: str | None = None,
    local_paths: list[str] | None = None,
    use_web_search: bool | None = None,
    prompt: str | None = None,
) -> dict[str, Any]:
    """Create a persisted edit session from the live Subject configuration."""
    subject_id = subject_id.strip()
    if not subject_id:
        raise ApiProblem(400, "SUBJECT_REQUIRED", "A Subject ID is required to start an edit.")
    edit_id = f"edit-{uuid.uuid4().hex[:12]}"
    ts = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            doc, fingerprint = _load_subject_snapshot(con, subject_id)
            handoff, read_sources = _load_edit_context(con, subject_id)
            _mark_doc_sources_read(doc, read_sources, handoff)
            if handoff is None:
                # Existing Subjects created before #45 have no stored creation
                # draft; a live-configuration handoff keeps the Builder grounded.
                subject = doc.get("subject") or {}
                handoff = {
                    "subject_id": subject_id,
                    "created_at": ts,
                    "goal": subject.get("goal"),
                    "cadence": subject.get("cadence"),
                    "milestones": [
                        {
                            "id": item.get("id"),
                            "label": item.get("label"),
                            "default_level": item.get("default_level"),
                        }
                        for item in subject.get("milestones") or []
                        if isinstance(item, Mapping)
                    ],
                    "topics": [
                        {
                            "id": topic.get("id"),
                            "title": topic.get("title"),
                            "subtopic_ids": [
                                sub.get("id")
                                for sub in topic.get("subtopics") or []
                                if isinstance(sub, Mapping)
                            ],
                        }
                        for topic in doc.get("topics") or []
                        if isinstance(topic, Mapping)
                    ],
                    "accepted_recommendations": [],
                    "sources": [
                        {
                            "id": src.get("id"),
                            "title": src.get("title"),
                            "url": src.get("url"),
                            "read": bool(src.get("read")),
                            "authority_type": src.get("authority_type"),
                            "evidence_quality": src.get("evidence_quality"),
                        }
                        for src in doc.get("sources") or []
                        if isinstance(src, Mapping)
                    ],
                }
            research: dict[str, Any] = {
                "mode": "edit",
                "edit": {
                    "subject_id": subject_id,
                    "base_document": doc,
                    "base_fingerprint": fingerprint,
                    "started_at": ts,
                },
                "grounding_ready": bool(read_sources),
                "read_sources": read_sources,
                "search_sources": doc.get("sources") or [],
                "search_errors": [],
                "search_primary_ok": bool(read_sources),
                "local_paths": list(local_paths or []),
                "use_web_search": True if use_web_search is None else bool(use_web_search),
                "query": None,
                "scope_signature": scope_signature(doc),
            }
            con.execute(
                """
                INSERT INTO subject_drafts (
                    id, thread_id, status, revision, draft_json, research_json,
                    handoff_json, created_subject_id, provider_id, model_id,
                    created_at, updated_at, created_subject_at
                ) VALUES (?, ?, 'editing', 1, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
                """,
                (
                    edit_id,
                    edit_id,
                    dump_json(doc),
                    dump_json(research),
                    dump_json(handoff),
                    subject_id,
                    provider_id,
                    model_id,
                    ts,
                    ts,
                ),
            )
            if prompt and prompt.strip():
                _append_message_tx(
                    con,
                    edit_id,
                    "user",
                    prompt.strip(),
                    {"source": "edit_prompt"},
                    ts,
                )
    state = load_draft_state(db_path, edit_id)
    assert state is not None
    return state


def list_edit_states(
    db_path: Path,
    *,
    subject_id: str | None = None,
    status: str | None = None,
    limit: int = 30,
) -> list[dict[str, Any]]:
    with closing(connect_db(db_path)) as con:
        clauses = ["status IN ('editing', 'applied')"]
        params: list[Any] = []
        if subject_id:
            clauses.append("created_subject_id = ?")
            params.append(subject_id)
        if status:
            normalized = "editing" if status == "draft" else status
            clauses.append("status = ?")
            params.append(normalized)
        params.append(max(1, min(limit, 100)))
        rows = con.execute(
            f"""
            SELECT id FROM subject_drafts
            WHERE {' AND '.join(clauses)}
            ORDER BY updated_at DESC, created_at DESC LIMIT ?
            """,
            params,
        ).fetchall()
    states: list[dict[str, Any]] = []
    for row in rows:
        state = load_draft_state(db_path, row["id"])
        if state is not None:
            states.append(state)
    return states


def _subtopic_has_history(con: sqlite3.Connection, subtopic_id: str) -> bool:
    prog = con.execute(
        "SELECT * FROM progress_subtopics WHERE subtopic_id = ?", (subtopic_id,)
    ).fetchone()
    if prog is not None:
        if int(prog["archived"]):
            return True
        if (
            float(prog["mastery"] or 0) > 0
            or float(prog["confidence"] or 0) > 0
            or int(prog["study_sessions"] or 0) > 0
            or int(prog["assessments"] or 0) > 0
            or int(prog["lapses"] or 0) > 0
            or int(prog["total_hints"] or 0) > 0
            or int(prog["recall_streak"] or 0) > 0
            or prog["last_studied_at"]
            or prog["last_assessed_at"]
            or prog["last_score"] is not None
            or prog["next_review_at"]
        ):
            return True
    for table, column in (
        ("assessment_evidence", "subtopic_id"),
        ("notes", "subtopic_id"),
        ("knowledge_packs", "subtopic_id"),
        ("teaching_anchors", "subtopic_id"),
        ("visual_artifacts", "subtopic_id"),
        ("lesson_pages", "subtopic_id"),
        ("flashcards", "subtopic_id"),
        ("session_summaries", "subtopic_id"),
        ("glossary_used_in", "subtopic_id"),
        ("glossary_terms", "introduced_subtopic_id"),
    ):
        row = con.execute(
            f"SELECT 1 FROM {table} WHERE {column} = ? LIMIT 1", (subtopic_id,)
        ).fetchone()
        if row is not None:
            return True
    target_like = f'%"{subtopic_id}"%'
    row = con.execute(
        "SELECT 1 FROM sessions WHERE targets_json LIKE ? LIMIT 1", (target_like,)
    ).fetchone()
    return row is not None


def _source_compare_value(src: Mapping[str, Any]) -> dict[str, Any]:
    return {key: src.get(key) for key in _SOURCE_COMPARE_KEYS if key in src}


def compute_edit_diff(
    base_doc: Mapping[str, Any],
    work_doc: Mapping[str, Any],
    *,
    con: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    """Return reviewable changes from the live base configuration to the staged draft."""
    changes: list[dict[str, Any]] = []
    base_subject = base_doc.get("subject") or {}
    work_subject = work_doc.get("subject") or {}
    for field in ("id", "title", "description", "order_index", "goal", "cadence", "milestones"):
        before = base_subject.get(field)
        after = work_subject.get(field)
        if _canonical_json(before) == _canonical_json(after):
            continue
        changes.append(
            {
                "kind": "subject",
                "action": "updated",
                "path": f"subject.{field}",
                "label": _SUBJECT_DIFF_LABELS.get(field, field),
                "before": before,
                "after": after,
            }
        )

    base_topics = {
        str(topic.get("id") or ""): topic
        for topic in base_doc.get("topics") or []
        if isinstance(topic, Mapping)
    }
    work_topics = {
        str(topic.get("id") or ""): topic
        for topic in work_doc.get("topics") or []
        if isinstance(topic, Mapping)
    }
    base_topic_meta = {
        tid: {k: v for k, v in topic.items() if k != "subtopics"}
        for tid, topic in base_topics.items()
    }
    work_topic_meta = {
        tid: {k: v for k, v in topic.items() if k != "subtopics"}
        for tid, topic in work_topics.items()
    }
    for tid in sorted(base_topic_meta.keys() | work_topic_meta.keys()):
        before = base_topic_meta.get(tid)
        after = work_topic_meta.get(tid)
        if before is None and after is not None:
            changes.append(
                {
                    "kind": "topic",
                    "action": "added",
                    "id": tid,
                    "title": after.get("title") or tid,
                    "after": after,
                }
            )
        elif after is None and before is not None:
            changes.append(
                {
                    "kind": "topic",
                    "action": "removed",
                    "id": tid,
                    "title": before.get("title") or tid,
                    "before": before,
                }
            )
        elif _canonical_json(before) != _canonical_json(after):
            changes.append(
                {
                    "kind": "topic",
                    "action": "updated",
                    "id": tid,
                    "title": (after or {}).get("title") or tid,
                    "before": before,
                    "after": after,
                }
            )

    def flatten_subs(topics: Mapping[str, Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = {}
        for tid, topic in topics.items():
            for sub in topic.get("subtopics") or []:
                if isinstance(sub, Mapping):
                    sid = str(sub.get("id") or "")
                    if sid:
                        result[sid] = {**dict(sub), "topic_id": tid}
        return result

    base_subs = flatten_subs(base_topics)
    work_subs = flatten_subs(work_topics)
    for sid in sorted(base_subs.keys() | work_subs.keys()):
        before = base_subs.get(sid)
        after = work_subs.get(sid)
        if before is None and after is not None:
            changes.append(
                {
                    "kind": "subtopic",
                    "action": "added",
                    "id": sid,
                    "topic_id": after.get("topic_id"),
                    "title": after.get("title") or sid,
                    "after": after,
                }
            )
        elif after is None and before is not None:
            archived = _subtopic_has_history(con, sid) if con is not None else None
            changes.append(
                {
                    "kind": "subtopic",
                    "action": "removed",
                    "id": sid,
                    "topic_id": before.get("topic_id"),
                    "title": before.get("title") or sid,
                    "before": before,
                    "archived_on_apply": archived,
                }
            )
        elif _canonical_json(before) != _canonical_json(after):
            changes.append(
                {
                    "kind": "subtopic",
                    "action": "updated",
                    "id": sid,
                    "topic_id": (after or {}).get("topic_id") or (before or {}).get("topic_id"),
                    "title": (after or {}).get("title") or sid,
                    "before": before,
                    "after": after,
                }
            )

    base_sources = {
        str(src.get("id") or ""): src
        for src in base_doc.get("sources") or []
        if isinstance(src, Mapping) and src.get("id")
    }
    for src in work_doc.get("sources") or []:
        if not isinstance(src, Mapping) or not src.get("id"):
            continue
        sid = str(src["id"])
        before = base_sources.get(sid)
        if before is None:
            changes.append(
                {
                    "kind": "source",
                    "action": "added",
                    "id": sid,
                    "title": src.get("title") or sid,
                    "after": dict(src),
                }
            )
        elif _canonical_json(_source_compare_value(before)) != _canonical_json(
            _source_compare_value(src)
        ):
            changes.append(
                {
                    "kind": "source",
                    "action": "updated",
                    "id": sid,
                    "title": src.get("title") or sid,
                    "before": _source_compare_value(before),
                    "after": _source_compare_value(src),
                }
            )

    counts: dict[str, int] = {}
    for change in changes:
        kind = str(change["kind"])
        counts[kind] = counts.get(kind, 0) + 1
    return {"changes": changes, "has_changes": bool(changes), "counts": counts}


def load_edit_state_projection(
    db_path: Path,
    *,
    draft_id: str,
    status: str,
    doc: Mapping[str, Any],
    edit_meta: Mapping[str, Any],
    created_subject_id: str | None = None,
) -> dict[str, Any]:
    """Project edit-specific mode, diff, and apply readiness for a draft state."""
    base_doc = edit_meta.get("base_document")
    diff: dict[str, Any] = {"changes": [], "has_changes": False, "counts": {}}
    if isinstance(base_doc, Mapping):
        with closing(connect_db(db_path)) as diff_con:
            diff = compute_edit_diff(dict(base_doc), dict(doc), con=diff_con)
    return {
        "mode": "edit",
        "edit_id": draft_id,
        "subject_id": str(edit_meta.get("subject_id") or created_subject_id or ""),
        "base_draft": base_doc,
        "base_fingerprint": edit_meta.get("base_fingerprint"),
        "diff": diff,
        "has_changes": bool(diff.get("has_changes")),
        "can_apply": status == "editing" and bool(diff.get("has_changes")),
    }


def validate_edit_document(
    con: sqlite3.Connection,
    subject_id: str,
    doc: Mapping[str, Any],
) -> list[str]:
    """Validate a staged Subject edit against schema, DAG, uniqueness, and source links."""
    errors: list[str] = []
    raw_subject = dict(doc.get("subject") or {})
    if str(raw_subject.get("id") or "").strip() != subject_id:
        errors.append("Subject ID cannot change while editing an existing Subject.")

    import_req, parse_errors = parse_subject_import_request(
        raw_subject,
        doc.get("topics") if isinstance(doc.get("topics"), list) else [],
        doc.get("sources") if isinstance(doc.get("sources"), list) else [],
    )
    if import_req is None:
        return errors + parse_errors
    linked_sources = {
        str(row["source_id"])
        for row in con.execute(
            "SELECT source_id FROM source_subjects WHERE subject_id = ?", (subject_id,)
        ).fetchall()
    }
    errors.extend(
        validate_subject_document_references(
            con,
            import_req,
            subject_id=subject_id,
            extra_allowed_source_ids=linked_sources,
        )
    )
    return errors


def _apply_subject_document_tx(
    con: sqlite3.Connection,
    subject_id: str,
    base_doc: Mapping[str, Any],
    work_doc: Mapping[str, Any],
    ts: str,
) -> None:
    work_raw_sources = [
        dict(src) for src in work_doc.get("sources") or [] if isinstance(src, Mapping)
    ]
    normalized_subject, normalized_topics, normalized_sources = normalize_onboarding_draft(
        dict(work_doc.get("subject") or {}),
        [t for t in work_doc.get("topics") or [] if isinstance(t, Mapping)],
        work_raw_sources,
    )
    con.execute(
        """
        UPDATE subjects
        SET title = ?, description = ?, order_index = ?,
            goal_json = ?, cadence_json = ?, milestones_json = ?, updated_at = ?
        WHERE id = ?
        """,
        (
            normalized_subject["title"],
            normalized_subject["description"],
            normalized_subject["order_index"],
            dump_json(normalized_subject["goal"]),
            dump_json(normalized_subject["cadence"]),
            dump_json(normalized_subject["milestones"]),
            ts,
            subject_id,
        ),
    )

    base_topics = {
        str(topic.get("id") or ""): topic
        for topic in base_doc.get("topics") or []
        if isinstance(topic, Mapping)
    }
    base_subs: dict[str, tuple[str, Mapping[str, Any]]] = {}
    for tid, topic in base_topics.items():
        for sub in topic.get("subtopics") or []:
            if isinstance(sub, Mapping) and sub.get("id"):
                base_subs[str(sub["id"])] = (tid, sub)

    work_topics = {
        str(topic.get("id") or ""): topic
        for topic in work_doc.get("topics") or []
        if isinstance(topic, Mapping)
    }
    work_subs: dict[str, tuple[str, dict[str, Any]]] = {}
    for tid, topic in work_topics.items():
        for sub in topic.get("subtopics") or []:
            if isinstance(sub, Mapping) and sub.get("id"):
                work_subs[str(sub["id"])] = (tid, dict(sub))

    # Ensure work topics exist/update before subtopics reference them.
    normalized_topic_map = {str(topic["id"]): topic for topic in normalized_topics}
    for tid in work_topics:
        topic = normalized_topic_map.get(tid) or work_topics[tid]
        existing = con.execute(
            "SELECT id FROM topics WHERE id = ? AND subject_id = ?", (tid, subject_id)
        ).fetchone()
        if existing is not None:
            con.execute(
                """
                UPDATE topics
                SET title = ?, description = ?, order_index = ?, updated_at = ?
                WHERE id = ? AND subject_id = ?
                """,
                (
                    str(topic.get("title") or ""),
                    str(topic.get("description") or ""),
                    int(topic.get("order_index") or 0),
                    ts,
                    tid,
                    subject_id,
                ),
            )
        else:
            con.execute(
                """
                INSERT INTO topics (
                    id, subject_id, title, description, order_index, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tid,
                    subject_id,
                    str(topic.get("title") or ""),
                    str(topic.get("description") or ""),
                    int(topic.get("order_index") or 0),
                    ts,
                    ts,
                ),
            )

    normalized_sub_map: dict[str, tuple[str, dict[str, Any]]] = {}
    for topic in normalized_topics:
        tid = str(topic["id"])
        for sub in topic.get("subtopics") or []:
            normalized_sub_map[str(sub["id"])] = (tid, sub)

    for sid, (tid, _sub) in work_subs.items():
        norm_tid, sub = normalized_sub_map.get(sid, (tid, work_subs[sid]))
        existing = con.execute(
            "SELECT id FROM subtopics WHERE id = ? AND subject_id = ?", (sid, subject_id)
        ).fetchone()
        if existing is not None:
            con.execute(
                """
                UPDATE subtopics
                SET topic_id = ?, title = ?, description = ?, order_index = ?,
                    tier = ?, outcomes_json = ?, source_ids_json = ?, updated_at = ?
                WHERE id = ? AND subject_id = ?
                """,
                (
                    norm_tid,
                    str(sub.get("title") or ""),
                    str(sub.get("description") or ""),
                    int(sub.get("order_index") or 0),
                    str(sub.get("tier") or "core"),
                    dump_json(sub.get("outcomes") or {}),
                    dump_json(list(sub.get("source_ids") or [])),
                    ts,
                    sid,
                    subject_id,
                ),
            )
        else:
            con.execute(
                """
                INSERT INTO subtopics (
                    id, subject_id, topic_id, title, description, order_index,
                    tier, outcomes_json, source_ids_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    subject_id,
                    norm_tid,
                    str(sub.get("title") or ""),
                    str(sub.get("description") or ""),
                    int(sub.get("order_index") or 0),
                    str(sub.get("tier") or "core"),
                    dump_json(sub.get("outcomes") or {}),
                    dump_json(list(sub.get("source_ids") or [])),
                    ts,
                    ts,
                ),
            )
            con.execute(
                """
                INSERT OR IGNORE INTO progress_subtopics (subtopic_id, subject_id, updated_at)
                VALUES (?, ?, ?)
                """,
                (sid, subject_id, ts),
            )
        con.execute("DELETE FROM subtopic_prerequisites WHERE subtopic_id = ?", (sid,))
        for idx, prereq in enumerate(dedupe_preserve_order(list(sub.get("prerequisites") or []))):
            con.execute(
                """
                INSERT INTO subtopic_prerequisites (subtopic_id, prerequisite_id, position)
                VALUES (?, ?, ?)
                """,
                (sid, prereq, idx),
            )

    # Removed subtopics: preserve studied history by archiving; hard-delete unstudied ones.
    for sid in base_subs:
        if sid in work_subs:
            continue
        existing = con.execute(
            "SELECT id FROM subtopics WHERE id = ? AND subject_id = ?", (sid, subject_id)
        ).fetchone()
        if existing is None:
            continue
        if _subtopic_has_history(con, sid):
            con.execute(
                """
                INSERT INTO progress_subtopics (subtopic_id, subject_id, archived, updated_at)
                VALUES (?, ?, 1, ?)
                ON CONFLICT(subtopic_id) DO UPDATE SET archived = 1, updated_at = excluded.updated_at
                """,
                (sid, subject_id, ts),
            )
        else:
            con.execute(
                "DELETE FROM subtopics WHERE id = ? AND subject_id = ?", (sid, subject_id)
            )

    # Remove topics that are gone from the draft only when no archived subtopics remain.
    for tid in base_topics:
        if tid in work_topics:
            continue
        existing_topic = con.execute(
            "SELECT id FROM topics WHERE id = ? AND subject_id = ?", (tid, subject_id)
        ).fetchone()
        if existing_topic is None:
            continue
        remaining = con.execute(
            "SELECT 1 FROM subtopics WHERE topic_id = ? LIMIT 1", (tid,)
        ).fetchone()
        if remaining is not None:
            continue
        con.execute("DELETE FROM topics WHERE id = ? AND subject_id = ?", (tid, subject_id))

    # Sources: preserve all existing Subject links; add new sourced material.
    existing_linked = {
        row["source_id"]
        for row in con.execute(
            "SELECT source_id FROM source_subjects WHERE subject_id = ?", (subject_id,)
        ).fetchall()
    }
    for idx, src in enumerate(normalized_sources):
        sid = str(src["id"])
        raw = next(
            (
                item
                for item in work_raw_sources
                if str(item.get("id") or "") == sid
            ),
            {},
        )
        meta = {key: raw[key] for key in _SOURCE_META_KEYS if key in raw}
        existing = con.execute("SELECT * FROM sources WHERE id = ?", (sid,)).fetchone()
        if existing is None:
            con.execute(
                """
                INSERT INTO sources (
                    id, authority_type, evidence_quality, status, title, url,
                    accessed_at, reviewed_at, review_by, implementation,
                    license_name, legacy, data_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    src["authority_type"],
                    src["evidence_quality"],
                    src["status"],
                    src["title"],
                    src["url"],
                    src["accessed_at"],
                    src["reviewed_at"],
                    src["review_by"],
                    src["implementation"],
                    src["license_name"],
                    int(bool(src["legacy"])),
                    dump_json(meta),
                    ts,
                    ts,
                ),
            )
            replace_list_rows(con, "source_apis", "source_id", sid, "api", src["apis"])
            replace_list_rows(
                con, "source_capabilities", "source_id", sid, "capability", src["capabilities"]
            )
            replace_list_rows(con, "source_topics", "source_id", sid, "topic", src["topics"])
        else:
            links = {
                row["subject_id"]
                for row in con.execute(
                    "SELECT subject_id FROM source_subjects WHERE source_id = ?", (sid,)
                ).fetchall()
            }
            if links == {subject_id}:
                con.execute(
                    """
                    UPDATE sources
                    SET authority_type = ?, evidence_quality = ?, status = ?, title = ?,
                        url = ?, accessed_at = ?, reviewed_at = ?, review_by = ?,
                        implementation = ?, license_name = ?, legacy = ?, data_json = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        src["authority_type"],
                        src["evidence_quality"],
                        src["status"],
                        src["title"],
                        src["url"],
                        src["accessed_at"],
                        src["reviewed_at"],
                        src["review_by"],
                        src["implementation"],
                        src["license_name"],
                        int(bool(src["legacy"])),
                        dump_json({**load_json(existing["data_json"], {}), **meta}),
                        ts,
                        sid,
                    ),
                )
                replace_list_rows(con, "source_apis", "source_id", sid, "api", src["apis"])
                replace_list_rows(
                    con,
                    "source_capabilities",
                    "source_id",
                    sid,
                    "capability",
                    src["capabilities"],
                )
                replace_list_rows(con, "source_topics", "source_id", sid, "topic", src["topics"])
        if sid not in existing_linked:
            pos_row = con.execute(
                "SELECT COALESCE(MAX(position), -1) + 1 AS pos FROM source_subjects WHERE subject_id = ?",
                (subject_id,),
            ).fetchone()
            con.execute(
                "INSERT OR IGNORE INTO source_subjects (source_id, subject_id, position) VALUES (?, ?, ?)",
                (sid, subject_id, int(pos_row["pos"])),
            )
            existing_linked.add(sid)


def build_edit_handoff(
    state: Mapping[str, Any],
    *,
    existing_handoff: Mapping[str, Any] | None,
    subject_id: str,
    now_iso: str | None = None,
) -> dict[str, Any]:
    fresh = build_creation_handoff(
        state, created_subject_id=subject_id, now_iso=now_iso
    )
    prior_recs = [
        dict(rec)
        for rec in (existing_handoff or {}).get("accepted_recommendations") or []
        if isinstance(rec, Mapping)
    ]
    fresh_recs = [
        rec for rec in fresh.get("accepted_recommendations") or [] if isinstance(rec, Mapping)
    ]
    fresh["accepted_recommendations"] = prior_recs + fresh_recs
    if existing_handoff and existing_handoff.get("draft_id"):
        fresh["origin_draft_id"] = existing_handoff.get("origin_draft_id") or existing_handoff[
            "draft_id"
        ]
    return fresh


def _material_edit_additions(
    base_doc: Mapping[str, Any],
    work_doc: Mapping[str, Any],
) -> tuple[bool, set[str]]:
    def topic_ids(doc: Mapping[str, Any]) -> set[str]:
        return {
            str(topic.get("id") or "")
            for topic in doc.get("topics") or []
            if isinstance(topic, Mapping) and topic.get("id")
        }

    def subtopic_map(doc: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
        result: dict[str, Mapping[str, Any]] = {}
        for topic in doc.get("topics") or []:
            if not isinstance(topic, Mapping):
                continue
            for sub in topic.get("subtopics") or []:
                if isinstance(sub, Mapping) and sub.get("id") and not sub.get("archived"):
                    result[str(sub["id"])] = sub
        return result

    def source_ids(doc: Mapping[str, Any]) -> set[str]:
        return {
            str(src.get("id") or "")
            for src in doc.get("sources") or []
            if isinstance(src, Mapping) and src.get("id")
        }

    base_subs = subtopic_map(base_doc)
    work_subs = subtopic_map(work_doc)
    added_topics = topic_ids(work_doc) - topic_ids(base_doc)
    added_subs = set(work_subs) - set(base_subs)
    added_sources = source_ids(work_doc) - source_ids(base_doc)
    has_additions = bool(added_topics or added_subs or added_sources)
    cited: set[str] = set()
    for sid in added_subs:
        for source_id in work_subs[sid].get("source_ids") or []:
            if isinstance(source_id, str) and source_id.strip():
                cited.add(source_id.strip())
    for topic in work_doc.get("topics") or []:
        if not isinstance(topic, Mapping) or str(topic.get("id") or "") not in added_topics:
            continue
        for sub in topic.get("subtopics") or []:
            if isinstance(sub, Mapping):
                for source_id in sub.get("source_ids") or []:
                    if isinstance(source_id, str) and source_id.strip():
                        cited.add(source_id.strip())
    return has_additions, cited


def _validate_edit_grounding(
    base_doc: Mapping[str, Any],
    work_doc: Mapping[str, Any],
    research: Mapping[str, Any],
) -> None:
    has_additions, cited = _material_edit_additions(base_doc, work_doc)
    if not has_additions:
        return
    read_sources = research.get("read_sources")
    if not bool(research.get("grounding_ready")) or not isinstance(read_sources, list) or not read_sources:
        raise ApiProblem(
            409,
            "GROUNDING_REQUIRED",
            "Material factual edits require successfully read source material. "
            "Research sources before proposing or applying this edit.",
        )
    read_by_id, read_by_url = _read_provenance_maps(read_sources)
    sources_by_id = {
        str(src.get("id") or "").strip(): src
        for src in work_doc.get("sources") or []
        if isinstance(src, Mapping) and src.get("id")
    }
    for sid in sorted(cited):
        source = sources_by_id.get(sid)
        if source is None or _read_record_for_source(source, read_by_id, read_by_url) is None:
            raise ApiProblem(
                409,
                "GROUNDING_REQUIRED",
                f"Factual edit cites source '{sid}' that has not been successfully read. "
                "Research sources before applying this edit.",
            )


def apply_subject_edit(
    db_path: Path,
    edit_id: str,
    *,
    expected_revision: int | None = None,
) -> dict[str, Any]:
    """Atomically apply a reviewed edit draft to its existing Subject once."""
    ts = utc_now_iso()
    idempotent = False
    subject = None
    handoff_error: str | None = None
    existing_handoff: dict[str, Any] | None = None
    with closing(connect_db(db_path)) as con:
        with con:
            row = _fetch_draft_row(con, edit_id)
            if row is None:
                raise ApiProblem(404, "EDIT_NOT_FOUND", f"Subject edit '{edit_id}' not found.")
            research = load_json(row["research_json"], {})
            if not isinstance(research, dict):
                research = {}
            edit_meta = research.get("edit")
            if not isinstance(edit_meta, Mapping):
                raise ApiProblem(404, "EDIT_NOT_FOUND", f"Subject edit '{edit_id}' not found.")
            subject_id = str(edit_meta.get("subject_id") or row["created_subject_id"] or "")
            if not subject_id:
                raise ApiProblem(404, "SUBJECT_NOT_FOUND", "The edited Subject no longer exists.")
            handoff_raw = load_json(row["handoff_json"], None) if row["handoff_json"] else None
            existing_handoff = dict(handoff_raw) if isinstance(handoff_raw, Mapping) else None
            if row["status"] == "applied":
                idempotent = True
                subject = _subject_response_for_id(con, subject_id, ts)
            else:
                if row["status"] != "editing":
                    raise ApiProblem(
                        409,
                        "EDIT_NOT_EDITABLE",
                        "This Subject edit is no longer editable.",
                    )
                current_revision = int(row["revision"])
                if expected_revision is not None and expected_revision != current_revision:
                    raise ApiProblem(
                        409,
                        "EDIT_REVISION_CONFLICT",
                        f"Subject edit '{edit_id}' is at revision {current_revision}; reload before applying.",
                    )
                live_doc, current_fingerprint = _load_subject_snapshot(con, subject_id)
                base_fingerprint = str(edit_meta.get("base_fingerprint") or "")
                if base_fingerprint != current_fingerprint:
                    raise ApiProblem(
                        409,
                        "SUBJECT_EDIT_CONFLICT",
                        "The Subject changed after this edit started. Review the latest configuration and regenerate the edit.",
                    )
                work_doc = _load_draft_document(row)
                base_doc = edit_meta.get("base_document")
                if not isinstance(base_doc, Mapping):
                    base_doc = live_doc
                errors = validate_edit_document(con, subject_id, work_doc)
                if errors:
                    raise ApiProblem(
                        400,
                        "EDIT_VALIDATION_ERROR",
                        "; ".join(errors or ["Invalid Subject edit."]),
                    )
                _validate_edit_grounding(base_doc, work_doc, research)
                _apply_subject_document_tx(con, subject_id, base_doc, work_doc, ts)
                con.execute(
                    """
                    UPDATE subject_drafts
                    SET status = 'applied', updated_at = ?
                    WHERE id = ?
                    """,
                    (ts, edit_id),
                )
                con.execute(
                    """
                    UPDATE subject_draft_proposals
                    SET status = 'superseded', stale_reason = ?, resolved_at = ?
                    WHERE draft_id = ? AND status = 'pending'
                    """,
                    ("Subject edit was applied; proposal is no longer pending.", ts, edit_id),
                )
                subject = _subject_response_for_id(con, subject_id, ts)

    assert subject is not None
    state = load_draft_state(db_path, edit_id)
    assert state is not None
    handoff: dict[str, Any] | None = None
    if not idempotent:
        try:
            handoff = build_edit_handoff(
                state,
                existing_handoff=existing_handoff,
                subject_id=subject_id,
                now_iso=ts,
            )
        except Exception as exc:  # pragma: no cover - defensive failure path
            handoff_error = str(exc) or "Handoff generation failed."
        else:
            try:
                save_handoff(db_path, edit_id, handoff, ts)
            except Exception as exc:  # pragma: no cover - defensive failure path
                handoff_error = str(exc) or "Handoff could not be saved."
        state = load_draft_state(db_path, edit_id)
        assert state is not None
    else:
        handoff = state.get("handoff")
    subject_dict = subject.model_dump()
    return {
        **subject_dict,
        "subject_id": subject_id,
        "subject": subject_dict,
        "edit_id": edit_id,
        "idempotent": idempotent,
        "applied": True,
        "diff": state.get("diff"),
        "draft": state,
        "edit": state,
        "handoff": handoff,
        "handoff_error": handoff_error,
    }
