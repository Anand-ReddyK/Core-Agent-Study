"""HTTP/SSE regressions for Learn lifecycle, recovery and side-question envelope safety."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import closing
import json
from pathlib import Path
from typing import Any

import asyncio
import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.tools import tool
from pydantic import Field

from app.db import connect_db, load_json
from app.main import create_app
from spec5_support import seed_active_pack, seed_provider, seed_subject_curriculum
from study_support import FakeStudyModel, parse_sse


def _session_data(db_path: Path, session_id: str) -> dict[str, Any]:
    with closing(connect_db(db_path)) as con:
        row = con.execute(
            "SELECT data_json FROM sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
    assert row is not None
    data = load_json(row["data_json"], {})
    return data if isinstance(data, dict) else {}


def _create_learn_session(client: TestClient) -> str:
    resp = client.post(
        "/api/sessions",
        json={
            "subject_id": "db",
            "mode": "learn",
            "targets": ["db.mvcc"],
            "provider_id": "openai",
            "model_id": "gpt-4o-mini",
        },
    )
    assert resp.status_code == 201, resp.text
    return str(resp.json()["id"])


def _anchor_tool_call(call_id: str = "call-live-anchor") -> dict[str, Any]:
    return {
        "id": call_id,
        "name": "save_teaching_anchor",
        "args": {
            "subtopic_id": "db.mvcc",
            "title": "Ledger Editions",
            "scenario": "Append a new edition while old readers keep theirs.",
        },
    }


class _BlockingToolModel(BaseChatModel):
    """Run a verified tool write, then block while the next model call is live."""

    started: Any = None
    release: Any = None
    calls: list[list[BaseMessage]] = Field(default_factory=list)
    tool_calls_once: list[dict[str, Any]] = Field(default_factory=list)
    model_config = {"arbitrary_types_allowed": True}

    @property
    def _llm_type(self) -> str:
        return "blocking-tool-model"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "_BlockingToolModel":
        return self

    def _next_message(self, messages: list[BaseMessage]) -> AIMessage:
        self.calls.append(list(messages))
        if len(self.calls) == 1 and self.tool_calls_once:
            return AIMessage(
                content="Saving a teaching anchor.",
                tool_calls=list(self.tool_calls_once),
            )
        return AIMessage(content="Late reply that must not dispatch after stop.")

    def _generate(self, messages: list[BaseMessage], **kwargs: Any) -> ChatResult:
        raise NotImplementedError

    async def _produce(self, messages: list[BaseMessage]) -> AIMessage:
        message = self._next_message(messages)
        if len(self.calls) == 2:
            if self.started is not None:
                self.started.set()
            if self.release is not None:
                await self.release.wait()
        return message

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        message = await self._produce(messages)
        return ChatResult(generations=[ChatGeneration(message=message)])

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        message = await self._produce(messages)
        if message.tool_calls:
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content=message.content,
                    tool_call_chunks=[
                        {
                            "name": call["name"],
                            "args": json.dumps(call["args"]),
                            "id": call["id"],
                            "index": index,
                        }
                        for index, call in enumerate(message.tool_calls)
                    ],
                )
            )
        else:
            yield ChatGenerationChunk(message=AIMessageChunk(content=message.content))


class _StalledToolModel(BaseChatModel):
    """Write one verified milestone, then fail on the next model dispatch."""

    calls: list[list[BaseMessage]] = Field(default_factory=list)
    tool_calls_once: list[dict[str, Any]] = Field(default_factory=list)
    model_config = {"arbitrary_types_allowed": True}

    @property
    def _llm_type(self) -> str:
        return "stalled-tool-model"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "_StalledToolModel":
        return self

    def _next_message(self, messages: list[BaseMessage]) -> AIMessage:
        self.calls.append(list(messages))
        if len(self.calls) == 1 and self.tool_calls_once:
            return AIMessage(
                content="Saving a teaching anchor.",
                tool_calls=list(self.tool_calls_once),
            )
        raise RuntimeError("provider stream stalled")

    def _generate(self, messages: list[BaseMessage], **kwargs: Any) -> ChatResult:
        raise NotImplementedError

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        message = self._next_message(messages)
        return ChatResult(generations=[ChatGeneration(message=message)])

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        message = self._next_message(messages)
        if message.tool_calls:
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content=message.content,
                    tool_call_chunks=[
                        {
                            "name": call["name"],
                            "args": json.dumps(call["args"]),
                            "id": call["id"],
                            "index": index,
                        }
                        for index, call in enumerate(message.tool_calls)
                    ],
                )
            )
        else:
            yield ChatGenerationChunk(message=AIMessageChunk(content=message.content))


@pytest.mark.asyncio
async def test_learn_stop_delivers_cancel_envelope_and_rejects_resume(
    temp_db_paths: dict[str, Path],
) -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    model = _BlockingToolModel(
        started=started,
        release=release,
        tool_calls_once=[_anchor_tool_call()],
    )
    app = create_app()
    app.state.model_factory = lambda provider, model_id, session_id=None: model
    db_path = temp_db_paths["workbench_db"]

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            assert (
                await client.post(
                    "/api/providers",
                    json={
                        "id": "openai",
                        "name": "OpenAI",
                        "kind": "openai",
                        "api_key": "sk-test-live-lifecycle",
                        "default_model": "gpt-4o-mini",
                        "is_enabled": True,
                    },
                )
            ).status_code == 201
            assert (await client.post("/api/subjects", json={"id": "db", "title": "Databases"})).status_code == 201
            assert (
                await client.post(
                    "/api/curriculum/topics",
                    json={"id": "db.tx", "subject_id": "db", "title": "Transactions"},
                )
            ).status_code == 201
            assert (
                await client.post(
                    "/api/curriculum/subtopics",
                    json={
                        "id": "db.mvcc",
                        "subject_id": "db",
                        "topic_id": "db.tx",
                        "title": "MVCC Isolation",
                    },
                )
            ).status_code == 201
            seed_active_pack(db_path)
            session_id = (
                await client.post(
                    "/api/sessions",
                    json={
                        "subject_id": "db",
                        "mode": "learn",
                        "targets": ["db.mvcc"],
                        "provider_id": "openai",
                        "model_id": "gpt-4o-mini",
                    },
                )
            ).json()["id"]

            async def read_stream() -> str:
                chunks: list[str] = []
                async with client.stream(
                    "POST",
                    "/api/chat/stream",
                    json={"session_id": session_id, "message": "Save a teaching anchor."},
                ) as response:
                    assert response.status_code == 200
                    async for chunk in response.aiter_text():
                        chunks.append(chunk)
                return "".join(chunks)

            stream_task = asyncio.create_task(read_stream())
            await asyncio.wait_for(started.wait(), timeout=5.0)

            # Live inspection during the blocked second model call must see
            # reserved model/tool budget and the verified milestone.
            live_envelope = _session_data(db_path, session_id)["run_envelope"]
            assert live_envelope["status"] == "running"
            assert live_envelope["remaining_allowances"]["model_calls"] == 6
            assert live_envelope["remaining_allowances"]["tool_calls"] == 14
            assert live_envelope["usage_accounting"]["model_calls_started"] == 2
            assert live_envelope["progress"]["graph_steps"] >= 3
            assert live_envelope["progress"]["completed_tool_calls"] == 1
            assert live_envelope["last_verified_milestone"]["entity_type"] == "teaching_anchor"
            assert live_envelope["progress"]["verified_actions"]
            assert live_envelope["remaining_allowances"]["tokens"] < 60_000

            stop = await client.post(f"/api/sessions/{session_id}/stop")
            assert stop.status_code == 200, stop.text
            stop_body = stop.json()
            assert stop_body["stopped"] is True
            assert stop_body["run_status"] == "cancelled"
            assert stop_body["session_status"] == "active"

            stream_text = await asyncio.wait_for(stream_task, timeout=5.0)
            events = parse_sse(stream_text)
            done = next(data for name, data in events if name == "done")
            assert done["aborted"] is True
            assert done["interrupted"] is False
            assert done["turn_id"].startswith("turn-")
            cancelled_envelope = done["run_envelope"]
            assert cancelled_envelope["status"] == "cancelled"
            assert cancelled_envelope["status_detail"] == "aborted"
            assert cancelled_envelope["remaining_allowances"]["model_calls"] == 6
            assert cancelled_envelope["remaining_allowances"]["tool_calls"] == 14
            assert cancelled_envelope["last_verified_milestone"]["entity_type"] == "teaching_anchor"

            persisted = _session_data(db_path, session_id)["run_envelope"]
            assert persisted["status"] == "cancelled"
            assert persisted["remaining_allowances"]["model_calls"] == 6
            assert persisted["remaining_allowances"]["tool_calls"] == 14
            assert persisted["last_verified_milestone"] == cancelled_envelope["last_verified_milestone"]

            # Releasing the blocked provider call must not dispatch or commit anything.
            release.set()
            await asyncio.sleep(0.1)
            assert len(model.calls) == 2
            after_release = _session_data(db_path, session_id)["run_envelope"]
            assert after_release == persisted

            turns_after_stop = (await client.get(f"/api/sessions/{session_id}/turns")).json()
            last_turn = turns_after_stop["turns"][-1]
            assert last_turn["role"] == "assistant"
            assert last_turn["id"] == done["turn_id"]
            assert last_turn["metadata"]["aborted"] is True
            assert last_turn["metadata"]["run_envelope"]["status"] == "cancelled"
            assert last_turn["metadata"]["run_envelope"]["remaining_allowances"]["model_calls"] == 6
            assert "model" in turns_after_stop["stalled_at"]

            # A terminal cancelled checkpoint cannot be resurrected manually.
            resume = await client.post(
                "/api/chat/stream",
                json={
                    "session_id": session_id,
                    "message": "Resume from checkpoint.",
                    "resume_checkpoint": True,
                },
            )
            assert resume.status_code == 409, resume.text
            assert resume.json()["error"]["code"] == "RUN_CANCELLED"
            assert _session_data(db_path, session_id)["run_envelope"] == persisted
            assert len(model.calls) == 2

            resume_interrupt = await client.post(
                "/api/chat/resume",
                json={"session_id": session_id, "value": "resume"},
            )
            assert resume_interrupt.status_code == 409, resume_interrupt.text
            assert resume_interrupt.json()["error"]["code"] == "RUN_CANCELLED"
            assert _session_data(db_path, session_id)["run_envelope"] == persisted
            assert len(model.calls) == 2


def test_side_question_validation_failure_leaves_previous_envelope_untouched(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    model = FakeStudyModel(reply_text="Grounded Learn reply.")
    app.state.model_factory = lambda provider, model_id, session_id=None: model
    db_path = temp_db_paths["workbench_db"]

    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(db_path)
        session_id = _create_learn_session(client)

        first = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Explain MVCC."},
        )
        assert first.status_code == 200, first.text
        before = _session_data(db_path, session_id)["run_envelope"]
        assert before["status"] == "completed"
        turns_before = client.get(f"/api/sessions/{session_id}/turns").json()["turns"]

        invalid_quote = client.post(
            "/api/chat/stream",
            json={
                "session_id": session_id,
                "message": "Why does that matter?",
                "side_question": {
                    "quote": {
                        "text": "transaction IDs",
                        "turn_id": "turn-missing-quote",
                    }
                },
            },
        )
        assert invalid_quote.status_code == 404, invalid_quote.text
        assert invalid_quote.json()["error"]["code"] == "SIDE_QUESTION_QUOTE_TURN_NOT_FOUND"
        assert _session_data(db_path, session_id)["run_envelope"] == before
        turns_after_quote = client.get(f"/api/sessions/{session_id}/turns").json()["turns"]
        assert len(turns_after_quote) == len(turns_before)

        invalid_group = client.post(
            "/api/chat/stream",
            json={
                "session_id": session_id,
                "message": "Still asking.",
                "side_question": {"group_id": "bad group id!"},
            },
        )
        assert invalid_group.status_code == 400, invalid_group.text
        assert invalid_group.json()["error"]["code"] == "SIDE_QUESTION_VALIDATION_ERROR"
        assert _session_data(db_path, session_id)["run_envelope"] == before

        # A frozen side-question group rejection also leaves the prior main
        # Run Envelope untouched.
        side = client.post(
            "/api/chat/stream",
            json={
                "session_id": session_id,
                "message": "Side detour.",
                "side_question": {},
            },
        )
        assert side.status_code == 200, side.text
        side_events = parse_sse(side.text)
        side_final = next(data["turn"] for name, data in side_events if name == "final")
        group_id = side_final["metadata"]["side_question_group_id"]

        main_again = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Back to the main lesson."},
        )
        assert main_again.status_code == 200, main_again.text
        after_main = _session_data(db_path, session_id)["run_envelope"]
        assert after_main["status"] == "completed"

        frozen_attempt = client.post(
            "/api/chat/stream",
            json={
                "session_id": session_id,
                "message": "One more detour?",
                "side_question": {"group_id": group_id},
            },
        )
        assert frozen_attempt.status_code == 409, frozen_attempt.text
        assert frozen_attempt.json()["error"]["code"] == "SIDE_QUESTION_FROZEN"
        assert _session_data(db_path, session_id)["run_envelope"] == after_main


def test_learn_stalled_checkpoint_resume_preserves_live_budget_and_milestone(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    failing_model = _StalledToolModel(tool_calls_once=[_anchor_tool_call("call-stalled-anchor")])
    current: dict[str, BaseChatModel] = {"model": failing_model}
    app.state.model_factory = lambda provider, model_id, session_id=None: current["model"]
    db_path = temp_db_paths["workbench_db"]

    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(db_path)
        session_id = _create_learn_session(client)

        failed = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Save a teaching anchor then continue."},
        )
        assert failed.status_code == 200, failed.text
        failed_events = parse_sse(failed.text)
        assert any(name == "error" for name, _ in failed_events)
        failed_envelope = _session_data(db_path, session_id)["run_envelope"]
        assert failed_envelope["status"] == "failed"
        assert failed_envelope["remaining_allowances"]["model_calls"] == 6
        assert failed_envelope["remaining_allowances"]["tool_calls"] == 14
        assert failed_envelope["usage_accounting"]["model_calls_started"] == 2
        assert failed_envelope["last_verified_milestone"]["entity_type"] == "teaching_anchor"
        stalled_turns = client.get(f"/api/sessions/{session_id}/turns").json()
        assert "model" in stalled_turns["stalled_at"]
        aborted_turn = stalled_turns["turns"][-1]
        assert aborted_turn["metadata"]["aborted"] is True
        assert aborted_turn["metadata"]["run_envelope"]["status"] == "failed"
        assert aborted_turn["metadata"]["run_envelope"]["remaining_allowances"]["model_calls"] == 6

        current["model"] = FakeStudyModel(reply_text="Completed after stalled checkpoint.")
        resumed = client.post(
            "/api/chat/stream",
            json={
                "session_id": session_id,
                "message": "Resume stalled checkpoint.",
                "resume_checkpoint": True,
            },
        )
        assert resumed.status_code == 200, resumed.text
        resumed_events = parse_sse(resumed.text)
        done = next(data for name, data in resumed_events if name == "done")
        resumed_envelope = done["run_envelope"]
        assert resumed_envelope["status"] == "completed"
        assert resumed_envelope["remaining_allowances"]["model_calls"] == 5
        assert resumed_envelope["remaining_allowances"]["tool_calls"] == 14
        assert resumed_envelope["usage_accounting"]["model_calls_started"] == 3
        assert (
            resumed_envelope["last_verified_milestone"]
            == failed_envelope["last_verified_milestone"]
        )
        final = next(data for name, data in resumed_events if name == "final")
        assert "Completed after stalled checkpoint." in final["turn"]["content"]
        assert _session_data(db_path, session_id)["run_envelope"]["remaining_allowances"]["model_calls"] == 5


def test_non_learn_tool_json_error_stays_ok_and_redacts_provider_secret(
    temp_db_paths: dict[str, Path],
) -> None:
    secret = "sk-nonlearn-tool-secret-9876"

    @tool
    def audit_probe(query: str) -> str:
        """Return a JSON error payload containing a provider secret."""
        return json.dumps(
            {
                "status": "error",
                "error": f"Upstream rejected {secret} for {query}",
                "field": "query",
            }
        )

    app = create_app()
    model = FakeStudyModel(
        scripted_tool_calls=[
            {
                "id": "call-audit-probe",
                "name": "audit_probe",
                "args": {"query": "paging"},
            }
        ],
        reply_text="Handled the audit probe.",
    )
    app.state.model_factory = lambda provider, model_id, session_id=None: model
    app.state.chat_tools = [audit_probe]

    with TestClient(app) as client:
        assert (
            client.post(
                "/api/providers",
                json={
                    "id": "vault",
                    "name": "Vault",
                    "kind": "openai_compatible",
                    "base_url": "http://localhost:11434/v1",
                    "api_key": secret,
                    "default_model": "test-model",
                    "is_enabled": True,
                },
            ).status_code
            == 201
        )
        assert (
            client.post(
                "/api/subjects",
                json={"id": "systems", "title": "Systems"},
            ).status_code
            == 201
        )
        session_id = client.post(
            "/api/sessions",
            json={
                "subject_id": "systems",
                "mode": "study",
                "provider_id": "vault",
                "model_id": "test-model",
            },
        ).json()["id"]

        response = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Run the audit probe."},
        )
        assert response.status_code == 200, response.text
        assert secret not in response.text
        events = parse_sse(response.text)
        tool_end = next(
            data
            for name, data in events
            if name == "tool:end" and data.get("name") == "audit_probe"
        )
        # Non-Learn workflows preserve their original tool:end classification
        # even when a tool returns a JSON object with an error field.
        assert tool_end["status"] == "ok"
        assert "[REDACTED]" in json.dumps(tool_end["output"])
        assert secret not in json.dumps(tool_end["output"])

        turns = client.get(f"/api/sessions/{session_id}/turns").json()["turns"]
        assert secret not in json.dumps(turns)
        final = next(data for name, data in events if name == "final")
        assert final["turn"]["content"].endswith("Handled the audit probe. (tools=1)")
