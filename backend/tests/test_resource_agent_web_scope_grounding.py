"""HTTP/SSE tests for Resource Agent web target agreement, grounding, and excerpt provenance."""

from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from app.db import connect_db, utc_now_iso
from app.domain.knowledge_packs import commit_research_batch
from app.main import create_app
from study_support import FakeStudyModel, parse_sse as _parse_sse
from spec5_support import seed_provider


def _create_session(
    client: TestClient,
    *,
    mode: str = "revise",
    targets: list[str] | None = None,
) -> str:
    resp = client.post(
        "/api/sessions",
        json={
            "subject_id": "db",
            "mode": mode,
            "targets": ["db.mvcc"] if targets is None else targets,
            "provider_id": "openai",
            "model_id": "gpt-4o-mini",
        },
    )
    assert resp.status_code == 201, resp.text
    return str(resp.json()["id"])


def _configure_search(client: TestClient) -> None:
    resp = client.put(
        "/api/settings/search",
        json={
            "provider": "tavily",
            "api_key": "tvly-web-scope-test",
            "is_enabled": True,
            "fallback_enabled": False,
        },
    )
    assert resp.status_code == 200, resp.text


def _seed_subject(client: TestClient, db_path: Path) -> None:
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
    assert (
        client.post(
            "/api/curriculum/topics",
            json={"id": "db.tx", "subject_id": "db", "title": "Transactions"},
        ).status_code
        == 201
    )
    assert (
        client.post(
            "/api/curriculum/subtopics",
            json={
                "id": "db.mvcc",
                "subject_id": "db",
                "topic_id": "db.tx",
                "title": "MVCC Isolation",
                "description": "Multi-version concurrency control and snapshot isolation.",
                "outcomes": {"interview_ready": "Explain MVCC visibility rules and write skew."},
            },
        ).status_code
        == 201
    )
    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute(
                """
                INSERT INTO sources (
                    id, authority_type, evidence_quality, status, title, url, created_at, updated_at
                ) VALUES (
                    'src-pg-docs', 'primary_documentation', 'primary', 'active',
                    'PostgreSQL MVCC Docs', 'https://www.postgresql.org/docs/current/mvcc.html', ?, ?
                )
                """,
                (now_iso, now_iso),
            )
            con.execute(
                "INSERT INTO source_subjects (source_id, subject_id, position) VALUES ('src-pg-docs', 'db', 0)"
            )
            commit_research_batch(
                con,
                "db",
                packs=[
                    {
                        "pack_id": "db.db.mvcc.pack",
                        "subtopic_id": "db.mvcc",
                        "title": "MVCC Isolation",
                        "version_scope": "PostgreSQL 16",
                        "valid_until": None,
                        "outcomes": {
                            "interview_ready": "Explain MVCC visibility rules and write skew."
                        },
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
                ],
                author="test",
            )


def _add_subtopic(
    client: TestClient,
    subtopic_id: str,
    title: str,
    description: str,
    outcomes: dict[str, str],
) -> None:
    resp = client.post(
        "/api/curriculum/subtopics",
        json={
            "id": subtopic_id,
            "subject_id": "db",
            "topic_id": "db.tx",
            "title": title,
            "description": description,
            "outcomes": outcomes,
        },
    )
    assert resp.status_code == 201, resp.text


def _seed_extra_pack(
    db_path: Path,
    *,
    pack_id: str,
    subtopic_id: str,
    title: str,
    version_scope: str,
    outcome_key: str,
    claim_id: str,
    claim_statement: str,
) -> None:
    with closing(connect_db(db_path)) as con:
        with con:
            commit_research_batch(
                con,
                "db",
                packs=[
                    {
                        "pack_id": pack_id,
                        "subtopic_id": subtopic_id,
                        "title": title,
                        "version_scope": version_scope,
                        "valid_until": None,
                        "outcomes": {outcome_key: f"Explain {title}."},
                        "sources": ["src-pg-docs"],
                        "claims": [
                            {
                                "claim_id": claim_id,
                                "statement": claim_statement,
                                "claim_type": "mechanism",
                                "source_ids": ["src-pg-docs"],
                                "locators": [{"source_id": "src-pg-docs", "section": "1"}],
                            }
                        ],
                        "misconceptions": [],
                    }
                ],
                author="test",
            )


def _counts(db_path: Path) -> dict[str, int]:
    tables = (
        "subjects",
        "topics",
        "subtopics",
        "sources",
        "source_subjects",
        "resources",
        "knowledge_packs",
        "knowledge_pack_revisions",
        "notes",
    )
    with closing(connect_db(db_path)) as con:
        return {
            table: int(con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            for table in tables
        }


def _web_transport(
    *,
    page_url: str,
    page_title: str,
    page_text: str,
    search_content: str,
    on_request: Any | None = None,
) -> httpx.MockTransport:
    page_html = (
        f"<html><head><title>{page_title}</title></head><body>"
        f"<h1>{page_title}</h1><p>{page_text}</p></body></html>"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if on_request is not None:
            on_request(request)
        if "api.tavily.com" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "title": page_title,
                            "url": page_url,
                            "content": search_content,
                        }
                    ]
                },
            )
        if str(request.url) == page_url:
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text=page_html,
            )
        return httpx.Response(404, text="unexpected url")

    return httpx.MockTransport(handler)


def _run_consult_tool(
    client: TestClient,
    tutor_model: FakeStudyModel,
    session_id: str,
    *,
    args: dict[str, Any],
    call_id: str = "call-resource-w2",
) -> tuple[dict[str, Any], list[tuple[str, dict[str, Any]]]]:
    tutor_model.scripted_tool_calls = [
        {"id": call_id, "name": "consult_resource_agent", "args": args}
    ]
    response = client.post(
        "/api/chat/stream",
        json={"session_id": session_id, "message": "Continue the lesson."},
    )
    assert response.status_code == 200, response.text
    events = _parse_sse(response.text)
    end = next(
        d for ev, d in events if ev == "tool:end" and d.get("name") == "consult_resource_agent"
    )
    output = end["output"]
    payload = output if isinstance(output, dict) else json.loads(output)
    return payload, events


def test_resource_agent_web_explicit_question_target_never_mutates_unrelated_active_pack(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    tutor_model = FakeStudyModel(reply_text="I could not verify that.")
    resource_model = FakeStudyModel(
        reply_text=json.dumps({"answer": "Log records track changes."})
    )

    def model_factory(provider: Any, model_id: str, session_id: str | None = None) -> Any:
        if (session_id or "").endswith(":resource"):
            return resource_model
        return tutor_model

    app.state.model_factory = model_factory
    page_url = "https://web.example.test/log-records"
    app.state.http_transport = _web_transport(
        page_url=page_url,
        page_title="Log Records",
        page_text="Log records track changes.",
        search_content="Log records track changes.",
    )

    with TestClient(app) as client:
        seed_provider(client)
        _seed_subject(client, temp_db_paths["workbench_db"])
        _add_subtopic(
            client,
            "db.wal",
            "Write-Ahead Log",
            "Durability log flushing rules.",
            {"wal_ready": "Explain WAL flushing."},
        )
        _seed_extra_pack(
            temp_db_paths["workbench_db"],
            pack_id="db.db.wal.pack",
            subtopic_id="db.wal",
            title="Write-Ahead Log",
            version_scope="PostgreSQL 16",
            outcome_key="wal_ready",
            claim_id="wal-c1",
            claim_statement="WAL writes log records before dirty data pages are flushed.",
        )
        _configure_search(client)
        session_id = _create_session(client, mode="revise", targets=["db.mvcc", "db.wal"])
        before = _counts(temp_db_paths["workbench_db"])

        payload, _ = _run_consult_tool(
            client,
            tutor_model,
            session_id,
            args={
                "intent": "Teach MVCC log records",
                "question": "Does MVCC log records work?",
                "material_types": ["resource"],
                "response_budget": 2500,
            },
            call_id="call-resource-w2-wrong-target",
        )
        assert payload["changed"] is False, payload
        assert payload["new_active_revision"] is None, payload
        assert payload["added_resource_ids"] == [], payload
        assert _counts(temp_db_paths["workbench_db"]) == before
        mvcc = client.get("/api/subjects/db/knowledge-packs/db.mvcc").json()
        wal = client.get("/api/subjects/db/knowledge-packs/db.wal").json()
        assert mvcc["active_revision"] == 1
        assert len(mvcc["claims"]) == 1
        assert wal["active_revision"] == 1
        assert len(wal["claims"]) == 1


def test_resource_agent_web_one_shared_generic_token_off_topic_makes_zero_changes(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    tutor_model = FakeStudyModel(reply_text="I could not verify that.")
    resource_model = FakeStudyModel(
        reply_text=json.dumps(
            {
                "answer": "Operating system isolation separates processes and namespaces.",
                "suggested_next_step": "Explain operating system isolation.",
            }
        )
    )

    def model_factory(provider: Any, model_id: str, session_id: str | None = None) -> Any:
        if (session_id or "").endswith(":resource"):
            return resource_model
        return tutor_model

    requests: list[httpx.Request] = []
    app.state.model_factory = model_factory
    page_url = "https://web.example.test/os-isolation"
    app.state.http_transport = _web_transport(
        page_url=page_url,
        page_title="Operating System Isolation",
        page_text="Operating system isolation separates processes and namespaces.",
        search_content="Operating system isolation separates processes and namespaces.",
        on_request=requests.append,
    )

    with TestClient(app) as client:
        seed_provider(client)
        _seed_subject(client, temp_db_paths["workbench_db"])
        _configure_search(client)
        session_id = _create_session(client)
        before = _counts(temp_db_paths["workbench_db"])

        payload, _ = _run_consult_tool(
            client,
            tutor_model,
            session_id,
            args={
                "intent": "Teach operating system isolation accurately",
                "question": "How does operating system isolation work?",
                "material_types": ["resource"],
                "response_budget": 2500,
            },
            call_id="call-resource-w2-off-topic-one-token",
        )
        assert payload.get("error_code") == "OUT_OF_SCOPE", payload
        assert payload["changed"] is False, payload
        assert payload["new_active_revision"] is None, payload
        assert payload["added_resource_ids"] == [], payload
        assert not requests
        assert "Operating system isolation separates" not in json.dumps(payload)
        assert _counts(temp_db_paths["workbench_db"]) == before
        detail = client.get("/api/subjects/db/knowledge-packs/db.mvcc").json()
        assert detail["active_revision"] == 1
        assert len(detail["claims"]) == 1


def test_resource_agent_web_explicit_claim_rejects_ungrounded_answer_without_writes(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    tutor_model = FakeStudyModel(reply_text="I could not verify that.")
    source_id = "web-mvcc-predicate-locks"
    statement = (
        "MVCC predicate locks track reads and writes on ranges to prevent phantom anomalies."
    )
    resource_model = FakeStudyModel(
        reply_text=json.dumps(
            {
                "answer": "UNGROUNDED_GUESS_MARKER chocolate recipe uses butter.",
                "suggested_next_step": "Serve the chocolate recipe.",
                "claims": [
                    {
                        "statement": statement,
                        "source_ids": [source_id],
                        "locators": [
                            {
                                "source_id": source_id,
                                "url": "https://web.example.test/mvcc-predicate-locks",
                                "section": "Read excerpt",
                            }
                        ],
                        "scope": {},
                    }
                ],
            }
        )
    )

    def model_factory(provider: Any, model_id: str, session_id: str | None = None) -> Any:
        if (session_id or "").endswith(":resource"):
            return resource_model
        return tutor_model

    app.state.model_factory = model_factory
    page_url = "https://web.example.test/mvcc-predicate-locks"
    app.state.http_transport = _web_transport(
        page_url=page_url,
        page_title="MVCC Predicate Locks",
        page_text=statement,
        search_content="MVCC predicate locks track reads and writes on ranges.",
    )

    with TestClient(app) as client:
        seed_provider(client)
        _seed_subject(client, temp_db_paths["workbench_db"])
        _configure_search(client)
        session_id = _create_session(client)
        before = _counts(temp_db_paths["workbench_db"])

        payload, _ = _run_consult_tool(
            client,
            tutor_model,
            session_id,
            args={
                "intent": "Teach MVCC predicate locks accurately",
                "question": "What do MVCC predicate locks track to prevent phantom anomalies?",
                "material_types": ["resource"],
                "response_budget": 2500,
            },
            call_id="call-resource-w2-ungrounded-answer",
        )
        assert payload["changed"] is False, payload
        assert payload["new_active_revision"] is None, payload
        assert payload["added_resource_ids"] == [], payload
        assert payload.get("error_code") == "CLAIM_VALIDATION_FAILED", payload
        assert "UNGROUNDED_GUESS_MARKER" not in json.dumps(payload)
        assert _counts(temp_db_paths["workbench_db"]) == before
        detail = client.get("/api/subjects/db/knowledge-packs/db.mvcc").json()
        assert detail["active_revision"] == 1
        assert len(detail["claims"]) == 1


def test_resource_agent_web_multi_target_commit_labels_excerpt_with_selected_target(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    tutor_model = FakeStudyModel(reply_text="WAL explained.")
    resource_model = FakeStudyModel(
        reply_text=json.dumps(
            {
                "answer": "WAL flushes log records before data pages to guarantee durability.",
            }
        )
    )

    def model_factory(provider: Any, model_id: str, session_id: str | None = None) -> Any:
        if (session_id or "").endswith(":resource"):
            return resource_model
        return tutor_model

    app.state.model_factory = model_factory
    page_url = "https://web.example.test/wal-flush"
    app.state.http_transport = _web_transport(
        page_url=page_url,
        page_title="WAL Durability",
        page_text="WAL flushes log records before data pages to guarantee durability.",
        search_content="Write-ahead log flushing.",
    )

    with TestClient(app) as client:
        seed_provider(client)
        _seed_subject(client, temp_db_paths["workbench_db"])
        _add_subtopic(
            client,
            "db.wal",
            "Write-Ahead Log",
            "Durability log flushing rules.",
            {"wal_ready": "Explain WAL flushing."},
        )
        _seed_extra_pack(
            temp_db_paths["workbench_db"],
            pack_id="db.db.wal.pack",
            subtopic_id="db.wal",
            title="Write-Ahead Log",
            version_scope="PostgreSQL 16",
            outcome_key="wal_ready",
            claim_id="wal-c1",
            claim_statement="WAL writes log records before dirty data pages are flushed.",
        )
        _configure_search(client)
        session_id = _create_session(client, mode="revise", targets=["db.mvcc", "db.wal"])

        payload, _ = _run_consult_tool(
            client,
            tutor_model,
            session_id,
            args={
                "intent": "Teach WAL flushing durability while comparing MVCC and WAL",
                "question": "How does WAL write-ahead log flush log records before data pages?",
                "target_subtopic_ids": ["db.mvcc", "db.wal"],
                "material_types": ["resource"],
                "response_budget": 3000,
            },
            call_id="call-resource-w2-wal-excerpt-target",
        )
        assert payload["match_type"] == "web", payload
        assert payload["changed"] is True, payload
        assert payload["new_active_revision"]["subtopic_id"] == "db.wal"
        assert payload["new_active_revision"]["revision"] == 2
        web_excerpts = [
            excerpt
            for excerpt in payload["excerpts"]
            if excerpt.get("material_type") == "resource"
        ]
        assert web_excerpts, payload
        assert all(excerpt.get("subtopic_id") == "db.wal" for excerpt in web_excerpts), payload
        assert not any(
            excerpt.get("subtopic_id") == "db.mvcc" for excerpt in payload["excerpts"]
        ), payload


def test_resource_agent_web_explicit_claim_with_grounded_answer_still_commits(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    tutor_model = FakeStudyModel(reply_text="I could not verify that.")
    source_id = "web-mvcc-predicate-locks"
    statement = (
        "MVCC predicate locks track reads and writes on ranges to prevent phantom anomalies."
    )
    resource_model = FakeStudyModel(
        reply_text=json.dumps(
            {
                "answer": statement,
                "suggested_next_step": "Continue teaching MVCC isolation.",
                "claims": [
                    {
                        "statement": statement,
                        "source_ids": [source_id],
                        "locators": [
                            {
                                "source_id": source_id,
                                "url": "https://web.example.test/mvcc-predicate-locks",
                                "section": "Read excerpt",
                            }
                        ],
                        "scope": {},
                    }
                ],
            }
        )
    )

    def model_factory(provider: Any, model_id: str, session_id: str | None = None) -> Any:
        if (session_id or "").endswith(":resource"):
            return resource_model
        return tutor_model

    app.state.model_factory = model_factory
    page_url = "https://web.example.test/mvcc-predicate-locks"
    app.state.http_transport = _web_transport(
        page_url=page_url,
        page_title="MVCC Predicate Locks",
        page_text=statement,
        search_content="MVCC predicate locks track reads and writes on ranges.",
    )

    with TestClient(app) as client:
        seed_provider(client)
        _seed_subject(client, temp_db_paths["workbench_db"])
        _configure_search(client)
        session_id = _create_session(client)
        before = _counts(temp_db_paths["workbench_db"])

        payload, _ = _run_consult_tool(
            client,
            tutor_model,
            session_id,
            args={
                "intent": "Teach MVCC predicate locks accurately",
                "question": "What do MVCC predicate locks track to prevent phantom anomalies?",
                "material_types": ["resource"],
                "response_budget": 2500,
            },
            call_id="call-resource-w2-grounded-explicit-claim",
        )
        assert payload["status"] == "ok", payload
        assert payload["match_type"] == "web", payload
        assert payload["changed"] is True, payload
        assert payload["new_active_revision"]["subtopic_id"] == "db.mvcc"
        assert payload["new_active_revision"]["revision"] == 2
        assert payload["answer"] == statement
        detail = client.get("/api/subjects/db/knowledge-packs/db.mvcc").json()
        assert detail["active_revision"] == 2
        assert len(detail["claims"]) == 2
        assert detail["claims"][1]["statement"] == statement
        after = _counts(temp_db_paths["workbench_db"])
        assert after["subjects"] == before["subjects"]
        assert after["topics"] == before["topics"]
        assert after["subtopics"] == before["subtopics"]
        assert after["knowledge_pack_revisions"] == before["knowledge_pack_revisions"] + 1
        assert after["sources"] == before["sources"] + 1
        assert after["resources"] == before["resources"] + 1


def test_resource_agent_web_prerequisite_fact_never_leaks_into_active_pack_on_overlap(
    temp_db_paths: dict[str, Path],
) -> None:
    from app.domain.knowledge_packs import get_pack_detail

    app = create_app()
    tutor_model = FakeStudyModel(reply_text="I could not verify that.")
    resource_model = FakeStudyModel(
        reply_text=json.dumps(
            {
                "answer": "Layering basics modules depend on lower layers.",
            }
        )
    )

    def model_factory(provider: Any, model_id: str, session_id: str | None = None) -> Any:
        if (session_id or "").endswith(":resource"):
            return resource_model
        return tutor_model

    app.state.model_factory = model_factory
    page_url = "https://web.example.test/layering-basics"
    app.state.http_transport = _web_transport(
        page_url=page_url,
        page_title="Layering Basics",
        page_text="Layering basics modules depend on lower layers.",
        search_content="Layering basics modules depend on lower layers.",
    )

    with TestClient(app) as client:
        seed_provider(client)
        _seed_subject(client, temp_db_paths["workbench_db"])
        _add_subtopic(
            client,
            "db.layers",
            "Layering Basics",
            "How modules build on lower layers.",
            {"foundation": "Explain layered abstractions."},
        )
        assert (
            client.put(
                "/api/curriculum/subtopics/db.mvcc/prerequisites",
                json={"prerequisite_ids": ["db.layers"]},
            ).status_code
            == 200
        )
        _seed_extra_pack(
            temp_db_paths["workbench_db"],
            pack_id="db.db.layers.pack",
            subtopic_id="db.layers",
            title="Layering Basics",
            version_scope="General",
            outcome_key="foundation",
            claim_id="pre-c1",
            claim_statement="Layering basics modules rely on lower layers.",
        )
        # Give the active target extra lexical overlap with the prerequisite fact.
        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            detail = get_pack_detail(con, "db", "db.mvcc")
            assert detail is not None
            expanded = json.loads(json.dumps(detail["pack"]))
            expanded["claims"].append(
                {
                    "claim_id": "extra-c1",
                    "statement": (
                        "Layering basics modules depend on lower layers for isolation control."
                    ),
                    "claim_type": "mechanism",
                    "source_ids": ["src-pg-docs"],
                    "locators": [{"source_id": "src-pg-docs", "section": "2"}],
                }
            )
            with con:
                commit_research_batch(con, "db", packs=[expanded], author="test")
        _configure_search(client)
        session_id = _create_session(client, mode="revise", targets=["db.mvcc"])
        before = _counts(temp_db_paths["workbench_db"])

        payload, _ = _run_consult_tool(
            client,
            tutor_model,
            session_id,
            args={
                "intent": "Teach prerequisite layering basics as a detour",
                "question": "Explain layering basics modules depend on lower layers.",
                "material_types": ["resource"],
                "response_budget": 2500,
            },
            call_id="call-resource-w2-prerequisite-overlap",
        )
        assert payload["changed"] is False, payload
        assert payload["new_active_revision"] is None, payload
        assert payload["added_resource_ids"] == [], payload
        assert _counts(temp_db_paths["workbench_db"]) == before
        mvcc = client.get("/api/subjects/db/knowledge-packs/db.mvcc").json()
        layers = client.get("/api/subjects/db/knowledge-packs/db.layers").json()
        assert mvcc["active_revision"] == 2
        assert len(mvcc["claims"]) == 2
        assert layers["active_revision"] == 1
        assert len(layers["claims"]) == 1
