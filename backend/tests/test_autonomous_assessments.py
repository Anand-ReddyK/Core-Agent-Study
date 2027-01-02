"""Formal answers, practice, and adjudication through public HTTP/SSE."""

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.main import create_app
from spec5_support import seed_active_pack, seed_provider, seed_subject_curriculum
from study_support import FakeStudyModel, parse_sse


class AssessmentModel(FakeStudyModel):
    def _build_reply(self, messages):
        if "Adjudicate a recorded assessment" in messages[0].content:
            assert "Writers create versions." in messages[-1].content
            return AIMessage(content='{"score": 4, "rationale": "The original answer explains versioning."}')
        last = messages[-1]
        if isinstance(last, HumanMessage) and "## Assistant Turn to Verify" in last.content:
            return AIMessage(content='{"status":"verified","note":"Checked."}')
        score = {"id": "score", "name": "record_formal_assessment", "args": {
            "subtopic_id": "db.mvcc", "score": 2, "rationale": "Partial explanation.", "context": "interview",
        }}
        if isinstance(last, ToolMessage):
            if last.name != "ask_study_question":
                return AIMessage(content="Feedback.")
            return AIMessage(content="", tool_calls=[score, {**score, "id": "duplicate"}])
        if not isinstance(last, HumanMessage):
            return AIMessage(content="Feedback.")
        if last.content == "Score without a task.":
            return AIMessage(content="", tool_calls=[score])
        return AIMessage(content="", tool_calls=[{
            "id": "question", "name": "ask_study_question", "args": {
                "question_type": "formal_assessment" if last.content == "Scored task." else "understanding_check",
                "prompt": "Explain what a writer does under MVCC.",
                "allowed_answers": ["text", "hint"],
                "hint": "Think about versions.",
            },
        }])


def _client():
    app = create_app()
    app.state.model_factory = lambda *args, **kwargs: AssessmentModel()
    return TestClient(app)


def _open(client, db_path, mode):
    seed_provider(client)
    seed_subject_curriculum(client)
    seed_active_pack(db_path)
    opened = client.post("/api/sessions", json={
        "subject_id": "db", "mode": mode, "targets": ["db.mvcc"],
        "provider_id": "openai", "model_id": "gpt-4o-mini",
    })
    assert opened.status_code == 201, opened.text
    return opened.json()["id"]


def _answer(client, session_id, question, value):
    return client.post("/api/chat/resume", json={
        "session_id": session_id,
        "interaction": {key: question[key] for key in ("id", "revision", "version")},
        "value": value,
    })


def _metrics(client):
    tree = client.get("/api/subjects/db/curriculum").json()
    topic = next(sub for root in tree["topics"] for sub in root["subtopics"] if sub["id"] == "db.mvcc")
    return topic["mastery"], topic["confidence"], topic["assessments"]


@pytest.mark.parametrize("mode", ["learn", "revise", "interview"])
def test_formal_answer_records_once_and_challenge_recomputes(temp_db_paths, mode):
    with _client() as client:
        session_id = _open(client, temp_db_paths["workbench_db"], mode)
        timeline = f"/api/sessions/{session_id}/timeline"
        evidence = "/api/subjects/db/evidence"

        def start(message):
            response = client.post("/api/chat/stream", json={"session_id": session_id, "message": message})
            assert response.status_code == 200, response.text
            return dict(parse_sse(response.text))

        start("Score without a task.")
        practice_frames = start("Practice.")
        assert "interaction" in practice_frames, practice_frames
        assert "progress" not in practice_frames
        practice = practice_frames["interaction"]
        assert _answer(client, session_id, practice, {"kind": "text", "value": "Versioning."}).status_code == 200
        assert client.get(evidence).json() == []
        assert client.get(timeline).json()["events"] == []
        assert _metrics(client) == (0, 0, 0)

        scored_frames = start("Scored task.")
        task = scored_frames["interaction"]
        if mode == "interview":
            assert [item["status"] for item in scored_frames["progress"]["tasks"]] == [
                "in_progress", "not_started",
            ]
        assert task["run_id"] and task["assessment_subtopic_id"] == "db.mvcc"
        assert client.post("/api/chat/stream", json={
            "session_id": session_id, "message": "Tell me the answer first.",
        }).status_code == 409
        assisted = _answer(client, session_id, task, {"kind": "hint"})
        task = dict(parse_sse(assisted.text))["interaction"]
        response = _answer(client, session_id, task, {"kind": "text", "value": "Writers create versions."})
        assert response.status_code == 200, response.text
        frames = parse_sse(response.text)
        if mode == "interview":
            progress = [data for name, data in frames if name == "progress"]
            assert [snapshot["revision"] for snapshot in progress] == [2, 3]
            assert [item["status"] for item in progress[-1]["tasks"]] == ["completed", "completed"]
        assert not any(name == "interrupt" for name, _ in frames)
        receipts = []
        for name, data in frames:
            if name == "tool:end" and data["name"] == "record_formal_assessment":
                output = data["output"]
                output = json.loads(output) if isinstance(output, str) else output
                if "assessment" in output:
                    receipts.append(output["assessment"])
        assert receipts and len({event["id"] for event in receipts}) == 1, frames
        receipt_index = next(i for i, (name, data) in enumerate(frames)
                             if name == "tool:end" and data["name"] == "record_formal_assessment" and data["status"] == "ok")
        assert receipt_index < next(i for i, (name, _) in enumerate(frames) if name == "final")
        event, = client.get(timeline).json()["events"]
        original, = client.get(evidence).json()
        assert event["recorded_score"] == original["score"] == 2
        assert original["hints"] == 1 and original["independence"] == "hinted"
        assert _metrics(client) == (2, 0, 1)
        assert _answer(client, session_id, task, {"kind": "text", "value": "Writers create versions."}).status_code == 409

        challenge_url = f"{timeline}/{event['id']}/challenge"
        challenge_input = {"reason": "I explained that writers create versions.", "expected_revision": 1}
        challenge = client.post(challenge_url, json=challenge_input)
        assert challenge.status_code == 200, challenge.text
        adjudicated, = client.get(timeline).json()["events"]
        assert adjudicated["payload"]["original"]["score"] == 2
        assert adjudicated["recorded_score"] == 4
        assert adjudicated["mastery"] == 4
        assert adjudicated["payload"]["progress"]["assessments"] == 1
        assert client.post(challenge_url, json=challenge_input).json() == adjudicated
        stale = client.post(challenge_url, json={**challenge_input, "reason": "Different request at old revision."})
        assert stale.status_code == 409 and stale.json()["error"]["code"] == "STALE_ASSESSMENT"
        assert len(adjudicated["payload"]["challenges"]) == 1
        current, = client.get(evidence).json()
        assert current["evidence_id"] == original["evidence_id"] and current["score"] == 4
        assert _metrics(client) == (4, 0, 1)


@pytest.mark.parametrize(("mode", "boundary"), [
    (mode, boundary)
    for mode in ("learn", "revise", "interview")
    for boundary in ("before_commit", "after_commit")
] + [("learn", "after_budget_outcome")])
def test_assessment_checkpoint_recovery_is_atomic(temp_db_paths, mode, boundary):
    with _client() as client:
        session_id = _open(client, temp_db_paths["workbench_db"], mode)
        started = client.post("/api/chat/stream", json={"session_id": session_id, "message": "Scored task."})
        question = dict(parse_sse(started.text))["interaction"]

    worker = subprocess.run(
        [sys.executable, __file__, session_id, json.dumps(question), boundary],
        env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])},
        capture_output=True, text=True, timeout=30,
    )
    assert worker.returncode == 84, worker.stderr
    with _client() as client:
        timeline = f"/api/sessions/{session_id}/timeline"
        evidence = "/api/subjects/db/evidence"
        before = client.get(timeline).json()["events"]
        commit_before_exit = boundary != "before_commit"
        assert len(before) == len(client.get(evidence).json()) == int(commit_before_exit)
        state = client.get(f"/api/sessions/{session_id}/turns").json()
        assert state["assessment_receipts"] == before
        assert state["run_recovery"]["detail"] == (
            "assessment_receipt_available" if commit_before_exit else "assessment_commit_not_found"
        )
        response = client.post("/api/chat/stream", json={
            "session_id": session_id, "message": "Resume", "resume_checkpoint": True,
        })
        assert response.status_code == 200, response.text
        frames = parse_sse(response.text)
        assert not any(name == "interrupt" for name, _ in frames)
        assert any(name == "tool:end" and data["name"] == "record_formal_assessment" and data["status"] == "ok"
                   for name, data in frames)
        if mode == "learn":
            done = dict(frames)["done"]
            assert done["run_envelope"]["remaining_allowances"]["tool_calls"] == 12
        event, = client.get(timeline).json()["events"]
        assert event["payload"]["progress"]["assessments"] == 1
        assert event["recorded_score"] == event["mastery"] == 2
        assert event["payload"]["progress"]["confidence"] == 0.0774
        assert len(client.get(evidence).json()) == 1
        if commit_before_exit:
            assert [event] == before
        if mode == "learn" and commit_before_exit:
            adjudication = client.post(f"{timeline}/{event['id']}/challenge", json={
                "expected_revision": 1, "reason": "The answer explains versioning.",
            })
            assert adjudication.status_code == 200, adjudication.text
            assert _metrics(client) == (4, 0.1548, 1)


def _crash_at_commit(session_id, question, boundary):
    original_connect = sqlite3.connect

    def connect(path, *args, **kwargs):
        if str(path) == os.environ["WORKBENCH_DB_PATH"]:
            base = kwargs.get("factory", sqlite3.Connection)

            class CrashAtAssessmentCommit(base):
                wrote_receipt = False

                def execute(self, sql, parameters=()):
                    row = super().execute(sql, parameters)
                    if boundary != "after_budget_outcome" and sql.lstrip().startswith("INSERT INTO session_events"):
                        self.wrote_receipt = True
                    if boundary == "after_budget_outcome" and sql.lstrip().startswith("UPDATE sessions"):
                        for value in parameters:
                            if isinstance(value, str) and '"assessment_dispatch_receipt"' in value:
                                progress = json.loads(value)["run_envelope"]["progress"]
                                if not progress["pending_tool_calls"]:
                                    self.wrote_receipt = True
                    return row

                def commit(self):
                    if self.wrote_receipt and boundary == "before_commit":
                        os._exit(84)
                    super().commit()
                    if self.wrote_receipt:
                        os._exit(84)

            kwargs["factory"] = CrashAtAssessmentCommit
        return original_connect(path, *args, **kwargs)

    with patch.object(sqlite3, "connect", connect), _client() as client:
        response = _answer(client, session_id, question, {"kind": "text", "value": "Writers create versions."})
        raise AssertionError(response.text)


if __name__ == "__main__":
    _crash_at_commit(sys.argv[1], json.loads(sys.argv[2]), sys.argv[3])
