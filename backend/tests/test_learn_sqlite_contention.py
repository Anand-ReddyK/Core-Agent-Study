"""Learn tool recovery over HTTP/SSE under real SQLite table contention."""

from contextlib import closing
import ctypes
import json
import sqlite3

import _sqlite3
import httpx2 as httpx
import pytest

from test_provider_faults import _chat, _reply, _tool_call, learn  # noqa: F401


@pytest.fixture
def shared_sqlite_cache():
    # Python 3.12 removed the wrapper for this SQLite API. The real connections
    # still use SQLite's shared cache so unrelated tables stay available.
    sqlite = ctypes.CDLL(_sqlite3.__file__)
    enable = getattr(sqlite, "sqlite3_enable_shared_cache", None)
    if enable is None or enable(1) != sqlite3.SQLITE_OK:
        pytest.skip("This Python build does not expose SQLite's shared-cache API")
    try:
        yield
    finally:
        assert enable(0) == sqlite3.SQLITE_OK


@pytest.mark.usefixtures("shared_sqlite_cache")
def test_learn_stops_after_two_locked_artifact_reads(learn, temp_db_paths, monkeypatch):
    if sqlite3.sqlite_version_info < (3, 46, 0):
        pytest.skip("The locked view requires SQLite's all-table PRAGMA optimize flag")
    client, _ = learn
    url = "/api/subjects/db/visual-artifacts"
    created = client.post(url, json={
        "title": "MVCC sequence", "subtopic_id": "db.mvcc", "html_content": "<p>Version one</p>",
    })
    assert created.status_code == 201, created.text
    artifact = created.json()
    args = {"artifact_id": artifact["artifact_id"]}
    db_path = temp_db_paths["workbench_db"]

    async def script(_transport, request):
        body = json.loads(await request.aread())
        model = body["model"]
        if not body.get("tools"):
            return _reply(model, {"role": "assistant", "content": "{}"})
        outcomes = [json.loads(msg["content"]) for msg in body["messages"] if msg["role"] == "tool"]
        if outcomes:
            outcome, = outcomes
            assert outcome["code"] == "TOOL_EXECUTION_FAILED"
            assert outcome["side_effect"] == "none"
            return _reply(model, {"role": "assistant", "content": "I could not read the artifact."})
        return _reply(model, {"role": "assistant", "tool_calls": [
            _tool_call("read-artifact", "get_visual_artifact", json.dumps(args)),
        ]}, finish_reason="tool_calls")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", script)
    with closing(sqlite3.connect(db_path)) as locker, closing(sqlite3.connect(db_path)) as probe:
        # An ordinary WAL writer cannot block just this read. The test view
        # requests optimizer statistics inside the artifact SELECT, so another
        # connection can block it at sqlite_stat1 without blocking Run writes.
        locker.executescript("""
            ALTER TABLE visual_artifacts RENAME TO stored_artifacts;
            ANALYZE;
            DELETE FROM sqlite_stat1 WHERE tbl = 'stored_artifacts';
            CREATE VIEW visual_artifacts AS
            SELECT * FROM stored_artifacts
            WHERE NOT EXISTS (SELECT 1 FROM pragma_optimize(0x10002));
            BEGIN;
        """)
        locker.execute("SELECT * FROM sqlite_stat1").fetchall()
        with pytest.raises(sqlite3.OperationalError) as locked:
            probe.execute("SELECT * FROM visual_artifacts").fetchall()
        assert locked.value.sqlite_errorcode & 0xFF == sqlite3.SQLITE_LOCKED
        events = _chat(learn)

    assert not any(event == "error" for event, _ in events)
    assert "database table is locked" not in repr(events)
    starts = [data["call_id"] for event, data in events if event == "tool:start"]
    ends = [data for event, data in events if event == "tool:end"]
    assert starts == [end["call_id"] for end in ends]
    assert [end["status"] for end in ends] == ["error", "error"]
    for end in ends:
        assert json.loads(end["output"])["code"] == "TOOL_EXECUTION_FAILED"
    envelope = next(data["run_envelope"] for event, data in events if event == "done")
    assert envelope["remaining_allowances"]["tool_calls"] == 13
    assert client.get(url).json() == [artifact]


@pytest.mark.usefixtures("shared_sqlite_cache")
def test_learn_does_not_retry_a_locked_flashcard_write(learn, temp_db_paths, monkeypatch):
    client, _ = learn
    args = {"subtopic_id": "db.mvcc", "front": "What is MVCC?", "back": "Versioned reads."}

    async def script(_transport, request):
        body = json.loads(await request.aread())
        model = body["model"]
        if not body.get("tools"):
            return _reply(model, {"role": "assistant", "content": "{}"})
        return _reply(model, {"role": "assistant", "tool_calls": [
            _tool_call("save-card", "create_flashcard", json.dumps(args)),
        ]}, finish_reason="tool_calls")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", script)
    db_path = temp_db_paths["workbench_db"]
    with closing(sqlite3.connect(db_path)) as locker, closing(sqlite3.connect(db_path)) as probe:
        locker.execute("BEGIN")
        locker.execute("SELECT * FROM flashcards").fetchall()
        with pytest.raises(sqlite3.OperationalError) as locked:
            probe.execute("UPDATE flashcards SET front = front")
        assert locked.value.sqlite_errorcode & 0xFF == sqlite3.SQLITE_LOCKED
        probe.rollback()
        events = _chat(learn)

    end, = [data for event, data in events if event == "tool:end"]
    assert end["status"] == "error"
    failure = json.loads(end["output"])
    assert failure["code"] == "MUTATION_COMMIT_UNKNOWN"
    assert failure["side_effect"] == "unknown"
    envelope = next(data["run_envelope"] for event, data in events if event == "done")
    assert envelope["status"] == "blocked"
    assert envelope["remaining_allowances"]["tool_calls"] == 14
    assert "database table is locked" not in repr(events)
    assert client.get("/api/flashcards").json() == []
