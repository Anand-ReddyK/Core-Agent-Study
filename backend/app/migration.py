"""Idempotent, transactional migration from legacy Core Study SQLite DB & notes."""

from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import sys
from typing import Any

from app.db import connect_db, init_db, utc_now_iso

MIGRATION_TABLES: tuple[str, ...] = (
    "subjects",
    "topics",
    "subtopics",
    "subtopic_prerequisites",
    "progress_subtopics",
    "assessment_evidence",
    "milestones",
    "milestone_attempts",
    "flashcards",
    "glossaries",
    "glossary_terms",
    "glossary_aliases",
    "glossary_avoid",
    "glossary_sources",
    "glossary_used_in",
    "sources",
    "source_apis",
    "source_capabilities",
    "source_subjects",
    "source_topics",
    "knowledge_packs",
    "knowledge_pack_revisions",
    "knowledge_pack_reviews",
    "knowledge_pack_claims",
    "knowledge_pack_dependencies",
    "sessions",
    "misconceptions",
    "notes",
)


def _open_legacy_readonly(legacy_db_path: Path) -> sqlite3.Connection:
    resolved = legacy_db_path.resolve()
    if not resolved.exists():
        raise FileNotFoundError(f"Legacy database not found: {resolved}")
    uri = f"{resolved.as_uri()}?mode=ro"
    con = sqlite3.connect(uri, uri=True, timeout=15.0)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA query_only = ON")
    return con


def _loads_json(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    return json.loads(raw)


def _dumps_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _mtime_iso(path: Path) -> str:
    return (
        datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _extract_note_title(markdown: str, fallback: str) -> str:
    for line in markdown.splitlines():
        stripped = line.strip()
        if stripped.startswith("# "):
            title = stripped[2:].strip()
            if title:
                return title
    return fallback


def _discover_note_files(notes_dir: Path) -> list[Path]:
    if not notes_dir.exists():
        raise FileNotFoundError(f"Notes directory not found: {notes_dir}")
    return sorted(
        p for p in notes_dir.rglob("*.md") if p.is_file() and p.name.lower() != "readme.md"
    )


def _subject_from_target(
    target: str,
    subtopic_to_subject: dict[str, str],
    valid_subjects: set[str],
) -> str:
    if target in subtopic_to_subject:
        return subtopic_to_subject[target]
    prefix = target.split(".", 1)[0]
    if prefix in valid_subjects:
        return prefix
    raise ValueError(f"Cannot resolve subject_id for target '{target}'")


def _build_subject_milestones(
    legacy_milestones: dict[str, str],
    subject_subtopics: list[dict[str, Any]],
    policy_milestones: dict[str, Any],
) -> list[dict[str, Any]]:
    gate_pass_scores = policy_milestones.get("gate_pass_scores") or {}
    safe_practical_level = int(policy_milestones.get("safe_practical_level", 3))
    prepared_spacing = int(policy_milestones.get("prepared_gate_minimum_spacing_days", 7))

    core_ids = [s["id"] for s in subject_subtopics if s["tier"] == "core"]
    safe_practical_ids = [
        s["id"] for s in subject_subtopics if s["tier"] == "core" and s["safe_practical"]
    ]
    safe_practical_set = set(safe_practical_ids)
    core_and_prepared_ids = [
        s["id"] for s in subject_subtopics if s["tier"] in ("core", "prepared")
    ]
    expert_ids = [s["id"] for s in subject_subtopics if s["tier"] == "expert"]

    milestones: list[dict[str, Any]] = [
        {
            "id": "interview-ready",
            "name": "Interview Ready",
            "order": 1,
            "description": legacy_milestones.get("interview_ready", ""),
            "default_threshold": int(gate_pass_scores.get("interview-ready", 2)),
            "gate_pass_score": int(gate_pass_scores.get("interview-ready", 2)),
            "tiers": {"core": 2},
            "subtopic_thresholds": {sid: 2 for sid in core_ids},
        },
        {
            "id": "safe-target",
            "name": "Safe Target",
            "order": 2,
            "is_default": True,
            "description": (
                f"Core subtopics at mastery >= 2; "
                f"{len(safe_practical_ids)} safe_practical subtopics at mastery >= {safe_practical_level}."
            ),
            "default_threshold": 2,
            "safe_practical_level": safe_practical_level,
            "tiers": {"core": 2},
            "subtopic_thresholds": {
                sid: (safe_practical_level if sid in safe_practical_set else 2)
                for sid in core_ids
            },
            "safe_practical_subtopic_ids": safe_practical_ids,
        },
        {
            "id": "prepared",
            "name": "Prepared",
            "order": 3,
            "description": legacy_milestones.get("prepared", ""),
            "default_threshold": int(gate_pass_scores.get("prepared", 3)),
            "gate_pass_score": int(gate_pass_scores.get("prepared", 3)),
            "min_spacing_days": prepared_spacing,
            "requires_prepared_evidence": 1,
            "tiers": {"core": 3, "prepared": 3},
            "subtopic_thresholds": {sid: 3 for sid in core_and_prepared_ids},
        },
    ]

    if legacy_milestones.get("expert"):
        milestones.append(
            {
                "id": "expert",
                "name": "Expert",
                "order": 4,
                "opt_in": True,
                "description": legacy_milestones["expert"],
                "default_threshold": 3,
                "tiers": {"expert": 3},
                "subtopic_thresholds": {sid: 3 for sid in expert_ids},
            }
        )

    return milestones


def _build_subject_goal(title: str, policy_doc: dict[str, Any]) -> dict[str, Any]:
    return {
        "purpose": f"CS Core fundamentals and interview preparation for {title}",
        "urgency": "high",
        "target_depth": "safe-target",
        "target_date": None,
        "coaching_profile": "interview",
        "legacy_default_target": policy_doc.get("default_target", "safe"),
    }


def _build_subject_cadence(policy_doc: dict[str, Any]) -> dict[str, Any]:
    session_policy = policy_doc.get("session") or {}
    return {
        "sessions_per_week": 4,
        "target_session_minutes": int(session_policy.get("default_minutes", 30)),
        "short_session_minutes": int(session_policy.get("short_minutes", 15)),
        "long_session_minutes": int(session_policy.get("long_minutes", 45)),
        "days_between_nudges": 3,
    }


def _table_counts(con: sqlite3.Connection, tables: tuple[str, ...] = MIGRATION_TABLES) -> dict[str, int]:
    return {t: int(con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]) for t in tables}


def _as_bool_int(value: Any, *, nullable: bool = False) -> int | None:
    if value is None:
        return None if nullable else 0
    return 1 if bool(value) else 0


def migrate_legacy_data(
    legacy_db_path: Path,
    notes_dir: Path,
    target_db_path: Path,
) -> dict[str, Any]:
    """Migrate all legacy CS Core study data and markdown notes into target_db_path."""
    init_db(target_db_path)

    with closing(_open_legacy_readonly(legacy_db_path)) as src, closing(
        connect_db(target_db_path)
    ) as tgt:
        meta_rows = {
            r["key"]: r["value"] for r in src.execute("SELECT key, value FROM meta").fetchall()
        }
        default_created = meta_rows.get("created_at") or utc_now_iso()
        default_updated = meta_rows.get("updated_at") or default_created

        policy_row = src.execute(
            "SELECT data, updated_at FROM documents WHERE name = 'policy'"
        ).fetchone()
        policy_doc = _loads_json(policy_row["data"], {}) if policy_row else {}
        policy_updated = (policy_row["updated_at"] if policy_row else None) or default_updated
        policy_milestones = policy_doc.get("milestones") or {}

        # Load subtopics upfront so Safe Target milestones, prerequisites, and FK lookups are exact.
        raw_subtopics = src.execute(
            "SELECT subtopic_id, subject_id, topic_id, position, tier, safe_practical, data "
            "FROM curriculum_subtopics ORDER BY position"
        ).fetchall()
        subtopics_by_subject: dict[str, list[dict[str, Any]]] = {}
        subtopic_to_subject: dict[str, str] = {}
        subtopic_titles: dict[str, str] = {}
        parsed_subtopics: list[tuple[sqlite3.Row, dict[str, Any]]] = []
        for row in raw_subtopics:
            data = _loads_json(row["data"], {})
            sid = row["subtopic_id"]
            sub_id = row["subject_id"]
            subtopic_to_subject[sid] = sub_id
            subtopic_titles[sid] = data.get("title") or sid
            subtopics_by_subject.setdefault(sub_id, []).append(
                {
                    "id": sid,
                    "tier": row["tier"],
                    "safe_practical": bool(row["safe_practical"]),
                }
            )
            parsed_subtopics.append((row, data))

        note_files = _discover_note_files(notes_dir)

        tgt.execute("PRAGMA foreign_keys = ON")
        tgt.execute("BEGIN IMMEDIATE")
        try:
            # 1. Policy config & meta.
            for key, value in policy_doc.items():
                tgt.execute(
                    """
                    INSERT INTO policy_config (key, value_json, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        value_json = excluded.value_json,
                        updated_at = excluded.updated_at
                    """,
                    (key, _dumps_json(value), policy_updated),
                )

            legacy_meta = {
                "legacy_migration_version": "1",
                "legacy_state_version": str(meta_rows.get("state_version", "")),
                "legacy_created_at": default_created,
                "legacy_updated_at": default_updated,
            }
            for key, value in legacy_meta.items():
                tgt.execute(
                    """
                    INSERT INTO meta (key, value, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        value = excluded.value,
                        updated_at = excluded.updated_at
                    """,
                    (key, value, default_updated),
                )

            # 2. Subjects.
            raw_subjects = src.execute(
                "SELECT subject_id, position, order_index, data "
                "FROM curriculum_subjects ORDER BY order_index, position"
            ).fetchall()
            valid_subjects: set[str] = set()
            for row in raw_subjects:
                data = _loads_json(row["data"], {})
                subject_id = row["subject_id"]
                valid_subjects.add(subject_id)
                title = data.get("title") or subject_id
                description = data.get("description") or ""
                goal = _build_subject_goal(title, policy_doc)
                cadence = _build_subject_cadence(policy_doc)
                milestones = _build_subject_milestones(
                    data.get("milestones") or {},
                    subtopics_by_subject.get(subject_id, []),
                    policy_milestones,
                )
                tgt.execute(
                    """
                    INSERT INTO subjects (
                        id, title, description, order_index,
                        goal_json, cadence_json, milestones_json,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        title = excluded.title,
                        description = excluded.description,
                        order_index = excluded.order_index,
                        goal_json = excluded.goal_json,
                        cadence_json = excluded.cadence_json,
                        milestones_json = excluded.milestones_json,
                        updated_at = excluded.updated_at
                    """,
                    (
                        subject_id,
                        title,
                        description,
                        int(row["order_index"]),
                        _dumps_json(goal),
                        _dumps_json(cadence),
                        _dumps_json(milestones),
                        default_created,
                        default_updated,
                    ),
                )

            # 3. Topics.
            for row in src.execute(
                "SELECT topic_id, subject_id, position, order_index, data "
                "FROM curriculum_topics ORDER BY subject_id, order_index, position"
            ).fetchall():
                data = _loads_json(row["data"], {})
                tgt.execute(
                    """
                    INSERT INTO topics (
                        id, subject_id, title, description, order_index, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        subject_id = excluded.subject_id,
                        title = excluded.title,
                        description = excluded.description,
                        order_index = excluded.order_index,
                        updated_at = excluded.updated_at
                    """,
                    (
                        row["topic_id"],
                        row["subject_id"],
                        data.get("title") or row["topic_id"],
                        data.get("description") or "",
                        int(row["order_index"]),
                        default_created,
                        default_updated,
                    ),
                )

            # 4. Subtopics.
            for row, data in parsed_subtopics:
                tgt.execute(
                    """
                    INSERT INTO subtopics (
                        id, subject_id, topic_id, title, description, order_index,
                        tier, safe_practical, outcomes_json, source_ids_json,
                        data_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        subject_id = excluded.subject_id,
                        topic_id = excluded.topic_id,
                        title = excluded.title,
                        description = excluded.description,
                        order_index = excluded.order_index,
                        tier = excluded.tier,
                        safe_practical = excluded.safe_practical,
                        outcomes_json = excluded.outcomes_json,
                        source_ids_json = excluded.source_ids_json,
                        data_json = excluded.data_json,
                        updated_at = excluded.updated_at
                    """,
                    (
                        row["subtopic_id"],
                        row["subject_id"],
                        row["topic_id"],
                        data.get("title") or row["subtopic_id"],
                        data.get("description") or "",
                        int(row["position"]),
                        row["tier"],
                        _as_bool_int(row["safe_practical"]),
                        _dumps_json(data.get("outcomes") or {}),
                        _dumps_json(data.get("source_ids") or []),
                        row["data"],
                        default_created,
                        default_updated,
                    ),
                )

            # 5. Subtopic prerequisites (after all subtopics exist so FKs hold).
            for row, data in parsed_subtopics:
                sid = row["subtopic_id"]
                prereqs = data.get("prerequisites") or []
                tgt.execute("DELETE FROM subtopic_prerequisites WHERE subtopic_id = ?", (sid,))
                for pos, prereq_id in enumerate(prereqs):
                    if prereq_id == sid:
                        raise ValueError(f"Self-loop prerequisite detected on '{sid}'")
                    if prereq_id not in subtopic_to_subject:
                        raise ValueError(
                            f"Unknown prerequisite '{prereq_id}' referenced by '{sid}'"
                        )
                    tgt.execute(
                        """
                        INSERT INTO subtopic_prerequisites (subtopic_id, prerequisite_id, position)
                        VALUES (?, ?, ?)
                        """,
                        (sid, prereq_id, pos),
                    )

            # 6. Sessions.
            for row in src.execute("SELECT * FROM sessions ORDER BY position").fetchall():
                targets = _loads_json(row["targets"], [])
                if not isinstance(targets, list) or not targets:
                    raise ValueError(f"Session '{row['id']}' has no targets to derive subject_id")
                subject_id = _subject_from_target(
                    str(targets[0]), subtopic_to_subject, valid_subjects
                )
                started_at = row["started_at"] or default_created
                updated_at = row["updated_at"] or started_at
                tgt.execute(
                    """
                    INSERT INTO sessions (
                        id, subject_id, mode, targets_json, status,
                        provider_id, model_id, thread_id,
                        started_at, ended_at, closed_at,
                        active_seconds, wall_seconds, summary,
                        data_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, NULL, NULL, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        subject_id = excluded.subject_id,
                        mode = excluded.mode,
                        targets_json = excluded.targets_json,
                        status = excluded.status,
                        started_at = excluded.started_at,
                        ended_at = excluded.ended_at,
                        closed_at = excluded.closed_at,
                        active_seconds = excluded.active_seconds,
                        wall_seconds = excluded.wall_seconds,
                        summary = excluded.summary,
                        data_json = excluded.data_json,
                        updated_at = excluded.updated_at
                    """,
                    (
                        row["id"],
                        subject_id,
                        row["mode"],
                        _dumps_json(targets),
                        row["status"],
                        started_at,
                        row["ended_at"],
                        row["closed_at"],
                        float(row["active_seconds"] or 0.0),
                        float(row["wall_seconds"] or 0.0),
                        row["summary"],
                        row["data"] or "{}",
                        started_at,
                        updated_at,
                    ),
                )

            # 7. Progress subtopics.
            for row in src.execute("SELECT * FROM progress_subtopics ORDER BY position").fetchall():
                sid = row["subtopic_id"]
                tgt.execute(
                    """
                    INSERT INTO progress_subtopics (
                        subtopic_id, subject_id, mastery, confidence,
                        study_sessions, assessments,
                        last_studied_at, last_assessed_at, last_score, next_review_at,
                        recall_streak, lapses, total_hints, archived,
                        dimensions_json, data_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(subtopic_id) DO UPDATE SET
                        subject_id = excluded.subject_id,
                        mastery = excluded.mastery,
                        confidence = excluded.confidence,
                        study_sessions = excluded.study_sessions,
                        assessments = excluded.assessments,
                        last_studied_at = excluded.last_studied_at,
                        last_assessed_at = excluded.last_assessed_at,
                        last_score = excluded.last_score,
                        next_review_at = excluded.next_review_at,
                        recall_streak = excluded.recall_streak,
                        lapses = excluded.lapses,
                        total_hints = excluded.total_hints,
                        archived = excluded.archived,
                        dimensions_json = excluded.dimensions_json,
                        data_json = excluded.data_json,
                        updated_at = excluded.updated_at
                    """,
                    (
                        sid,
                        subtopic_to_subject[sid],
                        float(row["mastery"]),
                        float(row["confidence"]),
                        int(row["study_sessions"]),
                        int(row["assessments"]),
                        row["last_studied_at"],
                        row["last_assessed_at"],
                        row["last_score"],
                        row["next_review_at"],
                        int(row["recall_streak"]),
                        int(row["lapses"]),
                        int(row["total_hints"]),
                        _as_bool_int(row["archived"]),
                        row["dimensions"] or "{}",
                        row["data"] or "{}",
                        row["updated_at"] or default_updated,
                    ),
                )

            # 8. Assessment evidence.
            for row in src.execute(
                "SELECT * FROM assessment_evidence ORDER BY subtopic_id, position"
            ).fetchall():
                sid = row["subtopic_id"]
                tgt.execute(
                    """
                    INSERT INTO assessment_evidence (
                        evidence_id, subject_id, subtopic_id, position,
                        session_id, timestamp, score, kind, context,
                        concept, concepts_json,
                        teaching_session_id, teaching_timestamp, teaching_source,
                        independence, unseen_scenario, follow_up, hints, answer_summary,
                        delayed, retention_credit, prepared_eligible, legacy_mapped, data_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(evidence_id) DO UPDATE SET
                        subject_id = excluded.subject_id,
                        subtopic_id = excluded.subtopic_id,
                        position = excluded.position,
                        session_id = excluded.session_id,
                        timestamp = excluded.timestamp,
                        score = excluded.score,
                        kind = excluded.kind,
                        context = excluded.context,
                        concept = excluded.concept,
                        concepts_json = excluded.concepts_json,
                        teaching_session_id = excluded.teaching_session_id,
                        teaching_timestamp = excluded.teaching_timestamp,
                        teaching_source = excluded.teaching_source,
                        independence = excluded.independence,
                        unseen_scenario = excluded.unseen_scenario,
                        follow_up = excluded.follow_up,
                        hints = excluded.hints,
                        answer_summary = excluded.answer_summary,
                        delayed = excluded.delayed,
                        retention_credit = excluded.retention_credit,
                        prepared_eligible = excluded.prepared_eligible,
                        legacy_mapped = excluded.legacy_mapped,
                        data_json = excluded.data_json
                    """,
                    (
                        row["evidence_id"],
                        subtopic_to_subject[sid],
                        sid,
                        int(row["position"]),
                        row["session_id"],
                        row["timestamp"],
                        float(row["score"]),
                        row["kind"],
                        row["context"],
                        row["concept"],
                        row["concepts"] or "[]",
                        row["teaching_session_id"],
                        row["teaching_timestamp"],
                        row["teaching_source"],
                        row["independence"],
                        _as_bool_int(row["unseen_scenario"], nullable=True),
                        row["follow_up"],
                        int(row["hints"] or 0),
                        row["answer_summary"],
                        _as_bool_int(row["delayed"], nullable=True),
                        _as_bool_int(row["retention_credit"], nullable=True),
                        _as_bool_int(row["prepared_eligible"], nullable=True),
                        _as_bool_int(row["legacy_mapped"]),
                        row["data"] or "{}",
                    ),
                )

            # 9. Milestones & milestone attempts.
            for row in src.execute(
                "SELECT * FROM milestones ORDER BY position, milestone_position"
            ).fetchall():
                tgt.execute(
                    """
                    INSERT INTO milestones (
                        subject_id, milestone, position, passed, last_result, data_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(subject_id, milestone) DO UPDATE SET
                        position = excluded.position,
                        passed = excluded.passed,
                        last_result = excluded.last_result,
                        data_json = excluded.data_json,
                        updated_at = excluded.updated_at
                    """,
                    (
                        row["subject_id"],
                        row["milestone"],
                        int(row["milestone_position"]),
                        _as_bool_int(row["passed"]),
                        row["last_result"],
                        row["data"] or "{}",
                        default_updated,
                    ),
                )

            for row in src.execute(
                "SELECT * FROM milestone_attempts ORDER BY subject_id, milestone, position"
            ).fetchall():
                data = _loads_json(row["data"], {})
                tgt.execute(
                    """
                    INSERT INTO milestone_attempts (
                        subject_id, milestone, position, timestamp,
                        session_id, score, passed, data_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(subject_id, milestone, position) DO UPDATE SET
                        timestamp = excluded.timestamp,
                        session_id = excluded.session_id,
                        score = excluded.score,
                        passed = excluded.passed,
                        data_json = excluded.data_json
                    """,
                    (
                        row["subject_id"],
                        row["milestone"],
                        int(row["position"]),
                        row["timestamp"],
                        row["session_id"],
                        row["score"],
                        _as_bool_int(data.get("passed", False)),
                        row["data"] or "{}",
                    ),
                )

            # 10. Misconceptions.
            for row in src.execute("SELECT * FROM misconceptions ORDER BY created_at").fetchall():
                sid = row["target"]
                subject_id = _subject_from_target(sid, subtopic_to_subject, valid_subjects)
                tgt.execute(
                    """
                    INSERT INTO misconceptions (
                        id, subject_id, subtopic_id, session_id, text, status,
                        remediation, review_within_days, review_due_at,
                        resolved_at, resolution, data_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        subject_id = excluded.subject_id,
                        subtopic_id = excluded.subtopic_id,
                        session_id = excluded.session_id,
                        text = excluded.text,
                        status = excluded.status,
                        remediation = excluded.remediation,
                        review_within_days = excluded.review_within_days,
                        review_due_at = excluded.review_due_at,
                        resolved_at = excluded.resolved_at,
                        resolution = excluded.resolution,
                        data_json = excluded.data_json,
                        updated_at = excluded.updated_at
                    """,
                    (
                        row["misconception_id"],
                        subject_id,
                        sid,
                        row["session_id"],
                        row["text"],
                        row["status"],
                        row["remediation"],
                        row["review_within_days"],
                        row["review_due_at"],
                        row["resolved_at"],
                        row["resolution"],
                        row["data"] or "{}",
                        row["created_at"] or default_created,
                        row["updated_at"] or default_updated,
                    ),
                )

            # 11. Sources & child tables (preserving all multi-subject associations).
            for row in src.execute("SELECT * FROM sources ORDER BY position").fetchall():
                data = _loads_json(row["data"], {})
                urls = data.get("urls")
                url = urls[0] if isinstance(urls, list) and urls else data.get("url")
                source_id = row["source_id"]
                tgt.execute(
                    """
                    INSERT INTO sources (
                        id, authority_type, evidence_quality, status,
                        title, url, accessed_at, reviewed_at, review_by,
                        implementation, license_name, legacy, data_json,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        authority_type = excluded.authority_type,
                        evidence_quality = excluded.evidence_quality,
                        status = excluded.status,
                        title = excluded.title,
                        url = excluded.url,
                        accessed_at = excluded.accessed_at,
                        reviewed_at = excluded.reviewed_at,
                        review_by = excluded.review_by,
                        implementation = excluded.implementation,
                        license_name = excluded.license_name,
                        legacy = excluded.legacy,
                        data_json = excluded.data_json,
                        updated_at = excluded.updated_at
                    """,
                    (
                        source_id,
                        row["authority_type"],
                        row["evidence_quality"],
                        row["status"],
                        data.get("title") or "",
                        url,
                        row["accessed_at"],
                        row["reviewed_at"],
                        row["review_by"],
                        row["implementation"],
                        row["license_name"],
                        _as_bool_int(row["legacy"]),
                        row["data"] or "{}",
                        row["created_at"] or default_created,
                        row["updated_at"] or default_updated,
                    ),
                )
                for child_table in (
                    "source_apis",
                    "source_capabilities",
                    "source_subjects",
                    "source_topics",
                ):
                    tgt.execute(f"DELETE FROM {child_table} WHERE source_id = ?", (source_id,))

            for row in src.execute(
                "SELECT source_id, position, api FROM source_apis ORDER BY source_id, position"
            ).fetchall():
                tgt.execute(
                    "INSERT INTO source_apis (source_id, position, api) VALUES (?, ?, ?)",
                    (row["source_id"], int(row["position"]), row["api"]),
                )
            for row in src.execute(
                "SELECT source_id, position, capability FROM source_capabilities ORDER BY source_id, position"
            ).fetchall():
                tgt.execute(
                    "INSERT INTO source_capabilities (source_id, position, capability) VALUES (?, ?, ?)",
                    (row["source_id"], int(row["position"]), row["capability"]),
                )
            for row in src.execute(
                "SELECT source_id, position, subject_id FROM source_subjects ORDER BY source_id, position"
            ).fetchall():
                tgt.execute(
                    "INSERT INTO source_subjects (source_id, subject_id, position) VALUES (?, ?, ?)",
                    (row["source_id"], row["subject_id"], int(row["position"])),
                )
            for row in src.execute(
                "SELECT source_id, position, topic FROM source_topics ORDER BY source_id, position"
            ).fetchall():
                tgt.execute(
                    "INSERT INTO source_topics (source_id, position, topic) VALUES (?, ?, ?)",
                    (row["source_id"], int(row["position"]), row["topic"]),
                )

            # 12. Flashcards.
            for row in src.execute("SELECT * FROM flashcards ORDER BY position").fetchall():
                data = _loads_json(row["data"], {})
                target = row["target"]
                subtopic_id = target if target in subtopic_to_subject else None
                subject_id = _subject_from_target(target, subtopic_to_subject, valid_subjects)
                interval_days = int(round(float(row["interval_days"] or 0)))
                tgt.execute(
                    """
                    INSERT INTO flashcards (
                        id, subject_id, subtopic_id, front, back,
                        interval_days, streak, due_at, last_score, last_reviewed_at,
                        archived, data_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        subject_id = excluded.subject_id,
                        subtopic_id = excluded.subtopic_id,
                        front = excluded.front,
                        back = excluded.back,
                        interval_days = excluded.interval_days,
                        streak = excluded.streak,
                        due_at = excluded.due_at,
                        last_score = excluded.last_score,
                        last_reviewed_at = excluded.last_reviewed_at,
                        archived = excluded.archived,
                        data_json = excluded.data_json,
                        updated_at = excluded.updated_at
                    """,
                    (
                        row["id"],
                        subject_id,
                        subtopic_id,
                        row["front"],
                        row["back"],
                        interval_days,
                        int(row["streak"] or 0),
                        row["due_at"],
                        row["last_score"],
                        row["last_reviewed_at"],
                        _as_bool_int(data.get("archived", False)),
                        row["data"] or "{}",
                        row["created_at"] or default_created,
                        row["updated_at"] or default_updated,
                    ),
                )

            # 13. Glossaries, terms, and child tables (preserving shared card_id links).
            glossary_updated_by_subject: dict[str, str] = {}
            for row in src.execute("SELECT * FROM glossaries ORDER BY subject_id").fetchall():
                updated_at = row["updated_at"] or default_updated
                glossary_updated_by_subject[row["subject_id"]] = updated_at
                tgt.execute(
                    """
                    INSERT INTO glossaries (subject_id, schema_version, data_json, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(subject_id) DO UPDATE SET
                        schema_version = excluded.schema_version,
                        data_json = excluded.data_json,
                        updated_at = excluded.updated_at
                    """,
                    (
                        row["subject_id"],
                        int(row["schema_version"] or 1),
                        row["data"] or "{}",
                        updated_at,
                    ),
                )

            term_id_by_key: dict[tuple[str, int], int] = {}
            for row in src.execute(
                "SELECT * FROM glossary_terms ORDER BY subject_id, position"
            ).fetchall():
                data = _loads_json(row["data"], {})
                subject_id = row["subject_id"]
                g_updated = glossary_updated_by_subject.get(subject_id, default_updated)
                created_at = row["introduced_timestamp"] or g_updated
                tgt.execute(
                    """
                    INSERT INTO glossary_terms (
                        subject_id, position, term_key, term, definition, tier,
                        card_id, introduced_subtopic_id, introduced_session_id,
                        introduced_timestamp, archived, data_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(subject_id, term_key) DO UPDATE SET
                        position = excluded.position,
                        term = excluded.term,
                        definition = excluded.definition,
                        tier = excluded.tier,
                        card_id = excluded.card_id,
                        introduced_subtopic_id = excluded.introduced_subtopic_id,
                        introduced_session_id = excluded.introduced_session_id,
                        introduced_timestamp = excluded.introduced_timestamp,
                        archived = excluded.archived,
                        data_json = excluded.data_json,
                        updated_at = excluded.updated_at
                    """,
                    (
                        subject_id,
                        int(row["position"]),
                        row["term_key"],
                        row["term"],
                        row["definition"],
                        row["tier"],
                        row["card_id"],
                        row["introduced_subtopic"],
                        row["introduced_session_id"],
                        row["introduced_timestamp"],
                        _as_bool_int(data.get("archived", False)),
                        row["data"] or "{}",
                        created_at,
                        g_updated,
                    ),
                )
                term_id = int(
                    tgt.execute(
                        "SELECT id FROM glossary_terms WHERE subject_id = ? AND term_key = ?",
                        (subject_id, row["term_key"]),
                    ).fetchone()[0]
                )
                term_id_by_key[(subject_id, int(row["position"]))] = term_id
                for child_table in (
                    "glossary_aliases",
                    "glossary_avoid",
                    "glossary_sources",
                    "glossary_used_in",
                ):
                    tgt.execute(f"DELETE FROM {child_table} WHERE term_id = ?", (term_id,))

            for row in src.execute(
                "SELECT subject_id, term_position, position, alias FROM glossary_aliases "
                "ORDER BY subject_id, term_position, position"
            ).fetchall():
                term_id = term_id_by_key[(row["subject_id"], int(row["term_position"]))]
                tgt.execute(
                    "INSERT INTO glossary_aliases (term_id, position, alias) VALUES (?, ?, ?)",
                    (term_id, int(row["position"]), row["alias"]),
                )
            for row in src.execute(
                "SELECT subject_id, term_position, position, term, why FROM glossary_avoid "
                "ORDER BY subject_id, term_position, position"
            ).fetchall():
                term_id = term_id_by_key[(row["subject_id"], int(row["term_position"]))]
                tgt.execute(
                    "INSERT INTO glossary_avoid (term_id, position, term, why) VALUES (?, ?, ?, ?)",
                    (term_id, int(row["position"]), row["term"], row["why"] or ""),
                )
            for row in src.execute(
                "SELECT subject_id, term_position, position, source_id FROM glossary_sources "
                "ORDER BY subject_id, term_position, position"
            ).fetchall():
                term_id = term_id_by_key[(row["subject_id"], int(row["term_position"]))]
                tgt.execute(
                    "INSERT INTO glossary_sources (term_id, position, source_id) VALUES (?, ?, ?)",
                    (term_id, int(row["position"]), row["source_id"]),
                )
            for row in src.execute(
                "SELECT subject_id, term_position, position, subtopic_id FROM glossary_used_in "
                "ORDER BY subject_id, term_position, position"
            ).fetchall():
                term_id = term_id_by_key[(row["subject_id"], int(row["term_position"]))]
                tgt.execute(
                    "INSERT INTO glossary_used_in (term_id, position, subtopic_id) VALUES (?, ?, ?)",
                    (term_id, int(row["position"]), row["subtopic_id"]),
                )

            # 14. Knowledge packs, revisions, reviews, claims, dependencies.
            for row in src.execute("SELECT * FROM knowledge_packs ORDER BY pack_id").fetchall():
                subtopic_id = row["target"]
                subject_id = _subject_from_target(subtopic_id, subtopic_to_subject, valid_subjects)
                tgt.execute(
                    """
                    INSERT INTO knowledge_packs (
                        pack_id, subject_id, subtopic_id, active_revision,
                        latest_revision, status, data_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(pack_id) DO UPDATE SET
                        subject_id = excluded.subject_id,
                        subtopic_id = excluded.subtopic_id,
                        active_revision = excluded.active_revision,
                        latest_revision = excluded.latest_revision,
                        status = excluded.status,
                        data_json = excluded.data_json,
                        updated_at = excluded.updated_at
                    """,
                    (
                        row["pack_id"],
                        subject_id,
                        subtopic_id,
                        row["active_revision"],
                        int(row["latest_revision"] or 0),
                        row["status"],
                        row["data"] or "{}",
                        row["created_at"] or default_created,
                        row["updated_at"] or default_updated,
                    ),
                )

            for row in src.execute(
                "SELECT * FROM knowledge_pack_revisions ORDER BY pack_id, revision"
            ).fetchall():
                tgt.execute(
                    """
                    INSERT INTO knowledge_pack_revisions (
                        pack_id, revision, revision_id, schema_version, subtopic_id,
                        digest, content_digest, status, author, curriculum_fingerprint,
                        valid_until, created_at, reviewed_at, published_at, superseded_at,
                        status_reason, stale_at, stale_reason, stale_by_correction,
                        source_checksums_json, data_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(pack_id, revision) DO UPDATE SET
                        revision_id = excluded.revision_id,
                        schema_version = excluded.schema_version,
                        subtopic_id = excluded.subtopic_id,
                        digest = excluded.digest,
                        content_digest = excluded.content_digest,
                        status = excluded.status,
                        author = excluded.author,
                        curriculum_fingerprint = excluded.curriculum_fingerprint,
                        valid_until = excluded.valid_until,
                        reviewed_at = excluded.reviewed_at,
                        published_at = excluded.published_at,
                        superseded_at = excluded.superseded_at,
                        status_reason = excluded.status_reason,
                        stale_at = excluded.stale_at,
                        stale_reason = excluded.stale_reason,
                        stale_by_correction = excluded.stale_by_correction,
                        source_checksums_json = excluded.source_checksums_json,
                        data_json = excluded.data_json
                    """,
                    (
                        row["pack_id"],
                        int(row["revision"]),
                        row["revision_id"],
                        int(row["schema_version"] or 1),
                        row["target"],
                        row["digest"] or "",
                        row["content_digest"] or "",
                        row["status"],
                        row["author"],
                        row["curriculum_fingerprint"],
                        row["valid_until"],
                        row["created_at"] or default_created,
                        row["reviewed_at"],
                        row["published_at"],
                        row["superseded_at"],
                        row["status_reason"],
                        row["stale_at"],
                        row["stale_reason"],
                        row["stale_by_correction"],
                        row["source_checksums_json"] or "{}",
                        row["data"] or "{}",
                    ),
                )
                tgt.execute(
                    "DELETE FROM knowledge_pack_dependencies WHERE pack_id = ? AND revision = ?",
                    (row["pack_id"], int(row["revision"])),
                )

            for row in src.execute(
                "SELECT * FROM knowledge_pack_reviews ORDER BY pack_id, revision, review_id"
            ).fetchall():
                tgt.execute(
                    """
                    INSERT INTO knowledge_pack_reviews (
                        review_id, pack_id, revision, content_digest,
                        reviewer_identity, reviewer_kind, fresh_context,
                        decision, reviewed_at, findings_json, data_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(review_id) DO UPDATE SET
                        pack_id = excluded.pack_id,
                        revision = excluded.revision,
                        content_digest = excluded.content_digest,
                        reviewer_identity = excluded.reviewer_identity,
                        reviewer_kind = excluded.reviewer_kind,
                        fresh_context = excluded.fresh_context,
                        decision = excluded.decision,
                        reviewed_at = excluded.reviewed_at,
                        findings_json = excluded.findings_json,
                        data_json = excluded.data_json
                    """,
                    (
                        row["review_id"],
                        row["pack_id"],
                        int(row["revision"]),
                        row["content_digest"] or "",
                        row["reviewer_identity"],
                        row["reviewer_kind"],
                        _as_bool_int(row["fresh_context"]),
                        row["decision"],
                        row["reviewed_at"],
                        row["findings_json"] or "[]",
                        row["data"] or "{}",
                        row["created_at"] or default_created,
                    ),
                )

            for row in src.execute(
                "SELECT * FROM knowledge_pack_claims ORDER BY pack_id, revision, position"
            ).fetchall():
                tgt.execute(
                    """
                    INSERT INTO knowledge_pack_claims (
                        pack_id, revision, claim_id, position, claim_type,
                        statement, scope_json, source_ids_json, locators_json, data_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(pack_id, revision, claim_id) DO UPDATE SET
                        position = excluded.position,
                        claim_type = excluded.claim_type,
                        statement = excluded.statement,
                        scope_json = excluded.scope_json,
                        source_ids_json = excluded.source_ids_json,
                        locators_json = excluded.locators_json,
                        data_json = excluded.data_json
                    """,
                    (
                        row["pack_id"],
                        int(row["revision"]),
                        row["claim_id"],
                        int(row["position"]),
                        row["claim_type"],
                        row["statement"],
                        row["scope_json"] or "{}",
                        row["source_ids_json"] or "[]",
                        row["locators_json"] or "[]",
                        row["data"] or "{}",
                    ),
                )

            for row in src.execute(
                "SELECT * FROM knowledge_pack_dependencies ORDER BY pack_id, revision, position"
            ).fetchall():
                tgt.execute(
                    """
                    INSERT INTO knowledge_pack_dependencies (
                        pack_id, revision, position, relation, target,
                        dep_pack_id, dep_revision, dep_digest, data_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        row["pack_id"],
                        int(row["revision"]),
                        int(row["position"]),
                        row["relation"],
                        row["target"],
                        row["dep_pack_id"],
                        row["dep_revision"],
                        row["dep_digest"],
                        row["data"] or "{}",
                    ),
                )

            # 15. Markdown notes from disk (excluding README.md).
            for note_path in note_files:
                subtopic_id = note_path.stem
                if subtopic_id not in subtopic_to_subject:
                    raise ValueError(
                        f"Note file '{note_path}' does not match any migrated subtopic_id"
                    )
                subject_id = subtopic_to_subject[subtopic_id]
                content = note_path.read_text(encoding="utf-8")
                title = _extract_note_title(content, subtopic_titles.get(subtopic_id, subtopic_id))
                rel_path = note_path.relative_to(notes_dir).as_posix()
                note_ts = _mtime_iso(note_path)
                tgt.execute(
                    """
                    INSERT INTO notes (
                        id, subject_id, subtopic_id, title, content_markdown,
                        source_path, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(subject_id, subtopic_id) DO UPDATE SET
                        title = excluded.title,
                        content_markdown = excluded.content_markdown,
                        source_path = excluded.source_path,
                        updated_at = excluded.updated_at
                    """,
                    (
                        f"note:{subtopic_id}",
                        subject_id,
                        subtopic_id,
                        title,
                        content,
                        rel_path,
                        note_ts,
                        note_ts,
                    ),
                )

            fk_errors = [dict(r) for r in tgt.execute("PRAGMA foreign_key_check").fetchall()]
            if fk_errors:
                raise ValueError(f"Foreign key violations after migration: {fk_errors}")

            tgt.commit()
        except Exception:
            tgt.rollback()
            raise

        target_counts = _table_counts(tgt)

    return {
        "target_db": str(target_db_path),
        "target_counts": target_counts,
        "notes_migrated": len(note_files),
    }


def verify_parity(
    legacy_db_path: Path,
    target_db_path: Path,
    notes_dir: Path,
) -> dict[str, Any]:
    """Verify count, value, milestone, and FK parity between legacy inputs and migrated DB."""
    mismatches: list[str] = []
    note_files = _discover_note_files(notes_dir)

    with closing(_open_legacy_readonly(legacy_db_path)) as src, closing(
        connect_db(target_db_path)
    ) as tgt:
        legacy_prereq_count = sum(
            len(_loads_json(r[0], {}).get("prerequisites") or [])
            for r in src.execute("SELECT data FROM curriculum_subtopics").fetchall()
        )
        legacy_counts: dict[str, int] = {
            "subjects": src.execute("SELECT COUNT(*) FROM curriculum_subjects").fetchone()[0],
            "topics": src.execute("SELECT COUNT(*) FROM curriculum_topics").fetchone()[0],
            "subtopics": src.execute("SELECT COUNT(*) FROM curriculum_subtopics").fetchone()[0],
            "subtopic_prerequisites": legacy_prereq_count,
            "progress_subtopics": src.execute("SELECT COUNT(*) FROM progress_subtopics").fetchone()[0],
            "assessment_evidence": src.execute("SELECT COUNT(*) FROM assessment_evidence").fetchone()[0],
            "milestones": src.execute("SELECT COUNT(*) FROM milestones").fetchone()[0],
            "milestone_attempts": src.execute("SELECT COUNT(*) FROM milestone_attempts").fetchone()[0],
            "flashcards": src.execute("SELECT COUNT(*) FROM flashcards").fetchone()[0],
            "glossaries": src.execute("SELECT COUNT(*) FROM glossaries").fetchone()[0],
            "glossary_terms": src.execute("SELECT COUNT(*) FROM glossary_terms").fetchone()[0],
            "glossary_aliases": src.execute("SELECT COUNT(*) FROM glossary_aliases").fetchone()[0],
            "glossary_avoid": src.execute("SELECT COUNT(*) FROM glossary_avoid").fetchone()[0],
            "glossary_sources": src.execute("SELECT COUNT(*) FROM glossary_sources").fetchone()[0],
            "glossary_used_in": src.execute("SELECT COUNT(*) FROM glossary_used_in").fetchone()[0],
            "sources": src.execute("SELECT COUNT(*) FROM sources").fetchone()[0],
            "source_apis": src.execute("SELECT COUNT(*) FROM source_apis").fetchone()[0],
            "source_capabilities": src.execute("SELECT COUNT(*) FROM source_capabilities").fetchone()[0],
            "source_subjects": src.execute("SELECT COUNT(*) FROM source_subjects").fetchone()[0],
            "source_topics": src.execute("SELECT COUNT(*) FROM source_topics").fetchone()[0],
            "knowledge_packs": src.execute("SELECT COUNT(*) FROM knowledge_packs").fetchone()[0],
            "knowledge_pack_revisions": src.execute(
                "SELECT COUNT(*) FROM knowledge_pack_revisions"
            ).fetchone()[0],
            "knowledge_pack_reviews": src.execute(
                "SELECT COUNT(*) FROM knowledge_pack_reviews"
            ).fetchone()[0],
            "knowledge_pack_claims": src.execute(
                "SELECT COUNT(*) FROM knowledge_pack_claims"
            ).fetchone()[0],
            "knowledge_pack_dependencies": src.execute(
                "SELECT COUNT(*) FROM knowledge_pack_dependencies"
            ).fetchone()[0],
            "sessions": src.execute("SELECT COUNT(*) FROM sessions").fetchone()[0],
            "misconceptions": src.execute("SELECT COUNT(*) FROM misconceptions").fetchone()[0],
            "notes": len(note_files),
        }
        target_counts = _table_counts(tgt)

        for table in MIGRATION_TABLES:
            if legacy_counts[table] != target_counts[table]:
                mismatches.append(
                    f"count:{table} legacy={legacy_counts[table]} target={target_counts[table]}"
                )

        # Progress values parity.
        tgt_prog = {
            r["subtopic_id"]: r
            for r in tgt.execute("SELECT * FROM progress_subtopics").fetchall()
        }
        for row in src.execute("SELECT * FROM progress_subtopics").fetchall():
            trow = tgt_prog.get(row["subtopic_id"])
            if trow is None:
                mismatches.append(f"progress:missing:{row['subtopic_id']}")
                continue
            for col in (
                "mastery",
                "confidence",
                "study_sessions",
                "assessments",
                "last_studied_at",
                "last_assessed_at",
                "last_score",
                "next_review_at",
                "recall_streak",
                "lapses",
                "total_hints",
                "archived",
            ):
                if trow[col] != row[col]:
                    mismatches.append(
                        f"progress:{row['subtopic_id']}.{col} legacy={row[col]!r} target={trow[col]!r}"
                    )

        # Evidence values parity.
        tgt_ev = {
            r["evidence_id"]: r
            for r in tgt.execute("SELECT * FROM assessment_evidence").fetchall()
        }
        for row in src.execute("SELECT * FROM assessment_evidence").fetchall():
            trow = tgt_ev.get(row["evidence_id"])
            if trow is None:
                mismatches.append(f"evidence:missing:{row['evidence_id']}")
                continue
            for col in ("score", "kind", "context", "session_id", "timestamp"):
                if trow[col] != row[col]:
                    mismatches.append(
                        f"evidence:{row['evidence_id']}.{col} legacy={row[col]!r} target={trow[col]!r}"
                    )

        # Flashcard values parity.
        tgt_cards = {r["id"]: r for r in tgt.execute("SELECT * FROM flashcards").fetchall()}
        for row in src.execute("SELECT * FROM flashcards").fetchall():
            trow = tgt_cards.get(row["id"])
            if trow is None:
                mismatches.append(f"flashcard:missing:{row['id']}")
                continue
            for col in ("front", "back", "streak", "last_score", "last_reviewed_at", "due_at"):
                if trow[col] != row[col]:
                    mismatches.append(
                        f"flashcard:{row['id']}.{col} legacy={row[col]!r} target={trow[col]!r}"
                    )
            expected_interval = int(round(float(row["interval_days"] or 0)))
            if trow["interval_days"] != expected_interval:
                mismatches.append(
                    f"flashcard:{row['id']}.interval_days legacy={expected_interval} target={trow['interval_days']}"
                )

        # Glossary card link parity (including shared cards).
        legacy_links = src.execute(
            "SELECT COUNT(*), COUNT(DISTINCT card_id) FROM glossary_terms WHERE card_id IS NOT NULL"
        ).fetchone()
        target_links = tgt.execute(
            "SELECT COUNT(*), COUNT(DISTINCT card_id) FROM glossary_terms WHERE card_id IS NOT NULL"
        ).fetchone()
        if tuple(legacy_links) != tuple(target_links):
            mismatches.append(
                f"glossary_card_links legacy={tuple(legacy_links)} target={tuple(target_links)}"
            )

        # Multi-subject source association parity.
        legacy_ss = {
            (r["source_id"], r["subject_id"])
            for r in src.execute("SELECT source_id, subject_id FROM source_subjects").fetchall()
        }
        target_ss = {
            (r["source_id"], r["subject_id"])
            for r in tgt.execute("SELECT source_id, subject_id FROM source_subjects").fetchall()
        }
        if legacy_ss != target_ss:
            mismatches.append(
                f"source_subjects diff missing={sorted(legacy_ss - target_ss)} extra={sorted(target_ss - legacy_ss)}"
            )

        # Knowledge pack claims parity.
        tgt_claims = {
            (r["pack_id"], r["revision"], r["claim_id"]): r["statement"]
            for r in tgt.execute(
                "SELECT pack_id, revision, claim_id, statement FROM knowledge_pack_claims"
            ).fetchall()
        }
        for row in src.execute(
            "SELECT pack_id, revision, claim_id, statement FROM knowledge_pack_claims"
        ).fetchall():
            key = (row["pack_id"], int(row["revision"]), row["claim_id"])
            if tgt_claims.get(key) != row["statement"]:
                mismatches.append(f"claim:{key} mismatch")

        # Safe Target milestone preservation parity.
        safe_practical_by_subject: dict[str, set[str]] = {}
        for row in src.execute(
            "SELECT subject_id, subtopic_id FROM curriculum_subtopics WHERE safe_practical = 1"
        ).fetchall():
            safe_practical_by_subject.setdefault(row["subject_id"], set()).add(row["subtopic_id"])
        for row in tgt.execute("SELECT id, milestones_json FROM subjects").fetchall():
            milestones = {m["id"]: m for m in _loads_json(row["milestones_json"], [])}
            safe = milestones.get("safe-target")
            if safe is None:
                mismatches.append(f"milestone:missing_safe_target:{row['id']}")
                continue
            thresholds = safe.get("subtopic_thresholds") or {}
            expected_sp = safe_practical_by_subject.get(row["id"], set())
            actual_sp = {sid for sid, lvl in thresholds.items() if lvl == 3}
            if actual_sp != expected_sp:
                mismatches.append(
                    f"milestone:safe_practical:{row['id']} missing={sorted(expected_sp - actual_sp)} extra={sorted(actual_sp - expected_sp)}"
                )

        # Notes content parity.
        tgt_notes = {
            r["subtopic_id"]: r["content_markdown"]
            for r in tgt.execute("SELECT subtopic_id, content_markdown FROM notes").fetchall()
        }
        for note_path in note_files:
            sid = note_path.stem
            expected_md = note_path.read_text(encoding="utf-8")
            if tgt_notes.get(sid) != expected_md:
                mismatches.append(f"note:{sid} content mismatch")

        fk_errors = [dict(r) for r in tgt.execute("PRAGMA foreign_key_check").fetchall()]

    return {
        "ok": len(mismatches) == 0 and len(fk_errors) == 0,
        "legacy_counts": legacy_counts,
        "target_counts": target_counts,
        "mismatches": mismatches,
        "foreign_key_errors": fk_errors,
    }


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Migrate legacy Core Study SQLite DB and markdown notes into the workbench DB."
    )
    parser.add_argument("--legacy-db", type=Path, required=True, help="Path to legacy state/study.db")
    parser.add_argument("--notes-dir", type=Path, required=True, help="Path to legacy notes directory")
    parser.add_argument("--target-db", type=Path, required=True, help="Path to target workbench SQLite DB")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    migration_report = migrate_legacy_data(args.legacy_db, args.notes_dir, args.target_db)
    parity_report = verify_parity(args.legacy_db, args.target_db, args.notes_dir)
    print(json.dumps({"migration": migration_report, "parity": parity_report}, indent=2))
    return 0 if parity_report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
