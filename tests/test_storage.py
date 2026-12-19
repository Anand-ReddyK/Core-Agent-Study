import contextlib
import hashlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from study import (  # noqa: E402
    Study,
    StudyStore,
    blank_progress,
    export_store,
    main,
    migrate_root,
    parity_report,
    write_json,
)
from study_lib.migration import inventory_documents  # noqa: E402
from study_lib.store import SCHEMA_MIGRATIONS, StoreError  # noqa: E402
from tests.pack_fixtures import ensure_reviewed_pack  # noqa: E402

def _test_review_payload(study, decision="approve", findings=None, reviewer="test-fresh-reviewer"):
    session = study.current_session()
    return {
        "schema_version": 1,
        "session_id": session["id"],
        "reviewer": {
            "identity": reviewer,
            "kind": "fresh_read_only_agent",
            "fresh_context": True,
            "model": "test-fixture",
        },
        "decision": decision,
        "findings": findings or [],
    }


def finish_verified(study, summary, **kwargs):
    if kwargs.get("interrupted"):
        return study.finish(summary, **kwargs)
    current = study.current_session()
    if current and current.get("status") in {"active", "paused"}:
        study.verify_session(reviewer_result=_test_review_payload(study))
    return study.finish(summary, **kwargs)


def approve_content_for_test(study, content_id):
    return study.content_set_status(
        content_id, "approved", reviewer="test-reviewer", reason="test fixture approval"
    )


PROJECT = Path(__file__).resolve().parent.parent
TARGET = "db.foundations.purpose"
NEXT = "db.foundations.relational"


def quiet():
    return contextlib.redirect_stdout(io.StringIO())


def preflight_start(study, target):
    with quiet():
        ensure_reviewed_pack(study, target)
        study.preflight(target)
    return study.start("learn", [target])


def make_empty_project(root: Path) -> None:
    for name in ("curriculum.json", "policy.json", "resources.md"):
        shutil.copy(PROJECT / name, root / name)
    write_json(root / "state/progress.json", {"subtopics": {}, "milestones": {}})
    write_json(root / "state/current_session.json", {"active": None})
    write_json(root / "state/flashcards.json", {"cards": []})
    (root / "state/activity.jsonl").write_text("", encoding="utf-8")


def make_rich_fixture(root: Path) -> None:
    for name in ("curriculum.json", "policy.json", "resources.md"):
        shutil.copy(PROJECT / name, root / name)
    target_entry = blank_progress()
    target_entry.update({
        "mastery": 2.5,
        "confidence": 0.5,
        "study_sessions": 1,
        "assessments": 1,
        "last_studied_at": "2026-01-02T03:30:00Z",
        "last_assessed_at": "2026-01-02T03:20:00Z",
        "last_score": 2.5,
        "next_review_at": "2026-01-09T03:20:00Z",
        "recall_streak": 1,
        "total_hints": 1,
        "dimensions": {"recall": {"count": 1, "score": 2.5}},
        "history": [{
            "session_id": "legacy-session",
            "timestamp": "2026-01-02T03:20:00Z",
            "score": 2.5,
            "kind": "recall",
            "hints": 1,
        }],
    })
    archived_entry = blank_progress()
    archived_entry["archived"] = True
    archived_entry["history"] = [{
        "session_id": "legacy-session",
        "timestamp": "2026-01-01T00:00:00Z",
        "score": 1.0,
        "kind": "recall",
        "hints": 0,
    }]
    progress = {
        "schema_version": 1,
        "subtopics": {
            TARGET: target_entry,
            "db.old.archived": archived_entry,
        },
        "milestones": {
            "db": {
                "interview-ready": {
                    "passed": False,
                    "attempts": [{
                        "timestamp": "2026-01-02T04:00:00Z",
                        "session_id": "legacy-session",
                        "score": 2.0,
                        "eligible": False,
                        "missing": [NEXT],
                        "gate_satisfied": False,
                        "notes": "early attempt",
                    }],
                    "last_result": "recorded",
                },
                "prepared": {"passed": False, "attempts": []},
            },
        },
        "updated_at": "2026-01-02T04:05:06Z",
    }
    cards = {
        "schema_version": 1,
        "cards": [
            {
                "id": "card-1",
                "target": TARGET,
                "front": "What is a DBMS?",
                "back": "Shared structured data manager.",
                "created_at": "2026-01-02T03:00:00Z",
                "due_at": "2026-01-09T03:20:00Z",
                "interval_days": 7,
                "streak": 1,
                "last_score": 2.5,
                "last_reviewed_at": "2026-01-02T03:20:00Z",
            },
            {
                "id": "card-2",
                "target": NEXT,
                "front": "What is a relation?",
                "back": "A table of tuples.",
                "created_at": "2026-01-02T03:05:00Z",
                "due_at": "2026-01-02T03:05:00Z",
                "interval_days": 0,
                "streak": 0,
            },
        ],
    }
    legacy_session = {
        "schema_version": 1,
        "id": "legacy-session",
        "path": "sessions/2026/01/legacy-session.json",
        "mode": "learn",
        "owner": "learn",
        "targets": [TARGET],
        "status": "finished",
        "started_at": "2026-01-02T03:00:00Z",
        "ended_at": "2026-01-02T03:40:00Z",
        "closed_at": "2026-01-02T03:40:05Z",
        "active_seconds": 1800,
        "wall_seconds": 2400,
        "segments": [{"started_at": "2026-01-02T03:00:00Z", "ended_at": "2026-01-02T03:40:00Z"}],
        "events": [],
        "summary": "Legacy lesson",
        "time_corrections": [{
            "timestamp": "2026-01-03T00:00:00Z",
            "old_seconds": 2400,
            "new_seconds": 1800,
            "reason": "idle gap",
            "source": "backfill",
        }],
    }
    active_session = {
        "schema_version": 1,
        "id": "active-session",
        "path": "sessions/2026/01/active-session.json",
        "mode": "learn",
        "owner": "learn",
        "targets": [NEXT],
        "status": "active",
        "started_at": "2026-01-04T10:00:00Z",
        "ended_at": None,
        "closed_at": None,
        "active_seconds": None,
        "segments": [{"started_at": "2026-01-04T10:00:00Z", "ended_at": None}],
        "events": [],
        "summary": None,
    }
    event_1 = {
        "event_id": "evt-start-legacy",
        "timestamp": "2026-01-02T03:00:00Z",
        "type": "session_start",
        "message": "learn session started",
        "session_id": "legacy-session",
        "mode": "learn",
        "targets": [TARGET],
        "subjects": ["db"],
        "data": {},
    }
    event_2 = {
        "event_id": "evt-note-legacy",
        "timestamp": "2026-01-02T03:10:00Z",
        "type": "note",
        "message": "Saved note",
        "session_id": "legacy-session",
        "mode": "learn",
        "targets": [TARGET],
        "subjects": ["db"],
        "data": {"note_path": f"notes/db/db.foundations/{TARGET}.md"},
    }
    event_3 = {
        "event_id": "evt-assessment-legacy",
        "timestamp": "2026-01-02T03:20:00Z",
        "type": "assessment",
        "message": "Why a DBMS?",
        "session_id": "legacy-session",
        "mode": "learn",
        "targets": [TARGET],
        "subjects": ["db"],
        "data": {"score": 2.5, "answer_summary": "correct", "kind": "recall", "hints": 1, "card_id": "card-1"},
    }
    event_4 = {
        "event_id": "evt-start-active",
        "timestamp": "2026-01-04T10:00:00Z",
        "type": "session_start",
        "message": "learn session started",
        "session_id": "active-session",
        "mode": "learn",
        "targets": [NEXT],
        "subjects": ["db"],
        "data": {},
    }
    event_5 = {
        "event_id": "evt-standalone",
        "timestamp": "2026-01-04T11:00:00Z",
        "type": "suggestion",
        "message": "suggested",
        "session_id": None,
        "mode": "standalone",
        "targets": [TARGET],
        "subjects": ["db"],
        "data": {"actions": []},
    }
    # Deliberately omit event_3 from legacy session file (it exists in activity);
    # migration must reconcile session history with the activity graph.
    legacy_session["events"] = [event_1, event_2]
    active_session["events"] = [event_4]
    activity = [event_1, event_2, event_3, event_4, event_5]
    write_json(root / "state/progress.json", progress)
    write_json(root / "state/flashcards.json", cards)
    write_json(root / "state/current_session.json", {
        "active": {"id": "active-session", "path": active_session["path"]},
    })
    (root / "state/activity.jsonl").write_text(
        "".join(json.dumps(event, ensure_ascii=False) + "\n" for event in activity),
        encoding="utf-8",
    )
    write_json(root / legacy_session["path"], legacy_session)
    write_json(root / active_session["path"], active_session)
    write_json(root / "glossary/db.json", {
        "schema_version": 1,
        "subject": "db",
        "terms": [
            {
                "term": "DBMS",
                "aliases": ["Database Management System"],
                "definition": "Software that manages shared structured data transactionally.",
                "tier": "must-know",
                "avoid": [{"term": "database", "why": "Use DBMS for the managing system."}],
                "source_ids": ["POSTGRES-TUTORIAL"],
                "introduced_in": {
                    "subtopic": TARGET,
                    "session_id": "legacy-session",
                    "timestamp": "2026-01-02T03:05:00Z",
                },
                "used_in": [TARGET],
                "card_id": "card-1",
            },
            {
                "term": "ACID",
                "aliases": [],
                "definition": "Transaction properties: atomicity, consistency, isolation, durability.",
                "tier": "must-know",
                "avoid": [],
                "source_ids": ["POSTGRES-TUTORIAL"],
                "introduced_in": {
                    "subtopic": TARGET,
                    "session_id": "legacy-session",
                    "timestamp": "2026-01-02T03:06:00Z",
                },
                "used_in": [TARGET],
                "card_id": None,
            },
        ],
    })


class StorageTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def snapshot_sources(self):
        return {
            str(path.relative_to(self.root)): path.read_bytes()
            for path in sorted(self.root.rglob("*"))
            if path.is_file() and path.name != "study.db"
            and path.name not in {"project-health.html", "project-health-data.js"}
        }


class MigrationTests(StorageTestCase):
    def test_migration_preserves_ids_timestamps_history_and_parity(self):
        make_rich_fixture(self.root)
        before = self.snapshot_sources()
        inventory = inventory_documents(self.root)
        self.assertIn("authoritative_state", inventory)
        self.assertIn("configuration", inventory)
        report = migrate_root(self.root)
        self.assertTrue(report["initialized"])
        self.assertTrue(report["parity"]["ok"], report["parity"]["differences"])
        self.assertEqual(report["difference_count"], 0)
        self.assertEqual(report["schema_version"], 9)
        self.assertEqual(report["state_version"], 1)
        self.assertEqual(report["reconciled"]["activity_session_events_missing_from_session_files"], 1)
        self.assertEqual(report["parity"]["reconciled"]["session_events_reconciled_from_activity"], ["evt-assessment-legacy"])
        self.assertTrue((self.root / "state/study.db").is_file())
        self.assertEqual(self.snapshot_sources(), before, "migration must not modify legacy JSON inputs")

        store = StudyStore(self.root)
        self.assertEqual(store.schema_version(), 9)
        self.assertEqual(store.get_document("curriculum"), json.loads((self.root / "curriculum.json").read_text()))
        progress = store.get_progress()
        self.assertEqual(progress["updated_at"], "2026-01-02T04:05:06Z")
        self.assertEqual(progress["subtopics"][TARGET]["history"][0]["session_id"], "legacy-session")
        self.assertTrue(progress["subtopics"]["db.old.archived"]["archived"])
        self.assertEqual(progress["milestones"]["db"]["interview-ready"]["attempts"][0]["notes"], "early attempt")
        cards = store.get_cards()["cards"]
        self.assertEqual([card["id"] for card in cards], ["card-1", "card-2"])
        self.assertEqual(cards[0]["last_reviewed_at"], "2026-01-02T03:20:00Z")
        glossary = store.get_glossary("db")
        self.assertEqual(glossary["terms"][0]["introduced_in"], {
            "subtopic": TARGET,
            "session_id": "legacy-session",
            "timestamp": "2026-01-02T03:05:00Z",
        })
        self.assertEqual(glossary["terms"][0]["source_ids"], ["POSTGRES-TUTORIAL"])
        self.assertEqual(glossary["terms"][0]["card_id"], "card-1")
        sessions = {session["id"]: session for session in store.list_sessions()}
        self.assertEqual(sessions["legacy-session"]["summary"], "Legacy lesson")
        self.assertEqual(sessions["legacy-session"]["time_corrections"][0]["new_seconds"], 1800)
        self.assertEqual(
            [event["event_id"] for event in sessions["legacy-session"]["events"]],
            ["evt-start-legacy", "evt-note-legacy", "evt-assessment-legacy"],
        )
        self.assertEqual(
            [event["event_id"] for event in store.list_events()],
            ["evt-start-legacy", "evt-note-legacy", "evt-assessment-legacy", "evt-start-active", "evt-standalone"],
        )
        self.assertEqual(store.get_current_session_pointer(), {
            "active": {"id": "active-session", "path": "sessions/2026/01/active-session.json"},
        })
        transactions = store.list_transactions()
        self.assertEqual(len(transactions), 1)
        self.assertEqual(transactions[0]["transaction_id"], report["transaction_id"])
        self.assertEqual(transactions[0]["state_version"], 1)

    def test_rerun_is_idempotent_then_reports_differences_without_duplicates(self):
        make_rich_fixture(self.root)
        first = migrate_root(self.root)
        self.assertGreater(first["inserted_total"], 0)
        store = StudyStore(self.root)
        counts_before = {
            "events": len(store.list_events()),
            "sessions": len(store.list_sessions()),
            "cards": len(store.get_cards()["cards"]),
            "terms": len(store.get_glossary("db")["terms"]),
            "transactions": len(store.list_transactions()),
        }
        second = migrate_root(self.root)
        self.assertFalse(second["initialized"])
        self.assertEqual(second["inserted_total"], 0)
        self.assertGreater(second["skipped_total"], 0)
        self.assertEqual(second["difference_count"], 0)
        self.assertTrue(second["parity"]["ok"])
        self.assertEqual(second["state_version"], 1)
        self.assertIsNone(second["transaction_id"])
        store = StudyStore(self.root)
        self.assertEqual(store.state_version(), 1)
        self.assertEqual({
            "events": len(store.list_events()),
            "sessions": len(store.list_sessions()),
            "cards": len(store.get_cards()["cards"]),
            "terms": len(store.get_glossary("db")["terms"]),
            "transactions": len(store.list_transactions()),
        }, counts_before)

        # Edits to legacy inputs are reported, not silently overwritten/duplicated.
        source_progress = json.loads((self.root / "state/progress.json").read_text())
        source_progress["subtopics"][TARGET]["mastery"] = 4.0
        write_json(self.root / "state/progress.json", source_progress)
        source_cards = json.loads((self.root / "state/flashcards.json").read_text())
        source_cards["cards"].append({
            "id": "card-new-source",
            "target": NEXT,
            "front": "New?",
            "back": "Card.",
            "created_at": "2026-01-05T00:00:00Z",
            "due_at": "2026-01-05T00:00:00Z",
            "interval_days": 0,
            "streak": 0,
        })
        write_json(self.root / "state/flashcards.json", source_cards)
        third = migrate_root(self.root)
        areas = {item["area"] for item in third["differences"]}
        self.assertIn("progress_subtopic", areas)
        self.assertEqual(third["inserted"]["flashcards"], 1)
        self.assertFalse(third["parity"]["ok"])
        store = StudyStore(self.root)
        self.assertEqual(store.get_progress()["subtopics"][TARGET]["mastery"], 2.5)
        self.assertEqual([card["id"] for card in store.get_cards()["cards"]], ["card-1", "card-2", "card-new-source"])
        fourth = migrate_root(self.root)
        self.assertEqual(fourth["inserted_total"], 0)
        self.assertEqual(len(StudyStore(self.root).get_cards()["cards"]), 3)

    def test_initial_migration_failure_leaves_no_partial_database(self):
        make_rich_fixture(self.root)
        (self.root / "state/progress.json").write_text("{broken json", encoding="utf-8")
        before = (self.root / "state/progress.json").read_bytes()
        with self.assertRaises((json.JSONDecodeError, ValueError)):
            migrate_root(self.root)
        self.assertFalse((self.root / "state/study.db").exists())
        self.assertEqual(list((self.root / "state").glob(".study.db.*.tmp")), [])
        self.assertEqual((self.root / "state/progress.json").read_bytes(), before)

    def test_parity_check_cli_reports_tampering_and_export_roundtrip(self):
        make_rich_fixture(self.root)
        migrate_root(self.root)
        glossary = json.loads((self.root / "glossary/db.json").read_text())
        glossary["terms"][0]["introduced_in"]["session_id"] = "tampered"
        write_json(self.root / "glossary/db.json", glossary)
        report = parity_report(self.root)
        self.assertFalse(report["ok"])
        self.assertIn("glossary", {item["area"] for item in report["differences"]})
        result = subprocess.run(
            [sys.executable, str(PROJECT / "scripts/migrate_json_to_sqlite.py"), "--root", str(self.root), "--check"],
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 1)
        # Restore the source to match the database, then prove export/rollback.
        glossary["terms"][0]["introduced_in"]["session_id"] = "legacy-session"
        write_json(self.root / "glossary/db.json", glossary)
        self.assertTrue(parity_report(self.root)["ok"])

        exported = export_store(StudyStore(self.root), root=self.root)
        self.assertTrue(any(path.name == "activity.jsonl" for path in exported))
        (self.root / "state/study.db").unlink()
        restored = Study(self.root)
        self.assertEqual(restored.progress["subtopics"][TARGET]["mastery"], 2.5)
        self.assertEqual(len(restored.cards["cards"]), 2)
        self.assertEqual(restored._read_glossary("db")["terms"][0]["term"], "DBMS")
        self.assertEqual(len(restored.activity()), 5)

    def test_check_mode_is_read_only_and_reports_source_only_differences(self):
        make_rich_fixture(self.root)
        migrate_root(self.root)
        db_path = self.root / "state/study.db"
        before_hash = hashlib.sha256(db_path.read_bytes()).hexdigest()
        conn = sqlite3.connect(db_path)
        before_runs = conn.execute("SELECT COUNT(*) FROM migration_runs").fetchone()[0]
        before_tx = conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
        conn.close()
        before_state_files = sorted(str(path.relative_to(self.root)) for path in self.root.rglob("*") if path.is_file())

        clean = subprocess.run(
            [sys.executable, str(PROJECT / "scripts/migrate_json_to_sqlite.py"),
             "--root", str(self.root), "--check", "--json"],
            capture_output=True, text=True,
        )
        self.assertEqual(clean.returncode, 0, clean.stderr)
        clean_report = json.loads(clean.stdout)
        self.assertEqual(clean_report["mode"], "check")
        self.assertTrue(clean_report["read_only"])
        self.assertTrue(clean_report["parity"]["ok"])
        self.assertEqual(clean_report["difference_count"], 0)
        self.assertEqual(hashlib.sha256(db_path.read_bytes()).hexdigest(), before_hash)
        conn = sqlite3.connect(db_path)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM migration_runs").fetchone()[0], before_runs)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0], before_tx)
        self.assertEqual(conn.execute("SELECT value FROM meta WHERE key='state_version'").fetchone()[0], "1")
        conn.close()
        after_state_files = sorted(str(path.relative_to(self.root)) for path in self.root.rglob("*") if path.is_file())
        self.assertEqual(after_state_files, before_state_files)

        # A new source record is reported as source_only and never imported.
        cards = json.loads((self.root / "state/flashcards.json").read_text(encoding="utf-8"))
        cards["cards"].append({
            "id": "check-only-new",
            "target": TARGET,
            "front": "New?",
            "back": "Not imported.",
            "created_at": "2026-01-06T00:00:00Z",
            "due_at": "2026-01-06T00:00:00Z",
            "interval_days": 0,
            "streak": 0,
        })
        write_json(self.root / "state/flashcards.json", cards)
        changed = subprocess.run(
            [sys.executable, str(PROJECT / "scripts/migrate_json_to_sqlite.py"),
             "--root", str(self.root), "--check", "--json"],
            capture_output=True, text=True,
        )
        self.assertEqual(changed.returncode, 1)
        changed_report = json.loads(changed.stdout)
        self.assertFalse(changed_report["parity"]["ok"])
        source_only = [
            item for item in changed_report["differences"]
            if item["area"] == "flashcard" and item["id"] == "check-only-new"
        ]
        self.assertTrue(source_only)
        self.assertEqual(source_only[0]["kind"], "source_only")
        self.assertEqual(hashlib.sha256(db_path.read_bytes()).hexdigest(), before_hash)
        self.assertEqual(len(StudyStore(self.root).get_cards()["cards"]), 2)
        conn = sqlite3.connect(db_path)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM migration_runs").fetchone()[0], before_runs)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0], before_tx)
        conn.close()

        # --check must not create a database when one is absent.
        empty_root = Path(tempfile.mkdtemp(dir=self.temporary.name))
        make_empty_project(empty_root)
        missing = subprocess.run(
            [sys.executable, str(PROJECT / "scripts/migrate_json_to_sqlite.py"),
             "--root", str(empty_root), "--check", "--json"],
            capture_output=True, text=True,
        )
        self.assertEqual(missing.returncode, 1)
        self.assertFalse((empty_root / "state/study.db").exists())
        self.assertEqual(list((empty_root / "state").glob("study.db*")), [])
        conflict = subprocess.run(
            [sys.executable, str(PROJECT / "scripts/migrate_json_to_sqlite.py"),
             "--root", str(self.root), "--check", "--export-json"],
            capture_output=True, text=True,
        )
        self.assertEqual(conflict.returncode, 2)

    def test_parity_detects_normalized_table_tampering(self):
        make_rich_fixture(self.root)
        migrate_root(self.root)
        db_path = self.root / "state/study.db"
        conn = sqlite3.connect(db_path)
        conn.execute("UPDATE glossary_aliases SET alias = 'TAMPERED-ALIAS' WHERE subject_id = 'db'")
        conn.execute("DELETE FROM glossary_avoid WHERE subject_id = 'db'")
        conn.execute("UPDATE progress_subtopics SET mastery = 99 WHERE subtopic_id = ?", (TARGET,))
        conn.execute("UPDATE flashcards SET target = 'wrong.target' WHERE id = 'card-1'")
        conn.execute("UPDATE sessions SET status = 'tampered' WHERE id = 'legacy-session'")
        conn.commit()
        conn.close()
        before_hash = hashlib.sha256(db_path.read_bytes()).hexdigest()
        report = parity_report(self.root)
        self.assertFalse(report["ok"])
        areas = {item["area"] for item in report["differences"]}
        self.assertIn("glossary_aliases", areas)
        self.assertIn("glossary_avoid", areas)
        self.assertIn("progress_subtopic", areas)
        self.assertIn("flashcard", areas)
        self.assertIn("session", areas)
        self.assertFalse(report["checks"]["glossary_normalized"])
        self.assertFalse(report["checks"]["progress_subtopics_normalized"])
        self.assertFalse(report["checks"]["flashcards_normalized"])
        self.assertFalse(report["checks"]["sessions_normalized"])
        checked = subprocess.run(
            [sys.executable, str(PROJECT / "scripts/migrate_json_to_sqlite.py"),
             "--root", str(self.root), "--check", "--json"],
            capture_output=True, text=True,
        )
        self.assertEqual(checked.returncode, 1)
        self.assertEqual(hashlib.sha256(db_path.read_bytes()).hexdigest(), before_hash)

    def test_real_project_json_snapshot_migrates_with_parity(self):
        for name in ("curriculum.json", "policy.json", "resources.md"):
            shutil.copy2(PROJECT / name, self.root / name)
        for name in ("state", "sessions", "glossary"):
            shutil.copytree(
                PROJECT / name, self.root / name,
                ignore=shutil.ignore_patterns("study.db*", ".study-export.lock"),
            )
        report = migrate_root(self.root)
        self.assertTrue(report["parity"]["ok"], report["parity"]["differences"][:5])
        self.assertEqual(report["difference_count"], 0)
        store = StudyStore(self.root)
        source_activity = [
            json.loads(line) for line in (self.root / "state/activity.jsonl").read_text().splitlines() if line.strip()
        ]
        self.assertEqual([event["event_id"] for event in store.list_events()], [event["event_id"] for event in source_activity])


class RepositoryAndTransactionTests(StorageTestCase):
    def test_schema_migration_upgrade_and_repository_commit_results(self):
        make_empty_project(self.root)
        make_rich_fixture(self.root)
        migrated = migrate_root(self.root)
        self.assertTrue(migrated["parity"]["ok"])
        store = StudyStore(self.root)
        self.assertEqual(store.apply_migrations(), [])
        with store._read_connection() as repo:
            versions = [row["version"] for row in repo.conn.execute("SELECT version FROM schema_migrations ORDER BY version")]
        self.assertEqual(versions, [1, 2, 3, 4, 5, 6, 7, 8, 9])

        # Create a v1-only database and prove the pending migrations apply.
        upgraded_root = Path(tempfile.mkdtemp(dir=self.temporary.name))
        shutil.copy2(PROJECT / "curriculum.json", upgraded_root / "curriculum.json")
        shutil.copy2(PROJECT / "policy.json", upgraded_root / "policy.json")
        (upgraded_root / "state").mkdir()
        db_path = upgraded_root / "state/study.db"
        conn = sqlite3.connect(db_path)
        conn.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, name TEXT NOT NULL, checksum TEXT NOT NULL, applied_at TEXT NOT NULL)")
        v1_sql = next(sql for version, _, sql in SCHEMA_MIGRATIONS if version == 1)
        for statement in (part.strip() for part in v1_sql.split(";")):
            if statement:
                conn.execute(statement)
        conn.execute("INSERT INTO schema_migrations VALUES (1, 'v1', 'x', '2026-01-01T00:00:00Z')")
        conn.execute("INSERT INTO meta(key, value) VALUES ('state_version', '0')")
        conn.commit()
        conn.close()
        upgraded = StudyStore(upgraded_root)
        self.assertEqual(upgraded.schema_version(), 9)
        self.assertEqual(upgraded.apply_migrations(), [])

        calls = []
        def callback(tx):
            calls.append(1)
            tx.append_event({
                "event_id": "evt-direct",
                "timestamp": "2026-02-01T00:00:00Z",
                "type": "test",
                "message": "direct",
                "session_id": None,
                "mode": "standalone",
                "targets": [],
                "subjects": [],
                "data": {},
            })
            return {"answer": 42}

        first = store.execute_transaction("manual", callback, idempotency_key="retry-direct")
        second = store.execute_transaction("manual", callback, idempotency_key="retry-direct")
        self.assertEqual(calls, [1])
        self.assertFalse(first["replayed"])
        self.assertTrue(second["replayed"])
        self.assertEqual(first["transaction_id"], second["transaction_id"])
        self.assertEqual(first["event_ids"], ["evt-direct"])
        self.assertEqual(first["state_version"], second["state_version"])
        self.assertEqual(second["result"], {"answer": 42})
        self.assertEqual(store.state_version(), first["state_version"])
        with self.assertRaises(StoreError):
            store.execute_transaction("different", lambda tx: None, idempotency_key="retry-direct")

    def test_failure_injection_rolls_back_multi_record_assessment(self):
        make_empty_project(self.root)
        with quiet():
            study = Study(self.root)
            study.sync()
            preflight_start(study, TARGET)
            card = study.flashcard(TARGET, "Question?", "Answer.")
        store = StudyStore(self.root)
        version_before = store.state_version()
        events_before = len(store.list_events())
        transactions_before = len(store.list_transactions(1000))
        progress_before = store.get_progress()["subtopics"][TARGET]
        cards_before = store.get_cards()["cards"]
        session_before = study.current_session()
        exported_before = {
            "activity": (self.root / "state/activity.jsonl").read_bytes(),
            "session": (self.root / session_before["path"]).read_bytes(),
            "progress": (self.root / "state/progress.json").read_bytes(),
            "cards": (self.root / "state/flashcards.json").read_bytes(),
        }
        conn = sqlite3.connect(self.root / "state/study.db")
        conn.execute(
            "CREATE TRIGGER inject_failure BEFORE INSERT ON events "
            "BEGIN SELECT RAISE(ABORT, 'injected event failure'); END"
        )
        conn.commit()
        conn.close()
        failing = Study(self.root)
        with self.assertRaises(sqlite3.IntegrityError):
            with quiet():
                failing.assess(TARGET, 4, "Q", "A", "recall", 0, card["id"])
        after = Study(self.root)
        self.assertEqual(after.store.state_version(), version_before)
        self.assertEqual(len(after.activity()), events_before)
        self.assertEqual(len(after.store.list_transactions(1000)), transactions_before)
        self.assertEqual(after.progress["subtopics"][TARGET]["assessments"], progress_before["assessments"])
        self.assertEqual(after.progress["subtopics"][TARGET]["mastery"], progress_before["mastery"])
        self.assertEqual(after.cards["cards"], cards_before)
        self.assertEqual(after.current_session(), session_before)
        for key, relative in (
            ("activity", "state/activity.jsonl"),
            ("progress", "state/progress.json"),
            ("cards", "state/flashcards.json"),
        ):
            self.assertEqual((self.root / relative).read_bytes(), exported_before[key])
        self.assertEqual((self.root / session_before["path"]).read_bytes(), exported_before["session"])

    def test_direct_transaction_context_rolls_back_and_reports_commit(self):
        make_empty_project(self.root)
        with quiet():
            Study(self.root).sync()
        store = StudyStore(self.root)
        version_before = store.state_version()
        event_count = len(store.list_events())
        transactions_before = len(store.list_transactions(1000))
        payload = {
            "event_id": "evt-rollback",
            "timestamp": "2026-02-01T00:00:00Z",
            "type": "test",
            "message": "rollback",
            "session_id": None,
            "mode": "standalone",
            "targets": [],
            "subjects": [],
            "data": {},
        }
        with self.assertRaises(RuntimeError):
            with store.transaction("manual-rollback") as tx:
                tx.append_event(payload)
                raise RuntimeError("boom")
        self.assertEqual(store.state_version(), version_before)
        self.assertEqual(len(store.list_events()), event_count)
        self.assertEqual(len(store.list_transactions(1000)), transactions_before)

        commit_payload = dict(payload, event_id="evt-commit")
        with store.transaction("manual-commit") as tx:
            tx.append_event(commit_payload)
        self.assertEqual(tx.commit_result["transaction_id"], tx.transaction_id)
        self.assertEqual(tx.commit_result["event_ids"], ["evt-commit"])
        self.assertEqual(tx.commit_result["state_version"], version_before + 1)
        self.assertEqual(store.state_version(), version_before + 1)
        self.assertEqual(store.list_events()[-1]["event_id"], "evt-commit")

        # Context-manager idempotency replays without committing body writes twice.
        with store.transaction("ctx-retry", idempotency_key="ctx-key") as ctx:
            ctx.append_event(dict(payload, event_id="evt-ctx"))
        first_events = len(store.list_events())
        version_after_ctx = store.state_version()
        with store.transaction("ctx-retry", idempotency_key="ctx-key") as replayed_ctx:
            replayed_ctx.append_event(dict(payload, event_id="evt-ctx-again"))
        self.assertEqual(len(store.list_events()), first_events)
        self.assertEqual(store.state_version(), version_after_ctx)
        self.assertEqual(replayed_ctx.commit_result["transaction_id"], ctx.commit_result["transaction_id"])
        self.assertTrue(replayed_ctx.commit_result["replayed"])

    def test_idempotent_retry_protects_cli_and_api_mutations(self):
        make_empty_project(self.root)
        with quiet():
            Study(self.root).sync()
            study = Study(self.root)
            preflight_start(study, TARGET)
        out1, err1, out2, err2 = io.StringIO(), io.StringIO(), io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out1), contextlib.redirect_stderr(err1):
            code1 = main([
                "flashcard", "--target", TARGET, "--front", "Q?", "--back", "A!",
                "--request-id", "req-cli-card",
            ], self.root)
        with contextlib.redirect_stdout(out2), contextlib.redirect_stderr(err2):
            code2 = main([
                "flashcard", "--target", TARGET, "--front", "Q?", "--back", "A!",
                "--request-id", "req-cli-card",
            ], self.root)
        self.assertEqual((code1, code2), (0, 0), (err1.getvalue(), err2.getvalue()))
        card1, card2 = json.loads(out1.getvalue()), json.loads(out2.getvalue())
        self.assertEqual(card1["id"], card2["id"])
        store = StudyStore(self.root)
        self.assertEqual(len(store.get_cards()["cards"]), 1)
        self.assertEqual(sum(1 for event in store.list_events() if event["type"] == "flashcard"), 1)
        retry_tx = next(item for item in store.list_transactions(100) if item["idempotency_key"] == "req-cli-card")
        self.assertEqual(retry_tx["event_ids"], [event["event_id"] for event in store.list_events() if event["type"] == "flashcard"])
        version_before_conflict = store.state_version()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
            conflict_code = main(["pause", "--request-id", "req-cli-card"], self.root)
        self.assertEqual(conflict_code, 2)
        self.assertIn("already used", err.getvalue())
        self.assertEqual(StudyStore(self.root).state_version(), version_before_conflict)

        api1 = Study(self.root).flashcard(TARGET, "API?", "Api.", request_id="req-api-card")
        api2_study = Study(self.root)
        api2 = api2_study.flashcard(TARGET, "API?", "Api.", request_id="req-api-card")
        self.assertEqual(api1["id"], api2["id"])
        self.assertTrue(api2_study.last_commit["replayed"])
        self.assertEqual(len(StudyStore(self.root).get_cards()["cards"]), 2)

    def test_config_import_on_sync_is_transactional(self):
        make_empty_project(self.root)
        with quiet():
            study = Study(self.root)
            study.sync()
        version_before = study.store.state_version()
        curriculum = json.loads((self.root / "curriculum.json").read_text())
        new_id = "db.foundations.added-by-sync"
        topic = curriculum["subjects"][0]["topics"][0]
        topic["subtopics"].append({
            "id": new_id,
            "title": "Added by sync",
            "tier": "prepared",
            "prerequisites": [TARGET],
            "outcomes": {"interview_ready": "Explain.", "prepared": "Apply."},
            "source_ids": ["POSTGRES-TUTORIAL"],
        })
        write_json(self.root / "curriculum.json", curriculum)
        with quiet():
            added, archived = study.sync()
        self.assertEqual((added, archived), (1, 0))
        self.assertIn(new_id, study.index)
        self.assertEqual(study.store.state_version(), version_before + 1)
        self.assertEqual(study.store.get_document("curriculum")["subjects"][0]["topics"][0]["subtopics"][-1]["id"], new_id)
        self.assertTrue(any(event["type"] == "config_import" for event in study.activity()))
        # Invalid config import rolls back the DB document.
        doc_before = study.store.get_document("curriculum")
        (self.root / "curriculum.json").write_text("{broken", encoding="utf-8")
        version_after = study.store.state_version()
        with self.assertRaises(ValueError):
            study.sync()
        self.assertEqual(study.store.state_version(), version_after)
        self.assertEqual(study.store.get_document("curriculum"), doc_before)


class ConcurrencyAndCutoverTests(StorageTestCase):
    def test_concurrent_writers_do_not_lose_updates(self):
        make_empty_project(self.root)
        with quiet():
            study = Study(self.root)
            study.sync()
            preflight_start(study, TARGET)
        version_before = study.store.state_version()
        events_before = len(study.activity())
        worker = r"""
import sys
sys.path.insert(0, sys.argv[2])
from pathlib import Path
from study import Study
root = Path(sys.argv[1])
wid = int(sys.argv[3])
for i in range(4):
    Study(root).assess("db.foundations.purpose", 3, f"q {wid}-{i}", "a", "recall", 0, None)
"""
        processes = [
            subprocess.Popen(
                [sys.executable, "-c", worker, str(self.root), str(PROJECT / "scripts"), str(worker_id)],
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
            )
            for worker_id in range(4)
        ]
        for process in processes:
            _, stderr = process.communicate(timeout=90)
            self.assertEqual(process.returncode, 0, stderr)
        final = Study(self.root)
        entry = final.progress["subtopics"][TARGET]
        self.assertEqual(entry["assessments"], 16)
        self.assertLess(entry["mastery"], 2.0)
        self.assertAlmostEqual(entry["mastery"], 1.5796, places=3)
        self.assertEqual(entry["recall_streak"], 0)
        self.assertEqual(entry["confidence"], 0.0)
        assessment_events = [event for event in final.activity() if event["type"] == "assessment"]
        self.assertEqual(len(assessment_events), 16)
        self.assertEqual(len({event["event_id"] for event in assessment_events}), 16)
        self.assertEqual(len(final.activity()) - events_before, 16)
        self.assertEqual(final.store.state_version(), version_before + 16)
        session = final.current_session()
        self.assertEqual(
            {event["event_id"] for event in session["events"]},
            {event["event_id"] for event in final.activity() if event["session_id"] == session["id"]},
        )
        exported = [
            json.loads(line)
            for line in (self.root / "state/activity.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        self.assertEqual({event["event_id"] for event in exported}, {event["event_id"] for event in final.activity()})

    def test_stale_long_lived_study_and_forced_writer_race_refresh_dashboard(self):
        make_empty_project(self.root)
        with quiet():
            study = Study(self.root)
            study.sync()
            preflight_start(study, TARGET)

        study_a = Study(self.root)
        study_b = Study(self.root)
        started = threading.Event()
        release = threading.Event()
        original_export = study_a._export_views

        def delayed_export(scopes):
            result = original_export(scopes)
            started.set()
            release.wait(10)
            return result

        study_a._export_views = delayed_export
        errors = []

        def run_first_writer():
            try:
                study_a.assess(TARGET, 3, "First?", "Answer", "recall", 0, None)
            except Exception as error:  # pragma: no cover - surfaced by assertion below
                errors.append(error)

        thread = threading.Thread(target=run_first_writer)
        thread.start()
        self.assertTrue(started.wait(10), "first writer did not reach the post-commit delay point")
        with quiet():
            study_b.assess(TARGET, 3, "Second?", "Answer", "recall", 0, None)
            created_card = study_b.flashcard(TARGET, "Card?", "Back.")
            study_b.content_set_status(
                f"card:{created_card['id']}", "approved",
                reviewer="test-reviewer", reason="fixture",
            )
        release.set()
        thread.join(timeout=15)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])

        # A long-lived Study that has not seen the second commit must still
        # regenerate the dashboard from fresh authoritative state.
        with quiet():
            study_a.generate_dashboard()
        dashboard_text = (self.root / "artifacts/dashboard-data.js").read_text(encoding="utf-8")
        payload = json.loads(dashboard_text.split(" = ", 1)[1].rstrip(";\n"))
        topic = next(item for item in payload["subtopics"] if item["id"] == TARGET)
        self.assertEqual(topic["assessments"], 2)
        self.assertAlmostEqual(topic["mastery"], 1.5525, places=3)
        self.assertEqual(topic["recall_streak"], 0)
        self.assertEqual(sum(1 for event in payload["activity"] if event["type"] == "assessment"), 2)
        flashcard_text = (self.root / "artifacts/flashcards-data.js").read_text(encoding="utf-8")
        flashcard_payload = json.loads(flashcard_text.split(" = ", 1)[1].rstrip(";\n"))
        self.assertEqual(len(flashcard_payload["cards"]), 1)
        self.assertEqual(len(StudyStore(self.root).get_cards()["cards"]), 1)

        # Even a sequential stale instance refreshes on the next dashboard call.
        stale = Study(self.root)
        with quiet():
            Study(self.root).assess(TARGET, 3, "Third?", "Answer", "recall", 0, None)
            stale.generate_dashboard()
        stale_payload = json.loads(
            (self.root / "artifacts/dashboard-data.js").read_text(encoding="utf-8").split(" = ", 1)[1].rstrip(";\n")
        )
        stale_topic = next(item for item in stale_payload["subtopics"] if item["id"] == TARGET)
        self.assertEqual(stale_topic["assessments"], 3)
        self.assertLess(stale_topic["mastery"], 2.0)
        self.assertEqual(stale_topic["recall_streak"], 0)

    def test_exported_activity_and_session_history_share_event_ids(self):
        make_empty_project(self.root)
        with quiet():
            study = Study(self.root)
            study.sync()
            preflight_start(study, TARGET)
            study.note(TARGET, "A note.")
            card = study.flashcard(TARGET, "Q?", "A!")
            study.assess(TARGET, 3, "Q?", "A", "recall", 0, card["id"])
            finished = finish_verified(study, "Done")
        store = StudyStore(self.root)
        db_events = store.list_events()
        exported_activity = [
            json.loads(line)
            for line in (self.root / "state/activity.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        self.assertEqual([event["event_id"] for event in exported_activity], [event["event_id"] for event in db_events])
        exported_session = json.loads((self.root / finished["path"]).read_text(encoding="utf-8"))
        session_db = store.get_session(finished["id"])
        self.assertEqual(
            [event["event_id"] for event in exported_session["events"]],
            [event["event_id"] for event in session_db["events"]],
        )
        self.assertEqual(
            [event["event_id"] for event in session_db["events"]],
            [event["event_id"] for event in db_events if event.get("session_id") == finished["id"]],
        )

    def test_crash_recovery_rolls_back_uncommitted_and_retries_exports(self):
        make_empty_project(self.root)
        with quiet():
            study = Study(self.root)
            study.sync()
            preflight_start(study, TARGET)
        store = StudyStore(self.root)
        version_before = store.state_version()
        events_before = len(store.list_events())
        mastery_before = store.get_progress()["subtopics"][TARGET]["mastery"]
        crash_worker = r"""
import os, sys
sys.path.insert(0, sys.argv[2])
from pathlib import Path
from study import StudyStore
root = Path(sys.argv[1])
store = StudyStore(root)
with store.transaction("crash") as tx:
    progress = tx.get_progress()
    progress["subtopics"]["db.foundations.purpose"]["mastery"] = 4.0
    tx.save_progress(progress)
    tx.append_event({
        "event_id": "evt-uncommitted-crash",
        "timestamp": "2026-03-01T00:00:00Z",
        "type": "test",
        "message": "uncommitted",
        "session_id": None,
        "mode": "standalone",
        "targets": [],
        "subjects": [],
        "data": {},
    })
    os._exit(9)
"""
        crashed = subprocess.run(
            [sys.executable, "-c", crash_worker, str(self.root), str(PROJECT / "scripts")],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(crashed.returncode, 9, crashed.stderr)
        recovered = Study(self.root)
        self.assertEqual(recovered.store.state_version(), version_before)
        self.assertEqual(len(recovered.activity()), events_before)
        self.assertEqual(recovered.progress["subtopics"][TARGET]["mastery"], mastery_before)
        self.assertEqual(recovered.store.integrity_check(), [])

        # Commit then simulate a crash before exports were refreshed; retry repairs views.
        card = Study(self.root).flashcard(TARGET, "Crash?", "Recover.", request_id="req-crash-card")
        for relative in (
            "state/activity.jsonl",
            "state/flashcards.json",
            "state/current_session.json",
        ):
            (self.root / relative).unlink()
        session_path = Study(self.root).current_session()["path"]
        (self.root / session_path).unlink()
        retried_study = Study(self.root)
        with quiet():
            retried = retried_study.flashcard(TARGET, "Crash?", "Recover.", request_id="req-crash-card")
        self.assertEqual(retried["id"], card["id"])
        self.assertTrue(retried_study.last_commit["replayed"])
        self.assertEqual(len(StudyStore(self.root).get_cards()["cards"]), 1)
        self.assertTrue((self.root / "state/activity.jsonl").is_file())
        self.assertTrue((self.root / "state/flashcards.json").is_file())
        self.assertTrue((self.root / session_path).is_file())
        exported = [
            json.loads(line)
            for line in (self.root / "state/activity.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        self.assertEqual({event["event_id"] for event in exported}, {event["event_id"] for event in Study(self.root).activity()})

    def test_validate_and_dashboard_work_from_database_only(self):
        make_rich_fixture(self.root)
        migrate_root(self.root)
        # Remove every imported JSON input and compatibility export.
        for path in list((self.root / "state").glob("*.json")) + [self.root / "state/activity.jsonl"]:
            path.unlink()
        for directory in (self.root / "sessions", self.root / "glossary"):
            if directory.exists():
                shutil.rmtree(directory)
        for name in ("curriculum.json", "policy.json"):
            (self.root / name).unlink()
        study = Study(self.root)
        self.assertEqual(study.validate(), [])
        self.assertEqual(study.progress["subtopics"][TARGET]["mastery"], 2.5)
        self.assertEqual(study.current_session()["id"], "active-session")
        self.assertEqual(len(study.activity()), 5)
        with quiet():
            dashboard = study.generate_dashboard()
            flashcards = study.generate_flashcards_data()
        self.assertTrue(dashboard.is_file())
        self.assertTrue(flashcards.is_file())
        self.assertTrue((self.root / "artifacts/glossaries/db.html").is_file())
        self.assertTrue(study.suggestions())
        self.assertIn("Active session: active-session", study.status_text())
        self.assertEqual(study.glossary_list("db"), [])
        approve_content_for_test(study, "glossary:db:dbms")
        approve_content_for_test(study, "glossary:db:acid")
        self.assertEqual(study.glossary_list("db"), ["ACID", "DBMS"])
        output = io.StringIO()
        errors = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            code = main(["validate"], self.root)
        self.assertEqual(code, 0, errors.getvalue())


if __name__ == "__main__":
    unittest.main()
