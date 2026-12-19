"""SQLite authoritative store, versioned schema, and transaction API."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from .common import iso, now_utc

DEFAULT_DB_RELATIVE = Path("state/study.db")
SCHEMA_MIGRATIONS = (
    (
        1,
        "initial transactional study schema",
        """
        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS transactions (
            transaction_id TEXT PRIMARY KEY,
            idempotency_key TEXT UNIQUE,
            kind TEXT NOT NULL,
            state_version INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            event_ids TEXT NOT NULL,
            result_json TEXT,
            metadata TEXT NOT NULL DEFAULT '{}'
        );

        CREATE TABLE IF NOT EXISTS migration_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_at TEXT NOT NULL,
            mode TEXT NOT NULL,
            schema_version INTEGER NOT NULL,
            inserted INTEGER NOT NULL,
            skipped INTEGER NOT NULL,
            differences INTEGER NOT NULL,
            parity_ok INTEGER NOT NULL,
            transaction_id TEXT,
            state_version INTEGER,
            report TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS documents (
            name TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            schema_version INTEGER NOT NULL DEFAULT 1,
            data TEXT NOT NULL,
            checksum TEXT NOT NULL,
            source_path TEXT,
            imported_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS curriculum_subjects (
            subject_id TEXT PRIMARY KEY,
            position INTEGER NOT NULL,
            order_index INTEGER NOT NULL,
            data TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS curriculum_topics (
            topic_id TEXT PRIMARY KEY,
            subject_id TEXT NOT NULL,
            position INTEGER NOT NULL,
            order_index INTEGER NOT NULL,
            data TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS curriculum_subtopics (
            subtopic_id TEXT PRIMARY KEY,
            subject_id TEXT NOT NULL,
            topic_id TEXT NOT NULL,
            position INTEGER NOT NULL,
            tier TEXT,
            safe_practical INTEGER NOT NULL DEFAULT 0,
            data TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS progress_state (
            singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
            schema_version INTEGER NOT NULL DEFAULT 1,
            updated_at TEXT,
            extra TEXT NOT NULL DEFAULT '{}'
        );

        CREATE TABLE IF NOT EXISTS progress_subtopics (
            subtopic_id TEXT PRIMARY KEY,
            position INTEGER NOT NULL,
            mastery REAL NOT NULL DEFAULT 0,
            confidence REAL NOT NULL DEFAULT 0,
            study_sessions INTEGER NOT NULL DEFAULT 0,
            assessments INTEGER NOT NULL DEFAULT 0,
            last_studied_at TEXT,
            last_assessed_at TEXT,
            last_score REAL,
            next_review_at TEXT,
            recall_streak INTEGER NOT NULL DEFAULT 0,
            lapses INTEGER NOT NULL DEFAULT 0,
            total_hints INTEGER NOT NULL DEFAULT 0,
            archived INTEGER NOT NULL DEFAULT 0,
            dimensions TEXT NOT NULL DEFAULT '{}',
            data TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS progress_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            subtopic_id TEXT NOT NULL REFERENCES progress_subtopics(subtopic_id) ON DELETE CASCADE,
            position INTEGER NOT NULL,
            session_id TEXT,
            timestamp TEXT,
            score REAL,
            kind TEXT,
            hints INTEGER,
            data TEXT NOT NULL,
            UNIQUE(subtopic_id, position)
        );

        CREATE TABLE IF NOT EXISTS milestones (
            subject_id TEXT NOT NULL,
            position INTEGER NOT NULL,
            milestone_position INTEGER NOT NULL DEFAULT 0,
            milestone TEXT NOT NULL,
            passed INTEGER NOT NULL DEFAULT 0,
            last_result TEXT,
            data TEXT NOT NULL,
            PRIMARY KEY (subject_id, milestone)
        );

        CREATE TABLE IF NOT EXISTS milestone_attempts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            subject_id TEXT NOT NULL,
            milestone TEXT NOT NULL,
            position INTEGER NOT NULL,
            timestamp TEXT,
            session_id TEXT,
            score REAL,
            data TEXT NOT NULL,
            UNIQUE (subject_id, milestone, position)
        );

        CREATE TABLE IF NOT EXISTS flashcards (
            id TEXT PRIMARY KEY,
            position INTEGER NOT NULL,
            target TEXT NOT NULL,
            front TEXT NOT NULL,
            back TEXT NOT NULL,
            created_at TEXT,
            due_at TEXT,
            interval_days REAL,
            streak INTEGER,
            last_score REAL,
            last_reviewed_at TEXT,
            data TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS sessions (
            id TEXT PRIMARY KEY,
            position INTEGER NOT NULL,
            path TEXT NOT NULL,
            schema_version INTEGER,
            mode TEXT NOT NULL,
            owner TEXT,
            targets TEXT NOT NULL,
            status TEXT NOT NULL,
            started_at TEXT,
            ended_at TEXT,
            closed_at TEXT,
            active_seconds INTEGER,
            wall_seconds INTEGER,
            summary TEXT,
            segments TEXT NOT NULL,
            time_corrections TEXT,
            data TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS events (
            seq INTEGER PRIMARY KEY AUTOINCREMENT,
            event_id TEXT NOT NULL UNIQUE,
            timestamp TEXT NOT NULL,
            type TEXT NOT NULL,
            message TEXT,
            session_id TEXT,
            mode TEXT,
            targets TEXT NOT NULL,
            subjects TEXT NOT NULL,
            data TEXT NOT NULL,
            transaction_id TEXT
        );

        CREATE TABLE IF NOT EXISTS current_session (
            singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
            session_id TEXT,
            path TEXT,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS glossaries (
            subject_id TEXT PRIMARY KEY,
            schema_version INTEGER NOT NULL DEFAULT 1,
            data TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS glossary_terms (
            subject_id TEXT NOT NULL REFERENCES glossaries(subject_id) ON DELETE CASCADE,
            position INTEGER NOT NULL,
            term_key TEXT NOT NULL,
            term TEXT NOT NULL,
            definition TEXT NOT NULL,
            tier TEXT NOT NULL,
            card_id TEXT,
            introduced_subtopic TEXT,
            introduced_session_id TEXT,
            introduced_timestamp TEXT,
            data TEXT NOT NULL,
            PRIMARY KEY (subject_id, position)
        );

        CREATE TABLE IF NOT EXISTS glossary_aliases (
            subject_id TEXT NOT NULL,
            term_position INTEGER NOT NULL,
            position INTEGER NOT NULL,
            alias TEXT NOT NULL,
            PRIMARY KEY (subject_id, term_position, position),
            FOREIGN KEY (subject_id, term_position) REFERENCES glossary_terms(subject_id, position) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS glossary_avoid (
            subject_id TEXT NOT NULL,
            term_position INTEGER NOT NULL,
            position INTEGER NOT NULL,
            term TEXT NOT NULL,
            why TEXT NOT NULL,
            PRIMARY KEY (subject_id, term_position, position),
            FOREIGN KEY (subject_id, term_position) REFERENCES glossary_terms(subject_id, position) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS glossary_sources (
            subject_id TEXT NOT NULL,
            term_position INTEGER NOT NULL,
            position INTEGER NOT NULL,
            source_id TEXT NOT NULL,
            PRIMARY KEY (subject_id, term_position, position),
            FOREIGN KEY (subject_id, term_position) REFERENCES glossary_terms(subject_id, position) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS glossary_used_in (
            subject_id TEXT NOT NULL,
            term_position INTEGER NOT NULL,
            position INTEGER NOT NULL,
            subtopic_id TEXT NOT NULL,
            PRIMARY KEY (subject_id, term_position, position),
            FOREIGN KEY (subject_id, term_position) REFERENCES glossary_terms(subject_id, position) ON DELETE CASCADE
        );
        """,
    ),
    (
        2,
        "query indexes for events, scheduling, and glossary provenance",
        """
        CREATE INDEX IF NOT EXISTS idx_transactions_version ON transactions(state_version);
        CREATE INDEX IF NOT EXISTS idx_curriculum_topics_subject ON curriculum_topics(subject_id, position);
        CREATE INDEX IF NOT EXISTS idx_curriculum_subtopics_topic ON curriculum_subtopics(topic_id, position);
        CREATE INDEX IF NOT EXISTS idx_progress_due ON progress_subtopics(next_review_at);
        CREATE INDEX IF NOT EXISTS idx_progress_history_subtopic ON progress_history(subtopic_id, position);
        CREATE INDEX IF NOT EXISTS idx_milestone_attempts_subject ON milestone_attempts(subject_id, milestone, position);
        CREATE INDEX IF NOT EXISTS idx_flashcards_due ON flashcards(due_at);
        CREATE INDEX IF NOT EXISTS idx_sessions_status ON sessions(status);
        CREATE INDEX IF NOT EXISTS idx_events_session ON events(session_id, seq);
        CREATE INDEX IF NOT EXISTS idx_events_timestamp ON events(timestamp);
        CREATE INDEX IF NOT EXISTS idx_glossary_terms_subject_position ON glossary_terms(subject_id, position);
        CREATE INDEX IF NOT EXISTS idx_glossary_terms_key ON glossary_terms(term_key);
        CREATE INDEX IF NOT EXISTS idx_glossary_used_in_subtopic ON glossary_used_in(subtopic_id);
        """,
    ),
    (
        3,
        "versioned lesson preflight records for learning sessions",
        """
        CREATE TABLE IF NOT EXISTS preflights (
            preflight_id TEXT PRIMARY KEY,
            target TEXT NOT NULL,
            version INTEGER NOT NULL,
            current INTEGER NOT NULL DEFAULT 1,
            schema_version INTEGER NOT NULL,
            depth TEXT NOT NULL,
            fingerprint TEXT NOT NULL,
            payload_checksum TEXT NOT NULL,
            created_at TEXT NOT NULL,
            data TEXT NOT NULL,
            UNIQUE(target, version)
        );
        CREATE INDEX IF NOT EXISTS idx_preflights_target_version ON preflights(target, version);
        CREATE INDEX IF NOT EXISTS idx_preflights_target_current ON preflights(target, current);
        """,
    ),
    (
        4,
        "explicit assessment evidence contexts, audit trail, and recomputation runs",
        """
        ALTER TABLE progress_history ADD COLUMN context TEXT;
        ALTER TABLE progress_history ADD COLUMN concept TEXT;
        ALTER TABLE progress_history ADD COLUMN independence TEXT;
        ALTER TABLE progress_history ADD COLUMN follow_up TEXT;
        ALTER TABLE progress_history ADD COLUMN delayed INTEGER;
        ALTER TABLE progress_history ADD COLUMN retention_credit INTEGER;
        CREATE TABLE IF NOT EXISTS assessment_evidence (
            subtopic_id TEXT NOT NULL,
            position INTEGER NOT NULL,
            evidence_id TEXT,
            session_id TEXT,
            timestamp TEXT,
            score REAL,
            kind TEXT,
            context TEXT NOT NULL,
            concept TEXT,
            concepts TEXT NOT NULL DEFAULT '[]',
            teaching_session_id TEXT,
            teaching_timestamp TEXT,
            teaching_source TEXT,
            independence TEXT,
            unseen_scenario INTEGER,
            follow_up TEXT,
            hints INTEGER NOT NULL DEFAULT 0,
            answer_summary TEXT,
            delayed INTEGER NOT NULL DEFAULT 0,
            retention_credit INTEGER NOT NULL DEFAULT 0,
            prepared_eligible INTEGER NOT NULL DEFAULT 0,
            legacy_mapped INTEGER NOT NULL DEFAULT 0,
            raw_event_id TEXT,
            data TEXT NOT NULL,
            PRIMARY KEY (subtopic_id, position),
            FOREIGN KEY (subtopic_id) REFERENCES progress_subtopics(subtopic_id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_assessment_evidence_subtopic ON assessment_evidence(subtopic_id, position);
        CREATE INDEX IF NOT EXISTS idx_assessment_evidence_context ON assessment_evidence(context);
        CREATE INDEX IF NOT EXISTS idx_assessment_evidence_session ON assessment_evidence(session_id);
        CREATE INDEX IF NOT EXISTS idx_assessment_evidence_legacy ON assessment_evidence(legacy_mapped);
        CREATE TABLE IF NOT EXISTS assessment_recomputations (
            run_id TEXT PRIMARY KEY,
            run_at TEXT NOT NULL,
            mapping_version TEXT NOT NULL,
            policy_fingerprint TEXT NOT NULL,
            records_fingerprint TEXT NOT NULL,
            trigger TEXT NOT NULL,
            subtopic_count INTEGER NOT NULL,
            evidence_count INTEGER NOT NULL,
            legacy_mapped_count INTEGER NOT NULL,
            changed_count INTEGER NOT NULL,
            contexts_json TEXT NOT NULL,
            changes_json TEXT NOT NULL,
            summary_json TEXT NOT NULL,
            data TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_assessment_recomputations_run_at ON assessment_recomputations(run_at);
        """,
    ),
    (
        5,
        "verification runs, findings, content quarantine/status, corrections, and misconceptions",
        """
        CREATE TABLE IF NOT EXISTS content_items (
            content_id TEXT PRIMARY KEY,
            content_type TEXT NOT NULL,
            target TEXT NOT NULL,
            session_id TEXT,
            path TEXT,
            status TEXT NOT NULL,
            legacy INTEGER NOT NULL DEFAULT 0,
            sources_json TEXT NOT NULL DEFAULT '[]',
            review_identity TEXT,
            review_reason TEXT,
            reviewed_at TEXT,
            quarantined_reason TEXT,
            stale_reason TEXT,
            stale_at TEXT,
            stale_by_correction TEXT,
            data TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_content_items_type_status ON content_items(content_type, status);
        CREATE INDEX IF NOT EXISTS idx_content_items_session ON content_items(session_id);
        CREATE INDEX IF NOT EXISTS idx_content_items_target ON content_items(target);
        CREATE INDEX IF NOT EXISTS idx_content_items_path ON content_items(path);
        CREATE TABLE IF NOT EXISTS verification_runs (
            verification_id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            created_at TEXT NOT NULL,
            status TEXT NOT NULL,
            verified INTEGER NOT NULL DEFAULT 0,
            automated_passed INTEGER NOT NULL DEFAULT 0,
            automated_checks_json TEXT NOT NULL,
            reviewer_identity TEXT,
            reviewer_kind TEXT,
            reviewer_decision TEXT,
            reviewer_meta_json TEXT,
            review_received_at TEXT,
            open_high INTEGER NOT NULL DEFAULT 0,
            open_medium INTEGER NOT NULL DEFAULT 0,
            open_low INTEGER NOT NULL DEFAULT 0,
            open_info INTEGER NOT NULL DEFAULT 0,
            override INTEGER NOT NULL DEFAULT 0,
            override_reason TEXT,
            override_maintainer TEXT,
            override_at TEXT,
            subject_fingerprint TEXT,
            data TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_verification_runs_session ON verification_runs(session_id, created_at);
        CREATE TABLE IF NOT EXISTS verification_findings (
            finding_id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            verification_id TEXT,
            severity TEXT NOT NULL,
            status TEXT NOT NULL,
            summary TEXT NOT NULL,
            detail TEXT,
            affected_artifacts_json TEXT NOT NULL DEFAULT '[]',
            reviewer_identity TEXT NOT NULL,
            resolution TEXT,
            resolved_at TEXT,
            resolved_by TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            data TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_verification_findings_session ON verification_findings(session_id, status, severity);
        CREATE TABLE IF NOT EXISTS corrections (
            correction_id TEXT PRIMARY KEY,
            created_at TEXT NOT NULL,
            actor TEXT NOT NULL,
            reason TEXT NOT NULL,
            scope_json TEXT NOT NULL,
            affected_targets_json TEXT NOT NULL,
            affected_content_json TEXT NOT NULL,
            affected_assessments_json TEXT NOT NULL,
            affected_sessions_json TEXT NOT NULL,
            before_json TEXT NOT NULL,
            summary_json TEXT NOT NULL,
            data TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_corrections_created_at ON corrections(created_at);
        CREATE TABLE IF NOT EXISTS misconceptions (
            misconception_id TEXT PRIMARY KEY,
            target TEXT NOT NULL,
            session_id TEXT,
            text TEXT NOT NULL,
            status TEXT NOT NULL,
            remediation TEXT,
            review_within_days INTEGER,
            review_due_at TEXT,
            resolved_at TEXT,
            resolution TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            data TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_misconceptions_target_status ON misconceptions(target, status);
        CREATE INDEX IF NOT EXISTS idx_misconceptions_session ON misconceptions(session_id);
        """,
    ),
    (
        6,
        "structured source registry with authority, capability, scope, licence, and freshness metadata",
        """
        CREATE TABLE IF NOT EXISTS sources (
            source_id TEXT PRIMARY KEY,
            position INTEGER NOT NULL,
            authority_type TEXT NOT NULL,
            evidence_quality TEXT NOT NULL,
            status TEXT NOT NULL,
            accessed_at TEXT NOT NULL,
            reviewed_at TEXT,
            review_by TEXT,
            implementation TEXT NOT NULL,
            license_name TEXT NOT NULL,
            legacy INTEGER NOT NULL DEFAULT 0,
            data TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_sources_position ON sources(position);
        CREATE INDEX IF NOT EXISTS idx_sources_status ON sources(status);
        CREATE INDEX IF NOT EXISTS idx_sources_authority ON sources(authority_type);
        CREATE INDEX IF NOT EXISTS idx_sources_evidence_quality ON sources(evidence_quality);
        CREATE TABLE IF NOT EXISTS source_subjects (
            source_id TEXT NOT NULL REFERENCES sources(source_id) ON DELETE CASCADE,
            position INTEGER NOT NULL,
            subject_id TEXT NOT NULL,
            PRIMARY KEY (source_id, position)
        );
        CREATE INDEX IF NOT EXISTS idx_source_subjects_subject ON source_subjects(subject_id);
        CREATE TABLE IF NOT EXISTS source_apis (
            source_id TEXT NOT NULL REFERENCES sources(source_id) ON DELETE CASCADE,
            position INTEGER NOT NULL,
            api TEXT NOT NULL,
            PRIMARY KEY (source_id, position)
        );
        CREATE INDEX IF NOT EXISTS idx_source_apis_api ON source_apis(api);
        CREATE TABLE IF NOT EXISTS source_topics (
            source_id TEXT NOT NULL REFERENCES sources(source_id) ON DELETE CASCADE,
            position INTEGER NOT NULL,
            topic TEXT NOT NULL,
            PRIMARY KEY (source_id, position)
        );
        CREATE INDEX IF NOT EXISTS idx_source_topics_topic ON source_topics(topic);
        CREATE TABLE IF NOT EXISTS source_capabilities (
            source_id TEXT NOT NULL REFERENCES sources(source_id) ON DELETE CASCADE,
            position INTEGER NOT NULL,
            capability TEXT NOT NULL,
            PRIMARY KEY (source_id, position)
        );
        CREATE INDEX IF NOT EXISTS idx_source_capabilities_capability ON source_capabilities(capability);
        """,
    ),
    (
        7,
        "reviewed knowledge packs: immutable revisions, independent reviews, normalized claims/dependencies, and content pack provenance",
        """
        CREATE TABLE IF NOT EXISTS knowledge_packs (
            pack_id TEXT PRIMARY KEY,
            target TEXT NOT NULL UNIQUE,
            active_revision INTEGER,
            latest_revision INTEGER NOT NULL,
            status TEXT NOT NULL,
            data TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_knowledge_packs_target ON knowledge_packs(target);
        CREATE INDEX IF NOT EXISTS idx_knowledge_packs_status ON knowledge_packs(status);
        CREATE TABLE IF NOT EXISTS knowledge_pack_revisions (
            pack_id TEXT NOT NULL REFERENCES knowledge_packs(pack_id) ON DELETE CASCADE,
            revision INTEGER NOT NULL,
            revision_id TEXT NOT NULL UNIQUE,
            schema_version INTEGER NOT NULL,
            target TEXT NOT NULL,
            digest TEXT NOT NULL,
            content_digest TEXT NOT NULL,
            status TEXT NOT NULL,
            author TEXT NOT NULL,
            curriculum_fingerprint TEXT NOT NULL,
            valid_until TEXT,
            created_at TEXT NOT NULL,
            reviewed_at TEXT,
            published_at TEXT,
            superseded_at TEXT,
            status_reason TEXT,
            stale_at TEXT,
            stale_reason TEXT,
            stale_by_correction TEXT,
            source_checksums_json TEXT NOT NULL,
            data TEXT NOT NULL,
            PRIMARY KEY (pack_id, revision)
        );
        CREATE INDEX IF NOT EXISTS idx_knowledge_pack_revisions_status ON knowledge_pack_revisions(pack_id, status);
        CREATE TABLE IF NOT EXISTS knowledge_pack_reviews (
            review_id TEXT PRIMARY KEY,
            pack_id TEXT NOT NULL,
            revision INTEGER NOT NULL,
            content_digest TEXT NOT NULL,
            reviewer_identity TEXT NOT NULL,
            reviewer_kind TEXT NOT NULL,
            fresh_context INTEGER NOT NULL,
            decision TEXT NOT NULL,
            reviewed_at TEXT NOT NULL,
            findings_json TEXT NOT NULL DEFAULT '[]',
            data TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_knowledge_pack_reviews_revision ON knowledge_pack_reviews(pack_id, revision, reviewed_at);
        CREATE TABLE IF NOT EXISTS knowledge_pack_claims (
            pack_id TEXT NOT NULL,
            revision INTEGER NOT NULL,
            claim_id TEXT NOT NULL,
            position INTEGER NOT NULL,
            claim_type TEXT NOT NULL,
            statement TEXT NOT NULL,
            scope_json TEXT NOT NULL,
            source_ids_json TEXT NOT NULL,
            locators_json TEXT NOT NULL,
            data TEXT NOT NULL,
            PRIMARY KEY (pack_id, revision, claim_id),
            FOREIGN KEY (pack_id, revision) REFERENCES knowledge_pack_revisions(pack_id, revision) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_knowledge_pack_claims_source ON knowledge_pack_claims(pack_id, claim_type);
        CREATE TABLE IF NOT EXISTS knowledge_pack_dependencies (
            pack_id TEXT NOT NULL,
            revision INTEGER NOT NULL,
            position INTEGER NOT NULL,
            relation TEXT NOT NULL,
            target TEXT NOT NULL,
            dep_pack_id TEXT NOT NULL,
            dep_revision INTEGER,
            dep_digest TEXT,
            data TEXT NOT NULL,
            PRIMARY KEY (pack_id, revision, position),
            FOREIGN KEY (pack_id, revision) REFERENCES knowledge_pack_revisions(pack_id, revision) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_knowledge_pack_dependencies_target ON knowledge_pack_dependencies(dep_pack_id, dep_revision);
        ALTER TABLE content_items ADD COLUMN pack_id TEXT;
        ALTER TABLE content_items ADD COLUMN pack_revision INTEGER;
        ALTER TABLE content_items ADD COLUMN pack_digest TEXT;
        CREATE INDEX IF NOT EXISTS idx_content_items_pack ON content_items(pack_id, pack_revision);
        """,
    ),
    (
        8,
        "glossary terminology-card reconciliation audit records",
        """
        CREATE TABLE IF NOT EXISTS glossary_reconciliations (
            reconciliation_id TEXT PRIMARY KEY,
            created_at TEXT NOT NULL,
            trigger TEXT NOT NULL,
            actor TEXT NOT NULL,
            reason TEXT NOT NULL,
            schema_version INTEGER NOT NULL,
            applied INTEGER NOT NULL,
            archived_cards INTEGER NOT NULL,
            created_cards INTEGER NOT NULL,
            cleared_links INTEGER NOT NULL,
            updated_terms INTEGER NOT NULL,
            changes_count INTEGER NOT NULL,
            data TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_glossary_reconciliations_created_at
            ON glossary_reconciliations(created_at);
        """,
    ),
    (
        9,
        "project-health operational event backfill audit records",
        """
        CREATE TABLE IF NOT EXISTS health_backfill_runs (
            run_id TEXT PRIMARY KEY,
            created_at TEXT NOT NULL,
            trigger TEXT NOT NULL,
            actor TEXT NOT NULL,
            reason TEXT NOT NULL,
            schema_version INTEGER NOT NULL,
            applied INTEGER NOT NULL,
            events_created INTEGER NOT NULL,
            events_existing INTEGER NOT NULL,
            details_json TEXT NOT NULL,
            data TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_health_backfill_runs_created_at
            ON health_backfill_runs(created_at);
        """,
    ),
)


class StoreError(RuntimeError):
    """Raised for explicit storage contract failures."""


def canonical_json(data) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=False)


def data_checksum(data) -> str:
    canonical = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _loads(value: str | None, default):
    if value is None:
        return default
    return json.loads(value)


def _text(value) -> str:
    return "" if value is None else str(value)


def _legacy_note_file_sources(path: Path) -> list[str]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()[:12]
    except OSError:
        return []
    for line in lines:
        stripped = line.strip()
        if stripped.lower().startswith("sources:"):
            raw = stripped.split(":", 1)[1]
            return [item.strip() for item in raw.split(",") if item.strip()]
    return []


def collect_legacy_content(conn: sqlite3.Connection, root: Path, timestamp: str | None = None) -> list[dict]:
    """Build explicit quarantined content_item rows for pre-v5 durable content.

    Legacy cards, glossary terms, note events/files, and artifact events/files
    are preserved in their original tables/exports but registered as
    ``quarantined`` with ``legacy = 1`` until reviewed and approved.
    """
    root = Path(root)
    now = timestamp or iso(now_utc())
    subtopic_ids = {
        row[0] for row in conn.execute("SELECT subtopic_id FROM curriculum_subtopics").fetchall()
    }
    items: dict[str, dict] = {}

    def add_item(content_id, content_type, target, session_id, path, sources, data):
        if content_id in items:
            return
        items[content_id] = {
            "content_id": content_id,
            "content_type": content_type,
            "target": target or "",
            "session_id": session_id,
            "path": path,
            "status": "quarantined",
            "legacy": True,
            "sources": [str(item) for item in sources if str(item).strip()],
            "review_identity": None,
            "review_reason": None,
            "reviewed_at": None,
            "quarantined_reason": "legacy content has no verification approval",
            "stale_reason": None,
            "stale_at": None,
            "stale_by_correction": None,
            "data": data,
            "created_at": now,
            "updated_at": now,
        }

    event_rows = conn.execute(
        "SELECT event_id, timestamp, type, message, session_id, targets, data FROM events ORDER BY seq"
    ).fetchall()
    events = []
    for row in event_rows:
        events.append({
            "event_id": row["event_id"],
            "timestamp": row["timestamp"],
            "type": row["type"],
            "message": row["message"] or "",
            "session_id": row["session_id"],
            "targets": _loads(row["targets"], []),
            "data": _loads(row["data"], {}),
        })
    card_sessions = {}
    for event in events:
        if event["type"] == "flashcard":
            card_id = (event["data"] or {}).get("card_id")
            if card_id and event["session_id"]:
                card_sessions.setdefault(card_id, event["session_id"])

    for row in conn.execute("SELECT data FROM flashcards ORDER BY position, id").fetchall():
        try:
            card = json.loads(row["data"])
        except (TypeError, json.JSONDecodeError):
            continue
        card_id = card.get("id") if isinstance(card, dict) else None
        if not card_id:
            continue
        sources = card.get("source_ids") if isinstance(card.get("source_ids"), list) else []
        card_data = {
            "card_id": card_id,
            "front": card.get("front"),
            "back": card.get("back"),
            "sources": sources,
            "created_at": card.get("created_at"),
            "legacy": True,
        }
        for key in (
            "archived", "archived_at", "archived_reason", "archived_by",
            "replaced_by", "reconciliation_id", "terminology", "glossary_term",
            "origin",
        ):
            if card.get(key) is not None:
                card_data[key] = card.get(key)
        add_item(
            f"card:{card_id}", "flashcard", card.get("target") or "",
            card_sessions.get(card_id), None, sources, card_data,
        )

    for row in conn.execute("SELECT subject_id, data FROM glossaries ORDER BY subject_id").fetchall():
        try:
            data = json.loads(row["data"])
        except (TypeError, json.JSONDecodeError):
            continue
        for entry in (data.get("terms") or []) if isinstance(data, dict) else []:
            if not isinstance(entry, dict) or not isinstance(entry.get("term"), str):
                continue
            term_key = entry["term"].strip().casefold()
            introduced = entry.get("introduced_in") if isinstance(entry.get("introduced_in"), dict) else {}
            sources = entry.get("source_ids") if isinstance(entry.get("source_ids"), list) else []
            term_data = {
                "subject": row["subject_id"],
                "term": entry.get("term"),
                "term_key": term_key,
                "tier": entry.get("tier"),
                "definition": entry.get("definition"),
                "card_id": entry.get("card_id"),
                "source_ids": sources,
                "used_in": entry.get("used_in") or [],
                "introduced_in": introduced,
                "legacy": True,
            }
            for key in (
                "archived", "archived_at", "archived_reason",
                "card_exempt", "card_exempt_reason", "card_history",
                "aliases", "avoid",
            ):
                if entry.get(key) is not None:
                    term_data[key] = entry.get(key)
            add_item(
                f"glossary:{row['subject_id']}:{term_key}", "glossary_term",
                introduced.get("subtopic") or "", introduced.get("session_id"), None, sources,
                term_data,
            )

    covered_note_paths: set[str] = set()
    for event in events:
        if event["type"] == "note":
            data = dict(event["data"] or {})
            target = (event["targets"] or [""])[0]
            note_path = data.get("note_path")
            if note_path:
                covered_note_paths.add(str(note_path))
            sources = data.get("sources") if isinstance(data.get("sources"), list) else []
            if not sources and note_path and (root / str(note_path)).is_file():
                sources = _legacy_note_file_sources(root / str(note_path))
            add_item(
                f"note:{event['event_id']}", "note", target, event["session_id"], note_path,
                sources,
                {
                    "event_id": event["event_id"],
                    "note_path": note_path,
                    "text": event["data"].get("text") if isinstance(event["data"], dict) else None,
                    "message": event.get("message") or "",
                    "sources": sources,
                    "timestamp": event["timestamp"],
                    "legacy": True,
                },
            )
        elif event["type"] == "artifact":
            data = dict(event["data"] or {})
            path = data.get("path")
            if not path:
                continue
            target = (event["targets"] or [""])[0]
            sources = data.get("sources") if isinstance(data.get("sources"), list) else []
            add_item(
                f"artifact:{path}", "artifact", target, event["session_id"], path,
                sources,
                {
                    "event_id": event["event_id"],
                    "path": path,
                    "target": target,
                    "sources": sources,
                    "test_evidence": data.get("test_evidence"),
                    "legacy": True,
                },
            )

    notes_dir = root / "notes"
    if notes_dir.is_dir():
        for path in sorted(notes_dir.glob("**/*.md")):
            relative = str(path.relative_to(root))
            if relative in covered_note_paths:
                continue
            target = path.stem
            if target not in subtopic_ids:
                continue
            sources = _legacy_note_file_sources(path)
            add_item(
                f"note-file:{relative}", "note", target, None, relative, sources,
                {
                    "note_path": relative,
                    "file_level": True,
                    "sources": sources,
                    "legacy": True,
                },
            )

    lessons_dir = root / "artifacts" / "lessons"
    if lessons_dir.is_dir():
        for path in sorted(lessons_dir.glob("**/*.html")):
            relative = str(path.relative_to(root))
            target = path.stem
            if target not in subtopic_ids:
                continue
            add_item(
                f"artifact:{relative}", "artifact", target, None, relative, [],
                {
                    "path": relative,
                    "target": target,
                    "sources": [],
                    "test_evidence": None,
                    "file_level": True,
                    "legacy": True,
                },
            )
    return list(items.values())


def backfill_legacy_content_conn(conn: sqlite3.Connection, root: Path,
                                 timestamp: str | None = None) -> int:
    existing = {
        row["content_id"]
        for row in conn.execute("SELECT content_id FROM content_items").fetchall()
    }
    inserted = 0
    for item in collect_legacy_content(conn, root, timestamp=timestamp):
        if item["content_id"] in existing:
            continue
        conn.execute(
            "INSERT OR IGNORE INTO content_items(content_id, content_type, target, session_id, path, "
            "status, legacy, sources_json, review_identity, review_reason, reviewed_at, "
            "quarantined_reason, stale_reason, stale_at, stale_by_correction, data, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                item["content_id"], item["content_type"], item["target"], item["session_id"],
                item["path"], item["status"], 1 if item["legacy"] else 0,
                canonical_json(item.get("sources") or []), item.get("review_identity"),
                item.get("review_reason"), item.get("reviewed_at"), item.get("quarantined_reason"),
                item.get("stale_reason"), item.get("stale_at"), item.get("stale_by_correction"),
                canonical_json(item.get("data") or {}), item["created_at"], item["updated_at"],
            ),
        )
        inserted += 1
    return inserted


class Repository:
    """Repository helpers bound to one SQLite connection."""

    def __init__(self, conn: sqlite3.Connection, store: "StudyStore"):
        self.conn = conn
        self.store = store

    # -- meta -----------------------------------------------------------
    def get_meta(self, key: str, default: str | None = None) -> str | None:
        row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return default if row is None else row["value"]

    def set_meta(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT INTO meta(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )

    def get_state_version(self) -> int:
        return int(self.get_meta("state_version", "0"))

    # -- configuration documents ---------------------------------------
    def get_document_record(self, name: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM documents WHERE name = ?", (name,)).fetchone()
        if row is None:
            return None
        return {
            "name": row["name"],
            "kind": row["kind"],
            "schema_version": row["schema_version"],
            "data": json.loads(row["data"]),
            "checksum": row["checksum"],
            "source_path": row["source_path"],
            "imported_at": row["imported_at"],
            "updated_at": row["updated_at"],
        }

    def get_document(self, name: str):
        row = self.conn.execute("SELECT data FROM documents WHERE name = ?", (name,)).fetchone()
        if row is None:
            return None
        return json.loads(row["data"])

    def save_document(self, name: str, data, *, kind: str = "configuration",
                      source_path: str | None = None, schema_version: int = 1,
                      checksum: str | None = None, preserve_imported: bool = False) -> dict:
        timestamp = iso(now_utc())
        checksum = checksum or data_checksum(data)
        existing = self.conn.execute("SELECT imported_at FROM documents WHERE name = ?", (name,)).fetchone()
        imported_at = existing["imported_at"] if existing is not None and preserve_imported else timestamp
        self.conn.execute(
            "INSERT INTO documents(name, kind, schema_version, data, checksum, source_path, imported_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(name) DO UPDATE SET kind=excluded.kind, schema_version=excluded.schema_version, "
            "data=excluded.data, checksum=excluded.checksum, source_path=COALESCE(excluded.source_path, documents.source_path), "
            "imported_at=excluded.imported_at, updated_at=excluded.updated_at",
            (name, kind, int(schema_version), canonical_json(data), checksum, source_path, imported_at, timestamp),
        )
        if name == "curriculum":
            self._replace_curriculum_rows(data)
        return self.get_document_record(name)

    def _replace_curriculum_rows(self, curriculum: dict) -> None:
        self.conn.execute("DELETE FROM curriculum_subtopics")
        self.conn.execute("DELETE FROM curriculum_topics")
        self.conn.execute("DELETE FROM curriculum_subjects")
        for subject_pos, subject in enumerate(curriculum.get("subjects", [])):
            self.conn.execute(
                "INSERT INTO curriculum_subjects(subject_id, position, order_index, data) VALUES (?, ?, ?, ?)",
                (subject["id"], subject_pos, int(subject.get("order", subject_pos)), canonical_json(subject)),
            )
            for topic_pos, topic in enumerate(subject.get("topics", [])):
                self.conn.execute(
                    "INSERT INTO curriculum_topics(topic_id, subject_id, position, order_index, data) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (topic["id"], subject["id"], topic_pos, int(topic.get("order", topic_pos)), canonical_json(topic)),
                )
                for sub_pos, subtopic in enumerate(topic.get("subtopics", [])):
                    self.conn.execute(
                        "INSERT INTO curriculum_subtopics(subtopic_id, subject_id, topic_id, position, tier, "
                        "safe_practical, data) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (
                            subtopic["id"], subject["id"], topic["id"], sub_pos,
                            subtopic.get("tier"), 1 if subtopic.get("safe_practical") else 0,
                            canonical_json(subtopic),
                        ),
                    )

    # -- progress -------------------------------------------------------
    def get_progress(self) -> dict:
        state = self.conn.execute("SELECT * FROM progress_state WHERE singleton = 1").fetchone()
        schema_version = state["schema_version"] if state else 1
        extra = _loads(state["extra"], {}) if state else {}
        subtopics = {}
        rows = self.conn.execute("SELECT subtopic_id, data FROM progress_subtopics ORDER BY position, subtopic_id").fetchall()
        for row in rows:
            entry = json.loads(row["data"])
            history_rows = self.conn.execute(
                "SELECT data FROM progress_history WHERE subtopic_id = ? ORDER BY position",
                (row["subtopic_id"],),
            ).fetchall()
            if history_rows:
                entry["history"] = [json.loads(item["data"]) for item in history_rows]
            subtopics[row["subtopic_id"]] = entry
        milestones: dict = {}
        positions: dict[str, int] = {}
        rows = self.conn.execute("SELECT subject_id, position FROM milestones ORDER BY position, subject_id").fetchall()
        for row in rows:
            if row["subject_id"] not in positions:
                positions[row["subject_id"]] = row["position"]
                milestones[row["subject_id"]] = {}
        for row in self.conn.execute(
            "SELECT subject_id, milestone, data FROM milestones ORDER BY position, subject_id, milestone_position, milestone"
        ).fetchall():
            subject_gates = milestones.setdefault(row["subject_id"], {})
            gate = json.loads(row["data"])
            attempts = self.conn.execute(
                "SELECT data FROM milestone_attempts WHERE subject_id = ? AND milestone = ? ORDER BY position",
                (row["subject_id"], row["milestone"]),
            ).fetchall()
            if attempts:
                gate["attempts"] = [json.loads(item["data"]) for item in attempts]
            subject_gates[row["milestone"]] = gate
        # Preserve insertion order of milestone subjects according to stored position.
        ordered_milestones = {}
        for subject_row in self.conn.execute(
            "SELECT subject_id FROM milestones GROUP BY subject_id ORDER BY MIN(position), subject_id"
        ).fetchall():
            ordered_milestones[subject_row["subject_id"]] = milestones.get(subject_row["subject_id"], {})
        result = {
            "schema_version": schema_version,
            "subtopics": subtopics,
            "milestones": ordered_milestones,
        }
        for key, value in extra.items():
            if key not in result:
                result[key] = value
        if state and state["updated_at"] is not None:
            result["updated_at"] = state["updated_at"]
        return result

    def save_progress(self, progress: dict) -> None:
        timestamp = iso(now_utc())
        schema_version = int(progress.get("schema_version", 1) or 1)
        extra = {
            key: value for key, value in progress.items()
            if key not in {"schema_version", "subtopics", "milestones", "updated_at"}
        }
        self.conn.execute(
            "INSERT INTO progress_state(singleton, schema_version, updated_at, extra) VALUES (1, ?, ?, ?) "
            "ON CONFLICT(singleton) DO UPDATE SET schema_version=excluded.schema_version, "
            "updated_at=excluded.updated_at, extra=excluded.extra",
            (schema_version, progress.get("updated_at"), canonical_json(extra)),
        )
        existing_ids = {
            row["subtopic_id"] for row in self.conn.execute("SELECT subtopic_id FROM progress_subtopics").fetchall()
        }
        new_ids = set((progress.get("subtopics") or {}).keys())
        for removed in existing_ids - new_ids:
            self.conn.execute("DELETE FROM progress_subtopics WHERE subtopic_id = ?", (removed,))
        for position, (subtopic_id, entry) in enumerate((progress.get("subtopics") or {}).items()):
            entry = entry if isinstance(entry, dict) else {}
            data = dict(entry)
            history_present = "history" in entry
            history = entry.get("history") or []
            if history_present or history:
                data["history"] = history
            self.conn.execute(
                "INSERT INTO progress_subtopics(subtopic_id, position, mastery, confidence, study_sessions, "
                "assessments, last_studied_at, last_assessed_at, last_score, next_review_at, recall_streak, "
                "lapses, total_hints, archived, dimensions, data, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(subtopic_id) DO UPDATE SET position=excluded.position, mastery=excluded.mastery, "
                "confidence=excluded.confidence, study_sessions=excluded.study_sessions, assessments=excluded.assessments, "
                "last_studied_at=excluded.last_studied_at, last_assessed_at=excluded.last_assessed_at, "
                "last_score=excluded.last_score, next_review_at=excluded.next_review_at, "
                "recall_streak=excluded.recall_streak, lapses=excluded.lapses, total_hints=excluded.total_hints, "
                "archived=excluded.archived, dimensions=excluded.dimensions, data=excluded.data, updated_at=excluded.updated_at",
                (
                    subtopic_id, position,
                    float(entry.get("mastery", 0) or 0),
                    float(entry.get("confidence", 0) or 0),
                    int(entry.get("study_sessions", 0) or 0),
                    int(entry.get("assessments", 0) or 0),
                    entry.get("last_studied_at"), entry.get("last_assessed_at"),
                    entry.get("last_score"), entry.get("next_review_at"),
                    int(entry.get("recall_streak", 0) or 0),
                    int(entry.get("lapses", 0) or 0),
                    int(entry.get("total_hints", 0) or 0),
                    1 if entry.get("archived") else 0,
                    canonical_json(entry.get("dimensions") or {}),
                    canonical_json(data),
                    timestamp,
                ),
            )
            self.conn.execute("DELETE FROM progress_history WHERE subtopic_id = ?", (subtopic_id,))
            for history_position, item in enumerate(history):
                if not isinstance(item, dict):
                    item = {}
                delayed = item.get("delayed")
                retention_credit = item.get("retention_credit")
                self.conn.execute(
                    "INSERT INTO progress_history(subtopic_id, position, session_id, timestamp, score, kind, hints, "
                    "context, concept, independence, follow_up, delayed, retention_credit, data) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        subtopic_id, history_position, item.get("session_id"), item.get("timestamp"),
                        item.get("score"), item.get("kind"), item.get("hints"),
                        item.get("context"), item.get("concept"), item.get("independence"),
                        item.get("follow_up"),
                        None if delayed is None else (1 if delayed else 0),
                        None if retention_credit is None else (1 if retention_credit else 0),
                        canonical_json(item),
                    ),
                )
        existing_gate_keys = {
            (row["subject_id"], row["milestone"])
            for row in self.conn.execute("SELECT subject_id, milestone FROM milestones").fetchall()
        }
        new_gate_keys = {
            (subject_id, milestone)
            for subject_id, gates in (progress.get("milestones") or {}).items()
            if isinstance(gates, dict)
            for milestone in gates
        }
        for subject_id, milestone in existing_gate_keys - new_gate_keys:
            self.conn.execute("DELETE FROM milestones WHERE subject_id = ? AND milestone = ?", (subject_id, milestone))
            self.conn.execute(
                "DELETE FROM milestone_attempts WHERE subject_id = ? AND milestone = ?", (subject_id, milestone)
            )
        for subject_position, (subject_id, gates) in enumerate((progress.get("milestones") or {}).items()):
            if not isinstance(gates, dict):
                continue
            for milestone_position, (milestone, gate) in enumerate(gates.items()):
                gate = gate if isinstance(gate, dict) else {}
                attempts_present = "attempts" in gate
                attempts = gate.get("attempts") or []
                data = dict(gate)
                if attempts_present or attempts:
                    data["attempts"] = attempts
                self.conn.execute(
                    "INSERT INTO milestones(subject_id, position, milestone_position, milestone, passed, "
                    "last_result, data) VALUES (?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(subject_id, milestone) DO UPDATE SET position=excluded.position, "
                    "milestone_position=excluded.milestone_position, passed=excluded.passed, "
                    "last_result=excluded.last_result, data=excluded.data",
                    (
                        subject_id, subject_position, milestone_position, milestone,
                        1 if gate.get("passed") else 0, gate.get("last_result"), canonical_json(data),
                    ),
                )
                self.conn.execute(
                    "DELETE FROM milestone_attempts WHERE subject_id = ? AND milestone = ?", (subject_id, milestone)
                )
                for attempt_position, attempt in enumerate(attempts):
                    if not isinstance(attempt, dict):
                        attempt = {}
                    self.conn.execute(
                        "INSERT INTO milestone_attempts(subject_id, milestone, position, timestamp, session_id, score, data) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (
                            subject_id, milestone, attempt_position, attempt.get("timestamp"),
                            attempt.get("session_id"), attempt.get("score"), canonical_json(attempt),
                        ),
                    )

    # -- lesson preflights ----------------------------------------------
    def next_preflight_version(self, target: str) -> int:
        row = self.conn.execute(
            "SELECT COALESCE(MAX(version), 0) + 1 AS next FROM preflights WHERE target = ?",
            (target,),
        ).fetchone()
        return int(row["next"])

    def save_preflight(self, record: dict) -> dict:
        preflight_id = record.get("preflight_id")
        target = record.get("target")
        version = int(record.get("version") or 0)
        schema_version = int(record.get("schema_version") or 0)
        depth = record.get("depth") or ""
        fingerprint = record.get("fingerprint") or ""
        created_at = record.get("recorded_at") or iso(now_utc())
        if not preflight_id or not target or version < 1:
            raise StoreError("preflight record is missing id, target, or positive version")
        self.conn.execute(
            "UPDATE preflights SET current = 0 WHERE target = ? AND current = 1",
            (target,),
        )
        self.conn.execute(
            "INSERT INTO preflights(preflight_id, target, version, current, schema_version, depth, "
            "fingerprint, payload_checksum, created_at, data) VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?, ?)",
            (
                preflight_id, target, version, schema_version, depth,
                fingerprint, data_checksum(record), created_at, canonical_json(record),
            ),
        )
        return record

    def _preflight_record(self, row: sqlite3.Row) -> dict:
        data = json.loads(row["data"])
        if "payload_checksum" in row.keys():
            if data_checksum(data) != row["payload_checksum"]:
                raise StoreError(
                    f"preflight record {data.get('preflight_id')} payload checksum mismatch; repair state/study.db"
                )
        return data

    def get_preflight(self, preflight_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT data, payload_checksum FROM preflights WHERE preflight_id = ?", (preflight_id,)
        ).fetchone()
        return self._preflight_record(row) if row is not None else None

    def get_current_preflight(self, target: str) -> dict | None:
        row = self.conn.execute(
            "SELECT data, payload_checksum FROM preflights WHERE target = ? AND current = 1 "
            "ORDER BY version DESC LIMIT 1",
            (target,),
        ).fetchone()
        return self._preflight_record(row) if row is not None else None

    def list_preflights(self, target: str | None = None, current_only: bool = False) -> list[dict]:
        query = "SELECT data, payload_checksum FROM preflights"
        clauses = []
        params: list = []
        if target is not None:
            clauses.append("target = ?")
            params.append(target)
        if current_only:
            clauses.append("current = 1")
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY target, version"
        return [
            self._preflight_record(row)
            for row in self.conn.execute(query, params).fetchall()
        ]

    # -- assessment evidence and recomputation audit --------------------
    def save_assessment_evidence(self, subtopic_id: str, records: list[dict]) -> None:
        self.conn.execute(
            "DELETE FROM assessment_evidence WHERE subtopic_id = ?", (subtopic_id,)
        )
        for position, record in enumerate(records):
            if not isinstance(record, dict):
                record = {}
            row = dict(record)
            row["subtopic_id"] = subtopic_id
            row["position"] = position
            concepts = row.get("concepts")
            if not isinstance(concepts, list):
                concepts = []
            unseen = row.get("unseen_scenario")
            self.conn.execute(
                "INSERT INTO assessment_evidence(subtopic_id, position, evidence_id, session_id, timestamp, "
                "score, kind, context, concept, concepts, teaching_session_id, teaching_timestamp, "
                "teaching_source, independence, unseen_scenario, follow_up, hints, answer_summary, "
                "delayed, retention_credit, prepared_eligible, legacy_mapped, raw_event_id, data) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    subtopic_id, position, row.get("evidence_id"), row.get("session_id"),
                    row.get("timestamp"), row.get("score"), row.get("kind"),
                    str(row.get("context") or ""), row.get("concept"), canonical_json(concepts),
                    row.get("teaching_session_id"), row.get("teaching_timestamp"),
                    row.get("teaching_source"), row.get("independence"),
                    None if unseen is None else (1 if unseen else 0),
                    row.get("follow_up"), int(row.get("hints", 0) or 0),
                    row.get("answer_summary"),
                    1 if row.get("delayed") else 0,
                    1 if row.get("retention_credit") else 0,
                    1 if row.get("prepared_eligible") else 0,
                    1 if row.get("legacy_mapped") else 0,
                    row.get("raw_event_id"), canonical_json(row),
                ),
            )

    def get_assessment_evidence(self, subtopic_id: str | None = None) -> list[dict]:
        query = "SELECT data FROM assessment_evidence"
        params: tuple = ()
        if subtopic_id is not None:
            query += " WHERE subtopic_id = ?"
            params = (subtopic_id,)
        query += " ORDER BY subtopic_id, position"
        return [json.loads(row["data"]) for row in self.conn.execute(query, params).fetchall()]

    def save_assessment_recomputation(self, record: dict) -> dict:
        run_id = record.get("run_id")
        if not run_id:
            raise StoreError("assessment recomputation record is missing run_id")
        self.conn.execute(
            "INSERT INTO assessment_recomputations(run_id, run_at, mapping_version, policy_fingerprint, "
            "records_fingerprint, trigger, subtopic_count, evidence_count, legacy_mapped_count, changed_count, "
            "contexts_json, changes_json, summary_json, data) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                run_id, record.get("run_at") or iso(now_utc()),
                str(record.get("mapping_version") or ""),
                str(record.get("policy_fingerprint") or ""),
                str(record.get("records_fingerprint") or ""),
                str(record.get("trigger") or "recompute"),
                int(record.get("subtopic_count", 0) or 0),
                int(record.get("evidence_count", 0) or 0),
                int(record.get("legacy_mapped_count", 0) or 0),
                int(record.get("changed_count", 0) or 0),
                canonical_json(record.get("contexts") or {}),
                canonical_json(record.get("changes") or []),
                canonical_json(record.get("summary") or {}),
                canonical_json(record),
            ),
        )
        return record

    def list_assessment_recomputations(self, limit: int | None = None) -> list[dict]:
        query = "SELECT data FROM assessment_recomputations ORDER BY rowid"
        params: tuple = ()
        if limit is not None:
            query += " DESC LIMIT ?"
            params = (int(limit),)
            rows = list(reversed(self.conn.execute(query, params).fetchall()))
        else:
            rows = self.conn.execute(query).fetchall()
        return [json.loads(row["data"]) for row in rows]

    def get_assessment_recomputation(self, run_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT data FROM assessment_recomputations WHERE run_id = ?", (run_id,)
        ).fetchone()
        return json.loads(row["data"]) if row is not None else None

    # -- flashcards -----------------------------------------------------
    def get_cards(self) -> dict:
        rows = self.conn.execute("SELECT data FROM flashcards ORDER BY position, id").fetchall()
        schema = int(self.get_meta("flashcards_schema_version", "1") or 1)
        return {"schema_version": schema, "cards": [json.loads(row["data"]) for row in rows]}

    def save_cards(self, cards: dict) -> None:
        timestamp = iso(now_utc())
        self.set_meta("flashcards_schema_version", str(int(cards.get("schema_version", 1) or 1)))
        card_list = cards.get("cards") or []
        existing_ids = {row["id"] for row in self.conn.execute("SELECT id FROM flashcards").fetchall()}
        new_ids = {card.get("id") for card in card_list if isinstance(card, dict)}
        for removed in existing_ids - new_ids:
            self.conn.execute("DELETE FROM flashcards WHERE id = ?", (removed,))
        for position, card in enumerate(card_list):
            if not isinstance(card, dict) or not card.get("id"):
                continue
            self.conn.execute(
                "INSERT INTO flashcards(id, position, target, front, back, created_at, due_at, interval_days, "
                "streak, last_score, last_reviewed_at, data, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET position=excluded.position, target=excluded.target, "
                "front=excluded.front, back=excluded.back, created_at=excluded.created_at, due_at=excluded.due_at, "
                "interval_days=excluded.interval_days, streak=excluded.streak, last_score=excluded.last_score, "
                "last_reviewed_at=excluded.last_reviewed_at, data=excluded.data, updated_at=excluded.updated_at",
                (
                    card["id"], position, _text(card.get("target")), _text(card.get("front")),
                    _text(card.get("back")), card.get("created_at"), card.get("due_at"),
                    card.get("interval_days"), card.get("streak"), card.get("last_score"),
                    card.get("last_reviewed_at"), canonical_json(card), timestamp,
                ),
            )

    # -- events ---------------------------------------------------------
    def _event_dict(self, row: sqlite3.Row) -> dict:
        return {
            "event_id": row["event_id"],
            "timestamp": row["timestamp"],
            "type": row["type"],
            "message": row["message"],
            "session_id": row["session_id"],
            "mode": row["mode"],
            "targets": _loads(row["targets"], []),
            "subjects": _loads(row["subjects"], []),
            "data": _loads(row["data"], {}),
        }

    def list_events(self) -> list[dict]:
        return [
            self._event_dict(row)
            for row in self.conn.execute("SELECT * FROM events ORDER BY seq").fetchall()
        ]

    def get_session_events(self, session_id: str) -> list[dict]:
        return [
            self._event_dict(row)
            for row in self.conn.execute(
                "SELECT * FROM events WHERE session_id = ? ORDER BY seq", (session_id,)
            ).fetchall()
        ]

    def get_event(self, event_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM events WHERE event_id = ?", (event_id,)).fetchone()
        return self._event_dict(row) if row is not None else None

    def insert_event(self, event: dict, transaction_id: str | None = None) -> dict:
        values = {
            "event_id": event.get("event_id") or uuid.uuid4().hex[:12],
            "timestamp": event.get("timestamp") or iso(now_utc()),
            "type": event.get("type") or "event",
            "message": event.get("message") or "",
            "session_id": event.get("session_id"),
            "mode": event.get("mode") or "standalone",
            "targets": event.get("targets") or [],
            "subjects": event.get("subjects") or [],
            "data": event.get("data") or {},
        }
        from .health import HEALTH_EVENT_TYPES, validate_health_event_schema
        if values["type"] in HEALTH_EVENT_TYPES:
            errors = validate_health_event_schema(values)
            if errors:
                raise StoreError(
                    f"invalid project-health event {values['type']!r}: {'; '.join(errors[:5])}"
                )
        self.conn.execute(
            "INSERT INTO events(event_id, timestamp, type, message, session_id, mode, targets, subjects, data, transaction_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                values["event_id"], values["timestamp"], values["type"], values["message"],
                values["session_id"], values["mode"], canonical_json(values["targets"]),
                canonical_json(values["subjects"]), canonical_json(values["data"]), transaction_id,
            ),
        )
        # Return the canonical event dict shape while preserving normalized fields.
        return {
            "event_id": values["event_id"],
            "timestamp": values["timestamp"],
            "type": values["type"],
            "message": values["message"],
            "session_id": values["session_id"],
            "mode": values["mode"],
            "targets": values["targets"],
            "subjects": values["subjects"],
            "data": values["data"],
        }

    # -- sessions -------------------------------------------------------
    def _session_dict(self, row: sqlite3.Row) -> dict:
        record = json.loads(row["data"])
        events = self.get_session_events(row["id"])
        ordered = {}
        inserted = False
        for key, value in record.items():
            ordered[key] = value
            if key == "segments":
                ordered["events"] = events
                inserted = True
        if not inserted:
            ordered["events"] = events
        return ordered

    def list_sessions(self) -> list[dict]:
        return [
            self._session_dict(row)
            for row in self.conn.execute("SELECT * FROM sessions ORDER BY position, id").fetchall()
        ]

    def get_session(self, session_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        return self._session_dict(row) if row is not None else None

    def save_session(self, session: dict) -> dict:
        timestamp = iso(now_utc())
        session_id = session.get("id")
        if not session_id:
            raise StoreError("session is missing stable id")
        events = session.get("events") or []
        normalized_events = []
        for event in events:
            if not isinstance(event, dict):
                continue
            normalized = dict(event)
            normalized.setdefault("event_id", uuid.uuid4().hex[:12])
            normalized.setdefault("timestamp", timestamp)
            normalized.setdefault("type", "event")
            normalized.setdefault("message", "")
            normalized.setdefault("session_id", session_id)
            normalized.setdefault("mode", session.get("mode", "standalone"))
            normalized.setdefault("targets", [])
            normalized.setdefault("subjects", [])
            normalized.setdefault("data", {})
            event.update(normalized)
            normalized_events.append(normalized)
            if self.get_event(normalized["event_id"]) is None:
                transaction_id = getattr(self, "transaction_id", None)
                inserted = self.insert_event(normalized, transaction_id=transaction_id)
                if hasattr(self, "event_ids") and inserted["event_id"] not in self.event_ids:
                    self.event_ids.append(inserted["event_id"])
        record = {key: value for key, value in session.items() if key != "events"}
        existing = self.conn.execute("SELECT position FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if existing is not None:
            position = existing["position"]
        else:
            row = self.conn.execute("SELECT COALESCE(MAX(position), -1) + 1 AS next FROM sessions").fetchone()
            position = int(row["next"])
        self.conn.execute(
            "INSERT INTO sessions(id, position, path, schema_version, mode, owner, targets, status, started_at, "
            "ended_at, closed_at, active_seconds, wall_seconds, summary, segments, time_corrections, data, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET position=excluded.position, path=excluded.path, "
            "schema_version=excluded.schema_version, mode=excluded.mode, owner=excluded.owner, "
            "targets=excluded.targets, status=excluded.status, started_at=excluded.started_at, "
            "ended_at=excluded.ended_at, closed_at=excluded.closed_at, active_seconds=excluded.active_seconds, "
            "wall_seconds=excluded.wall_seconds, summary=excluded.summary, segments=excluded.segments, "
            "time_corrections=excluded.time_corrections, data=excluded.data, updated_at=excluded.updated_at",
            (
                session_id, position, str(session.get("path") or f"sessions/{session_id}.json"),
                session.get("schema_version"), session.get("mode") or "learn", session.get("owner"),
                canonical_json(session.get("targets") or []), session.get("status") or "active",
                session.get("started_at"), session.get("ended_at"), session.get("closed_at"),
                session.get("active_seconds"), session.get("wall_seconds"), session.get("summary"),
                canonical_json(session.get("segments") or []),
                canonical_json(session["time_corrections"]) if "time_corrections" in session else None,
                canonical_json(record), timestamp,
            ),
        )
        return session

    # -- current session pointer ---------------------------------------
    def get_current_session_pointer(self) -> dict:
        row = self.conn.execute("SELECT * FROM current_session WHERE singleton = 1").fetchone()
        if row is None or not row["session_id"]:
            return {"active": None}
        return {"active": {"id": row["session_id"], "path": row["path"]}}

    def set_current_session(self, session: dict | None) -> None:
        timestamp = iso(now_utc())
        session_id = session.get("id") if session else None
        path = session.get("path") if session else None
        self.conn.execute(
            "INSERT INTO current_session(singleton, session_id, path, updated_at) VALUES (1, ?, ?, ?) "
            "ON CONFLICT(singleton) DO UPDATE SET session_id=excluded.session_id, path=excluded.path, "
            "updated_at=excluded.updated_at",
            (session_id, path, timestamp),
        )

    # -- glossaries -----------------------------------------------------
    def list_glossary_subjects(self) -> list[str]:
        return [
            row["subject_id"]
            for row in self.conn.execute("SELECT subject_id FROM glossaries ORDER BY subject_id").fetchall()
        ]

    def get_glossary(self, subject_id: str) -> dict | None:
        row = self.conn.execute("SELECT data FROM glossaries WHERE subject_id = ?", (subject_id,)).fetchone()
        return json.loads(row["data"]) if row is not None else None

    def save_glossary(self, subject_id: str, data: dict) -> None:
        timestamp = iso(now_utc())
        schema_version = int(data.get("schema_version", 1) or 1)
        self.conn.execute(
            "INSERT INTO glossaries(subject_id, schema_version, data, updated_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(subject_id) DO UPDATE SET schema_version=excluded.schema_version, "
            "data=excluded.data, updated_at=excluded.updated_at",
            (subject_id, schema_version, canonical_json(data), timestamp),
        )
        self.conn.execute("DELETE FROM glossary_terms WHERE subject_id = ?", (subject_id,))
        for position, entry in enumerate(data.get("terms") or []):
            if not isinstance(entry, dict):
                continue
            term = entry.get("term") or ""
            term_key = term.strip().casefold()
            introduced = entry.get("introduced_in") if isinstance(entry.get("introduced_in"), dict) else {}
            self.conn.execute(
                "INSERT INTO glossary_terms(subject_id, position, term_key, term, definition, tier, card_id, "
                "introduced_subtopic, introduced_session_id, introduced_timestamp, data) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    subject_id, position, term_key, term, entry.get("definition") or "",
                    entry.get("tier") or "", entry.get("card_id"),
                    introduced.get("subtopic"), introduced.get("session_id"),
                    introduced.get("timestamp"), canonical_json(entry),
                ),
            )
            for child_position, alias in enumerate(entry.get("aliases") or []):
                if isinstance(alias, str):
                    self.conn.execute(
                        "INSERT INTO glossary_aliases(subject_id, term_position, position, alias) VALUES (?, ?, ?, ?)",
                        (subject_id, position, child_position, alias),
                    )
            for child_position, item in enumerate(entry.get("avoid") or []):
                if isinstance(item, dict):
                    self.conn.execute(
                        "INSERT INTO glossary_avoid(subject_id, term_position, position, term, why) VALUES (?, ?, ?, ?, ?)",
                        (
                            subject_id, position, child_position,
                            item.get("term") or "", item.get("why") or "",
                        ),
                    )
            for child_position, source_id in enumerate(entry.get("source_ids") or []):
                if isinstance(source_id, str):
                    self.conn.execute(
                        "INSERT INTO glossary_sources(subject_id, term_position, position, source_id) VALUES (?, ?, ?, ?)",
                        (subject_id, position, child_position, source_id),
                    )
            for child_position, used in enumerate(entry.get("used_in") or []):
                if isinstance(used, str):
                    self.conn.execute(
                        "INSERT INTO glossary_used_in(subject_id, term_position, position, subtopic_id) VALUES (?, ?, ?, ?)",
                        (subject_id, position, child_position, used),
                    )


    # -- structured source registry -------------------------------------
    def _source_dict(self, row: sqlite3.Row) -> dict:
        return json.loads(row["data"])

    def list_sources(self) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM sources ORDER BY position, source_id"
        ).fetchall()
        return [self._source_dict(row) for row in rows]

    def get_source(self, source_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM sources WHERE source_id = ?", (source_id,)
        ).fetchone()
        return self._source_dict(row) if row is not None else None

    def save_source(self, record: dict, *, position: int | None = None) -> dict:
        timestamp = iso(now_utc())
        source_id = record.get("id")
        if not isinstance(source_id, str) or not source_id.strip():
            raise StoreError("source record is missing id")
        existing = self.conn.execute(
            "SELECT position, created_at FROM sources WHERE source_id = ?", (source_id,)
        ).fetchone()
        if existing is not None:
            if position is None:
                position = existing["position"]
            created_at = existing["created_at"]
        else:
            if position is None:
                row = self.conn.execute(
                    "SELECT COALESCE(MAX(position), -1) + 1 AS next FROM sources"
                ).fetchone()
                position = int(row["next"])
            created_at = timestamp
        self.conn.execute(
            "INSERT INTO sources(source_id, position, authority_type, evidence_quality, status, "
            "accessed_at, reviewed_at, review_by, implementation, license_name, legacy, data, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(source_id) DO UPDATE SET position=excluded.position, "
            "authority_type=excluded.authority_type, evidence_quality=excluded.evidence_quality, "
            "status=excluded.status, accessed_at=excluded.accessed_at, "
            "reviewed_at=excluded.reviewed_at, review_by=excluded.review_by, "
            "implementation=excluded.implementation, license_name=excluded.license_name, "
            "legacy=excluded.legacy, data=excluded.data, updated_at=excluded.updated_at",
            (
                source_id, int(position), str(record.get("authority_type") or ""),
                str(record.get("evidence_quality") or ""), str(record.get("status") or ""),
                str(record.get("accessed_at") or ""), record.get("reviewed_at"),
                record.get("review_by"), str(record.get("implementation") or ""),
                str((record.get("licence") or {}).get("name") or ""),
                1 if record.get("legacy") else 0, canonical_json(record),
                created_at, timestamp,
            ),
        )
        for table, column, values in (
            ("source_subjects", "subject_id", record.get("subjects") or []),
            ("source_apis", "api", record.get("apis") or []),
            ("source_topics", "topic", record.get("topics") or []),
            ("source_capabilities", "capability", record.get("capabilities") or []),
        ):
            self.conn.execute(f"DELETE FROM {table} WHERE source_id = ?", (source_id,))
            for index, value in enumerate(values):
                self.conn.execute(
                    f"INSERT INTO {table}(source_id, position, {column}) VALUES (?, ?, ?)",
                    (source_id, index, str(value)),
                )
        return json.loads(canonical_json(record))

    def delete_source(self, source_id: str) -> None:
        row = self.conn.execute(
            "SELECT 1 FROM sources WHERE source_id = ?", (source_id,)
        ).fetchone()
        if row is None:
            raise StoreError(f"unknown source {source_id}")
        self.conn.execute("DELETE FROM sources WHERE source_id = ?", (source_id,))

    # -- verification, quarantine, corrections, misconceptions --------
    def _content_item_dict(self, row: sqlite3.Row) -> dict:
        return {
            "content_id": row["content_id"],
            "content_type": row["content_type"],
            "target": row["target"],
            "session_id": row["session_id"],
            "path": row["path"],
            "status": row["status"],
            "legacy": bool(row["legacy"]),
            "sources": _loads(row["sources_json"], []),
            "review_identity": row["review_identity"],
            "review_reason": row["review_reason"],
            "reviewed_at": row["reviewed_at"],
            "quarantined_reason": row["quarantined_reason"],
            "stale_reason": row["stale_reason"],
            "stale_at": row["stale_at"],
            "stale_by_correction": row["stale_by_correction"],
            "pack_id": row["pack_id"],
            "pack_revision": row["pack_revision"],
            "pack_digest": row["pack_digest"],
            "data": _loads(row["data"], {}),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def save_content_item(self, item: dict) -> dict:
        timestamp = iso(now_utc())
        content_id = item.get("content_id")
        if not content_id:
            raise StoreError("content item is missing content_id")
        existing = self.conn.execute(
            "SELECT created_at FROM content_items WHERE content_id = ?", (content_id,)
        ).fetchone()
        created_at = existing["created_at"] if existing is not None else (item.get("created_at") or timestamp)
        updated_at = item.get("updated_at") or timestamp
        data = item.get("data") if isinstance(item.get("data"), dict) else {}
        sources = item.get("sources")
        if not isinstance(sources, list):
            sources = data.get("sources") or data.get("source_ids") or []
        binding = data.get("knowledge_pack") if isinstance(data.get("knowledge_pack"), dict) else {}
        pack_id = item.get("pack_id") or binding.get("pack_id")
        pack_revision = item.get("pack_revision")
        if pack_revision is None and binding.get("revision") is not None:
            pack_revision = int(binding["revision"])
        pack_digest = item.get("pack_digest") or binding.get("digest")
        self.conn.execute(
            "INSERT INTO content_items(content_id, content_type, target, session_id, path, status, legacy, "
            "sources_json, review_identity, review_reason, reviewed_at, quarantined_reason, stale_reason, "
            "stale_at, stale_by_correction, pack_id, pack_revision, pack_digest, data, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(content_id) DO UPDATE SET content_type=excluded.content_type, target=excluded.target, "
            "session_id=excluded.session_id, path=excluded.path, status=excluded.status, legacy=excluded.legacy, "
            "sources_json=excluded.sources_json, review_identity=excluded.review_identity, "
            "review_reason=excluded.review_reason, reviewed_at=excluded.reviewed_at, "
            "quarantined_reason=excluded.quarantined_reason, stale_reason=excluded.stale_reason, "
            "stale_at=excluded.stale_at, stale_by_correction=excluded.stale_by_correction, "
            "pack_id=excluded.pack_id, pack_revision=excluded.pack_revision, pack_digest=excluded.pack_digest, "
            "data=excluded.data, updated_at=excluded.updated_at",
            (
                content_id, str(item.get("content_type") or "note"), str(item.get("target") or ""),
                item.get("session_id"), item.get("path"), str(item.get("status") or "draft"),
                1 if item.get("legacy") else 0, canonical_json(list(sources)),
                item.get("review_identity"), item.get("review_reason"), item.get("reviewed_at"),
                item.get("quarantined_reason"), item.get("stale_reason"), item.get("stale_at"),
                item.get("stale_by_correction"), pack_id, pack_revision, pack_digest,
                canonical_json(data), created_at, updated_at,
            ),
        )
        return self.get_content_item(content_id)

    def get_content_item(self, content_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM content_items WHERE content_id = ?", (content_id,)
        ).fetchone()
        return self._content_item_dict(row) if row is not None else None

    def list_content_items(self, *, content_type: str | None = None, status: str | None = None,
                           session_id: str | None = None, target: str | None = None,
                           path: str | None = None) -> list[dict]:
        query = "SELECT * FROM content_items"
        clauses = []
        params: list = []
        for column, value in (
            ("content_type", content_type), ("status", status),
            ("session_id", session_id), ("target", target), ("path", path),
        ):
            if value is not None:
                clauses.append(f"{column} = ?")
                params.append(value)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY created_at, content_id"
        return [
            self._content_item_dict(row)
            for row in self.conn.execute(query, params).fetchall()
        ]

    def register_legacy_content(self, timestamp: str | None = None) -> int:
        return backfill_legacy_content_conn(self.conn, self.store.root, timestamp=timestamp)

    # -- reviewed knowledge packs ---------------------------------------
    def _knowledge_pack_row(self, row: sqlite3.Row) -> dict:
        record = json.loads(row["data"])
        record["pack_id"] = row["pack_id"]
        record["target"] = row["target"]
        record["active_revision"] = row["active_revision"]
        record["latest_revision"] = row["latest_revision"]
        record["status"] = row["status"]
        record["created_at"] = row["created_at"]
        record["updated_at"] = row["updated_at"]
        return record

    def list_knowledge_packs(self) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM knowledge_packs ORDER BY target, pack_id"
        ).fetchall()
        return [self._knowledge_pack_row(row) for row in rows]

    def get_knowledge_pack(self, pack_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM knowledge_packs WHERE pack_id = ?", (pack_id,)
        ).fetchone()
        return self._knowledge_pack_row(row) if row is not None else None

    def save_knowledge_pack(self, record: dict) -> dict:
        timestamp = iso(now_utc())
        pack_id = record.get("pack_id")
        target = record.get("target")
        if not isinstance(pack_id, str) or not pack_id.strip():
            raise StoreError("knowledge pack is missing pack_id")
        if not isinstance(target, str) or not target.strip():
            raise StoreError("knowledge pack is missing target")
        existing = self.conn.execute(
            "SELECT created_at FROM knowledge_packs WHERE pack_id = ?", (pack_id,)
        ).fetchone()
        record = json.loads(canonical_json(record))
        record["pack_id"] = pack_id
        record["target"] = target
        record["active_revision"] = record.get("active_revision")
        record["latest_revision"] = int(record.get("latest_revision") or 0)
        record["status"] = str(record.get("status") or "draft")
        record["created_at"] = existing["created_at"] if existing is not None else (
            record.get("created_at") or timestamp
        )
        record["updated_at"] = record.get("updated_at") or timestamp
        self.conn.execute(
            "INSERT INTO knowledge_packs(pack_id, target, active_revision, latest_revision, status, data, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(pack_id) DO UPDATE SET target=excluded.target, "
            "active_revision=excluded.active_revision, latest_revision=excluded.latest_revision, "
            "status=excluded.status, data=excluded.data, updated_at=excluded.updated_at",
            (
                pack_id, target, record["active_revision"], record["latest_revision"],
                record["status"], canonical_json(record), record["created_at"], record["updated_at"],
            ),
        )
        return record

    def _knowledge_pack_revision_row(self, row: sqlite3.Row) -> dict:
        record = json.loads(row["data"])
        record["pack_id"] = row["pack_id"]
        record["revision"] = int(row["revision"])
        record["revision_id"] = row["revision_id"]
        record["schema_version"] = int(row["schema_version"])
        record["target"] = row["target"]
        record["digest"] = row["digest"]
        record["content_digest"] = row["content_digest"]
        record["status"] = row["status"]
        record["author"] = row["author"]
        record["curriculum_fingerprint"] = row["curriculum_fingerprint"]
        record["valid_until"] = row["valid_until"]
        record["created_at"] = row["created_at"]
        record["reviewed_at"] = row["reviewed_at"]
        record["published_at"] = row["published_at"]
        record["superseded_at"] = row["superseded_at"]
        record["status_reason"] = row["status_reason"]
        record["stale_at"] = row["stale_at"]
        record["stale_reason"] = row["stale_reason"]
        record["stale_by_correction"] = row["stale_by_correction"]
        record["source_checksums"] = _loads(row["source_checksums_json"], {})
        return record

    def list_knowledge_pack_revisions(self, pack_id: str | None = None,
                                      status: str | None = None) -> list[dict]:
        query = "SELECT * FROM knowledge_pack_revisions"
        clauses = []
        params: list = []
        if pack_id is not None:
            clauses.append("pack_id = ?")
            params.append(pack_id)
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY pack_id, revision"
        return [
            self._knowledge_pack_revision_row(row)
            for row in self.conn.execute(query, params).fetchall()
        ]

    def get_knowledge_pack_revision(self, pack_id: str, revision: int) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM knowledge_pack_revisions WHERE pack_id = ? AND revision = ?",
            (pack_id, int(revision)),
        ).fetchone()
        return self._knowledge_pack_revision_row(row) if row is not None else None

    def save_knowledge_pack_revision(self, record: dict) -> dict:
        pack_id = record.get("pack_id")
        revision = record.get("revision")
        if not isinstance(pack_id, str) or not pack_id.strip():
            raise StoreError("knowledge pack revision is missing pack_id")
        if not isinstance(revision, int) or isinstance(revision, bool) or revision < 1:
            raise StoreError("knowledge pack revision must be a positive integer")
        record = json.loads(canonical_json(record))
        claims = record.get("claims") if isinstance(record.get("claims"), list) else []
        dependencies = record.get("dependencies") if isinstance(record.get("dependencies"), list) else []
        self.conn.execute(
            "INSERT INTO knowledge_pack_revisions(pack_id, revision, revision_id, schema_version, target, "
            "digest, content_digest, status, author, curriculum_fingerprint, valid_until, created_at, "
            "reviewed_at, published_at, superseded_at, status_reason, stale_at, stale_reason, "
            "stale_by_correction, source_checksums_json, data) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(pack_id, revision) DO UPDATE SET revision_id=excluded.revision_id, "
            "schema_version=excluded.schema_version, target=excluded.target, digest=excluded.digest, "
            "content_digest=excluded.content_digest, status=excluded.status, author=excluded.author, "
            "curriculum_fingerprint=excluded.curriculum_fingerprint, valid_until=excluded.valid_until, "
            "reviewed_at=excluded.reviewed_at, published_at=excluded.published_at, "
            "superseded_at=excluded.superseded_at, status_reason=excluded.status_reason, "
            "stale_at=excluded.stale_at, stale_reason=excluded.stale_reason, "
            "stale_by_correction=excluded.stale_by_correction, "
            "source_checksums_json=excluded.source_checksums_json, data=excluded.data",
            (
                pack_id, revision, record.get("revision_id") or f"kpr-{pack_id}-r{revision}",
                int(record.get("schema_version") or 1), str(record.get("target") or pack_id),
                str(record.get("digest") or ""), str(record.get("content_digest") or ""),
                str(record.get("status") or "draft"), str(record.get("author") or ""),
                str(record.get("curriculum_fingerprint") or ""), record.get("valid_until"),
                record.get("created_at") or iso(now_utc()), record.get("reviewed_at"),
                record.get("published_at"), record.get("superseded_at"), record.get("status_reason"),
                record.get("stale_at"), record.get("stale_reason"), record.get("stale_by_correction"),
                canonical_json(record.get("source_checksums") or {}), canonical_json(record),
            ),
        )
        self.conn.execute(
            "DELETE FROM knowledge_pack_claims WHERE pack_id = ? AND revision = ?",
            (pack_id, revision),
        )
        for position, claim in enumerate(claims):
            if not isinstance(claim, dict):
                continue
            self.conn.execute(
                "INSERT INTO knowledge_pack_claims(pack_id, revision, claim_id, position, claim_type, "
                "statement, scope_json, source_ids_json, locators_json, data) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    pack_id, revision, str(claim.get("claim_id") or ""), position,
                    str(claim.get("claim_type") or ""), str(claim.get("statement") or ""),
                    canonical_json(claim.get("scope") or {}),
                    canonical_json(claim.get("source_ids") or []),
                    canonical_json(claim.get("locators") or []),
                    canonical_json(claim),
                ),
            )
        self.conn.execute(
            "DELETE FROM knowledge_pack_dependencies WHERE pack_id = ? AND revision = ?",
            (pack_id, revision),
        )
        for position, dependency in enumerate(dependencies):
            if not isinstance(dependency, dict):
                continue
            self.conn.execute(
                "INSERT INTO knowledge_pack_dependencies(pack_id, revision, position, relation, target, "
                "dep_pack_id, dep_revision, dep_digest, data) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    pack_id, revision, position, str(dependency.get("relation") or "related"),
                    str(dependency.get("target") or ""),
                    str(dependency.get("pack_id") or dependency.get("target") or ""),
                    dependency.get("revision"), dependency.get("digest"),
                    canonical_json(dependency),
                ),
            )
        return self.get_knowledge_pack_revision(pack_id, revision)

    def list_knowledge_pack_reviews(self, pack_id: str | None = None,
                                    revision: int | None = None) -> list[dict]:
        query = "SELECT * FROM knowledge_pack_reviews"
        clauses = []
        params: list = []
        if pack_id is not None:
            clauses.append("pack_id = ?")
            params.append(pack_id)
        if revision is not None:
            clauses.append("revision = ?")
            params.append(int(revision))
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY pack_id, revision, created_at, rowid"
        results = []
        for row in self.conn.execute(query, params).fetchall():
            record = json.loads(row["data"])
            record.update({
                "review_id": row["review_id"],
                "pack_id": row["pack_id"],
                "revision": int(row["revision"]),
                "content_digest": row["content_digest"],
                "reviewer_identity": row["reviewer_identity"],
                "reviewer_kind": row["reviewer_kind"],
                "fresh_context": bool(row["fresh_context"]),
                "decision": row["decision"],
                "reviewed_at": row["reviewed_at"],
                "findings": _loads(row["findings_json"], []),
                "created_at": row["created_at"],
            })
            results.append(record)
        return results

    def get_knowledge_pack_review(self, review_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM knowledge_pack_reviews WHERE review_id = ?", (review_id,)
        ).fetchone()
        if row is None:
            return None
        record = json.loads(row["data"])
        record.update({
            "review_id": row["review_id"],
            "pack_id": row["pack_id"],
            "revision": int(row["revision"]),
            "content_digest": row["content_digest"],
            "reviewer_identity": row["reviewer_identity"],
            "reviewer_kind": row["reviewer_kind"],
            "fresh_context": bool(row["fresh_context"]),
            "decision": row["decision"],
            "reviewed_at": row["reviewed_at"],
            "findings": _loads(row["findings_json"], []),
            "created_at": row["created_at"],
        })
        return record

    def save_knowledge_pack_review(self, record: dict) -> dict:
        review_id = record.get("review_id")
        if not isinstance(review_id, str) or not review_id.strip():
            raise StoreError("knowledge pack review is missing review_id")
        record = json.loads(canonical_json(record))
        self.conn.execute(
            "INSERT INTO knowledge_pack_reviews(review_id, pack_id, revision, content_digest, "
            "reviewer_identity, reviewer_kind, fresh_context, decision, reviewed_at, findings_json, "
            "data, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(review_id) DO UPDATE SET content_digest=excluded.content_digest, "
            "reviewer_identity=excluded.reviewer_identity, reviewer_kind=excluded.reviewer_kind, "
            "fresh_context=excluded.fresh_context, decision=excluded.decision, "
            "reviewed_at=excluded.reviewed_at, findings_json=excluded.findings_json, data=excluded.data",
            (
                review_id, str(record.get("pack_id") or ""), int(record.get("revision") or 0),
                str(record.get("content_digest") or ""), str(record.get("reviewer_identity") or ""),
                str(record.get("reviewer_kind") or "fresh_read_only_agent"),
                1 if record.get("fresh_context") else 0, str(record.get("decision") or ""),
                str(record.get("reviewed_at") or ""), canonical_json(record.get("findings") or []),
                canonical_json(record), record.get("created_at") or iso(now_utc()),
            ),
        )
        return self.get_knowledge_pack_review(review_id)

    def save_verification_run(self, record: dict) -> dict:
        verification_id = record.get("verification_id")
        if not verification_id:
            raise StoreError("verification run is missing verification_id")
        self.conn.execute(
            "INSERT INTO verification_runs(verification_id, session_id, created_at, status, verified, "
            "automated_passed, automated_checks_json, reviewer_identity, reviewer_kind, reviewer_decision, "
            "reviewer_meta_json, review_received_at, open_high, open_medium, open_low, open_info, override, "
            "override_reason, override_maintainer, override_at, subject_fingerprint, data) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                verification_id, record.get("session_id"), record.get("created_at"),
                record.get("status"), 1 if record.get("verified") else 0,
                1 if record.get("automated_passed") else 0,
                canonical_json(record.get("automated_checks") or []),
                record.get("reviewer_identity"), record.get("reviewer_kind"),
                record.get("reviewer_decision"),
                canonical_json(record.get("reviewer_meta") or {}),
                record.get("review_received_at"),
                int((record.get("open_findings") or {}).get("high", 0) or 0),
                int((record.get("open_findings") or {}).get("medium", 0) or 0),
                int((record.get("open_findings") or {}).get("low", 0) or 0),
                int((record.get("open_findings") or {}).get("info", 0) or 0),
                1 if record.get("override") else 0,
                record.get("override_reason"), record.get("override_maintainer"),
                record.get("override_at"), record.get("subject_fingerprint"),
                canonical_json(record),
            ),
        )
        return record

    def _verification_dict(self, row: sqlite3.Row) -> dict:
        try:
            return json.loads(row["data"])
        except (TypeError, json.JSONDecodeError):
            return {
                "verification_id": row["verification_id"],
                "session_id": row["session_id"],
                "created_at": row["created_at"],
                "status": row["status"],
                "verified": bool(row["verified"]),
                "automated_passed": bool(row["automated_passed"]),
                "automated_checks": _loads(row["automated_checks_json"], []),
                "reviewer_identity": row["reviewer_identity"],
                "reviewer_kind": row["reviewer_kind"],
                "reviewer_decision": row["reviewer_decision"],
                "review_received_at": row["review_received_at"],
                "subject_fingerprint": row["subject_fingerprint"],
            }

    def get_verification_run(self, verification_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM verification_runs WHERE verification_id = ?", (verification_id,)
        ).fetchone()
        return self._verification_dict(row) if row is not None else None

    def list_verification_runs(self, session_id: str | None = None) -> list[dict]:
        query = "SELECT * FROM verification_runs"
        params: tuple = ()
        if session_id is not None:
            query += " WHERE session_id = ?"
            params = (session_id,)
        query += " ORDER BY rowid"
        return [
            self._verification_dict(row)
            for row in self.conn.execute(query, params).fetchall()
        ]

    def latest_verification_run(self, session_id: str) -> dict | None:
        rows = self.list_verification_runs(session_id)
        return rows[-1] if rows else None

    def _finding_dict(self, row: sqlite3.Row) -> dict:
        return {
            "finding_id": row["finding_id"],
            "session_id": row["session_id"],
            "verification_id": row["verification_id"],
            "severity": row["severity"],
            "status": row["status"],
            "summary": row["summary"],
            "detail": row["detail"],
            "affected_artifacts": _loads(row["affected_artifacts_json"], []),
            "reviewer": row["reviewer_identity"],
            "resolution": row["resolution"],
            "resolved_at": row["resolved_at"],
            "resolved_by": row["resolved_by"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def save_finding(self, finding: dict) -> dict:
        finding_id = finding.get("finding_id")
        if not finding_id:
            raise StoreError("finding is missing finding_id")
        self.conn.execute(
            "INSERT INTO verification_findings(finding_id, session_id, verification_id, severity, status, "
            "summary, detail, affected_artifacts_json, reviewer_identity, resolution, resolved_at, "
            "resolved_by, created_at, updated_at, data) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(finding_id) DO UPDATE SET verification_id=excluded.verification_id, "
            "severity=excluded.severity, status=excluded.status, summary=excluded.summary, "
            "detail=excluded.detail, affected_artifacts_json=excluded.affected_artifacts_json, "
            "reviewer_identity=excluded.reviewer_identity, resolution=excluded.resolution, "
            "resolved_at=excluded.resolved_at, resolved_by=excluded.resolved_by, "
            "updated_at=excluded.updated_at, data=excluded.data",
            (
                finding_id, finding.get("session_id"), finding.get("verification_id"),
                finding.get("severity"), finding.get("status"), finding.get("summary") or "",
                finding.get("detail") or "", canonical_json(finding.get("affected_artifacts") or []),
                finding.get("reviewer") or "", finding.get("resolution"), finding.get("resolved_at"),
                finding.get("resolved_by"), finding.get("created_at"), finding.get("updated_at"),
                canonical_json(finding),
            ),
        )
        return self.get_finding(finding_id)

    def get_finding(self, finding_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM verification_findings WHERE finding_id = ?", (finding_id,)
        ).fetchone()
        return self._finding_dict(row) if row is not None else None

    def list_findings(self, *, session_id: str | None = None, status: str | None = None,
                      severity: str | None = None) -> list[dict]:
        query = "SELECT * FROM verification_findings"
        clauses = []
        params: list = []
        for column, value in (("session_id", session_id), ("status", status), ("severity", severity)):
            if value is not None:
                clauses.append(f"{column} = ?")
                params.append(value)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY created_at, finding_id"
        return [self._finding_dict(row) for row in self.conn.execute(query, params).fetchall()]

    def save_correction(self, record: dict) -> dict:
        correction_id = record.get("correction_id")
        if not correction_id:
            raise StoreError("correction is missing correction_id")
        self.conn.execute(
            "INSERT INTO corrections(correction_id, created_at, actor, reason, scope_json, "
            "affected_targets_json, affected_content_json, affected_assessments_json, "
            "affected_sessions_json, before_json, summary_json, data) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                correction_id, record.get("created_at"), record.get("actor") or "maintainer",
                record.get("reason") or "", canonical_json(record.get("scope") or {}),
                canonical_json(record.get("affected_targets") or []),
                canonical_json(record.get("affected_content") or []),
                canonical_json(record.get("affected_assessments") or []),
                canonical_json(record.get("affected_sessions") or []),
                canonical_json(record.get("before") or {}),
                canonical_json(record.get("summary") or {}), canonical_json(record),
            ),
        )
        return record

    def list_corrections(self) -> list[dict]:
        return [
            json.loads(row["data"])
            for row in self.conn.execute("SELECT data FROM corrections ORDER BY rowid").fetchall()
        ]

    def get_correction(self, correction_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT data FROM corrections WHERE correction_id = ?", (correction_id,)
        ).fetchone()
        return json.loads(row["data"]) if row is not None else None

    def save_misconception(self, record: dict) -> dict:
        misconception_id = record.get("misconception_id")
        if not misconception_id:
            raise StoreError("misconception is missing misconception_id")
        self.conn.execute(
            "INSERT INTO misconceptions(misconception_id, target, session_id, text, status, remediation, "
            "review_within_days, review_due_at, resolved_at, resolution, created_at, updated_at, data) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(misconception_id) DO UPDATE SET target=excluded.target, session_id=excluded.session_id, "
            "text=excluded.text, status=excluded.status, remediation=excluded.remediation, "
            "review_within_days=excluded.review_within_days, review_due_at=excluded.review_due_at, "
            "resolved_at=excluded.resolved_at, resolution=excluded.resolution, updated_at=excluded.updated_at, "
            "data=excluded.data",
            (
                misconception_id, record.get("target"), record.get("session_id"), record.get("text") or "",
                record.get("status") or "open", record.get("remediation"),
                record.get("review_within_days"), record.get("review_due_at"),
                record.get("resolved_at"), record.get("resolution"),
                record.get("created_at"), record.get("updated_at"), canonical_json(record),
            ),
        )
        return self.get_misconception(misconception_id)

    def _misconception_dict(self, row: sqlite3.Row) -> dict:
        return json.loads(row["data"])

    def get_misconception(self, misconception_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM misconceptions WHERE misconception_id = ?", (misconception_id,)
        ).fetchone()
        return self._misconception_dict(row) if row is not None else None

    def list_misconceptions(self, *, status: str | None = None, session_id: str | None = None,
                            target: str | None = None) -> list[dict]:
        query = "SELECT * FROM misconceptions"
        clauses = []
        params: list = []
        for column, value in (("status", status), ("session_id", session_id), ("target", target)):
            if value is not None:
                clauses.append(f"{column} = ?")
                params.append(value)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY created_at, misconception_id"
        return [self._misconception_dict(row) for row in self.conn.execute(query, params).fetchall()]

    # -- glossary terminology reconciliation audit -----------------------
    def _glossary_reconciliation_dict(self, row: sqlite3.Row) -> dict:
        return json.loads(row["data"])

    def save_glossary_reconciliation(self, record: dict) -> dict:
        record = json.loads(canonical_json(record))
        reconciliation_id = record.get("reconciliation_id")
        if not isinstance(reconciliation_id, str) or not reconciliation_id.strip():
            raise StoreError("glossary reconciliation is missing reconciliation_id")
        self.conn.execute(
            "INSERT INTO glossary_reconciliations(reconciliation_id, created_at, trigger, actor, reason, "
            "schema_version, applied, archived_cards, created_cards, cleared_links, updated_terms, "
            "changes_count, data) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(reconciliation_id) DO UPDATE SET created_at=excluded.created_at, "
            "trigger=excluded.trigger, actor=excluded.actor, reason=excluded.reason, "
            "schema_version=excluded.schema_version, applied=excluded.applied, "
            "archived_cards=excluded.archived_cards, created_cards=excluded.created_cards, "
            "cleared_links=excluded.cleared_links, updated_terms=excluded.updated_terms, "
            "changes_count=excluded.changes_count, data=excluded.data",
            (
                reconciliation_id, str(record.get("created_at") or ""),
                str(record.get("trigger") or "cli"), str(record.get("actor") or "maintainer"),
                str(record.get("reason") or ""), int(record.get("schema_version") or 1),
                1 if record.get("applied", True) else 0,
                int(record.get("archived_cards", 0) or 0),
                int(record.get("created_cards", 0) or 0),
                int(record.get("cleared_links", 0) or 0),
                int(record.get("updated_terms", 0) or 0),
                int(record.get("changes_count", 0) or 0),
                canonical_json(record),
            ),
        )
        return self.get_glossary_reconciliation(reconciliation_id)

    def get_glossary_reconciliation(self, reconciliation_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT data FROM glossary_reconciliations WHERE reconciliation_id = ?",
            (reconciliation_id,),
        ).fetchone()
        return self._glossary_reconciliation_dict(row) if row is not None else None

    def list_glossary_reconciliations(self, limit: int | None = None) -> list[dict]:
        query = "SELECT data FROM glossary_reconciliations ORDER BY created_at, reconciliation_id"
        params: tuple = ()
        if limit is not None:
            query = (
                "SELECT data FROM (SELECT created_at, reconciliation_id, data FROM glossary_reconciliations "
                "ORDER BY created_at DESC, reconciliation_id DESC LIMIT ?) ORDER BY created_at, reconciliation_id"
            )
            params = (int(limit),)
        return [json.loads(row["data"]) for row in self.conn.execute(query, params).fetchall()]

    # -- project-health backfill audit ----------------------------------
    def save_health_backfill(self, record: dict) -> dict:
        run_id = record.get("run_id")
        if not run_id:
            raise StoreError("health backfill record is missing run_id")
        self.conn.execute(
            "INSERT INTO health_backfill_runs(run_id, created_at, trigger, actor, reason, schema_version, "
            "applied, events_created, events_existing, details_json, data) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(run_id) DO UPDATE SET created_at=excluded.created_at, trigger=excluded.trigger, "
            "actor=excluded.actor, reason=excluded.reason, schema_version=excluded.schema_version, "
            "applied=excluded.applied, events_created=excluded.events_created, "
            "events_existing=excluded.events_existing, details_json=excluded.details_json, data=excluded.data",
            (
                run_id, str(record.get("created_at") or ""), str(record.get("trigger") or "cli"),
                str(record.get("actor") or "maintainer"), str(record.get("reason") or ""),
                int(record.get("schema_version") or 1), 1 if record.get("applied") else 0,
                int(record.get("events_created", 0) or 0),
                int(record.get("events_existing", 0) or 0),
                canonical_json({
                    "by_type": record.get("by_type") or {},
                    "skipped_existing": record.get("skipped_existing") or {},
                    "event_ids": record.get("event_ids") or [],
                }),
                canonical_json(record),
            ),
        )
        return self.get_health_backfill(run_id)

    def get_health_backfill(self, run_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT data FROM health_backfill_runs WHERE run_id = ?", (run_id,)
        ).fetchone()
        return json.loads(row["data"]) if row is not None else None

    def list_health_backfills(self, limit: int | None = None) -> list[dict]:
        query = "SELECT data FROM health_backfill_runs ORDER BY created_at, run_id"
        params: tuple = ()
        if limit is not None:
            query = (
                "SELECT data FROM (SELECT created_at, run_id, data FROM health_backfill_runs "
                "ORDER BY created_at DESC, run_id DESC LIMIT ?) ORDER BY created_at, run_id"
            )
            params = (int(limit),)
        return [json.loads(row["data"]) for row in self.conn.execute(query, params).fetchall()]


class Transaction(Repository):
    """Repository bound to an open immediate transaction."""

    def __init__(self, conn: sqlite3.Connection, store: "StudyStore", *, transaction_id: str,
                 kind: str, idempotency_key: str | None = None, metadata: dict | None = None):
        super().__init__(conn, store)
        self.transaction_id = transaction_id
        self.kind = kind
        self.idempotency_key = idempotency_key
        self.metadata = metadata or {}
        self.event_ids: list[str] = []
        self.state_version: int | None = None
        self.commit_result: dict | None = None

    def append_event(self, event: dict) -> dict:
        existing = self.get_event(event.get("event_id")) if event.get("event_id") else None
        if existing is not None:
            if existing["event_id"] not in self.event_ids:
                self.event_ids.append(existing["event_id"])
            return existing
        inserted = self.insert_event(event, transaction_id=self.transaction_id)
        if inserted["event_id"] not in self.event_ids:
            self.event_ids.append(inserted["event_id"])
        return inserted


@dataclass
class TransactionContext:
    """Public handle returned by :meth:`StudyStore.transaction`."""

    store: "StudyStore"
    conn: sqlite3.Connection
    tx: Transaction
    _repository: Repository | None = None

    @property
    def transaction_id(self) -> str:
        return self.tx.transaction_id

    @property
    def event_ids(self) -> list[str]:
        return self.tx.event_ids

    @property
    def state_version(self) -> int | None:
        return self.tx.state_version

    @property
    def commit_result(self) -> dict | None:
        return self.tx.commit_result

    def __getattr__(self, name):
        return getattr(self.tx, name)


class StudyStore:
    """Repository and transaction gateway for ``state/study.db``."""

    def __init__(self, root: Path, *, initialize: bool = True, db_path: Path | None = None,
                 busy_timeout_ms: int = 30000, backfill_sources: bool = True):
        self.root = Path(root)
        self.db_path = Path(db_path) if db_path is not None else self.root / DEFAULT_DB_RELATIVE
        self.busy_timeout_ms = busy_timeout_ms
        self.last_commit: dict | None = None
        self.applied_migrations: list[int] = []
        self.glossary_reconcile_applied = False
        self.glossary_reconcile_report: dict | None = None
        if initialize:
            if not self.db_path.exists():
                from .migration import bootstrap_database
                bootstrap_report = bootstrap_database(self.root, db_path=self.db_path)
                if bootstrap_report.get("glossary_reconciliation", {}).get("applied"):
                    self.glossary_reconcile_applied = True
                    self.glossary_reconcile_report = bootstrap_report["glossary_reconciliation"]
            self.apply_migrations(backfill_sources=backfill_sources)

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=self.busy_timeout_ms / 1000.0)
        conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA busy_timeout = {int(self.busy_timeout_ms)}")
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _close(self, conn: sqlite3.Connection) -> None:
        conn.close()

    def checkpoint(self) -> None:
        conn = self._connect()
        try:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.DatabaseError:
            pass
        finally:
            conn.close()

    @contextmanager
    def _read_connection(self):
        conn = self._connect()
        try:
            yield Repository(conn, self)
        finally:
            self._close(conn)

    def _existing_migrations(self, conn: sqlite3.Connection) -> set[int]:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"
        ).fetchone()
        if row is None:
            return set()
        return {
            row["version"]
            for row in conn.execute("SELECT version FROM schema_migrations").fetchall()
        }

    def apply_migrations(self, *, backfill_sources: bool = True) -> list[int]:
        latest_known = max(version for version, _, _ in SCHEMA_MIGRATIONS)
        conn = self._connect()
        applied: list[int] = []
        reconcile_report: dict | None = None
        try:
            existing = self._existing_migrations(conn)
            if existing and max(existing) > latest_known:
                raise StoreError(
                    f"database schema version {max(existing)} is newer than supported {latest_known}"
                )
            if all(version in existing for version, _, _ in SCHEMA_MIGRATIONS) and existing:
                return []
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                "version INTEGER PRIMARY KEY, name TEXT NOT NULL, checksum TEXT NOT NULL, applied_at TEXT NOT NULL)"
            )
            existing = {
                row["version"]
                for row in conn.execute("SELECT version FROM schema_migrations").fetchall()
            }
            for version, name, sql in SCHEMA_MIGRATIONS:
                if version in existing:
                    continue
                for statement in (part.strip() for part in sql.split(";")):
                    if statement:
                        conn.execute(statement)
                conn.execute(
                    "INSERT INTO schema_migrations(version, name, checksum, applied_at) VALUES (?, ?, ?, ?)",
                    (version, name, hashlib.sha256(sql.encode("utf-8")).hexdigest(), iso(now_utc())),
                )
                applied.append(version)
                if version == 5:
                    backfill_legacy_content_conn(conn, self.root)
                if version == 6 and backfill_sources:
                    from .sources import backfill_sources_conn
                    backfill_sources_conn(conn, self.root)
                if version == 7 and backfill_sources:
                    from .knowledge_packs import backfill_knowledge_packs_conn
                    backfill_knowledge_packs_conn(conn, self.root)
                if version == 8:
                    # Schema-v8 automatic, idempotent terminology reconciliation:
                    # legacy recognise terms/cards are repaired inside the same
                    # migration transaction and audited in glossary_reconciliations.
                    from .glossary import reconcile_glossary_repository
                    repository = Repository(conn, self)
                    reconcile_report = reconcile_glossary_repository(
                        repository,
                        actor="schema_migration",
                        reason="automatic schema v8 glossary terminology reconciliation",
                        trigger="schema_migration",
                    )
                if version == 9:
                    # Schema-v9 project-health backfill: append missing canonical
                    # health events for historical corrections/verifications/content
                    # quarantine/previews/failed artifact checks in this migration
                    # transaction, with an auditable health_backfill_runs record.
                    from .health import apply_health_backfill
                    repository = Repository(conn, self)
                    apply_health_backfill(
                        repository,
                        trigger="schema_migration",
                        actor="schema_migration",
                        reason="automatic schema v9 project-health event backfill",
                        record_audit=True,
                        audit_even_if_empty=True,
                    )
            now = iso(now_utc())
            conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('state_version', '0')")
            conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('created_at', ?)", (now,))
            conn.execute(
                "INSERT INTO meta(key, value) VALUES ('updated_at', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (now,),
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            self._close(conn)
        self.applied_migrations = list(applied)
        if reconcile_report and reconcile_report.get("applied"):
            self.glossary_reconcile_applied = True
            self.glossary_reconcile_report = reconcile_report
            root_db = (self.root / DEFAULT_DB_RELATIVE).resolve()
            if self.db_path.resolve() == root_db:
                from .exports import export_store
                export_store(self, root=self.root, scopes=("cards", "glossaries", "activity"))
        return applied

    def schema_version(self) -> int:
        with self._read_connection() as repo:
            row = repo.conn.execute("SELECT MAX(version) AS version FROM schema_migrations").fetchone()
            return int(row["version"] or 0)

    def state_version(self) -> int:
        with self._read_connection() as repo:
            return repo.get_state_version()

    # -- reads ----------------------------------------------------------
    def get_meta(self, key: str, default: str | None = None):
        with self._read_connection() as repo:
            return repo.get_meta(key, default)

    def get_document(self, name: str):
        with self._read_connection() as repo:
            return repo.get_document(name)

    def get_document_record(self, name: str):
        with self._read_connection() as repo:
            return repo.get_document_record(name)

    def get_progress(self) -> dict:
        with self._read_connection() as repo:
            return repo.get_progress()

    def get_cards(self) -> dict:
        with self._read_connection() as repo:
            return repo.get_cards()

    def get_state_snapshot(self) -> dict:
        """Read config documents, progress, and cards from one consistent snapshot."""
        with self._read_connection() as repo:
            repo.conn.execute("BEGIN")
            try:
                documents = {
                    name: repo.get_document(name)
                    for name in ("curriculum", "policy")
                }
                progress = repo.get_progress()
                cards = repo.get_cards()
            finally:
                repo.conn.rollback()
        return {"documents": documents, "progress": progress, "cards": cards}

    def list_sessions(self) -> list[dict]:
        with self._read_connection() as repo:
            return repo.list_sessions()

    def get_session(self, session_id: str) -> dict | None:
        with self._read_connection() as repo:
            return repo.get_session(session_id)

    def get_current_session_pointer(self) -> dict:
        with self._read_connection() as repo:
            return repo.get_current_session_pointer()

    def list_events(self) -> list[dict]:
        with self._read_connection() as repo:
            return repo.list_events()

    def get_event(self, event_id: str) -> dict | None:
        with self._read_connection() as repo:
            return repo.get_event(event_id)

    def get_session_events(self, session_id: str) -> list[dict]:
        with self._read_connection() as repo:
            return repo.get_session_events(session_id)

    def list_glossary_subjects(self) -> list[str]:
        with self._read_connection() as repo:
            return repo.list_glossary_subjects()

    def get_glossary(self, subject_id: str) -> dict | None:
        with self._read_connection() as repo:
            return repo.get_glossary(subject_id)

    def get_preflight(self, preflight_id: str) -> dict | None:
        with self._read_connection() as repo:
            return repo.get_preflight(preflight_id)

    def get_current_preflight(self, target: str) -> dict | None:
        with self._read_connection() as repo:
            return repo.get_current_preflight(target)

    def list_preflights(self, target: str | None = None, current_only: bool = False) -> list[dict]:
        with self._read_connection() as repo:
            return repo.list_preflights(target=target, current_only=current_only)

    def get_assessment_evidence(self, subtopic_id: str | None = None) -> list[dict]:
        with self._read_connection() as repo:
            return repo.get_assessment_evidence(subtopic_id)

    def list_assessment_recomputations(self, limit: int | None = None) -> list[dict]:
        with self._read_connection() as repo:
            return repo.list_assessment_recomputations(limit)

    def get_assessment_recomputation(self, run_id: str) -> dict | None:
        with self._read_connection() as repo:
            return repo.get_assessment_recomputation(run_id)

    def get_content_item(self, content_id: str) -> dict | None:
        with self._read_connection() as repo:
            return repo.get_content_item(content_id)

    def list_content_items(self, **filters) -> list[dict]:
        with self._read_connection() as repo:
            return repo.list_content_items(**filters)

    def get_verification_run(self, verification_id: str) -> dict | None:
        with self._read_connection() as repo:
            return repo.get_verification_run(verification_id)

    def list_verification_runs(self, session_id: str | None = None) -> list[dict]:
        with self._read_connection() as repo:
            return repo.list_verification_runs(session_id)

    def latest_verification_run(self, session_id: str) -> dict | None:
        with self._read_connection() as repo:
            return repo.latest_verification_run(session_id)

    def list_findings(self, **filters) -> list[dict]:
        with self._read_connection() as repo:
            return repo.list_findings(**filters)

    def list_corrections(self) -> list[dict]:
        with self._read_connection() as repo:
            return repo.list_corrections()

    def get_correction(self, correction_id: str) -> dict | None:
        with self._read_connection() as repo:
            return repo.get_correction(correction_id)

    def list_misconceptions(self, **filters) -> list[dict]:
        with self._read_connection() as repo:
            return repo.list_misconceptions(**filters)

    def get_misconception(self, misconception_id: str) -> dict | None:
        with self._read_connection() as repo:
            return repo.get_misconception(misconception_id)

    def get_glossary_reconciliation(self, reconciliation_id: str) -> dict | None:
        with self._read_connection() as repo:
            return repo.get_glossary_reconciliation(reconciliation_id)

    def list_glossary_reconciliations(self, limit: int | None = None) -> list[dict]:
        with self._read_connection() as repo:
            return repo.list_glossary_reconciliations(limit=limit)

    def get_health_backfill(self, run_id: str) -> dict | None:
        with self._read_connection() as repo:
            return repo.get_health_backfill(run_id)

    def list_health_backfills(self, limit: int | None = None) -> list[dict]:
        with self._read_connection() as repo:
            return repo.list_health_backfills(limit=limit)

    def list_sources(self) -> list[dict]:
        with self._read_connection() as repo:
            return repo.list_sources()

    def list_knowledge_packs(self) -> list[dict]:
        with self._read_connection() as repo:
            return repo.list_knowledge_packs()

    def get_knowledge_pack(self, pack_id: str) -> dict | None:
        with self._read_connection() as repo:
            return repo.get_knowledge_pack(pack_id)

    def list_knowledge_pack_revisions(self, pack_id: str | None = None,
                                      status: str | None = None) -> list[dict]:
        with self._read_connection() as repo:
            return repo.list_knowledge_pack_revisions(pack_id=pack_id, status=status)

    def get_knowledge_pack_revision(self, pack_id: str, revision: int) -> dict | None:
        with self._read_connection() as repo:
            return repo.get_knowledge_pack_revision(pack_id, revision)

    def list_knowledge_pack_reviews(self, pack_id: str | None = None,
                                    revision: int | None = None) -> list[dict]:
        with self._read_connection() as repo:
            return repo.list_knowledge_pack_reviews(pack_id=pack_id, revision=revision)

    def get_knowledge_pack_review(self, review_id: str) -> dict | None:
        with self._read_connection() as repo:
            return repo.get_knowledge_pack_review(review_id)

    def get_source(self, source_id: str) -> dict | None:
        with self._read_connection() as repo:
            return repo.get_source(source_id)

    def save_source(self, record: dict, *, position: int | None = None) -> dict:
        commit = self.execute_transaction(
            "save_source", lambda tx: tx.save_source(record, position=position)
        )
        return commit["result"]

    def delete_source(self, source_id: str) -> dict:
        def callback(tx):
            tx.delete_source(source_id)
            return {"deleted": source_id}
        return self.execute_transaction("delete_source", callback)["result"]

    def get_transaction(self, transaction_id: str) -> dict | None:
        with self._read_connection() as repo:
            row = repo.conn.execute(
                "SELECT * FROM transactions WHERE transaction_id = ?", (transaction_id,)
            ).fetchone()
        if row is None:
            return None
        return {
            "transaction_id": row["transaction_id"],
            "idempotency_key": row["idempotency_key"],
            "kind": row["kind"],
            "state_version": row["state_version"],
            "created_at": row["created_at"],
            "event_ids": json.loads(row["event_ids"]),
            "result": _loads(row["result_json"], None),
            "metadata": _loads(row["metadata"], {}),
        }

    def list_transactions(self, limit: int = 100) -> list[dict]:
        with self._read_connection() as repo:
            rows = repo.conn.execute(
                "SELECT * FROM transactions ORDER BY state_version DESC LIMIT ?", (limit,)
            ).fetchall()
            return [
                {
                    "transaction_id": row["transaction_id"],
                    "idempotency_key": row["idempotency_key"],
                    "kind": row["kind"],
                    "state_version": row["state_version"],
                    "created_at": row["created_at"],
                    "event_ids": json.loads(row["event_ids"]),
                    "result": _loads(row["result_json"], None),
                    "metadata": _loads(row["metadata"], {}),
                }
                for row in rows
            ]

    # -- direct repository writes (single transaction each) -------------
    def save_document(self, name: str, data, **kwargs) -> dict:
        result = {}
        def callback(tx):
            result["document"] = tx.save_document(name, data, **kwargs)
            return result["document"]
        commit = self.execute_transaction("save_document", callback)
        return commit["result"]

    def save_progress(self, progress: dict) -> dict:
        commit = self.execute_transaction("save_progress", lambda tx: tx.save_progress(progress))
        return commit

    def save_cards(self, cards: dict) -> dict:
        commit = self.execute_transaction("save_cards", lambda tx: tx.save_cards(cards))
        return commit

    def save_session(self, session: dict) -> dict:
        commit = self.execute_transaction("save_session", lambda tx: tx.save_session(session))
        return commit

    def save_glossary(self, subject_id: str, data: dict) -> dict:
        commit = self.execute_transaction(
            "save_glossary", lambda tx: tx.save_glossary(subject_id, data)
        )
        return commit

    def save_preflight(self, record: dict) -> dict:
        commit = self.execute_transaction("save_preflight", lambda tx: tx.save_preflight(record))
        return commit

    def save_assessment_evidence(self, subtopic_id: str, records: list[dict]) -> dict:
        def callback(tx):
            tx.save_assessment_evidence(subtopic_id, records)
            return {"subtopic_id": subtopic_id, "records": len(records)}
        return self.execute_transaction("save_assessment_evidence", callback)

    def save_assessment_recomputation(self, record: dict) -> dict:
        commit = self.execute_transaction(
            "save_assessment_recomputation", lambda tx: tx.save_assessment_recomputation(record)
        )
        return commit

    def set_current_session(self, session: dict | None) -> dict:
        commit = self.execute_transaction("set_current_session", lambda tx: tx.set_current_session(session))
        return commit

    def append_event(self, event: dict) -> dict:
        commit = self.execute_transaction("append_event", lambda tx: tx.append_event(event))
        return commit

    # -- transactions ---------------------------------------------------
    def _new_transaction_id(self) -> str:
        return f"txn-{uuid.uuid4().hex[:16]}"

    def _commit(self, conn: sqlite3.Connection, tx: Transaction, result) -> dict:
        try:
            result_json = canonical_json(result)
        except (TypeError, ValueError) as error:
            raise StoreError(f"transaction result is not JSON serializable: {error}") from error
        state_version = int(conn.execute(
            "SELECT value FROM meta WHERE key = 'state_version'"
        ).fetchone()["value"]) + 1
        now = iso(now_utc())
        tx.state_version = state_version
        conn.execute(
            "UPDATE meta SET value = ? WHERE key = 'updated_at'", (now,)
        )
        conn.execute(
            "INSERT INTO meta(key, value) VALUES ('state_version', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (str(state_version),),
        )
        conn.execute(
            "INSERT INTO transactions(transaction_id, idempotency_key, kind, state_version, created_at, "
            "event_ids, result_json, metadata) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                tx.transaction_id, tx.idempotency_key, tx.kind, state_version, now,
                canonical_json(tx.event_ids), result_json, canonical_json(tx.metadata),
            ),
        )
        conn.commit()
        commit_result = {
            "transaction_id": tx.transaction_id,
            "idempotency_key": tx.idempotency_key,
            "kind": tx.kind,
            "event_ids": list(tx.event_ids),
            "state_version": state_version,
            "committed_at": now,
            "result": result,
            "replayed": False,
        }
        tx.commit_result = commit_result
        self.last_commit = commit_result
        return commit_result

    def _replay(self, row: sqlite3.Row, kind: str) -> dict:
        event_ids = _loads(row["event_ids"], [])
        result = _loads(row["result_json"], None)
        commit_result = {
            "transaction_id": row["transaction_id"],
            "idempotency_key": row["idempotency_key"],
            "kind": row["kind"],
            "event_ids": event_ids,
            "state_version": row["state_version"],
            "committed_at": row["created_at"],
            "result": result,
            "replayed": True,
        }
        self.last_commit = commit_result
        return commit_result

    @contextmanager
    def transaction(self, kind: str = "mutation", *, idempotency_key: str | None = None,
                    metadata: dict | None = None):
        """Context manager for a single immediate transaction.

        On normal exit the transaction commits and increments the state version;
        on any exception all writes roll back.
        """
        conn = self._connect()
        transaction_id = self._new_transaction_id()
        tx = Transaction(
            conn, self, transaction_id=transaction_id, kind=kind,
            idempotency_key=idempotency_key, metadata=metadata,
        )
        try:
            conn.execute("BEGIN IMMEDIATE")
            if idempotency_key:
                existing = conn.execute(
                    "SELECT * FROM transactions WHERE idempotency_key = ?", (idempotency_key,)
                ).fetchone()
                if existing is not None:
                    if existing["kind"] != kind:
                        raise StoreError(
                            f"request id {idempotency_key!r} was already used for {existing['kind']!r}, "
                            f"not {kind!r}"
                        )
                    tx.replayed = True
                    context = TransactionContext(store=self, conn=conn, tx=tx)
                    yield context
                    conn.rollback()
                    replay = self._replay(existing, kind)
                    tx.commit_result = replay
                    tx.state_version = replay["state_version"]
                    return
            context = TransactionContext(store=self, conn=conn, tx=tx)
            yield context
            self._commit(conn, tx, None)
        except Exception:
            try:
                conn.rollback()
            except sqlite3.Error:
                pass
            raise
        finally:
            self._close(conn)

    def execute_transaction(self, kind: str, callback, *, idempotency_key: str | None = None,
                            metadata: dict | None = None) -> dict:
        """Run ``callback(tx)`` inside one transaction with retry/idempotency support.

        Returns a structured commit result containing ``transaction_id``,
        ``event_ids``, ``state_version``, ``committed_at`` and ``result``.
        Reusing ``idempotency_key`` returns the stored commit result with
        ``replayed=True`` and performs no new writes.
        """
        conn = self._connect()
        transaction_id = self._new_transaction_id()
        tx = Transaction(
            conn, self, transaction_id=transaction_id, kind=kind,
            idempotency_key=idempotency_key, metadata=metadata,
        )
        try:
            conn.execute("BEGIN IMMEDIATE")
            if idempotency_key:
                existing = conn.execute(
                    "SELECT * FROM transactions WHERE idempotency_key = ?", (idempotency_key,)
                ).fetchone()
                if existing is not None:
                    conn.rollback()
                    if existing["kind"] != kind:
                        raise StoreError(
                            f"request id {idempotency_key!r} was already used for {existing['kind']!r}, "
                            f"not {kind!r}"
                        )
                    return self._replay(existing, kind)
            result = callback(tx)
            return self._commit(conn, tx, result)
        except Exception:
            try:
                conn.rollback()
            except sqlite3.Error:
                pass
            raise
        finally:
            self._close(conn)

    def integrity_check(self) -> list[str]:
        with self._read_connection() as repo:
            errors: list[str] = []
            row = repo.conn.execute("PRAGMA integrity_check").fetchone()
            if row is None or row[0] != "ok":
                errors.append(f"sqlite integrity_check failed: {row[0] if row else 'unknown'}")
            foreign = repo.conn.execute("PRAGMA foreign_key_check").fetchall()
            if foreign:
                errors.append(f"sqlite foreign_key_check reported {len(foreign)} violation(s)")
            return errors
