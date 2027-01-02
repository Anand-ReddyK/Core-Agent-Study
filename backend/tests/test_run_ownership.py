"""HTTP/SSE ownership and restart tests with separate application lifetimes."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
from threading import Event
from time import monotonic, sleep
from unittest.mock import patch

from fastapi.testclient import TestClient
import httpx
from langchain_core.messages import AIMessage
from langgraph.graph import MessagesState, StateGraph
import pytest
import uvicorn

from app.checkpointer import open_checkpointer
from app.main import create_app
from app.db import _FencedConnection, set_utc_clock
from spec5_support import seed_active_pack, seed_legacy_assessment_session, seed_provider, seed_subject_curriculum
from study_support import FakeStudyModel, parse_sse
from test_teaching_anchor_durability import _client, _send

FLASHCARD = {
    "id": "new-card", "name": "create_flashcard",
    "args": {"front": "Who can see the ledger edition?", "back": "The matching snapshot."},
}
ASSESSMENT = {
    "id": "assessment", "name": "record_assessment",
    "args": {"subtopic_id": "db.mvcc", "score": 3},
}
CARDS = "/api/flashcards?subject_id=db"


def _new_session(client, mode="learn"):
    result = client.post(
        "/api/sessions",
        json={
            "subject_id": "db", "mode": mode, "targets": ["db.mvcc"],
            "provider_id": "openai", "model_id": "gpt-4o-mini",
        },
    )
    assert result.status_code == 201, result.text
    return result.json()["id"]


def _setup(client, paths):
    seed_provider(client)
    seed_subject_curriculum(client)
    seed_active_pack(paths["workbench_db"])


def test_competing_applications_claim_one_turn_but_another_session_proceeds(temp_db_paths):
    started, release = Event(), Event()

    class BlockingModel(FakeStudyModel):
        async def _astream(self, *args, **kwargs):
            started.set()
            assert await asyncio.to_thread(release.wait, 10)
            async for chunk in super()._astream(*args, **kwargs):
                yield chunk

    app = create_app()
    app.state.model_factory = lambda *args, **kwargs: BlockingModel(reply_text="Original result.")
    with TestClient(app) as first:
        _setup(first, temp_db_paths)
        session_id, independent_id = _new_session(first), _new_session(first, "study")
        with ThreadPoolExecutor() as executor:
            original = executor.submit(_send, first, session_id, message="Original")
            try:
                assert started.wait(5)
                with _client() as second:
                    collision = second.post(
                        "/api/chat/stream", json={"session_id": session_id, "message": "Competing"}
                    )
                    assert collision.status_code == 409, collision.text
                    assert collision.json()["error"]["code"] == "RUN_ALREADY_ACTIVE"
                    assert any(name == "done" for name, _ in _send(second, independent_id, message="Independent"))
            finally:
                release.set()
            events = original.result(timeout=10)
        assert len([frame for name, frame in events if name == "final"]) == 1
        turns = first.get(f"/api/sessions/{session_id}/turns").json()["turns"]
        assert [turn["content"] for turn in turns] == ["Original", "Original result."]


def _crash_worker(session_id, boundary, artifact_id=None):
    class ExitingProvider(FakeStudyModel):
        async def _astream(self, *args, **kwargs):
            os._exit(84)
            yield

    if boundary == "model":
        app = create_app()
        app.state.model_factory = lambda *args, **kwargs: ExitingProvider()
        with TestClient(app) as client:
            _send(client, session_id, message="Explain the ledger.")
    else:
        real_connect = sqlite3.connect

        def connect(path, *args, **kwargs):
            if str(path) == os.environ["WORKBENCH_DB_PATH"]:
                base = kwargs.get("factory", sqlite3.Connection)

                class CrashConnection(base):
                    def execute(self, sql, parameters=()):
                        if (
                            boundary == "waiting" and sql.lstrip().startswith("INSERT INTO study_runs")
                            and '"status": "waiting"' in parameters[-1]
                        ):
                            os._exit(84)
                        if (
                            boundary == "failed" and sql.lstrip().startswith("INSERT INTO study_runs")
                            and '"status": "failed"' in parameters[-1]
                        ):
                            self.crash_after = True
                        if sql.lstrip().startswith("INSERT INTO session_turns"):
                            if boundary == "result" and parameters[2] == "assistant":
                                os._exit(84)
                            self.crash_after = boundary == "admission" and parameters[2] == "user"
                        elif boundary == "unknown" and sql.lstrip().startswith("INSERT INTO flashcards"):
                            self.crash_after = True
                        elif boundary == "artifact_read" and sql.lstrip().startswith(
                            "SELECT * FROM visual_artifacts WHERE artifact_id = ? AND subject_id = ?"
                        ):
                            os._exit(84)
                        elif boundary == "stop" and sql.startswith("UPDATE session_run_attempts SET status = ?"):
                            self.crash_after = parameters[0] == "stopping"
                        return super().execute(sql, parameters)

                    def commit(self):
                        super().commit()
                        if getattr(self, "crash_after", False):
                            os._exit(84)

                kwargs["factory"] = CrashConnection
            return real_connect(path, *args, **kwargs)

        with patch.object(sqlite3, "connect", connect):
            if boundary == "failed":
                class FailingProvider(FakeStudyModel):
                    async def _astream(self, *args, **kwargs):
                        raise ValueError("Provider failed before returning a reply.")
                        yield

                app = create_app()
                app.state.model_factory = lambda *args, **kwargs: FailingProvider()
                with TestClient(app) as client:
                    _send(client, session_id, message="Explain the ledger.")
            if boundary == "stop":
                started = Event()

                class WaitingProvider(FakeStudyModel):
                    async def _astream(self, *args, **kwargs):
                        started.set()
                        await asyncio.Future()
                        yield

                app = create_app()
                app.state.model_factory = lambda *args, **kwargs: WaitingProvider()
                with TestClient(app) as client, ThreadPoolExecutor() as executor:
                    executor.submit(_send, client, session_id, message="Explain the ledger.")
                    assert started.wait(5)
                    try:
                        client.post(f"/api/sessions/{session_id}/stop")
                    finally:
                        os._exit(85)
            calls = {
                "unknown": [FLASHCARD],
                "waiting": [ASSESSMENT],
                "artifact_read": [{
                    "id": "inspect-artifact",
                    "name": "get_visual_artifact",
                    "args": {"artifact_id": artifact_id},
                }],
            }.get(boundary, [])
            with _client(*calls) as client:
                _send(client, session_id, message="Explain the ledger.")
    raise AssertionError(f"Did not reach {boundary}")


def _crash(session_id, boundary, *args):
    crashed = subprocess.run(
        [sys.executable, __file__, session_id, boundary, *args],
        env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])},
        capture_output=True, text=True, timeout=30,
    )
    assert crashed.returncode == 84, crashed.stderr


def _completed_turns(client, session_id):
    deadline = monotonic() + 5
    while True:
        turns = client.get(f"/api/sessions/{session_id}/turns").json()["turns"]
        if len(turns) > 1 or monotonic() > deadline:
            return turns
        sleep(0.02)


def test_restart_continues_safe_read_with_original_turn_and_budget(temp_db_paths):
    with _client() as client:
        _setup(client, temp_db_paths)
        session_id = _new_session(client)
    _crash(session_id, "model")

    with _client() as client:
        user, assistant = _completed_turns(client, session_id)
        assert user["content"] == "Explain the ledger."
        assert "grounded" in assistant["content"]
        envelope = assistant["metadata"]["run_envelope"]
        assert envelope["status"] == "completed"
        assert envelope["remaining_allowances"]["model_calls"] == 6
        assert 0 < envelope["remaining_allowances"]["deadline_seconds"] < 180

    with _client() as client:
        assert [turn["id"] for turn in client.get(f"/api/sessions/{session_id}/turns").json()["turns"]] == [
            user["id"], assistant["id"],
        ]


def test_restart_does_not_retry_a_failed_run_with_pending_model_work(temp_db_paths):
    with _client() as client:
        _setup(client, temp_db_paths)
        session_id = _new_session(client)
    _crash(session_id, "failed")

    with _client() as client:
        state = client.get(f"/api/sessions/{session_id}/turns").json()
        assert state["active_run"] is None
        assert state["stalled_at"] == ["model"]
        assert state["run_recovery"]["detail"] == "terminal_checkpoint"
        assert [turn["content"] for turn in state["turns"]] == ["Explain the ledger."]
        resumed = client.post("/api/chat/stream", json={
            "session_id": session_id, "message": "Continue", "resume_checkpoint": True,
        })
        assert resumed.status_code == 409
        assert resumed.json()["error"]["code"] == "RUN_RECOVERY_PAUSED"


def test_restart_continues_an_authorized_artifact_read_without_replaying_the_prompt(temp_db_paths):
    artifacts = "/api/subjects/db/visual-artifacts"
    with _client() as client:
        _setup(client, temp_db_paths)
        session_id = _new_session(client)
        result = client.post(artifacts, json={
            "title": "Ledger Editions",
            "description": "Trace which edition a snapshot can see.",
            "subtopic_id": "db.mvcc",
            "html_content": "<div>Snapshot</div>",
        })
        assert result.status_code == 201, result.text
        artifact = result.json()
    _crash(session_id, "artifact_read", artifact["artifact_id"])

    class ReadOnlyProvider(FakeStudyModel):
        def _build_reply(self, messages):
            assert {tool.name for tool in self.bound_tools} == {"get_visual_artifact"}
            return super()._build_reply(messages)

    app = create_app()
    app.state.model_factory = lambda *args, **kwargs: ReadOnlyProvider()
    with TestClient(app) as client:
        user, assistant = _completed_turns(client, session_id)
        assert user["content"] == "Explain the ledger."
        assert assistant["metadata"]["run_envelope"]["status"] == "completed"
        assert assistant["metadata"]["run_envelope"]["remaining_allowances"]["tool_calls"] == 14
        output = json.loads(assistant["tool_calls"][0]["output"])
        assert output["artifact_id"] == artifact["artifact_id"]
        assert output["html_content"] == "<div>Snapshot</div>"
        assert client.get(f"{artifacts}/{artifact['artifact_id']}").json() == artifact


def test_recovered_read_cannot_dispatch_a_new_mutation(temp_db_paths):
    with _client() as client:
        _setup(client, temp_db_paths)
        session_id = _new_session(client)
    _crash(session_id, "model")
    with _client(FLASHCARD) as client:
        _, assistant = _completed_turns(client, session_id)
        assert assistant["metadata"]["run_envelope"]["status"] == "blocked"
        assert client.get(CARDS).json() == []


def test_restart_does_not_dispatch_an_expired_read(temp_db_paths):
    with _client() as client:
        _setup(client, temp_db_paths)
        session_id = _new_session(client)
    _crash(session_id, "model")
    set_utc_clock(lambda: (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat())
    try:
        with _client(FLASHCARD) as client:
            state = client.get(f"/api/sessions/{session_id}/turns").json()
            assert state["run_recovery"]["status"] == "expired"
            assert len(state["turns"]) == 1
            assert client.get(CARDS).json() == []
            resumed = client.post("/api/chat/stream", json={
                "session_id": session_id, "message": "Continue", "resume_checkpoint": True,
            })
            assert resumed.status_code == 409
            assert resumed.json()["error"]["code"] == "RUN_EXPIRED"
    finally:
        set_utc_clock(None)


def test_stop_from_another_app_fences_a_late_provider_result(temp_db_paths):
    started, release = Event(), Event()

    class LateProvider(FakeStudyModel):
        async def _astream(self, *args, **kwargs):
            started.set()
            assert await asyncio.to_thread(release.wait, 10)
            async for chunk in super()._astream(*args, **kwargs):
                yield chunk

    app = create_app()
    app.state.model_factory = lambda *args, **kwargs: LateProvider(scripted_tool_calls=[FLASHCARD])
    with TestClient(app) as first:
        _setup(first, temp_db_paths)
        session_id = _new_session(first)
        with ThreadPoolExecutor() as executor:
            original = executor.submit(_send, first, session_id, message="Create a flashcard.")
            try:
                assert started.wait(5)
                with _client() as second:
                    stop = second.post(f"/api/sessions/{session_id}/stop")
                    assert stop.json()["run_status"] == "cancelled"
                    competing = second.post("/api/chat/stream", json={
                        "session_id": session_id, "message": "Second send",
                    })
                    assert competing.status_code == 409
                    assert competing.json()["error"]["code"] == "RUN_ALREADY_ACTIVE"
            finally:
                release.set()
            events = original.result(timeout=10)
        assert not any(name in {"token", "final", "tool:start"} for name, _ in events)
        assert next(frame for name, frame in events if name == "done")["run_envelope"]["status"] == "cancelled"

    with _client(FLASHCARD) as restarted:
        assert restarted.get(CARDS).json() == []
        state = restarted.get(f"/api/sessions/{session_id}/turns").json()
        assert state["turns"][-1]["metadata"]["aborted"] is True
        resumed = restarted.post("/api/chat/stream", json={
            "session_id": session_id, "message": "Continue", "resume_checkpoint": True,
        })
        assert resumed.status_code == 409
        assert resumed.json()["error"]["code"] == "RUN_CANCELLED"


@pytest.mark.asyncio
async def test_stop_from_another_app_rolls_back_a_late_flashcard_insert(temp_db_paths, monkeypatch):
    before_insert, release, inserted = Event(), Event(), Event()
    real_connect = sqlite3.connect

    class PausedFlashcardConnection(_FencedConnection):
        def execute(self, sql, parameters=()):
            if not sql.lstrip().startswith("INSERT INTO flashcards"):
                return super().execute(sql, parameters)
            # Wait before SQLite takes the writer lock, so the other app can commit Stop.
            before_insert.set()
            assert release.wait(10), "Timed out waiting for Stop to commit"
            cursor = super().execute(sql, parameters)
            assert cursor.rowcount == 1
            inserted.set()
            return cursor

    def connect(path, *args, **kwargs):
        if Path(path) == temp_db_paths["workbench_db"] and kwargs.get("factory") is _FencedConnection:
            kwargs["factory"] = PausedFlashcardConnection
        return real_connect(path, *args, **kwargs)

    app = create_app()
    app.state.model_factory = lambda *args, **kwargs: FakeStudyModel(scripted_tool_calls=[FLASHCARD])
    monkeypatch.setattr(sqlite3, "connect", connect)
    with TestClient(create_app()) as second, socket.socket() as listener:
        _setup(second, temp_db_paths)
        session_id = _new_session(second)
        session_path = f"/api/sessions/{session_id}"
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        serving = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async with asyncio.timeout(5):
                while not server.started and not serving.done():
                    await asyncio.sleep(0.01)
                assert server.started
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=5) as first:
                async with first.stream("POST", "/api/chat/stream", json={
                    "session_id": session_id, "message": "Create a flashcard.",
                }) as stream:
                    assert stream.status_code == 200
                    chunks = stream.aiter_text()
                    received = ""
                    async for chunk in chunks:
                        received += chunk
                        if "\n\n" in received:
                            break
                    first_frame, separator, _ = received.partition("\n\n")
                    assert separator and parse_sse(first_frame)[0][0] == "stage"
                    assert await asyncio.to_thread(before_insert.wait, 5)
                    stop = await asyncio.to_thread(second.post, f"{session_path}/stop")
                    assert stop.status_code == 200, stop.text
                    assert stop.json()["run_status"] == "cancelled"
                    assert not inserted.is_set()
                    release.set()
                    received += "".join([chunk async for chunk in chunks])
        finally:
            release.set()
            server.should_exit = True
            await asyncio.wait_for(serving, 10)

        assert inserted.is_set(), "The late INSERT must execute before the fence rolls it back"
        cards = second.get(CARDS)
        assert cards.status_code == 200, cards.text
        assert cards.json() == []
        done, = [frame for name, frame in parse_sse(received) if name == "done"]
        assert done["aborted"] is True
        assert done["run_envelope"]["status"] == "cancelled"
        _, assistant = second.get(f"{session_path}/turns").json()["turns"]
        assert assistant["id"] == done["turn_id"]
        assert assistant["metadata"]["aborted"] is True
        assert assistant["metadata"]["run_envelope"]["status"] == "cancelled"
        resumed = second.post("/api/chat/stream", json={
            "session_id": session_id, "message": "Continue", "resume_checkpoint": True,
        })
        assert resumed.status_code == 409, resumed.text
        assert resumed.json()["error"]["code"] == "RUN_CANCELLED"


def test_restart_retains_stop_committed_before_worker_was_signalled(temp_db_paths):
    with _client() as client:
        _setup(client, temp_db_paths)
        session_id = _new_session(client)
    _crash(session_id, "stop")
    with _client(FLASHCARD) as restarted:
        state = restarted.get(f"/api/sessions/{session_id}/turns").json()
        assert len(state["turns"]) == 1
        assert state["stalled_at"] == ["model"]
        resumed = restarted.post("/api/chat/stream", json={
            "session_id": session_id, "message": "Continue", "resume_checkpoint": True,
        })
        assert resumed.status_code == 409
        assert resumed.json()["error"]["code"] == "RUN_CANCELLED"
        assert restarted.get(CARDS).json() == []
        assert any(name == "done" for name, _ in _send(restarted, session_id, message="New turn."))


def test_restart_leaves_unclassified_v12_checkpoint_on_its_original_thread(temp_db_paths):
    with _client() as client:
        _setup(client, temp_db_paths)
        session_id = _new_session(client)
    _crash(session_id, "model")
    # Recreate the schema boundary of a v12 backup with the same committed turns/checkpoints.
    with sqlite3.connect(temp_db_paths["workbench_db"]) as con:
        con.execute("DROP TABLE session_run_attempts")
        con.execute("DELETE FROM schema_migrations WHERE version = 13")

    with _client() as restarted:
        state = restarted.get(f"/api/sessions/{session_id}/turns").json()
        assert state["stalled_at"] == ["model"]
        assert state["thread_id"] == session_id
        assert state["run_recovery"]["status"] == "paused"
        assert len(state["turns"]) == 1
        resumed = restarted.post("/api/chat/stream", json={
            "session_id": session_id, "message": "Continue", "resume_checkpoint": True,
        })
        assert resumed.status_code == 409
        assert resumed.json()["error"]["code"] == "RUN_RECOVERY_PAUSED"
        assert restarted.get(CARDS).json() == []
        events = _send(restarted, session_id, message="A new question.")
        assert next(frame for name, frame in events if name == "done")["thread_id"] != session_id
        state = restarted.get(f"/api/sessions/{session_id}/turns").json()
        assert [turn["content"] for turn in state["turns"]] == [
            "Explain the ledger.", "A new question.", "Here is the explanation grounded in your Knowledge Pack.",
        ]


def test_legacy_anchor_without_an_operation_identity_pauses_before_dispatch(temp_db_paths):
    anchors = "/api/subjects/db/teaching-anchors"
    with _client() as client:
        _setup(client, temp_db_paths)
        session_id = _new_session(client)

    async def write_legacy_checkpoint():
        # Old Learn scheduled the entire tool batch directly from the model.
        legacy = StateGraph(MessagesState)
        legacy.add_node("model", lambda _: {})
        legacy.add_node("tools", lambda _: {})
        legacy.set_entry_point("model")
        legacy.add_edge("model", "tools")
        async with open_checkpointer(temp_db_paths["checkpoints_db"]) as checkpointer:
            graph = legacy.compile(checkpointer=checkpointer)
            await graph.aupdate_state(
                {"configurable": {"thread_id": session_id}},
                {"messages": [AIMessage(content="", tool_calls=[{
                    "id": "legacy-anchor",
                    "name": "save_teaching_anchor",
                    "args": {"subtopic_id": "db.mvcc", "title": "Unclassified Ledger Editions"},
                }])]},
                as_node="model",
            )

    asyncio.run(write_legacy_checkpoint())
    with _client() as client:
        state = client.get(f"/api/sessions/{session_id}/turns").json()
        assert state["stalled_at"] == ["tools"]
        resumed = client.post("/api/chat/stream", json={
            "session_id": session_id, "message": "Continue", "resume_checkpoint": True,
        })
        assert resumed.status_code == 409
        assert resumed.json()["error"]["code"] == "OPERATION_UNAVAILABLE"
        assert state["run_recovery"]["status"] == "paused"
        assert state["run_recovery"]["detail"] == "operation_unavailable"
        assert client.get(anchors).json() == []
        events = _send(client, session_id, message="A new question.")
        assert next(frame for name, frame in events if name == "done")["thread_id"] != session_id
        assert client.get(anchors).json() == []


@pytest.mark.parametrize("boundary,detail", [("admission", "admission_interrupted"), ("unknown", "unknown_commit")])
def test_restart_pauses_unclassified_execution_without_repeating_effects(temp_db_paths, boundary, detail):
    with _client() as client:
        _setup(client, temp_db_paths)
        session_id = _new_session(client)
    _crash(session_id, boundary)

    with _client(FLASHCARD) as client:
        state = client.get(f"/api/sessions/{session_id}/turns").json()
        assert [turn["content"] for turn in state["turns"]] == ["Explain the ledger."]
        assert state["run_recovery"]["detail"] == detail
        assert state["run_recovery"]["status"] == "paused"
        resumed = client.post("/api/chat/stream", json={
            "session_id": session_id, "message": "Continue", "resume_checkpoint": True,
        })
        assert resumed.status_code == 409, resumed.text
        assert resumed.json()["error"]["code"] == "RUN_RECOVERY_PAUSED"
        cards = client.get(CARDS)
        assert cards.status_code == 200, cards.text
        assert len(cards.json()) == (1 if boundary == "unknown" else 0)


def test_restart_recovers_pending_input_and_stop_prevents_its_replay(temp_db_paths):
    with _client() as client:
        _setup(client, temp_db_paths)
        session_id = _new_session(client)
        seed_legacy_assessment_session(temp_db_paths["workbench_db"], session_id)
    _crash(session_id, "waiting")

    with _client() as client:
        state = client.get(f"/api/sessions/{session_id}/turns").json()
        assert state["pending_interrupt"]["payload"]["type"] == "assessment_confirmation"
        assert len(state["turns"]) == 1
        stopped = client.post(f"/api/sessions/{session_id}/stop")
        assert stopped.json()["run_status"] == "cancelled"

    with _client() as client:
        resumed = client.post("/api/chat/resume", json={
            "session_id": session_id, "value": {"action": "confirm", "score": 3},
        })
        assert resumed.status_code == 409, resumed.text
        assert resumed.json()["error"]["code"] == "RUN_CANCELLED"
        state = client.get(f"/api/sessions/{session_id}/turns").json()
        assert state["pending_interrupt"] is None
        assert len(state["turns"]) == 1
        events = _send(client, session_id, message="A new question.")
        assert next(frame for name, frame in events if name == "done")["run_envelope"]["status"] == "completed"


def test_restart_materializes_completed_checkpoint_once_without_model_dispatch(temp_db_paths):
    with _client() as client:
        _setup(client, temp_db_paths)
        session_id = _new_session(client)
    _crash(session_id, "result")

    with _client(FLASHCARD) as client:
        first = client.get(f"/api/sessions/{session_id}/turns").json()["turns"]
        assert len(first) == 2
        assert "grounded" in first[-1]["content"]
        assert first[-1]["metadata"]["run_envelope"]["status"] == "completed"
        assert first[-1]["metadata"]["run_envelope"]["remaining_allowances"]["model_calls"] == 7
        assert client.get(CARDS).json() == []
    with _client() as client:
        assert client.get(f"/api/sessions/{session_id}/turns").json()["turns"] == first


if __name__ == "__main__":
    _crash_worker(*sys.argv[1:])
