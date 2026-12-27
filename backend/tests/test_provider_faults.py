"""Provider fault handling through Learn HTTP/SSE and real provider adapters."""

import json
from time import monotonic

import httpx2 as httpx
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from spec5_support import seed_active_pack, seed_provider, seed_subject_curriculum
from study_support import parse_sse


@pytest.fixture
def learn(tmp_path, monkeypatch):
    monkeypatch.setenv("WORKBENCH_DB_PATH", str(tmp_path / "workbench.db"))
    monkeypatch.setenv("CHECKPOINTS_DB_PATH", str(tmp_path / "checkpoints.db"))
    monkeypatch.setenv("WORKBENCH_SEED_FROM_ENV", "0")
    with TestClient(create_app()) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(tmp_path / "workbench.db")
        response = client.post(
            "/api/sessions",
            json={
                "subject_id": "db",
                "mode": "learn",
                "targets": ["db.mvcc"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        )
        assert response.status_code == 201, response.text
        yield client, response.json()["id"]


def _chat(learn, **options):
    client, session_id = learn
    response = client.post(
        "/api/chat/stream",
        json={"session_id": session_id, "message": "Explain MVCC.", **options},
    )
    assert response.status_code == 200, response.text
    return parse_sse(response.text)


def _error(status, **headers):
    return httpx.Response(status, headers=headers, json={"error": {"message": "opaque-provider-secret"}})


def _reply(model, delta, *, finish_reason="stop"):
    chunk = {
        "id": "chatcmpl-fault-test",
        "object": "chat.completion.chunk",
        "model": model,
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}],
    }
    return httpx.Response(
        200, headers={"content-type": "text/event-stream"},
        text=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n",
    )


def test_learn_401_stops_once_with_actionable_error_and_no_provider_body(learn, monkeypatch):
    requests = []

    async def reject(_transport, request):
        requests.append(request.url.host)
        return _error(401)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", reject)
    events = _chat(learn)
    error = next(data for event, data in events if event == "error")
    assert requests == ["api.openai.com"]
    assert error["code"] == "INVALID_API_KEY"
    assert "Settings" in error["message"]
    assert "opaque-provider-secret" not in repr(events)
    client, session_id = learn
    turns = client.get(f"/api/sessions/{session_id}/turns").json()
    assert "opaque-provider-secret" not in repr(turns)


@pytest.mark.parametrize(("status", "retry_after", "attempts", "code"), [
    (429, "0.06", 3, "RATE_LIMITED"),
    (429, "120", 1, "RATE_LIMITED"),
    (503, "0", 3, "PROVIDER_UNAVAILABLE"),
])
def test_learn_retry_after_and_attempt_limit(learn, monkeypatch, status, retry_after, attempts, code):
    requests = []

    async def reject(_transport, request):
        requests.append((request.url.host, monotonic()))
        return _error(status, **{"Retry-After": retry_after})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", reject)
    events = _chat(learn)
    assert len(requests) == attempts
    assert {host for host, _ in requests} == {"api.openai.com"}
    if retry_after == "0.06":
        assert all(right[1] - left[1] >= 0.06 for left, right in zip(requests, requests[1:]))
    error = next(data for event, data in events if event == "error")
    assert error["code"] == code
    done = next(data for event, data in events if event == "done")
    envelope = done["run_envelope"]
    assert envelope["usage_accounting"]["model_calls_started"] == attempts
    assert envelope["remaining_allowances"]["model_calls"] == 8 - attempts
    assert "opaque-provider-secret" not in repr(events)


def test_learn_times_out_each_attempt_within_one_deadline(learn, monkeypatch):
    import asyncio
    from app.runtime import provider_policy

    # Keep the real cancellation path while shrinking the production time constants.
    monkeypatch.setattr(provider_policy, "MODEL_ATTEMPT_TIMEOUT", 0.05)
    monkeypatch.setattr(provider_policy, "MODEL_CALL_TIMEOUT", 0.25)
    monkeypatch.setattr(provider_policy.random, "uniform", lambda *_: 0.0)
    attempts = []
    cancelled = []

    async def stall(_transport, request):
        attempts.append(monotonic())
        try:
            await asyncio.sleep(10)
        finally:
            cancelled.append(monotonic())

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", stall)
    events = _chat(learn)
    assert next(data for event, data in events if event == "error")["code"] == "PROVIDER_TIMEOUT"
    assert len(attempts) == len(cancelled) == 3
    assert cancelled[-1] - attempts[0] < 0.25
    assert next(data for event, data in events if event == "done")[
        "run_envelope"
    ]["usage_accounting"]["model_calls_started"] == 3


def test_resource_agent_retries_inside_parent_model_budget(learn, monkeypatch):
    client, _ = learn
    config = client.put(
        "/api/settings/resource-agent",
        json={"provider_id": "openai", "model_id": "gpt-4.1-mini"},
    )
    assert config.status_code == 200, config.text
    requests = []

    async def script(_transport, request):
        data = json.loads(await request.aread())
        model = data["model"]
        requests.append(model)
        if requests == ["gpt-4o-mini"]:
            return _reply(model, {
                "role": "assistant",
                "tool_calls": [{
                    "index": 0,
                    "id": "lookup-mvcc",
                    "type": "function",
                    "function": {
                        "name": "consult_resource_agent",
                        "arguments": json.dumps({
                            "intent": "MVCC row versions",
                            "question": "How do MVCC row versions help readers?",
                            "material_types": ["claims"],
                        }),
                    },
                }],
            }, finish_reason="tool_calls")
        if model == "gpt-4.1-mini":
            if requests.count(model) == 1:
                return _error(429, **{"Retry-After": "0"})
            return _reply(model, {"role": "assistant", "content": '{"answer":"Older row versions remain visible."}'})
        return _reply(model, {"role": "assistant", "content": "MVCC explained."})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", script)
    events = _chat(learn)
    tool = next(data for event, data in events if event == "tool:end" and data["name"] == "consult_resource_agent")
    assert json.loads(tool["output"])["answer"] == "Older row versions remain visible."
    assert requests[:4] == ["gpt-4o-mini", "gpt-4.1-mini", "gpt-4.1-mini", "gpt-4o-mini"]
    envelope = next(data for event, data in events if event == "done")["run_envelope"]
    assert envelope["usage_accounting"]["model_calls_started"] == 4
    assert envelope["remaining_allowances"]["model_calls"] == 4


@pytest.mark.parametrize(("denied", "model"), [
    (None, "gpt-4.1-mini"),
    ("capability", "gpt-3.5-turbo"),
    ("scope", "gpt-4.1-mini"),
    ("cost", "gpt-4.1-mini"),
    ("recipient", "gpt-4.1-mini"),
])
def test_learn_only_uses_fallback_with_matching_authorization(learn, monkeypatch, denied, model):
    client, session_id = learn
    profile = client.post("/api/providers", json={
        "id": "alternate",
        "name": "Alternate account",
        "kind": "openai",
        "api_key": "sk-alternate",
        "default_model": model,
    })
    assert profile.status_code == 201, profile.text
    if denied == "recipient":
        updated = client.patch("/api/providers/alternate", json={"api_key": "sk-replaced"})
        assert updated.status_code == 200, updated.text
        assert updated.json()["updated_at"] != profile.json()["updated_at"]
    grant = {
        "provider_id": "alternate",
        "provider_updated_at": profile.json()["updated_at"],
        "model_id": model,
        "subject_id": "db" if denied != "scope" else "other",
        "data_scope": "learn_session_context",
        "capabilities": ["tool_calling", "structured_output"],
        "max_estimated_cost_usd": 2.0 if denied != "cost" else 0.1,
    }
    requests = []

    async def script(_transport, request):
        data = json.loads(await request.aread())
        recipient = request.headers["authorization"]
        requests.append(recipient)
        if recipient == "Bearer sk-alternate":
            assert data["model"] == model
            assert any("Explain MVCC." in str(message["content"]) for message in data["messages"])
            assert data["tools"]
            return _reply(model, {"role": "assistant", "content": "MVCC fallback explanation."})
        return _error(503, **{"Retry-After": "0"})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", script)
    events = _chat(learn, provider_fallback=grant)
    assert "opaque-provider-secret" not in repr(events)
    assert "sk-alternate" not in repr(events)
    envelope = next(data for event, data in events if event == "done")["run_envelope"]
    assert envelope["provider_selection"] == {"provider_id": "openai", "model_id": "gpt-4o-mini"}
    if denied:
        assert requests == ["Bearer sk-test-spec5"] * 2
        assert next(data for event, data in events if event == "error")["code"] == "PROVIDER_FALLBACK_UNAVAILABLE"
        assert "provider_fallback_used" not in envelope
        return
    assert requests[:3] == ["Bearer sk-test-spec5", "Bearer sk-test-spec5", "Bearer sk-alternate"]
    stages = [data for event, data in events if event == "stage" and data["stage"] == "provider_fallback"]
    assert stages and "alternate" in stages[0]["detail"]
    assert envelope["usage_accounting"]["model_calls_started"] == 3
    assert envelope["provider_fallback_used"] == {
        "provider_id": "alternate", "model_id": model, "reason": "PROVIDER_UNAVAILABLE",
    }
    transcript = client.get(f"/api/sessions/{session_id}/turns").json()
    assert "MVCC fallback explanation." in repr(transcript)
    assert "sk-alternate" not in repr(transcript)
    persisted = next(turn for turn in transcript["turns"] if turn["role"] == "assistant")
    assert persisted["metadata"]["run_envelope"]["provider_fallback_used"] == envelope["provider_fallback_used"]


@pytest.mark.parametrize(("kind", "model", "status", "code"), [
    ("anthropic", "claude-sonnet-4-5", 503, "PROVIDER_UNAVAILABLE"),
    ("google", "gemini-2.5-flash", 503, "PROVIDER_UNAVAILABLE"),
    ("google", "gemini-2.5-flash", 429, "RATE_LIMITED"),
])
def test_native_sdk_does_not_stack_attempts(learn, monkeypatch, kind, model, status, code):
    import httpx as google_httpx

    monkeypatch.setenv("GOOGLE_GENAI_HTTP_CLIENT", "httpx")
    client, _ = learn
    response = client.post("/api/providers", json={
        "id": kind, "name": kind, "kind": kind, "api_key": "sk-test-native", "default_model": model,
    })
    assert response.status_code == 201, response.text
    requests = []

    async def reject(_transport, request):
        requests.append(str(request.url))
        body = {"type": "error", "error": {
            "code": status, "type": "overloaded_error",
            "status": "RESOURCE_EXHAUSTED" if status == 429 else "UNAVAILABLE",
            "message": "opaque-provider-secret",
        }}
        http = google_httpx if kind == "google" else httpx
        return http.Response(status, headers={"Retry-After": "0"}, json=body)

    http = google_httpx if kind == "google" else httpx
    monkeypatch.setattr(http.AsyncHTTPTransport, "handle_async_request", reject)
    events = _chat(learn, provider_id=kind, model_id=model)
    assert next(data for event, data in events if event == "error")["code"] == code
    envelope = next(data for event, data in events if event == "done")["run_envelope"]
    assert len(requests) == envelope["usage_accounting"]["model_calls_started"] == 3
    assert "opaque-provider-secret" not in repr(events)


def test_learn_does_not_retry_after_streaming_output(learn, monkeypatch):
    requests = []

    class BrokenStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            response = _reply("gpt-4o-mini", {"role": "assistant", "content": "Partial answer."}, finish_reason=None)
            yield response.content.split(b"data: [DONE]", 1)[0]
            raise httpx.ReadError("opaque-provider-secret")

    async def interrupt_stream(_transport, request):
        requests.append(request.url.host)
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=BrokenStream())

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", interrupt_stream)
    events = _chat(learn)
    assert requests == ["api.openai.com"]
    assert "Partial answer." in repr(events)
    assert "opaque-provider-secret" not in repr(events)
    assert not any(event in {"final", "tool:start"} for event, _ in events)
    assert next(data for event, data in events if event == "error")["code"] == "ENDPOINT_UNREACHABLE"
