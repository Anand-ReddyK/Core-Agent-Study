"""HTTP/SSE tests for #45 conversational Subject Drafts and creation."""

from __future__ import annotations

import hashlib
import json
from contextlib import closing
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from pydantic import Field

from app.db import connect_db
from app.main import create_app
from test_subject_edits import _finish_decision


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


class SequenceBuilderModel(BaseChatModel):
    responses: list[str] = Field(default_factory=list)
    recorded_messages: list[list[BaseMessage]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "fake-builder"

    def _next_response(self) -> str:
        if len(self.responses) > 1:
            return self.responses.pop(0)
        return self.responses[0] if self.responses else "{}"

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.recorded_messages.append(list(messages))
        return ChatResult(
            generations=[ChatGeneration(message=AIMessage(content=self._next_response()))]
        )

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ):
        self.recorded_messages.append(list(messages))
        text = self._next_response()
        chunk = AIMessageChunk(content=text)
        if run_manager:
            await run_manager.on_llm_new_token(
                text, chunk=ChatGenerationChunk(message=chunk)
            )
        yield ChatGenerationChunk(message=chunk)


def _seed_provider(client: TestClient) -> None:
    resp = client.post(
        "/api/providers",
        json={
            "id": "openai",
            "name": "OpenAI",
            "kind": "openai",
            "api_key": "sk-test-builder-secret",
            "default_model": "gpt-4o-mini",
            "is_enabled": True,
        },
    )
    assert resp.status_code == 201, resp.text


def _seed_search(client: TestClient, *, api_key: str | None = "tvly-test-builder-key") -> None:
    resp = client.put(
        "/api/settings/search",
        json={
            "provider": "tavily",
            "api_key": api_key,
            "is_enabled": bool(api_key),
            "fallback_enabled": False,
        },
    )
    assert resp.status_code == 200, resp.text


def _grounded_transport(excerpt: str = "Python implements iteration with the iterator protocol.") -> httpx.MockTransport:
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


def _goal_proposal_response(purpose: str = "Backend interviews", rationale: str = "") -> str:
    proposal: dict[str, Any] = {
        "section": "goal",
        "summary": "Set a concrete Subject Goal before planning milestones.",
        "value": {
            "purpose": purpose,
            "urgency": "high",
            "target_depth": "deep",
            "target_date": None,
            "coaching_profile": "direct drills",
        },
    }
    if rationale:
        proposal["rationale"] = rationale
    return json.dumps(
        {
            "message": "What outcome should this Subject serve? I drafted a goal for you to review.",
            "proposal": proposal,
        }
    )


def _milestones_proposal_response() -> str:
    return json.dumps(
        {
            "message": "Here is a milestone progression you can adjust.",
            "proposal": {
                "section": "milestones",
                "summary": "Use three mastery checkpoints.",
                "value": [
                    {"id": "base", "label": "Base", "description": "Recall basics", "default_level": 1.5},
                    {"id": "comfortable", "label": "Comfortable", "description": "Apply ideas", "default_level": 2.5},
                    {"id": "expert", "label": "Expert", "description": "Teach edge cases", "default_level": 3.5},
                ],
            },
        }
    )


def _topic_proposal_response() -> str:
    return json.dumps(
        {
            "message": "Next, here is the first Topic with one Subtopic.",
            "proposal": {
                "section": "topic",
                "summary": "Start with the iterator protocol.",
                "source_ids": ["WEB-PYTHON-DOCS"],
                "value": {
                    "id": "python-prep.core",
                    "title": "Core Language",
                    "description": "Python syntax and runtime fundamentals",
                    "order_index": 0,
                    "subtopics": [
                        {
                            "id": "python-prep.core.iterators",
                            "title": "Iterators",
                            "description": "Lazy iteration",
                            "outcomes": {"o1": "Explain iteration protocol"},
                            "prerequisites": [],
                            "source_ids": ["WEB-PYTHON-DOCS"],
                        }
                    ],
                },
            },
        }
    )


def _app_with_model(model: BaseChatModel, transport: httpx.MockTransport | None = None):
    app = create_app()
    app.state.model_factory = lambda provider, model_id, session_id=None: model
    app.state.http_transport = transport or _grounded_transport()
    return app


def _start_grounded_draft(
    client: TestClient,
    model: SequenceBuilderModel,
    *,
    prompt: str = "I want to learn Python for backend interviews.",
    use_web_search: bool = True,
) -> tuple[str, dict[str, Any], list[tuple[str, dict[str, Any]]]]:
    draft = client.post("/api/subject-drafts", json={"use_web_search": use_web_search}).json()
    draft_id = draft["draft_id"]
    resp = client.post(
        f"/api/subject-drafts/{draft_id}/messages",
        json={"message": prompt, "provider_id": "openai", "model_id": "gpt-4o-mini"},
    )
    assert resp.status_code == 200, resp.text
    events = _parse_sse(resp.text)
    final = next(data for name, data in events if name == "final")
    return draft_id, final, events


def _start_scoped_draft(
    client: TestClient,
    *,
    title: str = "Python Prep",
    description: str = "Core Python",
    purpose: str = "Backend interviews",
    target_depth: str = "deep",
    use_web_search: bool = True,
    local_paths: list[str] | None = None,
    prompt: str = "Find official Python documentation.",
    subject_id: str | None = None,
    extra_goal: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any], list[tuple[str, dict[str, Any]]]]:
    goal: dict[str, Any] = {"purpose": purpose, "urgency": "high", "target_depth": target_depth}
    if extra_goal:
        goal.update(extra_goal)
    draft = client.post(
        "/api/subject-drafts",
        json={
            "title": title,
            "description": description,
            "goal": goal,
            "use_web_search": use_web_search,
            "local_paths": local_paths or [],
        },
    )
    assert draft.status_code == 201, draft.text
    draft_id = draft.json()["draft_id"]
    if subject_id:
        page = client.get(f"/api/subject-drafts/{draft_id}").json()
        doc = json.loads(json.dumps(page["draft"]))
        doc["subject"]["id"] = subject_id
        patched = client.patch(
            f"/api/subject-drafts/{draft_id}",
            json={"revision": page["revision"], "draft": doc},
        )
        assert patched.status_code == 200, patched.text
    resp = client.post(
        f"/api/subject-drafts/{draft_id}/messages",
        json={
            "message": prompt,
            "use_web_search": use_web_search,
            **({"local_paths": local_paths} if local_paths is not None else {}),
        },
    )
    assert resp.status_code == 200, resp.text
    events = _parse_sse(resp.text)
    final = next(data for name, data in events if name == "final")
    return draft_id, final, events


def _denied_page_transport() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.tavily.com":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "title": "Denied Page",
                            "url": "https://denied.example/page",
                            "content": "A page that rejects access.",
                        }
                    ]
                },
            )
        return httpx.Response(403, text="Access denied")

    return httpx.MockTransport(handler)


def _blocked_unread_transport() -> httpx.MockTransport:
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
        if request.url.host == "docs.python.org":
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text=(
                    "<html><head><title>Python Docs</title></head><body>"
                    "<p>Python implements iteration with the iterator protocol.</p>"
                    "</body></html>"
                ),
            )
        return httpx.Response(403, text="denied")

    return httpx.MockTransport(handler)


def _publish_reviewed_draft(client: TestClient, draft_id: str) -> httpx.Response:
    url = f"/api/subject-drafts/{draft_id}"
    reviewed = client.get(url)
    assert reviewed.status_code == 200, reviewed.text
    return client.post(f"{url}/create", json={"revision": reviewed.json()["revision"]})


def _patch_doc(client: TestClient, draft_id: str, mutate) -> dict[str, Any]:
    page = client.get(f"/api/subject-drafts/{draft_id}").json()
    doc = json.loads(json.dumps(page["draft"]))
    mutate(doc)
    patched = client.patch(
        f"/api/subject-drafts/{draft_id}",
        json={"revision": page["revision"], "draft": doc},
    )
    assert patched.status_code == 200, patched.text
    return patched.json()


def test_draft_persists_reloads_and_carries_latest_edits_into_next_model_call(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(
        responses=[_goal_proposal_response(), _milestones_proposal_response()]
    )
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, events = _start_grounded_draft(client, model)
        names = [name for name, _ in events]
        assert names[0] == "stage"
        assert "token" in names
        assert "interrupt" in names
        assert names[-2:] == ["final", "done"]
        token_text = "".join(data["text"] for name, data in events if name == "token")
        assert token_text == final["assistant_message"]
        assert all(
            data.get("thread_id") == draft_id and data.get("draft_id") == draft_id
            for name, data in events
            if name == "token"
        )
        stage_frames = [data for name, data in events if name == "stage"]
        assert all("stage" in frame and "thread_id" in frame for frame in stage_frames)
        done = next(data for name, data in events if name == "done")
        assert done["interrupted"] is True
        assert done["aborted"] is False
        assert done["draft_id"] == draft_id
        assert isinstance(done["duration_ms"], int)
        assert client.get("/api/sessions").json() == []
        assert final["thread_id"] == draft_id
        assert final["grounding_ready"] is True
        assert final["read_sources"][0]["excerpt"].startswith("Python implements")
        assert final["draft"]["sources"][0]["read"] is True
        proposal = final["proposal"]
        assert proposal["section"] == "goal"
        assert proposal["status"] == "pending"
        interaction = next(data["interaction"] for name, data in events if name == "interrupt")
        assert interaction == final["interactions"][-1]
        assert (interaction["id"], interaction["revision"], interaction["kind"], interaction["status"]) == (
            proposal["id"], final["revision"], "proposal", "pending",
        )
        # Proposal value is not applied without explicit approval.
        assert final["draft"]["subject"]["goal"]["purpose"] == ""
        assert len(final["messages"]) == 2

        # Reload restores the same conversation, draft and pending proposal.
        reloaded = client.get(f"/api/subject-drafts/{draft_id}")
        assert reloaded.status_code == 200
        reloaded_json = reloaded.json()
        assert reloaded_json["revision"] == final["revision"]
        assert reloaded_json["messages"] == final["messages"]
        assert reloaded_json["pending_proposals"][0]["id"] == proposal["id"]
        assert reloaded_json["interactions"][-1] == interaction

        # Learner edits the full draft directly while the proposal is pending.
        edited_doc = json.loads(json.dumps(reloaded_json["draft"]))
        edited_doc["subject"]["title"] = "Python Prep"
        edited_doc["subject"]["id"] = "python-prep"
        edited_doc["subject"]["goal"]["purpose"] = "Staff backend interviews"
        patched = client.patch(
            f"/api/subject-drafts/{draft_id}",
            json={"revision": reloaded_json["revision"], "draft": edited_doc},
        )
        assert patched.status_code == 200, patched.text
        patched_json = patched.json()
        assert patched_json["revision"] == reloaded_json["revision"] + 1
        assert patched_json["draft"]["subject"]["goal"]["purpose"] == "Staff backend interviews"
        stale_goal = next(p for p in patched_json["proposals"] if p["id"] == proposal["id"])
        assert stale_goal["status"] == "stale"
        cancelled = next(i for i in patched_json["interactions"] if i["id"] == proposal["id"])
        assert cancelled["status"] == "cancelled"
        assert cancelled["resolution"] is None
        assert "review" in stale_goal["stale_reason"].lower() or "regenerate" in stale_goal["stale_reason"].lower()

        # Stale model output cannot be applied over the concurrent learner edit.
        conflict = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{proposal['id']}/accept",
            json={"value": proposal["value"]},
        )
        assert conflict.status_code == 409, conflict.text
        assert conflict.json()["error"]["code"] == "PROPOSAL_STALE"
        assert (
            client.get(f"/api/subject-drafts/{draft_id}").json()["draft"]["subject"]["goal"]["purpose"]
            == "Staff backend interviews"
        )

        # The next model call sees the latest persisted learner edits.
        next_resp = client.post(
            f"/api/subject-drafts/{draft_id}/messages",
            json={"message": "Suggest milestones for that goal."},
        )
        assert next_resp.status_code == 200, next_resp.text
        next_events = _parse_sse(next_resp.text)
        next_final = next(data for name, data in next_events if name == "final")
        assert next_final["proposal"]["section"] == "milestones"
        model_payload = json.loads(str(model.recorded_messages[-1][-1].content))
        assert model_payload["draft"]["subject"]["goal"]["purpose"] == "Staff backend interviews"
        assert model_payload["draft"]["subject"]["title"] == "Python Prep"
        [review] = model_payload["proposals"]
        assert review["id"] == stale_goal["id"]
        assert review["status"] == "stale"
        assert review["stale_reason"] == stale_goal["stale_reason"]
        assert "value" not in review
        assert model_payload["revision"] == patched_json["revision"]

        # Accepting the new proposal applies it once and updates the draft.
        accept_resp = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{next_final['proposal']['id']}/accept"
        )
        assert accept_resp.status_code == 200, accept_resp.text
        accepted = accept_resp.json()
        assert accepted["revision"] == next_final["revision"] + 1
        assert accepted["draft"]["subject"]["milestones"][0]["label"] == "Base"
        assert accepted["draft"]["subject"]["goal"]["purpose"] == "Staff backend interviews"


def test_proposal_edit_reject_and_dependent_re_review_preserve_accepted_values(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(
        responses=[
            _milestones_proposal_response(),
            _milestones_proposal_response(),
            _goal_proposal_response(purpose="Different goal"),
        ]
    )
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft = client.post("/api/subject-drafts", json={}).json()
        draft_id = draft["draft_id"]
        reply = client.post(
            f"/api/subject-drafts/{draft_id}/messages",
            json={"message": "Propose milestones."},
        )
        proposal = next(data["proposal"] for name, data in _parse_sse(reply.text) if name == "final")
        assert proposal["section"] == "milestones"
        recadenced = _patch_doc(
            client, draft_id,
            lambda doc: doc["subject"]["cadence"].update(target_session_minutes=55),
        )
        pending = next(i for i in recadenced["interactions"] if i["id"] == proposal["id"])
        assert pending["status"] == "pending" and pending["revision"] > proposal["base_revision"]

        # Learner edits the proposed value, then declines without changing the draft.
        edited_value = [
            {"id": "base", "label": "Custom Base", "description": "Mine", "default_level": 2.0}
        ]
        edit_resp = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{proposal['id']}/edit",
            json={"value": edited_value},
        )
        assert edit_resp.status_code == 200, edit_resp.text
        assert edit_resp.json()["pending_proposals"][0]["user_value"] == edited_value
        declined = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{proposal['id']}/decline",
            json={"expected_revision": pending["revision"],
                  "proposal_revision": edit_resp.json()["pending_proposals"][0]["proposal_revision"]},
        )
        assert declined.status_code == 200, declined.text
        assert declined.json()["draft"]["subject"]["milestones"][0]["label"] == "Base"
        assert declined.json()["proposals"][0]["status"] == "declined"
        resolved = next(i for i in declined.json()["interactions"] if i["id"] == proposal["id"])
        assert (resolved["revision"], resolved["resolution"]["revision"]) == (pending["revision"], pending["revision"])
        _finish_decision(client, model, declined.json())

        # Regenerating after a decline keeps discussing and creates a fresh proposal.
        reply2 = client.post(
            f"/api/subject-drafts/{draft_id}/messages",
            json={"action": "regenerate"},
        )
        assert reply2.status_code == 200, reply2.text
        [latest_decision] = json.loads(str(model.recorded_messages[-1][-1].content))["proposals"]
        assert latest_decision["id"] == proposal["id"]
        assert latest_decision["status"] == "declined"
        assert "value" not in latest_decision and "user_value" not in latest_decision
        reply2_final = next(data for name, data in _parse_sse(reply2.text) if name == "final")
        assert reply2_final["proposal"]["section"] == "milestones"
        accepted = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{reply2_final['proposal']['id']}/accept",
            json={"value": edited_value},
        )
        assert accepted.status_code == 200, accepted.text
        accepted_state = accepted.json()
        assert accepted_state["draft"]["subject"]["milestones"][0]["label"] == "Custom Base"
        accepted_milestone_id = reply2_final["proposal"]["id"]
        _finish_decision(client, model, accepted_state)

        # A reasoned goal proposal is still pending until approved; accepting changes goal
        # and marks dependent accepted milestones for re-review without deleting them.
        reply3 = client.post(
            f"/api/subject-drafts/{draft_id}/messages",
            json={"message": "What goal fits that progression?"},
        )
        reply3_final = next(data for name, data in _parse_sse(reply3.text) if name == "final")
        assert reply3_final["proposal"]["section"] == "goal"
        before_goal = client.get(f"/api/subject-drafts/{draft_id}").json()
        assert before_goal["draft"]["subject"]["goal"]["purpose"] == ""
        accept_goal = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{reply3_final['proposal']['id']}/accept"
        )
        assert accept_goal.status_code == 200, accept_goal.text
        state = accept_goal.json()
        assert state["draft"]["subject"]["goal"]["purpose"] == "Different goal"
        assert state["draft"]["subject"]["milestones"][0]["label"] == "Custom Base"
        milestone_prop = next(p for p in state["proposals"] if p["id"] == accepted_milestone_id)
        assert milestone_prop["status"] == "accepted"
        assert milestone_prop["needs_review"] is True
        assert "scope" in (milestone_prop["review_reason"] or "").lower()


def test_source_prerequisites_block_creation_until_grounded_and_retry_preserves_draft(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(
        responses=[_goal_proposal_response(), _topic_proposal_response()]
    )
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        # No search key configured.
        draft = client.post("/api/subject-drafts", json={}).json()
        draft_id = draft["draft_id"]
        stream = client.post(
            f"/api/subject-drafts/{draft_id}/messages",
            json={"message": "I want to learn Python.", "use_web_search": True},
        )
        final = next(data for name, data in _parse_sse(stream.text) if name == "final")
        assert final["grounding_ready"] is False
        assert final["search_errors"][0]["code"] == "missing_key"

        # Edit title/id and keep the draft available while search is unconfigured.
        page = client.get(f"/api/subject-drafts/{draft_id}").json()
        doc = json.loads(json.dumps(page["draft"]))
        doc["subject"]["title"] = "Python Prep"
        doc["subject"]["id"] = "python-prep"
        doc["sources"] = [
            {
                "id": "WEB-PYTHON-DOCS",
                "title": "Python Docs",
                "url": "https://docs.python.org/3/",
                "authority_type": "reference",
                "evidence_quality": "reference",
                "status": "draft",
                "read": False,
            }
        ]
        patched = client.patch(
            f"/api/subject-drafts/{draft_id}",
            json={"revision": page["revision"], "draft": doc},
        )
        assert patched.status_code == 200, patched.text
        declined = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{final['proposal']['id']}/decline"
        )
        assert declined.status_code == 200, declined.text
        continued = _finish_decision(client, model, declined.json())
        # Creation is blocked by missing grounding and leaves no Subject behind.
        blocked = client.post(f"/api/subject-drafts/{draft_id}/create", json={"revision": continued["revision"]})
        assert blocked.status_code == 409, blocked.text
        assert blocked.json()["error"]["code"] == "GROUNDING_REQUIRED"
        assert client.get("/api/subjects/python-prep").status_code == 404

        # Configure search and retry research; draft + accepted/proposed work stays intact.
        _seed_search(client)
        research_resp = client.post(f"/api/subject-drafts/{draft_id}/research")
        assert research_resp.status_code == 200, research_resp.text
        topic_resp = client.post(
            f"/api/subject-drafts/{draft_id}/messages",
            json={"message": "Now propose the first topic."},
        )
        topic_final = next(data for name, data in _parse_sse(topic_resp.text) if name == "final")
        assert topic_final["proposal"]["section"] == "topic"
        accepted = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{topic_final['proposal']['id']}/accept"
        )
        assert accepted.status_code == 200, accepted.text
        # Retry research updates source read state and grounding.
        research_resp = client.post(f"/api/subject-drafts/{draft_id}/research")
        assert research_resp.status_code == 200, research_resp.text
        research_state = research_resp.json()
        assert research_state["grounding_ready"] is True
        assert research_state["draft"]["subject"]["title"] == "Python Prep"
        assert research_state["draft"]["topics"][0]["id"] == "python-prep.core"
        assert any(src["id"] == "WEB-PYTHON-DOCS" and src["read"] for src in research_state["draft"]["sources"])


def test_create_subject_is_atomic_retry_safe_and_stores_concise_handoff(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(
        responses=[
            _goal_proposal_response(rationale="Learner said interviews are the reason."),
            _topic_proposal_response(),
        ]
    )
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_grounded_draft(client, model)

        # Edit draft metadata then accept goal proposal (with model rationale).
        page = client.get(f"/api/subject-drafts/{draft_id}").json()
        doc = json.loads(json.dumps(page["draft"]))
        doc["subject"]["title"] = "Python Prep"
        doc["subject"]["id"] = "python-prep"
        patched = client.patch(
            f"/api/subject-drafts/{draft_id}",
            json={"revision": page["revision"], "draft": doc},
        )
        assert patched.status_code == 200, patched.text
        # Draft edit changed goal? no, only title/id, so goal proposal remains pending but scope change marks? pending not stale yet.
        goal_proposal = next(p for p in patched.json()["proposals"] if p["id"] == final["proposal"]["id"])
        assert goal_proposal["status"] == "pending"

        accepted_goal = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{goal_proposal['id']}/accept"
        )
        assert accepted_goal.status_code == 200, accepted_goal.text
        _finish_decision(client, model, accepted_goal.json())
        assert client.post(f"/api/subject-drafts/{draft_id}/research").status_code == 200

        topic_resp = client.post(
            f"/api/subject-drafts/{draft_id}/messages",
            json={"message": "Propose a topic with a subtopic."},
        )
        topic_final = next(data for name, data in _parse_sse(topic_resp.text) if name == "final")
        accepted_topic = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{topic_final['proposal']['id']}/accept"
        )
        assert accepted_topic.status_code == 200, accepted_topic.text
        before_create = accepted_topic.json()
        _finish_decision(client, model, before_create)

        # Wrong expected revision does not write.
        wrong_rev = client.post(
            f"/api/subject-drafts/{draft_id}/create",
            json={"revision": before_create["revision"] - 1},
        )
        assert wrong_rev.status_code == 409
        assert client.get("/api/subjects/python-prep").status_code == 404

        created = client.post(
            f"/api/subject-drafts/{draft_id}/create",
            json={"revision": before_create["revision"]},
        )
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["created_subject_id"] == "python-prep"
        assert body["subject"]["id"] == "python-prep"
        assert body["subject"]["goal"]["purpose"] == "Backend interviews"
        assert body["idempotent"] is False
        assert body["draft"]["conclusion"] == "Created Python Prep with 1 topic and 1 subtopic."
        assert body["draft"]["messages"][-1]["content"] == body["draft"]["conclusion"]
        assert body["handoff"]["subject_id"] == "python-prep"
        accepted_recs = body["handoff"]["accepted_recommendations"]
        assert any(
            rec["section"] == "goal"
            and rec.get("rationale") == "Learner said interviews are the reason."
            for rec in accepted_recs
        )
        assert all(
            "rationale" not in rec or rec["rationale"]
            for rec in accepted_recs
        )
        topic_rec = next(rec for rec in accepted_recs if rec["section"] == "topic")
        assert topic_rec["source_provenance"][0]["id"] == "WEB-PYTHON-DOCS"
        assert topic_rec["source_provenance"][0]["read"] is True
        assert "iterator protocol" in topic_rec["source_provenance"][0]["excerpt"]

        # Subject persisted with curriculum and source links.
        subject = client.get("/api/subjects/python-prep")
        assert subject.status_code == 200
        assert subject.json()["goal"]["purpose"] == "Backend interviews"
        tree = client.get("/api/subjects/python-prep/curriculum").json()
        assert tree["topics"][0]["subtopics"][0]["id"] == "python-prep.core.iterators"

        # Existing successful Builder acquisition excerpt is usable by a linked
        # Resource without refetching, bounded to the acquisition limit.
        resource = client.post(
            "/api/subjects/python-prep/resources",
            json={
                "source_id": "WEB-PYTHON-DOCS",
                "kind": "knowledge",
                "annotation": "Official Python docs.",
            },
        )
        assert resource.status_code == 201, resource.text
        resource_body = resource.json()
        assert resource_body["read_excerpt"]
        assert "iterator protocol" in resource_body["read_excerpt"]
        assert len(resource_body["read_excerpt"]) <= 4_000
        assert resource_body["read_excerpt_fetched_at"]
        assert resource_body["read_excerpt_checksum"] == hashlib.sha256(
            resource_body["read_excerpt"].encode("utf-8")
        ).hexdigest()

        # Changing the Source location invalidates the inherited excerpt.
        moved = client.patch(
            "/api/subjects/python-prep/sources/WEB-PYTHON-DOCS",
            json={"url": "https://docs.python.org/3/library/"},
        )
        assert moved.status_code == 200, moved.text
        stale = client.get(
            f"/api/subjects/python-prep/resources/{resource_body['id']}"
        ).json()
        assert stale["read_excerpt"] is None

        # Retrying create is idempotent and never creates a second Subject or 409.
        retry = client.post(
            f"/api/subject-drafts/{draft_id}/create",
            json={"revision": before_create["revision"]},
        )
        assert retry.status_code == 200, retry.text
        retry_body = retry.json()
        assert retry_body["created_subject_id"] == "python-prep"
        assert retry_body["idempotent"] is True
        assert [s["id"] for s in client.get("/api/subjects").json()] == ["python-prep"]
        reloaded = client.get(f"/api/subject-drafts/{draft_id}").json()
        assert reloaded["handoff"]["subject_id"] == "python-prep"
        assert reloaded["conclusion"] == body["draft"]["conclusion"]
        assert reloaded["messages"] == body["draft"]["messages"]


def test_handoff_generation_failure_does_not_undo_successful_subject_creation(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(
        responses=[_goal_proposal_response(), _topic_proposal_response()]
    )
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_grounded_draft(client, model)
        page = client.get(f"/api/subject-drafts/{draft_id}").json()
        doc = json.loads(json.dumps(page["draft"]))
        doc["subject"]["title"] = "Python Prep"
        doc["subject"]["id"] = "python-prep"
        patched = client.patch(
            f"/api/subject-drafts/{draft_id}",
            json={"revision": page["revision"], "draft": doc},
        )
        assert patched.status_code == 200
        goal_id = next(p["id"] for p in patched.json()["proposals"] if p["section"] == "goal")
        accepted_goal = client.post(f"/api/subject-drafts/{draft_id}/proposals/{goal_id}/accept")
        assert accepted_goal.status_code == 200, accepted_goal.text
        _finish_decision(client, model, accepted_goal.json())
        assert client.post(f"/api/subject-drafts/{draft_id}/research").status_code == 200
        topic_resp = client.post(
            f"/api/subject-drafts/{draft_id}/messages",
            json={"message": "Topic next"},
        )
        topic_final = next(data for name, data in _parse_sse(topic_resp.text) if name == "final")
        accepted_topic = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{topic_final['proposal']['id']}/accept"
        )
        assert accepted_topic.status_code == 200, accepted_topic.text
        _finish_decision(client, model, accepted_topic.json())

        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            with con:
                con.execute(
                    """
                    CREATE TRIGGER fail_handoff_save
                    BEFORE UPDATE OF handoff_json ON subject_drafts
                    WHEN NEW.handoff_json IS NOT NULL
                    BEGIN
                        SELECT RAISE(ABORT, 'handoff exploded');
                    END
                    """
                )
        created = client.post(f"/api/subject-drafts/{draft_id}/create", json={"revision": accepted_topic.json()["revision"]})
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["created_subject_id"] == "python-prep"
        assert body["handoff"] is None
        assert "handoff exploded" in (body["handoff_error"] or "")
        assert client.get("/api/subjects/python-prep").status_code == 200


def test_create_cannot_overwrite_subject_created_after_review(temp_db_paths: dict[str, Path]) -> None:
    app = _app_with_model(SequenceBuilderModel(responses=["Grounded in the Python docs."]))
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, _, _ = _start_scoped_draft(client)
        reviewed = _patch_doc(client, draft_id, lambda doc: doc["subject"].__setitem__("id", "python-prep"))
        assert reviewed["unmet_requirements"] == []

        live = client.post("/api/subjects", json={
            "id": "python-prep", "title": "Existing Subject", "goal": {"why": "Live Mission"},
        })
        assert live.status_code == 201, live.text
        url = f"/api/subject-drafts/{draft_id}"
        blocked = client.post(f"{url}/create", json={"revision": reviewed["revision"]})
        assert blocked.status_code == 400, blocked.text
        assert blocked.json()["error"]["code"] == "DRAFT_VALIDATION_ERROR"
        assert "already exists" in blocked.json()["detail"]
        assert client.get("/api/subjects/python-prep").json() == live.json()
        assert client.get(url).json()["status"] == "draft"


def test_validation_blocks_references_and_draft_list_route_works(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(responses=[_goal_proposal_response()])
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        created = client.post("/api/subject-drafts", json={})
        assert created.status_code == 201, created.text
        draft_id = created.json()["draft_id"]
        listed = client.get("/api/subject-drafts", params={"status": "draft"}).json()
        assert any(item["draft_id"] == draft_id for item in listed)
        assert client.get(f"/api/subject-drafts/{draft_id}").status_code == 200

        stream = client.post(
            f"/api/subject-drafts/{draft_id}/messages",
            json={"message": "Learn invalid references"},
        )
        assert stream.status_code == 200
        page = client.get(f"/api/subject-drafts/{draft_id}").json()
        doc = json.loads(json.dumps(page["draft"]))
        doc["subject"]["title"] = "Broken"
        doc["subject"]["id"] = "broken"
        doc["topics"] = [
            {
                "id": "broken.t1",
                "title": "Topic",
                "description": "",
                "order_index": 0,
                "subtopics": [
                    {
                        "id": "broken.t1.s1",
                        "title": "Sub",
                        "description": "",
                        "order_index": 0,
                        "tier": "core",
                        "outcomes": {},
                        "prerequisites": [],
                        "source_ids": ["MISSING-SOURCE"],
                    }
                ],
            }
        ]
        patched = client.patch(
            f"/api/subject-drafts/{draft_id}",
            json={"revision": page["revision"], "draft": doc},
        )
        assert patched.status_code == 200, patched.text
        # Research makes grounding ready but reference validation still rejects atomically.
        client.post(f"/api/subject-drafts/{draft_id}/research")
        result = _publish_reviewed_draft(client, draft_id)
        assert result.status_code == 400, result.text
        assert "MISSING-SOURCE" in result.json()["detail"]
        assert client.get("/api/subjects/broken").status_code == 404


def test_create_subject_revalidates_grounding_after_material_scope_change(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(responses=[_goal_proposal_response()])
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_grounded_draft(client, model)
        assert final["grounding_ready"] is True
        page = client.get(f"/api/subject-drafts/{draft_id}").json()
        doc = json.loads(json.dumps(page["draft"]))
        doc["subject"]["title"] = "Python Prep"
        doc["subject"]["id"] = "python-prep"
        patched = client.patch(
            f"/api/subject-drafts/{draft_id}",
            json={"revision": page["revision"], "draft": doc},
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["grounding_ready"] is False

        blocked = _publish_reviewed_draft(client, draft_id)
        assert blocked.status_code == 409, blocked.text
        assert blocked.json()["error"]["code"] == "GROUNDING_REQUIRED"
        assert "stale" in blocked.json()["detail"].lower()
        assert client.get("/api/subjects/python-prep").status_code == 404

        refreshed = client.post(f"/api/subject-drafts/{draft_id}/research")
        assert refreshed.status_code == 200, refreshed.text
        assert refreshed.json()["grounding_ready"] is True
        blocked = client.post(
            f"/api/subject-drafts/{draft_id}/create", json={"revision": refreshed.json()["revision"]},
        )
        assert blocked.json()["error"]["code"] == "PENDING_PROPOSAL_DECISION_REQUIRED"
        reloaded = client.get(f"/api/subject-drafts/{draft_id}").json()
        assert reloaded["pending_proposals"][0]["id"] == final["proposal"]["id"]
        decided = client.post(f"/api/subject-drafts/{draft_id}/proposals/{final['proposal']['id']}/decline")
        assert decided.status_code == 200, decided.text
        _finish_decision(client, model, decided.json())
        created = client.post(f"/api/subject-drafts/{draft_id}/create", json={"revision": decided.json()["revision"]})
        assert created.status_code == 201, created.text


def test_local_only_research_keeps_draft_usable_but_blocks_ai_creation(
    temp_db_paths: dict[str, Path],
) -> None:
    doc_path = temp_db_paths["tmp_path"] / "iterators.md"
    doc_path.write_text(
        "# Python Iterators\n\nPython implements iteration with the iterator protocol.\n",
        encoding="utf-8",
    )
    model = SequenceBuilderModel(responses=["I reviewed the approved local notes."])
    app = _app_with_model(model)
    app.state.allowed_doc_roots = (temp_db_paths["tmp_path"],)
    with TestClient(app) as client:
        _seed_provider(client)
        # No search provider key: local material grounds research reads only.
        draft = client.post(
            "/api/subject-drafts",
            json={
                "title": "Python Prep",
                "description": "Core Python",
                "goal": {"purpose": "Backend interviews", "target_depth": "deep"},
                "use_web_search": False,
                "local_paths": [str(doc_path)],
            },
        ).json()
        draft_id = draft["draft_id"]
        stream = client.post(
            f"/api/subject-drafts/{draft_id}/messages",
            json={
                "message": "Use my local notes about iterators.",
                "use_web_search": False,
                "local_paths": [str(doc_path)],
            },
        )
        final = next(data for name, data in _parse_sse(stream.text) if name == "final")
        assert final["grounding_ready"] is True
        assert final["search_primary_ok"] is False
        local_read = next(
            r for r in final["read_sources"] if r.get("kind") == "local_document"
        )
        assert "iterator protocol" in local_read["excerpt"]
        assert any(
            src["id"] == "local-iterators" and src.get("read")
            for src in final["draft"]["sources"]
        )

        # Topic/id edits do not change material scope; grounding stays readable.
        page = client.get(f"/api/subject-drafts/{draft_id}").json()
        doc = json.loads(json.dumps(page["draft"]))
        doc["subject"]["id"] = "python-prep"
        doc["topics"] = [
            {
                "id": "python-prep.core",
                "title": "Core Language",
                "description": "Python syntax and runtime fundamentals",
                "order_index": 0,
                "subtopics": [
                    {
                        "id": "python-prep.core.iterators",
                        "title": "Iterators",
                        "description": "Lazy iteration",
                        "order_index": 0,
                        "tier": "core",
                        "outcomes": {"o1": "Explain iteration protocol"},
                        "prerequisites": [],
                        "source_ids": ["local-iterators"],
                    }
                ],
            }
        ]
        patched = client.patch(
            f"/api/subject-drafts/{draft_id}",
            json={"revision": page["revision"], "draft": doc},
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["grounding_ready"] is True
        assert patched.json()["search_primary_ok"] is False

        blocked = _publish_reviewed_draft(client, draft_id)
        assert blocked.status_code == 409, blocked.text
        assert blocked.json()["error"]["code"] == "GROUNDING_REQUIRED"
        assert "keyed web search" in blocked.json()["detail"].lower()
        assert client.get("/api/subjects/python-prep").status_code == 404


def test_failed_same_scope_refresh_preserves_keyed_search_evidence(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(responses=["Grounded in the Python docs."])
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft = client.post(
            "/api/subject-drafts",
            json={
                "title": "Python Prep",
                "description": "Core Python",
                "goal": {"purpose": "Backend interviews", "target_depth": "deep"},
                "use_web_search": True,
            },
        ).json()
        draft_id = draft["draft_id"]
        stream = client.post(
            f"/api/subject-drafts/{draft_id}/messages",
            json={"message": "Find official Python documentation."},
        )
        final = next(data for name, data in _parse_sse(stream.text) if name == "final")
        assert final["grounding_ready"] is True
        assert final["search_primary_ok"] is True
        original_read = final["read_sources"][0]
        assert "iterator protocol" in original_read["excerpt"]

        # Remove the search key and fail a same-scope refresh.
        _seed_search(client, api_key=None)
        refreshed = client.post(
            f"/api/subject-drafts/{draft_id}/research",
            json={"use_web_search": True},
        )
        assert refreshed.status_code == 200, refreshed.text
        state = refreshed.json()
        assert state["search_errors"][0]["code"] == "missing_key"
        assert state["search_primary_ok"] is True
        assert state["grounding_ready"] is True
        assert any(
            r.get("source_id") == original_read["source_id"]
            and "iterator protocol" in (r.get("excerpt") or "")
            for r in state["read_sources"]
        )

        # Preserved same-scope keyed evidence still satisfies creation.
        doc = json.loads(json.dumps(state["draft"]))
        doc["subject"]["id"] = "python-prep"
        doc["topics"] = [
            {
                "id": "python-prep.core",
                "title": "Core Language",
                "description": "Python syntax and runtime fundamentals",
                "order_index": 0,
                "subtopics": [
                    {
                        "id": "python-prep.core.iterators",
                        "title": "Iterators",
                        "description": "Lazy iteration",
                        "order_index": 0,
                        "tier": "core",
                        "outcomes": {"o1": "Explain iteration protocol"},
                        "prerequisites": [],
                        "source_ids": [original_read["source_id"]],
                    }
                ],
            }
        ]
        patched = client.patch(
            f"/api/subject-drafts/{draft_id}",
            json={"revision": state["revision"], "draft": doc},
        )
        assert patched.status_code == 200, patched.text
        created = _publish_reviewed_draft(client, draft_id)
        assert created.status_code == 201, created.text
        assert created.json()["created_subject_id"] == "python-prep"


def test_same_scope_source_correction_preserves_keyed_search_proof(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(responses=["Grounded in the Python docs."])
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_scoped_draft(client)
        assert final["search_primary_ok"] is True
        assert final["grounding_ready"] is True

        def mutate(doc: dict[str, Any]) -> None:
            doc["subject"]["id"] = "python-prep"
            src = next(s for s in doc["sources"] if s["id"] == "WEB-PYTHON-DOCS")
            src["title"] = "Python Docs — corrected reference"

        patched = _patch_doc(client, draft_id, mutate)
        assert patched["search_primary_ok"] is True
        assert patched["grounding_ready"] is True
        reloaded = client.get(f"/api/subject-drafts/{draft_id}").json()
        assert reloaded["search_primary_ok"] is True
        assert reloaded["grounding_ready"] is True
        created = _publish_reviewed_draft(client, draft_id)
        assert created.status_code == 201, created.text
        assert created.json()["created_subject_id"] == "python-prep"


def test_non_scope_goal_fields_preserve_keyed_search_proof(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(responses=["Grounded in the Python docs."])
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_scoped_draft(client)
        assert final["search_primary_ok"] is True

        def mutate(doc: dict[str, Any]) -> None:
            doc["subject"]["id"] = "python-prep"
            doc["subject"]["goal"]["urgency"] = "low"
            doc["subject"]["goal"]["coaching_profile"] = "gentle drills"
            doc["subject"]["goal"]["target_date"] = "2027-06-01"

        patched = _patch_doc(client, draft_id, mutate)
        assert patched["search_primary_ok"] is True
        assert patched["grounding_ready"] is True
        created = _publish_reviewed_draft(client, draft_id)
        assert created.status_code == 201, created.text


def test_keyed_search_proof_survives_local_evidence_addition_without_prior_reads(
    temp_db_paths: dict[str, Path],
) -> None:
    doc_path = temp_db_paths["tmp_path"] / "iterators.md"
    doc_path.write_text(
        "# Python Iterators\n\nPython implements iteration with the iterator protocol.\n",
        encoding="utf-8",
    )
    model = SequenceBuilderModel(responses=["Searched but the page denied access."])
    app = _app_with_model(model, transport=_denied_page_transport())
    app.state.allowed_doc_roots = (temp_db_paths["tmp_path"],)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_scoped_draft(client)
        assert final["search_primary_ok"] is True
        assert final["read_sources"] == []
        assert final["grounding_ready"] is False

        localized = client.post(
            f"/api/subject-drafts/{draft_id}/research",
            json={"use_web_search": False, "local_paths": [str(doc_path)]},
        )
        assert localized.status_code == 200, localized.text
        state = localized.json()
        assert state["search_primary_ok"] is True
        assert state["grounding_ready"] is True
        assert any(
            r.get("source_id") == "local-iterators"
            and "iterator protocol" in (r.get("excerpt") or "")
            for r in state["read_sources"]
        )
        _patch_doc(client, draft_id, lambda doc: doc["subject"].__setitem__("id", "python-prep"))
        created = _publish_reviewed_draft(client, draft_id)
        assert created.status_code == 201, created.text


@pytest.mark.parametrize(
    "change",
    ["title", "description", "goal_purpose", "target_depth"],
)
def test_each_scope_field_change_requires_fresh_keyed_search(
    temp_db_paths: dict[str, Path],
    change: str,
) -> None:
    model = SequenceBuilderModel(responses=["Grounded in the Python docs."])
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_scoped_draft(client)
        assert final["search_primary_ok"] is True

        def mutate(doc: dict[str, Any]) -> None:
            doc["subject"]["id"] = "python-prep"
            if change == "title":
                doc["subject"]["title"] = "Python Advanced"
            elif change == "description":
                doc["subject"]["description"] = "Async Python services"
            elif change == "goal_purpose":
                doc["subject"]["goal"]["purpose"] = "Data platform backend"
            else:
                doc["subject"]["goal"]["target_depth"] = "practical"

        patched = _patch_doc(client, draft_id, mutate)
        assert patched["search_primary_ok"] is False
        assert patched["grounding_ready"] is False
        blocked = _publish_reviewed_draft(client, draft_id)
        assert blocked.status_code == 409, blocked.text
        assert blocked.json()["error"]["code"] == "GROUNDING_REQUIRED"
        detail = blocked.json()["detail"].lower()
        assert "stale" in detail and "keyed" in detail
        assert client.get("/api/subjects/python-prep").status_code == 404

        refreshed = client.post(f"/api/subject-drafts/{draft_id}/research")
        assert refreshed.status_code == 200, refreshed.text
        state = refreshed.json()
        assert state["search_primary_ok"] is True
        assert state["grounding_ready"] is True
        created = _publish_reviewed_draft(client, draft_id)
        assert created.status_code == 201, created.text


def test_scope_change_carries_relevant_reads_only_after_fresh_keyed_success(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(responses=["Grounded in the Python docs."])
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_scoped_draft(client)
        original_read = final["read_sources"][0]

        def mutate(doc: dict[str, Any]) -> None:
            doc["subject"]["id"] = "python-prep"
            doc["subject"]["title"] = "Python Async"
            doc["subject"]["description"] = "Async Python services"
            doc["subject"]["goal"]["purpose"] = "Build async Python APIs"

        patched = _patch_doc(client, draft_id, mutate)
        assert patched["search_primary_ok"] is False
        assert patched["grounding_ready"] is False
        assert any(
            r.get("source_id") == original_read["source_id"] for r in patched["read_sources"]
        )
        blocked = _publish_reviewed_draft(client, draft_id)
        assert blocked.status_code == 409, blocked.text
        assert "stale" in blocked.json()["detail"].lower()

        # Fresh keyed search succeeds, but no new page can be read. The still
        # relevant prior Read Source carries the read requirement.
        app.state.http_transport = _denied_page_transport()
        refreshed = client.post(f"/api/subject-drafts/{draft_id}/research")
        assert refreshed.status_code == 200, refreshed.text
        state = refreshed.json()
        assert state["search_primary_ok"] is True
        assert state["grounding_ready"] is True
        assert any(
            r.get("source_id") == original_read["source_id"]
            and "iterator protocol" in (r.get("excerpt") or "")
            for r in state["read_sources"]
        )
        created = _publish_reviewed_draft(client, draft_id)
        assert created.status_code == 201, created.text


def test_scope_change_drops_irrelevant_prior_reads_and_blocks_creation(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(responses=["Grounded in the Python docs."])
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_scoped_draft(client)
        assert final["read_sources"]

        def mutate(doc: dict[str, Any]) -> None:
            doc["subject"]["id"] = "rubiks-cube"
            doc["subject"]["title"] = "Rubik's Cube"
            doc["subject"]["description"] = "Speedcubing techniques"
            doc["subject"]["goal"]["purpose"] = "Solve puzzles faster"
            doc["subject"]["goal"]["target_depth"] = "practical"

        patched = _patch_doc(client, draft_id, mutate)
        assert patched["search_primary_ok"] is False
        assert patched["grounding_ready"] is False
        assert patched["read_sources"] == []
        assert all(
            not src.get("read")
            for src in patched["draft"]["sources"]
            if src.get("id") == "WEB-PYTHON-DOCS"
        )

        # Keyed search succeeds for the new scope, but no page reads and the
        # old unrelated read must not satisfy the read requirement.
        app.state.http_transport = _denied_page_transport()
        refreshed = client.post(f"/api/subject-drafts/{draft_id}/research")
        assert refreshed.status_code == 200, refreshed.text
        state = refreshed.json()
        assert state["search_primary_ok"] is True
        assert state["grounding_ready"] is False
        assert state["read_sources"] == []
        blocked = _publish_reviewed_draft(client, draft_id)
        assert blocked.status_code == 409, blocked.text
        assert blocked.json()["error"]["code"] == "GROUNDING_REQUIRED"
        assert "read source" in blocked.json()["detail"].lower()
        assert client.get("/api/subjects/rubiks-cube").status_code == 404


def _fallback_capable_transport() -> httpx.MockTransport:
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
        if request.url.host == "html.duckduckgo.com":
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text=(
                    '<html><body><div class="result">'
                    '<a class="result__a" href="https://docs.python.org/3/">Python Docs</a>'
                    '<div class="result__snippet">Official docs</div>'
                    "</div></body></html>"
                ),
            )
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=(
                "<html><head><title>Python Docs</title></head>"
                "<body><p>Python implements iteration with the iterator protocol.</p></body></html>"
            ),
        )

    return httpx.MockTransport(handler)


def test_duckduckgo_fallback_never_counts_as_keyed_success(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(responses=["Reviewed sources."])
    app = _app_with_model(model, transport=_fallback_capable_transport())
    with TestClient(app) as client:
        _seed_provider(client)
        fallback_only = client.put(
            "/api/settings/search",
            json={
                "provider": "tavily",
                "api_key": None,
                "is_enabled": False,
                "fallback_enabled": True,
            },
        )
        assert fallback_only.status_code == 200, fallback_only.text
        draft_id, final, _ = _start_scoped_draft(client)
        assert final["search_primary_ok"] is False
        assert final["grounding_ready"] is True
        assert final["research"]["used_fallback"] is True
        assert any(r.get("kind") == "web_page" for r in final["read_sources"])
        _patch_doc(
            client,
            draft_id,
            lambda doc: doc["subject"].__setitem__("id", "python-prep"),
        )
        blocked = _publish_reviewed_draft(client, draft_id)
        assert blocked.status_code == 409, blocked.text
        assert blocked.json()["error"]["code"] == "GROUNDING_REQUIRED"
        assert "keyed" in blocked.json()["detail"].lower()
        reloaded = client.get(f"/api/subject-drafts/{draft_id}").json()
        assert reloaded["search_primary_ok"] is False
        assert reloaded["grounding_ready"] is True

        # A keyed success for the same scope is required; it then survives a
        # later DuckDuckGo fallback outage for the same scope.
        _seed_search(client)
        keyed = client.post(f"/api/subject-drafts/{draft_id}/research")
        assert keyed.status_code == 200, keyed.text
        assert keyed.json()["search_primary_ok"] is True

        fallback_again = client.put(
            "/api/settings/search",
            json={
                "provider": "tavily",
                "api_key": None,
                "is_enabled": False,
                "fallback_enabled": True,
            },
        )
        assert fallback_again.status_code == 200
        outage = client.post(f"/api/subject-drafts/{draft_id}/research")
        assert outage.status_code == 200, outage.text
        outage_state = outage.json()
        assert outage_state["research"]["used_fallback"] is True
        assert outage_state["search_primary_ok"] is True
        assert outage_state["grounding_ready"] is True
        created = _publish_reviewed_draft(client, draft_id)
        assert created.status_code == 201, created.text


def test_first_ever_keyed_outage_with_approved_local_read_blocks_until_keyed_success(
    temp_db_paths: dict[str, Path],
) -> None:
    doc_path = temp_db_paths["tmp_path"] / "iterators.md"
    doc_path.write_text(
        "# Python Iterators\n\nPython implements iteration with the iterator protocol.\n",
        encoding="utf-8",
    )
    model = SequenceBuilderModel(responses=["Reviewed my local notes."])
    app = _app_with_model(model)
    app.state.allowed_doc_roots = (temp_db_paths["tmp_path"],)
    with TestClient(app) as client:
        _seed_provider(client)
        draft_id, final, _ = _start_scoped_draft(
            client,
            use_web_search=True,
            local_paths=[str(doc_path)],
        )
        assert final["search_primary_ok"] is False
        assert final["grounding_ready"] is True
        assert any(r.get("kind") == "local_document" for r in final["read_sources"])
        assert final["search_errors"][0]["code"] == "missing_key"
        _patch_doc(
            client,
            draft_id,
            lambda doc: doc["subject"].__setitem__("id", "python-prep"),
        )
        blocked = _publish_reviewed_draft(client, draft_id)
        assert blocked.status_code == 409, blocked.text
        assert "keyed" in blocked.json()["detail"].lower()

        _seed_search(client)
        refreshed = client.post(f"/api/subject-drafts/{draft_id}/research")
        assert refreshed.status_code == 200, refreshed.text
        state = refreshed.json()
        assert state["search_primary_ok"] is True
        assert state["grounding_ready"] is True
        created = _publish_reviewed_draft(client, draft_id)
        assert created.status_code == 201, created.text


def test_topic_proposal_conflicts_with_learner_subtopic_edit(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(
        responses=[_goal_proposal_response(), _topic_proposal_response()]
    )
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_scoped_draft(client)
        assert final["grounding_ready"] is True
        declined = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{final['proposal']['id']}/decline"
        )
        assert declined.status_code == 200, declined.text
        _finish_decision(client, model, declined.json())
        topic_resp = client.post(
            f"/api/subject-drafts/{draft_id}/messages",
            json={"message": "Propose the first topic."},
        )
        topic_final = next(
            data for name, data in _parse_sse(topic_resp.text) if name == "final"
        )
        proposal = topic_final["proposal"]
        assert proposal["section"] == "topic"

        page = client.get(f"/api/subject-drafts/{draft_id}").json()
        doc = json.loads(json.dumps(page["draft"]))
        doc["topics"] = [
            {
                "id": "python-prep.core",
                "title": "Core Language",
                "description": "Python syntax and runtime fundamentals",
                "order_index": 0,
                "subtopics": [
                    {
                        "id": "python-prep.core.iterators",
                        "title": "Iterators edited by learner",
                        "description": "Lazy iteration",
                        "order_index": 0,
                        "tier": "core",
                        "outcomes": {"o1": "Learner outcome"},
                        "prerequisites": [],
                        "source_ids": ["WEB-PYTHON-DOCS"],
                    }
                ],
            }
        ]
        patched = client.patch(
            f"/api/subject-drafts/{draft_id}",
            json={"revision": page["revision"], "draft": doc},
        )
        assert patched.status_code == 200, patched.text
        stale = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{proposal['id']}/accept"
        )
        assert stale.status_code == 409, stale.text
        assert stale.json()["error"]["code"] == "PROPOSAL_STALE"
        current = client.get(f"/api/subject-drafts/{draft_id}").json()
        assert current["draft"]["topics"][0]["subtopics"][0]["title"] == "Iterators edited by learner"


@pytest.mark.parametrize("denied_status", [401, 403])
def test_page_access_denial_keeps_keyed_search_and_uses_readable_alternative(
    temp_db_paths: dict[str, Path],
    denied_status: int,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.tavily.com":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "title": "Denied Guide",
                            "url": "https://denied.example.test/guide",
                            "content": "Restricted page.",
                        },
                        {
                            "title": "Python Docs",
                            "url": "https://docs.python.org/3/",
                            "content": "Official Python documentation.",
                        },
                    ]
                },
            )
        if request.url.host == "denied.example.test":
            return httpx.Response(denied_status, text="denied")
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=(
                "<html><head><title>Python Docs</title></head><body>"
                "<p>Python implements iteration with the iterator protocol.</p>"
                "</body></html>"
            ),
        )

    model = SequenceBuilderModel(responses=["Read the Python docs."])
    app = _app_with_model(model, httpx.MockTransport(handler))
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft = client.post(
            "/api/subject-drafts",
            json={
                "title": "Python Prep",
                "description": "Core Python",
                "goal": {"purpose": "Backend interviews", "target_depth": "deep"},
                "use_web_search": True,
            },
        ).json()
        draft_id = draft["draft_id"]
        stream = client.post(
            f"/api/subject-drafts/{draft_id}/messages",
            json={"message": "Find official Python documentation."},
        )
        final = next(data for name, data in _parse_sse(stream.text) if name == "final")
        assert final["search_primary_ok"] is True
        assert final["grounding_ready"] is True
        fetch_errors = [
            err for err in final["search_errors"] if err.get("provider") == "fetch"
        ]
        assert fetch_errors and fetch_errors[0]["status_code"] == denied_status
        assert all(err.get("code") == "access_denied" for err in fetch_errors)
        assert all(err.get("settings_url") is None for err in final["search_errors"])
        assert not any(err.get("settings_url") for err in final["search_errors"])

        draft_sources = final["draft"]["sources"]
        assert len(draft_sources) == 1
        assert draft_sources[0]["id"] == "WEB-PYTHON-DOCS"
        assert draft_sources[0]["read"] is True
        assert not any("denied" in str(src.get("url") or "") for src in draft_sources)
        assert any(
            "denied.example.test" in str(src.get("url") or "") and not src.get("read")
            for src in final["search_sources"]
        )

        reloaded = client.get(f"/api/subject-drafts/{draft_id}").json()
        assert [src["id"] for src in reloaded["draft"]["sources"]] == ["WEB-PYTHON-DOCS"]
        assert reloaded["read_sources"][0]["source_id"] == "WEB-PYTHON-DOCS"
        read_source_id = reloaded["read_sources"][0]["source_id"]

        doc = json.loads(json.dumps(reloaded["draft"]))
        doc["subject"]["id"] = "python-prep"
        doc["topics"] = [
            {
                "id": "python-prep.core",
                "title": "Core Language",
                "description": "Python iteration fundamentals",
                "order_index": 0,
                "subtopics": [
                    {
                        "id": "python-prep.core.iterators",
                        "title": "Iterators",
                        "description": "Lazy iteration",
                        "order_index": 0,
                        "tier": "core",
                        "outcomes": {"o1": "Explain the iterator protocol"},
                        "prerequisites": [],
                        "source_ids": [read_source_id],
                    }
                ],
            }
        ]
        patched = client.patch(
            f"/api/subject-drafts/{draft_id}",
            json={"revision": reloaded["revision"], "draft": doc},
        )
        assert patched.status_code == 200, patched.text
        created = _publish_reviewed_draft(client, draft_id)
        assert created.status_code == 201, created.text


def test_successful_and_failed_refreshes_preserve_valid_read_provenance_and_filter_candidates(
    temp_db_paths: dict[str, Path],
) -> None:
    search_calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.tavily.com":
            search_calls["count"] += 1
            if search_calls["count"] == 1:
                results = [
                    {
                        "title": "Python Docs",
                        "url": "https://docs.python.org/3/",
                        "content": "Official Python documentation.",
                    },
                    {
                        "title": "Denied Guide",
                        "url": "https://denied.example.test/first",
                        "content": "Denied first candidate.",
                    },
                ]
            elif search_calls["count"] == 2:
                results = [
                    {
                        "title": "New Guide",
                        "url": "https://new.example.test/guide",
                        "content": "New readable source.",
                    },
                    {
                        "title": "Denied Other",
                        "url": "https://denied.example.test/second",
                        "content": "Denied second candidate.",
                    },
                ]
            else:
                results = [
                    {
                        "title": "Failed Guide",
                        "url": "https://failed.example.test/guide",
                        "content": "Unavailable source.",
                    }
                ]
            return httpx.Response(200, json={"results": results})
        if request.url.path == "/3/":
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text=(
                    "<html><head><title>Python Docs</title></head><body>"
                    "<p>Python implements iteration with the iterator protocol.</p>"
                    "</body></html>"
                ),
            )
        if request.url.host == "new.example.test":
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text=(
                    "<html><head><title>New Guide</title></head><body>"
                    "<p>Python generators yield values lazily.</p>"
                    "</body></html>"
                ),
            )
        if request.url.host == "denied.example.test":
            return httpx.Response(403, text="denied")
        return httpx.Response(503, text="unavailable")

    model = SequenceBuilderModel(responses=["Grounded in the sources."])
    app = _app_with_model(model, httpx.MockTransport(handler))
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft = client.post(
            "/api/subject-drafts",
            json={
                "title": "Python Prep",
                "description": "Core Python",
                "goal": {"purpose": "Backend interviews", "target_depth": "deep"},
                "use_web_search": True,
            },
        ).json()
        draft_id = draft["draft_id"]
        stream = client.post(
            f"/api/subject-drafts/{draft_id}/messages",
            json={"message": "Find official Python documentation."},
        )
        final = next(data for name, data in _parse_sse(stream.text) if name == "final")
        original_read = next(
            item for item in final["read_sources"] if item["source_id"] == "WEB-PYTHON-DOCS"
        )
        assert "iterator protocol" in original_read["excerpt"]
        assert [src["id"] for src in final["draft"]["sources"]] == ["WEB-PYTHON-DOCS"]

        refreshed = client.post(f"/api/subject-drafts/{draft_id}/research")
        assert refreshed.status_code == 200, refreshed.text
        state = refreshed.json()
        assert state["grounding_ready"] is True
        assert state["search_primary_ok"] is True
        read_ids = [
            str(item.get("source_id") or item.get("id"))
            for item in state["read_sources"]
        ]
        assert "WEB-PYTHON-DOCS" in read_ids
        assert "WEB-NEW-GUIDE" in read_ids
        draft_source_ids = [src["id"] for src in state["draft"]["sources"]]
        assert draft_source_ids == ["WEB-PYTHON-DOCS", "WEB-NEW-GUIDE"]
        assert all(src.get("read") is True for src in state["draft"]["sources"])
        preserved = next(
            item
            for item in state["read_sources"]
            if item.get("source_id") == "WEB-PYTHON-DOCS"
        )
        assert preserved["excerpt"] == original_read["excerpt"]
        assert not any("denied" in str(src.get("url") or "") for src in state["draft"]["sources"])

        failed_refresh = client.post(f"/api/subject-drafts/{draft_id}/research")
        assert failed_refresh.status_code == 200, failed_refresh.text
        failed_state = failed_refresh.json()
        failed_read_ids = {
            str(item.get("source_id") or item.get("id"))
            for item in failed_state["read_sources"]
        }
        assert {"WEB-PYTHON-DOCS", "WEB-NEW-GUIDE"} <= failed_read_ids
        assert [src["id"] for src in failed_state["draft"]["sources"]] == [
            "WEB-PYTHON-DOCS",
            "WEB-NEW-GUIDE",
        ]
        assert all(src.get("read") is True for src in failed_state["draft"]["sources"])

        reloaded = client.get(f"/api/subject-drafts/{draft_id}").json()
        assert [src["id"] for src in reloaded["draft"]["sources"]] == [
            "WEB-PYTHON-DOCS",
            "WEB-NEW-GUIDE",
        ]
        assert {
            str(item.get("source_id") or item.get("id"))
            for item in reloaded["read_sources"]
        } == {"WEB-PYTHON-DOCS", "WEB-NEW-GUIDE"}


def test_research_retry_prioritizes_cited_unread_source_over_unrelated_candidates(
    temp_db_paths: dict[str, Path],
) -> None:
    fetched_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.tavily.com":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "title": "Candidate One",
                            "url": "https://c1.example.test/one",
                            "content": "First unrelated candidate.",
                        },
                        {
                            "title": "Candidate Two",
                            "url": "https://c2.example.test/two",
                            "content": "Second unrelated candidate.",
                        },
                        {
                            "title": "Candidate Three",
                            "url": "https://c3.example.test/three",
                            "content": "Third unrelated candidate.",
                        },
                    ]
                },
            )
        fetched_urls.append(str(request.url))
        title = request.url.host.split(".")[0].upper()
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=(
                f"<html><head><title>{title}</title></head><body>"
                f"<p>Readable Python material for {request.url}.</p>"
                "</body></html>"
            ),
        )

    model = SequenceBuilderModel(responses=["Reviewed the researched sources."])
    app = _app_with_model(model, httpx.MockTransport(handler))
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft = client.post(
            "/api/subject-drafts",
            json={
                "title": "Python Prep",
                "description": "Core Python",
                "goal": {"purpose": "Backend interviews", "target_depth": "deep"},
                "use_web_search": True,
            },
        ).json()
        draft_id = draft["draft_id"]
        page = client.get(f"/api/subject-drafts/{draft_id}").json()
        doc = json.loads(json.dumps(page["draft"]))
        doc["subject"]["id"] = "python-prep"
        doc["sources"] = [
            {
                "id": "WEB-OTHER-GUIDE",
                "title": "Other Guide",
                "url": "https://other.example.test/guide",
                "authority_type": "reference",
                "evidence_quality": "reference",
                "status": "draft",
                "read": False,
            },
            {
                "id": "WEB-CITED-GUIDE",
                "title": "Cited Guide",
                "url": "https://cited.example.test/guide",
                "authority_type": "reference",
                "evidence_quality": "reference",
                "status": "draft",
                "read": False,
            },
        ]
        doc["topics"] = [
            {
                "id": "python-prep.core",
                "title": "Core Language",
                "description": "Fundamentals",
                "order_index": 0,
                "subtopics": [
                    {
                        "id": "python-prep.core.iterators",
                        "title": "Iterators",
                        "description": "Lazy iteration",
                        "order_index": 0,
                        "tier": "core",
                        "outcomes": {"o1": "Explain the iterator protocol"},
                        "prerequisites": [],
                        "source_ids": ["WEB-CITED-GUIDE"],
                    }
                ],
            }
        ]
        patched = client.patch(
            f"/api/subject-drafts/{draft_id}",
            json={"revision": page["revision"], "draft": doc},
        )
        assert patched.status_code == 200, patched.text

        refreshed = client.post(f"/api/subject-drafts/{draft_id}/research")
        assert refreshed.status_code == 200, refreshed.text
        state = refreshed.json()
        assert state["grounding_ready"] is True
        assert state["search_primary_ok"] is True
        assert fetched_urls[0] == "https://cited.example.test/guide"
        assert len(fetched_urls) == 3
        read_ids = {
            str(item.get("source_id") or item.get("id"))
            for item in state["read_sources"]
        }
        assert "WEB-CITED-GUIDE" in read_ids
        assert "WEB-OTHER-GUIDE" in read_ids
        draft_sources = {src["id"]: src for src in state["draft"]["sources"]}
        assert draft_sources["WEB-CITED-GUIDE"]["read"] is True
        assert draft_sources["WEB-OTHER-GUIDE"]["read"] is True
        assert "WEB-CANDIDATE-ONE" in draft_sources
        assert "WEB-CANDIDATE-TWO" not in draft_sources
        assert "WEB-CANDIDATE-THREE" not in draft_sources


def test_all_candidates_fail_keeps_draft_editable_and_retry_recovers(
    temp_db_paths: dict[str, Path],
) -> None:
    allow_read = {"enabled": False}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.tavily.com":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "title": "First Candidate",
                            "url": "https://first.example.test/guide",
                            "content": "First candidate.",
                        },
                        {
                            "title": "Second Candidate",
                            "url": "https://second.example.test/guide",
                            "content": "Second candidate.",
                        },
                    ]
                },
            )
        if allow_read["enabled"] and request.url.host == "first.example.test":
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text=(
                    "<html><head><title>First Candidate</title></head><body>"
                    "<p>Recovered material about iterators and the iterator protocol.</p>"
                    "</body></html>"
                ),
            )
        return httpx.Response(403, text="denied")

    model = SequenceBuilderModel(responses=["No readable pages were found."])
    app = _app_with_model(model, httpx.MockTransport(handler))
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft = client.post(
            "/api/subject-drafts",
            json={
                "title": "Python Prep",
                "description": "Core Python",
                "goal": {"purpose": "Backend interviews", "target_depth": "deep"},
                "use_web_search": True,
            },
        ).json()
        draft_id = draft["draft_id"]
        stream = client.post(
            f"/api/subject-drafts/{draft_id}/messages",
            json={"message": "Find official Python documentation."},
        )
        final = next(data for name, data in _parse_sse(stream.text) if name == "final")
        assert final["search_primary_ok"] is True
        assert final["grounding_ready"] is False
        assert final["read_sources"] == []
        assert final["draft"]["sources"] == []
        assert all(
            err.get("settings_url") is None
            for err in final["search_errors"]
            if err.get("provider") == "fetch"
        )

        page = client.get(f"/api/subject-drafts/{draft_id}").json()
        doc = json.loads(json.dumps(page["draft"]))
        doc["subject"]["description"] = "Core Python and iterators"
        patched = client.patch(
            f"/api/subject-drafts/{draft_id}",
            json={"revision": page["revision"], "draft": doc},
        )
        assert patched.status_code == 200, patched.text

        allow_read["enabled"] = True
        retried = client.post(f"/api/subject-drafts/{draft_id}/research")
        assert retried.status_code == 200, retried.text
        state = retried.json()
        assert state["grounding_ready"] is True
        assert state["search_primary_ok"] is True
        assert [src["id"] for src in state["draft"]["sources"]] == ["WEB-FIRST-CANDIDATE"]
        assert state["draft"]["sources"][0]["read"] is True
        assert "WEB-SECOND-CANDIDATE" not in [src["id"] for src in state["draft"]["sources"]]
        assert any("Recovered material" in item["excerpt"] for item in state["read_sources"])

        current = client.get(f"/api/subject-drafts/{draft_id}").json()
        doc = json.loads(json.dumps(current["draft"]))
        doc["subject"]["id"] = "python-prep"
        doc["topics"] = [
            {
                "id": "python-prep.core",
                "title": "Core Language",
                "description": "Iterator fundamentals",
                "order_index": 0,
                "subtopics": [
                    {
                        "id": "python-prep.core.iterators",
                        "title": "Iterators",
                        "description": "Lazy iteration",
                        "order_index": 0,
                        "tier": "core",
                        "outcomes": {"o1": "Explain the iterator protocol"},
                        "prerequisites": [],
                        "source_ids": [state["draft"]["sources"][0]["id"]],
                    }
                ],
            }
        ]
        patched_again = client.patch(
            f"/api/subject-drafts/{draft_id}",
            json={"revision": current["revision"], "draft": doc},
        )
        assert patched_again.status_code == 200, patched_again.text
        created = _publish_reviewed_draft(client, draft_id)
        assert created.status_code == 201, created.text
        assert created.json()["created_subject_id"] == "python-prep"


def _topic_proposal_for_source(
    source_id: str,
    *,
    description: str = "Lazy iteration",
    outcome: str = "Explain iteration protocol",
) -> str:
    return json.dumps(
        {
            "message": "Here is the topic proposal grounded in the cited source.",
            "proposal": {
                "section": "topic",
                "summary": "Start with the iterator protocol.",
                "source_ids": [source_id],
                "value": {
                    "id": "python-prep.core",
                    "title": "Core Language",
                    "description": "Python syntax and runtime fundamentals",
                    "order_index": 0,
                    "subtopics": [
                        {
                            "id": "python-prep.core.iterators",
                            "title": "Iterators",
                            "description": description,
                            "outcomes": {"o1": outcome},
                            "prerequisites": [],
                            "source_ids": [source_id],
                        }
                    ],
                },
            },
        }
    )


def _legacy_pending_proposal(client, db_path, draft_id, response, proposal_id="prop-legacy-pending"):
    """Restore a historical pending row saved before generation validated evidence."""
    url = f"/api/subject-drafts/{draft_id}"
    state = client.get(url).json()
    proposal = json.loads(response)["proposal"]
    value = proposal["value"]
    field = f"topics.{value['id']}" if proposal["section"] == "topic" else "subject.goal"
    with closing(connect_db(db_path)) as con, con:
        con.execute(
            """
            INSERT INTO subject_draft_proposals (
                id, draft_id, base_revision, section, field_key, value_json, base_value_json,
                summary, rationale, source_ids_json, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, '{}', ?, '', ?, 'pending', ?)
            """,
            (
                proposal_id, draft_id, state["revision"], proposal["section"], field,
                json.dumps(value), proposal["summary"], json.dumps(proposal.get("source_ids", [])),
                state["created_at"],
            ),
        )
    return client.get(url).json()


def test_unread_citation_blocks_acceptance_until_explicit_read_replacement_and_decline_keeps_state(
    temp_db_paths: dict[str, Path],
) -> None:
    allow_unread = {"enabled": False}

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
        if request.url.host == "docs.python.org":
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text=(
                    "<html><head><title>Python Docs</title></head><body>"
                    "<p>Python implements iteration with the iterator protocol.</p>"
                    "</body></html>"
                ),
            )
        if request.url.host == "unread.example.test":
            if allow_unread["enabled"]:
                return httpx.Response(
                    200,
                    headers={"content-type": "text/html; charset=utf-8"},
                    text=(
                        "<html><head><title>Unread Guide</title></head><body>"
                        "<p>This guide explains Python iterator state.</p>"
                        "</body></html>"
                    ),
                )
            return httpx.Response(403, text="denied")
        return httpx.Response(503, text="unavailable")

    model = SequenceBuilderModel(responses=["Grounded in the Python docs."])
    app = _app_with_model(model, httpx.MockTransport(handler))
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_scoped_draft(client)
        assert final["search_primary_ok"] is True
        assert final["grounding_ready"] is True
        assert final["read_sources"][0]["source_id"] == "WEB-PYTHON-DOCS"

        def add_unread(doc: dict[str, Any]) -> None:
            doc["subject"]["id"] = "python-prep"
            doc["sources"].append(
                {
                    "id": "WEB-UNREAD-GUIDE",
                    "title": "Unread Guide",
                    "url": "https://unread.example.test/guide",
                    "authority_type": "reference",
                    "evidence_quality": "reference",
                    "status": "draft",
                    "read": False,
                }
            )

        patched = _patch_doc(client, draft_id, add_unread)
        assert patched["search_primary_ok"] is True
        assert patched["grounding_ready"] is True

        proposal_final = _legacy_pending_proposal(
            client, temp_db_paths["workbench_db"], draft_id,
            _topic_proposal_for_source("WEB-UNREAD-GUIDE"),
        )
        proposal = proposal_final["pending_proposals"][0]
        assert proposal["section"] == "topic"
        assert proposal["status"] == "pending"
        before_block = client.get(f"/api/subject-drafts/{draft_id}").json()

        blocked = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{proposal['id']}/accept"
        )
        assert blocked.status_code == 409, blocked.text
        blocked_body = blocked.json()
        assert "WEB-UNREAD-GUIDE" in blocked.text
        assert "WEB-PYTHON-DOCS" in blocked.text
        assert any(
            err.get("code") == "UNREAD_CITATION" for err in blocked_body.get("validation_errors", [])
        )
        after_block = client.get(f"/api/subject-drafts/{draft_id}").json()
        assert after_block["revision"] == before_block["revision"]
        assert after_block["draft"] == before_block["draft"]
        assert after_block["proposals"][0]["status"] == "pending"
        assert after_block["search_primary_ok"] is True
        assert after_block["grounding_ready"] is True
        assert {
            str(item.get("source_id") or item.get("id"))
            for item in after_block["read_sources"]
        } == {"WEB-PYTHON-DOCS"}

        declined = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{proposal['id']}/decline"
        )
        assert declined.status_code == 200, declined.text
        declined_state = declined.json()
        assert declined_state["proposals"][0]["status"] == "declined"
        declined_interaction = next(i for i in declined_state["interactions"] if i["id"] == proposal["id"])
        assert declined_interaction["status"] == "resolved"
        assert declined_interaction["resolution"] == {
            "action": "decline", "revision": before_block["revision"], "answer": None,
        }
        assert declined_state["revision"] == before_block["revision"]
        assert declined_state["draft"] == before_block["draft"]
        assert declined_state["search_primary_ok"] is True
        _finish_decision(client, model, declined_state)

        second_final = _legacy_pending_proposal(
            client, temp_db_paths["workbench_db"], draft_id,
            _topic_proposal_for_source("WEB-UNREAD-GUIDE"), "prop-legacy-second",
        )
        second_proposal = second_final["pending_proposals"][0]
        assert second_proposal["status"] == "pending"
        edited_value = json.loads(json.dumps(second_proposal["value"]))
        edited_value["subtopics"][0]["source_ids"] = ["WEB-PYTHON-DOCS"]
        stale_edit = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{second_proposal['id']}/edit",
            json={"value": edited_value, "expected_revision": second_final["revision"] + 1},
        )
        assert stale_edit.status_code == 409, stale_edit.text
        assert stale_edit.json()["error"]["code"] == "DRAFT_REVISION_CONFLICT"
        edited = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{second_proposal['id']}/edit",
            json={"value": edited_value},
        )
        assert edited.status_code == 200, edited.text
        assert edited.json()["pending_proposals"][0]["user_value"] == edited_value

        accepted = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{second_proposal['id']}/accept",
            json={"proposal_revision": edited.json()["pending_proposals"][0]["proposal_revision"]},
        )
        assert accepted.status_code == 200, accepted.text
        accepted_state = accepted.json()
        assert accepted_state["draft"]["topics"][0]["subtopics"][0]["source_ids"] == [
            "WEB-PYTHON-DOCS"
        ]
        accepted_proposal = next(
            p for p in accepted_state["proposals"] if p["id"] == second_proposal["id"]
        )
        assert accepted_proposal["status"] == "accepted"
        assert accepted_proposal["source_ids"] == ["WEB-UNREAD-GUIDE"]
        assert accepted_proposal["user_value"] == edited_value
        assert accepted_proposal["accepted_value"] == edited_value
        accepted_interaction = next(i for i in accepted_state["interactions"] if i["id"] == second_proposal["id"])
        assert accepted_interaction["status"] == "resolved"
        assert accepted_interaction["resolution"] == {
            "action": "accept", "revision": second_final["revision"], "answer": None,
        }
        assert {
            str(item.get("source_id") or item.get("id"))
            for item in accepted_state["read_sources"]
        } == {"WEB-PYTHON-DOCS"}
        assert accepted_state["search_primary_ok"] is True
        assert accepted_state["grounding_ready"] is True

        reloaded = client.get(f"/api/subject-drafts/{draft_id}").json()
        assert reloaded["interactions"] == accepted_state["interactions"]
        assert [p["status"] for p in reloaded["proposals"]] == ["declined", "accepted"]
        assert reloaded["draft"]["topics"][0]["subtopics"][0]["source_ids"] == [
            "WEB-PYTHON-DOCS"
        ]
        continued = _finish_decision(client, model, accepted_state)
        created = client.post(f"/api/subject-drafts/{draft_id}/create", json={"revision": continued["revision"]})
        assert created.status_code == 201, created.text
        assert created.json()["created_subject_id"] == "python-prep"


def test_accepting_unread_citation_attempts_real_read_and_preserves_same_scope_keyed_proof(
    temp_db_paths: dict[str, Path],
) -> None:
    fetched_unread: list[str] = []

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
        if request.url.host == "docs.python.org":
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text=(
                    "<html><head><title>Python Docs</title></head><body>"
                    "<p>Python implements iteration with the iterator protocol.</p>"
                    "</body></html>"
                ),
            )
        if request.url.host == "unread.example.test":
            fetched_unread.append(str(request.url))
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text=(
                    "<html><head><title>Unread Guide</title></head><body>"
                    "<p>This guide explains Python iterator state.</p>"
                    "</body></html>"
                ),
            )
        return httpx.Response(503, text="unavailable")

    model = SequenceBuilderModel(responses=["Grounded in the Python docs."])
    app = _app_with_model(model, httpx.MockTransport(handler))
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_scoped_draft(client)
        assert final["search_primary_ok"] is True

        def add_unread(doc: dict[str, Any]) -> None:
            doc["subject"]["id"] = "python-prep"
            doc["sources"].append(
                {
                    "id": "WEB-UNREAD-GUIDE",
                    "title": "Unread Guide",
                    "url": "https://unread.example.test/guide",
                    "authority_type": "reference",
                    "evidence_quality": "reference",
                    "status": "draft",
                    "read": False,
                }
            )

        patched = _patch_doc(client, draft_id, add_unread)
        assert patched["search_primary_ok"] is True

        proposal = _legacy_pending_proposal(
            client, temp_db_paths["workbench_db"], draft_id,
            _topic_proposal_for_source("WEB-UNREAD-GUIDE"),
        )["pending_proposals"][0]
        assert proposal["status"] == "pending"

        accepted = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{proposal['id']}/accept"
        )
        assert accepted.status_code == 200, accepted.text
        state = accepted.json()
        assert fetched_unread == ["https://unread.example.test/guide"]
        assert state["draft"]["topics"][0]["subtopics"][0]["source_ids"] == [
            "WEB-UNREAD-GUIDE"
        ]
        source_by_id = {src["id"]: src for src in state["draft"]["sources"]}
        assert source_by_id["WEB-UNREAD-GUIDE"]["read"] is True
        assert source_by_id["WEB-PYTHON-DOCS"]["read"] is True
        read_by_id = {
            str(item.get("source_id") or item.get("id")): item
            for item in state["read_sources"]
        }
        assert "iterator state" in read_by_id["WEB-UNREAD-GUIDE"]["excerpt"]
        assert "iterator protocol" in read_by_id["WEB-PYTHON-DOCS"]["excerpt"]
        assert state["search_primary_ok"] is True
        assert state["grounding_ready"] is True
        assert all(
            p["status"] == "accepted"
            for p in state["proposals"]
            if p["id"] == proposal["id"]
        )

        reloaded = client.get(f"/api/subject-drafts/{draft_id}").json()
        assert reloaded["search_primary_ok"] is True
        assert {
            str(item.get("source_id") or item.get("id"))
            for item in reloaded["read_sources"]
        } == {"WEB-PYTHON-DOCS", "WEB-UNREAD-GUIDE"}
        _finish_decision(client, model, state)
        created = client.post(f"/api/subject-drafts/{draft_id}/create", json={"revision": state["revision"]})
        assert created.status_code == 201, created.text
        assert created.json()["created_subject_id"] == "python-prep"


def _topic_proposal_with_sources(
    source_ids: list[str],
    *,
    description: str = "Lazy iteration",
    outcome: str = "Explain iteration protocol",
) -> str:
    return json.dumps(
        {
            "message": "Here is the updated topic proposal.",
            "proposal": {
                "section": "topic",
                "summary": "Update the iterator subtopic.",
                "source_ids": list(source_ids),
                "value": {
                    "id": "python-prep.core",
                    "title": "Core Language",
                    "description": "Python syntax and runtime fundamentals",
                    "order_index": 0,
                    "subtopics": [
                        {
                            "id": "python-prep.core.iterators",
                            "title": "Iterators",
                            "description": description,
                            "outcomes": {"o1": outcome},
                            "prerequisites": [],
                            "source_ids": list(source_ids),
                        }
                    ],
                },
            },
        }
    )


def test_removing_active_citation_without_replacement_requires_changed_content_or_read_replacement(
    temp_db_paths: dict[str, Path],
) -> None:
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
        if request.url.host == "docs.python.org":
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text=(
                    "<html><head><title>Python Docs</title></head><body>"
                    "<p>Python implements iteration with the iterator protocol.</p>"
                    "</body></html>"
                ),
            )
        return httpx.Response(403, text="denied")

    model = SequenceBuilderModel(responses=[
        "Grounded in the Python docs.", _topic_proposal_with_sources([]),
    ])
    app = _app_with_model(model, httpx.MockTransport(handler))
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_scoped_draft(client)
        assert final["search_primary_ok"] is True

        def add_unread_citation(doc: dict[str, Any]) -> None:
            doc["subject"]["id"] = "python-prep"
            doc["sources"].append(
                {
                    "id": "WEB-UNREAD-GUIDE",
                    "title": "Unread Guide",
                    "url": "https://unread.example.test/guide",
                    "authority_type": "reference",
                    "evidence_quality": "reference",
                    "status": "draft",
                    "read": False,
                }
            )
            doc["topics"] = [
                {
                    "id": "python-prep.core",
                    "title": "Core Language",
                    "description": "Python syntax and runtime fundamentals",
                    "order_index": 0,
                    "subtopics": [
                        {
                            "id": "python-prep.core.iterators",
                            "title": "Iterators",
                            "description": "Lazy iteration",
                            "order_index": 0,
                            "tier": "core",
                            "outcomes": {"o1": "Explain iteration protocol"},
                            "prerequisites": [],
                            "source_ids": ["WEB-UNREAD-GUIDE"],
                        }
                    ],
                }
            ]

        before = _patch_doc(client, draft_id, add_unread_citation)
        assert before["search_primary_ok"] is True
        assert before["grounding_ready"] is True

        first_resp = client.post(
            f"/api/subject-drafts/{draft_id}/messages",
            json={"message": "Remove the old citation reference only."},
        )
        assert first_resp.status_code == 200, first_resp.text
        first_proposal = next(
            data for name, data in _parse_sse(first_resp.text) if name == "final"
        )["proposal"]
        blocked = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{first_proposal['id']}/accept"
        )
        assert blocked.status_code == 409, blocked.text
        assert any(
            err.get("code") == "UNREVIEWED_CITATION_REMOVAL"
            for err in blocked.json().get("validation_errors", [])
        )
        assert "WEB-UNREAD-GUIDE" in blocked.text
        after_block = client.get(f"/api/subject-drafts/{draft_id}").json()
        assert after_block["revision"] == before["revision"]
        assert after_block["draft"] == before["draft"]
        assert after_block["proposals"][0]["status"] == "pending"

        patch_doc = json.loads(json.dumps(after_block["draft"]))
        patch_doc["topics"][0]["subtopics"][0]["source_ids"] = []
        patch_blocked = client.patch(
            f"/api/subject-drafts/{draft_id}",
            json={"revision": after_block["revision"], "draft": patch_doc},
        )
        assert patch_blocked.status_code == 409, patch_blocked.text
        assert patch_blocked.json()["error"]["code"] == "CITATION_REMOVAL_REVIEW_REQUIRED"
        after_patch_block = client.get(f"/api/subject-drafts/{draft_id}").json()
        assert after_patch_block["revision"] == after_block["revision"]
        assert after_patch_block["draft"] == after_block["draft"]
        assert client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{first_proposal['id']}/decline"
        ).status_code == 200

        # Learner-authored citation removal is still permitted when the old content is rewritten.
        patch_doc["topics"][0]["subtopics"][0]["description"] = "New reviewed explanation without the old citation"
        accepted = client.patch(
            f"/api/subject-drafts/{draft_id}",
            json={"revision": after_patch_block["revision"], "draft": patch_doc},
        )
        assert accepted.status_code == 200, accepted.text
        state = accepted.json()
        subtopic = state["draft"]["topics"][0]["subtopics"][0]
        assert subtopic["source_ids"] == []
        assert subtopic["description"] == "New reviewed explanation without the old citation"
        assert state["search_primary_ok"] is True
        assert state["grounding_ready"] is True
        assert state["proposals"][0]["status"] == "declined"


def test_superseded_accepted_recommendations_remain_historical_and_do_not_block_creation(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(
        responses=[
            "Grounded in the Python docs.",
            _topic_proposal_for_source("WEB-PYTHON-DOCS"),
            _topic_proposal_with_sources(
                ["WEB-PYTHON-DOCS"],
                description="Rewritten iterator coverage",
                outcome="Explain rewritten iterator coverage",
            ),
        ]
    )
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_scoped_draft(client)
        assert final["search_primary_ok"] is True

        def set_id(doc: dict[str, Any]) -> None:
            doc["subject"]["id"] = "python-prep"
            doc["topics"] = [
                {
                    "id": "python-prep.core",
                    "title": "Core Language",
                    "description": "Python syntax and runtime fundamentals",
                    "order_index": 0,
                    "subtopics": [
                        {
                            "id": "python-prep.core.iterators",
                            "title": "Iterators",
                            "description": "Lazy iteration",
                            "order_index": 0,
                            "tier": "core",
                            "outcomes": {"o1": "Explain iteration protocol"},
                            "prerequisites": [],
                            "source_ids": ["WEB-PYTHON-DOCS"],
                        }
                    ],
                }
            ]

        patched = _patch_doc(client, draft_id, set_id)
        assert patched["search_primary_ok"] is True

        first_resp = client.post(
            f"/api/subject-drafts/{draft_id}/messages",
            json={"message": "Propose a topic citing the read docs."},
        )
        assert first_resp.status_code == 200, first_resp.text
        first_proposal = next(
            data for name, data in _parse_sse(first_resp.text) if name == "final"
        )["proposal"]
        first_accepted = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{first_proposal['id']}/accept"
        )
        assert first_accepted.status_code == 200, first_accepted.text
        _finish_decision(client, model, first_accepted.json())

        second_resp = client.post(
            f"/api/subject-drafts/{draft_id}/messages",
            json={"message": "Rewrite the subtopic with the read citation."},
        )
        assert second_resp.status_code == 200, second_resp.text
        second_proposal = next(
            data for name, data in _parse_sse(second_resp.text) if name == "final"
        )["proposal"]
        second_accepted = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{second_proposal['id']}/accept"
        )
        assert second_accepted.status_code == 200, second_accepted.text
        state = second_accepted.json()
        old_row = next(p for p in state["proposals"] if p["id"] == first_proposal["id"])
        new_row = next(p for p in state["proposals"] if p["id"] == second_proposal["id"])
        assert old_row["status"] == "superseded"
        assert "newer accepted recommendation" in old_row["stale_reason"]
        assert old_row["source_ids"] == ["WEB-PYTHON-DOCS"]
        assert old_row["accepted_value"] == first_proposal["value"]
        assert new_row["status"] == "accepted"
        assert state["search_primary_ok"] is True

        reloaded = client.get(f"/api/subject-drafts/{draft_id}").json()
        persisted = {p["id"]: p for p in reloaded["proposals"]}
        assert persisted[first_proposal["id"]]["status"] == "superseded"
        assert persisted[first_proposal["id"]]["source_ids"] == ["WEB-PYTHON-DOCS"]
        assert persisted[second_proposal["id"]]["status"] == "accepted"
        _finish_decision(client, model, state)
        created = client.post(f"/api/subject-drafts/{draft_id}/create", json={"revision": state["revision"]})
        assert created.status_code == 201, created.text
        assert created.json()["created_subject_id"] == "python-prep"


def test_legacy_accepted_unread_citation_blocks_acceptance_until_superseded_with_audit_history(
    temp_db_paths: dict[str, Path],
) -> None:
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
        if request.url.host == "docs.python.org":
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text=(
                    "<html><head><title>Python Docs</title></head><body>"
                    "<p>Python implements iteration with the iterator protocol.</p>"
                    "</body></html>"
                ),
            )
        return httpx.Response(403, text="denied")

    model = SequenceBuilderModel(
        responses=[
            "Grounded in the Python docs.",
            _goal_proposal_response(purpose="Legacy proposal check"),
            _topic_proposal_with_sources(
                ["WEB-PYTHON-DOCS"],
                description="Reviewed iterator coverage",
                outcome="Explain reviewed iterator coverage",
            ),
        ]
    )
    app = _app_with_model(model, httpx.MockTransport(handler))
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_scoped_draft(client)
        assert final["search_primary_ok"] is True

        def add_legacy_state(doc: dict[str, Any]) -> None:
            doc["subject"]["id"] = "python-prep"
            doc["sources"].append(
                {
                    "id": "WEB-UNREAD-GUIDE",
                    "title": "Unread Guide",
                    "url": "https://unread.example.test/guide",
                    "authority_type": "reference",
                    "evidence_quality": "reference",
                    "status": "draft",
                    "read": False,
                }
            )
            doc["topics"] = [
                {
                    "id": "python-prep.core",
                    "title": "Core Language",
                    "description": "Python syntax and runtime fundamentals",
                    "order_index": 0,
                    "subtopics": [
                        {
                            "id": "python-prep.core.iterators",
                            "title": "Iterators",
                            "description": "Lazy iteration",
                            "order_index": 0,
                            "tier": "core",
                            "outcomes": {"o1": "Explain iteration protocol"},
                            "prerequisites": [],
                            "source_ids": ["WEB-PYTHON-DOCS"],
                        }
                    ],
                }
            ]

        patched = _patch_doc(client, draft_id, add_legacy_state)
        assert patched["search_primary_ok"] is True
        topic_value = patched["draft"]["topics"][0]
        ts = patched["created_at"]
        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            with con:
                con.execute(
                    """
                    INSERT INTO subject_draft_proposals (
                        id, draft_id, base_revision, section, field_key, topic_id,
                        value_json, base_value_json, summary, rationale, source_ids_json,
                        status, needs_review, user_value_json, accepted_value_json,
                        created_at, resolved_at
                    ) VALUES (?, ?, ?, 'topic', 'subtopics.python-prep.core.iterators,topics.python-prep.core',
                        NULL, ?, '{}', 'Legacy accepted recommendation', '',
                        '["WEB-UNREAD-GUIDE"]', 'accepted', 0, NULL, ?, ?, ?)
                    """,
                    (
                        "prop-legacy-unread",
                        draft_id,
                        patched["revision"],
                        json.dumps(topic_value),
                        json.dumps(topic_value),
                        ts,
                        ts,
                    ),
                )

        goal_resp = client.post(
            f"/api/subject-drafts/{draft_id}/messages",
            json={"message": "Propose a goal while legacy accepted citation exists."},
        )
        assert goal_resp.status_code == 200, goal_resp.text
        goal_proposal = next(
            data for name, data in _parse_sse(goal_resp.text) if name == "final"
        )["proposal"]
        blocked = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{goal_proposal['id']}/accept"
        )
        assert blocked.status_code == 409, blocked.text
        assert any(
            err.get("code") == "UNREAD_CITATION"
            and err.get("source_id") == "WEB-UNREAD-GUIDE"
            for err in blocked.json().get("validation_errors", [])
        )
        after_block = client.get(f"/api/subject-drafts/{draft_id}").json()
        assert after_block["search_primary_ok"] is True
        assert after_block["draft"]["subject"]["goal"]["purpose"] == "Backend interviews"
        declined_goal = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{goal_proposal['id']}/decline"
        )
        assert declined_goal.status_code == 200, declined_goal.text
        _finish_decision(client, model, declined_goal.json())

        replacement_resp = client.post(
            f"/api/subject-drafts/{draft_id}/messages",
            json={"message": "Replace the legacy topic recommendation with read docs."},
        )
        assert replacement_resp.status_code == 200, replacement_resp.text
        replacement = next(
            data for name, data in _parse_sse(replacement_resp.text) if name == "final"
        )["proposal"]
        accepted = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{replacement['id']}/accept"
        )
        assert accepted.status_code == 200, accepted.text
        state = accepted.json()
        legacy_row = next(
            p for p in state["proposals"] if p["id"] == "prop-legacy-unread"
        )
        assert legacy_row["status"] == "superseded"
        assert legacy_row["source_ids"] == ["WEB-UNREAD-GUIDE"]
        assert legacy_row["accepted_value"] == topic_value
        assert legacy_row["summary"] == "Legacy accepted recommendation"
        assert next(p for p in state["proposals"] if p["id"] == replacement["id"])[
            "status"
        ] == "accepted"
        assert state["search_primary_ok"] is True

        reloaded = client.get(f"/api/subject-drafts/{draft_id}").json()
        assert next(p for p in reloaded["proposals"] if p["id"] == "prop-legacy-unread")[
            "status"
        ] == "superseded"
        _finish_decision(client, model, state)
        created = client.post(f"/api/subject-drafts/{draft_id}/create", json={"revision": state["revision"]})
        assert created.status_code == 201, created.text
        assert created.json()["created_subject_id"] == "python-prep"


def _python_prep_topic(source_ids: list[str], *, description: str = "Lazy iteration") -> list[dict[str, Any]]:
    return [
        {
            "id": "python-prep.core",
            "title": "Core Language",
            "description": "Python syntax and runtime fundamentals",
            "order_index": 0,
            "subtopics": [
                {
                    "id": "python-prep.core.iterators",
                    "title": "Iterators",
                    "description": description,
                    "order_index": 0,
                    "tier": "core",
                    "outcomes": {"o1": "Explain iteration protocol"},
                    "prerequisites": [],
                    "source_ids": list(source_ids),
                }
            ],
        }
    ]


def _unread_source_payload(source_id: str = "WEB-LEGACY-GUIDE", title: str = "Legacy Guide") -> dict[str, Any]:
    return {
        "id": source_id,
        "title": title,
        "url": f"https://{source_id.lower()}.example.test/guide",
        "authority_type": "reference",
        "evidence_quality": "reference",
        "status": "draft",
        "read": False,
    }


def test_creation_gate_distinguishes_read_requirement_and_recovers_after_research(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(responses=["Research attempt."])
    app = _app_with_model(model, _denied_page_transport())
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_scoped_draft(client)
        assert final["search_primary_ok"] is True
        assert final["grounding_ready"] is False
        assert final["read_sources"] == []
        _patch_doc(
            client,
            draft_id,
            lambda doc: doc["subject"].__setitem__("id", "python-prep"),
        )
        before = client.get(f"/api/subject-drafts/{draft_id}").json()

        blocked = _publish_reviewed_draft(client, draft_id)
        assert blocked.status_code == 409, blocked.text
        assert blocked.json()["error"]["code"] == "GROUNDING_REQUIRED"
        requirements = blocked.json()["unmet_requirements"]
        assert [req["requirement"] for req in requirements] == ["read_source"]
        assert requirements[0]["code"] == "READ_SOURCE_REQUIRED"
        assert {"no_read_sources", "grounding_not_ready"} <= set(requirements[0]["reasons"])
        assert "read source" in blocked.json()["detail"].lower()
        assert "keyed" not in blocked.json()["detail"].lower()
        assert client.get("/api/subjects/python-prep").status_code == 404

        after_block = client.get(f"/api/subject-drafts/{draft_id}").json()
        assert after_block["status"] == "draft"
        assert after_block["revision"] == before["revision"]
        assert after_block["draft"] == before["draft"]
        assert after_block["unmet_requirements"] == requirements

        # Blocked drafts stay editable, and research retry completes creation.
        edited = _patch_doc(
            client,
            draft_id,
            lambda doc: doc["subject"]["goal"].__setitem__("coaching_profile", "edited after block"),
        )
        assert edited["status"] == "draft"
        assert edited["revision"] == before["revision"] + 1

        def recovery_handler(request: httpx.Request) -> httpx.Response:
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
            if request.url.host == "denied.example":
                return httpx.Response(403, text="denied")
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text=(
                    "<html><head><title>Python Docs</title></head><body>"
                    "<p>Python implements iteration with the iterator protocol.</p>"
                    "</body></html>"
                ),
            )

        app.state.http_transport = httpx.MockTransport(recovery_handler)
        refreshed = client.post(f"/api/subject-drafts/{draft_id}/research")
        assert refreshed.status_code == 200, refreshed.text
        state = refreshed.json()
        assert state["grounding_ready"] is True
        assert state["search_primary_ok"] is True
        assert state["unmet_requirements"] == []
        url = f"/api/subject-drafts/{draft_id}"
        unreviewed = client.post(f"{url}/create", json={})
        assert unreviewed.status_code == 409, unreviewed.text
        assert unreviewed.json()["error"]["code"] == "DRAFT_REVISION_REQUIRED"
        assert client.get("/api/subjects/python-prep").status_code == 404
        assert client.get(url).json()["status"] == "draft"

        created = client.post(f"{url}/create", json={"revision": state["revision"]})
        assert created.status_code == 201, created.text
        assert created.json()["created_subject_id"] == "python-prep"
        assert [
            src["id"] for src in client.get("/api/subjects/python-prep/sources").json()
        ] == ["WEB-PYTHON-DOCS"]


def test_creation_gate_distinguishes_keyed_requirement_with_local_read(
    temp_db_paths: dict[str, Path],
) -> None:
    doc_path = temp_db_paths["tmp_path"] / "iterators.md"
    doc_path.write_text(
        "# Python Iterators\n\nPython implements iteration with the iterator protocol.\n",
        encoding="utf-8",
    )
    model = SequenceBuilderModel(responses=["Reviewed my local notes."])
    app = _app_with_model(model)
    app.state.allowed_doc_roots = (temp_db_paths["tmp_path"],)
    with TestClient(app) as client:
        _seed_provider(client)
        draft_id, final, _ = _start_scoped_draft(
            client, use_web_search=True, local_paths=[str(doc_path)]
        )
        assert final["grounding_ready"] is True
        assert final["search_primary_ok"] is False
        _patch_doc(
            client,
            draft_id,
            lambda doc: doc["subject"].__setitem__("id", "python-prep"),
        )
        before = client.get(f"/api/subject-drafts/{draft_id}").json()

        blocked = _publish_reviewed_draft(client, draft_id)
        assert blocked.status_code == 409, blocked.text
        requirements = blocked.json()["unmet_requirements"]
        assert [req["requirement"] for req in requirements] == ["keyed_search"]
        assert requirements[0]["code"] == "KEYED_SEARCH_REQUIRED"
        assert requirements[0]["reasons"] == ["keyed_search_not_succeeded"]
        assert "keyed web search" in blocked.json()["detail"].lower()
        assert "read source" not in blocked.json()["detail"].lower()
        after_block = client.get(f"/api/subject-drafts/{draft_id}").json()
        assert after_block["revision"] == before["revision"]
        assert after_block["draft"] == before["draft"]
        assert after_block["unmet_requirements"] == requirements
        assert client.get("/api/subjects/python-prep").status_code == 404

        _seed_search(client)
        refreshed = client.post(f"/api/subject-drafts/{draft_id}/research")
        assert refreshed.status_code == 200, refreshed.text
        assert refreshed.json()["search_primary_ok"] is True
        assert refreshed.json()["unmet_requirements"] == []
        created = _publish_reviewed_draft(client, draft_id)
        assert created.status_code == 201, created.text
        assert created.json()["created_subject_id"] == "python-prep"


def test_creation_gate_exposes_unread_citation_recovery_and_real_read_resolves_it(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(responses=["Grounded in the Python docs."])
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_scoped_draft(client)
        assert final["search_primary_ok"] is True

        def add_active_citation(doc: dict[str, Any]) -> None:
            doc["subject"]["id"] = "python-prep"
            doc["sources"].append(_unread_source_payload())
            doc["topics"] = _python_prep_topic(["WEB-LEGACY-GUIDE"])

        patched = _patch_doc(client, draft_id, add_active_citation)
        before = client.get(f"/api/subject-drafts/{draft_id}").json()
        assert patched["search_primary_ok"] is True
        assert patched["grounding_ready"] is True

        blocked = _publish_reviewed_draft(client, draft_id)
        assert blocked.status_code == 409, blocked.text
        requirements = blocked.json()["unmet_requirements"]
        assert [req["requirement"] for req in requirements] == ["active_citation"]
        citation = requirements[0]
        assert citation["code"] == "UNREAD_CITATION"
        assert citation["source_id"] == "WEB-LEGACY-GUIDE"
        assert citation["origins"] == ["subtopic:python-prep.core.iterators"]
        assert any(
            item["source_id"] == "WEB-PYTHON-DOCS"
            and "iterator protocol" in (item.get("excerpt") or "")
            for item in citation["read_replacements"]
        )
        assert "WEB-LEGACY-GUIDE" in blocked.json()["detail"]
        assert client.get("/api/subjects/python-prep").status_code == 404

        after_block = client.get(f"/api/subject-drafts/{draft_id}").json()
        assert after_block["revision"] == before["revision"]
        assert after_block["draft"] == before["draft"]
        assert after_block["proposals"] == before["proposals"]
        assert after_block["unmet_requirements"] == requirements

        unreviewed = json.loads(json.dumps(after_block["draft"]))
        unreviewed["topics"][0]["subtopics"][0]["source_ids"] = []
        removal = client.patch(
            f"/api/subject-drafts/{draft_id}",
            json={"revision": after_block["revision"], "draft": unreviewed},
        )
        assert removal.status_code == 409, removal.text
        assert removal.json()["error"]["code"] == "CITATION_REMOVAL_REVIEW_REQUIRED"
        assert client.get(f"/api/subject-drafts/{draft_id}").json() == after_block

        # Retrying research actually reads the active legacy citation (first in budget).
        app.state.http_transport = httpx.MockTransport(
            lambda request: (
                httpx.Response(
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
                if request.url.host == "api.tavily.com"
                else httpx.Response(
                    200,
                    headers={"content-type": "text/html; charset=utf-8"},
                    text=(
                        "<html><head><title>Read Guide</title></head><body>"
                        "<p>Python implements lazy iteration with the iterator protocol.</p>"
                        "</body></html>"
                    ),
                )
            )
        )
        refreshed = client.post(f"/api/subject-drafts/{draft_id}/research")
        assert refreshed.status_code == 200, refreshed.text
        state = refreshed.json()
        read_ids = {
            str(item.get("source_id") or item.get("id")) for item in state["read_sources"]
        }
        assert {"WEB-PYTHON-DOCS", "WEB-LEGACY-GUIDE"} <= read_ids
        legacy_src = next(
            src for src in state["draft"]["sources"] if src["id"] == "WEB-LEGACY-GUIDE"
        )
        assert legacy_src["read"] is True
        assert state["search_primary_ok"] is True
        assert state["unmet_requirements"] == []
        created = _publish_reviewed_draft(client, draft_id)
        assert created.status_code == 201, created.text
        subject_sources = {
            src["id"] for src in client.get("/api/subjects/python-prep/sources").json()
        }
        assert {"WEB-PYTHON-DOCS", "WEB-LEGACY-GUIDE"} == subject_sources


def test_legacy_active_citation_explicit_correction_keeps_unread_link_unpublished(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(responses=["Grounded in the Python docs."])
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_scoped_draft(client)
        assert final["search_primary_ok"] is True

        def add_active_citation(doc: dict[str, Any]) -> None:
            doc["subject"]["id"] = "python-prep"
            doc["sources"].append(_unread_source_payload())
            doc["topics"] = _python_prep_topic(["WEB-LEGACY-GUIDE"])

        _patch_doc(client, draft_id, add_active_citation)
        blocked = _publish_reviewed_draft(client, draft_id)
        assert blocked.status_code == 409, blocked.text
        assert blocked.json()["unmet_requirements"][0]["code"] == "UNREAD_CITATION"
        assert client.get("/api/subjects/python-prep").status_code == 404
        page = client.get(f"/api/subject-drafts/{draft_id}").json()

        corrected = json.loads(json.dumps(page["draft"]))
        sub = corrected["topics"][0]["subtopics"][0]
        sub["description"] = "Rewritten content without relying on the legacy link"
        sub["source_ids"] = []
        patched = client.patch(
            f"/api/subject-drafts/{draft_id}",
            json={"revision": page["revision"], "draft": corrected},
        )
        assert patched.status_code == 200, patched.text
        state = patched.json()
        assert state["unmet_requirements"] == []
        assert state["search_primary_ok"] is True
        assert state["grounding_ready"] is True

        created = _publish_reviewed_draft(client, draft_id)
        assert created.status_code == 201, created.text
        assert created.json()["created_subject_id"] == "python-prep"
        subject_sources = client.get("/api/subjects/python-prep/sources").json()
        assert [src["id"] for src in subject_sources] == ["WEB-PYTHON-DOCS"]
        tree = client.get("/api/subjects/python-prep/curriculum").json()
        assert tree["topics"][0]["subtopics"][0]["source_ids"] == []
        assert "Rewritten content" in tree["topics"][0]["subtopics"][0]["description"]

        reloaded = client.get(f"/api/subject-drafts/{draft_id}").json()
        legacy = next(
            src for src in reloaded["draft"]["sources"] if src["id"] == "WEB-LEGACY-GUIDE"
        )
        assert legacy["read"] is False


def test_legacy_unreferenced_unread_link_does_not_block_or_publish_and_keeps_audit_history(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(responses=["Grounded in the Python docs."])
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_scoped_draft(client)
        assert final["search_primary_ok"] is True

        def add_legacy_unread(doc: dict[str, Any]) -> None:
            doc["subject"]["id"] = "python-prep"
            doc["sources"].append(_unread_source_payload("WEB-LEGACY-UNREAD", "Unread Leftover"))
            doc["topics"] = _python_prep_topic(["WEB-PYTHON-DOCS"])

        page = _patch_doc(client, draft_id, add_legacy_unread)
        historical_value = page["draft"]["topics"][0]
        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            with con:
                con.execute(
                    """
                    INSERT INTO subject_draft_proposals (
                        id, draft_id, base_revision, section, field_key, topic_id,
                        value_json, base_value_json, summary, rationale, source_ids_json,
                        status, stale_reason, needs_review, user_value_json,
                        accepted_value_json, created_at, resolved_at
                    ) VALUES (?, ?, ?, 'topic', 'topics.python-prep.core', NULL, ?, '{}',
                        'Historical recommendation', 'Legacy audit', ?, 'superseded',
                        'Superseded before creation.', 0, NULL, ?, ?, ?)
                    """,
                    (
                        "prop-legacy-history",
                        draft_id,
                        page["revision"],
                        json.dumps(historical_value),
                        json.dumps(["WEB-LEGACY-UNREAD"]),
                        json.dumps(historical_value),
                        page["created_at"],
                        page["created_at"],
                    ),
                )

        created = _publish_reviewed_draft(client, draft_id)
        assert created.status_code == 201, created.text
        assert created.json()["created_subject_id"] == "python-prep"
        assert [
            src["id"] for src in client.get("/api/subjects/python-prep/sources").json()
        ] == ["WEB-PYTHON-DOCS"]
        tree = client.get("/api/subjects/python-prep/curriculum").json()
        assert tree["topics"][0]["subtopics"][0]["source_ids"] == ["WEB-PYTHON-DOCS"]

        reloaded = client.get(f"/api/subject-drafts/{draft_id}").json()
        assert reloaded["status"] == "created"
        sources_by_id = {src["id"]: src for src in reloaded["draft"]["sources"]}
        assert sources_by_id["WEB-LEGACY-UNREAD"]["read"] is False
        assert sources_by_id["WEB-PYTHON-DOCS"]["read"] is True
        history = next(
            p for p in reloaded["proposals"] if p["id"] == "prop-legacy-history"
        )
        assert history["status"] == "superseded"
        assert history["source_ids"] == ["WEB-LEGACY-UNREAD"]
        assert history["accepted_value"] == historical_value
        assert history["summary"] == "Historical recommendation"

        retry = client.post(f"/api/subject-drafts/{draft_id}/create")
        assert retry.status_code == 200, retry.text
        assert retry.json()["idempotent"] is True
        assert [
            src["id"] for src in client.get("/api/subjects/python-prep/sources").json()
        ] == ["WEB-PYTHON-DOCS"]


def test_legacy_active_accepted_citation_blocks_creation_until_real_read_keeps_audit(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(responses=["Grounded in the Python docs."])
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_scoped_draft(client)
        assert final["search_primary_ok"] is True

        def add_legacy_sources(doc: dict[str, Any]) -> None:
            doc["subject"]["id"] = "python-prep"
            doc["sources"].append(_unread_source_payload())
            doc["topics"] = _python_prep_topic(["WEB-PYTHON-DOCS"])

        page = _patch_doc(client, draft_id, add_legacy_sources)
        legacy_goal = page["draft"]["subject"]["goal"]
        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            with con:
                con.execute(
                    """
                    INSERT INTO subject_draft_proposals (
                        id, draft_id, base_revision, section, field_key, topic_id,
                        value_json, base_value_json, summary, rationale, source_ids_json,
                        status, needs_review, user_value_json, accepted_value_json,
                        created_at, resolved_at
                    ) VALUES (?, ?, ?, 'goal', 'subject.goal', NULL, ?, '{}',
                        'Legacy accepted recommendation', '', ?, 'accepted', 0, NULL, ?, ?, ?)
                    """,
                    (
                        "prop-legacy-active",
                        draft_id,
                        page["revision"],
                        json.dumps(legacy_goal),
                        json.dumps(["WEB-LEGACY-GUIDE"]),
                        json.dumps(legacy_goal),
                        page["created_at"],
                        page["created_at"],
                    ),
                )

        blocked = _publish_reviewed_draft(client, draft_id)
        assert blocked.status_code == 409, blocked.text
        requirements = blocked.json()["unmet_requirements"]
        assert [req["requirement"] for req in requirements] == ["active_citation"]
        assert requirements[0]["code"] == "UNREAD_CITATION"
        assert requirements[0]["source_id"] == "WEB-LEGACY-GUIDE"
        assert requirements[0]["origins"] == ["proposal:prop-legacy-active"]
        assert "WEB-PYTHON-DOCS" in {
            item["source_id"] for item in requirements[0]["read_replacements"]
        }
        assert client.get("/api/subjects/python-prep").status_code == 404
        after_block = client.get(f"/api/subject-drafts/{draft_id}").json()
        legacy_row = next(
            p for p in after_block["proposals"] if p["id"] == "prop-legacy-active"
        )
        assert legacy_row["status"] == "accepted"
        assert legacy_row["source_ids"] == ["WEB-LEGACY-GUIDE"]
        assert after_block["unmet_requirements"] == requirements

        app.state.http_transport = httpx.MockTransport(
            lambda request: (
                httpx.Response(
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
                if request.url.host == "api.tavily.com"
                else httpx.Response(
                    200,
                    headers={"content-type": "text/html; charset=utf-8"},
                    text=(
                        "<html><head><title>Read Guide</title></head><body>"
                        f"<p>Python read material from {request.url.host}.</p></body></html>"
                    ),
                )
            )
        )
        refreshed = client.post(f"/api/subject-drafts/{draft_id}/research")
        assert refreshed.status_code == 200, refreshed.text
        state = refreshed.json()
        assert state["unmet_requirements"] == []
        assert state["search_primary_ok"] is True
        read_ids = {
            str(item.get("source_id") or item.get("id")) for item in state["read_sources"]
        }
        assert {"WEB-PYTHON-DOCS", "WEB-LEGACY-GUIDE"} <= read_ids
        created = _publish_reviewed_draft(client, draft_id)
        assert created.status_code == 201, created.text
        reloaded = client.get(f"/api/subject-drafts/{draft_id}").json()
        preserved = next(
            p for p in reloaded["proposals"] if p["id"] == "prop-legacy-active"
        )
        assert preserved["status"] == "accepted"
        assert preserved["source_ids"] == ["WEB-LEGACY-GUIDE"]
        assert preserved["accepted_value"] == legacy_goal
        assert {
            src["id"] for src in client.get("/api/subjects/python-prep/sources").json()
        } == {"WEB-PYTHON-DOCS", "WEB-LEGACY-GUIDE"}


def test_create_subject_import_failure_rolls_back_atomically_and_retry_succeeds(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(responses=["Grounded in the Python docs."])
    app = _app_with_model(model)
    with TestClient(app, raise_server_exceptions=False) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_scoped_draft(client)
        assert final["search_primary_ok"] is True

        def add_topic(doc: dict[str, Any]) -> None:
            doc["subject"]["id"] = "python-prep"
            doc["topics"] = _python_prep_topic(["WEB-PYTHON-DOCS"])

        _patch_doc(client, draft_id, add_topic)
        before = client.get(f"/api/subject-drafts/{draft_id}").json()
        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            with con:
                con.execute(
                    """
                    CREATE TRIGGER fail_progress_insert
                    BEFORE INSERT ON progress_subtopics
                    BEGIN
                        SELECT RAISE(ABORT, 'progress insert exploded');
                    END
                    """
                )

        failed = _publish_reviewed_draft(client, draft_id)
        assert failed.status_code == 400, failed.text
        assert failed.json()["error"]["code"] == "SUBJECT_IMPORT_ERROR"
        assert client.get("/api/subjects/python-prep").status_code == 404
        after_failure = client.get(f"/api/subject-drafts/{draft_id}").json()
        assert after_failure["status"] == "draft"
        assert after_failure["revision"] == before["revision"]
        assert after_failure["draft"] == before["draft"]
        assert client.get("/api/subjects/python-prep/sources").status_code == 404
        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            assert con.execute("SELECT COUNT(*) FROM subjects").fetchone()[0] == 0
            assert con.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == 0
            assert con.execute("SELECT COUNT(*) FROM topics").fetchone()[0] == 0
            with con:
                con.execute("DROP TRIGGER fail_progress_insert")

        created = _publish_reviewed_draft(client, draft_id)
        assert created.status_code == 201, created.text
        assert created.json()["created_subject_id"] == "python-prep"
        assert [
            src["id"] for src in client.get("/api/subjects/python-prep/sources").json()
        ] == ["WEB-PYTHON-DOCS"]
        tree = client.get("/api/subjects/python-prep/curriculum").json()
        assert tree["topics"][0]["subtopics"][0]["id"] == "python-prep.core.iterators"
        retry = client.post(f"/api/subject-drafts/{draft_id}/create")
        assert retry.status_code == 200, retry.text
        assert retry.json()["idempotent"] is True


def test_late_older_async_research_preserves_current_scope_keyed_proof_and_signature(
    temp_db_paths: dict[str, Path],
) -> None:
    from app.features.subject_authoring.drafts import apply_research_result, scope_signature

    model = SequenceBuilderModel(responses=["Grounded in the Python docs."])
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_scoped_draft(client)
        assert final["search_primary_ok"] is True
        assert final["grounding_ready"] is True
        before = client.get(f"/api/subject-drafts/{draft_id}").json()
        current_sig = before["research"]["scope_signature"]
        current_query = before["research"]["query"]
        assert scope_signature(before["draft"]) == current_sig

        older_doc = json.loads(json.dumps(before["draft"]))
        older_doc["subject"]["title"] = "Cooking Basics"
        older_doc["subject"]["description"] = "Baking at home"
        older_doc["subject"]["goal"]["purpose"] = "Bake bread"
        stale_result = {
            "query": "older scope research",
            "scope_signature": scope_signature(older_doc),
            "search_sources": [
                {
                    "id": "WEB-COOKING",
                    "title": "Cooking Guide",
                    "url": "https://cooking.example.test/",
                    "authority_type": "reference",
                    "evidence_quality": "reference",
                    "status": "draft",
                    "read": True,
                }
            ],
            "read_sources": [
                {
                    "id": "WEB-COOKING",
                    "source_id": "WEB-COOKING",
                    "title": "Cooking Guide",
                    "url": "https://cooking.example.test/",
                    "kind": "web_page",
                    "excerpt": "Bake croissants at 200C for 20 minutes.",
                }
            ],
            "search_errors": [{"code": "missing_key", "provider": "tavily"}],
            "search_primary_ok": False,
            "grounding_ready": False,
        }
        apply_research_result(
            temp_db_paths["workbench_db"], draft_id, stale_result
        )

        after = client.get(f"/api/subject-drafts/{draft_id}").json()
        assert after["research"]["scope_signature"] == current_sig
        assert after["research"]["query"] == current_query
        assert after["search_primary_ok"] is True
        assert after["grounding_ready"] is True
        read_ids = {
            str(item.get("source_id") or item.get("id"))
            for item in after["read_sources"]
        }
        assert read_ids == {"WEB-PYTHON-DOCS"}
        assert "WEB-COOKING" not in {
            src["id"] for src in after["draft"]["sources"]
        }
        assert [
            req["requirement"] for req in after["unmet_requirements"]
        ] == []

        _patch_doc(
            client,
            draft_id,
            lambda doc: doc["subject"].__setitem__("id", "python-prep"),
        )
        created = _publish_reviewed_draft(client, draft_id)
        assert created.status_code == 201, created.text


def test_scope_change_carrying_relevant_read_reports_only_keyed_requirement(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(responses=["Grounded in the Python docs."])
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_scoped_draft(client)
        assert final["read_sources"]

        def mutate(doc: dict[str, Any]) -> None:
            doc["subject"]["title"] = "Python Async"
            doc["subject"]["description"] = "Async Python services"
            doc["subject"]["goal"]["purpose"] = "Build async Python APIs"

        patched = _patch_doc(client, draft_id, mutate)
        assert patched["search_primary_ok"] is False
        assert patched["grounding_ready"] is False
        assert [r["source_id"] for r in patched["read_sources"]] == ["WEB-PYTHON-DOCS"]
        assert [
            req["requirement"] for req in patched["unmet_requirements"]
        ] == ["keyed_search"]
        assert "stale_scope" in patched["unmet_requirements"][0]["reasons"]


def test_subject_words_remain_relevant_and_depth_only_change_keeps_reads(
    temp_db_paths: dict[str, Path],
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.tavily.com":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "title": "Backend Interview Handbook",
                            "url": "https://backend.example.test/guide",
                            "content": "Backend interview preparation.",
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=(
                "<html><head><title>Backend Interview Handbook</title></head><body>"
                "<p>Backend interview preparation and core backend questions.</p>"
                "</body></html>"
            ),
        )

    model = SequenceBuilderModel(responses=["Grounded in the backend handbook."])
    app = _app_with_model(model, httpx.MockTransport(handler))
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_scoped_draft(
            client,
            title="Backend Interview Prep",
            description="Backend interview preparation",
            purpose="Backend interviews",
        )
        assert final["grounding_ready"] is True
        assert [src["id"] for src in final["draft"]["sources"]] == [
            "WEB-BACKEND-INTERVIEW-HANDBOOK"
        ]

        def depth_only(doc: dict[str, Any]) -> None:
            doc["subject"]["goal"]["target_depth"] = "practical"

        patched = _patch_doc(client, draft_id, depth_only)
        assert [r["source_id"] for r in patched["read_sources"]] == [
            "WEB-BACKEND-INTERVIEW-HANDBOOK"
        ]
        assert [
            req["requirement"] for req in patched["unmet_requirements"]
        ] == ["keyed_search"]

        def unrelated_scope(doc: dict[str, Any]) -> None:
            doc["subject"]["title"] = "French Cooking"
            doc["subject"]["description"] = "Bake pastries at home"
            doc["subject"]["goal"]["purpose"] = "Cook dinner"

        patched = _patch_doc(client, draft_id, unrelated_scope)
        assert patched["read_sources"] == []
        assert all(
            not src.get("read")
            for src in patched["draft"]["sources"]
            if src.get("id") == "WEB-BACKEND-INTERVIEW-HANDBOOK"
        )
        assert "read_source" in {
            req["requirement"] for req in patched["unmet_requirements"]
        }


def test_url_and_local_path_mutation_does_not_inherit_read_or_publish_unread_url(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(responses=["Grounded in the Python docs."])
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_scoped_draft(client)
        original_read = final["read_sources"][0]
        page = client.get(f"/api/subject-drafts/{draft_id}").json()
        doc = json.loads(json.dumps(page["draft"]))
        doc["subject"]["id"] = "python-prep"
        src = next(s for s in doc["sources"] if s["id"] == "WEB-PYTHON-DOCS")
        src["url"] = "https://unread.example.test/never-read"
        doc["topics"] = _python_prep_topic(["WEB-PYTHON-DOCS"])
        patched = client.patch(
            f"/api/subject-drafts/{draft_id}",
            json={"revision": page["revision"], "draft": doc},
        )
        assert patched.status_code == 200, patched.text
        state = patched.json()
        mutated = next(
            s for s in state["draft"]["sources"] if s["id"] == "WEB-PYTHON-DOCS"
        )
        assert mutated["read"] is False
        preserved = next(
            r for r in state["read_sources"]
            if r.get("source_id") == "WEB-PYTHON-DOCS"
        )
        assert preserved["url"] == original_read["url"]
        assert preserved["excerpt"] == original_read["excerpt"]
        assert {"read_source", "active_citation"} <= {
            req["requirement"] for req in state["unmet_requirements"]
        }
        blocked = _publish_reviewed_draft(client, draft_id)
        assert blocked.status_code == 409, blocked.text
        assert client.get("/api/subjects/python-prep").status_code == 404

        # Restoring the original URL can reuse the retained historical read
        # provenance after explicit draft reread/revalidation.
        current = client.get(f"/api/subject-drafts/{draft_id}").json()
        restored_doc = json.loads(json.dumps(current["draft"]))
        next(
            s for s in restored_doc["sources"] if s["id"] == "WEB-PYTHON-DOCS"
        )["url"] = original_read["url"]
        restored = client.patch(
            f"/api/subject-drafts/{draft_id}",
            json={"revision": current["revision"], "draft": restored_doc},
        )
        assert restored.status_code == 200, restored.text
        restored_state = restored.json()
        assert next(
            s for s in restored_state["draft"]["sources"]
            if s["id"] == "WEB-PYTHON-DOCS"
        )["read"] is True
        assert restored_state["unmet_requirements"] == []


def test_specific_replacement_must_be_relevant_read_source_supporting_cited_content(
    temp_db_paths: dict[str, Path],
) -> None:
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
                        },
                        {
                            "title": "Python Overview",
                            "url": "https://overview.example.test/guide",
                            "content": "Python language overview.",
                        },
                    ]
                },
            )
        if request.url.host == "docs.python.org":
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text=(
                    "<html><head><title>Python Docs</title></head><body>"
                    "<p>Python implements iteration with the iterator protocol.</p>"
                    "</body></html>"
                ),
            )
        if request.url.host == "overview.example.test":
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text=(
                    "<html><head><title>Python Overview</title></head><body>"
                    "<p>Python language overview for backend interviews.</p>"
                    "</body></html>"
                ),
            )
        return httpx.Response(403, text="denied")

    model = SequenceBuilderModel(
        responses=[
            "Grounded in the Python docs.",
            _topic_proposal_for_source("WEB-UNREAD-GUIDE"),
        ]
    )
    app = _app_with_model(model, httpx.MockTransport(handler))
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_scoped_draft(client)
        assert {
            str(item.get("source_id") or item.get("id"))
            for item in final["read_sources"]
        } == {"WEB-PYTHON-DOCS", "WEB-PYTHON-OVERVIEW"}
        patched = _patch_doc(
            client,
            draft_id,
            lambda doc: (
                doc["subject"].__setitem__("id", "python-prep"),
                doc["sources"].append(
                    _unread_source_payload("WEB-UNREAD-GUIDE", "Unread Guide")
                ),
            ),
        )
        assert patched["search_primary_ok"] is True

        proposal = _legacy_pending_proposal(
            client, temp_db_paths["workbench_db"], draft_id,
            _topic_proposal_for_source("WEB-UNREAD-GUIDE"),
        )["pending_proposals"][0]
        blocked = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{proposal['id']}/accept"
        )
        assert blocked.status_code == 409, blocked.text
        error = next(
            err for err in blocked.json()["validation_errors"]
            if err.get("code") == "UNREAD_CITATION"
        )
        assert [item["source_id"] for item in error["read_replacements"]] == [
            "WEB-PYTHON-DOCS"
        ]

        edited = json.loads(json.dumps(proposal["value"]))
        edited["subtopics"][0]["source_ids"] = ["WEB-PYTHON-OVERVIEW"]
        wrong = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{proposal['id']}/accept",
            json={"value": edited},
        )
        assert wrong.status_code == 409, wrong.text
        assert any(
            err.get("code") == "UNREVIEWED_CITATION_REMOVAL"
            for err in wrong.json().get("validation_errors", [])
        )
        after_wrong = client.get(f"/api/subject-drafts/{draft_id}").json()
        assert next(
            p for p in after_wrong["proposals"] if p["id"] == proposal["id"]
        )["status"] == "pending"

        edited["subtopics"][0]["source_ids"] = ["WEB-PYTHON-DOCS"]
        accepted = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{proposal['id']}/accept",
            json={"value": edited},
        )
        assert accepted.status_code == 200, accepted.text
        accepted_state = accepted.json()
        row = next(
            p for p in accepted_state["proposals"] if p["id"] == proposal["id"]
        )
        assert row["source_ids"] == ["WEB-UNREAD-GUIDE"]
        assert row["effective_source_ids"] == ["WEB-PYTHON-DOCS"]
        assert accepted_state["draft"]["topics"][0]["subtopics"][0]["source_ids"] == [
            "WEB-PYTHON-DOCS"
        ]


def test_top_level_explicit_replacement_and_removal_use_effective_ids_with_audit(
    temp_db_paths: dict[str, Path],
) -> None:
    goal_with_unread = json.dumps(
        {
            "message": "Updated goal grounded in unread guide.",
            "proposal": {
                "section": "goal",
                "summary": "Set an updated purpose.",
                "source_ids": ["WEB-UNREAD-GUIDE"],
                "value": {
                    "purpose": "Backend interviews",
                    "urgency": "high",
                    "target_depth": "deep",
                    "target_date": None,
                    "coaching_profile": "direct drills",
                },
            },
        }
    )
    model = SequenceBuilderModel(responses=["Grounded in the Python docs.", goal_with_unread])
    app = _app_with_model(model, _blocked_unread_transport())
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_scoped_draft(client)
        patched = _patch_doc(
            client,
            draft_id,
            lambda doc: (
                doc["subject"].__setitem__("id", "python-prep"),
                doc["sources"].append(
                    _unread_source_payload("WEB-UNREAD-GUIDE", "Unread Guide")
                ),
            ),
        )
        assert patched["search_primary_ok"] is True
        proposal = _legacy_pending_proposal(
            client, temp_db_paths["workbench_db"], draft_id, goal_with_unread,
        )["pending_proposals"][0]

        blocked = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{proposal['id']}/accept"
        )
        assert blocked.status_code == 409, blocked.text
        replacement = blocked.json()["validation_errors"][0]
        assert replacement["code"] == "UNREAD_CITATION"
        assert replacement["read_replacements"][0]["source_id"] == "WEB-PYTHON-DOCS"

        reviewed = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{proposal['id']}/accept",
            json={"source_ids": ["WEB-PYTHON-DOCS"]},
        )
        assert reviewed.status_code == 200, reviewed.text
        state = reviewed.json()
        row = next(p for p in state["proposals"] if p["id"] == proposal["id"])
        assert row["status"] == "accepted"
        assert row["source_ids"] == ["WEB-UNREAD-GUIDE"]
        assert row["reviewed_source_ids"] == ["WEB-PYTHON-DOCS"]
        assert row["effective_source_ids"] == ["WEB-PYTHON-DOCS"]
        assert row["accepted_value"] == proposal["value"]
        assert state["search_primary_ok"] is True

        reloaded = client.get(f"/api/subject-drafts/{draft_id}").json()
        assert next(
            p for p in reloaded["proposals"] if p["id"] == proposal["id"]
        )["source_ids"] == ["WEB-UNREAD-GUIDE"]
        _finish_decision(client, model, state)
        created = client.post(f"/api/subject-drafts/{draft_id}/create", json={"revision": state["revision"]})
        assert created.status_code == 201, created.text
        handoff = created.json()["handoff"]
        goal_rec = next(
            rec for rec in handoff["accepted_recommendations"]
            if rec["section"] == "goal"
        )
        assert goal_rec["source_ids"] == ["WEB-PYTHON-DOCS"]
        assert [item["id"] for item in goal_rec["source_provenance"]] == [
            "WEB-PYTHON-DOCS"
        ]


def test_unreviewed_pending_top_level_removal_is_rejected_but_changed_content_can_remove(
    temp_db_paths: dict[str, Path],
) -> None:
    goal_with_unread = json.dumps(
        {
            "message": "Updated goal grounded in unread guide.",
            "proposal": {
                "section": "goal",
                "summary": "Set an updated purpose.",
                "source_ids": ["WEB-UNREAD-GUIDE"],
                "value": {
                    "purpose": "Backend interviews",
                    "urgency": "high",
                    "target_depth": "deep",
                    "target_date": None,
                    "coaching_profile": "direct drills",
                },
            },
        }
    )
    model = SequenceBuilderModel(
        responses=["Grounded in the Python docs.", goal_with_unread, goal_with_unread]
    )
    app = _app_with_model(model, _blocked_unread_transport())
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_scoped_draft(client)
        _patch_doc(
            client,
            draft_id,
            lambda doc: (
                doc["subject"].__setitem__("id", "python-prep"),
                doc["sources"].append(
                    _unread_source_payload("WEB-UNREAD-GUIDE", "Unread Guide")
                ),
            ),
        )
        first = _legacy_pending_proposal(
            client, temp_db_paths["workbench_db"], draft_id, goal_with_unread,
        )["pending_proposals"][0]
        unreviewed = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{first['id']}/accept",
            json={"source_ids": []},
        )
        assert unreviewed.status_code == 409, unreviewed.text
        assert any(
            err.get("code") == "UNREVIEWED_CITATION_REMOVAL"
            for err in unreviewed.json().get("validation_errors", [])
        )
        declined = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{first['id']}/decline"
        )
        assert declined.status_code == 200, declined.text
        _finish_decision(client, model, declined.json())

        second = _legacy_pending_proposal(
            client, temp_db_paths["workbench_db"], draft_id, goal_with_unread, "prop-legacy-second",
        )["pending_proposals"][0]
        rewritten = dict(second["value"])
        rewritten["coaching_profile"] = "completely rewritten coaching approach"
        accepted = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{second['id']}/accept",
            json={"value": rewritten, "source_ids": []},
        )
        assert accepted.status_code == 200, accepted.text
        state = accepted.json()
        row = next(p for p in state["proposals"] if p["id"] == second["id"])
        assert row["source_ids"] == ["WEB-UNREAD-GUIDE"]
        assert row["effective_source_ids"] == []
        assert state["draft"]["subject"]["goal"]["coaching_profile"] == (
            "completely rewritten coaching approach"
        )
        assert state["search_primary_ok"] is True
        assert state["unmet_requirements"] == []


def test_nested_pending_original_citation_requires_replacement_for_material_content(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(
        responses=[
            "Grounded in the Python docs.",
            _topic_proposal_for_source("WEB-UNREAD-GUIDE", description="Old content"),
            _topic_proposal_for_source("WEB-UNREAD-GUIDE", description="Old content"),
        ]
    )
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_scoped_draft(client)
        _patch_doc(
            client,
            draft_id,
            lambda doc: (
                doc["subject"].__setitem__("id", "python-prep"),
                doc["sources"].append(
                    _unread_source_payload("WEB-UNREAD-GUIDE", "Unread Guide")
                ),
            ),
        )
        first = _legacy_pending_proposal(
            client, temp_db_paths["workbench_db"], draft_id,
            _topic_proposal_for_source("WEB-UNREAD-GUIDE"),
        )["pending_proposals"][0]
        unchanged = json.loads(json.dumps(first["value"]))
        unchanged["subtopics"][0]["source_ids"] = []
        blocked = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{first['id']}/accept",
            json={"value": unchanged},
        )
        assert blocked.status_code == 409, blocked.text
        assert any(
            err.get("code") == "UNREVIEWED_CITATION_REMOVAL"
            for err in blocked.json().get("validation_errors", [])
        )
        assert next(
            p for p in client.get(f"/api/subject-drafts/{draft_id}").json()["proposals"]
            if p["id"] == first["id"]
        )["status"] == "pending"
        declined = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{first['id']}/decline"
        )
        assert declined.status_code == 200, declined.text
        _finish_decision(client, model, declined.json())

        second = _legacy_pending_proposal(
            client, temp_db_paths["workbench_db"], draft_id,
            _topic_proposal_for_source("WEB-UNREAD-GUIDE"), "prop-legacy-second",
        )["pending_proposals"][0]
        edited = json.loads(json.dumps(second["value"]))
        edited["subtopics"][0]["description"] = "Rewritten explanation of the iterator protocol"
        edited["subtopics"][0]["source_ids"] = []
        unsupported = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{second['id']}/accept",
            json={"value": edited},
        )
        assert unsupported.status_code == 409, unsupported.text
        assert "BUILDER_EVIDENCE_REQUIRED" in unsupported.text

        edited["subtopics"][0]["source_ids"] = ["WEB-PYTHON-DOCS"]
        accepted = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{second['id']}/accept",
            json={"value": edited},
        )
        assert accepted.status_code == 200, accepted.text
        state = accepted.json()
        row = next(p for p in state["proposals"] if p["id"] == second["id"])
        assert row["source_ids"] == ["WEB-UNREAD-GUIDE"]
        assert row["effective_source_ids"] == ["WEB-PYTHON-DOCS"]
        assert state["draft"]["topics"][0]["subtopics"][0]["source_ids"] == ["WEB-PYTHON-DOCS"]
        assert state["draft"]["topics"][0]["subtopics"][0]["description"].startswith(
            "Rewritten explanation"
        )


def test_acceptance_preflight_skips_reads_for_stale_or_invalid_requests_and_rechecks_after_fetch(
    temp_db_paths: dict[str, Path],
) -> None:
    fetched: list[str] = []
    mutate_during_fetch = {"enabled": False}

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
        if request.url.host == "docs.python.org":
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text=(
                    "<html><head><title>Python Docs</title></head><body>"
                    "<p>Python implements iteration with the iterator protocol.</p>"
                    "</body></html>"
                ),
            )
        if request.url.host in {"unread.example.test", "web-unread-guide.example.test"}:
            fetched.append(str(request.url))
            if mutate_during_fetch["enabled"]:
                with closing(connect_db(temp_db_paths["workbench_db"])) as con:
                    with con:
                        row = con.execute(
                            "SELECT revision, draft_json FROM subject_drafts WHERE id = ?",
                            (draft_id,),
                        ).fetchone()
                        doc = json.loads(row["draft_json"])
                        doc["subject"]["title"] = "Concurrent Scope Edit"
                        con.execute(
                            "UPDATE subject_drafts SET revision = ?, draft_json = ? WHERE id = ?",
                            (int(row["revision"]) + 1, json.dumps(doc), draft_id),
                        )
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text=(
                    "<html><head><title>Unread Guide</title></head><body>"
                    "<p>Python iterator state guide.</p>"
                    "</body></html>"
                ),
            )
        return httpx.Response(503, text="unavailable")

    goal_with_unread = json.dumps(
        {
            "message": "Goal grounded in unread guide.",
            "proposal": {
                "section": "goal",
                "summary": "Set an updated purpose.",
                "source_ids": ["WEB-UNREAD-GUIDE"],
                "value": {
                    "purpose": "Backend interviews",
                    "urgency": "high",
                    "target_depth": "deep",
                    "target_date": None,
                    "coaching_profile": "direct drills",
                },
            },
        }
    )
    model = SequenceBuilderModel(responses=["Grounded in the Python docs.", goal_with_unread])
    app = _app_with_model(model, httpx.MockTransport(handler))
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_scoped_draft(client)
        _patch_doc(
            client,
            draft_id,
            lambda doc: (
                doc["subject"].__setitem__("id", "python-prep"),
                doc["sources"].append(
                    _unread_source_payload("WEB-UNREAD-GUIDE", "Unread Guide")
                ),
            ),
        )
        proposal = _legacy_pending_proposal(
            client, temp_db_paths["workbench_db"], draft_id, goal_with_unread,
        )["pending_proposals"][0]
        state_before = client.get(f"/api/subject-drafts/{draft_id}").json()

        wrong_revision = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{proposal['id']}/accept",
            json={"revision": state_before["revision"] - 1},
        )
        assert wrong_revision.status_code == 409, wrong_revision.text
        assert wrong_revision.json()["error"]["code"] == "DRAFT_REVISION_CONFLICT"
        assert fetched == []

        invalid_source = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{proposal['id']}/accept",
            json={"source_ids": ["MISSING-SOURCE"]},
        )
        assert invalid_source.status_code == 409, invalid_source.text
        assert fetched == []

        mutate_during_fetch["enabled"] = True
        raced = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{proposal['id']}/accept",
            json={"revision": state_before["revision"]},
        )
        assert raced.status_code == 409, raced.text
        assert raced.json()["error"]["code"] == "DRAFT_REVISION_CONFLICT"
        assert fetched == ["https://web-unread-guide.example.test/guide"]
        after_race = client.get(f"/api/subject-drafts/{draft_id}").json()
        assert next(
            p for p in after_race["proposals"] if p["id"] == proposal["id"]
        )["status"] == "pending"
        assert {
            str(item.get("source_id") or item.get("id"))
            for item in after_race["read_sources"]
        } == {"WEB-PYTHON-DOCS"}


def test_irrelevant_local_document_is_not_a_read_source_for_current_scope(
    temp_db_paths: dict[str, Path],
) -> None:
    notes_dir = temp_db_paths["tmp_path"] / "core-python"
    notes_dir.mkdir()
    doc_path = notes_dir / "cooking.md"
    doc_path.write_text(
        "# Cooking Basics\n\nBake bread at 200C for 20 minutes until golden.\n",
        encoding="utf-8",
    )
    model = SequenceBuilderModel(responses=["Reviewed my local notes."])
    app = _app_with_model(model)
    app.state.allowed_doc_roots = (temp_db_paths["tmp_path"],)
    with TestClient(app) as client:
        _seed_provider(client)
        draft_id, final, _ = _start_scoped_draft(
            client, use_web_search=False, local_paths=[str(doc_path)]
        )
        assert final["read_sources"] == []
        assert all(not src.get("read") for src in final["draft"]["sources"])
        assert all(src.get("id") != "local-cooking" for src in final["draft"]["sources"])
        requirements = final["unmet_requirements"]
        assert "read_source" in {req["requirement"] for req in requirements}
        assert "keyed_search" in {req["requirement"] for req in requirements}
        assert final["grounding_ready"] is False
        _patch_doc(
            client,
            draft_id,
            lambda doc: doc["subject"].__setitem__("id", "python-prep"),
        )
        blocked = _publish_reviewed_draft(client, draft_id)
        assert blocked.status_code == 409, blocked.text
        assert "read source" in blocked.json()["detail"].lower()
        assert client.get("/api/subjects/python-prep").status_code == 404


def test_local_path_mutation_same_source_id_does_not_inherit_local_read(
    temp_db_paths: dict[str, Path],
) -> None:
    doc_path = temp_db_paths["tmp_path"] / "iterators.md"
    doc_path.write_text(
        "# Python Iterators\n\nPython implements iteration with the iterator protocol.\n",
        encoding="utf-8",
    )
    other_path = temp_db_paths["tmp_path"] / "never-read.md"
    model = SequenceBuilderModel(responses=["Reviewed my local notes."])
    app = _app_with_model(model)
    app.state.allowed_doc_roots = (temp_db_paths["tmp_path"],)
    with TestClient(app) as client:
        _seed_provider(client)
        draft_id, final, _ = _start_scoped_draft(
            client, use_web_search=False, local_paths=[str(doc_path)]
        )
        assert any(item.get("kind") == "local_document" for item in final["read_sources"])
        page = client.get(f"/api/subject-drafts/{draft_id}").json()
        doc = json.loads(json.dumps(page["draft"]))
        src = next(s for s in doc["sources"] if s["id"] == "local-iterators")
        original_path = src["local_path"]
        src["local_path"] = str(other_path)
        mutated = client.patch(
            f"/api/subject-drafts/{draft_id}",
            json={"revision": page["revision"], "draft": doc},
        )
        assert mutated.status_code == 200, mutated.text
        state = mutated.json()
        mutated_src = next(
            s for s in state["draft"]["sources"] if s["id"] == "local-iterators"
        )
        assert mutated_src["read"] is False
        assert mutated_src["local_path"] == str(other_path)
        preserved = next(
            item for item in state["read_sources"] if item.get("source_id") == "local-iterators"
        )
        assert preserved["local_path"] == original_path
        assert "iterator protocol" in preserved["excerpt"]
        assert "read_source" in {
            req["requirement"] for req in state["unmet_requirements"]
        }

        current = client.get(f"/api/subject-drafts/{draft_id}").json()
        restored_doc = json.loads(json.dumps(current["draft"]))
        next(
            s for s in restored_doc["sources"] if s["id"] == "local-iterators"
        )["local_path"] = original_path
        restored = client.patch(
            f"/api/subject-drafts/{draft_id}",
            json={"revision": current["revision"], "draft": restored_doc},
        )
        assert restored.status_code == 200, restored.text
        restored_state = restored.json()
        assert next(
            s for s in restored_state["draft"]["sources"] if s["id"] == "local-iterators"
        )["read"] is True
        assert "read_source" not in {
            req["requirement"] for req in restored_state["unmet_requirements"]
        }


def test_draft_source_id_rename_preserves_curriculum_references_read_provenance_and_proposal(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(
        responses=[_topic_proposal_for_source("WEB-PYTHON-DOCS")]
    )
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_scoped_draft(client, subject_id="python-prep")
        assert final["proposal"]["section"] == "topic"
        assert final["proposal"]["status"] == "pending"
        assert final["proposal"]["source_ids"] == ["WEB-PYTHON-DOCS"]
        assert [src["id"] for src in final["draft"]["sources"]] == ["WEB-PYTHON-DOCS"]
        assert final["draft"]["sources"][0]["read"] is True
        original_read = next(
            item
            for item in final["read_sources"]
            if item.get("source_id") == "WEB-PYTHON-DOCS"
        )

        page = client.get(f"/api/subject-drafts/{draft_id}").json()
        historical_value = {
            "id": "python-prep.legacy",
            "title": "Legacy",
            "description": "",
            "order_index": 1,
            "subtopics": [
                {
                    "id": "python-prep.legacy.history",
                    "title": "History",
                    "description": "Declined audit record",
                    "order_index": 0,
                    "tier": "core",
                    "outcomes": {"o1": "Keep history unchanged"},
                    "prerequisites": [],
                    "source_ids": ["WEB-PYTHON-DOCS"],
                }
            ],
        }
        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            with con:
                con.execute(
                    """
                    INSERT INTO subject_draft_proposals (
                        id, draft_id, base_revision, section, field_key, topic_id,
                        value_json, base_value_json, summary, rationale, source_ids_json,
                        status, needs_review, user_value_json, accepted_value_json,
                        created_at, resolved_at
                    ) VALUES (
                        ?, ?, ?, 'topic', 'topics.python-prep.legacy', NULL,
                        ?, '{}', 'Declined historical recommendation', '',
                        '["WEB-PYTHON-DOCS"]', 'declined', 0, NULL, ?, ?, ?
                    )
                    """,
                    (
                        "prop-declined-history",
                        draft_id,
                        page["revision"],
                        json.dumps(historical_value),
                        json.dumps(historical_value),
                        page["created_at"],
                        page["created_at"],
                    ),
                )
        doc = json.loads(json.dumps(page["draft"]))
        doc["sources"][0]["id"] = "WEB-PYTHON-DOCS-RENAMED"
        doc["sources"][0].pop("read", None)
        patched = client.patch(
            f"/api/subject-drafts/{draft_id}",
            json={"revision": page["revision"], "draft": doc},
        )
        assert patched.status_code == 200, patched.text
        state = patched.json()
        assert state["revision"] == page["revision"] + 1
        assert [src["id"] for src in state["draft"]["sources"]] == [
            "WEB-PYTHON-DOCS-RENAMED"
        ]
        assert state["draft"]["sources"][0]["read"] is True
        read_ids = [
            str(item.get("source_id") or item.get("id")) for item in state["read_sources"]
        ]
        assert read_ids == ["WEB-PYTHON-DOCS-RENAMED"]
        assert state["read_sources"][0]["excerpt"] == original_read["excerpt"]
        assert state["research"]["read_sources"][0]["source_id"] == "WEB-PYTHON-DOCS-RENAMED"
        search_ids = [
            str(item.get("source_id") or item.get("id"))
            for item in state["research"].get("search_sources") or []
        ]
        assert "WEB-PYTHON-DOCS-RENAMED" in search_ids
        assert "WEB-PYTHON-DOCS" not in search_ids
        assert state["grounding_ready"] is True
        assert state["search_primary_ok"] is True
        proposal = next(item for item in state["proposals"] if item["section"] == "topic")
        assert proposal["status"] == "pending"
        assert proposal["source_ids"] == ["WEB-PYTHON-DOCS-RENAMED"]
        assert proposal["effective_source_ids"] == ["WEB-PYTHON-DOCS-RENAMED"]
        assert proposal["value"]["subtopics"][0]["source_ids"] == [
            "WEB-PYTHON-DOCS-RENAMED"
        ]
        historical = next(
            item for item in state["proposals"] if item["id"] == "prop-declined-history"
        )
        assert historical["status"] == "declined"
        assert historical["source_ids"] == ["WEB-PYTHON-DOCS"]
        assert historical["value"] == historical_value
        assert historical["accepted_value"] == historical_value

        reloaded = client.get(f"/api/subject-drafts/{draft_id}").json()
        assert reloaded["draft"] == state["draft"]
        assert reloaded["read_sources"] == state["read_sources"]
        assert reloaded["research"]["search_sources"] == state["research"]["search_sources"]

        stale = client.post(f"/api/subject-drafts/{draft_id}/proposals/{proposal['id']}/accept")
        assert stale.status_code == 409
        assert stale.json()["error"]["code"] == "PROPOSAL_REVISION_CONFLICT"
        accepted = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{proposal['id']}/accept",
            json={"proposal_revision": proposal["proposal_revision"]},
        )
        assert accepted.status_code == 200, accepted.text
        accepted_state = accepted.json()
        core = next(
            topic for topic in accepted_state["draft"]["topics"] if topic["id"] == "python-prep.core"
        )
        assert core["subtopics"][0]["source_ids"] == ["WEB-PYTHON-DOCS-RENAMED"]
        assert [
            str(item.get("source_id") or item.get("id"))
            for item in accepted_state["read_sources"]
        ] == ["WEB-PYTHON-DOCS-RENAMED"]
        assert accepted_state["draft"]["sources"][0]["read"] is True

        accepted_page = client.get(f"/api/subject-drafts/{draft_id}").json()
        renamed_again = json.loads(json.dumps(accepted_page["draft"]))
        renamed_again["sources"][0]["id"] = "WEB-PYTHON-DOCS-FINAL"
        second = client.patch(
            f"/api/subject-drafts/{draft_id}",
            json={"revision": accepted_page["revision"], "draft": renamed_again},
        )
        assert second.status_code == 200, second.text
        second_state = second.json()
        core = next(
            topic for topic in second_state["draft"]["topics"] if topic["id"] == "python-prep.core"
        )
        assert core["subtopics"][0]["source_ids"] == ["WEB-PYTHON-DOCS-FINAL"]
        accepted_proposal = next(
            item for item in second_state["proposals"] if item["id"] == proposal["id"]
        )
        assert accepted_proposal["status"] == "accepted"
        assert accepted_proposal["source_ids"] == ["WEB-PYTHON-DOCS-FINAL"]
        assert accepted_proposal["accepted_value"]["subtopics"][0]["source_ids"] == [
            "WEB-PYTHON-DOCS-FINAL"
        ]
        assert accepted_proposal["effective_source_ids"] == ["WEB-PYTHON-DOCS-FINAL"]
        assert [
            str(item.get("source_id") or item.get("id"))
            for item in second_state["read_sources"]
        ] == ["WEB-PYTHON-DOCS-FINAL"]
        historical = next(
            item for item in second_state["proposals"] if item["id"] == "prop-declined-history"
        )
        assert historical["status"] == "declined"
        assert historical["source_ids"] == ["WEB-PYTHON-DOCS"]
        assert historical["value"] == historical_value

        _finish_decision(client, model, accepted_state)
        model.responses = ['{"message":"The current citation supports the iterator protocol."}']
        discussion = client.post(
            f"/api/subject-drafts/{draft_id}/messages", json={"message": "Which sources are active?"},
        )
        assert discussion.status_code == 200, discussion.text
        assert _parse_sse(discussion.text)[-1][0] == "done"
        context = json.loads(str(model.recorded_messages[-1][1].content))
        assert context["grounding"]["active_citation_ids"] == ["WEB-PYTHON-DOCS-FINAL"]
        assert [r["source_id"] for r in context["grounding"]["read_sources"]] == ["WEB-PYTHON-DOCS-FINAL"]
        assert [r["source_id"] for r in context["active_evidence"]] == ["WEB-PYTHON-DOCS-FINAL"]
        assert [p["id"] for p in context["proposals"]] == ["prop-declined-history"]
        assert "Declined audit record" not in str(model.recorded_messages[-1][1].content)

        created = client.post(
            f"/api/subject-drafts/{draft_id}/create",
            json={"revision": client.get(f"/api/subject-drafts/{draft_id}").json()["revision"]},
        )
        assert created.status_code == 201, created.text
        live_tree = client.get("/api/subjects/python-prep/curriculum").json()
        live_core = next(
            topic for topic in live_tree["topics"] if topic["id"] == "python-prep.core"
        )
        assert live_core["subtopics"][0]["source_ids"] == ["WEB-PYTHON-DOCS-FINAL"]
        live_sources = client.get("/api/subjects/python-prep/sources").json()
        assert [src["id"] for src in live_sources] == ["WEB-PYTHON-DOCS-FINAL"]


def test_draft_patch_rejects_invalid_and_duplicate_source_ids_without_mutation(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(responses=["Grounded in the Python docs."])
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_scoped_draft(client)
        assert [src["id"] for src in final["draft"]["sources"]] == ["WEB-PYTHON-DOCS"]
        before = client.get(f"/api/subject-drafts/{draft_id}").json()

        duplicate_doc = json.loads(json.dumps(before["draft"]))
        duplicate_doc["sources"].append(dict(duplicate_doc["sources"][0]))
        duplicate = client.patch(
            f"/api/subject-drafts/{draft_id}",
            json={"revision": before["revision"], "draft": duplicate_doc},
        )
        assert duplicate.status_code == 400, duplicate.text
        assert duplicate.json()["error"]["code"] == "DRAFT_VALIDATION_ERROR"
        assert any(
            err["code"] == "DUPLICATE_SOURCE_ID"
            for err in duplicate.json()["validation_errors"]
        )
        assert client.get(f"/api/subject-drafts/{draft_id}").json() == before

        blank_doc = json.loads(json.dumps(before["draft"]))
        blank_doc["sources"][0]["id"] = "   "
        blank = client.patch(
            f"/api/subject-drafts/{draft_id}",
            json={"revision": before["revision"], "draft": blank_doc},
        )
        assert blank.status_code == 400, blank.text
        assert blank.json()["error"]["code"] == "DRAFT_VALIDATION_ERROR"
        assert any(
            err["code"] == "SOURCE_ID_REQUIRED"
            for err in blank.json()["validation_errors"]
        )
        assert client.get(f"/api/subject-drafts/{draft_id}").json() == before


def test_draft_patch_changed_source_location_does_not_inherit_read_provenance(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(responses=["Grounded in the Python docs."])
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, _, _ = _start_scoped_draft(client, subject_id="python-prep")
        page = client.get(f"/api/subject-drafts/{draft_id}").json()
        assert page["draft"]["sources"][0]["read"] is True

        doc = json.loads(json.dumps(page["draft"]))
        doc["sources"][0]["id"] = "WEB-PYTHON-DOCS-NEW"
        doc["sources"][0]["url"] = "https://other.example.test/new"
        patched = client.patch(
            f"/api/subject-drafts/{draft_id}",
            json={"revision": page["revision"], "draft": doc},
        )
        assert patched.status_code == 200, patched.text
        state = patched.json()
        assert state["draft"]["sources"][0]["id"] == "WEB-PYTHON-DOCS-NEW"
        assert state["draft"]["sources"][0]["url"] == "https://other.example.test/new"
        assert state["draft"]["sources"][0]["read"] is False
        assert [
            str(item.get("source_id") or item.get("id"))
            for item in state["read_sources"]
        ] == ["WEB-PYTHON-DOCS-NEW"]


def test_draft_patch_rejects_source_id_linked_to_live_subject_without_mutation(
    temp_db_paths: dict[str, Path],
) -> None:
    app = _app_with_model(SequenceBuilderModel(responses=["{}"]))
    with TestClient(app) as client:
        _seed_provider(client)
        assert client.post(
            "/api/subjects",
            json={
                "id": "other",
                "title": "Other",
                "description": "Other subject",
            },
        ).status_code == 201
        assert client.post(
            "/api/subjects/other/sources",
            json={
                "id": "OWNED-SRC",
                "title": "Owned",
                "url": "https://example.com/owned",
                "authority_type": "reference",
                "evidence_quality": "reference",
            },
        ).status_code == 201
        draft = client.post("/api/subject-drafts", json={"title": "Draft"}).json()
        draft_id = draft["draft_id"]
        page = client.get(f"/api/subject-drafts/{draft_id}").json()
        doc = json.loads(json.dumps(page["draft"]))
        doc["sources"] = [
            {
                "id": "OWNED-SRC",
                "title": "Owned",
                "url": "https://example.com/owned",
            }
        ]
        patched = client.patch(
            f"/api/subject-drafts/{draft_id}",
            json={"revision": page["revision"], "draft": doc},
        )
        assert patched.status_code == 400, patched.text
        assert patched.json()["error"]["code"] == "DRAFT_VALIDATION_ERROR"
        assert any(
            err["code"] == "SOURCE_ID_CONFLICT"
            for err in patched.json()["validation_errors"]
        )
        assert client.get(f"/api/subject-drafts/{draft_id}").json() == page


def test_discard_active_subject_draft_is_atomic_idempotent_and_never_creates_or_resurrects(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(responses=[_goal_proposal_response()])
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_grounded_draft(client, model)
        assert final["proposal"]["status"] == "pending"
        other = client.post("/api/subject-drafts", json={"title": "Other active draft"}).json()
        other_id = other["draft_id"]

        # Discard rejects edits and stops draft mutations without global cleanup.
        discarded = client.post(f"/api/subject-drafts/{draft_id}/discard")
        assert discarded.status_code == 200, discarded.text
        body = discarded.json()
        assert body["status"] == "cancelled"
        assert body["pending_proposals"] == []
        assert all(p["status"] == "superseded" for p in body["proposals"])
        assert body["messages"] == final["messages"]
        assert client.get(f"/api/subject-drafts/{draft_id}").json()["status"] == "cancelled"
        assert client.get(f"/api/subjects/python-prep").status_code == 404

        # Retry is idempotent, and the discarded draft is excluded from active restoration.
        retried = client.post(f"/api/subject-drafts/{draft_id}/discard")
        assert retried.status_code == 200, retried.text
        assert retried.json()["status"] == "cancelled"
        active = client.get("/api/subject-drafts", params={"status": "draft"}).json()
        assert [item["draft_id"] for item in active] == [other_id]
        cancelled = client.get("/api/subject-drafts", params={"status": "cancelled"}).json()
        assert [item["draft_id"] for item in cancelled] == [draft_id]

        # Cancelled drafts cannot be mutated, streamed, proposed into, or created.
        page = client.get(f"/api/subject-drafts/{draft_id}").json()
        assert client.patch(
            f"/api/subject-drafts/{draft_id}",
            json={"revision": page["revision"], "section": "subject", "value": {"title": "Ghost"}},
        ).status_code == 409
        assert client.post(
            f"/api/subject-drafts/{draft_id}/messages",
            json={"message": "Resurrect this draft."},
        ).status_code == 409
        assert client.post(
            "/api/subject-drafts/stream",
            json={"draft_id": draft_id, "message": "Resurrect this draft."},
        ).status_code == 409
        assert client.post(f"/api/subject-drafts/{draft_id}/research").status_code == 409
        assert client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{final['proposal']['id']}/accept"
        ).status_code == 409
        refused_create = client.post(f"/api/subject-drafts/{draft_id}/create")
        assert refused_create.status_code == 409
        assert refused_create.json()["error"]["code"] == "DRAFT_CANCELLED"
        assert client.get(f"/api/subject-drafts/{draft_id}").json()["status"] == "cancelled"

        # The unrelated active draft still works and uses the single discard endpoint.
        kept = client.patch(
            f"/api/subject-drafts/{other_id}",
            json={"revision": other["revision"], "section": "subject", "value": {"title": "Still active"}},
        )
        assert kept.status_code == 200, kept.text
        assert kept.json()["draft"]["subject"]["title"] == "Still active"
        assert client.post(f"/api/subject-drafts/{other_id}/cancel").status_code == 404
        discarded_other = client.post(f"/api/subject-drafts/{other_id}/discard")
        assert discarded_other.status_code == 200, discarded_other.text
        assert discarded_other.json()["status"] == "cancelled"


def test_discard_draft_failure_rolls_back_and_preserves_retryable_active_work(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(responses=[_goal_proposal_response()])
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_grounded_draft(client, model)
        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            with con:
                con.execute(
                    """
                    CREATE TRIGGER fail_draft_discard
                    BEFORE UPDATE OF status ON subject_drafts
                    WHEN NEW.status = 'cancelled'
                    BEGIN
                        SELECT RAISE(ABORT, 'discard exploded');
                    END
                    """
                )
        failed = client.post(f"/api/subject-drafts/{draft_id}/discard")
        assert failed.status_code == 500, failed.text
        assert failed.json()["error"]["code"] == "DRAFT_DISCARD_FAILED"
        retained = client.get(f"/api/subject-drafts/{draft_id}").json()
        assert retained["status"] == "draft"
        assert retained["pending_proposals"][0]["id"] == final["proposal"]["id"]
        assert retained["pending_proposals"][0]["status"] == "pending"
        assert retained["messages"] == final["messages"]
        assert client.get("/api/subjects/python-prep").status_code == 404

        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            with con:
                con.execute("DROP TRIGGER fail_draft_discard")
        retried = client.post(f"/api/subject-drafts/{draft_id}/discard")
        assert retried.status_code == 200, retried.text
        assert retried.json()["status"] == "cancelled"
        assert retried.json()["pending_proposals"] == []


def test_cancelled_legacy_draft_cannot_be_created_but_remains_readable(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(responses=["{}"])
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        draft = client.post(
            "/api/subject-drafts",
            json={
                "title": "Legacy cancelled",
                "goal": {"purpose": "Old", "urgency": "medium", "target_depth": "practical"},
            },
        ).json()
        draft_id = draft["draft_id"]
        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            with con:
                con.execute(
                    "UPDATE subject_drafts SET status = 'cancelled' WHERE id = ?",
                    (draft_id,),
                )
        state = client.get(f"/api/subject-drafts/{draft_id}").json()
        assert state["status"] == "cancelled"
        assert state["draft"]["subject"]["title"] == "Legacy cancelled"
        retry = client.post(f"/api/subject-drafts/{draft_id}/discard")
        assert retry.status_code == 200, retry.text
        assert retry.json()["status"] == "cancelled"
        assert client.post(f"/api/subject-drafts/{draft_id}/create").json()["error"]["code"] == "DRAFT_CANCELLED"
        assert client.get("/api/subject-drafts", params={"status": "draft"}).json() == []


def test_mission_fields_do_not_change_builder_scope_proof_or_silently_widen(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(responses=["Grounded in the Python docs."])
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_scoped_draft(client)
        assert final["search_primary_ok"] is True
        original_scope = client.get(f"/api/subject-drafts/{draft_id}").json()["research"][
            "scope_signature"
        ]

        def mutate(doc: dict[str, Any]) -> None:
            doc["subject"]["id"] = "python-prep"
            # Unrelated Mission tokens must not widen keyed-search scope or stale the proof.
            doc["subject"]["goal"].update(
                {
                    "success_looks_like": ["Deploy Kubernetes clusters"],
                    "constraints": ["Obsidian study notes only"],
                    "out_of_scope": ["Rust compiler internals"],
                }
            )

        patched = _patch_doc(client, draft_id, mutate)
        goal = patched["draft"]["subject"]["goal"]
        assert goal["why"] == "Backend interviews"
        assert goal["purpose"] == "Backend interviews"
        assert goal["success_looks_like"] == ["Deploy Kubernetes clusters"]
        assert goal["constraints"] == ["Obsidian study notes only"]
        assert goal["out_of_scope"] == ["Rust compiler internals"]
        assert patched["research"]["scope_signature"] == original_scope
        assert patched["search_primary_ok"] is True
        assert patched["grounding_ready"] is True
        created = _publish_reviewed_draft(client, draft_id)
        assert created.status_code == 201, created.text
        subject_goal = created.json()["subject"]["goal"]
        assert subject_goal["why"] == "Backend interviews"
        assert subject_goal["success_looks_like"] == ["Deploy Kubernetes clusters"]
        assert subject_goal["out_of_scope"] == ["Rust compiler internals"]
        assert subject_goal["urgency"] == "high"
        assert subject_goal["target_depth"] == "deep"


def test_mission_why_drives_scope_signature_like_legacy_purpose(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(responses=["Grounded in the Python docs."])
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_scoped_draft(client)

        def mutate(doc: dict[str, Any]) -> None:
            doc["subject"]["id"] = "python-prep"
            doc["subject"]["goal"]["why"] = "Data platform backend"

        patched = _patch_doc(client, draft_id, mutate)
        assert patched["draft"]["subject"]["goal"]["why"] == "Data platform backend"
        assert patched["draft"]["subject"]["goal"]["purpose"] == "Data platform backend"
        assert patched["search_primary_ok"] is False
        assert patched["grounding_ready"] is False
        blocked = _publish_reviewed_draft(client, draft_id)
        assert blocked.status_code == 409, blocked.text
        assert blocked.json()["error"]["code"] == "GROUNDING_REQUIRED"


def test_builder_accepts_mission_proposal_and_preserves_legacy_goal_fields(
    temp_db_paths: dict[str, Path],
) -> None:
    mission_response = json.dumps(
        {
            "message": "Here is your Mission for review.",
            "proposal": {
                "section": "goal",
                "summary": "Record why, observable outcomes, constraints, and out-of-scope areas.",
                "value": {
                    "why": "Pass backend systems interviews",
                    "success_looks_like": [
                        "Explain MVCC isolation and write skew",
                        "Implement a working B-tree page split",
                    ],
                    "constraints": ["Study 30 minutes on weekdays"],
                    "out_of_scope": ["Distributed consensus internals"],
                    "urgency": "high",
                    "target_depth": "deep",
                },
            },
        }
    )
    model = SequenceBuilderModel(responses=[mission_response, _topic_proposal_response()])
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft_id, final, _ = _start_scoped_draft(
            client,
            extra_goal={
                "custom_key": "builder-keep",
                "nested_extension": {"source": "builder", "order": 2},
            },
        )
        proposal = final["proposal"]
        assert proposal["section"] == "goal"
        assert proposal["status"] == "pending"
        # Mission content is not applied until the learner confirms the proposal.
        assert final["draft"]["subject"]["goal"]["why"] == "Backend interviews"
        assert final["draft"]["subject"]["goal"]["custom_key"] == "builder-keep"

        page = client.get(f"/api/subject-drafts/{draft_id}").json()
        doc = json.loads(json.dumps(page["draft"]))
        doc["subject"]["id"] = "python-prep"
        patched = client.patch(
            f"/api/subject-drafts/{draft_id}",
            json={"revision": page["revision"], "draft": doc},
        )
        assert patched.status_code == 200, patched.text
        patched_goal = patched.json()["draft"]["subject"]["goal"]
        assert patched_goal["custom_key"] == "builder-keep"
        assert patched_goal["nested_extension"] == {"source": "builder", "order": 2}

        accepted = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{proposal['id']}/accept"
        )
        assert accepted.status_code == 200, accepted.text
        accepted_state = accepted.json()
        goal = accepted_state["draft"]["subject"]["goal"]
        assert goal["why"] == "Pass backend systems interviews"
        assert goal["purpose"] == "Pass backend systems interviews"
        assert goal["success_looks_like"] == [
            "Explain MVCC isolation and write skew",
            "Implement a working B-tree page split",
        ]
        assert goal["constraints"] == ["Study 30 minutes on weekdays"]
        assert goal["out_of_scope"] == ["Distributed consensus internals"]
        assert goal["custom_key"] == "builder-keep"
        assert goal["nested_extension"] == {"source": "builder", "order": 2}

        # The Mission changes the scope input just like legacy purpose, so the
        # Builder requires a fresh keyed search before Subject creation.
        assert accepted_state["search_primary_ok"] is False
        assert accepted_state["grounding_ready"] is False
        refreshed = client.post(f"/api/subject-drafts/{draft_id}/research")
        assert refreshed.status_code == 200, refreshed.text
        assert refreshed.json()["grounding_ready"] is True
        _finish_decision(client, model, accepted_state)

        topic_resp = client.post(
            f"/api/subject-drafts/{draft_id}/messages",
            json={"message": "Propose a topic with a subtopic."},
        )
        topic_final = next(data for name, data in _parse_sse(topic_resp.text) if name == "final")
        accepted_topic = client.post(
            f"/api/subject-drafts/{draft_id}/proposals/{topic_final['proposal']['id']}/accept"
        )
        assert accepted_topic.status_code == 200, accepted_topic.text
        _finish_decision(client, model, accepted_topic.json())
        created = client.post(f"/api/subject-drafts/{draft_id}/create", json={"revision": accepted_topic.json()["revision"]})
        assert created.status_code == 201, created.text
        subject = client.get("/api/subjects/python-prep").json()
        assert subject["goal"]["why"] == "Pass backend systems interviews"
        assert subject["goal"]["success_looks_like"] == [
            "Explain MVCC isolation and write skew",
            "Implement a working B-tree page split",
        ]
        assert subject["goal"]["urgency"] == "high"
        assert subject["goal"]["target_depth"] == "deep"
        assert subject["goal"]["custom_key"] == "builder-keep"
        assert subject["goal"]["nested_extension"] == {"source": "builder", "order": 2}
        assert "# Mission" in subject["mission_markdown"]
