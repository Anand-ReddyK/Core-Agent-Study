"""Exercise anchor commits and Learn checkpoint recovery across process death."""

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
import pytest

from app.db import MIGRATIONS, connect_db
from app.main import create_app
from spec5_support import seed_active_pack, seed_legacy_assessment_session, seed_provider, seed_subject_curriculum
from study_support import FakeStudyModel, parse_sse


ANCHORS = "/api/subjects/db/teaching-anchors"
ANCHOR_CALL = {
    "id": "example-from-provider",
    "name": "save_teaching_anchor",
    "args": {"subtopic_id": "db.mvcc", "title": "Ledger Editions"},
}


def _client(*calls: dict[str, Any]) -> TestClient:
    app = create_app()
    model = FakeStudyModel(scripted_tool_calls=list(calls))
    app.state.model_factory = lambda *args, **kwargs: model
    return TestClient(app)


def _session(client: TestClient, db_path: Path) -> str:
    seed_provider(client)
    seed_subject_curriculum(client)
    seed_active_pack(db_path)
    response = client.post(
        "/api/sessions",
        json={
            "subject_id": "db",
            "mode": "learn",
            "targets": ["db.mvcc"],
            "provider_id": "openai",
            "model_id": "gpt-4o-mini",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _send(client: TestClient, session_id: str, **body: Any) -> list[tuple[str, dict]]:
    response = client.post("/api/chat/stream", json={"session_id": session_id, **body})
    assert response.status_code == 200, response.text
    return parse_sse(response.text)


def _crash_worker(session_id: str, boundary: str, request: dict) -> None:
    real_connect = sqlite3.connect

    class CrashAtDomainCommit(sqlite3.Connection):
        wrote_anchor = False

        def execute(self, sql, parameters=()):
            result = super().execute(sql, parameters)
            if sql.lstrip().startswith(("INSERT INTO teaching_anchors", "UPDATE teaching_anchors")):
                self.wrote_anchor = True
            return result

        def commit(self):
            if self.wrote_anchor and boundary == "before":
                os._exit(80)
            super().commit()
            if self.wrote_anchor:
                os._exit(81)

        def __exit__(self, *error):
            if self.wrote_anchor and error[0] is None and boundary == "before":
                os._exit(80)
            result = super().__exit__(*error)
            if self.wrote_anchor and error[0] is None:
                os._exit(81)
            return result

    def connect(path, *args, **kwargs):
        if str(path) == os.environ["WORKBENCH_DB_PATH"]:
            kwargs["factory"] = CrashAtDomainCommit
        return real_connect(path, *args, **kwargs)

    with patch.object(sqlite3, "connect", connect), _client(ANCHOR_CALL) as client:
        if "value" in request:
            client.post("/api/chat/resume", json={"session_id": session_id, **request})
        else:
            _send(client, session_id, **request)
    raise AssertionError("No anchor commit reached")


def _crash(session_id: str, boundary: str, **request: Any) -> None:
    worker = subprocess.run(
        [sys.executable, __file__, session_id, boundary, json.dumps(request)],
        env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert worker.returncode == {"before": 80, "after": 81}[boundary], worker.stderr


def _anchor_results(events: list[tuple[str, dict]]) -> list[dict]:
    return [
        json.loads(frame["output"])
        for name, frame in events
        if name == "tool:end" and frame["name"] == "save_teaching_anchor"
    ]


@pytest.mark.parametrize("boundary", ["before", "after"])
def test_learn_recovers_anchor_across_process_death(temp_db_paths, boundary):
    with _client() as client:
        session_id = _session(client, temp_db_paths["workbench_db"])

    _crash(session_id, boundary, message="Save the ledger analogy.")

    with _client() as client:
        anchors = client.get(ANCHORS).json()
        assert len(anchors) == (1 if boundary == "after" else 0)
        state = client.get(f"/api/sessions/{session_id}/turns").json()
        assert state["run_recovery"]["detail"] == (
            "anchor_receipt_available" if boundary == "after" else "anchor_commit_not_found"
        )
        assert len(state["turns"]) == 1
        events = _send(client, session_id, message="Resume", resume_checkpoint=True)
        result, = _anchor_results(events)
        anchor, = client.get(ANCHORS).json()
        assert result["entity_id"] == anchor["id"]
        assert anchor["title"] == result["current_state"]["title"] == "Ledger Editions"
        if boundary == "after":
            assert anchor == anchors[0]
        done, = [frame for name, frame in events if name == "done"]
        assert done["run_envelope"]["status"] == "completed"
        assert done["run_envelope"]["remaining_allowances"]["tool_calls"] == 14


@pytest.mark.parametrize("boundary", ["stale_before_approval", "crash_after_commit"])
def test_approved_anchor_edit_preserves_newer_manual_edit(temp_db_paths, boundary):
    with _client() as client:
        session_id = _session(client, temp_db_paths["workbench_db"])
        response = client.post(ANCHORS, json={"subtopic_id": "db.mvcc", "title": "Original"})
        assert response.status_code == 201, response.text
        anchor_id = response.json()["id"]
        revision = response.json()["revision"]
        anchor_url = f"{ANCHORS}/{anchor_id}"

    call = {
        **ANCHOR_CALL,
        "args": {
            **ANCHOR_CALL["args"],
            "anchor_id": anchor_id,
            "expected_revision": revision,
        },
    }
    with _client(call) as client:
        events = _send(client, session_id, message="Propose a new title for the ledger anchor.")
        interrupt, = [frame for name, frame in events if name == "interrupt"]
        assert interrupt["payload"]["type"] == "teaching_anchor_confirmation"
        assert _anchor_results(events) == []
        assert client.get(ANCHORS).json()[0]["title"] == "Original"

    if boundary == "crash_after_commit":
        _crash(session_id, "after", value="approve")

    with _client() as client:
        before, = client.get(ANCHORS).json()
        assert before["title"] == ("Original" if boundary == "stale_before_approval" else "Ledger Editions")
        edited = client.patch(anchor_url, json={"title": "Learner's ledger"})
        assert edited.status_code == 200, edited.text
        assert edited.json()["revision"] == before["revision"] + 1
        if boundary == "stale_before_approval":
            resumed = client.post("/api/chat/resume", json={"session_id": session_id, "value": "approve"})
            assert resumed.status_code == 200, resumed.text
            result, = _anchor_results(parse_sse(resumed.text))
            assert result["code"] == "STALE_ANCHOR_REVISION"
        else:
            result, = _anchor_results(_send(client, session_id, message="Resume", resume_checkpoint=True))
            assert result["entity_id"] == anchor_id
            assert result["current_state"]["title"] == "Ledger Editions"
            assert result["current_state"]["revision"] == before["revision"]
        assert client.get(ANCHORS).json() == [edited.json()]


def test_repeated_anchor_request_returns_receipt_and_changed_payload_conflicts(temp_db_paths):
    class RepeatAnchorModel(FakeStudyModel):
        def _build_reply(self, messages):
            self.recorded_messages.append(messages)
            if len(self.recorded_messages) <= 3:
                args = ANCHOR_CALL["args"]
                if len(self.recorded_messages) == 3:
                    args = {**args, "title": "Different request"}
                return AIMessage(content="", tool_calls=[{**ANCHOR_CALL, "args": args}])
            return AIMessage(content="Done.")

    app = create_app()
    model = RepeatAnchorModel()
    app.state.model_factory = lambda *args, **kwargs: model
    with TestClient(app) as client:
        session_id = _session(client, temp_db_paths["workbench_db"])
        events = _send(client, session_id, message="Save the ledger analogy.")
        first, replay, conflict = _anchor_results(events)
        assert replay == first
        assert conflict["code"] == "OPERATION_CONFLICT"
        anchor, = client.get(ANCHORS).json()
        assert anchor["id"] == first["entity_id"]
        assert anchor["title"] == "Ledger Editions"


def test_assessment_wait_does_not_replay_preceding_anchor_in_the_same_batch(temp_db_paths):
    assessment_call = {
        "id": "confirm-ledger-evidence",
        "name": "record_assessment",
        "args": {"subtopic_id": "db.mvcc", "score": 3},
    }
    with _client(ANCHOR_CALL, assessment_call) as client:
        session_id = _session(client, temp_db_paths["workbench_db"])
        seed_legacy_assessment_session(temp_db_paths["workbench_db"], session_id)
        events = _send(client, session_id, message="Save the analogy and check my understanding.")
        anchor, = client.get(ANCHORS).json()
        assert _anchor_results(events)[0]["entity_id"] == anchor["id"]
        assert next(frame for name, frame in events if name == "interrupt")["payload"]["type"] == (
            "assessment_confirmation"
        )

    with _client() as client:
        resumed = client.post(
            "/api/chat/resume",
            json={"session_id": session_id, "value": {"action": "confirm", "score": 3}},
        )
        assert resumed.status_code == 200, resumed.text
        events = parse_sse(resumed.text)
        assert _anchor_results(events) == []
        assert client.get(ANCHORS).json() == [anchor]
        done, = [frame for name, frame in events if name == "done"]
        assert done["run_envelope"]["status"] == "completed"


def test_pre_receipt_anchor_loads_and_can_be_edited_after_upgrade(temp_db_paths):
    db_path = temp_db_paths["workbench_db"]
    now = "2026-12-21T00:00:00Z"
    with closing(connect_db(db_path)) as con, con:
        for version, name, sql in MIGRATIONS[:11]:
            con.executescript(sql)
            con.execute("INSERT INTO schema_migrations VALUES (?, ?, ?)", (version, name, now))
        con.execute(
            "INSERT INTO subjects (id, title, created_at, updated_at) VALUES ('db', 'Databases', ?, ?)",
            (now, now),
        )
        con.execute(
            "INSERT INTO topics (id, subject_id, title, created_at, updated_at) VALUES ('intro', 'db', 'Intro', ?, ?)",
            (now, now),
        )
        con.execute(
            """
            INSERT INTO subtopics (id, subject_id, topic_id, title, created_at, updated_at)
            VALUES ('db.mvcc', 'db', 'intro', 'MVCC', ?, ?)
            """,
            (now, now),
        )
        con.execute(
            """
            INSERT INTO teaching_anchors (id, subject_id, subtopic_id, title, created_at, updated_at)
            VALUES ('anc-legacy', 'db', 'db.mvcc', 'Saved on v11', ?, ?)
            """,
            (now, now),
        )

    with _client() as client:
        anchor, = client.get(ANCHORS).json()
        assert (anchor["id"], anchor["title"], anchor["revision"]) == ("anc-legacy", "Saved on v11", 1)
        edited = client.patch(f"{ANCHORS}/anc-legacy", json={"title": "Edited", "expected_revision": 1})
        assert edited.status_code == 200, edited.text
        stale = client.patch(f"{ANCHORS}/anc-legacy", json={"title": "Stale", "expected_revision": 1})
        assert stale.status_code == 409, stale.text

    with _client() as client:
        assert client.get(ANCHORS).json() == [edited.json()]


if __name__ == "__main__":
    _crash_worker(sys.argv[1], sys.argv[2], json.loads(sys.argv[3]))
