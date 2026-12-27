"""Reconnect regressions over a real HTTP connection with temporary SQLite stores."""

import asyncio
from contextlib import asynccontextmanager
import json
import socket

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessageChunk
from langchain_core.outputs import ChatGenerationChunk

from app.main import create_app
from study_support import FakeStudyModel
from test_run_ownership import _new_session, _setup


@asynccontextmanager
async def _serve(app):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        task = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async with asyncio.timeout(5):
                while not server.started and not task.done():
                    await asyncio.sleep(0.01)
                assert server.started
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=5) as client:
                yield client
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, 10)


async def _frames(response):
    fields = {}
    async for line in response.aiter_lines():
        if not line and fields:
            yield fields
            fields = {}
        elif line and not line.startswith(":"):
            key, value = line.split(":", 1)
            fields[key] = value.strip()


@pytest.mark.asyncio
@pytest.mark.parametrize("stop", [False, True], ids=["complete", "stop"])
async def test_reconnect_twice_after_real_disconnect_without_replaying_turn(temp_db_paths, stop):
    with TestClient(create_app()) as seed:
        _setup(seed, temp_db_paths)
        session_id = _new_session(seed)
    started, emit, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

    class BlockingProvider(FakeStudyModel):
        async def _astream(self, *args, **kwargs):
            started.set()
            await asyncio.wait_for(emit.wait(), 10)
            async for chunk in super()._astream(*args, **kwargs):
                yield chunk
            await asyncio.wait_for(release.wait(), 10)

    app = create_app()
    app.state.model_factory = lambda *args, **kwargs: BlockingProvider(reply_text="One final explanation.")
    session_path = f"/api/sessions/{session_id}"
    async with _serve(app) as client:
        async with client.stream("POST", "/api/chat/stream", json={
            "session_id": session_id, "message": "Explain MVCC.",
        }) as original:
            assert original.status_code == 200
            await asyncio.wait_for(started.wait(), 5)
            first = await anext(_frames(original))
            assert first["event"] == "stage"
            start_cursor = first["id"]
            assert start_cursor.endswith(":1")

        async with client.stream("GET", f"{session_path}/run/stream", headers={
            "Last-Event-ID": start_cursor,
        }) as reconnect:
            assert reconnect.status_code == 200
            emit.set()
            second = await anext(_frames(reconnect))
            assert second["id"] == start_cursor.rsplit(":", 1)[0] + ":2"

        if stop:
            stopped = await client.post(f"{session_path}/stop")
            assert stopped.json()["run_status"] == "cancelled"
        else:
            release.set()
        # A disconnected client may come back after the worker settles.
        result = await client.get(f"{session_path}/run/stream", headers={"Last-Event-ID": second["id"]})
        assert result.status_code == 200, result.text
        frames = [frame async for frame in _frames(result)]
        prefix = start_cursor.rsplit(":", 1)[0]
        assert [frame["id"] for frame in frames] == [
            f"{prefix}:{seq}" for seq in range(3, 3 + len(frames))
        ]
        finals = [json.loads(frame["data"])["turn"] for frame in frames if frame["event"] == "final"]
        assert len(finals) == (0 if stop else 1)
        done = next(json.loads(frame["data"]) for frame in frames if frame["event"] == "done")
        assert done["run_envelope"]["status"] == ("cancelled" if stop else "completed")
        turns = (await client.get(f"{session_path}/turns")).json()["turns"]
        assert [turn["content"] for turn in turns if turn["role"] == "user"] == ["Explain MVCC."]
        assert len(turns) == 2
        if stop:
            assert turns[1]["metadata"]["aborted"] is True
        else:
            assert turns[1]["id"] == finals[0]["id"]
            assert turns[1]["content"] == "One final explanation."

    # A cursor from an earlier process must restore persisted turns, not start a run.
    async with _serve(create_app()) as client:
        expired = await client.get(f"{session_path}/run/stream", headers={"Last-Event-ID": second["id"]})
        assert expired.status_code == 409
        assert expired.json()["error"]["code"] == "STREAM_CURSOR_EXPIRED"
        snapshot = (await client.get(f"{session_path}/turns")).json()
        assert snapshot["active_run"] is None
        assert snapshot["turns"] == turns


def test_old_cursor_outside_replay_window_restores_the_committed_result(temp_db_paths):
    class StreamingProvider(FakeStudyModel):
        async def _astream(self, *args, **kwargs):
            for _ in range(1100):
                yield ChatGenerationChunk(message=AIMessageChunk(content="Ledger. "))

    app = create_app()
    app.state.model_factory = lambda *args, **kwargs: StreamingProvider()
    with TestClient(app) as client:
        _setup(client, temp_db_paths)
        session_id = _new_session(client)
        path = f"/api/sessions/{session_id}"
        original = client.post("/api/chat/stream", json={"session_id": session_id, "message": "Explain the ledger."})
        assert original.status_code == 200, original.text
        cursors = [line.removeprefix("id: ") for line in original.text.splitlines() if line.startswith("id: ")]
        assert len(cursors) > 1100
        expired = client.get(f"{path}/run/stream", headers={"Last-Event-ID": cursors[0]})
        assert expired.status_code == 409
        assert expired.json()["error"]["code"] == "STREAM_CURSOR_EXPIRED"
        turns = client.get(f"{path}/turns").json()["turns"]
        assert [turn["role"] for turn in turns] == ["user", "assistant"]
        assert turns[1]["content"].strip() == ("Ledger. " * 1100).strip()
        latest = client.get(f"{path}/run/stream", headers={"Last-Event-ID": cursors[-2]})
        assert latest.status_code == 200
        # Late verification may follow done; replay only the exact frame after the cursor.
        assert latest.text == original.text[original.text.rindex(f"id: {cursors[-1]}\n"):]
