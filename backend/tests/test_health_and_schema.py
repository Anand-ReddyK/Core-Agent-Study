import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.db import connect_db
from app.main import create_app

EXPECTED_TABLES = {
    "schema_migrations",
    "meta",
    "policy_config",
    "subjects",
    "topics",
    "subtopics",
    "subtopic_prerequisites",
    "sessions",
    "progress_subtopics",
    "assessment_evidence",
    "milestones",
    "milestone_attempts",
    "misconceptions",
    "notes",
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
    "session_turns",
    "session_summaries",
    "teaching_anchors",
    "visual_artifacts",
    "lesson_pages",
    "recommendation_board",
}


def test_health_initializes_db_and_checkpointer(temp_db_paths: dict[str, Path]) -> None:
    app = create_app()
    with TestClient(app) as client:
        response = client.get("/api/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["db"] == {
        "ready": True,
        "foreign_keys": True,
        "journal_mode": "wal",
        "schema_version": 1,
    }
    assert body["checkpointer"] == {"ready": True}
    assert temp_db_paths["workbench_db"].exists()
    assert temp_db_paths["checkpoints_db"].exists()

    with sqlite3.connect(temp_db_paths["checkpoints_db"]) as cp_con:
        cp_tables = {
            row[0]
            for row in cp_con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
    assert "checkpoints" in cp_tables


def test_schema_creates_all_tables_and_indexes(temp_db_paths: dict[str, Path]) -> None:
    app = create_app()
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200

    with connect_db(temp_db_paths["workbench_db"]) as con:
        tables = {
            row[0]
            for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }
        indexes = {
            row[0]
            for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }

    assert EXPECTED_TABLES.issubset(tables)
    assert "idx_topics_subject" in indexes
    assert "idx_subtopics_subject_topic" in indexes
    assert "idx_evidence_subtopic" in indexes
    assert "idx_flashcards_subject_due" in indexes
    assert "idx_source_subjects_subject" in indexes
    assert "idx_session_turns_session" in indexes
    assert "idx_visual_artifacts_subject_subtopic" in indexes


def test_foreign_keys_and_constraints_enforced(temp_db_paths: dict[str, Path]) -> None:
    app = create_app()
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200

    now = "2026-12-21T00:00:00Z"
    with connect_db(temp_db_paths["workbench_db"]) as con:
        assert con.execute("PRAGMA foreign_keys").fetchone()[0] == 1

        # Missing subject FK rejected.
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO topics (id, subject_id, title, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                ("missing.t1", "missing", "Topic", now, now),
            )

        # Insert valid subject/topic/subtopic and test self-loop constraint.
        con.execute(
            "INSERT INTO subjects (id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
            ("py", "Python", now, now),
        )
        con.execute(
            "INSERT INTO topics (id, subject_id, title, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
            ("py.basics", "py", "Basics", now, now),
        )
        con.execute(
            "INSERT INTO subtopics (id, subject_id, topic_id, title, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            ("py.basics.types", "py", "py.basics", "Types", now, now),
        )
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO subtopic_prerequisites (subtopic_id, prerequisite_id) VALUES (?, ?)",
                ("py.basics.types", "py.basics.types"),
            )

        # Invalid assessment_evidence context rejected.
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                """
                INSERT INTO assessment_evidence (
                    evidence_id, subject_id, subtopic_id, position, timestamp, score, kind, context
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                ("ev-1", "py", "py.basics.types", 0, now, 3.0, "recall", "invalid_context"),
            )

        # recommendation_board enforces single active row (id = 1).
        con.execute(
            "INSERT INTO recommendation_board (id, updated_at) VALUES (1, ?)",
            (now,),
        )
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO recommendation_board (id, updated_at) VALUES (2, ?)",
                (now,),
            )

        # Shared flashcard can be referenced by multiple glossary terms; standalone card needs no term.
        con.execute(
            "INSERT INTO glossaries (subject_id, updated_at) VALUES (?, ?)",
            ("py", now),
        )
        con.execute(
            "INSERT INTO flashcards (id, subject_id, subtopic_id, front, back, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("card-shared", "py", "py.basics.types", "Q1", "A1", now, now),
        )
        con.execute(
            "INSERT INTO flashcards (id, subject_id, subtopic_id, front, back, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("card-standalone", "py", None, "Q2", "A2", now, now),
        )
        con.execute(
            """
            INSERT INTO glossary_terms (subject_id, position, term_key, term, definition, card_id, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ("py", 0, "int", "int", "Integer type", "card-shared", now, now),
        )
        con.execute(
            """
            INSERT INTO glossary_terms (subject_id, position, term_key, term, definition, card_id, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ("py", 1, "integer", "integer", "Whole number", "card-shared", now, now),
        )

        # Multi-subject source join table associates one source with multiple subjects.
        con.execute(
            "INSERT INTO subjects (id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
            ("db", "Databases", now, now),
        )
        con.execute(
            "INSERT INTO sources (id, authority_type, evidence_quality, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
            ("SHARED-SRC", "primary_documentation", "primary", now, now),
        )
        con.execute(
            "INSERT INTO source_subjects (source_id, subject_id, position) VALUES (?, ?, ?)",
            ("SHARED-SRC", "py", 0),
        )
        con.execute(
            "INSERT INTO source_subjects (source_id, subject_id, position) VALUES (?, ?, ?)",
            ("SHARED-SRC", "db", 1),
        )


def test_spa_static_fallback_when_dist_exists(
    temp_db_paths: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    dist_dir = temp_db_paths["tmp_path"] / "dist"
    assets_dir = dist_dir / "assets"
    assets_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text("<html><body>workbench-spa</body></html>", encoding="utf-8")
    (assets_dir / "app.js").write_text("console.log('ok');", encoding="utf-8")
    monkeypatch.setenv("FRONTEND_DIST_DIR", str(dist_dir))

    app = create_app()
    with TestClient(app) as client:
        assert client.get("/").status_code == 200
        assert "workbench-spa" in client.get("/").text
        assert "workbench-spa" in client.get("/subjects/db/notes").text
        assert client.get("/assets/app.js").status_code == 200
        assert "console.log" in client.get("/assets/app.js").text
        assert client.get("/api/does-not-exist").status_code == 404
        assert client.get("/api/health").status_code == 200
