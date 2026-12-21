"""Idempotent, transactional migration from legacy Core Study SQLite DB & notes."""

from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import sys
from typing import Any, Iterable, Sequence

from app.db import connect_db, init_db, utc_now_iso
from app.domain.dag import validate_prerequisites_dag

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

LEGACY_SESSION_STATUS_MAP: dict[str, str] = {
    "finished": "closed",
}


def _map_session_status(raw_status: str) -> str:
    return LEGACY_SESSION_STATUS_MAP.get(raw_status, raw_status)


def _open_legacy_readonly(legacy_db_path: Path) -> sqlite3.Connection:
    resolved = legacy_db_path.resolve()
    if not resolved.exists():
        raise FileNotFoundError(f"Legacy database not found: {resolved}")
    con = sqlite3.connect(f"{resolved.as_uri()}?mode=ro", uri=True, timeout=15.0)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA query_only = ON")
    return con


def _loads_json(raw: str | None, default: Any) -> Any:
    return json.loads(raw) if raw else default


def _dumps_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _as_bool_int(value: Any, *, nullable: bool = False) -> int | None:
    if value is None:
        return None if nullable else 0
    return 1 if bool(value) else 0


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


def _upsert_rows(
    con: sqlite3.Connection,
    table: str,
    columns: Sequence[str],
    conflict_cols: Sequence[str],
    rows: Iterable[Sequence[Any]],
    *,
    immutable_cols: Sequence[str] = (),
) -> None:
    rows_list = list(rows)
    if not rows_list:
        return
    col_sql = ", ".join(columns)
    placeholders = ", ".join("?" for _ in columns)
    conflict_sql = ", ".join(conflict_cols)
    skip = set(conflict_cols) | set(immutable_cols)
    update_cols = [c for c in columns if c not in skip]
    update_sql = ", ".join(f"{c} = excluded.{c}" for c in update_cols)
    sql = (
        f"INSERT INTO {table} ({col_sql}) VALUES ({placeholders}) "
        f"ON CONFLICT({conflict_sql}) DO UPDATE SET {update_sql}"
    )
    con.executemany(sql, rows_list)


def _table_counts(con: sqlite3.Connection, tables: tuple[str, ...] = MIGRATION_TABLES) -> dict[str, int]:
    return {t: int(con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]) for t in tables}


def _read_policy_doc(src: sqlite3.Connection, fallback_ts: str) -> tuple[dict[str, Any], str]:
    row = src.execute("SELECT data, updated_at FROM documents WHERE name = 'policy'").fetchone()
    doc = _loads_json(row["data"], {}) if row else {}
    updated = (row["updated_at"] if row else None) or fallback_ts
    return doc, updated


def _build_subject_milestones(
    legacy_milestones: dict[str, str],
    subject_subtopics: list[dict[str, Any]],
    policy_milestones: dict[str, Any],
) -> list[dict[str, Any]]:
    gate_pass_scores = policy_milestones.get("gate_pass_scores") or {}
    safe_practical_level = int(policy_milestones.get("safe_practical_level", 3))
    prepared_spacing = int(policy_milestones.get("prepared_gate_minimum_spacing_days", 7))

    core_ids = [s["id"] for s in subject_subtopics if s["tier"] == "core"]
    safe_practical_set = {
        s["id"] for s in subject_subtopics if s["tier"] == "core" and s["safe_practical"]
    }
    core_and_prepared_ids = [
        s["id"] for s in subject_subtopics if s["tier"] in ("core", "prepared")
    ]
    expert_ids = [s["id"] for s in subject_subtopics if s["tier"] == "expert"]

    ir_score = int(gate_pass_scores.get("interview-ready", 2))
    prep_score = int(gate_pass_scores.get("prepared", 3))
    milestones: list[dict[str, Any]] = [
        {
            "id": "interview-ready",
            "label": "Interview Ready",
            "order": 1,
            "description": legacy_milestones.get("interview_ready", ""),
            "default_level": ir_score,
            "gate_pass_score": ir_score,
            "tier_thresholds": {"core": 2},
            "subtopic_thresholds": {sid: 2 for sid in core_ids},
        },
        {
            "id": "safe-target",
            "label": "Safe Target",
            "order": 2,
            "is_default": True,
            "description": (
                f"Core subtopics at mastery >= 2; "
                f"{len(safe_practical_set)} prioritized subtopics at mastery >= {safe_practical_level}."
            ),
            "default_level": 2,
            "tier_thresholds": {"core": 2},
            "subtopic_thresholds": {
                sid: (safe_practical_level if sid in safe_practical_set else 2)
                for sid in core_ids
            },
        },
        {
            "id": "prepared",
            "label": "Prepared",
            "order": 3,
            "description": legacy_milestones.get("prepared", ""),
            "default_level": prep_score,
            "gate_pass_score": prep_score,
            "min_spacing_days": prepared_spacing,
            "requires_prepared_evidence": 1,
            "tier_thresholds": {"core": 3, "prepared": 3},
            "subtopic_thresholds": {sid: 3 for sid in core_and_prepared_ids},
        },
    ]

    if legacy_milestones.get("expert"):
        milestones.append(
            {
                "id": "expert",
                "label": "Expert",
                "order": 4,
                "opt_in": True,
                "description": legacy_milestones["expert"],
                "default_level": 3,
                "tier_thresholds": {"expert": 3},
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
    sessions_per_week = 4
    return {
        "frequency": f"{sessions_per_week}x/week",
        "preferred_days": [],
        "sessions_per_week": sessions_per_week,
        "target_session_minutes": int(session_policy.get("default_minutes", 30)),
        "short_session_minutes": int(session_policy.get("short_minutes", 15)),
        "long_session_minutes": int(session_policy.get("long_minutes", 45)),
        "days_between_nudges": 3,
    }


def _migrate_curriculum(
    src: sqlite3.Connection,
    tgt: sqlite3.Connection,
    parsed_subtopics: list[tuple[sqlite3.Row, dict[str, Any]]],
    subtopics_by_subject: dict[str, list[dict[str, Any]]],
    subtopic_to_subject: dict[str, str],
    policy_doc: dict[str, Any],
    default_created: str,
    default_updated: str,
) -> set[str]:
    policy_milestones = policy_doc.get("milestones") or {}
    subject_rows = []
    valid_subjects: set[str] = set()
    for row in src.execute(
        "SELECT subject_id, order_index, data FROM curriculum_subjects ORDER BY order_index, position"
    ).fetchall():
        data = _loads_json(row["data"], {})
        subject_id = row["subject_id"]
        valid_subjects.add(subject_id)
        title = data.get("title") or subject_id
        subject_rows.append(
            (
                subject_id,
                title,
                data.get("description") or "",
                int(row["order_index"]),
                _dumps_json(_build_subject_goal(title, policy_doc)),
                _dumps_json(_build_subject_cadence(policy_doc)),
                _dumps_json(
                    _build_subject_milestones(
                        data.get("milestones") or {},
                        subtopics_by_subject.get(subject_id, []),
                        policy_milestones,
                    )
                ),
                default_created,
                default_updated,
            )
        )
    _upsert_rows(
        tgt,
        "subjects",
        (
            "id", "title", "description", "order_index",
            "goal_json", "cadence_json", "milestones_json",
            "created_at", "updated_at",
        ),
        ("id",),
        subject_rows,
        immutable_cols=("created_at",),
    )

    topic_rows = []
    for row in src.execute(
        "SELECT topic_id, subject_id, order_index, data FROM curriculum_topics ORDER BY subject_id, order_index, position"
    ).fetchall():
        data = _loads_json(row["data"], {})
        topic_rows.append(
            (
                row["topic_id"],
                row["subject_id"],
                data.get("title") or row["topic_id"],
                data.get("description") or "",
                int(row["order_index"]),
                default_created,
                default_updated,
            )
        )
    _upsert_rows(
        tgt,
        "topics",
        ("id", "subject_id", "title", "description", "order_index", "created_at", "updated_at"),
        ("id",),
        topic_rows,
        immutable_cols=("created_at",),
    )

    sub_rows = [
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
        )
        for row, data in parsed_subtopics
    ]
    _upsert_rows(
        tgt,
        "subtopics",
        (
            "id", "subject_id", "topic_id", "title", "description", "order_index",
            "tier", "safe_practical", "outcomes_json", "source_ids_json",
            "data_json", "created_at", "updated_at",
        ),
        ("id",),
        sub_rows,
        immutable_cols=("created_at",),
    )

    # Validate DAG per-subject and across all subtopics before inserting edges.
    edges_by_subject: dict[str, dict[str, list[str]]] = {sid: {} for sid in valid_subjects}
    prereq_inserts: list[tuple[str, str, int]] = []
    for row, data in parsed_subtopics:
        sid = row["subtopic_id"]
        prereqs = [str(p) for p in (data.get("prerequisites") or [])]
        edges_by_subject.setdefault(row["subject_id"], {})[sid] = prereqs
        for pos, prereq_id in enumerate(prereqs):
            if prereq_id == sid:
                raise ValueError(f"Self-loop prerequisite detected on '{sid}'")
            if prereq_id not in subtopic_to_subject:
                raise ValueError(f"Unknown prerequisite '{prereq_id}' referenced by '{sid}'")
            prereq_inserts.append((sid, prereq_id, pos))
    for subject_id, edges in edges_by_subject.items():
        nodes = {s["id"] for s in subtopics_by_subject.get(subject_id, [])}
        validate_prerequisites_dag(edges, nodes)

    for row, _ in parsed_subtopics:
        tgt.execute("DELETE FROM subtopic_prerequisites WHERE subtopic_id = ?", (row["subtopic_id"],))
    tgt.executemany(
        "INSERT INTO subtopic_prerequisites (subtopic_id, prerequisite_id, position) VALUES (?, ?, ?)",
        prereq_inserts,
    )
    return valid_subjects


def _migrate_sessions(
    src: sqlite3.Connection,
    tgt: sqlite3.Connection,
    subtopic_to_subject: dict[str, str],
    valid_subjects: set[str],
    default_created: str,
) -> None:
    session_rows = []
    for row in src.execute("SELECT * FROM sessions ORDER BY position").fetchall():
        targets = _loads_json(row["targets"], [])
        if not isinstance(targets, list) or not targets:
            raise ValueError(f"Session '{row['id']}' has no targets to derive subject_id")
        subject_id = _subject_from_target(str(targets[0]), subtopic_to_subject, valid_subjects)
        started_at = row["started_at"] or default_created
        updated_at = row["updated_at"] or started_at
        raw_status = str(row["status"])
        mapped_status = _map_session_status(raw_status)
        data_obj = _loads_json(row["data"], {})
        if not isinstance(data_obj, dict):
            data_obj = {}
        if mapped_status != raw_status:
            data_obj["legacy_status"] = raw_status
        session_rows.append(
            (
                row["id"],
                subject_id,
                row["mode"],
                _dumps_json(targets),
                mapped_status,
                None,
                None,
                None,
                started_at,
                row["ended_at"],
                row["closed_at"],
                float(row["active_seconds"] or 0.0),
                float(row["wall_seconds"] or 0.0),
                row["summary"],
                _dumps_json(data_obj),
                started_at,
                updated_at,
            )
        )
    _upsert_rows(
        tgt,
        "sessions",
        (
            "id", "subject_id", "mode", "targets_json", "status",
            "provider_id", "model_id", "thread_id",
            "started_at", "ended_at", "closed_at",
            "active_seconds", "wall_seconds", "summary",
            "data_json", "created_at", "updated_at",
        ),
        ("id",),
        session_rows,
        immutable_cols=("provider_id", "model_id", "thread_id", "created_at"),
    )


def _migrate_progress_and_records(
    src: sqlite3.Connection,
    tgt: sqlite3.Connection,
    subtopic_to_subject: dict[str, str],
    valid_subjects: set[str],
    default_created: str,
    default_updated: str,
) -> None:
    _upsert_rows(
        tgt,
        "progress_subtopics",
        (
            "subtopic_id", "subject_id", "mastery", "confidence",
            "study_sessions", "assessments",
            "last_studied_at", "last_assessed_at", "last_score", "next_review_at",
            "recall_streak", "lapses", "total_hints", "archived",
            "dimensions_json", "data_json", "updated_at",
        ),
        ("subtopic_id",),
        (
            (
                r["subtopic_id"], subtopic_to_subject[r["subtopic_id"]],
                float(r["mastery"]), float(r["confidence"]),
                int(r["study_sessions"]), int(r["assessments"]),
                r["last_studied_at"], r["last_assessed_at"], r["last_score"], r["next_review_at"],
                int(r["recall_streak"]), int(r["lapses"]), int(r["total_hints"]),
                _as_bool_int(r["archived"]), r["dimensions"] or "{}", r["data"] or "{}",
                r["updated_at"] or default_updated,
            )
            for r in src.execute("SELECT * FROM progress_subtopics ORDER BY position").fetchall()
        ),
    )

    _upsert_rows(
        tgt,
        "assessment_evidence",
        (
            "evidence_id", "subject_id", "subtopic_id", "position",
            "session_id", "timestamp", "score", "kind", "context",
            "concept", "concepts_json",
            "teaching_session_id", "teaching_timestamp", "teaching_source",
            "independence", "unseen_scenario", "follow_up", "hints", "answer_summary",
            "delayed", "retention_credit", "prepared_eligible", "legacy_mapped", "data_json",
        ),
        ("evidence_id",),
        (
            (
                r["evidence_id"], subtopic_to_subject[r["subtopic_id"]], r["subtopic_id"],
                int(r["position"]), r["session_id"], r["timestamp"], float(r["score"]),
                r["kind"], r["context"], r["concept"], r["concepts"] or "[]",
                r["teaching_session_id"], r["teaching_timestamp"], r["teaching_source"],
                r["independence"], _as_bool_int(r["unseen_scenario"], nullable=True),
                r["follow_up"], int(r["hints"] or 0), r["answer_summary"],
                _as_bool_int(r["delayed"], nullable=True),
                _as_bool_int(r["retention_credit"], nullable=True),
                _as_bool_int(r["prepared_eligible"], nullable=True),
                _as_bool_int(r["legacy_mapped"]), r["data"] or "{}",
            )
            for r in src.execute(
                "SELECT * FROM assessment_evidence ORDER BY subtopic_id, position"
            ).fetchall()
        ),
    )

    _upsert_rows(
        tgt,
        "milestones",
        ("subject_id", "milestone", "position", "passed", "last_result", "data_json", "updated_at"),
        ("subject_id", "milestone"),
        (
            (
                r["subject_id"], r["milestone"], int(r["milestone_position"]),
                _as_bool_int(r["passed"]), r["last_result"], r["data"] or "{}", default_updated,
            )
            for r in src.execute(
                "SELECT * FROM milestones ORDER BY position, milestone_position"
            ).fetchall()
        ),
    )

    _upsert_rows(
        tgt,
        "milestone_attempts",
        ("subject_id", "milestone", "position", "timestamp", "session_id", "score", "passed", "data_json"),
        ("subject_id", "milestone", "position"),
        (
            (
                r["subject_id"], r["milestone"], int(r["position"]),
                r["timestamp"], r["session_id"], r["score"],
                _as_bool_int(_loads_json(r["data"], {}).get("passed", False)),
                r["data"] or "{}",
            )
            for r in src.execute(
                "SELECT * FROM milestone_attempts ORDER BY subject_id, milestone, position"
            ).fetchall()
        ),
    )

    _upsert_rows(
        tgt,
        "misconceptions",
        (
            "id", "subject_id", "subtopic_id", "session_id", "text", "status",
            "remediation", "review_within_days", "review_due_at",
            "resolved_at", "resolution", "data_json", "created_at", "updated_at",
        ),
        ("id",),
        (
            (
                r["misconception_id"],
                _subject_from_target(r["target"], subtopic_to_subject, valid_subjects),
                r["target"], r["session_id"], r["text"], r["status"],
                r["remediation"], r["review_within_days"], r["review_due_at"],
                r["resolved_at"], r["resolution"], r["data"] or "{}",
                r["created_at"] or default_created, r["updated_at"] or default_updated,
            )
            for r in src.execute("SELECT * FROM misconceptions ORDER BY created_at").fetchall()
        ),
        immutable_cols=("created_at",),
    )


def _migrate_sources(
    src: sqlite3.Connection,
    tgt: sqlite3.Connection,
    default_created: str,
    default_updated: str,
) -> None:
    source_rows = []
    source_ids: list[str] = []
    for r in src.execute("SELECT * FROM sources ORDER BY position").fetchall():
        data = _loads_json(r["data"], {})
        urls = data.get("urls")
        url = urls[0] if isinstance(urls, list) and urls else data.get("url")
        source_ids.append(r["source_id"])
        source_rows.append(
            (
                r["source_id"], r["authority_type"], r["evidence_quality"], r["status"],
                data.get("title") or "", url, r["accessed_at"], r["reviewed_at"], r["review_by"],
                r["implementation"], r["license_name"], _as_bool_int(r["legacy"]),
                r["data"] or "{}", r["created_at"] or default_created, r["updated_at"] or default_updated,
            )
        )
    _upsert_rows(
        tgt,
        "sources",
        (
            "id", "authority_type", "evidence_quality", "status",
            "title", "url", "accessed_at", "reviewed_at", "review_by",
            "implementation", "license_name", "legacy", "data_json",
            "created_at", "updated_at",
        ),
        ("id",),
        source_rows,
        immutable_cols=("created_at",),
    )
    for child in ("source_apis", "source_capabilities", "source_subjects", "source_topics"):
        tgt.executemany(f"DELETE FROM {child} WHERE source_id = ?", [(sid,) for sid in source_ids])

    tgt.executemany(
        "INSERT INTO source_apis (source_id, position, api) VALUES (?, ?, ?)",
        [
            (r["source_id"], int(r["position"]), r["api"])
            for r in src.execute("SELECT source_id, position, api FROM source_apis ORDER BY source_id, position")
        ],
    )
    tgt.executemany(
        "INSERT INTO source_capabilities (source_id, position, capability) VALUES (?, ?, ?)",
        [
            (r["source_id"], int(r["position"]), r["capability"])
            for r in src.execute(
                "SELECT source_id, position, capability FROM source_capabilities ORDER BY source_id, position"
            )
        ],
    )
    tgt.executemany(
        "INSERT INTO source_subjects (source_id, subject_id, position) VALUES (?, ?, ?)",
        [
            (r["source_id"], r["subject_id"], int(r["position"]))
            for r in src.execute(
                "SELECT source_id, position, subject_id FROM source_subjects ORDER BY source_id, position"
            )
        ],
    )
    tgt.executemany(
        "INSERT INTO source_topics (source_id, position, topic) VALUES (?, ?, ?)",
        [
            (r["source_id"], int(r["position"]), r["topic"])
            for r in src.execute("SELECT source_id, position, topic FROM source_topics ORDER BY source_id, position")
        ],
    )


def _migrate_flashcards_and_glossaries(
    src: sqlite3.Connection,
    tgt: sqlite3.Connection,
    subtopic_to_subject: dict[str, str],
    valid_subjects: set[str],
    default_created: str,
    default_updated: str,
) -> None:
    _upsert_rows(
        tgt,
        "flashcards",
        (
            "id", "subject_id", "subtopic_id", "front", "back",
            "interval_days", "streak", "due_at", "last_score", "last_reviewed_at",
            "archived", "data_json", "created_at", "updated_at",
        ),
        ("id",),
        (
            (
                r["id"],
                _subject_from_target(r["target"], subtopic_to_subject, valid_subjects),
                r["target"] if r["target"] in subtopic_to_subject else None,
                r["front"], r["back"], int(round(float(r["interval_days"] or 0))),
                int(r["streak"] or 0), r["due_at"], r["last_score"], r["last_reviewed_at"],
                _as_bool_int(_loads_json(r["data"], {}).get("archived", False)),
                r["data"] or "{}", r["created_at"] or default_created, r["updated_at"] or default_updated,
            )
            for r in src.execute("SELECT * FROM flashcards ORDER BY position").fetchall()
        ),
        immutable_cols=("created_at",),
    )

    glossary_updated_by_subject: dict[str, str] = {}
    glossary_rows = []
    for r in src.execute("SELECT * FROM glossaries ORDER BY subject_id").fetchall():
        updated_at = r["updated_at"] or default_updated
        glossary_updated_by_subject[r["subject_id"]] = updated_at
        glossary_rows.append((r["subject_id"], int(r["schema_version"] or 1), r["data"] or "{}", updated_at))
    _upsert_rows(
        tgt,
        "glossaries",
        ("subject_id", "schema_version", "data_json", "updated_at"),
        ("subject_id",),
        glossary_rows,
    )

    term_rows = []
    term_positions: list[tuple[str, int, str]] = []
    for r in src.execute("SELECT * FROM glossary_terms ORDER BY subject_id, position").fetchall():
        subject_id = r["subject_id"]
        g_updated = glossary_updated_by_subject.get(subject_id, default_updated)
        data = _loads_json(r["data"], {})
        term_positions.append((subject_id, int(r["position"]), r["term_key"]))
        term_rows.append(
            (
                subject_id, int(r["position"]), r["term_key"], r["term"], r["definition"],
                r["tier"], r["card_id"], r["introduced_subtopic"], r["introduced_session_id"],
                r["introduced_timestamp"], _as_bool_int(data.get("archived", False)),
                r["data"] or "{}", r["introduced_timestamp"] or g_updated, g_updated,
            )
        )
    _upsert_rows(
        tgt,
        "glossary_terms",
        (
            "subject_id", "position", "term_key", "term", "definition", "tier",
            "card_id", "introduced_subtopic_id", "introduced_session_id",
            "introduced_timestamp", "archived", "data_json", "created_at", "updated_at",
        ),
        ("subject_id", "term_key"),
        term_rows,
        immutable_cols=("created_at",),
    )

    term_id_by_position: dict[tuple[str, int], int] = {}
    id_lookup = {
        (r["subject_id"], r["term_key"]): int(r["id"])
        for r in tgt.execute("SELECT id, subject_id, term_key FROM glossary_terms").fetchall()
    }
    for subject_id, pos, term_key in term_positions:
        term_id_by_position[(subject_id, pos)] = id_lookup[(subject_id, term_key)]

    all_term_ids = [(tid,) for tid in term_id_by_position.values()]
    for child in ("glossary_aliases", "glossary_avoid", "glossary_sources", "glossary_used_in"):
        tgt.executemany(f"DELETE FROM {child} WHERE term_id = ?", all_term_ids)

    tgt.executemany(
        "INSERT INTO glossary_aliases (term_id, position, alias) VALUES (?, ?, ?)",
        [
            (term_id_by_position[(r["subject_id"], int(r["term_position"]))], int(r["position"]), r["alias"])
            for r in src.execute(
                "SELECT subject_id, term_position, position, alias FROM glossary_aliases "
                "ORDER BY subject_id, term_position, position"
            )
        ],
    )
    tgt.executemany(
        "INSERT INTO glossary_avoid (term_id, position, term, why) VALUES (?, ?, ?, ?)",
        [
            (
                term_id_by_position[(r["subject_id"], int(r["term_position"]))],
                int(r["position"]), r["term"], r["why"] or "",
            )
            for r in src.execute(
                "SELECT subject_id, term_position, position, term, why FROM glossary_avoid "
                "ORDER BY subject_id, term_position, position"
            )
        ],
    )
    tgt.executemany(
        "INSERT INTO glossary_sources (term_id, position, source_id) VALUES (?, ?, ?)",
        [
            (term_id_by_position[(r["subject_id"], int(r["term_position"]))], int(r["position"]), r["source_id"])
            for r in src.execute(
                "SELECT subject_id, term_position, position, source_id FROM glossary_sources "
                "ORDER BY subject_id, term_position, position"
            )
        ],
    )
    tgt.executemany(
        "INSERT INTO glossary_used_in (term_id, position, subtopic_id) VALUES (?, ?, ?)",
        [
            (term_id_by_position[(r["subject_id"], int(r["term_position"]))], int(r["position"]), r["subtopic_id"])
            for r in src.execute(
                "SELECT subject_id, term_position, position, subtopic_id FROM glossary_used_in "
                "ORDER BY subject_id, term_position, position"
            )
        ],
    )


def _migrate_knowledge_packs(
    src: sqlite3.Connection,
    tgt: sqlite3.Connection,
    subtopic_to_subject: dict[str, str],
    valid_subjects: set[str],
    default_created: str,
    default_updated: str,
) -> None:
    _upsert_rows(
        tgt,
        "knowledge_packs",
        (
            "pack_id", "subject_id", "subtopic_id", "active_revision",
            "latest_revision", "status", "data_json", "created_at", "updated_at",
        ),
        ("pack_id",),
        (
            (
                r["pack_id"],
                _subject_from_target(r["target"], subtopic_to_subject, valid_subjects),
                r["target"], r["active_revision"], int(r["latest_revision"] or 0),
                r["status"], r["data"] or "{}",
                r["created_at"] or default_created, r["updated_at"] or default_updated,
            )
            for r in src.execute("SELECT * FROM knowledge_packs ORDER BY pack_id").fetchall()
        ),
        immutable_cols=("created_at",),
    )

    revisions = src.execute(
        "SELECT * FROM knowledge_pack_revisions ORDER BY pack_id, revision"
    ).fetchall()
    _upsert_rows(
        tgt,
        "knowledge_pack_revisions",
        (
            "pack_id", "revision", "revision_id", "schema_version", "subtopic_id",
            "digest", "content_digest", "status", "author", "curriculum_fingerprint",
            "valid_until", "created_at", "reviewed_at", "published_at", "superseded_at",
            "status_reason", "stale_at", "stale_reason", "stale_by_correction",
            "source_checksums_json", "data_json",
        ),
        ("pack_id", "revision"),
        (
            (
                r["pack_id"], int(r["revision"]), r["revision_id"], int(r["schema_version"] or 1),
                r["target"], r["digest"] or "", r["content_digest"] or "", r["status"], r["author"],
                r["curriculum_fingerprint"], r["valid_until"], r["created_at"] or default_created,
                r["reviewed_at"], r["published_at"], r["superseded_at"], r["status_reason"],
                r["stale_at"], r["stale_reason"], r["stale_by_correction"],
                r["source_checksums_json"] or "{}", r["data"] or "{}",
            )
            for r in revisions
        ),
        immutable_cols=("created_at",),
    )
    tgt.executemany(
        "DELETE FROM knowledge_pack_dependencies WHERE pack_id = ? AND revision = ?",
        [(r["pack_id"], int(r["revision"])) for r in revisions],
    )

    _upsert_rows(
        tgt,
        "knowledge_pack_reviews",
        (
            "review_id", "pack_id", "revision", "content_digest",
            "reviewer_identity", "reviewer_kind", "fresh_context",
            "decision", "reviewed_at", "findings_json", "data_json", "created_at",
        ),
        ("review_id",),
        (
            (
                r["review_id"], r["pack_id"], int(r["revision"]), r["content_digest"] or "",
                r["reviewer_identity"], r["reviewer_kind"], _as_bool_int(r["fresh_context"]),
                r["decision"], r["reviewed_at"], r["findings_json"] or "[]",
                r["data"] or "{}", r["created_at"] or default_created,
            )
            for r in src.execute(
                "SELECT * FROM knowledge_pack_reviews ORDER BY pack_id, revision, review_id"
            ).fetchall()
        ),
        immutable_cols=("created_at",),
    )

    _upsert_rows(
        tgt,
        "knowledge_pack_claims",
        (
            "pack_id", "revision", "claim_id", "position", "claim_type",
            "statement", "scope_json", "source_ids_json", "locators_json", "data_json",
        ),
        ("pack_id", "revision", "claim_id"),
        (
            (
                r["pack_id"], int(r["revision"]), r["claim_id"], int(r["position"]),
                r["claim_type"], r["statement"], r["scope_json"] or "{}",
                r["source_ids_json"] or "[]", r["locators_json"] or "[]", r["data"] or "{}",
            )
            for r in src.execute(
                "SELECT * FROM knowledge_pack_claims ORDER BY pack_id, revision, position"
            ).fetchall()
        ),
    )

    tgt.executemany(
        """
        INSERT INTO knowledge_pack_dependencies (
            pack_id, revision, position, relation, target,
            dep_pack_id, dep_revision, dep_digest, data_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                r["pack_id"], int(r["revision"]), int(r["position"]), r["relation"], r["target"],
                r["dep_pack_id"], r["dep_revision"], r["dep_digest"], r["data"] or "{}",
            )
            for r in src.execute(
                "SELECT * FROM knowledge_pack_dependencies ORDER BY pack_id, revision, position"
            )
        ],
    )


def _migrate_notes(
    tgt: sqlite3.Connection,
    note_files: list[Path],
    notes_dir: Path,
    subtopic_to_subject: dict[str, str],
    subtopic_titles: dict[str, str],
) -> None:
    note_rows = []
    for note_path in note_files:
        subtopic_id = note_path.stem
        if subtopic_id not in subtopic_to_subject:
            raise ValueError(f"Note file '{note_path}' does not match any migrated subtopic_id")
        content = note_path.read_text(encoding="utf-8")
        ts = _mtime_iso(note_path)
        note_rows.append(
            (
                f"note:{subtopic_id}",
                subtopic_to_subject[subtopic_id],
                subtopic_id,
                _extract_note_title(content, subtopic_titles.get(subtopic_id, subtopic_id)),
                content,
                note_path.relative_to(notes_dir).as_posix(),
                ts,
                ts,
            )
        )
    _upsert_rows(
        tgt,
        "notes",
        ("id", "subject_id", "subtopic_id", "title", "content_markdown", "source_path", "created_at", "updated_at"),
        ("subject_id", "subtopic_id"),
        note_rows,
        immutable_cols=("id", "created_at"),
    )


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
        meta_rows = {r["key"]: r["value"] for r in src.execute("SELECT key, value FROM meta").fetchall()}
        default_created = meta_rows.get("created_at") or utc_now_iso()
        default_updated = meta_rows.get("updated_at") or default_created
        policy_doc, policy_updated = _read_policy_doc(src, default_updated)

        subtopics_by_subject: dict[str, list[dict[str, Any]]] = {}
        subtopic_to_subject: dict[str, str] = {}
        subtopic_titles: dict[str, str] = {}
        parsed_subtopics: list[tuple[sqlite3.Row, dict[str, Any]]] = []
        for row in src.execute(
            "SELECT subtopic_id, subject_id, topic_id, position, tier, safe_practical, data "
            "FROM curriculum_subtopics ORDER BY position"
        ).fetchall():
            data = _loads_json(row["data"], {})
            sid = row["subtopic_id"]
            subtopic_to_subject[sid] = row["subject_id"]
            subtopic_titles[sid] = data.get("title") or sid
            subtopics_by_subject.setdefault(row["subject_id"], []).append(
                {"id": sid, "tier": row["tier"], "safe_practical": bool(row["safe_practical"])}
            )
            parsed_subtopics.append((row, data))

        note_files = _discover_note_files(notes_dir)

        tgt.execute("PRAGMA foreign_keys = ON")
        tgt.execute("BEGIN IMMEDIATE")
        try:
            _upsert_rows(
                tgt,
                "policy_config",
                ("key", "value_json", "updated_at"),
                ("key",),
                [(k, _dumps_json(v), policy_updated) for k, v in policy_doc.items()],
            )
            _upsert_rows(
                tgt,
                "meta",
                ("key", "value", "updated_at"),
                ("key",),
                [
                    ("legacy_migration_version", "1", default_updated),
                    ("legacy_state_version", str(meta_rows.get("state_version", "")), default_updated),
                    ("legacy_created_at", default_created, default_updated),
                    ("legacy_updated_at", default_updated, default_updated),
                ],
            )
            valid_subjects = _migrate_curriculum(
                src, tgt, parsed_subtopics, subtopics_by_subject, subtopic_to_subject,
                policy_doc, default_created, default_updated,
            )
            _migrate_sessions(src, tgt, subtopic_to_subject, valid_subjects, default_created)
            _migrate_progress_and_records(
                src, tgt, subtopic_to_subject, valid_subjects, default_created, default_updated
            )
            _migrate_sources(src, tgt, default_created, default_updated)
            _migrate_flashcards_and_glossaries(
                src, tgt, subtopic_to_subject, valid_subjects, default_created, default_updated
            )
            _migrate_knowledge_packs(
                src, tgt, subtopic_to_subject, valid_subjects, default_created, default_updated
            )
            _migrate_notes(tgt, note_files, notes_dir, subtopic_to_subject, subtopic_titles)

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


def _check_rows_parity(
    mismatches: list[str],
    label: str,
    src_rows: list[sqlite3.Row],
    tgt_map: dict[Any, sqlite3.Row],
    key_fn: Any,
    cols: tuple[str, ...],
) -> None:
    for row in src_rows:
        key = key_fn(row)
        trow = tgt_map.get(key)
        if trow is None:
            mismatches.append(f"{label}:missing:{key}")
            continue
        for col in cols:
            if trow[col] != row[col]:
                mismatches.append(f"{label}:{key}.{col} legacy={row[col]!r} target={trow[col]!r}")


def verify_parity(
    legacy_db_path: Path,
    target_db_path: Path,
    notes_dir: Path,
) -> dict[str, Any]:
    """Verify count, value, milestone, edge, and FK parity between legacy inputs and migrated DB."""
    mismatches: list[str] = []
    note_files = _discover_note_files(notes_dir)

    with closing(_open_legacy_readonly(legacy_db_path)) as src, closing(
        connect_db(target_db_path)
    ) as tgt:
        policy_doc, _ = _read_policy_doc(src, utc_now_iso())
        safe_practical_level = int((policy_doc.get("milestones") or {}).get("safe_practical_level", 3))

        legacy_prereq_edges = {
            (r["subtopic_id"], str(prereq))
            for r in src.execute("SELECT subtopic_id, data FROM curriculum_subtopics").fetchall()
            for prereq in (_loads_json(r["data"], {}).get("prerequisites") or [])
        }
        legacy_table_map = {
            "subjects": "curriculum_subjects",
            "topics": "curriculum_topics",
            "subtopics": "curriculum_subtopics",
            "progress_subtopics": "progress_subtopics",
            "assessment_evidence": "assessment_evidence",
            "milestones": "milestones",
            "milestone_attempts": "milestone_attempts",
            "flashcards": "flashcards",
            "glossaries": "glossaries",
            "glossary_terms": "glossary_terms",
            "glossary_aliases": "glossary_aliases",
            "glossary_avoid": "glossary_avoid",
            "glossary_sources": "glossary_sources",
            "glossary_used_in": "glossary_used_in",
            "sources": "sources",
            "source_apis": "source_apis",
            "source_capabilities": "source_capabilities",
            "source_subjects": "source_subjects",
            "source_topics": "source_topics",
            "knowledge_packs": "knowledge_packs",
            "knowledge_pack_revisions": "knowledge_pack_revisions",
            "knowledge_pack_reviews": "knowledge_pack_reviews",
            "knowledge_pack_claims": "knowledge_pack_claims",
            "knowledge_pack_dependencies": "knowledge_pack_dependencies",
            "sessions": "sessions",
            "misconceptions": "misconceptions",
        }
        legacy_counts: dict[str, int] = {
            tgt_tbl: int(src.execute(f"SELECT COUNT(*) FROM {src_tbl}").fetchone()[0])
            for tgt_tbl, src_tbl in legacy_table_map.items()
        }
        legacy_counts["subtopic_prerequisites"] = len(legacy_prereq_edges)
        legacy_counts["notes"] = len(note_files)
        target_counts = _table_counts(tgt)

        for table in MIGRATION_TABLES:
            if legacy_counts[table] != target_counts[table]:
                mismatches.append(f"count:{table} legacy={legacy_counts[table]} target={target_counts[table]}")

        # Exact prerequisite edge parity.
        target_prereq_edges = {
            (r["subtopic_id"], r["prerequisite_id"])
            for r in tgt.execute("SELECT subtopic_id, prerequisite_id FROM subtopic_prerequisites").fetchall()
        }
        if legacy_prereq_edges != target_prereq_edges:
            mismatches.append(
                f"prereq_edges missing={sorted(legacy_prereq_edges - target_prereq_edges)} "
                f"extra={sorted(target_prereq_edges - legacy_prereq_edges)}"
            )

        # Value-level checks for core tables.
        _check_rows_parity(
            mismatches, "progress",
            src.execute("SELECT * FROM progress_subtopics").fetchall(),
            {r["subtopic_id"]: r for r in tgt.execute("SELECT * FROM progress_subtopics").fetchall()},
            lambda r: r["subtopic_id"],
            (
                "mastery", "confidence", "study_sessions", "assessments",
                "last_studied_at", "last_assessed_at", "last_score", "next_review_at",
                "recall_streak", "lapses", "total_hints", "archived",
            ),
        )
        _check_rows_parity(
            mismatches, "evidence",
            src.execute("SELECT * FROM assessment_evidence").fetchall(),
            {r["evidence_id"]: r for r in tgt.execute("SELECT * FROM assessment_evidence").fetchall()},
            lambda r: r["evidence_id"],
            ("score", "kind", "context", "session_id", "timestamp"),
        )
        _check_rows_parity(
            mismatches, "milestones",
            src.execute("SELECT * FROM milestones").fetchall(),
            {(r["subject_id"], r["milestone"]): r for r in tgt.execute("SELECT * FROM milestones").fetchall()},
            lambda r: (r["subject_id"], r["milestone"]),
            ("passed", "last_result"),
        )
        _check_rows_parity(
            mismatches, "glossary_terms",
            src.execute("SELECT * FROM glossary_terms").fetchall(),
            {(r["subject_id"], r["term_key"]): r for r in tgt.execute("SELECT * FROM glossary_terms").fetchall()},
            lambda r: (r["subject_id"], r["term_key"]),
            ("definition", "tier"),
        )
        _check_rows_parity(
            mismatches, "sources",
            src.execute("SELECT * FROM sources").fetchall(),
            {r["id"]: r for r in tgt.execute("SELECT * FROM sources").fetchall()},
            lambda r: r["source_id"],
            ("authority_type", "status"),
        )

        # Sessions value parity (including mapped 'finished' -> 'closed' status).
        tgt_sessions = {r["id"]: r for r in tgt.execute("SELECT * FROM sessions").fetchall()}
        for row in src.execute("SELECT * FROM sessions").fetchall():
            trow = tgt_sessions.get(row["id"])
            if trow is None:
                mismatches.append(f"session:missing:{row['id']}")
                continue
            expected_status = _map_session_status(str(row["status"]))
            if trow["status"] != expected_status:
                mismatches.append(
                    f"session:{row['id']}.status expected={expected_status!r} target={trow['status']!r}"
                )
            for col in ("mode", "started_at", "ended_at", "closed_at", "summary"):
                if trow[col] != row[col]:
                    mismatches.append(f"session:{row['id']}.{col} legacy={row[col]!r} target={trow[col]!r}")

        # Flashcard values parity.
        tgt_cards = {r["id"]: r for r in tgt.execute("SELECT * FROM flashcards").fetchall()}
        for row in src.execute("SELECT * FROM flashcards").fetchall():
            trow = tgt_cards.get(row["id"])
            if trow is None:
                mismatches.append(f"flashcard:missing:{row['id']}")
                continue
            for col in ("front", "back", "streak", "last_score", "last_reviewed_at", "due_at"):
                if trow[col] != row[col]:
                    mismatches.append(f"flashcard:{row['id']}.{col} legacy={row[col]!r} target={trow[col]!r}")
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
            mismatches.append(f"glossary_card_links legacy={tuple(legacy_links)} target={tuple(target_links)}")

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

        # Safe Target milestone preservation parity (reading level from policy).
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
            actual_sp = {sid for sid, lvl in thresholds.items() if lvl == safe_practical_level}
            if actual_sp != expected_sp:
                mismatches.append(
                    f"milestone:safe_practical:{row['id']} missing={sorted(expected_sp - actual_sp)} "
                    f"extra={sorted(actual_sp - expected_sp)}"
                )

        # Notes content parity.
        tgt_notes = {
            r["subtopic_id"]: r["content_markdown"]
            for r in tgt.execute("SELECT subtopic_id, content_markdown FROM notes").fetchall()
        }
        for note_path in note_files:
            sid = note_path.stem
            if tgt_notes.get(sid) != note_path.read_text(encoding="utf-8"):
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
