"""HTTP/SSE tests for Resource Agent response shaping, budget, and mixed local/web results."""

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


def _create_session(client: TestClient, *, mode: str = "revise") -> str:
    resp = client.post(
        "/api/sessions",
        json={
            "subject_id": "db",
            "mode": mode,
            "targets": ["db.mvcc"],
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
                    ?, 'primary_documentation', 'primary', 'active',
                    'PostgreSQL MVCC Docs', 'https://www.postgresql.org/docs/current/mvcc.html', ?, ?
                )
                """,
                (source_id, now_iso, now_iso),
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
                                "locators": [{"source_id": source_id, "section": "13.1"}],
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
            "api_key": "tvly-web-test-key",
            "is_enabled": True,
            "fallback_enabled": False,
        },
    )
    assert resp.status_code == 200, resp.text


def _web_transport(
    *,
    search_status: int = 200,
    on_request: Any | None = None,
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if on_request is not None:
            on_request(request)
        if "api.tavily.com" in str(request.url):
            if search_status != 200:
                return httpx.Response(search_status, json={"detail": "search failed"})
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
            "id": f"call-resource-{len(tutor_model.scripted_tool_calls)}",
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
        d for ev, d in events if ev == "tool:end" and d.get("name") == "consult_resource_agent"
    )
    output = end["output"]
    return (output if isinstance(output, dict) else json.loads(output)), events


def test_resource_agent_budget_is_realistic_and_bounds_full_success_and_error_payloads(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    tutor_model = FakeStudyModel(reply_text="Used local material.")
    resource_model = _ResourceModel()
    app.state.model_factory = lambda provider, model_id, session_id=None: (
        resource_model if (session_id or "").endswith(":resource") else tutor_model
    )

    with TestClient(app) as client:
        seed_provider(client)
        long_source_id = "src-" + "S" * 400
        long_claim_id = "claim-" + "C" * 400
        _seed_subject(
            client,
            temp_db_paths["workbench_db"],
            claim_text="LONG_ID_MARKER MVCC visibility keeps readers and writers independent. " + "X" * 2000,
            claim_id=long_claim_id,
            source_id=long_source_id,
        )
        session_id = _create_session(client)

        payload, _ = _run_tool(
            client,
            tutor_model,
            session_id,
            {
                "intent": "Explain LONG_ID_MARKER MVCC visibility",
                "question": "LONG_ID_MARKER MVCC visibility readers writers",
                "material_types": ["claims"],
                "response_budget": 200,
            },
        )
        assert payload["status"] == "error", payload
        assert payload["code"] == "RESOURCE_REQUEST_INVALID", payload
        assert payload["field"] == "response_budget", payload
        assert payload["changed"] is False
        assert len(json.dumps(payload, ensure_ascii=False)) <= payload["budget"]["max_chars"]

        at_floor, _ = _run_tool(
            client,
            tutor_model,
            session_id,
            {
                "intent": "Explain LONG_ID_MARKER MVCC visibility",
                "question": "LONG_ID_MARKER MVCC visibility readers writers",
                "material_types": ["claims"],
                "response_budget": 700,
            },
        )
        assert at_floor["status"] == "error", at_floor
        assert at_floor["code"] == "RESOURCE_REQUEST_INVALID", at_floor
        assert at_floor["field"] == "response_budget", at_floor
        assert at_floor["excerpts"] == []
        assert at_floor["citations"] == []
        assert len(json.dumps(at_floor, ensure_ascii=False)) <= 700, len(
            json.dumps(at_floor, ensure_ascii=False)
        )

        spoof_error, _ = _run_tool(
            client,
            tutor_model,
            session_id,
            {
                "intent": "Explain MVCC visibility",
                "question": "MVCC visibility readers writers",
                "material_types": ["claims"],
                "subject_id": "Z" * 4000,
                "response_budget": 700,
            },
        )
        assert spoof_error["status"] == "error", spoof_error
        assert spoof_error["code"] == "OUT_OF_SCOPE"
        assert len(json.dumps(spoof_error, ensure_ascii=False)) <= 700, len(
            json.dumps(spoof_error, ensure_ascii=False)
        )

        target_error, _ = _run_tool(
            client,
            tutor_model,
            session_id,
            {
                "intent": "Explain MVCC visibility",
                "question": "MVCC visibility readers writers",
                "target_subtopic_ids": ["db." + "T" * 4000],
                "response_budget": 700,
            },
        )
        assert target_error["status"] == "error", target_error
        assert target_error["code"] == "INVALID_TARGET"
        assert len(json.dumps(target_error, ensure_ascii=False)) <= 700, len(
            json.dumps(target_error, ensure_ascii=False)
        )


def test_resource_agent_augments_insufficient_local_hits_with_web_as_mixed(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    tutor_model = FakeStudyModel(reply_text="Used mixed material.")
    resource_model = _ResourceModel()
    requests: list[httpx.Request] = []
    app.state.model_factory = lambda provider, model_id, session_id=None: (
        resource_model if (session_id or "").endswith(":resource") else tutor_model
    )
    app.state.http_transport = _web_transport(on_request=requests.append)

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
                "material_types": ["claims", "resource"],
                "response_budget": 4000,
            },
        )
        assert payload["status"] == "ok", payload
        assert payload["match_type"] == "mixed", payload
        assert payload["changed"] is True, payload
        assert payload["new_active_revision"] is not None, payload
        assert any(req for req in requests if "api.tavily.com" in str(req.url))
        assert payload["excerpts"]
        assert {hit["material_type"] for hit in payload["excerpts"]} >= {"claims", "resource"}
        assert any(
            citation.get("source_id") == "src-pg-docs" for citation in payload["citations"]
        ), payload["citations"]
        assert any(citation.get("url") == PAGE_URL for citation in payload["citations"]), payload[
            "citations"
        ]
        assert "predicate locks" in payload["answer"].lower()
        assert len(json.dumps(payload, ensure_ascii=False)) <= 4000


def test_resource_agent_sufficient_local_hits_do_not_call_web(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    tutor_model = FakeStudyModel(reply_text="Used sufficient local material.")
    resource_model = FakeStudyModel(reply_text=json.dumps({"answer": "Local MVCC answer."}))
    requests: list[httpx.Request] = []

    def fail_transport(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        raise AssertionError(f"Web must not be called for sufficient local material: {request.url}")

    app.state.model_factory = lambda provider, model_id, session_id=None: (
        resource_model if (session_id or "").endswith(":resource") else tutor_model
    )
    app.state.http_transport = httpx.MockTransport(fail_transport)

    with TestClient(app) as client:
        seed_provider(client)
        _seed_subject(
            client,
            temp_db_paths["workbench_db"],
            claim_text="MVCC snapshot visibility keeps readers and writers independent.",
        )
        _configure_search(client)
        session_id = _create_session(client)

        payload, events = _run_tool(
            client,
            tutor_model,
            session_id,
            {
                "intent": "Explain MVCC snapshot visibility",
                "question": "MVCC snapshot visibility readers writers",
                "material_types": ["claims", "resource"],
                "response_budget": 3000,
            },
        )
        assert payload["status"] == "ok", payload
        assert payload["match_type"] == "local", payload
        assert payload["changed"] is False
        assert not requests
        assert not any(
            ev == "tool:start" and d.get("name") == "search_web" for ev, d in events
        )
        assert resource_model.recorded_messages


def test_resource_agent_failed_web_for_insufficient_local_hits_returns_no_guessed_claim_and_bounded_error(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    tutor_model = FakeStudyModel(reply_text="I could not verify that.")
    resource_model = _ResourceModel()
    resource_model.reply_text = (
        "GUESSED_CLAIM_MARKER predicate locks do something invented from incomplete local material."
    )
    app.state.model_factory = lambda provider, model_id, session_id=None: (
        resource_model if (session_id or "").endswith(":resource") else tutor_model
    )
    app.state.http_transport = _web_transport(search_status=401)

    with TestClient(app) as client:
        seed_provider(client)
        _seed_subject(client, temp_db_paths["workbench_db"])
        _configure_search(client)
        session_id = _create_session(client)
        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            revisions_before = int(
                con.execute("SELECT COUNT(*) FROM knowledge_pack_revisions").fetchone()[0]
            )

        payload, _ = _run_tool(
            client,
            tutor_model,
            session_id,
            {
                "intent": "Teach MVCC predicate locks accurately",
                "question": "What do MVCC predicate locks track to prevent phantom anomalies?",
                "material_types": ["claims", "resource"],
                "response_budget": 2500,
            },
        )
        assert payload["status"] == "ok", payload
        assert payload["match_type"] in {"local", "none"}, payload
        assert payload["changed"] is False
        assert payload["added_resource_ids"] == []
        assert payload["new_active_revision"] is None
        assert payload["error_code"] == "auth_error", payload
        assert payload["search_errors"]
        assert payload["search_errors"][0]["code"] == "auth_error"
        assert "GUESSED_CLAIM_MARKER" not in json.dumps(payload)
        assert not resource_model.recorded_messages
        assert "could not verify" in payload["answer"].lower()
        assert len(json.dumps(payload, ensure_ascii=False)) <= 2500, len(
            json.dumps(payload, ensure_ascii=False)
        )
        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            revisions_after = int(
                con.execute("SELECT COUNT(*) FROM knowledge_pack_revisions").fetchone()[0]
            )
        assert revisions_after == revisions_before


def test_resource_agent_settings_exposes_only_canonical_route(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    with TestClient(app) as client:
        assert client.get("/api/settings/resource-agent").status_code == 200
        assert client.get("/api/settings/resource-agent-model").status_code == 404
        assert (
            client.put(
                "/api/settings/resource-agent-model",
                json={"provider_id": None, "model_id": None},
            ).status_code
            == 404
        )
