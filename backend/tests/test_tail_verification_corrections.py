"""HTTP/SSE tests for cache-safe verification corrections at the input tail (#94)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import closing
import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from pydantic import Field

from app.db import connect_db, dump_json, load_json
from app.main import create_app
from spec5_support import (
    parse_sse as _parse_sse,
    seed_active_pack as _seed_active_pack,
    seed_provider as _seed_provider,
    seed_subject_curriculum as _seed_subject_curriculum,
)


class RecordingLearnModel(BaseChatModel):
    replies: list[str] = Field(default_factory=list)
    recorded_messages: list[list[BaseMessage]] = Field(default_factory=list)
    fail: bool = False
    tool_call_once: dict[str, Any] | None = None

    @property
    def _llm_type(self) -> str:
        return "recording-learn"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "RecordingLearnModel":
        return self.model_copy()

    def _reply_for(self) -> AIMessage:
        idx = min(len(self.recorded_messages) - 1, max(0, len(self.replies) - 1))
        reply = self.replies[idx] if self.replies else "Grounded explanation."
        if self.tool_call_once is not None and len(self.recorded_messages) == 2:
            return AIMessage(
                content="Saving study artifact before answering.",
                tool_calls=[dict(self.tool_call_once)],
            )
        return AIMessage(content=reply)

    def _record_and_build(self, messages: list[BaseMessage]) -> AIMessage:
        self.recorded_messages.append(list(messages))
        if self.fail:
            raise RuntimeError("Provider rate limit exceeded (429)")
        return self._reply_for()

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        msg = self._record_and_build(messages)
        return ChatResult(generations=[ChatGeneration(message=msg)])

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        msg = self._record_and_build(messages)
        if msg.tool_calls:
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content=msg.content,
                    tool_call_chunks=[
                        {
                            "name": call["name"],
                            "args": json.dumps(call["args"]),
                            "id": call["id"],
                            "index": index,
                        }
                        for index, call in enumerate(msg.tool_calls)
                    ],
                )
            )
        else:
            yield ChatGenerationChunk(message=AIMessageChunk(content=str(msg.content)))


class RecordingVerifierModel(BaseChatModel):
    payloads: list[dict[str, Any]] = Field(default_factory=list)
    recorded_messages: list[list[BaseMessage]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "recording-verifier"

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.recorded_messages.append(list(messages))
        idx = min(len(self.recorded_messages) - 1, max(0, len(self.payloads) - 1))
        payload = self.payloads[idx] if self.payloads else {"status": "verified", "note": "ok"}
        return ChatResult(
            generations=[ChatGeneration(message=AIMessage(content=json.dumps(payload)))]
        )


def _make_factory(learn: RecordingLearnModel, verifier: RecordingVerifierModel):
    def model_factory(provider: Any, model_id: str, *, session_id: str | None = None):
        if session_id and str(session_id).endswith(":verification"):
            return verifier
        return learn

    return model_factory


def _create_session(client: TestClient, *, mode: str = "learn") -> str:
    response = client.post(
        "/api/sessions",
        json={
            "subject_id": "db",
            "mode": mode,
            "targets": ["db.mvcc"],
            "provider_id": "openai",
            "model_id": "gpt-4o-mini",
        },
    )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def _transcript_messages(messages: list[BaseMessage]) -> list[BaseMessage]:
    return list(messages[1:])


def _stored_session_data(db_path: Path, session_id: str) -> dict[str, Any]:
    with closing(connect_db(db_path)) as con:
        row = con.execute(
            "SELECT data_json FROM sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
    assert row is not None
    return load_json(row["data_json"], {})


def _save_session_data(db_path: Path, session_id: str, data: dict[str, Any]) -> None:
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute(
                "UPDATE sessions SET data_json = ? WHERE id = ?",
                (dump_json(data), session_id),
            )


def test_correction_turn_sends_pointer_as_transient_tail_with_constant_prefix(
    temp_db_paths: dict[str, Path],
) -> None:
    pointer_text = "Address the uncommitted-writes claim in your next turn."
    learn = RecordingLearnModel(
        replies=[
            "MVCC lets readers see uncommitted writes from concurrent transactions.",
            "Corrected: MVCC readers only see rows visible in their transaction snapshot.",
            "Continuing with the corrected explanation.",
        ]
    )
    verifier = RecordingVerifierModel(
        payloads=[
            {
                "status": "correction_needed",
                "note": "Readers never see uncommitted writes.",
                "claim_id": "c1",
                "source_ids": ["src-pg-docs"],
                "pointer": pointer_text,
            },
            {"status": "verified", "note": "Corrected."},
        ]
    )
    app = create_app()
    app.state.model_factory = _make_factory(learn, verifier)
    db_path = temp_db_paths["workbench_db"]

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(db_path)
        session_id = _create_session(client)

        first = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Teach MVCC"},
        )
        assert first.status_code == 200, first.text
        _parse_sse(first.text)
        assert len(learn.recorded_messages) == 1
        prefix = str(learn.recorded_messages[0][0].content)
        stored_prefix = _stored_session_data(db_path, session_id)["frozen_session_prefix"]
        assert stored_prefix["text"] == prefix
        assert pointer_text not in prefix

        second = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Clarify visibility."},
        )
        assert second.status_code == 200, second.text
        _parse_sse(second.text)
        assert len(learn.recorded_messages) == 2
        correction_call = learn.recorded_messages[1]

        # The leading frozen prefix stays byte-identical and contains no correction.
        assert correction_call[0].type == "system"
        assert str(correction_call[0].content) == prefix
        assert pointer_text not in str(correction_call[0].content)

        # The pointer is transient trailing input after the stored conversation.
        tail = correction_call[-1]
        assert tail.type != "system"
        assert pointer_text in str(tail.content)
        transcript = _transcript_messages(correction_call)
        assert [message.type for message in transcript] == [
            "human",
            "ai",
            "human",
            "human",
        ]
        assert [str(message.content) for message in transcript[:-1]] == [
            "Teach MVCC",
            learn.replies[0],
            "Clarify visibility.",
        ]
        assert "Address the uncommitted-writes claim" not in "".join(
            str(message.content) for message in transcript[:-1]
        )

        # Stored prefix and persisted transcript are not mutated by the transient tail.
        data_after = _stored_session_data(db_path, session_id)
        assert data_after["frozen_session_prefix"]["text"] == prefix
        assert not data_after.get("verification_pointers")
        turns = client.get(f"/api/sessions/{session_id}/turns").json()["turns"]
        assert all(
            pointer_text not in str(turn.get("content") or "") for turn in turns
        )
        assert all(
            "Source-Material" not in str(turn.get("content") or "") for turn in turns
        )
    # Reload app against the same temporary databases; consumed pointer stays absent.
    app2 = create_app()
    app2.state.model_factory = _make_factory(learn, verifier)
    with TestClient(app2) as client2:
        third = client2.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Continue."},
        )
        assert third.status_code == 200, third.text
        _parse_sse(third.text)
        third_call = learn.recorded_messages[-1]
        assert str(third_call[0].content) == prefix
        assert pointer_text not in "\n".join(str(message.content) for message in third_call)


def test_correction_stays_in_transient_tail_across_tool_loop_with_constant_prefix(
    temp_db_paths: dict[str, Path],
) -> None:
    pointer_text = "Address the uncommitted-writes claim in your next turn."
    learn = RecordingLearnModel(
        replies=["First reply.", "Corrected reply."],
        tool_call_once={
            "id": "call-tail-anchor",
            "name": "save_teaching_anchor",
            "args": {
                "subtopic_id": "db.mvcc",
                "title": "Tail Stability Anchor",
                "scenario": "Snapshot example.",
                "explanation_hook": "Stable head.",
                "mental_model": "Transient tail.",
            },
        },
    )
    verifier = RecordingVerifierModel(
        payloads=[
            {
                "status": "correction_needed",
                "note": "Readers never see uncommitted writes.",
                "claim_id": "c1",
                "source_ids": ["src-pg-docs"],
                "pointer": pointer_text,
            },
            {"status": "verified", "note": "Corrected."},
        ]
    )
    app = create_app()
    app.state.model_factory = _make_factory(learn, verifier)
    db_path = temp_db_paths["workbench_db"]

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(db_path)
        session_id = _create_session(client)
        first = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Teach MVCC"},
        )
        assert first.status_code == 200, first.text
        _parse_sse(first.text)
        prefix = str(learn.recorded_messages[0][0].content)

        second = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Correct it and save the anchor."},
        )
        assert second.status_code == 200, second.text
        events = _parse_sse(second.text)
        assert any(
            name == "tool:end" and data.get("name") == "save_teaching_anchor"
            for name, data in events
        )
        assert len(learn.recorded_messages) == 3
        loop_calls = learn.recorded_messages[1:]
        for call in loop_calls:
            assert str(call[0].content) == prefix
            assert pointer_text not in str(call[0].content)
            assert pointer_text in str(call[-1].content)
            assert call[-1].type != "system"
        assert "verification_pointers" not in _stored_session_data(db_path, session_id)
        turns = client.get(f"/api/sessions/{session_id}/turns").json()["turns"]
        assert all(
            pointer_text not in str(turn.get("content") or "") for turn in turns
        )


def test_multiple_pointers_format_deterministically_and_consume_after_successful_call(
    temp_db_paths: dict[str, Path],
) -> None:
    learn = RecordingLearnModel(
        replies=[
            "First reply.",
            "Second reply.",
            "Third reply.",
        ]
    )
    verifier = RecordingVerifierModel(payloads=[{"status": "verified", "note": "ok"}])
    app = create_app()
    app.state.model_factory = _make_factory(learn, verifier)
    db_path = temp_db_paths["workbench_db"]

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(db_path)
        session_id = _create_session(client)
        prefix = str(
            _stored_session_data(db_path, session_id)["frozen_session_prefix"]["text"]
        )

        points = [
            {
                "id": "ptr-1",
                "status": "caution",
                "note": "Clarify the snapshot boundary.",
                "pointer": "CAUTION_POINTER_ONE",
                "claim_id": "c1",
                "source_ids": ["src-pg-docs"],
                "locator": {"source_id": "src-pg-docs", "section": "13.1"},
            },
            {
                "id": "ptr-2",
                "status": "correction_needed",
                "note": "Correct the uncommitted-read claim.",
                "pointer": "CORRECTION_POINTER_TWO",
                "claim_id": "c1",
                "source_ids": ["src-pg-docs"],
            },
        ]
        data = _stored_session_data(db_path, session_id)
        data["verification_pointers"] = points
        _save_session_data(db_path, session_id, data)

        # Failed call leaves pointers pending while still sending the tail once.
        learn.fail = True
        failed = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "First attempt"},
        )
        assert failed.status_code == 200, failed.text
        failed_events = _parse_sse(failed.text)
        assert any(name == "error" for name, _ in failed_events)
        assert learn.recorded_messages
        failed_call = learn.recorded_messages[-1]
        assert str(failed_call[0].content) == prefix
        failed_tail = str(failed_call[-1].content)
        assert failed_tail.index("CAUTION_POINTER_ONE") < failed_tail.index(
            "CORRECTION_POINTER_TWO"
        )
        assert "knowledge pack" not in failed_tail.lower()
        assert "topic context" not in failed_tail.lower()
        assert "source material" in failed_tail.lower()
        assert _stored_session_data(db_path, session_id)["verification_pointers"] == points

        # Successful model call consumes all supplied pointers.
        learn.fail = False
        succeeded = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Second attempt"},
        )
        assert succeeded.status_code == 200, succeeded.text
        _parse_sse(succeeded.text)
        succeeded_call = learn.recorded_messages[-1]
        assert str(succeeded_call[0].content) == prefix
        succeeded_tail = str(succeeded_call[-1].content)
        assert succeeded_tail.index("CAUTION_POINTER_ONE") < succeeded_tail.index(
            "CORRECTION_POINTER_TWO"
        )
        assert "knowledge pack" not in succeeded_tail.lower()
        assert "topic context" not in succeeded_tail.lower()
        assert "verification_pointers" not in _stored_session_data(db_path, session_id)
        turns = client.get(f"/api/sessions/{session_id}/turns").json()["turns"]
        assert all(
            "CAUTION_POINTER_ONE" not in str(turn.get("content") or "")
            and "CORRECTION_POINTER_TWO" not in str(turn.get("content") or "")
            for turn in turns
        )

        # No pointer means no trailing block.
        follow_up = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Third prompt"},
        )
        assert follow_up.status_code == 200, follow_up.text
        _parse_sse(follow_up.text)
        third_call = learn.recorded_messages[-1]
        assert str(third_call[0].content) == prefix
        assert str(third_call[-1].content) == "Third prompt"
        assert "Source-Material Corrections" not in "\n".join(
            str(message.content) for message in third_call
        )


def test_synthesized_default_correction_wording_is_neutral_and_prefix_preserved(
    temp_db_paths: dict[str, Path],
) -> None:
    learn = RecordingLearnModel(replies=["First reply.", "Second reply."])
    verifier = RecordingVerifierModel(payloads=[{"status": "correction_needed"}])
    app = create_app()
    app.state.model_factory = _make_factory(learn, verifier)
    db_path = temp_db_paths["workbench_db"]

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(db_path)
        session_id = _create_session(client)
        first = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Teach MVCC"},
        )
        assert first.status_code == 200, first.text
        first_events = _parse_sse(first.text)
        verification = next(
            data for name, data in first_events if name == "verification"
        )
        assert verification["pointer"]
        prefix = str(learn.recorded_messages[0][0].content)

        second = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Address that."},
        )
        assert second.status_code == 200, second.text
        _parse_sse(second.text)
        correction_call = learn.recorded_messages[-1]
        assert str(correction_call[0].content) == prefix
        tail = str(correction_call[-1].content)
        assert verification["pointer"] in tail
        assert "knowledge pack" not in tail.lower()
        assert "topic context" not in tail.lower()


def test_revise_uses_transient_tail_for_pointer_and_consumes_without_prefix_mutation(
    temp_db_paths: dict[str, Path],
) -> None:
    learn = RecordingLearnModel(replies=["Revision reply.", "Follow-up revision."])
    verifier = RecordingVerifierModel(payloads=[{"status": "verified", "note": "ok"}])
    app = create_app()
    app.state.model_factory = _make_factory(learn, verifier)
    db_path = temp_db_paths["workbench_db"]

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(db_path)
        session_id = _create_session(client, mode="revise")
        stored = _stored_session_data(db_path, session_id)
        prefix = str(stored["frozen_session_prefix"]["text"])
        stored["verification_pointers"] = [
            {
                "id": "rev-ptr",
                "status": "correction_needed",
                "note": "Clarify revision wording.",
                "pointer": "REVISE_TAIL_POINTER",
                "claim_id": "c1",
                "source_ids": ["src-pg-docs"],
            }
        ]
        _save_session_data(db_path, session_id, stored)

        first = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Refresh MVCC."},
        )
        assert first.status_code == 200, first.text
        _parse_sse(first.text)
        first_call = learn.recorded_messages[-1]
        assert str(first_call[0].content) == prefix
        assert "REVISE_TAIL_POINTER" in str(first_call[-1].content)
        assert first_call[-1].type != "system"
        assert "REVISE_TAIL_POINTER" not in str(first_call[0].content)
        assert "verification_pointers" not in _stored_session_data(db_path, session_id)

        second = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "One more."},
        )
        assert second.status_code == 200, second.text
        _parse_sse(second.text)
        second_call = learn.recorded_messages[-1]
        assert str(second_call[0].content) == prefix
        assert "REVISE_TAIL_POINTER" not in "\n".join(
            str(message.content) for message in second_call
        )
