import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import REPO_ROOT, get_settings
from app.db import connect_db, init_db
from app.errors import ApiProblem, api_error_response
from app.main import create_app
from app.schema import SCHEMA_V1_SQL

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
    "coach_board_receipts",
    "provider_profiles",
    "provider_models",
    "search_settings",
    "model_usage",
    "session_events",
    "subject_drafts",
    "builder_runs",
    "builder_run_events",
    "resources",
    "resource_gaps",
    "learning_records",
    "study_runs",
    "study_operations",
    "research_batch_progress",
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
        "schema_version": 19,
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
    assert "idx_provider_models_provider" in indexes
    assert "idx_model_usage_session" in indexes
    assert "idx_session_events_session" in indexes
    assert "idx_builder_runs_record" in indexes
    assert "idx_builder_runs_mode_record" in indexes
    assert "idx_builder_run_events_run" in indexes
    assert "idx_model_usage_builder_run" in indexes
    assert "idx_model_usage_builder_record" in indexes
    assert "idx_resources_subject_kind" in indexes
    assert "idx_resource_gaps_subject_status" in indexes
    assert "idx_learning_records_subject_status" in indexes
    assert "idx_misconceptions_learning_record" in indexes
    assert "idx_research_batch_progress_session" in indexes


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


def test_upgrades_v1_database_to_v2_preserving_rows_idempotently(
    temp_db_paths: dict[str, Path],
) -> None:
    db_path = temp_db_paths["workbench_db"]
    now = "2026-12-21T00:00:00Z"

    with connect_db(db_path) as con:
        con.executescript(SCHEMA_V1_SQL)
        con.execute("PRAGMA foreign_keys = ON")
        con.execute(
            "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
            (1, "initial_multi_subject_schema", now),
        )
        con.execute(
            "INSERT INTO subjects (id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
            ("algos", "Algorithms", now, now),
        )
        con.execute(
            """
            INSERT INTO sessions (id, subject_id, mode, started_at, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            ("sess-1", "algos", "learn", now, now, now),
        )
        con.commit()

    first = init_db(db_path)
    second = init_db(db_path)

    assert first["schema_version"] == 19
    assert second["schema_version"] == 19

    with connect_db(db_path) as con:
        versions = [
            row[0]
            for row in con.execute(
                "SELECT version FROM schema_migrations ORDER BY version"
            ).fetchall()
        ]
        assert versions == list(range(1, 20))
        assert con.execute("SELECT title FROM subjects WHERE id = 'algos'").fetchone()[0] == "Algorithms"
        assert con.execute("SELECT mode FROM sessions WHERE id = 'sess-1'").fetchone()[0] == "learn"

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
        assert {
            "provider_profiles",
            "provider_models",
            "search_settings",
            "model_usage",
            "session_events",
            "subject_drafts",
            "builder_runs",
            "builder_run_events",
            "resources",
            "resource_gaps",
        }.issubset(tables)
        assert "idx_provider_models_provider" in indexes
        assert "idx_model_usage_session" in indexes
        assert "idx_session_events_session" in indexes
        assert "idx_builder_runs_record" in indexes
        assert "idx_builder_run_events_run" in indexes
        assert "idx_model_usage_builder_run" in indexes

        # Verify v2 constraints: invalid kind rejected, search_settings singleton enforced.
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                """
                INSERT INTO provider_profiles (id, name, kind, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                ("bad", "Bad", "unknown_kind", now, now),
            )
        con.execute(
            "INSERT INTO search_settings (id, updated_at) VALUES (1, ?)",
            (now,),
        )
        fallback_default = con.execute(
            "SELECT fallback_enabled FROM search_settings WHERE id = 1"
        ).fetchone()[0]
        assert fallback_default == 0
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO search_settings (id, updated_at) VALUES (2, ?)",
                (now,),
            )


def test_api_problem_handler_and_di_state_defaults(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    assert app.state.model_factory is None
    assert app.state.http_transport is None
    assert app.state.chat_tools is None
    assert app.state.chat_graph_builder is None

    sentinel = object()
    app.state.model_factory = sentinel

    @app.get("/api/_test-problem")
    async def raise_problem() -> None:
        raise ApiProblem(
            400,
            "MISSING_API_KEY",
            "API key is required for OpenAI.",
            provider_id="openai",
            field="api_key",
        )

    @app.get("/api/_test-extra")
    async def extra_error():
        return api_error_response(
            401,
            "INVALID_API_KEY",
            "Rejected by upstream.",
            extra={"ok": False},
        )

    with TestClient(app) as client:
        assert app.state.model_factory is sentinel
        res = client.get("/api/_test-problem")
        assert res.status_code == 400
        assert res.json() == {
            "detail": "API key is required for OpenAI.",
            "error": {
                "code": "MISSING_API_KEY",
                "message": "API key is required for OpenAI.",
                "provider_id": "openai",
                "field": "api_key",
            },
        }

        extra_res = client.get("/api/_test-extra")
        assert extra_res.status_code == 401
        assert extra_res.json() == {
            "detail": "Rejected by upstream.",
            "error": {
                "code": "INVALID_API_KEY",
                "message": "Rejected by upstream.",
            },
            "ok": False,
        }


def test_settings_env_file_and_seed_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("WORKBENCH_ENV_FILE", raising=False)
    monkeypatch.delenv("WORKBENCH_SEED_FROM_ENV", raising=False)
    default_cfg = get_settings()
    assert default_cfg.seed_from_env is True
    assert default_cfg.env_file == REPO_ROOT / ".env"

    monkeypatch.setenv("WORKBENCH_SEED_FROM_ENV", "0")
    disabled_cfg = get_settings()
    assert disabled_cfg.seed_from_env is False
    assert disabled_cfg.env_file is None

    monkeypatch.setenv("WORKBENCH_SEED_FROM_ENV", "false")
    assert get_settings().seed_from_env is False

    custom_env = Path("/tmp/custom-study.env")
    monkeypatch.setenv("WORKBENCH_ENV_FILE", str(custom_env))
    custom_cfg = get_settings()
    assert custom_cfg.env_file == custom_env


def test_v8_to_v9_migration_preserves_workspace_data_and_backfills_mission(
    temp_db_paths: dict[str, Path],
) -> None:
    from app.db import MIGRATIONS, init_db

    db_path = temp_db_paths["workbench_db"]
    now = "2026-12-21T00:00:00Z"
    with connect_db(db_path) as con:
        for version, name, sql in MIGRATIONS[:8]:
            con.executescript(sql)
            con.execute(
                "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                (version, name, now),
            )
        con.execute(
            "INSERT INTO subjects (id, title, description, goal_json, cadence_json, milestones_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "algos",
                "Algorithms",
                "Graph algorithms",
                '{"purpose": "Pass interviews", "urgency": "high", "target_depth": "deep", '
                '"target_date": "2027-02-01", "coaching_profile": "direct drills", '
                '"legacy_default_target": "safe", "custom_key": "keep", '
                '"nested_extension": {"keep": true}}',
                '{"frequency": "weekly", "target_session_minutes": 30}',
                '[]',
                now,
                now,
            ),
        )
        con.execute(
            "INSERT INTO topics (id, subject_id, title, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
            ("algos.graphs", "algos", "Graphs", now, now),
        )
        con.execute(
            "INSERT INTO subtopics (id, subject_id, topic_id, title, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            ("algos.graphs.bfs", "algos", "algos.graphs", "BFS", now, now),
        )
        con.execute(
            "INSERT INTO glossaries (subject_id, schema_version, updated_at) VALUES (?, ?, ?)",
            ("algos", 1, now),
        )
        con.execute(
            """
            INSERT INTO glossary_terms (
                subject_id, position, term_key, term, definition, tier,
                introduced_subtopic_id, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ("algos", 0, "vertex", "Vertex", "A graph node.", "must-know", "algos.graphs.bfs", now, now),
        )
        term_id = int(con.execute("SELECT id FROM glossary_terms WHERE term_key = 'vertex'").fetchone()[0])
        con.execute(
            "INSERT INTO glossary_aliases (term_id, position, alias) VALUES (?, ?, ?)",
            (term_id, 0, "node"),
        )
        con.execute(
            "INSERT INTO glossary_avoid (term_id, position, term, why) VALUES (?, ?, ?, ?)",
            (term_id, 0, "point", "Ambiguous with coordinates."),
        )
        con.execute(
            "INSERT INTO sources (id, authority_type, evidence_quality, status, title, url, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ("SRC-CLRS", "authoritative_textbook", "primary", "active", "CLRS", "https://example.test/clrs", now, now),
        )
        con.execute(
            "INSERT INTO source_subjects (source_id, subject_id, position) VALUES (?, ?, ?)",
            ("SRC-CLRS", "algos", 0),
        )
        con.execute(
            "INSERT INTO glossary_sources (term_id, position, source_id) VALUES (?, ?, ?)",
            (term_id, 0, "SRC-CLRS"),
        )
        con.execute(
            "INSERT INTO glossary_used_in (term_id, position, subtopic_id) VALUES (?, ?, ?)",
            (term_id, 0, "algos.graphs.bfs"),
        )
        con.commit()

    init_db(db_path)
    init_db(db_path)

    with connect_db(db_path) as con:
        versions = [row[0] for row in con.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()]
        assert versions == list(range(1, 20))
        subject = con.execute("SELECT title, goal_json FROM subjects WHERE id = 'algos'").fetchone()
        assert subject["title"] == "Algorithms"
        import json

        goal = json.loads(subject["goal_json"])
        assert goal["why"] == "Pass interviews"
        assert goal["purpose"] == "Pass interviews"
        assert goal["success_looks_like"] == []
        assert goal["constraints"] == []
        assert goal["out_of_scope"] == []
        assert goal["urgency"] == "high"
        assert goal["target_depth"] == "deep"
        assert goal["target_date"] == "2027-02-01"
        assert goal["coaching_profile"] == "direct drills"
        assert goal["legacy_default_target"] == "safe"
        assert goal["custom_key"] == "keep"
        assert goal["nested_extension"] == {"keep": True}
        assert con.execute("SELECT COUNT(*) FROM subjects WHERE id = 'algos'").fetchone()[0] == 1
        assert con.execute("SELECT title FROM sources WHERE id = 'SRC-CLRS'").fetchone()[0] == "CLRS"
        assert con.execute("SELECT subject_id FROM source_subjects WHERE source_id = 'SRC-CLRS'").fetchone()[0] == "algos"
        assert con.execute("SELECT alias FROM glossary_aliases WHERE term_id = ?", (term_id,)).fetchone()[0] == "node"
        assert con.execute("SELECT term, why FROM glossary_avoid WHERE term_id = ?", (term_id,)).fetchone()[:] == (
            "point",
            "Ambiguous with coordinates.",
        )
        assert con.execute("SELECT source_id FROM glossary_sources WHERE term_id = ?", (term_id,)).fetchone()[0] == "SRC-CLRS"
        assert con.execute("SELECT subtopic_id FROM glossary_used_in WHERE term_id = ?", (term_id,)).fetchone()[0] == "algos.graphs.bfs"
        term_cols = {row[1] for row in con.execute("PRAGMA table_info(glossary_terms)").fetchall()}
        assert {"cluster", "ambiguity_note"} <= term_cols
        migrated_term = con.execute(
            "SELECT cluster, ambiguity_note, introduced_subtopic_id, introduced_session_id FROM glossary_terms WHERE id = ?",
            (term_id,),
        ).fetchone()
        assert migrated_term["cluster"] is None
        assert migrated_term["ambiguity_note"] is None
        assert migrated_term["introduced_subtopic_id"] == "algos.graphs.bfs"
        assert migrated_term["introduced_session_id"] is None
        tables = {
            row[0]
            for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }
        assert {"resources", "resource_gaps"} <= tables

        # Foundation tables enforce kind/status constraints and subject isolation.
        con.execute(
            """
            INSERT INTO resources (
                id, subject_id, source_id, kind, annotation, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            ("r1", "algos", "SRC-CLRS", "knowledge", "Covers graph traversal proofs.", now, now),
        )
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                """
                INSERT INTO resources (
                    id, subject_id, source_id, kind, annotation, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                ("bad", "algos", "SRC-CLRS", "better", "Invalid kind.", now, now),
            )
        con.execute(
            """
            INSERT INTO resource_gaps (
                id, subject_id, title, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            ("g1", "algos", "Amortized analysis", "open", now, now),
        )
        # Resolving resource is optional for gaps; covered gaps may point at one.
        con.execute(
            """
            INSERT INTO resource_gaps (
                id, subject_id, title, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            ("g2", "algos", "Covered without a link", "covered", now, now),
        )
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                """
                INSERT INTO resource_gaps (
                    id, subject_id, title, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                ("bad-gap", "algos", "Invalid status", "done", now, now),
            )
        con.execute(
            """
            UPDATE resource_gaps
            SET status = 'covered', resolving_resource_id = 'r1'
            WHERE id = 'g1'
            """
        )
