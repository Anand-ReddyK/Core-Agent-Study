"""HTTP/SSE tests for #46 AI-assisted Subject editing."""

from __future__ import annotations

import json
from contextlib import closing
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field

from app.db import connect_db
from app.features.subject_authoring.edits import _HANDOFF_MAX_CHARS, _handoff_size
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


def _finish_decision(client, model, state):
    """Complete a real continuation without consuming the next scripted proposal."""
    proposal_id = state["continuation"]["proposal_id"]
    collection = "subject-edits" if state["mode"] == "edit" else "subject-drafts"
    response = json.dumps({"message": "Your decision is saved.", "proposal": None})
    model.responses.insert(0, response)
    resumed = client.post(f"/api/{collection}/{state['draft_id']}/continuations/{proposal_id}")
    events = _parse_sse(resumed.text)
    final = next((data for name, data in events if name == "final"), None)
    assert final is not None and final["continuation"] is None, events
    assert events[-1][0] == "done"
    # The scripted model repeats its last response when the queue runs out.
    if model.responses == [response]:
        model.responses.clear()
    return final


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


def _grounded_transport(
    excerpt: str = "Searching explores edges in breadth-first order.",
    *,
    source_url: str = "https://example.com/graph-search",
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.tavily.com":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "title": "Graph Search Notes",
                            "url": source_url,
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


def _research_edit(client: TestClient, edit_id: str) -> dict[str, Any]:
    resp = client.post(f"/api/subject-edits/{edit_id}/research")
    assert resp.status_code == 200, resp.text
    state = resp.json()
    assert state["grounding_ready"] is True
    return state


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
        _finish_decision(client, model, staged)

        # Wrong revision is rejected atomically and does not mutate the Subject.
        bad_apply = client.post(
            f"/api/subject-edits/{edit_id}/apply",
            json={"revision": staged["revision"] - 1},
        )
        assert bad_apply.status_code == 409
        assert client.get("/api/subjects/algo").json()["title"] == "Algorithms"

        unreviewed = client.post(
            f"/api/subject-edits/{edit_id}/apply", json={"revision": staged["revision"]},
        )
        assert unreviewed.status_code == 409
        assert unreviewed.json()["error"]["code"] == "EDIT_REVIEW_REQUIRED"
        assert client.get("/api/subjects/algo").json()["title"] == "Algorithms"

        applied = client.post(
            f"/api/subject-edits/{edit_id}/apply",
            json={"revision": staged["revision"], "review_fingerprint": staged["review_fingerprint"]},
        )
        assert applied.status_code == 200, applied.text
        body = applied.json()
        assert body["subject_id"] == "algo"
        assert body["subject"]["id"] == "algo"
        assert body["subject"]["title"] == "Algorithms II"
        assert body["subject"]["goal"]["purpose"] == "Pass interviews"
        assert body["idempotent"] is False
        assert body["edit"]["conclusion"] == "Applied 1 reviewed change to Algorithms II."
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
        reloaded = client.get(f"/api/subject-edits/{edit_id}").json()
        assert reloaded["status"] == "applied"
        assert reloaded["conclusion"] == body["edit"]["conclusion"]
        assert reloaded["messages"] == body["edit"]["messages"]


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
        _finish_decision(client, model, staged)

        # Another edit changes the live Subject after the session started.
        concurrent = client.patch("/api/subjects/algo", json={"title": "Changed Elsewhere"})
        assert concurrent.status_code == 200, concurrent.text

        conflict = client.post(
            f"/api/subject-edits/{edit_id}/apply",
            json={"revision": staged["revision"], "review_fingerprint": staged["review_fingerprint"]},
        )
        assert conflict.status_code == 409, conflict.text
        assert conflict.json()["error"]["code"] == "SUBJECT_EDIT_CONFLICT"
        live = client.get("/api/subjects/algo").json()
        assert live["title"] == "Changed Elsewhere"
        state = client.get(f"/api/subject-edits/{edit_id}").json()
        assert state["status"] == "editing"
        assert state["draft"]["subject"]["title"] == "Staged Title"


@pytest.mark.parametrize(
    ("change", "path", "value"),
    [
        ({"description": "Graph algorithms and weighted shortest paths"},
         ("description",), "Graph algorithms and weighted shortest paths"),
        ({"goal": {"purpose": "Explain graph algorithm trade-offs"}},
         ("goal", "purpose"), "Explain graph algorithm trade-offs"),
        ({"goal": {"target_depth": "practical"}}, ("goal", "target_depth"), "practical"),
    ],
    ids=["description", "mission-why", "target-depth"],
)
def test_apply_substantive_subject_metadata_requires_refreshed_research(
    temp_db_paths: dict[str, Path], change: dict[str, Any], path: tuple[str, ...], value: str,
) -> None:
    model = SequenceBuilderModel(responses=[_proposal_response("subject", change)])
    app = _app_with_model(model, _grounded_transport(
        "Graph algorithms include weighted shortest paths. Dijkstra's algorithm explores them.",
        source_url="https://example.com/graphs",
    ))
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        _seed_subject_with_curriculum(client)
        live_before = client.get("/api/subjects/algo").json()
        edit_id = _start_edit(client)["edit_id"]
        url = f"/api/subject-edits/{edit_id}"

        old_research = _research_edit(client, edit_id)
        assert old_research["read_sources"]

        final = _send_edit_message(client, edit_id, "Update the Subject scope as requested.")
        proposal = final["proposal"]
        accepted = client.post(f"{url}/proposals/{proposal['id']}/accept")
        assert accepted.status_code == 200, accepted.text
        staged = _finish_decision(client, model, accepted.json())
        assert [item["path"] for item in staged["diff"]["changes"]] == [f"subject.{path[0]}"]
        assert staged["grounding_ready"] is False
        assert staged["research"]["scope_signature"] == old_research["research"]["scope_signature"]
        assert client.get("/api/subjects/algo").json() == live_before

        blocked = client.post(f"{url}/apply", json={
            "revision": staged["revision"], "review_fingerprint": staged["review_fingerprint"],
        })
        assert blocked.status_code == 409, blocked.text
        assert blocked.json()["error"]["code"] == "GROUNDING_REQUIRED"
        assert client.get("/api/subjects/algo").json() == live_before
        assert client.get(url).json()["status"] == "editing"

        reviewed = _research_edit(client, edit_id)
        assert reviewed["research"]["scope_signature"] != old_research["research"]["scope_signature"]
        applied = client.post(f"{url}/apply", json={
            "revision": reviewed["revision"], "review_fingerprint": reviewed["review_fingerprint"],
        })
        assert applied.status_code == 200, applied.text
        live_value = client.get("/api/subjects/algo").json()
        for field in path:
            live_value = live_value[field]
        assert live_value == value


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
        edit = _start_edit(client)
        edit_id = edit["edit_id"]
        url = f"/api/subject-edits/{edit_id}"
        final = _send_edit_message(client, edit_id, "Remove the BFS subtopic from the curriculum.")
        proposal = final["proposal"]
        accepted = client.post(f"{url}/proposals/{proposal['id']}/accept")
        assert accepted.status_code == 200, accepted.text
        _finish_decision(client, model, accepted.json())
        reviewed = client.get(f"{url}/diff").json()
        bfs = next(change for change in reviewed["diff"]["changes"] if change["id"] == "algo.graphs.bfs")
        assert bfs["archived_on_apply"] is False
        authorization = {"revision": reviewed["revision"], "review_fingerprint": reviewed["review_fingerprint"]}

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

        stale = client.post(f"{url}/apply", json=authorization)
        assert stale.status_code == 409, stale.text
        assert stale.json()["error"]["code"] == "EDIT_REVIEW_CONFLICT"
        state = client.get(url).json()
        assert state["revision"] == reviewed["revision"]
        assert state["review_fingerprint"] != authorization["review_fingerprint"]
        removed = [
            c for c in state["diff"]["changes"] if c["kind"] == "subtopic" and c["action"] == "removed"
        ]
        assert {c["id"] for c in removed} == {"algo.graphs.bfs", "algo.graphs.extra"}
        bfs_change = next(c for c in removed if c["id"] == "algo.graphs.bfs")
        assert bfs_change["archived_on_apply"] is True

        for incomplete, code in (
            ({"revision": state["revision"]}, "EDIT_REVIEW_REQUIRED"),
            ({"review_fingerprint": state["review_fingerprint"]}, "DRAFT_REVISION_REQUIRED"),
        ):
            blocked = client.post(f"{url}/apply", json=incomplete)
            assert blocked.status_code == 409
            assert blocked.json()["error"]["code"] == code

        # Still no live mutation before Apply.
        before_tree = client.get("/api/subjects/algo/curriculum").json()
        assert [s["id"] for s in before_tree["topics"][0]["subtopics"]] == [
            "algo.graphs.bfs",
            "algo.graphs.extra",
        ]

        applied = client.post(
            f"/api/subject-edits/{edit_id}/apply",
            json={"revision": state["revision"], "review_fingerprint": state["review_fingerprint"]},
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
            json={"revision": patched.json()["revision"], "review_fingerprint": patched.json()["review_fingerprint"]},
        )
        assert bad.status_code == 400, bad.text
        assert bad.json()["error"]["code"] == "EDIT_VALIDATION_ERROR"
        assert "NOT-LINKED" in bad.json()["detail"]
        live = client.get("/api/subjects/algo/curriculum").json()
        assert live["topics"][0]["subtopics"][0]["source_ids"] == ["SRC-GRAPHS"]


def test_apply_requires_current_grounding_for_new_active_citation_on_existing_subtopic(temp_db_paths):
    with TestClient(_app_with_model(SequenceBuilderModel())) as client:
        _seed_provider(client)
        _seed_subject_with_curriculum(client)
        added = client.post("/api/subjects/algo/sources", json={
            "id": "SRC-UNREAD", "authority_type": "reference", "evidence_quality": "reference",
            "title": "Unread graph notes", "url": "https://example.com/other-graphs",
        })
        assert added.status_code == 201, added.text
        edit = _start_edit(client)
        url = f"/api/subject-edits/{edit['edit_id']}"
        doc = edit["draft"]
        existing = next(sub for sub in doc["topics"][0]["subtopics"] if sub["id"] == "algo.graphs.extra")
        existing["source_ids"] = ["SRC-GRAPHS", "SRC-UNREAD"]
        staged = client.patch(url, json={"revision": edit["revision"], "draft": doc})
        assert staged.status_code == 200, staged.text
        state = staged.json()
        result = client.post(
            f"{url}/apply", json={"revision": state["revision"], "review_fingerprint": state["review_fingerprint"]},
        )
        assert result.status_code == 409, result.text
        assert result.json()["error"]["code"] == "GROUNDING_REQUIRED"
        live = client.get("/api/subjects/algo/curriculum").json()
        live_extra = next(sub for sub in live["topics"][0]["subtopics"] if sub["id"] == "algo.graphs.extra")
        assert live_extra["source_ids"] == ["SRC-GRAPHS"]
        assert client.get(url).json()["status"] == "editing"


def _malformed_topic_response(title: str = "Graph Theory") -> str:
    return json.dumps(
        {
            "message": "Here is the Topic metadata update.",
            "proposal": {
                "section": "topic",
                "summary": f"Rename Graphs to {title}.",
                "value": {
                    "id": "algo.graphs",
                    "title": title,
                    "description": "Graph algorithms topic",
                    "subtopics": ["algo.graphs.bfs", "algo.graphs.extra"],
                },
            },
        }
    )


def _metadata_topic_response(title: str = "Graph Theory") -> str:
    return json.dumps(
        {
            "message": "Here is the corrected metadata-only Topic update.",
            "proposal": {
                "section": "topic",
                "summary": f"Rename Graphs to {title} without touching children.",
                "value": {
                    "id": "algo.graphs",
                    "title": title,
                },
            },
        }
    )


def _all_message_text(messages: list[BaseMessage]) -> str:
    return "\n".join(str(message.content) for message in messages)


def test_malformed_topic_subtopics_repair_with_feedback_and_preserve_children(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(
        responses=[_malformed_topic_response(), _metadata_topic_response()]
    )
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_with_curriculum(client)
        edit = _start_edit(client)
        edit_id = edit["edit_id"]

        final = _send_edit_message(client, edit_id, "Rename the Graphs topic to Graph Theory.")
        assert len(model.recorded_messages) == 2
        repair_feedback = _all_message_text(model.recorded_messages[1])
        assert "validation_feedback" in repair_feedback
        assert "INVALID_TOPIC_SUBTOPICS" in repair_feedback
        assert "proposal.value.subtopics[0]" in repair_feedback
        assert "algo.graphs.bfs" in repair_feedback

        proposal = final["proposal"]
        assert proposal["section"] == "topic"
        assert "subtopics" not in proposal["value"]
        assert final["validation_errors"] == []

        state = client.get(f"/api/subject-edits/{edit_id}").json()
        assert state["repair_errors"]
        assert any(
            err["code"] == "INVALID_TOPIC_SUBTOPICS"
            and "subtopics" in err["field"]
            and err.get("attempt") == 1
            for err in state["repair_errors"]
        )
        assert "repair_trace" not in state
        assert state["research"]["edit"]["repair"].get("history") is None
        # Draft untouched by the malformed model output or pending proposal.
        topic = state["draft"]["topics"][0]
        assert topic["title"] == "Graphs"
        assert [sub["id"] for sub in topic["subtopics"]] == [
            "algo.graphs.bfs",
            "algo.graphs.extra",
        ]

        # Debug Mode exposes the structured attempt trace; secrets/raw prompts
        # are never persisted in the trace or handoff.
        debug = client.put("/api/settings/diagnostics", json={"debug_mode": True})
        assert debug.status_code == 200, debug.text
        debug_state = client.get(f"/api/subject-edits/{edit_id}").json()
        assert len(debug_state["repair_trace"]) == 1
        assert debug_state["repair_trace"][0]["errors"][0]["code"] == "INVALID_TOPIC_SUBTOPICS"
        assert "sk-test-edit-secret" not in json.dumps(debug_state)
        assert "Return ONLY one JSON object" not in json.dumps(debug_state)

        accepted = client.post(
            f"/api/subject-edits/{edit_id}/proposals/{proposal['id']}/accept"
        )
        assert accepted.status_code == 200, accepted.text
        staged = accepted.json()
        staged_topic = staged["draft"]["topics"][0]
        assert staged_topic["title"] == "Graph Theory"
        assert [sub["id"] for sub in staged_topic["subtopics"]] == [
            "algo.graphs.bfs",
            "algo.graphs.extra",
        ]
        assert not any(
            c["kind"] == "subtopic" and c["action"] == "removed"
            for c in staged["diff"]["changes"]
        )
        _finish_decision(client, model, staged)

        applied = client.post(
            f"/api/subject-edits/{edit_id}/apply",
            json={"revision": staged["revision"], "review_fingerprint": staged["review_fingerprint"]},
        )
        assert applied.status_code == 200, applied.text
        live_tree = client.get("/api/subjects/algo/curriculum").json()
        live_topic = live_tree["topics"][0]
        assert live_topic["title"] == "Graph Theory"
        assert [sub["id"] for sub in live_topic["subtopics"]] == [
            "algo.graphs.bfs",
            "algo.graphs.extra",
        ]


def test_malformed_proposal_exhausts_three_attempts_without_mutating_and_hides_trace_without_debug(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(responses=[_malformed_topic_response()])
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_with_curriculum(client)
        edit_id = _start_edit(client)["edit_id"]

        resp = client.post(
            f"/api/subject-edits/{edit_id}/messages",
            json={
                "message": "Rename the Graphs topic to Graph Theory.",
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        )
        assert resp.status_code == 200, resp.text
        events = _parse_sse(resp.text)
        final = next(data for name, data in events if name == "final")
        assert len(model.recorded_messages) == 3
        assert final["proposal"] is None
        assert final["assistant_message"]
        assert "unchanged" in final["assistant_message"].lower()
        assert final["validation_errors"]
        assert all(
            err["code"] == "INVALID_TOPIC_SUBTOPICS" for err in final["validation_errors"]
        )
        assert len(final["repair_errors"]) == 6  # 2 structured errors × 3 attempts
        assert "repair_trace" not in final

        state = client.get(f"/api/subject-edits/{edit_id}").json()
        assert state["status"] == "editing"
        assert state["revision"] == 1
        assert state["proposals"] == []
        assert state["pending_proposals"] == []
        assert state["draft"]["topics"][0]["title"] == "Graphs"
        assert [sub["id"] for sub in state["draft"]["topics"][0]["subtopics"]] == [
            "algo.graphs.bfs",
            "algo.graphs.extra",
        ]
        assert "repair_trace" not in state
        assert state["research"]["edit"]["repair"].get("history") is None
        assert state["messages"][-1]["content"] == final["assistant_message"]

        client.put("/api/settings/diagnostics", json={"debug_mode": True})
        traced = client.get(f"/api/subject-edits/{edit_id}").json()
        assert len(traced["repair_trace"]) == 3
        assert [entry["attempt"] for entry in traced["repair_trace"]] == [1, 2, 3]
        assert "sk-test-edit-secret" not in json.dumps(traced)
        # Stage trace is now regular chat metadata (Learn parity) persisted on the
        # assistant turn even without Debug Mode; debug-only repair logs stay absent.
        chat_stages = traced["messages"][-1]["metadata"]["stages"]
        assert any(stage["stage"] == "draft_section" for stage in chat_stages)
        assert "Drafting Draft Section" not in json.dumps(traced["research"])


def test_legacy_malformed_pending_proposal_cannot_be_edited_or_accepted_and_patch_rejects_child_strings(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(responses=["{}"])
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_with_curriculum(client)
        edit = _start_edit(client)
        edit_id = edit["edit_id"]

        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            with con:
                con.execute(
                    """
                    INSERT INTO subject_draft_proposals (
                        id, draft_id, base_revision, section, field_key, topic_id,
                        value_json, base_value_json, summary, rationale, source_ids_json,
                        status, stale_reason, needs_review, review_reason,
                        user_value_json, accepted_value_json, created_at, resolved_at
                    ) VALUES (?, ?, ?, 'topic', 'topics.algo.graphs', NULL, ?, '{}',
                              'Legacy malformed proposal', '', '[]', 'pending', NULL, 0,
                              NULL, NULL, NULL, ?, NULL)
                    """,
                    (
                        "prop-legacy-malformed",
                        edit_id,
                        edit["revision"],
                        json.dumps(
                            {
                                "id": "algo.graphs",
                                "title": "Broken",
                                "description": "",
                                "subtopics": ["algo.graphs.bfs", "algo.graphs.extra"],
                            }
                        ),
                        "2026-01-01T00:00:00Z",
                    ),
                )

        accepted = client.post(
            f"/api/subject-edits/{edit_id}/proposals/prop-legacy-malformed/accept"
        )
        assert accepted.status_code == 400, accepted.text
        body = accepted.json()
        assert body["error"]["code"] == "PROPOSAL_VALIDATION_ERROR"
        assert body["error"]["field"] == "proposal.value.subtopics[0]"
        assert body["validation_errors"][0]["code"] == "INVALID_TOPIC_SUBTOPICS"
        assert any("subtopics" in err["message"] for err in body["validation_errors"])

        after = client.get(f"/api/subject-edits/{edit_id}").json()
        assert after["draft"]["topics"][0]["title"] == "Graphs"
        assert [sub["id"] for sub in after["draft"]["topics"][0]["subtopics"]] == [
            "algo.graphs.bfs",
            "algo.graphs.extra",
        ]
        assert after["proposals"][0]["status"] == "pending"

        # Inline proposal edits are validated too and never store actionable bad values.
        bad_edit = client.post(
            f"/api/subject-edits/{edit_id}/proposals/prop-legacy-malformed/edit",
            json={"value": {"id": "algo.graphs", "title": "Bad", "subtopics": ["algo.graphs.bfs"]}},
        )
        assert bad_edit.status_code == 400, bad_edit.text
        assert bad_edit.json()["error"]["code"] == "PROPOSAL_VALIDATION_ERROR"
        still = client.get(f"/api/subject-edits/{edit_id}").json()
        assert still["proposals"][0]["user_value"] is None
        assert still["draft"]["topics"][0]["title"] == "Graphs"

        # Full-draft manual PATCH also rejects malformed child string arrays.
        page = client.get(f"/api/subject-edits/{edit_id}").json()
        doc = json.loads(json.dumps(page["draft"]))
        doc["topics"][0]["subtopics"] = ["algo.graphs.bfs", "algo.graphs.extra"]
        bad_patch = client.patch(
            f"/api/subject-edits/{edit_id}",
            json={"revision": page["revision"], "draft": doc},
        )
        # Pending decision gate wins for edit sessions.
        assert bad_patch.status_code == 409, bad_patch.text
        assert bad_patch.json()["error"]["code"] == "PENDING_PROPOSAL_DECISION_REQUIRED"

        declined = client.post(
            f"/api/subject-edits/{edit_id}/proposals/prop-legacy-malformed/decline"
        )
        assert declined.status_code == 200, declined.text
        page = client.get(f"/api/subject-edits/{edit_id}").json()
        patch_after = client.patch(
            f"/api/subject-edits/{edit_id}",
            json={"revision": page["revision"], "draft": doc},
        )
        assert patch_after.status_code == 400, patch_after.text
        assert patch_after.json()["error"]["code"] == "DRAFT_VALIDATION_ERROR"
        assert patch_after.json()["validation_errors"][0]["code"] == "INVALID_TOPIC_SUBTOPICS"
        final_state = client.get(f"/api/subject-edits/{edit_id}").json()
        assert [sub["id"] for sub in final_state["draft"]["topics"][0]["subtopics"]] == [
            "algo.graphs.bfs",
            "algo.graphs.extra",
        ]


def test_pending_decision_gate_allows_discussion_and_preserves_decided_proposals_messages_on_applied_view(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(
        responses=[
            _proposal_response("subject", {"title": "Algorithms II"}, summary="Rename."),
            json.dumps(
                {
                    "message": "Yes, Algorithms II fits the expanded scope.",
                    "proposal": None,
                }
            ),
            _proposal_response(
                "cadence",
                {"frequency": "daily", "target_session_minutes": 20, "days_between_nudges": 7},
                summary="Switch to short daily sessions.",
            ),
        ]
    )
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_with_curriculum(client)
        edit = _start_edit(client)
        edit_id = edit["edit_id"]

        first = _send_edit_message(client, edit_id, "Rename this subject to Algorithms II.")
        proposal1 = first["proposal"]
        assert proposal1["status"] == "pending"

        pending_state = client.get(f"/api/subject-edits/{edit_id}").json()
        revision = pending_state["revision"]

        # New changes, research, regeneration, and finish are blocked while pending.
        bad_patch = client.patch(
            f"/api/subject-edits/{edit_id}",
            json={
                "revision": revision,
                "section": "subject",
                "value": {"title": "Manual Override"},
            },
        )
        assert bad_patch.status_code == 409, bad_patch.text
        assert bad_patch.json()["error"]["code"] == "PENDING_PROPOSAL_DECISION_REQUIRED"
        bad_research = client.post(f"/api/subject-edits/{edit_id}/research")
        assert bad_research.status_code == 409
        assert bad_research.json()["error"]["code"] == "PENDING_PROPOSAL_DECISION_REQUIRED"
        bad_apply = client.post(
            f"/api/subject-edits/{edit_id}/apply", json={"revision": revision}
        )
        assert bad_apply.status_code == 409
        assert bad_apply.json()["error"]["code"] == "PENDING_PROPOSAL_DECISION_REQUIRED"
        bad_regen = client.post(
            f"/api/subject-edits/{edit_id}/messages",
            json={"action": "regenerate"},
        )
        assert bad_regen.status_code == 409
        assert bad_regen.json()["error"]["code"] == "PENDING_PROPOSAL_DECISION_REQUIRED"
        assert client.get("/api/subjects/algo").json()["title"] == "Algorithms"

        # Free-form discussion is allowed and leaves the one pending proposal intact.
        discussion = _send_edit_message(client, edit_id, "Does that title fit the scope?")
        assert discussion["proposal"]["id"] == proposal1["id"]
        after_discussion = client.get(f"/api/subject-edits/{edit_id}").json()
        assert after_discussion["revision"] == revision
        assert after_discussion["draft"]["subject"]["title"] == "Algorithms"
        assert [p["id"] for p in after_discussion["pending_proposals"]] == [proposal1["id"]]
        assert any(
            m["role"] == "assistant"
            and "Algorithms II fits the expanded scope." in m["content"]
            for m in after_discussion["messages"]
        )

        accepted = client.post(
            f"/api/subject-edits/{edit_id}/proposals/{proposal1['id']}/accept"
        )
        assert accepted.status_code == 200, accepted.text
        accepted_state = accepted.json()
        assert accepted_state["pending_proposals"] == []
        assert accepted_state["can_apply"] is True
        _finish_decision(client, model, accepted_state)

        # A second proposal can be made and declined after the first decision.
        second = _send_edit_message(client, edit_id, "Should cadence be short daily sessions?")
        proposal2 = second["proposal"]
        declined = client.post(
            f"/api/subject-edits/{edit_id}/proposals/{proposal2['id']}/decline"
        )
        assert declined.status_code == 200, declined.text
        before_apply = declined.json()
        assert before_apply["draft"]["subject"]["cadence"]["frequency"] == "weekly"
        _finish_decision(client, model, before_apply)

        applied = client.post(
            f"/api/subject-edits/{edit_id}/apply",
            json={"revision": before_apply["revision"], "review_fingerprint": before_apply["review_fingerprint"]},
        )
        assert applied.status_code == 200, applied.text
        body = applied.json()
        assert body["subject"]["title"] == "Algorithms II"
        assert client.get("/api/subjects/algo").json()["title"] == "Algorithms II"

        applied_state = client.get(f"/api/subject-edits/{edit_id}").json()
        assert applied_state["status"] == "applied"
        statuses = {p["id"]: p["status"] for p in applied_state["proposals"]}
        assert statuses[proposal1["id"]] == "accepted"
        assert statuses[proposal2["id"]] == "declined"
        assert applied_state["proposals"][0]["accepted_value"] == proposal1["value"]
        assert applied_state["proposals"][1]["summary"] == "Switch to short daily sessions."
        assert any(
            m["role"] == "user" and "Does that title fit the scope?" in m["content"]
            for m in applied_state["messages"]
        )
        assert any(
            m["role"] == "assistant" and "Algorithms II fits the expanded scope." in m["content"]
            for m in applied_state["messages"]
        )
        listed = client.get(
            "/api/subject-edits",
            params={"subject_id": "algo", "status": "completed"},
        ).json()
        assert any(item["edit_id"] == edit_id for item in listed)


def test_new_model_proposal_while_pending_is_repaired_without_replacing_pending(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(
        responses=[
            _proposal_response("subject", {"title": "Algorithms II"}, summary="First rename."),
            _proposal_response("subject", {"title": "Algorithms III"}, summary="Second rename."),
            json.dumps(
                {
                    "message": "Let's decide on the first rename before proposing another.",
                    "proposal": None,
                }
            ),
        ]
    )
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_with_curriculum(client)
        edit_id = _start_edit(client)["edit_id"]
        first = _send_edit_message(client, edit_id, "Rename to Algorithms II.")
        pending_id = first["proposal"]["id"]

        before_calls = len(model.recorded_messages)
        second = _send_edit_message(client, edit_id, "Actually rename it to Algorithms III.")
        assert len(model.recorded_messages) >= before_calls + 2
        feedback = _all_message_text(model.recorded_messages[before_calls + 1])
        assert "PENDING_PROPOSAL_DECISION_REQUIRED" in feedback
        assert second["proposal"]["id"] == pending_id
        state = client.get(f"/api/subject-edits/{edit_id}").json()
        assert [p["id"] for p in state["pending_proposals"]] == [pending_id]
        assert len([p for p in state["proposals"] if p["section"] == "subject"]) == 1
        assert state["draft"]["subject"]["title"] == "Algorithms"
        assert "repair_errors" in state and any(
            err["code"] == "PENDING_PROPOSAL_DECISION_REQUIRED"
            for err in state["repair_errors"]
        )


def test_new_subtopic_outcomes_required_and_repairs_while_legacy_empty_outcomes_stay_usable(
    temp_db_paths: dict[str, Path],
) -> None:
    legacy_topic_response = json.dumps(
        {
            "message": "Updated legacy topic metadata.",
            "proposal": {
                "section": "topic",
                "summary": "Rename the legacy topic.",
                "value": {"id": "legacy.topic", "title": "Renamed Legacy Topic"},
            },
        }
    )
    legacy_subtopic_response = json.dumps(
        {
            "message": "Updated legacy subtopic metadata.",
            "proposal": {
                "section": "subtopic",
                "topic_id": "legacy.topic",
                "summary": "Rename the legacy subtopic.",
                "value": {"id": "legacy.topic.sub", "title": "Renamed Legacy Subtopic"},
            },
        }
    )
    model = SequenceBuilderModel(
        responses=[legacy_topic_response, legacy_subtopic_response]
    )
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        assert client.post(
            "/api/subjects",
            json={
                "id": "legacy",
                "title": "Legacy Subject",
                "description": "Older Subject with empty legacy outcomes",
                "goal": {"purpose": "Keep old notes", "urgency": "low", "target_depth": "practical"},
                "cadence": {
                    "frequency": "weekly",
                    "target_session_minutes": 20,
                    "days_between_nudges": 7,
                },
                "milestones": [{"id": "base", "label": "Base", "default_level": 1.5}],
            },
        ).status_code == 201
        assert client.post(
            "/api/curriculum/topics",
            json={"id": "legacy.topic", "subject_id": "legacy", "title": "Legacy Topic", "order_index": 0},
        ).status_code == 201
        assert client.post(
            "/api/curriculum/subtopics",
            json={
                "id": "legacy.topic.sub",
                "subject_id": "legacy",
                "topic_id": "legacy.topic",
                "title": "Legacy Subtopic",
                "description": "Old",
                "outcomes": {},
            },
        ).status_code == 201

        edit_id = _start_edit(client, "legacy")["edit_id"]
        final = _send_edit_message(client, edit_id, "Rename the legacy topic.")
        accepted = client.post(
            f"/api/subject-edits/{edit_id}/proposals/{final['proposal']['id']}/accept"
        )
        assert accepted.status_code == 200, accepted.text
        staged = accepted.json()
        assert "subtopics" not in final["proposal"]["value"]
        assert staged["draft"]["topics"][0]["title"] == "Renamed Legacy Topic"
        assert [s["id"] for s in staged["draft"]["topics"][0]["subtopics"]] == [
            "legacy.topic.sub"
        ]
        assert staged["draft"]["topics"][0]["subtopics"][0]["outcomes"] == {}
        _finish_decision(client, model, staged)

        applied = client.post(
            f"/api/subject-edits/{edit_id}/apply",
            json={"revision": staged["revision"], "review_fingerprint": staged["review_fingerprint"]},
        )
        assert applied.status_code == 200, applied.text
        live = client.get("/api/subjects/legacy/curriculum").json()
        assert live["topics"][0]["title"] == "Renamed Legacy Topic"
        assert live["topics"][0]["subtopics"][0]["outcomes"] == {}
        assert live["topics"][0]["subtopics"][0]["description"] == "Old"

        # Renaming an existing legacy subtopic with empty outcomes is a repair,
        # not a trigger for blanket outcomes backfill; it remains valid and empty.
        edit2 = _start_edit(client, "legacy")["edit_id"]
        final2 = _send_edit_message(client, edit2, "Rename the legacy subtopic.")
        accepted2 = client.post(
            f"/api/subject-edits/{edit2}/proposals/{final2['proposal']['id']}/accept"
        )
        assert accepted2.status_code == 200, accepted2.text
        staged2 = accepted2.json()
        assert staged2["draft"]["topics"][0]["subtopics"][0]["title"] == "Renamed Legacy Subtopic"
        assert staged2["draft"]["topics"][0]["subtopics"][0]["outcomes"] == {}
        _finish_decision(client, model, staged2)
        applied2 = client.post(
            f"/api/subject-edits/{edit2}/apply",
            json={"revision": staged2["revision"], "review_fingerprint": staged2["review_fingerprint"]},
        )
        assert applied2.status_code == 200, applied2.text

    # New subtopic with missing outcomes is rejected with structured feedback and repaired.
    bad_new_subtopic = json.dumps(
        {
            "message": "Add DFS.",
            "proposal": {
                "section": "subtopic",
                "topic_id": "algo.graphs",
                "summary": "Add DFS after BFS.",
                "value": {
                    "id": "algo.graphs.dfs",
                    "title": "DFS",
                    "description": "Depth-first traversal",
                    "tier": "core",
                    "prerequisites": ["algo.graphs.bfs"],
                },
            },
        }
    )
    good_new_subtopic = json.dumps(
        {
            "message": "Add DFS with Intended Outcomes.",
            "proposal": {
                "section": "subtopic",
                "topic_id": "algo.graphs",
                "summary": "Add DFS after BFS.",
                "value": {
                    "id": "algo.graphs.dfs",
                    "title": "DFS",
                    "description": "Depth-first traversal",
                    "tier": "core",
                    "outcomes": {
                        "o1": "Explain how DFS explores a branch before backtracking.",
                        "o2": "Contrast DFS and BFS traversal order on a sample graph.",
                    },
                    "prerequisites": ["algo.graphs.bfs"],
                },
            },
        }
    )
    good_new_subtopic_sourced = json.dumps(
        {
            "message": "Add DFS with Intended Outcomes and a read source.",
            "proposal": {
                "section": "subtopic",
                "topic_id": "algo.graphs",
                "summary": "Add DFS after BFS.",
                "source_ids": ["WEB-GRAPH-SEARCH-NOTES"],
                "value": {
                    "id": "algo.graphs.dfs",
                    "title": "DFS",
                    "description": "Depth-first traversal",
                    "tier": "core",
                    "outcomes": {
                        "o1": "Explain how DFS explores a branch before backtracking.",
                        "o2": "Contrast DFS and BFS traversal order on a sample graph.",
                    },
                    "prerequisites": ["algo.graphs.bfs"],
                    "source_ids": ["WEB-GRAPH-SEARCH-NOTES"],
                },
            },
        }
    )
    model2 = SequenceBuilderModel(
        responses=[bad_new_subtopic, good_new_subtopic, good_new_subtopic_sourced]
    )
    app2 = _app_with_model(model2)
    with TestClient(app2) as client:
        _seed_search(client)
        _seed_subject_with_curriculum(client)
        edit_id = _start_edit(client)["edit_id"]
        resp = client.post(
            f"/api/subject-edits/{edit_id}/messages",
            json={
                "message": "Reorganize the Graphs topic to add a depth-first search subtopic.",
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        )
        assert resp.status_code == 200, resp.text
        final = next(
            data for name, data in _parse_sse(resp.text) if name == "final"
        )
        assert len(model2.recorded_messages) == 3
        feedback = _all_message_text(model2.recorded_messages[1])
        assert "OUTCOMES_REQUIRED" in feedback
        assert "outcomes" in feedback
        prompt = model2.recorded_messages[0][0].content
        assert "Intended Outcomes" in str(prompt)
        assert "affected subtopics" in str(prompt)
        assert "blanket" in str(prompt)
        proposal = final["proposal"]
        assert proposal["section"] == "subtopic"
        assert proposal["value"]["id"] == "algo.graphs.dfs"
        assert proposal["value"]["outcomes"]["o1"]
        state = client.get(f"/api/subject-edits/{edit_id}").json()
        assert any(
            err["code"] == "OUTCOMES_REQUIRED" for err in state["repair_errors"]
        )
        assert state["validation_errors"] == []
        accepted = client.post(
            f"/api/subject-edits/{edit_id}/proposals/{proposal['id']}/accept"
        )
        assert accepted.status_code == 200, accepted.text
        staged = accepted.json()
        new_sub = next(
            sub
            for sub in staged["draft"]["topics"][0]["subtopics"]
            if sub["id"] == "algo.graphs.dfs"
        )
        assert new_sub["outcomes"]["o1"].startswith("Explain how DFS")
        _finish_decision(client, model2, staged)
        applied = client.post(
            f"/api/subject-edits/{edit_id}/apply",
            json={"revision": staged["revision"], "review_fingerprint": staged["review_fingerprint"]},
        )
        assert applied.status_code == 200, applied.text
        live_tree = client.get("/api/subjects/algo/curriculum").json()
        live_sub = next(
            sub for sub in live_tree["topics"][0]["subtopics"] if sub["id"] == "algo.graphs.dfs"
        )
        assert live_sub["outcomes"]["o2"]


def test_discard_has_no_subject_mutation_or_handoff_entry_and_applied_handoff_is_bounded_dated_and_idempotent(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(responses=["{}"])
    app = _app_with_model(model, _grounded_transport(source_url="https://example.com/graphs"))
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        _seed_subject_with_curriculum(client)

        # Explicit discard ends without mutating the Subject or appending handoff history.
        discard_edit = _start_edit(client)
        discard_id = discard_edit["edit_id"]
        page = client.get(f"/api/subject-edits/{discard_id}").json()
        staged = client.patch(
            f"/api/subject-edits/{discard_id}",
            json={
                "revision": page["revision"],
                "section": "subject",
                "value": {"title": "Discard Me"},
            },
        )
        assert staged.status_code == 200, staged.text
        discarded = client.post(f"/api/subject-edits/{discard_id}/discard")
        assert discarded.status_code == 200, discarded.text
        assert discarded.json()["status"] == "discarded"
        assert client.get("/api/subjects/algo").json()["title"] == "Algorithms"
        assert client.get(f"/api/subject-edits/{discard_id}").json()["status"] == "discarded"
        assert any(
            item["edit_id"] == discard_id
            for item in client.get(
                "/api/subject-edits",
                params={"subject_id": "algo", "status": "completed"},
            ).json()
        )
        refused_apply = client.post(
            f"/api/subject-edits/{discard_id}/apply", json={"revision": 10}
        )
        assert refused_apply.status_code == 409, refused_apply.text
        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            row = con.execute(
                "SELECT status, handoff_json FROM subject_drafts WHERE id = ?",
                (discard_id,),
            ).fetchone()
            assert row["status"] == "discarded"
            handoff = json.loads(row["handoff_json"] or "{}")
            assert not handoff.get("applied_edits")

        # Apply a manual form diff plus an explicit lasting learner specification.
        edit1 = _start_edit(client)
        original_handoff = edit1["handoff"]
        original_created_at = original_handoff["created_at"]
        original_goal = original_handoff["goal"]
        edit1_id = edit1["edit_id"]
        _send_edit_message(
            client,
            edit1_id,
            "Always keep the subject title aligned with the main focus.",
        )
        page = client.get(f"/api/subject-edits/{edit1_id}").json()
        patched = client.patch(
            f"/api/subject-edits/{edit1_id}",
            json={
                "revision": page["revision"],
                "section": "subject",
                "value": {
                    "title": "Algorithms Focused",
                    "description": "Focused " + ("x" * 350),
                },
            },
        )
        assert patched.status_code == 200, patched.text
        reviewed = _research_edit(client, edit1_id)
        applied1 = client.post(
            f"/api/subject-edits/{edit1_id}/apply",
            json={"revision": reviewed["revision"], "review_fingerprint": reviewed["review_fingerprint"]},
        )
        assert applied1.status_code == 200, applied1.text
        handoff1 = applied1.json()["handoff"]
        assert handoff1["created_at"] == original_created_at
        assert handoff1["goal"] == original_goal
        assert len(handoff1["applied_edits"]) == 1
        summary1 = handoff1["applied_edits"][0]
        assert summary1["edit_id"] == edit1_id
        assert summary1["date"] and summary1["applied_at"].startswith("20")
        assert summary1["manual_form_change_count"] >= 2
        assert any(
            change["path"] == "subject.title"
            and change["after"] == "Algorithms Focused"
            and change["origin"] == "manual_form"
            for change in summary1["changes"]
        )
        assert any(
            "Always keep the subject title aligned" in spec
            for spec in summary1["learner_specifications"]
        )
        assert len(
            json.dumps(handoff1, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        ) <= 8000

        retry = client.post(
            f"/api/subject-edits/{edit1_id}/apply",
            json={"revision": reviewed["revision"]},
        )
        assert retry.status_code == 200, retry.text
        assert retry.json()["idempotent"] is True
        assert len(retry.json()["handoff"]["applied_edits"]) == 1

        # Seven more edits: keep up to the latest five raw summaries where they
        # fit, compact older into durable decisions, enforce latest spec wins,
        # preserve creation summary, and keep the whole handoff bounded ≤8000.
        latest_handoff = handoff1
        edit_ids = [edit1_id]
        for index in range(2, 9):
            edit = _start_edit(client)
            edit_id = edit["edit_id"]
            edit_ids.append(edit_id)
            message = (
                f"Always keep the subject title short and memorable (v{index})."
                if index == 8
                else f"Always keep the subject title aligned with the main focus (v{index})."
            )
            _send_edit_message(client, edit_id, message)
            page = client.get(f"/api/subject-edits/{edit_id}").json()
            patched = client.patch(
                f"/api/subject-edits/{edit_id}",
                json={
                    "revision": page["revision"],
                    "section": "subject",
                    "value": {
                        "title": f"Algorithms Focused {index}",
                        "description": f"Description {index} " + ("y" * 500),
                    },
                },
            )
            assert patched.status_code == 200, patched.text
            reviewed = _research_edit(client, edit_id)
            applied = client.post(
                f"/api/subject-edits/{edit_id}/apply",
                json={"revision": reviewed["revision"], "review_fingerprint": reviewed["review_fingerprint"]},
            )
            assert applied.status_code == 200, applied.text
            latest_handoff = applied.json()["handoff"]
            assert latest_handoff["created_at"] == original_created_at
            assert latest_handoff["goal"] == original_goal
            assert len(latest_handoff["applied_edits"]) <= 5
            serialized = json.dumps(
                latest_handoff,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            assert len(serialized) <= 8000
            assert latest_handoff["applied_edits"][-1]["edit_id"] == edit_id

        recent_ids = [s["edit_id"] for s in latest_handoff["applied_edits"]]
        assert edit_ids[-1] in recent_ids
        assert edit_ids[0] not in recent_ids
        assert latest_handoff["applied_edit_count"] == 8
        assert latest_handoff["durable_decisions"]
        serialized = json.dumps(
            latest_handoff, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        assert "v8" in serialized
        assert "v2" not in serialized
        assert "Algorithms Focused 8" in serialized
        assert latest_handoff["created_at"] == original_created_at
        assert latest_handoff["goal"] == original_goal
        persisted = client.get(f"/api/subject-edits/{edit_ids[-1]}/handoff").json()
        assert persisted["handoff"]["applied_edits"][-1]["edit_id"] == edit_ids[-1]


def test_new_subtopic_handoff_durable_decision_latest_wins_across_specs(
    temp_db_paths: dict[str, Path],
) -> None:
    # Covered by the bounded handoff test above for latest explicit instruction;
    # this focused check ensures the prompt does not request a separate Done When field.
    model = SequenceBuilderModel(responses=["{}"])
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_with_curriculum(client)
        edit_id = _start_edit(client)["edit_id"]
        _send_edit_message(client, edit_id, "What outcomes should a subtopic have?")
        system_prompt = str(model.recorded_messages[-1][0].content)
        assert "Intended Outcomes" in system_prompt
        assert "outcomes" in system_prompt
        assert "affected subtopics" in system_prompt
        assert "blanket" in system_prompt
        assert "do not add a separate" in system_prompt.lower()



def test_apply_rejects_new_subtopic_without_outcomes_and_section_alias_rejects_malformed_children(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(responses=["{}"])
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_with_curriculum(client)
        edit_id = _start_edit(client)["edit_id"]
        page = client.get(f"/api/subject-edits/{edit_id}").json()

        missing_outcomes = client.patch(
            f"/api/subject-edits/{edit_id}",
            json={
                "revision": page["revision"],
                "section": "subtopic",
                "value": {
                    "id": "algo.graphs.dfs",
                    "title": "DFS",
                    "description": "Depth-first traversal",
                    "tier": "core",
                    "prerequisites": ["algo.graphs.bfs"],
                },
            },
        )
        assert missing_outcomes.status_code == 200, missing_outcomes.text
        staged = missing_outcomes.json()
        bad_apply = client.post(
            f"/api/subject-edits/{edit_id}/apply",
            json={"revision": staged["revision"], "review_fingerprint": staged["review_fingerprint"]},
        )
        assert bad_apply.status_code == 400, bad_apply.text
        body = bad_apply.json()
        assert body["error"]["code"] == "EDIT_VALIDATION_ERROR"
        errors = body["validation_errors"]
        assert any(
            err["code"] == "OUTCOMES_REQUIRED"
            and "outcomes" in err["field"]
            and "o1" in err["message"]
            for err in errors
        )
        assert client.get("/api/subjects/algo/curriculum").json()["topics"][0]["subtopics"][-1]["id"] == "algo.graphs.extra"
        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            row = con.execute(
                "SELECT status, handoff_json FROM subject_drafts WHERE id = ?",
                (edit_id,),
            ).fetchone()
            assert row["status"] == "editing"
            assert not json.loads(row["handoff_json"] or "{}").get("applied_edits")

        # Section aliases are normalized before shape validation so malformed
        # child arrays cannot silently bypass checks and mutate the draft.
        before_bad_patch = client.get(f"/api/subject-edits/{edit_id}").json()
        malformed = client.patch(
            f"/api/subject-edits/{edit_id}",
            json={
                "revision": before_bad_patch["revision"],
                "section": "TOPIC",
                "value": {
                    "id": "algo.graphs",
                    "title": "Graph Theory",
                    "subtopics": ["algo.graphs.bfs", "algo.graphs.extra"],
                },
            },
        )
        assert malformed.status_code == 400, malformed.text
        payload = malformed.json()
        assert payload["error"]["code"] == "DRAFT_VALIDATION_ERROR"
        assert payload["error"]["field"] == "proposal.value.subtopics[0]"
        assert payload["validation_errors"][0]["code"] == "INVALID_TOPIC_SUBTOPICS"
        after_bad_patch = client.get(f"/api/subject-edits/{edit_id}").json()
        assert after_bad_patch["revision"] == before_bad_patch["revision"]
        assert after_bad_patch["draft"] == before_bad_patch["draft"]
        assert after_bad_patch["draft"]["topics"][0]["title"] == "Graphs"



def test_handoff_hard_cap_compacts_huge_legacy_base_preserves_origin_and_latest_decisions(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(responses=["{}"])
    app = _app_with_model(model, _grounded_transport(source_url="https://example.com/graphs"))
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        _seed_subject_with_curriculum(client)

        origin_id = "draft-origin-huge"
        origin_created_at = "2024-05-06T07:08:09Z"
        origin_handoff = {
            "draft_id": origin_id,
            "subject_id": "algo",
            "created_at": origin_created_at,
            "goal": {
                "purpose": "Original purpose " + ("G" * 12000),
                "urgency": "high",
                "target_depth": "deep",
            },
            "cadence": {
                "frequency": "weekly",
                "target_session_minutes": 30,
                "days_between_nudges": 7,
                "legacy_note": "N" * 9000,
            },
            "milestones": [
                {
                    "id": f"legacy-milestone-{index}",
                    "label": "Milestone " + ("M" * 2000),
                    "default_level": 1.5,
                }
                for index in range(20)
            ],
            "topics": [
                {
                    "id": f"legacy.topic.{index}",
                    "title": "Legacy Topic " + ("T" * 1500),
                    "subtopic_ids": [f"legacy.topic.{index}.sub"],
                }
                for index in range(40)
            ],
            "sources": [
                {
                    "id": "SRC-GRAPHS" if index == 0 else f"LEGACY-SRC-{index}",
                    "title": "Legacy Source " + ("S" * 1500),
                    "url": f"https://example.com/legacy/{index}/" + ("u" * 1500),
                    "read": index == 0,
                    "authority_type": "reference",
                    "evidence_quality": "reference",
                }
                for index in range(40)
            ],
            "accepted_recommendations": [
                {
                    "section": "subject",
                    "field_key": "subject.goal",
                    "summary": "Creation recommendation " + ("Q" * 2500),
                    "accepted_value": {"purpose": "Recommended " + ("A" * 4000)},
                    "source_ids": ["SRC-GRAPHS"],
                    "source_provenance": [
                        {
                            "id": "SRC-GRAPHS",
                            "title": "Legacy Source",
                            "url": "https://example.com/graphs",
                            "excerpt": "Evidence " + ("E" * 4000),
                        }
                    ],
                }
                for _ in range(6)
            ],
            "legacy_unbounded": {
                "blob": "Z" * 12000,
                "rows": [{"key": f"row-{i}", "value": "V" * 1200} for i in range(60)],
            },
            "durable_decisions": [
                {
                    "key": f"legacy.bulk.{index}",
                    "decision": f"Old bulk decision {index} " + ("B" * 400),
                    "applied_at": "2024-05-06T07:08:09Z",
                    "edit_id": f"legacy-edit-{index}",
                }
                for index in range(60)
            ]
            + [
                {
                    "key": "spec:subject.title",
                    "decision": "Old title preference that the newest explicit instruction supersedes.",
                    "applied_at": "2024-05-06T07:08:09Z",
                    "edit_id": "legacy-edit-title",
                }
            ],
            "applied_edits": [
                {
                    "edit_id": "legacy-applied-edit",
                    "applied_at": "2024-05-06T07:08:09Z",
                    "date": "2024-05-06",
                    "summary": "Legacy applied edit summary.",
                    "change_count": 1,
                    "manual_form_change_count": 1,
                    "changes": [
                        {
                            "kind": "subject",
                            "action": "updated",
                            "origin": "manual_form",
                            "path": "subject.description",
                            "before": "Old",
                            "after": "Legacy",
                        }
                    ],
                    "learner_specifications": [],
                }
            ],
            "applied_edit_count": 7,
            "handoff_capped": False,
        }
        origin_raw_json = json.dumps(origin_handoff, ensure_ascii=False)
        assert len(origin_raw_json) > _HANDOFF_MAX_CHARS * 10
        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            with con:
                con.execute(
                    """
                    INSERT INTO subject_drafts (
                        id, thread_id, status, revision, draft_json, research_json,
                        handoff_json, created_subject_id, provider_id, model_id,
                        created_at, updated_at, created_subject_at
                    ) VALUES (?, ?, 'created', 1, '{}', '{}', ?, 'algo', NULL, NULL, ?, ?, ?)
                    """,
                    (
                        origin_id,
                        origin_id,
                        origin_raw_json,
                        origin_created_at,
                        "2030-01-01T00:00:00Z",
                        origin_created_at,
                    ),
                )

        edit_id = _start_edit(client)["edit_id"]
        latest_rule_text = ""
        for index in range(45):
            latest_rule_text = (
                f"Always preserve rule {index:03d} while keeping this study preference stable: "
                + ("focused practice " * 12)
            )
            _send_edit_message(client, edit_id, latest_rule_text)
        page = client.get(f"/api/subject-edits/{edit_id}").json()
        assert (
            sum(
                len(str(message.get("content") or ""))
                for message in page["messages"]
                if message.get("role") == "user"
            )
            > 8000
        )
        patched = client.patch(
            f"/api/subject-edits/{edit_id}",
            json={
                "revision": page["revision"],
                "section": "subject",
                "value": {
                    "title": "Algorithms Handoff Cap",
                    "description": "Long latest applied edit entry " + ("D" * 800),
                },
            },
        )
        assert patched.status_code == 200, patched.text
        staged = _research_edit(client, edit_id)
        applied = client.post(
            f"/api/subject-edits/{edit_id}/apply",
            json={"revision": staged["revision"], "review_fingerprint": staged["review_fingerprint"]},
        )
        assert applied.status_code == 200, applied.text
        handoff = applied.json()["handoff"]
        assert handoff is not None

        # Production sorted/ensure_ascii size function and common canonical
        # serializations all include final metadata/counters and stay <= 8000.
        assert _HANDOFF_MAX_CHARS == 8000
        assert handoff["handoff_capped"] is True
        assert handoff["applied_edit_count"] == 8
        assert _handoff_size(handoff) <= 8000
        assert (
            len(
                json.dumps(
                    handoff,
                    ensure_ascii=True,
                    sort_keys=True,
                    separators=(",", ":"),
                )
            )
            <= 8000
        )
        assert (
            len(json.dumps(handoff, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
            <= 8000
        )

        # Creation identity stays exact, while the huge base is structurally
        # compacted and points back to the untouched originating draft.
        assert handoff["subject_id"] == "algo"
        assert handoff["draft_id"] == origin_id
        assert handoff["origin_draft_id"] == origin_id
        assert handoff["created_at"] == origin_created_at
        assert handoff["creation_summary_compacted"] is True
        assert "goal" in handoff and handoff["goal"]
        assert "sources" in handoff and "topics" in handoff

        # Latest applied edit remains as a dated compact line, even though the
        # latest entry itself started much longer than the cap.
        latest = handoff["applied_edits"][-1]
        assert latest["edit_id"] == edit_id
        assert latest["date"] == latest["applied_at"][:10]
        assert latest["summary"]
        assert latest["change_count"] >= 2
        assert latest["manual_form_change_count"] >= 2

        # Newest explicit learner decision survives ahead of old bulk.
        serialized = json.dumps(handoff, ensure_ascii=True, sort_keys=True)
        assert "Always preserve rule 044" in serialized
        assert any(
            entry.get("edit_id") == edit_id
            and str(entry.get("key") or "").startswith("spec:")
            and "Always preserve rule 044" in str(entry.get("decision") or "")
            for entry in handoff["durable_decisions"]
        )
        assert not any(
            str(entry.get("key") or "").startswith("legacy.bulk.")
            for entry in handoff["durable_decisions"]
        )

        # Raw original creation handoff stays byte-for-byte intact in the
        # originating draft row; only the edit session stores the bounded copy.
        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            origin_row = con.execute(
                "SELECT handoff_json FROM subject_drafts WHERE id = ?", (origin_id,)
            ).fetchone()
            edit_row = con.execute(
                "SELECT handoff_json FROM subject_drafts WHERE id = ?", (edit_id,)
            ).fetchone()
            assert origin_row["handoff_json"] == origin_raw_json
            assert json.loads(origin_row["handoff_json"]) == origin_handoff
            assert len(edit_row["handoff_json"]) <= 8000
            assert json.loads(edit_row["handoff_json"]) == handoff
        persisted = client.get(f"/api/subject-edits/{edit_id}/handoff").json()
        assert persisted["handoff"] == handoff
        assert _handoff_size(persisted["handoff"]) <= 8000

        # The full learner-facing audit remains in the stored edit session even
        # though the compact handoff representation is bounded.
        audit_state = client.get(f"/api/subject-edits/{edit_id}").json()
        assert (
            sum(1 for m in audit_state["messages"] if m.get("role") == "user")
            >= 45
        )
        assert any(
            "Always preserve rule 044" in str(m.get("content") or "")
            for m in audit_state["messages"]
        )


def _seed_read_source_handoff(db_path: Path) -> None:
    ts = "2026-01-01T00:00:00Z"
    handoff = {
        "draft_id": "draft-origin-read",
        "subject_id": "algo",
        "created_at": ts,
        "goal": {"purpose": "Pass interviews", "urgency": "high", "target_depth": "deep"},
        "cadence": {"frequency": "weekly", "target_session_minutes": 30, "days_between_nudges": 7},
        "milestones": [{"id": "base", "label": "Base", "default_level": 1.5}],
        "topics": [
            {
                "id": "algo.graphs",
                "title": "Graphs",
                "subtopic_ids": ["algo.graphs.bfs", "algo.graphs.extra"],
            }
        ],
        "accepted_recommendations": [],
        "sources": [
            {
                "id": "SRC-GRAPHS",
                "title": "Graph Notes",
                "url": "https://example.com/graphs",
                "read": True,
                "authority_type": "reference",
                "evidence_quality": "reference",
            }
        ],
    }
    research = {
        "read_sources": [
            {
                "source_id": "SRC-GRAPHS",
                "id": "SRC-GRAPHS",
                "title": "Graph Notes",
                "url": "https://example.com/graphs",
                "excerpt": "Graph read evidence.",
            }
        ]
    }
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute(
                """
                INSERT INTO subject_drafts (
                    id, thread_id, status, revision, draft_json, research_json,
                    handoff_json, created_subject_id, provider_id, model_id,
                    created_at, updated_at, created_subject_at
                ) VALUES (?, ?, 'created', 1, '{}', ?, ?, 'algo', NULL, NULL, ?, ?, ?)
                """,
                (
                    "draft-origin-read",
                    "draft-origin-read",
                    json.dumps(research),
                    json.dumps(handoff),
                    ts,
                    ts,
                    ts,
                ),
            )


def test_edit_source_id_rename_preserves_references_read_evidence_and_reloads(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(responses=["{}"])
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_with_curriculum(client)
        _seed_read_source_handoff(temp_db_paths["workbench_db"])
        edit = _start_edit(client)
        edit_id = edit["edit_id"]
        page = client.get(f"/api/subject-edits/{edit_id}").json()
        assert page["draft"]["sources"][0]["id"] == "SRC-GRAPHS"
        assert page["draft"]["sources"][0]["read"] is True
        assert [
            str(item.get("source_id") or item.get("id"))
            for item in page["read_sources"]
        ] == ["SRC-GRAPHS"]
        assert page["grounding_ready"] is True
        assert page["search_primary_ok"] is True
        original_read = page["read_sources"][0]

        doc = json.loads(json.dumps(page["draft"]))
        doc["sources"][0]["id"] = "SRC-GRAPHS-RENAMED"
        doc["sources"][0].pop("read", None)
        patched = client.patch(
            f"/api/subject-edits/{edit_id}",
            json={"revision": page["revision"], "draft": doc},
        )
        assert patched.status_code == 200, patched.text
        state = patched.json()
        assert state["revision"] == page["revision"] + 1
        assert state["draft"]["sources"][0]["id"] == "SRC-GRAPHS-RENAMED"
        assert state["draft"]["sources"][0]["read"] is True
        for subtopic in state["draft"]["topics"][0]["subtopics"]:
            assert subtopic["source_ids"] == ["SRC-GRAPHS-RENAMED"]
        assert [
            str(item.get("source_id") or item.get("id"))
            for item in state["read_sources"]
        ] == ["SRC-GRAPHS-RENAMED"]
        assert state["read_sources"][0]["excerpt"] == original_read["excerpt"]
        assert state["grounding_ready"] is True
        assert state["search_primary_ok"] is True
        assert state["research"]["read_sources"][0]["source_id"] == "SRC-GRAPHS-RENAMED"

        reloaded = client.get(f"/api/subject-edits/{edit_id}").json()
        assert reloaded["draft"] == state["draft"]
        assert reloaded["read_sources"] == state["read_sources"]

        applied = client.post(
            f"/api/subject-edits/{edit_id}/apply",
            json={"revision": state["revision"], "review_fingerprint": state["review_fingerprint"]},
        )
        assert applied.status_code == 200, applied.text
        live_tree = client.get("/api/subjects/algo/curriculum").json()
        for subtopic in live_tree["topics"][0]["subtopics"]:
            assert subtopic["source_ids"] == ["SRC-GRAPHS-RENAMED"]
        live_sources = client.get("/api/subjects/algo/sources").json()
        assert any(src["id"] == "SRC-GRAPHS-RENAMED" for src in live_sources)

        # Applied edit read provenance is available to a linked Resource.
        resource = client.post(
            "/api/subjects/algo/resources",
            json={
                "source_id": "SRC-GRAPHS-RENAMED",
                "kind": "knowledge",
                "annotation": "Graph evidence.",
            },
        )
        assert resource.status_code == 201, resource.text
        resource_body = resource.json()
        assert resource_body["read_excerpt"] == "Graph read evidence."
        assert resource_body["read_excerpt_fetched_at"]


def test_unrelated_edits_preserve_verified_resource_excerpts_across_shared_subjects_and_tasks(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(
        responses=[
            _proposal_response(
                "subject",
                {"title": "Other Renamed"},
                summary="Rename the other Subject.",
            ),
            _proposal_response(
                "subject",
                {"title": "Algorithms II"},
                summary="Rename Algorithms.",
            ),
        ]
    )
    app = _app_with_model(
        model,
        _grounded_transport("Graphs store edges and vertices."),
    )
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_with_curriculum(client)
        assert client.post(
            "/api/subjects",
            json={"id": "other", "title": "Other", "description": "Other subject"},
        ).status_code == 201
        attached = client.post(
            "/api/subjects/other/sources",
            json={"id": "SRC-GRAPHS", "attach_existing": True},
        )
        assert attached.status_code == 201, attached.text

        resource_a = client.post(
            "/api/subjects/algo/resources",
            json={
                "source_id": "SRC-GRAPHS",
                "kind": "knowledge",
                "annotation": "Graph notes.",
            },
        )
        assert resource_a.status_code == 201, resource_a.text
        resource_a_id = resource_a.json()["id"]
        read = client.post(f"/api/subjects/algo/resources/{resource_a_id}/read")
        assert read.status_code == 200, read.text
        excerpt = read.json()["read_excerpt"]
        assert "Graphs store edges and vertices." in excerpt
        fetched_at = read.json()["read_excerpt_fetched_at"]
        checksum = read.json()["read_excerpt_checksum"]

        resource_b = client.post(
            "/api/subjects/other/resources",
            json={
                "source_id": "SRC-GRAPHS",
                "kind": "knowledge",
                "annotation": "Other notes.",
            },
        )
        assert resource_b.status_code == 201, resource_b.text
        resource_b_id = resource_b.json()["id"]
        assert resource_b.json()["read_excerpt"] == excerpt
        assert resource_b.json()["read_excerpt_fetched_at"] == fetched_at
        assert resource_b.json()["read_excerpt_checksum"] == checksum

        # An unrelated edit in the other Subject has no read record for SRC-GRAPHS.
        edit_b = _start_edit(client, subject_id="other")
        final_b = _send_edit_message(
            client, edit_b["edit_id"], "Rename this Subject to Other Renamed."
        )
        accepted_b = client.post(
            f"/api/subject-edits/{edit_b['edit_id']}/proposals/"
            f"{final_b['proposal']['id']}/accept"
        )
        assert accepted_b.status_code == 200, accepted_b.text
        _finish_decision(client, model, accepted_b.json())
        applied_b = client.post(
            f"/api/subject-edits/{edit_b['edit_id']}/apply",
            json={"revision": accepted_b.json()["revision"], "review_fingerprint": accepted_b.json()["review_fingerprint"]},
        )
        assert applied_b.status_code == 200, applied_b.text
        for subject_id, resource_id in (("algo", resource_a_id), ("other", resource_b_id)):
            preserved = client.get(
                f"/api/subjects/{subject_id}/resources/{resource_id}"
            ).json()
            assert preserved["read_excerpt"] == excerpt
            assert preserved["read_excerpt_fetched_at"] == fetched_at
            assert preserved["read_excerpt_checksum"] == checksum

        # An unrelated edit in the originating Subject also preserves both excerpts.
        edit_a = _start_edit(client, subject_id="algo")
        final_a = _send_edit_message(
            client, edit_a["edit_id"], "Rename this Subject to Algorithms II."
        )
        accepted_a = client.post(
            f"/api/subject-edits/{edit_a['edit_id']}/proposals/"
            f"{final_a['proposal']['id']}/accept"
        )
        assert accepted_a.status_code == 200, accepted_a.text
        _finish_decision(client, model, accepted_a.json())
        applied_a = client.post(
            f"/api/subject-edits/{edit_a['edit_id']}/apply",
            json={"revision": accepted_a.json()["revision"], "review_fingerprint": accepted_a.json()["review_fingerprint"]},
        )
        assert applied_a.status_code == 200, applied_a.text
        for subject_id, resource_id in (("algo", resource_a_id), ("other", resource_b_id)):
            preserved = client.get(
                f"/api/subjects/{subject_id}/resources/{resource_id}"
            ).json()
            assert preserved["read_excerpt"] == excerpt
            assert preserved["read_excerpt_fetched_at"] == fetched_at
            assert preserved["read_excerpt_checksum"] == checksum


def test_edit_changed_active_source_location_requires_new_verified_read(
    temp_db_paths: dict[str, Path],
) -> None:
    moved_url = "https://example.com/graphs-moved"

    def external(request):
        if request.url.host == "api.tavily.com":
            return httpx.Response(200, json={"results": [{
                "title": "Graph Notes", "url": moved_url, "content": "Graph algorithms and traversal.",
            }]})
        excerpt = (
            "Graph traversal uses a queue in breadth-first search."
            if str(request.url) == moved_url else "Graphs store edges and vertices."
        )
        return httpx.Response(200, headers={"content-type": "text/html"}, text=f"<html><body>{excerpt}</body></html>")

    app = _app_with_model(SequenceBuilderModel(responses=["{}"]), httpx.MockTransport(external))
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        _seed_subject_with_curriculum(client)
        resource = client.post(
            "/api/subjects/algo/resources",
            json={
                "source_id": "SRC-GRAPHS",
                "kind": "knowledge",
                "annotation": "Graph notes.",
            },
        )
        assert resource.status_code == 201, resource.text
        resource_id = resource.json()["id"]
        read = client.post(f"/api/subjects/algo/resources/{resource_id}/read")
        assert read.status_code == 200, read.text
        assert read.json()["read_excerpt"]

        edit = _start_edit(client)
        page = client.get(f"/api/subject-edits/{edit['edit_id']}").json()
        doc = json.loads(json.dumps(page["draft"]))
        source = next(src for src in doc["sources"] if src["id"] == "SRC-GRAPHS")
        source["url"] = moved_url
        patched = client.patch(
            f"/api/subject-edits/{edit['edit_id']}",
            json={"revision": page["revision"], "draft": doc},
        )
        assert patched.status_code == 200, patched.text
        state = patched.json()
        url = f"/api/subject-edits/{edit['edit_id']}"
        blocked = client.post(
            f"{url}/apply", json={"revision": state["revision"], "review_fingerprint": state["review_fingerprint"]},
        )
        assert blocked.json()["error"]["code"] == "GROUNDING_REQUIRED"
        assert client.get(f"/api/subjects/algo/resources/{resource_id}").json()["read_excerpt"] == read.json()["read_excerpt"]
        refreshed = client.post(f"{url}/research")
        assert refreshed.status_code == 200, refreshed.text
        reviewed = refreshed.json()
        applied = client.post(f"{url}/apply", json={
            "revision": reviewed["revision"], "review_fingerprint": reviewed["review_fingerprint"],
        })
        assert applied.status_code == 200, applied.text

        live_source = next(
            src
            for src in client.get("/api/subjects/algo/sources").json()
            if src["id"] == "SRC-GRAPHS"
        )
        assert live_source["url"] == moved_url
        verified = client.get(f"/api/subjects/algo/resources/{resource_id}").json()
        assert "Graph traversal uses a queue" in verified["read_excerpt"]
        assert verified["read_excerpt_checksum"] != read.json()["read_excerpt_checksum"]


def test_edit_patch_rejects_invalid_and_duplicate_source_ids_without_mutation(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(responses=["{}"])
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_with_curriculum(client)
        edit = _start_edit(client)
        edit_id = edit["edit_id"]
        before = client.get(f"/api/subject-edits/{edit_id}").json()

        duplicate_doc = json.loads(json.dumps(before["draft"]))
        duplicate_doc["sources"].append(dict(duplicate_doc["sources"][0]))
        duplicate = client.patch(
            f"/api/subject-edits/{edit_id}",
            json={"revision": before["revision"], "draft": duplicate_doc},
        )
        assert duplicate.status_code == 400, duplicate.text
        assert duplicate.json()["error"]["code"] == "DRAFT_VALIDATION_ERROR"
        assert any(
            err["code"] == "DUPLICATE_SOURCE_ID"
            for err in duplicate.json()["validation_errors"]
        )
        assert client.get(f"/api/subject-edits/{edit_id}").json() == before

        blank_doc = json.loads(json.dumps(before["draft"]))
        blank_doc["sources"][0]["id"] = ""
        blank = client.patch(
            f"/api/subject-edits/{edit_id}",
            json={"revision": before["revision"], "draft": blank_doc},
        )
        assert blank.status_code == 400, blank.text
        assert blank.json()["error"]["code"] == "DRAFT_VALIDATION_ERROR"
        assert any(
            err["code"] == "SOURCE_ID_REQUIRED"
            for err in blank.json()["validation_errors"]
        )
        assert client.get(f"/api/subject-edits/{edit_id}").json() == before


def test_edit_patch_rejects_source_id_linked_to_another_subject_without_mutation(
    temp_db_paths: dict[str, Path],
) -> None:
    app = _app_with_model(SequenceBuilderModel(responses=["{}"]))
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_with_curriculum(client)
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
                "id": "OTHER-SRC",
                "title": "Other source",
                "url": "https://example.com/other",
                "authority_type": "reference",
                "evidence_quality": "reference",
            },
        ).status_code == 201
        edit_id = _start_edit(client)["edit_id"]
        before = client.get(f"/api/subject-edits/{edit_id}").json()
        doc = json.loads(json.dumps(before["draft"]))
        doc["sources"][0]["id"] = "OTHER-SRC"
        patched = client.patch(
            f"/api/subject-edits/{edit_id}",
            json={"revision": before["revision"], "draft": doc},
        )
        assert patched.status_code == 400, patched.text
        assert patched.json()["error"]["code"] == "DRAFT_VALIDATION_ERROR"
        assert any(
            err["code"] == "SOURCE_ID_CONFLICT"
            for err in patched.json()["validation_errors"]
        )
        assert client.get(f"/api/subject-edits/{edit_id}").json() == before


def test_discard_edit_then_fresh_edit_starts_from_latest_live_subject_with_blank_chat(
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
        final = _send_edit_message(client, edit_id, "Rename this subject to Staged Title.")
        staged = client.post(
            f"/api/subject-edits/{edit_id}/proposals/{final['proposal']['id']}/accept"
        ).json()
        assert staged["draft"]["subject"]["title"] == "Staged Title"
        assert staged["messages"]

        # The live Subject changes elsewhere; discard preserves it and fresh edit seeds that state.
        changed = client.patch("/api/subjects/algo", json={"title": "Live Renamed"})
        assert changed.status_code == 200, changed.text
        discarded = client.post(f"/api/subject-edits/{edit_id}/discard")
        assert discarded.status_code == 200, discarded.text
        assert discarded.json()["status"] == "discarded"
        assert discarded.json()["pending_proposals"] == []
        assert client.get("/api/subjects/algo").json()["title"] == "Live Renamed"
        refused = client.post(
            f"/api/subject-edits/{edit_id}/apply",
            json={"revision": staged["revision"], "review_fingerprint": staged["review_fingerprint"]},
        )
        assert refused.status_code == 409, refused.text
        assert client.get("/api/subjects/algo").json()["title"] == "Live Renamed"
        assert client.post(f"/api/subject-edits/{edit_id}/discard").status_code == 200
        assert any(
            item["edit_id"] == edit_id
            and item["status"] == "discarded"
            for item in client.get(
                "/api/subject-edits",
                params={"subject_id": "algo", "status": "completed"},
            ).json()
        )

        fresh = client.post("/api/subject-edits", json={"subject_id": "algo"})
        assert fresh.status_code == 201, fresh.text
        fresh_body = fresh.json()
        assert fresh_body["edit_id"] != edit_id
        assert fresh_body["status"] == "editing"
        assert fresh_body["draft"]["subject"]["title"] == "Live Renamed"
        assert fresh_body["messages"] == []
        assert fresh_body["proposals"] == []
        assert fresh_body["diff"]["has_changes"] is False
        active = client.get(
            "/api/subject-edits",
            params={"subject_id": "algo", "status": "editing"},
        ).json()
        assert [item["edit_id"] for item in active] == [fresh_body["edit_id"]]


def test_discard_edit_failure_rolls_back_and_preserves_editable_work_for_retry(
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
        final = _send_edit_message(client, edit_id, "Rename this subject to Staged Title.")
        staged = client.post(
            f"/api/subject-edits/{edit_id}/proposals/{final['proposal']['id']}/accept"
        ).json()
        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            with con:
                con.execute(
                    """
                    CREATE TRIGGER fail_edit_discard
                    BEFORE UPDATE OF status ON subject_drafts
                    WHEN NEW.status = 'discarded'
                    BEGIN
                        SELECT RAISE(ABORT, 'edit discard exploded');
                    END
                    """
                )
        failed = client.post(f"/api/subject-edits/{edit_id}/discard")
        assert failed.status_code == 500, failed.text
        assert failed.json()["error"]["code"] == "EDIT_DISCARD_FAILED"
        retained = client.get(f"/api/subject-edits/{edit_id}").json()
        assert retained["status"] == "editing"
        assert retained["revision"] == staged["revision"]
        assert retained["pending_proposals"] == []
        assert len(retained["proposals"]) == 1
        assert retained["proposals"][0]["status"] == "accepted"
        assert client.get("/api/subjects/algo").json()["title"] == "Algorithms"

        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            with con:
                con.execute("DROP TRIGGER fail_edit_discard")
        retried = client.post(f"/api/subject-edits/{edit_id}/discard")
        assert retried.status_code == 200, retried.text
        assert retried.json()["status"] == "discarded"
        assert client.get("/api/subjects/algo").json()["title"] == "Algorithms"


def test_edit_draft_mission_fields_preserve_scope_proof_and_apply_to_subject(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(responses=["{}"])
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_with_curriculum(client)
        _seed_read_source_handoff(temp_db_paths["workbench_db"])
        edit = _start_edit(client)
        edit_id = edit["edit_id"]
        page = client.get(f"/api/subject-edits/{edit_id}").json()
        assert page["draft"]["subject"]["goal"]["why"] == "Pass interviews"
        assert page["grounding_ready"] is True

        doc = json.loads(json.dumps(page["draft"]))
        goal = doc["subject"]["goal"]
        goal["success_looks_like"] = ["Explain graph traversal trade-offs"]
        goal["constraints"] = ["Study in the evening"]
        goal["out_of_scope"] = ["Rust compiler internals"]
        goal["urgency"] = "low"
        goal["custom_key"] = "edit-keep"
        goal["nested_extension"] = {"source": "edit", "order": 3}
        patched = client.patch(
            f"/api/subject-edits/{edit_id}",
            json={"revision": page["revision"], "draft": doc},
        )
        assert patched.status_code == 200, patched.text
        state = patched.json()
        saved_goal = state["draft"]["subject"]["goal"]
        assert saved_goal["why"] == "Pass interviews"
        assert saved_goal["purpose"] == "Pass interviews"
        assert saved_goal["success_looks_like"] == ["Explain graph traversal trade-offs"]
        assert saved_goal["constraints"] == ["Study in the evening"]
        assert saved_goal["out_of_scope"] == ["Rust compiler internals"]
        assert saved_goal["urgency"] == "low"
        assert saved_goal["custom_key"] == "edit-keep"
        assert saved_goal["nested_extension"] == {"source": "edit", "order": 3}
        # Mission bullets and scheduling fields are not keyed-search scope inputs.
        assert state["grounding_ready"] is True
        assert state["search_primary_ok"] is True

        applied = client.post(
            f"/api/subject-edits/{edit_id}/apply",
            json={"revision": state["revision"], "review_fingerprint": state["review_fingerprint"]},
        )
        assert applied.status_code == 200, applied.text
        live = client.get("/api/subjects/algo").json()
        assert live["goal"]["why"] == "Pass interviews"
        assert live["goal"]["success_looks_like"] == ["Explain graph traversal trade-offs"]
        assert live["goal"]["constraints"] == ["Study in the evening"]
        assert live["goal"]["out_of_scope"] == ["Rust compiler internals"]
        assert live["goal"]["urgency"] == "low"
        assert live["goal"]["target_depth"] == "deep"
        assert live["goal"]["custom_key"] == "edit-keep"
        assert live["goal"]["nested_extension"] == {"source": "edit", "order": 3}

        # Changing Mission Why is a scope input and must invalidate keyed proof.
        edit2 = _start_edit(client)
        page2 = client.get(f"/api/subject-edits/{edit2['edit_id']}").json()
        doc2 = json.loads(json.dumps(page2["draft"]))
        doc2["subject"]["goal"]["why"] = "Lead backend architecture"
        doc2["subject"]["goal"]["purpose"] = "Lead backend architecture"
        changed = client.patch(
            f"/api/subject-edits/{edit2['edit_id']}",
            json={"revision": page2["revision"], "draft": doc2},
        )
        assert changed.status_code == 200, changed.text
        changed_state = changed.json()
        assert changed_state["draft"]["subject"]["goal"]["why"] == "Lead backend architecture"
        assert changed_state["draft"]["subject"]["goal"]["purpose"] == "Lead backend architecture"
        assert changed_state["grounding_ready"] is False
        assert changed_state["search_primary_ok"] is False


def test_edit_draft_confirmed_mission_change_links_learning_record_only_on_apply_once(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(responses=["{}"])
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_with_curriculum(client)
        _seed_read_source_handoff(temp_db_paths["workbench_db"])
        edit = _start_edit(client)
        edit_id = edit["edit_id"]
        page = client.get(f"/api/subject-edits/{edit_id}").json()
        doc = json.loads(json.dumps(page["draft"]))
        goal = doc["subject"]["goal"]
        goal["success_looks_like"] = ["Explain graph traversal trade-offs"]
        goal["constraints"] = ["Study in the evening"]
        goal["out_of_scope"] = ["Rust compiler internals"]
        patched = client.patch(
            f"/api/subject-edits/{edit_id}",
            json={"revision": page["revision"], "draft": doc},
        )
        assert patched.status_code == 200, patched.text
        state = patched.json()
        assert client.get("/api/subjects/algo/learning-records").json() == []
        unreviewed = client.post(f"/api/subject-edits/{edit_id}/apply")
        assert unreviewed.status_code == 409, unreviewed.text
        assert unreviewed.json()["error"]["code"] == "DRAFT_REVISION_REQUIRED"
        assert client.get("/api/subjects/algo/learning-records").json() == []

        missing_fingerprint = client.post(
            f"/api/subject-edits/{edit_id}/apply", json={"revision": state["revision"]},
        )
        assert missing_fingerprint.status_code == 409, missing_fingerprint.text
        assert missing_fingerprint.json()["error"]["code"] == "EDIT_REVIEW_REQUIRED"
        assert client.get("/api/subjects/algo").json()["goal"]["success_looks_like"] == []
        assert client.get("/api/subjects/algo/learning-records").json() == []

        # Applying the reviewed Mission edit creates its linked record atomically.
        applied = client.post(
            f"/api/subject-edits/{edit_id}/apply",
            json={"revision": state["revision"], "review_fingerprint": state["review_fingerprint"]},
        )
        assert applied.status_code == 200, applied.text
        records = client.get("/api/subjects/algo/learning-records").json()
        assert len(records) == 1
        record = records[0]
        assert record["record_number"] == 1
        assert record["record_type"] == "mission_change"
        assert record["source"] == "mission_change"
        assert record["author"] == "mission_flow"
        assert record["status"] == "active"
        assert record["supersedes_id"] is None
        assert record["provenance"]["flow"] == "subject_edit"
        assert record["provenance"]["edit_id"] == edit_id
        assert record["data"]["flow"] == "subject_edit"
        assert record["data"]["edit_id"] == edit_id
        assert record["data"]["mission"]["success_looks_like"] == [
            "Explain graph traversal trade-offs"
        ]
        assert record["data"]["mission"]["constraints"] == ["Study in the evening"]
        assert record["data"]["mission"]["out_of_scope"] == ["Rust compiler internals"]
        assert record["data"]["mission"]["why"] == "Pass interviews"
        assert record["data"]["previous_mission"]["success_looks_like"] == []
        assert "Explain graph traversal trade-offs" in record["data"]["mission_markdown"]

        # Retrying Apply is idempotent and never creates a duplicate record.
        retry = client.post(
            f"/api/subject-edits/{edit_id}/apply",
            json={"revision": state["revision"]},
        )
        assert retry.status_code == 200, retry.text
        assert retry.json()["idempotent"] is True
        assert [r["record_number"] for r in client.get("/api/subjects/algo/learning-records").json()] == [1]


def test_non_mission_subject_edit_does_not_create_learning_record(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(
        responses=[
            _proposal_response(
                "subject",
                {"title": "Algorithms II"},
                summary="Rename the Subject.",
            )
        ]
    )
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_with_curriculum(client)
        edit = _start_edit(client)
        edit_id = edit["edit_id"]
        final = _send_edit_message(client, edit_id, "Rename the subject.")
        accepted = client.post(
            f"/api/subject-edits/{edit_id}/proposals/{final['proposal']['id']}/accept"
        )
        assert accepted.status_code == 200, accepted.text
        _finish_decision(client, model, accepted.json())
        applied = client.post(
            f"/api/subject-edits/{edit_id}/apply",
            json={"revision": accepted.json()["revision"], "review_fingerprint": accepted.json()["review_fingerprint"]},
        )
        assert applied.status_code == 200, applied.text
        assert applied.json()["subject"]["title"] == "Algorithms II"
        assert client.get("/api/subjects/algo/learning-records").json() == []


@pytest.mark.parametrize("failure", ["ABORT", "ROLLBACK"])
def test_edit_handoff_failure_respects_publication_transaction(
    temp_db_paths: dict[str, Path], failure: str,
) -> None:
    app = _app_with_model(SequenceBuilderModel())
    with TestClient(app, raise_server_exceptions=False) as client:
        _seed_subject_with_curriculum(client)
        edit = _start_edit(client)
        url = f"/api/subject-edits/{edit['edit_id']}"
        doc = edit["draft"]
        doc["subject"]["title"] = "Algorithms II"
        patched = client.patch(url, json={"revision": edit["revision"], "draft": doc})
        assert patched.status_code == 200, patched.text
        reviewed = client.get(f"{url}/diff").json()
        authorization = {"revision": reviewed["revision"], "review_fingerprint": reviewed["review_fingerprint"]}
        with closing(connect_db(temp_db_paths["workbench_db"])) as con, con:
            con.execute(f"""
                CREATE TRIGGER fail_edit_handoff
                BEFORE UPDATE OF handoff_json ON subject_drafts
                BEGIN
                    SELECT RAISE({failure}, 'edit handoff exploded');
                END
            """)

        result = client.post(f"{url}/apply", json=authorization)
        if failure == "ABORT":
            assert result.status_code == 200, result.text
            assert result.json()["handoff_error"] == "edit handoff exploded"
            assert client.get("/api/subjects/algo").json()["title"] == "Algorithms II"
            assert client.get(url).json()["status"] == "applied"
        else:
            assert result.status_code == 500
            assert client.get("/api/subjects/algo").json()["title"] == "Algorithms"
            assert client.get(url).json()["status"] == "editing"
            with closing(connect_db(temp_db_paths["workbench_db"])) as con, con:
                con.execute("DROP TRIGGER fail_edit_handoff")
            retry = client.post(f"{url}/apply", json=authorization)
            assert retry.status_code == 200, retry.text
            assert retry.json()["idempotent"] is False
            assert client.get(url).json()["conclusion"] == "Applied 1 reviewed change to Algorithms II."


def test_subject_edit_mission_record_failure_rolls_back_apply_atomically(
    temp_db_paths: dict[str, Path],
) -> None:
    model = SequenceBuilderModel(responses=["{}"])
    app = _app_with_model(model)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_with_curriculum(client)
        _seed_read_source_handoff(temp_db_paths["workbench_db"])
        edit = _start_edit(client)
        edit_id = edit["edit_id"]
        page = client.get(f"/api/subject-edits/{edit_id}").json()
        doc = json.loads(json.dumps(page["draft"]))
        goal = doc["subject"]["goal"]
        goal["success_looks_like"] = ["Explain graph traversal trade-offs"]
        patched = client.patch(
            f"/api/subject-edits/{edit_id}",
            json={"revision": page["revision"], "draft": doc},
        )
        assert patched.status_code == 200, patched.text
        state = patched.json()

        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            with con:
                con.execute(
                    """
                    CREATE TRIGGER fail_edit_mission_record_insert
                    BEFORE INSERT ON learning_records
                    BEGIN
                        SELECT RAISE(ABORT, 'edit learning record insert exploded');
                    END
                    """
                )
        failed = client.post(
            f"/api/subject-edits/{edit_id}/apply",
            json={"revision": state["revision"], "review_fingerprint": state["review_fingerprint"]},
        )
        assert failed.status_code == 500, failed.text
        assert failed.json()["error"]["code"] == "MISSION_RECORD_WRITE_FAILED"
        live = client.get("/api/subjects/algo").json()
        assert live["goal"]["success_looks_like"] == []
        live_edit = client.get(f"/api/subject-edits/{edit_id}").json()
        assert live_edit["status"] == "editing"
        assert client.get("/api/subjects/algo/learning-records").json() == []

        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            with con:
                con.execute("DROP TRIGGER fail_edit_mission_record_insert")
        retried = client.post(
            f"/api/subject-edits/{edit_id}/apply",
            json={"revision": state["revision"], "review_fingerprint": state["review_fingerprint"]},
        )
        assert retried.status_code == 200, retried.text
        assert retried.json()["idempotent"] is False
        records = client.get("/api/subjects/algo/learning-records").json()
        assert len(records) == 1
        assert records[0]["data"]["mission"]["success_looks_like"] == [
            "Explain graph traversal trade-offs"
        ]
