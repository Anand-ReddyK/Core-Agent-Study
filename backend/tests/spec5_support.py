"""Shared HTTP/SSE and SQLite fixtures for Spec 5 backend tests."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.db import connect_db, dump_json, load_json, utc_now_iso
from app.domain.knowledge_packs import commit_research_batch
from app.runtime.session_prefix import build_prefix_data_for_new_session
from study_support import parse_sse


def seed_legacy_assessment_session(db_path: Path, session_id: str) -> str:
    """Make this temporary session look as it did before automatic assessments."""
    with closing(connect_db(db_path)) as con, con:
        row = con.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        data = load_json(row["data_json"], {})
        data.pop("assessment_contract", None)
        if row["mode"] in {"learn", "revise"}:
            data.update(build_prefix_data_for_new_session(
                db_path, mode=row["mode"], subject_id=row["subject_id"],
                target_ids=load_json(row["targets_json"], []), formal_assessments=False,
            ))
        con.execute("UPDATE sessions SET data_json = ? WHERE id = ?", (dump_json(data), session_id))
    return session_id


def seed_provider(client: TestClient) -> None:
    if client.get("/api/providers/openai").status_code == 404:
        resp = client.post(
            "/api/providers",
            json={
                "id": "openai",
                "name": "OpenAI",
                "kind": "openai",
                "api_key": "sk-test-spec5",
                "default_model": "gpt-4o-mini",
                "is_enabled": True,
            },
        )
        assert resp.status_code == 201, resp.text


def seed_subject_curriculum(client: TestClient) -> None:
    resp = client.post(
        "/api/subjects",
        json={
            "id": "db",
            "title": "Databases",
            "description": "Database internals study track",
            "goal": {
                "purpose": "Backend engineering interviews",
                "urgency": "high",
                "target_depth": "deep",
                "coaching_profile": "direct and rigorous",
            },
            "milestones": [
                {
                    "id": "interview-ready",
                    "label": "Interview Ready",
                    "description": "Explain anomalies and trade-offs independently",
                    "default_level": 3,
                }
            ],
        },
    )
    assert resp.status_code == 201, resp.text
    t_resp = client.post(
        "/api/curriculum/topics",
        json={"id": "db.tx", "subject_id": "db", "title": "Transactions"},
    )
    assert t_resp.status_code == 201, t_resp.text
    st_resp = client.post(
        "/api/curriculum/subtopics",
        json={
            "id": "db.mvcc",
            "subject_id": "db",
            "topic_id": "db.tx",
            "title": "MVCC Isolation",
            "description": "Multi-version concurrency control and snapshot isolation.",
            "outcomes": {"interview_ready": "Explain MVCC visibility rules and write skew."},
        },
    )
    assert st_resp.status_code == 201, st_resp.text


def seed_active_pack(db_path: Path) -> None:
    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute(
                """
                INSERT OR IGNORE INTO sources (id, authority_type, evidence_quality, status, title, url, created_at, updated_at)
                VALUES ('src-pg-docs', 'primary_documentation', 'primary', 'active', 'PostgreSQL MVCC Docs', 'https://www.postgresql.org/docs/current/mvcc.html', ?, ?)
                """,
                (now_iso, now_iso),
            )
            con.execute(
                """
                INSERT OR IGNORE INTO source_subjects (source_id, subject_id, position)
                VALUES ('src-pg-docs', 'db', 0)
                """
            )
            draft = {
                "pack_id": "db.db.mvcc.pack",
                "subtopic_id": "db.mvcc",
                "title": "MVCC Isolation",
                "version_scope": "PostgreSQL 16",
                "outcomes": {"interview_ready": "Explain MVCC visibility rules and write skew."},
                "sources": ["src-pg-docs"],
                "claims": [
                    {
                        "claim_id": "c1",
                        "statement": "MVCC keeps row versions with transaction IDs so readers do not block writers.",
                        "claim_type": "mechanism",
                        "source_ids": ["src-pg-docs"],
                        "locators": [{"source_id": "src-pg-docs", "section": "13.1"}],
                    }
                ],
                "misconceptions": [
                    {
                        "misconception": "Snapshot isolation prevents all serializability anomalies.",
                        "correction": "Snapshot isolation still permits write skew.",
                        "source_ids": ["src-pg-docs"],
                    }
                ],
            }
            commit_research_batch(con, "db", packs=[draft], author="test")
