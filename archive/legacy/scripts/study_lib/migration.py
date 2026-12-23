"""JSON inventory, idempotent SQLite backfill, parity checks, and rollback helpers."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import tempfile
import uuid
from pathlib import Path

from .common import iso, load_json, now_utc, write_json
from .evidence import (
    apply_evidence_recompute,
    build_evidence_records,
    evidence_fingerprints,
    needs_evidence_mapping,
)
from .sources import (
    export_sources_document,
    import_missing_sources_tx,
    load_legacy_source_records,
    render_resources_markdown,
    validate_source_registry,
)
from .store import (
    DEFAULT_DB_RELATIVE,
    SCHEMA_MIGRATIONS,
    StoreError,
    StudyStore,
    canonical_json,
    data_checksum,
)

AUTHORITATIVE_STATE_FILES = (
    "state/progress.json",
    "state/flashcards.json",
    "state/current_session.json",
    "state/activity.jsonl",
)
CONFIGURATION_FILES = ("curriculum.json", "policy.json")
GENERATED_VIEWS = (
    "artifacts/dashboard-data.js",
    "artifacts/flashcards-data.js",
    "artifacts/glossaries",
    "artifacts/project-health-data.js",
    "artifacts/project-health.html",
)


def _read_json_if_exists(path: Path, default=None):
    if not path.exists():
        return default
    return load_json(path)


def _read_activity(path: Path) -> list[dict]:
    if not path.exists():
        return []
    events = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                events.append(json.loads(line))
    return events


def _source_sessions(root: Path) -> dict[str, dict]:
    sessions: dict[str, dict] = {}
    directory = root / "sessions"
    if not directory.exists():
        return sessions
    for path in sorted(directory.glob("**/*.json")):
        # sessions/README.md is not a session record.
        if not path.is_file():
            continue
        try:
            record = load_json(path)
        except json.JSONDecodeError as error:
            raise ValueError(f"invalid session JSON {path}: {error}") from error
        if isinstance(record, dict) and record.get("id"):
            sessions[record["id"]] = record
    return sessions


def _source_glossaries(root: Path) -> dict[str, dict]:
    glossaries: dict[str, dict] = {}
    directory = root / "glossary"
    if not directory.exists():
        return glossaries
    for path in sorted(directory.glob("*.json")):
        try:
            data = load_json(path)
        except json.JSONDecodeError as error:
            raise ValueError(f"invalid glossary JSON {path}: {error}") from error
        if isinstance(data, dict):
            glossaries[path.stem] = data
    return glossaries


def _source_snapshot(root: Path) -> dict:
    root = Path(root)
    progress_path = root / "state/progress.json"
    progress = _read_json_if_exists(
        progress_path, {"schema_version": 1, "subtopics": {}, "milestones": {}}
    )
    if not isinstance(progress, dict):
        progress = {"schema_version": 1, "subtopics": {}, "milestones": {}}
    progress.setdefault("schema_version", 1)
    progress.setdefault("subtopics", {})
    progress.setdefault("milestones", {})
    cards = _read_json_if_exists(root / "state/flashcards.json", {"schema_version": 1, "cards": []})
    if not isinstance(cards, dict):
        cards = {"schema_version": 1, "cards": []}
    cards.setdefault("schema_version", 1)
    cards.setdefault("cards", [])
    activities = _read_activity(root / "state/activity.jsonl")
    sessions = _source_sessions(root)
    glossaries = _source_glossaries(root)
    current = _read_json_if_exists(root / "state/current_session.json", {"active": None})
    if not isinstance(current, dict):
        current = {"active": None}
    current.setdefault("active", None)
    documents = {}
    for name, relative in (("curriculum", "curriculum.json"), ("policy", "policy.json")):
        data = _read_json_if_exists(root / relative)
        if data is not None:
            documents[name] = {"data": data, "source_path": relative}
    return {
        "progress": progress,
        "cards": cards,
        "activity": activities,
        "sessions": sessions,
        "glossaries": glossaries,
        "current": current,
        "documents": documents,
        "checksums": _source_checksums(root),
    }


def _source_checksums(root: Path) -> dict[str, str]:
    checksums: dict[str, str] = {}
    candidates: list[Path] = []
    for relative in AUTHORITATIVE_STATE_FILES + CONFIGURATION_FILES:
        path = root / relative
        if path.exists() and path.is_file():
            candidates.append(path)
    for directory, pattern in ((root / "sessions", "**/*.json"), (root / "glossary", "*.json")):
        if directory.exists():
            candidates.extend(sorted(path for path in directory.glob(pattern) if path.is_file()))
    for path in sorted(set(candidates)):
        relative = str(path.relative_to(root))
        try:
            import hashlib
            checksums[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            continue
    return checksums


def _merged_source_events(snapshot: dict) -> tuple[list[dict], int]:
    """All unique events, activity.jsonl order first, then session-only events.

    Returns ``(events, reconciled_count)`` where ``reconciled_count`` counts
    session-file events that were absent from activity (normally zero).
    """
    activity = snapshot["activity"]
    events: list[dict] = []
    by_id: dict[str, dict] = {}
    missing_from_activity = 0
    for event in activity:
        if not isinstance(event, dict) or not event.get("event_id"):
            continue
        if event["event_id"] in by_id:
            continue
        by_id[event["event_id"]] = event
        events.append(event)
    session_only: list[dict] = []
    for session_id in sorted(snapshot["sessions"]):
        session = snapshot["sessions"][session_id]
        for event in session.get("events") or []:
            if not isinstance(event, dict) or not event.get("event_id"):
                continue
            if event["event_id"] in by_id:
                continue
            normalized = dict(event)
            normalized.setdefault("session_id", session_id)
            normalized.setdefault("mode", session.get("mode", "standalone"))
            by_id[event["event_id"]] = normalized
            session_only.append(normalized)
            missing_from_activity += 1
    session_only.sort(key=lambda item: (item.get("timestamp") or "", item.get("event_id") or ""))
    events.extend(session_only)
    activity_timestamps = [
        event.get("timestamp") or "" for event in snapshot["activity"]
        if isinstance(event, dict) and event.get("event_id")
    ]
    if activity_timestamps == sorted(activity_timestamps):
        indexed = list(enumerate(events))
        indexed.sort(key=lambda pair: (pair[1].get("timestamp") or "", pair[0]))
        events = [event for _, event in indexed]
    return events, missing_from_activity


def inventory_documents(root: Path) -> dict:
    """Classify existing JSON/JSONL and generated documents by authority."""

    root = Path(root)
    authoritative = []
    for relative in AUTHORITATIVE_STATE_FILES:
        path = root / relative
        if not path.exists():
            continue
        entry = {"path": relative, "format": "jsonl" if relative.endswith(".jsonl") else "json"}
        if relative == "state/progress.json":
            data = load_json(path, {})
            entry["records"] = len(data.get("subtopics", {}))
            entry["destination"] = "progress_subtopics, progress_history, milestones, milestone_attempts"
        elif relative == "state/flashcards.json":
            data = load_json(path, {})
            entry["records"] = len(data.get("cards", []))
            entry["destination"] = "flashcards"
        elif relative == "state/current_session.json":
            data = load_json(path, {"active": None})
            entry["records"] = 1 if data.get("active") else 0
            entry["destination"] = "current_session"
        else:
            entry["records"] = len(_read_activity(path))
            entry["destination"] = "events"
        authoritative.append(entry)
    session_files = sorted(
        path for path in (root / "sessions").glob("**/*.json") if path.is_file()
    ) if (root / "sessions").exists() else []
    if session_files:
        authoritative.append({
            "path": "sessions/**/*.json",
            "format": "json",
            "records": len(session_files),
            "destination": "sessions, events",
        })
    glossary_files = sorted((root / "glossary").glob("*.json")) if (root / "glossary").exists() else []
    if glossary_files:
        terms = 0
        for path in glossary_files:
            data = load_json(path, {})
            terms += len(data.get("terms", [])) if isinstance(data, dict) else 0
        authoritative.append({
            "path": "glossary/*.json",
            "format": "json",
            "records": terms,
            "destination": "glossaries, glossary_terms, glossary_aliases, glossary_avoid, glossary_sources, glossary_used_in",
        })
    configuration = []
    for relative in CONFIGURATION_FILES:
        path = root / relative
        if path.exists():
            configuration.append({
                "path": relative,
                "format": "json",
                "records": 1,
                "destination": "documents" + (", curriculum_subjects/topics/subtopics" if relative == "curriculum.json" else ""),
                "note": "editable authoring input; imported into SQLite by sync or migration",
            })
    generated = []
    for relative in GENERATED_VIEWS:
        path = root / relative
        if path.exists():
            generated.append({
                "path": relative,
                "format": "directory" if path.is_dir() else ("javascript" if relative.endswith(".js") else "html"),
                "records": None,
                "destination": "derived view; regenerated from SQLite",
            })
    content = [
        {"path": "notes/**", "format": "markdown", "destination": "durable human-readable content (not SQL)"},
        {"path": "resources.md", "format": "markdown", "destination": "generated human-readable source registry view from SQLite (do not hand-edit)"},
        {"path": "resources.json", "format": "json", "destination": "reproducible structured source registry compatibility export/migration input; authoritative sources live in SQLite"},
        {"path": "knowledge_packs/export.json", "format": "json", "destination": "reproducible reviewed knowledge-pack export/rollback representation; authoritative packs/revisions/reviews live in SQLite"},
        {"path": "knowledge_packs/*.json", "format": "json", "destination": "authored knowledge-pack import input (draft; reviewed/published state lives in SQLite)"},
        {"path": "artifacts/lessons/**", "format": "html", "destination": "lesson artifacts (not SQL)"},
        {"path": "workflows/**", "format": "markdown", "destination": "agent workflow content (not SQL)"},
    ]
    authoritative_database = []
    if (root / DEFAULT_DB_RELATIVE).exists():
        authoritative_database.append({
            "path": str(DEFAULT_DB_RELATIVE),
            "format": "sqlite",
            "destination": "authoritative transactional store",
        })
    return {
        "authoritative_database": authoritative_database,
        "authoritative_state": authoritative,
        "configuration": configuration,
        "generated_or_derived": generated,
        "content_files": content,
    }


def _append_difference(differences: list[dict], area: str, record_id: str, kind: str, detail: str) -> None:
    differences.append({"area": area, "id": str(record_id), "kind": kind, "detail": detail})


class _NoMigrationChanges(Exception):
    def __init__(self, result: dict):
        super().__init__("no migration changes")
        self.result = result


def _import_into_store(store: StudyStore, root: Path) -> dict:
    """Backfill one transaction from legacy JSON without overwriting DB records."""

    snapshot = _source_snapshot(root)
    merged_events, missing_from_activity = _merged_source_events(snapshot)

    def callback(tx):
        inserted = {
            "documents": 0,
            "curriculum_subjects": 0,
            "curriculum_topics": 0,
            "curriculum_subtopics": 0,
            "progress_state": 0,
            "progress_subtopics": 0,
            "progress_history": 0,
            "milestones": 0,
            "milestone_attempts": 0,
            "flashcards": 0,
            "sessions": 0,
            "events": 0,
            "glossaries": 0,
            "glossary_terms": 0,
            "current_session": 0,
            "content_items": 0,
            "sources": 0,
            "knowledge_packs": 0,
            "knowledge_pack_revisions": 0,
            "knowledge_pack_reviews": 0,
        }
        skipped = {
            "documents": 0,
            "progress_subtopics": 0,
            "milestones": 0,
            "flashcards": 0,
            "sessions": 0,
            "events": 0,
            "glossaries": 0,
            "current_session": 0,
            "sources": 0,
        }
        differences: list[dict] = []
        reconciled: dict = {
            "session_events_missing_from_activity": missing_from_activity,
            "activity_session_events_missing_from_session_files": 0,
        }
        activity_session_ids = {
            event.get("event_id") for event in snapshot["activity"]
            if isinstance(event, dict) and event.get("event_id") and event.get("session_id")
        }
        session_event_ids = {
            event.get("event_id")
            for session in snapshot["sessions"].values()
            for event in (session.get("events") or [])
            if isinstance(event, dict) and event.get("event_id")
        }
        reconciled["activity_session_events_missing_from_session_files"] = len(
            {eid for eid in activity_session_ids - session_event_ids if eid}
        )

        # Configuration documents.
        for name, entry in sorted(snapshot["documents"].items()):
            existing = tx.get_document_record(name)
            if existing is None:
                tx.save_document(
                    name, entry["data"], kind="configuration",
                    source_path=entry["source_path"], preserve_imported=True,
                )
                inserted["documents"] += 1
                if name == "curriculum":
                    curriculum = entry["data"]
                    inserted["curriculum_subjects"] += len(curriculum.get("subjects", []))
                    for subject in curriculum.get("subjects", []):
                        inserted["curriculum_topics"] += len(subject.get("topics", []))
                        for topic in subject.get("topics", []):
                            inserted["curriculum_subtopics"] += len(topic.get("subtopics", []))
            elif existing["data"] != entry["data"]:
                _append_difference(
                    differences, f"document:{name}", name, "changed",
                    "legacy JSON differs from stored configuration document; retained database version",
                )
            else:
                skipped["documents"] += 1

        # Structured source registry migration from resources.json (preferred)
        # or the original resources.md legacy input.
        source_import = import_missing_sources_tx(tx, root)
        inserted["sources"] += source_import["inserted"]
        skipped["sources"] += source_import["skipped"]
        differences.extend(source_import["differences"])

        # Reviewed knowledge packs: initial/rollback bootstrap imports the
        # reproducible export document; an existing DB retains its own rows.
        pack_export_path = root / "knowledge_packs" / "export.json"
        if pack_export_path.is_file():
            existing_packs = tx.conn.execute(
                "SELECT COUNT(*) AS n FROM knowledge_packs"
            ).fetchone()
            existing_pack_count = int(
                existing_packs[0] if isinstance(existing_packs, tuple) else existing_packs["n"]
            )
            if existing_pack_count == 0:
                from .knowledge_packs import import_export_document_conn
                try:
                    document = load_json(pack_export_path)
                    pack_inserted = import_export_document_conn(tx.conn, document, merge=True)
                except Exception as error:
                    raise StoreError(f"knowledge pack export import failed: {error}") from error
                inserted["knowledge_packs"] += pack_inserted["knowledge_packs"]
                inserted["knowledge_pack_revisions"] += pack_inserted["knowledge_pack_revisions"]
                inserted["knowledge_pack_reviews"] += pack_inserted["knowledge_pack_reviews"]

        # Progress subtopics, history, milestones and gate attempts.
        db_progress = tx.get_progress()
        db_subtopics = db_progress.get("subtopics", {})
        merged_subtopics = dict(db_subtopics)
        for subtopic_id, entry in snapshot["progress"].get("subtopics", {}).items():
            if subtopic_id in db_subtopics:
                if db_subtopics[subtopic_id] != entry:
                    _append_difference(
                        differences, "progress_subtopic", subtopic_id, "changed",
                        "legacy progress record differs from database; retained database version",
                    )
                else:
                    skipped["progress_subtopics"] += 1
            else:
                merged_subtopics[subtopic_id] = entry
                inserted["progress_subtopics"] += 1
                inserted["progress_history"] += len(entry.get("history") or [])
        for subtopic_id in db_subtopics:
            if subtopic_id not in snapshot["progress"].get("subtopics", {}):
                _append_difference(
                    differences, "progress_subtopic", subtopic_id, "db_only",
                    "database contains a progress record absent from the legacy input",
                )
        merged_milestones = {
            subject_id: {name: dict(gate) for name, gate in gates.items()}
            for subject_id, gates in db_progress.get("milestones", {}).items()
        }
        for subject_id, gates in snapshot["progress"].get("milestones", {}).items():
            for milestone, gate in gates.items():
                existing_gate = merged_milestones.get(subject_id, {}).get(milestone)
                if existing_gate is not None:
                    if existing_gate != gate:
                        _append_difference(
                            differences, "milestone", f"{subject_id}/{milestone}", "changed",
                            "legacy milestone gate differs from database; retained database version",
                        )
                    else:
                        skipped["milestones"] += 1
                else:
                    merged_milestones.setdefault(subject_id, {})[milestone] = gate
                    inserted["milestones"] += 1
                    inserted["milestone_attempts"] += len(gate.get("attempts") or [])
        progress_state_exists = tx.conn.execute(
            "SELECT 1 FROM progress_state WHERE singleton = 1"
        ).fetchone() is not None
        if not progress_state_exists:
            inserted["progress_state"] = 1
        if inserted["progress_subtopics"] or inserted["milestones"] or not progress_state_exists:
            merged_progress = dict(db_progress)
            merged_progress["subtopics"] = merged_subtopics
            merged_progress["milestones"] = merged_milestones
            if snapshot["progress"].get("updated_at") and "updated_at" not in db_progress:
                merged_progress["updated_at"] = snapshot["progress"]["updated_at"]
            tx.save_progress(merged_progress)

        # Flashcards.
        db_cards_doc = tx.get_cards()
        db_cards = {card["id"]: card for card in db_cards_doc.get("cards", []) if card.get("id")}
        merged_cards = list(db_cards_doc.get("cards", []))
        for card in snapshot["cards"].get("cards", []):
            card_id = card.get("id")
            if card_id in db_cards:
                if db_cards[card_id] != card:
                    _append_difference(
                        differences, "flashcard", str(card_id), "changed",
                        "legacy flashcard differs from database; retained database version",
                    )
                else:
                    skipped["flashcards"] += 1
            else:
                merged_cards.append(card)
                db_cards[card_id] = card
                inserted["flashcards"] += 1
        for card_id in db_cards:
            source_ids = {card.get("id") for card in snapshot["cards"].get("cards", [])}
            if card_id not in source_ids:
                _append_difference(
                    differences, "flashcard", str(card_id), "db_only",
                    "database contains a flashcard absent from the legacy input",
                )
        if inserted["flashcards"]:
            tx.save_cards({"schema_version": 1, "cards": merged_cards})

        # Glossaries.
        db_glossaries = {subject_id: tx.get_glossary(subject_id) for subject_id in tx.list_glossary_subjects()}
        for subject_id, data in sorted(snapshot["glossaries"].items()):
            existing = db_glossaries.get(subject_id)
            if existing is None:
                tx.save_glossary(subject_id, data)
                inserted["glossaries"] += 1
                inserted["glossary_terms"] += len(data.get("terms") or [])
                db_glossaries[subject_id] = data
            elif existing != data:
                _append_difference(
                    differences, "glossary", subject_id, "changed",
                    f"legacy glossary differs from database ({len(data.get('terms') or [])} source terms vs "
                    f"{len(existing.get('terms') or [])} database terms); retained database version",
                )
            else:
                skipped["glossaries"] += 1
        for subject_id in db_glossaries:
            if subject_id not in snapshot["glossaries"]:
                _append_difference(
                    differences, "glossary", subject_id, "db_only",
                    "database contains a glossary absent from the legacy input",
                )

        # Events: activity.jsonl order first, then session-only events.
        existing_events = {event["event_id"]: event for event in tx.list_events()}
        source_event_ids = set()
        for event in merged_events:
            event_id = event.get("event_id")
            if not event_id:
                continue
            source_event_ids.add(event_id)
            if event_id in existing_events:
                if existing_events[event_id] != {
                    key: event.get(key) for key in existing_events[event_id]
                }:
                    _append_difference(
                        differences, "event", event_id, "changed",
                        "legacy event differs from database; retained database version",
                    )
                else:
                    skipped["events"] += 1
            else:
                tx.append_event(event)
                existing_events[event_id] = event
                inserted["events"] += 1
        for event_id in existing_events:
            if event_id not in source_event_ids:
                _append_difference(
                    differences, "event", event_id, "db_only",
                    "database contains an event absent from the legacy input",
                )

        # Sessions (events are already canonical in the events table).
        db_sessions = {session["id"]: session for session in tx.list_sessions()}
        for session_id, session in sorted(snapshot["sessions"].items()):
            existing = db_sessions.get(session_id)
            if existing is None:
                record = {key: value for key, value in session.items() if key != "events"}
                tx.save_session(record)
                db_sessions[session_id] = record
                inserted["sessions"] += 1
            else:
                existing_core = {key: value for key, value in existing.items() if key != "events"}
                source_core = {key: value for key, value in session.items() if key != "events"}
                if existing_core != source_core:
                    _append_difference(
                        differences, "session", session_id, "changed",
                        "legacy session record differs from database; retained database version",
                    )
                else:
                    skipped["sessions"] += 1
        for session_id in db_sessions:
            if session_id not in snapshot["sessions"]:
                _append_difference(
                    differences, "session", session_id, "db_only",
                    "database contains a session absent from the legacy input",
                )

        # Current session pointer.
        pointer = tx.get_current_session_pointer()
        source_pointer = snapshot["current"]
        row = tx.conn.execute("SELECT * FROM current_session WHERE singleton = 1").fetchone()
        if row is None:
            active = source_pointer.get("active")
            if active:
                active_session = snapshot["sessions"].get(active.get("id"))
                tx.set_current_session(active_session or {"id": active.get("id"), "path": active.get("path")})
            else:
                tx.set_current_session(None)
            inserted["current_session"] = 1
        elif pointer != source_pointer:
            _append_difference(
                differences, "current_session", "active", "changed",
                "legacy current_session.json differs from database pointer; retained database version",
            )
        else:
            skipped["current_session"] += 1

        # Register legacy durable cards/glossaries/notes/artifacts in the explicit
        # quarantined legacy state. Original payloads are never modified.
        legacy_content = tx.register_legacy_content()
        inserted["content_items"] += legacy_content

        # Map legacy history into normalized evidence rows without changing
        # original history records or derived metrics during initial import.
        policy_document = tx.get_document("policy") or {}
        evidence_by, evidence_stats = build_evidence_records(
            tx.get_progress(), tx.list_events(), tx.list_sessions(), policy_document
        )
        evidence_mapping = {
            "applied": False,
            "mapping_only": True,
            "evidence_count": evidence_stats["evidence_count"],
            "legacy_mapped_count": evidence_stats["legacy_mapped_count"],
            "contexts": evidence_stats["contexts"],
            "changed_count": 0,
            "changes": [],
        }
        can_commit = sum(inserted.values()) > 0
        if evidence_stats["evidence_count"] and can_commit:
            for subtopic_id, records in evidence_by.items():
                tx.save_assessment_evidence(subtopic_id, records)
            fingerprints = evidence_fingerprints(policy_document, evidence_by)
            previous_runs = tx.list_assessment_recomputations()
            latest_same = bool(previous_runs) and (
                previous_runs[-1].get("mapping_version") == fingerprints["mapping_version"]
                and previous_runs[-1].get("policy_fingerprint") == fingerprints["policy_fingerprint"]
                and previous_runs[-1].get("records_fingerprint") == fingerprints["records_fingerprint"]
            )
            if not latest_same:
                run = {
                    "run_id": f"recomp-{uuid.uuid4().hex[:12]}",
                    "run_at": iso(now_utc()),
                    "mapping_version": fingerprints["mapping_version"],
                    "policy_fingerprint": fingerprints["policy_fingerprint"],
                    "records_fingerprint": fingerprints["records_fingerprint"],
                    "trigger": "initial_mapping",
                    "subtopic_count": evidence_stats["subtopics"],
                    "evidence_count": evidence_stats["evidence_count"],
                    "legacy_mapped_count": evidence_stats["legacy_mapped_count"],
                    "changed_count": 0,
                    "contexts": evidence_stats["contexts"],
                    "changes": [],
                    "summary": {
                        "mapping_only": True,
                        "legacy_mapped": evidence_stats["legacy_mapped_count"],
                        "contexts": evidence_stats["contexts"],
                        "changed_subtopics": 0,
                        "changed_fields": [],
                        "before": {},
                        "after": {},
                    },
                }
                tx.save_assessment_recomputation(run)
                evidence_mapping.update({
                    "applied": True,
                    "run_id": run["run_id"],
                    "trigger": "initial_mapping",
                    "mapping_version": run["mapping_version"],
                    "policy_fingerprint": run["policy_fingerprint"],
                    "records_fingerprint": run["records_fingerprint"],
                    "audit_table": "assessment_recomputations",
                })
            else:
                evidence_mapping["skipped_reason"] = "already_current"
        elif evidence_stats["evidence_count"]:
            evidence_mapping["skipped_reason"] = "migration_recompute_required"
        result = {
            "inserted": inserted,
            "skipped": skipped,
            "differences": differences,
            "reconciled": reconciled,
            "evidence_mapping": evidence_mapping,
            "source_checksums": snapshot["checksums"],
            "inserted_total": sum(inserted.values()),
            "skipped_total": sum(skipped.values()),
        }
        if result["inserted_total"] == 0:
            raise _NoMigrationChanges(result)
        return result

    try:
        commit = store.execute_transaction("migration", callback)
    except _NoMigrationChanges as unchanged:
        result = dict(unchanged.result)
        result["transaction_id"] = None
        result["state_version"] = store.state_version()
        result["replayed"] = False
        result["committed"] = False
        return result
    result = dict(commit["result"])
    result["transaction_id"] = commit["transaction_id"]
    result["state_version"] = commit["state_version"]
    result["replayed"] = commit.get("replayed", False)
    result["committed"] = True
    return result


def _compare_section(differences: list[dict], area: str, source: dict, db: dict) -> None:
    for key in sorted(set(source) - set(db)):
        _append_difference(differences, area, str(key), "source_only", "present in legacy input but missing in database")
    for key in sorted(set(db) - set(source)):
        _append_difference(differences, area, str(key), "db_only", "present in database but missing from legacy input")
    for key in sorted(set(source) & set(db)):
        if source[key] != db[key]:
            _append_difference(differences, area, str(key), "changed", "legacy input and database record differ")


def parity_report(root: Path, store: StudyStore | None = None) -> dict:
    """Reconcile legacy JSON inputs against the authoritative SQLite store."""

    root = Path(root)
    store = store or StudyStore(root)
    snapshot = _source_snapshot(root)
    differences: list[dict] = []
    checks: dict[str, bool] = {}

    # Configuration.
    db_docs = {}
    for name in ("curriculum", "policy"):
        document = store.get_document(name)
        if document is not None:
            db_docs[name] = document
    source_docs = {name: entry["data"] for name, entry in snapshot["documents"].items()}
    paper_diffs: list[dict] = []
    _compare_section(paper_diffs, "document", source_docs, db_docs)
    differences.extend(paper_diffs)
    checks["configuration_documents"] = not paper_diffs
    curriculum_normalized_ok = True
    with store._read_connection() as repo:
        for name in ("curriculum", "policy"):
            row = repo.conn.execute(
                "SELECT checksum FROM documents WHERE name = ?", (name,)
            ).fetchone()
            if row is not None and name in db_docs and row["checksum"] != data_checksum(db_docs[name]):
                curriculum_normalized_ok = False
                _append_difference(
                    differences, "document", name, "inconsistent",
                    "stored document checksum does not match its data payload",
                )
        curriculum_doc = db_docs.get("curriculum")
        if curriculum_doc is not None:
            expected_subjects = curriculum_doc.get("subjects", [])
            subject_rows = repo.conn.execute(
                "SELECT subject_id, position, order_index, data FROM curriculum_subjects ORDER BY rowid"
            ).fetchall()
            if len(subject_rows) != len(expected_subjects):
                curriculum_normalized_ok = False
                _append_difference(
                    differences, "curriculum_subjects", "count", "inconsistent",
                    f"table {len(subject_rows)} != {len(expected_subjects)} document subjects",
                )
            expected_topics = []
            expected_subtopics = []
            for subject_position, subject in enumerate(expected_subjects):
                expected_topics.extend((subject["id"], topic) for topic in subject.get("topics", []))
                for topic in subject.get("topics", []):
                    expected_subtopics.extend((subject["id"], topic["id"], subtopic) for subtopic in topic.get("subtopics", []))
                if subject_position < len(subject_rows):
                    row = subject_rows[subject_position]
                    if (
                        row["subject_id"] != subject.get("id")
                        or json.loads(row["data"]) != subject
                        or row["order_index"] != int(subject.get("order", subject_position))
                    ):
                        curriculum_normalized_ok = False
                        _append_difference(
                            differences, "curriculum_subject", str(subject.get("id")), "inconsistent",
                            "normalized curriculum subject row disagrees with curriculum document",
                        )
            topic_rows = repo.conn.execute(
                "SELECT topic_id, subject_id, position, order_index, data FROM curriculum_topics ORDER BY rowid"
            ).fetchall()
            if len(topic_rows) != len(expected_topics):
                curriculum_normalized_ok = False
                _append_difference(
                    differences, "curriculum_topics", "count", "inconsistent",
                    f"table {len(topic_rows)} != {len(expected_topics)} document topics",
                )
            for index, (subject_id, topic) in enumerate(expected_topics):
                if index >= len(topic_rows):
                    break
                row = topic_rows[index]
                if (
                    row["topic_id"] != topic.get("id")
                    or row["subject_id"] != subject_id
                    or json.loads(row["data"]) != topic
                    or row["order_index"] != int(topic.get("order", 0))
                ):
                    curriculum_normalized_ok = False
                    _append_difference(
                        differences, "curriculum_topic", str(topic.get("id")), "inconsistent",
                        "normalized curriculum topic row disagrees with curriculum document",
                    )
            subtopic_rows = repo.conn.execute(
                "SELECT subtopic_id, subject_id, topic_id, position, tier, safe_practical, data "
                "FROM curriculum_subtopics ORDER BY rowid"
            ).fetchall()
            if len(subtopic_rows) != len(expected_subtopics):
                curriculum_normalized_ok = False
                _append_difference(
                    differences, "curriculum_subtopics", "count", "inconsistent",
                    f"table {len(subtopic_rows)} != {len(expected_subtopics)} document subtopics",
                )
            for index, (subject_id, topic_id, subtopic) in enumerate(expected_subtopics):
                if index >= len(subtopic_rows):
                    break
                row = subtopic_rows[index]
                if (
                    row["subtopic_id"] != subtopic.get("id")
                    or row["subject_id"] != subject_id
                    or row["topic_id"] != topic_id
                    or row["tier"] != subtopic.get("tier")
                    or bool(row["safe_practical"]) != bool(subtopic.get("safe_practical"))
                    or json.loads(row["data"]) != subtopic
                ):
                    curriculum_normalized_ok = False
                    _append_difference(
                        differences, "curriculum_subtopic", str(subtopic.get("id")), "inconsistent",
                        "normalized curriculum subtopic row disagrees with curriculum document",
                    )
    checks["configuration_curriculum_tables"] = curriculum_normalized_ok

    # Structured source registry: normalized rows, capability/scope validation,
    # and migration/view parity against resources.json (or legacy resources.md).
    sources_normalized_ok = True
    source_count = 0
    source_view_fresh = True
    with store._read_connection() as repo:
        try:
            source_rows = repo.conn.execute(
                "SELECT * FROM sources ORDER BY position, source_id"
            ).fetchall()
        except sqlite3.Error:
            source_rows = []
            sources_normalized_ok = False
            _append_difference(
                differences, "sources", "table", "inconsistent",
                "sources table is unavailable or unreadable",
            )
        source_records = []
        for row in source_rows:
            try:
                payload = json.loads(row["data"])
            except (TypeError, json.JSONDecodeError):
                payload = None
            if not isinstance(payload, dict) or payload.get("id") != row["source_id"]:
                sources_normalized_ok = False
                _append_difference(
                    differences, "sources", str(row["source_id"]), "inconsistent",
                    "normalized source row disagrees with its payload",
                )
                continue
            if (
                payload.get("authority_type") != row["authority_type"]
                or payload.get("evidence_quality") != row["evidence_quality"]
                or payload.get("status") != row["status"]
                or payload.get("accessed_at") != row["accessed_at"]
                or payload.get("reviewed_at") != row["reviewed_at"]
                or payload.get("review_by") != row["review_by"]
                or payload.get("implementation") != row["implementation"]
                or (payload.get("licence") or {}).get("name") != row["license_name"]
                or bool(payload.get("legacy")) != bool(row["legacy"])
            ):
                sources_normalized_ok = False
                _append_difference(
                    differences, "sources", str(row["source_id"]), "inconsistent",
                    "normalized source columns disagree with payload",
                )
            for table, column, values in (
                ("source_subjects", "subject_id", payload.get("subjects") or []),
                ("source_apis", "api", payload.get("apis") or []),
                ("source_topics", "topic", payload.get("topics") or []),
                ("source_capabilities", "capability", payload.get("capabilities") or []),
            ):
                expected = [str(item) for item in values]
                actual_rows = repo.conn.execute(
                    f"SELECT {column} FROM {table} WHERE source_id = ? ORDER BY position",
                    (row["source_id"],),
                ).fetchall()
                actual = [item[column] for item in actual_rows]
                if actual != expected:
                    sources_normalized_ok = False
                    _append_difference(
                        differences, "sources", f"{row['source_id']}:{table}", "inconsistent",
                        f"normalized {table} rows disagree with source payload",
                    )
            source_records.append(payload)
        source_count = len(source_records)
        subject_ids = (
            {subject.get("id") for subject in curriculum_doc.get("subjects", [])}
            if isinstance(curriculum_doc, dict) else None
        )
        source_errors = validate_source_registry(source_records, subject_ids=subject_ids)
        for error in source_errors:
            checks["sources_valid"] = False
            _append_difference(differences, "sources", "validation", "inconsistent", error)
        checks["sources_valid"] = not source_errors
        legacy_records, legacy_kind = load_legacy_source_records(root)
        if legacy_kind == "resources.json":
            db_by_id = {record["id"]: record for record in source_records}
            legacy_by_id = {record["id"]: record for record in legacy_records}
            _compare_section(differences, "source", legacy_by_id, db_by_id)
            if legacy_by_id != db_by_id:
                sources_normalized_ok = False
            expected_doc = export_sources_document(source_records)
            json_path = root / "resources.json"
            if json_path.exists() and load_json(json_path) != expected_doc:
                source_view_fresh = False
                _append_difference(
                    differences, "source_view", "resources.json", "changed",
                    "resources.json differs from database source export",
                )
            md_path = root / "resources.md"
            if md_path.exists():
                try:
                    expected_md = render_resources_markdown(source_records)
                    if md_path.read_text(encoding="utf-8") != expected_md:
                        source_view_fresh = False
                        _append_difference(
                            differences, "source_view", "resources.md", "changed",
                            "resources.md differs from generated registry view",
                        )
                except OSError:
                    source_view_fresh = False
            else:
                source_view_fresh = False
                _append_difference(
                    differences, "source_view", "resources.md", "missing",
                    "generated resources.md is missing",
                )
        elif legacy_kind == "resources.md":
            legacy_by_id = {record["id"]: record for record in legacy_records}
            db_by_id = {record["id"]: record for record in source_records}
            _compare_section(differences, "source", legacy_by_id, db_by_id)
            if legacy_by_id != db_by_id:
                sources_normalized_ok = False
            md_path = root / "resources.md"
            if md_path.exists():
                current_md = md_path.read_text(encoding="utf-8")
                if "generated from the authoritative source registry" in current_md:
                    if current_md != render_resources_markdown(source_records):
                        source_view_fresh = False
                        _append_difference(
                            differences, "source_view", "resources.md", "changed",
                            "resources.md differs from generated registry view",
                        )
    checks["sources_normalized"] = sources_normalized_ok
    checks["source_views_fresh"] = source_view_fresh

    # Progress subtopics and history parity.
    db_progress = store.get_progress()
    source_subtopics = snapshot["progress"].get("subtopics", {})
    db_subtopics = db_progress.get("subtopics", {})
    progress_diffs: list[dict] = []
    _compare_section(progress_diffs, "progress_subtopic", source_subtopics, db_subtopics)
    differences.extend(progress_diffs)
    history_diff = 0
    for subtopic_id in set(source_subtopics) & set(db_subtopics):
        source_history = source_subtopics[subtopic_id].get("history") or []
        db_history = db_subtopics[subtopic_id].get("history") or []
        if len(source_history) != len(db_history):
            history_diff += 1
        elif source_history != db_history:
            history_diff += 1
    checks["progress_subtopics"] = not progress_diffs
    checks["progress_history"] = history_diff == 0
    source_milestones = snapshot["progress"].get("milestones", {})
    db_milestones = db_progress.get("milestones", {})
    milestone_diffs: list[dict] = []
    _compare_section(milestone_diffs, "milestone", source_milestones, db_milestones)
    differences.extend(milestone_diffs)
    checks["milestones"] = not milestone_diffs
    # Normalized tables must agree with the reconstructed history/gates.
    progress_normalized_ok = True
    milestone_normalized_ok = True
    with store._read_connection() as repo:
        history_count = repo.conn.execute("SELECT COUNT(*) AS n FROM progress_history").fetchone()["n"]
        expected_history = sum(len(entry.get("history") or []) for entry in db_subtopics.values())
        attempt_count = repo.conn.execute("SELECT COUNT(*) AS n FROM milestone_attempts").fetchone()["n"]
        expected_attempts = sum(
            len(gate.get("attempts") or [])
            for gates in db_milestones.values()
            for gate in gates.values()
        )
        progress_rows = repo.conn.execute(
            "SELECT * FROM progress_subtopics ORDER BY position, subtopic_id"
        ).fetchall()
        if len(progress_rows) != len(db_subtopics):
            progress_normalized_ok = False
            _append_difference(
                differences, "progress_subtopics", "count", "inconsistent",
                f"table {len(progress_rows)} != {len(db_subtopics)} payload records",
            )
        ordered_subtopics = list(db_subtopics.items())
        for index, row in enumerate(progress_rows):
            if index >= len(ordered_subtopics):
                break
            subtopic_id, entry = ordered_subtopics[index]
            expected_data = dict(entry)
            if history_count and "history" in expected_data:
                pass
            try:
                stored_data = json.loads(row["data"])
            except (TypeError, json.JSONDecodeError):
                stored_data = None
            if (
                row["subtopic_id"] != subtopic_id
                or row["position"] != index
                or float(row["mastery"]) != float(entry.get("mastery", 0) or 0)
                or float(row["confidence"]) != float(entry.get("confidence", 0) or 0)
                or int(row["study_sessions"]) != int(entry.get("study_sessions", 0) or 0)
                or int(row["assessments"]) != int(entry.get("assessments", 0) or 0)
                or row["last_studied_at"] != entry.get("last_studied_at")
                or row["last_assessed_at"] != entry.get("last_assessed_at")
                or row["last_score"] != entry.get("last_score")
                or row["next_review_at"] != entry.get("next_review_at")
                or int(row["recall_streak"]) != int(entry.get("recall_streak", 0) or 0)
                or int(row["lapses"]) != int(entry.get("lapses", 0) or 0)
                or int(row["total_hints"]) != int(entry.get("total_hints", 0) or 0)
                or bool(row["archived"]) != bool(entry.get("archived"))
                or json.loads(row["dimensions"]) != (entry.get("dimensions") or {})
                or stored_data != entry
            ):
                progress_normalized_ok = False
                _append_difference(
                    differences, "progress_subtopic", subtopic_id, "inconsistent",
                    "normalized progress columns/data disagree with record payload",
                )
            expected_history_items = entry.get("history") or []
            history_rows = repo.conn.execute(
                "SELECT * FROM progress_history WHERE subtopic_id = ? ORDER BY position",
                (subtopic_id,),
            ).fetchall()
            if len(history_rows) != len(expected_history_items):
                progress_normalized_ok = False
                _append_difference(
                    differences, "progress_history", subtopic_id, "inconsistent",
                    f"history table {len(history_rows)} != {len(expected_history_items)} payload entries",
                )
            for history_position, item in enumerate(expected_history_items):
                if history_position >= len(history_rows):
                    break
                history_row = history_rows[history_position]
                expected_item = item if isinstance(item, dict) else {}
                def _opt_flag(value):
                    return None if value is None else (1 if value else 0)
                if (
                    history_row["position"] != history_position
                    or history_row["session_id"] != expected_item.get("session_id")
                    or history_row["timestamp"] != expected_item.get("timestamp")
                    or history_row["score"] != expected_item.get("score")
                    or history_row["kind"] != expected_item.get("kind")
                    or history_row["hints"] != expected_item.get("hints")
                    or history_row["context"] != expected_item.get("context")
                    or history_row["concept"] != expected_item.get("concept")
                    or history_row["independence"] != expected_item.get("independence")
                    or history_row["follow_up"] != expected_item.get("follow_up")
                    or history_row["delayed"] != _opt_flag(expected_item.get("delayed"))
                    or history_row["retention_credit"] != _opt_flag(expected_item.get("retention_credit"))
                    or json.loads(history_row["data"]) != expected_item
                ):
                    progress_normalized_ok = False
                    _append_difference(
                        differences, "progress_history", f"{subtopic_id}/{history_position}",
                        "inconsistent", "normalized progress history row disagrees with payload",
                    )
        milestone_rows = repo.conn.execute(
            "SELECT * FROM milestones ORDER BY position, subject_id, milestone_position, milestone"
        ).fetchall()
        expected_gates = [
            (subject_id, milestone, gate)
            for subject_id, gates in db_milestones.items()
            for milestone, gate in gates.items()
        ]
        if len(milestone_rows) != len(expected_gates):
            milestone_normalized_ok = False
            _append_difference(
                differences, "milestones", "count", "inconsistent",
                f"table {len(milestone_rows)} != {len(expected_gates)} payload gates",
            )
        for index, row in enumerate(milestone_rows):
            if index >= len(expected_gates):
                break
            subject_id, milestone, gate = expected_gates[index]
            if (
                row["subject_id"] != subject_id
                or row["milestone"] != milestone
                or bool(row["passed"]) != bool(gate.get("passed"))
                or row["last_result"] != gate.get("last_result")
                or json.loads(row["data"]) != gate
            ):
                milestone_normalized_ok = False
                _append_difference(
                    differences, "milestone", f"{subject_id}/{milestone}", "inconsistent",
                    "normalized milestone row disagrees with gate payload",
                )
            expected_attempts_items = gate.get("attempts") or []
            attempt_rows = repo.conn.execute(
                "SELECT * FROM milestone_attempts WHERE subject_id = ? AND milestone = ? ORDER BY position",
                (subject_id, milestone),
            ).fetchall()
            if len(attempt_rows) != len(expected_attempts_items):
                milestone_normalized_ok = False
                _append_difference(
                    differences, "milestone_attempts", f"{subject_id}/{milestone}", "inconsistent",
                    f"attempt table {len(attempt_rows)} != {len(expected_attempts_items)} payload entries",
                )
            for attempt_position, attempt in enumerate(expected_attempts_items):
                if attempt_position >= len(attempt_rows):
                    break
                attempt_row = attempt_rows[attempt_position]
                expected_attempt = attempt if isinstance(attempt, dict) else {}
                if (
                    attempt_row["position"] != attempt_position
                    or attempt_row["timestamp"] != expected_attempt.get("timestamp")
                    or attempt_row["session_id"] != expected_attempt.get("session_id")
                    or attempt_row["score"] != expected_attempt.get("score")
                    or json.loads(attempt_row["data"]) != expected_attempt
                ):
                    milestone_normalized_ok = False
                    _append_difference(
                        differences, "milestone_attempt", f"{subject_id}/{milestone}/{attempt_position}",
                        "inconsistent", "normalized milestone attempt row disagrees with payload",
                    )
    checks["progress_subtopics_normalized"] = progress_normalized_ok
    checks["progress_history_table"] = history_count == expected_history and progress_normalized_ok
    checks["milestone_attempts_table"] = attempt_count == expected_attempts and milestone_normalized_ok
    if history_count != expected_history:
        _append_difference(differences, "progress_history", "count", "inconsistent", f"table {history_count} != {expected_history}")
    if attempt_count != expected_attempts:
        _append_difference(differences, "milestone_attempts", "count", "inconsistent", f"table {attempt_count} != {expected_attempts}")
    if not milestone_normalized_ok:
        checks["milestones"] = False

    # Flashcards.
    source_cards = {card.get("id"): card for card in snapshot["cards"].get("cards", []) if card.get("id")}
    db_cards = {card.get("id"): card for card in store.get_cards().get("cards", []) if card.get("id")}
    card_diffs: list[dict] = []
    _compare_section(card_diffs, "flashcard", source_cards, db_cards)
    differences.extend(card_diffs)
    checks["flashcards"] = not card_diffs
    cards_normalized_ok = True
    with store._read_connection() as repo:
        card_rows = repo.conn.execute("SELECT * FROM flashcards ORDER BY position, id").fetchall()
        db_card_list = store.get_cards().get("cards", [])
        if len(card_rows) != len(db_card_list):
            cards_normalized_ok = False
            _append_difference(
                differences, "flashcards", "count", "inconsistent",
                f"table {len(card_rows)} != {len(db_card_list)} payload cards",
            )
        for index, row in enumerate(card_rows):
            if index >= len(db_card_list):
                break
            card = db_card_list[index]
            expected = card if isinstance(card, dict) else {}
            def _field(value):
                return "" if value is None else str(value)
            if (
                row["id"] != expected.get("id")
                or row["position"] != index
                or row["target"] != _field(expected.get("target"))
                or row["front"] != _field(expected.get("front"))
                or row["back"] != _field(expected.get("back"))
                or row["created_at"] != expected.get("created_at")
                or row["due_at"] != expected.get("due_at")
                or row["interval_days"] != expected.get("interval_days")
                or row["streak"] != expected.get("streak")
                or row["last_score"] != expected.get("last_score")
                or row["last_reviewed_at"] != expected.get("last_reviewed_at")
                or json.loads(row["data"]) != expected
            ):
                cards_normalized_ok = False
                _append_difference(
                    differences, "flashcard", str(expected.get("id")), "inconsistent",
                    "normalized flashcard columns/data disagree with record payload",
                )
    checks["flashcards_normalized"] = cards_normalized_ok
    if not cards_normalized_ok:
        checks["flashcards"] = False

    # Glossaries (including provenance, aliases, avoid, source IDs, used_in).
    db_glossaries = {subject_id: store.get_glossary(subject_id) for subject_id in store.list_glossary_subjects()}
    glossary_diffs: list[dict] = []
    _compare_section(glossary_diffs, "glossary", snapshot["glossaries"], db_glossaries)
    differences.extend(glossary_diffs)
    checks["glossaries"] = not glossary_diffs
    # Verify normalized glossary child rows reconcile to the JSON term payloads.
    normalized_ok = True
    with store._read_connection() as repo:
        for subject_id, data in db_glossaries.items():
            terms = data.get("terms") or []
            glossary_row = repo.conn.execute(
                "SELECT schema_version, data FROM glossaries WHERE subject_id = ?", (subject_id,)
            ).fetchone()
            if (
                glossary_row is None
                or glossary_row["schema_version"] != int(data.get("schema_version", 1) or 1)
                or json.loads(glossary_row["data"]) != data
            ):
                normalized_ok = False
                _append_difference(
                    differences, "glossary", subject_id, "inconsistent",
                    "normalized glossary row disagrees with glossary payload",
                )
            row = repo.conn.execute(
                "SELECT COUNT(*) AS n FROM glossary_terms WHERE subject_id = ?", (subject_id,)
            ).fetchone()
            if row["n"] != len(terms):
                normalized_ok = False
                _append_difference(
                    differences, "glossary_terms", subject_id, "inconsistent",
                    f"table {row['n']} != {len(terms)} terms in payload",
                )
            expected_alias_total = 0
            expected_avoid_total = 0
            expected_source_total = 0
            expected_used_total = 0
            for term_position, term in enumerate(terms):
                if not isinstance(term, dict):
                    continue
                term_name = term.get("term") or ""
                introduced = term.get("introduced_in") if isinstance(term.get("introduced_in"), dict) else {}
                expected_sources = [s for s in term.get("source_ids") or [] if isinstance(s, str)]
                expected_used = [s for s in term.get("used_in") or [] if isinstance(s, str)]
                expected_aliases = [a for a in term.get("aliases") or [] if isinstance(a, str)]
                expected_avoid = [
                    (item.get("term") or "", item.get("why") or "")
                    for item in term.get("avoid") or [] if isinstance(item, dict)
                ]
                expected_alias_total += len(expected_aliases)
                expected_avoid_total += len(expected_avoid)
                expected_source_total += len(expected_sources)
                expected_used_total += len(expected_used)
                term_row = repo.conn.execute(
                    "SELECT * FROM glossary_terms WHERE subject_id = ? AND position = ?",
                    (subject_id, term_position),
                ).fetchone()
                if (
                    term_row is None
                    or term_row["term"] != term_name
                    or term_row["term_key"] != term_name.strip().casefold()
                    or term_row["definition"] != (term.get("definition") or "")
                    or term_row["tier"] != (term.get("tier") or "")
                    or term_row["card_id"] != term.get("card_id")
                    or term_row["introduced_subtopic"] != introduced.get("subtopic")
                    or term_row["introduced_session_id"] != introduced.get("session_id")
                    or term_row["introduced_timestamp"] != introduced.get("timestamp")
                    or json.loads(term_row["data"]) != term
                ):
                    normalized_ok = False
                    _append_difference(
                        differences, "glossary_term", f"{subject_id}/{term_name}", "inconsistent",
                        "normalized glossary term fields disagree with entry payload",
                    )
                alias_rows = repo.conn.execute(
                    "SELECT alias FROM glossary_aliases WHERE subject_id = ? AND term_position = ? ORDER BY position",
                    (subject_id, term_position),
                ).fetchall()
                if [r["alias"] for r in alias_rows] != expected_aliases:
                    normalized_ok = False
                    _append_difference(
                        differences, "glossary_aliases", f"{subject_id}/{term_name}", "inconsistent",
                        "normalized glossary aliases disagree with entry payload",
                    )
                avoid_rows = repo.conn.execute(
                    "SELECT term, why FROM glossary_avoid WHERE subject_id = ? AND term_position = ? ORDER BY position",
                    (subject_id, term_position),
                ).fetchall()
                if [(r["term"], r["why"]) for r in avoid_rows] != expected_avoid:
                    normalized_ok = False
                    _append_difference(
                        differences, "glossary_avoid", f"{subject_id}/{term_name}", "inconsistent",
                        "normalized glossary avoid entries disagree with entry payload",
                    )
                source_rows = repo.conn.execute(
                    "SELECT source_id FROM glossary_sources WHERE subject_id = ? AND term_position = ? ORDER BY position",
                    (subject_id, term_position),
                ).fetchall()
                used_rows = repo.conn.execute(
                    "SELECT subtopic_id FROM glossary_used_in WHERE subject_id = ? AND term_position = ? ORDER BY position",
                    (subject_id, term_position),
                ).fetchall()
                if (
                    [r["source_id"] for r in source_rows] != expected_sources
                    or [r["subtopic_id"] for r in used_rows] != expected_used
                ):
                    normalized_ok = False
                    _append_difference(
                        differences, "glossary_provenance", f"{subject_id}/{term_name}",
                        "inconsistent", "normalized provenance rows disagree with entry payload",
                    )
            table_totals = {
                "glossary_aliases": (repo.conn.execute(
                    "SELECT COUNT(*) AS n FROM glossary_aliases WHERE subject_id = ?", (subject_id,)
                ).fetchone()["n"], expected_alias_total),
                "glossary_avoid": (repo.conn.execute(
                    "SELECT COUNT(*) AS n FROM glossary_avoid WHERE subject_id = ?", (subject_id,)
                ).fetchone()["n"], expected_avoid_total),
                "glossary_sources": (repo.conn.execute(
                    "SELECT COUNT(*) AS n FROM glossary_sources WHERE subject_id = ?", (subject_id,)
                ).fetchone()["n"], expected_source_total),
                "glossary_used_in": (repo.conn.execute(
                    "SELECT COUNT(*) AS n FROM glossary_used_in WHERE subject_id = ?", (subject_id,)
                ).fetchone()["n"], expected_used_total),
            }
            for table_name, (actual, expected) in table_totals.items():
                if actual != expected:
                    normalized_ok = False
                    _append_difference(
                        differences, table_name, subject_id, "inconsistent",
                        f"table {actual} != {expected} payload rows",
                    )
    checks["glossary_provenance"] = normalized_ok
    checks["glossary_normalized"] = normalized_ok

    # Sessions and events.
    db_sessions = {session["id"]: session for session in store.list_sessions()}
    source_session_cores = {
        session_id: {key: value for key, value in session.items() if key != "events"}
        for session_id, session in snapshot["sessions"].items()
    }
    db_session_cores = {
        session_id: {key: value for key, value in session.items() if key != "events"}
        for session_id, session in db_sessions.items()
    }
    session_diffs: list[dict] = []
    _compare_section(session_diffs, "session", source_session_cores, db_session_cores)
    differences.extend(session_diffs)
    checks["sessions"] = not session_diffs
    sessions_normalized_ok = True
    with store._read_connection() as repo:
        session_rows = repo.conn.execute("SELECT * FROM sessions ORDER BY position, id").fetchall()
        ordered_sessions = list(db_sessions.values())
        if len(session_rows) != len(ordered_sessions):
            sessions_normalized_ok = False
            _append_difference(
                differences, "sessions", "count", "inconsistent",
                f"table {len(session_rows)} != {len(ordered_sessions)} session payloads",
            )
        for index, row in enumerate(session_rows):
            if index >= len(ordered_sessions):
                break
            session = ordered_sessions[index]
            core = {key: value for key, value in session.items() if key != "events"}
            expected_time_corrections = (
                canonical_json(core["time_corrections"]) if "time_corrections" in core else None
            )
            if (
                row["id"] != core.get("id")
                or row["position"] != index
                or row["path"] != str(core.get("path") or f"sessions/{core.get('id')}.json")
                or row["schema_version"] != core.get("schema_version")
                or row["mode"] != (core.get("mode") or "learn")
                or row["owner"] != core.get("owner")
                or json.loads(row["targets"]) != (core.get("targets") or [])
                or row["status"] != (core.get("status") or "active")
                or row["started_at"] != core.get("started_at")
                or row["ended_at"] != core.get("ended_at")
                or row["closed_at"] != core.get("closed_at")
                or row["active_seconds"] != core.get("active_seconds")
                or row["wall_seconds"] != core.get("wall_seconds")
                or row["summary"] != core.get("summary")
                or json.loads(row["segments"]) != (core.get("segments") or [])
                or row["time_corrections"] != expected_time_corrections
                or json.loads(row["data"]) != core
            ):
                sessions_normalized_ok = False
                _append_difference(
                    differences, "session", str(core.get("id")), "inconsistent",
                    "normalized session columns/data disagree with record payload",
                )
    checks["sessions_normalized"] = sessions_normalized_ok
    if not sessions_normalized_ok:
        checks["sessions"] = False

    source_activity_ids = [
        event.get("event_id") for event in snapshot["activity"] if isinstance(event, dict) and event.get("event_id")
    ]
    db_events = store.list_events()
    db_event_ids = [event["event_id"] for event in db_events]
    activity_diffs = []
    # Allow database-only events after cutover; source activity order must be a prefix-preserving subsequence.
    db_event_set = set(db_event_ids)
    missing_activity = [event_id for event_id in source_activity_ids if event_id not in db_event_set]
    if missing_activity:
        _append_difference(
            differences, "activity", "event_ids", "source_only",
            f"{len(missing_activity)} legacy event ID(s) missing from database",
        )
    source_order_ok = [event_id for event_id in db_event_ids if event_id in set(source_activity_ids)] == [
        event_id for event_id in source_activity_ids if event_id in db_event_set
    ]
    if not source_order_ok:
        _append_difference(
            differences, "activity", "order", "changed", "source event order differs from database order",
        )
    activity_diffs.append(not missing_activity and source_order_ok)
    checks["activity_event_ids"] = all(activity_diffs)
    source_events_by_id = {
        event.get("event_id"): event for event in snapshot["activity"]
        if isinstance(event, dict) and event.get("event_id")
    }
    event_content_diffs = 0
    for event in db_events:
        source_event = source_events_by_id.get(event["event_id"])
        if source_event is None:
            continue
        if source_event != event:
            event_content_diffs += 1
            _append_difference(
                differences, "event", event["event_id"], "changed",
                "event fields differ between legacy activity input and database",
            )
    checks["event_content"] = event_content_diffs == 0

    # Event reconciliation: every event associated with a session must appear in that session.
    session_event_consistent = True
    reconciled_ids: list[str] = []
    expected_membership: dict[str, set[str]] = {}
    for session_id, session in snapshot["sessions"].items():
        expected_membership[session_id] = {
            event.get("event_id") for event in (session.get("events") or [])
            if isinstance(event, dict) and event.get("event_id")
        }
    for event in snapshot["activity"]:
        if not isinstance(event, dict):
            continue
        session_id = event.get("session_id")
        if session_id in expected_membership and event.get("event_id") not in expected_membership[session_id]:
            if event.get("event_id"):
                reconciled_ids.append(event["event_id"])
                expected_membership[session_id].add(event["event_id"])
    for event in db_events:
        session_id = event.get("session_id")
        if session_id in db_sessions and event["event_id"] not in {
            item["event_id"] for item in db_sessions[session_id].get("events", [])
        }:
            session_event_consistent = False
            _append_difference(
                differences, "session_events", session_id, "inconsistent",
                f"session is missing event {event['event_id']}",
            )
    for session_id, session in db_sessions.items():
        source_ids = {
            event.get("event_id") for event in snapshot["sessions"].get(session_id, {}).get("events", [])
            if isinstance(event, dict) and event.get("event_id")
        }
        db_ids = {event["event_id"] for event in session.get("events", [])}
        # Added events must be backed by activity events carrying the same session_id.
        for event_id in db_ids - source_ids:
            activity_event = next(
                (item for item in snapshot["activity"] if item.get("event_id") == event_id), None
            )
            if activity_event is None or activity_event.get("session_id") != session_id:
                session_event_consistent = False
                _append_difference(
                    differences, "session_events", session_id, "inconsistent",
                    f"session contains event {event_id} absent from legacy session and activity inputs",
                )
        for event_id in source_ids - db_ids:
            session_event_consistent = False
            _append_difference(
                differences, "session_events", session_id, "source_only",
                f"legacy session event {event_id} missing from database session",
            )
    checks["session_event_ids"] = session_event_consistent

    # Current session pointer.
    source_pointer = snapshot["current"]
    db_pointer = store.get_current_session_pointer()
    pointer_diff = db_pointer != source_pointer
    if pointer_diff:
        _append_difference(
            differences, "current_session", "active", "changed",
            f"legacy {source_pointer!r} differs from database {db_pointer!r}",
        )
    checks["current_session"] = not pointer_diff
    # Every current pointer must resolve to an existing session.
    pointer_valid = True
    active = db_pointer.get("active")
    if active:
        session = store.get_session(active.get("id"))
        if session is None:
            pointer_valid = False
            _append_difference(
                differences, "current_session", "active", "inconsistent",
                "current session pointer references a missing session",
            )
    checks["current_session_pointer"] = pointer_valid

    # Lesson preflights: DB-authoritative records with no legacy JSON input.
    preflights_normalized_ok = True
    preflight_rows = []
    with store._read_connection() as repo:
        preflight_rows = repo.conn.execute(
            "SELECT * FROM preflights ORDER BY target, version"
        ).fetchall()
        for row in preflight_rows:
            try:
                payload = json.loads(row["data"])
            except (TypeError, json.JSONDecodeError):
                payload = None
            expected_fingerprint = None
            if isinstance(payload, dict) and isinstance(payload.get("context_checksums"), dict):
                expected_fingerprint = data_checksum({
                    "target": row["target"],
                    "depth": row["depth"],
                    "schema_version": row["schema_version"],
                    "checksums": payload["context_checksums"],
                })
            if (
                not isinstance(payload, dict)
                or payload.get("preflight_id") != row["preflight_id"]
                or payload.get("target") != row["target"]
                or payload.get("version") != row["version"]
                or payload.get("schema_version") != row["schema_version"]
                or payload.get("depth") != row["depth"]
                or payload.get("fingerprint") != row["fingerprint"]
                or payload.get("recorded_at") != row["created_at"]
                or expected_fingerprint != row["fingerprint"]
                or data_checksum(payload) != row["payload_checksum"]
            ):
                preflights_normalized_ok = False
                _append_difference(
                    differences, "preflight", str(row["preflight_id"]), "inconsistent",
                    "normalized preflight row disagrees with versioned payload",
                )
    checks["preflights_normalized"] = preflights_normalized_ok

    # Content status quarantine registry and verification audit tables.
    content_normalized_ok = True
    content_count = 0
    with store._read_connection() as repo:
        try:
            content_rows = repo.conn.execute(
                "SELECT * FROM content_items ORDER BY content_id"
            ).fetchall()
        except sqlite3.Error:
            content_rows = []
            content_normalized_ok = False
            _append_difference(
                differences, "content_items", "table", "inconsistent",
                "content_items table is unavailable or unreadable",
            )
        content_count = len(content_rows)
        for row in content_rows:
            try:
                payload = json.loads(row["data"])
                sources = json.loads(row["sources_json"])
            except (TypeError, json.JSONDecodeError):
                payload = None
                sources = None
            if (
                not isinstance(payload, dict)
                or not isinstance(sources, list)
                or not row["content_id"]
                or not row["content_type"]
                or not row["target"]
                or row["status"] not in {"draft", "approved", "quarantined", "stale"}
                or not row["created_at"]
                or not row["updated_at"]
                or (row["status"] == "stale" and not row["stale_by_correction"])
                or (row["status"] == "approved" and not row["review_identity"])
            ):
                content_normalized_ok = False
                _append_difference(
                    differences, "content_items", str(row["content_id"]), "inconsistent",
                    "normalized content item row is malformed",
                )
            else:
                binding = payload.get("knowledge_pack") if isinstance(payload.get("knowledge_pack"), dict) else None
                expected_pack_id = binding.get("pack_id") if binding else None
                expected_pack_revision = binding.get("revision") if binding else None
                expected_pack_digest = binding.get("digest") if binding else None
                if (
                    row["pack_id"] != expected_pack_id
                    or row["pack_revision"] != expected_pack_revision
                    or row["pack_digest"] != expected_pack_digest
                ):
                    content_normalized_ok = False
                    _append_difference(
                        differences, "content_items", str(row["content_id"]), "inconsistent",
                        "normalized content pack provenance columns disagree with payload",
                    )
        try:
            finding_rows = repo.conn.execute(
                "SELECT * FROM verification_findings ORDER BY finding_id"
            ).fetchall()
        except sqlite3.Error:
            finding_rows = []
            content_normalized_ok = False
            _append_difference(
                differences, "verification_findings", "table", "inconsistent",
                "verification_findings table is unavailable or unreadable",
            )
        for row in finding_rows:
            try:
                affected = json.loads(row["affected_artifacts_json"])
                payload = json.loads(row["data"])
            except (TypeError, json.JSONDecodeError):
                affected = None
                payload = None
            if (
                not isinstance(payload, dict)
                or not isinstance(affected, list)
                or row["severity"] not in {"high", "medium", "low", "info"}
                or row["status"] not in {"open", "resolved"}
                or not row["reviewer_identity"]
                or not row["created_at"]
                or (row["status"] == "resolved" and (not row["resolution"] or not row["resolved_at"]))
                or (row["status"] == "open" and row["resolved_at"])
            ):
                content_normalized_ok = False
                _append_difference(
                    differences, "verification_findings", str(row["finding_id"]), "inconsistent",
                    "normalized verification finding row is malformed",
                )
        try:
            run_rows = repo.conn.execute(
                "SELECT * FROM verification_runs ORDER BY rowid"
            ).fetchall()
        except sqlite3.Error:
            run_rows = []
            content_normalized_ok = False
            _append_difference(
                differences, "verification_runs", "table", "inconsistent",
                "verification_runs table is unavailable or unreadable",
            )
        for row in run_rows:
            try:
                payload = json.loads(row["data"])
            except (TypeError, json.JSONDecodeError):
                payload = None
            if (
                not isinstance(payload, dict)
                or payload.get("verification_id") != row["verification_id"]
                or payload.get("session_id") != row["session_id"]
                or payload.get("status") != row["status"]
                or bool(payload.get("verified")) != bool(row["verified"])
                or bool(payload.get("override")) != bool(row["override"])
                or payload.get("override_reason") != row["override_reason"]
                or payload.get("override_maintainer") != row["override_maintainer"]
                or payload.get("override_at") != row["override_at"]
                or (row["override"] and row["verified"])
                or (row["override"] and not (row["override_reason"] and row["override_maintainer"]))
            ):
                content_normalized_ok = False
                _append_difference(
                    differences, "verification_runs", str(row["verification_id"]), "inconsistent",
                    "normalized verification run row disagrees with payload",
                )
        try:
            correction_rows = repo.conn.execute(
                "SELECT * FROM corrections ORDER BY rowid"
            ).fetchall()
        except sqlite3.Error:
            correction_rows = []
            content_normalized_ok = False
            _append_difference(
                differences, "corrections", "table", "inconsistent",
                "corrections table is unavailable or unreadable",
            )
        for row in correction_rows:
            try:
                payload = json.loads(row["data"])
                affected_targets = json.loads(row["affected_targets_json"])
            except (TypeError, json.JSONDecodeError):
                payload = None
                affected_targets = None
            if (
                not isinstance(payload, dict)
                or not isinstance(affected_targets, list)
                or payload.get("correction_id") != row["correction_id"]
                or payload.get("created_at") != row["created_at"]
                or payload.get("actor") != row["actor"]
                or payload.get("reason") != row["reason"]
                or payload.get("affected_targets") != affected_targets
            ):
                content_normalized_ok = False
                _append_difference(
                    differences, "corrections", str(row["correction_id"]), "inconsistent",
                    "normalized correction row disagrees with payload",
                )
        try:
            misconception_rows = repo.conn.execute(
                "SELECT * FROM misconceptions ORDER BY misconception_id"
            ).fetchall()
        except sqlite3.Error:
            misconception_rows = []
            content_normalized_ok = False
            _append_difference(
                differences, "misconceptions", "table", "inconsistent",
                "misconceptions table is unavailable or unreadable",
            )
        for row in misconception_rows:
            try:
                payload = json.loads(row["data"])
            except (TypeError, json.JSONDecodeError):
                payload = None
            if (
                not isinstance(payload, dict)
                or payload.get("misconception_id") != row["misconception_id"]
                or payload.get("target") != row["target"]
                or payload.get("status") != row["status"]
                or payload.get("text") != row["text"]
            ):
                content_normalized_ok = False
                _append_difference(
                    differences, "misconceptions", str(row["misconception_id"]), "inconsistent",
                    "normalized misconception row disagrees with payload",
                )
    checks["content_items_normalized"] = content_normalized_ok

    # Glossary terminology reconciliation audit rows (schema v8, DB-authoritative).
    glossary_reconciliations_ok = True
    glossary_reconciliation_count = 0
    with store._read_connection() as repo:
        try:
            reconciliation_rows = repo.conn.execute(
                "SELECT * FROM glossary_reconciliations ORDER BY reconciliation_id"
            ).fetchall()
        except sqlite3.Error:
            reconciliation_rows = []
            glossary_reconciliations_ok = False
            _append_difference(
                differences, "glossary_reconciliations", "table", "inconsistent",
                "glossary_reconciliations table is unavailable or unreadable",
            )
        glossary_reconciliation_count = len(reconciliation_rows)
        for row in reconciliation_rows:
            try:
                payload = json.loads(row["data"])
            except (TypeError, json.JSONDecodeError):
                payload = None
            if (
                not isinstance(payload, dict)
                or payload.get("reconciliation_id") != row["reconciliation_id"]
                or payload.get("created_at") != row["created_at"]
                or payload.get("trigger") != row["trigger"]
                or payload.get("actor") != row["actor"]
                or payload.get("reason") != row["reason"]
                or int(payload.get("schema_version") or 0) != row["schema_version"]
                or bool(payload.get("applied")) != bool(row["applied"])
                or int(payload.get("archived_cards", 0) or 0) != row["archived_cards"]
                or int(payload.get("created_cards", 0) or 0) != row["created_cards"]
                or int(payload.get("cleared_links", 0) or 0) != row["cleared_links"]
                or int(payload.get("updated_terms", 0) or 0) != row["updated_terms"]
                or int(payload.get("changes_count", 0) or 0) != row["changes_count"]
            ):
                glossary_reconciliations_ok = False
                _append_difference(
                    differences, "glossary_reconciliations", str(row["reconciliation_id"]),
                    "inconsistent", "normalized glossary reconciliation row disagrees with payload",
                )
    checks["glossary_reconciliations_normalized"] = glossary_reconciliations_ok

    # Project-health backfill audit rows (schema v9, DB-authoritative).
    health_backfill_ok = True
    health_backfill_count = 0
    with store._read_connection() as repo:
        try:
            health_rows = repo.conn.execute(
                "SELECT * FROM health_backfill_runs ORDER BY run_id"
            ).fetchall()
        except sqlite3.Error:
            health_rows = []
            health_backfill_ok = False
            _append_difference(
                differences, "health_backfill_runs", "table", "inconsistent",
                "health_backfill_runs table is unavailable or unreadable",
            )
        health_backfill_count = len(health_rows)
        for row in health_rows:
            try:
                payload = json.loads(row["data"])
                details = json.loads(row["details_json"])
            except (TypeError, json.JSONDecodeError):
                payload = None
                details = None
            if (
                not isinstance(payload, dict)
                or not isinstance(details, dict)
                or payload.get("run_id") != row["run_id"]
                or payload.get("created_at") != row["created_at"]
                or payload.get("trigger") != row["trigger"]
                or payload.get("actor") != row["actor"]
                or payload.get("reason") != row["reason"]
                or int(payload.get("schema_version") or 0) != row["schema_version"]
                or bool(payload.get("applied")) != bool(row["applied"])
                or int(payload.get("events_created", 0) or 0) != row["events_created"]
                or int(payload.get("events_existing", 0) or 0) != row["events_existing"]
                or details.get("by_type") != (payload.get("by_type") or {})
                or details.get("skipped_existing") != (payload.get("skipped_existing") or {})
                or details.get("event_ids") != (payload.get("event_ids") or [])
            ):
                health_backfill_ok = False
                _append_difference(
                    differences, "health_backfill_runs", str(row["run_id"]), "inconsistent",
                    "normalized health backfill row disagrees with payload",
                )
    checks["health_backfill_runs_normalized"] = health_backfill_ok

    # Assessment evidence rows reconciled with progress history/events.
    db_policy = db_docs.get("policy") or {}
    try:
        expected_evidence, evidence_stats = build_evidence_records(
            db_progress, db_events, db_sessions and list(db_sessions.values()) or [],
            db_policy,
        )
    except (ValueError, KeyError, TypeError) as error:
        expected_evidence, evidence_stats = {}, {"evidence_count": 0}
        _append_difference(
            differences, "assessment_evidence", "build", "invalid",
            f"could not build expected assessment evidence: {error}",
        )
    expected_flat = []
    for subtopic_id, records in sorted(expected_evidence.items()):
        for position, record in enumerate(records):
            row = dict(record)
            row["subtopic_id"] = subtopic_id
            row["position"] = position
            expected_flat.append(row)
    db_evidence = store.get_assessment_evidence()
    evidence_diffs: list[dict] = []
    evidence_keys = (
        "evidence_id", "session_id", "timestamp", "score", "kind", "context",
        "concept", "concepts", "independence", "unseen_scenario", "follow_up",
        "hints", "answer_summary", "teaching_session_id", "teaching_timestamp",
        "teaching_source", "delayed", "retention_credit", "prepared_eligible",
        "legacy_mapped",
    )
    if len(db_evidence) != len(expected_flat):
        evidence_diffs.append({
            "area": "assessment_evidence", "id": "count", "kind": "inconsistent",
            "detail": f"assessment_evidence rows {len(db_evidence)} != expected {len(expected_flat)}",
        })
    actual_sorted = sorted(db_evidence, key=lambda row: (str(row.get("subtopic_id")), int(row.get("position", -1))))
    for actual, wanted in zip(actual_sorted, expected_flat):
        for key in evidence_keys:
            if actual.get(key) != wanted.get(key):
                evidence_diffs.append({
                    "area": "assessment_evidence",
                    "id": f"{wanted['subtopic_id']}/{wanted['position']}",
                    "kind": "inconsistent",
                    "detail": f"assessment_evidence field {key} disagrees with history mapping",
                })
                break
    evidence_normalized_ok = True
    with store._read_connection() as repo:
        rows = repo.conn.execute(
            "SELECT subtopic_id, position, evidence_id, context, concept, independence, follow_up, "
            "unseen_scenario, delayed, retention_credit, prepared_eligible, legacy_mapped, data "
            "FROM assessment_evidence ORDER BY subtopic_id, position"
        ).fetchall()
        if len(rows) != len(expected_flat):
            evidence_normalized_ok = False
        row_map = {(row["subtopic_id"], int(row["position"])): row for row in rows}
        for wanted in expected_flat:
            row = row_map.get((wanted["subtopic_id"], wanted["position"]))
            unseen = wanted.get("unseen_scenario")
            expected_unseen = None if unseen is None else (1 if unseen else 0)
            if row is None or (
                row["context"] != wanted.get("context")
                or row["concept"] != wanted.get("concept")
                or row["independence"] != wanted.get("independence")
                or row["follow_up"] != wanted.get("follow_up")
                or row["unseen_scenario"] != expected_unseen
                or int(row["delayed"]) != (1 if wanted.get("delayed") else 0)
                or int(row["retention_credit"]) != (1 if wanted.get("retention_credit") else 0)
                or int(row["prepared_eligible"]) != (1 if wanted.get("prepared_eligible") else 0)
                or int(row["legacy_mapped"]) != (1 if wanted.get("legacy_mapped") else 0)
                or json.loads(row["data"]) != wanted
            ):
                evidence_normalized_ok = False
                evidence_diffs.append({
                    "area": "assessment_evidence",
                    "id": f"{wanted['subtopic_id']}/{wanted['position']}",
                    "kind": "inconsistent",
                    "detail": "normalized assessment_evidence columns disagree with payload",
                })
                break
    _recompute_ok = True
    with store._read_connection() as repo:
        try:
            recomputation_rows = repo.conn.execute(
                "SELECT * FROM assessment_recomputations ORDER BY rowid"
            ).fetchall()
        except sqlite3.Error:
            recomputation_rows = []
            _recompute_ok = False
            _append_difference(
                differences, "assessment_recomputations", "table", "inconsistent",
                "assessment_recomputations table is unavailable or unreadable",
            )
        seen_runs = set()
        for row in recomputation_rows:
            try:
                payload = json.loads(row["data"])
            except (TypeError, json.JSONDecodeError):
                payload = None
            if (
                not isinstance(payload, dict)
                or row["run_id"] in seen_runs
                or payload.get("run_id") != row["run_id"]
                or payload.get("run_at") != row["run_at"]
                or payload.get("mapping_version") != row["mapping_version"]
                or payload.get("policy_fingerprint") != row["policy_fingerprint"]
                or payload.get("records_fingerprint") != row["records_fingerprint"]
                or payload.get("trigger") != row["trigger"]
                or int(payload.get("subtopic_count", -1)) != int(row["subtopic_count"])
                or int(payload.get("evidence_count", -1)) != int(row["evidence_count"])
                or int(payload.get("legacy_mapped_count", -1)) != int(row["legacy_mapped_count"])
                or int(payload.get("changed_count", -1)) != int(row["changed_count"])
                or json.loads(row["contexts_json"]) != payload.get("contexts")
                or json.loads(row["changes_json"]) != payload.get("changes")
                or json.loads(row["summary_json"]) != payload.get("summary")
            ):
                _recompute_ok = False
                _append_difference(
                    differences, "assessment_recomputations", str(row["run_id"]), "inconsistent",
                    "normalized recomputation row disagrees with audit payload",
                )
            seen_runs.add(row["run_id"])
    differences.extend(evidence_diffs)
    checks["assessment_evidence"] = not evidence_diffs
    checks["assessment_evidence_normalized"] = evidence_normalized_ok and not evidence_diffs
    checks["assessment_recomputations_normalized"] = _recompute_ok

    # Reviewed knowledge pack normalized rows, digests, and export view parity.
    knowledge_packs_ok = True
    knowledge_pack_export_ok = True
    pack_count = 0
    revision_count = 0
    review_count = 0
    with store._read_connection() as repo:
        try:
            pack_rows = repo.conn.execute(
                "SELECT * FROM knowledge_packs ORDER BY pack_id"
            ).fetchall()
            revision_rows = repo.conn.execute(
                "SELECT * FROM knowledge_pack_revisions ORDER BY pack_id, revision"
            ).fetchall()
            review_rows = repo.conn.execute(
                "SELECT * FROM knowledge_pack_reviews ORDER BY review_id"
            ).fetchall()
            claim_rows = repo.conn.execute(
                "SELECT * FROM knowledge_pack_claims ORDER BY pack_id, revision, position"
            ).fetchall()
            dependency_rows = repo.conn.execute(
                "SELECT * FROM knowledge_pack_dependencies ORDER BY pack_id, revision, position"
            ).fetchall()
        except sqlite3.Error:
            pack_rows = revision_rows = review_rows = claim_rows = dependency_rows = []
            knowledge_packs_ok = False
            _append_difference(
                differences, "knowledge_packs", "table", "inconsistent",
                "knowledge pack tables are unavailable or unreadable",
            )
        pack_count = len(pack_rows)
        revision_count = len(revision_rows)
        review_count = len(review_rows)
        for row in pack_rows:
            try:
                payload = json.loads(row["data"])
            except (TypeError, json.JSONDecodeError):
                payload = None
            if (
                not isinstance(payload, dict)
                or payload.get("pack_id") != row["pack_id"]
                or payload.get("target") != row["target"]
                or payload.get("active_revision") != row["active_revision"]
                or int(payload.get("latest_revision") or 0) != int(row["latest_revision"])
                or payload.get("status") != row["status"]
                or row["status"] not in {"draft", "reviewed", "active", "stale", "quarantined", "superseded"}
            ):
                knowledge_packs_ok = False
                _append_difference(
                    differences, "knowledge_packs", str(row["pack_id"]), "inconsistent",
                    "normalized knowledge pack row disagrees with payload",
                )
        for row in revision_rows:
            try:
                payload = json.loads(row["data"])
                source_checksums = json.loads(row["source_checksums_json"])
            except (TypeError, json.JSONDecodeError):
                payload = None
                source_checksums = None
            # Lazy import to keep migration module dependencies acyclic.
            from .knowledge_packs import pack_content_digest, pack_revision_digest
            if not isinstance(payload, dict):
                knowledge_packs_ok = False
                _append_difference(
                    differences, "knowledge_pack_revisions", f"{row['pack_id']} r{row['revision']}", "inconsistent",
                    "normalized knowledge pack revision payload is unreadable",
                )
            else:
                expected_content = pack_content_digest(payload)
                expected_digest = pack_revision_digest(
                    row["pack_id"], row["target"], int(row["revision"]), expected_content
                )
                if (
                    payload.get("pack_id") != row["pack_id"]
                    or payload.get("target") != row["target"]
                    or int(payload.get("revision") or 0) != int(row["revision"])
                    or payload.get("status") != row["status"]
                    or payload.get("author") != row["author"]
                    or payload.get("content_digest") != row["content_digest"]
                    or payload.get("digest") != row["digest"]
                    or row["content_digest"] != expected_content
                    or row["digest"] != expected_digest
                    or payload.get("curriculum_fingerprint") != row["curriculum_fingerprint"]
                    or payload.get("valid_until") != row["valid_until"]
                    or payload.get("reviewed_at") != row["reviewed_at"]
                    or payload.get("published_at") != row["published_at"]
                    or payload.get("superseded_at") != row["superseded_at"]
                    or payload.get("stale_at") != row["stale_at"]
                    or payload.get("stale_reason") != row["stale_reason"]
                    or payload.get("stale_by_correction") != row["stale_by_correction"]
                    or not isinstance(source_checksums, dict)
                    or source_checksums != (payload.get("source_checksums") or {})
                ):
                    knowledge_packs_ok = False
                    _append_difference(
                        differences, "knowledge_pack_revisions",
                        f"{row['pack_id']} r{row['revision']}", "inconsistent",
                        "normalized knowledge pack revision row disagrees with payload/digest",
                    )
            # Child rows.
            try:
                if payload is not None:
                    claims = payload.get("claims") or []
                    deps = payload.get("dependencies") or []
                    stored_claims = repo.conn.execute(
                        "SELECT * FROM knowledge_pack_claims WHERE pack_id = ? AND revision = ? ORDER BY position",
                        (row["pack_id"], row["revision"]),
                    ).fetchall()
                    if len(stored_claims) != len(claims):
                        knowledge_packs_ok = False
                        _append_difference(
                            differences, "knowledge_pack_claims",
                            f"{row['pack_id']} r{row['revision']}", "inconsistent",
                            "normalized claim rows count disagrees with revision payload",
                        )
                    for claim_row, claim in zip(stored_claims, claims):
                        if not isinstance(claim, dict) or (
                            claim_row["claim_id"] != claim.get("claim_id")
                            or claim_row["claim_type"] != claim.get("claim_type")
                            or claim_row["statement"] != claim.get("statement")
                            or json.loads(claim_row["scope_json"]) != (claim.get("scope") or {})
                            or json.loads(claim_row["source_ids_json"]) != (claim.get("source_ids") or [])
                            or json.loads(claim_row["locators_json"]) != (claim.get("locators") or [])
                        ):
                            knowledge_packs_ok = False
                            _append_difference(
                                differences, "knowledge_pack_claims", str(claim_row["claim_id"]), "inconsistent",
                                "normalized claim row disagrees with revision payload",
                            )
                    stored_deps = repo.conn.execute(
                        "SELECT * FROM knowledge_pack_dependencies WHERE pack_id = ? AND revision = ? ORDER BY position",
                        (row["pack_id"], row["revision"]),
                    ).fetchall()
                    if len(stored_deps) != len(deps):
                        knowledge_packs_ok = False
                        _append_difference(
                            differences, "knowledge_pack_dependencies",
                            f"{row['pack_id']} r{row['revision']}", "inconsistent",
                            "normalized dependency rows count disagrees with revision payload",
                        )
                    for dep_row, dep in zip(stored_deps, deps):
                        if not isinstance(dep, dict) or (
                            dep_row["relation"] != (dep.get("relation") or "related")
                            or dep_row["target"] != dep.get("target")
                            or dep_row["dep_pack_id"] != (dep.get("pack_id") or dep.get("target"))
                            or dep_row["dep_revision"] != dep.get("revision")
                            or dep_row["dep_digest"] != dep.get("digest")
                        ):
                            knowledge_packs_ok = False
                            _append_difference(
                                differences, "knowledge_pack_dependencies", str(dep_row["dep_pack_id"]), "inconsistent",
                                "normalized dependency row disagrees with revision payload",
                            )
            except sqlite3.Error:
                knowledge_packs_ok = False
                _append_difference(
                    differences, "knowledge_pack_claims", "table", "inconsistent",
                    "normalized knowledge pack child tables are unreadable",
                )
        for row in review_rows:
            try:
                payload = json.loads(row["data"])
                findings = json.loads(row["findings_json"])
            except (TypeError, json.JSONDecodeError):
                payload = None
                findings = None
            if (
                not isinstance(payload, dict)
                or not isinstance(findings, list)
                or payload.get("review_id") != row["review_id"]
                or payload.get("pack_id") != row["pack_id"]
                or int(payload.get("revision") or 0) != int(row["revision"])
                or payload.get("content_digest") != row["content_digest"]
                or payload.get("decision") != row["decision"]
                or payload.get("reviewed_at") != row["reviewed_at"]
                or row["decision"] not in {"approve", "reject", "changes_requested"}
                or not row["reviewer_identity"]
                or findings != (payload.get("findings") or [])
            ):
                knowledge_packs_ok = False
                _append_difference(
                    differences, "knowledge_pack_reviews", str(row["review_id"]), "inconsistent",
                    "normalized knowledge pack review row disagrees with payload",
                )
        try:
            from .knowledge_packs import export_knowledge_packs_document
            expected_pack_export = export_knowledge_packs_document(repo)
        except Exception:
            expected_pack_export = None
        if expected_pack_export is not None:
            export_path = root / "knowledge_packs" / "export.json"
            if expected_pack_export.get("packs"):
                if not export_path.is_file():
                    knowledge_pack_export_ok = False
                    _append_difference(
                        differences, "knowledge_pack_export", "knowledge_packs/export.json", "missing",
                        "knowledge pack export view is missing; run research render",
                    )
                else:
                    try:
                        current_export = load_json(export_path)
                    except Exception:
                        current_export = None
                    if current_export != expected_pack_export:
                        knowledge_pack_export_ok = False
                        _append_difference(
                            differences, "knowledge_pack_export", "knowledge_packs/export.json", "changed",
                            "knowledge pack export view differs from authoritative database",
                        )
            elif export_path.is_file():
                try:
                    current_export = load_json(export_path)
                except Exception:
                    current_export = None
                if current_export != expected_pack_export:
                    knowledge_pack_export_ok = False
                    _append_difference(
                        differences, "knowledge_pack_export", "knowledge_packs/export.json", "changed",
                        "knowledge pack export view differs from authoritative database",
                    )
    checks["knowledge_packs_normalized"] = knowledge_packs_ok
    checks["knowledge_pack_export_fresh"] = knowledge_pack_export_ok
    if not knowledge_packs_ok:
        checks["knowledge_packs"] = False
    if not knowledge_pack_export_ok:
        checks["knowledge_pack_export"] = False

    if not health_backfill_ok:
        checks["health_backfill_runs_normalized"] = False

    # Referential/duplicate event checks.
    unique_events = len(db_event_ids) == len(set(db_event_ids))
    checks["event_ids_unique"] = unique_events
    if not unique_events:
        _append_difference(differences, "events", "event_id", "duplicate", "duplicate event IDs present")
    checks["schema_integrity"] = (
        not store.integrity_check() and preflights_normalized_ok and content_normalized_ok
        and glossary_reconciliations_ok and health_backfill_ok
    )

    counts = {
        "documents": len(db_docs),
        "subtopics": len(db_subtopics),
        "progress_history": expected_history,
        "milestones": sum(len(gates) for gates in db_milestones.values()),
        "milestone_attempts": expected_attempts,
        "flashcards": len(db_cards),
        "glossaries": len(db_glossaries),
        "glossary_terms": sum(len(data.get("terms") or []) for data in db_glossaries.values()),
        "sessions": len(db_sessions),
        "events": len(db_events),
        "preflights": len(preflight_rows),
        "assessment_evidence": len(db_evidence),
        "assessment_recomputations": len(store.list_assessment_recomputations()),
        "content_items": content_count,
        "glossary_reconciliations": glossary_reconciliation_count,
        "health_backfill_runs": health_backfill_count,
        "health_events": sum(
            1 for event in db_events
            if event.get("type") in {
                "technical_correction", "claim_or_content_rejected",
                "prerequisite_repair", "learner_overload", "scope_preview",
                "assessment_override", "session_overrun", "tool_failure",
                "verification_failure",
            }
        ),
        "sources": source_count,
        "knowledge_packs": pack_count,
        "knowledge_pack_revisions": revision_count,
        "knowledge_pack_reviews": review_count,
        "verification_runs": len(store.list_verification_runs()),
        "verification_findings": len(store.list_findings()),
        "corrections": len(store.list_corrections()),
        "misconceptions": len(store.list_misconceptions()),
        "current_session": 1 if db_pointer.get("active") else 0,
    }
    return {
        "ok": all(checks.values()) and not differences,
        "checks": checks,
        "differences": differences,
        "difference_count": len(differences),
        "counts": counts,
        "reconciled": {
            "session_events_reconciled_from_activity": sorted(set(reconciled_ids)),
        },
    }


def _record_migration_run(store: StudyStore, report: dict) -> None:
    row = {}
    try:
        conn = sqlite3.connect(str(store.db_path), timeout=30)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout = 30000")
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT INTO migration_runs(run_at, mode, schema_version, inserted, skipped, differences, "
                "parity_ok, transaction_id, state_version, report) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    iso(now_utc()), report.get("mode", "migrate"), report.get("schema_version", 0),
                    report.get("inserted_total", 0), report.get("skipped_total", 0),
                    report.get("difference_count", 0), 1 if report.get("parity", {}).get("ok") else 0,
                    report.get("transaction_id"), report.get("state_version"),
                    canonical_json(report),
                ),
            )
            conn.commit()
        finally:
            conn.close()
    except sqlite3.Error:
        # Audit logging must never make a successful migration fail.
        return


def _reconcile_store_glossary(store: StudyStore, *, trigger: str, reason: str) -> tuple[dict, dict | None]:
    """Run audited glossary reconciliation transactionally on an open store."""

    class _NoGlossaryChanges(Exception):
        def __init__(self, report: dict):
            super().__init__("no glossary reconciliation changes")
            self.report = report

    from .glossary import reconcile_glossary_repository

    def callback(tx):
        report = reconcile_glossary_repository(
            tx, actor="schema_migration", reason=reason, trigger=trigger, persist=True,
        )
        if not report.get("applied"):
            raise _NoGlossaryChanges(report)
        return report

    try:
        commit = store.execute_transaction("glossary_reconcile", callback)
    except _NoGlossaryChanges as noop:
        return noop.report, None
    report = dict(commit["result"])
    report["transaction_id"] = commit["transaction_id"]
    report["state_version"] = commit["state_version"]
    return report, commit


def _write_generated_health_view(store: StudyStore, root: Path) -> None:
    """Regenerate deterministic project-health views from authoritative state."""

    from .health import generate_project_health_files
    with store._read_connection() as repo:
        policy_doc = repo.get_document("policy") or {}
        curriculum_doc = repo.get_document("curriculum")
        generate_project_health_files(root, repo, curriculum_doc, policy_doc)


def bootstrap_database(root: Path, db_path: Path | None = None) -> dict:
    """Create a fresh database from legacy JSON atomically (temp file + rename)."""

    root = Path(root)
    target = Path(db_path) if db_path is not None else root / DEFAULT_DB_RELATIVE
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        return {"initialized": False, "database": str(target)}
    temp = target.parent / f".{target.name}.{uuid.uuid4().hex[:12]}.tmp"
    sidecars = [Path(str(temp) + "-wal"), Path(str(temp) + "-shm")]
    try:
        temp_store = StudyStore(root, initialize=False, db_path=temp)
        temp_store.apply_migrations(backfill_sources=False)
        import_result = _import_into_store(temp_store, root)
        parity = parity_report(root, store=temp_store)
        if not parity["ok"]:
            summary = "; ".join(
                f"{item.get('area')}:{item.get('id')} {item.get('kind')}"
                for item in parity["differences"][:5]
            )
            raise ValueError(f"initial migration parity failed before cutover: {summary}")
        differences = list(import_result["differences"])
        seen = {
            (item.get("area"), item.get("id"), item.get("kind"), item.get("detail"))
            for item in differences
        }
        for item in parity["differences"]:
            key = (item.get("area"), item.get("id"), item.get("kind"), item.get("detail"))
            if key not in seen:
                differences.append(item)
                seen.add(key)
        report = {
            "mode": "initial",
            "database": str(target.relative_to(root)),
            "schema_version": temp_store.schema_version(),
            "state_version": import_result.get("state_version"),
            "transaction_id": import_result.get("transaction_id"),
            "inserted": import_result["inserted"],
            "skipped": import_result["skipped"],
            "inserted_total": import_result["inserted_total"],
            "skipped_total": import_result["skipped_total"],
            "differences": differences,
            "difference_count": len(differences),
            "reconciled": import_result["reconciled"],
            "evidence_mapping": import_result.get("evidence_mapping"),
            "source_checksums": import_result["source_checksums"],
            "parity": parity,
            "initialized": True,
            "original_json_untouched": True,
        }
        _record_migration_run(temp_store, report)
        # Checkpoint WAL before moving the database file.
        temp_store.checkpoint()
        if target.exists():
            # Another process won the initialization race.
            for path in [temp, *sidecars]:
                if path.exists():
                    path.unlink()
            return {"initialized": False, "database": str(target)}
        os.replace(temp, target)
        for path in sidecars:
            if path.exists():
                path.unlink()
        # Schema v8 automatic glossary reconciliation for fresh legacy imports.
        # The initial parity check above runs before reconciliation so original
        # legacy inputs remain the comparison source until cutover; when legacy
        # recognise terms need reconciliation, the audit transaction updates the
        # authoritative DB and refreshes derived compatibility exports.
        if target.resolve() == (root / DEFAULT_DB_RELATIVE).resolve():
            post_store = StudyStore(root)
            reconciliation, commit = _reconcile_store_glossary(
                post_store,
                trigger="initial_migration",
                reason="automatic glossary terminology reconciliation during initial migration",
            )
            if commit is not None:
                from .exports import export_store
                export_store(
                    post_store, root=root, scopes=("cards", "glossaries", "activity"),
                )
                report["glossary_reconciliation"] = reconciliation
                report["state_version"] = commit["state_version"]
                parity = parity_report(root, store=post_store)
                report["parity"] = parity
                differences = list(report.get("differences") or [])
                seen = {
                    (item.get("area"), item.get("id"), item.get("kind"), item.get("detail"))
                    for item in differences
                }
                for item in parity.get("differences") or []:
                    key = (item.get("area"), item.get("id"), item.get("kind"), item.get("detail"))
                    if key not in seen:
                        differences.append(item)
                        seen.add(key)
                report["differences"] = differences
                report["difference_count"] = len(differences)
                _record_migration_run(post_store, report)
            # Generate deterministic project-health views from the newly
            # authoritative database (including rollback/re-migration).
            _write_generated_health_view(post_store, root)
        return report
    except Exception:
        for path in [temp, *sidecars]:
            try:
                if path.exists():
                    path.unlink()
            except OSError:
                pass
        raise


def verify_root(root: Path) -> dict:
    """Read-only parity verification against an existing DB (no DB or audit writes)."""

    root = Path(root)
    db_path = root / DEFAULT_DB_RELATIVE
    started_at = iso(now_utc())
    latest_schema = max(version for version, _, _ in SCHEMA_MIGRATIONS)
    if not db_path.exists():
        differences = [{
            "area": "database",
            "id": str(DEFAULT_DB_RELATIVE),
            "kind": "missing",
            "detail": "authoritative database does not exist; run migration without --check first",
        }]
        parity = {
            "ok": False,
            "checks": {"database_exists": False},
            "differences": differences,
            "difference_count": len(differences),
            "counts": {},
            "reconciled": {},
        }
        return {
            "mode": "check",
            "database": str(DEFAULT_DB_RELATIVE),
            "schema_version": 0,
            "state_version": 0,
            "transaction_id": None,
            "inserted": {},
            "skipped": {},
            "inserted_total": 0,
            "skipped_total": 0,
            "differences": differences,
            "difference_count": len(differences),
            "reconciled": {},
            "source_checksums": _source_checksums(root),
            "parity": parity,
            "initialized": False,
            "original_json_untouched": True,
            "read_only": True,
            "started_at": started_at,
            "finished_at": iso(now_utc()),
            "inventory": inventory_documents(root),
        }

    # Verify a private copy so SQLite cannot create WAL/shm sidecars in the project.
    with tempfile.TemporaryDirectory(prefix="study-check-") as temporary:
        temp_db = Path(temporary) / "study.db"
        shutil.copy2(db_path, temp_db)
        for suffix in ("-wal", "-shm"):
            source_sidecar = Path(str(db_path) + suffix)
            if source_sidecar.exists():
                shutil.copy2(source_sidecar, Path(str(temp_db) + suffix))
        try:
            store = StudyStore(root, initialize=False, db_path=temp_db)
            parity = parity_report(root, store=store)
            schema_version = store.schema_version()
            state_version = store.state_version()
        except (sqlite3.Error, StoreError, OSError) as error:
            differences = [{
                "area": "database",
                "id": "state/study.db",
                "kind": "unreadable",
                "detail": str(error),
            }]
            parity = {
                "ok": False,
                "checks": {"database_readable": False},
                "differences": differences,
                "difference_count": len(differences),
                "counts": {},
                "reconciled": {},
            }
            schema_version = 0
            state_version = 0
        differences = list(parity.get("differences", []))
        if schema_version != latest_schema:
            difference = {
                "area": "schema",
                "id": "schema_migrations",
                "kind": "changed",
                "detail": f"database schema version {schema_version} != supported {latest_schema}",
            }
            differences.append(difference)
            parity = dict(parity)
            parity["differences"] = differences
            parity["difference_count"] = len(differences)
            parity["checks"] = dict(parity.get("checks", {}), schema_current=False)
            parity["ok"] = False
    report = {
        "mode": "check",
        "database": str(DEFAULT_DB_RELATIVE),
        "schema_version": schema_version,
        "state_version": state_version,
        "transaction_id": None,
        "inserted": {},
        "skipped": {},
        "inserted_total": 0,
        "skipped_total": 0,
        "differences": differences,
        "difference_count": len(differences),
        "reconciled": parity.get("reconciled", {}),
        "source_checksums": _source_checksums(root),
        "parity": parity,
        "initialized": False,
        "original_json_untouched": True,
        "read_only": True,
        "started_at": started_at,
        "finished_at": iso(now_utc()),
        "inventory": inventory_documents(root),
    }
    return report


def _run_evidence_recompute_transaction(store: StudyStore, policy: dict, *,
                                        force: bool = False,
                                        trigger: str = "migration") -> dict:
    class _NoEvidenceApply(Exception):
        def __init__(self, report: dict):
            super().__init__("no evidence changes")
            self.report = report

    def callback(tx):
        report = apply_evidence_recompute(tx, policy, trigger=trigger, force=force)
        if not report.get("applied"):
            raise _NoEvidenceApply(report)
        return report

    try:
        commit = store.execute_transaction("evidence_recompute", callback)
    except _NoEvidenceApply as noop:
        return noop.report
    result = dict(commit["result"])
    result["transaction_id"] = commit["transaction_id"]
    result["state_version"] = commit["state_version"]
    result["replayed"] = commit.get("replayed", False)
    return result


def migrate_root(root: Path, *, export_json: bool = False, backup_dir: Path | None = None,
                 export_output: Path | None = None, recompute_evidence: bool = False) -> dict:
    """Run idempotent backfill or report differences against an existing DB."""

    root = Path(root)
    db_path = root / DEFAULT_DB_RELATIVE
    started_at = iso(now_utc())
    if backup_dir is not None:
        _backup_legacy_inputs(root, Path(backup_dir))
    exported_files: list[str] | None = None
    if not db_path.exists():
        report = bootstrap_database(root)
        report["mode"] = "initial"
        if recompute_evidence:
            store = StudyStore(root)
            recompute = _run_evidence_recompute_transaction(
                store, store.get_document("policy") or {},
                force=True, trigger="migration",
            )
            report["evidence_recompute"] = recompute
            if recompute.get("applied"):
                report["state_version"] = recompute.get("state_version")
        if export_json:
            from .exports import export_store
            written = export_store(StudyStore(root), root=export_output or root)
            exported_files = [str(path) for path in written]
            report["exported_files"] = exported_files
    else:
        store = StudyStore(root)
        # Ensure schema is current before comparing.
        store.apply_migrations()
        import_result = _import_into_store(store, root)
        policy_document = store.get_document("policy") or {}
        recompute_report: dict = {
            "applied": False,
            "trigger": "migration",
            "skipped_reason": "not_requested",
            "idempotent": True,
        }
        if recompute_evidence or needs_evidence_mapping(store, policy_document):
            recompute_report = _run_evidence_recompute_transaction(
                store, policy_document, force=recompute_evidence, trigger="migration"
            )
        _write_generated_health_view(store, root)
        if export_json:
            from .exports import export_store
            written = export_store(store, root=export_output or root)
            exported_files = [str(path) for path in written]
        parity = parity_report(root, store=store)
        state_version = import_result.get("state_version")
        if recompute_report.get("applied"):
            state_version = recompute_report.get("state_version", state_version)
        report = {
            "mode": "incremental",
            "database": str(db_path.relative_to(root)),
            "schema_version": store.schema_version(),
            "state_version": state_version,
            "transaction_id": import_result.get("transaction_id"),
            "inserted": import_result["inserted"],
            "skipped": import_result["skipped"],
            "inserted_total": import_result["inserted_total"],
            "skipped_total": import_result["skipped_total"],
            "differences": import_result["differences"],
            "difference_count": len(import_result["differences"]),
            "reconciled": import_result["reconciled"],
            "evidence_mapping": import_result.get("evidence_mapping"),
            "evidence_recompute": recompute_report,
            "source_checksums": import_result["source_checksums"],
            "parity": parity,
            "initialized": False,
            "original_json_untouched": True,
        }
        if getattr(store, "glossary_reconcile_report", None) and store.glossary_reconcile_report.get("applied"):
            report["glossary_reconciliation"] = store.glossary_reconcile_report
        if exported_files is not None:
            report["exported_files"] = exported_files
        # Include parity-level differences in the reported difference count/details.
        if parity["differences"]:
            seen = {
                (item.get("area"), item.get("id"), item.get("kind"), item.get("detail"))
                for item in report["differences"]
            }
            for item in parity["differences"]:
                key = (item.get("area"), item.get("id"), item.get("kind"), item.get("detail"))
                if key not in seen:
                    report["differences"].append(item)
                    seen.add(key)
            report["difference_count"] = len(report["differences"])
        _record_migration_run(store, report)
    store = StudyStore(root)
    report["inventory"] = inventory_documents(root)
    report["schema_version"] = store.schema_version()
    report["started_at"] = started_at
    report["finished_at"] = iso(now_utc())
    if export_json and "exported_files" not in report:
        from .exports import export_store
        written = export_store(store, root=export_output or root)
        report["exported_files"] = [str(path) for path in written]
    return report


def _backup_legacy_inputs(root: Path, backup_dir: Path) -> list[str]:
    backup_dir.mkdir(parents=True, exist_ok=True)
    copied: list[str] = []
    candidates: list[Path] = []
    for relative in AUTHORITATIVE_STATE_FILES + CONFIGURATION_FILES:
        path = root / relative
        if path.exists() and path.is_file():
            candidates.append(path)
    for directory, pattern in ((root / "sessions", "**/*.json"), (root / "glossary", "*.json")):
        if directory.exists():
            candidates.extend(sorted(path for path in directory.glob(pattern) if path.is_file()))
    manifest = {}
    for path in sorted(set(candidates)):
        relative = path.relative_to(root)
        destination = backup_dir / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, destination)
        copied.append(str(relative))
        manifest[str(relative)] = data_checksum(path.read_text(encoding="utf-8"))
    write_json(backup_dir / "manifest.json", {"created_at": iso(now_utc()), "files": manifest})
    return copied
