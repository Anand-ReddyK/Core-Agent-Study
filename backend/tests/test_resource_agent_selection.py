"""Resource Agent provider selection through a Learn tool call."""

import json

import httpx2
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from spec5_support import seed_provider, seed_subject_curriculum
from study_support import parse_sse


def new_learn_session(client):
    seed_provider(client)
    seed_subject_curriculum(client)
    pack = client.put("/api/subjects/db/knowledge-packs/db.mvcc", json={
        "title": "MVCC Isolation",
        "version_scope": "PostgreSQL 16",
        "outcomes": {"interview_ready": "Explain MVCC visibility rules."},
        "claims": [{
            "claim_id": "c1",
            "statement": "MVCC keeps row versions with transaction IDs so readers do not block writers.",
            "claim_type": "mechanism",
            "source_ids": ["pg-docs"],
            "locators": [{"source_id": "pg-docs", "section": "13.1"}],
        }],
        "sources": [{
            "id": "pg-docs", "title": "PostgreSQL MVCC Docs",
            "url": "https://www.postgresql.org/docs/current/mvcc.html",
            "authority_type": "primary_documentation", "evidence_quality": "primary",
        }],
    })
    assert pack.status_code == 200, pack.text
    session = client.post("/api/sessions", json={
        "subject_id": "db", "mode": "learn", "targets": ["db.mvcc"],
        "provider_id": "openai", "model_id": "gpt-4o-mini",
    })
    assert session.status_code == 201, session.text
    return session.json()["id"]


@pytest.mark.parametrize("change", ["disable", "delete"])
def test_unusable_resource_role_returns_local_evidence_without_switching_recipients(
    temp_db_paths, monkeypatch, change,
):
    with TestClient(create_app()) as client:
        session_id = new_learn_session(client)
        profile = client.post("/api/providers", json={
            "id": "lookup", "name": "Resource provider", "kind": "openai",
            "api_key": "sk-resource-account", "default_model": "gpt-4.1-mini",
        })
        assert profile.status_code == 201, profile.text
        role = client.put("/api/settings/resource-agent", json={
            "provider_id": "lookup", "model_id": "gpt-4.1-mini",
        })
        assert role.status_code == 200, role.text
        if change == "disable":
            assert client.patch("/api/providers/lookup", json={"is_enabled": False}).status_code == 200
        else:
            assert client.delete("/api/providers/lookup").status_code == 204

        attempts = []

        async def script(_transport, request):
            payload = json.loads(await request.aread())
            model = payload["model"]
            attempts.append((request.headers["authorization"], model, bool(payload.get("tools"))))
            if len(attempts) == 1:
                delta = {"role": "assistant", "tool_calls": [{
                    "index": 0, "id": "lookup-mvcc", "type": "function", "function": {
                        "name": "consult_resource_agent",
                        "arguments": json.dumps({
                            "intent": "MVCC row versions",
                            "question": "How do MVCC row versions help readers?",
                            "material_types": ["claims"],
                        }),
                    },
                }]}
                finish_reason = "tool_calls"
            else:
                delta = {"role": "assistant", "content": "MVCC explained from local evidence."}
                finish_reason = "stop"
            chunk = {
                "id": "chatcmpl-resource-selection", "object": "chat.completion.chunk", "model": model,
                "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}],
            }
            return httpx2.Response(
                200, headers={"content-type": "text/event-stream"},
                text=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n",
            )

        monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", script)
        response = client.post("/api/chat/stream", json={
            "session_id": session_id, "message": "Explain MVCC.",
        })
        assert response.status_code == 200, response.text
        events = parse_sse(response.text)
        tool = next(data for event, data in events if event == "tool:end" and data["name"] == "consult_resource_agent")
        lookup = json.loads(tool["output"])
        assert lookup["match_type"] == "local"
        assert lookup["changed"] is False
        assert lookup["model_status"] == "unavailable"
        assert lookup["model_error"]["code"] == ("PROVIDER_DISABLED" if change == "disable" else "PROVIDER_NOT_FOUND")
        assert "Check Settings" in lookup["model_error"]["message"]
        assert "MVCC keeps row versions" in lookup["answer"]
        assert "sk-resource-account" not in response.text
        # Learn opens and continues with tools bound; no separate synthesis runs between them.
        assert attempts[:2] == [("Bearer sk-test-spec5", "gpt-4o-mini", True)] * 2
        assert {recipient for recipient, _, _ in attempts} == {"Bearer sk-test-spec5"}
