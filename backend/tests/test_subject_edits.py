"""HTTP/SSE tests for #46 AI-assisted Subject editing."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient
from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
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


class SequenceBuilderModel(BaseChatModel):
    responses: list[str] = Field(default_factory=list)
    recorded_messages: list[list[BaseMessage]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "fake-edit-builder"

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


def _seed_provider(client: TestClient) -> None:
    resp = client.post(
        "/api/providers",
        json={
            "id": "openai",
            "name": "OpenAI",
            "kind": "openai",
            "api_key": "sk-test-edit-secret",
            "default_model": "gpt-4o-mini",
            "is_enabled": True,
        },
    )
    assert resp.status_code == 201, resp.text


def _seed_search(client: TestClient, *, api_key: str | None = "tvly-test-edit-key") -> None:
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


def _grounded_transport(excerpt: str = "Searching explores edges in breadth-first order.") -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.tavily.com":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "title": "Graph Search Notes",
                            "url": "https://example.com/graph-search",
                            "content": "Graph traversal material.",
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=f"<html><head><title>Graph Search Notes</title></head><body><p>{excerpt}</p></body></html>",
        )

    return httpx.MockTransport(handler)


def _app_with_model(model: BaseChatModel, transport: httpx.AsyncBaseTransport | None = None):
    app = create_app()
    app.state.model_factory = lambda provider, model_id, session_id=None: model
    app.state.http_transport = transport or _grounded_transport()
    return app


def _proposal_response(
    section: str,
    value: Any,
    *,
    summary: str = "Proposed update.",
    rationale: str = "",
    source_ids: list[str] | None = None,
    topic_id: str | None = None,
) -> str:
    proposal: dict[str, Any] = {
        "section": section,
        "summary": summary,
        "value": value,
    }
    if rationale:
        proposal["rationale"] = rationale
    if source_ids:
        proposal["source_ids"] = source_ids
    if topic_id:
        proposal["topic_id"] = topic_id
    return json.dumps(
        {
            "message": "Here is the proposed update to review.",
            "proposal": proposal,
        }
    )


def _seed_subject_with_curriculum(client: TestClient) -> None:
    assert client.post(
        "/api/subjects",
        json={
            "id": "algo",
            "title": "Algorithms",
            "description": "Graph algorithms",
            "goal": {"purpose": "Pass interviews", "urgency": "high", "target_depth": "deep"},
            "cadence": {"frequency": "weekly", "target_session_minutes": 30, "days_between_nudges": 7},
            "milestones": [{"id": "base", "label": "Base", "default_level": 1.5}],
        },
    ).status_code == 201
    assert client.post(
        "/api/subjects/algo/sources",
        json={
            "id": "SRC-GRAPHS",
            "authority_type": "reference",
            "evidence_quality": "reference",
            "title": "Graph Notes",
            "url": "https://example.com/graphs",
        },
    ).status_code == 201
    assert client.post(
        "/api/curriculum/topics",
        json={"id": "algo.graphs", "subject_id": "algo", "title": "Graphs", "order_index": 0},
    ).status_code == 201
    assert client.post(
        "/api/curriculum/subtopics",
        json={
            "id": "algo.graphs.bfs",
            "subject_id": "algo",
            "topic_id": "algo.graphs",
            "title": "BFS",
            "description": "Breadth-first search",
            "order_index": 0,
            "tier": "core",
            "outcomes": {"o1": "Traverse level by level"},
            "source_ids": ["SRC-GRAPHS"],
        },
    ).status_code == 201
    assert client.post(
        "/api/curriculum/subtopics",
        json={
            "id": "algo.graphs.extra",
            "subject_id": "algo",
            "topic_id": "algo.graphs",
            "title": "Extra",
            "description": "Unstudied extra",
            "order_index": 1,
            "tier": "core",
            "outcomes": {"o1": "Something optional"},
            "source_ids": ["SRC-GRAPHS"],
        },
    ).status_code == 201


def _start_edit(client: TestClient, subject_id: str = "algo") -> dict[str, Any]:
    resp = client.post("/api/subject-edits", json={"subject_id": subject_id})
    assert resp.status_code == 201, resp.text
    return resp.json()


def _send_edit_message(
    client: TestClient,
    edit_id: str,
    message: str,
) -> dict[str, Any]:
    resp = client.post(
        f"/api/subject-edits/{edit_id}/messages",
        json={"message": message, "provider_id": "openai", "model_id": "gpt-4o-mini"},
    )
    assert resp.status_code == 200, resp.text
    events = _parse_sse(resp.text)
    return next(data for name, data in events if name == "final")


def test_reviewed_edit_stages_diff_only_applies_once_and_preserves_identity_and_handoff(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(
        responses=[
            _proposal_response(
                "subject",
                {"title": "Algorithms II"},
                summary="Rename to match the expanded scope.",
                rationale="Learner asked for the clearer title.",
            )
        ]
    )
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_with_curriculum(client)
        edit = _start_edit(client)
        edit_id = edit["edit_id"]
        assert edit["mode"] == "edit"
        assert edit["subject_id"] == "algo"
        assert edit["status"] == "editing"
        assert edit["diff"]["has_changes"] is False

        final = _send_edit_message(client, edit_id, "Rename this subject to Algorithms II.")
        proposal = final["proposal"]
        assert proposal["section"] == "subject"
        # Purely organizational edit does not trigger a failed source search.
        assert final["search_errors"] == []
        payload = json.loads(str(model.recorded_messages[-1][-1].content))
        assert payload["mode"] == "edit"
        assert payload["existing_subject"]["subject"]["id"] == "algo"
        assert payload["handoff"] is not None
        assert payload["draft"]["subject"]["title"] == "Algorithms"

        # A pending/accepted proposal changes only the staged draft, never live state.
        accepted = client.post(
            f"/api/subject-edits/{edit_id}/proposals/{proposal['id']}/accept"
        )
        assert accepted.status_code == 200, accepted.text
        staged = accepted.json()
        assert staged["draft"]["subject"]["title"] == "Algorithms II"
        assert staged["diff"]["has_changes"] is True
        assert any(
            change["path"] == "subject.title" and change["after"] == "Algorithms II"
            for change in staged["diff"]["changes"]
        )
        live_before = client.get("/api/subjects/algo").json()
        assert live_before["title"] == "Algorithms"
        assert live_before["id"] == "algo"

        # Wrong revision is rejected atomically and does not mutate the Subject.
        bad_apply = client.post(
            f"/api/subject-edits/{edit_id}/apply",
            json={"revision": staged["revision"] - 1},
        )
        assert bad_apply.status_code == 409
        assert client.get("/api/subjects/algo").json()["title"] == "Algorithms"

        applied = client.post(
            f"/api/subject-edits/{edit_id}/apply",
            json={"revision": staged["revision"]},
        )
        assert applied.status_code == 200, applied.text
        body = applied.json()
        assert body["subject_id"] == "algo"
        assert body["subject"]["id"] == "algo"
        assert body["subject"]["title"] == "Algorithms II"
        assert body["subject"]["goal"]["purpose"] == "Pass interviews"
        assert body["idempotent"] is False
        assert body["handoff"]["subject_id"] == "algo"
        assert any(
            rec["section"] == "subject"
            and rec.get("rationale") == "Learner asked for the clearer title."
            for rec in body["handoff"]["accepted_recommendations"]
        )
        assert client.get("/api/subjects/algo").json()["title"] == "Algorithms II"
        # Learning/curriculum records are untouched.
        tree = client.get("/api/subjects/algo/curriculum").json()
        assert [s["id"] for s in tree["topics"][0]["subtopics"]] == [
            "algo.graphs.bfs",
            "algo.graphs.extra",
        ]

        # Retrying Apply is safe and idempotent; it never applies a second time.
        retry = client.post(
            f"/api/subject-edits/{edit_id}/apply",
            json={"revision": staged["revision"]},
        )
        assert retry.status_code == 200, retry.text
        assert retry.json()["idempotent"] is True
        assert client.get(f"/api/subject-edits/{edit_id}").json()["status"] == "applied"


def test_edit_conflict_detects_concurrent_live_changes_and_writes_nothing(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(
        responses=[
            _proposal_response("subject", {"title": "Staged Title"}, summary="Rename.")
        ]
    )
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_with_curriculum(client)
        edit = _start_edit(client)
        edit_id = edit["edit_id"]
        final = _send_edit_message(client, edit_id, "Rename the title to Staged Title.")
        proposal_id = final["proposal"]["id"]
        staged = client.post(
            f"/api/subject-edits/{edit_id}/proposals/{proposal_id}/accept"
        ).json()
        assert staged["draft"]["subject"]["title"] == "Staged Title"

        # Another edit changes the live Subject after the session started.
        concurrent = client.patch("/api/subjects/algo", json={"title": "Changed Elsewhere"})
        assert concurrent.status_code == 200, concurrent.text

        conflict = client.post(
            f"/api/subject-edits/{edit_id}/apply",
            json={"revision": staged["revision"]},
        )
        assert conflict.status_code == 409, conflict.text
        assert conflict.json()["error"]["code"] == "SUBJECT_EDIT_CONFLICT"
        live = client.get("/api/subjects/algo").json()
        assert live["title"] == "Changed Elsewhere"
        state = client.get(f"/api/subject-edits/{edit_id}").json()
        assert state["status"] == "editing"
        assert state["draft"]["subject"]["title"] == "Staged Title"


def test_removing_studied_subtopic_archives_it_and_preserves_evidence_notes_pack_and_sources(
    temp_db_paths: dict[str, Path],
) -> None:
    topic_value = {
        "id": "algo.graphs",
        "title": "Graphs",
        "description": "",
        "order_index": 0,
        "subtopics": [],
    }
    model = SequenceBuilderModel(
        responses=[
            _proposal_response(
                "topic",
                topic_value,
                summary="Remove the BFS and extra subtopics from the curriculum.",
            )
        ]
    )
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_with_curriculum(client)
        # Real study history and source-linked material on the studied subtopic.
        note = client.put(
            "/api/subjects/algo/notes/algo.graphs.bfs",
            json={"title": "BFS Notes", "content_markdown": "# BFS\nQueue invariant."},
        )
        assert note.status_code == 200, note.text
        evidence = client.post(
            "/api/subjects/algo/evidence",
            json={
                "subtopic_id": "algo.graphs.bfs",
                "score": 3.0,
                "context": "interview",
                "kind": "application",
                "outcome": "o1",
                "answer_summary": "Explained BFS correctly.",
                "timestamp": "2026-12-20T10:00:00Z",
            },
        )
        assert evidence.status_code == 201, evidence.text
        pack = client.put(
            "/api/subjects/algo/knowledge-packs/algo.graphs.bfs",
            json={
                "title": "BFS Pack",
                "version_scope": "Algorithms",
                "outcomes": {"o1": "Traverse level by level"},
                "sources": ["SRC-GRAPHS"],
                "claims": [
                    {
                        "claim_id": "c1",
                        "claim_type": "mechanism",
                        "statement": "BFS explores nodes by distance.",
                        "source_ids": ["SRC-GRAPHS"],
                        "locators": [{"source_id": "SRC-GRAPHS", "section": "1"}],
                    }
                ],
                "misconceptions": [],
            },
        )
        assert pack.status_code == 200, pack.text

        edit = _start_edit(client)
        edit_id = edit["edit_id"]
        final = _send_edit_message(client, edit_id, "Remove the BFS subtopic from the curriculum.")
        proposal = final["proposal"]
        accepted = client.post(
            f"/api/subject-edits/{edit_id}/proposals/{proposal['id']}/accept"
        )
        assert accepted.status_code == 200, accepted.text
        state = accepted.json()
        removed = [
            c for c in state["diff"]["changes"] if c["kind"] == "subtopic" and c["action"] == "removed"
        ]
        assert {c["id"] for c in removed} == {"algo.graphs.bfs", "algo.graphs.extra"}
        bfs_change = next(c for c in removed if c["id"] == "algo.graphs.bfs")
        assert bfs_change["archived_on_apply"] is True

        # Still no live mutation before Apply.
        before_tree = client.get("/api/subjects/algo/curriculum").json()
        assert [s["id"] for s in before_tree["topics"][0]["subtopics"]] == [
            "algo.graphs.bfs",
            "algo.graphs.extra",
        ]

        applied = client.post(
            f"/api/subject-edits/{edit_id}/apply",
            json={"revision": state["revision"]},
        )
        assert applied.status_code == 200, applied.text
        assert applied.json()["subject"]["id"] == "algo"

        # Studied subtopic is archived, not deleted; its learning material survives.
        tree = client.get("/api/subjects/algo/curriculum").json()
        subs = {s["id"]: s for s in tree["topics"][0]["subtopics"]}
        assert "algo.graphs.bfs" in subs
        assert subs["algo.graphs.bfs"]["archived"] is True
        assert subs["algo.graphs.bfs"]["source_ids"] == ["SRC-GRAPHS"]
        assert subs["algo.graphs.bfs"]["mastery"] > 0
        assert subs["algo.graphs.bfs"]["has_note"] is True
        # The unstudied extra subtopic is actually removed.
        assert "algo.graphs.extra" not in subs

        assert client.get("/api/subjects/algo/notes/algo.graphs.bfs").status_code == 200
        evidence_list = client.get("/api/subjects/algo/evidence?subtopic_id=algo.graphs.bfs").json()
        assert len(evidence_list) == 1
        assert evidence_list[0]["answer_summary"] == "Explained BFS correctly."
        pack_after = client.get("/api/subjects/algo/knowledge-packs/algo.graphs.bfs")
        assert pack_after.status_code == 200, pack_after.text
        assert pack_after.json()["claims"][0]["claim_id"] == "c1"
        sources_after = client.get("/api/subjects/algo/sources").json()
        assert any(src["id"] == "SRC-GRAPHS" for src in sources_after)


def test_factual_addition_researches_before_proposal_with_read_sources_and_handoff(
    temp_db_paths: dict[str, Path],
) -> None:
    topic_response = _proposal_response(
        "subtopic",
        {
            "id": "algo.graphs.dfs",
            "title": "DFS",
            "description": "Depth-first traversal",
            "tier": "core",
            "outcomes": {"o1": "Traverse depth-first"},
            "prerequisites": ["algo.graphs.bfs"],
            "source_ids": ["WEB-GRAPH-SEARCH-NOTES"],
        },
        summary="Add DFS after BFS.",
        source_ids=["WEB-GRAPH-SEARCH-NOTES"],
    )
    model = SequenceBuilderModel(responses=[topic_response, topic_response])
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        _seed_subject_with_curriculum(client)
        edit = _start_edit(client)
        edit_id = edit["edit_id"]
        final = _send_edit_message(client, edit_id, "Add a new subtopic on depth-first search.")
        assert final["proposal"]["section"] == "subtopic"
        assert final["read_sources"], "factual additions must research readable source material"
        assert any(
            src["id"] == "WEB-GRAPH-SEARCH-NOTES" and src.get("read")
            for src in final["draft"]["sources"]
        )
        payload = json.loads(str(model.recorded_messages[-1][-1].content))
        assert payload["mode"] == "edit"
        assert payload["grounding"]["read_sources"]
        assert payload["handoff"]["subject_id"] == "algo"


def test_edit_apply_validates_references_and_does_not_mutate_on_invalid_draft(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(responses=["{}"])
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_with_curriculum(client)
        edit = _start_edit(client)
        edit_id = edit["edit_id"]
        page = client.get(f"/api/subject-edits/{edit_id}").json()
        doc = json.loads(json.dumps(page["draft"]))
        doc["topics"][0]["subtopics"][0]["source_ids"] = ["NOT-LINKED"]
        patched = client.patch(
            f"/api/subject-edits/{edit_id}",
            json={"revision": page["revision"], "draft": doc},
        )
        assert patched.status_code == 200, patched.text
        bad = client.post(
            f"/api/subject-edits/{edit_id}/apply",
            json={"revision": patched.json()["revision"]},
        )
        assert bad.status_code == 400, bad.text
        assert bad.json()["error"]["code"] == "EDIT_VALIDATION_ERROR"
        assert "NOT-LINKED" in bad.json()["detail"]
        live = client.get("/api/subjects/algo/curriculum").json()
        assert live["topics"][0]["subtopics"][0]["source_ids"] == ["SRC-GRAPHS"]
