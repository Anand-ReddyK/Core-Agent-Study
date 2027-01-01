"""HTTP/SSE tests for Resource Agent web research and active-pack auto-commit (#98)."""

from __future__ import annotations

from contextlib import closing
import hashlib
import json
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient
from langchain_core.messages import BaseMessage

from app.db import connect_db, utc_now_iso
from app.domain.knowledge_packs import commit_research_batch
from app.domain.resource_reads import source_provenance_from_row
from app.main import create_app
from spec5_support import parse_sse as _parse_sse, seed_provider
from study_support import FakeStudyModel


def _create_session(
    client: TestClient,
    *,
    mode: str = "learn",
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


def _configure_search(
    client: TestClient,
    *,
    api_key: str = "tvly-web-test-key",
    fallback_enabled: bool = False,
) -> None:
    resp = client.put(
        "/api/settings/search",
        json={
            "provider": "tavily",
            "api_key": api_key,
            "is_enabled": True,
            "fallback_enabled": fallback_enabled,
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


MCVCC_PAGE_URL = "https://web.example.test/mvcc-predicate-locks"
MVCC_PAGE_HTML = (
    "<html><head><title>MVCC Predicate Locks</title></head><body>"
    "<h1>MVCC Predicate Locks</h1>"
    "<p>MVCC predicate locks track reads and writes on ranges to prevent phantom anomalies.</p>"
    "</body></html>"
)


def _web_transport(
    *,
    search_status: int = 200,
    page_status: int = 200,
    page_url: str = MCVCC_PAGE_URL,
    page_html: str = MVCC_PAGE_HTML,
    search_body: dict[str, Any] | None = None,
    fallback_html: str | None = None,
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
                json=search_body
                or {
                    "results": [
                        {
                            "title": "MVCC Predicate Locks",
                            "url": page_url,
                            "content": "Track reads and writes on ranges.",
                        }
                    ]
                },
            )
        if "html.duckduckgo.com" in str(request.url):
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text=fallback_html
                or (
                    '<html><body><div class="result">'
                    f'<a class="result__a" href="{page_url}">MVCC Predicate Locks</a>'
                    '<div class="result__snippet">Track reads and writes on ranges.</div>'
                    "</div></body></html>"
                ),
            )
        if str(request.url).startswith(page_url.split("/docs")[0]):
            if request.url.path == httpx.URL(page_url).path:
                if page_status != 200:
                    return httpx.Response(page_status, text="failed page")
                return httpx.Response(
                    200,
                    headers={"content-type": "text/html; charset=utf-8"},
                    text=page_html,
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


def test_resource_agent_web_research_reads_page_commits_active_pack_revision_and_verifier_accepts_next_turn(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    tutor_model = FakeStudyModel(
        scripted_tool_calls=[
            {
                "id": "call-resource-web",
                "name": "consult_resource_agent",
                "args": {
                    "intent": "Teach MVCC predicate locks accurately",
                    "question": "What do MVCC predicate locks track to prevent phantom anomalies?",
                    "teaching_context": "Explaining MVCC isolation",
                    "material_types": ["resource"],
                    "depth": "standard",
                    "response_budget": 4000,
                },
            }
        ],
        reply_text=(
            "MVCC predicate locks track reads and writes on ranges to prevent phantom anomalies."
        ),
    )
    resource_model = _ResourceModel()
    verifier_model = FakeStudyModel(
        reply_text=json.dumps(
            {
                "status": "verified",
                "note": "Matches the updated active source material.",
                "claim_id": "resource-claim-1",
                "source_ids": [],
                "locator": None,
                "pointer": None,
            }
        )
    )

    def model_factory(provider: Any, model_id: str, session_id: str | None = None) -> Any:
        suffix = session_id or ""
        if suffix.endswith(":resource"):
            return resource_model
        if suffix.endswith(":verification"):
            return verifier_model
        return tutor_model

    app.state.model_factory = model_factory
    app.state.http_transport = _web_transport()

    with TestClient(app) as client:
        seed_provider(client)
        _seed_subject(client, temp_db_paths["workbench_db"])
        _configure_search(client)
        session_id = _create_session(client)

        response = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Teach me MVCC predicate locks."},
        )
        assert response.status_code == 200, response.text
        events = _parse_sse(response.text)
        tool_ends = [d for ev, d in events if ev == "tool:end"]
        consult_end = next(d for d in tool_ends if d.get("name") == "consult_resource_agent")
        payload = json.loads(consult_end["output"])

        assert payload["status"] == "ok", payload
        assert payload["match_type"] == "web", payload
        assert payload["changed"] is True, payload
        assert payload["added_or_changed"] is True, payload
        assert len(payload["added_resource_ids"]) == 1, payload
        assert payload["new_resource_ids"] == payload["added_resource_ids"]
        revision = payload["new_active_revision"]
        assert revision is not None, payload
        assert revision["subtopic_id"] == "db.mvcc"
        assert revision["revision"] == 2
        assert payload["answer"]
        assert "predicate locks" in payload["answer"].lower()
        assert payload["citations"]
        assert any(
            citation.get("url") == MCVCC_PAGE_URL for citation in payload["citations"]
        ), payload["citations"]
        assert payload["excerpts"]
        assert "phantom anomalies" in payload["excerpts"][0]["excerpt"]
        assert "Knowledge Pack" not in payload["answer"]
        assert "consult_resource_agent" not in json.dumps(payload)

        # External search/fetch steps are recorded as tool activity and stage events.
        assert any(
            ev == "tool:start" and d.get("name") == "search_web" for ev, d in events
        ), events
        assert any(
            ev == "tool:end" and d.get("name") == "search_web" and d.get("status") == "ok"
            for ev, d in events
        ), events
        assert any(
            ev == "tool:start" and d.get("name") == "fetch_url" for ev, d in events
        ), events
        assert any(
            ev == "tool:end" and d.get("name") == "fetch_url" and d.get("status") == "ok"
            for ev, d in events
        ), events

        # Resource model role was used and never received the learner transcript.
        assert resource_model.recorded_messages
        resource_prompt = "\n".join(
            str(getattr(message, "content", "")) for message in resource_model.recorded_messages[-1]
        )
        assert "Teach me MVCC predicate locks." not in resource_prompt
        assert "predicate locks" in resource_prompt.lower()
        assert "phantom anomalies" in resource_prompt

        # New active Knowledge Pack revision preserves history and prior pack content.
        detail = client.get("/api/subjects/db/knowledge-packs/db.mvcc").json()
        assert detail["active_revision"] == 2, detail
        assert detail["status"] == "active"
        revs = {r["revision"]: r["status"] for r in detail["revisions"]}
        assert revs == {1: "superseded", 2: "active"}, revs
        pack_body = detail["pack"]
        assert pack_body["title"] == "MVCC Isolation"
        assert pack_body["version_scope"] == "PostgreSQL 16"
        assert pack_body["outcomes"] == {
            "interview_ready": "Explain MVCC visibility rules and write skew."
        }
        assert "src-pg-docs" in pack_body["sources"]
        statements = [claim["statement"] for claim in detail["claims"]]
        assert len(detail["claims"]) == 2, detail["claims"]
        assert "MVCC keeps row versions with transaction IDs" in statements[0]
        new_claim = detail["claims"][1]
        assert "predicate locks" in new_claim["statement"].lower()
        new_source_id = next(s for s in pack_body["sources"] if s != "src-pg-docs")
        assert new_claim["source_ids"] == [new_source_id]
        assert new_claim["locators"], new_claim
        assert any(
            isinstance(loc, dict) and loc.get("source_id") == new_source_id
            for loc in new_claim["locators"]
        )
        assert detail["pack"]["misconceptions"][0]["misconception"].startswith(
            "Snapshot isolation prevents"
        )

        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            rev = con.execute(
                "SELECT author, content_digest FROM knowledge_pack_revisions WHERE subtopic_id = ? AND revision = 2",
                ("db.mvcc",),
            ).fetchone()
            review = con.execute(
                "SELECT reviewer_identity, reviewer_kind, decision, content_digest FROM knowledge_pack_reviews WHERE pack_id = ? AND revision = 2",
                ("db.db.mvcc.pack",),
            ).fetchone()
            source = con.execute("SELECT * FROM sources WHERE id = ?", (new_source_id,)).fetchone()
            linked = con.execute(
                "SELECT 1 FROM source_subjects WHERE source_id = ? AND subject_id = 'db'",
                (new_source_id,),
            ).fetchone()
            assert source is not None
            assert linked is not None
            assert source["url"] == MCVCC_PAGE_URL
            assert source_provenance_from_row(source) is not None
            assert rev is not None
            assert rev["author"] == "agent:resource-agent"
            assert review is not None
            assert review["reviewer_kind"] == "agent"
            assert review["decision"] == "approved"
            assert review["content_digest"] == rev["content_digest"]

        resources = client.get("/api/subjects/db/resources").json()
        new_resource = next(r for r in resources if r["source_id"] == new_source_id)
        assert new_resource["kind"] == "knowledge"
        assert "predicate locks" in new_resource["read_excerpt"].lower()
        assert len(new_resource["read_excerpt"]) <= 4000
        assert new_resource["read_excerpt_fetched_at"]
        assert new_resource["read_excerpt_checksum"] == hashlib.sha256(
            new_resource["read_excerpt"].encode("utf-8")
        ).hexdigest()

        # Revision revalidation metadata is recorded in usage under the resource role.
        usage = client.get(f"/api/sessions/{session_id}/usage").json()
        assert any(
            call["role"] == "resource" and call["kind"] == "background"
            for call in usage["calls"]
        ), usage
        assert any(call["role"] == "verifier" for call in usage["calls"]), usage

        # Verifier accepted the turn against the new active revision and saw the new claim/source.
        assert verifier_model.recorded_messages
        verifier_prompt = "\n".join(
            str(getattr(msg, "content", "")) for msg in verifier_model.recorded_messages[-1]
        )
        assert "MVCC predicate locks track reads and writes on ranges" in verifier_prompt
        assert new_source_id in verifier_prompt
        assert MCVCC_PAGE_URL in verifier_prompt
        verification_events = [d for ev, d in events if ev == "verification"]
        assert verification_events
        assert verification_events[-1]["status"] == "verified"

        # Next learner turn still verifies against the persisted new revision.
        tutor_model.scripted_tool_calls = []
        next_response = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Remind me about predicate locks."},
        )
        assert next_response.status_code == 200, next_response.text
        next_events = _parse_sse(next_response.text)
        assert len(verifier_model.recorded_messages) >= 2
        next_verifier_prompt = "\n".join(
            str(getattr(msg, "content", "")) for msg in verifier_model.recorded_messages[-1]
        )
        assert "MVCC predicate locks track reads and writes on ranges" in next_verifier_prompt
        assert new_source_id in next_verifier_prompt
        assert any(
            ev == "verification" and d.get("status") == "verified"
            for ev, d in next_events
        ), next_events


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


def _run_consult_tool(
    client: TestClient,
    tutor_model: FakeStudyModel,
    session_id: str,
    *,
    args: dict[str, Any],
    call_id: str = "call-resource-check",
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


def test_resource_agent_web_search_auth_failure_and_missing_credentials_make_zero_changes(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    tutor_model = FakeStudyModel(reply_text="I could not verify that.")
    resource_model = _ResourceModel()

    def model_factory(provider: Any, model_id: str, session_id: str | None = None) -> Any:
        if (session_id or "").endswith(":resource"):
            return resource_model
        return tutor_model

    app.state.model_factory = model_factory
    app.state.http_transport = _web_transport(search_status=401)

    with TestClient(app) as client:
        seed_provider(client)
        _seed_subject(client, temp_db_paths["workbench_db"])
        _configure_search(client, api_key="tvly-secret-auth-key-9999")
        session_id = _create_session(client)
        before = _counts(temp_db_paths["workbench_db"])

        payload, events = _run_consult_tool(
            client,
            tutor_model,
            session_id,
            args={
                "intent": "Teach MVCC predicate locks accurately",
                "question": "What do MVCC predicate locks track to prevent phantom anomalies?",
                "material_types": ["resource"],
                "response_budget": 2500,
            },
        )
        assert payload["status"] == "ok"
        assert payload["match_type"] == "none"
        assert payload["changed"] is False
        assert payload["added_resource_ids"] == []
        assert payload["new_active_revision"] is None
        assert payload["error_code"] == "auth_error", payload
        assert payload["search_errors"]
        assert payload["search_errors"][0]["code"] == "auth_error"
        assert "could not verify" in payload["answer"].lower()
        assert "tvly-secret-auth-key-9999" not in json.dumps(payload)
        assert not resource_model.recorded_messages
        assert any(
            ev == "tool:end" and d.get("name") == "search_web" and d.get("status") == "error"
            for ev, d in events
        )
        assert _counts(temp_db_paths["workbench_db"]) == before

        # Missing search credentials also produce a structured failure without network or mutation.
        assert client.delete("/api/settings/search").status_code == 200

        def fail_transport(request: httpx.Request) -> httpx.Response:
            raise AssertionError(f"Network must not be called without credentials: {request.url}")

        app.state.http_transport = httpx.MockTransport(fail_transport)
        missing_payload, _ = _run_consult_tool(
            client,
            tutor_model,
            session_id,
            args={
                "intent": "Teach MVCC predicate locks accurately",
                "question": "What do MVCC predicate locks track to prevent phantom anomalies?",
                "material_types": ["resource"],
                "response_budget": 2500,
            },
            call_id="call-resource-missing-key",
        )
        assert missing_payload["match_type"] == "none"
        assert missing_payload["changed"] is False
        assert missing_payload["error_code"] == "missing_key", missing_payload
        assert "could not verify" in missing_payload["answer"].lower()
        assert not resource_model.recorded_messages
        assert _counts(temp_db_paths["workbench_db"]) == before


def test_resource_agent_web_fallback_only_search_returns_cited_suggestion_without_commit(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    tutor_model = FakeStudyModel(reply_text="I could not verify that.")
    resource_model = _ResourceModel()

    def model_factory(provider: Any, model_id: str, session_id: str | None = None) -> Any:
        if (session_id or "").endswith(":resource"):
            return resource_model
        return tutor_model

    app.state.model_factory = model_factory
    app.state.http_transport = _web_transport(search_status=401)

    with TestClient(app) as client:
        seed_provider(client)
        _seed_subject(client, temp_db_paths["workbench_db"])
        _configure_search(client, fallback_enabled=True)
        session_id = _create_session(client)
        before = _counts(temp_db_paths["workbench_db"])

        payload, events = _run_consult_tool(
            client,
            tutor_model,
            session_id,
            args={
                "intent": "Teach MVCC predicate locks accurately",
                "question": "What do MVCC predicate locks track to prevent phantom anomalies?",
                "material_types": ["resource"],
                "response_budget": 2500,
            },
            call_id="call-resource-fallback-only",
        )
        assert payload["match_type"] == "web", payload
        assert payload["changed"] is False, payload
        assert payload["added_or_changed"] is False
        assert payload["added_resource_ids"] == []
        assert payload["new_active_revision"] is None
        assert payload["answer"]
        assert "predicate locks" in payload["answer"].lower()
        assert payload["citations"]
        assert any(
            citation.get("url") == MCVCC_PAGE_URL for citation in payload["citations"]
        ), payload["citations"]
        assert payload["search_errors"]
        assert any(
            err.get("code") == "auth_error" for err in payload["search_errors"]
        ), payload["search_errors"]
        assert resource_model.recorded_messages
        assert _counts(temp_db_paths["workbench_db"]) == before
        detail = client.get("/api/subjects/db/knowledge-packs/db.mvcc").json()
        assert detail["active_revision"] == 1
        assert len(detail["claims"]) == 1
        assert any(
            ev == "tool:end" and d.get("name") == "fetch_url" and d.get("status") == "ok"
            for ev, d in events
        ), events


def test_resource_agent_web_fetch_failure_and_blank_page_make_zero_changes(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    tutor_model = FakeStudyModel(reply_text="I could not verify that.")
    resource_model = _ResourceModel()

    def model_factory(provider: Any, model_id: str, session_id: str | None = None) -> Any:
        if (session_id or "").endswith(":resource"):
            return resource_model
        return tutor_model

    app.state.model_factory = model_factory
    app.state.http_transport = _web_transport(page_status=403)

    with TestClient(app) as client:
        seed_provider(client)
        _seed_subject(client, temp_db_paths["workbench_db"])
        _configure_search(client)
        session_id = _create_session(client)
        before = _counts(temp_db_paths["workbench_db"])

        payload, events = _run_consult_tool(
            client,
            tutor_model,
            session_id,
            args={
                "intent": "Teach MVCC predicate locks accurately",
                "question": "What do MVCC predicate locks track to prevent phantom anomalies?",
                "material_types": ["resource"],
                "response_budget": 2500,
            },
        )
        assert payload["match_type"] == "none"
        assert payload["changed"] is False
        assert payload["added_resource_ids"] == []
        assert payload["new_active_revision"] is None
        assert payload["error_code"] == "access_denied", payload
        assert any(
            err.get("provider") == "fetch" and err.get("status_code") == 403
            for err in payload["search_errors"]
        ), payload["search_errors"]
        assert "could not verify" in payload["answer"].lower()
        assert not resource_model.recorded_messages
        assert any(
            ev == "tool:end" and d.get("name") == "fetch_url" and d.get("status") == "error"
            for ev, d in events
        )
        assert _counts(temp_db_paths["workbench_db"]) == before

        # A 200 response with no usable content is not a successful read either.
        app.state.http_transport = _web_transport(
            page_html="<html><head><title>Empty</title></head><body>   </body></html>"
        )
        blank_payload, _ = _run_consult_tool(
            client,
            tutor_model,
            session_id,
            args={
                "intent": "Teach MVCC predicate locks accurately",
                "question": "What do MVCC predicate locks track to prevent phantom anomalies?",
                "material_types": ["resource"],
                "response_budget": 2500,
            },
            call_id="call-resource-blank-page",
        )
        assert blank_payload["match_type"] == "none"
        assert blank_payload["changed"] is False
        assert blank_payload["error_code"] == "read_failed", blank_payload
        assert "could not verify" in blank_payload["answer"].lower()
        assert not resource_model.recorded_messages
        assert _counts(temp_db_paths["workbench_db"]) == before


def test_resource_agent_web_validation_failure_and_off_topic_make_zero_changes(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    tutor_model = FakeStudyModel(reply_text="I could not verify that.")
    resource_model = FakeStudyModel(
        reply_text=json.dumps({"answer": "Chocolate cake needs flour and sugar to bake."})
    )

    def model_factory(provider: Any, model_id: str, session_id: str | None = None) -> Any:
        if (session_id or "").endswith(":resource"):
            return resource_model
        return tutor_model

    app.state.model_factory = model_factory
    app.state.http_transport = _web_transport()

    with TestClient(app) as client:
        seed_provider(client)
        _seed_subject(client, temp_db_paths["workbench_db"])
        _add_subtopic(client, "db.files", "File Formats", "Binary page layouts.", {"files": "Explain layouts."})
        _configure_search(client)
        session_id = _create_session(client)
        before = _counts(temp_db_paths["workbench_db"])

        # Model answer not grounded in the read excerpt is rejected without mutation.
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
        )
        assert payload["match_type"] == "none"
        assert payload["changed"] is False
        assert payload["error_code"] == "CLAIM_VALIDATION_FAILED", payload
        assert "could not verify" in payload["answer"].lower()
        assert resource_model.recorded_messages
        assert _counts(temp_db_paths["workbench_db"]) == before

        # Malformed/empty synthesis is rejected safely with zero changes.
        resource_model.reply_text = "{not-valid-json"
        malformed_payload, _ = _run_consult_tool(
            client,
            tutor_model,
            session_id,
            args={
                "intent": "Teach MVCC predicate locks accurately",
                "question": "What do MVCC predicate locks track to prevent phantom anomalies?",
                "material_types": ["resource"],
                "response_budget": 2500,
            },
            call_id="call-resource-malformed-model",
        )
        assert malformed_payload["match_type"] == "none"
        assert malformed_payload["changed"] is False
        assert malformed_payload["error_code"] == "MODEL_VALIDATION_FAILED"
        assert _counts(temp_db_paths["workbench_db"]) == before

        # Semantic off-topic requests do not hit the network or mutate.
        requests: list[httpx.Request] = []

        def fail_transport(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            raise AssertionError(f"Off-topic request must not search/fetch: {request.url}")

        app.state.http_transport = httpx.MockTransport(fail_transport)
        off_topic, _ = _run_consult_tool(
            client,
            tutor_model,
            session_id,
            args={
                "intent": "Bake chocolate cake",
                "question": "How do I bake chocolate cake?",
                "material_types": ["resource"],
                "response_budget": 2500,
            },
            call_id="call-resource-off-topic",
        )
        assert off_topic["match_type"] == "none"
        assert off_topic["changed"] is False
        assert off_topic["error_code"] == "OUT_OF_SCOPE", off_topic
        assert not requests
        assert _counts(temp_db_paths["workbench_db"]) == before

        # Explicit unrelated target IDs are rejected before any web work.
        unrelated, _ = _run_consult_tool(
            client,
            tutor_model,
            session_id,
            args={
                "intent": "Look up file layouts",
                "question": "Explain file format page layouts",
                "target_subtopic_ids": ["db.files"],
                "material_types": ["resource"],
                "response_budget": 2500,
            },
            call_id="call-resource-unrelated-target",
        )
        assert unrelated["status"] == "error"
        assert unrelated["code"] == "OUT_OF_SCOPE"
        assert not requests
        assert _counts(temp_db_paths["workbench_db"]) == before


def test_resource_agent_web_rejects_empty_locators_wrong_scope_and_unread_url_without_commit(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    tutor_model = FakeStudyModel(reply_text="I could not verify that.")
    source_id = "web-mvcc-predicate-locks"
    statement = (
        "MVCC predicate locks track reads and writes on ranges to prevent phantom anomalies."
    )

    def model_reply(*, locators: list[Any], scope: dict[str, Any]) -> str:
        return json.dumps(
            {
                "answer": statement,
                "suggested_next_step": "Continue teaching MVCC isolation.",
                "claims": [
                    {
                        "statement": statement,
                        "source_ids": [source_id],
                        "locators": locators,
                        "scope": scope,
                    }
                ],
            }
        )

    resource_model = FakeStudyModel()

    def model_factory(provider: Any, model_id: str, session_id: str | None = None) -> Any:
        if (session_id or "").endswith(":resource"):
            return resource_model
        return tutor_model

    app.state.model_factory = model_factory
    app.state.http_transport = _web_transport()

    with TestClient(app) as client:
        seed_provider(client)
        _seed_subject(client, temp_db_paths["workbench_db"])
        _configure_search(client)
        session_id = _create_session(client)
        before = _counts(temp_db_paths["workbench_db"])
        base_args = {
            "intent": "Teach MVCC predicate locks accurately",
            "question": "What do MVCC predicate locks track to prevent phantom anomalies?",
            "material_types": ["resource"],
            "response_budget": 2500,
        }

        invalid_cases = (
            (
                "call-resource-empty-locator",
                model_reply(locators=[{}], scope={}),
                "empty",
            ),
            (
                "call-resource-wrong-scope",
                model_reply(
                    locators=[
                        {
                            "source_id": source_id,
                            "url": MCVCC_PAGE_URL,
                            "section": "Read excerpt",
                        }
                    ],
                    scope={"subtopic_id": "db.wal"},
                ),
                "subtopic",
            ),
            (
                "call-resource-unread-locator-url",
                model_reply(
                    locators=[
                        {
                            "source_id": source_id,
                            "url": "https://web.example.test/not-read",
                            "section": "Read excerpt",
                        }
                    ],
                    scope={},
                ),
                "url",
            ),
        )
        for call_id, reply_text, expected_error_fragment in invalid_cases:
            resource_model.reply_text = reply_text
            payload, _ = _run_consult_tool(
                client,
                tutor_model,
                session_id,
                args=dict(base_args),
                call_id=call_id,
            )
            assert payload["match_type"] == "none", (call_id, payload)
            assert payload["changed"] is False, (call_id, payload)
            assert payload["error_code"] == "CLAIM_VALIDATION_FAILED", (call_id, payload)
            assert expected_error_fragment in str(payload.get("error") or "").lower(), (
                call_id,
                payload,
            )
            assert payload["new_active_revision"] is None
            assert _counts(temp_db_paths["workbench_db"]) == before, call_id
            detail = client.get("/api/subjects/db/knowledge-packs/db.mvcc").json()
            assert detail["active_revision"] == 1, (call_id, detail)
            assert len(detail["claims"]) == 1, (call_id, detail)


def test_resource_agent_web_wrong_scope_question_sharing_subject_title_never_searches_or_commits(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    tutor_model = FakeStudyModel(reply_text="I could not verify that.")
    resource_model = FakeStudyModel(
        reply_text=json.dumps(
            {
                "answer": "Chocolate cake needs flour and sugar to bake.",
                "suggested_next_step": "Serve the cake.",
            }
        )
    )

    def model_factory(provider: Any, model_id: str, session_id: str | None = None) -> Any:
        if (session_id or "").endswith(":resource"):
            return resource_model
        return tutor_model

    requests: list[httpx.Request] = []
    cake_url = "https://web.example.test/chocolate-cake"
    app.state.model_factory = model_factory
    app.state.http_transport = _web_transport(
        page_url=cake_url,
        page_html=(
            "<html><head><title>Chocolate Cake</title></head><body>"
            "<p>Chocolate cake needs flour and sugar to bake.</p></body></html>"
        ),
        search_body={
            "results": [
                {
                    "title": "Chocolate Cake",
                    "url": cake_url,
                    "content": "Flour and sugar bake a chocolate cake.",
                }
            ]
        },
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
                "intent": "Teach how databases bake chocolate cake",
                "question": "How do databases bake chocolate cake?",
                "material_types": ["resource"],
                "response_budget": 2500,
            },
            call_id="call-resource-subject-title-off-topic",
        )
        assert payload["match_type"] == "none", payload
        assert payload["changed"] is False
        assert payload["error_code"] == "OUT_OF_SCOPE", payload
        assert payload["new_active_revision"] is None
        assert not requests
        assert not resource_model.recorded_messages
        assert _counts(temp_db_paths["workbench_db"]) == before
        detail = client.get("/api/subjects/db/knowledge-packs/db.mvcc").json()
        assert detail["active_revision"] == 1
        assert len(detail["claims"]) == 1


def test_resource_agent_web_prerequisite_detour_returns_cited_suggestion_without_mutating_active_pack(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    tutor_model = FakeStudyModel(reply_text="Prerequisite explained.")
    resource_model = FakeStudyModel(
        reply_text=json.dumps(
            {
                "answer": "Layering basics modules depend only on lower layers.",
                "suggested_next_step": "Use this prerequisite grounding as a brief detour.",
            }
        )
    )

    def model_factory(provider: Any, model_id: str, session_id: str | None = None) -> Any:
        if (session_id or "").endswith(":resource"):
            return resource_model
        return tutor_model

    app.state.model_factory = model_factory
    page_url = "https://web.example.test/layering"
    app.state.http_transport = _web_transport(
        page_url=page_url,
        page_html=(
            "<html><head><title>Layering Basics</title></head><body>"
            "<p>Layering basics modules depend only on lower layers.</p></body></html>"
        ),
        search_body={
            "results": [
                {
                    "title": "Layering Basics",
                    "url": page_url,
                    "content": "Modules depend on lower layers.",
                }
            ]
        },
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
            claim_statement="Layering basics modules depend only on lower layers.",
        )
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
            call_id="call-resource-prereq-web",
        )
        assert payload["match_type"] == "web", payload
        assert payload["changed"] is False
        assert payload["added_resource_ids"] == []
        assert payload["new_active_revision"] is None
        assert "layering basics" in payload["answer"].lower()
        assert any(citation.get("url") == page_url for citation in payload["citations"])
        assert _counts(temp_db_paths["workbench_db"]) == before
        for subtopic_id in ("db.mvcc", "db.layers"):
            detail = client.get(
                f"/api/subjects/db/knowledge-packs/{subtopic_id}"
            ).json()
            assert detail["active_revision"] == 1, detail
            assert len(detail["claims"]) == 1


def test_resource_agent_web_ambiguous_multi_target_support_returns_suggestion_without_commit(
    temp_db_paths: dict[str, Path],
) -> None:
    from app.domain.knowledge_packs import get_pack_detail

    app = create_app()
    tutor_model = FakeStudyModel(reply_text="Ambiguous grounding.")
    resource_model = _ResourceModel()

    def model_factory(provider: Any, model_id: str, session_id: str | None = None) -> Any:
        if (session_id or "").endswith(":resource"):
            return resource_model
        return tutor_model

    app.state.model_factory = model_factory
    app.state.http_transport = _web_transport()

    with TestClient(app) as client:
        seed_provider(client)
        _seed_subject(client, temp_db_paths["workbench_db"])
        assert (
            client.post(
                "/api/curriculum/subtopics",
                json={
                    "id": "db.copy",
                    "subject_id": "db",
                    "topic_id": "db.tx",
                    "title": "MVCC Isolation",
                    "description": "Multi-version concurrency control and snapshot isolation.",
                    "outcomes": {
                        "interview_ready": "Explain MVCC visibility rules and write skew."
                    },
                },
            ).status_code
            == 201
        )
        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            detail = get_pack_detail(con, "db", "db.mvcc")
            assert detail is not None
            copied_pack = json.loads(json.dumps(detail["pack"]))
            copied_pack["pack_id"] = "db.db.copy.pack"
            copied_pack["subtopic_id"] = "db.copy"
            copied_pack["target"] = "db.copy"
            with con:
                commit_research_batch(con, "db", packs=[copied_pack], author="test")
        _configure_search(client)
        session_id = _create_session(client, mode="revise", targets=["db.mvcc", "db.copy"])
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
            call_id="call-resource-ambiguous-targets",
        )
        assert payload["match_type"] == "web", payload
        assert payload["changed"] is False, payload
        assert payload["added_or_changed"] is False
        assert payload["added_resource_ids"] == []
        assert payload["new_active_revision"] is None
        assert payload["citations"]
        assert _counts(temp_db_paths["workbench_db"]) == before
        for subtopic_id in ("db.mvcc", "db.copy"):
            pack_detail = client.get(
                f"/api/subjects/db/knowledge-packs/{subtopic_id}"
            ).json()
            assert pack_detail["active_revision"] == 1
            assert len(pack_detail["claims"]) == 1


def test_resource_agent_web_multi_target_validates_and_updates_only_relevant_active_pack(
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
        page_html=(
            "<html><head><title>WAL Durability</title></head><body>"
            "<p>WAL flushes log records before data pages to guarantee durability.</p>"
            "</body></html>"
        ),
        search_body={
            "results": [
                {
                    "title": "WAL Durability",
                    "url": page_url,
                    "content": "Write-ahead log flushing.",
                }
            ]
        },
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
                "intent": "Teach WAL flushing durability while comparing MVCC and WAL",
                "question": "How does WAL write-ahead log flush log records before data pages?",
                "target_subtopic_ids": ["db.mvcc", "db.wal"],
                "material_types": ["resource"],
                "response_budget": 3000,
            },
            call_id="call-resource-multi-target-web",
        )
        assert payload["match_type"] == "web", payload
        assert payload["changed"] is True, payload
        assert payload["new_active_revision"]["subtopic_id"] == "db.wal"
        assert payload["new_active_revision"]["revision"] == 2
        new_resource_id = payload["added_resource_ids"][0]

        mvcc = client.get("/api/subjects/db/knowledge-packs/db.mvcc").json()
        wal = client.get("/api/subjects/db/knowledge-packs/db.wal").json()
        assert mvcc["active_revision"] == 1
        assert len(mvcc["claims"]) == 1
        assert wal["active_revision"] == 2
        assert len(wal["claims"]) == 2
        assert "WAL flushes log records" in wal["claims"][1]["statement"]
        assert wal["claims"][1]["source_ids"] == [
            sid for sid in wal["pack"]["sources"] if sid != "src-pg-docs"
        ]
        after = _counts(temp_db_paths["workbench_db"])
        assert after["subjects"] == before["subjects"]
        assert after["topics"] == before["topics"]
        assert after["subtopics"] == before["subtopics"]
        assert after["knowledge_packs"] == before["knowledge_packs"]
        assert after["knowledge_pack_revisions"] == before["knowledge_pack_revisions"] + 1
        assert after["sources"] == before["sources"] + 1
        assert after["resources"] == before["resources"] + 1
        assert new_resource_id.startswith("res-")


def test_resource_agent_web_does_not_create_missing_pack_or_subtopic(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    tutor_model = FakeStudyModel(reply_text="Needs research first.")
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
    page_url = "https://web.example.test/wal-missing-pack"
    app.state.http_transport = _web_transport(
        page_url=page_url,
        page_html=(
            "<html><head><title>WAL Durability</title></head><body>"
            "<p>WAL flushes log records before data pages to guarantee durability.</p>"
            "</body></html>"
        ),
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
        _configure_search(client)
        session_id = _create_session(client, mode="revise", targets=["db.mvcc", "db.wal"])
        before = _counts(temp_db_paths["workbench_db"])

        payload, _ = _run_consult_tool(
            client,
            tutor_model,
            session_id,
            args={
                "intent": "Teach WAL durability",
                "question": "WAL write-ahead log tracks flush ordering before data pages",
                "target_subtopic_ids": ["db.wal"],
                "material_types": ["resource"],
                "response_budget": 2500,
            },
            call_id="call-resource-no-pack",
        )
        assert payload["match_type"] == "web", payload
        assert payload["changed"] is False
        assert payload["added_resource_ids"] == []
        assert payload["new_active_revision"] is None
        assert "durability" in payload["answer"].lower()
        assert _counts(temp_db_paths["workbench_db"]) == before
        assert (
            client.get("/api/subjects/db/knowledge-packs/db.wal").status_code == 404
        )


def test_resource_agent_web_selects_relevant_read_over_unrelated_registered_source(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    tutor_model = FakeStudyModel(reply_text="Relevant page grounded.")
    resource_model = _ResourceModel()

    def model_factory(provider: Any, model_id: str, session_id: str | None = None) -> Any:
        if (session_id or "").endswith(":resource"):
            return resource_model
        return tutor_model

    unrelated_url = "https://web.example.test/postgresql-installation-guide"
    relevant_url = "https://web.example.test/mvcc-predicate-locks"

    def handler(request: httpx.Request) -> httpx.Response:
        if "api.tavily.com" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "title": "MVCC Predicate Locks",
                            "url": relevant_url,
                            "content": "Predicate locks prevent phantom anomalies.",
                        }
                    ]
                },
            )
        if str(request.url) == unrelated_url:
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text=(
                    "<html><head><title>PostgreSQL Installation Guide</title></head><body>"
                    "<p>Install packages, configure ports, and start the database service.</p>"
                    "</body></html>"
                ),
            )
        if str(request.url) == relevant_url:
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text=MVCC_PAGE_HTML,
            )
        return httpx.Response(404, text="unexpected url")

    app.state.model_factory = model_factory
    app.state.http_transport = httpx.MockTransport(handler)

    with TestClient(app) as client:
        seed_provider(client)
        _seed_subject(client, temp_db_paths["workbench_db"])
        source_resp = client.post(
            "/api/subjects/db/sources",
            json={
                "id": "src-pg-installation",
                "authority_type": "primary_documentation",
                "evidence_quality": "primary",
                "title": "PostgreSQL Installation Guide",
                "url": unrelated_url,
            },
        )
        assert source_resp.status_code == 201, source_resp.text
        _configure_search(client)
        session_id = _create_session(client)

        payload, events = _run_consult_tool(
            client,
            tutor_model,
            session_id,
            args={
                "intent": "Teach MVCC predicate locks accurately",
                "question": "What do MVCC predicate locks track to prevent phantom anomalies?",
                "material_types": ["resource"],
                "response_budget": 2500,
            },
            call_id="call-resource-relevant-read",
        )
        fetched_urls = {
            data["output"]["url"]
            for event, data in events
            if event == "tool:end" and data["name"] == "fetch_url" and data["status"] == "ok"
        }
        assert {unrelated_url, relevant_url} <= fetched_urls, events
        assert payload["match_type"] == "web", payload
        assert payload["changed"] is True, payload
        assert payload["new_active_revision"]["subtopic_id"] == "db.mvcc"
        assert payload["new_active_revision"]["revision"] == 2
        assert payload["citations"]
        citation = payload["citations"][0]
        assert citation["url"] == relevant_url, citation
        assert citation["source_id"] != "src-pg-installation", citation
        assert payload["excerpts"]
        assert "predicate locks" in payload["excerpts"][0]["excerpt"].lower()
        assert "install packages" not in payload["excerpts"][0]["excerpt"].lower()
        detail = client.get("/api/subjects/db/knowledge-packs/db.mvcc").json()
        assert detail["active_revision"] == 2
        assert len(detail["claims"]) == 2
        assert detail["claims"][0]["source_ids"] == ["src-pg-docs"]
        new_claim = detail["claims"][1]
        new_source_id = new_claim["source_ids"][0]
        assert new_source_id == citation["source_id"]
        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            full_source = con.execute(
                "SELECT * FROM sources WHERE id = ?", (new_source_id,)
            ).fetchone()
            assert full_source is not None
            assert full_source["url"] == relevant_url
            assert source_provenance_from_row(full_source) is not None


def test_resource_agent_web_reuses_existing_source_and_resource_identity(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    tutor_model = FakeStudyModel(reply_text="Existing source grounded.")
    resource_model = _ResourceModel()

    def model_factory(provider: Any, model_id: str, session_id: str | None = None) -> Any:
        if (session_id or "").endswith(":resource"):
            return resource_model
        return tutor_model

    app.state.model_factory = model_factory
    reuse_page_url = "https://web.example.test/existing-guide-page"
    app.state.http_transport = _web_transport(
        page_url=reuse_page_url,
        page_html=(
            "<html><head><title>Predicate Locking Notes</title></head><body>"
            "<p>MVCC predicate locks track reads and writes on ranges to prevent phantom anomalies.</p>"
            "</body></html>"
        ),
        search_body={
            "results": [
                {
                    "title": "Predicate Locking Notes",
                    "url": reuse_page_url,
                    "content": "Track predicate locks on ranges.",
                }
            ]
        },
    )

    with TestClient(app) as client:
        seed_provider(client)
        _seed_subject(client, temp_db_paths["workbench_db"])
        local_copy = temp_db_paths["tmp_path"] / "existing-guide.md"
        local_copy.write_text("# Existing Guide\n\nPredicate locks notes.\n", encoding="utf-8")
        source_resp = client.post(
            "/api/subjects/db/sources",
            json={
                "id": "src-web-existing",
                "authority_type": "reference",
                "evidence_quality": "reference",
                "title": "Existing Guide",
                "url": reuse_page_url,
                "local_path": str(local_copy),
            },
        )
        assert source_resp.status_code == 201, source_resp.text
        resource_resp = client.post(
            "/api/subjects/db/resources",
            json={
                "source_id": "src-web-existing",
                "kind": "knowledge",
                "annotation": "Existing annotated resource",
            },
        )
        assert resource_resp.status_code == 201, resource_resp.text
        existing_resource_id = resource_resp.json()["id"]
        _configure_search(client)
        session_id = _create_session(client)
        before = _counts(temp_db_paths["workbench_db"])

        payload, _ = _run_consult_tool(
            client,
            tutor_model,
            session_id,
            args={
                "intent": "Teach snapshot anomalies accurately",
                "question": "What do predicate locks track on ranges to prevent phantom reads?",
                "material_types": ["resource"],
                "response_budget": 2500,
            },
            call_id="call-resource-reuse-source",
        )
        assert payload["match_type"] == "web", payload
        assert payload["changed"] is True
        assert payload["added_resource_ids"] == [existing_resource_id]
        revision = payload["new_active_revision"]
        assert revision["revision"] == 2
        detail = client.get("/api/subjects/db/knowledge-packs/db.mvcc").json()
        assert "src-web-existing" in detail["pack"]["sources"]
        assert detail["claims"][1]["source_ids"] == ["src-web-existing"]
        resources = client.get("/api/subjects/db/resources").json()
        assert len(resources) == 1
        assert resources[0]["id"] == existing_resource_id
        assert resources[0]["annotation"] == "Existing annotated resource"
        assert "phantom anomalies" in resources[0]["read_excerpt"]
        assert resources[0]["read_excerpt_fetched_at"]
        assert resources[0]["read_excerpt_checksum"] == hashlib.sha256(
            resources[0]["read_excerpt"].encode("utf-8")
        ).hexdigest()
        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            source_row = con.execute(
                "SELECT * FROM sources WHERE id = 'src-web-existing'"
            ).fetchone()
            assert source_row is not None
            assert source_row["title"] == "Existing Guide"
            assert source_row["url"] == reuse_page_url
            provenance = source_provenance_from_row(source_row)
            assert provenance is not None
            assert provenance["url"] == reuse_page_url
            assert provenance["local_path"] == str(local_copy)
            stored_source = client.get("/api/subjects/db/sources").json()
            existing_source = next(s for s in stored_source if s["id"] == "src-web-existing")
            assert existing_source["local_path"] == str(local_copy)
        after = _counts(temp_db_paths["workbench_db"])
        assert after["sources"] == before["sources"]
        assert after["resources"] == before["resources"]
        assert after["knowledge_pack_revisions"] == before["knowledge_pack_revisions"] + 1


def test_resource_agent_web_revalidates_source_url_and_local_path_at_write_time_and_rolls_back(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    tutor_model = FakeStudyModel(reply_text="I could not verify that.")
    reuse_page_url = "https://web.example.test/existing-guide-page"
    source_local_copy = temp_db_paths["tmp_path"] / "existing-guide.md"
    source_local_copy.write_text("# Existing Guide\n\nPredicate locks notes.\n", encoding="utf-8")
    moved_local_copy = temp_db_paths["tmp_path"] / "moved-guide.md"

    class _MutatingResourceModel(_ResourceModel):
        mutate: Any = None

        def _build_reply(self, messages: Any) -> Any:
            callback = self.mutate
            if callback is not None:
                self.mutate = None
                callback()
            return super()._build_reply(messages)

    def mutate_local_path() -> None:
        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            with con:
                row = con.execute(
                    "SELECT data_json FROM sources WHERE id = 'src-web-existing'"
                ).fetchone()
                assert row is not None
                data = json.loads(row["data_json"] or "{}")
                data["local_path"] = str(moved_local_copy)
                con.execute(
                    "UPDATE sources SET data_json = ? WHERE id = 'src-web-existing'",
                    (json.dumps(data),),
                )

    resource_model = _MutatingResourceModel(
        reply_text=_ResourceModel.model_fields["reply_text"].default
    )
    resource_model.mutate = mutate_local_path

    def model_factory(provider: Any, model_id: str, session_id: str | None = None) -> Any:
        if (session_id or "").endswith(":resource"):
            return resource_model
        return tutor_model

    app.state.model_factory = model_factory
    app.state.http_transport = _web_transport(
        page_url=reuse_page_url,
        page_html=(
            "<html><head><title>Predicate Locking Notes</title></head><body>"
            "<p>MVCC predicate locks track reads and writes on ranges to prevent phantom anomalies.</p>"
            "</body></html>"
        ),
        search_body={
            "results": [
                {
                    "title": "Predicate Locking Notes",
                    "url": reuse_page_url,
                    "content": "Track predicate locks on ranges.",
                }
            ]
        },
    )

    with TestClient(app) as client:
        seed_provider(client)
        _seed_subject(client, temp_db_paths["workbench_db"])
        source_resp = client.post(
            "/api/subjects/db/sources",
            json={
                "id": "src-web-existing",
                "authority_type": "reference",
                "evidence_quality": "reference",
                "title": "Existing Guide",
                "url": reuse_page_url,
                "local_path": str(source_local_copy),
            },
        )
        assert source_resp.status_code == 201, source_resp.text
        resource_resp = client.post(
            "/api/subjects/db/resources",
            json={
                "source_id": "src-web-existing",
                "kind": "knowledge",
                "annotation": "Existing annotated resource",
            },
        )
        assert resource_resp.status_code == 201, resource_resp.text
        _configure_search(client)
        session_id = _create_session(client)
        before = _counts(temp_db_paths["workbench_db"])

        payload, _ = _run_consult_tool(
            client,
            tutor_model,
            session_id,
            args={
                "intent": "Teach snapshot anomalies accurately",
                "question": "What do predicate locks track on ranges to prevent phantom reads?",
                "material_types": ["resource"],
                "response_budget": 2500,
            },
            call_id="call-resource-source-location-changed",
        )
        assert payload["match_type"] == "none", payload
        assert payload["changed"] is False
        assert payload["added_resource_ids"] == []
        assert payload["new_active_revision"] is None
        assert payload["error_code"] == "SOURCE_IDENTITY_CHANGED", payload
        assert resource_model.recorded_messages
        assert _counts(temp_db_paths["workbench_db"]) == before
        detail = client.get("/api/subjects/db/knowledge-packs/db.mvcc").json()
        assert detail["active_revision"] == 1
        assert len(detail["claims"]) == 1
        resources = client.get("/api/subjects/db/resources").json()
        assert len(resources) == 1
        assert resources[0]["read_excerpt"] is None
        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            source_row = con.execute(
                "SELECT * FROM sources WHERE id = 'src-web-existing'"
            ).fetchone()
            assert source_row is not None
            assert source_provenance_from_row(source_row) is None


def test_resource_agent_web_revalidates_active_pack_revision_at_write_time_and_rolls_back(
    temp_db_paths: dict[str, Path],
) -> None:
    from app.domain.knowledge_packs import get_pack_detail

    app = create_app()
    tutor_model = FakeStudyModel(reply_text="I could not verify that.")
    resource_model = _ResourceModel()

    def model_factory(provider: Any, model_id: str, session_id: str | None = None) -> Any:
        if (session_id or "").endswith(":resource"):
            return resource_model
        return tutor_model

    updated_once = {"value": False}

    def concurrent_update(request: httpx.Request) -> None:
        if updated_once["value"] or "api.tavily.com" in str(request.url):
            return
        updated_once["value"] = True
        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            with con:
                detail = get_pack_detail(con, "db", "db.mvcc")
                assert detail is not None
                updated_pack = json.loads(json.dumps(detail["pack"]))
                updated_pack["title"] = "MVCC Isolation (Concurrent Revision)"
                updated_pack["author"] = "agent:concurrent"
                commit_research_batch(
                    con,
                    "db",
                    packs=[updated_pack],
                    author="agent:concurrent",
                    reviewer_identity="user:concurrent",
                )

    app.state.model_factory = model_factory
    app.state.http_transport = _web_transport(on_request=concurrent_update)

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
            call_id="call-resource-revision-changed",
        )
        assert payload["match_type"] == "none"
        assert payload["changed"] is False
        assert payload["added_resource_ids"] == []
        assert payload["new_active_revision"] is None
        assert payload["error_code"] == "PACK_REVISION_CHANGED", payload
        assert "could not verify" in payload["answer"].lower()
        assert resource_model.recorded_messages

        detail = client.get("/api/subjects/db/knowledge-packs/db.mvcc").json()
        assert detail["active_revision"] == 2
        assert detail["pack"]["title"] == "MVCC Isolation (Concurrent Revision)"
        assert len(detail["claims"]) == 1
        revisions = {r["revision"]: r["status"] for r in detail["revisions"]}
        assert revisions == {2: "active", 1: "superseded"}
        after = _counts(temp_db_paths["workbench_db"])
        assert after["sources"] == before["sources"]
        assert after["resources"] == before["resources"]
        assert after["knowledge_pack_revisions"] == before["knowledge_pack_revisions"] + 1
        assert after["knowledge_packs"] == before["knowledge_packs"]
        assert after["subtopics"] == before["subtopics"]
