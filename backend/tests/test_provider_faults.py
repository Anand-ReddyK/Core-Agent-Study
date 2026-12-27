"""Provider fault handling through Learn HTTP/SSE and real provider adapters."""

import json
import sqlite3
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


@pytest.mark.parametrize("partial", [False, True])
def test_resource_agent_retries_inside_parent_model_budget(learn, monkeypatch, partial):
    client, _ = learn
    config = client.put(
        "/api/settings/resource-agent",
        json={"provider_id": "openai", "model_id": "gpt-4.1-mini"},
    )
    assert config.status_code == 200, config.text
    requests = []

    class BrokenLookup(httpx.AsyncByteStream):
        async def __aiter__(self):
            reply = _reply("gpt-4.1-mini", {"content": '{"answer":"Abandoned lookup'}, finish_reason=None)
            yield reply.content.split(b"data: [DONE]", 1)[0]
            raise httpx.ReadError("opaque-provider-secret")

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
                if partial:
                    return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=BrokenLookup())
                return _error(429, **{"Retry-After": "0"})
            return _reply(model, {"role": "assistant", "content": '{"answer":"Older row versions remain visible."}'})
        return _reply(model, {"role": "assistant", "content": "MVCC explained."})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", script)
    events = _chat(learn)
    tool = next(data for event, data in events if event == "tool:end" and data["name"] == "consult_resource_agent")
    assert json.loads(tool["output"])["answer"] == "Older row versions remain visible."
    assert "Abandoned lookup" not in repr(events)
    assert [data["text"] for event, data in events if event == "token"] == ["MVCC explained."]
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


@pytest.mark.parametrize(("read_error", "reason"), [
    (True, "ENDPOINT_UNREACHABLE"), (False, "PROVIDER_STREAM_INCOMPLETE"),
])
def test_learn_replaces_abandoned_attempt_before_retrying(learn, monkeypatch, read_error, reason):
    requests = []

    class BrokenStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            response = _reply("gpt-4o-mini", {
                "role": "assistant",
                "content": "<think>Discard this reasoning</think>Partial answer.<thi",
                "tool_calls": [{
                    "index": 0, "id": "abandoned-card", "type": "function",
                    "function": {
                        "name": "create_flashcard",
                        "arguments": '{"subtopic_id":"db.mvcc","front":"Never save","back":"Partial"',
                    },
                }],
            }, finish_reason=None)
            yield response.content.split(b"data: [DONE]", 1)[0]
            if read_error:
                raise httpx.ReadError("opaque-provider-secret")

    async def interrupt_stream(_transport, request):
        body = json.loads(await request.aread())
        if not body.get("tools"):
            return _reply(body["model"], {"role": "assistant", "content": "{}"})
        requests.append(body)
        if len(requests) == 1:
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=BrokenStream())
        return _reply("gpt-4o-mini", {"role": "assistant", "content": "One coherent answer."})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", interrupt_stream)
    events = _chat(learn)
    assert len(requests) == 2
    assert requests[0]["messages"] == requests[1]["messages"]
    assert [(event, data.get("text")) for event, data in events if event in {"token", "model:replace"}] == [
        ("token", "Partial answer."), ("model:replace", None), ("token", "One coherent answer."),
    ]
    replacement, = [data for event, data in events if event == "model:replace"]
    assert replacement["content"] == replacement["thinking"] == ""
    assert replacement["reason"] == reason
    assert "opaque-provider-secret" not in repr(events)
    assert not any(event in {"error", "tool:start"} for event, _ in events)
    final, = [data["turn"] for event, data in events if event == "final"]
    assert final["content"] == "One coherent answer."
    assert final["thinking"] is None
    assert replacement["turn_id"] == final["id"]
    envelope = next(data["run_envelope"] for event, data in events if event == "done")
    assert envelope["usage_accounting"]["model_calls_started"] == 2
    assert envelope["usage_accounting"]["unknown_cost_calls"] == 2
    client, session_id = learn
    turns = client.get(f"/api/sessions/{session_id}/turns").json()["turns"]
    saved, = [turn for turn in turns if turn["role"] == "assistant"]
    assert saved["id"] == final["id"] and saved["content"] == final["content"]
    assert client.get("/api/flashcards").json() == []


def _tool_call(call_id, name, arguments, *, index=0):
    return {
        "index": index, "id": call_id, "type": "function",
        "function": {"name": name, "arguments": arguments},
    }


@pytest.mark.parametrize("finish_reason", ["tool_calls", "length"])
def test_learn_repairs_truncated_tool_json_without_executing_the_batch(learn, monkeypatch, finish_reason):
    client, _ = learn
    requests = []
    arguments = {"subtopic_id": "db.mvcc", "front": "Corrected card", "back": "Versioned reads."}

    async def script(_transport, request):
        body = json.loads(await request.aread())
        model = body["model"]
        if not body.get("tools"):
            return _reply(model, {"role": "assistant", "content": "{}"})
        requests.append(body)
        if len(requests) == 1:
            malformed = json.dumps({**arguments, "front": "Malformed card"})
            if finish_reason == "tool_calls":
                malformed = malformed[:-1]
            return _reply(model, {"role": "assistant", "tool_calls": [
                _tool_call("truncated", "create_flashcard", malformed),
                _tool_call("sibling", "create_flashcard", json.dumps({**arguments, "front": "Skipped sibling"}), index=1),
            ]}, finish_reason=finish_reason)
        if len(requests) == 2:
            replies = {msg["tool_call_id"]: json.loads(msg["content"])
                       for msg in body["messages"] if msg["role"] == "tool"}
            assert replies["truncated"]["code"] == "VALIDATION_ERROR"
            assert replies["truncated"]["field"] == "arguments"
            assert replies["truncated"]["side_effect"] == "none"
            assert "fix_arguments" in replies["truncated"]["allowed_actions"]
            assert replies["sibling"]["side_effect"] == "none"
            return _reply(model, {"role": "assistant", "tool_calls": [
                _tool_call("corrected", "create_flashcard", json.dumps(arguments)),
            ]}, finish_reason="tool_calls")
        return _reply(model, {"role": "assistant", "content": "I saved the corrected card."})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", script)
    events = _chat(learn)
    assert not any(event == "error" for event, _ in events)
    assert len(requests) == 3
    errors = [json.loads(data["output"]) for event, data in events if event == "tool:end" and data["status"] == "error"]
    assert [error["code"] for error in errors] == [
        "VALIDATION_ERROR", "TOOL_BATCH_NOT_DISPATCHED" if finish_reason == "tool_calls" else "VALIDATION_ERROR",
    ]
    assert "Malformed card" not in repr(events)
    card, = client.get("/api/flashcards").json()
    assert card["front"] == "Corrected card"
    envelope = next(data["run_envelope"] for event, data in events if event == "done")
    assert envelope["status"] == "completed"
    assert envelope["remaining_allowances"]["tool_calls"] == 14


def test_learn_retries_a_busy_artifact_read_within_the_tool_budget(learn, monkeypatch):
    client, _ = learn
    created = client.post("/api/subjects/db/visual-artifacts", json={
        "title": "MVCC sequence", "subtopic_id": "db.mvcc", "html_content": "<p>Version one</p>",
    })
    assert created.status_code == 201, created.text
    artifact = created.json()
    connect = sqlite3.connect
    reads = 0

    def connect_with_fault(path, *args, **kwargs):
        base = kwargs.get("factory", sqlite3.Connection)

        class BusyArtifactRead(base):
            def execute(self, sql, parameters=()):
                nonlocal reads
                if sql.startswith("SELECT * FROM visual_artifacts WHERE artifact_id = ? AND subject_id = ?"):
                    reads += 1
                    if reads == 1:
                        error = sqlite3.OperationalError("transient-storage-detail")
                        error.sqlite_errorcode = sqlite3.SQLITE_BUSY
                        raise error
                return super().execute(sql, parameters)

        kwargs["factory"] = BusyArtifactRead
        return connect(path, *args, **kwargs)

    async def script(_transport, request):
        body = json.loads(await request.aread())
        model = body["model"]
        if not body.get("tools"):
            return _reply(model, {"role": "assistant", "content": "{}"})
        outcomes = [json.loads(msg["content"]) for msg in body["messages"] if msg["role"] == "tool"]
        if outcomes:
            assert outcomes == [artifact]
            return _reply(model, {"role": "assistant", "content": "The artifact shows version one."})
        return _reply(model, {"role": "assistant", "tool_calls": [
            _tool_call("read-artifact", "get_visual_artifact", json.dumps({"artifact_id": artifact["artifact_id"]})),
        ]}, finish_reason="tool_calls")

    monkeypatch.setattr(sqlite3, "connect", connect_with_fault)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", script)
    events = _chat(learn)
    assert reads == 2
    assert not any(event == "error" for event, _ in events)
    assert "transient-storage-detail" not in repr(events)
    starts = {data["call_id"] for event, data in events if event == "tool:start"}
    ends = {data["call_id"]: data["status"] for event, data in events if event == "tool:end"}
    assert starts == ends.keys() and sorted(ends.values()) == ["error", "ok"]
    envelope = next(data["run_envelope"] for event, data in events if event == "done")
    assert envelope["status"] == "completed"
    assert envelope["remaining_allowances"]["tool_calls"] == 13
    assert client.get("/api/subjects/db/visual-artifacts").json() == [artifact]
