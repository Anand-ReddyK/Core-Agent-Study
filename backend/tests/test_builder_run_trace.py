"""HTTP/SSE tests for #66 builder run trace capture, storage, and usage attribution."""

from __future__ import annotations

import asyncio
import json
import time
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


def _debug_runs(client: TestClient, base: str, record_id: str) -> list[dict[str, Any]]:
    response = client.get(f"{base}/{record_id}/debug")
    assert response.status_code == 200, response.text
    return response.json()["runs"]


def _debug_detail(
    client: TestClient,
    base: str,
    record_id: str,
    run_id: str,
) -> dict[str, Any]:
    response = client.get(f"{base}/{record_id}/debug/runs/{run_id}")
    assert response.status_code == 200, response.text
    return response.json()


class TraceBuilderModel(BaseChatModel):
    responses: list[dict[str, Any]] = Field(default_factory=list)
    recorded_messages: list[list[BaseMessage]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "fake-trace-builder"

    def _next_response(self) -> dict[str, Any]:
        if len(self.responses) > 1:
            return self.responses.pop(0)
        return self.responses[0] if self.responses else {"content": "{}"}

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.recorded_messages.append(list(messages))
        spec = self._next_response()
        additional_kwargs: dict[str, Any] = {}
        if spec.get("reasoning"):
            additional_kwargs["reasoning_content"] = spec["reasoning"]
        message = AIMessage(
            content=str(spec.get("content") or "{}"),
            usage_metadata=spec.get("usage"),
            additional_kwargs=additional_kwargs,
        )
        return ChatResult(generations=[ChatGeneration(message=message)])


def _seed_provider(
    client: TestClient,
    *,
    api_key: str = "sk-test-trace-secret",
    model_id: str = "gpt-4o-mini",
) -> None:
    resp = client.post(
        "/api/providers",
        json={
            "id": "openai",
            "name": "OpenAI",
            "kind": "openai",
            "api_key": api_key,
            "default_model": model_id,
            "is_enabled": True,
        },
    )
    assert resp.status_code == 201, resp.text


def _seed_search(client: TestClient, *, api_key: str = "tvly-test-trace-key") -> None:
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
                            "url": "https://docs.example.test/guide?key=leak-me",
                            "content": "Official guide for the trace test.",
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


def _app_with_model(
    model: BaseChatModel,
    tmp_path: Path,
    *,
    transport: httpx.MockTransport | None = None,
):
    app = create_app()
    app.state.model_factory = lambda provider, model_id, session_id=None: model
    app.state.http_transport = transport or _trace_transport()
    app.state.allowed_doc_roots = (tmp_path,)
    return app


def test_builder_compact_context_keeps_evidence_and_pending_decision(
    temp_db_paths: dict[str, Path],
) -> None:
    model = TraceBuilderModel(responses=[
        _goal_response(),
        {"content": json.dumps({"message": "The proposed goal is awaiting your decision."})},
    ])
    local_doc = temp_db_paths["tmp_path"] / "iterators.md"
    local_doc.write_text("Python iterators implement __next__. " * 100, encoding="utf-8")
    app = _app_with_model(model, temp_db_paths["tmp_path"])
    with TestClient(app) as client:
        assert client.put("/api/settings/diagnostics", json={"debug_mode": True}).status_code == 200
        _seed_provider(client)
        created = client.post("/api/subject-drafts", json={"title": "Python"}).json()
        draft_id = created["draft_id"]
        route = f"/api/subject-drafts/{draft_id}"
        doc = created["draft"]
        doc["subject"]["id"] = "python"
        doc["subject"]["goal"]["why"] = "Practice the iterator protocol"
        doc["topics"] = [{
            "id": f"python.topic-{index}",
            "title": f"Section {index}",
            "description": f"Long unrelated detail for section {index}. " * 30,
            "subtopics": [],
        } for index in range(12)]
        patched = client.patch(route, json={"revision": created["revision"], "draft": doc})
        assert patched.status_code == 200, patched.text

        first = client.post(f"{route}/messages", json={
            "message": "Propose a refined goal.", "local_paths": [str(local_doc)],
        })
        assert first.status_code == 200, first.text
        draft = next(data for event, data in _parse_sse(first.text) if event == "final")
        pending = draft["proposal"]
        second = client.post(f"{route}/messages", json={"message": "Why this goal?"})
        assert second.status_code == 200, second.text
        events = _parse_sse(second.text)
        assert events[-1][0] == "done"
        final = next(data for event, data in events if event == "final")
        assert final["pending_proposals"][0]["id"] == pending["id"]
        first_messages, second_messages = model.recorded_messages
        assert first_messages[0].content == second_messages[0].content
        context_text = str(second_messages[1].content)
        context = json.loads(context_text)
        read_source = draft["read_sources"][0]
        detail = _debug_detail(client, "/api/subject-drafts", draft_id,
                               final["messages"][-1]["metadata"]["builder_run_id"])
        event = next(item for item in detail["events"] if item["kind"] == "llm_attempt")
        print(
            f"Captured context: {len(context_text)} chars; "
            f"estimated total input: {event['input']['estimated_input_tokens']} tokens"
        )
        assert "Long unrelated detail for section 11" not in context_text
        assert read_source["excerpt"] not in context_text
        assert len(context_text) < len(json.dumps(draft["draft"])) // 2
        assert context["draft"]["subject"]["goal"]["why"] == "Practice the iterator protocol"
        proposal = context["proposals"][0]
        assert (proposal["id"], proposal["base_revision"], proposal["status"]) == (
            pending["id"], pending["base_revision"], "pending",
        )
        assert context["revision"] == final["revision"]
        assert context["grounding"]["read_sources"][0]["source_id"] == read_source["source_id"]
        assert event["input"]["context_chars"] == len(context_text)
        assert 0 < event["input"]["estimated_input_tokens"] < len(json.dumps(draft["draft"])) // 4


def test_builder_reads_exact_draft_and_research_only_when_requested(
    temp_db_paths: dict[str, Path],
) -> None:
    reply = {"message": "I checked the full curriculum and research."}
    responses = [
        {"read_context": {"section": "draft"}},
        {"read_context": {"section": "research"}},
        reply,
        reply,
    ]
    usage = {"input_tokens": 120, "output_tokens": 24, "total_tokens": 144}
    model = TraceBuilderModel(responses=[
        {"content": json.dumps(response), "usage": usage} for response in responses
    ])
    app = _app_with_model(model, temp_db_paths["tmp_path"])
    with TestClient(app) as client:
        assert client.put("/api/settings/diagnostics", json={"debug_mode": True}).status_code == 200
        _seed_provider(client)
        _seed_search(client)
        created = client.post("/api/subject-drafts", json={"title": "Python Prep"}).json()
        draft_id = created["draft_id"]
        route = f"/api/subject-drafts/{draft_id}"
        response = client.post(f"{route}/messages", json={
            "message": "Check the full curriculum and research.", "use_web_search": True,
        })
        assert response.status_code == 200, response.text
        events = _parse_sse(response.text)
        final = next(data for event, data in events if event == "final")
        assert events[-1][0] == "done"
        assert final["messages"][-1]["content"] == reply["message"]
        assert final["proposals"] == []
        assert len(model.recorded_messages) == 3
        first, second, third = model.recorded_messages
        assert first[0].content == second[0].content == third[0].content
        saved = client.get(route).json()
        assert json.loads(str(second[2].content))["context_read_result"]["value"] == saved["draft"]
        assert json.loads(str(third[3].content))["context_read_result"]["value"] == saved["research"]
        detail = _debug_detail(client, "/api/subject-drafts", draft_id,
                               final["messages"][-1]["metadata"]["builder_run_id"])
        calls = detail["usage"]["calls"]
        assert [c["builder_attempt"] for c in calls] == [1, 2, 3]
        assert all(c["builder_record_id"] == draft_id and c["role"] == "builder" for c in calls)
        llm_events = [event for event in detail["events"] if event["kind"] == "llm_attempt"]
        assert [event["output"]["retry_decision"] for event in llm_events] == [
            "read_context", "read_context", "accept_no_proposal",
        ]
        assert all(event["input"]["estimated_input_tokens"] > 0 for event in llm_events)
        later = client.post(f"{route}/messages", json={"message": "Thanks."})
        assert later.status_code == 200
        assert len(model.recorded_messages[3]) == 2


def test_builder_context_read_cannot_switch_drafts_or_repeat_indefinitely(
    temp_db_paths: dict[str, Path],
) -> None:
    model = TraceBuilderModel()
    app = _app_with_model(model, temp_db_paths["tmp_path"])
    with TestClient(app) as client:
        _seed_provider(client)
        other = client.post("/api/subject-drafts", json={"title": "Other private draft"}).json()
        current = client.post("/api/subject-drafts", json={"title": "Current draft"}).json()
        request = {
            "read_context": {"section": "draft", "draft_id": other["draft_id"]},
            "proposal": json.loads(_goal_response()["content"])["proposal"],
        }
        model.responses = [{"content": json.dumps(request)}]
        route = f"/api/subject-drafts/{current['draft_id']}"
        response = client.post(f"{route}/messages", json={"message": "Review the draft."})
        assert response.status_code == 200, response.text
        events = _parse_sse(response.text)
        final = next(data for event, data in events if event == "final")
        assert events[-1][0] == "done"
        assert "couldn't finish reviewing" in final["messages"][-1]["content"]
        assert client.get(route).json()["proposals"] == []
        assert len(model.recorded_messages) == 3
        result = json.loads(str(model.recorded_messages[-1][-1].content))["context_read_result"]
        assert "error" in result and "value" not in result
        assert all("Other private draft" not in str(m.content)
                   for call in model.recorded_messages for m in call)


def test_create_builder_run_trace_orders_events_redacts_payloads_and_attributes_usage(
    temp_db_paths: dict[str, Path],
) -> None:
    local_doc = temp_db_paths["tmp_path"] / "iterators.md"
    local_doc.write_text("Local notes: iterators expose __iter__ and __next__.", encoding="utf-8")
    model = TraceBuilderModel(responses=[_goal_response()])
    app = _app_with_model(model, temp_db_paths["tmp_path"])

    with TestClient(app) as client:
        assert client.put("/api/settings/diagnostics", json={"debug_mode": True}).status_code == 200
        _seed_provider(client)
        _seed_search(client)
        draft = client.post(
            "/api/subject-drafts",
            json={
                "title": "Python Prep",
                "description": (
                    "Trace secret sk-test-trace-secret and Bearer abc.def.ghi and "
                    "https://example.test/?key=leak-me"
                ),
                "use_web_search": True,
            },
        )
        assert draft.status_code == 201, draft.text
        draft_id = draft.json()["draft_id"]

        response = client.post(
            f"/api/subject-drafts/{draft_id}/messages",
            json={
                "message": (
                    "I want to learn Python for backend interviews. "
                    "Search key tvly-test-trace-key must stay private."
                ),
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
                "use_web_search": True,
                "local_paths": [str(local_doc)],
            },
        )
        assert response.status_code == 200, response.text
        events_frames = _parse_sse(response.text)
        final = next(data for name, data in events_frames if name == "final")
        debug_frames = [data for name, data in events_frames if name == "debug"]
        assert debug_frames
        assert debug_frames[0]["kind"] == "user_message"
        assert debug_frames[-1]["kind"] == "run_end"

        runs = _debug_runs(client, "/api/subject-drafts", draft_id)
        assert len(runs) == 1
        run = runs[0]
        assert run["run_id"]
        assert run["record_id"] == draft_id
        assert run["mode"] == "create"
        assert run["status"] == "completed"
        assert run["action"] in {"message", "send"}
        assert run["provider_id"] == "openai"
        assert run["model_id"] == "gpt-4o-mini"
        assert run["debug_captured"] is True
        assert isinstance(run["duration_ms"], int) and run["duration_ms"] >= 0
        run_id = run["run_id"]

        detail = _debug_detail(client, "/api/subject-drafts", draft_id, run_id)
        events = detail["events"]
        assert events
        assert [event["seq"] for event in events] == list(range(1, len(events) + 1))
        assert len({event["id"] for event in events}) == len(events)
        assert all(event["run_id"] == run_id for event in events)
        assert all(event["ts"] for event in events)
        assert all(event["payload_captured"] is True for event in events)
        assert events[0]["kind"] == "user_message"
        assert events[0]["parent_id"] is None
        assert events[-1]["kind"] == "run_end"
        assert events[-1]["parent_id"] is None
        assert events[-1]["status"] == "ok"
        assert run["event_count"] == len(events)

        node = next(event for event in events if event["kind"] == "graph_node" and event["name"] == "builder_turn")
        assert node["parent_id"] is None
        assert node["status"] == "ok"
        assert isinstance(node["duration_ms"], int) and node["duration_ms"] >= 0
        assert node["input"]["draft_id"] == draft_id
        assert node["output"]

        child_events = [
            event
            for event in events
            if event["kind"]
            not in {"user_message", "graph_node", "run_end"}
        ]
        assert child_events
        assert all(event["parent_id"] == node["id"] for event in child_events)

        tool_events = [event for event in events if event["kind"] == "tool"]
        tool_names = {event["name"] for event in tool_events}
        assert {"research", "search", "fetch", "read"} <= tool_names
        research_event = next(event for event in tool_events if event["name"] == "research")
        assert research_event["status"] == "ok"
        assert research_event["input"]["use_web_search"] is True
        assert research_event["input"]["local_paths"] == [str(local_doc)]
        assert research_event["output"]["search_primary_ok"] is True
        assert research_event["output"]["grounding_ready"] is True
        assert research_event["output"]["read_sources"]
        assert research_event["output"]["search_errors"] == []
        search_event = next(event for event in tool_events if event["name"] == "search")
        assert search_event["input"]["query"]
        assert search_event["output"]["result_count"] == 1
        fetch_event = next(event for event in tool_events if event["name"] == "fetch")
        assert fetch_event["input"]["url"].startswith("https://docs.example.test/guide")
        assert fetch_event["output"]["url"].startswith("https://docs.example.test/guide")
        read_event = next(event for event in tool_events if event["name"] == "read")
        assert read_event["input"]["path"] == str(local_doc)
        assert read_event["output"]["source_id"]
        assert read_event["output"]["chars"] > 0

        llm_event = next(event for event in events if event["kind"] == "llm_attempt")
        assert llm_event["status"] == "ok"
        assert llm_event["input"]["attempt"] == 1
        assert llm_event["input"]["provider_id"] == "openai"
        assert llm_event["input"]["model_id"] == "gpt-4o-mini"
        recorded = model.recorded_messages[0]
        expected_user = str(recorded[1].content)
        for secret in ("sk-test-trace-secret", "tvly-test-trace-key", "abc.def.ghi", "leak-me"):
            expected_user = expected_user.replace(secret, "[REDACTED]")
        assert llm_event["input"]["messages"] == [
            {"role": "system", "content": str(recorded[0].content)},
            {"role": "user", "content": expected_user},
        ]
        assert llm_event["output"]["raw_text"] == _goal_response()["content"]
        assert "backend interview" in llm_event["output"]["reasoning"]
        assert llm_event["output"]["usage"]["input_tokens"] == 120
        assert llm_event["output"]["usage"]["output_tokens"] == 24
        assert llm_event["output"]["usage"]["cached_input_tokens"] == 30
        assert llm_event["output"]["usage"]["total_tokens"] == 144
        assert llm_event["output"]["proposal"]["section"] == "goal"
        assert llm_event["output"]["validation_errors"] == []
        assert llm_event["output"]["retry_decision"] == "accept"

        validation_event = next(
            event
            for event in events
            if event["kind"] == "validation" and event["name"] == "Proposal validation"
        )
        assert validation_event["output"]["valid"] is True
        assert validation_event["output"]["errors"] == []

        grounding_validation = next(
            event
            for event in events
            if event["kind"] == "validation" and event["name"] == "Grounding check"
        )
        assert grounding_validation["output"]["grounding_ready"] is True
        assert grounding_validation["metadata"]["outcome"] == "grounded"

        proposal_event = next(event for event in events if event["kind"] == "proposal_saved")
        assert proposal_event["output"]["saved"] is True
        assert proposal_event["output"]["proposal_id"] == final["proposal"]["id"]
        assert proposal_event["output"]["revision"] == final["revision"]

        serialized_trace = json.dumps(
            {"run": detail["run"], "events": events, "usage": detail["usage"]},
            ensure_ascii=False,
        )
        for secret in ("sk-test-trace-secret", "tvly-test-trace-key", "abc.def.ghi", "leak-me"):
            assert secret not in serialized_trace
        assert "[REDACTED]" in serialized_trace
        assert search_event["input"]["query"]
        assert "tvly-test-trace-key" not in json.dumps(llm_event["input"])

        usage = detail["usage"]
        assert usage["totals"]["call_count"] == 1
        assert usage["totals"]["input_tokens"] == 120
        assert usage["totals"]["output_tokens"] == 24
        assert usage["totals"]["cached_input_tokens"] == 30
        assert usage["totals"]["total_tokens"] == 144
        assert usage["totals"]["cache_read_percent"] == 25.0
        call = usage["calls"][0]
        assert call["session_id"] is None
        assert call["role"] == "builder"
        assert call["kind"] == "foreground"
        assert call["builder_run_id"] == run_id
        assert call["builder_record_id"] == draft_id
        assert call["builder_mode"] == "create"
        assert call["builder_attempt"] == 1
        assert call["provider_id"] == "openai"
        assert call["model_id"] == "gpt-4o-mini"

        assert client.get("/api/sessions").json() == []
        assert final["messages"][-1]["metadata"]["usage"]["input_tokens"] == 120
        assert final["messages"][-1]["metadata"]["builder_run_id"] == run_id
        assert final["messages"][-1]["metadata"]["usage"]["calls"][0]["builder_attempt"] == 1

        # Runs are scoped to the owning record.
        other = client.post("/api/subject-drafts", json={"title": "Other"}).json()
        assert _debug_runs(client, "/api/subject-drafts", other["draft_id"]) == []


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


def _edit_proposal_response(
    title: str,
    *,
    malformed_subtopics: bool = False,
    usage: dict[str, Any] | None = None,
    reasoning: str | None = None,
) -> dict[str, Any]:
    topic: dict[str, Any] = {
        "id": "algo.graphs",
        "title": title,
        "description": "Graph algorithms topic",
    }
    if malformed_subtopics:
        topic["subtopics"] = ["algo.graphs.bfs"]
    return {
        "content": json.dumps(
            {
                "message": "Here is the corrected Topic update.",
                "proposal": {
                    "section": "topic",
                    "summary": f"Rename Graphs to {title}.",
                    "value": topic,
                },
            }
        ),
        "reasoning": reasoning,
        "usage": usage,
    }


def test_edit_builder_retries_capture_attempts_usage_repair_and_proposal_save(
    temp_db_paths: dict[str, Path],
) -> None:
    model = TraceBuilderModel(
        responses=[
            _edit_proposal_response(
                "Graph Theory",
                malformed_subtopics=True,
                reasoning="First attempt forgot to omit subtopics.",
                usage={
                    "input_tokens": 100,
                    "output_tokens": 10,
                    "total_tokens": 110,
                    "input_token_details": {"cache_read": 0},
                },
            ),
            _edit_proposal_response(
                "Graph Theory",
                reasoning="Second attempt preserves existing children.",
                usage={
                    "input_tokens": 200,
                    "output_tokens": 20,
                    "total_tokens": 220,
                    "input_token_details": {"cache_read": 50},
                },
            ),
        ]
    )
    app = _app_with_model(model, temp_db_paths["tmp_path"])

    with TestClient(app) as client:
        assert client.put("/api/settings/diagnostics", json={"debug_mode": True}).status_code == 200
        _seed_provider(client)
        _seed_subject_with_curriculum(client)
        edit = client.post("/api/subject-edits", json={"subject_id": "algo"})
        assert edit.status_code == 201, edit.text
        edit_id = edit.json()["edit_id"]

        response = client.post(
            f"/api/subject-edits/{edit_id}/messages",
            json={
                "message": "Rename the Graphs topic to Graph Theory.",
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        )
        assert response.status_code == 200, response.text
        frames = _parse_sse(response.text)
        final = next(data for name, data in frames if name == "final")
        assert final["proposal"]["section"] == "topic"

        runs = _debug_runs(client, "/api/subject-edits", edit_id)
        assert len(runs) == 1
        run = runs[0]
        assert run["mode"] == "edit"
        assert run["subject_id"] == "algo"
        assert run["status"] == "completed"
        assert run["debug_captured"] is True
        detail = _debug_detail(client, "/api/subject-edits", edit_id, run["run_id"])
        events = detail["events"]
        assert [event["seq"] for event in events] == list(range(1, len(events) + 1))
        node = next(event for event in events if event["kind"] == "graph_node")
        assert all(
            event["parent_id"] == node["id"]
            for event in events
            if event["kind"] not in {"user_message", "graph_node", "run_end"}
        )

        llm_events = [event for event in events if event["kind"] == "llm_attempt"]
        assert [event["input"]["attempt"] for event in llm_events] == [1, 2]
        assert len(model.recorded_messages) == 2
        assert llm_events[0]["output"]["validation_errors"][0]["code"] == "INVALID_TOPIC_SUBTOPICS"
        assert llm_events[0]["output"]["retry_decision"] == "retry_validation_feedback"
        assert llm_events[0]["output"]["usage"]["input_tokens"] == 100
        assert llm_events[0]["output"]["usage"]["cached_input_tokens"] == 0
        assert "omit subtopics" in llm_events[0]["output"]["reasoning"]
        assert llm_events[1]["output"]["retry_decision"] == "accept"
        assert llm_events[1]["output"]["usage"]["input_tokens"] == 200
        assert llm_events[1]["output"]["usage"]["cached_input_tokens"] == 50
        assert len(llm_events[1]["input"]["messages"]) == 4
        assert "INVALID_TOPIC_SUBTOPICS" in llm_events[1]["input"]["messages"][-1]["content"]
        assert "Second attempt preserves" in llm_events[1]["output"]["reasoning"]

        validation_events = [event for event in events if event["kind"] == "validation"]
        proposal_validations = [
            event for event in validation_events if event["name"] == "Proposal validation"
        ]
        assert len(proposal_validations) == 2
        assert proposal_validations[0]["status"] == "error"
        assert proposal_validations[0]["output"]["errors"][0]["code"] == "INVALID_TOPIC_SUBTOPICS"
        assert proposal_validations[0]["metadata"]["retry_decision"] == "retry_validation_feedback"
        assert proposal_validations[1]["status"] == "ok"
        assert proposal_validations[1]["output"]["valid"] is True
        repair_event = next(
            event for event in validation_events if event["name"] == "Edit repair decision"
        )
        assert repair_event["status"] == "ok"
        assert repair_event["output"]["attempts"] == 2
        assert repair_event["output"]["exhausted"] is False

        proposal_event = next(event for event in events if event["kind"] == "proposal_saved")
        assert proposal_event["output"]["saved"] is True
        assert proposal_event["output"]["proposal_id"] == final["proposal"]["id"]
        assert proposal_event["output"]["section"] == "topic"
        assert proposal_event["output"]["revision"] == final["revision"]

        usage = detail["usage"]
        assert usage["totals"]["call_count"] == 2
        assert usage["totals"]["input_tokens"] == 300
        assert usage["totals"]["output_tokens"] == 30
        assert usage["totals"]["cached_input_tokens"] == 50
        assert usage["totals"]["cache_read_percent"] == 16.7
        assert usage["totals"]["cached_input_complete"] is True
        calls = usage["calls"]
        assert [call["builder_attempt"] for call in calls] == [1, 2]
        assert all(call["session_id"] is None for call in calls)
        assert all(call["builder_run_id"] == run["run_id"] for call in calls)
        assert all(call["builder_record_id"] == edit_id for call in calls)
        assert all(call["builder_mode"] == "edit" for call in calls)
        assert set(usage["by_attempt"]) == {f"{run['run_id']}:1", f"{run['run_id']}:2"}
        assert usage["by_attempt"][f"{run['run_id']}:1"]["input_tokens"] == 100
        assert usage["by_attempt"][f"{run['run_id']}:2"]["input_tokens"] == 200
        assert usage["by_run"][run["run_id"]]["call_count"] == 2
        assert usage["by_record"][edit_id]["input_tokens"] == 300
        assert final["messages"][-1]["metadata"]["usage"]["call_count"] == 2
        assert final["messages"][-1]["metadata"]["usage"]["calls"][0]["builder_attempt"] == 1
        assert final["messages"][-1]["metadata"]["usage"]["calls"][1]["builder_attempt"] == 2


def test_debug_off_retains_compact_history_marks_payload_unavailable_and_keeps_usage(
    temp_db_paths: dict[str, Path],
) -> None:
    off_response = {
        "content": json.dumps(
            {
                "message": "PRIVATE_MODEL_REPLY_MARKER for the learner.",
                "proposal": {
                    "section": "goal",
                    "summary": "Set goal.",
                    "value": {
                        "purpose": "Backend interviews",
                        "urgency": "high",
                        "target_depth": "deep",
                        "target_date": None,
                        "coaching_profile": "",
                    },
                },
            }
        ),
        "reasoning": "PRIVATE_REASONING_MARKER hidden from trace.",
        "usage": {
            "input_tokens": 64,
            "output_tokens": 16,
            "total_tokens": 80,
            "input_token_details": {"cache_read": 0},
        },
    }
    on_response = {
        "content": json.dumps(
            {
                "message": "Second reply with debug capture enabled.",
                "proposal": {
                    "section": "milestones",
                    "summary": "Set milestones.",
                    "value": [
                        {"id": "base", "label": "Base", "description": "Basics", "default_level": 1.5}
                    ],
                },
            }
        ),
        "usage": {"input_tokens": 80, "output_tokens": 20, "total_tokens": 100},
    }
    model = TraceBuilderModel(responses=[off_response, on_response])
    app = _app_with_model(model, temp_db_paths["tmp_path"])

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_search(client)
        draft = client.post(
            "/api/subject-drafts",
            json={
                "title": "Python Prep",
                "description": "No debug capture yet; sk-test-trace-secret must not persist.",
                "use_web_search": True,
            },
        )
        draft_id = draft.json()["draft_id"]
        first = client.post(
            f"/api/subject-drafts/{draft_id}/messages",
            json={
                "message": "PRIVATE_USER_MESSAGE_MARKER with sk-test-trace-secret.",
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        )
        assert first.status_code == 200, first.text
        first_frames = _parse_sse(first.text)
        assert not any(name == "debug" for name, _ in first_frames)
        first_final = next(data for name, data in first_frames if name == "final")
        assert "PRIVATE_MODEL_REPLY_MARKER" in first_final["assistant_message"]

        runs = _debug_runs(client, "/api/subject-drafts", draft_id)
        assert len(runs) == 1
        off_run = runs[0]
        assert off_run["debug_captured"] is False
        assert off_run["status"] == "completed"
        off_detail = _debug_detail(
            client, "/api/subject-drafts", draft_id, off_run["run_id"]
        )
        off_events = off_detail["events"]
        assert [event["seq"] for event in off_events] == list(range(1, len(off_events) + 1))
        assert all(event["payload_captured"] is False for event in off_events)
        assert all(
            event["input"] is None
            and event["action"] is None
            and event["output"] is None
            for event in off_events
        )
        assert all(
            event["metadata"].get("payload_captured") is False
            and event["metadata"].get("payload_unavailable_reason")
            == "payload not captured — Debug Mode was off"
            for event in off_events
        )
        assert off_events[0]["kind"] == "user_message"
        assert off_events[-1]["kind"] == "run_end"
        assert off_events[-1]["status"] == "ok"
        assert any(event["kind"] == "graph_node" for event in off_events)
        assert any(event["kind"] == "llm_attempt" for event in off_events)
        proposal_validations = [
            event for event in off_events if event["name"] == "Proposal validation"
        ]
        assert len(proposal_validations) == 1
        assert proposal_validations[0]["metadata"]["outcome"] == "valid"
        assert proposal_validations[0]["metadata"]["retry_decision"] == "accept"
        assert any(event["kind"] == "proposal_saved" for event in off_events)
        off_trace_json = json.dumps(off_events, ensure_ascii=False)
        for marker in (
            "PRIVATE_USER_MESSAGE_MARKER",
            "PRIVATE_MODEL_REPLY_MARKER",
            "PRIVATE_REASONING_MARKER",
            "sk-test-trace-secret",
            "Return ONLY one JSON object",
        ):
            assert marker not in off_trace_json
        assert "PRIVATE_USER_MESSAGE_MARKER" not in json.dumps(off_run, ensure_ascii=False)

        off_usage = off_detail["usage"]
        assert off_usage["totals"]["call_count"] == 1
        assert off_usage["totals"]["input_tokens"] == 64
        assert off_usage["totals"]["output_tokens"] == 16
        assert off_usage["totals"]["cached_input_tokens"] == 0
        assert off_usage["calls"][0]["builder_attempt"] == 1
        assert off_usage["calls"][0]["builder_run_id"] == off_run["run_id"]
        assert first_final["messages"][-1]["metadata"]["usage"]["input_tokens"] == 64

        # Turning Debug Mode on adds full capture for the next run only; history remains.
        assert client.put("/api/settings/diagnostics", json={"debug_mode": True}).status_code == 200
        second = client.post(
            f"/api/subject-drafts/{draft_id}/messages",
            json={"message": "Add milestones for the goal."},
        )
        assert second.status_code == 200, second.text
        runs_after = _debug_runs(client, "/api/subject-drafts", draft_id)
        assert len(runs_after) == 2
        assert [run["debug_captured"] for run in runs_after] == [False, True]
        assert runs_after[0]["run_id"] == off_run["run_id"]
        on_detail = _debug_detail(
            client, "/api/subject-drafts", draft_id, runs_after[1]["run_id"]
        )
        on_events = on_detail["events"]
        assert all(event["payload_captured"] is True for event in on_events)
        assert on_events[0]["input"]["message"] == "Add milestones for the goal."
        assert any(
            event["kind"] == "llm_attempt"
            and event["output"]["raw_text"] == on_response["content"]
            for event in on_events
        )
        off_again = _debug_detail(
            client, "/api/subject-drafts", draft_id, off_run["run_id"]
        )
        assert len(off_again["events"]) == len(off_events)


def test_builder_trace_explicitly_truncates_oversized_payloads_with_sizes(
    temp_db_paths: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("WORKBENCH_BUILDER_TRACE_MAX_CHARS", "800")
    long_message = "user-payload-" + ("x" * 4000)
    long_reply = "model-reply-" + ("y" * 4000)
    model = TraceBuilderModel(
        responses=[
            {
                "content": json.dumps({"message": long_reply, "proposal": None}),
                "reasoning": "reasoning-" + ("z" * 2000),
                "usage": {"input_tokens": 50, "output_tokens": 20, "total_tokens": 70},
            }
        ]
    )
    app = _app_with_model(model, temp_db_paths["tmp_path"])

    with TestClient(app) as client:
        assert client.put("/api/settings/diagnostics", json={"debug_mode": True}).status_code == 200
        _seed_provider(client)
        draft = client.post("/api/subject-drafts", json={"title": "Trace truncation"}).json()
        draft_id = draft["draft_id"]
        response = client.post(
            f"/api/subject-drafts/{draft_id}/messages",
            json={
                "message": long_message,
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
                "use_web_search": False,
            },
        )
        assert response.status_code == 200, response.text
        runs = _debug_runs(client, "/api/subject-drafts", draft_id)
        run = runs[0]
        detail = _debug_detail(client, "/api/subject-drafts", draft_id, run["run_id"])
        events = detail["events"]

        user_event = next(event for event in events if event["kind"] == "user_message")
        assert user_event["truncated"] is True
        assert "input" in user_event["truncated_fields"]
        user_flag = user_event["truncation"]["input"]
        assert user_flag["truncated"] is True
        assert user_flag["original_chars"] > user_flag["stored_chars"]
        assert user_flag["original_bytes"] > user_flag["stored_bytes"]
        assert user_flag["stored_chars"] <= 800
        assert isinstance(user_event["input"], dict)
        assert "[TRUNCATED:" in user_event["input"]["message"]
        assert "original" in user_event["input"]["message"]
        assert "chars" in user_event["input"]["message"]
        assert "bytes" in user_event["input"]["message"]
        assert len(user_event["input"]["message"]) < len(long_message)

        llm_event = next(event for event in events if event["kind"] == "llm_attempt")
        assert llm_event["truncated"] is True
        output_flag = llm_event["truncation"]["output"]
        assert output_flag["truncated"] is True
        assert output_flag["original_chars"] > output_flag["stored_chars"]
        assert output_flag["original_bytes"] > output_flag["stored_bytes"]
        assert output_flag["stored_chars"] <= 800
        assert "[TRUNCATED:" in llm_event["output"]["raw_text"]
        assert "TRUNCATED" in llm_event["output"]["reasoning"]
        assert llm_event["output"]["usage"]["input_tokens"] == 50

        # Large input/output fields stay bounded and never silently disappear.
        for field_name in ("input", "action", "output", "metadata"):
            for event in events:
                if field_name in event["truncation"]:
                    flag = event["truncation"][field_name]
                    assert flag["original_chars"] >= flag["stored_chars"]
                    assert flag["original_bytes"] >= flag["stored_bytes"]


class TraceErrorModel(BaseChatModel):
    message: str = "provider failed"

    @property
    def _llm_type(self) -> str:
        return "fake-trace-error"

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        raise RuntimeError(self.message)


def test_builder_provider_failure_records_redacted_error_closes_run_and_keeps_partial_trace(
    temp_db_paths: dict[str, Path],
) -> None:
    secret = "sk-test-failure-secret"
    model = TraceErrorModel(message=f"Provider exploded with {secret} and Bearer abc.def.ghi")
    app = _app_with_model(model, temp_db_paths["tmp_path"])
    with TestClient(app) as client:
        assert client.put("/api/settings/diagnostics", json={"debug_mode": True}).status_code == 200
        _seed_provider(client, api_key=secret)
        draft = client.post("/api/subject-drafts", json={"title": "Failure trace"}).json()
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
        frames = _parse_sse(response.text)
        assert any(name == "error" for name, _ in frames)
        error_frame = next(data for name, data in frames if name == "error")
        assert secret not in json.dumps(error_frame, ensure_ascii=False)
        done_frame = next(data for name, data in frames if name == "done")
        assert done_frame["aborted"] is True

        runs = _debug_runs(client, "/api/subject-drafts", draft_id)
        assert len(runs) == 1
        run = runs[0]
        assert run["status"] == "failed"
        assert run["error_code"] == "STREAM_ERROR"
        assert secret not in json.dumps(run, ensure_ascii=False)
        detail = _debug_detail(client, "/api/subject-drafts", draft_id, run["run_id"])
        events = detail["events"]
        assert [event["seq"] for event in events] == list(range(1, len(events) + 1))
        assert events[0]["kind"] == "user_message"
        assert events[-1]["kind"] == "run_end"
        assert events[-1]["status"] == "error"
        assert events[-1]["metadata"]["aborted"] is False
        assert events[-1]["metadata"]["error_code"] == "STREAM_ERROR"
        node = next(event for event in events if event["kind"] == "graph_node")
        assert node["status"] == "error"
        llm_event = next(event for event in events if event["kind"] == "llm_attempt")
        assert llm_event["status"] == "error"
        assert llm_event["output"]["error_code"] == "RuntimeError"
        error_event = next(event for event in events if event["kind"] == "error")
        assert error_event["status"] == "error"
        assert error_event["output"]["code"] == "STREAM_ERROR"
        assert error_event["output"]["message"]
        trace_json = json.dumps(
            {"run": detail["run"], "events": events}, ensure_ascii=False
        )
        assert secret not in trace_json
        assert "abc.def.ghi" not in trace_json
        assert "[REDACTED]" in trace_json
        assert detail["usage"]["totals"]["call_count"] == 0


def test_edit_factual_addition_records_research_tools_and_grounding_decisions(
    temp_db_paths: dict[str, Path],
) -> None:
    subtopic_response = {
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
    model = TraceBuilderModel(responses=[subtopic_response, subtopic_response])
    app = _app_with_model(model, temp_db_paths["tmp_path"])

    with TestClient(app) as client:
        assert client.put("/api/settings/diagnostics", json={"debug_mode": True}).status_code == 200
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
        final = next(
            data for name, data in _parse_sse(response.text) if name == "final"
        )
        assert final["proposal"]["section"] == "subtopic"
        run = _debug_runs(client, "/api/subject-edits", edit_id)[0]
        assert run["mode"] == "edit"
        detail = _debug_detail(client, "/api/subject-edits", edit_id, run["run_id"])
        events = detail["events"]
        node = next(event for event in events if event["kind"] == "graph_node")
        assert all(
            event["parent_id"] == node["id"]
            for event in events
            if event["kind"] not in {"user_message", "graph_node", "run_end"}
        )
        tool_names = {event["name"] for event in events if event["kind"] == "tool"}
        assert {"research", "search", "fetch"} <= tool_names
        research = next(
            event for event in events if event["kind"] == "tool" and event["name"] == "research"
        )
        assert research["status"] == "ok"
        assert research["output"]["grounding_ready"] is True
        assert research["output"]["search_primary_ok"] is True
        grounding_checks = [
            event
            for event in events
            if event["kind"] == "validation" and event["name"] == "Grounding check"
        ]
        assert len(grounding_checks) >= 2
        assert all(event["status"] == "ok" for event in grounding_checks)
        llm_events = [event for event in events if event["kind"] == "llm_attempt"]
        assert len(llm_events) == 1
        assert llm_events[0]["output"]["usage"]["input_tokens"] == 90
        assert "WEB-BUILDER-GUIDE" in json.dumps(
            llm_events[0]["input"]["messages"], ensure_ascii=False
        )
        proposal_event = next(event for event in events if event["kind"] == "proposal_saved")
        assert proposal_event["output"]["saved"] is True
        assert proposal_event["output"]["proposal_id"] == final["proposal"]["id"]


class BlockingBuilderModel(BaseChatModel):
    started_event: Any = None
    release_event: Any = None

    @property
    def _llm_type(self) -> str:
        return "fake-trace-blocking"

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        raise NotImplementedError

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        if self.started_event is not None:
            self.started_event.set()
        if self.release_event is not None:
            await self.release_event.wait()
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="{}"))])


@pytest.mark.asyncio
async def test_builder_client_disconnect_closes_aborted_run_with_partial_trace(
    temp_db_paths: dict[str, Path],
) -> None:
    model = BlockingBuilderModel()
    model.started_event = asyncio.Event()
    model.release_event = asyncio.Event()
    app = _app_with_model(model, temp_db_paths["tmp_path"])
    with TestClient(app) as client:
        assert client.put("/api/settings/diagnostics", json={"debug_mode": True}).status_code == 200
        _seed_provider(client)
        draft = client.post("/api/subject-drafts", json={"title": "Abort trace"}).json()
        draft_id = draft["draft_id"]

    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            request_task = asyncio.create_task(
                client.post(
                    f"/api/subject-drafts/{draft_id}/messages",
                    json={
                        "message": "Wait forever until the client disconnects.",
                        "provider_id": "openai",
                        "model_id": "gpt-4o-mini",
                        "use_web_search": False,
                    },
                )
            )
            await asyncio.wait_for(model.started_event.wait(), timeout=3)
            request_task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await request_task

            deadline = time.monotonic() + 3
            runs: list[dict[str, Any]] = []
            while time.monotonic() < deadline:
                listing = await client.get(
                    f"/api/subject-drafts/{draft_id}/debug"
                )
                assert listing.status_code == 200, listing.text
                runs = listing.json()["runs"]
                if runs and runs[0]["status"] != "running":
                    break
                await asyncio.sleep(0.02)
            assert runs, "builder run should exist after the turn started"
            run = runs[0]
            assert run["status"] == "aborted"
            assert run["aborted"] is True
            assert run["duration_ms"] >= 0
            detail_response = await client.get(
                f"/api/subject-drafts/{draft_id}/debug/runs/{run['run_id']}"
            )
            assert detail_response.status_code == 200, detail_response.text
            events = detail_response.json()["events"]
            assert [event["seq"] for event in events] == list(range(1, len(events) + 1))
            assert events[0]["kind"] == "user_message"
            assert events[-1]["kind"] == "run_end"
            assert events[-1]["status"] == "aborted"
            assert events[-1]["metadata"]["aborted"] is True
            node = next(event for event in events if event["kind"] == "graph_node")
            assert node["status"] == "aborted"
            assert isinstance(node["duration_ms"], int) and node["duration_ms"] >= 0
            assert all(event["status"] != "running" for event in events)
    finally:
        model.release_event.set()
