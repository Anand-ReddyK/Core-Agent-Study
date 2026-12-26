"""HTTP/SSE tests for model-input context compaction, budgets, and usage attribution."""

from __future__ import annotations

from collections.abc import AsyncIterator
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from pydantic import Field

from app.main import create_app
from spec5_support import parse_sse, seed_provider, seed_subject_curriculum


class FakeCompactionModel(BaseChatModel):
    reply_text: str = "Tutor reply."
    context_window: int | None = None
    max_input_tokens: int | None = None
    usage_metadata_field: dict[str, Any] | None = None
    recorded_messages: list[list[BaseMessage]] = Field(default_factory=list)
    bound_tool_counts: list[int] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "fake-compaction"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "FakeCompactionModel":
        self.bound_tool_counts.append(len(tools))
        return self

    def _usage(self) -> dict[str, Any] | None:
        return self.usage_metadata_field

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.recorded_messages.append(list(messages))
        return ChatResult(
            generations=[
                ChatGeneration(
                    message=AIMessage(
                        content=self.reply_text,
                        usage_metadata=self._usage(),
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
        chunk = AIMessageChunk(
            content=self.reply_text,
            usage_metadata=self._usage(),
        )
        if run_manager:
            await run_manager.on_llm_new_token(
                self.reply_text,
                chunk=ChatGenerationChunk(message=chunk),
            )
        yield ChatGenerationChunk(message=chunk)


def _create_session(client: TestClient, *, mode: str = "study", targets: list[str] | None = None) -> str:
    session = client.post(
        "/api/sessions",
        json={
            "subject_id": "db",
            "mode": mode,
            "targets": targets or [],
            "provider_id": "openai",
            "model_id": "gpt-4o-mini",
        },
    )
    assert session.status_code == 201, session.text
    return session.json()["id"]


def _set_compaction_policy(
    client: TestClient,
    *,
    trigger_input_tokens: int = 1_000,
    reserved_output_tokens: int = 2_048,
    keep_recent_turns: int = 3,
    summary_max_tokens: int = 1_024,
) -> dict[str, Any]:
    response = client.put(
        "/api/settings/policy",
        json={
            "compaction": {
                "trigger_input_tokens": trigger_input_tokens,
                "reserved_output_tokens": reserved_output_tokens,
                "keep_recent_turns": keep_recent_turns,
                "summary_max_tokens": summary_max_tokens,
            }
        },
    )
    assert response.status_code == 200, response.text
    compaction = response.json()["compaction"]
    assert compaction["trigger_input_tokens"] == trigger_input_tokens
    assert compaction["reserved_output_tokens"] == reserved_output_tokens
    assert compaction["keep_recent_turns"] == keep_recent_turns
    assert compaction["summary_max_tokens"] == summary_max_tokens
    return compaction


def test_compaction_summarizes_old_turns_preserving_transcript_and_usage(
    temp_db_paths: dict[str, Path],
) -> None:
    example_text = "Library checkout queue with overdue books keeps its place as the teaching example."
    filler = " ".join(f"detail{i}" for i in range(800))
    tutor = FakeCompactionModel(reply_text="Grounded tutor reply.")
    compressor = FakeCompactionModel(
        reply_text=(
            "## Current lesson position\nReviewing queue state.\n\n"
            "## Progress\nCovered the checkout example.\n\n"
            "## Understanding\nLearner tracks overdue microtasks.\n\n"
            "## Unresolved points\nPriority inversion.\n\n"
            "## Examples and commitments\n"
            "Retained example: Library checkout queue with overdue books."
        ),
        usage_metadata_field={
            "input_tokens": 350,
            "output_tokens": 40,
            "total_tokens": 390,
        },
    )
    factory_calls: list[str] = []

    def factory(provider: Any, model_id: str, *, session_id: str | None = None):
        factory_calls.append(str(session_id or ""))
        if session_id and str(session_id).endswith(":compaction"):
            return compressor
        return tutor

    app = create_app()
    app.state.model_factory = factory
    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        _set_compaction_policy(client)
        sid = _create_session(client)

        first = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": f"{example_text} {filler}"},
        )
        assert first.status_code == 200, first.text
        first_events = parse_sse(first.text)
        assert next(data["turn"] for name, data in first_events if name == "final")["content"] == "Grounded tutor reply."
        assert compressor.recorded_messages == []
        assert len(tutor.recorded_messages) == 1

        second = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": "Continue the lesson."},
        )
        assert second.status_code == 200, second.text
        second_events = parse_sse(second.text)
        token_text = "".join(
            data["text"] for name, data in second_events if name == "token"
        )
        assert token_text == "Grounded tutor reply."
        final_turn = next(data["turn"] for name, data in second_events if name == "final")
        assert final_turn["content"] == "Grounded tutor reply."
        assert final_turn["provider_id"] == "openai"
        assert final_turn["model_id"] == "gpt-4o-mini"

        # The compaction call received the older example and used the session-scoped role suffix.
        assert len(compressor.recorded_messages) == 1
        compact_prompt = "\n".join(str(message.content) for message in compressor.recorded_messages[0])
        assert "Library checkout queue with overdue books" in compact_prompt
        assert any(call == f"{sid}:compaction" for call in factory_calls)

        # The next tutor input is the compacted working memory plus the recent current turn.
        assert len(tutor.recorded_messages) == 2
        second_input = tutor.recorded_messages[1]
        second_input_text = "\n".join(str(message.content) for message in second_input)
        assert "Current lesson position" in second_input_text
        assert "Retained example: Library checkout queue with overdue books." in second_input_text
        assert "Continue the lesson." in second_input_text
        assert filler[:120] not in second_input_text
        assert len(second_input) == 2

        # Full transcript and session/checkpoint identity survive untouched.
        turns_body = client.get(f"/api/sessions/{sid}/turns").json()
        assert len(turns_body["turns"]) == 4
        assert turns_body["thread_id"] == sid
        assert example_text in turns_body["turns"][0]["content"]
        assert turns_body["turns"][1]["content"] == "Grounded tutor reply."
        assert turns_body["turns"][2]["content"] == "Continue the lesson."
        sessions = client.get("/api/sessions", params={"subject_id": "db"}).json()
        assert [item["id"] for item in sessions] == [sid]

        # Compaction usage is background, separate from the latest tutor reply footer usage.
        usage = client.get(f"/api/sessions/{sid}/usage").json()
        groups = {
            (group["role"], group["kind"]): group
            for group in usage["groups"]
        }
        assert groups[("compaction", "background")]["call_count"] == 1
        assert groups[("compaction", "background")]["input_tokens"] == 350
        assert groups[("compaction", "background")]["output_tokens"] == 40
        assert groups[("compaction", "background")]["provider_id"] == "openai"
        assert groups[("compaction", "background")]["model_id"] == "gpt-4o-mini"
        assert groups[("tutor", "foreground")]["call_count"] == 2
        assert final_turn["metadata"]["usage"]["calls"][0]["role"] == "tutor"
        assert all(
            call["role"] == "tutor"
            for call in final_turn["metadata"]["usage"]["calls"]
        )


class ScriptedCompactionModel(FakeCompactionModel):
    script: list[dict[str, Any]] = Field(default_factory=list)
    script_index: int = 0

    def _next_message(self) -> AIMessage:
        entry = self.script[min(self.script_index, len(self.script) - 1)]
        self.script_index += 1
        return AIMessage(
            content=str(entry.get("content") or ""),
            tool_calls=list(entry.get("tool_calls") or []),
            usage_metadata=self._usage(),
        )

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.recorded_messages.append(list(messages))
        return ChatResult(generations=[ChatGeneration(message=self._next_message())])

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        self.recorded_messages.append(list(messages))
        message = self._next_message()
        chunk = AIMessageChunk(
            content=message.content,
            tool_call_chunks=[
                {
                    "name": call["name"],
                    "args": str(json.dumps(call.get("args") or {})),
                    "id": call.get("id"),
                    "index": idx,
                }
                for idx, call in enumerate(message.tool_calls)
            ],
            usage_metadata=self._usage(),
        )
        if run_manager:
            await run_manager.on_llm_new_token(
                str(message.content or ""),
                chunk=ChatGenerationChunk(message=chunk),
            )
        yield ChatGenerationChunk(message=chunk)


def test_model_switch_to_smaller_window_lowers_trigger_and_preserves_identity(
    temp_db_paths: dict[str, Path],
) -> None:
    filler = " ".join(f"queue{i}" for i in range(1000))
    large = FakeCompactionModel(reply_text="Large model reply.", context_window=200_000)
    small = FakeCompactionModel(reply_text="Small model reply.", context_window=400)
    compressor = FakeCompactionModel(
        reply_text="## Current lesson position\nCompacted smaller model working memory."
    )
    factory_calls: list[tuple[str, str]] = []

    def factory(provider: Any, model_id: str, *, session_id: str | None = None):
        factory_calls.append((model_id, str(session_id or "")))
        if session_id and str(session_id).endswith(":compaction"):
            return compressor
        if model_id == "tiny-model":
            return small
        return large

    app = create_app()
    app.state.model_factory = factory
    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        sid = _create_session(client)

        r1 = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": f"Large window turn: {filler}"},
        )
        assert r1.status_code == 200, r1.text
        assert next(data["turn"] for name, data in parse_sse(r1.text) if name == "final")["content"] == "Large model reply."
        assert compressor.recorded_messages == []
        assert len(large.recorded_messages) == 1
        assert len(large.recorded_messages[0]) == 1

        r2 = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": "Continue on the smaller window.", "model_id": "tiny-model"},
        )
        assert r2.status_code == 200, r2.text
        final2 = next(data["turn"] for name, data in parse_sse(r2.text) if name == "final")
        assert final2["content"] == "Small model reply."
        assert final2["provider_id"] == "openai"
        assert final2["model_id"] == "tiny-model"
        assert len(compressor.recorded_messages) == 1
        assert f"{sid}:compaction" in [call[1] for call in factory_calls]
        assert ("tiny-model", f"{sid}:compaction") in factory_calls
        assert len(small.recorded_messages) == 1
        small_input = small.recorded_messages[0]
        small_text = "\n".join(str(message.content) for message in small_input)
        assert "Compacted smaller model working memory." in small_text
        assert "Continue on the smaller window." in small_text
        assert filler[:80] not in small_text
        assert len(small_input) == 2

        session_row = client.get(f"/api/sessions/{sid}").json()
        assert session_row["provider_id"] == "openai"
        assert session_row["model_id"] == "tiny-model"
        assert session_row["thread_id"] == sid
        turns = client.get(f"/api/sessions/{sid}/turns").json()["turns"]
        assert len(turns) == 4
        assert filler in turns[0]["content"]
        assert turns[1]["content"] == "Large model reply."
        assert turns[2]["content"] == "Continue on the smaller window."
        assert turns[3]["content"] == "Small model reply."


def test_repeated_compaction_folds_previous_summary_and_keeps_full_history(
    temp_db_paths: dict[str, Path],
) -> None:
    tutor = FakeCompactionModel(
        reply_text="Tutor reply.",
        usage_metadata_field={"input_tokens": 1_500, "output_tokens": 20, "total_tokens": 1_520},
    )
    compressor = FakeCompactionModel(
        reply_text="## Current lesson position\nWorking memory vN with retained example."
    )

    def factory(provider: Any, model_id: str, *, session_id: str | None = None):
        if session_id and str(session_id).endswith(":compaction"):
            return compressor
        return tutor

    app = create_app()
    app.state.model_factory = factory
    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        _set_compaction_policy(client)
        sid = _create_session(client)

        messages = [
            "Example A: red-black tree rotations preserve balance.",
            "Second small question about invariants.",
            "Example B: B-tree node splits promote the middle key.",
            "Third small question about durability.",
        ]
        for index, message in enumerate(messages):
            resp = client.post("/api/chat/stream", json={"session_id": sid, "message": message})
            assert resp.status_code == 200, resp.text
            final_turn = next(data["turn"] for name, data in parse_sse(resp.text) if name == "final")
            assert final_turn["content"] == "Tutor reply."

        # Compaction recurs on each new turn because the fake usage remains over budget.
        assert len(compressor.recorded_messages) >= 3
        first_prompt = "\n".join(str(message.content) for message in compressor.recorded_messages[0])
        assert "Example A: red-black tree rotations" in first_prompt
        second_prompt = "\n".join(str(message.content) for message in compressor.recorded_messages[1])
        assert "Working memory vN with retained example." in second_prompt
        assert "Second small question about invariants." in second_prompt
        third_prompt = "\n".join(str(message.content) for message in compressor.recorded_messages[2])
        assert "Working memory vN with retained example." in third_prompt
        assert "Example B: B-tree node splits" in third_prompt

        last_tutor_input = tutor.recorded_messages[-1]
        last_text = "\n".join(str(message.content) for message in last_tutor_input)
        assert "Working memory vN with retained example." in last_text
        assert "Third small question about durability." in last_text
        assert "Example A: red-black tree rotations" not in last_text
        assert "Example B: B-tree node splits" not in last_text

        turns = client.get(f"/api/sessions/{sid}/turns").json()["turns"]
        assert [turn["content"] for turn in turns] == [
            messages[0],
            "Tutor reply.",
            messages[1],
            "Tutor reply.",
            messages[2],
            "Tutor reply.",
            messages[3],
            "Tutor reply.",
        ]
        usage = client.get(f"/api/sessions/{sid}/usage").json()
        compaction_groups = [g for g in usage["groups"] if g["role"] == "compaction"]
        assert compaction_groups and compaction_groups[0]["kind"] == "background"
        assert compaction_groups[0]["call_count"] == len(compressor.recorded_messages)


def test_pending_tool_approval_is_not_compacted_in_flight_or_on_resume(
    temp_db_paths: dict[str, Path],
) -> None:
    from langchain_core.tools import tool
    from langgraph.types import interrupt

    @tool
    def confirm_step(question: str) -> str:
        """Pause for learner approval."""
        answer = interrupt({"question": question})
        return f"approved:{answer}"

    tutor = ScriptedCompactionModel(
        script=[
            {"content": "First turn reply."},
            {
                "content": "Requesting approval.",
                "tool_calls": [
                    {
                        "name": "confirm_step",
                        "args": {"question": "Approve the next step?"},
                        "id": "tc-approve-1",
                        "type": "tool_call",
                    }
                ],
            },
            {"content": "Approved response."},
        ],
        usage_metadata_field={"input_tokens": 1_500, "output_tokens": 20, "total_tokens": 1_520},
    )
    compressor = FakeCompactionModel(
        reply_text="## Current lesson position\nCompacted working memory with approval context."
    )

    def factory(provider: Any, model_id: str, *, session_id: str | None = None):
        if session_id and str(session_id).endswith(":compaction"):
            return compressor
        return tutor

    app = create_app()
    app.state.model_factory = factory
    app.state.chat_tools = [confirm_step]
    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        _set_compaction_policy(client)
        sid = _create_session(client)

        first = client.post("/api/chat/stream", json={"session_id": sid, "message": "First turn about queues."})
        assert first.status_code == 200, first.text
        assert compressor.recorded_messages == []

        asking = client.post("/api/chat/stream", json={"session_id": sid, "message": "Ask me before the next step."})
        assert asking.status_code == 200, asking.text
        asking_events = parse_sse(asking.text)
        assert any(name == "interrupt" for name, _ in asking_events)
        assert len(compressor.recorded_messages) == 1
        assert "First turn about queues." in "\n".join(
            str(message.content) for message in compressor.recorded_messages[0]
        )

        pending = client.get(f"/api/sessions/{sid}/turns").json()
        assert pending["has_pending_interrupt"] is True
        turns_before_block = len(pending["turns"])

        blocked = client.post("/api/chat/stream", json={"session_id": sid, "message": "Skip approval."})
        assert blocked.status_code == 409
        assert blocked.json()["error"]["code"] == "PENDING_INTERRUPT"
        assert len(compressor.recorded_messages) == 1
        assert len(client.get(f"/api/sessions/{sid}/turns").json()["turns"]) == turns_before_block

        resumed = client.post("/api/chat/resume", json={"session_id": sid, "value": "yes"})
        assert resumed.status_code == 200, resumed.text
        resumed_final = next(data["turn"] for name, data in parse_sse(resumed.text) if name == "final")
        assert resumed_final["content"] == "Approved response."
        # Resume stays inside the same in-flight tool turn, so no new compaction fires.
        assert len(compressor.recorded_messages) == 1

        resumed_input = tutor.recorded_messages[-1]
        resumed_text = "\n".join(str(message.content) for message in resumed_input)
        assert "Compacted working memory with approval context." in resumed_text
        assert "Ask me before the next step." in resumed_text
        assert "First turn about queues." not in resumed_text
        assert any(getattr(message, "type", "") == "tool" and "approved:yes" in str(message.content) for message in resumed_input)
        assert any(
            getattr(message, "type", "") == "ai" and getattr(message, "tool_calls", None)
            for message in resumed_input
        )

        history = client.get(f"/api/sessions/{sid}/turns").json()
        assert history["has_pending_interrupt"] is False
        assert history["pending_interrupt"] is None
        contents = [turn["content"] for turn in history["turns"]]
        assert "First turn about queues." in contents
        assert "First turn reply." in contents
        assert "Ask me before the next step." in contents
        assert "Approved response." in contents
        assert any(
            call["name"] == "confirm_step"
            for turn in history["turns"]
            for call in turn.get("tool_calls") or []
        )


def test_side_question_history_quote_and_group_survive_compaction(
    temp_db_paths: dict[str, Path],
) -> None:
    tutor = FakeCompactionModel(
        reply_text="MVCC keeps row versions with transaction IDs.",
        usage_metadata_field={"input_tokens": 1_500, "output_tokens": 25, "total_tokens": 1_525},
    )
    compressor = FakeCompactionModel(
        reply_text="## Current lesson position\nWorking memory keeps MVCC and the side detour."
    )

    def factory(provider: Any, model_id: str, *, session_id: str | None = None):
        if session_id and str(session_id).endswith(":compaction"):
            return compressor
        return tutor

    app = create_app()
    app.state.model_factory = factory
    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        _set_compaction_policy(client)
        sid = _create_session(client)

        main = client.post("/api/chat/stream", json={"session_id": sid, "message": "Teach me MVCC."})
        assert main.status_code == 200, main.text
        main_turn = next(data["turn"] for name, data in parse_sse(main.text) if name == "final")
        quote_text = "MVCC keeps row versions with transaction IDs."
        side = client.post(
            "/api/chat/stream",
            json={
                "session_id": sid,
                "message": "Why keep old row versions?",
                "side_question": {
                    "quote": {"text": quote_text, "turn_id": main_turn["id"]},
                },
            },
        )
        assert side.status_code == 200, side.text
        side_final = next(data["turn"] for name, data in parse_sse(side.text) if name == "final")
        group_id = side_final["metadata"]["side_question_group_id"]
        assert side_final["metadata"]["quote"]["text"] == quote_text

        # Second compaction folds the previous summary and the side detour together.
        main2 = client.post("/api/chat/stream", json={"session_id": sid, "message": "Back to the main lesson."})
        assert main2.status_code == 200, main2.text
        assert len(compressor.recorded_messages) >= 2
        compaction_prompt = "\n".join(
            str(message.content) for message in compressor.recorded_messages[1]
        )
        assert "Working memory keeps MVCC and the side detour." in compaction_prompt
        assert "Why keep old row versions?" in compaction_prompt
        assert quote_text in compaction_prompt
        assert "Side question" in compaction_prompt

        tutor_last_input = tutor.recorded_messages[-1]
        last_text = "\n".join(str(message.content) for message in tutor_last_input)
        assert "Working memory keeps MVCC and the side detour." in last_text
        assert "Back to the main lesson." in last_text

        # Full transcript, quote, grouping, and frozen sidebar state remain intact.
        body = client.get(f"/api/sessions/{sid}/turns").json()
        side_user = next(
            turn for turn in body["turns"] if turn["role"] == "user" and turn["content"] == "Why keep old row versions?"
        )
        assert side_user["metadata"]["side_question_group_id"] == group_id
        assert side_user["metadata"]["quote"] == {"text": quote_text, "turn_id": main_turn["id"]}
        side_assistant = next(
            turn
            for turn in body["turns"]
            if turn["role"] == "assistant"
            and turn["metadata"].get("side_question_group_id") == group_id
        )
        assert side_assistant["metadata"]["quote"]["text"] == quote_text
        assert len(body["side_question_groups"]) == 1
        group = body["side_question_groups"][0]
        assert group["id"] == group_id
        assert group["status"] == "frozen"
        assert group["frozen"] is True
        assert group["quote"] == {"text": quote_text, "turn_id": main_turn["id"]}
        assert len(body["turns"]) == 6


def test_mid_tool_loop_budget_triggers_compaction_before_non_human_model_call(
    temp_db_paths: dict[str, Path],
) -> None:
    from langchain_core.tools import tool

    @tool
    def lookup_fact(topic: str) -> str:
        """Look up a reference fact for the current lesson."""
        return f"TOOL_RESULT_HEAD {'tool detail ' * 400} TOOL_RESULT_TAIL"

    tutor = ScriptedCompactionModel(
        script=[
            {"content": "First turn reply."},
            {
                "content": "",
                "tool_calls": [
                    {
                        "name": "lookup_fact",
                        "args": {"topic": "queues"},
                        "id": "tc-lookup-1",
                        "type": "tool_call",
                    }
                ],
            },
            {"content": "Answer after tool.", "usage_metadata": None},
        ]
    )
    compressor = FakeCompactionModel(
        reply_text="## Current lesson position\nWorking memory after mid-loop compaction."
    )

    def factory(provider: Any, model_id: str, *, session_id: str | None = None):
        if session_id and str(session_id).endswith(":compaction"):
            return compressor
        return tutor

    app = create_app()
    app.state.model_factory = factory
    app.state.chat_tools = [lookup_fact]
    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        _set_compaction_policy(client, summary_max_tokens=120)
        sid = _create_session(client)

        first = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": "First turn about queues."},
        )
        assert first.status_code == 200, first.text
        assert next(data["turn"] for name, data in parse_sse(first.text) if name == "final")["content"] == "First turn reply."

        second = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": "Ask a tool question."},
        )
        assert second.status_code == 200, second.text
        final = next(data["turn"] for name, data in parse_sse(second.text) if name == "final")
        assert final["content"] == "Answer after tool."

        assert len(tutor.recorded_messages) == 3
        turn_two_first_call = tutor.recorded_messages[1]
        turn_two_first_text = "\n".join(str(message.content) for message in turn_two_first_call)
        assert "Compacted Conversation Working Memory" not in turn_two_first_text
        assert "Ask a tool question." in turn_two_first_text

        tool_loop_input = tutor.recorded_messages[2]
        tool_loop_text = "\n".join(str(message.content) for message in tool_loop_input)
        assert len(compressor.recorded_messages) == 1
        compaction_prompt = "\n".join(
            str(message.content) for message in compressor.recorded_messages[0]
        )
        assert "First turn about queues." in compaction_prompt
        assert "First turn reply." in compaction_prompt
        assert "TOOL_RESULT_HEAD" not in compaction_prompt
        assert "Compacted Conversation Working Memory" in tool_loop_text
        assert "Working memory after mid-loop compaction." in tool_loop_text
        assert "Ask a tool question." in tool_loop_text
        assert "TOOL_RESULT_HEAD" in tool_loop_text
        assert "First turn about queues." not in tool_loop_text
        assert "First turn reply." not in tool_loop_text
        assert getattr(tool_loop_input[-1], "type", "") == "tool"
        assert any(
            getattr(message, "type", "") == "ai" and getattr(message, "tool_calls", None)
            for message in tool_loop_input
        )

        turns = client.get(f"/api/sessions/{sid}/turns").json()["turns"]
        assert [turn["content"] for turn in turns] == [
            "First turn about queues.",
            "First turn reply.",
            "Ask a tool question.",
            "Answer after tool.",
        ]


class FailingCompactionModel(FakeCompactionModel):
    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.recorded_messages.append(list(messages))
        raise RuntimeError("compaction provider unavailable")


def test_fallback_summary_is_deterministic_recap_and_respects_summary_cap(
    temp_db_paths: dict[str, Path],
) -> None:
    filler = " ".join(f"fallbackdetail{i}" for i in range(900)) + " FALLBACK_TAIL_MUST_BE_TRUNCATED"
    tutor = FakeCompactionModel(reply_text="Tutor reply.")
    compressor = FailingCompactionModel()

    def factory(provider: Any, model_id: str, *, session_id: str | None = None):
        if session_id and str(session_id).endswith(":compaction"):
            return compressor
        return tutor

    app = create_app()
    app.state.model_factory = factory
    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        updated = client.put(
            "/api/settings/policy",
            json={
                "compaction": {
                    "trigger_input_tokens": 1_000,
                    "reserved_output_tokens": 2_048,
                    "keep_recent_turns": 3,
                    "summary_max_tokens": 80,
                }
            },
        )
        assert updated.status_code == 200, updated.text
        sid = _create_session(client)

        first = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": f"FALLBACK_OLD_MARKER {filler}"},
        )
        assert first.status_code == 200, first.text

        second = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": "Continue after fallback compaction."},
        )
        assert second.status_code == 200, second.text
        assert len(compressor.recorded_messages) == 1
        second_input = tutor.recorded_messages[-1]
        summary_content = str(second_input[0].content)
        assert summary_content.count("## Compacted Conversation Working Memory") == 1
        summary_body = summary_content.split("\n\n", 1)[1]
        assert len(summary_body) <= 80 * 4
        assert "Deterministic fallback recap" in summary_body
        assert "FALLBACK_OLD_MARKER" in summary_body
        assert "FALLBACK_TAIL_MUST_BE_TRUNCATED" not in summary_body
        assert summary_body.endswith("…")
        joined = "\n".join(str(message.content) for message in second_input)
        assert "Continue after fallback compaction." in joined
        assert "FALLBACK_TAIL_MUST_BE_TRUNCATED" not in joined

        turns = client.get(f"/api/sessions/{sid}/turns").json()["turns"]
        assert len(turns) == 4
        assert "FALLBACK_TAIL_MUST_BE_TRUNCATED" in turns[0]["content"]

        third = client.post(
            "/api/chat/stream",
            json={
                "session_id": sid,
                "message": "FOLD_OLD_MARKER "
                + " ".join(f"folddetail{i}" for i in range(950)),
            },
        )
        assert third.status_code == 200, third.text
        assert len(compressor.recorded_messages) == 2
        folded_content = str(tutor.recorded_messages[-1][0].content)
        folded_body = folded_content.split("\n\n", 1)[1]
        assert len(folded_body) <= 80 * 4
        assert folded_body.count("Deterministic fallback recap") == 1
        assert folded_body.count("## Current lesson position") == 1
        assert "## Previous working memory" not in folded_body
        assert "folddetail900" not in folded_body
        turns_after_fold = client.get(f"/api/sessions/{sid}/turns").json()["turns"]
        assert len(turns_after_fold) == 6
        assert turns_after_fold[2]["content"] == "Continue after fallback compaction."
        assert "FOLD_OLD_MARKER" in turns_after_fold[4]["content"]


def test_generated_summary_respects_summary_cap_policy_override(
    temp_db_paths: dict[str, Path],
) -> None:
    filler = " ".join(f"summarycap{i}" for i in range(800))
    tutor = FakeCompactionModel(reply_text="Tutor reply.")
    compressor = FakeCompactionModel(
        reply_text=(
            "## Current lesson position\n"
            + "Generated detail marker. " * 180
            + "GENERATED_TAIL_MARKER"
        )
    )

    def factory(provider: Any, model_id: str, *, session_id: str | None = None):
        if session_id and str(session_id).endswith(":compaction"):
            return compressor
        return tutor

    app = create_app()
    app.state.model_factory = factory
    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        updated = client.put(
            "/api/settings/policy",
            json={
                "compaction": {
                    "trigger_input_tokens": 1_000,
                    "reserved_output_tokens": 2_048,
                    "keep_recent_turns": 3,
                    "summary_max_tokens": 40,
                }
            },
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["compaction"]["summary_max_tokens"] == 40
        sid = _create_session(client)

        first = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": f"Long first turn: {filler}"},
        )
        assert first.status_code == 200, first.text
        assert compressor.recorded_messages == []

        second = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": "Continue after long turn."},
        )
        assert second.status_code == 200, second.text
        assert len(compressor.recorded_messages) == 1
        second_input = tutor.recorded_messages[-1]
        assert getattr(second_input[0], "type", "") == "system"
        summary_content = str(second_input[0].content)
        assert summary_content.count("## Compacted Conversation Working Memory") == 1
        summary_body = summary_content.split("\n\n", 1)[1]
        assert len(summary_body) <= 40 * 4
        assert summary_body.startswith("## Current lesson position")
        assert summary_body.endswith("…")
        assert "Generated detail marker." in summary_body
        assert "GENERATED_TAIL_MARKER" not in summary_body
        joined = "\n".join(str(message.content) for message in second_input)
        assert "Continue after long turn." in joined

        turns = client.get(f"/api/sessions/{sid}/turns").json()["turns"]
        assert len(turns) == 4
        assert filler in turns[0]["content"]
        assert turns[2]["content"] == "Continue after long turn."


@pytest.mark.parametrize("summary_max_tokens", [None, 1_000_000])
def test_compaction_bounds_summary_by_input_budget_at_minimum_trigger_with_default_and_large_caps(
    temp_db_paths: dict[str, Path],
    summary_max_tokens: int | None,
) -> None:
    first_message = "FIRST_TURN_MARKER " + " ".join(
        f"firstturn{i}" for i in range(900)
    )
    active_message = (
        "ACTIVE_TURN_START "
        + " ".join(f"active{i}" for i in range(80))
        + " ACTIVE_TURN_END"
    )
    long_generated_summary = (
        "## Current lesson position\n"
        "SUMMARY_HEAD_MARKER "
        + "Generated compaction detail. " * 300
        + "SUMMARY_TAIL_MUST_NOT_APPEAR"
    )
    tutor = FakeCompactionModel(reply_text="Bounded reply.")
    compressor = FakeCompactionModel(reply_text=long_generated_summary)

    def factory(provider: Any, model_id: str, *, session_id: str | None = None):
        if session_id and str(session_id).endswith(":compaction"):
            return compressor
        return tutor

    app = create_app()
    app.state.model_factory = factory
    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        payload: dict[str, Any] = {"trigger_input_tokens": 1_000}
        if summary_max_tokens is not None:
            payload["summary_max_tokens"] = summary_max_tokens
        updated = client.put("/api/settings/policy", json={"compaction": payload})
        assert updated.status_code == 200, updated.text
        expected_cap = 1_024 if summary_max_tokens is None else summary_max_tokens
        assert updated.json()["compaction"]["summary_max_tokens"] == expected_cap
        sid = _create_session(client)

        first = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": first_message},
        )
        assert first.status_code == 200, first.text
        assert compressor.recorded_messages == []

        second = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": active_message},
        )
        assert second.status_code == 200, second.text
        assert len(compressor.recorded_messages) == 1
        compaction_prompt = "\n".join(
            str(message.content) for message in compressor.recorded_messages[0]
        )
        assert "FIRST_TURN_MARKER" in compaction_prompt
        assert "ACTIVE_TURN_START" not in compaction_prompt

        second_input = tutor.recorded_messages[-1]
        joined = "\n".join(str(message.content) for message in second_input)
        assert len(joined) <= 1_000 * 4
        assert "SUMMARY_HEAD_MARKER" in joined
        assert "SUMMARY_TAIL_MUST_NOT_APPEAR" not in joined
        assert any(
            getattr(message, "type", "") == "human"
            and str(message.content) == active_message
            for message in second_input
        )
        assert "FIRST_TURN_MARKER" not in joined

        turns = client.get(f"/api/sessions/{sid}/turns").json()["turns"]
        assert [turn["content"] for turn in turns] == [
            first_message,
            "Bounded reply.",
            active_message,
            "Bounded reply.",
        ]


def test_summary_cap_uses_remaining_budget_after_retained_turns_and_tool_schema(
    temp_db_paths: dict[str, Path],
) -> None:
    from langchain_core.tools import StructuredTool

    def lookup_reference(topic: str) -> str:
        """Look up a reference fact for the current lesson."""
        return topic

    large_schema_tool = StructuredTool.from_function(
        lookup_reference,
        name="large_schema_tool",
        description=(
            "Look up a reference fact for the current lesson. "
            + ("schema detail word " * 60)
        ),
    )
    first_message = "TURN1_OLD_MARKER " + " ".join(f"old{i}" for i in range(230))
    recent_message = "TURN2_RECENT_MARKER " + " ".join(
        f"recent{i}" for i in range(85)
    )
    active_message = "TURN3_ACTIVE_MARKER " + " ".join(
        f"active{i}" for i in range(150)
    )
    long_generated_summary = (
        "## Current lesson position\n"
        "SUMMARY_HEAD_MARKER "
        + "Generated compaction detail. " * 120
        + "SUMMARY_TAIL_MUST_NOT_APPEAR"
    )
    tutor = FakeCompactionModel(reply_text="Bounded reply.")
    compressor = FakeCompactionModel(reply_text=long_generated_summary)

    def factory(provider: Any, model_id: str, *, session_id: str | None = None):
        if session_id and str(session_id).endswith(":compaction"):
            return compressor
        return tutor

    app = create_app()
    app.state.model_factory = factory
    app.state.chat_tools = [large_schema_tool]
    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        _set_compaction_policy(
            client,
            keep_recent_turns=2,
            summary_max_tokens=1_000_000,
        )
        sid = _create_session(client)

        first = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": first_message},
        )
        assert first.status_code == 200, first.text
        assert compressor.recorded_messages == []

        second = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": recent_message},
        )
        assert second.status_code == 200, second.text
        assert compressor.recorded_messages == []

        third = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": active_message},
        )
        assert third.status_code == 200, third.text
        assert len(compressor.recorded_messages) == 1
        compaction_prompt = "\n".join(
            str(message.content) for message in compressor.recorded_messages[0]
        )
        assert "TURN1_OLD_MARKER" in compaction_prompt
        assert "TURN2_RECENT_MARKER" not in compaction_prompt
        assert "TURN3_ACTIVE_MARKER" not in compaction_prompt

        # Retained recent/active turns plus the bound tool schema leave 39 of
        # the 1,000-token budget for the summary, below a quarter of the cap.
        third_input = tutor.recorded_messages[-1]
        summary_message = next(
            message
            for message in third_input
            if getattr(message, "type", "") == "system"
            and "## Compacted Conversation Working Memory" in str(message.content)
        )
        summary_body = str(summary_message.content).split("\n\n", 1)[1]
        assert summary_body.startswith("## Current lesson position")
        assert "SUMMARY_HEAD_MARKER" in summary_body
        assert "SUMMARY_TAIL_MUST_NOT_APPEAR" not in summary_body
        assert len(summary_body) <= 39 * 4
        assert any(
            getattr(message, "type", "") == "human"
            and str(message.content) == recent_message
            for message in third_input
        )
        assert any(
            getattr(message, "type", "") == "human"
            and str(message.content) == active_message
            for message in third_input
        )
        joined = "\n".join(str(message.content) for message in third_input)
        assert "TURN1_OLD_MARKER" not in joined

        turns = client.get(f"/api/sessions/{sid}/turns").json()["turns"]
        assert [turn["content"] for turn in turns] == [
            first_message,
            "Bounded reply.",
            recent_message,
            "Bounded reply.",
            active_message,
            "Bounded reply.",
        ]


def test_unavoidable_overrun_preserves_memory_and_active_recent_turns(
    temp_db_paths: dict[str, Path],
) -> None:
    first_message = "FIRST_OVERRUN_TURN " + " ".join(
        f"firstoverrun{i}" for i in range(900)
    )
    recent_message = "SECOND_RECENT_TURN_MARKER " + " ".join(
        f"recentkeep{i}" for i in range(10)
    )
    active_message = "THIRD_ACTIVE_TURN_MARKER " + " ".join(
        f"activeoverrun{i}" for i in range(40)
    )
    memory_summary = (
        "## Current lesson position\n"
        + "Ongoing context detail. " * 20
        + "OVERRUN_MEMORY_SURVIVES"
    )
    tutor = FakeCompactionModel(reply_text="Bounded reply.")
    overrun_model = FakeCompactionModel(
        reply_text="Overrun reply.",
        max_input_tokens=120,
    )
    compressor = FakeCompactionModel(reply_text=memory_summary)

    def factory(provider: Any, model_id: str, *, session_id: str | None = None):
        if session_id and str(session_id).endswith(":compaction"):
            return compressor
        if model_id == "overrun-model":
            return overrun_model
        return tutor

    app = create_app()
    app.state.model_factory = factory
    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        _set_compaction_policy(
            client,
            keep_recent_turns=1,
            summary_max_tokens=1_024,
        )
        sid = _create_session(client)

        first = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": first_message},
        )
        assert first.status_code == 200, first.text
        second = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": recent_message},
        )
        assert second.status_code == 200, second.text
        assert len(compressor.recorded_messages) == 1

        third = client.post(
            "/api/chat/stream",
            json={
                "session_id": sid,
                "message": active_message,
                "model_id": "overrun-model",
            },
        )
        assert third.status_code == 200, third.text
        assert len(compressor.recorded_messages) == 2
        second_compaction_prompt = "\n".join(
            str(message.content) for message in compressor.recorded_messages[1]
        )
        assert "OVERRUN_MEMORY_SURVIVES" in second_compaction_prompt
        assert "SECOND_RECENT_TURN_MARKER" in second_compaction_prompt

        third_input = overrun_model.recorded_messages[-1]
        joined = "\n".join(str(message.content) for message in third_input)
        assert "OVERRUN_MEMORY_SURVIVES" in joined
        assert "## Compacted Conversation Working Memory" in joined
        assert any(
            getattr(message, "type", "") == "human"
            and str(message.content) == active_message
            for message in third_input
        )

        turns = client.get(f"/api/sessions/{sid}/turns").json()["turns"]
        assert [turn["content"] for turn in turns] == [
            first_message,
            "Bounded reply.",
            recent_message,
            "Bounded reply.",
            active_message,
            "Overrun reply.",
        ]


def test_recent_turns_are_retained_when_policy_overrides_trigger_compaction(
    temp_db_paths: dict[str, Path],
) -> None:
    def filler(marker: str) -> str:
        return f"{marker} " + " ".join(f"{marker.lower()}{i}" for i in range(110))

    tutor = ScriptedCompactionModel(
        script=[
            {"content": "Reply one."},
            {"content": "Reply two."},
            {"content": "Reply three."},
            {"content": "Reply four."},
            {"content": "Reply five."},
        ]
    )
    compressor = FakeCompactionModel(
        reply_text="## Current lesson position\nWorking memory keeps recent turns."
    )

    def factory(provider: Any, model_id: str, *, session_id: str | None = None):
        if session_id and str(session_id).endswith(":compaction"):
            return compressor
        return tutor

    app = create_app()
    app.state.model_factory = factory
    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        updated = client.put(
            "/api/settings/policy",
            json={
                "compaction": {
                    "trigger_input_tokens": 1_000,
                    "reserved_output_tokens": 2_048,
                    "keep_recent_turns": 2,
                    "summary_max_tokens": 120,
                }
            },
        )
        assert updated.status_code == 200, updated.text
        policy = client.get("/api/settings/policy").json()["compaction"]
        assert policy["trigger_input_tokens"] == 1_000
        assert policy["keep_recent_turns"] == 2
        assert policy["summary_max_tokens"] == 120
        sid = _create_session(client)

        messages = [
            "TURN1_MARKER " + filler("TURN1"),
            "TURN2_MARKER " + filler("TURN2"),
            "TURN3_MARKER " + filler("TURN3"),
            "TURN4_MARKER " + filler("TURN4"),
            "TURN5_MARKER " + filler("TURN5"),
        ]
        for message in messages[:4]:
            resp = client.post("/api/chat/stream", json={"session_id": sid, "message": message})
            assert resp.status_code == 200, resp.text
            assert compressor.recorded_messages == []
        assert len(tutor.recorded_messages) == 4

        fifth = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": messages[4]},
        )
        assert fifth.status_code == 200, fifth.text
        assert len(compressor.recorded_messages) == 1
        compaction_prompt = "\n".join(
            str(message.content) for message in compressor.recorded_messages[0]
        )
        assert "TURN1_MARKER" in compaction_prompt
        assert "TURN2_MARKER" in compaction_prompt
        assert "TURN3_MARKER" in compaction_prompt
        assert "TURN4_MARKER" not in compaction_prompt
        assert "TURN5_MARKER" not in compaction_prompt

        last_input = tutor.recorded_messages[-1]
        joined = "\n".join(str(message.content) for message in last_input)
        assert joined.count("Compacted Conversation Working Memory") == 1
        assert "Working memory keeps recent turns." in joined
        assert "TURN4_MARKER" in joined
        assert "Reply four." in joined
        assert "TURN5_MARKER" in joined
        assert "TURN1_MARKER" not in joined
        assert "Reply one." not in joined
        assert "TURN2_MARKER" not in joined
        assert "TURN3_MARKER" not in joined

        turns = client.get(f"/api/sessions/{sid}/turns").json()["turns"]
        assert [turn["content"] for turn in turns] == [
            messages[0],
            "Reply one.",
            messages[1],
            "Reply two.",
            messages[2],
            "Reply three.",
            messages[3],
            "Reply four.",
            messages[4],
            "Reply five.",
        ]


def test_repeated_compaction_is_duplicate_free_and_keeps_learn_frozen_prefix_and_transcript(
    temp_db_paths: dict[str, Path],
) -> None:
    from contextlib import closing
    import json as _json

    from app.db import connect_db
    from spec5_support import seed_active_pack
    from study_support import FakeStudyModel

    tutor = FakeStudyModel(
        reply_text="Grounded reply.",
        scripted_tool_calls=[
            {
                "id": "call-compaction-anchor",
                "name": "save_teaching_anchor",
                "args": {
                    "subtopic_id": "db.mvcc",
                    "title": "Compaction Stability Anchor",
                    "scenario": "Snapshot example.",
                    "explanation_hook": "Stable head.",
                    "mental_model": "Frozen system bytes.",
                },
            }
        ],
    )
    compressor = FakeCompactionModel(
        reply_text="## Current lesson position\nWorking memory vN retained row versions."
    )

    def factory(provider: Any, model_id: str, *, session_id: str | None = None):
        if session_id and str(session_id).endswith(":verification"):
            return FakeCompactionModel(
                reply_text='{"status": "verified", "note": "Grounded.", "claim_id": null, "source_ids": [], "locator": null, "pointer": null}'
            )
        if session_id and str(session_id).endswith(":compaction"):
            return compressor
        return tutor

    app = create_app()
    app.state.model_factory = factory
    db_path = temp_db_paths["workbench_db"]
    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(db_path)
        _set_compaction_policy(client, summary_max_tokens=120)
        sid = _create_session(client, mode="learn", targets=["db.mvcc"])
        with closing(connect_db(db_path)) as con:
            row = con.execute(
                "SELECT data_json FROM sessions WHERE id = ?",
                (sid,),
            ).fetchone()
        stored_prefix = _json.loads(row["data_json"])["frozen_session_prefix"]["text"]

        def learn_calls() -> list[list[Any]]:
            return [
                messages
                for messages in tutor.recorded_messages
                if messages
                and "You are the `learn`" in str(messages[0].content)
            ]

        first = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": "First lesson turn about MVCC."},
        )
        assert first.status_code == 200, first.text
        parse_sse(first.text)
        assert len(compressor.recorded_messages) == 0
        assert len(learn_calls()) == 2
        tutor.scripted_tool_calls = []

        for message in (
            "Second lesson turn about write skew.",
            "Third lesson turn about snapshots.",
            "Fourth lesson turn about isolation.",
        ):
            resp = client.post(
                "/api/chat/stream",
                json={"session_id": sid, "message": message},
            )
            assert resp.status_code == 200, resp.text
            parse_sse(resp.text)

        assert len(compressor.recorded_messages) == 3
        calls = learn_calls()
        assert len(calls) == 5
        assert all(str(messages[0].content) == stored_prefix for messages in calls)
        assert all(
            "## Compacted Conversation Working Memory" not in str(item.content)
            for messages in calls[:2]
            for item in messages
        )
        for messages in calls[2:]:
            assert sum(
                1
                for item in messages
                if getattr(item, "type", "") == "system"
                and "## Compacted Conversation Working Memory" in str(item.content)
            ) == 1

        last_input = calls[-1]
        last_text = "\n".join(str(message.content) for message in last_input)
        assert last_text.count("## Compacted Conversation Working Memory") == 1
        assert last_text.count("Working memory vN retained row versions.") == 1
        assert "Fourth lesson turn about isolation." in last_text
        assert "First lesson turn about MVCC." not in last_text
        assert "Second lesson turn about write skew." not in last_text
        assert "Third lesson turn about snapshots." not in last_text

        # Later compactions fold the previous summary rather than duplicating it.
        second_prompt = "\n".join(
            str(message.content) for message in compressor.recorded_messages[1]
        )
        assert "Existing working memory:" in second_prompt
        assert "Working memory vN retained row versions." in second_prompt
        assert "Second lesson turn about write skew." in second_prompt
        assert "First lesson turn about MVCC." not in second_prompt

        with closing(connect_db(db_path)) as con:
            row = con.execute(
                "SELECT data_json FROM sessions WHERE id = ?",
                (sid,),
            ).fetchone()
        assert _json.loads(row["data_json"])["frozen_session_prefix"]["text"] == stored_prefix

        turns = client.get(f"/api/sessions/{sid}/turns").json()["turns"]
        assert len(turns) == 8
        assert turns[0]["content"] == "First lesson turn about MVCC."
        assert turns[2]["content"] == "Second lesson turn about write skew."
        assert turns[4]["content"] == "Third lesson turn about snapshots."
        assert turns[6]["content"] == "Fourth lesson turn about isolation."


def test_compaction_keeps_transient_tail_correction_outside_active_turn_compaction(
    temp_db_paths: dict[str, Path],
) -> None:
    from contextlib import closing

    from app.db import connect_db, dump_json, load_json
    from spec5_support import seed_active_pack
    from study_support import FakeStudyModel

    tutor = FakeStudyModel(reply_text="Grounded reply.")
    compressor = FakeCompactionModel(
        reply_text="## Current lesson position\nFolded only the first completed turn."
    )

    def factory(provider: Any, model_id: str, *, session_id: str | None = None):
        if session_id and str(session_id).endswith(":verification"):
            return FakeCompactionModel(
                reply_text='{"status": "verified", "note": "Grounded.", "claim_id": null, "source_ids": [], "locator": null, "pointer": null}'
            )
        if session_id and str(session_id).endswith(":compaction"):
            return compressor
        return tutor

    app = create_app()
    app.state.model_factory = factory
    db_path = temp_db_paths["workbench_db"]
    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(db_path)
        _set_compaction_policy(client, summary_max_tokens=120)
        sid = _create_session(client, mode="learn", targets=["db.mvcc"])
        with closing(connect_db(db_path)) as con:
            row = con.execute(
                "SELECT data_json FROM sessions WHERE id = ?",
                (sid,),
            ).fetchone()
        stored_prefix = load_json(row["data_json"], {})["frozen_session_prefix"]["text"]

        first = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": "First lesson question."},
        )
        assert first.status_code == 200, first.text
        parse_sse(first.text)
        with closing(connect_db(db_path)) as con:
            row = con.execute(
                "SELECT data_json FROM sessions WHERE id = ?",
                (sid,),
            ).fetchone()
            data = load_json(row["data_json"], {})
            data["verification_pointers"] = [
                {
                    "id": "ptr-tail-active",
                    "status": "correction_needed",
                    "note": "Clarify the source boundary.",
                    "pointer": "TAIL_POINTER_TEXT",
                    "claim_id": "c1",
                    "source_ids": ["src-pg-docs"],
                }
            ]
            con.execute(
                "UPDATE sessions SET data_json = ? WHERE id = ?",
                (dump_json(data), sid),
            )
            con.commit()

        second = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": "Turn two active question."},
        )
        assert second.status_code == 200, second.text
        parse_sse(second.text)
        assert len(compressor.recorded_messages) == 1
        compaction_prompt = "\n".join(
            str(message.content) for message in compressor.recorded_messages[0]
        )
        assert "First lesson question." in compaction_prompt
        assert "Turn two active question." not in compaction_prompt
        assert "TAIL_POINTER_TEXT" not in compaction_prompt

        calls = [
            messages
            for messages in tutor.recorded_messages
            if messages and "You are the `learn`" in str(messages[0].content)
        ]
        assert len(calls) == 2
        second_call = calls[1]
        assert str(second_call[0].content) == stored_prefix
        second_text = "\n".join(str(message.content) for message in second_call)
        assert "## Compacted Conversation Working Memory" in second_text
        assert "Turn two active question." in second_text
        assert "TAIL_POINTER_TEXT" in str(second_call[-1].content)
        assert str(second_call[-1].content) != "Turn two active question."


def test_compaction_policy_config_and_max_input_limit_are_honored(
    temp_db_paths: dict[str, Path],
) -> None:
    filler = " ".join(f"limit{i}" for i in range(700))
    tutor = FakeCompactionModel(reply_text="Bounded reply.")
    tutor.max_input_tokens = 120
    compressor = FakeCompactionModel(
        reply_text="## Current lesson position\nPolicy-configured and model-limited compaction."
    )

    def factory(provider: Any, model_id: str, *, session_id: str | None = None):
        if session_id and str(session_id).endswith(":compaction"):
            return compressor
        return tutor

    app = create_app()
    app.state.model_factory = factory
    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        _set_compaction_policy(client, keep_recent_turns=2)
        sid = _create_session(client)

        first = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": f"First limited turn: {filler}"},
        )
        assert first.status_code == 200, first.text
        assert compressor.recorded_messages == []

        second = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": "Second limited turn."},
        )
        assert second.status_code == 200, second.text
        assert len(compressor.recorded_messages) == 1
        assert "Policy-configured and model-limited compaction." in "\n".join(
            str(message.content) for message in tutor.recorded_messages[-1]
        )
        assert "First limited turn" not in "\n".join(
            str(message.content) for message in tutor.recorded_messages[-1]
        )


def test_learn_compaction_keeps_system_topic_context_tools_and_transcript(
    temp_db_paths: dict[str, Path],
) -> None:
    tutor = FakeCompactionModel(
        reply_text="Learn reply.",
        usage_metadata_field={"input_tokens": 1500, "output_tokens": 30, "total_tokens": 1530},
    )
    compressor = FakeCompactionModel(
        reply_text="## Current lesson position\nLearn working memory keeps row versions."
    )

    def factory(provider: Any, model_id: str, *, session_id: str | None = None):
        if session_id and str(session_id).endswith(":verification"):
            return FakeCompactionModel(
                reply_text='{"status": "verified", "note": "Grounded.", "claim_id": null, "source_ids": [], "locator": null, "pointer": null}'
            )
        if session_id and str(session_id).endswith(":compaction"):
            return compressor
        return tutor

    app = create_app()
    app.state.model_factory = factory
    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        from spec5_support import seed_active_pack

        seed_active_pack(temp_db_paths["workbench_db"])
        _set_compaction_policy(client)
        sid = _create_session(client, mode="learn", targets=["db.mvcc"])

        first = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": "Teach me MVCC step by step."},
        )
        assert first.status_code == 200, first.text
        first_input = tutor.recorded_messages[0]
        assert any(
            "Frozen Session Context" in str(message.content)
            and "You are the `learn`" in str(message.content)
            for message in first_input
        )
        first_tool_count = tutor.bound_tool_counts[0]
        assert first_tool_count > 0

        second = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": "Give me the write skew example."},
        )
        assert second.status_code == 200, second.text
        assert len(compressor.recorded_messages) == 1
        second_input = tutor.recorded_messages[-1]
        system_text = "\n".join(
            str(message.content)
            for message in second_input
            if getattr(message, "type", "") == "system" and "You are the `learn`" in str(message.content)
        )
        assert "Frozen Session Context" in system_text
        assert "MVCC keeps row versions with transaction IDs" in system_text
        joined = "\n".join(str(message.content) for message in second_input)
        assert "Learn working memory keeps row versions." in joined
        assert "Teach me MVCC step by step." not in joined
        assert "Give me the write skew example." in joined
        assert tutor.bound_tool_counts[-1] == first_tool_count
        assert any(getattr(message, "type", "") == "tool" for message in compressor.recorded_messages[0]) is False

        turns = client.get(f"/api/sessions/{sid}/turns").json()["turns"]
        assert turns[0]["content"] == "Teach me MVCC step by step."
        assert turns[1]["content"] == "Learn reply."
        assert turns[2]["content"] == "Give me the write skew example."
        usage = client.get(f"/api/sessions/{sid}/usage").json()
        assert any(
            group["role"] == "compaction" and group["kind"] == "background"
            for group in usage["groups"]
        )
