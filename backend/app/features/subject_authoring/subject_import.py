"""Shared atomic Subject import transaction and onboarding draft validation."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import closing
from pathlib import Path
import re
import sqlite3
from typing import Any
import uuid

from pydantic import ValidationError

from app.db import connect_db, dump_json, utc_now_iso
from app.domain.dag import DagValidationError, validate_prerequisites_dag
from app.policy import DEFAULT_STUDY_CADENCE
from app.routers.common import canonical_term_key, dedupe_preserve_order, replace_list_rows
from app.runtime._llm_json import slugify as _slugify
from app.schemas import (
    AuthorityType,
    EvidenceQuality,
    ImportSourceItem,
    MasteryMilestoneDef,
    SourceStatus,
    StudyCadence,
    SubjectGoal,
    SubjectImportRequest,
)

_VALID_AUTHORITY_TYPES: frozenset[str] = frozenset(AuthorityType.__args__)
_VALID_EVIDENCE_QUALITIES: frozenset[str] = frozenset(EvidenceQuality.__args__)
_VALID_SOURCE_STATUSES: frozenset[str] = frozenset(SourceStatus.__args__)

_SOURCE_KIND_MAP: dict[str, tuple[str, str]] = {
    "docs": ("primary_documentation", "primary"),
    "documentation": ("primary_documentation", "primary"),
    "primary_documentation": ("primary_documentation", "primary"),
    "spec": ("primary_standard", "primary"),
    "standard": ("primary_standard", "primary"),
    "primary_standard": ("primary_standard", "primary"),
    "book": ("authoritative_textbook", "primary"),
    "textbook": ("authoritative_textbook", "primary"),
    "authoritative_textbook": ("authoritative_textbook", "primary"),
    "paper": ("peer_reviewed", "primary"),
    "peer_reviewed": ("peer_reviewed", "primary"),
    "guide": ("company_guidance", "company-guidance"),
    "article": ("company_guidance", "company-guidance"),
    "blog": ("anecdote", "anecdote"),
    "reference": ("reference", "reference"),
}


class SubjectImportError(ValueError):
    """Raised when an atomic Subject import violates domain or integrity invariants."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def import_subject_tx(
    con: sqlite3.Connection,
    payload: SubjectImportRequest,
    *,
    now_iso: str | None = None,
) -> str:
    """Insert a Subject and its full curriculum graph inside the caller's transaction."""
    ts = now_iso or utc_now_iso()
    subject = payload.subject
    subject_id = subject.id

    try:
        if con.execute("SELECT 1 FROM subjects WHERE id = ?", (subject_id,)).fetchone():
            raise SubjectImportError(409, f"Subject '{subject_id}' already exists")

        con.execute(
            """
            INSERT INTO subjects (
                id, title, description, order_index,
                goal_json, cadence_json, milestones_json,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                subject_id,
                subject.title,
                subject.description,
                subject.order_index,
                dump_json(subject.goal.model_dump()),
                dump_json(subject.cadence.model_dump()),
                dump_json([m.model_dump() for m in subject.milestones]),
                ts,
                ts,
            ),
        )
        con.execute(
            "INSERT INTO glossaries (subject_id, schema_version, updated_at) VALUES (?, 1, ?)",
            (subject_id, ts),
        )

        subject_source_ids: set[str] = set()
        for idx, src in enumerate(payload.sources):
            existing_src = con.execute(
                "SELECT id FROM sources WHERE id = ?", (src.id,)
            ).fetchone()
            if existing_src is not None:
                other_link = con.execute(
                    "SELECT subject_id FROM source_subjects WHERE source_id = ? AND subject_id <> ? LIMIT 1",
                    (src.id, subject_id),
                ).fetchone()
                if other_link is not None:
                    raise SubjectImportError(
                        400,
                        f"Source ID '{src.id}' already belongs to subject '{other_link['subject_id']}'.",
                    )
            else:
                con.execute(
                    """
                    INSERT INTO sources (
                        id, authority_type, evidence_quality, status, title, url,
                        accessed_at, reviewed_at, review_by, implementation,
                        license_name, legacy, data_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        src.id,
                        src.authority_type,
                        src.evidence_quality,
                        src.status,
                        src.title,
                        src.url,
                        src.accessed_at,
                        src.reviewed_at,
                        src.review_by,
                        src.implementation,
                        src.license_name,
                        int(src.legacy),
                        dump_json(
                            {"local_path": src.local_path} if src.local_path else {}
                        ),
                        ts,
                        ts,
                    ),
                )
                replace_list_rows(con, "source_apis", "source_id", src.id, "api", src.apis)
                replace_list_rows(
                    con,
                    "source_capabilities",
                    "source_id",
                    src.id,
                    "capability",
                    src.capabilities,
                )
                replace_list_rows(con, "source_topics", "source_id", src.id, "topic", src.topics)
            con.execute(
                "INSERT OR IGNORE INTO source_subjects (source_id, subject_id, position) VALUES (?, ?, ?)",
                (src.id, subject_id, idx),
            )
            subject_source_ids.add(src.id)

        subtopic_ids: set[str] = set()
        prereq_edges: dict[str, list[str]] = {}
        for t_idx, topic in enumerate(payload.topics):
            con.execute(
                """
                INSERT INTO topics (id, subject_id, title, description, order_index, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    topic.id,
                    subject_id,
                    topic.title,
                    topic.description,
                    topic.order_index if topic.order_index is not None else t_idx,
                    ts,
                    ts,
                ),
            )
            for s_idx, subtopic in enumerate(topic.subtopics):
                if subtopic.id in subtopic_ids:
                    raise SubjectImportError(400, f"Duplicate subtopic ID '{subtopic.id}'")
                for src_id in subtopic.source_ids:
                    if src_id not in subject_source_ids:
                        raise SubjectImportError(
                            400,
                            f"Source '{src_id}' referenced by '{subtopic.id}' is not linked to subject '{subject_id}'",
                        )
                con.execute(
                    """
                    INSERT INTO subtopics (
                        id, subject_id, topic_id, title, description, order_index,
                        tier, outcomes_json, source_ids_json,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        subtopic.id,
                        subject_id,
                        topic.id,
                        subtopic.title,
                        subtopic.description,
                        subtopic.order_index if subtopic.order_index is not None else s_idx,
                        subtopic.tier,
                        dump_json(subtopic.outcomes),
                        dump_json(subtopic.source_ids),
                        ts,
                        ts,
                    ),
                )
                con.execute(
                    """
                    INSERT INTO progress_subtopics (subtopic_id, subject_id, updated_at)
                    VALUES (?, ?, ?)
                    """,
                    (subtopic.id, subject_id, ts),
                )
                subtopic_ids.add(subtopic.id)
                prereq_edges[subtopic.id] = dedupe_preserve_order(subtopic.prerequisites)

        try:
            validate_prerequisites_dag(prereq_edges, subtopic_ids)
        except DagValidationError as exc:
            raise SubjectImportError(400, str(exc)) from exc

        for subtopic_id, prereqs in prereq_edges.items():
            con.executemany(
                """
                INSERT INTO subtopic_prerequisites (subtopic_id, prerequisite_id, position)
                VALUES (?, ?, ?)
                """,
                [(subtopic_id, prereq, idx) for idx, prereq in enumerate(prereqs)],
            )

        card_ids: set[str] = set()
        for card in payload.flashcards:
            if card.subtopic_id is not None and card.subtopic_id not in subtopic_ids:
                raise SubjectImportError(
                    400,
                    f"Flashcard references unknown subtopic '{card.subtopic_id}' in subject '{subject_id}'",
                )
            card_id = card.id or f"card-{uuid.uuid4().hex[:12]}"
            con.execute(
                """
                INSERT INTO flashcards (
                    id, subject_id, subtopic_id, front, back,
                    interval_days, streak, due_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    card_id,
                    subject_id,
                    card.subtopic_id,
                    card.front,
                    card.back,
                    card.interval_days,
                    card.streak,
                    card.due_at,
                    ts,
                    ts,
                ),
            )
            card_ids.add(card_id)

        for pos, term in enumerate(payload.glossary_terms):
            if term.card_id is not None and term.card_id not in card_ids:
                raise SubjectImportError(
                    400,
                    f"Glossary term '{term.term}' references unknown card '{term.card_id}' in subject '{subject_id}'",
                )
            if (
                term.introduced_subtopic_id is not None
                and term.introduced_subtopic_id not in subtopic_ids
            ):
                raise SubjectImportError(
                    400,
                    f"Glossary term '{term.term}' references unknown subtopic '{term.introduced_subtopic_id}'",
                )
            for ref_sub in term.used_in:
                if ref_sub not in subtopic_ids:
                    raise SubjectImportError(
                        400,
                        f"Glossary term '{term.term}' used_in references unknown subtopic '{ref_sub}'",
                    )
            for src_id in term.source_ids:
                if src_id not in subject_source_ids:
                    raise SubjectImportError(
                        400,
                        f"Glossary term '{term.term}' references unlinked source '{src_id}'",
                    )
            term_key = term.term_key or canonical_term_key(term.term)
            cur = con.execute(
                """
                INSERT INTO glossary_terms (
                    subject_id, position, term_key, term, definition, tier,
                    cluster, ambiguity_note,
                    card_id, introduced_subtopic_id, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    subject_id,
                    pos,
                    term_key,
                    term.term,
                    term.definition,
                    term.tier,
                    term.cluster,
                    term.ambiguity_note,
                    term.card_id,
                    term.introduced_subtopic_id,
                    ts,
                    ts,
                ),
            )
            term_id = int(cur.lastrowid)
            replace_list_rows(con, "glossary_aliases", "term_id", term_id, "alias", term.aliases)
            con.executemany(
                "INSERT INTO glossary_avoid (term_id, position, term, why) VALUES (?, ?, ?, ?)",
                [(term_id, idx, a.term, a.why) for idx, a in enumerate(term.avoid)],
            )
            replace_list_rows(
                con, "glossary_sources", "term_id", term_id, "source_id", term.source_ids
            )
            replace_list_rows(
                con, "glossary_used_in", "term_id", term_id, "subtopic_id", term.used_in
            )

        for note in payload.notes:
            if note.subtopic_id not in subtopic_ids:
                raise SubjectImportError(
                    400,
                    f"Note references unknown subtopic '{note.subtopic_id}' in subject '{subject_id}'",
                )
            con.execute(
                """
                INSERT INTO notes (id, subject_id, subtopic_id, title, content_markdown, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"note-{uuid.uuid4().hex[:12]}",
                    subject_id,
                    note.subtopic_id,
                    note.title,
                    note.content_markdown,
                    ts,
                    ts,
                ),
            )
    except sqlite3.IntegrityError as exc:
        raise SubjectImportError(400, f"Import failed integrity check: {exc}") from exc

    return subject_id


def import_subject_atomic(db_path: Path, payload: SubjectImportRequest) -> str:
    """Open a DB connection and commit a SubjectImportRequest atomically."""
    with closing(connect_db(db_path)) as con:
        with con:
            return import_subject_tx(con, payload)


def _normalize_outcomes(raw: Any) -> dict[str, str]:
    if isinstance(raw, dict):
        return {str(k): str(v) for k, v in raw.items()}
    if isinstance(raw, list):
        return {f"o{idx + 1}": str(item) for idx, item in enumerate(raw) if str(item).strip()}
    return {}


def _normalize_goal(
    raw: Any,
    *,
    previous_goal: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    if isinstance(raw, str):
        return SubjectGoal(purpose=raw.strip()).model_dump()
    if isinstance(raw, Mapping):
        data = dict(raw)
        if "purpose" not in data and "why" not in data and "summary" in data:
            data["purpose"] = data.pop("summary")
        else:
            data.pop("summary", None)
        if "why" in data and "purpose" in data and data.get("why") != data.get("purpose"):
            prev = previous_goal if isinstance(previous_goal, Mapping) else {}
            purpose_changed = data.get("purpose") != prev.get("purpose")
            why_changed = data.get("why") != prev.get("why")
            if purpose_changed and not why_changed:
                data["why"] = data.get("purpose")
            else:
                data["purpose"] = data.get("why")
        try:
            return SubjectGoal.model_validate(data).model_dump()
        except ValidationError:
            # Preserve malformed values so downstream draft/import validation reports them.
            return data
    return SubjectGoal().model_dump()


def _normalize_cadence(raw: Any) -> dict[str, Any]:
    if isinstance(raw, str):
        return StudyCadence(
            frequency=raw.strip() or DEFAULT_STUDY_CADENCE["frequency"]
        ).model_dump()
    if isinstance(raw, Mapping):
        return dict(raw)
    return StudyCadence().model_dump()


def _normalize_milestones(raw: Any) -> list[dict[str, Any]]:
    items: list[Any]
    if isinstance(raw, str):
        items = [part.strip() for part in re.split(r"[,\n;]+", raw) if part.strip()]
    elif isinstance(raw, list):
        items = raw
    else:
        items = []

    normalized: list[dict[str, Any]] = []
    for idx, item in enumerate(items):
        if isinstance(item, str):
            label = item.strip()
            if label:
                normalized.append(
                    MasteryMilestoneDef(
                        id=_slugify(label, f"milestone-{idx + 1}"),
                        label=label,
                    ).model_dump()
                )
        elif isinstance(item, Mapping):
            data = dict(item)
            label = str(data.get("label") or data.get("title") or data.get("name") or "").strip()
            mid = str(data.get("id") or _slugify(label, f"milestone-{idx + 1}")).strip()
            if label and "label" not in data:
                data["label"] = label
            if mid and "id" not in data:
                data["id"] = mid
            normalized.append(data)
    return normalized


def _normalize_source_dict(raw: Mapping[str, Any], idx: int) -> dict[str, Any]:
    data = dict(raw)
    kind_raw = str(data.pop("kind", "") or "").strip().lower()
    mapped_auth, mapped_qual = _SOURCE_KIND_MAP.get(kind_raw, ("reference", "reference"))

    authority = str(data.get("authority_type") or mapped_auth).strip()
    if authority not in _VALID_AUTHORITY_TYPES:
        authority = mapped_auth
    evidence = str(data.get("evidence_quality") or mapped_qual).strip()
    if evidence not in _VALID_EVIDENCE_QUALITIES:
        evidence = mapped_qual
    src_status = str(data.get("status") or "active").strip()
    if src_status not in _VALID_SOURCE_STATUSES:
        src_status = "active"

    title = str(data.get("title") or "").strip()
    src_id = str(data.get("id") or f"SRC-{_slugify(title, str(idx + 1)).upper()}").strip()
    data.pop("notes", None)

    allowed_fields = set(ImportSourceItem.model_fields)
    cleaned = {k: v for k, v in data.items() if k in allowed_fields}
    cleaned["id"] = src_id
    cleaned["title"] = title or src_id
    cleaned["authority_type"] = authority
    cleaned["evidence_quality"] = evidence
    cleaned["status"] = src_status
    return cleaned


def normalize_onboarding_draft(
    subject_raw: Mapping[str, Any] | None,
    topics_raw: list[Mapping[str, Any]] | None,
    sources_raw: list[Mapping[str, Any]] | None,
    *,
    previous_subject: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    """Normalize an onboarding curriculum draft into canonical schema-compatible dicts."""
    subj_in = dict(subject_raw or {})
    previous_goal = (
        previous_subject.get("goal")
        if isinstance(previous_subject, Mapping)
        and isinstance(previous_subject.get("goal"), Mapping)
        else None
    )
    title = str(subj_in.get("title") or subj_in.get("name") or "").strip()
    subject_id = str(subj_in.get("id") or "").strip()
    if not subject_id and title:
        subject_id = _slugify(title, "new-subject")
    subject = {
        "id": subject_id,
        "title": title,
        "description": str(subj_in.get("description") or "").strip(),
        "order_index": int(subj_in["order_index"]) if isinstance(subj_in.get("order_index"), int) else 0,
        "goal": _normalize_goal(subj_in.get("goal"), previous_goal=previous_goal),
        "cadence": _normalize_cadence(subj_in.get("cadence")),
        "milestones": _normalize_milestones(subj_in.get("milestones")),
    }

    sources: list[dict[str, Any]] = []
    for idx, src in enumerate(sources_raw or []):
        if isinstance(src, Mapping):
            sources.append(_normalize_source_dict(src, idx))

    topics: list[dict[str, Any]] = []
    for t_idx, topic in enumerate(topics_raw or []):
        if not isinstance(topic, Mapping):
            continue
        t_pos = topic.get("order_index")
        if t_pos is None:
            t_pos = topic.get("position")
        t_subtopics: list[dict[str, Any]] = []
        for s_idx, sub in enumerate(topic.get("subtopics") or []):
            if not isinstance(sub, Mapping):
                continue
            s_pos = sub.get("order_index")
            if s_pos is None:
                s_pos = sub.get("position")
            t_subtopics.append(
                {
                    "id": str(sub.get("id") or "").strip(),
                    "title": str(sub.get("title") or "").strip(),
                    "description": str(sub.get("description") or "").strip(),
                    "order_index": int(s_pos) if isinstance(s_pos, int) else s_idx,
                    "tier": str(sub.get("tier") or "core").strip() or "core",
                    "outcomes": _normalize_outcomes(sub.get("outcomes")),
                    "source_ids": [str(x).strip() for x in (sub.get("source_ids") or []) if str(x).strip()],
                    "prerequisites": [
                        str(x).strip() for x in (sub.get("prerequisites") or []) if str(x).strip()
                    ],
                    **({"archived": bool(sub.get("archived"))} if "archived" in sub else {}),
                }
            )
        topics.append(
            {
                "id": str(topic.get("id") or "").strip(),
                "title": str(topic.get("title") or "").strip(),
                "description": str(topic.get("description") or "").strip(),
                "order_index": int(t_pos) if isinstance(t_pos, int) else t_idx,
                "subtopics": t_subtopics,
            }
        )

    return subject, topics, sources


def _format_validation_error(exc: ValidationError) -> list[str]:
    errors: list[str] = []
    for err in exc.errors():
        loc = ".".join(str(part) for part in err.get("loc", ()))
        msg = err.get("msg", "Invalid value")
        errors.append(f"{loc}: {msg}" if loc else msg)
    return errors


def parse_subject_import_request(
    subject_raw: Mapping[str, Any] | None,
    topics_raw: list[Mapping[str, Any]] | None,
    sources_raw: list[Mapping[str, Any]] | None,
) -> tuple[SubjectImportRequest | None, list[str]]:
    """Normalize and schema-validate a Subject document payload."""
    subject, topics, sources = normalize_onboarding_draft(subject_raw, topics_raw, sources_raw)
    try:
        import_req = SubjectImportRequest.model_validate(
            {"subject": subject, "topics": topics, "sources": sources}
        )
    except ValidationError as exc:
        return None, _format_validation_error(exc)
    return import_req, []


def validate_subject_document_references(
    con: sqlite3.Connection | None,
    import_req: SubjectImportRequest,
    *,
    subject_id: str | None = None,
    extra_allowed_source_ids: set[str] | None = None,
) -> list[str]:
    """Shared duplicate, source-link, DAG, and DB uniqueness validation."""
    errors: list[str] = []
    source_ids = [s.id for s in import_req.sources]
    seen_sources: set[str] = set()
    for sid in source_ids:
        if sid in seen_sources:
            errors.append(f"Duplicate source ID '{sid}'.")
        seen_sources.add(sid)
    allowed_sources = seen_sources | set(extra_allowed_source_ids or set())

    if con is not None:
        if subject_id is None:
            if con.execute(
                "SELECT 1 FROM subjects WHERE id = ?", (import_req.subject.id,)
            ).fetchone():
                errors.append(f"Subject '{import_req.subject.id}' already exists.")
        for src in import_req.sources:
            existing = con.execute("SELECT id FROM sources WHERE id = ?", (src.id,)).fetchone()
            if existing is None:
                continue
            links = {
                str(row["subject_id"])
                for row in con.execute(
                    "SELECT subject_id FROM source_subjects WHERE source_id = ?",
                    (src.id,),
                ).fetchall()
            }
            if subject_id is None:
                if links:
                    errors.append(f"Source ID '{src.id}' already belongs to subject '{next(iter(links))}'.")
            elif links and subject_id not in links:
                errors.append(f"Source ID '{src.id}' already belongs to another subject.")

    topic_ids: set[str] = set()
    subtopic_ids: set[str] = set()
    prereq_edges: dict[str, list[str]] = {}
    for topic in import_req.topics:
        if topic.id in topic_ids:
            errors.append(f"Duplicate topic ID '{topic.id}'.")
        topic_ids.add(topic.id)
        if con is not None:
            existing_topic = con.execute(
                "SELECT subject_id FROM topics WHERE id = ?", (topic.id,)
            ).fetchone()
            if existing_topic is not None and (
                subject_id is None or existing_topic["subject_id"] != subject_id
            ):
                errors.append(f"Topic ID '{topic.id}' already exists in another subject.")
        for subtopic in topic.subtopics:
            if subtopic.id in subtopic_ids:
                errors.append(f"Duplicate subtopic ID '{subtopic.id}'.")
            subtopic_ids.add(subtopic.id)
            if con is not None:
                existing_sub = con.execute(
                    "SELECT subject_id FROM subtopics WHERE id = ?", (subtopic.id,)
                ).fetchone()
                if existing_sub is not None and (
                    subject_id is None or existing_sub["subject_id"] != subject_id
                ):
                    errors.append(
                        f"Subtopic ID '{subtopic.id}' already exists in another subject."
                    )
            prereq_edges[subtopic.id] = dedupe_preserve_order(subtopic.prerequisites)
            for src_id in subtopic.source_ids:
                if src_id not in allowed_sources:
                    if subject_id is None:
                        errors.append(
                            f"Source '{src_id}' referenced by '{subtopic.id}' is not in draft sources."
                        )
                    else:
                        errors.append(
                            f"Source '{src_id}' referenced by '{subtopic.id}' is not linked to subject '{subject_id}'."
                        )

    try:
        validate_prerequisites_dag(prereq_edges, subtopic_ids)
    except DagValidationError as exc:
        errors.append(str(exc))
    return errors


def validate_onboarding_draft(
    db_path: Path | None,
    subject_raw: Mapping[str, Any] | None,
    topics_raw: list[Mapping[str, Any]] | None,
    sources_raw: list[Mapping[str, Any]] | None,
) -> tuple[SubjectImportRequest | None, list[str]]:
    """Validate an onboarding draft against schema, DAG, source links, and uniqueness."""
    import_req, errors = parse_subject_import_request(subject_raw, topics_raw, sources_raw)
    if import_req is None:
        return None, errors
    if db_path is not None and db_path.exists():
        with closing(connect_db(db_path)) as con:
            errors.extend(validate_subject_document_references(con, import_req))
    if errors:
        return None, errors
    return import_req, []
