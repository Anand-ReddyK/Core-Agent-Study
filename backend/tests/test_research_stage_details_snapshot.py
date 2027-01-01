"""Regression: active Run snapshots used on reconnect preserve Research stage details."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from pydantic import Field

from app.main import create_app
from test_stream_reconnect import _serve


class _BlockingResearchModel(BaseChatModel):
    started: Any = None
    release: Any = None
    model_config = {"arbitrary_types_allowed": True}

    @property
    def _llm_type(self) -> str:
        return "blocking-research-regression"

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="{}"))])

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        if self.started is not None:
            self.started.set()
        if self.release is not None:
            await self.release.wait()
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="{}"))])

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        result = await self._agenerate(messages, stop=stop, run_manager=run_manager, **kwargs)
        yield ChatGenerationChunk(message=AIMessageChunk(content=str(result.generations[0].message.content)))


def _transport() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if "api.tavily.com" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "title": "IP Docs",
                            "url": "https://example.test/ok",
                            "content": "CIDR prefix notation.",
                        },
                        {
                            "title": "Payment Required Docs",
                            "url": "https://example.test/payment",
                            "content": "CIDR prefix notation.",
                        },
                    ]
                },
            )
        if request.url.path == "/payment":
            return httpx.Response(402, text="Payment Required")
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=(
                "<html><head><title>IP Docs</title></head><body>"
                "<h1>IP</h1><p>CIDR allocates variable-length prefixes.</p>"
                "</body></html>"
            ),
        )

    return httpx.MockTransport(handler)


async def _seed(client: httpx.AsyncClient) -> str:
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
    assert (
        await client.put(
            "/api/settings/search",
            json={
                "provider": "tavily",
                "api_key": "tvly-key",
                "is_enabled": True,
                "fallback_enabled": False,
            },
        )
    ).status_code == 200
    assert (
        await client.post("/api/curriculum/topics", json={"id": "cn.net", "subject_id": "cn", "title": "Net"})
    ).status_code == 201
    assert (
        await client.post(
            "/api/curriculum/subtopics",
            json={"id": "cn.net.ip", "subject_id": "cn", "topic_id": "cn.net", "title": "IP"},
        )
    ).status_code == 201
    assert (
        await client.post(
            "/api/curriculum/subtopics",
            json={
                "id": "cn.net.tcp",
                "subject_id": "cn",
                "topic_id": "cn.net",
                "title": "TCP",
                "order_index": 1,
            },
        )
    ).status_code == 201
    response = await client.post(
        "/api/sessions",
        json={
            "subject_id": "cn",
            "mode": "research",
            "targets": ["cn.net"],
            "provider_id": "openai",
            "model_id": "gpt-4o-mini",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


@pytest.mark.asyncio
async def test_active_run_snapshot_preserves_research_stage_details_for_reconnect(
    temp_db_paths: dict[str, Path],
) -> None:
    started, release = asyncio.Event(), asyncio.Event()

    app = create_app()
    app.state.model_factory = lambda provider, model_id, session_id=None: _BlockingResearchModel(
        started=started,
        release=release,
    )
    app.state.http_transport = _transport()

    async with _serve(app) as client:
        session_id = await _seed(client)
        run_task = asyncio.create_task(
            client.post("/api/chat/stream", json={"session_id": session_id, "message": "Research IP"})
        )
        try:
            await asyncio.wait_for(started.wait(), timeout=5.0)
            await asyncio.sleep(0.05)

            snapshot = (await client.get(f"/api/sessions/{session_id}/turns")).json()
            active_run = snapshot["active_run"]
            assert active_run is not None
            assert active_run["status"] == "running"
            assert active_run["current_stage"]["stage"] == "draft_packs"

            gather = next(stage for stage in active_run["stages"] if stage["stage"] == "gather_sources")
            assert gather["status"] == "done"
            details = gather.get("details")
            assert details is not None, "active_run snapshot dropped gather_sources details"
            assert any(
                error.get("provider") == "fetch" and error.get("status_code") == 402
                for error in details["search_errors"]
            ), details["search_errors"]
            assert details["evidence_coverage"]["passages_by_target"].get("cn.net.ip")

            # Reconnecting UI seeds its live stages from this snapshot before tailing the stream.
            release.set()
            run_response = await asyncio.wait_for(run_task, timeout=5.0)
            assert run_response.status_code == 200
        finally:
            release.set()
            if not run_task.done():
                run_task.cancel()
            try:
                await run_task
            except (asyncio.CancelledError, httpx.HTTPError):
                pass
