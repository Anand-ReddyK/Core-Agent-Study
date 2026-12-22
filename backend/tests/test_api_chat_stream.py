import asyncio
import json
import sqlite3
from collections.abc import AsyncIterator
from contextlib import closing
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.tools import tool
from langgraph.types import interrupt
from pydantic import Field

from app.checkpointer import open_checkpointer
from app.db import init_db
from app.main import create_app
from app.runtime.chat_graph import build_chat_graph
from app.runtime.streaming import (
    ThinkTagSanitizer,
    extract_chunk_deltas,
    format_sse,
    stream_graph_events,
)


def parse_sse(raw: str) -> list[tuple[str, dict[str, Any]]]:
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


class FakeStreamingChatModel(BaseChatModel):
    """Fake BaseChatModel yielding deterministic chunks with optional reasoning and tools."""

    chunks: list[AIMessageChunk] = Field(default_factory=list)
    recorded_messages: list[list[BaseMessage]] = Field(default_factory=list)
    bound_tools: list[Any] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "fake-streaming"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "FakeStreamingChatModel":
        return self.model_copy(update={"bound_tools": list(tools)})

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.recorded_messages.append(list(messages))
        merged = self.chunks[0] if self.chunks else AIMessageChunk(content="")
        for chunk in self.chunks[1:]:
            merged = merged + chunk
        return ChatResult(
            generations=[
                ChatGeneration(
                    message=AIMessage(
                        content=merged.content,
                        additional_kwargs=merged.additional_kwargs,
                        tool_calls=merged.tool_calls,
                    )
                )
            ]
        )

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        self.recorded_messages.append(list(messages))
        for chunk in self.chunks:
            if run_manager:
                text = chunk.content if isinstance(chunk.content, str) else ""
                await run_manager.on_llm_new_token(
                    text,
                    chunk=ChatGenerationChunk(message=chunk),
                )
            yield ChatGenerationChunk(message=chunk)


def _seed_subject_provider_and_session(
    client: TestClient,
    *,
    provider_id: str = "openai",
    provider_kind: str = "openai",
    api_key: str | None = "sk-test-secret-1234",
    model_id: str = "gpt-4o-mini",
    base_url: str | None = None,
) -> str:
    if client.get("/api/subjects/systems").status_code == 404:
        resp = client.post(
            "/api/subjects",
            json={"id": "systems", "title": "Systems", "description": ""},
        )
        assert resp.status_code == 201, resp.text
    if client.get(f"/api/providers/{provider_id}").status_code == 404:
        payload: dict[str, Any] = {
            "id": provider_id,
            "name": provider_id.title(),
            "kind": provider_kind,
            "default_model": model_id,
            "is_enabled": True,
        }
        if base_url is not None:
            payload["base_url"] = base_url
        if api_key is not None:
            payload["api_key"] = api_key
        resp = client.post("/api/providers", json=payload)
        assert resp.status_code == 201, resp.text
    sess = client.post(
        "/api/sessions",
        json={
            "subject_id": "systems",
            "mode": "study",
            "provider_id": provider_id,
            "model_id": model_id,
        },
    )
    assert sess.status_code == 201, sess.text
    return sess.json()["id"]


def test_format_sse_emits_event_and_utf8_json_frame() -> None:
    frame = format_sse("token", {"text": "café → ok", "turn_id": "turn-1"})
    assert frame.startswith("event: token\n")
    assert frame.endswith("\n\n")
    lines = frame.strip().splitlines()
    assert lines[0] == "event: token"
    assert lines[1].startswith("data: ")
    assert json.loads(lines[1][len("data: ") :]) == {"text": "café → ok", "turn_id": "turn-1"}
    assert "café → ok" in lines[1]


def test_extract_chunk_deltas_handles_string_blocks_and_reasoning_kwargs() -> None:
    # Plain string content
    assert extract_chunk_deltas(AIMessageChunk(content="hello")) == ("hello", "")

    # Gemini / Anthropic list-of-blocks content
    block_chunk = AIMessageChunk(
        content=[
            {"type": "thinking", "thinking": "step 1"},
            {"type": "reasoning", "reasoning": " step 2"},
            {"type": "reasoning_content", "text": " step 3"},
            "Answer: ",
            {"type": "text", "text": "42"},
        ]
    )
    assert extract_chunk_deltas(block_chunk) == ("Answer: 42", "step 1 step 2 step 3")

    # OpenAI / Groq / OpenCode Zen reasoning_content in additional_kwargs
    kw_chunk = AIMessageChunk(
        content="ok",
        additional_kwargs={"reasoning_content": "plan"},
        response_metadata={"reasoning_content": "plan"},
    )
    assert extract_chunk_deltas(kw_chunk) == ("ok", "plan")

    # reasoning in additional_kwargs without reasoning_content
    kw_reasoning = AIMessageChunk(
        content="",
        additional_kwargs={"reasoning": "checking"},
    )
    assert extract_chunk_deltas(kw_reasoning) == ("", "checking")

    # Fallback to response_metadata when additional_kwargs is empty
    meta_chunk = AIMessageChunk(
        content="done",
        response_metadata={"reasoning_content": "from meta"},
    )
    assert extract_chunk_deltas(meta_chunk) == ("done", "from meta")


def test_think_tag_sanitizer_splits_tags_across_chunk_boundaries() -> None:
    sanitizer = ThinkTagSanitizer()
    chunks = ["Before ", "<th", "ink>hidden ", "reason", "</th", "ink> After ", "a < b"]
    text_out: list[str] = []
    think_out: list[str] = []
    for part in chunks:
        t, r = sanitizer.feed(part)
        text_out.append(t)
        think_out.append(r)
    t_tail, r_tail = sanitizer.flush()
    text_out.append(t_tail)
    think_out.append(r_tail)

    assert "".join(text_out) == "Before  After a < b"
    assert "".join(think_out) == "hidden reason"


def test_think_tag_sanitizer_flushes_incomplete_tag_and_double_angle_brackets() -> None:
    s1 = ThinkTagSanitizer()
    assert s1.feed("x <<th") == ("x <", "")
    assert s1.feed("ink>mid") == ("", "mid")
    assert s1.flush() == ("", "")

    s2 = ThinkTagSanitizer()
    assert s2.feed("end <th") == ("end ", "")
    assert s2.flush() == ("<th", "")

    s3 = ThinkTagSanitizer()
    assert s3.feed("<think>tail </th") == ("", "tail ")
    assert s3.flush() == ("", "</th")


def test_chat_stream_emits_ordered_sse_and_persists_turns(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    fake_model = FakeStreamingChatModel(
        chunks=[
            AIMessageChunk(content="", additional_kwargs={"reasoning_content": "Recall paging."}),
            AIMessageChunk(content="<th"),
            AIMessageChunk(content="ink>Check TLB</th"),
            AIMessageChunk(content="ink>Virtual "),
            AIMessageChunk(content="memory"),
        ]
    )
    app.state.model_factory = lambda provider, model_id, *, session_id: fake_model

    with TestClient(app) as client:
        session_id = _seed_subject_provider_and_session(client)

        resp = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Explain paging"},
        )
        assert resp.status_code == 200, resp.text
        assert resp.headers["content-type"].startswith("text/event-stream")
        assert resp.headers.get("cache-control") == "no-cache"
        assert resp.headers.get("x-accel-buffering") == "no"

        events = parse_sse(resp.text)
        names = [name for name, _ in events]
        assert names[-2:] == ["final", "done"]
        assert "thinking" in names
        assert "token" in names
        assert names.index("thinking") < names.index("token") < names.index("final")

        thinking_text = "".join(data["text"] for name, data in events if name == "thinking")
        token_text = "".join(data["text"] for name, data in events if name == "token")
        assert thinking_text == "Recall paging.Check TLB"
        assert token_text == "Virtual memory"

        final_data = next(data for name, data in events if name == "final")
        done_data = next(data for name, data in events if name == "done")
        assert final_data["provider_id"] == "openai"
        assert final_data["model_id"] == "gpt-4o-mini"
        assert final_data["turn"]["role"] == "assistant"
        assert final_data["turn"]["content"] == "Virtual memory"
        assert final_data["turn"]["thinking"] == "Recall paging.Check TLB"
        assert isinstance(done_data.get("duration_ms"), int)
        assert done_data["duration_ms"] >= 0
        assert {k: v for k, v in done_data.items() if k != "duration_ms"} == {
            "session_id": session_id,
            "thread_id": session_id,
            "interrupted": False,
            "aborted": False,
        }

        turns_resp = client.get(f"/api/sessions/{session_id}/turns")
        assert turns_resp.status_code == 200, turns_resp.text
        turns_body = turns_resp.json()
        assert turns_body["session_id"] == session_id
        assert turns_body["thread_id"] == session_id
        assert turns_body["has_pending_interrupt"] is False
        assert turns_body["pending_interrupt"] is None
        assert len(turns_body["turns"]) == 2
        user_turn, assistant_turn = turns_body["turns"]
        assert user_turn["role"] == "user"
        assert user_turn["position"] == 0
        assert user_turn["content"] == "Explain paging"
        assert assistant_turn["role"] == "assistant"
        assert assistant_turn["position"] == 1
        assert assistant_turn["content"] == "Virtual memory"
        assert assistant_turn["thinking"] == "Recall paging.Check TLB"
        assert assistant_turn["provider_id"] == "openai"
        assert assistant_turn["model_id"] == "gpt-4o-mini"

        # PATCH session updates provider_id and model_id, including explicit null to clear.
        patched = client.patch(
            f"/api/sessions/{session_id}",
            json={"provider_id": "anthropic", "model_id": "claude-sonnet-4-5"},
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["provider_id"] == "anthropic"
        assert patched.json()["model_id"] == "claude-sonnet-4-5"

        cleared = client.patch(
            f"/api/sessions/{session_id}",
            json={"model_id": None},
        )
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["provider_id"] == "anthropic"
        assert cleared.json()["model_id"] is None


def test_chat_stream_tool_calls_and_inline_artifact(
    temp_db_paths: dict[str, Path],
) -> None:
    @tool
    def build_diagram(topic: str) -> dict[str, Any]:
        """Return a visual diagram artifact."""
        return {
            "__artifact__": True,
            "artifact_id": "art-tlb-1",
            "title": f"Diagram: {topic}",
            "kind": "html",
            "content": "<div>TLB diagram</div>",
        }

    call_count = 0

    def model_factory(provider: Any, model_id: str, *, session_id: str) -> BaseChatModel:
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return FakeStreamingChatModel(
                chunks=[
                    AIMessageChunk(
                        content="",
                        tool_calls=[
                            {
                                "name": "build_diagram",
                                "args": {"topic": "TLB"},
                                "id": "tc-1",
                                "type": "tool_call",
                            }
                        ],
                    )
                ]
            )
        return FakeStreamingChatModel(chunks=[AIMessageChunk(content="Rendered the TLB diagram.")])

    app = create_app()
    app.state.model_factory = model_factory
    app.state.chat_tools = [build_diagram]

    with TestClient(app) as client:
        session_id = _seed_subject_provider_and_session(client)
        resp = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Draw a TLB diagram"},
        )
        assert resp.status_code == 200, resp.text
        events = parse_sse(resp.text)
        names = [name for name, _ in events]
        assert "tool:start" in names
        assert "tool:end" in names
        assert "artifact" in names
        assert names.index("tool:start") < names.index("tool:end") < names.index("artifact") < names.index("final")

        tool_end = next(data for name, data in events if name == "tool:end")
        assert tool_end["name"] == "build_diagram"
        assert tool_end["status"] == "ok"

        artifact = next(data for name, data in events if name == "artifact")
        assert artifact["artifact_id"] == "art-tlb-1"
        assert artifact["title"] == "Diagram: TLB"
        assert artifact["kind"] == "html"
        assert artifact["content"] == "<div>TLB diagram</div>"

        turns = client.get(f"/api/sessions/{session_id}/turns").json()["turns"]
        assert len(turns) == 2
        assistant = turns[1]
        assert assistant["content"] == "Rendered the TLB diagram."
        assert len(assistant["tool_calls"]) == 1
        assert assistant["tool_calls"][0]["name"] == "build_diagram"
        assert assistant["tool_calls"][0]["status"] == "ok"
        assert assistant["metadata"]["artifacts"][0]["artifact_id"] == "art-tlb-1"


def test_mid_session_provider_switch_preserves_history_across_restart(
    temp_db_paths: dict[str, Path],
) -> None:
    calls: list[tuple[str, str, str, list[tuple[str, str]]]] = []

    def make_factory(reply_prefix: str):
        def factory(provider: Any, model_id: str, *, session_id: str) -> BaseChatModel:
            def _capture(msgs: list[BaseMessage]) -> list[tuple[str, str]]:
                return [(m.type, str(m.content)) for m in msgs]

            class RecordingFakeModel(FakeStreamingChatModel):
                async def _astream(
                    self,
                    messages: list[BaseMessage],
                    stop: list[str] | None = None,
                    run_manager: AsyncCallbackManagerForLLMRun | None = None,
                    **kwargs: Any,
                ) -> AsyncIterator[ChatGenerationChunk]:
                    calls.append((provider.id, model_id, session_id, _capture(messages)))
                    async for chunk in super()._astream(messages, stop, run_manager, **kwargs):
                        yield chunk

            return RecordingFakeModel(
                chunks=[AIMessageChunk(content=f"{reply_prefix}:{provider.id}/{model_id}")]
            )

        return factory

    # Run 1: initial turn on openai / gpt-4o-mini
    app1 = create_app()
    app1.state.model_factory = make_factory("r1")
    with TestClient(app1) as client1:
        session_id = _seed_subject_provider_and_session(
            client1, provider_id="openai", provider_kind="openai", model_id="gpt-4o-mini"
        )
        # Also create anthropic provider for the switch
        ant = client1.post(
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
        assert ant.status_code == 201, ant.text

        r1 = client1.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Remember codeword ALPHA"},
        )
        assert r1.status_code == 200, r1.text
        assert parse_sse(r1.text)[-1][0] == "done"

    # Run 2: brand new FastAPI app instance on the same SQLite + checkpoint DBs, switching provider
    app2 = create_app()
    app2.state.model_factory = make_factory("r2")
    with TestClient(app2) as client2:
        r2 = client2.post(
            "/api/chat/stream",
            json={
                "session_id": session_id,
                "message": "What was the codeword?",
                "provider_id": "anthropic",
            },
        )
        assert r2.status_code == 200, r2.text
        events2 = parse_sse(r2.text)
        final2 = next(data for name, data in events2 if name == "final")
        # Omitting model_id on provider switch selects the new provider's default_model.
        assert final2["provider_id"] == "anthropic"
        assert final2["model_id"] == "claude-sonnet-4-5"
        assert final2["turn"]["content"] == "r2:anthropic/claude-sonnet-4-5"

        sess = client2.get(f"/api/sessions/{session_id}").json()
        assert sess["provider_id"] == "anthropic"
        assert sess["model_id"] == "claude-sonnet-4-5"

        turns = client2.get(f"/api/sessions/{session_id}/turns").json()["turns"]
        assert [(t["role"], t["position"], t["provider_id"], t["model_id"]) for t in turns] == [
            ("user", 0, "openai", "gpt-4o-mini"),
            ("assistant", 1, "openai", "gpt-4o-mini"),
            ("user", 2, "anthropic", "claude-sonnet-4-5"),
            ("assistant", 3, "anthropic", "claude-sonnet-4-5"),
        ]

    # Verify LangGraph restored full checkpointed conversation history for the switched model
    assert len(calls) == 2
    assert calls[0][:3] == ("openai", "gpt-4o-mini", session_id)
    assert calls[1][:3] == ("anthropic", "claude-sonnet-4-5", session_id)
    second_call_history = calls[1][3]
    assert second_call_history == [
        ("human", "Remember codeword ALPHA"),
        ("ai", "r1:openai/gpt-4o-mini"),
        ("human", "What was the codeword?"),
    ]


def test_chat_interrupt_and_resume_lifecycle(
    temp_db_paths: dict[str, Path],
) -> None:
    @tool
    def confirm_step(question: str) -> str:
        """Pause for learner confirmation."""
        answer = interrupt({"question": question, "options": ["yes", "no"]})
        return f"learner_answered:{answer}"

    step = 0

    def model_factory(provider: Any, model_id: str, *, session_id: str) -> BaseChatModel:
        nonlocal step
        step += 1
        if step == 1:
            return FakeStreamingChatModel(
                chunks=[
                    AIMessageChunk(
                        content="",
                        tool_calls=[
                            {
                                "name": "confirm_step",
                                "args": {"question": "Ready to quiz?"},
                                "id": "tc-int-1",
                                "type": "tool_call",
                            }
                        ],
                    )
                ]
            )
        return FakeStreamingChatModel(chunks=[AIMessageChunk(content="Great, starting quiz!")])

    app = create_app()
    app.state.model_factory = model_factory
    app.state.chat_tools = [confirm_step]

    with TestClient(app) as client:
        session_id = _seed_subject_provider_and_session(client)

        first = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Quiz me"},
        )
        assert first.status_code == 200, first.text
        first_events = parse_sse(first.text)
        names1 = [name for name, _ in first_events]
        assert "interrupt" in names1
        assert names1[-1] == "done"

        intr_data = next(data for name, data in first_events if name == "interrupt")
        done1 = next(data for name, data in first_events if name == "done")
        assert intr_data["payload"] == {"question": "Ready to quiz?", "options": ["yes", "no"]}
        assert intr_data["thread_id"] == session_id
        assert done1["interrupted"] is True

        state = client.get(f"/api/sessions/{session_id}/turns").json()
        assert state["has_pending_interrupt"] is True
        assert state["pending_interrupt"]["payload"] == {
            "question": "Ready to quiz?",
            "options": ["yes", "no"],
        }
        turns_before = len(state["turns"])

        # Sending a new message while an interrupt is pending must return 409 without appending a turn.
        blocked = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Ignore interrupt"},
        )
        assert blocked.status_code == 409
        assert blocked.json()["error"]["code"] == "PENDING_INTERRUPT"
        assert len(client.get(f"/api/sessions/{session_id}/turns").json()["turns"]) == turns_before

        resumed = client.post(
            "/api/chat/resume",
            json={"session_id": session_id, "value": "yes"},
        )
        assert resumed.status_code == 200, resumed.text
        resumed_events = parse_sse(resumed.text)
        assert [name for name, _ in resumed_events][-2:] == ["final", "done"]
        final_turn = next(data["turn"] for name, data in resumed_events if name == "final")
        assert final_turn["content"] == "Great, starting quiz!"
        assert next(data for name, data in resumed_events if name == "done")["interrupted"] is False

        after = client.get(f"/api/sessions/{session_id}/turns").json()
        assert after["has_pending_interrupt"] is False
        assert after["pending_interrupt"] is None
        assert after["turns"][-1]["content"] == "Great, starting quiz!"

        # Second resume when no interrupt is pending returns 409 NO_PENDING_INTERRUPT
        second_resume = client.post(
            "/api/chat/resume",
            json={"session_id": session_id, "value": "again"},
        )
        assert second_resume.status_code == 409
        assert second_resume.json()["error"]["code"] == "NO_PENDING_INTERRUPT"


@pytest.mark.asyncio
async def test_stream_abort_cancelled_error_persists_clean_partial_turn(
    temp_db_paths: dict[str, Path],
) -> None:
    workbench_db = temp_db_paths["workbench_db"]
    checkpoints_db = temp_db_paths["checkpoints_db"]
    init_db(workbench_db)

    with closing(sqlite3.connect(workbench_db)) as con:
        with con:
            con.execute(
                "INSERT INTO subjects (id, title, created_at, updated_at) VALUES ('s1', 'S1', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
            )
            con.execute(
                """
                INSERT INTO sessions (id, subject_id, mode, status, provider_id, model_id, thread_id, started_at, created_at, updated_at)
                VALUES ('sess-abort', 's1', 'learn', 'active', 'openai', 'gpt-4o-mini', 'sess-abort', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')
                """
            )

    class SlowModel(BaseChatModel):
        @property
        def _llm_type(self) -> str:
            return "slow"

        def _generate(self, messages: list[BaseMessage], **kwargs: Any) -> ChatResult:
            raise NotImplementedError

        async def _astream(
            self,
            messages: list[BaseMessage],
            stop: list[str] | None = None,
            run_manager: AsyncCallbackManagerForLLMRun | None = None,
            **kwargs: Any,
        ) -> AsyncIterator[ChatGenerationChunk]:
            first = AIMessageChunk(content="Partial answer ")
            if run_manager:
                await run_manager.on_llm_new_token("Partial answer ", chunk=ChatGenerationChunk(message=first))
            yield ChatGenerationChunk(message=first)
            await asyncio.sleep(30)

    emitted: list[str] = []
    async with open_checkpointer(checkpoints_db) as saver:
        graph = build_chat_graph(
            saver,
            model_resolver=lambda p, m, s: SlowModel(),
            tools=[],
        )

        # Case 1: asyncio.CancelledError while stream_graph_events is awaiting SlowModel
        async def consume_until_cancelled() -> None:
            async for frame in stream_graph_events(
                graph,
                {"messages": [HumanMessage(content="Go")], "provider_id": "openai", "model_id": "gpt-4o-mini", "session_id": "sess-abort"},
                {"configurable": {"thread_id": "sess-abort"}},
                db_path=workbench_db,
                session_id="sess-abort",
                thread_id="sess-abort",
                provider_id="openai",
                model_id="gpt-4o-mini",
            ):
                emitted.append(frame)

        task = asyncio.create_task(consume_until_cancelled())
        for _ in range(50):
            if any(f.startswith("event: token") for f in emitted):
                break
            await asyncio.sleep(0.01)
        assert any(f.startswith("event: token") for f in emitted)
        await asyncio.sleep(0.02)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        # Case 2: GeneratorExit via aclose() when HTTP client disconnects between frames
        gen = stream_graph_events(
            graph,
            {"messages": [HumanMessage(content="Go again")], "provider_id": "openai", "model_id": "gpt-4o-mini", "session_id": "sess-abort"},
            {"configurable": {"thread_id": "sess-abort-close"}},
            db_path=workbench_db,
            session_id="sess-abort",
            thread_id="sess-abort-close",
            provider_id="openai",
            model_id="gpt-4o-mini",
        )
        first_frame = await gen.__anext__()
        assert first_frame.startswith("event: token")
        await gen.aclose()

    with closing(sqlite3.connect(workbench_db)) as con:
        con.row_factory = sqlite3.Row
        rows = con.execute("SELECT * FROM session_turns WHERE session_id = 'sess-abort' ORDER BY position").fetchall()
    assert len(rows) == 2
    assert [int(r["position"]) for r in rows] == [0, 1]
    for row in rows:
        assert row["role"] == "assistant"
        assert row["content"] == "Partial answer "
        assert json.loads(row["tool_calls_json"]) == []
        meta = json.loads(row["metadata_json"])
        assert meta["aborted"] is True
        assert isinstance(meta.get("duration_ms"), int)
        assert meta["duration_ms"] >= 0


def test_chat_validation_and_runtime_errors_never_leak_secrets(
    temp_db_paths: dict[str, Path],
) -> None:
    secret_key = "sk-super-secret-leak-check-9999"

    class FailingModel(BaseChatModel):
        err: Exception

        model_config = {"arbitrary_types_allowed": True}

        @property
        def _llm_type(self) -> str:
            return "failing"

        def _generate(self, messages: list[BaseMessage], **kwargs: Any) -> ChatResult:
            raise self.err

        async def _astream(
            self,
            messages: list[BaseMessage],
            stop: list[str] | None = None,
            run_manager: AsyncCallbackManagerForLLMRun | None = None,
            **kwargs: Any,
        ) -> AsyncIterator[ChatGenerationChunk]:
            raise self.err
            yield  # pragma: no cover

    class FakeHttpErr(Exception):
        def __init__(self, status_code: int, message: str) -> None:
            super().__init__(message)
            self.status_code = status_code

    active_error: list[Exception] = []
    app = create_app()
    app.state.model_factory = lambda provider, model_id, *, session_id: FailingModel(err=active_error[0])

    with TestClient(app) as client:
        # Missing session
        r = client.post("/api/chat/stream", json={"session_id": "nope", "message": "hi"})
        assert r.status_code == 404
        assert r.json()["error"]["code"] == "SESSION_NOT_FOUND"

        session_id = _seed_subject_provider_and_session(client, api_key=secret_key)

        # Disabled provider
        client.patch("/api/providers/openai", json={"is_enabled": False})
        r = client.post("/api/chat/stream", json={"session_id": session_id, "message": "hi"})
        assert r.status_code == 400
        assert r.json()["error"]["code"] == "PROVIDER_DISABLED"
        client.patch("/api/providers/openai", json={"is_enabled": True})

        # Missing provider
        r = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "hi", "provider_id": "ghost"},
        )
        assert r.status_code == 400
        assert r.json()["error"]["code"] == "PROVIDER_NOT_FOUND"

        # Runtime errors mapped cleanly without leaking api_key
        for err, expected_code in [
            (FakeHttpErr(401, f"bad key {secret_key}"), "INVALID_API_KEY"),
            (FakeHttpErr(429, "rate limit exceeded"), "RATE_LIMITED"),
            (httpx.ConnectError("connection refused"), "ENDPOINT_UNREACHABLE"),
        ]:
            active_error[:] = [err]
            stream_resp = client.post(
                "/api/chat/stream",
                json={"session_id": session_id, "message": "trigger err"},
            )
            assert stream_resp.status_code == 200
            assert secret_key not in stream_resp.text
            events = parse_sse(stream_resp.text)
            assert [name for name, _ in events] == ["error", "done"]
            assert events[0][1]["code"] == expected_code
            assert events[1][1]["interrupted"] is False
            assert events[1][1]["aborted"] is False

        # Keyless openai_compatible local provider passes pre-stream validation
        ollama_resp = client.post(
            "/api/providers",
            json={
                "id": "ollama",
                "name": "Ollama",
                "kind": "openai_compatible",
                "base_url": "http://localhost:11434/v1",
                "default_model": "llama3",
                "is_enabled": True,
            },
        )
        assert ollama_resp.status_code == 201, ollama_resp.text
        app.state.model_factory = lambda provider, model_id, *, session_id: FakeStreamingChatModel(
            chunks=[AIMessageChunk(content="local ok")]
        )
        local_stream = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "hi local", "provider_id": "ollama"},
        )
        assert local_stream.status_code == 200
        assert parse_sse(local_stream.text)[-2][1]["turn"]["content"] == "local ok"

        # Closed session rejected
        client.post(f"/api/sessions/{session_id}/close")
        r = client.post("/api/chat/stream", json={"session_id": session_id, "message": "hi"})
        assert r.status_code == 409
        assert r.json()["error"]["code"] == "SESSION_CLOSED"


def test_mid_stream_exception_persists_partial_turn_and_redacts_tool_errors(
    temp_db_paths: dict[str, Path],
) -> None:
    from langchain_core.messages import ToolMessage

    secret_hdr = "non-bearer-hdr-secret-7777"

    @tool
    def failing_tool(q: str) -> ToolMessage:
        """Return a ToolMessage with status='error' containing a secret."""
        return ToolMessage(
            content=f"Upstream rejected {secret_hdr} for {q}",
            tool_call_id="tc-err-1",
            status="error",
        )

    class MidStreamFailModel(BaseChatModel):
        step: int = 0

        @property
        def _llm_type(self) -> str:
            return "mid-stream-fail"

        def bind_tools(self, tools: Any, **kwargs: Any) -> "MidStreamFailModel":
            return self

        def _generate(self, messages: list[BaseMessage], **kwargs: Any) -> ChatResult:
            raise NotImplementedError

        async def _astream(
            self,
            messages: list[BaseMessage],
            stop: list[str] | None = None,
            run_manager: AsyncCallbackManagerForLLMRun | None = None,
            **kwargs: Any,
        ) -> AsyncIterator[ChatGenerationChunk]:
            self.step += 1
            if self.step == 1:
                tc_chunk = AIMessageChunk(
                    content="",
                    tool_calls=[
                        {
                            "name": "failing_tool",
                            "args": {"q": "paging"},
                            "id": "tc-err-1",
                            "type": "tool_call",
                        }
                    ],
                )
                yield ChatGenerationChunk(message=tc_chunk)
                return
            first = AIMessageChunk(content="Partial before crash ")
            if run_manager:
                await run_manager.on_llm_new_token("Partial before crash ", chunk=ChatGenerationChunk(message=first))
            yield ChatGenerationChunk(message=first)
            raise httpx.ConnectError(f"Connection dropped using {secret_hdr}")

    model = MidStreamFailModel()
    app = create_app()
    app.state.model_factory = lambda provider, model_id, *, session_id: model
    app.state.chat_tools = [failing_tool]

    with TestClient(app) as client:
        assert (
            client.post(
                "/api/subjects",
                json={"id": "systems", "title": "Systems", "description": ""},
            ).status_code
            == 201
        )
        assert (
            client.post(
                "/api/providers",
                json={
                    "id": "hdr-prov",
                    "name": "Header Prov",
                    "kind": "openai_compatible",
                    "base_url": "http://localhost:11434/v1",
                    "extra_headers": {"X-Api-Key": secret_hdr},
                    "default_model": "test-model",
                    "is_enabled": True,
                },
            ).status_code
            == 201
        )
        session_id = client.post(
            "/api/sessions",
            json={
                "subject_id": "systems",
                "mode": "study",
                "provider_id": "hdr-prov",
                "model_id": "test-model",
            },
        ).json()["id"]

        resp = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Trigger tool then fail"},
        )
        assert resp.status_code == 200
        assert secret_hdr not in resp.text
        events = parse_sse(resp.text)
        assert [name for name, _ in events][-2:] == ["error", "done"]
        err_ev = next(data for name, data in events if name == "error")
        done_ev = next(data for name, data in events if name == "done")
        assert err_ev["code"] == "ENDPOINT_UNREACHABLE"
        assert done_ev["interrupted"] is False
        assert done_ev["aborted"] is False

        turns = client.get(f"/api/sessions/{session_id}/turns").json()["turns"]
        assert len(turns) == 2
        assistant = turns[1]
        assert assistant["content"] == "Partial before crash "
        assert assistant["metadata"]["aborted"] is True
        assert assistant["metadata"]["error_code"] == "ENDPOINT_UNREACHABLE"
        assert assistant["tool_calls"][0]["status"] == "error"
        assert secret_hdr not in json.dumps(assistant)


def test_real_build_chat_model_unreachable_endpoint_emits_unreachable_without_leak(
    temp_db_paths: dict[str, Path],
) -> None:
    secret_key = "sk-real-factory-unreachable-9999"
    app = create_app()
    # Intentionally do NOT override app.state.model_factory so real build_chat_model runs.

    with TestClient(app) as client:
        session_id = _seed_subject_provider_and_session(
            client,
            provider_id="unreachable-local",
            provider_kind="openai_compatible",
            base_url="http://127.0.0.1:1/v1",
            api_key=secret_key,
            model_id="local-test-model",
        )
        resp = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "ping unreachable"},
        )
        assert resp.status_code == 200
        assert secret_key not in resp.text
        events = parse_sse(resp.text)
        assert [name for name, _ in events] == ["error", "done"]
        assert events[0][1]["code"] == "ENDPOINT_UNREACHABLE"
