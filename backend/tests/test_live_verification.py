"""End-to-end HTTP SSE tests for the Phase 2 live verification sidecar."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import closing
import asyncio
import json
from pathlib import Path
import threading
from typing import Any

from fastapi.testclient import TestClient
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from pydantic import Field

from app.db import connect_db, utc_now_iso
from app.domain.knowledge_packs import commit_research_batch
from app.main import create_app


def _parse_sse(raw: str) -> list[tuple[str, dict[str, Any]]]:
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


class FakeLearnModel(BaseChatModel):
    """Deterministic fake teaching model that records every prompt it receives."""

    replies: list[str] = Field(default_factory=list)
    recorded_messages: list[list[BaseMessage]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "fake-learn"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "FakeLearnModel":
        return self.model_copy()

    def _build_reply(self, messages: list[BaseMessage]) -> AIMessage:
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
    fail: bool = False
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
        if self.fail:
            raise RuntimeError("verifier unavailable")
        idx = min(len(self.recorded_messages) - 1, len(self.payloads) - 1)
        payload = self.payloads[idx] if self.payloads else {"status": "verified", "note": "ok"}
        return ChatResult(
            generations=[ChatGeneration(message=AIMessage(content=json.dumps(payload)))]
        )


def _seed_provider(client: TestClient) -> None:
    if client.get("/api/providers/openai").status_code == 404:
        resp = client.post(
            "/api/providers",
            json={
                "id": "openai",
                "name": "OpenAI",
                "kind": "openai",
                "api_key": "sk-test-verification",
                "default_model": "gpt-4o-mini",
                "is_enabled": True,
            },
        )
        assert resp.status_code == 201, resp.text


def _seed_subject_curriculum(client: TestClient) -> None:
    resp = client.post(
        "/api/subjects",
        json={
            "id": "db",
            "title": "Databases",
            "description": "Database internals study track",
            "goal": {
                "purpose": "Backend engineering interviews",
                "urgency": "high",
                "target_depth": "deep",
            },
            "milestones": [
                {
                    "id": "interview-ready",
                    "label": "Interview Ready",
                    "description": "Explain anomalies and trade-offs independently",
                    "default_level": 3,
                }
            ],
        },
    )
    assert resp.status_code == 201, resp.text
    t_resp = client.post(
        "/api/curriculum/topics",
        json={"id": "db.tx", "subject_id": "db", "title": "Transactions"},
    )
    assert t_resp.status_code == 201, t_resp.text
    st_resp = client.post(
        "/api/curriculum/subtopics",
        json={
            "id": "db.mvcc",
            "subject_id": "db",
            "topic_id": "db.tx",
            "title": "MVCC Isolation",
            "description": "Multi-version concurrency control and snapshot isolation.",
            "outcomes": {"interview_ready": "Explain MVCC visibility rules and write skew."},
        },
    )
    assert st_resp.status_code == 201, st_resp.text


def _seed_active_pack(db_path: Path) -> None:
    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute(
                """
                INSERT OR IGNORE INTO sources (id, authority_type, evidence_quality, status, title, url, created_at, updated_at)
                VALUES ('src-pg-docs', 'primary_documentation', 'primary', 'active', 'PostgreSQL MVCC Docs', 'https://www.postgresql.org/docs/current/mvcc.html', ?, ?)
                """,
                (now_iso, now_iso),
            )
            con.execute(
                """
                INSERT OR IGNORE INTO source_subjects (source_id, subject_id, position)
                VALUES ('src-pg-docs', 'db', 0)
                """
            )
            draft = {
                "pack_id": "db.db.mvcc.pack",
                "subtopic_id": "db.mvcc",
                "title": "MVCC Isolation",
                "version_scope": "PostgreSQL 16",
                "outcomes": {"interview_ready": "Explain MVCC visibility rules and write skew."},
                "sources": ["src-pg-docs"],
                "claims": [
                    {
                        "claim_id": "c1",
                        "statement": "MVCC keeps row versions with transaction IDs so readers do not block writers.",
                        "claim_type": "mechanism",
                        "source_ids": ["src-pg-docs"],
                        "locators": [{"source_id": "src-pg-docs", "section": "13.1"}],
                    }
                ],
                "misconceptions": [
                    {
                        "misconception": "Snapshot isolation prevents all serializability anomalies.",
                        "correction": "Snapshot isolation still permits write skew.",
                        "source_ids": ["src-pg-docs"],
                    }
                ],
            }
            commit_research_batch(con, "db", packs=[draft], author="test")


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
                "note": "Corrected turn matches the active Knowledge Pack claim c1.",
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
            < event_names1.index("verification")
            < event_names1.index("final")
        )

        verifications1 = [data for name, data in events1 if name == "verification"]
        assert len(verifications1) == 1
        verification1 = verifications1[0]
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
        turns = client.get(f"/api/sessions/{session_id}/turns").json()["turns"]
        assistant_turn = turns[-1]
        assert assistant_turn["role"] == "assistant"
        assert assistant_turn["metadata"]["verification"]["status"] == "correction_needed"
        assert assistant_turn["metadata"]["verification"]["pointer"] == verification1["pointer"]
        assert assistant_turn["metadata"]["verification"]["note"] == verification1["note"]
        assert assistant_turn["metadata"]["verification"]["claim_id"] == "c1"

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
        assert verifications2[0]["note"] == "Corrected turn matches the active Knowledge Pack claim c1."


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
                        "note": "Matches active Knowledge Pack claim c1.",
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
        verification_events = [data for name, data in events if name == "verification"]
        assert len(verification_events) == 1
        assert verification_events[0]["status"] == "verified"
        assert events[-1][0] == "done"


def test_verifier_failure_is_non_fatal_and_skips_verification_metadata(
    temp_db_paths: dict[str, Path],
) -> None:
    learn = FakeLearnModel(replies=["MVCC keeps row versions with transaction IDs."])
    verifier = FakeVerifierModel(fail=True)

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
        assert "verification" not in event_names
        assert "final" in event_names
        assert event_names[-1] == "done"

        assert verifier.recorded_messages
        turns = client.get(f"/api/sessions/{session_id}/turns").json()["turns"]
        assistant = turns[-1]
        assert assistant["role"] == "assistant"
        assert assistant["content"] == "MVCC keeps row versions with transaction IDs."
        assert "verification" not in assistant["metadata"]
