"""HTTP/SSE tests for cached session-open readiness gate and neutral stage UI (#96)."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.db import connect_db, dump_json, load_json
from app.main import create_app
from spec5_support import (
    seed_active_pack as _seed_active_pack,
    seed_provider as _seed_provider,
    seed_subject_curriculum as _seed_subject_curriculum,
)
from study_support import FakeStudyModel, parse_sse as _parse_sse

_OLD_CHECKED_AT = "2020-01-01T00:00:00Z"
_OLDER_CHECKED_AT = "2020-01-02T00:00:00Z"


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


def _load_gate_record(db_path: Path, session_id: str) -> dict[str, Any]:
    with closing(connect_db(db_path)) as con:
        row = con.execute(
            "SELECT data_json FROM sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
    assert row is not None
    data = load_json(row["data_json"], {})
    gate = data.get("readiness_gate")
    assert isinstance(gate, dict)
    return gate


def _set_gate_checked_at(db_path: Path, session_id: str, checked_at: str) -> None:
    with closing(connect_db(db_path)) as con:
        with con:
            row = con.execute(
                "SELECT data_json FROM sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
            assert row is not None
            data = load_json(row["data_json"], {})
            data["readiness_gate"]["checked_at"] = checked_at
            con.execute(
                "UPDATE sessions SET data_json = ? WHERE id = ?",
                (dump_json(data), session_id),
            )


def _set_active_pack_validity(db_path: Path, valid_until: str | None) -> None:
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute(
                "UPDATE knowledge_pack_revisions SET valid_until = ? WHERE pack_id = ?",
                (valid_until, "db.db.mvcc.pack"),
            )


def test_ready_open_checks_once_and_emits_neutral_success_once_across_turns_and_tool_loop(
    temp_db_paths: dict[str, Path],
) -> None:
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
        session_id = created.json()["id"]
        gate = _load_gate_record(db_path, session_id)
        assert gate["ready"] is True
        assert gate["target_subtopic_ids"] == ["db.mvcc"]
        assert gate["success_emitted"] is False
        _set_gate_checked_at(db_path, session_id, _OLD_CHECKED_AT)
        # Expire the pack after open: cached ready state must still govern later turns.
        _set_active_pack_validity(db_path, "2020-01-01")

        first = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Teach MVCC."},
        )
        assert first.status_code == 200, first.text
        first_events = _parse_sse(first.text)
        first_gates = _pack_gate_stages(first_events)
        assert len(first_gates) == 1
        assert first_gates[0]["status"] == "done"
        assert first_gates[0]["label"] == "Checking source material"
        assert "Knowledge Pack Gate" not in first.text
        assert len(_tutor_calls(fake)) == 2
        gate = _load_gate_record(db_path, session_id)
        assert gate["checked_at"] == _OLD_CHECKED_AT
        assert gate["success_emitted"] is True

        fake.scripted_tool_calls = []
        second = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Continue."},
        )
        assert second.status_code == 200, second.text
        second_events = _parse_sse(second.text)
        assert _pack_gate_stages(second_events) == []
        assert len(_tutor_calls(fake)) == 3
        gate = _load_gate_record(db_path, session_id)
        assert gate["checked_at"] == _OLD_CHECKED_AT
        assert gate["target_subtopic_ids"] == ["db.mvcc"]


def test_blocked_learn_open_is_neutral_no_llm_and_failures_emit_each_turn(
    temp_db_paths: dict[str, Path],
) -> None:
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
        assert fake.recorded_messages == []

        empty = _create_learn_session(client, targets=[])
        assert empty.status_code == 201, empty.text
        session_id = empty.json()["id"]
        gate = _load_gate_record(db_path, session_id)
        assert gate["ready"] is False
        assert gate["target_subtopic_ids"] == []
        assert gate["success_emitted"] is False
        _set_gate_checked_at(db_path, session_id, _OLD_CHECKED_AT)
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
        gate = _load_gate_record(db_path, session_id)
        assert gate["checked_at"] == _OLD_CHECKED_AT
        assert gate["success_emitted"] is False
        assert fake.recorded_messages == []


def test_resume_rechecks_gate_once_blocks_without_llm_and_reannounces_after_success(
    temp_db_paths: dict[str, Path],
) -> None:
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
        gate = _load_gate_record(db_path, session_id)
        assert gate["ready"] is True
        _set_gate_checked_at(db_path, session_id, _OLD_CHECKED_AT)
        _set_active_pack_validity(db_path, "2020-01-01")
        first = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Teach MVCC."},
        )
        assert first.status_code == 200, first.text
        assert len(_pack_gate_stages(_parse_sse(first.text))) == 1
        assert len(_tutor_calls(fake)) == 1
        gate = _load_gate_record(db_path, session_id)
        assert gate["ready"] is True
        assert gate["checked_at"] == _OLD_CHECKED_AT
        assert gate["success_emitted"] is True

        assert client.post(f"/api/sessions/{session_id}/pause").status_code == 200

        blocked = client.post(f"/api/sessions/{session_id}/resume")
        assert blocked.status_code == 409, blocked.text
        error = blocked.json()["error"]
        assert error["code"] == "pack_missing"
        assert "source material" in error["message"].lower()
        assert "research" in error["message"].lower()
        assert "Transactions" in error["message"]
        assert "Knowledge Pack" not in error["message"]
        assert len(_tutor_calls(fake)) == 1
        assert client.get(f"/api/sessions/{session_id}").json()["status"] == "paused"
        gate = _load_gate_record(db_path, session_id)
        assert gate["ready"] is False
        assert gate["success_emitted"] is False
        assert gate["checked_at"] != _OLD_CHECKED_AT

        _set_gate_checked_at(db_path, session_id, _OLDER_CHECKED_AT)
        _set_active_pack_validity(db_path, None)
        resumed = client.post(f"/api/sessions/{session_id}/resume")
        assert resumed.status_code == 200, resumed.text
        assert resumed.json()["status"] == "active"
        gate = _load_gate_record(db_path, session_id)
        assert gate["ready"] is True
        assert gate["success_emitted"] is False
        assert gate["checked_at"] != _OLDER_CHECKED_AT
        resumed_checked_at = gate["checked_at"]

        # Expire the pack again after resume: the new open cycle is cached.
        _set_active_pack_validity(db_path, "2020-01-01")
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
        gate = _load_gate_record(db_path, session_id)
        assert gate["checked_at"] == resumed_checked_at
        assert gate["success_emitted"] is True

        again = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "One more turn."},
        )
        assert again.status_code == 200, again.text
        assert _pack_gate_stages(_parse_sse(again.text)) == []
        assert len(_tutor_calls(fake)) == 3
        gate = _load_gate_record(db_path, session_id)
        assert gate["checked_at"] == resumed_checked_at


def test_cached_ready_gate_survives_app_reload_without_recheck_or_reannouncement(
    temp_db_paths: dict[str, Path],
) -> None:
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
        gate = _load_gate_record(db_path, session_id)
        assert gate["ready"] is True
        _set_gate_checked_at(db_path, session_id, _OLD_CHECKED_AT)
        _set_active_pack_validity(db_path, "2020-01-01")
        first = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Teach MVCC."},
        )
        assert first.status_code == 200, first.text
        assert len(_pack_gate_stages(_parse_sse(first.text))) == 1
        assert len(_tutor_calls(fake)) == 1
        gate = _load_gate_record(db_path, session_id)
        assert gate["checked_at"] == _OLD_CHECKED_AT
        assert gate["success_emitted"] is True

    reloaded = create_app()
    reloaded.state.model_factory = lambda provider, model_id, session_id=None: fake
    with TestClient(reloaded) as client2:
        second = client2.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Continue after reload."},
        )
        assert second.status_code == 200, second.text
        assert _pack_gate_stages(_parse_sse(second.text)) == []
        assert len(_tutor_calls(fake)) == 2
        gate = _load_gate_record(db_path, session_id)
        assert gate["checked_at"] == _OLD_CHECKED_AT
        assert gate["success_emitted"] is True
