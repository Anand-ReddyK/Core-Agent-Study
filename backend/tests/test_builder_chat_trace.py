"""HTTP/SSE tests for #68 Learn-parity Builder chat trace and usage footer data."""

from __future__ import annotations

import json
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


class TraceBuilderModel(BaseChatModel):
    responses: list[dict[str, Any]] = Field(default_factory=list)
    recorded_messages: list[list[BaseMessage]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "fake-chat-trace-builder"

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.recorded_messages.append(list(messages))
        spec = self.responses.pop(0) if len(self.responses) > 1 else (
            self.responses[0] if self.responses else {"content": "{}"}
        )
        additional_kwargs: dict[str, Any] = {}
        if spec.get("reasoning"):
            additional_kwargs["reasoning_content"] = spec["reasoning"]
        message = AIMessage(
            content=str(spec.get("content") or "{}"),
            usage_metadata=spec.get("usage"),
            additional_kwargs=additional_kwargs,
        )
        return ChatResult(generations=[ChatGeneration(message=message)])


class FailingBuilderModel(BaseChatModel):
    @property
    def _llm_type(self) -> str:
        return "fake-failing-builder"

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        raise RuntimeError("provider exploded")


def _seed_provider(client: TestClient, *, api_key: str = "sk-test-chat-trace-secret") -> None:
    resp = client.post(
        "/api/providers",
        json={
            "id": "openai",
            "name": "OpenAI",
            "kind": "openai",
            "api_key": api_key,
            "default_model": "gpt-4o-mini",
            "is_enabled": True,
        },
    )
    assert resp.status_code == 201, resp.text


def _seed_search(client: TestClient, *, api_key: str = "tvly-test-chat-trace-key") -> None:
    resp = client.put(
        "/api/settings/search",
        json={
            "provider": "tavily",
            "api_key": api_key,
            "is_enabled": True,
            "fallback_enabled": False,
        },
    )
    assert resp.status_code == 200, resp.text


def _trace_transport() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.tavily.com":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "title": "Builder Guide",
                            "url": "https://docs.example.test/guide",
                            "content": "Official guide for the chat trace test.",
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=(
                "<html><head><title>Builder Guide</title></head><body>"
                "<p>Iterators expose __iter__ and __next__ in Python.</p>"
                "<p>Graph algorithms: DFS uses depth-first traversal.</p>"
                "</body></html>"
            ),
        )

    return httpx.MockTransport(handler)


def _app_with_model(
    model: BaseChatModel,
    tmp_path: Path,
):
    app = create_app()
    app.state.model_factory = lambda provider, model_id, session_id=None: model
    app.state.http_transport = _trace_transport()
    app.state.allowed_doc_roots = (tmp_path,)
    return app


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


def _goal_response() -> dict[str, Any]:
    return {
        "content": json.dumps(
            {
                "message": "Here is a focused goal for this Subject.",
                "proposal": {
                    "section": "goal",
                    "summary": "Set the Subject Goal before planning curriculum.",
                    "value": {
                        "purpose": "Backend interviews",
                        "urgency": "high",
                        "target_depth": "deep",
                        "target_date": None,
                        "coaching_profile": "direct drills",
                    },
                },
            }
        ),
        "reasoning": "The learner wants backend interview prep, so depth should be deep.",
        "usage": {
            "input_tokens": 120,
            "output_tokens": 24,
            "total_tokens": 144,
            "input_token_details": {"cache_read": 30},
        },
    }


def _edit_subtopic_response() -> dict[str, Any]:
    return {
        "content": json.dumps(
            {
                "message": "Here is a grounded DFS subtopic.",
                "proposal": {
                    "section": "subtopic",
                    "summary": "Add DFS after BFS.",
                    "source_ids": ["WEB-BUILDER-GUIDE"],
                    "value": {
                        "id": "algo.graphs.dfs",
                        "title": "DFS",
                        "description": "Depth-first traversal",
                        "tier": "core",
                        "outcomes": {"o1": "Traverse depth-first"},
                        "prerequisites": ["algo.graphs.bfs"],
                        "source_ids": ["WEB-BUILDER-GUIDE"],
                    },
                },
            }
        ),
        "reasoning": "Search and fetch returned readable source material.",
        "usage": {
            "input_tokens": 90,
            "output_tokens": 30,
            "total_tokens": 120,
            "input_token_details": {"cache_read": 25},
        },
    }


def _assert_tool_frames(
    events: list[tuple[str, dict[str, Any]]],
    expected_names: set[str],
) -> None:
    starts = [data for name, data in events if name == "tool:start"]
    ends = [data for name, data in events if name == "tool:end"]
    assert {item["name"] for item in starts} >= expected_names
    assert {item["name"] for item in ends} >= expected_names
    start_by_id = {item["call_id"]: item for item in starts}
    end_by_id = {item["call_id"]: item for item in ends}
    assert set(start_by_id) == set(end_by_id)
    for call_id, start in start_by_id.items():
        end = end_by_id[call_id]
        assert end["name"] == start["name"]
        assert end["status"] in {"ok", "error"}
        assert start["input"] is not None
        assert end["output"] is not None
        assert events.index(("tool:start", start)) < events.index(("tool:end", end))


@pytest.mark.parametrize("mode", ["create", "edit"])
def test_builder_objective_and_milestones_survive_review_and_reload(temp_db_paths, mode):
    objective = "Plan the next learning goal."
    model = TraceBuilderModel(responses=[_goal_response()])
    app = _app_with_model(model, temp_db_paths["tmp_path"])
    with TestClient(app) as client:
        _seed_provider(client)
        if mode == "edit":
            _seed_subject_with_curriculum(client)
            root = "/api/subject-edits"
            created = client.post(root, json={"subject_id": "algo", "use_web_search": False})
            live_before = client.get("/api/subjects/algo").json()
        else:
            root = "/api/subject-drafts"
            created = client.post(root, json={"title": "Python Prep", "use_web_search": False})
        assert created.status_code == 201, created.text
        url = f"{root}/{created.json()['draft_id']}"
        response = client.post(f"{url}/messages", json={"message": objective})
        assert response.status_code == 200, response.text
        events = _parse_sse(response.text)
        started, *research_updates, waiting = [data for name, data in events if name == "progress"]
        assert started["objective"] == waiting["objective"] == objective
        assert waiting["owner"]["draft_id"] == created.json()["draft_id"]
        assert started["revision"] < waiting["revision"]
        assert all(started["revision"] < snapshot["revision"] < waiting["revision"]
                   for snapshot in research_updates)
        assert [task["status"] for task in waiting["tasks"] if task["id"] == "review"] == ["blocked"]
        final = next(data for name, data in events if name == "final")
        assert final["progress"] == waiting
        assert client.get(url).json()["progress"] == waiting
        assert final["proposal"]["status"] == "pending"
        model.responses = [{"content": '{"message":"The draft goal is focused.", "proposal":null}'}]
        discussion = client.post(f"{url}/messages", json={"message": "Why this recommendation?"})
        assert discussion.status_code == 200, discussion.text
        context = json.loads(str(model.recorded_messages[-1][-1].content))
        assert context["objective"] == objective
        assert context["unresolved_decision"] == {
            "proposal_id": final["proposal"]["id"], "proposal_revision": final["proposal"]["proposal_revision"],
        }
        assert context["proposals"][0]["displayed_value"] == final["proposal"]["value"]
        assert {"id": "review", "status": "blocked", "reason": "Awaiting your decision."} in context["remaining_tasks"]
        assert client.get(url).json()["progress"]["objective"] == objective
        accepted = client.post(f"{url}/proposals/{final['proposal']['id']}/accept")
        assert accepted.status_code == 200, accepted.text
        ready = accepted.json()["progress"]
        assert ready["revision"] > waiting["revision"]
        assert ready["objective"] == objective
        assert [task["status"] for task in ready["tasks"] if task["id"] == "review"] == ["completed"]
        assert client.get(url).json()["progress"] == ready
        if mode == "edit":
            assert client.get("/api/subjects/algo").json() == live_before
        else:
            assert accepted.json()["created_subject_id"] is None


@pytest.mark.parametrize("mode", ["create", "edit"])
def test_builder_repairs_unsupported_content_and_rejects_stale_evidence(temp_db_paths, mode):
    def proposal(title, description, outcome):
        return {"content": json.dumps({
            "message": f"Consider {title}.",
            "proposal": {
                "section": "topic",
                "value": {
                    "id": "algo.traversal", "title": title,
                    "subtopics": [{
                        "id": "algo.traversal.dfs", "title": title, "description": description,
                        "outcomes": {"o1": outcome}, "source_ids": ["WEB-GRAPH-SEARCH"],
                    }],
                },
            },
        })}

    def external(request):
        if request.url.host == "api.tavily.com":
            return httpx.Response(200, json={"results": [{
                "title": "Graph Search", "url": "https://example.test/graphs",
                "content": "Algorithms for graph search",
            }]})
        if request.url.host != "example.test":
            return httpx.Response(403)
        return httpx.Response(200, headers={"content-type": "text/html"}, text=(
            "<html><title>Graph Search</title><body>Algorithms for graph search: depth-first traversal visits a graph "
            "using a stack and backtracks when all neighbors have been visited.</body></html>"
        ))

    model = TraceBuilderModel(responses=[
        proposal("Bread baking", "Sourdough fermentation", "Knead dough"),
        proposal("Depth-first traversal", "Visit a graph with a stack", "Backtrack from visited neighbors"),
    ])
    app = _app_with_model(model, temp_db_paths["tmp_path"])
    app.state.http_transport = httpx.MockTransport(external)
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        if mode == "edit":
            _seed_subject_with_curriculum(client)
            root = "/api/subject-edits"
            created = client.post(root, json={"subject_id": "algo"})
        else:
            root = "/api/subject-drafts"
            created = client.post(root, json={"title": "Algorithms", "use_web_search": True})
        assert created.status_code == 201, created.text
        url = f"{root}/{created.json()['draft_id']}"
        if mode == "create":
            doc = created.json()["draft"]
            doc["subject"]["id"] = "algo"
            doc["sources"].append({
                "id": "SRC-GRAPHS", "title": "Historical Graph Notes", "url": "https://old.example.test/graphs",
                "authority_type": "reference", "evidence_quality": "reference",
            })
            patch = client.patch(url, json={"draft": doc, "expected_revision": created.json()["revision"]})
            assert patch.status_code == 200, patch.text
        response = client.post(f"{url}/messages", json={"message": "Add a topic on depth-first traversal."})
        assert response.status_code == 200, response.text
        final = next(data for name, data in _parse_sse(response.text) if name == "final")
        assert len(model.recorded_messages) == 2, [
            str(messages[-1].content) for messages in model.recorded_messages[1:]
        ]
        repair = json.loads(str(model.recorded_messages[-1][-1].content))["validation_feedback"]
        assert any(error["code"] == "UNSUPPORTED_BUILDER_CONTENT"
                   and "WEB-GRAPH-SEARCH" in error["message"] for error in repair["errors"])
        assert final["proposal"]["value"]["title"] == "Depth-first traversal"
        assert len(final["proposals"]) == 1

        proposal_url = f"{url}/proposals/{final['proposal']['id']}"
        value = final["proposal"]["value"]
        value["subtopics"][0]["source_ids"] = ["SRC-GRAPHS"]
        edited = client.post(f"{proposal_url}/edit", json={"value": value})
        assert edited.status_code == 200, edited.text
        proposal_revision = edited.json()["pending_proposals"][0]["proposal_revision"]
        decision = client.post(f"{proposal_url}/accept", json={"proposal_revision": proposal_revision})
        assert decision.status_code == 409, decision.text
        assert "SRC-GRAPHS" in decision.text
        assert client.get(url).json()["draft"] == edited.json()["draft"]

        value["subtopics"][0]["source_ids"] = ["WEB-GRAPH-SEARCH"]
        edited = client.post(f"{proposal_url}/edit", json={"value": value, "proposal_revision": proposal_revision})
        assert edited.status_code == 200, edited.text
        accepted = client.post(
            f"{proposal_url}/accept",
            json={"proposal_revision": edited.json()["pending_proposals"][0]["proposal_revision"]},
        )
        assert accepted.status_code == 200, accepted.text
        if mode == "edit":
            assert client.get("/api/subjects/algo").json()["stats"]["subtopic_count"] == 1
            model.responses = [{"content": '{"message":"Review the resulting draft.", "proposal":null}'}]
            resumed = client.post(f"{url}/continuations/{final['proposal']['id']}")
            staged = next(data for name, data in _parse_sse(resumed.text) if name == "final")
            doc = staged["draft"]
            doc["subject"]["goal"]["target_depth"] = "practical"
            scope_changed = client.patch(url, json={"draft": doc, "expected_revision": staged["revision"]})
            assert scope_changed.status_code == 200, scope_changed.text
            reviewed = scope_changed.json()
            stale_apply = client.post(f"{url}/apply", json={
                "revision": reviewed["revision"], "review_fingerprint": reviewed["review_fingerprint"],
            })
            assert stale_apply.status_code == 409, stale_apply.text
            assert stale_apply.json()["error"]["code"] == "GROUNDING_REQUIRED"
            assert client.get("/api/subjects/algo").json()["stats"]["subtopic_count"] == 1
            staged = scope_changed.json()
            doc = staged["draft"]
            doc["sources"] = [s for s in doc["sources"] if s["id"] != "WEB-GRAPH-SEARCH"]
            doc["topics"] = [t for t in doc["topics"] if t["id"] != "algo.traversal"]
            updated = client.patch(url, json={"draft": doc, "expected_revision": staged["revision"]})
            assert updated.status_code == 200, updated.text
            historic = client.get(url).json()["proposals"][0]
            assert historic["status"] == "superseded"
            assert historic["effective_source_ids"] == ["WEB-GRAPH-SEARCH"]
            model.responses = [{"content": '{"message":"The old recommendation is retained in history.", "proposal":null}'}]
            response = client.post(f"{url}/messages", json={"message": "Explain the change."})
            assert response.status_code == 200, response.text
            context = json.loads(str(model.recorded_messages[-1][-1].content))
            assert context["grounding"]["active_citation_ids"] == ["SRC-GRAPHS"]


def test_create_stream_emits_thinking_tools_stages_and_usage_without_debug_mode(
    temp_db_paths: dict[str, Path],
) -> None:
    local_doc = temp_db_paths["tmp_path"] / "iterators.md"
    local_doc.write_text("Local notes: iterators expose __iter__ and __next__.", encoding="utf-8")
    model = TraceBuilderModel(responses=[_goal_response()])
    app = _app_with_model(model, temp_db_paths["tmp_path"])

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        assert client.get("/api/settings/diagnostics").json()["debug_mode"] is False
        draft = client.post(
            "/api/subject-drafts",
            json={
                "title": "Python Prep",
                "description": "Trace parity for the New Subject builder.",
                "use_web_search": True,
            },
        )
        assert draft.status_code == 201, draft.text
        draft_id = draft.json()["draft_id"]

        response = client.post(
            f"/api/subject-drafts/{draft_id}/messages",
            json={
                "message": "I want to learn Python for backend interviews.",
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
                "use_web_search": True,
                "local_paths": [str(local_doc)],
            },
        )
        assert response.status_code == 200, response.text
        events = _parse_sse(response.text)
        names = [name for name, _ in events]

        stage_events = [data for name, data in events if name == "stage"]
        assert any(stage["stage"] == "research_sources" for stage in stage_events)
        assert any(stage["stage"] == "draft_section" for stage in stage_events)

        thinking_frames = [data for name, data in events if name == "thinking"]
        assert thinking_frames
        assert "backend interview prep" in "".join(frame["text"] for frame in thinking_frames)

        _assert_tool_frames(events, {"search_web", "fetch_url", "read_local_doc"})

        token_frames = [data for name, data in events if name == "token"]
        assert len(token_frames) >= 1
        assert "".join(frame["text"] for frame in token_frames) == "Here is a focused goal for this Subject."

        final = next(data for name, data in events if name == "final")
        assert final["assistant_message"] == "Here is a focused goal for this Subject."
        assert final["usage"]["input_tokens"] == 120
        assert final["usage"]["output_tokens"] == 24
        assert final["usage"]["cached_input_tokens"] == 30
        assert final["usage"]["cache_read_percent"] == 25.0

        assistant = final["messages"][-1]
        assert assistant["role"] == "assistant"
        metadata = assistant["metadata"]
        assert "backend interview prep" in metadata["thinking"]
        assert {tool["name"] for tool in metadata["tool_calls"]} >= {
            "search_web",
            "fetch_url",
            "read_local_doc",
        }
        assert all(tool["status"] == "ok" for tool in metadata["tool_calls"])
        assert any(tool["input"] for tool in metadata["tool_calls"])
        assert any(tool["output"] for tool in metadata["tool_calls"])
        assert [stage["stage"] for stage in metadata["stages"]] == [
            "builder",
            "research_sources",
            "draft_section",
        ]
        assert isinstance(metadata["duration_ms"], int)
        assert metadata["usage"]["input_tokens"] == 120

        thinking_index = names.index("thinking")
        token_index = names.index("token")
        final_index = names.index("final")
        assert thinking_index < token_index < final_index
        done = next(data for name, data in events if name == "done")
        assert done["interrupted"] is True
        assert done["aborted"] is False

        reloaded = client.get(f"/api/subject-drafts/{draft_id}")
        assert reloaded.status_code == 200, reloaded.text
        reloaded_assistant = reloaded.json()["messages"][-1]
        assert reloaded_assistant["metadata"]["thinking"] == metadata["thinking"]
        assert reloaded_assistant["metadata"]["tool_calls"] == metadata["tool_calls"]
        assert reloaded_assistant["metadata"]["stages"] == metadata["stages"]
        assert reloaded_assistant["metadata"]["duration_ms"] == metadata["duration_ms"]
        assert reloaded_assistant["metadata"]["usage"]["input_tokens"] == 120


def test_normal_builder_trace_redacts_and_bounds_live_and_persisted_payloads_without_debug(
    temp_db_paths: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("WORKBENCH_BUILDER_TRACE_MAX_CHARS", "800")
    secrets = (
        "sk-normal-trace-secret",
        "tvly-normal-trace-secret",
        "abc.def.ghi",
        "leak-me",
    )
    long_reasoning = (
        "reasoning- sk-normal-trace-secret tvly-normal-trace-secret Bearer abc.def.ghi "
        "https://user:pass@example.test/path?key=leak-me "
        + ("z" * 2200)
    )
    response = {
        **_goal_response(),
        "reasoning": long_reasoning,
    }
    model = TraceBuilderModel(responses=[response])
    app = _app_with_model(model, temp_db_paths["tmp_path"])

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.tavily.com":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "title": "Builder Guide",
                            "url": "https://docs.example.test/guide?key=leak-me&pad="
                            + ("q" * 1000),
                            "content": "Official guide.",
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text="<html><head><title>Builder Guide</title></head><body><p>Iterators.</p></body></html>",
        )

    app.state.http_transport = httpx.MockTransport(handler)

    with TestClient(app) as client:
        _seed_provider(client, api_key="sk-normal-trace-secret")
        _seed_search(client, api_key="tvly-normal-trace-secret")
        assert client.get("/api/settings/diagnostics").json()["debug_mode"] is False
        draft = client.post(
            "/api/subject-drafts",
            json={
                "title": "Normal trace",
                "description": (
                    "Long context " + ("d" * 1500) + " sk-normal-trace-secret "
                    "tvly-normal-trace-secret Bearer abc.def.ghi "
                    "https://example.test/?key=leak-me"
                ),
                "use_web_search": True,
            },
        )
        assert draft.status_code == 201, draft.text
        draft_id = draft.json()["draft_id"]

        response_http = client.post(
            f"/api/subject-drafts/{draft_id}/messages",
            json={
                "message": "I want to learn Python for backend interviews.",
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
                "use_web_search": True,
            },
        )
        assert response_http.status_code == 200, response_http.text
        frames = _parse_sse(response_http.text)
        assert not any(name == "debug" for name, _ in frames)

        thinking_frames = [data for name, data in frames if name == "thinking"]
        assert thinking_frames
        thinking_live = "".join(frame["text"] for frame in thinking_frames)
        assert "[TRUNCATED:" in thinking_live
        assert "[REDACTED]" in thinking_live
        assert len(json.dumps(thinking_frames[0]["text"])) <= 800
        for secret in secrets:
            assert secret not in thinking_live

        starts = [data for name, data in frames if name == "tool:start"]
        ends = [data for name, data in frames if name == "tool:end"]
        assert {item["name"] for item in starts} >= {"search_web", "fetch_url"}
        for item in [*starts, *ends]:
            payload = item.get("input") if "input" in item else item.get("output")
            assert len(json.dumps(payload, ensure_ascii=False)) <= 800
        live_tools_json = json.dumps([*starts, *ends], ensure_ascii=False)
        for secret in secrets:
            assert secret not in live_tools_json
        assert "[TRUNCATED:" in live_tools_json
        assert "[REDACTED]" in live_tools_json

        final = next(data for name, data in frames if name == "final")
        metadata = final["messages"][-1]["metadata"]
        metadata_json = json.dumps(
            {"thinking": metadata.get("thinking"), "tool_calls": metadata.get("tool_calls")},
            ensure_ascii=False,
        )
        for secret in secrets:
            assert secret not in metadata_json
        assert "[REDACTED]" in metadata_json
        assert "[TRUNCATED:" in metadata["thinking"]
        assert "[TRUNCATED:" in json.dumps(metadata["tool_calls"], ensure_ascii=False)
        assert len(json.dumps(metadata["thinking"])) <= 800
        assert len(json.dumps(metadata["tool_calls"], ensure_ascii=False)) <= 800
        assert isinstance(metadata["tool_calls"], list)
        reloaded = client.get(f"/api/subject-drafts/{draft_id}")
        assert reloaded.status_code == 200, reloaded.text
        reloaded_metadata = reloaded.json()["messages"][-1]["metadata"]
        assert reloaded_metadata["thinking"] == metadata["thinking"]
        assert reloaded_metadata["tool_calls"] == metadata["tool_calls"]


def test_edit_stream_emits_research_tools_reasoning_usage_and_persists_trace(
    temp_db_paths: dict[str, Path],
) -> None:
    model = TraceBuilderModel(responses=[_edit_subtopic_response(), _edit_subtopic_response()])
    app = _app_with_model(model, temp_db_paths["tmp_path"])

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        _seed_subject_with_curriculum(client)
        edit_id = client.post("/api/subject-edits", json={"subject_id": "algo"}).json()["edit_id"]
        response = client.post(
            f"/api/subject-edits/{edit_id}/messages",
            json={
                "message": "Add a new subtopic on depth-first search.",
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
                "use_web_search": True,
            },
        )
        assert response.status_code == 200, response.text
        events = _parse_sse(response.text)
        assert any(name == "thinking" for name, _ in events)
        assert any(
            "readable source material" in data["text"]
            for name, data in events
            if name == "thinking"
        )
        _assert_tool_frames(events, {"search_web", "fetch_url"})

        final = next(data for name, data in events if name == "final")
        assert final["usage"]["input_tokens"] == 90
        assert final["proposal"]["section"] == "subtopic"
        metadata = final["messages"][-1]["metadata"]
        assert "readable source material" in metadata["thinking"]
        assert {tool["name"] for tool in metadata["tool_calls"]} >= {"search_web", "fetch_url"}
        assert any(stage["stage"] == "research_sources" for stage in metadata["stages"])
        assert metadata["usage"]["output_tokens"] == 30

        reloaded = client.get(f"/api/subject-edits/{edit_id}")
        assert reloaded.status_code == 200, reloaded.text
        reloaded_metadata = reloaded.json()["messages"][-1]["metadata"]
        assert reloaded_metadata["thinking"] == metadata["thinking"]
        assert reloaded_metadata["tool_calls"] == metadata["tool_calls"]
        assert reloaded_metadata["usage"]["input_tokens"] == 90


def test_stream_provider_failure_closes_cleanly_without_trace_metadata(
    temp_db_paths: dict[str, Path],
) -> None:
    app = _app_with_model(FailingBuilderModel(), temp_db_paths["tmp_path"])

    with TestClient(app) as client:
        _seed_provider(client)
        draft = client.post(
            "/api/subject-drafts",
            json={"title": "Failure trace", "use_web_search": False},
        ).json()
        draft_id = draft["draft_id"]
        response = client.post(
            f"/api/subject-drafts/{draft_id}/messages",
            json={
                "message": "Trigger a provider failure.",
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
                "use_web_search": False,
            },
        )
        assert response.status_code == 200, response.text
        events = _parse_sse(response.text)
        names = [name for name, _ in events]
        assert "error" in names
        assert "done" in names
        assert "final" not in names
        done = next(data for name, data in events if name == "done")
        assert done["aborted"] is True
        assert "thinking" not in names
        assert "tool:start" not in names

        # Neither half of a failed turn is committed to the draft.
        reloaded = client.get(f"/api/subject-drafts/{draft_id}")
        assert reloaded.status_code == 200, reloaded.text
        assert reloaded.json()["messages"] == []
