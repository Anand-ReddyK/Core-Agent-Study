"""Learn tool batches persist each write before an unrelated approval can pause."""

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest

from app.db import connect_db
from app.main import create_app
from spec5_support import seed_active_pack, seed_legacy_assessment_session, seed_provider, seed_subject_curriculum
from study_support import FakeStudyModel, parse_sse


FLASHCARD = {
    "id": "make-ledger-card",
    "name": "create_flashcard",
    "args": {"subtopic_id": "db.mvcc", "front": "What is MVCC?", "back": "Versioned reads."},
}
ASSESSMENT = {
    "id": "confirm-ledger-assessment",
    "name": "record_assessment",
    "args": {"subtopic_id": "db.mvcc", "score": 3},
}


def _client(*calls):
    app = create_app()
    model = FakeStudyModel(scripted_tool_calls=list(calls))
    app.state.model_factory = lambda *args, **kwargs: model
    return TestClient(app)


def _new_session(client, db_path):
    seed_provider(client)
    seed_subject_curriculum(client)
    seed_active_pack(db_path)
    response = client.post(
        "/api/sessions",
        json={
            "subject_id": "db", "mode": "learn", "targets": ["db.mvcc"],
            "provider_id": "openai", "model_id": "gpt-4o-mini",
        },
    )
    assert response.status_code == 201, response.text
    return seed_legacy_assessment_session(db_path, response.json()["id"])


def _start(client, session_id):
    response = client.post(
        "/api/chat/stream",
        json={"session_id": session_id, "message": "Make a ledger card and check my understanding."},
    )
    assert response.status_code == 200, response.text
    return parse_sse(response.text)


def _approve(client, session_id):
    return client.post(
        "/api/chat/resume",
        json={"session_id": session_id, "value": {"action": "confirm", "score": 3}},
    )


@pytest.mark.parametrize("write_first", [True, False])
def test_learn_mixed_batch_does_not_replay_or_preempt_assessment_wait(temp_db_paths, write_first):
    calls = (FLASHCARD, ASSESSMENT) if write_first else (ASSESSMENT, FLASHCARD)
    with _client(*calls) as client:
        session_id = _new_session(client, temp_db_paths["workbench_db"])
        events = _start(client, session_id)
        interrupt, = [frame for name, frame in events if name == "interrupt"]
        assert interrupt["payload"]["type"] == "assessment_confirmation"
        cards_before = client.get("/api/flashcards").json()
        assert len(cards_before) == int(write_first)

    with _client() as client:
        resumed = _approve(client, session_id)
        assert resumed.status_code == 200, resumed.text
        events = parse_sse(resumed.text)
        assert not any(name == "interrupt" for name, _ in events)
        assert [frame["name"] for name, frame in events if name == "tool:end"] == (
            ["record_assessment"] if write_first else ["record_assessment", "create_flashcard"]
        )
        card, = client.get("/api/flashcards").json()
        assert card["front"] == FLASHCARD["args"]["front"]
        if write_first:
            assert [card] == cards_before
        done, = [frame for name, frame in events if name == "done"]
        assert done["run_envelope"]["status"] == "completed"
        assert done["run_envelope"]["remaining_allowances"]["tool_calls"] == 13


def test_learn_crash_after_assessment_commit_does_not_replay_approval(temp_db_paths):
    with _client(ASSESSMENT, FLASHCARD) as client:
        session_id = _new_session(client, temp_db_paths["workbench_db"])
        assert any(name == "interrupt" for name, _ in _start(client, session_id))

    worker = subprocess.run(
        [sys.executable, __file__, session_id],
        env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert worker.returncode == 84, worker.stderr

    with _client() as client:
        evidence_url = "/api/subjects/db/evidence?subtopic_id=db.mvcc"
        evidence, = client.get(evidence_url).json()
        state = client.get(f"/api/sessions/{session_id}/turns").json()
        assert state["run_recovery"]["detail"] == "unknown_commit"
        resumed = _approve(client, session_id)
        assert resumed.status_code == 409, resumed.text
        assert resumed.json()["error"]["code"] == "RUN_RECOVERY_PAUSED"
        assert client.get(evidence_url).json() == [evidence]
        assert client.get("/api/flashcards").json() == []


def test_learn_stops_batch_if_assessment_result_is_uncertain(temp_db_paths):
    with _client(ASSESSMENT, FLASHCARD) as client:
        db_path = temp_db_paths["workbench_db"]
        session_id = _new_session(client, db_path)
        assert any(name == "interrupt" for name, _ in _start(client, session_id))
        # Fail the timeline write that follows the evidence commit.
        with closing(connect_db(db_path)) as con, con:
            con.execute("""
                CREATE TRIGGER fail_assessment_resolution
                BEFORE UPDATE OF status ON session_events
                WHEN OLD.kind = 'assessment'
                BEGIN SELECT RAISE(ABORT, 'injected timeline failure'); END
                """)

        resumed = _approve(client, session_id)
        assert resumed.status_code == 200, resumed.text
        events = parse_sse(resumed.text)
        done, = [frame for name, frame in events if name == "done"]
        assert done["run_envelope"]["status"] == "blocked"
        assert done["run_envelope"]["status_detail"] == "MUTATION_COMMIT_UNKNOWN"
        outcome, = [json.loads(frame["output"]) for name, frame in events if name == "tool:end"]
        assert outcome["code"] == "MUTATION_COMMIT_UNKNOWN"
        assert outcome["side_effect"] == "unknown"
        assert outcome["allowed_actions"] == ["review_saved_work"]
        assert not any(frame.get("name") == "create_flashcard" for _, frame in events)
        assert len(client.get("/api/subjects/db/evidence?subtopic_id=db.mvcc").json()) == 1
        assert client.get("/api/flashcards").json() == []


def _crash_after_assessment_commit(session_id):
    connect = sqlite3.connect

    def connect_with_fault(path, *args, **kwargs):
        if str(path) == os.environ["WORKBENCH_DB_PATH"]:
            base = kwargs.get("factory", sqlite3.Connection)

            class CrashAfterAssessment(base):
                wrote_evidence = False

                def execute(self, sql, parameters=()):
                    result = super().execute(sql, parameters)
                    if sql.lstrip().startswith("INSERT INTO assessment_evidence"):
                        self.wrote_evidence = True
                    return result

                def commit(self):
                    super().commit()
                    if self.wrote_evidence:
                        os._exit(84)

            kwargs["factory"] = CrashAfterAssessment
        return connect(path, *args, **kwargs)

    with patch.object(sqlite3, "connect", connect_with_fault), _client() as client:
        _approve(client, session_id)
    raise AssertionError("Assessment write did not reach the commit boundary")


if __name__ == "__main__":
    _crash_after_assessment_commit(sys.argv[1])
