"""Provider usage normalization, persistence, API and background attribution tests."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from langchain_core.callbacks import (
    AsyncCallbackHandler,
    AsyncCallbackManagerForLLMRun,
    CallbackManagerForLLMRun,
)
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI
from pydantic import Field

from app.main import create_app
from app.runtime.model_usage import build_session_usage_report, wrap_model_with_usage
from spec5_support import (
    parse_sse,
    seed_active_pack,
    seed_subject_curriculum,
)


class FakeUsageModel(BaseChatModel):
    chunks: list[AIMessageChunk] = Field(default_factory=list)
    usage_metadata_field: dict[str, Any] | None = None
    bound_tools: list[Any] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "fake-usage"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "FakeUsageModel":
        return self.model_copy(update={"bound_tools": list(tools)})

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        merged = self.chunks[0] if self.chunks else AIMessageChunk(content="")
        for chunk in self.chunks[1:]:
            merged = merged + chunk
        message = AIMessage(
            content=merged.content,
            tool_calls=merged.tool_calls,
            usage_metadata=self.usage_metadata_field or (merged.usage_metadata or None),
            response_metadata=merged.response_metadata,
        )
        return ChatResult(generations=[ChatGeneration(message=message)])

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        for chunk in self.chunks:
            yield ChatGenerationChunk(message=chunk)


class _RecordingCallback(AsyncCallbackHandler):
    def __init__(self) -> None:
        self.starts: list[tuple[list[str], dict[str, Any]]] = []
        self.ends = 0

    async def on_chat_model_start(
        self,
        serialized: dict[str, Any],
        messages: list[list[BaseMessage]],
        *,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        del serialized, messages, kwargs
        self.starts.append((list(tags or []), dict(metadata or {})))

    async def on_llm_end(self, response: Any, **kwargs: Any) -> None:
        del response, kwargs
        self.ends += 1


class _StubOpenAIUsageModel(ChatOpenAI):
    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        del messages, stop, run_manager, kwargs
        return ChatResult(
            generations=[
                ChatGeneration(
                    message=AIMessage(
                        content="Tracked answer.",
                        usage_metadata={
                            "input_tokens": 90,
                            "output_tokens": 12,
                            "total_tokens": 102,
                            "input_token_details": {"cache_read": 30},
                        },
                    )
                )
            ]
        )


def _seed_provider_and_session(
    client: TestClient,
    *,
    provider_id: str = "openai",
    provider_kind: str = "openai",
    api_key: str = "sk-test-usage-1234",
    model_id: str = "gpt-4o-mini",
) -> str:
    if client.get("/api/providers/" + provider_id).status_code == 404:
        resp = client.post(
            "/api/providers",
            json={
                "id": provider_id,
                "name": provider_id.title(),
                "kind": provider_kind,
                "api_key": api_key,
                "default_model": model_id,
                "is_enabled": True,
            },
        )
        assert resp.status_code == 201, resp.text
    if client.get("/api/subjects/systems").status_code == 404:
        resp = client.post(
            "/api/subjects",
            json={"id": "systems", "title": "Systems", "description": ""},
        )
        assert resp.status_code == 201, resp.text
    session = client.post(
        "/api/sessions",
        json={
            "subject_id": "systems",
            "mode": "study",
            "provider_id": provider_id,
            "model_id": model_id,
        },
    )
    assert session.status_code == 201, session.text
    return session.json()["id"]


def test_tracked_invocation_supports_real_tool_binding_and_preserves_callbacks_and_config(
    temp_db_paths: dict[str, Path],
) -> None:
    @tool
    def echo_tool(text: str) -> str:
        """Echo text back."""
        return f"echo:{text}"

    workbench_db = temp_db_paths["workbench_db"]
    app = create_app()
    with TestClient(app) as client:
        session_id = _seed_provider_and_session(client)

    model_callback = _RecordingCallback()
    config_callback = _RecordingCallback()
    model = _StubOpenAIUsageModel(
        model="gpt-4o-mini",
        api_key="sk-test-no-network",
        callbacks=[model_callback],
    )
    assert type(model.bind_tools([echo_tool])).__name__ == "_ChatModelBinding"
    tracked = wrap_model_with_usage(
        model,
        db_path=workbench_db,
        provider_id="openai",
        model_id="gpt-4o-mini",
        session_id=session_id,
    )
    invocation_config = {
        "callbacks": [config_callback],
        "tags": ["existing-tag"],
        "metadata": {"existing_key": "existing_value"},
    }

    async def _invoke() -> tuple[AIMessage, AIMessage]:
        messages = [HumanMessage(content="Tracked prompt")]
        plain = await tracked.ainvoke(messages, config=invocation_config)
        bound_runnable = tracked.bind_tools([echo_tool])
        bound = await bound_runnable.ainvoke(messages, config=invocation_config)
        return plain, bound

    plain_response, bound_response = asyncio.run(_invoke())
    assert isinstance(plain_response, AIMessage)
    assert isinstance(bound_response, AIMessage)
    assert plain_response.content == bound_response.content == "Tracked answer."
    assert model.callbacks == [model_callback]
    assert invocation_config["callbacks"] == [config_callback]
    for callback in (model_callback, config_callback):
        assert len(callback.starts) == 2
        assert callback.ends == 2
        assert all("existing-tag" in tags for tags, _ in callback.starts)
        assert all(
            metadata.get("existing_key") == "existing_value"
            for _, metadata in callback.starts
        )

    usage = build_session_usage_report(workbench_db, session_id)
    assert usage is not None
    assert usage["totals"]["call_count"] == 2
    assert usage["totals"]["input_tokens"] == 180
    assert usage["totals"]["output_tokens"] == 24
    assert usage["totals"]["cached_input_tokens"] == 60
    assert [
        (c["provider_id"], c["model_id"], c["role"], c["kind"])
        for c in usage["calls"]
    ] == [
        ("openai", "gpt-4o-mini", "tutor", "foreground"),
        ("openai", "gpt-4o-mini", "tutor", "foreground"),
    ]


def test_stream_persists_normalized_usage_across_tool_rounds_and_exposes_usage_api(
    temp_db_paths: dict[str, Path],
) -> None:
    @tool
    def echo_tool(text: str) -> str:
        """Echo text back."""
        return f"echo:{text}"

    models = [
        FakeUsageModel(
            chunks=[
                AIMessageChunk(
                    content="Checking.",
                    tool_calls=[
                        {
                            "name": "echo_tool",
                            "args": {"text": "tools"},
                            "id": "tc-usage-1",
                            "type": "tool_call",
                        }
                    ],
                    usage_metadata={
                        "input_tokens": 100,
                        "output_tokens": 10,
                        "total_tokens": 110,
                        "input_token_details": {"cache_read": 40},
                    },
                )
            ]
        ),
        # Repeated cumulative snapshots must not be double counted.
        FakeUsageModel(
            chunks=[
                AIMessageChunk(
                    content="Final ",
                    usage_metadata={
                        "input_tokens": 130,
                        "output_tokens": 10,
                        "total_tokens": 140,
                        "input_token_details": {"cache_read": 40},
                    },
                ),
                AIMessageChunk(
                    content="answer.",
                    usage_metadata={
                        "input_tokens": 130,
                        "output_tokens": 20,
                        "total_tokens": 150,
                        "input_token_details": {"cache_read": 40},
                    },
                ),
            ]
        ),
    ]
    calls = {"n": 0}

    def factory(provider: Any, model_id: str, *, session_id: str | None = None):
        model = models[min(calls["n"], len(models) - 1)]
        calls["n"] += 1
        return model

    app = create_app()
    app.state.model_factory = factory
    app.state.chat_tools = [echo_tool]

    with TestClient(app) as client:
        session_id = _seed_provider_and_session(client)
        resp = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Use the tool then answer"},
        )
        assert resp.status_code == 200, resp.text
        events = parse_sse(resp.text)
        final_turn = next(data["turn"] for name, data in events if name == "final")
        usage = final_turn["metadata"]["usage"]
        assert usage["input_tokens"] == 230
        assert usage["output_tokens"] == 30
        assert usage["cached_input_tokens"] == 80
        assert usage["cache_read_percent"] == 34.8
        assert usage["call_count"] == 2
        assert usage["input_complete"] is True
        assert usage["output_complete"] is True
        assert usage["cached_input_complete"] is True
        assert [(c["provider_id"], c["model_id"], c["role"], c["kind"]) for c in usage["calls"]] == [
            ("openai", "gpt-4o-mini", "tutor", "foreground"),
            ("openai", "gpt-4o-mini", "tutor", "foreground"),
        ]

        # Persisted turn metadata reloads the same reported usage.
        reloaded = client.get(f"/api/sessions/{session_id}/turns").json()["turns"][-1]
        assert reloaded["metadata"]["usage"]["input_tokens"] == 230

        usage_resp = client.get(f"/api/sessions/{session_id}/usage")
        assert usage_resp.status_code == 200, usage_resp.text
        body = usage_resp.json()
        assert body["session_id"] == session_id
        assert len(body["calls"]) == 2
        assert body["calls"][0]["role"] == "tutor"
        assert body["calls"][0]["kind"] == "foreground"
        assert len(body["groups"]) == 1
        group = body["groups"][0]
        assert group["provider_id"] == "openai"
        assert group["model_id"] == "gpt-4o-mini"
        assert group["role"] == "tutor"
        assert group["kind"] == "foreground"
        assert group["call_count"] == 2
        assert group["input_tokens"] == 230
        assert group["output_tokens"] == 30
        assert group["cached_input_tokens"] == 80
        assert group["cache_read_percent"] == 34.8
        assert body["by_kind"]["foreground"]["input_tokens"] == 230
        assert body["by_kind"]["background"]["call_count"] == 0
        assert body["totals"]["input_tokens"] == 230


def test_usage_normalizes_adapter_conventions_and_model_switches(
    temp_db_paths: dict[str, Path],
) -> None:
    input_tokens = 0

    def make_factory():
        models_by_call: list[FakeUsageModel] = [
            # OpenAI raw convention with a reported zero cached count.
            FakeUsageModel(
                chunks=[
                    AIMessageChunk(
                        content="Turn one",
                        response_metadata={
                            "token_usage": {
                                "prompt_tokens": 100,
                                "completion_tokens": 20,
                                "total_tokens": 120,
                                "prompt_tokens_details": {"cached_tokens": 0},
                            }
                        },
                    )
                ]
            ),
            # Anthropic raw convention excludes cached tokens from input_tokens.
            FakeUsageModel(
                chunks=[
                    AIMessageChunk(
                        content="Turn two",
                        response_metadata={
                            "usage": {
                                "input_tokens": 100,
                                "output_tokens": 30,
                                "cache_read_input_tokens": 40,
                                "cache_creation_input_tokens": 10,
                            }
                        },
                    )
                ]
            ),
            # Partial usage: no cache details at all, so cache percentage is unavailable.
            FakeUsageModel(
                chunks=[
                    AIMessageChunk(
                        content="Turn three",
                        response_metadata={
                            "token_usage": {
                                "prompt_tokens": 50,
                                "completion_tokens": 10,
                                "total_tokens": 60,
                            }
                        },
                    )
                ]
            ),
        ]
        sequence = iter(models_by_call)

        def factory(provider: Any, model_id: str, *, session_id: str | None = None):
            nonlocal input_tokens
            input_tokens += 1
            return next(sequence)

        return factory

    app = create_app()
    app.state.model_factory = make_factory()
    with TestClient(app) as client:
        session_id = _seed_provider_and_session(client)
        anthropic = client.post(
            "/api/providers",
            json={
                "id": "anthropic",
                "name": "Anthropic",
                "kind": "anthropic",
                "api_key": "sk-ant-test-9999",
                "default_model": "claude-sonnet-4-5",
                "is_enabled": True,
            },
        )
        assert anthropic.status_code == 201, anthropic.text

        # Turn 1: zero cached tokens is reported as 0 and 0%, not absent.
        r1 = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Turn 1"},
        )
        assert r1.status_code == 200, r1.text
        turn1 = next(data["turn"] for name, data in parse_sse(r1.text) if name == "final")
        u1 = turn1["metadata"]["usage"]
        assert (u1["input_tokens"], u1["output_tokens"]) == (100, 20)
        assert u1["cached_input_tokens"] == 0
        assert u1["cache_read_percent"] == 0.0
        assert u1["cached_input_complete"] is True

        # Turn 2: switch provider/model; Anthropic cached counts normalize into input total.
        r2 = client.post(
            "/api/chat/stream",
            json={
                "session_id": session_id,
                "message": "Turn 2",
                "provider_id": "anthropic",
                "model_id": "claude-sonnet-4-5",
            },
        )
        assert r2.status_code == 200, r2.text
        turn2 = next(data["turn"] for name, data in parse_sse(r2.text) if name == "final")
        u2 = turn2["metadata"]["usage"]
        assert (u2["input_tokens"], u2["output_tokens"]) == (150, 30)
        assert u2["cached_input_tokens"] == 40
        assert u2["cache_read_percent"] == 26.7
        assert u2["calls"][0]["provider_id"] == "anthropic"
        assert u2["calls"][0]["model_id"] == "claude-sonnet-4-5"
        assert turn2["provider_id"] == "anthropic"
        assert turn2["model_id"] == "claude-sonnet-4-5"

        # Turn 3: missing cache detail is absent, never fabricated as zero.
        r3 = client.post(
            "/api/chat/stream",
            json={
                "session_id": session_id,
                "message": "Turn 3",
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        )
        assert r3.status_code == 200, r3.text
        turn3 = next(data["turn"] for name, data in parse_sse(r3.text) if name == "final")
        u3 = turn3["metadata"]["usage"]
        assert (u3["input_tokens"], u3["output_tokens"]) == (50, 10)
        assert u3["cached_input_tokens"] is None
        assert u3["cache_read_percent"] is None
        assert u3["cached_input_complete"] is False

        usage = client.get(f"/api/sessions/{session_id}/usage").json()
        groups = {
            (g["provider_id"], g["model_id"], g["role"], g["kind"]): g
            for g in usage["groups"]
        }
        assert ("openai", "gpt-4o-mini", "tutor", "foreground") in groups
        assert ("anthropic", "claude-sonnet-4-5", "tutor", "foreground") in groups
        openai_group = groups[("openai", "gpt-4o-mini", "tutor", "foreground")]
        assert openai_group["call_count"] == 2
        assert openai_group["input_tokens"] == 150
        assert openai_group["output_tokens"] == 30
        # Only one of two calls reported cached tokens, so aggregate cache % stays unavailable.
        assert openai_group["cached_input_tokens"] == 0
        assert openai_group["cached_input_complete"] is False
        assert openai_group["cache_read_percent"] is None
        anthropic_group = groups[("anthropic", "claude-sonnet-4-5", "tutor", "foreground")]
        assert anthropic_group["input_tokens"] == 150
        assert anthropic_group["cache_read_percent"] == 26.7


def test_background_auxiliary_usage_is_separate_from_tutor_reply(
    temp_db_paths: dict[str, Path],
) -> None:
    learn = FakeUsageModel(
        chunks=[
            AIMessageChunk(
                content="MVCC keeps row versions with transaction IDs.",
                usage_metadata={
                    "input_tokens": 100,
                    "output_tokens": 20,
                    "total_tokens": 120,
                    "input_token_details": {"cache_read": 30},
                },
            )
        ]
    )
    verifier = FakeUsageModel(
        chunks=[
            AIMessageChunk(
                content='{"status": "verified", "note": "Matches pack.", "claim_id": "c1", "source_ids": ["src-pg-docs"]}',
                usage_metadata={
                    "input_tokens": 80,
                    "output_tokens": 5,
                    "total_tokens": 85,
                    "input_token_details": {"cache_read": 0},
                },
            )
        ]
    )

    def factory(provider: Any, model_id: str, *, session_id: str | None = None):
        if session_id and str(session_id).endswith(":verification"):
            return verifier
        return learn

    app = create_app()
    app.state.model_factory = factory
    with TestClient(app) as client:
        seed_subject_curriculum(client)
        seed_active_pack(temp_db_paths["workbench_db"])
        assert (
            client.get("/api/providers/openai").status_code == 404
            and client.post(
                "/api/providers",
                json={
                    "id": "openai",
                    "name": "OpenAI",
                    "kind": "openai",
                    "api_key": "sk-test-usage-1234",
                    "default_model": "gpt-4o-mini",
                    "is_enabled": True,
                },
            ).status_code
            == 201
        )
        session = client.post(
            "/api/sessions",
            json={
                "subject_id": "db",
                "mode": "learn",
                "targets": ["db.mvcc"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        )
        assert session.status_code == 201, session.text
        session_id = session.json()["id"]

        resp = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Teach me MVCC"},
        )
        assert resp.status_code == 200, resp.text
        events = parse_sse(resp.text)
        final_turn = next(data["turn"] for name, data in events if name == "final")
        tutor_usage = final_turn["metadata"]["usage"]
        # Background verifier call is not folded into the latest tutor reply footer usage.
        assert tutor_usage["input_tokens"] == 100
        assert tutor_usage["output_tokens"] == 20
        assert tutor_usage["cached_input_tokens"] == 30
        assert len(tutor_usage["calls"]) == 1
        assert tutor_usage["calls"][0]["role"] == "tutor"

        assert any(name == "verification" for name, _ in events)
        usage = client.get(f"/api/sessions/{session_id}/usage").json()
        groups = {
            (g["role"], g["kind"]): g
            for g in usage["groups"]
        }
        assert groups[("tutor", "foreground")]["input_tokens"] == 100
        assert groups[("verifier", "background")]["input_tokens"] == 80
        assert groups[("verifier", "background")]["cached_input_tokens"] == 0
        assert usage["by_kind"]["foreground"]["input_tokens"] == 100
        assert usage["by_kind"]["background"]["input_tokens"] == 80
        assert usage["totals"]["input_tokens"] == 180


def test_partial_streamed_usage_chunks_combine_without_double_counting(
    temp_db_paths: dict[str, Path],
) -> None:
    model = FakeUsageModel(
        chunks=[
            AIMessageChunk(
                content="Part one ",
                response_metadata={
                    "token_usage": {
                        "prompt_tokens": 120,
                        "prompt_tokens_details": {"cached_tokens": 30},
                    }
                },
            ),
            AIMessageChunk(
                content="part two.",
                response_metadata={
                    "token_usage": {
                        "completion_tokens": 15,
                        "total_tokens": 135,
                    }
                },
            ),
        ]
    )
    app = create_app()
    app.state.model_factory = lambda provider, model_id, *, session_id=None: model
    with TestClient(app) as client:
        session_id = _seed_provider_and_session(client)
        resp = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Partial usage please"},
        )
        assert resp.status_code == 200, resp.text
        final_turn = next(data["turn"] for name, data in parse_sse(resp.text) if name == "final")
        usage = final_turn["metadata"]["usage"]
        assert usage["input_tokens"] == 120
        assert usage["output_tokens"] == 15
        assert usage["cached_input_tokens"] == 30
        assert usage["cache_read_percent"] == 25.0
        assert usage["total_tokens"] == 135
