"""HTTP/SSE tests for Resource Agent sufficiency and response-budget integrity (R2)."""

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
from spec5_support import parse_sse as _parse_sse, seed_provider
from study_support import FakeStudyModel


PAGE_URL = "https://web.example.test/mvcc-predicate-locks"
PAGE_HTML = (
    "<html><head><title>MVCC Predicate Locks</title></head><body>"
    "<h1>MVCC Predicate Locks</h1>"
    "<p>MVCC predicate locks track reads and writes on ranges to prevent phantom anomalies.</p>"
    "</body></html>"
)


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


def _seed_subject(
    client: TestClient,
    db_path: Path,
    *,
    claim_text: str = "MVCC keeps row versions with transaction IDs so readers do not block writers.",
    claim_id: str = "c1",
    source_id: str = "src-pg-docs",
    source_url: str = "https://www.postgresql.org/docs/current/mvcc.html",
    locator: dict[str, Any] | None = None,
    subtopic_description: str = "Multi-version concurrency control and snapshot isolation.",
) -> None:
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
                "description": subtopic_description,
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
                    ?, 'primary_documentation', 'primary', 'active',
                    'PostgreSQL MVCC Docs', ?, ?, ?
                )
                """,
                (source_id, source_url, now_iso, now_iso),
            )
            con.execute(
                "INSERT INTO source_subjects (source_id, subject_id, position) VALUES (?, 'db', 0)",
                (source_id,),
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
                        "sources": [source_id],
                        "claims": [
                            {
                                "claim_id": claim_id,
                                "statement": claim_text,
                                "claim_type": "mechanism",
                                "source_ids": [source_id],
                                "locators": [
                                    locator
                                    if locator is not None
                                    else {"source_id": source_id, "section": "13.1"}
                                ],
                            }
                        ],
                        "misconceptions": [
                            {
                                "misconception": "Snapshot isolation prevents all serializability anomalies.",
                                "correction": "Snapshot isolation still permits write skew.",
                                "source_ids": [source_id],
                            }
                        ],
                    }
                ],
                author="test",
            )


def _configure_search(client: TestClient) -> None:
    resp = client.put(
        "/api/settings/search",
        json={
            "provider": "tavily",
            "api_key": "tvly-r2-test-key",
            "is_enabled": True,
            "fallback_enabled": False,
        },
    )
    assert resp.status_code == 200, resp.text


def _web_transport(requests: list[httpx.Request]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if "api.tavily.com" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "title": "MVCC Predicate Locks",
                            "url": PAGE_URL,
                            "content": "Track reads and writes on ranges.",
                        }
                    ]
                },
            )
        if str(request.url) == PAGE_URL:
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text=PAGE_HTML,
            )
        return httpx.Response(404, text="unexpected url")

    return httpx.MockTransport(handler)


class _ResourceModel(FakeStudyModel):
    reply_text: str = json.dumps(
        {
            "answer": "MVCC predicate locks track reads and writes on ranges to prevent phantom anomalies.",
            "suggested_next_step": "Continue teaching MVCC isolation.",
        }
    )


def _run_tool(
    client: TestClient,
    tutor_model: FakeStudyModel,
    session_id: str,
    args: dict[str, Any],
) -> tuple[dict[str, Any], list[tuple[str, dict[str, Any]]]]:
    tutor_model.scripted_tool_calls = [
        {
            "id": f"call-resource-r2-{len(tutor_model.scripted_tool_calls)}",
            "name": "consult_resource_agent",
            "args": args,
        }
    ]
    response = client.post(
        "/api/chat/stream",
        json={"session_id": session_id, "message": "Continue the lesson."},
    )
    assert response.status_code == 200, response.text
    events = _parse_sse(response.text)
    end = next(
        d for d in (data for ev, data in events if ev == "tool:end")
        if d.get("name") == "consult_resource_agent"
    )
    output = end["output"]
    return (output if isinstance(output, dict) else json.loads(output)), events


def _revision_count(db_path: Path) -> int:
    with closing(connect_db(db_path)) as con:
        return int(
            con.execute("SELECT COUNT(*) FROM knowledge_pack_revisions").fetchone()[0]
        )


def test_local_sufficiency_uses_intent_and_calls_web_for_missing_teaching_need(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    tutor_model = FakeStudyModel(reply_text="Used mixed material.")
    resource_model = _ResourceModel()
    requests: list[httpx.Request] = []
    app.state.model_factory = lambda provider, model_id, session_id=None: (
        resource_model if (session_id or "").endswith(":resource") else tutor_model
    )
    app.state.http_transport = _web_transport(requests)

    with TestClient(app) as client:
        seed_provider(client)
        _seed_subject(client, temp_db_paths["workbench_db"])
        _configure_search(client)
        session_id = _create_session(client)

        payload, _ = _run_tool(
            client,
            tutor_model,
            session_id,
            {
                "intent": "Teach MVCC predicate locks accurately",
                "question": "What is MVCC?",
                "material_types": ["claims", "resource"],
                "response_budget": 4000,
            },
        )
        assert payload["status"] == "ok", payload
        assert any("api.tavily.com" in str(req.url) for req in requests), requests
        assert payload["match_type"] in {"mixed", "web"}, payload
        assert any(
            citation.get("url") == PAGE_URL for citation in payload["citations"]
        ), payload["citations"]
        assert "predicate locks" in payload["answer"].lower(), payload["answer"]


def test_local_sufficiency_does_not_count_citation_metadata_as_content(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    tutor_model = FakeStudyModel(reply_text="Used mixed material.")
    resource_model = _ResourceModel()
    requests: list[httpx.Request] = []
    app.state.model_factory = lambda provider, model_id, session_id=None: (
        resource_model if (session_id or "").endswith(":resource") else tutor_model
    )
    app.state.http_transport = _web_transport(requests)

    with TestClient(app) as client:
        seed_provider(client)
        _seed_subject(
            client,
            temp_db_paths["workbench_db"],
            source_id="src-predicate-locks-proof",
            locator={
                "source_id": "src-predicate-locks-proof",
                "section": "predicate-locks-evidence",
            },
            subtopic_description="MVCC snapshot visibility and predicate lock proof.",
        )
        _configure_search(client)
        session_id = _create_session(client)

        payload, _ = _run_tool(
            client,
            tutor_model,
            session_id,
            {
                "intent": "Teach MVCC predicate locks proof",
                "question": "What do predicate locks proof show?",
                "material_types": ["claims", "resource"],
                "response_budget": 4000,
            },
        )
        assert payload["status"] == "ok", payload
        assert any("api.tavily.com" in str(req.url) for req in requests), requests
        assert payload["match_type"] in {"mixed", "web"}, payload
        assert any(
            citation.get("url") == PAGE_URL for citation in payload["citations"]
        ), payload["citations"]


def test_impossible_web_budget_is_rejected_before_search_or_mutation(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    tutor_model = FakeStudyModel(reply_text="Used material.")
    resource_model = _ResourceModel()
    requests: list[httpx.Request] = []
    app.state.model_factory = lambda provider, model_id, session_id=None: (
        resource_model if (session_id or "").endswith(":resource") else tutor_model
    )
    app.state.http_transport = _web_transport(requests)

    with TestClient(app) as client:
        seed_provider(client)
        _seed_subject(client, temp_db_paths["workbench_db"])
        _configure_search(client)
        session_id = _create_session(client)
        revisions_before = _revision_count(temp_db_paths["workbench_db"])

        payload, _ = _run_tool(
            client,
            tutor_model,
            session_id,
            {
                "intent": "Teach MVCC predicate locks accurately",
                "question": "What do MVCC predicate locks track to prevent phantom anomalies?",
                "material_types": ["claims", "resource"],
                "response_budget": 900,
            },
        )
        assert payload["status"] == "error", payload
        assert payload["code"] == "RESOURCE_REQUEST_INVALID", payload
        assert payload["field"] == "response_budget", payload
        assert payload["changed"] is False
        assert payload["new_active_revision"] is None
        assert payload["excerpts"] == []
        assert payload["citations"] == []
        assert not requests
        assert not resource_model.recorded_messages
        assert _revision_count(temp_db_paths["workbench_db"]) == revisions_before


def test_accepted_web_budget_preserves_intact_citation_and_revision_and_reports_full_used_chars(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    tutor_model = FakeStudyModel(reply_text="Used web material.")
    resource_model = _ResourceModel()
    requests: list[httpx.Request] = []
    app.state.model_factory = lambda provider, model_id, session_id=None: (
        resource_model if (session_id or "").endswith(":resource") else tutor_model
    )
    app.state.http_transport = _web_transport(requests)

    with TestClient(app) as client:
        seed_provider(client)
        _seed_subject(client, temp_db_paths["workbench_db"])
        _configure_search(client)
        session_id = _create_session(client)

        payload, _ = _run_tool(
            client,
            tutor_model,
            session_id,
            {
                "intent": "Teach MVCC predicate locks accurately",
                "question": "What do MVCC predicate locks track to prevent phantom anomalies?",
                "material_types": ["resource"],
                "response_budget": 2500,
            },
        )
        assert payload["status"] == "ok", payload
        assert payload["match_type"] == "web", payload
        assert payload["changed"] is True, payload
        assert payload["answer"]
        assert payload["excerpts"] and payload["citations"]
        assert len(json.dumps(payload, ensure_ascii=False)) <= 2500
        assert payload["budget"]["used_chars"] == len(
            json.dumps(payload, ensure_ascii=False)
        ), payload["budget"]

        web_citation = next(c for c in payload["citations"] if c.get("url") == PAGE_URL)
        assert web_citation["source_id"] == "web-mvcc-predicate-locks"
        assert web_citation["source_ids"] == ["web-mvcc-predicate-locks"]
        assert web_citation["url"] == PAGE_URL
        excerpt = next(
            item for item in payload["excerpts"] if item.get("material_type") == "resource"
        )
        assert excerpt["id"] == "web-mvcc-predicate-locks"

        revision = payload["new_active_revision"]
        assert revision is not None
        assert revision["pack_id"] == "db.db.mvcc.pack"
        assert revision["subtopic_id"] == "db.mvcc"
        assert revision["revision_id"] == "db.db.mvcc.pack@r2"
        assert revision["status"] == "active"
        assert revision["title"] == "MVCC Isolation"
        assert len(revision["digest"]) == 64
        assert len(revision["content_digest"]) == 64
        assert revision["created_at"]
        for value in revision.values():
            if isinstance(value, str):
                assert not value.endswith("…"), revision


def test_local_claim_budget_keeps_excerpt_id_citation_ids_and_answer_intact(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    tutor_model = FakeStudyModel(reply_text="Used local material.")
    resource_model = _ResourceModel()
    requests: list[httpx.Request] = []
    app.state.model_factory = lambda provider, model_id, session_id=None: (
        resource_model if (session_id or "").endswith(":resource") else tutor_model
    )
    app.state.http_transport = _web_transport(requests)

    with TestClient(app) as client:
        seed_provider(client)
        _seed_subject(client, temp_db_paths["workbench_db"])
        session_id = _create_session(client)

        payload, _ = _run_tool(
            client,
            tutor_model,
            session_id,
            {
                "intent": "Explain MVCC snapshot visibility",
                "question": "MVCC snapshot visibility readers writers",
                "material_types": ["claims"],
                "response_budget": 1000,
            },
        )
        assert payload["status"] == "ok", payload
        assert payload["match_type"] == "local", payload
        assert payload["answer"]
        assert payload["excerpts"] and payload["citations"]
        assert len(json.dumps(payload, ensure_ascii=False)) <= 1000
        assert payload["budget"]["used_chars"] == len(
            json.dumps(payload, ensure_ascii=False)
        ), payload["budget"]
        assert any(
            excerpt.get("id") == "db.db.mvcc.pack:1:c1"
            for excerpt in payload["excerpts"]
        ), payload["excerpts"]
        citation = payload["citations"][0]
        assert citation["source_id"] == "src-pg-docs", citation
        assert citation["source_ids"] == ["src-pg-docs"], citation
        assert citation["locator"] == {
            "source_id": "src-pg-docs",
            "section": "13.1",
        }, citation


def test_local_claim_too_small_for_intact_citation_is_rejected_without_truncation(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    tutor_model = FakeStudyModel(reply_text="Used local material.")
    resource_model = _ResourceModel()
    requests: list[httpx.Request] = []
    app.state.model_factory = lambda provider, model_id, session_id=None: (
        resource_model if (session_id or "").endswith(":resource") else tutor_model
    )
    app.state.http_transport = _web_transport(requests)

    with TestClient(app) as client:
        seed_provider(client)
        _seed_subject(client, temp_db_paths["workbench_db"])
        session_id = _create_session(client)

        payload, _ = _run_tool(
            client,
            tutor_model,
            session_id,
            {
                "intent": "Explain MVCC snapshot visibility",
                "question": "MVCC snapshot visibility readers writers",
                "material_types": ["claims"],
                "response_budget": 700,
            },
        )
        assert payload["status"] == "error", payload
        assert payload["code"] == "RESOURCE_REQUEST_INVALID", payload
        assert payload["field"] == "response_budget", payload
        assert payload["changed"] is False
        assert payload["excerpts"] == []
        assert payload["citations"] == []
        assert "…" not in json.dumps(payload.get("citations") or [])


def test_long_ids_are_rejected_when_budget_cannot_hold_them_intact_or_preserved_when_accepted(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    tutor_model = FakeStudyModel(reply_text="Used local material.")
    resource_model = _ResourceModel()
    requests: list[httpx.Request] = []
    app.state.model_factory = lambda provider, model_id, session_id=None: (
        resource_model if (session_id or "").endswith(":resource") else tutor_model
    )
    app.state.http_transport = _web_transport(requests)
    long_source_id = "src-" + "S" * 240
    long_claim_id = "claim-" + "C" * 240

    with TestClient(app) as client:
        seed_provider(client)
        _seed_subject(
            client,
            temp_db_paths["workbench_db"],
            source_id=long_source_id,
            claim_id=long_claim_id,
        )
        session_id = _create_session(client)
        args = {
            "intent": "Explain MVCC snapshot visibility",
            "question": "MVCC snapshot visibility readers writers",
            "material_types": ["claims"],
        }
        too_small, _ = _run_tool(
            client, tutor_model, session_id, {**args, "response_budget": 900}
        )
        assert too_small["status"] == "error", too_small
        assert too_small["code"] == "RESOURCE_REQUEST_INVALID", too_small
        assert too_small["field"] == "response_budget", too_small
        assert too_small["excerpts"] == []
        assert too_small["citations"] == []

        accepted, _ = _run_tool(
            client, tutor_model, session_id, {**args, "response_budget": 6000}
        )
        assert accepted["status"] == "ok", accepted
        assert len(json.dumps(accepted, ensure_ascii=False)) <= 6000
        assert any(
            excerpt.get("id", "").endswith(f":{long_claim_id}")
            for excerpt in accepted["excerpts"]
        ), accepted["excerpts"]
        assert any(
            citation.get("source_id") == long_source_id
            and citation.get("source_ids") == [long_source_id]
            for citation in accepted["citations"]
        ), accepted["citations"]
