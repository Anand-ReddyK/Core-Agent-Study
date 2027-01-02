"""Public chat lifecycle regressions with real temporary SQLite stores."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import sqlite3
from threading import Event

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessageChunk
from langchain_core.outputs import ChatGenerationChunk

from app.main import create_app
from spec5_support import seed_active_pack, seed_legacy_assessment_session, seed_provider, seed_subject_curriculum
from study_support import FakeStudyModel, parse_sse


def _seed(client, paths):
    seed_provider(client)
    seed_subject_curriculum(client)
    seed_active_pack(paths["workbench_db"])


def _session(client, mode="learn"):
    response = client.post("/api/sessions", json={
        "subject_id": "db", "mode": mode, "targets": ["db.mvcc"],
        "provider_id": "openai", "model_id": "gpt-4o-mini",
    })
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_streaming_tokens_do_not_open_a_workbench_connection_per_frame(temp_db_paths, monkeypatch):
    count = 600

    class StreamingProvider(FakeStudyModel):
        async def _astream(self, *args, **kwargs):
            for _ in range(count):
                yield ChatGenerationChunk(message=AIMessageChunk(content="Ledger. "))

    app = create_app()
    app.state.model_factory = lambda *args, **kwargs: StreamingProvider()
    with TestClient(app) as client:
        _seed(client, temp_db_paths)
        session_id = _session(client)
        connections = 0
        connect = sqlite3.connect

        def count_workbench_connections(database, *args, **kwargs):
            nonlocal connections
            if database == temp_db_paths["workbench_db"]:
                connections += 1
            return connect(database, *args, **kwargs)

        monkeypatch.setattr(sqlite3, "connect", count_workbench_connections)
        response = client.post("/api/chat/stream", json={"session_id": session_id, "message": "Explain MVCC."})
        assert response.status_code == 200, response.text
        events = parse_sse(response.text)
        assert len(events) > count
        final = next(data["turn"] for name, data in events if name == "final")
        assert final["content"].strip() == ("Ledger. " * count).strip()
        assert connections < 100


def test_stop_waiting_for_sqlite_does_not_block_an_independent_http_request(temp_db_paths, monkeypatch):
    model_started, release_model, stop_writing = Event(), Event(), Event()

    class BlockingProvider(FakeStudyModel):
        async def _astream(self, *args, **kwargs):
            model_started.set()
            assert await asyncio.to_thread(release_model.wait, 10)
            async for chunk in super()._astream(*args, **kwargs):
                yield chunk

    app = create_app()
    app.state.model_factory = lambda *args, **kwargs: BlockingProvider()
    db_path = temp_db_paths["workbench_db"]
    with TestClient(app) as client, ThreadPoolExecutor() as requests:
        _seed(client, temp_db_paths)
        session_id, independent_id = _session(client), _session(client, "study")
        session_path = f"/api/sessions/{session_id}"
        original = requests.submit(client.post, "/api/chat/stream", json={
            "session_id": session_id, "message": "Explain MVCC.",
        })
        try:
            assert model_started.wait(5)
            connect = sqlite3.connect

            def trace_writes(database, *args, **kwargs):
                con = connect(database, *args, **kwargs)
                if database == db_path:
                    con.set_trace_callback(
                        lambda sql: stop_writing.set() if sql == "BEGIN IMMEDIATE" else None
                    )
                return con

            monkeypatch.setattr(sqlite3, "connect", trace_writes)
            with closing(connect(db_path)) as lock:
                lock.execute("BEGIN IMMEDIATE")
                try:
                    stop = requests.submit(client.post, f"{session_path}/stop")
                    assert stop_writing.wait(5)
                    independent = requests.submit(client.get, f"/api/sessions/{independent_id}/turns")
                    assert independent.result(timeout=2).status_code == 200
                    assert not stop.done()
                finally:
                    lock.rollback()
            assert stop.result(timeout=5).json()["run_status"] == "cancelled"
        finally:
            release_model.set()

        response = original.result(timeout=5)
        done = next(data for name, data in parse_sse(response.text) if name == "done")
        assert done["aborted"] is True
        assert done["run_envelope"]["status"] == "cancelled"
        turns = client.get(f"{session_path}/turns").json()
        assert turns["active_run"] is None
        assert turns["turns"][-1]["metadata"]["aborted"] is True
        refused = client.post("/api/chat/resume", json={"session_id": session_id, "value": True})
        assert refused.status_code == 409
        assert refused.json()["error"]["code"] == "RUN_CANCELLED"


def test_send_and_resume_share_stream_contract_and_failed_launch_releases_claim(temp_db_paths):
    model = FakeStudyModel(scripted_tool_calls=[{
        "id": "assessment", "name": "record_assessment",
        "args": {"subtopic_id": "db.mvcc", "score": 3},
    }])
    app = create_app()
    app.state.model_factory = lambda *args, **kwargs: model
    with TestClient(app, raise_server_exceptions=False) as client:
        _seed(client, temp_db_paths)
        session_id = _session(client)
        seed_legacy_assessment_session(temp_db_paths["workbench_db"], session_id)
        session_path = f"/api/sessions/{session_id}"
        opening = client.post("/api/chat/stream", json={"session_id": session_id, "message": "Assess me."})
        resumed = client.post("/api/chat/resume", json={"session_id": session_id, "value": True})
        for response in (opening, resumed):
            assert response.status_code == 200, response.text
            assert response.headers["content-type"].startswith("text/event-stream")
            assert response.headers["cache-control"] == "no-cache"
            first_id = next(line[4:] for line in response.text.splitlines() if line.startswith("id: "))
            assert first_id == response.headers["x-stream-cursor"].removesuffix(":0") + ":1"
        opening_done, resumed_done = [
            next(data for name, data in parse_sse(response.text) if name == "done")
            for response in (opening, resumed)
        ]
        assert opening_done["interrupted"] is True
        assert resumed_done["interrupted"] is False
        assert resumed_done["run_envelope"]["run_id"] == opening_done["run_envelope"]["run_id"]
        assert opening.headers["x-stream-cursor"] != resumed.headers["x-stream-cursor"]

        assert client.post(f"{session_path}/pause").status_code == 200
        with closing(sqlite3.connect(temp_db_paths["workbench_db"])) as con, con:
            con.execute(
                """CREATE TRIGGER fail_launch BEFORE UPDATE OF status ON sessions
                   WHEN NEW.status = 'active'
                   BEGIN SELECT RAISE(ABORT, 'test launch failure'); END"""
            )
        failed = client.post("/api/chat/stream", json={"session_id": session_id, "message": "Launch fails."})
        assert failed.status_code == 500
        snapshot = client.get(f"{session_path}/turns").json()
        assert snapshot["active_run"] is None
        assert snapshot["run_recovery"]["detail"] == "admission_interrupted"

        with closing(sqlite3.connect(temp_db_paths["workbench_db"])) as con, con:
            con.execute("DROP TRIGGER fail_launch")
        model.scripted_tool_calls.clear()
        retry = client.post("/api/chat/stream", json={"session_id": session_id, "message": "Explain again."})
        assert retry.status_code == 200, retry.text
        assert next(data for name, data in parse_sse(retry.text) if name == "done")["aborted"] is False
