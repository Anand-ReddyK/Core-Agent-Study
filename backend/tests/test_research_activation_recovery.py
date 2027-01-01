"""Public Research recovery across the domain commit and checkpoint boundary."""

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from test_research_gate_and_graph import (
    _FakeResearchChatModel,
    _make_research_transport,
    _sample_pack,
    _seed_provider_and_search,
    _seed_subject_with_topic,
)

TARGET = "cn.foundations.models"
PACK_URL = f"/api/subjects/cn/knowledge-packs/{TARGET}"


def _client() -> TestClient:
    app = create_app()
    pack = _sample_pack(TARGET, source_id="web-cnp3-reference-models")
    app.state.model_factory = lambda *args, **kwargs: _FakeResearchChatModel(
        response_text=json.dumps({"packs": [pack]}),
    )
    app.state.http_transport = _make_research_transport()
    return TestClient(app)


def _crash(session_id: str, boundary: str) -> None:
    real_connect = sqlite3.connect

    class CrashAtActivation(sqlite3.Connection):
        wrote_activation = False

        def execute(self, sql, parameters=()):
            result = super().execute(sql, parameters)
            if "SET activation_json = " in sql:
                self.wrote_activation = True
            return result

        def __exit__(self, *error):
            committing = self.wrote_activation and error[0] is None
            if committing and boundary == "before":
                os._exit(80)
            result = super().__exit__(*error)
            if committing:
                os._exit(81)
            return result

    def connect(path, *args, **kwargs):
        if str(path) == os.environ["WORKBENCH_DB_PATH"]:
            kwargs["factory"] = CrashAtActivation
        return real_connect(path, *args, **kwargs)

    with patch.object(sqlite3, "connect", connect), _client() as client:
        client.post("/api/chat/stream", json={"session_id": session_id, "message": "Research layers."})
    raise AssertionError("No activation transaction reached")


@pytest.mark.parametrize("boundary", ["before", "after"])
def test_research_resumes_activation_after_process_death_without_duplicate_revision(
    temp_db_paths: dict[str, Path], boundary: str,
) -> None:
    with _client() as client:
        _seed_subject_with_topic(client)
        _seed_provider_and_search(client)
        session = client.post("/api/sessions", json={
            "subject_id": "cn", "mode": "research", "targets": [TARGET],
            "provider_id": "openai", "model_id": "gpt-4o-mini",
        })
        assert session.status_code == 201, session.text
        sid = session.json()["id"]

    tests = Path(__file__).resolve().parent
    worker = subprocess.run(
        [sys.executable, __file__, sid, boundary],
        env={**os.environ, "PYTHONPATH": os.pathsep.join(map(str, (tests.parent, tests)))},
        capture_output=True, text=True, timeout=30,
    )
    assert worker.returncode == (80 if boundary == "before" else 81), worker.stderr

    with _client() as client:
        before = client.get(PACK_URL)
        assert before.status_code == (404 if boundary == "before" else 200)
        snapshot = client.get(f"/api/sessions/{sid}/turns").json()
        assert snapshot["stalled_at"] == ["activate_verified"]
        assert snapshot["run_recovery"]["detail"] == (
            "research_commit_not_found" if boundary == "before" else "research_receipt_available"
        )
        resumed = client.post("/api/chat/stream", json={
            "session_id": sid, "message": "Continue", "resume_checkpoint": True,
        })
        assert resumed.status_code == 200 and "Verified and saved 1" in resumed.text, resumed.text
        saved = client.get(PACK_URL).json()
        assert saved["active_revision"] == 1 and len(saved["revisions"]) == 1
        assert saved["approval"] is None
        if boundary == "after":
            assert saved == before.json()
        assert client.get(f"/api/sessions/{sid}").json()["status"] == "closed"


if __name__ == "__main__":
    _crash(*sys.argv[1:])
