"""Builder decision and continuation at the public HTTP/SSE boundary."""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
import subprocess
import sys
from threading import Event
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from test_subject_edits import (
    SequenceBuilderModel,
    _app_with_model,
    _parse_sse,
    _proposal_response,
    _seed_provider,
    _seed_subject_with_curriculum,
)


@pytest.fixture(params=["create", "edit"])
def builder(request, temp_db_paths):
    mode = request.param
    model = SequenceBuilderModel(responses=[
        _proposal_response("cadence", {
            "frequency": "weekly", "target_session_minutes": 42, "days_between_nudges": 7,
        }),
        json.dumps({"message": "Review the resulting draft.", "proposal": None}),
    ])
    with TestClient(_app_with_model(model)) as client:
        _seed_provider(client)
        if mode == "edit":
            _seed_subject_with_curriculum(client)
            root = "/api/subject-edits"
            draft = client.post(root, json={"subject_id": "algo"}).json()
        else:
            root = "/api/subject-drafts"
            draft = client.post(root, json={"title": "Algorithms", "use_web_search": False}).json()
        url = f"{root}/{draft['draft_id']}"
        turn = client.post(f"{url}/messages", json={
            "message": "Set a weekly study cadence.", "use_web_search": False,
        })
        state = next(frame for name, frame in _parse_sse(turn.text) if name == "final")
        proposal = state["pending_proposals"][0]
        yield client, model, url, state, proposal


def test_accept_continues_without_a_message(builder):
    client, model, url, state, proposal = builder
    endpoint = f"{url}/proposals/{proposal['id']}/decision"
    choice = {"decision": "accept", "revision": state["revision"], "proposal_revision": proposal["proposal_revision"]}
    decision = client.post(endpoint, json=choice)
    assert decision.status_code == 200, decision.text
    receipt = decision.json()["continuation"]
    assert receipt["proposal_id"] == proposal["id"]
    assert decision.json()["subject"]["cadence"]["target_session_minutes"] == 42
    assert len(model.recorded_messages) == 1
    publish = client.post(f"{url}/{'create' if state['mode'] == 'create' else 'apply'}")
    assert publish.status_code == 409
    assert publish.json()["error"]["code"] == "CONTINUATION_PENDING"

    continued = client.post(f"{url}/continuations/{proposal['id']}")
    events = _parse_sse(continued.text)
    assert [name for name, _ in events][-2:] == ["final", "done"], events
    final = events[-2][1]
    assert final["continuation"] is None
    assert final["assistant_message"] == "Review the resulting draft."
    assert [item["role"] for item in final["messages"]] == ["user", "assistant", "assistant"]
    payload = json.loads(model.recorded_messages[-1][1].content)
    assert payload["objective"] == "Set a weekly study cadence."
    assert payload["proposal_decision"]["decision"] == "accept"
    assert "remaining_tasks" in payload

    assert client.post(endpoint, json=choice).status_code == 200
    assert client.post(f"{url}/continuations/{proposal['id']}").status_code == 204
    assert len(model.recorded_messages) == 2
    assert client.get(url).json()["revision"] == state["revision"] + 1


@pytest.mark.parametrize("decision", ["request_changes", "decline"])
def test_feedback_revises_without_applying_or_repeating_the_declined_value(builder, decision):
    client, model, url, state, proposal = builder
    edited = {**proposal["value"], "target_session_minutes": 25}
    model.responses = [
        _proposal_response("cadence", proposal["value"]),
        _proposal_response("cadence", edited),
    ]
    result = client.post(f"{url}/proposals/{proposal['id']}/decision", json={
        "decision": decision, "revision": state["revision"],
        "proposal_revision": proposal["proposal_revision"], "feedback": "Use short sessions, 25 minutes only.",
    })
    assert result.status_code == 200, result.text
    assert result.json()["draft"] == state["draft"]
    resolved = result.json()["proposals"][0]
    assert resolved["status"] == ("declined" if decision == "decline" else "changes_requested")
    assert resolved["accepted_value"] is None

    response = client.post(f"{url}/continuations/{proposal['id']}")
    events = _parse_sse(response.text)
    assert [name for name, _ in events][-3:] == ["interrupt", "final", "done"], events
    final = events[-2][1]
    assert final["draft"] == state["draft"]
    assert len(final["pending_proposals"]) == 1
    assert final["pending_proposals"][0]["id"] != proposal["id"]
    assert final["pending_proposals"][0]["value"]["target_session_minutes"] == 25
    payload = json.loads(model.recorded_messages[1][1].content)
    assert payload["proposal_decision"]["feedback"] == "Use short sessions, 25 minutes only."
    assert payload["proposal_decision"]["decision"] == decision
    assert any("PROPOSAL_DECISION_REPEATED" in message.content for message in model.recorded_messages[2])


def test_edited_proposal_requires_the_displayed_revision_and_applies_the_reviewed_value(builder):
    client, model, url, state, proposal = builder
    edited = {**proposal["value"], "target_session_minutes": 55}
    endpoint = f"{url}/proposals/{proposal['id']}"
    result = client.post(f"{endpoint}/edit", json={"revision": state["revision"], "value": edited})
    assert result.status_code == 200, result.text
    displayed = result.json()["pending_proposals"][0]
    choice = {
        "decision": "accept", "revision": state["revision"],
        "proposal_revision": proposal["proposal_revision"],
        "feedback": "Next, focus the Mission on graph analysis.",
    }
    stale = client.post(f"{endpoint}/decision", json=choice)
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "PROPOSAL_REVISION_CONFLICT"
    assert client.get(url).json()["draft"] == state["draft"]
    choice["proposal_revision"] = displayed["proposal_revision"]
    committed = client.post(f"{endpoint}/decision", json=choice)
    assert committed.status_code == 200, committed.text
    assert committed.json()["subject"]["cadence"]["target_session_minutes"] == 55
    assert committed.json()["subject"]["goal"] == state["subject"]["goal"]

    response = client.post(f"{url}/continuations/{proposal['id']}")
    assert _parse_sse(response.text)[-1][0] == "done"
    payload = json.loads(model.recorded_messages[-1][1].content)
    assert payload["proposal_decision"]["feedback"] == "Next, focus the Mission on graph analysis."
    assert payload["draft"]["subject"]["cadence"]["target_session_minutes"] == 55
    if state["mode"] == "edit":
        assert client.get("/api/subjects/algo").json()["cadence"]["target_session_minutes"] == 30
    else:
        assert client.get("/api/subjects").json() == []


def _crash_after_decision_commit(endpoint, choice):
    connect = sqlite3.connect

    class CrashAfterReceipt(sqlite3.Connection):
        wrote_receipt = False

        def execute(self, sql, parameters=()):
            result = super().execute(sql, parameters)
            if "INSERT INTO subject_builder_continuations" in sql:
                self.wrote_receipt = True
            return result

        def __exit__(self, *error):
            result = super().__exit__(*error)
            if self.wrote_receipt and error[0] is None:
                os._exit(81)
            return result

    def inject_crash(path, *args, **kwargs):
        if str(path) == os.environ["WORKBENCH_DB_PATH"]:
            kwargs["factory"] = CrashAfterReceipt
        return connect(path, *args, **kwargs)

    with patch.object(sqlite3, "connect", inject_crash), TestClient(_app_with_model(SequenceBuilderModel())) as client:
        client.post(endpoint, json=choice)
    raise AssertionError("The HTTP decision did not commit a receipt")


def test_resume_after_process_death_between_decision_commit_and_response(builder):
    _, model, url, state, proposal = builder
    endpoint = f"{url}/proposals/{proposal['id']}/decision"
    choice = {"decision": "accept", "revision": state["revision"], "proposal_revision": proposal["proposal_revision"]}
    tests = Path(__file__).resolve().parent
    worker = subprocess.run(
        [sys.executable, __file__, endpoint, json.dumps(choice)],
        env={**os.environ, "PYTHONPATH": os.pathsep.join(map(str, (tests.parent, tests)))},
        capture_output=True, text=True, timeout=30,
    )
    assert worker.returncode == 81, worker.stderr

    with TestClient(_app_with_model(model)) as restarted:
        snapshot = restarted.get(url).json()
        assert snapshot["subject"]["cadence"]["target_session_minutes"] == 42
        assert snapshot["continuation"] == {"proposal_id": proposal["id"]}
        assert snapshot["revision"] == state["revision"] + 1
        assert len(snapshot["messages"]) == 2
        assert restarted.post(endpoint, json={**choice, "feedback": "different"}).status_code == 409
        assert restarted.post(endpoint, json=choice).json()["continuation"] == snapshot["continuation"]
        resumed = restarted.post(f"{url}/continuations/{proposal['id']}")
        events = _parse_sse(resumed.text)
        assert [name for name, _ in events][-2:] == ["final", "done"], events
        assert events[-2][1]["continuation"] is None
        assert restarted.post(f"{url}/continuations/{proposal['id']}").status_code == 204
        assert len(model.recorded_messages) == 2
        assert len(restarted.get(url).json()["messages"]) == 3


def test_concurrent_duplicates_claim_only_one_continuation(builder):
    client, model, url, state, proposal = builder
    endpoint = f"{url}/proposals/{proposal['id']}/decision"
    choice = {"decision": "accept", "revision": state["revision"], "proposal_revision": proposal["proposal_revision"]}
    resume = f"{url}/continuations/{proposal['id']}"
    started = Event()
    release = Event()
    generate = SequenceBuilderModel._generate

    def wait_for_duplicate(*args, **kwargs):
        started.set()
        assert release.wait(10)
        return generate(*args, **kwargs)

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: client.post(endpoint, json=choice), range(2)))
        assert [result.status_code for result in results] == [200, 200]
        assert {result.json()["revision"] for result in results} == {state["revision"] + 1}
        with patch.object(SequenceBuilderModel, "_generate", wait_for_duplicate):
            primary = executor.submit(client.post, resume)
            try:
                assert started.wait(10)
                duplicate = _parse_sse(client.post(resume).text)
                assert any(
                    name == "error" and data["code"] == "CONTINUATION_ACTIVE"
                    for name, data in duplicate
                ), duplicate
            finally:
                release.set()
            assert _parse_sse(primary.result(timeout=10).text)[-2][0] == "final"
    assert len(model.recorded_messages) == 2
    assert client.get(url).json()["continuation"] is None


if __name__ == "__main__":
    _crash_after_decision_commit(sys.argv[1], json.loads(sys.argv[2]))
