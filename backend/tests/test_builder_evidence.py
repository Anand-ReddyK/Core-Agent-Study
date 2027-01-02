"""Builder evidence policy through draft HTTP and SSE with temporary stores."""

import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from test_subject_edits import (
    SequenceBuilderModel,
    _app_with_model,
    _finish_decision,
    _grounded_transport,
    _parse_sse,
    _proposal_response,
    _seed_provider,
    _seed_search,
    _seed_subject_with_curriculum,
)


def _start(client, mode):
    _seed_provider(client)
    _seed_search(client)
    if mode == "edit":
        _seed_subject_with_curriculum(client)
        root = "/api/subject-edits"
        opened = client.post(root, json={"subject_id": "algo"})
    else:
        root = "/api/subject-drafts"
        opened = client.post(root, json={
            "title": "Algorithms", "description": "Graph algorithms", "use_web_search": True,
        })
    assert opened.status_code == 201, opened.text
    return f"{root}/{opened.json()['draft_id']}", opened.json()


def _final(response):
    assert response.status_code == 200, response.text
    return next(data for name, data in _parse_sse(response.text) if name == "final")


@pytest.mark.parametrize(("mode", "expected"), [
    ("create", "UNREAD_CITATION"),
    ("edit", "BUILDER_EVIDENCE_REQUIRED"),
])
def test_unexpected_material_proposal_enters_evidence_repair(temp_db_paths, mode, expected):
    item = {
        "id": "algo.graphs.dfs", "title": "Search",
        "description": "Explore edges", "outcomes": {"o1": "Explore edges"},
    }
    if mode == "create":
        item["source_ids"] = ["SRC-UNREAD"]
    model = SequenceBuilderModel(responses=[
        _proposal_response("subtopic", item, topic_id="algo.graphs"),
        json.dumps({"message": "I need a supporting read.", "proposal": None}),
    ])
    grounded = _grounded_transport()

    def external(request):
        if request.url.host == "example.test":
            return httpx.Response(403)
        return grounded.handle_request(request)

    with TestClient(_app_with_model(model, httpx.MockTransport(external))) as client:
        url, state = _start(client, mode)
        if mode == "create":
            doc = state["draft"]
            doc["subject"]["id"] = "algo"
            doc["sources"].append({
                "id": "SRC-UNREAD", "title": "Unread graph notes",
                "url": "https://example.test/unread",
                "authority_type": "reference", "evidence_quality": "reference",
            })
            staged = client.patch(url, json={"draft": doc, "revision": state["revision"]})
            assert staged.status_code == 200, staged.text
            researched = client.post(f"{url}/research")
            assert researched.status_code == 200, researched.text
        final = _final(client.post(f"{url}/messages", json={"message": "What should I do next?"}))
        feedback = json.loads(model.recorded_messages[-1][-1].content).get("validation_feedback", {})
        assert expected in [error["code"] for error in feedback.get("errors", [])]
        assert not final["pending_proposals"]


def _live_subtopic(client):
    live = client.get("/api/subjects/algo/curriculum").json()
    return live["topics"][0]["subtopics"][0]


def _stage(client, url, state, doc):
    staged = client.patch(url, json={"draft": doc, "revision": state["revision"]})
    assert staged.status_code == 200, staged.text
    return staged.json()


def _research(client, url):
    research = client.post(f"{url}/research")
    assert research.status_code == 200, research.text
    assert research.json()["grounding_ready"] is True
    return research.json()


def test_create_proposal_repairs_research_made_stale_during_generation(temp_db_paths):
    class ScopeChangingModel(SequenceBuilderModel):
        def _generate(self, *args, **kwargs):
            if not self.recorded_messages:
                current = client.get(url).json()
                changed = current["draft"]
                changed["subject"]["description"] = "Graph algorithms with weighted paths"
                staged = _stage(client, url, current, changed)
                assert staged["grounding_ready"] is False
            return super()._generate(*args, **kwargs)

    model = ScopeChangingModel(responses=[
        _proposal_response("subtopic", {
            "id": "algo.graphs.dfs", "title": "Graph search", "description": "Explore edges",
            "source_ids": ["WEB-GRAPH-SEARCH-NOTES"], "outcomes": {"o1": "Explore edges"},
        }),
        json.dumps({"message": "Refresh research for the updated scope.", "proposal": None}),
    ])
    with TestClient(_app_with_model(model)) as client:
        url, _ = _start(client, "create")
        _research(client, url)
        final = _final(client.post(f"{url}/messages", json={"message": "What comes next?"}))
        feedback = json.loads(model.recorded_messages[-1][-1].content).get("validation_feedback", {})
        assert "STALE_BUILDER_RESEARCH" in [error["code"] for error in feedback.get("errors", [])]
        assert not final["pending_proposals"]
        assert final["draft"]["subject"]["description"] == "Graph algorithms with weighted paths"


@pytest.mark.parametrize("mode", ["create", "edit"])
@pytest.mark.parametrize("rewrite", [
    {"description": "Sourdough fermentation"},
    {"title": "Sourdough fermentation"},
    {"description": "Explore edges", "title": "Sourdough fermentation"},
    {"description": "Explore edges", "outcomes": {"o1": "Knead dough"}},
])
def test_material_rewrite_checks_retained_citations(temp_db_paths, mode, rewrite):
    model = SequenceBuilderModel(responses=[
        _proposal_response("subtopic", {"id": "algo.graphs.bfs", **rewrite}),
        json.dumps({"message": "The read only covers graph search.", "proposal": None}),
    ])
    with TestClient(_app_with_model(model)) as client:
        url, state = _start(client, mode)
        if mode == "create":
            doc = state["draft"]
            doc["subject"]["id"] = "algo"
            doc["topics"] = [{
                "id": "algo.graphs", "title": "Graphs", "subtopics": [{
                    "id": "algo.graphs.bfs", "title": "BFS", "description": "Breadth-first search",
                    "source_ids": ["WEB-GRAPH-SEARCH-NOTES"], "outcomes": {"o1": "Explore edges"},
                }],
            }]
            _stage(client, url, state, doc)
        state = _research(client, url)
        final = _final(client.post(f"{url}/messages", json={"message": "Update the description."}))
        feedback = json.loads(model.recorded_messages[-1][-1].content).get("validation_feedback", {})
        assert "UNSUPPORTED_BUILDER_CONTENT" in [error["code"] for error in feedback.get("errors", [])]
        assert not final["pending_proposals"]
        assert client.get(url).json()["draft"] == state["draft"]


@pytest.mark.parametrize("change", ["unsupported", "stale_scope"])
def test_apply_checks_final_existing_content_against_live_baseline(temp_db_paths, change):
    model = SequenceBuilderModel(responses=[
        _proposal_response("subtopic", {
            "id": "algo.graphs.bfs", "description": "Searching explores edges in breadth-first order",
        }),
    ])
    grounded = _grounded_transport()

    def external(request):
        if request.url.host == "api.tavily.com":
            return httpx.Response(200, json={"results": [{
                "title": "Graph Notes", "url": "https://example.com/graphs",
                "content": "Graph algorithms",
            }]})
        return grounded.handle_request(request)

    with TestClient(_app_with_model(model, httpx.MockTransport(external))) as client:
        url, _ = _start(client, "edit")
        _research(client, url)
        live_before = _live_subtopic(client)
        final = _final(client.post(f"{url}/messages", json={"message": "Update the description."}))
        accepted = client.post(f"{url}/proposals/{final['proposal']['id']}/accept")
        assert accepted.status_code == 200, accepted.text
        state = _finish_decision(client, model, accepted.json())
        assert _live_subtopic(client) == live_before
        doc = state["draft"]
        if change == "unsupported":
            doc["topics"][0]["subtopics"][0]["description"] = "Sourdough fermentation"
            expected = "UNSUPPORTED_BUILDER_CONTENT"
        else:
            doc["subject"]["goal"]["target_depth"] = "practical"
            expected = "STALE_BUILDER_RESEARCH"
        staged = _stage(client, url, state, doc)
        reviewed = client.get(url).json()
        applied = client.post(f"{url}/apply", json={
            "revision": staged["revision"], "review_fingerprint": reviewed["review_fingerprint"],
        })
        assert applied.status_code == 409, applied.text
        assert expected in applied.text
        assert _live_subtopic(client) == live_before
        assert client.get(url).json()["revision"] == staged["revision"]
        if change == "unsupported":
            doc = staged["draft"]
            doc["topics"][0]["subtopics"][0]["description"] = "Explore edges in breadth-first order"
            reviewed = _stage(client, url, staged, doc)
        else:
            reviewed = _research(client, url)
        applied = client.post(f"{url}/apply", json={
            "revision": reviewed["revision"], "review_fingerprint": reviewed["review_fingerprint"],
        })
        assert applied.status_code == 200, applied.text
        assert "edges" in _live_subtopic(client)["description"]


def test_create_rechecks_final_content_after_staged_rewrite(temp_db_paths):
    model = SequenceBuilderModel(responses=[_proposal_response("topic", {
        "id": "algo.graphs", "title": "Graph Search", "subtopics": [{
            "id": "algo.graphs.bfs", "title": "Graph Search", "description": "Explore edges",
            "source_ids": ["WEB-GRAPH-SEARCH-NOTES"], "outcomes": {"o1": "Explore edges"},
        }],
    })])
    with TestClient(_app_with_model(model)) as client:
        url, opened = _start(client, "create")
        draft = opened["draft"]
        draft["subject"]["id"] = "algo"
        _stage(client, url, opened, draft)
        _research(client, url)
        final = _final(client.post(f"{url}/messages", json={"message": "Suggest the first topic."}))
        accepted = client.post(f"{url}/proposals/{final['proposal']['id']}/accept")
        assert accepted.status_code == 200, accepted.text
        state = _finish_decision(client, model, accepted.json())
        draft = state["draft"]
        draft["topics"][0]["subtopics"][0]["description"] = "Sourdough fermentation"
        staged = _stage(client, url, state, draft)
        blocked = client.post(f"{url}/create", json={"revision": staged["revision"]})
        assert blocked.status_code == 409
        assert blocked.json()["unmet_requirements"][0]["code"] == "UNSUPPORTED_BUILDER_CONTENT"
        assert client.get("/api/subjects/algo").status_code == 404
        reloaded = client.get(url).json()
        assert reloaded["status"] == "draft"
        assert reloaded["unmet_requirements"] == blocked.json()["unmet_requirements"]

        draft = staged["draft"]
        draft["topics"][0]["subtopics"][0]["description"] = "Explore edges"
        reviewed = _stage(client, url, staged, draft)
        stale = client.post(f"{url}/create", json={"revision": staged["revision"]})
        assert stale.status_code == 409
        assert stale.json()["error"]["code"] == "DRAFT_REVISION_CONFLICT"
        created = client.post(f"{url}/create", json={"revision": reviewed["revision"]})
        assert created.status_code == 201, created.text
        assert _live_subtopic(client)["description"] == "Explore edges"
        assert _live_subtopic(client)["source_ids"] == ["WEB-GRAPH-SEARCH-NOTES"]
        assert client.get(url).json()["conclusion"] == created.json()["draft"]["conclusion"]


@pytest.mark.parametrize("mode", ["create", "edit"])
@pytest.mark.parametrize("readable", [True, False])
def test_duplicate_decision_reads_a_reviewed_citation_once_in_both_modes(temp_db_paths, mode, readable):
    item = {
        "id": "algo.graphs.dfs", "title": "Graph Search", "description": "Explore edges",
        "outcomes": {"o1": "Explore edges"}, "source_ids": ["WEB-GRAPH-SEARCH-NOTES"],
    }
    model = SequenceBuilderModel(responses=[_proposal_response("subtopic", item)])
    grounded = _grounded_transport()
    allow_reviewed = False
    reads = 0

    async def external(request):
        nonlocal reads
        if request.url.host != "reviewed.example.test":
            return grounded.handle_request(request)
        if not allow_reviewed:
            return httpx.Response(403)
        reads += 1
        read_started.set()
        await release_read.wait()
        if not readable:
            return httpx.Response(403)
        return httpx.Response(200, headers={"content-type": "text/html"}, text=(
            "<html><title>Graph Search</title><body>Graph search explores edges in graphs.</body></html>"
        ))

    app = _app_with_model(model, httpx.MockTransport(external))
    with TestClient(app) as client:
        url, state = _start(client, mode)
        doc = state["draft"]
        doc["subject"]["id"] = "algo"
        if mode == "create":
            doc["topics"] = [{"id": "algo.graphs", "title": "Graphs", "subtopics": []}]
        doc["sources"].append({
            "id": "SRC-REVIEWED", "title": "Graph Search",
            "url": "https://reviewed.example.test/graphs",
            "authority_type": "reference", "evidence_quality": "reference",
        })
        _stage(client, url, state, doc)
        _research(client, url)
        final = _final(client.post(f"{url}/messages", json={"message": "What comes next?"}))
        proposal = final["pending_proposals"][0]
        endpoint = f"{url}/proposals/{proposal['id']}/decision"
        choice = {
            "decision": "accept", "revision": final["revision"],
            "proposal_revision": proposal["proposal_revision"],
            "value": {**proposal["value"], "source_ids": ["SRC-REVIEWED"]},
            "source_ids": ["SRC-REVIEWED"],
        }
        allow_reviewed = True

        async def submit_concurrently():
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://testserver",
            ) as requests:
                first = asyncio.create_task(requests.post(endpoint, json=choice))
                # Edit's prior behavior can finish immediately without starting a read.
                waiting = asyncio.create_task(read_started.wait())
                await asyncio.wait({first, waiting}, return_when=asyncio.FIRST_COMPLETED)
                second = asyncio.create_task(requests.post(endpoint, json=choice))
                await requests.get(url)
                release_read.set()
                waiting.cancel()
                return await asyncio.gather(first, second)

        async def concurrent_decisions():
            nonlocal read_started, release_read
            read_started, release_read = asyncio.Event(), asyncio.Event()
            return await asyncio.wait_for(submit_concurrently(), timeout=5)

        read_started: asyncio.Event
        release_read: asyncio.Event
        first, second = asyncio.run(concurrent_decisions())
        assert reads == 1
        reloaded = client.get(url).json()
        if not readable:
            assert [first.status_code, second.status_code] == [409, 409], (first.text, second.text)
            assert first.json() == second.json()
            assert reloaded["continuation"] is None
            assert reloaded["revision"] == final["revision"]
            assert reloaded["pending_proposals"][0]["id"] == proposal["id"]
            return
        assert [first.status_code, second.status_code] == [200, 200], (first.text, second.text)
        assert first.json()["continuation"] == second.json()["continuation"] == {"proposal_id": proposal["id"]}
        assert reloaded["revision"] == final["revision"] + 1
        assert reloaded["proposals"][0]["status"] == "accepted"
        assert reloaded["proposals"][0]["effective_source_ids"] == ["SRC-REVIEWED"]
