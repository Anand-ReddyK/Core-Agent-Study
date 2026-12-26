"""HTTP/SSE tests for cached session-open readiness gate and neutral stage UI (#96)."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.db import connect_db, utc_now_iso
from app.domain import knowledge_packs
from app.main import create_app
from spec5_support import (
    seed_active_pack as _seed_active_pack,
    seed_provider as _seed_provider,
    seed_subject_curriculum as _seed_subject_curriculum,
)
from study_support import FakeStudyModel, parse_sse as _parse_sse


def _create_learn_session(
    client: TestClient,
    *,
    targets: list[str] | None = None,
    session_id: str | None = None,
) -> Any:
    payload: dict[str, Any] = {
        "subject_id": "db",
        "mode": "learn",
        "targets": ["db.mvcc"] if targets is None else targets,
        "provider_id": "openai",
        "model_id": "gpt-4o-mini",
    }
    if session_id is not None:
        payload["id"] = session_id
    return client.post("/api/sessions", json=payload)


def _tutor_calls(fake: FakeStudyModel, role: str = "learn") -> list[list[Any]]:
    return [
        messages
        for messages in fake.recorded_messages
        if messages and f"You are the `{role}`" in str(messages[0].content)
    ]


def _pack_gate_stages(events: list[tuple[str, dict[str, Any]]]) -> list[dict[str, Any]]:
    return [
        data
        for name, data in events
        if name == "stage" and data.get("stage") == "pack_gate"
    ]


def _count_readiness_checks(monkeypatch: Any) -> list[list[str]]:
    original = knowledge_packs.check_learn_readiness
    calls: list[list[str]] = []

    def counted(con, subject_id, targets):
        calls.append([str(item) for item in targets])
        return original(con, subject_id, targets)

    monkeypatch.setattr(knowledge_packs, "check_learn_readiness", counted)
    return calls


def test_ready_open_checks_once_and_emits_neutral_success_once_across_turns_and_tool_loop(
    temp_db_paths: dict[str, Path],
    monkeypatch: Any,
) -> None:
    calls = _count_readiness_checks(monkeypatch)
    app = create_app()
    fake = FakeStudyModel(
        reply_text="Grounded explanation.",
        scripted_tool_calls=[
            {
                "id": "call-ref-missing",
                "name": "reference_visual_artifact",
                "args": {"artifact_id": "missing-artifact"},
            }
        ],
    )
    app.state.model_factory = lambda provider, model_id, session_id=None: fake
    db_path = temp_db_paths["workbench_db"]

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(db_path)

        created = _create_learn_session(client)
        assert created.status_code == 201, created.text
        assert len(calls) == 1

        first = client.post(
            "/api/chat/stream",
            json={"session_id": created.json()["id"], "message": "Teach MVCC."},
        )
        assert first.status_code == 200, first.text
        first_events = _parse_sse(first.text)
        first_gates = _pack_gate_stages(first_events)
        assert len(first_gates) == 1
        assert first_gates[0]["status"] == "done"
        assert first_gates[0]["label"] == "Checking source material"
        assert "Knowledge Pack Gate" not in first.text
        assert len(_tutor_calls(fake)) == 2

        fake.scripted_tool_calls = []
        second = client.post(
            "/api/chat/stream",
            json={"session_id": created.json()["id"], "message": "Continue."},
        )
        assert second.status_code == 200, second.text
        second_events = _parse_sse(second.text)
        assert _pack_gate_stages(second_events) == []
        assert len(_tutor_calls(fake)) == 3
        assert len(calls) == 1
        assert calls == [["db.mvcc"]]


def test_blocked_learn_open_is_neutral_no_llm_and_failures_emit_each_turn(
    temp_db_paths: dict[str, Path],
    monkeypatch: Any,
) -> None:
    calls = _count_readiness_checks(monkeypatch)
    app = create_app()
    fake = FakeStudyModel(reply_text="Should never be called.")
    app.state.model_factory = lambda provider, model_id, session_id=None: fake
    db_path = temp_db_paths["workbench_db"]

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)

        blocked = _create_learn_session(client)
        assert blocked.status_code == 409, blocked.text
        error = blocked.json()["error"]
        assert error["code"] == "pack_missing"
        assert "source material" in error["message"].lower()
        assert "research" in error["message"].lower()
        assert "Transactions" in error["message"]
        assert "Knowledge Pack" not in error["message"]
        assert "pack_missing" not in error["message"]
        assert len(calls) == 1
        assert fake.recorded_messages == []

        empty = _create_learn_session(client, targets=[])
        assert empty.status_code == 201, empty.text
        session_id = empty.json()["id"]
        for message in ("Teach me something", "Try again"):
            response = client.post(
                "/api/chat/stream",
                json={"session_id": session_id, "message": message},
            )
            assert response.status_code == 200, response.text
            events = _parse_sse(response.text)
            gates = _pack_gate_stages(events)
            assert len(gates) == 1
            assert gates[0]["status"] == "error"
            assert gates[0]["label"] == "Checking source material"
            assert gates[0]["detail"] == "pack_missing"
            tool_ends = [data for name, data in events if name == "tool:end"]
            assert any(
                isinstance(data.get("output"), dict)
                and data["output"].get("code") == "pack_missing"
                for data in tool_ends
            )
            tokens = "".join(
                data.get("text", "") for name, data in events if name == "token"
            )
            assert "source material" in tokens.lower()
            assert "research" in tokens.lower()
            assert "Knowledge Pack" not in tokens
            assert "pack_missing" not in tokens
            assert "Topic-batch" not in tokens
        assert len(calls) == 1
        assert fake.recorded_messages == []


def test_resume_rechecks_gate_once_blocks_without_llm_and_reannounces_after_success(
    temp_db_paths: dict[str, Path],
    monkeypatch: Any,
) -> None:
    calls = _count_readiness_checks(monkeypatch)
    app = create_app()
    fake = FakeStudyModel(reply_text="Grounded reply.")
    app.state.model_factory = lambda provider, model_id, session_id=None: fake
    db_path = temp_db_paths["workbench_db"]

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(db_path)

        created = _create_learn_session(client)
        assert created.status_code == 201, created.text
        session_id = created.json()["id"]
        first = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Teach MVCC."},
        )
        assert first.status_code == 200, first.text
        assert len(_pack_gate_stages(_parse_sse(first.text))) == 1
        assert len(_tutor_calls(fake)) == 1
        assert len(calls) == 1

        assert client.post(f"/api/sessions/{session_id}/pause").status_code == 200
        with closing(connect_db(db_path)) as con:
            with con:
                con.execute(
                    "UPDATE knowledge_pack_revisions SET valid_until = ? WHERE pack_id = ?",
                    ("2020-01-01", "db.db.mvcc.pack"),
                )

        blocked = client.post(f"/api/sessions/{session_id}/resume")
        assert blocked.status_code == 409, blocked.text
        error = blocked.json()["error"]
        assert error["code"] == "pack_missing"
        assert "source material" in error["message"].lower()
        assert "research" in error["message"].lower()
        assert "Transactions" in error["message"]
        assert "Knowledge Pack" not in error["message"]
        assert len(calls) == 2
        assert len(_tutor_calls(fake)) == 1
        assert client.get(f"/api/sessions/{session_id}").json()["status"] == "paused"

        with closing(connect_db(db_path)) as con:
            with con:
                con.execute(
                    "UPDATE knowledge_pack_revisions SET valid_until = NULL WHERE pack_id = ?",
                    ("db.db.mvcc.pack",),
                )

        resumed = client.post(f"/api/sessions/{session_id}/resume")
        assert resumed.status_code == 200, resumed.text
        assert resumed.json()["status"] == "active"
        assert len(calls) == 3

        after_resume = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Continue after resume."},
        )
        assert after_resume.status_code == 200, after_resume.text
        gates = _pack_gate_stages(_parse_sse(after_resume.text))
        assert len(gates) == 1
        assert gates[0]["status"] == "done"
        assert gates[0]["label"] == "Checking source material"
        assert len(_tutor_calls(fake)) == 2

        again = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "One more turn."},
        )
        assert again.status_code == 200, again.text
        assert _pack_gate_stages(_parse_sse(again.text)) == []
        assert len(_tutor_calls(fake)) == 3
        assert len(calls) == 3


def test_cached_ready_gate_survives_app_reload_without_recheck_or_reannouncement(
    temp_db_paths: dict[str, Path],
    monkeypatch: Any,
) -> None:
    calls = _count_readiness_checks(monkeypatch)
    app = create_app()
    fake = FakeStudyModel(reply_text="Grounded reply.")
    app.state.model_factory = lambda provider, model_id, session_id=None: fake
    db_path = temp_db_paths["workbench_db"]

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(db_path)
        created = _create_learn_session(client)
        assert created.status_code == 201, created.text
        session_id = created.json()["id"]
        first = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Teach MVCC."},
        )
        assert first.status_code == 200, first.text
        assert len(_pack_gate_stages(_parse_sse(first.text))) == 1
        assert len(calls) == 1
        assert len(_tutor_calls(fake)) == 1

    reloaded = create_app()
    reloaded.state.model_factory = lambda provider, model_id, session_id=None: fake
    with TestClient(reloaded) as client2:
        second = client2.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Continue after reload."},
        )
        assert second.status_code == 200, second.text
        assert _pack_gate_stages(_parse_sse(second.text)) == []
        assert len(calls) == 1
        assert len(_tutor_calls(fake)) == 2
