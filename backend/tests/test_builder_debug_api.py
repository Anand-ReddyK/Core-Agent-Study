"""HTTP/SSE tests for #67 builder debug read API and live debug frames."""

from __future__ import annotations

import asyncio
import json
import sqlite3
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


class DebugBuilderModel(BaseChatModel):
    responses: list[dict[str, Any]] = Field(default_factory=list)
    recorded_messages: list[list[BaseMessage]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "fake-debug-builder"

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
    api_key: str = "sk-test-debug-secret",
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


def _app_with_model(model: BaseChatModel, tmp_path: Path):
    app = create_app()
    app.state.model_factory = lambda provider, model_id, session_id=None: model
    app.state.allowed_doc_roots = (tmp_path,)
    return app


def _table_counts(db_path: Path) -> dict[str, int]:
    with sqlite3.connect(db_path) as con:
        tables = [
            row[0]
            for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        ]
        return {
            table: int(con.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
            for table in sorted(tables)
        }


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
            "source_ids": [],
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


def test_edit_debug_endpoints_retries_share_shape_scope_and_do_not_mutate(
    temp_db_paths: dict[str, Path],
) -> None:
    model = DebugBuilderModel(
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
                "use_web_search": False,
            },
        )
        assert response.status_code == 200, response.text
        frames = _parse_sse(response.text)
        non_debug = [name for name, _ in frames if name != "debug"]
        debug_frames = [data for name, data in frames if name == "debug"]
        assert debug_frames
        assert non_debug.index("interrupt") < non_debug.index("final") < non_debug.index("done")
        assert frames[-1][0] == "done"
        assert debug_frames[-1]["kind"] == "run_end"
        assert debug_frames[-1]["status"] == "ok"
        run_id = debug_frames[0]["run_id"]
        final = next(data for name, data in frames if name == "final")
        assert final["proposal"]["section"] == "topic"

        listed = client.get(f"/api/subject-edits/{edit_id}/debug")
        assert listed.status_code == 200, listed.text
        list_payload = listed.json()
        assert set(list_payload) == {"runs", "latest_run_id"}
        assert list_payload["latest_run_id"] == run_id
        assert len(list_payload["runs"]) == 1
        run_summary = list_payload["runs"][0]
        assert run_summary["run_id"] == run_id
        assert run_summary["mode"] == "edit"
        assert run_summary["subject_id"] == "algo"
        assert run_summary["status"] == "completed"
        assert run_summary["debug_captured"] is True

        before_edit_state = client.get(f"/api/subject-edits/{edit_id}").json()
        before_subject = client.get("/api/subjects/algo").json()
        before_counts = _table_counts(temp_db_paths["workbench_db"])
        detail_response = client.get(
            f"/api/subject-edits/{edit_id}/debug/runs/{run_id}"
        )
        assert detail_response.status_code == 200, detail_response.text
        detail = detail_response.json()
        assert set(detail) == {"run", "events", "usage", "prompts", "validation"}
        assert detail["run"]["run_id"] == run_id
        assert detail["run"]["mode"] == "edit"
        events = detail["events"]
        assert [event["seq"] for event in events] == list(range(1, len(events) + 1))
        assert events[0]["kind"] == "user_message"
        assert events[-1]["kind"] == "run_end"
        assert all(event["payload_captured"] is True for event in events)
        assert [event["input"]["attempt"] for event in events if event["kind"] == "llm_attempt"] == [1, 2]
        assert len(detail["prompts"]) == 2
        assert [prompt["attempt"] for prompt in detail["prompts"]] == [1, 2]
        assert detail["prompts"][0]["payload_captured"] is True
        assert detail["prompts"][0]["messages"]
        assert "First attempt forgot" in detail["prompts"][0]["reasoning"]
        assert "INVALID_TOPIC_SUBTOPICS" in json.dumps(
            detail["prompts"][1]["messages"], ensure_ascii=False
        )
        validation_names = {event["name"] for event in detail["validation"]}
        assert {"Proposal validation", "Edit repair decision"} <= validation_names
        assert detail["usage"]["totals"]["call_count"] == 2
        assert detail["usage"]["totals"]["input_tokens"] == 300
        assert detail["usage"]["totals"]["output_tokens"] == 30
        assert detail["usage"]["totals"]["cached_input_tokens"] == 50
        assert detail["usage"]["totals"]["total_tokens"] == 330
        assert [call["builder_attempt"] for call in detail["usage"]["calls"]] == [1, 2]
        assert all(call["builder_run_id"] == run_id for call in detail["usage"]["calls"])
        assert all(call["builder_record_id"] == edit_id for call in detail["usage"]["calls"])
        assert all(call["builder_mode"] == "edit" for call in detail["usage"]["calls"])

        # Read-only: edit state, subject, proposals, and session tables untouched.
        assert client.get(f"/api/subject-edits/{edit_id}").json() == before_edit_state
        assert client.get("/api/subjects/algo").json() == before_subject
        assert _table_counts(temp_db_paths["workbench_db"]) == before_counts
        assert before_counts.get("sessions", 0) == 0
        assert before_counts.get("session_turns", 0) == 0
        assert before_counts.get("session_events", 0) == 0

        # Draft endpoints reject edit records; edit endpoints reject drafts/other edits.
        assert client.get(f"/api/subject-drafts/{edit_id}/debug").status_code == 404
        draft = client.post("/api/subject-drafts", json={"title": "Draft scope"}).json()
        assert client.get(f"/api/subject-edits/{draft['draft_id']}/debug").status_code == 404
        other_edit = client.post("/api/subject-edits", json={"subject_id": "algo"})
        assert other_edit.status_code == 201, other_edit.text
        other_edit_id = other_edit.json()["edit_id"]
        assert client.get(f"/api/subject-edits/{other_edit_id}/debug").json() == {
            "runs": [],
            "latest_run_id": None,
        }
        assert (
            client.get(
                f"/api/subject-edits/{other_edit_id}/debug/runs/{run_id}"
            ).status_code
            == 404
        )
        assert (
            client.get(
                f"/api/subject-edits/{edit_id}/debug/runs/missing"
            ).status_code
            == 404
        )


def test_debug_off_marks_payload_unavailable_then_history_reloads_across_app(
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
                        {
                            "id": "base",
                            "label": "Base",
                            "description": "Basics",
                            "default_level": 1.5,
                        }
                    ],
                },
            }
        ),
        "usage": {"input_tokens": 80, "output_tokens": 20, "total_tokens": 100},
    }
    model = DebugBuilderModel(responses=[off_response, on_response])
    app = _app_with_model(model, temp_db_paths["tmp_path"])

    with TestClient(app) as client:
        _seed_provider(client)
        draft = client.post(
            "/api/subject-drafts",
            json={"title": "Debug off history", "description": "No capture yet"},
        )
        draft_id = draft.json()["draft_id"]
        first = client.post(
            f"/api/subject-drafts/{draft_id}/messages",
            json={
                "message": "PRIVATE_USER_MESSAGE_MARKER with sk-test-debug-secret.",
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
                "use_web_search": False,
            },
        )
        assert first.status_code == 200, first.text
        first_frames = _parse_sse(first.text)
        assert not any(name == "debug" for name, _ in first_frames)

        listed = client.get(f"/api/subject-drafts/{draft_id}/debug").json()
        assert len(listed["runs"]) == 1
        off_run = listed["runs"][0]
        assert off_run["debug_captured"] is False
        assert listed["latest_run_id"] == off_run["run_id"]
        detail = client.get(
            f"/api/subject-drafts/{draft_id}/debug/runs/{off_run['run_id']}"
        ).json()
        assert detail["run"]["debug_captured"] is False
        assert [event["seq"] for event in detail["events"]] == list(
            range(1, len(detail["events"]) + 1)
        )
        assert detail["events"][0]["kind"] == "user_message"
        assert detail["events"][-1]["kind"] == "run_end"
        assert all(event["payload_captured"] is False for event in detail["events"])
        assert all(
            event["input"] is None
            and event["action"] is None
            and event["output"] is None
            for event in detail["events"]
        )
        assert all(
            event["metadata"].get("payload_captured") is False
            and event["metadata"].get("payload_unavailable_reason")
            == "payload not captured — Debug Mode was off"
            for event in detail["events"]
        )
        assert len(detail["prompts"]) == 1
        off_prompt = detail["prompts"][0]
        assert off_prompt["attempt"] == 1
        assert off_prompt["payload_captured"] is False
        assert off_prompt["messages"] is None
        assert (
            off_prompt["payload_unavailable_reason"]
            == "payload not captured — Debug Mode was off"
        )
        assert detail["validation"]
        assert detail["usage"]["totals"]["call_count"] == 1
        assert detail["usage"]["totals"]["input_tokens"] == 64
        off_detail_json = json.dumps(detail, ensure_ascii=False)
        for marker in (
            "PRIVATE_USER_MESSAGE_MARKER",
            "PRIVATE_MODEL_REPLY_MARKER",
            "PRIVATE_REASONING_MARKER",
            "sk-test-debug-secret",
        ):
            assert marker not in off_detail_json

        assert client.put("/api/settings/diagnostics", json={"debug_mode": True}).status_code == 200
        second = client.post(
            f"/api/subject-drafts/{draft_id}/messages",
            json={"message": "Add milestones for the goal."},
        )
        assert second.status_code == 200, second.text
        second_frames = _parse_sse(second.text)
        assert any(name == "debug" for name, _ in second_frames)
        listed_after = client.get(f"/api/subject-drafts/{draft_id}/debug").json()
        assert len(listed_after["runs"]) == 2
        assert [run["debug_captured"] for run in listed_after["runs"]] == [False, True]
        assert listed_after["runs"][0]["run_id"] == off_run["run_id"]
        on_run_id = listed_after["runs"][1]["run_id"]
        assert listed_after["latest_run_id"] == on_run_id
        on_detail = client.get(
            f"/api/subject-drafts/{draft_id}/debug/runs/{on_run_id}"
        ).json()
        assert on_detail["run"]["debug_captured"] is True
        assert all(event["payload_captured"] is True for event in on_detail["events"])
        assert on_detail["prompts"][0]["messages"]
        assert on_detail["events"][0]["input"]["message"] == "Add milestones for the goal."
        off_again = client.get(
            f"/api/subject-drafts/{draft_id}/debug/runs/{off_run['run_id']}"
        ).json()
        assert off_again["events"] == detail["events"]

    # History reloads from durable storage on a fresh app instance.
    reloaded_app = create_app()
    with TestClient(reloaded_app) as reload_client:
        reloaded_list = reload_client.get(
            f"/api/subject-drafts/{draft_id}/debug"
        ).json()
        assert reloaded_list == listed_after
        reloaded_detail = reload_client.get(
            f"/api/subject-drafts/{draft_id}/debug/runs/{on_run_id}"
        ).json()
        assert reloaded_detail == on_detail
        reloaded_off = reload_client.get(
            f"/api/subject-drafts/{draft_id}/debug/runs/{off_run['run_id']}"
        ).json()
        assert reloaded_off == detail
        assert sum(_table_counts(temp_db_paths["checkpoints_db"]).values()) == 0


class DebugErrorModel(BaseChatModel):
    message: str = "provider failed"

    @property
    def _llm_type(self) -> str:
        return "fake-debug-error"

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        raise RuntimeError(self.message)


def test_failed_run_streams_additive_debug_frames_and_detail_retains_partial_trace(
    temp_db_paths: dict[str, Path],
) -> None:
    secret = "sk-test-debug-failure-secret"
    model = DebugErrorModel(message=f"Provider exploded with {secret} and Bearer abc.def.ghi")
    app = _app_with_model(model, temp_db_paths["tmp_path"])
    with TestClient(app) as client:
        assert client.put("/api/settings/diagnostics", json={"debug_mode": True}).status_code == 200
        _seed_provider(client, api_key=secret)
        draft = client.post(
            "/api/subject-drafts", json={"title": "Failed debug flow"}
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
        frames = _parse_sse(response.text)
        non_debug = [name for name, _ in frames if name != "debug"]
        debug_frames = [data for name, data in frames if name == "debug"]
        assert non_debug[-2:] == ["error", "done"]
        assert frames[-1][0] == "done"
        assert debug_frames[-1]["kind"] == "run_end"
        assert debug_frames[-1]["status"] == "error"
        assert "error" in {frame["kind"] for frame in debug_frames}
        assert secret not in json.dumps(debug_frames, ensure_ascii=False)
        assert secret not in json.dumps(frames, ensure_ascii=False)

        listed = client.get(f"/api/subject-drafts/{draft_id}/debug").json()
        assert len(listed["runs"]) == 1
        run = listed["runs"][0]
        run_id = run["run_id"]
        assert run["status"] == "failed"
        assert run["error_code"] == "STREAM_ERROR"
        assert run["debug_captured"] is True
        detail = client.get(
            f"/api/subject-drafts/{draft_id}/debug/runs/{run_id}"
        ).json()
        assert detail["run"]["status"] == "failed"
        events = detail["events"]
        assert [event["seq"] for event in events] == list(range(1, len(events) + 1))
        assert events[0]["kind"] == "user_message"
        assert events[-1]["kind"] == "run_end"
        assert events[-1]["status"] == "error"
        assert events[-1]["metadata"]["error_code"] == "STREAM_ERROR"
        error_event = next(event for event in events if event["kind"] == "error")
        assert error_event["output"]["code"] == "STREAM_ERROR"
        assert any(event["kind"] == "llm_attempt" and event["status"] == "error" for event in events)
        detail_json = json.dumps(detail, ensure_ascii=False)
        assert secret not in detail_json
        assert "abc.def.ghi" not in detail_json
        assert "[REDACTED]" in detail_json
        assert detail["prompts"]
        assert detail["prompts"][0]["attempt"] == 1
        assert detail["usage"]["totals"]["call_count"] == 0
        assert client.get("/api/sessions").json() == []


class DebugBlockingModel(BaseChatModel):
    started_event: Any = None
    release_event: Any = None

    @property
    def _llm_type(self) -> str:
        return "fake-debug-blocking"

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
async def test_running_run_detail_and_cancelled_run_aborted_partial_trace(
    temp_db_paths: dict[str, Path],
) -> None:
    model = DebugBlockingModel()
    model.started_event = asyncio.Event()
    model.release_event = asyncio.Event()
    app = _app_with_model(model, temp_db_paths["tmp_path"])
    with TestClient(app) as client:
        assert client.put("/api/settings/diagnostics", json={"debug_mode": True}).status_code == 200
        _seed_provider(client)
        draft = client.post("/api/subject-drafts", json={"title": "Running debug flow"}).json()
        draft_id = draft["draft_id"]

    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            request_task = asyncio.create_task(
                client.post(
                    f"/api/subject-drafts/{draft_id}/messages",
                    json={
                        "message": "Wait until debug detail is inspected.",
                        "provider_id": "openai",
                        "model_id": "gpt-4o-mini",
                        "use_web_search": False,
                    },
                )
            )
            await asyncio.wait_for(model.started_event.wait(), timeout=3)
            running_list = await client.get(f"/api/subject-drafts/{draft_id}/debug")
            assert running_list.status_code == 200, running_list.text
            running_payload = running_list.json()
            assert len(running_payload["runs"]) == 1
            running_run = running_payload["runs"][0]
            assert running_run["status"] == "running"
            assert running_run["debug_captured"] is True
            run_id = running_run["run_id"]
            assert running_payload["latest_run_id"] == run_id
            running_detail = (
                await client.get(
                    f"/api/subject-drafts/{draft_id}/debug/runs/{run_id}"
                )
            ).json()
            assert running_detail["run"]["status"] == "running"
            running_events = running_detail["events"]
            assert [event["seq"] for event in running_events] == list(
                range(1, len(running_events) + 1)
            )
            assert running_events[0]["kind"] == "user_message"
            node_event = next(
                event for event in running_events if event["kind"] == "graph_node"
            )
            assert node_event["status"] == "running"
            assert all(event["kind"] != "run_end" for event in running_events)
            assert running_detail["prompts"] == []
            assert running_detail["usage"]["totals"]["call_count"] == 0

            model.release_event.set()
            response = await asyncio.wait_for(request_task, timeout=5)
            assert response.status_code == 200, response.text
            completed_frames = _parse_sse(response.text)
            assert any(name == "debug" for name, _ in completed_frames)
            assert completed_frames[-1][0] == "done"
            completed_detail = (
                await client.get(
                    f"/api/subject-drafts/{draft_id}/debug/runs/{run_id}"
                )
            ).json()
            assert completed_detail["run"]["status"] == "completed"
            assert completed_detail["events"][-1]["kind"] == "run_end"
            assert completed_detail["events"][-1]["status"] == "ok"
            assert completed_detail["prompts"]
            assert all(
                event["status"] != "running"
                for event in completed_detail["events"]
            )

            # A cancelled turn remains inspectable as an aborted partial trace.
            abort_model = DebugBlockingModel()
            abort_model.started_event = asyncio.Event()
            abort_model.release_event = asyncio.Event()
            app.state.model_factory = (
                lambda provider, model_id, session_id=None: abort_model
            )
            abort_draft = (
                await client.post("/api/subject-drafts", json={"title": "Abort debug flow"})
            ).json()
            abort_draft_id = abort_draft["draft_id"]
            abort_task = asyncio.create_task(
                client.post(
                    f"/api/subject-drafts/{abort_draft_id}/messages",
                    json={
                        "message": "Wait forever until the client disconnects.",
                        "provider_id": "openai",
                        "model_id": "gpt-4o-mini",
                        "use_web_search": False,
                    },
                )
            )
            await asyncio.wait_for(abort_model.started_event.wait(), timeout=3)
            abort_task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await abort_task

            deadline = time.monotonic() + 3
            aborted_runs: list[dict[str, Any]] = []
            while time.monotonic() < deadline:
                aborted_list = await client.get(
                    f"/api/subject-drafts/{abort_draft_id}/debug"
                )
                aborted_runs = aborted_list.json()["runs"]
                if aborted_runs and aborted_runs[0]["status"] != "running":
                    break
                await asyncio.sleep(0.02)
            assert aborted_runs
            aborted_run = aborted_runs[0]
            assert aborted_run["status"] == "aborted"
            assert aborted_run["debug_captured"] is True
            aborted_detail = (
                await client.get(
                    f"/api/subject-drafts/{abort_draft_id}/debug/runs/"
                    f"{aborted_run['run_id']}"
                )
            ).json()
            aborted_events = aborted_detail["events"]
            assert [event["seq"] for event in aborted_events] == list(
                range(1, len(aborted_events) + 1)
            )
            assert aborted_events[0]["kind"] == "user_message"
            assert aborted_events[-1]["kind"] == "run_end"
            assert aborted_events[-1]["status"] == "aborted"
            assert aborted_events[-1]["metadata"]["aborted"] is True
            aborted_node = next(
                event for event in aborted_events if event["kind"] == "graph_node"
            )
            assert aborted_node["status"] == "aborted"
            assert all(event["status"] != "running" for event in aborted_events)
    finally:
        model.release_event.set()


def test_create_debug_endpoints_and_live_debug_frames_full_capture_read_only(
    temp_db_paths: dict[str, Path],
) -> None:
    model = DebugBuilderModel(responses=[_goal_response()])
    app = _app_with_model(model, temp_db_paths["tmp_path"])

    with TestClient(app) as client:
        assert client.put("/api/settings/diagnostics", json={"debug_mode": True}).status_code == 200
        _seed_provider(client)
        draft = client.post(
            "/api/subject-drafts",
            json={"title": "Debug API Create", "description": "Create debug flow"},
        )
        assert draft.status_code == 201, draft.text
        draft_id = draft.json()["draft_id"]

        response = client.post(
            f"/api/subject-drafts/{draft_id}/messages",
            json={
                "message": "I want to learn Python. sk-test-debug-secret must be redacted.",
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
                "use_web_search": False,
            },
        )
        assert response.status_code == 200, response.text
        frames = _parse_sse(response.text)
        non_debug = [name for name, _ in frames if name != "debug"]
        debug_frames = [data for name, data in frames if name == "debug"]

        assert debug_frames, "debug capture on should emit additive debug frames"
        assert "sk-test-debug-secret" not in json.dumps(debug_frames, ensure_ascii=False)
        assert "[REDACTED]" in json.dumps(debug_frames, ensure_ascii=False)
        assert non_debug[-1] == "done"
        assert non_debug.index("interrupt") < non_debug.index("final") < non_debug.index("done")
        assert frames[-1][0] == "done"
        debug_kinds = {frame["kind"] for frame in debug_frames}
        assert {
            "user_message",
            "graph_node",
            "llm_attempt",
            "validation",
            "proposal_saved",
            "run_end",
        } <= debug_kinds
        assert debug_frames[-1]["kind"] == "run_end"
        assert debug_frames[-1]["status"] == "ok"
        run_id = debug_frames[0]["run_id"]
        assert all(frame["run_id"] == run_id for frame in debug_frames)

        listed = client.get(f"/api/subject-drafts/{draft_id}/debug")
        assert listed.status_code == 200, listed.text
        list_payload = listed.json()
        assert set(list_payload) == {"runs", "latest_run_id"}
        assert list_payload["latest_run_id"] == run_id
        assert len(list_payload["runs"]) == 1
        run_summary = list_payload["runs"][0]
        for field in (
            "run_id",
            "mode",
            "action",
            "status",
            "started_at",
            "duration_ms",
            "provider_id",
            "model_id",
            "event_count",
            "debug_captured",
        ):
            assert field in run_summary
        assert run_summary["run_id"] == run_id
        assert run_summary["mode"] == "create"
        assert run_summary["action"] in {"message", "send"}
        assert run_summary["status"] == "completed"
        assert run_summary["provider_id"] == "openai"
        assert run_summary["model_id"] == "gpt-4o-mini"
        assert run_summary["debug_captured"] is True
        assert run_summary["event_count"] == debug_frames[-1]["seq"]

        before_state = client.get(f"/api/subject-drafts/{draft_id}").json()
        before_counts = _table_counts(temp_db_paths["workbench_db"])
        detail_response = client.get(
            f"/api/subject-drafts/{draft_id}/debug/runs/{run_id}"
        )
        assert detail_response.status_code == 200, detail_response.text
        detail = detail_response.json()
        assert set(detail) == {"run", "events", "usage", "prompts", "validation"}
        assert detail["run"]["run_id"] == run_id
        events = detail["events"]
        assert [event["seq"] for event in events] == list(range(1, len(events) + 1))
        assert len(events) == run_summary["event_count"]
        assert all(event["payload_captured"] is True for event in events)
        assert events[0]["kind"] == "user_message"
        assert events[-1]["kind"] == "run_end"
        assert events[-1]["status"] == "ok"
        assert "sk-test-debug-secret" not in json.dumps(detail, ensure_ascii=False)
        assert "[REDACTED]" in json.dumps(detail, ensure_ascii=False)
        assert detail["usage"]["totals"]["call_count"] == 1
        assert detail["usage"]["totals"]["input_tokens"] == 120
        assert detail["usage"]["totals"]["output_tokens"] == 24
        assert detail["usage"]["totals"]["cached_input_tokens"] == 30
        assert detail["usage"]["totals"]["total_tokens"] == 144
        assert detail["usage"]["calls"][0]["builder_run_id"] == run_id
        assert detail["usage"]["calls"][0]["builder_record_id"] == draft_id
        assert len(detail["prompts"]) == 1
        prompt = detail["prompts"][0]
        assert prompt["attempt"] == 1
        assert prompt["provider_id"] == "openai"
        assert prompt["model_id"] == "gpt-4o-mini"
        assert prompt["payload_captured"] is True
        assert [message["role"] for message in prompt["messages"]] == ["system", "user"]
        assert "sk-test-debug-secret" not in json.dumps(prompt, ensure_ascii=False)
        assert "[REDACTED]" in json.dumps(prompt, ensure_ascii=False)
        assert detail["validation"]
        assert all(event["kind"] == "validation" for event in detail["validation"])
        assert any(
            event["name"] == "Proposal validation" for event in detail["validation"]
        )

        # Debug reads are read-only and never touch study-session tables.
        after_state = client.get(f"/api/subject-drafts/{draft_id}").json()
        after_counts = _table_counts(temp_db_paths["workbench_db"])
        assert after_state == before_state
        assert after_counts == before_counts
        assert after_counts.get("sessions", 0) == 0
        assert after_counts.get("session_turns", 0) == 0
        assert after_counts.get("session_events", 0) == 0
        assert client.get("/api/sessions").json() == []

        # Other drafts cannot see this run, and unknown resources return 404.
        other = client.post("/api/subject-drafts", json={"title": "Other"}).json()
        other_list = client.get(f"/api/subject-drafts/{other['draft_id']}/debug").json()
        assert other_list == {"runs": [], "latest_run_id": None}
        assert (
            client.get(
                f"/api/subject-drafts/{other['draft_id']}/debug/runs/{run_id}"
            ).status_code
            == 404
        )
        assert client.get("/api/subject-drafts/missing/debug").status_code == 404
        assert (
            client.get(f"/api/subject-drafts/{draft_id}/debug/runs/missing").status_code
            == 404
        )
