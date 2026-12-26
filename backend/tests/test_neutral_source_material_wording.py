"""HTTP/SSE tests for neutral learner-facing source-material wording (#94/#96)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field

from app.main import create_app
from spec5_support import (
    parse_sse as _parse_sse,
    seed_active_pack as _seed_active_pack,
    seed_provider as _seed_provider,
    seed_subject_curriculum as _seed_subject_curriculum,
)
from study_support import FakeStudyModel

_INTERNAL_TERMS = (
    "knowledge pack",
    "topic context",
    "frozen session prefix",
    "frozen prefix",
)


class RecordingVerifierModel(BaseChatModel):
    """Deterministic fake verifier returning scripted JSON payloads."""

    payloads: list[dict[str, Any]] = Field(default_factory=list)
    recorded_messages: list[list[BaseMessage]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "recording-verifier-neutral-wording"

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.recorded_messages.append(list(messages))
        idx = min(len(self.recorded_messages) - 1, max(0, len(self.payloads) - 1))
        payload = self.payloads[idx] if self.payloads else {"status": "verified", "note": "ok"}
        return ChatResult(
            generations=[
                ChatGeneration(message=AIMessage(content=json.dumps(payload)))
            ]
        )


def _make_factory(learn: FakeStudyModel, verifier: RecordingVerifierModel):
    def model_factory(provider: Any, model_id: str, *, session_id: str | None = None):
        if session_id and str(session_id).endswith(":verification"):
            return verifier
        return learn

    return model_factory


def _assert_neutral(text: str) -> None:
    lowered = text.lower()
    for term in _INTERNAL_TERMS:
        assert term not in lowered, f"internal term {term!r} leaked in {text!r}"
    assert "source material" in lowered


def _create_session(client: TestClient) -> str:
    response = client.post(
        "/api/sessions",
        json={
            "subject_id": "db",
            "mode": "learn",
            "targets": ["db.mvcc"],
            "provider_id": "openai",
            "model_id": "gpt-4o-mini",
        },
    )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def test_default_verified_note_and_verifier_instructions_are_neutral_while_grounding_remains(
    temp_db_paths: dict[str, Path],
) -> None:
    learn = FakeStudyModel(reply_text="MVCC explanation.")
    verifier = RecordingVerifierModel(payloads=[{"status": "verified"}])
    app = create_app()
    app.state.model_factory = _make_factory(learn, verifier)

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(temp_db_paths["workbench_db"])
        session_id = _create_session(client)

        response = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Teach MVCC."},
        )
        assert response.status_code == 200, response.text
        events = _parse_sse(response.text)
        verification = next(
            data for name, data in events if name == "verification"
        )
        assert verification["status"] == "verified"
        _assert_neutral(verification["note"])
        assert "verified" in verification["note"].lower()

        turns = client.get(f"/api/sessions/{session_id}/turns").json()["turns"]
        persisted = turns[-1]["metadata"]["verification"]
        assert persisted["status"] == "verified"
        _assert_neutral(persisted["note"])
        stages = turns[-1]["metadata"]["stages"]
        verification_stage = next(stage for stage in stages if stage["stage"] == "verification")
        assert verification_stage["status"] == "done"
        _assert_neutral(verification_stage["detail"])

        assert verifier.recorded_messages
        system_prompt = str(verifier.recorded_messages[0][0].content)
        _assert_neutral(system_prompt)
        human_context = str(verifier.recorded_messages[0][1].content)
        # Internal grounding stays available to the verifier for diagnostics.
        assert "MVCC keeps row versions with transaction IDs" in human_context
        assert "src-pg-docs" in human_context


def test_model_note_and_pointer_are_neutralized_in_sse_tail_and_metadata_but_diagnostics_remain(
    temp_db_paths: dict[str, Path],
) -> None:
    learn = FakeStudyModel(reply_text="MVCC explanation.")
    leaky_note = (
        "This contradicts the Active Knowledge Pack; Topic Context claim c1 says "
        "readers only see snapshots."
    )
    leaky_pointer = (
        "Correct the claim using the active Knowledge Pack and Topic Context, "
        "never the frozen session prefix."
    )
    verifier = RecordingVerifierModel(
        payloads=[
            {
                "status": "correction_needed",
                "note": leaky_note,
                "pointer": leaky_pointer,
                "claim_id": "c1",
                "source_ids": ["src-pg-docs"],
                "locator": {"source_id": "src-pg-docs", "section": "13.1"},
            },
            {
                "status": "verified",
                "note": "Corrected turn matches the active Knowledge Pack claim c1.",
                "claim_id": "c1",
                "source_ids": ["src-pg-docs"],
            },
        ]
    )
    app = create_app()
    app.state.model_factory = _make_factory(learn, verifier)

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(temp_db_paths["workbench_db"])
        session_id = _create_session(client)

        first = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Teach MVCC."},
        )
        assert first.status_code == 200, first.text
        first_events = _parse_sse(first.text)
        verification1 = next(
            data for name, data in first_events if name == "verification"
        )
        assert verification1["status"] == "correction_needed"
        _assert_neutral(verification1["note"])
        _assert_neutral(verification1["pointer"])
        # Internal diagnostics stay intact.
        assert verification1["claim_id"] == "c1"
        assert verification1["source_ids"] == ["src-pg-docs"]
        assert verification1["locator"] == {"source_id": "src-pg-docs", "section": "13.1"}

        turns = client.get(f"/api/sessions/{session_id}/turns").json()["turns"]
        persisted = turns[-1]["metadata"]["verification"]
        _assert_neutral(persisted["note"])
        _assert_neutral(persisted["pointer"])
        assert persisted["claim_id"] == "c1"
        assert persisted["source_ids"] == ["src-pg-docs"]
        assert persisted["locator"] == {"source_id": "src-pg-docs", "section": "13.1"}
        prefix = str(learn.recorded_messages[0][0].content)

        second = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Clarify visibility."},
        )
        assert second.status_code == 200, second.text
        second_events = _parse_sse(second.text)
        verification2 = next(
            data for name, data in second_events if name == "verification"
        )
        assert verification2["status"] == "verified"
        _assert_neutral(verification2["note"])
        assert "c1" in verification2["note"]
        assert verification2["claim_id"] == "c1"
        assert verification2["source_ids"] == ["src-pg-docs"]

        second_call = learn.recorded_messages[1]
        assert str(second_call[0].content) == prefix
        tail = str(second_call[-1].content)
        _assert_neutral(tail)
        assert "claim_id: c1" in tail
        assert "src-pg-docs" in tail
        assert "13.1" in tail


def test_blocked_learn_open_and_sse_keep_neutral_learner_copy_and_internal_codes(
    temp_db_paths: dict[str, Path],
) -> None:
    learn = FakeStudyModel(reply_text="Should never be called.")
    verifier = RecordingVerifierModel(payloads=[{"status": "verified"}])
    app = create_app()
    app.state.model_factory = _make_factory(learn, verifier)

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)

        blocked = client.post(
            "/api/sessions",
            json={
                "subject_id": "db",
                "mode": "learn",
                "targets": ["db.mvcc"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        )
        assert blocked.status_code == 409, blocked.text
        body = blocked.json()
        error = body["error"]
        assert error["code"] == "pack_missing"
        _assert_neutral(error["message"])
        assert "MVCC Isolation" in error["message"]
        readiness = body["readiness"]
        assert readiness["code"] == "pack_missing"
        assert readiness["missing_subtopics"][0]["id"] == "db.mvcc"
        assert readiness["missing_subtopics"][0]["title"] == "MVCC Isolation"
        assert learn.recorded_messages == []

        empty = client.post(
            "/api/sessions",
            json={
                "subject_id": "db",
                "mode": "learn",
                "targets": [],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        )
        assert empty.status_code == 201, empty.text
        session_id = empty.json()["id"]
        streamed = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Teach me something."},
        )
        assert streamed.status_code == 200, streamed.text
        events = _parse_sse(streamed.text)
        gate_stages = [
            data
            for name, data in events
            if name == "stage" and data.get("stage") == "pack_gate"
        ]
        assert len(gate_stages) == 1
        assert gate_stages[0]["label"] == "Checking source material"
        assert gate_stages[0]["status"] == "error"
        assert gate_stages[0]["detail"] == "pack_missing"
        tokens = "".join(data.get("text", "") for name, data in events if name == "token")
        _assert_neutral(tokens)
        assert "research" in tokens.lower()
        tool_ends = [data for name, data in events if name == "tool:end"]
        assert any(
            isinstance(data.get("output"), dict)
            and data["output"].get("code") == "pack_missing"
            for data in tool_ends
        )
        assert learn.recorded_messages == []
