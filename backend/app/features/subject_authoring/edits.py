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
import re
import sqlite3
from typing import Any
import uuid

from app.db import connect_db, dump_json, load_json, utc_now_iso
from app.domain.learning_records import record_confirmed_mission_change
from app.domain.mission import normalize_goal
from app.domain.resource_reads import persist_builder_read_provenance_tx
from app.errors import ApiProblem
from app.features.subject_authoring.builder_decisions import pending_builder_continuation
from app.features.subject_authoring.builder_evidence import (
    citation_errors,
    curriculum_evidence_errors,
    proposal_effective_citation_ids,
)
from app.features.subject_authoring.builder_publication import require_reviewed_draft_revision, save_handoff_best_effort
from app.features.subject_authoring.drafts import (
    _append_message_tx,
    _canonical_json,
    _fetch_draft_row,
    _load_draft_document,
    _load_draft_messages,
    _proposal_keys,
    _row_to_proposal,
    _subject_response_for_id,
    active_citation_origins,
    apply_section_value,
    build_creation_handoff,
    builder_research_is_current,
    curriculum_proposal_citations,
    load_draft_state,
    normalize_draft_document,
    scope_signature,
)
from app.features.subject_authoring.grounding import usable_read_for_source
from app.features.subject_authoring.validation import (
    ValidationFailure,
    validate_draft_transition,
)
from app.features.subject_authoring.subject_import import (
    normalize_onboarding_draft,
)
from app.routers.common import dedupe_preserve_order, replace_list_rows

_SOURCE_COMPARE_KEYS = (
    "id",
    "title",
    "url",
    "local_path",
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
        "goal": normalize_goal(load_json(subject_row["goal_json"], {})),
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
        ORDER BY updated_at DESC, created_at DESC, rowid DESC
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
        clauses = ["status IN ('editing', 'applied', 'discarded')"]
        params: list[Any] = []
        if subject_id:
            clauses.append("created_subject_id = ?")
            params.append(subject_id)
        if status:
            normalized = "editing" if status == "draft" else status.strip().lower()
            if normalized in {"completed", "finished"}:
                clauses.append("status IN ('applied', 'discarded')")
            else:
                clauses.append("status = ?")
                params.append(normalized)
        params.append(max(1, min(limit, 100)))
        rows = con.execute(
            f"""
            SELECT id FROM subject_drafts
            WHERE {' AND '.join(clauses)}
            ORDER BY updated_at DESC, created_at DESC, rowid DESC LIMIT ?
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
    pending_proposal_count: int = 0,
) -> dict[str, Any]:
    """Project edit-specific mode, diff, repair visibility, and apply readiness."""
    base_doc = edit_meta.get("base_document")
    diff: dict[str, Any] = {"changes": [], "has_changes": False, "counts": {}}
    if isinstance(base_doc, Mapping):
        with closing(connect_db(db_path)) as diff_con:
            diff = compute_edit_diff(dict(base_doc), dict(doc), con=diff_con)

    repair = edit_meta.get("repair") if isinstance(edit_meta.get("repair"), Mapping) else {}
    terminal_errors = [
        dict(err) for err in (repair.get("errors") or []) if isinstance(err, Mapping)
    ]
    history = [
        dict(entry) for entry in (repair.get("history") or []) if isinstance(entry, Mapping)
    ]
    repair_errors: list[dict[str, Any]] = []
    for entry in history:
        attempt = entry.get("attempt")
        for err in entry.get("errors") or []:
            if not isinstance(err, Mapping):
                continue
            item = dict(err)
            if attempt is not None:
                item.setdefault("attempt", attempt)
            repair_errors.append(item)

    projection: dict[str, Any] = {
        "mode": "edit",
        "edit_id": draft_id,
        "subject_id": str(edit_meta.get("subject_id") or created_subject_id or ""),
        "base_draft": base_doc,
        "base_fingerprint": edit_meta.get("base_fingerprint"),
        "diff": diff,
        "review_fingerprint": _edit_review_fingerprint(diff) if status == "editing" else None,
        "has_changes": bool(diff.get("has_changes")),
        "can_apply": (
            status == "editing"
            and bool(diff.get("has_changes"))
            and pending_proposal_count == 0
        ),
        "validation_errors": terminal_errors,
        # Structured repair errors are persisted and exposed even without Debug;
        # detailed attempt trace is added only when global Debug Mode is on.
        "repair_errors": repair_errors,
    }
    from app.features.live_study.diagnostics import get_diagnostics_settings

    if bool(get_diagnostics_settings(db_path).get("debug_mode")):
        projection["repair_trace"] = history
    return projection


def validate_edit_document(
    con: sqlite3.Connection,
    subject_id: str,
    doc: Mapping[str, Any],
    *,
    current_doc: Mapping[str, Any] | None = None,
) -> list[dict[str, str]]:
    """Validate edited portions of a staged Subject edit with structured field errors.

    Unchanged legacy omissions are ignored so an edit is not rejected for
    unrelated missing fields, while malformed new/changed graph structure,
    references, prerequisite DAG, source links, and new-subtopic outcomes are
    objectively enforced.
    """
    if current_doc is None:
        current_doc, _ = _load_subject_snapshot(con, subject_id)
    errors = validate_draft_transition(
        current_doc,
        doc,
        subject_id=subject_id,
        lock_subject_id=subject_id,
        con=con,
    )
    raw_subject = doc.get("subject") if isinstance(doc.get("subject"), Mapping) else {}
    if str(raw_subject.get("id") or "").strip() != subject_id and not any(
        err.get("code") == "SUBJECT_ID_LOCKED" for err in errors
    ):
        errors.append(
            {
                "code": "SUBJECT_ID_LOCKED",
                "field": "draft.subject.id",
                "message": "Subject ID cannot change while editing an existing Subject.",
            }
        )
    return errors


def _goal_from_doc(doc: Mapping[str, Any]) -> dict[str, Any]:
    subject = doc.get("subject")
    goal = subject.get("goal") if isinstance(subject, Mapping) else {}
    return normalize_goal(goal)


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
                    src.get("url"),
                    src.get("accessed_at"),
                    src.get("reviewed_at"),
                    src.get("review_by"),
                    src.get("implementation"),
                    src.get("license_name"),
                    int(bool(src.get("legacy"))),
                    dump_json(meta),
                    ts,
                    ts,
                ),
            )
            replace_list_rows(
                con, "source_apis", "source_id", sid, "api", src.get("apis") or []
            )
            replace_list_rows(
                con,
                "source_capabilities",
                "source_id",
                sid,
                "capability",
                src.get("capabilities") or [],
            )
            replace_list_rows(
                con, "source_topics", "source_id", sid, "topic", src.get("topics") or []
            )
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
                        src.get("url"),
                        src.get("accessed_at"),
                        src.get("reviewed_at"),
                        src.get("review_by"),
                        src.get("implementation"),
                        src.get("license_name"),
                        int(bool(src.get("legacy"))),
                        dump_json({**load_json(existing["data_json"], {}), **meta}),
                        ts,
                        sid,
                    ),
                )
                replace_list_rows(
                    con, "source_apis", "source_id", sid, "api", src.get("apis") or []
                )
                replace_list_rows(
                    con,
                    "source_capabilities",
                    "source_id",
                    sid,
                    "capability",
                    src.get("capabilities") or [],
                )
                replace_list_rows(
                    con, "source_topics", "source_id", sid, "topic", src.get("topics") or []
                )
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


_HANDOFF_MAX_CHARS = 8000
_HANDOFF_MAX_RECENT = 5
_LASTING_SPEC_RE = re.compile(
    r"\b(?:always|never|from now on|going forward|keep|retain|preserve|must|prefer|"
    r"preference|remember|do not|don't|dont|ensure|require|should\s+(?:be|stay|remain|"
    r"use|include|exclude|have))\b",
    re.I,
)
_SPEC_KEY_HINTS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("prerequisite", "prereq"), "spec:prerequisites"),
    (("outcome",), "spec:outcomes"),
    (("source", "citation", "cite"), "spec:sources"),
    (("cadence", "schedule", "weekly", "daily"), "spec:subject.cadence"),
    (("milestone",), "spec:subject.milestones"),
    (("goal", "purpose", "target depth"), "spec:subject.goal"),
    (("title", "name"), "spec:subject.title"),
    (("description",), "spec:subject.description"),
    (("tier",), "spec:subtopic.tier"),
)


def _truncate_text(value: Any, limit: int = 240) -> str:
    text = str(value if value is not None else "").strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _compact_value(value: Any, limit: int = 320) -> Any:
    if isinstance(value, str):
        return _truncate_text(value, limit)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    if len(raw) <= limit:
        return value
    return _truncate_text(raw, limit)


def _redact_summary_text(text: str) -> str:
    cleaned = re.sub(r"\b(?:sk|tvly|pk)-[A-Za-z0-9_-]{6,}\b", "[REDACTED]", text)
    cleaned = re.sub(r"(?i)(bearer\s+)[A-Za-z0-9._~+/-]+=*", r"\1[REDACTED]", cleaned)
    cleaned = re.sub(r"(?i)([?&](?:key|api_key|token)=)[^&\s]+", r"\1[REDACTED]", cleaned)
    return cleaned


def _handoff_size(handoff: Mapping[str, Any]) -> int:
    """Conservative canonical handoff size (sorted keys, ASCII escaping).

    Uses default separators as well, so both a compact sorted canonical form and
    the pretty-spaced JSON stored by ``dump_json`` stay within the budget.
    """
    return len(
        json.dumps(handoff, ensure_ascii=True, sort_keys=True, default=str)
    )


_CREATION_IDENTITY_KEYS = frozenset(
    {"draft_id", "origin_draft_id", "subject_id", "created_at"}
)
_HANDOFF_META_KEYS = frozenset(
    {
        "applied_edits",
        "durable_decisions",
        "applied_edit_count",
        "handoff_capped",
        "creation_summary_compacted",
        "creation_summary_omissions",
    }
)
_CREATION_PROTECTED_KEYS = _CREATION_IDENTITY_KEYS | _HANDOFF_META_KEYS

_CREATION_COMPACT_LEVELS: dict[int, dict[str, int]] = {
    1: {
        "text": 300,
        "generic": 240,
        "item_limit": 24,
        "generic_limit": 12,
        "key_limit": 16,
        "rec_limit": 12,
        "rec_value": 240,
        "max_depth": 3,
    },
    2: {
        "text": 140,
        "generic": 120,
        "item_limit": 12,
        "generic_limit": 8,
        "key_limit": 10,
        "rec_limit": 6,
        "rec_value": 120,
        "max_depth": 2,
    },
    3: {
        "text": 80,
        "generic": 64,
        "item_limit": 6,
        "generic_limit": 4,
        "key_limit": 6,
        "rec_limit": 2,
        "rec_value": 80,
        "max_depth": 2,
    },
    4: {
        "text": 48,
        "generic": 40,
        "item_limit": 3,
        "generic_limit": 2,
        "key_limit": 4,
        "rec_limit": 1,
        "rec_value": 60,
        "max_depth": 1,
    },
    5: {
        "text": 24,
        "generic": 20,
        "item_limit": 1,
        "generic_limit": 1,
        "key_limit": 2,
        "rec_limit": 0,
        "rec_value": 32,
        "max_depth": 1,
    },
}

_SUMMARY_COMPACT_LEVELS: dict[int, dict[str, int]] = {
    1: {
        "summary_limit": 280,
        "change_limit": 12,
        "change_text": 180,
        "spec_limit": 8,
        "spec_text": 180,
    },
    2: {
        "summary_limit": 180,
        "change_limit": 4,
        "change_text": 100,
        "spec_limit": 3,
        "spec_text": 140,
    },
    3: {
        "summary_limit": 160,
        "change_limit": 0,
        "change_text": 60,
        "spec_limit": 1,
        "spec_text": 100,
    },
    4: {
        "summary_limit": 120,
        "change_limit": 0,
        "change_text": 40,
        "spec_limit": 0,
        "spec_text": 60,
    },
}


def _compact_generic(
    value: Any,
    *,
    text_limit: int,
    list_limit: int,
    key_limit: int,
    max_depth: int,
    depth: int = 0,
) -> Any:
    """Structurally summarize an unbounded legacy value without slicing JSON."""
    if isinstance(value, str):
        return _truncate_text(value, text_limit)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, Mapping):
        items = list(value.items())
        if depth >= max_depth:
            keys = [
                _truncate_text(str(key), max(8, min(40, text_limit)))
                for key, _ in items[: max(1, min(3, key_limit))]
            ]
            return {
                "_compacted": True,
                "_key_count": len(items),
                "_keys": keys,
            }
        result: dict[str, Any] = {}
        for index, (key, item) in enumerate(items):
            if index >= key_limit:
                result["_omitted_keys"] = len(items) - key_limit
                break
            key_text = _truncate_text(str(key), max(16, min(120, text_limit)))
            result[key_text] = _compact_generic(
                item,
                text_limit=text_limit,
                list_limit=list_limit,
                key_limit=key_limit,
                max_depth=max_depth,
                depth=depth + 1,
            )
        return result
    if isinstance(value, (list, tuple)):
        items = list(value)
        kept = [
            _compact_generic(
                item,
                text_limit=text_limit,
                list_limit=list_limit,
                key_limit=key_limit,
                max_depth=max_depth,
                depth=depth + 1,
            )
            for item in items[:list_limit]
        ]
        if len(items) > list_limit:
            kept.append({"_omitted_items": len(items) - list_limit})
        return kept
    return _truncate_text(value, text_limit)


def _compact_recommendation_for_budget(
    rec: Mapping[str, Any],
    *,
    text_limit: int,
    value_limit: int,
    list_limit: int,
    key_limit: int,
) -> dict[str, Any]:
    item = _compact_recommendation(rec)
    if "accepted_value" in item:
        item["accepted_value"] = _compact_generic(
            item.get("accepted_value"),
            text_limit=min(text_limit, value_limit),
            list_limit=max(1, min(list_limit, 6)),
            key_limit=max(1, min(key_limit, 6)),
            max_depth=2,
        )
    for field, limit in (
        ("summary", text_limit),
        ("rationale", max(40, text_limit // 2)),
    ):
        if field in item:
            item[field] = _truncate_text(item.get(field), limit)
    if isinstance(item.get("source_ids"), list):
        item["source_ids"] = [
            _truncate_text(sid, 80)
            for sid in item["source_ids"][: max(2, min(list_limit, 12))]
            if isinstance(sid, str)
        ]
    provenance = item.get("source_provenance")
    if isinstance(provenance, list):
        compacted_prov: list[Any] = []
        for src in provenance[: max(1, min(list_limit, 5))]:
            if isinstance(src, Mapping):
                entry = dict(src)
                for field in ("id", "title", "url"):
                    if field in entry:
                        entry[field] = _truncate_text(entry.get(field), max(text_limit, 80))
                if isinstance(entry.get("excerpt"), str):
                    entry["excerpt"] = _truncate_text(entry["excerpt"], min(text_limit, 120))
                compacted_prov.append(entry)
            else:
                compacted_prov.append(_truncate_text(src, text_limit))
        if len(provenance) > len(compacted_prov):
            compacted_prov.append({"_omitted_items": len(provenance) - len(compacted_prov)})
        item["source_provenance"] = compacted_prov
    return item


def _compact_creation_representation(handoff: dict[str, Any], level: int) -> None:
    """Compact the bounded representation of the creation handoff.

    Identity keys remain exact. The raw original creation handoff is never
    rewritten here: it stays in the originating draft/history row, while this
    representation is structurally summarized so the Builder can still see the
    creation identity, counts, and summarized intent.
    """
    params = _CREATION_COMPACT_LEVELS[level]
    text_limit = params["text"]
    list_limit = params["item_limit"]
    generic_limit = params["generic_limit"]
    key_limit = params["key_limit"]
    max_depth = params["max_depth"]
    previous_omissions = handoff.get("creation_summary_omissions")
    omissions: dict[str, int] = (
        {str(k): int(v) for k, v in previous_omissions.items()}
        if isinstance(previous_omissions, Mapping)
        else {}
    )

    def add_omission(name: str, count: int) -> None:
        if count > 0:
            omissions[name] = int(omissions.get(name) or 0) + int(count)

    for key in list(handoff.keys()):
        if key in _CREATION_PROTECTED_KEYS:
            continue
        value = handoff[key]
        if key in {"goal", "cadence"}:
            handoff[key] = _compact_generic(
                value,
                text_limit=text_limit,
                list_limit=list_limit,
                key_limit=max(2, key_limit),
                max_depth=max_depth,
            )
        elif key in {"topics", "sources", "milestones"}:
            if isinstance(value, list):
                compacted_items = [
                    _compact_generic(
                        item,
                        text_limit=text_limit,
                        list_limit=max(2, min(list_limit, 12)),
                        key_limit=max(4, key_limit),
                        max_depth=max_depth,
                    )
                    for item in value[:list_limit]
                ]
                add_omission(key, len(value) - len(compacted_items))
                handoff[key] = compacted_items
            else:
                handoff[key] = _compact_generic(
                    value,
                    text_limit=text_limit,
                    list_limit=list_limit,
                    key_limit=max(2, key_limit),
                    max_depth=max_depth,
                )
        elif key == "accepted_recommendations":
            rec_limit = int(params["rec_limit"])
            if isinstance(value, list):
                selected = value[-rec_limit:] if rec_limit > 0 else []
                add_omission(key, len(value) - len(selected))
                handoff[key] = [
                    _compact_recommendation_for_budget(
                        rec,
                        text_limit=text_limit,
                        value_limit=int(params["rec_value"]),
                        list_limit=list_limit,
                        key_limit=key_limit,
                    )
                    for rec in selected
                    if isinstance(rec, Mapping)
                ]
            else:
                handoff[key] = _compact_generic(
                    value,
                    text_limit=text_limit,
                    list_limit=list_limit,
                    key_limit=max(2, key_limit),
                    max_depth=max_depth,
                )
        else:
            handoff[key] = _compact_generic(
                value,
                text_limit=min(text_limit, generic_limit),
                list_limit=generic_limit,
                key_limit=key_limit,
                max_depth=max_depth,
            )
    handoff["creation_summary_compacted"] = True
    if omissions:
        handoff["creation_summary_omissions"] = omissions


def compact_creation_handoff(handoff: dict[str, Any]) -> dict[str, Any]:
    for level in _CREATION_COMPACT_LEVELS:
        if _handoff_size(handoff) <= _HANDOFF_MAX_CHARS:
            break
        _compact_creation_representation(handoff, level)
    return handoff


def _compact_summary_change(change: Mapping[str, Any], text_limit: int) -> dict[str, Any]:
    compacted: dict[str, Any] = {}
    for field in ("kind", "action", "origin"):
        if field in change and change.get(field) is not None:
            compacted[field] = _truncate_text(change.get(field), max(text_limit, 40))
    for field in ("path", "label", "id", "topic_id", "title"):
        if field in change and change.get(field) is not None:
            limit = max(text_limit, 80) if field in {"path", "id", "topic_id"} else text_limit
            compacted[field] = _truncate_text(change.get(field), limit)
    for field in ("before", "after"):
        if field in change:
            value = change.get(field)
            if isinstance(value, str):
                compacted[field] = _truncate_text(value, text_limit)
            elif isinstance(value, (Mapping, list)):
                compacted[field] = _compact_generic(
                    value,
                    text_limit=text_limit,
                    list_limit=4,
                    key_limit=4,
                    max_depth=2,
                )
            else:
                compacted[field] = value
    if "archived_on_apply" in change:
        compacted["archived_on_apply"] = change.get("archived_on_apply")
    return compacted


def _compact_applied_summary(summary: Mapping[str, Any], level: int) -> dict[str, Any]:
    params = _SUMMARY_COMPACT_LEVELS[level]
    result = json.loads(json.dumps(dict(summary)))
    if not result.get("date"):
        result["date"] = str(result.get("applied_at") or "")[:10]
    result["summary"] = _truncate_text(result.get("summary"), int(params["summary_limit"]))
    changes = [c for c in result.get("changes") or [] if isinstance(c, Mapping)]
    original_change_count = result.get("change_count")
    if not isinstance(original_change_count, int):
        original_change_count = len(changes)
    change_limit = int(params["change_limit"])
    selected_changes = changes[:change_limit] if change_limit > 0 else []
    result["changes"] = [
        _compact_summary_change(change, int(params["change_text"]))
        for change in selected_changes
    ]
    omitted_changes = max(0, original_change_count - len(result["changes"]))
    if change_limit <= 0 or len(changes) > len(selected_changes) or omitted_changes:
        result["changes_compacted"] = True
        result["changes_omitted_count"] = omitted_changes
    result["change_count"] = original_change_count
    specs = [
        _truncate_text(spec, int(params["spec_text"]))
        for spec in result.get("learner_specifications") or []
        if isinstance(spec, str) and spec.strip()
    ]
    previous_omitted_specs = int(
        result.get("learner_specifications_omitted_count") or 0
    )
    spec_limit = int(params["spec_limit"])
    selected_specs = specs[-spec_limit:] if spec_limit > 0 else []
    omitted_specs = max(0, len(specs) - len(selected_specs))
    result["learner_specifications"] = selected_specs
    if spec_limit <= 0 or omitted_specs or previous_omitted_specs:
        result["learner_specifications_compacted"] = True
        result["learner_specifications_omitted_count"] = (
            previous_omitted_specs + omitted_specs
        )
    result["summary_compacted"] = True
    return result


def _trim_durable_one(durable: list[dict[str, Any]]) -> bool:
    """Drop older bulk first while preserving the newest explicit decisions."""
    if len(durable) <= 1:
        return False
    for index, entry in enumerate(durable):
        if not str(entry.get("key") or "").startswith("spec:"):
            durable.pop(index)
            return True
    durable.pop(0)
    return True


def _spec_key(text: str) -> str:
    lower = str(text or "").lower()
    id_match = re.search(r"\b[a-z0-9][a-z0-9_-]*(?:\.[a-z0-9_-]+){2,}\b", lower)
    if id_match:
        return f"spec:{id_match.group(0)}"
    for hints, key in _SPEC_KEY_HINTS:
        if any(hint in lower for hint in hints):
            return key
    normalized = re.sub(r"[^a-z0-9]+", "-", lower).strip("-")
    return f"spec:{normalized[:80] or 'general'}"


def _extract_learner_specifications(state: Mapping[str, Any]) -> list[str]:
    specs: list[str] = []
    for message in state.get("messages") or []:
        if not isinstance(message, Mapping) or message.get("role") != "user":
            continue
        content = str(message.get("content") or "").strip()
        if not content:
            continue
        if not _LASTING_SPEC_RE.search(content):
            continue
        normalized = re.sub(r"\s+", " ", content)
        cleaned = _truncate_text(_redact_summary_text(normalized), 240)
        if cleaned and cleaned not in specs:
            specs.append(cleaned)
    return specs


def _accepted_proposal_keys(state: Mapping[str, Any]) -> set[str]:
    keys: set[str] = set()
    for proposal in state.get("proposals") or []:
        if not isinstance(proposal, Mapping) or proposal.get("status") != "accepted":
            continue
        value = (
            proposal.get("accepted_value")
            if proposal.get("accepted_value") is not None
            else proposal.get("value")
        )
        keys |= _proposal_keys(
            str(proposal.get("section") or ""),
            value,
            field_key=str(proposal.get("field_key") or ""),
            topic_id=str(proposal.get("topic_id")) if proposal.get("topic_id") else None,
        )
    return keys


def _change_key(change: Mapping[str, Any]) -> str:
    kind = str(change.get("kind") or "")
    if kind == "subject":
        return str(change.get("path") or "subject")
    if kind in {"topic", "subtopic"}:
        prefix = "topics." if kind == "topic" else "subtopics."
        return prefix + str(change.get("id") or "")
    if kind == "source":
        return "sources." + str(change.get("id") or "")
    return f"{kind}.{change.get('id') or change.get('path') or ''}"


def _keys_overlap(left: str, right: str) -> bool:
    if not left or not right:
        return False
    return left == right or left.startswith(f"{right}.") or right.startswith(f"{left}.")


def _compact_edit_changes(
    changes: list[Mapping[str, Any]],
    accepted_keys: set[str],
    *,
    edit_id: str,
    applied_at: str,
) -> list[dict[str, Any]]:
    compacted: list[dict[str, Any]] = []
    for change in changes:
        if not isinstance(change, Mapping):
            continue
        key = _change_key(change)
        origin = (
            "proposal"
            if any(_keys_overlap(key, accepted_key) for accepted_key in accepted_keys)
            else "manual_form"
        )
        item: dict[str, Any] = {
            "kind": change.get("kind"),
            "action": change.get("action"),
            "origin": origin,
        }
        for field in ("path", "label", "id", "topic_id", "title"):
            if field in change and change.get(field) is not None:
                item[field] = _compact_value(change.get(field), 200)
        if "before" in change:
            item["before"] = _compact_value(change.get("before"))
        if "after" in change:
            item["after"] = _compact_value(change.get("after"))
        if "archived_on_apply" in change:
            item["archived_on_apply"] = change.get("archived_on_apply")
        compacted.append(item)
    return compacted


def _edit_summary_text(diff: Mapping[str, Any]) -> str:
    changes = diff.get("changes") if isinstance(diff.get("changes"), list) else []
    counts: dict[str, int] = {}
    for change in changes:
        if not isinstance(change, Mapping):
            continue
        label = f"{change.get('kind')} {change.get('action')}"
        counts[label] = counts.get(label, 0) + 1
    if not counts:
        return "Applied edit with no configuration changes."
    parts = [f"{count}× {label}" for label, count in sorted(counts.items())]
    return "Applied edit: " + ", ".join(parts) + "."


def _durable_entry_from_change(
    change: Mapping[str, Any],
    *,
    edit_id: str,
    applied_at: str,
) -> dict[str, Any]:
    key = _change_key(change)
    kind = str(change.get("kind") or "")
    action = str(change.get("action") or "updated")
    label = str(
        change.get("label") or change.get("title") or change.get("id") or key
    ).strip()
    origin_note = " (manual form edit)" if change.get("origin") == "manual_form" else ""
    if kind == "subject":
        before = _truncate_text(_compact_value(change.get("before")), 90)
        after = _truncate_text(_compact_value(change.get("after")), 90)
        text = f"Subject {label}: {before or 'unset'} → {after or 'unset'}{origin_note}."
    elif kind == "topic":
        text = f"Topic '{label}' ({change.get('id') or key}) {action}{origin_note}."
    elif kind == "subtopic":
        archived = " (archived on apply)" if change.get("archived_on_apply") else ""
        text = (
            f"Subtopic '{label}' ({change.get('id') or key}) {action}"
            f"{archived}{origin_note}."
        )
    elif kind == "source":
        text = f"Source '{label}' ({change.get('id') or key}) {action}{origin_note}."
    else:
        text = f"{kind or 'Change'} '{label}' {action}{origin_note}."
    return {
        "key": key,
        "decision": _truncate_text(text, 280),
        "applied_at": applied_at,
        "edit_id": edit_id,
    }


def _summary_durable_entries(summary: Mapping[str, Any]) -> list[dict[str, Any]]:
    edit_id = str(summary.get("edit_id") or "")
    applied_at = str(summary.get("applied_at") or "")
    entries: list[dict[str, Any]] = []
    for change in summary.get("changes") or []:
        if isinstance(change, Mapping):
            entries.append(
                _durable_entry_from_change(change, edit_id=edit_id, applied_at=applied_at)
            )
    for spec in summary.get("learner_specifications") or []:
        if isinstance(spec, str) and spec.strip():
            entries.append(
                {
                    "key": _spec_key(spec),
                    "decision": _truncate_text(spec, 280),
                    "applied_at": applied_at,
                    "edit_id": edit_id,
                }
            )
    return entries


def _merge_durable_decisions(
    existing: Any,
    entries: list[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    if isinstance(existing, list):
        for index, item in enumerate(existing):
            if isinstance(item, Mapping):
                key = str(item.get("key") or f"legacy:{index}")
                entry = dict(item)
                entry["key"] = key
            else:
                text = _truncate_text(item, 280)
                key = f"legacy:{re.sub(r'[^a-z0-9]+', '-', str(item).lower())[:60]}:{index}"
                entry = {"key": key, "decision": text}
            if key in merged:
                del merged[key]
            merged[key] = entry
    for item in entries:
        if not isinstance(item, Mapping):
            continue
        key = str(item.get("key") or "")
        if not key:
            continue
        if key in merged:
            del merged[key]
        merged[key] = dict(item)
    return list(merged.values())


def _compact_recommendation(rec: Mapping[str, Any]) -> dict[str, Any]:
    item = json.loads(json.dumps(dict(rec)))
    if "accepted_value" in item:
        item["accepted_value"] = _compact_value(item.get("accepted_value"), 360)
    if "summary" in item:
        item["summary"] = _truncate_text(item.get("summary"), 240)
    if "rationale" in item:
        item["rationale"] = _truncate_text(item.get("rationale"), 240)
    provenance = item.get("source_provenance")
    if isinstance(provenance, list):
        compacted_prov = []
        for src in provenance:
            if isinstance(src, Mapping):
                entry = dict(src)
                if isinstance(entry.get("excerpt"), str):
                    entry["excerpt"] = _truncate_text(entry["excerpt"], 180)
                compacted_prov.append(entry)
            else:
                compacted_prov.append(src)
        item["source_provenance"] = compacted_prov
    return item


def build_edit_handoff(
    state: Mapping[str, Any],
    *,
    existing_handoff: Mapping[str, Any] | None,
    subject_id: str,
    now_iso: str | None = None,
    edit_id: str | None = None,
) -> dict[str, Any]:
    """Preserve the creation summary and append one dated applied-edit summary.

    The returned Builder Handoff is hard-bounded to 8000 canonical characters,
    including final metadata/counters. The originating creation handoff row is
    never rewritten: only this bounded representation may be structurally
    compacted. The latest applied edit is always retained (at minimum as a
    compact dated line), and newest explicit durable decisions are retained
    ahead of older bulk.
    """
    ts = now_iso or utc_now_iso()
    edit_key = str(edit_id or state.get("edit_id") or state.get("draft_id") or "")
    base_doc = state.get("base_draft")
    if not isinstance(base_doc, Mapping):
        base_doc = state.get("draft") if isinstance(state.get("draft"), Mapping) else {}
    work_doc = state.get("draft") if isinstance(state.get("draft"), Mapping) else {}
    fallback_state = {
        "draft_id": state.get("draft_id") or state.get("id"),
        "draft": base_doc,
        "read_sources": state.get("read_sources") or [],
        "proposals": [],
    }
    fallback = build_creation_handoff(
        fallback_state, created_subject_id=subject_id, now_iso=ts
    )
    if isinstance(existing_handoff, Mapping):
        handoff: dict[str, Any] = json.loads(json.dumps(dict(existing_handoff)))
    else:
        handoff = {}
    # Preserve every original creation-summary field; only fill absent legacy keys.
    for key, value in fallback.items():
        if key not in handoff or handoff.get(key) is None:
            handoff[key] = value
    if not handoff.get("subject_id"):
        handoff["subject_id"] = subject_id
    if isinstance(existing_handoff, Mapping):
        existing_draft_id = existing_handoff.get("draft_id")
        if existing_draft_id and not handoff.get("origin_draft_id"):
            handoff["origin_draft_id"] = existing_draft_id

    # Preserve compatibility: append newly accepted recommendations from this
    # edit without dropping earlier creation recommendations.
    fresh = build_creation_handoff(state, created_subject_id=subject_id, now_iso=ts)
    existing_recs = [
        dict(rec) for rec in handoff.get("accepted_recommendations") or [] if isinstance(rec, Mapping)
    ]
    existing_rec_keys = {_canonical_json(rec) for rec in existing_recs}
    for rec in fresh.get("accepted_recommendations") or []:
        if not isinstance(rec, Mapping):
            continue
        rec_dict = dict(rec)
        rec_key = _canonical_json(rec_dict)
        if rec_key not in existing_rec_keys:
            existing_recs.append(rec_dict)
            existing_rec_keys.add(rec_key)
    handoff["accepted_recommendations"] = existing_recs

    diff = state.get("diff")
    if not isinstance(diff, Mapping) or not isinstance(diff.get("changes"), list):
        diff = compute_edit_diff(base_doc, work_doc)
    raw_changes = [
        change for change in diff.get("changes") or [] if isinstance(change, Mapping)
    ]
    accepted_keys = _accepted_proposal_keys(state)
    compact_changes = _compact_edit_changes(
        raw_changes, accepted_keys, edit_id=edit_key, applied_at=ts
    )
    specs = _extract_learner_specifications(state)
    summary: dict[str, Any] = {
        "edit_id": edit_key,
        "applied_at": ts,
        "date": ts[:10],
        "summary": _edit_summary_text(diff),
        "change_count": len(raw_changes),
        "manual_form_change_count": sum(
            1 for change in compact_changes if change.get("origin") == "manual_form"
        ),
        "changes": compact_changes,
        "learner_specifications": specs,
    }

    existing_applied_raw = handoff.get("applied_edits")
    existing_applied: list[dict[str, Any]] = []
    if isinstance(existing_applied_raw, list):
        for item in existing_applied_raw:
            if isinstance(item, Mapping):
                existing_applied.append(json.loads(json.dumps(dict(item))))
    already_appended = bool(
        edit_key
        and any(str(item.get("edit_id") or "") == edit_key for item in existing_applied)
    )
    if already_appended:
        all_applied = existing_applied
    else:
        # Latest explicit learner specification for a key wins; remove overridden
        # older specifications from retained recent summaries as well.
        new_spec_keys = {_spec_key(spec) for spec in specs}
        if new_spec_keys:
            for old_summary in existing_applied:
                old_specs = old_summary.get("learner_specifications")
                if isinstance(old_specs, list):
                    old_summary["learner_specifications"] = [
                        spec
                        for spec in old_specs
                        if not (isinstance(spec, str) and _spec_key(spec) in new_spec_keys)
                    ]
        all_applied = [*existing_applied, summary]

    # Deduplicate learner specifications by key within retained summaries,
    # keeping the latest wording only (latest explicit instruction wins).
    latest_spec_by_key: dict[str, str] = {}
    for applied in all_applied:
        for spec in applied.get("learner_specifications") or []:
            if isinstance(spec, str) and spec.strip():
                latest_spec_by_key[_spec_key(spec)] = spec
    for applied in all_applied:
        old_specs = applied.get("learner_specifications")
        if isinstance(old_specs, list):
            applied["learner_specifications"] = [
                spec
                for spec in old_specs
                if isinstance(spec, str)
                and latest_spec_by_key.get(_spec_key(spec)) == spec
            ]

    existing_durable = handoff.get("durable_decisions")
    durable: list[dict[str, Any]] = []
    for applied in all_applied:
        durable = _merge_durable_decisions(
            durable, _summary_durable_entries(applied)
        )
    durable = _merge_durable_decisions(existing_durable, durable)

    recent = all_applied[-_HANDOFF_MAX_RECENT:]
    handoff["applied_edits"] = recent
    handoff["durable_decisions"] = durable

    existing_applied_count = len(existing_applied)
    previous_total = max(
        int(handoff.get("applied_edit_count") or 0), existing_applied_count
    )
    total_applied = previous_total if already_appended else previous_total + 1
    total_applied = max(total_applied, len(all_applied))
    old_capped = bool(
        existing_handoff.get("handoff_capped") if isinstance(existing_handoff, Mapping) else False
    )
    capped = bool(old_capped or len(all_applied) > _HANDOFF_MAX_RECENT)

    def sync_meta() -> None:
        handoff["applied_edit_count"] = total_applied
        handoff["handoff_capped"] = bool(
            capped
            or old_capped
            or len(all_applied) > _HANDOFF_MAX_RECENT
            or handoff.get("creation_summary_compacted")
        )

    sync_meta()

    # Phase 1: keep the latest five summaries while they fit, dropping only
    # older applied summaries (their decisions are already in durable_decisions).
    while _handoff_size(handoff) > _HANDOFF_MAX_CHARS and len(recent) > 1:
        recent.pop(0)
        handoff["applied_edits"] = recent
        capped = True
        sync_meta()

    # Phase 2: structurally compact the creation/base representation before
    # giving up detailed recent or durable content.
    for level in range(1, 6):
        if _handoff_size(handoff) <= _HANDOFF_MAX_CHARS:
            break
        _compact_creation_representation(handoff, level)
        capped = True
        sync_meta()

    # Phase 3: trim older durable bulk first, protecting explicit decisions
    # and always keeping the newest durable decision.
    while _handoff_size(handoff) > _HANDOFF_MAX_CHARS:
        if not _trim_durable_one(durable):
            break
        handoff["durable_decisions"] = durable
        capped = True
        sync_meta()

    # Phase 4: progressively compact the latest summary, but always keep its
    # edit_id, date/applied_at, summary line, and change counts.
    for level in range(1, 5):
        if _handoff_size(handoff) <= _HANDOFF_MAX_CHARS:
            break
        if recent:
            recent[-1] = _compact_applied_summary(recent[-1], level)
            handoff["applied_edits"] = recent
            capped = True
            sync_meta()

    # Phase 5: if still over budget, shorten durable decision lines while
    # preserving the newest durable decisions and creation identity.
    for decision_limit in (200, 140, 100, 60, 40, 24, 12):
        if _handoff_size(handoff) <= _HANDOFF_MAX_CHARS:
            break
        for entry in durable:
            entry["decision"] = _truncate_text(entry.get("decision"), decision_limit)
        handoff["durable_decisions"] = durable
        if recent:
            recent[-1]["summary"] = _truncate_text(
                recent[-1].get("summary"), max(48, min(120, decision_limit + 24))
            )
            handoff["applied_edits"] = recent
        capped = True
        sync_meta()

    # Last structural guard for pathological legacy payloads: keep identity,
    # metadata, latest compact line, and newest durable decisions exact/shorter
    # while compressing remaining legacy fields into tiny explicit summaries.
    if _handoff_size(handoff) > _HANDOFF_MAX_CHARS:
        for key in list(handoff.keys()):
            if key in _CREATION_IDENTITY_KEYS or key in _HANDOFF_META_KEYS:
                continue
            handoff[key] = _compact_generic(
                handoff[key],
                text_limit=12,
                list_limit=1,
                key_limit=1,
                max_depth=1,
            )
        if recent:
            recent[-1]["summary"] = _truncate_text(recent[-1].get("summary"), 48)
            recent[-1]["changes"] = []
            recent[-1]["changes_compacted"] = True
            handoff["applied_edits"] = recent
        for entry in durable:
            entry["decision"] = _truncate_text(entry.get("decision"), 24)
        handoff["durable_decisions"] = durable
        capped = True
        sync_meta()

    return handoff


def _validate_edit_grounding(
    base_doc: Mapping[str, Any],
    work_doc: Mapping[str, Any],
    research: Mapping[str, Any],
    diff: Mapping[str, Any],
) -> None:
    base_origins = active_citation_origins(base_doc)
    current_origins = active_citation_origins(work_doc)
    changed_sources = {
        change["id"] for change in diff["changes"]
        if change["kind"] == "source" and change["action"] == "updated"
        and any(change["before"].get(key) != change["after"].get(key) for key in ("url", "local_path"))
    }
    cited = {
        source_id for source_id, origins in current_origins.items()
        if source_id in changed_sources or set(origins) - set(base_origins.get(source_id, []))
    }
    if not cited and not any(change["action"] == "added" for change in diff["changes"]):
        return
    read_sources = research.get("read_sources")
    if (research.get("scope_signature") != scope_signature(work_doc)
            or not research.get("grounding_ready") or not read_sources):
        raise ApiProblem(
            409,
            "GROUNDING_REQUIRED",
            "Material factual edits require successfully read source material. "
            "Research sources before proposing or applying this edit.",
        )
    sources_by_id = {
        str(src.get("id") or "").strip(): src
        for src in work_doc.get("sources") or []
        if isinstance(src, Mapping) and src.get("id")
    }
    for sid in sorted(cited):
        source = sources_by_id.get(sid)
        if source is None or usable_read_for_source(source, read_sources, work_doc) is None:
            raise ApiProblem(
                409,
                "GROUNDING_REQUIRED",
                f"Factual edit cites source '{sid}' that has not been successfully read. "
                "Research sources before applying this edit.",
            )


def _edit_review_fingerprint(diff: Mapping[str, Any]) -> str:
    return hashlib.sha256(_canonical_json(diff).encode("utf-8")).hexdigest()


def apply_subject_edit(
    db_path: Path,
    edit_id: str,
    *,
    expected_revision: int | None = None,
    review_fingerprint: str | None = None,
) -> dict[str, Any]:
    """Atomically apply a reviewed edit draft to its existing Subject once."""
    ts = utc_now_iso()
    idempotent = False
    subject = None
    handoff_error: str | None = None
    existing_handoff: dict[str, Any] | None = None
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute("BEGIN IMMEDIATE")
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
                if pending_builder_continuation(con, edit_id):
                    raise ApiProblem(409, "CONTINUATION_PENDING", "Resume the recorded proposal decision before applying changes.")
                if con.execute(
                    "SELECT 1 FROM subject_draft_proposals WHERE draft_id = ? AND status = 'pending' LIMIT 1",
                    (edit_id,),
                ).fetchone() is not None:
                    raise ApiProblem(
                        409,
                        "PENDING_PROPOSAL_DECISION_REQUIRED",
                        "Decide the pending proposal (accept, edit, or decline) before applying changes.",
                    )
                require_reviewed_draft_revision(row, expected_revision, editing=True)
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
                diff = compute_edit_diff(base_doc, work_doc, con=con)
                if not diff["has_changes"]:
                    raise ApiProblem(409, "EDIT_NO_CHANGES", "There are no staged changes to apply.")
                if not review_fingerprint:
                    raise ApiProblem(
                        409, "EDIT_REVIEW_REQUIRED",
                        "Review the staged changes, including any Mission changes and affected study history, before applying.",
                    )
                # The diff binds the reviewed Mission and archive/delete impact to this Apply.
                if review_fingerprint != _edit_review_fingerprint(diff):
                    raise ApiProblem(
                        409, "EDIT_REVIEW_CONFLICT",
                        "The changes or affected study history differ from the reviewed diff. Review again before applying.",
                    )
                errors = validate_edit_document(
                    con, subject_id, work_doc, current_doc=live_doc
                )
                if errors:
                    message = "Invalid Subject edit: " + "; ".join(
                        str(err.get("message") or "Invalid Subject edit.") for err in errors
                    )
                    raise ValidationFailure(
                        "EDIT_VALIDATION_ERROR",
                        message,
                        errors,
                        status_code=400,
                    )
                _validate_edit_grounding(base_doc, work_doc, research, diff)
                accepted_proposals = [
                    _row_to_proposal(accepted) for accepted in con.execute(
                        "SELECT * FROM subject_draft_proposals WHERE draft_id = ? AND status = 'accepted' ORDER BY rowid",
                        (edit_id,),
                    )
                ]
                current_scope = builder_research_is_current(work_doc, research)
                evidence_errors = curriculum_evidence_errors(
                    base_doc, work_doc, research, curriculum_proposal_citations(accepted_proposals),
                    current_scope=current_scope, allow_renames=True,
                )
                evidence_errors.extend(citation_errors(
                    work_doc, research, list(dict.fromkeys(
                        sid for accepted in accepted_proposals
                        for sid in proposal_effective_citation_ids(accepted)
                    )),
                    current_scope=current_scope,
                ))
                if evidence_errors:
                    raise ValidationFailure(
                        "PROPOSAL_CITATIONS_UNREVIEWED", evidence_errors[0]["message"],
                        evidence_errors, status_code=409,
                    )
                if not current_scope or not research.get("read_sources"):
                    # A display rename alone does not require new research at publication.
                    staged_subject = {**work_doc["subject"], "title": base_doc["subject"].get("title")}
                    if scope_signature({"subject": staged_subject}) != scope_signature(base_doc):
                        raise ApiProblem(
                            409,
                            "GROUNDING_REQUIRED",
                            "Refresh research and read sources for the changed Subject scope before applying.",
                        )
                live_goal = _goal_from_doc(live_doc)
                work_goal = _goal_from_doc(work_doc)
                _apply_subject_document_tx(con, subject_id, base_doc, work_doc, ts)
                record_confirmed_mission_change(
                    con,
                    subject_id,
                    previous_goal=live_goal,
                    proposed_goal=work_goal,
                    flow="subject_edit",
                    edit_id=edit_id,
                    failure_message=(
                        "Could not record the confirmed Mission change; no Subject edit changes were saved."
                    ),
                    now_iso=ts,
                )
                persist_builder_read_provenance_tx(
                    con,
                    subject_id,
                    read_sources=research.get("read_sources") or [],
                    fetched_at=research.get("fetched_at"),
                    now_iso=ts,
                )

                def build_handoff() -> dict[str, Any]:
                    return build_edit_handoff(
                        {"draft_id": edit_id, "draft": work_doc, "base_draft": base_doc,
                         "diff": diff, "proposals": accepted_proposals,
                         "read_sources": research.get("read_sources") or [],
                         "messages": _load_draft_messages(con, edit_id)},
                        existing_handoff=existing_handoff, subject_id=subject_id,
                        now_iso=ts, edit_id=edit_id,
                    )

                handoff_error = save_handoff_best_effort(con, edit_id, build_handoff)
                applied = con.execute(
                    """
                    UPDATE subject_drafts
                    SET status = 'applied', updated_at = ?
                    WHERE id = ? AND status = 'editing'
                    """,
                    (ts, edit_id),
                )
                if applied.rowcount != 1:
                    raise ApiProblem(
                        409,
                        "EDIT_NOT_EDITABLE",
                        "This Subject edit is no longer editable.",
                    )
                subject = _subject_response_for_id(con, subject_id, ts)
                count = len(diff["changes"])
                _append_message_tx(
                    con, edit_id, "assistant",
                    f"Applied {count} reviewed change{'s' if count != 1 else ''} to {subject.title[:160]}.",
                    {"builder_conclusion": True}, ts,
                )

    assert subject is not None
    state = load_draft_state(db_path, edit_id)
    assert state is not None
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
        "handoff": state["handoff"],
        "handoff_error": handoff_error,
    }


def discard_subject_edit(db_path: Path, edit_id: str) -> dict[str, Any]:
    """Explicitly discard an edit session without mutating the live Subject.

    The edit row, its messages, and its decided proposals remain readable for
    history; pending proposals become superseded. No handoff history is appended.
    """
    ts = utc_now_iso()
    try:
        with closing(connect_db(db_path)) as con:
            with con:
                con.execute("BEGIN IMMEDIATE")
                row = _fetch_draft_row(con, edit_id)
                if row is None:
                    raise ApiProblem(404, "EDIT_NOT_FOUND", f"Subject edit '{edit_id}' not found.")
                research = load_json(row["research_json"], {})
                if not isinstance(research, Mapping) or not isinstance(research.get("edit"), Mapping):
                    raise ApiProblem(404, "EDIT_NOT_FOUND", f"Subject edit '{edit_id}' not found.")
                if row["status"] == "discarded":
                    pass
                elif row["status"] != "editing":
                    raise ApiProblem(
                        409,
                        "EDIT_NOT_EDITABLE",
                        "Only an in-progress Subject edit can be discarded.",
                    )
                else:
                    updated = con.execute(
                        """
                        UPDATE subject_drafts
                        SET status = 'discarded', updated_at = ?
                        WHERE id = ? AND status = 'editing'
                        """,
                        (ts, edit_id),
                    )
                    if updated.rowcount != 1:
                        raise ApiProblem(
                            409,
                            "EDIT_NOT_EDITABLE",
                            "Only an in-progress Subject edit can be discarded.",
                        )
                    con.execute(
                        """
                        UPDATE subject_draft_proposals
                        SET status = 'superseded', stale_reason = ?, resolved_at = ?
                        WHERE draft_id = ? AND status = 'pending'
                        """,
                        ("Subject edit was discarded; proposal is no longer pending.", ts, edit_id),
                    )
    except sqlite3.Error as exc:
        raise ApiProblem(
            500,
            "EDIT_DISCARD_FAILED",
            "The Subject edit could not be discarded. Nothing in the live Subject was changed; retry.",
        ) from exc
    state = load_draft_state(db_path, edit_id)
    assert state is not None
    return state
