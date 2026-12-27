"""Provider revisions exposed by the profile and Learn APIs."""

from datetime import datetime

import httpx2
import pytest
from fastapi.testclient import TestClient

from app.db import set_utc_clock
from app.main import create_app
from study_support import parse_sse
from test_resource_agent_selection import new_learn_session


@pytest.mark.parametrize("replace_profile", [False, True], ids=["edit", "delete-and-recreate"])
def test_frozen_clock_provider_change_invalidates_prior_learn_grant(
    temp_db_paths, monkeypatch, replace_profile,
):
    now = "2026-01-01T12:00:00Z"
    set_utc_clock(lambda: now)
    try:
        with TestClient(create_app()) as client:
            session_id = new_learn_session(client)
            profile = {
                "id": "alternate", "name": "Alternate account", "kind": "openai",
                "api_key": "sk-original-account", "default_model": "gpt-4.1-mini",
            }
            created = client.post("/api/providers", json=profile)
            assert created.status_code == 201, created.text

            if replace_profile:
                assert client.delete("/api/providers/alternate").status_code == 204
                updated = client.post("/api/providers", json={**profile, "api_key": "sk-replaced-account"})
                assert updated.status_code == 201, updated.text
            else:
                updated = client.patch("/api/providers/alternate", json={"api_key": "sk-replaced-account"})
                assert updated.status_code == 200, updated.text

            assert created.json()["created_at"] == updated.json()["created_at"] == now
            revisions = [created.json()["updated_at"], updated.json()["updated_at"]]
            assert revisions[0] != revisions[1]
            assert all(revision.endswith("Z") for revision in revisions)
            assert all(datetime.fromisoformat(revision).replace(microsecond=0) == datetime.fromisoformat(now)
                       for revision in revisions)
            assert client.get("/api/providers/alternate").json()["updated_at"] == revisions[1]

            recipients = []

            async def unavailable(_transport, request):
                recipients.append(request.headers["authorization"])
                return httpx2.Response(503, headers={"Retry-After": "0"}, json={"error": {"message": "unavailable"}})

            monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", unavailable)
            response = client.post("/api/chat/stream", json={
                "session_id": session_id,
                "message": "Explain MVCC.",
                "provider_fallback": {
                    "provider_id": "alternate",
                    "provider_updated_at": revisions[0],
                    "model_id": "gpt-4.1-mini",
                    "subject_id": "db",
                    "data_scope": "learn_session_context",
                    "capabilities": ["tool_calling", "structured_output"],
                    "max_estimated_cost_usd": 2.0,
                },
            })
            assert response.status_code == 200, response.text
            events = parse_sse(response.text)
            envelope = next(data["run_envelope"] for event, data in events if event == "done")
            assert recipients and set(recipients) == {"Bearer sk-test-spec5"}
            assert "provider_fallback_used" not in envelope
    finally:
        set_utc_clock(None)
