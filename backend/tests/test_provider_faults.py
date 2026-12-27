"""Provider fault handling through Learn HTTP/SSE and real provider adapters."""

import asyncio
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from time import monotonic

import httpx2 as httpx
import pytest
from fastapi.testclient import TestClient

from app.db import set_utc_clock
from app.main import create_app
from spec5_support import seed_active_pack, seed_provider, seed_subject_curriculum
from study_support import parse_sse
from test_resource_agent_web import _configure_search, _web_transport
from test_stream_reconnect import _frames, _serve


def _new_learn_session(client, temp_db_paths):
    seed_provider(client)
    seed_subject_curriculum(client)
    seed_active_pack(temp_db_paths["workbench_db"])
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
    return response.json()["id"]


@pytest.fixture
def learn(temp_db_paths):
    with TestClient(create_app()) as client:
        yield client, _new_learn_session(client, temp_db_paths)


@pytest.fixture
def advance_run_clock():
    now = datetime.now(timezone.utc)
    elapsed = 0

    def advance(seconds):
        nonlocal elapsed
        elapsed += seconds

    set_utc_clock(lambda: (now + timedelta(seconds=elapsed)).isoformat())
    try:
        yield advance
    finally:
        set_utc_clock(None)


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
    attempts = []
    cancelled = []

    async def stall(_transport, _request):
        attempts.append(monotonic())
        try:
            await asyncio.sleep(60)
        finally:
            cancelled.append(monotonic())

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", stall)
    events = _chat(learn)
    assert next(data for event, data in events if event == "error")["code"] == "PROVIDER_TIMEOUT"
    assert len(attempts) == len(cancelled) == 2
    assert 14 <= cancelled[0] - attempts[0] < 18
    assert 29 <= cancelled[-1] - attempts[0] < 33
    assert next(data for event, data in events if event == "done")[
        "run_envelope"
    ]["usage_accounting"]["model_calls_started"] == 2


def test_learn_declines_retry_after_that_outlasts_active_run(learn, monkeypatch, advance_run_clock):
    requests = []

    async def rate_limit(_transport, request):
        requests.append(request.url.host)
        advance_run_clock(179)
        return _error(429, **{"Retry-After": "2"})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", rate_limit)
    events = _chat(learn)
    assert requests == ["api.openai.com"]
    assert next(data for event, data in events if event == "error")["code"] == "RATE_LIMITED"
    envelope = next(data["run_envelope"] for event, data in events if event == "done")
    assert envelope["usage_accounting"]["model_calls_started"] == 1
    assert envelope["remaining_allowances"]["deadline_seconds"] == 1


@pytest.mark.asyncio
async def test_learn_stop_cancels_provider_backoff(temp_db_paths, monkeypatch):
    with TestClient(create_app()) as seed:
        session_id = _new_learn_session(seed, temp_db_paths)
    requests = []
    response_closed = asyncio.Event()

    class OutageBody(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'{"error":{"message":"opaque-provider-secret"}}'

        async def aclose(self):
            response_closed.set()

    async def first_attempt(_transport, request):
        requests.append(request.url.host)
        return httpx.Response(
            503, headers={"content-type": "application/json", "Retry-After": "10"},
            stream=OutageBody(),
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", first_attempt)
    session = f"/api/sessions/{session_id}"
    async with _serve(create_app()) as client:
        async with client.stream("POST", "/api/chat/stream", json={
            "session_id": session_id, "message": "Explain MVCC.",
        }) as response:
            assert response.status_code == 200
            await asyncio.wait_for(response_closed.wait(), timeout=5)
            # Let the SDK deliver the 503 while the provider's ten-second backoff is still pending.
            await asyncio.sleep(0.1)
            stop = await client.post(f"{session}/stop")
            assert stop.status_code == 200, stop.text
            assert stop.json()["run_status"] == "cancelled"
            terminal = [frame async for frame in _frames(response)]
        done = next(json.loads(frame["data"]) for frame in terminal if frame["event"] == "done")
        assert done["aborted"] is True
        assert done["run_envelope"]["status"] == "cancelled"
        assert done["run_envelope"]["usage_accounting"]["model_calls_started"] == 1
        assert not any(frame["event"] in {"token", "final"} for frame in terminal)
        turns = (await client.get(f"{session}/turns")).json()["turns"]
        assert "opaque-provider-secret" not in repr(turns)
    assert requests == ["api.openai.com"]


@pytest.mark.parametrize("fault", ["rate_limit", "partial_stream", "local_outage", "web_outage"])
def test_resource_agent_recovers_inside_parent_model_budget(learn, monkeypatch, fault):
    client, session_id = learn
    config = client.put(
        "/api/settings/resource-agent",
        json={"provider_id": "openai", "model_id": "gpt-4.1-mini"},
    )
    assert config.status_code == 200, config.text
    requests = []
    lookup = {
        "intent": "MVCC row versions",
        "question": "How do MVCC row versions help readers?",
        "material_types": ["claims"],
    }
    if fault == "web_outage":
        _configure_search(client)
        client.app.state.http_transport = _web_transport()
        lookup = {
            "intent": "Teach MVCC predicate locks accurately",
            "question": "What do MVCC predicate locks track to prevent phantom anomalies?",
            "material_types": ["resource"],
            "response_budget": 2500,
        }
        paths = [
            "/api/subjects/db/knowledge-packs/db.mvcc",
            "/api/subjects/db/resources",
            "/api/subjects/db/sources",
        ]
        before = [client.get(path) for path in paths]
        assert all(response.status_code == 200 for response in before)

    class BrokenLookup(httpx.AsyncByteStream):
        async def __aiter__(self):
            reply = _reply("gpt-4.1-mini", {"content": '{"answer":"Abandoned lookup'}, finish_reason=None)
            yield reply.content.split(b"data: [DONE]", 1)[0]
            raise httpx.ReadError("opaque-provider-secret")

    async def script(_transport, request):
        data = json.loads(await request.aread())
        model = data["model"]
        if not data.get("tools") and model == "gpt-4o-mini":
            return _reply(model, {"role": "assistant", "content": "{}"})
        requests.append(model)
        if len(requests) == 1:
            return _reply(model, {
                "role": "assistant",
                "tool_calls": [_tool_call("lookup-mvcc", "consult_resource_agent", json.dumps(lookup))],
            }, finish_reason="tool_calls")
        if model == "gpt-4.1-mini":
            if fault in {"local_outage", "web_outage"}:
                return _error(503, **{"Retry-After": "0"})
            if requests.count(model) == 1:
                if fault == "partial_stream":
                    return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=BrokenLookup())
                return _error(429, **{"Retry-After": "0"})
            return _reply(model, {"role": "assistant", "content": '{"answer":"Older row versions remain visible."}'})
        return _reply(model, {"role": "assistant", "content": "MVCC explained."})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", script)
    events = _chat(learn)
    tool, = [data for event, data in events if event == "tool:end" and data["name"] == "consult_resource_agent"]
    result = json.loads(tool["output"])
    resource_attempts = 3 if fault in {"local_outage", "web_outage"} else 2
    if fault == "local_outage":
        assert result["match_type"] == "local"
        assert result["model_status"] == "unavailable"
        assert result["model_error"]["code"] == "PROVIDER_UNAVAILABLE"
        assert result["answer"].startswith(
            "MVCC Isolation: MVCC keeps row versions with transaction IDs so readers do not block writers."
        )
        assert result["excerpts"] and result["citations"]
    elif fault == "web_outage":
        assert result["match_type"] == "none"
        assert result["error_code"] == "PROVIDER_UNAVAILABLE"
        assert result["changed"] is False
        assert [client.get(path).json() for path in paths] == [response.json() for response in before]
    else:
        assert result["answer"] == "Older row versions remain visible."
    turns = client.get(f"/api/sessions/{session_id}/turns").json()
    assert "opaque-provider-secret" not in repr(turns)
    assert "opaque-provider-secret" not in repr(events)
    assert "Abandoned lookup" not in repr(events)
    envelope = next(data for event, data in events if event == "done")["run_envelope"]
    assert requests[:resource_attempts + 1] == ["gpt-4o-mini", *(["gpt-4.1-mini"] * resource_attempts)]
    assert requests.count("gpt-4.1-mini") == resource_attempts
    if fault == "web_outage":
        assert envelope["status"] == "exhausted"
    else:
        assert [data["text"] for event, data in events if event == "token"] == ["MVCC explained."]
        assert len(requests) == resource_attempts + 2
    assert envelope["usage_accounting"]["model_calls_started"] == len(requests)
    assert envelope["remaining_allowances"]["model_calls"] == 8 - len(requests)


@pytest.mark.parametrize(("denied", "model"), [
    (None, "gpt-4.1-mini"),
    ("capability", "gpt-3.5-turbo"),
    ("scope", "gpt-4.1-mini"),
    ("cost", "gpt-4.1-mini"),
    ("recipient", "gpt-4.1-mini"),
    ("compatible_endpoint", "gpt-4.1-mini"),
    ("custom_endpoint", "gpt-4.1-mini"),
])
def test_learn_only_uses_fallback_with_matching_authorization(learn, monkeypatch, denied, model):
    client, session_id = learn
    payload = {
        "id": "alternate",
        "name": "Alternate account",
        "kind": "openai",
        "api_key": "sk-alternate",
        "default_model": model,
    }
    if denied == "compatible_endpoint":
        payload["kind"] = "openai_compatible"
    if denied in {"compatible_endpoint", "custom_endpoint"}:
        payload["base_url"] = "https://alternate.example/v1"
    profile = client.post("/api/providers", json=payload)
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
        requests.append((request.url.host, recipient))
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
        assert requests == [("api.openai.com", "Bearer sk-test-spec5")] * 2
        assert next(data for event, data in events if event == "error")["code"] == "PROVIDER_FALLBACK_UNAVAILABLE"
        assert "provider_fallback_used" not in envelope
        return
    assert requests[:3] == [
        ("api.openai.com", "Bearer sk-test-spec5"),
        ("api.openai.com", "Bearer sk-test-spec5"),
        ("api.openai.com", "Bearer sk-alternate"),
    ]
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


def test_learn_compaction_and_foreground_retries_share_the_run_budget(learn, monkeypatch):
    client, session_id = learn
    policy = client.put("/api/settings/policy", json={
        "compaction": {"trigger_input_tokens": 1000, "keep_recent_turns": 1},
    })
    assert policy.status_code == 200, policy.text
    old_turn = "OLDER_MVCC_HISTORY " + " ".join(f"detail{index}" for index in range(800))
    memory = "Only the visibility rule is retained in working memory."
    summaries = []
    foreground = []

    async def script(_transport, request):
        body = json.loads(await request.aread())
        model = body["model"]
        prompt = "\n".join(str(message["content"]) for message in body["messages"])
        if "Older turns to fold in:" in prompt:
            summaries.append(prompt)
            if len(summaries) == 1:
                return _error(503, **{"Retry-After": "0"})
            return _reply(model, {"role": "assistant", "content": memory})
        if not body.get("tools"):
            return _reply(model, {"role": "assistant", "content": "{}"})
        foreground.append(prompt)
        if len(foreground) == 2:
            return _error(503, **{"Retry-After": "0"})
        return _reply(model, {"role": "assistant", "content": "Readers keep their snapshot."})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", script)
    initial = _chat(learn, message=old_turn)
    assert not any(event == "error" for event, _ in initial)
    assert summaries == []
    events = _chat(learn, message="Which versions can a reader see?")
    assert len(summaries) == 2 and summaries[0] == summaries[1]
    assert "OLDER_MVCC_HISTORY" in summaries[0]
    assert len(foreground) == 3 and foreground[1] == foreground[2]
    assert memory in foreground[1]
    assert "OLDER_MVCC_HISTORY" not in foreground[1]
    assert [data["text"] for event, data in events if event == "token"] == ["Readers keep their snapshot."]
    assert not any(event in {"error", "model:replace"} for event, _ in events)
    envelope = next(data["run_envelope"] for event, data in events if event == "done")
    assert envelope["status"] == "completed"
    assert envelope["usage_accounting"]["model_calls_started"] == 4
    assert envelope["remaining_allowances"]["model_calls"] == 4
    turns = client.get(f"/api/sessions/{session_id}/turns").json()["turns"]
    assert [turn["content"] for turn in turns if turn["role"] == "user"] == [
        old_turn, "Which versions can a reader see?",
    ]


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


@pytest.mark.parametrize("fault", [None, "schema_error", "deadline"])
def test_learn_artifact_read_respects_run_budget(
    learn, temp_db_paths, monkeypatch, advance_run_clock, fault,
):
    client, _ = learn
    created = client.post("/api/subjects/db/visual-artifacts", json={
        "title": "MVCC sequence", "subtopic_id": "db.mvcc", "html_content": "<p>Version one</p>",
    })
    assert created.status_code == 201, created.text
    artifact = created.json()
    if fault == "schema_error":
        with closing(sqlite3.connect(temp_db_paths["workbench_db"])) as db, db:
            db.execute("ALTER TABLE visual_artifacts RENAME TO unavailable_artifacts")

    async def script(_transport, request):
        body = json.loads(await request.aread())
        model = body["model"]
        if not body.get("tools"):
            return _reply(model, {"role": "assistant", "content": "{}"})
        outcomes = [json.loads(msg["content"]) for msg in body["messages"] if msg["role"] == "tool"]
        if outcomes:
            outcome, = outcomes
            if fault is None:
                assert outcome == artifact
                text = "The artifact shows version one."
            else:
                assert outcome["code"] == "TOOL_EXECUTION_FAILED"
                assert outcome["side_effect"] == "none"
                text = "I could not read the artifact."
            return _reply(model, {"role": "assistant", "content": text})
        if fault == "deadline":
            advance_run_clock(180)
        return _reply(model, {"role": "assistant", "tool_calls": [
            _tool_call("read-artifact", "get_visual_artifact", json.dumps({"artifact_id": artifact["artifact_id"]})),
        ]}, finish_reason="tool_calls")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", script)
    events = _chat(learn)
    envelope = next(data["run_envelope"] for event, data in events if event == "done")
    if fault == "deadline":
        assert envelope["status"] == "exhausted"
        assert envelope["status_detail"] == "deadline_seconds"
        assert envelope["remaining_allowances"]["tool_calls"] == 15
        assert not any(event in {"tool:start", "tool:end"} for event, _ in events)
        return
    assert not any(event == "error" for event, _ in events)
    assert "no such table" not in repr(events)
    starts = [data["call_id"] for event, data in events if event == "tool:start"]
    end, = [data for event, data in events if event == "tool:end"]
    assert starts == [end["call_id"]]
    assert end["status"] == ("error" if fault == "schema_error" else "ok")
    assert envelope["status"] == ("exhausted" if fault == "schema_error" else "completed")
    assert envelope["remaining_allowances"]["tool_calls"] == 14
    if fault == "schema_error":
        with closing(sqlite3.connect(temp_db_paths["workbench_db"])) as db, db:
            db.execute("ALTER TABLE unavailable_artifacts RENAME TO visual_artifacts")
    assert client.get("/api/subjects/db/visual-artifacts").json() == [artifact]


def test_learn_does_not_retry_a_failed_write_or_dispatch_its_sibling(learn, temp_db_paths, monkeypatch):
    client, _ = learn
    with closing(sqlite3.connect(temp_db_paths["workbench_db"])) as db, db:
        db.execute("""
            CREATE TRIGGER fail_flashcard BEFORE INSERT ON flashcards
            WHEN NEW.front = 'First card'
            BEGIN
                SELECT unavailable_flashcard_operation();
            END
        """)
    requests = []

    async def propose_writes(_transport, request):
        body = json.loads(await request.aread())
        model = body["model"]
        if not body.get("tools"):
            return _reply(model, {"role": "assistant", "content": "{}"})
        requests.append(model)
        return _reply(model, {"role": "assistant", "tool_calls": [
            _tool_call(call_id, "create_flashcard", json.dumps({
                "subtopic_id": "db.mvcc", "front": front, "back": "Versioned reads.",
            }), index=index)
            for index, (call_id, front) in enumerate([("first", "First card"), ("sibling", "Second card")])
        ]}, finish_reason="tool_calls")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", propose_writes)
    events = _chat(learn)
    end, = [data for event, data in events if event == "tool:end"]
    failure = json.loads(end["output"])
    assert end["call_id"] == "first"
    assert end["status"] == "error"
    assert failure["code"] == "MUTATION_COMMIT_UNKNOWN"
    assert failure["side_effect"] == "unknown"
    assert "unavailable_flashcard_operation" not in repr(events)
    envelope = next(data["run_envelope"] for event, data in events if event == "done")
    assert envelope["status"] == "blocked"
    assert envelope["remaining_allowances"]["tool_calls"] == 14
    assert requests == ["gpt-4o-mini"]
    assert client.get("/api/flashcards").json() == []
