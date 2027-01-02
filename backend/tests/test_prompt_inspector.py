"""Opening Learn prompt capture, opt-in diagnostics settings, and usage independence."""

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

from app.db import connect_db, dump_json, load_json, utc_now_iso
from app.domain.knowledge_packs import commit_research_batch
from app.main import create_app
from spec5_support import (
    parse_sse,
    seed_active_pack,
    seed_provider,
    seed_subject_curriculum,
)
from study_support import FakeStudyModel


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
        if self.payloads:
            index = min(len(self.recorded_messages) - 1, len(self.payloads) - 1)
            payload = self.payloads[index]
        else:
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


def _create_revise_session(client: TestClient) -> str:
    response = client.post(
        "/api/sessions",
        json={
            "subject_id": "db",
            "mode": "revise",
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


def _add_btree_target_and_pack(client: TestClient, db_path: Path) -> None:
    resp = client.post(
        "/api/curriculum/subtopics",
        json={
            "id": "db.btree",
            "subject_id": "db",
            "topic_id": "db.tx",
            "title": "B-Tree Indexes",
            "description": "Ordered index structure.",
            "outcomes": {"interview_ready": "Explain B-tree search and splits."},
        },
    )
    assert resp.status_code == 201, resp.text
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
        commit_research_batch(
            con,
            "db",
            packs=[
                {
                    "pack_id": "db.db.btree.pack",
                    "subtopic_id": "db.btree",
                    "title": "B-Tree Indexes",
                    "version_scope": "PostgreSQL 16",
                    "outcomes": {"interview_ready": "Explain B-tree search and splits."},
                    "sources": ["src-pg-btree"],
                    "claims": [
                        {
                            "claim_id": "c-btree",
                            "statement": "B-TREE_CLAIM leaves keep sorted keys.",
                            "claim_type": "mechanism",
                            "source_ids": ["src-pg-btree"],
                            "locators": [{"source_id": "src-pg-btree", "section": "11.2"}],
                        }
                    ],
                    "misconceptions": [],
                }
            ],
            author="test",
        )


def _prompt_sections(capture: dict[str, Any]) -> dict[str, str]:
    return {section["id"]: section["content"] for section in capture["sections"]}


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
        assert "record_formal_assessment" in sections["Tool Schemas"]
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


def test_later_learn_request_updates_latest_capture_without_replacing_opening(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    learn, _verifier = _seed_models(app)
    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(temp_db_paths["workbench_db"])
        assert client.put(
            "/api/settings/diagnostics",
            json={"prompt_capture_enabled": True},
        ).status_code == 200

        session_id = _create_learn_session(client)
        first = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Teach MVCC"},
        )
        assert first.status_code == 200, first.text
        parse_sse(first.text)
        opening_before = client.get(f"/api/sessions/{session_id}/opening-prompt").json()
        assert opening_before["captured"] is True
        opening_raw = opening_before["raw_text"]
        assert opening_raw != ""

        later = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Clarify visibility."},
        )
        assert later.status_code == 200, later.text
        parse_sse(later.text)
        actual_later = learn.recorded_messages[-1]
        assert [getattr(message, "type", "") for message in actual_later] == [
            "system",
            "human",
            "ai",
            "human",
        ]

        captured = client.get(f"/api/sessions/{session_id}/opening-prompt").json()
        assert captured["captured"] is True
        assert captured["raw_text"] == opening_raw
        latest = captured["latest"]
        assert latest["captured"] is True
        assert [message["role"] for message in latest["messages"]] == [
            "system",
            "user",
            "assistant",
            "user",
        ]
        assert latest["messages"][0]["content"] == str(actual_later[0].content)
        assert latest["messages"][1]["content"] == "Teach MVCC"
        assert latest["messages"][2]["content"] == learn.replies[-1]
        assert latest["messages"][3]["content"] == "Clarify visibility."
        sections = {section["title"]: section for section in latest["sections"]}
        assert set(sections) >= {
            "Frozen Session Prefix",
            "Tail Corrections",
            "Tool Schemas",
            "Transcript",
        }
        assert "Teach MVCC" in sections["Transcript"]["content"]
        assert learn.replies[-1] in sections["Transcript"]["content"]
        assert "Clarify visibility." in sections["Transcript"]["content"]
        assert [section["id"] for section in latest["sections"]] == [
            "frozen-session-prefix",
            "tail-corrections",
            "tool-schemas",
            "transcript",
        ]


def test_later_capture_separates_and_redacts_tail_corrections_from_transcript(
    temp_db_paths: dict[str, Path],
) -> None:
    secret = "sk-capture-secret-54321"
    learn = RecordingLearnModel(
        replies=["First reply.", "Second reply."],
    )
    verifier = RecordingVerifierModel(
        payloads=[
            {
                "status": "correction_needed",
                "note": "Readers never see uncommitted writes.",
                "claim_id": "c1",
                "source_ids": ["src-pg-docs"],
                "pointer": f"TAIL_POINTER_MARKER address {secret}",
            },
            {"status": "verified", "note": "ok"},
        ]
    )
    app = create_app()
    app.state.model_factory = lambda provider, model_id, session_id=None: (
        verifier if session_id and str(session_id).endswith(":verification") else learn
    )
    with TestClient(app) as client:
        seed_provider(client)
        assert client.patch(
            "/api/providers/openai",
            json={"api_key": secret},
        ).status_code == 200
        seed_subject_curriculum(client)
        assert client.patch(
            "/api/subjects/db",
            json={"description": f"Database internals; never store {secret}"},
        ).status_code == 200
        seed_active_pack(temp_db_paths["workbench_db"])
        assert client.put(
            "/api/settings/diagnostics",
            json={"prompt_capture_enabled": True},
        ).status_code == 200

        session_id = _create_learn_session(client)
        first = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Teach MVCC"},
        )
        assert first.status_code == 200, first.text
        parse_sse(first.text)

        second = client.post(
            "/api/chat/stream",
            json={
                "session_id": session_id,
                "message": f"Clarify visibility for {secret}",
            },
        )
        assert second.status_code == 200, second.text
        parse_sse(second.text)
        actual = learn.recorded_messages[-1]
        assert [getattr(message, "type", "") for message in actual] == [
            "system",
            "human",
            "ai",
            "human",
            "human",
        ]
        assert "TAIL_POINTER_MARKER" in str(actual[-1].content)
        assert secret in str(actual[-1].content)

        captured = client.get(f"/api/sessions/{session_id}/opening-prompt").json()
        latest = captured["latest"]
        assert latest["captured"] is True
        assert [message["role"] for message in latest["messages"]] == [
            "system",
            "user",
            "assistant",
            "user",
            "user",
        ]
        assert "TAIL_POINTER_MARKER" in latest["messages"][-1]["content"]
        sections = latest["sections"]
        assert [section["id"] for section in sections] == [
            "frozen-session-prefix",
            "tail-corrections",
            "tool-schemas",
            "transcript",
        ]
        by_id = {section["id"]: section["content"] for section in sections}
        assert "TAIL_POINTER_MARKER" in by_id["tail-corrections"]
        assert "TAIL_POINTER_MARKER" not in by_id["transcript"]
        assert "Source-Material Corrections From Previous Reply" not in by_id["transcript"]
        assert "Source-Material Corrections From Previous Reply" in by_id["tail-corrections"]
        assert "Clarify visibility" in by_id["transcript"]
        assert "Teach MVCC" in by_id["transcript"]
        assert "[REDACTED]" in by_id["frozen-session-prefix"]
        assert "[REDACTED]" in by_id["tail-corrections"]
        assert "[REDACTED]" in by_id["transcript"]
        assert "save_teaching_anchor" in by_id["tool-schemas"]
        assert secret not in json.dumps(captured, ensure_ascii=False)


def test_resumed_session_with_existing_tool_history_captures_latest_without_opening(
    temp_db_paths: dict[str, Path],
) -> None:
    fake = FakeStudyModel(
        reply_text="Grounded resumed reply.",
        scripted_tool_calls=[
            {
                "id": "call-resume-anchor",
                "name": "save_teaching_anchor",
                "args": {
                    "subtopic_id": "db.mvcc",
                    "title": "Resumed Tool Anchor",
                    "scenario": "Snapshot example.",
                    "explanation_hook": "Stable head.",
                    "mental_model": "Captured resumed request.",
                },
            }
        ],
    )
    verifier = RecordingVerifierModel()
    app = create_app()
    app.state.model_factory = lambda provider, model_id, session_id=None: (
        verifier if session_id and str(session_id).endswith(":verification") else fake
    )
    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(temp_db_paths["workbench_db"])
        session_id = _create_learn_session(client)

        first = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Teach MVCC with a tool."},
        )
        assert first.status_code == 200, first.text
        parse_sse(first.text)
        assert len(fake.recorded_messages) == 2
        assert any(
            getattr(message, "type", "") == "tool"
            for message in fake.recorded_messages[-1]
        )

        assert client.put(
            "/api/settings/diagnostics",
            json={"prompt_capture_enabled": True},
        ).status_code == 200
        assert client.post(f"/api/sessions/{session_id}/pause").status_code == 200
        assert client.post(f"/api/sessions/{session_id}/resume").status_code == 200

    # Reload against the same temporary databases, then send a resumed request.
    fake.scripted_tool_calls = []
    app2 = create_app()
    app2.state.model_factory = lambda provider, model_id, session_id=None: (
        verifier if session_id and str(session_id).endswith(":verification") else fake
    )
    with TestClient(app2) as client2:
        resumed = client2.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Continue after reload."},
        )
        assert resumed.status_code == 200, resumed.text
        parse_sse(resumed.text)
        actual = fake.recorded_messages[-1]
        assert "tool" in [getattr(message, "type", "") for message in actual]
        assert actual[-1].content == "Continue after reload."

        captured = client2.get(f"/api/sessions/{session_id}/opening-prompt").json()
        assert captured["captured"] is False
        latest = captured["latest"]
        assert latest["captured"] is True
        assert [message["role"] for message in latest["messages"]] == [
            "system",
            "user",
            "assistant",
            "tool",
            "assistant",
            "user",
        ]
        assert latest["messages"][-1]["content"] == "Continue after reload."
        sections = {section["id"]: section["content"] for section in latest["sections"]}
        assert "Teach MVCC with a tool." in sections["transcript"]
        assert "[tool]" in sections["transcript"]
        assert "Continue after reload." in sections["transcript"]
        assert "Resumed Tool Anchor" in sections["transcript"]


def test_revise_prompt_capture_redacts_opening_latest_and_transient_tail(
    temp_db_paths: dict[str, Path],
) -> None:
    secret = "sk-revise-prompt-secret-24680"
    revise = RecordingLearnModel(replies=["Grounded revision reply."])
    app = create_app()
    app.state.model_factory = lambda provider, model_id, session_id=None: revise
    db_path = temp_db_paths["workbench_db"]

    with TestClient(app) as client:
        seed_provider(client)
        assert client.patch(
            "/api/providers/openai",
            json={"api_key": secret},
        ).status_code == 200
        seed_subject_curriculum(client)
        assert client.patch(
            "/api/subjects/db",
            json={"description": f"Database internals; never store {secret}"},
        ).status_code == 200
        seed_active_pack(db_path)
        assert client.put(
            "/api/settings/diagnostics",
            json={"prompt_capture_enabled": True},
        ).status_code == 200

        session_id = _create_revise_session(client)
        first = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "First revise question."},
        )
        assert first.status_code == 200, first.text
        parse_sse(first.text)
        assert len(revise.recorded_messages) == 1
        first_call = revise.recorded_messages[0]
        assert [getattr(message, "type", "") for message in first_call] == ["system", "human"]
        prefix = str(first_call[0].content)
        assert "## Revision Rules" in prefix
        assert secret in prefix

        opening = client.get(f"/api/sessions/{session_id}/opening-prompt").json()
        assert opening["captured"] is True
        assert opening["provider_id"] == "openai"
        assert opening["model_id"] == "gpt-4o-mini"
        assert [message["role"] for message in opening["messages"]] == ["system", "user"]
        assert [section["id"] for section in opening["sections"]] == [
            "frozen-session-prefix",
            "tail-corrections",
            "tool-schemas",
            "transcript",
        ]
        opening_by_id = {section["id"]: section["content"] for section in opening["sections"]}
        assert opening_by_id["frozen-session-prefix"] == prefix.replace(secret, "[REDACTED]")
        assert opening_by_id["tail-corrections"] == "No corrective pointers applied."
        assert "get_topic_context" not in opening_by_id["tool-schemas"]
        assert "save_teaching_anchor" in opening_by_id["tool-schemas"]
        assert "First revise question." in opening_by_id["transcript"]
        assert "[REDACTED]" in opening_by_id["frozen-session-prefix"]
        assert secret not in json.dumps(opening, ensure_ascii=False)
        opening_raw = opening["raw_text"]

        pointer = {
            "id": "revise-ptr-1",
            "status": "correction_needed",
            "note": f"Correct the revision wording for {secret}",
            "pointer": f"REVISE_TRANSIENT_TAIL_MARKER address {secret}",
            "claim_id": "c1",
            "source_ids": ["src-pg-docs"],
        }
        with closing(connect_db(db_path)) as con:
            row = con.execute(
                "SELECT data_json FROM sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
            data = load_json(row["data_json"], {})
            data["verification_pointers"] = [pointer]
            with con:
                con.execute(
                    "UPDATE sessions SET data_json = ? WHERE id = ?",
                    (dump_json(data), session_id),
                )

        second = client.post(
            "/api/chat/stream",
            json={
                "session_id": session_id,
                "message": f"Second revise question {secret}.",
            },
        )
        assert second.status_code == 200, second.text
        parse_sse(second.text)
        assert len(revise.recorded_messages) == 2
        second_call = revise.recorded_messages[-1]
        assert [getattr(message, "type", "") for message in second_call] == [
            "system",
            "human",
            "ai",
            "human",
            "human",
        ]
        assert str(second_call[0].content) == prefix
        assert "REVISE_TRANSIENT_TAIL_MARKER" in str(second_call[-1].content)
        assert secret in str(second_call[-1].content)

        captured = client.get(f"/api/sessions/{session_id}/opening-prompt").json()
        assert captured["captured"] is True
        assert captured["raw_text"] == opening_raw
        latest = captured["latest"]
        assert latest["captured"] is True
        assert [message["role"] for message in latest["messages"]] == [
            "system",
            "user",
            "assistant",
            "user",
            "user",
        ]
        assert [section["id"] for section in latest["sections"]] == [
            "frozen-session-prefix",
            "tail-corrections",
            "tool-schemas",
            "transcript",
        ]
        latest_by_id = {section["id"]: section["content"] for section in latest["sections"]}
        assert "REVISE_TRANSIENT_TAIL_MARKER" in latest_by_id["tail-corrections"]
        assert "Source-Material Corrections From Previous Reply" in latest_by_id[
            "tail-corrections"
        ]
        assert "REVISE_TRANSIENT_TAIL_MARKER" not in latest_by_id["transcript"]
        assert "Source-Material Corrections From Previous Reply" not in latest_by_id[
            "transcript"
        ]
        assert "First revise question." in latest_by_id["transcript"]
        assert "Grounded revision reply." in latest_by_id["transcript"]
        assert "Second revise question [REDACTED]." in latest_by_id["transcript"]
        assert "get_topic_context" not in latest_by_id["tool-schemas"]
        assert "save_teaching_anchor" in latest_by_id["tool-schemas"]
        assert "[REDACTED]" in latest_by_id["frozen-session-prefix"]
        assert "[REDACTED]" in latest_by_id["tail-corrections"]
        assert "[REDACTED]" in latest_by_id["transcript"]
        assert secret not in json.dumps(captured, ensure_ascii=False)
        assert "REVISE_TRANSIENT_TAIL_MARKER" not in json.dumps(
            opening,
            ensure_ascii=False,
        )

    app2 = create_app()
    with TestClient(app2) as client2:
        reloaded = client2.get(f"/api/sessions/{session_id}/opening-prompt").json()
        assert reloaded["captured"] is True
        assert reloaded["latest"]["captured"] is True
        reloaded_by_id = {
            section["id"]: section["content"] for section in reloaded["latest"]["sections"]
        }
        assert "REVISE_TRANSIENT_TAIL_MARKER" in reloaded_by_id["tail-corrections"]
        assert "REVISE_TRANSIENT_TAIL_MARKER" not in reloaded_by_id["transcript"]
        assert "Second revise question [REDACTED]." in reloaded_by_id["transcript"]
        assert secret not in json.dumps(reloaded, ensure_ascii=False)


def test_revise_latest_prompt_capture_refreshes_during_tool_loop(
    temp_db_paths: dict[str, Path],
) -> None:
    fake = FakeStudyModel(
        reply_text="Grounded revision reply.",
        scripted_tool_calls=[
            {
                "id": "call-revise-capture-anchor",
                "name": "save_teaching_anchor",
                "args": {
                    "subtopic_id": "db.mvcc",
                    "title": "Revise Capture Anchor",
                    "scenario": "Snapshot example.",
                    "explanation_hook": "Stable head.",
                    "mental_model": "Tool loop capture.",
                },
            }
        ],
    )
    app = create_app()
    app.state.model_factory = lambda provider, model_id, session_id=None: fake
    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(temp_db_paths["workbench_db"])
        assert client.put(
            "/api/settings/diagnostics",
            json={"prompt_capture_enabled": True},
        ).status_code == 200

        session_id = _create_revise_session(client)
        response = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Revise MVCC with a tool."},
        )
        assert response.status_code == 200, response.text
        parse_sse(response.text)
        assert len(fake.recorded_messages) == 2

        captured = client.get(f"/api/sessions/{session_id}/opening-prompt").json()
        assert captured["captured"] is True
        assert [message["role"] for message in captured["messages"]] == ["system", "user"]
        latest = captured["latest"]
        assert latest["captured"] is True
        assert [message["role"] for message in latest["messages"]] == [
            "system",
            "user",
            "assistant",
            "tool",
        ]
        sections = {section["id"]: section["content"] for section in latest["sections"]}
        assert "Revise MVCC with a tool." in sections["transcript"]
        assert "[tool]" in sections["transcript"]
        assert "save_teaching_anchor" in sections["tool-schemas"]
        assert "get_topic_context" not in sections["tool-schemas"]


def test_prompt_snapshot_lifecycle_clears_stale_identity_and_preserves_same_cycle_opening(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    _learn, _verifier = _seed_models(app)
    db_path = temp_db_paths["workbench_db"]
    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(db_path)
        _add_btree_target_and_pack(client, db_path)
        assert client.put(
            "/api/settings/diagnostics",
            json={"prompt_capture_enabled": True},
        ).status_code == 200

        session_id = _create_learn_session(client)
        first = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Teach MVCC."},
        )
        assert first.status_code == 200, first.text
        parse_sse(first.text)
        opening = client.get(f"/api/sessions/{session_id}/opening-prompt").json()
        assert opening["captured"] is True
        assert "latest" not in opening
        opening_raw = opening["raw_text"]
        opening_frozen = _prompt_sections(opening)["frozen-session-prefix"]
        assert "You are the `learn`" in opening_frozen
        assert "Target Subtopic: MVCC Isolation (db.mvcc)" in opening_frozen
        assert "You are the `revise`" not in opening_frozen

        # Same-cycle later turns refresh latest without replacing immutable opening.
        second = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Clarify MVCC."},
        )
        assert second.status_code == 200, second.text
        parse_sse(second.text)
        same_cycle = client.get(f"/api/sessions/{session_id}/opening-prompt").json()
        assert same_cycle["captured"] is True
        assert same_cycle["raw_text"] == opening_raw
        latest_before = same_cycle["latest"]
        assert latest_before["captured"] is True
        assert _prompt_sections(latest_before)["frozen-session-prefix"] == opening_frozen
        transcript_before = _prompt_sections(latest_before)["transcript"]
        assert "Teach MVCC." in transcript_before
        assert "Clarify MVCC." in transcript_before

        # Non-identity updates preserve the same snapshots byte-for-byte.
        stable = client.patch(
            f"/api/sessions/{session_id}",
            json={"summary": "Covered MVCC basics", "model_id": "gpt-4o"},
        )
        assert stable.status_code == 200, stable.text
        unchanged = client.get(f"/api/sessions/{session_id}/opening-prompt").json()
        assert unchanged["captured"] is True
        assert unchanged["raw_text"] == opening_raw
        assert unchanged["latest"]["raw_text"] == latest_before["raw_text"]

        # A rejected target update must not clear persisted snapshots.
        rejected = client.patch(
            f"/api/sessions/{session_id}",
            json={"targets": ["db.nope"]},
        )
        assert rejected.status_code == 400, rejected.text
        after_rejected = client.get(f"/api/sessions/{session_id}/opening-prompt").json()
        assert after_rejected["captured"] is True
        assert after_rejected["raw_text"] == opening_raw

        # Target identity change invalidates stale opening/latest snapshots immediately.
        retargeted = client.patch(
            f"/api/sessions/{session_id}",
            json={"targets": ["db.btree"]},
        )
        assert retargeted.status_code == 200, retargeted.text
        after_retarget = client.get(f"/api/sessions/{session_id}/opening-prompt").json()
        assert after_retarget["captured"] is False
        assert "latest" not in after_retarget
        assert after_retarget["raw_text"] == ""
        assert "MVCC Isolation" not in json.dumps(after_retarget, ensure_ascii=False)

        third = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Teach B-trees."},
        )
        assert third.status_code == 200, third.text
        parse_sse(third.text)
        after_third = client.get(f"/api/sessions/{session_id}/opening-prompt").json()
        assert after_third["captured"] is False
        third_latest = after_third["latest"]
        assert third_latest["captured"] is True
        third_frozen = _prompt_sections(third_latest)["frozen-session-prefix"]
        assert "You are the `learn`" in third_frozen
        assert "Target Subtopic: B-Tree Indexes (db.btree)" in third_frozen
        assert "B-TREE_CLAIM" in third_frozen
        assert "MVCC Isolation (db.mvcc)" not in third_frozen
        assert "MVCC keeps row versions" not in third_frozen

        fourth = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Continue B-trees."},
        )
        assert fourth.status_code == 200, fourth.text
        parse_sse(fourth.text)
        after_fourth = client.get(f"/api/sessions/{session_id}/opening-prompt").json()
        assert after_fourth["captured"] is False
        fourth_latest = after_fourth["latest"]
        assert _prompt_sections(fourth_latest)["frozen-session-prefix"] == third_frozen
        assert "Continue B-trees." in _prompt_sections(fourth_latest)["transcript"]

        # Mode identity change clears the previous identity's latest snapshot too.
        switched = client.patch(
            f"/api/sessions/{session_id}",
            json={"mode": "revise"},
        )
        assert switched.status_code == 200, switched.text
        after_mode = client.get(f"/api/sessions/{session_id}/opening-prompt").json()
        assert after_mode["captured"] is False
        assert "latest" not in after_mode
        assert after_mode["raw_text"] == ""

        fifth = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Revise B-trees."},
        )
        assert fifth.status_code == 200, fifth.text
        parse_sse(fifth.text)
        after_revise = client.get(f"/api/sessions/{session_id}/opening-prompt").json()
        assert after_revise["captured"] is False
        revise_latest = after_revise["latest"]
        revise_frozen = _prompt_sections(revise_latest)["frozen-session-prefix"]
        assert "You are the `revise`" in revise_frozen
        assert "You are the `learn`" not in revise_frozen
        assert "Target Subtopic: B-Tree Indexes (db.btree)" in revise_frozen


def test_per_turn_target_override_resets_stale_prompt_snapshots_and_fresh_session_captures_opening(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    _learn, _verifier = _seed_models(app)
    db_path = temp_db_paths["workbench_db"]
    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(db_path)
        _add_btree_target_and_pack(client, db_path)
        assert client.put(
            "/api/settings/diagnostics",
            json={"prompt_capture_enabled": True},
        ).status_code == 200

        session_id = _create_learn_session(client)
        first = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Teach MVCC."},
        )
        assert first.status_code == 200, first.text
        parse_sse(first.text)
        opening = client.get(f"/api/sessions/{session_id}/opening-prompt").json()
        assert opening["captured"] is True
        old_opening_raw = opening["raw_text"]
        assert "MVCC Isolation (db.mvcc)" in _prompt_sections(opening)["frozen-session-prefix"]

        second = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Clarify MVCC."},
        )
        assert second.status_code == 200, second.text
        parse_sse(second.text)
        assert client.get(f"/api/sessions/{session_id}/opening-prompt").json()["latest"][
            "captured"
        ] is True

        override = client.post(
            "/api/chat/stream",
            json={
                "session_id": session_id,
                "message": "Teach B-trees instead.",
                "subtopic_ids": ["db.btree"],
            },
        )
        assert override.status_code == 200, override.text
        parse_sse(override.text)
        assert client.get(f"/api/sessions/{session_id}").json()["targets"] == ["db.btree"]
        after_override = client.get(f"/api/sessions/{session_id}/opening-prompt").json()
        assert after_override["captured"] is False
        assert old_opening_raw not in json.dumps(after_override, ensure_ascii=False)
        latest = after_override["latest"]
        assert latest["captured"] is True
        latest_frozen = _prompt_sections(latest)["frozen-session-prefix"]
        assert "Target Subtopic: B-Tree Indexes (db.btree)" in latest_frozen
        assert "B-TREE_CLAIM" in latest_frozen
        assert "MVCC Isolation (db.mvcc)" not in latest_frozen

        # A fresh session whose first turn overrides targets captures that new cycle's opening.
        fresh_id = _create_learn_session(client)
        fresh = client.post(
            "/api/chat/stream",
            json={
                "session_id": fresh_id,
                "message": "Teach B-trees from the start.",
                "subtopic_ids": ["db.btree"],
            },
        )
        assert fresh.status_code == 200, fresh.text
        parse_sse(fresh.text)
        fresh_opening = client.get(f"/api/sessions/{fresh_id}/opening-prompt").json()
        assert fresh_opening["captured"] is True
        assert "latest" not in fresh_opening
        fresh_frozen = _prompt_sections(fresh_opening)["frozen-session-prefix"]
        assert "Target Subtopic: B-Tree Indexes (db.btree)" in fresh_frozen
        assert "B-TREE_CLAIM" in fresh_frozen
        assert "MVCC Isolation (db.mvcc)" not in fresh_frozen
