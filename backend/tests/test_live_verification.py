"""End-to-end HTTP SSE tests for the Phase 2 live verification sidecar."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import closing
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import threading
import time
from typing import Any

from fastapi.testclient import TestClient
import pytest
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from pydantic import Field

from app.db import connect_db, utc_now_iso
from app.domain.knowledge_packs import commit_research_batch
from app.main import create_app
from spec5_support import (
    parse_sse as _parse_sse,
    seed_active_pack as _seed_active_pack,
    seed_legacy_assessment_session,
    seed_provider as _seed_provider,
    seed_subject_curriculum as _seed_subject_curriculum,
)


class FakeLearnModel(BaseChatModel):
    """Deterministic fake teaching model that records every prompt it receives."""

    replies: list[str] = Field(default_factory=list)
    recorded_messages: list[list[BaseMessage]] = Field(default_factory=list)
    fail: bool = False

    @property
    def _llm_type(self) -> str:
        return "fake-learn"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "FakeLearnModel":
        return self.model_copy()

    def _build_reply(self, messages: list[BaseMessage]) -> AIMessage:
        if self.fail:
            raise RuntimeError("Provider rate limit exceeded (429)")
        self.recorded_messages.append(list(messages))
        idx = min(len(self.recorded_messages) - 1, len(self.replies) - 1)
        reply = self.replies[idx] if self.replies else "Grounded explanation."
        return AIMessage(content=reply)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        msg = self._build_reply(messages)
        return ChatResult(generations=[ChatGeneration(message=msg)])

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        msg = self._build_reply(messages)
        yield ChatGenerationChunk(message=AIMessageChunk(content=str(msg.content)))


class FakeVerifierModel(BaseChatModel):
    """Deterministic fake sidecar verifier returning scripted JSON payloads."""

    payloads: list[dict[str, Any]] = Field(default_factory=list)
    error: str | None = None
    recorded_messages: list[list[BaseMessage]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "fake-verifier"

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.recorded_messages.append(list(messages))
        if self.error == "timeout":
            raise TimeoutError("provider response with private diagnostic data")
        if self.error:
            raise RuntimeError(self.error)
        idx = min(len(self.recorded_messages) - 1, len(self.payloads) - 1)
        payload = self.payloads[idx] if self.payloads else {"status": "verified", "note": "ok"}
        return ChatResult(
            generations=[ChatGeneration(message=AIMessage(content=json.dumps(payload)))]
        )


def test_verification_emits_alert_and_injects_pointer_into_next_learn_turn(
    temp_db_paths: dict[str, Path],
) -> None:
    learn = FakeLearnModel(
        replies=[
            "MVCC lets readers see uncommitted writes from concurrent transactions.",
            "Corrected: MVCC readers only see rows visible in their transaction snapshot.",
        ]
    )
    verifier = FakeVerifierModel(
        payloads=[
            {
                "status": "correction_needed",
                "note": "MVCC readers never see uncommitted writes; visibility is limited to the transaction snapshot.",
                "claim_id": "c1",
                "source_ids": ["src-pg-docs"],
                "locator": {"source_id": "src-pg-docs", "section": "13.1"},
                "pointer": "Correct the claim in your next turn: MVCC readers only see committed rows visible in their snapshot, never uncommitted writes.",
            },
            {
                "status": "verified",
                "note": "Corrected turn matches the current source material claim c1.",
                "claim_id": "c1",
                "source_ids": ["src-pg-docs"],
            },
        ]
    )

    def model_factory(provider, model_id, *, session_id=None):
        if session_id and str(session_id).endswith(":verification"):
            return verifier
        return learn

    app = create_app()
    app.state.model_factory = model_factory

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(temp_db_paths["workbench_db"])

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

        # Turn 1: contradicting claim streams normally, then sidecar emits alert.
        res1 = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "How does MVCC handle reads and writes?"},
        )
        assert res1.status_code == 200, res1.text
        events1 = _parse_sse(res1.text)
        event_names1 = [name for name, _ in events1]

        assert "token" in event_names1
        assert "verification" in event_names1
        assert (
            event_names1.index("token")
            < event_names1.index("final")
            < event_names1.index("done")
            < event_names1.index("verification")
        )

        verifications1 = [data for name, data in events1 if name == "verification"]
        assert len(verifications1) == 1
        verification1 = verifications1[0]
        review = next(data for name, data in events1 if name == "interaction")
        assert review.pop("turn_id") == verification1["turn_id"]
        done = next(data for name, data in events1 if name == "done")
        assert event_names1.index("done") < event_names1.index("interaction")
        assert done["interrupted"] is False
        assert review["kind"] == "review"
        assert review["blocking"] is False
        assert review["allowed_answers"] == []
        assert review["session_id"] == session_id
        assert review["subject_id"] == "db"
        assert review["run_id"] == done["run_envelope"]["run_id"]
        assert review["objective"] == "How does MVCC handle reads and writes?"
        assert review["prompt"] == verification1["note"]
        assert verification1["status"] == "correction_needed"
        assert verification1["note"] == (
            "MVCC readers never see uncommitted writes; visibility is limited to the transaction snapshot."
        )
        assert verification1["pointer"] == (
            "Correct the claim in your next turn: MVCC readers only see committed rows visible in their snapshot, never uncommitted writes."
        )
        assert verification1["claim_id"] == "c1"
        assert verification1["source_ids"] == ["src-pg-docs"]
        assert verification1["locator"] == {"source_id": "src-pg-docs", "section": "13.1"}
        assert verification1["turn_id"]

        # Verifier received active Knowledge Pack claims, scope/source info, and the turn text.
        assert verifier.recorded_messages
        verifier_prompt = "\n".join(str(msg.content) for msg in verifier.recorded_messages[0])
        assert "MVCC keeps row versions with transaction IDs" in verifier_prompt
        assert "PostgreSQL 16" in verifier_prompt
        assert "PostgreSQL MVCC Docs" in verifier_prompt
        assert "MVCC lets readers see uncommitted writes" in verifier_prompt

        # Verification persists on the assistant turn metadata for reload.
        with TestClient(create_app()) as reopened:
            snapshot = reopened.get(f"/api/sessions/{session_id}/turns").json()
        assert snapshot["pending_interrupt"] is None
        assert snapshot["interactions"] == [review]
        turns = snapshot["turns"]
        assistant_turn = turns[-1]
        assert assistant_turn["role"] == "assistant"
        assert assistant_turn["metadata"]["interactions"] == [review]
        assert assistant_turn["metadata"]["verification"]["status"] == "correction_needed"
        assert assistant_turn["metadata"]["verification"]["pointer"] == verification1["pointer"]
        assert assistant_turn["metadata"]["verification"]["note"] == verification1["note"]
        assert assistant_turn["metadata"]["verification"]["claim_id"] == "c1"
        reply_to_review = client.post("/api/chat/resume", json={
            "session_id": session_id, "value": {"action": "approve"},
            "interaction": {key: review[key] for key in ("version", "id", "revision")},
        })
        assert reply_to_review.status_code == 409, reply_to_review.text
        assert len(learn.recorded_messages) == 1

        # Turn 2: learn agent receives the persisted corrective pointer in its system prompt.
        res2 = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Okay, clarify visibility."},
        )
        assert res2.status_code == 200, res2.text
        events2 = _parse_sse(res2.text)
        assert len(learn.recorded_messages) >= 2
        second_turn_prompt = "\n".join(str(msg.content) for msg in learn.recorded_messages[1])
        assert "Correct the claim in your next turn" in second_turn_prompt
        assert "MVCC readers only see committed rows visible in their snapshot" in second_turn_prompt

        verifications2 = [data for name, data in events2 if name == "verification"]
        assert len(verifications2) == 1
        assert verifications2[0]["status"] == "verified"
        assert verifications2[0]["note"] == "Corrected turn matches the current source material claim c1."


def test_token_streaming_is_not_delayed_by_pending_verification(
    temp_db_paths: dict[str, Path],
) -> None:
    learn = FakeLearnModel(replies=["MVCC keeps row versions with transaction IDs."])
    release_verifier = threading.Event()

    class BlockingVerifier:
        async def ainvoke(self, messages: list[BaseMessage]) -> AIMessage:
            await asyncio.to_thread(release_verifier.wait, 5)
            return AIMessage(
                content=json.dumps(
                    {
                        "status": "verified",
                        "note": "Matches current source material claim c1.",
                        "claim_id": "c1",
                        "source_ids": ["src-pg-docs"],
                    }
                )
            )

    verifier = BlockingVerifier()

    def model_factory(provider, model_id, *, session_id=None):
        if session_id and str(session_id).endswith(":verification"):
            return verifier
        return learn

    app = create_app()
    app.state.model_factory = model_factory

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(temp_db_paths["workbench_db"])
        session_id = client.post(
            "/api/sessions",
            json={
                "subject_id": "db",
                "mode": "learn",
                "targets": ["db.mvcc"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        ).json()["id"]

        seen_raw = ""
        saw_token_before_verifier_released = False
        try:
            with client.stream(
                "POST",
                "/api/chat/stream",
                json={"session_id": session_id, "message": "Teach me MVCC"},
            ) as response:
                assert response.status_code == 200
                for line in response.iter_lines():
                    seen_raw += f"{line}\n"
                    if not saw_token_before_verifier_released and "event: token" in seen_raw:
                        saw_token_before_verifier_released = True
                        release_verifier.set()
        finally:
            release_verifier.set()

        assert saw_token_before_verifier_released
        events = _parse_sse(seen_raw)
        event_names = [name for name, _ in events]
        verification_events = [data for name, data in events if name == "verification"]
        assert len(verification_events) == 1
        assert verification_events[0]["status"] == "verified"
        assert event_names.index("final") < event_names.index("done") < event_names.index("verification")


@pytest.mark.parametrize(
    ("error", "code"),
    [("rate limit 429: private diagnostic data", "RATE_LIMITED"), ("timeout", "TIMEOUT")],
)
def test_verifier_failure_is_non_fatal_and_persists_safe_diagnostics(
    temp_db_paths: dict[str, Path],
    error: str,
    code: str,
) -> None:
    learn = FakeLearnModel(replies=["MVCC keeps row versions with transaction IDs."])
    verifier = FakeVerifierModel(error=error)

    def model_factory(provider, model_id, *, session_id=None):
        if session_id and str(session_id).endswith(":verification"):
            return verifier
        return learn

    app = create_app()
    app.state.model_factory = model_factory

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(temp_db_paths["workbench_db"])

        session_id = client.post(
            "/api/sessions",
            json={
                "subject_id": "db",
                "mode": "learn",
                "targets": ["db.mvcc"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        ).json()["id"]

        res = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Teach me MVCC"},
        )
        assert res.status_code == 200, res.text
        events = _parse_sse(res.text)
        event_names = [name for name, _ in events]
        assert "token" in event_names
        assert "final" in event_names
        assert event_names[-2:] == ["done", "verification"]
        result = events[-1][1]
        assert result["status"] == "unavailable"
        assert result["error_code"] == code
        assert result["note"]
        assert "private diagnostic data" not in res.text

        assert verifier.recorded_messages
        turns = client.get(f"/api/sessions/{session_id}/turns").json()["turns"]
        assistant = turns[-1]
        assert assistant["role"] == "assistant"
        assert assistant["content"] == "MVCC keeps row versions with transaction IDs."
        assert assistant["metadata"]["verification"] == {
            key: value for key, value in result.items() if key != "turn_id"
        }



def test_verification_progress_is_inspectable_and_reconnectable(
    temp_db_paths: dict[str, Path],
) -> None:
    learn = FakeLearnModel(replies=["MVCC keeps row versions with transaction IDs."])
    verifier_started = threading.Event()
    release_verifier = threading.Event()

    class BlockingVerifier:
        async def ainvoke(self, messages: list[BaseMessage]) -> AIMessage:
            verifier_started.set()
            await asyncio.to_thread(release_verifier.wait, 5)
            return AIMessage(
                content=json.dumps(
                    {
                        "status": "verified",
                        "note": "Matches current source material claim c1.",
                        "claim_id": "c1",
                        "source_ids": ["src-pg-docs"],
                    }
                )
            )

    verifier = BlockingVerifier()

    def model_factory(provider, model_id, *, session_id=None):
        if session_id and str(session_id).endswith(":verification"):
            return verifier
        return learn

    app = create_app()
    app.state.model_factory = model_factory
    db_path = temp_db_paths["workbench_db"]
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(db_path)
        session_id = client.post(
            "/api/sessions",
            json={
                "subject_id": "db",
                "mode": "learn",
                "targets": ["db.mvcc"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        ).json()["id"]

        with ThreadPoolExecutor(max_workers=4) as pool:
            try:
                first = pool.submit(
                    client.post,
                    "/api/chat/stream",
                    json={"session_id": session_id, "message": "Teach me MVCC"},
                )
                assert verifier_started.wait(timeout=5)

                running_snapshot = None
                for _ in range(200):
                    turns_body = client.get(f"/api/sessions/{session_id}/turns").json()
                    active = turns_body.get("active_run")
                    if active is not None and active.get("current_stage", {}).get("stage") == "verification":
                        running_snapshot = turns_body
                        break
                    time.sleep(0.01)
                assert running_snapshot is not None
                active_run = running_snapshot["active_run"]
                assert active_run["status"] == "running"
                assert active_run["current_stage"]["status"] == "running"
                assistant = [t for t in running_snapshot["turns"] if t["role"] == "assistant"][-1]
                assert "verification" not in assistant["metadata"]
                verification_stages = [
                    stage
                    for stage in assistant["metadata"].get("stages", [])
                    if stage.get("stage") == "verification"
                ]
                assert verification_stages and verification_stages[0]["status"] == "running"

                reconnect = pool.submit(
                    client.get, f"/api/sessions/{session_id}/run/stream"
                )
                time.sleep(0.05)
                release_verifier.set()

                first_response = first.result(timeout=10)
                reconnect_response = reconnect.result(timeout=10)
            finally:
                release_verifier.set()

        assert first_response.status_code == 200, first_response.text
        reconnect_events = _parse_sse(reconnect_response.text)
        assert any(
            name == "stage" and data.get("stage") == "verification" and data.get("status") == "running"
            for name, data in reconnect_events
        )
        verification_events = [
            data for name, data in reconnect_events if name == "verification"
        ]
        assert len(verification_events) == 1
        assert verification_events[0]["status"] == "verified"
        assert verification_events[0]["turn_id"] == assistant["id"]

        final_turns = client.get(f"/api/sessions/{session_id}/turns").json()
        assert final_turns["active_run"] is None
        final_assistant = [t for t in final_turns["turns"] if t["role"] == "assistant"][-1]
        assert final_assistant["metadata"]["verification"]["status"] == "verified"
        final_stages = [
            stage
            for stage in final_assistant["metadata"].get("stages", [])
            if stage.get("stage") == "verification"
        ]
        assert final_stages and final_stages[0]["status"] == "done"
        assert final_stages[0]["detail"] == "Matches current source material claim c1."


def test_late_verification_attaches_to_original_turn_and_pointer_survives_overlap(
    temp_db_paths: dict[str, Path],
) -> None:
    learn = FakeLearnModel(
        replies=[
            "MVCC lets readers see uncommitted writes from concurrent transactions.",
            "B-tree leaves keep sorted keys and stay balanced.",
            "Corrected: MVCC readers only see rows visible in their transaction snapshot.",
        ]
    )
    verifier_started = threading.Event()
    release_first_verifier = threading.Event()
    call_lock = threading.Lock()
    calls = {"count": 0}
    pointer_text = "Correct the uncommitted-writes claim in your next eligible turn."

    class OverlapVerifier:
        async def ainvoke(self, messages: list[BaseMessage]) -> AIMessage:
            with call_lock:
                calls["count"] += 1
                call_index = calls["count"]
            if call_index == 1:
                verifier_started.set()
                await asyncio.to_thread(release_first_verifier.wait, 5)
                payload = {
                    "status": "correction_needed",
                    "note": "Readers never see uncommitted writes.",
                    "claim_id": "c1",
                    "source_ids": ["src-pg-docs"],
                    "pointer": pointer_text,
                }
            else:
                payload = {"status": "verified", "note": "Grounded in the active pack."}
            return AIMessage(content=json.dumps(payload))

    verifier = OverlapVerifier()

    def model_factory(provider, model_id, *, session_id=None):
        if session_id and str(session_id).endswith(":verification"):
            return verifier
        return learn

    app = create_app()
    app.state.model_factory = model_factory
    db_path = temp_db_paths["workbench_db"]
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(db_path)
        session_id = client.post(
            "/api/sessions",
            json={
                "subject_id": "db",
                "mode": "learn",
                "targets": ["db.mvcc"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        ).json()["id"]

        with ThreadPoolExecutor(max_workers=4) as pool:
            try:
                first_future = pool.submit(
                    client.post,
                    "/api/chat/stream",
                    json={"session_id": session_id, "message": "Teach MVCC"},
                )
                assert verifier_started.wait(timeout=5)

                # Turn 2 can run and stream while turn 1 verification is still pending.
                second = client.post(
                    "/api/chat/stream",
                    json={"session_id": session_id, "message": "Teach B-trees"},
                )
                assert second.status_code == 200, second.text
                assert len(learn.recorded_messages) >= 2
                second_prompt = "\n".join(str(m.content) for m in learn.recorded_messages[1])
                assert pointer_text not in second_prompt

                release_first_verifier.set()
                first = first_future.result(timeout=10)
            finally:
                release_first_verifier.set()

        assert first.status_code == 200, first.text
        first_events = _parse_sse(first.text)
        first_verification = next(data for name, data in first_events if name == "verification")
        assert first_verification["status"] == "correction_needed"
        first_turn_id = first_verification["turn_id"]

        turns = client.get(f"/api/sessions/{session_id}/turns").json()["turns"]
        assistant_turns = [t for t in turns if t["role"] == "assistant"]
        turn1 = next(t for t in assistant_turns if t["id"] == first_turn_id)
        turn2 = next(t for t in assistant_turns if t["id"] != first_turn_id)
        assert turn1["content"] == (
            "MVCC lets readers see uncommitted writes from concurrent transactions."
        )
        assert turn1["metadata"]["verification"]["status"] == "correction_needed"
        assert turn2["metadata"]["verification"]["status"] == "verified"
        assert turn2["content"] == "B-tree leaves keep sorted keys and stay balanced."

        with closing(connect_db(db_path)) as con:
            row = con.execute(
                "SELECT data_json FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()
        pointers = json.loads(row["data_json"]).get("verification_pointers", [])
        assert [p["pointer"] for p in pointers] == [pointer_text]

        third = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Correct the MVCC claim"},
        )
        assert third.status_code == 200, third.text
        assert len(learn.recorded_messages) >= 3
        third_prompt = "\n".join(str(m.content) for m in learn.recorded_messages[2])
        assert pointer_text in third_prompt
        with closing(connect_db(db_path)) as con:
            row = con.execute(
                "SELECT data_json FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()
        assert not json.loads(row["data_json"]).get("verification_pointers")


def test_pointer_is_not_consumed_by_ineligible_pack_missing_learn_turn(
    temp_db_paths: dict[str, Path],
) -> None:
    learn = FakeLearnModel(
        replies=[
            "MVCC lets readers see uncommitted writes.",
            "Corrected: MVCC readers only see their snapshot.",
        ]
    )
    verifier = FakeVerifierModel(
        payloads=[
            {
                "status": "correction_needed",
                "note": "Readers never see uncommitted writes.",
                "claim_id": "c1",
                "source_ids": ["src-pg-docs"],
                "pointer": "Address the uncommitted-writes claim in your next turn.",
            },
            {"status": "verified", "note": "Corrected."},
        ]
    )

    def model_factory(provider, model_id, *, session_id=None):
        if session_id and str(session_id).endswith(":verification"):
            return verifier
        return learn

    app = create_app()
    app.state.model_factory = model_factory
    db_path = temp_db_paths["workbench_db"]
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(db_path)
        session_id = client.post(
            "/api/sessions",
            json={
                "subject_id": "db",
                "mode": "learn",
                "targets": ["db.mvcc"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        ).json()["id"]

        res1 = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Teach MVCC"},
        )
        assert res1.status_code == 200, res1.text
        first_events = _parse_sse(res1.text)
        assert next(data for name, data in first_events if name == "verification")["status"] == "correction_needed"

        # Remove the target so the next learn turn stops at the Knowledge Pack gate
        # and never supplies the corrective pointer to the tutor.
        patch_targets = client.patch(
            f"/api/sessions/{session_id}", json={"targets": []}
        )
        assert patch_targets.status_code == 200, patch_targets.text
        res2 = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Try without a target"},
        )
        assert res2.status_code == 200, res2.text
        assert len(learn.recorded_messages) == 1
        turns = client.get(f"/api/sessions/{session_id}/turns").json()["turns"]
        gate_turn = [t for t in turns if t["role"] == "assistant"][-1]
        assert "verification" not in gate_turn["metadata"]
        assert all(
            stage.get("stage") != "verification"
            for stage in gate_turn["metadata"].get("stages", [])
        )
        with closing(connect_db(db_path)) as con:
            row = con.execute(
                "SELECT data_json FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()
        pointers = json.loads(row["data_json"]).get("verification_pointers", [])
        assert [p["pointer"] for p in pointers] == [
            "Address the uncommitted-writes claim in your next turn."
        ]

        patch_targets = client.patch(
            f"/api/sessions/{session_id}", json={"targets": ["db.mvcc"]}
        )
        assert patch_targets.status_code == 200, patch_targets.text
        res3 = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Retry the correction"},
        )
        assert res3.status_code == 200, res3.text
        assert len(learn.recorded_messages) >= 2
        retry_prompt = "\n".join(str(m.content) for m in learn.recorded_messages[1])
        assert "Address the uncommitted-writes claim in your next turn." in retry_prompt
        with closing(connect_db(db_path)) as con:
            row = con.execute(
                "SELECT data_json FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()
        assert not json.loads(row["data_json"]).get("verification_pointers")


def test_final_and_turn_persistence_complete_before_verifier_released(
    temp_db_paths: dict[str, Path],
) -> None:
    learn = FakeLearnModel(replies=["MVCC keeps row versions with transaction IDs."])
    release_verifier = threading.Event()

    class BlockingVerifier:
        async def ainvoke(self, messages: list[BaseMessage]) -> AIMessage:
            await asyncio.to_thread(release_verifier.wait, 5)
            return AIMessage(
                content=json.dumps(
                    {
                        "status": "verified",
                        "note": "Matches current source material claim c1.",
                        "claim_id": "c1",
                        "source_ids": ["src-pg-docs"],
                    }
                )
            )

    def model_factory(provider, model_id, *, session_id=None):
        if session_id and str(session_id).endswith(":verification"):
            return BlockingVerifier()
        return learn

    app = create_app()
    app.state.model_factory = model_factory
    db_path = temp_db_paths["workbench_db"]
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(db_path)
        session_id = client.post(
            "/api/sessions",
            json={
                "subject_id": "db",
                "mode": "learn",
                "targets": ["db.mvcc"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        ).json()["id"]

        seen_raw = ""
        saw_final_and_done_before_release = False
        try:
            with client.stream(
                "POST",
                "/api/chat/stream",
                json={"session_id": session_id, "message": "Teach me MVCC"},
            ) as response:
                assert response.status_code == 200
                for line in response.iter_lines():
                    seen_raw += f"{line}\n"
                    if (
                        not saw_final_and_done_before_release
                        and "event: final" in seen_raw
                        and "event: done" in seen_raw
                    ):
                        # final and done already arrived while the verifier is still blocked.
                        with closing(connect_db(db_path)) as con:
                            rows = con.execute(
                                "SELECT role, metadata_json FROM session_turns "
                                "WHERE session_id = ? ORDER BY position ASC",
                                (session_id,),
                            ).fetchall()
                        assistant_rows = [r for r in rows if str(r["role"]) == "assistant"]
                        assert len(assistant_rows) == 1
                        assert "verification" not in json.loads(assistant_rows[0]["metadata_json"])
                        saw_final_and_done_before_release = True
                        release_verifier.set()
        finally:
            release_verifier.set()

        assert saw_final_and_done_before_release
        events = _parse_sse(seen_raw)
        names = [name for name, _ in events]
        assert names.index("final") < names.index("done") < names.index("verification")
        turns = client.get(f"/api/sessions/{session_id}/turns").json()["turns"]
        assistant = turns[-1]
        assert assistant["metadata"]["verification"]["status"] == "verified"


def test_stop_during_verification_does_not_corrupt_completed_turn_or_drop_event(
    temp_db_paths: dict[str, Path],
) -> None:
    learn = FakeLearnModel(replies=["MVCC keeps row versions with transaction IDs."])
    release_verifier = threading.Event()

    class BlockingVerifier:
        async def ainvoke(self, messages: list[BaseMessage]) -> AIMessage:
            await asyncio.to_thread(release_verifier.wait, 5)
            return AIMessage(
                content=json.dumps(
                    {
                        "status": "verified",
                        "note": "Matches current source material claim c1.",
                        "claim_id": "c1",
                        "source_ids": ["src-pg-docs"],
                    }
                )
            )

    def model_factory(provider, model_id, *, session_id=None):
        if session_id and str(session_id).endswith(":verification"):
            return BlockingVerifier()
        return learn

    app = create_app()
    app.state.model_factory = model_factory
    db_path = temp_db_paths["workbench_db"]
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(db_path)
        session_id = client.post(
            "/api/sessions",
            json={
                "subject_id": "db",
                "mode": "learn",
                "targets": ["db.mvcc"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        ).json()["id"]

        seen_raw = ""
        try:
            with client.stream(
                "POST",
                "/api/chat/stream",
                json={"session_id": session_id, "message": "Teach me MVCC"},
            ) as response:
                for line in response.iter_lines():
                    seen_raw += f"{line}\n"
                    if "event: done" in seen_raw and not release_verifier.is_set():
                        stop_resp = client.post(f"/api/sessions/{session_id}/stop")
                        assert stop_resp.status_code == 200
                        release_verifier.set()
        finally:
            release_verifier.set()

        events = _parse_sse(seen_raw)
        names = [name for name, _ in events]
        assert "verification" in names
        assert events[-1][0] == "verification"
        turns = client.get(f"/api/sessions/{session_id}/turns").json()["turns"]
        assistant = [t for t in turns if t["role"] == "assistant"][-1]
        assert not assistant["metadata"].get("aborted")
        assert assistant["content"] == "MVCC keeps row versions with transaction IDs."
        assert assistant["metadata"]["verification"]["status"] == "verified"


def test_verifier_output_is_validated_against_active_pack_and_blank_correction_synthesized(
    temp_db_paths: dict[str, Path],
) -> None:
    learn = FakeLearnModel(
        replies=[
            "MVCC lets readers see uncommitted writes.",
            "MVCC readers only see their snapshot.",
            "B-tree leaves stay balanced.",
        ]
    )
    verifier = FakeVerifierModel(
        payloads=[
            {
                "status": "verified",
                "note": "Invented citation should be filtered.",
                "claim_id": "c999",
                "source_ids": ["fake-blog", "src-pg-docs"],
                "locator": {"source_id": "fake-blog", "section": "9"},
                "source_locator": "fake-blog#9",
                "pointer": "Should not persist for verified.",
            },
            {
                "status": "correction_needed",
            },
            {
                "status": "caution",
                "note": "Check B-tree wording.",
                "claim_id": "c1",
                "source_ids": ["src-pg-docs"],
            },
        ]
    )

    def model_factory(provider, model_id, *, session_id=None):
        if session_id and str(session_id).endswith(":verification"):
            return verifier
        return learn

    app = create_app()
    app.state.model_factory = model_factory
    db_path = temp_db_paths["workbench_db"]
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(db_path)
        session_id = client.post(
            "/api/sessions",
            json={
                "subject_id": "db",
                "mode": "learn",
                "targets": ["db.mvcc"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        ).json()["id"]

        res1 = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Teach MVCC"},
        )
        events1 = _parse_sse(res1.text)
        verification1 = next(data for name, data in events1 if name == "verification")
        assert verification1["claim_id"] is None
        assert verification1["source_ids"] == ["src-pg-docs"]
        assert verification1["locator"] is None
        assert verification1["pointer"] is None

        res2 = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Continue MVCC"},
        )
        events2 = _parse_sse(res2.text)
        verification2 = next(data for name, data in events2 if name == "verification")
        assert verification2["status"] == "correction_needed"
        assert verification2["note"].strip()
        assert verification2["pointer"].strip()
        with closing(connect_db(db_path)) as con:
            row = con.execute(
                "SELECT data_json FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()
        pointers = json.loads(row["data_json"])["verification_pointers"]
        assert pointers[-1]["pointer"] == verification2["pointer"]

        res3 = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Address correction"},
        )
        assert res3.status_code == 200, res3.text
        assert len(learn.recorded_messages) >= 3
        third_prompt = "\n".join(str(m.content) for m in learn.recorded_messages[2])
        assert verification2["pointer"] in third_prompt
        assert "fake-blog" not in third_prompt
        assert "c999" not in third_prompt


def test_per_turn_subtopic_override_is_used_for_verification(temp_db_paths: dict[str, Path]) -> None:
    learn = FakeLearnModel(
        replies=[
            "B-tree leaves keep sorted keys and stay balanced.",
            "MVCC keeps row versions with transaction IDs.",
        ]
    )
    verifier = FakeVerifierModel(
        payloads=[
            {
                "status": "verified",
                "note": "Grounded in the B-tree pack.",
                "claim_id": "c2",
                "source_ids": ["src-pg-btree"],
            }
        ]
    )

    def model_factory(provider, model_id, *, session_id=None):
        if session_id and str(session_id).endswith(":verification"):
            return verifier
        return learn

    app = create_app()
    app.state.model_factory = model_factory
    db_path = temp_db_paths["workbench_db"]
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(db_path)
        sub_resp = client.post(
            "/api/curriculum/subtopics",
            json={
                "id": "db.btree",
                "subject_id": "db",
                "topic_id": "db.tx",
                "title": "B-Tree Indexes",
            },
        )
        assert sub_resp.status_code == 201, sub_resp.text
        now_iso = utc_now_iso()
        with closing(connect_db(db_path)) as con:
            with con:
                con.execute(
                    """
                    INSERT OR IGNORE INTO sources (id, authority_type, evidence_quality, status, title, url, created_at, updated_at)
                    VALUES ('src-pg-btree', 'primary_documentation', 'primary', 'active', 'PostgreSQL B-Tree Docs', 'https://www.postgresql.org/docs/current/btree.html', ?, ?)
                    """,
                    (now_iso, now_iso),
                )
                con.execute(
                    "INSERT OR IGNORE INTO source_subjects (source_id, subject_id, position) VALUES ('src-pg-btree', 'db', 1)"
                )
            btree_draft = {
                "pack_id": "db.db.btree.pack",
                "subtopic_id": "db.btree",
                "title": "B-Tree Indexes",
                "version_scope": "PostgreSQL 16",
                "outcomes": {"interview_ready": "Explain B-tree index structure."},
                "sources": ["src-pg-btree"],
                "claims": [
                    {
                        "claim_id": "c2",
                        "statement": "B-tree leaves keep sorted keys and stay balanced.",
                        "claim_type": "mechanism",
                        "source_ids": ["src-pg-btree"],
                        "locators": [{"source_id": "src-pg-btree", "section": "11.2"}],
                    }
                ],
                "misconceptions": [],
            }
            commit_research_batch(con, "db", packs=[btree_draft], author="test")

        session_id = client.post(
            "/api/sessions",
            json={
                "subject_id": "db",
                "mode": "learn",
                "targets": ["db.mvcc"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        ).json()["id"]

        res = client.post(
            "/api/chat/stream",
            json={
                "session_id": session_id,
                "message": "Teach B-tree indexes",
                "subtopic_ids": ["db.btree"],
            },
        )
        assert res.status_code == 200, res.text
        events = _parse_sse(res.text)
        verification = next(data for name, data in events if name == "verification")
        assert verification["claim_id"] == "c2"
        assert verification["source_ids"] == ["src-pg-btree"]
        prompt = "\n".join(str(m.content) for m in verifier.recorded_messages[0])
        assert "B-tree leaves keep sorted keys" in prompt
        assert "PostgreSQL B-Tree Docs" in prompt


def test_corrective_pointer_survives_failed_next_turn(temp_db_paths: dict[str, Path]) -> None:
    learn1 = FakeLearnModel(replies=["MVCC lets readers see uncommitted writes."])
    learn_fail = FakeLearnModel(fail=True)
    learn3 = FakeLearnModel(replies=["Corrected: MVCC readers only see their snapshot."])
    verifier = FakeVerifierModel(
        payloads=[
            {
                "status": "correction_needed",
                "note": "Readers never see uncommitted writes.",
                "claim_id": "c1",
                "source_ids": ["src-pg-docs"],
                "pointer": "Address the uncommitted-writes claim in your next turn.",
            },
            {"status": "verified", "note": "Corrected."},
        ]
    )
    current = {"learn": learn1}

    def model_factory(provider, model_id, *, session_id=None):
        if session_id and str(session_id).endswith(":verification"):
            return verifier
        return current["learn"]

    app = create_app()
    app.state.model_factory = model_factory
    db_path = temp_db_paths["workbench_db"]
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(db_path)
        session_id = client.post(
            "/api/sessions",
            json={
                "subject_id": "db",
                "mode": "learn",
                "targets": ["db.mvcc"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        ).json()["id"]

        res1 = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Teach MVCC"},
        )
        assert res1.status_code == 200, res1.text
        events1 = _parse_sse(res1.text)
        assert next(data for name, data in events1 if name == "verification")[
            "pointer"
        ] == "Address the uncommitted-writes claim in your next turn."

        current["learn"] = learn_fail
        res2 = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Try again"},
        )
        assert res2.status_code == 200, res2.text
        events2 = _parse_sse(res2.text)
        assert any(name == "error" for name, _ in events2)
        with closing(connect_db(db_path)) as con:
            row = con.execute(
                "SELECT data_json FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()
        pointers = json.loads(row["data_json"]).get("verification_pointers", [])
        assert pointers and pointers[-1]["pointer"] == (
            "Address the uncommitted-writes claim in your next turn."
        )

        current["learn"] = learn3
        res3 = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Retry correction"},
        )
        assert res3.status_code == 200, res3.text
        prompt3 = "\n".join(str(m.content) for m in learn3.recorded_messages[0])
        assert "Address the uncommitted-writes claim in your next turn." in prompt3
        with closing(connect_db(db_path)) as con:
            row = con.execute(
                "SELECT data_json FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()
        assert not json.loads(row["data_json"]).get("verification_pointers")


def test_learn_assessment_interrupt_turn_is_verified_and_persisted(
    temp_db_paths: dict[str, Path],
) -> None:
    class InterruptLearnModel(BaseChatModel):
        recorded_messages: list[list[BaseMessage]] = Field(default_factory=list)

        @property
        def _llm_type(self) -> str:
            return "fake-interrupt-learn"

        def bind_tools(self, tools: Any, **kwargs: Any) -> "InterruptLearnModel":
            return self.model_copy()

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            self.recorded_messages.append(list(messages))
            msg = AIMessage(
                content="MVCC readers only see rows in their snapshot.",
                tool_calls=[
                    {
                        "id": "call-assess-verify",
                        "name": "record_assessment",
                        "args": {
                            "subtopic_id": "db.mvcc",
                            "score": 2,
                            "context": "formative",
                            "answer_summary": "Snapshot visibility check",
                        },
                    }
                ],
            )
            return ChatResult(generations=[ChatGeneration(message=msg)])

        async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
            self.recorded_messages.append(list(messages))
            tool_call_chunks = [
                {
                    "name": "record_assessment",
                    "args": json.dumps(
                        {
                            "subtopic_id": "db.mvcc",
                            "score": 2,
                            "context": "formative",
                            "answer_summary": "Snapshot visibility check",
                        }
                    ),
                    "id": "call-assess-verify",
                    "index": 0,
                }
            ]
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="MVCC readers only see rows in their snapshot.",
                    tool_call_chunks=tool_call_chunks,
                )
            )

    learn = InterruptLearnModel()
    verifier = FakeVerifierModel(
        payloads=[
            {
                "status": "caution",
                "note": "Clarify snapshot isolation next time.",
                "pointer": "Clarify that snapshot isolation still permits write skew.",
                "claim_id": "c1",
                "source_ids": ["src-pg-docs"],
            }
        ]
    )

    def model_factory(provider, model_id, *, session_id=None):
        if session_id and str(session_id).endswith(":verification"):
            return verifier
        return learn

    app = create_app()
    app.state.model_factory = model_factory
    db_path = temp_db_paths["workbench_db"]
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(db_path)
        session_id = client.post(
            "/api/sessions",
            json={
                "subject_id": "db",
                "mode": "learn",
                "targets": ["db.mvcc"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        ).json()["id"]

        seed_legacy_assessment_session(db_path, session_id)
        res = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Check my MVCC understanding"},
        )
        assert res.status_code == 200, res.text
        events = _parse_sse(res.text)
        names = [name for name, _ in events]
        assert "interrupt" in names
        assert "verification" in names
        assert names.index("done") < names.index("verification")
        verification = next(data for name, data in events if name == "verification")
        assert verification["status"] == "caution"
        turns = client.get(f"/api/sessions/{session_id}/turns").json()["turns"]
        assistant = [t for t in turns if t["role"] == "assistant"][-1]
        assert assistant["metadata"]["interrupted"] is True
        assert assistant["metadata"]["verification"]["status"] == "caution"
