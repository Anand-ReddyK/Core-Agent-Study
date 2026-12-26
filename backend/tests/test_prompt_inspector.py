"""Opening Learn prompt capture, opt-in diagnostics settings, and usage independence."""

from __future__ import annotations

from collections.abc import AsyncIterator
import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from pydantic import Field

from app.main import create_app
from spec5_support import (
    parse_sse,
    seed_active_pack,
    seed_provider,
    seed_subject_curriculum,
)


class RecordingLearnModel(BaseChatModel):
    replies: list[str] = Field(default_factory=list)
    recorded_messages: list[list[BaseMessage]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "recording-learn"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "RecordingLearnModel":
        return self.model_copy()

    def _build_reply(self) -> AIMessage:
        idx = min(len(self.recorded_messages), max(0, len(self.replies) - 1))
        reply = self.replies[idx] if self.replies else "Grounded explanation."
        return AIMessage(
            content=reply,
            usage_metadata={
                "input_tokens": 120,
                "output_tokens": 24,
                "total_tokens": 144,
                "input_token_details": {"cache_read": 30},
            },
        )

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.recorded_messages.append(list(messages))
        return ChatResult(generations=[ChatGeneration(message=self._build_reply())])

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        self.recorded_messages.append(list(messages))
        reply = self._build_reply()
        yield ChatGenerationChunk(
            message=AIMessageChunk(
                content=str(reply.content),
                usage_metadata=reply.usage_metadata,
            )
        )


class RecordingVerifierModel(BaseChatModel):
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
        payload = {
            "status": "verified",
            "note": "Matches the current source material.",
            "claim_id": "c1",
            "source_ids": ["src-pg-docs"],
        }
        return ChatResult(
            generations=[
                ChatGeneration(
                    message=AIMessage(
                        content=json.dumps(payload),
                        usage_metadata={
                            "input_tokens": 40,
                            "output_tokens": 8,
                            "total_tokens": 48,
                            "input_token_details": {"cache_read": 0},
                        },
                    )
                )
            ]
        )


def _create_learn_session(client: TestClient) -> str:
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
    return response.json()["id"]


def _seed_models(app: Any) -> tuple[RecordingLearnModel, RecordingVerifierModel]:
    learn = RecordingLearnModel(
        replies=[
            "MVCC keeps row versions with transaction IDs.",
            "Readers see only rows visible in their snapshot.",
        ]
    )
    verifier = RecordingVerifierModel()

    def factory(provider: Any, model_id: str, *, session_id: str | None = None):
        if session_id and str(session_id).endswith(":verification"):
            return verifier
        return learn

    app.state.model_factory = factory
    return learn, verifier


def test_prompt_capture_is_opt_in_exact_and_diagnostics_persist_independently(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    learn, verifier = _seed_models(app)

    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(temp_db_paths["workbench_db"])

        default_settings = client.get("/api/settings/diagnostics")
        assert default_settings.status_code == 200
        assert default_settings.json() == {
            "debug_mode": False,
            "prompt_capture_enabled": False,
            "updated_at": None,
        }

        # Capture is opt-in: the opening Learn request is not persisted while disabled,
        # but usage, verifier diagnostics, and turn metadata still persist.
        session_one = _create_learn_session(client)
        opener_one = client.post(
            "/api/chat/stream",
            json={"session_id": session_one, "opener": True},
        )
        assert opener_one.status_code == 200, opener_one.text
        events_one = parse_sse(opener_one.text)
        assert any(name == "verification" for name, _ in events_one)
        prompt_one = client.get(f"/api/sessions/{session_one}/opening-prompt")
        assert prompt_one.status_code == 200
        assert prompt_one.json() == {
            "session_id": session_one,
            "captured": False,
            "captured_at": None,
            "provider_id": None,
            "model_id": None,
            "messages": [],
            "raw_text": "",
            "sections": [],
        }
        usage_one = client.get(f"/api/sessions/{session_one}/usage").json()
        assert usage_one["by_kind"]["foreground"]["call_count"] == 1
        assert usage_one["by_kind"]["foreground"]["input_tokens"] == 120
        assert usage_one["by_kind"]["background"]["call_count"] == 1
        assert usage_one["by_kind"]["background"]["input_tokens"] == 40
        assert usage_one["by_kind"]["background"]["cached_input_tokens"] == 0
        assert usage_one["groups"]
        assert any(group["role"] == "verifier" and group["kind"] == "background" for group in usage_one["groups"])
        turns_one = client.get(f"/api/sessions/{session_one}/turns").json()["turns"]
        assert turns_one[-1]["metadata"]["verification"]["status"] == "verified"
        assert verifier.recorded_messages

        updated = client.put(
            "/api/settings/diagnostics",
            json={"debug_mode": True, "prompt_capture_enabled": True},
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["debug_mode"] is True
        assert updated.json()["prompt_capture_enabled"] is True
        assert updated.json()["updated_at"] is not None
        # Explicit null is rejected rather than interpreted as false.
        assert client.put(
            "/api/settings/diagnostics",
            json={"prompt_capture_enabled": None},
        ).status_code == 422

        # Enabling capture mid-session must not mislabel a later turn as the opening prompt.
        mid_session_turn = client.post(
            "/api/chat/stream",
            json={"session_id": session_one, "message": "Continue without recapturing."},
        )
        assert mid_session_turn.status_code == 200, mid_session_turn.text
        assert client.get(f"/api/sessions/{session_one}/opening-prompt").json()["captured"] is False

        # Close the first session and clear scripted recordings before the captured opener.
        assert client.post(f"/api/sessions/{session_one}/close").status_code == 200
        learn.recorded_messages.clear()
        verifier.recorded_messages.clear()
        session_two = _create_learn_session(client)
        assert session_two != session_one
        opener_two = client.post(
            "/api/chat/stream",
            json={"session_id": session_two, "opener": True},
        )
        assert opener_two.status_code == 200, opener_two.text
        assert len(learn.recorded_messages) == 1
        sent_messages = learn.recorded_messages[0]
        assert len(sent_messages) == 1
        actual_system_prompt = str(sent_messages[0].content)

        captured = client.get(f"/api/sessions/{session_two}/opening-prompt").json()
        assert captured["captured"] is True
        assert captured["captured_at"] is not None
        assert captured["provider_id"] == "openai"
        assert captured["model_id"] == "gpt-4o-mini"
        assert captured["messages"] == [{"role": "system", "content": actual_system_prompt}]
        assert captured["raw_text"] == actual_system_prompt
        assert actual_system_prompt.startswith(
            "You are the `learn` interactive teaching agent for the Subject **Databases**."
        )
        sections = {section["title"]: section["content"] for section in captured["sections"]}
        assert set(sections) >= {
            "Frozen Session Prefix",
            "Tail Corrections",
            "Tool Schemas",
            "Transcript",
        }
        frozen = sections["Frozen Session Prefix"]
        assert "## Teaching Rules" in frozen
        assert "Ground every claim strictly in the active **Knowledge Pack**" in frozen
        assert "Subject Goal: Backend engineering interviews" in frozen
        assert "# Mission" in frozen
        assert "Interview Ready" in frozen
        assert "MVCC keeps row versions with transaction IDs" in frozen
        assert "Sources: src-pg-docs" in frozen
        assert "### Target Subtopic: MVCC Isolation (db.mvcc)" in frozen
        assert "get_topic_context" not in sections["Tool Schemas"]
        assert "save_teaching_anchor" in sections["Tool Schemas"]
        assert "record_assessment" in sections["Tool Schemas"]
        assert sections["Transcript"] == "No transcript at session open."

        # A later Learn turn must not replace the exact opening request snapshot.
        follow_up = client.post(
            "/api/chat/stream",
            json={"session_id": session_two, "message": "Clarify visibility."},
        )
        assert follow_up.status_code == 200, follow_up.text
        reopened = client.get(f"/api/sessions/{session_two}/opening-prompt").json()
        assert reopened["raw_text"] == actual_system_prompt

        # Disabling prompt capture later does not erase persisted usage or captured data.
        assert client.put(
            "/api/settings/diagnostics",
            json={"prompt_capture_enabled": False},
        ).status_code == 200
        usage_two = client.get(f"/api/sessions/{session_two}/usage").json()
        assert usage_two["by_kind"]["foreground"]["call_count"] == 2
        assert client.get(f"/api/sessions/{session_two}/opening-prompt").json()["captured"] is True
        turns_two = client.get(f"/api/sessions/{session_two}/turns").json()["turns"]
        assert any(
            turn.get("metadata", {}).get("verification", {}).get("status") == "verified"
            for turn in turns_two
        )


def test_prompt_capture_redacts_credentials_instead_of_storing_them(
    temp_db_paths: dict[str, Path],
) -> None:
    secret = "sk-prompt-secret-98765"
    app = create_app()
    learn, _verifier = _seed_models(app)

    with TestClient(app) as client:
        seed_provider(client)
        assert client.patch(
            "/api/providers/openai",
            json={"api_key": secret},
        ).status_code == 200
        seed_subject_curriculum(client)
        subject = client.get("/api/subjects/db").json()
        assert client.patch(
            "/api/subjects/db",
            json={
                "description": (
                    f"Database internals; never store {secret} or Bearer abc.def.ghi "
                    "or https://example.test/?key=leak-me"
                ),
            },
        ).status_code == 200
        assert subject["id"] == "db"
        seed_active_pack(temp_db_paths["workbench_db"])
        assert client.put(
            "/api/settings/diagnostics",
            json={"prompt_capture_enabled": True},
        ).status_code == 200

        session_id = _create_learn_session(client)
        response = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "opener": True},
        )
        assert response.status_code == 200, response.text
        actual_prompt = str(learn.recorded_messages[0][0].content)
        assert secret in actual_prompt

        captured = client.get(f"/api/sessions/{session_id}/opening-prompt").json()
        serialized = json.dumps(captured, ensure_ascii=False)
        assert captured["captured"] is True
        assert secret not in serialized
        assert "abc.def.ghi" not in serialized
        assert "leak-me" not in serialized
        assert "[REDACTED]" in captured["raw_text"]
        assert "[REDACTED]" in captured["messages"][0]["content"]
        assert all(secret not in json.dumps(section) for section in captured["sections"])


def test_opening_prompt_endpoint_reports_missing_session(temp_db_paths: dict[str, Path]) -> None:
    with TestClient(create_app()) as client:
        response = client.get("/api/sessions/missing/opening-prompt")
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "SESSION_NOT_FOUND"
