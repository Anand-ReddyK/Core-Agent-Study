"""HTTP/SSE + interrupt/resume tests for the AI Curriculum Builder onboarding graph."""

from __future__ import annotations

from collections.abc import AsyncIterator
import json
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from pydantic import Field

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


class FakeOnboardingModel(BaseChatModel):
    """Fake BaseChatModel returning deterministic JSON curriculum drafts."""

    response_text: str = ""
    recorded_messages: list[list[BaseMessage]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "fake-onboarding"

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.recorded_messages.append(list(messages))
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=self.response_text))])

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        self.recorded_messages.append(list(messages))
        chunk = AIMessageChunk(content=self.response_text)
        if run_manager:
            await run_manager.on_llm_new_token(
                self.response_text,
                chunk=ChatGenerationChunk(message=chunk),
            )
        yield ChatGenerationChunk(message=chunk)


def _seed_provider(client: TestClient, provider_id: str = "openai", model_id: str = "gpt-4o-mini") -> None:
    resp = client.post(
        "/api/providers",
        json={
            "id": provider_id,
            "name": "OpenAI",
            "kind": "openai",
            "api_key": "sk-test-onboarding-secret",
            "default_model": model_id,
            "is_enabled": True,
        },
    )
    assert resp.status_code == 201, resp.text


def _seed_search(
    client: TestClient,
    *,
    api_key: str = "tvly-test-onboarding-key",
    fallback_enabled: bool = False,
) -> None:
    resp = client.put(
        "/api/settings/search",
        json={
            "provider": "tavily",
            "api_key": api_key,
            "is_enabled": True,
            "fallback_enabled": fallback_enabled,
        },
    )
    assert resp.status_code == 200, resp.text


def _grounded_transport(
    *,
    excerpt: str = "Python implements iteration with the iterator protocol and generators.",
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.tavily.com":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "title": "Python Docs",
                            "url": "https://docs.python.org/3/",
                            "content": "Official Python documentation.",
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=f"<html><head><title>Python Docs</title></head><body><p>{excerpt}</p></body></html>",
        )

    return httpx.MockTransport(handler)


def _seed_existing_subject(client: TestClient, subject_id: str = "existing-db") -> None:
    assert (
        client.post(
            "/api/subjects",
            json={"id": subject_id, "title": "Databases", "description": "Existing subject"},
        ).status_code
        == 201
    )
    assert (
        client.post(
            "/api/curriculum/topics",
            json={"id": f"{subject_id}.t1", "subject_id": subject_id, "title": "Storage"},
        ).status_code
        == 201
    )
    assert (
        client.post(
            "/api/curriculum/subtopics",
            json={
                "id": f"{subject_id}.t1.s1",
                "subject_id": subject_id,
                "topic_id": f"{subject_id}.t1",
                "title": "B-Trees",
            },
        ).status_code
        == 201
    )


def _sample_draft_json() -> str:
    return json.dumps(
        {
            "subject": {
                "id": "python-prep",
                "title": "Python Prep",
                "description": "Core Python for backend engineering",
                "goal": {"purpose": "Backend interviews", "urgency": "high", "target_depth": "deep"},
                "cadence": {"frequency": "daily", "target_session_minutes": 45},
                "milestones": [{"id": "basics", "label": "Basics", "default_level": 2.0}],
            },
            "sources": [
                {
                    "id": "PY-DOCS",
                    "title": "Python Official Docs",
                    "url": "https://docs.python.org/3/",
                    "kind": "docs",
                }
            ],
            "topics": [
                {
                    "id": "python-prep.core",
                    "title": "Core Language",
                    "description": "Syntax and runtime fundamentals",
                    "position": 0,
                    "subtopics": [
                        {
                            "id": "python-prep.core.data-model",
                            "title": "Data Model",
                            "position": 0,
                            "outcomes": ["Explain dunder methods"],
                            "prerequisites": [],
                            "source_ids": ["PY-DOCS"],
                        },
                        {
                            "id": "python-prep.core.iterators",
                            "title": "Iterators & Generators",
                            "position": 1,
                            "outcomes": ["Write lazy generators"],
                            "prerequisites": ["python-prep.core.data-model"],
                            "source_ids": ["PY-DOCS"],
                        },
                    ],
                }
            ],
        }
    )


def test_onboarding_stream_review_edit_and_approve_persists_isolated_subject(
    temp_db_paths: dict[str, Path],
) -> None:
    fake_model = FakeOnboardingModel(response_text=_sample_draft_json())
    app = create_app()
    app.state.model_factory = lambda provider, model_id, session_id=None: fake_model
    app.state.http_transport = _grounded_transport()

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        _seed_existing_subject(client, "existing-db")

        stream_resp = client.post(
            "/api/onboarding/stream",
            json={
                "prompt": "Build a Python Prep subject for backend engineering interviews.",
                "goal": {"purpose": "Backend interviews", "urgency": "high", "target_depth": "deep"},
                "milestones": [{"id": "basics", "label": "Basics", "default_level": 2.0}],
                "cadence": {"frequency": "daily", "target_session_minutes": 45},
                "use_web_search": True,
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        )
        assert stream_resp.status_code == 200, stream_resp.text
        events = _parse_sse(stream_resp.text)
        names = [name for name, _ in events]
        assert "interrupt" in names
        assert names[-1] == "done"

        interrupt_data = next(data for name, data in events if name == "interrupt")
        thread_id = interrupt_data["thread_id"]
        assert thread_id.startswith("onboarding-")
        payload = interrupt_data["payload"]
        assert payload["kind"] == "curriculum_onboarding_review"
        assert payload["subject"]["id"] == "python-prep"
        assert payload["validation_errors"] == []
        assert payload["search_errors"] == []
        assert len(payload["topics"]) == 1
        assert len(payload["topics"][0]["subtopics"]) == 2
        assert payload["sources"][0]["id"] == "PY-DOCS"
        assert payload["grounding_ready"] is True
        assert "iterator protocol" in payload["read_sources"][0]["excerpt"]

        # No session rows should exist before or during onboarding
        assert client.get("/api/sessions").json() == []
        # Subject must not be persisted until approval
        assert client.get("/api/subjects/python-prep").status_code == 404

        # Resume with edits to goal, milestones, topics, prerequisites, and sources
        edited_subject = dict(payload["subject"])
        edited_subject["goal"] = {
            "purpose": "Senior backend systems interviews",
            "urgency": "high",
            "target_depth": "deep",
        }
        edited_subject["milestones"] = [
            {"id": "fluent", "label": "Fluent Python", "default_level": 3.0}
        ]
        edited_topics = [
            {
                "id": "python-prep.core",
                "title": "Core Language",
                "order_index": 0,
                "subtopics": [
                    {
                        "id": "python-prep.core.data-model",
                        "title": "Data Model",
                        "order_index": 0,
                        "outcomes": {"o1": "Explain dunder methods"},
                        "prerequisites": [],
                        "source_ids": ["PY-DOCS"],
                    },
                    {
                        "id": "python-prep.core.iterators",
                        "title": "Iterators & Generators",
                        "order_index": 1,
                        "outcomes": {"o1": "Write lazy generators"},
                        "prerequisites": ["python-prep.core.data-model"],
                        "source_ids": ["PY-DOCS"],
                    },
                ],
            }
        ]
        edited_sources = [
            *payload["sources"],
            {
                "id": "PY-TYPING",
                "title": "Python typing module",
                "url": "https://docs.python.org/3/library/typing.html",
                "authority_type": "primary_documentation",
                "evidence_quality": "primary",
            },
        ]

        stale_resp = client.post(
            "/api/onboarding/resume",
            json={
                "thread_id": thread_id,
                "interrupt_id": interrupt_data.get("interrupt_id"),
                "value": {
                    "decision": "approve",
                    "subject": edited_subject,
                    "topics": edited_topics,
                    "sources": edited_sources,
                },
            },
        )
        assert stale_resp.status_code == 200, stale_resp.text
        stale_intr = next(
            data for name, data in _parse_sse(stale_resp.text) if name == "interrupt"
        )
        assert any(
            "stale" in err.lower()
            for err in stale_intr["payload"]["validation_errors"]
        )
        assert stale_intr["payload"]["subject"]["goal"]["purpose"] == (
            "Senior backend systems interviews"
        )
        assert client.get("/api/subjects/python-prep").status_code == 404

        # Material scope changed, so refresh research before approving.
        retry_resp = client.post(
            "/api/onboarding/resume",
            json={"thread_id": thread_id, "value": {"decision": "retry_research"}},
        )
        assert retry_resp.status_code == 200, retry_resp.text
        retry_events = _parse_sse(retry_resp.text)
        refreshed = next(data for name, data in retry_events if name == "interrupt")
        assert refreshed["payload"]["kind"] == "curriculum_onboarding_review"
        assert refreshed["payload"]["search_primary_ok"] is True
        assert refreshed["payload"]["subject"]["goal"]["purpose"] == (
            "Senior backend systems interviews"
        )

        resume_resp = client.post(
            "/api/onboarding/resume",
            json={"thread_id": thread_id, "value": {"decision": "approve"}},
        )
        assert resume_resp.status_code == 200, resume_resp.text
        resume_events = _parse_sse(resume_resp.text)
        final_data = next(data for name, data in resume_events if name == "final")
        assert final_data["created_subject_id"] == "python-prep"
        assert final_data["cancelled"] is False
        done_data = resume_events[-1][1]
        assert done_data["interrupted"] is False
        assert done_data["created_subject_id"] == "python-prep"

        # Verify persisted Subject and curriculum
        created = client.get("/api/subjects/python-prep")
        assert created.status_code == 200
        subj_json = created.json()
        assert subj_json["goal"]["purpose"] == "Senior backend systems interviews"
        assert subj_json["milestones"][0]["id"] == "fluent"
        assert subj_json["stats"]["topic_count"] == 1
        assert subj_json["stats"]["subtopic_count"] == 2

        tree = client.get("/api/subjects/python-prep/curriculum").json()
        subs = tree["topics"][0]["subtopics"]
        assert [s["id"] for s in subs] == [
            "python-prep.core.data-model",
            "python-prep.core.iterators",
        ]
        assert subs[1]["prerequisites"] == ["python-prep.core.data-model"]
        assert subs[0]["source_ids"] == ["PY-DOCS"]

        # Verify isolation from existing subject
        existing_tree = client.get("/api/subjects/existing-db/curriculum").json()
        assert [s["id"] for s in existing_tree["topics"][0]["subtopics"]] == ["existing-db.t1.s1"]
        assert client.get("/api/subjects/existing-db/sources").json() == []
        assert sorted(s["id"] for s in client.get("/api/subjects/python-prep/sources").json()) == [
            "PY-DOCS",
            "PY-TYPING",
        ]


def test_onboarding_missing_brief_fields_asks_questions_then_drafts(
    temp_db_paths: dict[str, Path],
) -> None:
    fake_model = FakeOnboardingModel(response_text=_sample_draft_json())
    app = create_app()
    app.state.model_factory = lambda provider, model_id, session_id=None: fake_model
    app.state.http_transport = _grounded_transport()

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)

        stream_resp = client.post(
            "/api/onboarding/stream",
            json={
                "prompt": "I want to learn Python for backend engineering.",
                "use_web_search": True,
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        )
        assert stream_resp.status_code == 200, stream_resp.text
        events = _parse_sse(stream_resp.text)
        intr = next(data for name, data in events if name == "interrupt")
        thread_id = intr["thread_id"]
        assert intr["payload"]["kind"] == "curriculum_onboarding_questions"
        assert intr["payload"]["missing_fields"] == ["goal", "milestones", "cadence"]
        assert len(intr["payload"]["questions"]) == 3
        clarification = intr["interaction"]
        assert clarification["kind"] == "clarification"
        assert clarification["blocking"] is True
        assert clarification["allowed_answers"] == ["submit", "reject"]
        assert clarification["objective"] == "I want to learn Python for backend engineering."
        ref = {key: clarification[key] for key in ("version", "id", "revision")}

        # Inspect GET /api/onboarding/{thread_id} while paused on questions
        state_resp = client.get(f"/api/onboarding/{thread_id}")
        assert state_resp.status_code == 200
        state_json = state_resp.json()
        assert state_json["has_pending_interrupt"] is True
        assert state_json["pending_interrupt"]["payload"]["kind"] == "curriculum_onboarding_questions"
        assert state_json["pending_interrupt"]["interaction"] == clarification

        # Partial answer (only goal) re-interrupts for milestones and cadence
        partial_resp = client.post(
            "/api/onboarding/resume",
            json={
                "thread_id": thread_id,
                "interaction": ref,
                "value": {"goal": "Backend interviews"},
            },
        )
        assert partial_resp.status_code == 200, partial_resp.text
        partial_intr = next(data for name, data in _parse_sse(partial_resp.text) if name == "interrupt")
        assert partial_intr["payload"]["kind"] == "curriculum_onboarding_questions"
        assert partial_intr["payload"]["missing_fields"] == ["milestones", "cadence"]
        stale = client.post("/api/onboarding/resume", json={
            "thread_id": thread_id, "interaction": ref, "value": {"decision": "reject"},
        })
        assert stale.status_code == 409, stale.text
        assert stale.json()["error"]["code"] == "STALE_INTERACTION"

        # Complete remaining fields -> drafts curriculum -> review interrupt
        complete_resp = client.post(
            "/api/onboarding/resume",
            json={
                "thread_id": thread_id,
                "value": {
                    "milestones": "core-fluency, interview-ready",
                    "cadence": "4x per week, 45 min",
                },
            },
        )
        assert complete_resp.status_code == 200, complete_resp.text
        review_intr = next(data for name, data in _parse_sse(complete_resp.text) if name == "interrupt")
        assert review_intr["payload"]["kind"] == "curriculum_onboarding_review"
        assert review_intr["payload"]["subject"]["id"] == "python-prep"
        assert review_intr["interaction"]["subject_id"] == "python-prep"
        assert review_intr["interaction"]["allowed_answers"] == ["approve", "reject", "retry_research"]

        # Approve without edits commits drafted subject
        approve_resp = client.post(
            "/api/onboarding/resume",
            json={"thread_id": thread_id, "value": {"decision": "approve"}},
        )
        assert approve_resp.status_code == 200, approve_resp.text
        final_data = next(data for name, data in _parse_sse(approve_resp.text) if name == "final")
        assert final_data["created_subject_id"] == "python-prep"
        assert client.get("/api/subjects/python-prep").status_code == 200

        # Completed state is visible via GET /api/onboarding/{thread_id}
        done_state = client.get(f"/api/onboarding/{thread_id}").json()
        assert done_state["has_pending_interrupt"] is False
        assert done_state["created_subject_id"] == "python-prep"
        assert done_state["cancelled"] is False
        # Unknown thread returns 404
        assert client.get("/api/onboarding/onboarding-does-not-exist").status_code == 404


def test_onboarding_cycle_and_invalid_dag_reinterrupt_without_partial_write(
    temp_db_paths: dict[str, Path],
) -> None:
    cyclic_draft = json.dumps(
        {
            "subject": {
                "id": "cyclic-prep",
                "title": "Cyclic Prep",
                "goal": {"purpose": "Test DAG validation"},
                "cadence": {"frequency": "weekly", "target_session_minutes": 30},
                "milestones": [{"id": "m1", "label": "M1"}],
            },
            "sources": [],
            "topics": [
                {
                    "id": "cyclic-prep.t1",
                    "title": "Topic 1",
                    "subtopics": [
                        {
                            "id": "cyclic-prep.t1.a",
                            "title": "A",
                            "prerequisites": ["cyclic-prep.t1.b"],
                        },
                        {
                            "id": "cyclic-prep.t1.b",
                            "title": "B",
                            "prerequisites": ["cyclic-prep.t1.a"],
                        },
                    ],
                }
            ],
        }
    )
    fake_model = FakeOnboardingModel(response_text=cyclic_draft)
    app = create_app()
    app.state.model_factory = lambda provider, model_id, session_id=None: fake_model
    app.state.http_transport = _grounded_transport()

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        _seed_existing_subject(client, "existing-db")

        stream_resp = client.post(
            "/api/onboarding/stream",
            json={
                "prompt": "Build cyclic subject",
                "goal": "Test DAG validation",
                "milestones": ["M1"],
                "cadence": "weekly",
                "use_web_search": True,
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        )
        intr = next(data for name, data in _parse_sse(stream_resp.text) if name == "interrupt")
        thread_id = intr["thread_id"]
        assert any("cycle" in err.lower() for err in intr["payload"]["validation_errors"])

        # Attempting to approve cyclic draft re-interrupts and persists nothing
        retry_resp = client.post(
            "/api/onboarding/resume",
            json={"thread_id": thread_id, "value": {"decision": "approve"}},
        )
        assert retry_resp.status_code == 200
        retry_intr = next(data for name, data in _parse_sse(retry_resp.text) if name == "interrupt")
        assert retry_intr["payload"]["kind"] == "curriculum_onboarding_review"
        assert any("cycle" in err.lower() for err in retry_intr["payload"]["validation_errors"])
        assert client.get("/api/subjects/cyclic-prep").status_code == 404

        # Cross-subject prerequisite reference also re-interrupts cleanly
        cross_topics = [
            {
                "id": "cyclic-prep.t1",
                "title": "Topic 1",
                "subtopics": [
                    {
                        "id": "cyclic-prep.t1.a",
                        "title": "A",
                        "prerequisites": ["existing-db.t1.s1"],
                    }
                ],
            }
        ]
        cross_resp = client.post(
            "/api/onboarding/resume",
            json={
                "thread_id": thread_id,
                "value": {"decision": "approve", "topics": cross_topics},
            },
        )
        cross_intr = next(data for name, data in _parse_sse(cross_resp.text) if name == "interrupt")
        assert any("not in this subject" in err.lower() for err in cross_intr["payload"]["validation_errors"])
        assert client.get("/api/subjects/cyclic-prep").status_code == 404

        # Fixing DAG allows atomic commit
        fixed_topics = [
            {
                "id": "cyclic-prep.t1",
                "title": "Topic 1",
                "subtopics": [
                    {"id": "cyclic-prep.t1.a", "title": "A", "prerequisites": []},
                    {
                        "id": "cyclic-prep.t1.b",
                        "title": "B",
                        "prerequisites": ["cyclic-prep.t1.a"],
                    },
                ],
            }
        ]
        ok_resp = client.post(
            "/api/onboarding/resume",
            json={
                "thread_id": thread_id,
                "value": {"decision": "approve", "topics": fixed_topics},
            },
        )
        final_data = next(data for name, data in _parse_sse(ok_resp.text) if name == "final")
        assert final_data["created_subject_id"] == "cyclic-prep"
        assert client.get("/api/subjects/cyclic-prep").status_code == 200


def test_onboarding_duplicate_subject_id_reinterrupts_without_corrupting_existing(
    temp_db_paths: dict[str, Path],
) -> None:
    dup_draft = json.dumps(
        {
            "subject": {"id": "existing-db", "title": "Overwritten Title"},
            "sources": [],
            "topics": [],
        }
    )
    fake_model = FakeOnboardingModel(response_text=dup_draft)
    app = create_app()
    app.state.model_factory = lambda provider, model_id, session_id=None: fake_model
    app.state.http_transport = _grounded_transport()

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        _seed_existing_subject(client, "existing-db")

        stream_resp = client.post(
            "/api/onboarding/stream",
            json={
                "prompt": "Databases",
                "goal": "Deep dive",
                "milestones": ["Foundations"],
                "cadence": "weekly",
                "use_web_search": True,
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        )
        intr = next(data for name, data in _parse_sse(stream_resp.text) if name == "interrupt")
        thread_id = intr["thread_id"]
        assert any("already exists" in err.lower() for err in intr["payload"]["validation_errors"])

        # Attempting approve re-interrupts and leaves existing-db untouched
        retry_resp = client.post(
            "/api/onboarding/resume",
            json={"thread_id": thread_id, "value": {"decision": "approve"}},
        )
        retry_intr = next(data for name, data in _parse_sse(retry_resp.text) if name == "interrupt")
        assert any("already exists" in err.lower() for err in retry_intr["payload"]["validation_errors"])
        assert client.get("/api/subjects/existing-db").json()["title"] == "Databases"

        # Renaming ID/title is a scope change; refresh research before approving.
        renamed_subject = dict(retry_intr["payload"]["subject"], id="db-v2", title="Databases V2")
        stale_resp = client.post(
            "/api/onboarding/resume",
            json={
                "thread_id": thread_id,
                "value": {"decision": "approve", "subject": renamed_subject},
            },
        )
        stale_intr = next(
            data for name, data in _parse_sse(stale_resp.text) if name == "interrupt"
        )
        assert any(
            "stale" in err.lower() for err in stale_intr["payload"]["validation_errors"]
        )
        retry_resp = client.post(
            "/api/onboarding/resume",
            json={"thread_id": thread_id, "value": {"decision": "retry_research"}},
        )
        refreshed = next(
            data for name, data in _parse_sse(retry_resp.text) if name == "interrupt"
        )
        assert refreshed["payload"]["subject"]["id"] == "db-v2"
        ok_resp = client.post(
            "/api/onboarding/resume",
            json={"thread_id": thread_id, "value": {"decision": "approve"}},
        )
        final_data = next(data for name, data in _parse_sse(ok_resp.text) if name == "final")
        assert final_data["created_subject_id"] == "db-v2"
        assert client.get("/api/subjects/existing-db").json()["title"] == "Databases"
        assert client.get("/api/subjects/db-v2").json()["title"] == "Databases V2"


def test_onboarding_reject_leaves_subjects_unchanged(temp_db_paths: dict[str, Path]) -> None:
    fake_model = FakeOnboardingModel(response_text=_sample_draft_json())
    app = create_app()
    app.state.model_factory = lambda provider, model_id, session_id=None: fake_model

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_existing_subject(client, "existing-db")

        stream_resp = client.post(
            "/api/onboarding/stream",
            json={
                "prompt": "Python Prep",
                "goal": "Interviews",
                "milestones": ["Basics"],
                "cadence": "daily",
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        )
        intr = next(data for name, data in _parse_sse(stream_resp.text) if name == "interrupt")
        thread_id = intr["thread_id"]

        reject_resp = client.post(
            "/api/onboarding/resume",
            json={"thread_id": thread_id, "value": {"decision": "reject"}},
        )
        assert reject_resp.status_code == 200
        events = _parse_sse(reject_resp.text)
        final_data = next(data for name, data in events if name == "final")
        assert final_data["cancelled"] is True
        assert final_data["created_subject_id"] is None
        assert [s["id"] for s in client.get("/api/subjects").json()] == ["existing-db"]


def test_builder_without_search_keeps_edits_and_blocks_create_until_retry(temp_db_paths):
    model = FakeOnboardingModel(response_text=_sample_draft_json())
    app = create_app()
    app.state.model_factory = lambda *_, **__: model

    def handler(request):
        if request.url.host == "api.tavily.com":
            return httpx.Response(200, json={"results": [
                {"title": "Python Docs", "url": "https://docs.python.org/3/"},
            ]})
        return httpx.Response(200, text="Python implements iteration with the iterator protocol.")

    app.state.http_transport = httpx.MockTransport(handler)
    with TestClient(app) as client:
        _seed_provider(client)
        stream = client.post("/api/onboarding/stream", json={
            "prompt": "Python iterators", "goal": "Learn Python", "milestones": ["Core"],
            "cadence": "weekly", "use_web_search": False,
            "provider_id": "openai", "model_id": "gpt-4o-mini",
        })
        interrupt = next(data for name, data in _parse_sse(stream.text) if name == "interrupt")
        draft = interrupt["payload"]
        assert draft["grounding_ready"] is False
        assert draft["search_errors"] == []
        thread_id = interrupt["thread_id"]
        response = client.post("/api/onboarding/resume", json={
            "thread_id": thread_id, "value": {
                "decision": "approve", "subject": {**draft["subject"], "title": "Python Iterators"},
                "grounding_ready": True,
            },
        })
        assert any(name == "interrupt" for name, _ in _parse_sse(response.text))
        assert client.get("/api/subjects/python-prep").status_code == 404

        assert client.put("/api/settings/search", json={
            "provider": "tavily", "api_key": "test", "is_enabled": True, "fallback_enabled": False,
        }).status_code == 200
        response = client.post("/api/onboarding/resume", json={
            "thread_id": thread_id, "value": {"decision": "retry_research"},
        })
        draft = next(data["payload"] for name, data in _parse_sse(response.text) if name == "interrupt")
        assert draft["subject"]["title"] == "Python Iterators"
        assert draft["grounding_ready"] is True
        assert "iterator protocol" in draft["read_sources"][0]["excerpt"]
        response = client.post("/api/onboarding/resume", json={
            "thread_id": thread_id, "value": {"decision": "approve"},
        })
        assert any(name == "final" for name, _ in _parse_sse(response.text))
        assert client.get("/api/subjects/python-prep").status_code == 200


def test_builder_can_ground_in_approved_local_source_material(temp_db_paths: dict[str, Path]) -> None:
    doc_path = temp_db_paths["tmp_path"] / "iterators.md"
    doc_path.write_text(
        "# Python Iterators\n\nPython implements iteration with the iterator protocol.\n",
        encoding="utf-8",
    )
    local_draft = _sample_draft_json().replace("PY-DOCS", "local-iterators")
    model = FakeOnboardingModel(response_text=local_draft)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.tavily.com":
            return httpx.Response(200, json={"results": []})
        raise AssertionError(f"Unexpected fetch: {request.url}")

    app = create_app()
    app.state.model_factory = lambda *_, **__: model
    app.state.http_transport = httpx.MockTransport(handler)
    app.state.allowed_doc_roots = (temp_db_paths["tmp_path"],)

    with TestClient(app) as client:
        _seed_provider(client)
        # No search provider key: local material grounds research reads, but AI
        # creation additionally requires a successful keyed web search.
        stream = client.post(
            "/api/onboarding/stream",
            json={
                "prompt": "Python iterators",
                "goal": "Learn Python",
                "milestones": ["Core"],
                "cadence": "weekly",
                "use_web_search": False,
                "local_paths": [str(doc_path)],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        )
        interrupt = next(data for name, data in _parse_sse(stream.text) if name == "interrupt")
        draft = interrupt["payload"]
        assert draft["grounding_ready"] is True
        assert draft["search_primary_ok"] is False
        assert draft["search_errors"] == []
        local_read = next(r for r in draft["read_sources"] if r.get("kind") == "local_document")
        assert "iterator protocol" in local_read["excerpt"]
        denied = client.post(
            "/api/onboarding/resume",
            json={
                "thread_id": interrupt["thread_id"],
                "value": {"decision": "approve"},
            },
        )
        denied_events = _parse_sse(denied.text)
        assert not any(name == "final" for name, _ in denied_events)
        denied_intr = next(data for name, data in denied_events if name == "interrupt")
        assert any(
            "keyed web search" in err.lower()
            for err in denied_intr["payload"]["validation_errors"]
        )
        assert client.get("/api/subjects/python-prep").status_code == 404


def test_onboarding_web_search_errors_and_candidates(temp_db_paths: dict[str, Path]) -> None:
    # Part 1: Tavily 401 auth_error and 429 quota_exceeded are surfaced in search_errors without crashing
    for status_code, expected_code in ((401, "auth_error"), (429, "quota_exceeded")):
        fake_model = FakeOnboardingModel(response_text=_sample_draft_json())

        def make_handler(code: int):
            def handler(request: httpx.Request) -> httpx.Response:
                return httpx.Response(code, json={"error": f"tavily failed with {code}"})

            return handler

        app = create_app()
        app.state.model_factory = lambda provider, model_id, session_id=None, m=fake_model: m
        app.state.http_transport = httpx.MockTransport(make_handler(status_code))

        with TestClient(app) as client:
            if client.get("/api/providers/openai").status_code == 404:
                _seed_provider(client)
            assert (
                client.put(
                    "/api/settings/search",
                    json={
                        "provider": "tavily",
                        "api_key": "tvly-test-key-secret",
                        "is_enabled": True,
                        "fallback_enabled": False,
                    },
                ).status_code
                == 200
            )
            stream_resp = client.post(
                "/api/onboarding/stream",
                json={
                    "prompt": "Python Prep",
                    "goal": "Interviews",
                    "milestones": ["Basics"],
                    "cadence": "daily",
                    "use_web_search": True,
                    "provider_id": "openai",
                    "model_id": "gpt-4o-mini",
                },
            )
            assert stream_resp.status_code == 200, stream_resp.text
            intr = next(data for name, data in _parse_sse(stream_resp.text) if name == "interrupt")
            assert intr["payload"]["kind"] == "curriculum_onboarding_review"
            search_errors = intr["payload"]["search_errors"]
            assert len(search_errors) == 1
            assert search_errors[0]["code"] == expected_code
            assert search_errors[0]["provider"] == "tavily"
            assert "tvly-test-key-secret" not in json.dumps(search_errors)

    # Part 2: Successful Tavily search populates candidate sources in prompt and review payload
    fake_model_ok = FakeOnboardingModel(response_text=_sample_draft_json())

    def ok_handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.tavily.com":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "title": "Real Python Guides",
                            "url": "https://realpython.com/",
                            "content": "In-depth Python tutorials",
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text="<html><head><title>Real Python</title></head><body><p>Read fetched tutorial material about generators.</p></body></html>",
        )

    app_ok = create_app()
    app_ok.state.model_factory = lambda provider, model_id, session_id=None: fake_model_ok
    app_ok.state.http_transport = httpx.MockTransport(ok_handler)

    with TestClient(app_ok) as client:
        if client.get("/api/providers/openai").status_code == 404:
            _seed_provider(client)
        assert (
            client.put(
                "/api/settings/search",
                json={
                    "provider": "tavily",
                    "api_key": "tvly-ok-key",
                    "is_enabled": True,
                    "fallback_enabled": False,
                },
            ).status_code
            == 200
        )
        stream_resp = client.post(
            "/api/onboarding/stream",
            json={
                "prompt": "Python Prep",
                "goal": "Interviews",
                "milestones": ["Basics"],
                "cadence": "daily",
                "use_web_search": True,
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        )
        assert stream_resp.status_code == 200, stream_resp.text
        intr = next(data for name, data in _parse_sse(stream_resp.text) if name == "interrupt")
        assert intr["payload"]["search_errors"] == []
        urls = [s["url"] for s in intr["payload"]["sources"]]
        assert "https://docs.python.org/3/" in urls
        assert "https://realpython.com/" in urls
        assert intr["payload"]["grounding_ready"] is True
        assert "Read fetched tutorial material" in intr["payload"]["read_sources"][0]["excerpt"]
        # Candidate source and fetched excerpt provenance were passed to the LLM prompt as well
        prompt_text = str(fake_model_ok.recorded_messages[0][-1].content)
        assert "https://realpython.com/" in prompt_text
        assert "Read fetched tutorial material" in prompt_text


def test_onboarding_unparseable_model_output_surfaces_validation_error(
    temp_db_paths: dict[str, Path],
) -> None:
    fake_model = FakeOnboardingModel(response_text="Sorry, I cannot output JSON right now.")
    app = create_app()
    app.state.model_factory = lambda provider, model_id, session_id=None: fake_model

    with TestClient(app) as client:
        _seed_provider(client)
        stream_resp = client.post(
            "/api/onboarding/stream",
            json={
                "prompt": "Rubik's Cube speedsolving",
                "goal": "Sub-30 solves",
                "milestones": ["CFOP basics"],
                "cadence": "daily",
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        )
        assert stream_resp.status_code == 200
        intr = next(data for name, data in _parse_sse(stream_resp.text) if name == "interrupt")
        assert intr["payload"]["kind"] == "curriculum_onboarding_review"
        assert any("valid json" in err.lower() for err in intr["payload"]["validation_errors"])


def test_onboarding_propagates_primary_error_when_duckduckgo_fallback_succeeds(
    temp_db_paths: dict[str, Path],
) -> None:
    ddg_html = (
        '<a class="result__a" href="https://docs.python.org/3/">Python Docs</a>'
        '<a class="result__snippet">Official docs</a>'
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.tavily.com":
            return httpx.Response(429, json={"error": "rate limited"})
        if "duckduckgo.com" in request.url.host:
            return httpx.Response(200, text=ddg_html)
        if request.url.host == "docs.python.org":
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text="<html><body><p>Python official reference documentation.</p></body></html>",
            )
        raise AssertionError(f"Unexpected request: {request.url}")

    fake_model = FakeOnboardingModel(response_text=_sample_draft_json())
    app = create_app()
    app.state.model_factory = lambda provider, model_id, session_id=None: fake_model
    app.state.http_transport = httpx.MockTransport(handler)

    with TestClient(app) as client:
        _seed_provider(client)
        assert (
            client.put(
                "/api/settings/search",
                json={
                    "provider": "tavily",
                    "api_key": "tvly-fallback-test",
                    "is_enabled": True,
                    "fallback_enabled": True,
                },
            ).status_code
            == 200
        )
        stream_resp = client.post(
            "/api/onboarding/stream",
            json={
                "prompt": "Learn Python",
                "goal": "Master Python internals",
                "milestones": ["Core"],
                "cadence": "weekly",
                "use_web_search": True,
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        )
        assert stream_resp.status_code == 200, stream_resp.text
        intr = next(data for name, data in _parse_sse(stream_resp.text) if name == "interrupt")
        assert len(intr["payload"]["search_errors"]) == 1
        assert intr["payload"]["search_errors"][0]["code"] == "quota_exceeded"
        assert any(s["url"] == "https://docs.python.org/3/" for s in intr["payload"]["sources"])
        # DuckDuckGo fallback links/metadata cannot satisfy the Builder grounding gate by themselves.
        assert intr["payload"]["grounding_ready"] is False
        assert intr["payload"]["read_sources"]

