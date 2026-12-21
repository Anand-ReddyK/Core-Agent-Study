"""Integration tests for idempotent legacy CS Core study data migration."""

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys

import pytest

from app.db import connect_db
from app.migration import migrate_legacy_data, verify_parity

REAL_LEGACY_ROOT = Path("/home/anand004/Study/Core Study")
REAL_LEGACY_DB = REAL_LEGACY_ROOT / "state" / "study.db"
REAL_NOTES_DIR = REAL_LEGACY_ROOT / "notes"

EXPECTED_COUNTS = {
    "subjects": 4,
    "topics": 20,
    "subtopics": 81,
    "subtopic_prerequisites": 94,
    "progress_subtopics": 81,
    "assessment_evidence": 55,
    "milestones": 8,
    "milestone_attempts": 0,
    "flashcards": 46,
    "glossaries": 4,
    "glossary_terms": 178,
    "glossary_aliases": 88,
    "glossary_avoid": 5,
    "glossary_sources": 355,
    "glossary_used_in": 264,
    "sources": 34,
    "source_apis": 32,
    "source_capabilities": 99,
    "source_subjects": 42,
    "source_topics": 175,
    "knowledge_packs": 2,
    "knowledge_pack_revisions": 2,
    "knowledge_pack_reviews": 2,
    "knowledge_pack_claims": 24,
    "knowledge_pack_dependencies": 0,
    "sessions": 13,
    "misconceptions": 2,
    "notes": 12,
}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _copy_legacy_inputs(tmp_path: Path) -> tuple[Path, Path]:
    legacy_db = tmp_path / "legacy_study.db"
    shutil.copy2(REAL_LEGACY_DB, legacy_db)
    notes_dir = tmp_path / "legacy_notes"
    shutil.copytree(REAL_NOTES_DIR, notes_dir)
    return legacy_db, notes_dir


def _snapshot_all_tables(db_path: Path) -> dict[str, list[tuple]]:
    tables = list(EXPECTED_COUNTS.keys()) + ["policy_config", "meta"]
    snapshot: dict[str, list[tuple]] = {}
    with closing(connect_db(db_path)) as con:
        for table in tables:
            cols = [r["name"] for r in con.execute(f"PRAGMA table_info({table})")]
            # Order by all columns deterministically for exact row equality comparison.
            order = ", ".join(cols)
            rows = con.execute(f"SELECT {order} FROM {table} ORDER BY {order}").fetchall()
            snapshot[table] = [tuple(r) for r in rows]
    return snapshot


@pytest.fixture
def migrated_env(tmp_path: Path) -> tuple[Path, Path, Path, str]:
    before_real_hash = _sha256(REAL_LEGACY_DB)
    legacy_db, notes_dir = _copy_legacy_inputs(tmp_path)
    target_db = tmp_path / "workbench.db"
    return legacy_db, notes_dir, target_db, before_real_hash


def test_migration_imports_all_legacy_data_with_zero_parity_mismatches(migrated_env) -> None:
    legacy_db, notes_dir, target_db, before_real_hash = migrated_env

    report = migrate_legacy_data(legacy_db, notes_dir, target_db)
    assert report["target_counts"] == EXPECTED_COUNTS

    parity = verify_parity(legacy_db, target_db, notes_dir)
    assert parity["ok"] is True, f"Parity mismatches: {parity['mismatches']}"
    assert parity["mismatches"] == []
    assert parity["foreign_key_errors"] == []

    with closing(connect_db(target_db)) as con:
        assert con.execute("PRAGMA foreign_key_check").fetchall() == []
        for table, expected in EXPECTED_COUNTS.items():
            actual = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            assert actual == expected, f"Expected {table}={expected}, got {actual}"

    # Original legacy DB must remain byte-for-byte untouched.
    assert _sha256(REAL_LEGACY_DB) == before_real_hash


def test_migration_preserves_safe_target_milestones_and_spot_check_fidelity(migrated_env) -> None:
    legacy_db, notes_dir, target_db, _ = migrated_env
    migrate_legacy_data(legacy_db, notes_dir, target_db)

    with closing(connect_db(target_db)) as con:
        # Safe Target milestone thresholds preserved on all 4 subjects (49 safe_practical subtopics -> 3).
        expected_safe_practical = {"db": 11, "oop": 10, "os": 13, "cn": 15}
        total_safe_practical = 0
        for subject_id, sp_count in expected_safe_practical.items():
            row = con.execute(
                "SELECT goal_json, cadence_json, milestones_json FROM subjects WHERE id = ?",
                (subject_id,),
            ).fetchone()
            assert row is not None
            goal = json.loads(row["goal_json"])
            cadence = json.loads(row["cadence_json"])
            milestones = json.loads(row["milestones_json"])

            assert goal["purpose"]
            assert goal["urgency"]
            assert goal["coaching_profile"]
            assert cadence["target_session_minutes"] == 30
            assert cadence["frequency"] == "4x/week"
            assert cadence["preferred_days"] == []

            by_id = {m["id"]: m for m in milestones}
            assert {"interview-ready", "safe-target", "prepared"}.issubset(by_id.keys())
            assert by_id["interview-ready"]["label"] == "Interview Ready"
            assert by_id["interview-ready"]["default_level"] == 2
            assert by_id["prepared"]["default_level"] == 3
            assert by_id["prepared"]["requires_prepared_evidence"] == 1
            assert by_id["interview-ready"]["tier_thresholds"] == {"core": 2}
            assert "name" not in by_id["interview-ready"]
            assert "default_threshold" not in by_id["interview-ready"]
            assert "tiers" not in by_id["interview-ready"]
            assert by_id["interview-ready"]["description"]
            assert by_id["prepared"]["description"]

            safe = by_id["safe-target"]
            thresholds = safe["subtopic_thresholds"]
            level_3_ids = [sid for sid, lvl in thresholds.items() if lvl == 3]
            level_2_ids = [sid for sid, lvl in thresholds.items() if lvl == 2]
            assert len(level_3_ids) == sp_count
            assert all(lvl in (2, 3) for lvl in thresholds.values())
            assert len(level_3_ids) + len(level_2_ids) == len(thresholds)
            total_safe_practical += len(level_3_ids)
        assert total_safe_practical == 49

        # Reviewed flashcards preserved.
        reviewed = con.execute(
            "SELECT id, interval_days, streak, last_score, last_reviewed_at "
            "FROM flashcards WHERE last_reviewed_at IS NOT NULL ORDER BY id"
        ).fetchall()
        assert len(reviewed) == 2
        reviewed_map = {r["id"]: dict(r) for r in reviewed}
        assert reviewed_map["card-de88913cf8"]["interval_days"] == 7
        assert reviewed_map["card-de88913cf8"]["streak"] == 1
        assert reviewed_map["card-de88913cf8"]["last_score"] == 3.0
        assert reviewed_map["card-09f1c01a1d"]["interval_days"] == 3
        assert reviewed_map["card-09f1c01a1d"]["last_score"] == 2.5

        # Shared glossary card links preserved: 46 non-null card_id referencing 38 distinct cards.
        non_null_links, distinct_cards = con.execute(
            "SELECT COUNT(*), COUNT(DISTINCT card_id) FROM glossary_terms WHERE card_id IS NOT NULL"
        ).fetchone()
        assert (non_null_links, distinct_cards) == (46, 38)

        # Multi-subject source ACM-CS2023 mapped to all 4 subjects.
        acm_subjects = {
            r[0]
            for r in con.execute(
                "SELECT subject_id FROM source_subjects WHERE source_id = 'ACM-CS2023'"
            ).fetchall()
        }
        assert acm_subjects == {"db", "oop", "os", "cn"}

        # Knowledge packs, claims, reviews, and notes spot-check.
        for subtopic_id, expected_subject in [
            ("db.foundations.purpose", "db"),
            ("cn.foundations.models", "cn"),
        ]:
            pack = con.execute(
                "SELECT pack_id, subject_id, status, active_revision FROM knowledge_packs WHERE subtopic_id = ?",
                (subtopic_id,),
            ).fetchone()
            assert pack is not None
            assert pack["subject_id"] == expected_subject
            assert pack["status"] == "active"
            assert pack["active_revision"] == 1

            claim_count = con.execute(
                "SELECT COUNT(*) FROM knowledge_pack_claims WHERE pack_id = ?",
                (pack["pack_id"],),
            ).fetchone()[0]
            assert claim_count > 0

            note = con.execute(
                "SELECT subject_id, title, content_markdown FROM notes WHERE subtopic_id = ?",
                (subtopic_id,),
            ).fetchone()
            assert note is not None
            assert note["subject_id"] == expected_subject
            assert note["title"]
            assert len(note["content_markdown"]) > 100

        # Exact mastery/confidence spot-check from legacy progress_subtopics.
        db_prog = con.execute(
            "SELECT subject_id, mastery, confidence, study_sessions, assessments "
            "FROM progress_subtopics WHERE subtopic_id = 'db.foundations.purpose'"
        ).fetchone()
        assert db_prog["subject_id"] == "db"
        assert db_prog["mastery"] == pytest.approx(1.5525)
        assert db_prog["confidence"] == pytest.approx(0.0)
        assert db_prog["study_sessions"] == 1
        assert db_prog["assessments"] == 2

        # Misconceptions mapped to subtopic's subject.
        mis_subjects = {
            r[0]
            for r in con.execute(
                "SELECT DISTINCT subject_id FROM misconceptions WHERE subtopic_id = 'cn.foundations.models'"
            ).fetchall()
        }
        assert mis_subjects == {"cn"}

        # Policy config migrated.
        policy_keys = {r[0] for r in con.execute("SELECT key FROM policy_config").fetchall()}
        assert {"session", "mastery", "review", "evidence", "milestones"}.issubset(policy_keys)

        # Migrated 'finished' sessions mapped to canonical 'closed' with legacy_status preserved.
        status_counts = dict(
            con.execute("SELECT status, COUNT(*) FROM sessions GROUP BY status").fetchall()
        )
        assert status_counts == {"active": 1, "closed": 12}
        closed_data = json.loads(
            con.execute("SELECT data_json FROM sessions WHERE status = 'closed' LIMIT 1").fetchone()[0]
        )
        assert closed_data["legacy_status"] == "finished"


def test_migration_is_idempotent_and_strictly_read_only(migrated_env) -> None:
    legacy_db, notes_dir, target_db, before_real_hash = migrated_env
    # Make copy read-only so any write attempt against legacy DB fails loudly.
    os.chmod(legacy_db, 0o444)
    before_copy_hash = _sha256(legacy_db)

    migrate_legacy_data(legacy_db, notes_dir, target_db)
    snap_first = _snapshot_all_tables(target_db)

    # Second run must produce identical row counts and identical row contents.
    migrate_legacy_data(legacy_db, notes_dir, target_db)
    snap_second = _snapshot_all_tables(target_db)

    assert snap_second == snap_first
    assert _sha256(legacy_db) == before_copy_hash
    assert _sha256(REAL_LEGACY_DB) == before_real_hash

    parity = verify_parity(legacy_db, target_db, notes_dir)
    assert parity["ok"] is True


def test_migration_cli_entrypoint(migrated_env) -> None:
    legacy_db, notes_dir, target_db, _ = migrated_env
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "app.migration",
            "--legacy-db",
            str(legacy_db),
            "--notes-dir",
            str(notes_dir),
            "--target-db",
            str(target_db),
        ],
        cwd=str(Path(__file__).resolve().parent.parent),
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f"stderr: {result.stderr}\nstdout: {result.stdout}"
    payload = json.loads(result.stdout)
    assert payload["parity"]["ok"] is True
    assert payload["migration"]["target_counts"] == EXPECTED_COUNTS


def test_migration_rejects_prerequisite_cycle(migrated_env) -> None:
    legacy_db, notes_dir, target_db, _ = migrated_env
    with closing(sqlite3.connect(legacy_db)) as con:
        rows = con.execute(
            "SELECT subtopic_id, data FROM curriculum_subtopics WHERE subject_id = 'db' LIMIT 2"
        ).fetchall()
        a_id, b_id = rows[0][0], rows[1][0]
        a_data = json.loads(rows[0][1])
        b_data = json.loads(rows[1][1])
        a_data["prerequisites"] = [b_id]
        b_data["prerequisites"] = [a_id]
        con.execute(
            "UPDATE curriculum_subtopics SET data = ? WHERE subtopic_id = ?",
            (json.dumps(a_data), a_id),
        )
        con.execute(
            "UPDATE curriculum_subtopics SET data = ? WHERE subtopic_id = ?",
            (json.dumps(b_data), b_id),
        )
        con.commit()

    with pytest.raises(ValueError, match="cycle"):
        migrate_legacy_data(legacy_db, notes_dir, target_db)


def test_verify_parity_honors_custom_safe_practical_level_and_catches_mismatches(migrated_env) -> None:
    legacy_db, notes_dir, target_db, _ = migrated_env
    with closing(sqlite3.connect(legacy_db)) as con:
        policy = json.loads(
            con.execute("SELECT data FROM documents WHERE name = 'policy'").fetchone()[0]
        )
        policy.setdefault("milestones", {})["safe_practical_level"] = 4
        con.execute(
            "UPDATE documents SET data = ? WHERE name = 'policy'",
            (json.dumps(policy),),
        )
        con.commit()

    migrate_legacy_data(legacy_db, notes_dir, target_db)
    parity = verify_parity(legacy_db, target_db, notes_dir)
    assert parity["ok"] is True, f"Expected parity OK with level 4, got {parity['mismatches']}"

    # Corrupt a session status and a glossary definition and verify parity catches both.
    with closing(connect_db(target_db)) as con:
        con.execute(
            "UPDATE sessions SET status = 'finished' WHERE id = (SELECT id FROM sessions WHERE status = 'closed' LIMIT 1)"
        )
        con.execute(
            "UPDATE glossary_terms SET definition = 'CORRUPTED' WHERE id = (SELECT MIN(id) FROM glossary_terms)"
        )
        con.commit()

    bad_parity = verify_parity(legacy_db, target_db, notes_dir)
    assert bad_parity["ok"] is False
    assert any("session:" in m and ".status" in m for m in bad_parity["mismatches"])
    assert any("glossary_terms:" in m and ".definition" in m for m in bad_parity["mismatches"])
