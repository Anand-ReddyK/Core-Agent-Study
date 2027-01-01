"""Tests for live stage/tool SSE events, detached SessionRun registry, and status transitions."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from pydantic import Field

from app.main import create_app
from app.runtime.streaming import format_sse


def _parse_sse(raw: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for block in raw.split("\n\n"):
        if not block.strip():
            continue
        event_name = ""
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                event_name = line[len("event:") :].strip()
            elif line.startswith("data:"):
                data_lines.append(line[len("data:") :].strip())
        if event_name and data_lines:
            events.append((event_name, json.loads("\n".join(data_lines))))
    return events


def _seed_cn_research_env(client: TestClient) -> str:
    if client.get("/api/subjects/cn").status_code == 404:
        assert (
            client.post("/api/subjects", json={"id": "cn", "title": "Computer Networks"}).status_code
            == 201
        )
    if client.get("/api/providers/openai").status_code == 404:
        assert (
            client.post(
                "/api/providers",
                json={
                    "id": "openai",
                    "name": "OpenAI",
                    "kind": "openai",
                    "api_key": "sk-test-live-1234",
                    "default_model": "gpt-4o-mini",
                    "is_enabled": True,
                },
            ).status_code
            == 201
        )
    client.put(
        "/api/settings/search",
        json={
            "provider": "tavily",
            "api_key": "tvly-test-key",
            "is_enabled": True,
            "fallback_enabled": False,
        },
    )
    assert (
        client.post(
            "/api/curriculum/topics",
            json={"id": "cn.net", "subject_id": "cn", "title": "Network Layer"},
        ).status_code
        == 201
    )
    assert (
        client.post(
            "/api/curriculum/subtopics",
            json={
                "id": "cn.net.ip",
                "subject_id": "cn",
                "topic_id": "cn.net",
                "title": "IP Addressing",
                "order_index": 0,
            },
        ).status_code
        == 201
    )
    sess = client.post(
        "/api/sessions",
        json={
            "subject_id": "cn",
            "mode": "research",
            "targets": ["cn.net"],
            "provider_id": "openai",
            "model_id": "gpt-4o-mini",
        },
    )
    assert sess.status_code == 201, sess.text
    return sess.json()["id"]


def _valid_pack_response(source_id: str = "SRC-WEB", url: str = "https://example.test/ip") -> str:
    payload = {
        "sources": [
            {
                "id": source_id,
                "title": "IP Docs",
                "url": url,
                "authority_type": "primary_documentation",
                "evidence_quality": "primary",
            }
        ],
        "packs": [
            {
                "subtopic_id": "cn.net.ip",
                "title": "IP Addressing",
                "version_scope": "IPv4/IPv6 basics",
                "valid_until": "2027-12-31",
                "outcomes": {"core": "Explain CIDR"},
                "sources": [source_id],
                "claims": [
                    {
                        "claim_id": "C-1",
                        "claim_type": "definition",
                        "statement": "CIDR allocates variable-length prefixes.",
                        "scope": {},
                        "source_ids": [source_id],
                        "locators": [
                            {
                                "source_id": source_id,
                                "section": "Overview",
                                "url": url,
                            }
                        ],
                    }
                ],
                "misconceptions": [],
            }
        ],
    }
    return json.dumps(payload)


class _StaticChatModel(BaseChatModel):
    response_text: str = ""
    delay_seconds: float = 0.0
    started_event: Any = None
    release_event: Any = None
    model_config = {"arbitrary_types_allowed": True}

    @property
    def _llm_type(self) -> str:
        return "static-live"

    def _response(self, messages: list[BaseMessage]) -> str:
        if not str(messages[0].content).startswith("Independently audit"):
            return self.response_text
        evidence = json.loads(str(messages[-1].content))
        sentence = "CIDR allocates variable-length prefixes."
        return json.dumps({"verdicts": {
            key: {
                "verdict": "supported" if claim["statement"] == sentence else "unsupported",
                "covers": [],
                "quotes": {ref: sentence for ref in claim["citations"]},
            }
            for key, claim in evidence["claims"].items()
        }})

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=self._response(messages)))])

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        if self.started_event is not None:
            self.started_event.set()
        if self.release_event is not None:
            await self.release_event.wait()
        if self.delay_seconds > 0:
            await asyncio.sleep(self.delay_seconds)
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=self._response(messages)))])

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        if self.started_event is not None:
            self.started_event.set()
        if self.release_event is not None:
            await self.release_event.wait()
        if self.delay_seconds > 0:
            await asyncio.sleep(self.delay_seconds)
        response = self._response(messages)
        chunk = AIMessageChunk(content=response)
        if run_manager:
            await run_manager.on_llm_new_token(
                response,
                chunk=ChatGenerationChunk(message=chunk),
            )
        yield ChatGenerationChunk(message=chunk)


def _mock_transport(*, page_status: int = 200) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if "api.tavily.com" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "title": "IP Docs",
                            "url": "https://example.test/ip",
                            "content": "CIDR prefix notation.",
                        }
                    ]
                },
            )
        if request.url.path == "/ip" and page_status != 200:
            return httpx.Response(page_status, text="Payment Required")
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text="<html><head><title>IP Docs</title></head><body><h1>IP</h1><p>CIDR allocates variable-length prefixes.</p></body></html>",
        )

    return httpx.MockTransport(handler)


def test_research_emits_stages_tools_and_transitions_session_status(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    app.state.model_factory = lambda provider, model_id, session_id=None: _StaticChatModel(
        response_text=_valid_pack_response(source_id="REG", url="https://example.test/registered")
    )
    app.state.http_transport = _mock_transport(page_status=402)

    with TestClient(app) as client:
        sid = _seed_cn_research_env(client)
        assert client.post(
            "/api/subjects/cn/sources",
            json={
                "id": "REG",
                "authority_type": "primary_documentation",
                "evidence_quality": "primary",
                "title": "Registered IP Docs",
                "url": "https://example.test/registered",
            },
        ).status_code == 201
        assert client.get(f"/api/sessions/{sid}").json()["status"] == "active"

        # 1. Start research stream; webpage HTTP 402 should have settings_url=None and provider="fetch".
        resp = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": "Research IP Addressing"},
        )
        assert resp.status_code == 200, resp.text
        events = _parse_sse(resp.text)

        stage_events = [data for name, data in events if name == "stage"]
        stage_keys = [s["stage"] for s in stage_events]
        for expected in ("resolve_targets", "gather_sources", "draft_packs", "audit_evidence", "review_and_commit"):
            assert expected in stage_keys

        tool_starts = [data for name, data in events if name == "tool:start"]
        tool_ends = [data for name, data in events if name == "tool:end"]
        assert {t["name"] for t in tool_starts} >= {"search_web", "fetch_url"}
        fetch_end = next(t for t in tool_ends if t["name"] == "fetch_url" and t["status"] == "error")
        assert fetch_end["status"] == "error"
        assert fetch_end["output"]["provider"] == "fetch"
        assert fetch_end["output"]["status_code"] == 402
        assert fetch_end["output"]["settings_url"] is None

        intr = next(data for name, data in events if name == "interrupt")["payload"]
        fetch_err = next(e for e in intr["search_errors"] if e.get("status_code") == 402)
        assert fetch_err["provider"] == "fetch"
        assert fetch_err["settings_url"] is None

        # Interrupted session transitions to 'paused' and persists metadata.stages.
        turns_body = client.get(f"/api/sessions/{sid}/turns").json()
        assert turns_body["session_status"] == "paused"
        assert turns_body["has_pending_interrupt"] is True
        assert turns_body["active_run"] is None
        assert turns_body["stalled_at"] == []
        assistant = turns_body["turns"][-1]
        assert [s["stage"] for s in assistant["metadata"]["stages"]] == [
            "resolve_targets",
            "gather_sources",
            "draft_packs",
            "audit_evidence",
            "review_and_commit",
        ]
        assert client.get(f"/api/sessions/{sid}").json()["status"] == "paused"

        # 2. Approve transitions paused -> active -> closed (with ended_at set).
        resume = client.post(
            "/api/chat/resume",
            json={"session_id": sid, "expected_progress": intr["expected_progress"], "value": {"decision": "approve"}},
        )
        assert resume.status_code == 200, resume.text
        res_events = _parse_sse(resume.text)
        res_stages = [data for name, data in res_events if name == "stage"]
        assert any(s["stage"] == "review_and_commit" and s["status"] == "committing" for s in res_stages)
        assert any(s["stage"] == "review_and_commit" and s["status"] == "done" for s in res_stages)

        sess_after = client.get(f"/api/sessions/{sid}").json()
        assert sess_after["status"] == "closed"
        assert sess_after["ended_at"] is not None
        assert sess_after["closed_at"] is not None


def test_research_reject_also_closes_session(temp_db_paths: dict[str, Path]) -> None:
    app = create_app()
    app.state.model_factory = lambda provider, model_id, session_id=None: _StaticChatModel(
        response_text=_valid_pack_response()
    )
    app.state.http_transport = _mock_transport(page_status=200)

    with TestClient(app) as client:
        sid = _seed_cn_research_env(client)
        r1 = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": "Research IP Addressing"},
        )
        assert r1.status_code == 200
        assert client.get(f"/api/sessions/{sid}").json()["status"] == "paused"
        intr = next(data["payload"] for name, data in _parse_sse(r1.text) if name == "interrupt")

        r2 = client.post(
            "/api/chat/resume",
            json={"session_id": sid, "expected_progress": intr["expected_progress"], "value": {"decision": "reject"}},
        )
        assert r2.status_code == 200
        sess = client.get(f"/api/sessions/{sid}").json()
        assert sess["status"] == "closed"
        assert sess["ended_at"] is not None


@pytest.mark.asyncio
async def test_session_run_detach_reconnect_and_stop(temp_db_paths: dict[str, Path]) -> None:
    started = asyncio.Event()
    release = asyncio.Event()

    app = create_app()
    app.state.model_factory = lambda provider, model_id, session_id=None: _StaticChatModel(
        response_text=_valid_pack_response(),
        started_event=started,
        release_event=release,
    )
    app.state.http_transport = _mock_transport(page_status=200)

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # Seed subject, provider, search, topic, subtopic, session
            assert (await client.post("/api/subjects", json={"id": "cn", "title": "CN"})).status_code == 201
            assert (
                await client.post(
                    "/api/providers",
                    json={
                        "id": "openai",
                        "name": "OpenAI",
                        "kind": "openai",
                        "api_key": "sk-test-1234",
                        "default_model": "gpt-4o-mini",
                        "is_enabled": True,
                    },
                )
            ).status_code == 201
            await client.put(
                "/api/settings/search",
                json={"provider": "tavily", "api_key": "tvly-key", "is_enabled": True},
            )
            await client.post("/api/curriculum/topics", json={"id": "cn.net", "subject_id": "cn", "title": "Net"})
            await client.post(
                "/api/curriculum/subtopics",
                json={"id": "cn.net.ip", "subject_id": "cn", "topic_id": "cn.net", "title": "IP"},
            )
            sid1 = (
                await client.post(
                    "/api/sessions",
                    json={
                        "subject_id": "cn",
                        "mode": "research",
                        "targets": ["cn.net"],
                        "provider_id": "openai",
                        "model_id": "gpt-4o-mini",
                    },
                )
            ).json()["id"]

            # Test 1: Start slow run, disconnect subscriber, verify run stays alive and reconnect replays + finishes.
            registry = app.state.run_registry
            stream_task = asyncio.create_task(
                client.post("/api/chat/stream", json={"session_id": sid1, "message": "Research IP"})
            )
            await asyncio.wait_for(started.wait(), timeout=5.0)

            # Verify active_run reported on /turns and /api/sessions
            turns_live = (await client.get(f"/api/sessions/{sid1}/turns")).json()
            assert turns_live["session_status"] == "active"
            assert turns_live["active_run"] is not None
            assert turns_live["active_run"]["status"] == "running"
            assert turns_live["active_run"]["current_stage"]["stage"] == "draft_packs"

            sessions_list = (await client.get("/api/sessions", params={"subject_id": "cn"})).json()
            s1_entry = next(s for s in sessions_list if s["id"] == sid1)
            assert s1_entry["is_running"] is True
            assert s1_entry["active_stage"] == "Drafting Knowledge Packs"

            # Detach a direct subscriber mid-run; run must continue running.
            active_run = registry.get_active_run(sid1)
            assert active_run is not None
            sub = registry.subscribe(active_run)
            first_replayed = await sub.__anext__()
            assert "event: stage" in first_replayed
            await sub.aclose()
            assert registry.get_active_run(sid1) is not None

            # Reconnect via GET /api/sessions/{sid1}/run/stream and release the model.
            reconnect_frames: list[str] = []

            async def _read_reconnect() -> None:
                async with client.stream("GET", f"/api/sessions/{sid1}/run/stream") as r:
                    assert r.status_code == 200
                    async for chunk in r.aiter_text():
                        reconnect_frames.append(chunk)

            reconnect_task = asyncio.create_task(_read_reconnect())
            await asyncio.sleep(0.05)
            release.set()
            await asyncio.wait_for(reconnect_task, timeout=5.0)
            await asyncio.wait_for(stream_task, timeout=5.0)

            reconnected_events = _parse_sse("".join(reconnect_frames))
            assert any(name == "stage" and data["stage"] == "resolve_targets" for name, data in reconnected_events)
            assert any(name == "interrupt" for name, _ in reconnected_events)
            assert (await client.get(f"/api/sessions/{sid1}")).json()["status"] == "paused"

            # No active run remains -> 404 NO_ACTIVE_RUN
            no_run = await client.get(f"/api/sessions/{sid1}/run/stream")
            assert no_run.status_code == 404
            assert no_run.json()["error"]["code"] == "NO_ACTIVE_RUN"

            # Test 2: Start another slow run and stop it via POST /api/sessions/{id}/stop.
            started.clear()
            release.clear()
            sid2 = (
                await client.post(
                    "/api/sessions",
                    json={
                        "subject_id": "cn",
                        "mode": "research",
                        "targets": ["cn.net"],
                        "provider_id": "openai",
                        "model_id": "gpt-4o-mini",
                    },
                )
            ).json()["id"]
            stream_task2 = asyncio.create_task(
                client.post("/api/chat/stream", json={"session_id": sid2, "message": "Research IP"})
            )
            await asyncio.wait_for(started.wait(), timeout=5.0)

            stop_resp = await client.post(f"/api/sessions/{sid2}/stop")
            assert stop_resp.status_code == 200, stop_resp.text
            stop_body = stop_resp.json()
            assert stop_body["stopped"] is True
            assert stop_body["session_status"] == "active"
            assert stop_body["run_status"] == "cancelled"

            await asyncio.wait_for(stream_task2, timeout=5.0)

            turns_after_stop = (await client.get(f"/api/sessions/{sid2}/turns")).json()
            assert turns_after_stop["session_status"] == "active"
            assert turns_after_stop["active_run"] is None
            assert "draft_packs" in turns_after_stop["stalled_at"]
            last_turn = turns_after_stop["turns"][-1]
            assert last_turn["role"] == "assistant"
            assert "Drafting Knowledge Packs" in last_turn["content"]
            assert last_turn["metadata"]["aborted"] is True
            assert last_turn["metadata"]["stopped_at_stage"] == "draft_packs"
            assert len(last_turn["metadata"]["stages"]) >= 3

            # Keep import used for sanity
            assert format_sse("ping", {"ok": True}).startswith("event: ping")
