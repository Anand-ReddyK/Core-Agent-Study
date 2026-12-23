"""End-to-end tests for same-conversation Side Questions and durable grouping/freeze."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.tools import tool
from langgraph.types import interrupt
from pydantic import Field

from app.main import create_app
from spec5_support import parse_sse, seed_provider, seed_subject_curriculum, seed_active_pack


class FakeSideQuestionModel(BaseChatModel):
    reply_text: str = "Tutor reply."
    fail_next: bool = False
    record_messages: bool = True
    recorded_messages: list[list[BaseMessage]] = Field(default_factory=list)
    bound_tool_counts: list[int] = Field(default_factory=list)
    scripted_tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    model_config = {"arbitrary_types_allowed": True}

    @property
    def _llm_type(self) -> str:
        return "fake-side-question"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "FakeSideQuestionModel":
        self.bound_tool_counts.append(len(tools))
        return self

    def _next_message(self, messages: list[BaseMessage]) -> AIMessage:
        if self.record_messages:
            self.recorded_messages.append(list(messages))
        if self.scripted_tool_calls:
            self.scripted_tool_calls = []
            return AIMessage(
                content="Calling confirmation tool.",
                tool_calls=list(self.recorded_tool_calls if hasattr(self, "recorded_tool_calls") else []),
            )
        return AIMessage(content=self.reply_text)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError("provider exploded")
        if self.record_messages:
            self.recorded_messages.append(list(messages))
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=self.reply_text))])

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError("provider exploded")
        if self.record_messages:
            self.recorded_messages.append(list(messages))
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=self.reply_text))])

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError("provider exploded")
        if self.record_messages:
            self.recorded_messages.append(list(messages))
        yield ChatGenerationChunk(message=AIMessageChunk(content=self.reply_text))


class ScriptedToolModel(BaseChatModel):
    """Model that asks a tool once and then resumes with a final answer."""

    calls: int = 0
    tool_calls_on_first: list[dict[str, Any]] = Field(default_factory=list)
    trigger_on_call: int = 0
    recorded_messages: list[list[BaseMessage]] = Field(default_factory=list)
    bound_tool_counts: list[int] = Field(default_factory=list)
    model_config = {"arbitrary_types_allowed": True}

    @property
    def _llm_type(self) -> str:
        return "scripted-side-tool"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "ScriptedToolModel":
        self.bound_tool_counts.append(len(tools))
        return self

    def _reply(self, messages: list[BaseMessage]) -> AIMessage:
        self.recorded_messages.append(list(messages))
        if self.calls == self.trigger_on_call:
            self.calls += 1
            return AIMessage(content="Checking.", tool_calls=list(self.tool_calls_on_first))
        self.calls += 1
        return AIMessage(content="Resumed side answer.")

    def _generate(self, messages: list[BaseMessage], **kwargs: Any) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=self._reply(messages))])

    async def _astream(self, messages: list[BaseMessage], **kwargs: Any) -> AsyncIterator[ChatGenerationChunk]:
        msg = self._reply(messages)
        if msg.tool_calls:
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content=msg.content,
                    tool_call_chunks=[
                        {
                            "name": tc["name"],
                            "args": '{"question": "Confirm?"}',
                            "id": tc["id"],
                            "index": 0,
                        }
                        for tc in msg.tool_calls
                    ],
                )
            )
        else:
            yield ChatGenerationChunk(message=AIMessageChunk(content=msg.content))


@tool
def ask_confirmation(question: str) -> str:
    """Pause for a learner confirmation."""
    return str(interrupt({"question": question}))


def _create_session(client: TestClient, *, mode: str = "study") -> str:
    session = client.post(
        "/api/sessions",
        json={
            "subject_id": "db",
            "mode": mode,
            "targets": ["db.mvcc"] if mode == "learn" else [],
            "provider_id": "openai",
            "model_id": "gpt-4o-mini",
        },
    )
    assert session.status_code == 201, session.text
    return session.json()["id"]


def test_side_question_shares_conversation_session_tools_and_durable_grouping(
    temp_db_paths: dict[str, Path],
) -> None:
    model = FakeSideQuestionModel(reply_text="MVCC keeps row versions for readers.")
    factory_calls: list[tuple[str, str, str | None]] = []

    def factory(provider: Any, model_id: str, *, session_id: str | None = None):
        factory_calls.append((provider.id, model_id, session_id))
        return model

    app = create_app()
    app.state.model_factory = factory
    app.state.chat_tools = [ask_confirmation]

    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        sid = _create_session(client)

        main = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": "Teach me MVCC."},
        )
        assert main.status_code == 200, main.text
        main_turn = next(data["turn"] for name, data in parse_sse(main.text) if name == "final")
        main_turn_id = main_turn["id"]

        side = client.post(
            "/api/chat/stream",
            json={
                "session_id": sid,
                "message": "Why keep old row versions?",
                "side_question": {
                    "quote": {
                        "text": "MVCC keeps row versions with transaction IDs.",
                        "turn_id": main_turn_id,
                    }
                },
            },
        )
        assert side.status_code == 200, side.text
        side_events = parse_sse(side.text)
        side_final = next(data["turn"] for name, data in side_events if name == "final")
        group_id = side_final["metadata"]["side_question_group_id"]
        assert side_final["metadata"]["quote"]["text"] == "MVCC keeps row versions with transaction IDs."
        assert side_final["provider_id"] == "openai"

        turns_resp = client.get(f"/api/sessions/{sid}/turns")
        assert turns_resp.status_code == 200, turns_resp.text
        body = turns_resp.json()
        side_user = next(turn for turn in body["turns"] if turn["role"] == "user" and turn["content"] == "Why keep old row versions?")
        assert side_user["metadata"]["side_question_group_id"] == group_id
        assert side_user["metadata"]["quote"] == {
            "text": "MVCC keeps row versions with transaction IDs.",
            "turn_id": main_turn_id,
        }
        assert [group["id"] for group in body["side_question_groups"]] == [group_id]
        group = body["side_question_groups"][0]
        assert group["status"] == "open"
        assert group["frozen"] is False
        assert group["quote"]["turn_id"] == main_turn_id
        # Quote/grouping stays on normal turns, but the side turn is still in the one conversation.
        assert len(model.recorded_messages) == 2
        side_call_messages = model.recorded_messages[1]
        assert any(
            "Why keep old row versions?" in str(message.content)
            and "MVCC keeps row versions with transaction IDs." in str(message.content)
            for message in side_call_messages
        )
        assert len(model.bound_tool_counts) >= 2
        assert model.bound_tool_counts[0] == model.bound_tool_counts[1]
        # Same session identity for main and side turns (no :side suffix).
        assert [call[2] for call in factory_calls[:2]] == [sid, sid]

        # Continue in the same group without a new quote, then send a successful main turn.
        follow_up = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": "And what about write skew?", "side_question": {"group_id": group_id}},
        )
        assert follow_up.status_code == 200, follow_up.text
        follow_final = next(data["turn"] for name, data in parse_sse(follow_up.text) if name == "final")
        assert follow_final["metadata"]["side_question_group_id"] == group_id

        after_follow = client.get(f"/api/sessions/{sid}/turns").json()
        assert after_follow["side_question_groups"][0]["status"] == "open"

        main2 = client.post("/api/chat/stream", json={"session_id": sid, "message": "Back to the main lesson."})
        assert main2.status_code == 200, main2.text
        # Next main send succeeded: the old detour is durably frozen and rejects new messages.
        after_main = client.get(f"/api/sessions/{sid}/turns").json()
        assert after_main["side_question_groups"][0]["status"] == "frozen"
        assert after_main["side_question_groups"][0]["frozen"] is True
        frozen_attempt = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": "One more detour?", "side_question": {"group_id": group_id}},
        )
        assert frozen_attempt.status_code == 409
        assert frozen_attempt.json()["error"]["code"] == "SIDE_QUESTION_FROZEN"

        # The chronological model conversation kept the side detour intact.
        last_messages = model.recorded_messages[-1]
        contents = [str(m.content) for m in last_messages]
        assert any("Why keep old row versions?" in c for c in contents)
        assert any("And what about write skew?" in c for c in contents)
        assert any("Back to the main lesson." in c for c in contents)
        assert contents.index(next(c for c in contents if "Why keep old row versions?" in c)) < contents.index(
            next(c for c in contents if "Back to the main lesson." in c)
        )


def test_failed_main_send_does_not_freeze_side_question_and_closed_history_reopens_read_only(
    temp_db_paths: dict[str, Path],
) -> None:
    model = FakeSideQuestionModel(reply_text="Side answer.")

    def factory(provider: Any, model_id: str, *, session_id: str | None = None):
        return model

    app = create_app()
    app.state.model_factory = factory

    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        sid = _create_session(client)
        main = client.post("/api/chat/stream", json={"session_id": sid, "message": "Start."})
        main_id = next(data["turn"] for name, data in parse_sse(main.text) if name == "final")["id"]

        # Quote an excerpt using the top-level convenience fields.
        side = client.post(
            "/api/chat/stream",
            json={
                "session_id": sid,
                "message": "What does that mean?",
                "quote": "transaction IDs",
                "side_question_group_id": "sq-excerpt",
            },
        )
        assert side.status_code == 200, side.text
        side_final = next(data["turn"] for name, data in parse_sse(side.text) if name == "final")
        assert side_final["metadata"]["side_question_group_id"] == "sq-excerpt"
        group = client.get(f"/api/sessions/{sid}/turns").json()["side_question_groups"][0]
        assert group["id"] == "sq-excerpt"
        assert group["quote"]["text"] == "transaction IDs"

        # A failed main send leaves the sidebar writable.
        model.fail_next = True
        failed = client.post("/api/chat/stream", json={"session_id": sid, "message": "Main attempt"})
        assert failed.status_code == 200
        failed_events = parse_sse(failed.text)
        assert any(name == "error" for name, _ in failed_events)
        opened = client.get(f"/api/sessions/{sid}/turns").json()
        assert opened["side_question_groups"][0]["status"] == "open"
        retry_side = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": "Still writable?", "side_question": {"group_id": "sq-excerpt"}},
        )
        assert retry_side.status_code == 200, retry_side.text

        # Closing keeps history and makes reopening read-only through closed-session rules.
        closed = client.post(f"/api/sessions/{sid}/close")
        assert closed.status_code == 200, closed.text
        history = client.get(f"/api/sessions/{sid}/turns").json()
        assert history["session_status"] == "closed"
        assert history["side_question_groups"][0]["id"] == "sq-excerpt"
        assert any(turn["metadata"].get("side_question_group_id") == "sq-excerpt" for turn in history["turns"])
        blocked = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": "After close", "side_question": {"group_id": "sq-excerpt"}},
        )
        assert blocked.status_code == 409
        assert blocked.json()["error"]["code"] == "SESSION_CLOSED"
        assert main_id


def test_side_question_title_model_setting_and_derived_fallback(
    temp_db_paths: dict[str, Path],
) -> None:
    tutor = FakeSideQuestionModel(reply_text="Tutor side answer.")
    title_model = FakeSideQuestionModel(reply_text="Write skew and versions")
    title_calls: list[tuple[str, str, str | None]] = []
    fail_title = {"value": False}

    def factory(provider: Any, model_id: str, *, session_id: str | None = None):
        if session_id and str(session_id).endswith(":title"):
            title_calls.append((provider.id, model_id, session_id))
            if fail_title["value"]:
                raise RuntimeError("title provider down")
            return title_model
        return tutor

    app = create_app()
    app.state.model_factory = factory
    with TestClient(app) as client:
        seed_provider(client)
        assert client.post(
            "/api/providers",
            json={
                "id": "anthropic",
                "name": "Anthropic",
                "kind": "anthropic",
                "api_key": "sk-ant-test-title",
                "default_model": "claude-haiku-4-5",
                "is_enabled": True,
            },
        ).status_code == 201
        seed_subject_curriculum(client)
        sid = _create_session(client)
        main = client.post("/api/chat/stream", json={"session_id": sid, "message": "Start."})
        main_id = next(data["turn"] for name, data in parse_sse(main.text) if name == "final")["id"]

        settings = client.get("/api/settings/side-question-title")
        assert settings.status_code == 200, settings.text
        assert settings.json()["configured"] is False
        side = client.post(
            "/api/chat/stream",
            json={
                "session_id": sid,
                "message": "Why does snapshot isolation allow write skew?",
                "side_question": {"quote": {"text": "Snapshot isolation", "turn_id": main_id}},
            },
        )
        assert side.status_code == 200, side.text
        derived_group = client.get(f"/api/sessions/{sid}/turns").json()["side_question_groups"][0]
        assert derived_group["title"] == "Why does snapshot isolation allow write skew?"
        assert derived_group["title_source"] == "derived"
        assert title_calls == []

        put = client.put(
            "/api/settings/side-question-title",
            json={"provider_id": "anthropic", "model_id": "claude-haiku-4-5"},
        )
        assert put.status_code == 200, put.text
        assert put.json()["configured"] is True

        side2 = client.post(
            "/api/chat/stream",
            json={
                "session_id": sid,
                "message": "How are old versions cleaned up?",
                "side_question": {},
            },
        )
        assert side2.status_code == 200, side2.text
        groups = client.get(f"/api/sessions/{sid}/turns").json()["side_question_groups"]
        modeled = next(group for group in groups if group["id"] != derived_group["id"])
        assert modeled["title"] == "Write skew and versions"
        assert modeled["title_source"] == "model"
        assert title_calls == [("anthropic", "claude-haiku-4-5", f"{sid}:title")]
        usage = client.get(f"/api/sessions/{sid}/usage").json()
        assert any(
            group["role"] == "title"
            and group["kind"] == "background"
            and group["provider_id"] == "anthropic"
            and group["model_id"] == "claude-haiku-4-5"
            for group in usage["groups"]
        )

        # Title helper failure falls back to a question-derived title without failing the side turn.
        fail_title["value"] = True
        side3 = client.post(
            "/api/chat/stream",
            json={
                "session_id": sid,
                "message": "What is a read view?",
                "side_question": {},
            },
        )
        assert side3.status_code == 200, side3.text
        groups3 = client.get(f"/api/sessions/{sid}/turns").json()["side_question_groups"]
        fallback_group = next(group for group in groups3 if group["title"] == "What is a read view?")
        assert fallback_group["title_source"] == "derived"

        # Clearing the setting disables title helper calls again.
        cleared = client.put(
            "/api/settings/side-question-title",
            json={"provider_id": None, "model_id": None},
        )
        assert cleared.status_code == 200
        assert cleared.json()["configured"] is False


def test_side_question_interrupt_resumes_in_same_group_without_freezing(
    temp_db_paths: dict[str, Path],
) -> None:
    model = ScriptedToolModel(
        tool_calls_on_first=[{"name": "ask_confirmation", "args": {"question": "Confirm?"}, "id": "call-1", "type": "tool_call"}],
        trigger_on_call=1,
    )
    app = create_app()
    app.state.model_factory = lambda provider, model_id, *, session_id=None: model
    app.state.chat_tools = [ask_confirmation]

    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        sid = _create_session(client)
        main = client.post("/api/chat/stream", json={"session_id": sid, "message": "Start."})
        assert main.status_code == 200, main.text

        side = client.post(
            "/api/chat/stream",
            json={
                "session_id": sid,
                "message": "Side with confirmation",
                "side_question": {"group_id": "sq-interrupt", "quote": "Start."},
            },
        )
        assert side.status_code == 200, side.text
        side_events = parse_sse(side.text)
        assert any(name == "interrupt" for name, _ in side_events)
        pending = client.get(f"/api/sessions/{sid}/turns").json()
        assert pending["pending_interrupt"] is not None
        interrupted_turn = pending["turns"][-1]
        assert interrupted_turn["metadata"]["side_question_group_id"] == "sq-interrupt"

        # A side send while the interrupt is pending is rejected by existing approval rules.
        blocked = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": "Another side", "side_question": {"group_id": "sq-interrupt"}},
        )
        assert blocked.status_code == 409
        assert blocked.json()["error"]["code"] == "PENDING_INTERRUPT"

        resumed = client.post("/api/chat/resume", json={"session_id": sid, "value": "approve"})
        assert resumed.status_code == 200, resumed.text
        resumed_final = next(data["turn"] for name, data in parse_sse(resumed.text) if name == "final")
        assert resumed_final["metadata"]["side_question_group_id"] == "sq-interrupt"
        history = client.get(f"/api/sessions/{sid}/turns").json()
        assert history["side_question_groups"][0]["status"] == "open"
        assert sum(
            1 for turn in history["turns"] if turn["metadata"].get("side_question_group_id") == "sq-interrupt"
        ) >= 2


def test_top_level_quote_without_side_metadata_is_main_chat_quote(
    temp_db_paths: dict[str, Path],
) -> None:
    model = FakeSideQuestionModel(reply_text="Main answer.")
    app = create_app()
    app.state.model_factory = lambda provider, model_id, *, session_id=None: model
    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        sid = _create_session(client)
        first = client.post(
            "/api/chat/stream", json={"session_id": sid, "message": "Start."}
        )
        first_final = next(data["turn"] for name, data in parse_sse(first.text) if name == "final")

        quoted = client.post(
            "/api/chat/stream",
            json={
                "session_id": sid,
                "message": "Can you expand that?",
                "quote": {
                    "text": "Main answer.",
                    "turn_id": first_final["id"],
                },
            },
        )
        assert quoted.status_code == 200, quoted.text
        quoted_final = next(
            data["turn"] for name, data in parse_sse(quoted.text) if name == "final"
        )
        assert "side_question_group_id" not in quoted_final["metadata"]
        history = client.get(f"/api/sessions/{sid}/turns").json()
        assert history["side_question_groups"] == []
        user_turn = next(
            turn
            for turn in history["turns"]
            if turn["role"] == "user" and turn["content"] == "Can you expand that?"
        )
        assert user_turn["metadata"]["quote"] == {
            "text": "Main answer.",
            "turn_id": first_final["id"],
        }
        last_prompt = "\n".join(str(m.content) for m in model.recorded_messages[-1])
        assert "Quoted from the conversation" in last_prompt
        assert "Main answer." in last_prompt
