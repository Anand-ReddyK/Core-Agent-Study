"""Public HTTP/SSE regressions for Research stops, resume selection, and activation failures."""

from __future__ import annotations

from contextlib import closing
import copy
import json
import logging
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import BaseMessage

from app.db import connect_db
from app.main import create_app

from test_research_gate_and_graph import (
    _FakeResearchChatModel,
    _make_research_transport,
    _parse_sse,
    _sample_pack,
    _seed_provider_and_search,
    _seed_source,
    _seed_subject_with_topic,
)


TARGET = "cn.foundations.switching"


def _unread_pack(target: str, claim_count: int) -> dict[str, Any]:
    pack = _sample_pack(target, source_id="UNREAD-SRC")
    pack["title"] = "Unsupported draft"
    pack["misconceptions"] = []
    template = copy.deepcopy(pack["claims"][0])
    pack["claims"] = [
        {**template, "claim_id": f"C-{index}", "statement": f"Unread claim {index}."}
        for index in range(1, claim_count + 1)
    ]
    return pack


def _research_events(client: TestClient, sid: str, message: str = "Research packet switching.") -> tuple[Any, list[tuple[str, dict[str, Any]]]]:
    response = client.post("/api/chat/stream", json={"session_id": sid, "message": message})
    assert response.status_code == 200, response.text
    return response, _parse_sse(response.text)


def _stage_details(
    events: list[tuple[str, dict[str, Any]]], stage: str, status: str, *, last: bool = False,
) -> dict[str, Any]:
    matches = [
        data["details"] for name, data in events
        if name == "stage" and data.get("stage") == stage
        and data.get("status") == status and "details" in data
    ]
    return matches[-1] if last else matches[0]


def test_research_repair_stops_without_targets(temp_db_paths: dict[str, Path]) -> None:
    model = _FakeResearchChatModel(response_text='{"packs": []}')
    app = create_app()
    app.state.model_factory = lambda *args, **kwargs: model
    app.state.http_transport = _make_research_transport()
    with TestClient(app) as client:
        _seed_subject_with_topic(client)
        _seed_provider_and_search(client)
        sid = client.post("/api/sessions", json={
            "subject_id": "cn", "mode": "research", "targets": [],
            "provider_id": "openai", "model_id": "gpt-4o-mini",
        }).json()["id"]
        response, events = _research_events(client, sid)
        audit = _stage_details(events, "audit_evidence", "done")
        assert audit["stop_reason"] == "no_targets"
        assert "No in-scope Research targets were selected." in response.text
        assert "No Knowledge Packs were saved." in response.text
        assert not model.recorded_messages
        progress = client.get(f"/api/sessions/{sid}/turns").json()["progress"]
        validate = next(task for task in progress["tasks"] if task["id"] == "validate")
        assert validate["status"] == "blocked"
        assert validate["reason"] == "No in-scope Research targets were selected."


def test_research_repair_stops_when_defect_count_does_not_improve(
    temp_db_paths: dict[str, Path],
) -> None:
    repairs: list[dict[str, Any]] = []

    def script(messages: list[BaseMessage]) -> str:
        system = str(messages[0].content)
        if system.startswith("Repair the affected"):
            payload = json.loads(str(messages[-1].content))
            repairs.append(payload)
            return json.dumps({"packs": [_unread_pack(payload["targets"][0]["id"], 1)]})
        return json.dumps({"packs": [_unread_pack(TARGET, 1)]})

    app = create_app()
    app.state.model_factory = lambda *args, **kwargs: _FakeResearchChatModel(script=script)
    app.state.http_transport = _make_research_transport()
    with TestClient(app) as client:
        _seed_subject_with_topic(client, subtopics=[(TARGET, "Packet Switching")])
        _seed_provider_and_search(client)
        sid = client.post("/api/sessions", json={
            "subject_id": "cn", "mode": "research", "targets": [TARGET],
            "provider_id": "openai", "model_id": "gpt-4o-mini",
        }).json()["id"]
        response, events = _research_events(client, sid)
        audit = _stage_details(events, "audit_evidence", "done", last=True)
        assert audit["stop_reason"] == "no_progress"
        assert len(repairs) == 1
        assert "Repair did not reduce the remaining evidence or coverage gaps." in response.text
        assert "No Knowledge Packs were saved." in response.text
        progress = client.get(f"/api/sessions/{sid}/turns").json()["progress"]
        validate = next(task for task in progress["tasks"] if task["id"] == "validate")
        assert validate["status"] == "blocked"
        assert validate["reason"] == "Repair did not reduce the remaining evidence or coverage gaps."


def test_research_repair_stops_at_repair_limit_after_partial_progress(
    temp_db_paths: dict[str, Path],
) -> None:
    claim_counts = iter([3, 2])
    repairs: list[int] = []

    def script(messages: list[BaseMessage]) -> str:
        system = str(messages[0].content)
        if system.startswith("Repair the affected"):
            payload = json.loads(str(messages[-1].content))
            count = next(claim_counts)
            repairs.append(count)
            return json.dumps({"packs": [_unread_pack(payload["targets"][0]["id"], count)]})
        return json.dumps({"packs": [_unread_pack(TARGET, 4)]})

    app = create_app()
    app.state.model_factory = lambda *args, **kwargs: _FakeResearchChatModel(script=script)
    app.state.http_transport = _make_research_transport()
    with TestClient(app) as client:
        _seed_subject_with_topic(client, subtopics=[(TARGET, "Packet Switching")])
        _seed_provider_and_search(client)
        sid = client.post("/api/sessions", json={
            "subject_id": "cn", "mode": "research", "targets": [TARGET],
            "provider_id": "openai", "model_id": "gpt-4o-mini",
        }).json()["id"]
        response, events = _research_events(client, sid)
        audits = [
            data["details"] for name, data in events
            if name == "stage" and data.get("stage") == "audit_evidence" and data.get("status") == "done"
        ]
        assert [len(item["defects"]) for item in audits] == [6, 5, 4]
        assert audits[-1]["stop_reason"] == "repair_limit"
        assert repairs == [3, 2]
        assert "The evidence repair limit was reached." in response.text
        assert "No Knowledge Packs were saved." in response.text
        assert client.get("/api/subjects/cn/knowledge-packs").json()["packed_count"] == 0
        progress = client.get(f"/api/sessions/{sid}/turns").json()["progress"]
        validate = next(task for task in progress["tasks"] if task["id"] == "validate")
        assert validate["status"] == "blocked"
        assert validate["reason"] == "The evidence repair limit was reached."


def test_research_acquisition_stops_on_diminishing_returns(temp_db_paths: dict[str, Path]) -> None:
    base = "https://docs.example.test"
    pages = {
        "/a": "Unrelated alpha material about scheduling.",
        "/b": "Unrelated beta material about file layouts.",
        "/c": "Unrelated gamma material about graph colours.",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.tavily.com":
            return httpx.Response(200, json={"results": [
                {"title": path.lstrip("/"), "url": f"{base}{path}"} for path in pages
            ]})
        return httpx.Response(200, text=pages[request.url.path])

    app = create_app()
    app.state.model_factory = lambda *args, **kwargs: _FakeResearchChatModel(response_text='{"packs": []}')
    app.state.http_transport = httpx.MockTransport(handler)
    with TestClient(app) as client:
        _seed_subject_with_topic(client, subtopics=[(TARGET, "Packet Switching")])
        _seed_provider_and_search(client)
        sid = client.post("/api/sessions", json={
            "subject_id": "cn", "mode": "research", "targets": [TARGET],
            "provider_id": "openai", "model_id": "gpt-4o-mini",
        }).json()["id"]
        response, events = _research_events(client, sid)
        acquisition = _stage_details(events, "gather_sources", "done")
        coverage = acquisition["evidence_coverage"]
        assert coverage["stop_reason"] == "diminishing_returns"
        assert coverage["missing_target_ids"] == [TARGET]
        assert coverage["passages_by_target"][TARGET] == []
        assert acquisition["search_errors"] == []
        progress = client.get(f"/api/sessions/{sid}/turns").json()["progress"]
        read = next(task for task in progress["tasks"] if task["id"] == "read")
        assert read["reason"].startswith("Further reads did not improve topic coverage.")
        assert "No Knowledge Packs were saved." in response.text


def test_research_acquisition_stops_at_read_limit(temp_db_paths: dict[str, Path]) -> None:
    base = "https://docs.example.test"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.tavily.com":
            return httpx.Response(200, json={"results": [
                {"title": f"Discovered {index}", "url": f"{base}/search-{index}"}
                for index in range(1, 6)
            ]})
        return httpx.Response(404, text="missing")

    app = create_app()
    app.state.model_factory = lambda *args, **kwargs: _FakeResearchChatModel(response_text='{"packs": []}')
    app.state.http_transport = httpx.MockTransport(handler)
    with TestClient(app) as client:
        _seed_subject_with_topic(client, subtopics=[(TARGET, "Packet Switching")])
        for index in range(1, 5):
            assert client.post("/api/subjects/cn/sources", json={
                "id": f"REG-{index}", "title": f"Registered {index}",
                "url": f"{base}/registered-{index}",
                "authority_type": "reference", "evidence_quality": "reference",
            }).status_code == 201
        _seed_provider_and_search(client)
        sid = client.post("/api/sessions", json={
            "subject_id": "cn", "mode": "research", "targets": [TARGET],
            "provider_id": "openai", "model_id": "gpt-4o-mini",
        }).json()["id"]
        response, events = _research_events(client, sid)
        acquisition = _stage_details(events, "gather_sources", "done")
        coverage = acquisition["evidence_coverage"]
        assert coverage["stop_reason"] == "read_limit"
        assert coverage["missing_target_ids"] == [TARGET]
        assert len([error for error in acquisition["search_errors"] if error.get("provider") == "fetch"]) == 8
        progress = client.get(f"/api/sessions/{sid}/turns").json()["progress"]
        read = next(task for task in progress["tasks"] if task["id"] == "read")
        assert read["reason"].startswith("Reached the source read limit.")
        assert "No Knowledge Packs were saved." in response.text


def _start_research_activation_conflict(client: TestClient) -> tuple[str, dict[str, Any], dict[str, Any]]:
    target = "cn.foundations.models"
    _seed_subject_with_topic(client)
    _seed_source(client, source_id="LOCAL-EDIT")
    pack_path = f"/api/subjects/cn/knowledge-packs/{target}"
    baseline = client.put(pack_path, json=_sample_pack(target, source_id="LOCAL-EDIT", title="Manual edit"))
    assert baseline.status_code == 200, baseline.text
    _seed_provider_and_search(client)
    sid = client.post("/api/sessions", json={
        "subject_id": "cn", "mode": "research", "targets": [target],
        "provider_id": "openai", "model_id": "gpt-4o-mini",
    }).json()["id"]
    response, events = _research_events(client, sid, "Research model layers.")
    event = next(data for name, data in events if name == "interrupt")
    assert event["payload"]["kind"] == "research_activation_conflict"
    assert response.status_code == 200
    return sid, event["payload"], event["interaction"]


@pytest.mark.parametrize("selection", [{"model_id": "gpt-4o"}, {"provider_id": "other"}])
def test_research_activation_resume_rejects_changed_provider_or_model(
    temp_db_paths: dict[str, Path], selection: dict[str, str],
) -> None:
    target = "cn.foundations.models"
    pack = _sample_pack(target, source_id="LOCAL-EDIT")
    app = create_app()
    app.state.model_factory = lambda *args, **kwargs: _FakeResearchChatModel(response_text=json.dumps({"packs": [pack]}))
    app.state.http_transport = _make_research_transport()
    with TestClient(app) as client:
        sid, conflict, proposal = _start_research_activation_conflict(client)
        turns_path = f"/api/sessions/{sid}/turns"
        pack_path = f"/api/subjects/cn/knowledge-packs/{target}"
        before = client.get(turns_path).json()
        decision = {
            "session_id": sid, "value": "replace",
            "expected_progress": conflict["expected_progress"],
            "interaction": {key: proposal[key] for key in ("id", "version", "revision")},
            **selection,
        }
        rejected = client.post("/api/chat/resume", json=decision)
        assert rejected.status_code == 409, rejected.text
        assert rejected.json()["error"]["code"] == "INTERACTION_SELECTION_CHANGED"
        assert rejected.json()["error"]["message"] == "Resume with the original Research model."
        assert client.get(turns_path).json() == before
        assert client.get(pack_path).json()["pack"]["title"] == "Manual edit"


def test_research_activation_logs_unexpected_invariant_failure_without_leaking_it(
    temp_db_paths: dict[str, Path], caplog: pytest.LogCaptureFixture,
) -> None:
    target = "cn.foundations.models"
    draft = _sample_pack(target, source_id="CNP3")
    app = create_app()
    app.state.model_factory = lambda *args, **kwargs: _FakeResearchChatModel(response_text=json.dumps({"packs": [draft]}))
    app.state.http_transport = _make_research_transport()
    with TestClient(app) as client:
        _seed_subject_with_topic(client)
        _seed_source(client)
        pack_path = f"/api/subjects/cn/knowledge-packs/{target}"
        assert client.put(pack_path, json=_sample_pack(target, title="Protected")).status_code == 200
        _seed_provider_and_search(client)
        sid = client.post("/api/sessions", json={
            "subject_id": "cn", "mode": "research", "targets": [target],
            "provider_id": "openai", "model_id": "gpt-4o-mini",
        }).json()["id"]
        started = client.post("/api/chat/stream", json={"session_id": sid, "message": "Research models."})
        assert started.status_code == 200, started.text
        intr = next(data["payload"] for name, data in _parse_sse(started.text) if name == "interrupt")
        assert intr["kind"] == "research_activation_conflict"
        with closing(connect_db(temp_db_paths["workbench_db"])) as con, con:
            con.execute(
                """UPDATE research_batch_progress SET milestones_json = json_set(
                       milestones_json, '$[1].status', 'skipped', '$[1].reason', 'Source reading was skipped.',
                       '$[3].status', 'blocked', '$[3].reason', 'Required reading was skipped.'
                   ) WHERE run_id = ?""",
                (intr["expected_progress"]["run_id"],),
            )
        caplog.clear()
        with caplog.at_level(logging.ERROR, logger="app.runtime.research_graph"):
            blocked = client.post("/api/chat/resume", json={
                "session_id": sid, "expected_progress": intr["expected_progress"], "value": "replace",
            })
        assert blocked.status_code == 200, blocked.text
        assert "The batch could not be saved as a whole." in blocked.text
        assert "No Knowledge Packs were saved." in blocked.text
        assert "Research milestone" not in blocked.text
        logs = [record for record in caplog.records if record.name == "app.runtime.research_graph"]
        assert any(
            record.exc_info
            and isinstance(record.exc_info[1], ValueError)
            and "Research milestone" in str(record.exc_info[1])
            for record in logs
        ), [(record.message, record.exc_info) for record in logs]
        assert client.get(pack_path).json()["pack"]["title"] == "Protected"
