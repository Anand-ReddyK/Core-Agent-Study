"""Learn provider fallback through HTTP/SSE and native SDK transports."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
from threading import Event

import httpx2
import pytest
from fastapi.testclient import TestClient

from app.db import set_utc_clock
from app.main import create_app
from spec5_support import seed_active_pack, seed_provider, seed_subject_curriculum
from study_support import parse_sse


@pytest.fixture
def learn(temp_db_paths):
    with TestClient(create_app()) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(temp_db_paths["workbench_db"])
        response = client.post("/api/sessions", json={
            "subject_id": "db", "mode": "learn", "targets": ["db.mvcc"],
            "provider_id": "openai", "model_id": "gpt-4o-mini",
        })
        assert response.status_code == 201, response.text
        yield client, response.json()["id"]


def _grant(client, *, model="gpt-4.1-mini", kind="openai", capabilities=None):
    response = client.post("/api/providers", json={
        "id": "alternate", "name": "Alternate", "kind": kind,
        "api_key": "sk-alternate", "default_model": model,
    })
    assert response.status_code == 201, response.text
    return {
        "provider_id": "alternate", "provider_updated_at": response.json()["updated_at"],
        "model_id": model, "subject_id": "db", "data_scope": "learn_session_context",
        "capabilities": capabilities or ["tool_calling", "structured_output"],
        "max_estimated_cost_usd": 2.0,
    }


def _send(client, session_id, *, message="Explain MVCC.", **options):
    response = client.post("/api/chat/stream", json={
        "session_id": session_id, "message": message, **options,
    })
    assert response.status_code == 200, response.text
    return parse_sse(response.text)


def _event(events, name):
    return next(data for event, data in events if event == name)


def _failure(status, retry_after="0"):
    return httpx2.Response(
        status, headers={"Retry-After": retry_after}, json={"error": {"message": "raw provider body"}},
    )


def _openai_answer(text):
    chunk = {
        "id": "chatcmpl-fallback-test", "object": "chat.completion.chunk", "model": "gpt-4.1-mini",
        "choices": [{"index": 0, "delta": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
    }
    return httpx2.Response(
        200, headers={"content-type": "text/event-stream"},
        text=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n",
    )


@pytest.mark.parametrize("original_provider", ["available", "disabled", "deleted", "key_cleared"])
def test_changed_recipient_pauses_until_fresh_grant_resumes_the_same_run(learn, monkeypatch, original_provider):
    client, session_id = learn
    grant = _grant(client)
    updated = client.patch("/api/providers/alternate", json={"api_key": "sk-replacement"})
    assert updated.status_code == 200, updated.text
    calls = []
    verification_calls = []

    async def script(_transport, request):
        recipient = request.headers["authorization"]
        if not json.loads(await request.aread()).get("tools"):
            verification_calls.append(recipient)
            return _failure(401)  # The verification sidecar does not use the Learn grant.
        calls.append(recipient)
        if recipient == "Bearer sk-replacement":
            return _openai_answer("Older versions remain visible.")
        return _failure(503)

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", script)
    events = _send(client, session_id, provider_fallback=grant)
    paused = _event(events, "done")["run_envelope"]
    assert paused["status"] == "waiting"
    assert paused["active_since"] is None
    assert paused["provider_fallback_outcomes"][-1]["constraint"] == "recipient_revision"
    assert paused["provider_fallback_outcomes"][-1]["status"] == "denied"
    assert "provider_fallback_used" not in paused
    assert calls == ["Bearer sk-test-spec5"] * 2
    alert = _event(events, "interrupt")
    assert [name for name, _ in events][-3:] == ["error", "interrupt", "done"]
    escalation = alert["interaction"]
    assert escalation["kind"] == "escalation"
    assert escalation["blocking"] is True
    assert escalation["session_id"] == session_id
    assert escalation["subject_id"] == "db"
    assert escalation["run_id"] == paused["run_id"]
    assert escalation["objective"] == paused["objective"]
    assert escalation["allowed_answers"] == alert["payload"]["actions"] == [
        "authorize_provider_fallback", "retry_selected_model",
    ]
    assert alert["payload"]["fallback_grant"] == grant
    ref = {key: escalation[key] for key in ("version", "id", "revision")}

    if original_provider == "deleted":
        removed = client.delete("/api/providers/openai")
        assert removed.status_code == 204, removed.text
    elif original_provider != "available":
        changes = {"is_enabled": False}
        if original_provider == "key_cleared":
            changes["api_key"] = ""
        disabled = client.patch("/api/providers/openai", json=changes)
        assert disabled.status_code == 200, disabled.text

    value = {"action": "authorize_provider_fallback"}
    corrected_grant = {**grant, "provider_updated_at": updated.json()["updated_at"]}
    authorization = {
        "session_id": session_id, "interaction": ref, "value": value, "provider_fallback": corrected_grant,
    }
    with TestClient(create_app()) as reopened:
        pending = reopened.get(f"/api/sessions/{session_id}/turns").json()["pending_interrupt"]
        assert pending["payload"]["type"] == "provider_fallback"
        assert "Settings" in pending["payload"]["message"]
        assert pending["interaction"] == escalation
        stale = reopened.post("/api/chat/resume", json={
            **authorization, "interaction": {**ref, "revision": ref["revision"] + 1},
        })
        assert stale.status_code == 409, stale.text
        assert stale.json()["error"]["code"] == "STALE_INTERACTION"
        for fields in (
            {},
            {"provider_fallback": {**corrected_grant, "provider_id": "openai"}},
            {"provider_fallback": {**corrected_grant, "subject_id": "another-subject"}},
            {"provider_fallback": corrected_grant, "model_id": "gpt-4.1-mini"},
        ):
            rejected = reopened.post("/api/chat/resume", json={
                "session_id": session_id, "interaction": ref, "value": value, **fields,
            })
            assert rejected.status_code == 400, rejected.text
            assert rejected.json()["error"]["code"] == "PROVIDER_FALLBACK_UNAVAILABLE"
        if original_provider == "disabled":
            changed = reopened.patch(f"/api/sessions/{session_id}", json={"model_id": "gpt-4.1-mini"})
            assert changed.status_code == 200, changed.text
            rejected = reopened.post("/api/chat/resume", json=authorization)
            assert rejected.status_code == 409, rejected.text
            assert rejected.json()["error"]["code"] == "PROVIDER_FALLBACK_UNAVAILABLE"
            restored = reopened.patch(f"/api/sessions/{session_id}", json={"model_id": "gpt-4o-mini"})
            assert restored.status_code == 200, restored.text
        assert calls == ["Bearer sk-test-spec5"] * 2
        response = reopened.post("/api/chat/resume", json=authorization)
        duplicate = reopened.post("/api/chat/resume", json=authorization)
        assert duplicate.status_code == 409, duplicate.text
    assert response.status_code == 200, response.text
    resumed = parse_sse(response.text)
    result = _event(resumed, "done")
    assert result["interrupted"] is False
    done = result["run_envelope"]
    assert done["run_id"] == paused["run_id"]
    assert done["provider_selection"] == paused["provider_selection"]
    assert done["subject_id"] == "db"
    assert done["target_subtopic_ids"] == ["db.mvcc"]
    assert done["usage_accounting"]["model_calls_started"] == 3
    assert done["remaining_allowances"]["model_calls"] == paused["remaining_allowances"]["model_calls"] - 1
    assert [item["status"] for item in done["provider_fallback_outcomes"]] == ["denied", "attempted", "succeeded"]
    assert calls == ["Bearer sk-test-spec5", "Bearer sk-test-spec5", "Bearer sk-replacement"]
    assert "Bearer sk-replacement" not in verification_calls
    if original_provider != "available":
        assert not verification_calls
    assert "Older versions remain visible." in repr(resumed)
    assert "sk-replacement" not in repr(resumed)


def test_disabled_fallback_can_be_declined_and_selected_model_retried_once(learn, monkeypatch):
    client, session_id = learn
    grant = _grant(client)
    disabled = client.patch("/api/providers/alternate", json={"is_enabled": False})
    assert disabled.status_code == 200, disabled.text
    calls = []

    async def script(_transport, request):
        calls.append(request.headers["authorization"])
        return _failure(503)

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", script)
    events = _send(client, session_id, provider_fallback=grant)
    assert _event(events, "interrupt")["payload"]["constraint"] == "recipient_unavailable"
    paused = _event(events, "done")["run_envelope"]
    retry = {
        "session_id": session_id, "value": {"action": "retry_selected_model"},
    }
    disabled = client.patch("/api/providers/openai", json={"is_enabled": False})
    assert disabled.status_code == 200, disabled.text
    refused = client.post("/api/chat/resume", json=retry)
    assert refused.status_code == 400, refused.text
    error = refused.json()["error"]
    assert error["code"] == "PROVIDER_DISABLED"
    assert "Settings" in error["message"]
    assert "authorize the fallback" in error["message"]
    assert calls == ["Bearer sk-test-spec5"] * 2
    pending = client.get(f"/api/sessions/{session_id}/turns").json()["pending_interrupt"]
    assert pending["payload"]["type"] == "provider_fallback"

    enabled = client.patch("/api/providers/openai", json={"is_enabled": True})
    assert enabled.status_code == 200, enabled.text
    response = client.post("/api/chat/resume", json=retry)
    assert response.status_code == 200, response.text
    done = _event(parse_sse(response.text), "done")["run_envelope"]
    assert done["run_id"] == paused["run_id"]
    assert "provider_fallback" not in done
    assert done["status"] == "failed"
    assert calls == ["Bearer sk-test-spec5"] * 3


def test_stop_prevents_authorizing_a_paused_fallback_when_original_is_unavailable(learn, monkeypatch):
    client, session_id = learn
    grant = _grant(client)
    updated = client.patch("/api/providers/alternate", json={"api_key": "sk-replacement"})
    assert updated.status_code == 200, updated.text
    calls = []

    async def script(_transport, request):
        calls.append(request.headers["authorization"])
        return _failure(401)

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", script)
    events = _send(client, session_id, provider_fallback=grant)
    assert _event(events, "done")["run_envelope"]["status"] == "waiting"
    removed = client.delete("/api/providers/openai")
    assert removed.status_code == 204, removed.text
    stopped = client.post(f"/api/sessions/{session_id}/stop")
    assert stopped.status_code == 200, stopped.text
    response = client.post("/api/chat/resume", json={
        "session_id": session_id, "value": {"action": "authorize_provider_fallback"},
        "provider_fallback": {**grant, "provider_updated_at": updated.json()["updated_at"]},
    })
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "RUN_CANCELLED"
    assert calls == ["Bearer sk-test-spec5"]


def test_unauthorized_routes_reject_fallback_before_dispatch(learn, monkeypatch):
    client, session_id = learn
    grant = _grant(client)
    study = client.post("/api/sessions", json={"subject_id": "db", "mode": "study", "provider_id": "openai"})
    assert study.status_code == 201, study.text
    calls = []

    async def script(_transport, request):
        calls.append(request.url)
        return _failure(401)

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", script)
    for options in (
        {"session_id": study.json()["id"]},
        {"session_id": session_id, "resume_checkpoint": True},
    ):
        response = client.post("/api/chat/stream", json={
            "message": "Explain MVCC.", "provider_fallback": grant, **options,
        })
        assert response.status_code == 400, response.text
        assert response.json()["error"]["code"] == "PROVIDER_FALLBACK_UNAVAILABLE"
    assert not calls


@pytest.mark.parametrize(("model", "capabilities", "constraint"), [
    ("claude-haiku-4-5-20251001", None, "model_capabilities"),
    ("claude-sonnet-4-6", ["tool_calling"], "capability_authorization"),
    ("claude-sonnet-4-5", None, "model_capabilities"),
])
def test_fallback_capabilities_fail_closed(learn, monkeypatch, model, capabilities, constraint):
    client, session_id = learn
    grant = _grant(client, kind="anthropic", model=model, capabilities=capabilities)
    calls = []

    async def script(_transport, request):
        calls.append(request.url.host)
        return _failure(503)

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", script)
    events = _send(client, session_id, provider_fallback=grant)
    outcome, = _event(events, "done")["run_envelope"]["provider_fallback_outcomes"]
    assert outcome["status"] == "denied"
    assert outcome["constraint"] == constraint
    assert _event(events, "interrupt")["payload"]["constraint"] == constraint
    assert calls == ["api.openai.com"] * 2


def test_anthropic_fallback_starts_after_primary_auth_failure_and_reports_success_after_tokens(learn, monkeypatch):
    client, session_id = learn
    model = "claude-sonnet-4-6"
    grant = _grant(client, kind="anthropic", model=model)
    calls = []
    alternate_requests = []

    async def script(_transport, request):
        body = json.loads(await request.aread())
        if not body.get("tools"):
            return _failure(401)
        calls.append(request.url.host)
        if request.url.host == "api.openai.com":
            return _failure(401)
        alternate_requests.append((request.headers.get("authorization"), body["model"], repr(body["messages"])))
        chunks = [
            {"type": "message_start", "message": {
                "id": "msg_test", "type": "message", "role": "assistant", "model": model, "content": [],
                "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 0},
            }},
            {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "MVCC explained."}},
            {"type": "content_block_stop", "index": 0},
            {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {
                "output_tokens": 5,
            }},
            {"type": "message_stop"},
        ]
        return httpx2.Response(200, headers={"content-type": "text/event-stream"}, text="".join(
            f"event: {chunk['type']}\ndata: {json.dumps(chunk)}\n\n" for chunk in chunks
        ))

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", script)
    events = _send(client, session_id, provider_fallback=grant)
    order = [
        data["status"] if event == "stage" else event
        for event, data in events if event == "token" or (event == "stage" and data["stage"] == "provider_fallback")
    ]
    assert order == ["running", "token", "done"], (calls, _event(events, "error") if "error" in order else events)
    (key, requested_model, messages), = alternate_requests
    assert key == "Bearer sk-alternate"
    assert requested_model == model
    assert "Explain MVCC." in messages
    envelope = _event(events, "done")["run_envelope"]
    assert envelope["provider_fallback_used"]["reason"] == "INVALID_API_KEY"
    assert envelope["usage_accounting"]["model_calls_started"] == 2
    assert calls == ["api.openai.com", "api.anthropic.com"]


def test_failed_fallback_is_attempted_but_never_marked_used(learn, monkeypatch):
    client, session_id = learn
    grant = _grant(client)
    calls = []

    async def script(_transport, request):
        recipient = request.headers["authorization"]
        calls.append(recipient)
        return _failure(429 if recipient == "Bearer sk-alternate" else 503)

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", script)
    events = _send(client, session_id, provider_fallback=grant)
    assert _event(events, "error")["code"] == "RATE_LIMITED"
    stages = [data["status"] for event, data in events if event == "stage" and data["stage"] == "provider_fallback"]
    assert stages == ["running", "error"]
    done = _event(events, "done")["run_envelope"]
    assert done["status"] == "failed"
    assert [item["status"] for item in done["provider_fallback_outcomes"]] == ["attempted", "failed"]
    assert done["provider_fallback_outcomes"][-1]["error_code"] == "RATE_LIMITED"
    assert "provider_fallback_used" not in done
    assert "raw provider body" not in repr(events)
    assert calls == ["Bearer sk-test-spec5", "Bearer sk-test-spec5", "Bearer sk-alternate"]


def test_active_run_deadline_does_not_allow_fallback_to_bypass_retry_after(learn, monkeypatch):
    client, session_id = learn
    grant = _grant(client)
    now = datetime(2026, 12, 27, tzinfo=timezone.utc)
    calls = []

    async def script(_transport, request):
        nonlocal now
        calls.append(request.headers["authorization"])
        if len(calls) == 2:
            now += timedelta(seconds=179)
        return _failure(429, retry_after="2" if len(calls) == 2 else "0")

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", script)
    set_utc_clock(lambda: now.isoformat())
    try:
        events = _send(client, session_id, provider_fallback=grant)
    finally:
        set_utc_clock(None)
    assert _event(events, "error")["code"] == "RATE_LIMITED"
    envelope = _event(events, "done")["run_envelope"]
    assert envelope["remaining_allowances"]["deadline_seconds"] == 1
    assert "provider_fallback_outcomes" not in envelope
    assert calls == ["Bearer sk-test-spec5"] * 2


def test_stop_cancels_pending_provider_retry(learn, monkeypatch):
    client, session_id = learn
    first_response = Event()
    calls = []

    async def script(_transport, request):
        calls.append(request.url.host)
        first_response.set()
        return _failure(429, retry_after="10")

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", script)
    with ThreadPoolExecutor(max_workers=1) as executor:
        stream = executor.submit(_send, client, session_id)
        assert first_response.wait(timeout=10)
        stopped = client.post(f"/api/sessions/{session_id}/stop")
        assert stopped.status_code == 200, stopped.text
        events = stream.result(timeout=5)
    assert _event(events, "done")["run_envelope"]["status"] == "cancelled"
    assert calls == ["api.openai.com"]
    refused = client.post("/api/chat/stream", json={
        "session_id": session_id, "message": "Continue.", "resume_checkpoint": True,
    })
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["code"] == "RUN_CANCELLED"


def test_learn_compaction_cannot_publish_late_summary_or_dispatch_after_active_deadline(learn, monkeypatch):
    client, session_id = learn
    calls = []
    foreground_prompts = []
    now = datetime(2026, 12, 27, tzinfo=timezone.utc)

    async def script(_transport, request):
        nonlocal now
        body = json.loads(await request.aread())
        if "You compact older turns" in repr(body["messages"]):
            calls.append("compaction")
            now += timedelta(seconds=181)
            return _openai_answer("Late working memory.")
        if body.get("tools"):
            calls.append("learn")
            foreground_prompts.append(repr(body["messages"]))
            return _openai_answer("Existing older answer.")
        return _failure(401)

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", script)
    set_utc_clock(lambda: now.isoformat())
    try:
        _send(client, session_id, message="Older MVCC details. " * 500)
        policy = client.put("/api/settings/policy", json={
            "compaction": {"trigger_input_tokens": 1000, "keep_recent_turns": 1},
        })
        assert policy.status_code == 200, policy.text
        events = _send(client, session_id, message="Apply it to new readers.")
    finally:
        set_utc_clock(None)
    envelope = _event(events, "done")["run_envelope"]
    assert envelope["status"] == "exhausted"
    assert envelope["status_detail"] == "deadline_seconds"
    assert calls == ["learn", "compaction"]
    policy = client.put("/api/settings/policy", json={"compaction": {"trigger_input_tokens": 50_000}})
    assert policy.status_code == 200, policy.text
    _send(client, session_id, message="Continue with the same example.")
    assert calls == ["learn", "compaction", "learn"]
    assert "Older MVCC details." in foreground_prompts[-1]
    assert "Late working memory." not in foreground_prompts[-1]
