"""HTTP/SSE lifecycle tests for frozen prefix identity and readiness gate open cycles."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.db import connect_db, dump_json, load_json, utc_now_iso
from app.domain.knowledge_packs import commit_research_batch
from app.main import create_app
from spec5_support import (
    seed_active_pack as _seed_active_pack,
    seed_provider as _seed_provider,
    seed_subject_curriculum as _seed_subject_curriculum,
)
from study_support import FakeStudyModel, parse_sse as _parse_sse

_OLD_CHECKED_AT = "2020-01-01T00:00:00Z"
_OLDER_CHECKED_AT = "2020-01-02T00:00:00Z"


def _create_session(
    client: TestClient,
    *,
    mode: str = "learn",
    targets: list[str] | None = None,
    session_id: str | None = None,
) -> Any:
    payload: dict[str, Any] = {
        "subject_id": "db",
        "mode": mode,
        "targets": ["db.mvcc"] if targets is None else targets,
        "provider_id": "openai",
        "model_id": "gpt-4o-mini",
    }
    if session_id is not None:
        payload["id"] = session_id
    return client.post("/api/sessions", json=payload)


def _session_data(db_path: Path, session_id: str) -> dict[str, Any]:
    with closing(connect_db(db_path)) as con:
        row = con.execute(
            "SELECT data_json FROM sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
    assert row is not None
    return load_json(row["data_json"], {})


def _set_session_data(db_path: Path, session_id: str, data: dict[str, Any]) -> None:
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute(
                "UPDATE sessions SET data_json = ? WHERE id = ?",
                (dump_json(data), session_id),
            )


def _set_gate_checked_at(db_path: Path, session_id: str, checked_at: str) -> None:
    data = _session_data(db_path, session_id)
    data["readiness_gate"]["checked_at"] = checked_at
    _set_session_data(db_path, session_id, data)


def _set_active_pack_validity(
    db_path: Path,
    valid_until: str | None,
    *,
    pack_id: str = "db.db.mvcc.pack",
) -> None:
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute(
                "UPDATE knowledge_pack_revisions SET valid_until = ? WHERE pack_id = ?",
                (valid_until, pack_id),
            )


def _add_btree_target_and_pack(client: TestClient, db_path: Path) -> None:
    resp = client.post(
        "/api/curriculum/subtopics",
        json={
            "id": "db.btree",
            "subject_id": "db",
            "topic_id": "db.tx",
            "title": "B-Tree Indexes",
            "description": "Ordered index structure.",
            "outcomes": {"interview_ready": "Explain B-tree search and splits."},
        },
    )
    assert resp.status_code == 201, resp.text
    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute(
                """
                INSERT OR IGNORE INTO sources (id, authority_type, evidence_quality, status, title, url, created_at, updated_at)
                VALUES ('src-pg-btree', 'primary_documentation', 'primary', 'active', 'PostgreSQL B-Tree Docs', 'https://www.postgresql.org/docs/current/btree.html', ?, ?)
                """,
                (now_iso, now_iso),
            )
            con.execute(
                "INSERT OR IGNORE INTO source_subjects (source_id, subject_id, position) VALUES ('src-pg-btree', 'db', 1)"
            )
        commit_research_batch(
            con,
            "db",
            packs=[
                {
                    "pack_id": "db.db.btree.pack",
                    "subtopic_id": "db.btree",
                    "title": "B-Tree Indexes",
                    "version_scope": "PostgreSQL 16",
                    "outcomes": {"interview_ready": "Explain B-tree search and splits."},
                    "sources": ["src-pg-btree"],
                    "claims": [
                        {
                            "claim_id": "c-btree",
                            "statement": "B-TREE_CLAIM leaves keep sorted keys.",
                            "claim_type": "mechanism",
                            "source_ids": ["src-pg-btree"],
                            "locators": [{"source_id": "src-pg-btree", "section": "11.2"}],
                        }
                    ],
                    "misconceptions": [],
                }
            ],
            author="test",
        )


def _tutor_calls(fake: FakeStudyModel, role: str) -> list[list[Any]]:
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


def test_patch_targets_rebuilds_prefix_and_checkpointed_graph_sends_new_target_identity(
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
        _add_btree_target_and_pack(client, db_path)

        created = _create_session(client)
        assert created.status_code == 201, created.text
        session_id = created.json()["id"]
        first = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Teach me MVCC."},
        )
        assert first.status_code == 200, first.text
        _parse_sse(first.text)
        first_prefix = str(_tutor_calls(fake, "learn")[0][0].content)
        assert "Target Subtopic: MVCC Isolation (db.mvcc)" in first_prefix
        assert "B-TREE_CLAIM" not in first_prefix

        patched = client.patch(
            f"/api/sessions/{session_id}",
            json={"targets": ["db.btree"]},
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["targets"] == ["db.btree"]
        data = _session_data(db_path, session_id)
        stored = data["frozen_session_prefix"]
        assert stored["mode"] == "learn"
        assert stored["target_subtopic_ids"] == ["db.btree"]
        assert "Target Subtopic: B-Tree Indexes (db.btree)" in stored["text"]
        assert "B-TREE_CLAIM" in stored["text"]
        assert "MVCC keeps row versions" not in stored["text"]
        gate = data["readiness_gate"]
        assert gate["target_subtopic_ids"] == ["db.btree"]
        assert gate["ready"] is True
        assert gate["success_emitted"] is False

    # Reload against the same temporary SQLite/checkpoint files: the old
    # checkpointed frozen_prefix for db.mvcc must not win over the new identity.
    app2 = create_app()
    app2.state.model_factory = lambda provider, model_id, session_id=None: fake
    with TestClient(app2) as client2:
        second = client2.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Teach me B-trees."},
        )
        assert second.status_code == 200, second.text
        events = _parse_sse(second.text)
        assert len(_pack_gate_stages(events)) == 1
        second_prefix = str(_tutor_calls(fake, "learn")[-1][0].content)
        assert second_prefix == stored["text"]
        assert "Target Subtopic: B-Tree Indexes (db.btree)" in second_prefix
        assert "B-TREE_CLAIM" in second_prefix
        assert "MVCC keeps row versions" not in second_prefix

        fake.scripted_tool_calls = []
        third = client2.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Continue B-trees."},
        )
        assert third.status_code == 200, third.text
        assert _pack_gate_stages(_parse_sse(third.text)) == []
        assert str(_tutor_calls(fake, "learn")[-1][0].content) == stored["text"]


def test_patch_mode_switches_mandate_and_preserves_prefix_for_unrelated_updates(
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

        created = _create_session(client)
        assert created.status_code == 201, created.text
        session_id = created.json()["id"]
        first = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Teach me MVCC."},
        )
        assert first.status_code == 200, first.text
        _parse_sse(first.text)
        learn_prefix = str(_tutor_calls(fake, "learn")[0][0].content)
        stored_learn = _session_data(db_path, session_id)["frozen_session_prefix"]
        assert stored_learn["text"] == learn_prefix
        assert stored_learn["mode"] == "learn"

        # Ordinary provider/model/summary updates preserve the exact frozen prefix.
        stable = client.patch(
            f"/api/sessions/{session_id}",
            json={"summary": "Covered MVCC basics", "model_id": "gpt-4o"},
        )
        assert stable.status_code == 200, stable.text
        preserved = _session_data(db_path, session_id)["frozen_session_prefix"]
        assert preserved == stored_learn

        next_turn = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Continue MVCC."},
        )
        assert next_turn.status_code == 200, next_turn.text
        _parse_sse(next_turn.text)
        assert str(_tutor_calls(fake, "learn")[-1][0].content) == learn_prefix

        switched = client.patch(
            f"/api/sessions/{session_id}",
            json={"mode": "revise"},
        )
        assert switched.status_code == 200, switched.text
        assert switched.json()["mode"] == "revise"
        revise_data = _session_data(db_path, session_id)
        revise_stored = revise_data["frozen_session_prefix"]
        assert revise_stored["mode"] == "revise"
        assert revise_stored["target_subtopic_ids"] == ["db.mvcc"]
        assert "You are the `revise`" in revise_stored["text"]
        assert "You are the `learn`" not in revise_stored["text"]
        assert "readiness_gate" not in revise_data

        revise_turn = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Refresh MVCC."},
        )
        assert revise_turn.status_code == 200, revise_turn.text
        _parse_sse(revise_turn.text)
        revise_prefix = str(_tutor_calls(fake, "revise")[-1][0].content)
        assert revise_prefix == revise_stored["text"]
        assert "You are the `revise`" in revise_prefix
        assert "You are the `learn`" not in revise_prefix

        back = client.patch(f"/api/sessions/{session_id}", json={"mode": "learn"})
        assert back.status_code == 200, back.text
        learn_again = _session_data(db_path, session_id)
        assert learn_again["frozen_session_prefix"]["mode"] == "learn"
        assert "You are the `learn`" in learn_again["frozen_session_prefix"]["text"]
        assert learn_again["readiness_gate"]["target_subtopic_ids"] == ["db.mvcc"]
        assert learn_again["readiness_gate"]["success_emitted"] is False

        back_turn = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Back to teaching MVCC."},
        )
        assert back_turn.status_code == 200, back_turn.text
        events = _parse_sse(back_turn.text)
        assert len(_pack_gate_stages(events)) == 1
        back_prefix = str(_tutor_calls(fake, "learn")[-1][0].content)
        assert back_prefix == learn_again["frozen_session_prefix"]["text"]


def test_create_dedupe_open_rechecks_gate_blocks_and_resets_success_once(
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
        created = _create_session(client)
        assert created.status_code == 201, created.text
        session_id = created.json()["id"]
        original_prefix = _session_data(db_path, session_id)["frozen_session_prefix"]
        _set_gate_checked_at(db_path, session_id, _OLD_CHECKED_AT)

        # Expire the pack, then reopen via POST dedupe: it must re-check and block.
        _set_active_pack_validity(db_path, "2020-01-01")
        blocked = _create_session(client)
        assert blocked.status_code == 409, blocked.text
        error = blocked.json()["error"]
        assert error["code"] == "pack_missing"
        assert "source material" in error["message"].lower()
        assert "Knowledge Pack" not in error["message"]
        assert fake.recorded_messages == []
        blocked_data = _session_data(db_path, session_id)
        assert blocked_data["readiness_gate"]["ready"] is False
        assert blocked_data["readiness_gate"]["success_emitted"] is False
        assert blocked_data["readiness_gate"]["checked_at"] != _OLD_CHECKED_AT
        assert blocked_data["frozen_session_prefix"] == original_prefix

        # Restore the pack: reopen checks fresh ready state and resets success.
        _set_active_pack_validity(db_path, None)
        _set_gate_checked_at(db_path, session_id, _OLDER_CHECKED_AT)
        reopened = _create_session(client)
        assert reopened.status_code == 200, reopened.text
        assert reopened.json()["id"] == session_id
        reopened_data = _session_data(db_path, session_id)
        assert reopened_data["frozen_session_prefix"] == original_prefix
        gate = reopened_data["readiness_gate"]
        assert gate["ready"] is True
        assert gate["success_emitted"] is False
        assert gate["checked_at"] != _OLDER_CHECKED_AT
        reopened_checked_at = gate["checked_at"]

        # Cached for the open cycle: announce success exactly once across turns.
        first = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Teach MVCC."},
        )
        assert first.status_code == 200, first.text
        first_events = _parse_sse(first.text)
        gates = _pack_gate_stages(first_events)
        assert len(gates) == 1
        assert gates[0]["status"] == "done"
        assert gates[0]["label"] == "Checking source material"
        assert str(_tutor_calls(fake, "learn")[-1][0].content) == original_prefix["text"]
        gate = _session_data(db_path, session_id)["readiness_gate"]
        assert gate["checked_at"] == reopened_checked_at
        assert gate["success_emitted"] is True

        fake.scripted_tool_calls = []
        second = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Continue."},
        )
        assert second.status_code == 200, second.text
        assert _pack_gate_stages(_parse_sse(second.text)) == []
        assert _session_data(db_path, session_id)["readiness_gate"]["checked_at"] == reopened_checked_at

        # Another explicit open cycle re-checks once and re-announces once.
        reopen_again = _create_session(client)
        assert reopen_again.status_code == 200, reopen_again.text
        assert _session_data(db_path, session_id)["readiness_gate"]["success_emitted"] is False
        assert _session_data(db_path, session_id)["frozen_session_prefix"] == original_prefix
        third = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Again."},
        )
        assert third.status_code == 200, third.text
        assert len(_pack_gate_stages(_parse_sse(third.text))) == 1


def test_per_turn_target_override_updates_identity_and_keeps_open_gate_cached(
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
        _add_btree_target_and_pack(client, db_path)
        created = _create_session(client)
        assert created.status_code == 201, created.text
        session_id = created.json()["id"]
        _set_gate_checked_at(db_path, session_id, _OLD_CHECKED_AT)

        override = client.post(
            "/api/chat/stream",
            json={
                "session_id": session_id,
                "message": "Teach me B-trees instead.",
                "subtopic_ids": ["db.btree"],
            },
        )
        assert override.status_code == 200, override.text
        events = _parse_sse(override.text)
        gates = _pack_gate_stages(events)
        assert len(gates) == 1
        assert gates[0]["status"] == "done"
        assert client.get(f"/api/sessions/{session_id}").json()["targets"] == ["db.btree"]
        updated_data = _session_data(db_path, session_id)
        stored = updated_data["frozen_session_prefix"]
        assert stored["mode"] == "learn"
        assert stored["target_subtopic_ids"] == ["db.btree"]
        assert "Target Subtopic: B-Tree Indexes (db.btree)" in stored["text"]
        assert "B-TREE_CLAIM" in stored["text"]
        assert "MVCC keeps row versions" not in stored["text"]
        assert str(_tutor_calls(fake, "learn")[-1][0].content) == stored["text"]
        gate = updated_data["readiness_gate"]
        assert gate["target_subtopic_ids"] == ["db.btree"]
        assert gate["ready"] is True
        assert gate["success_emitted"] is True
        assert gate["checked_at"] != _OLD_CHECKED_AT
        cycle_checked_at = gate["checked_at"]

        # Later normal turns use the updated identity and keep the same cached gate.
        second = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Continue B-trees."},
        )
        assert second.status_code == 200, second.text
        assert _pack_gate_stages(_parse_sse(second.text)) == []
        after = _session_data(db_path, session_id)
        assert after["readiness_gate"]["checked_at"] == cycle_checked_at
        assert after["frozen_session_prefix"] == stored
        assert str(_tutor_calls(fake, "learn")[-1][0].content) == stored["text"]


def test_invalid_target_on_open_and_update_returns_400_invalid_target(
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

        bad_open = _create_session(client, targets=["db.nope"])
        assert bad_open.status_code == 400, bad_open.text
        error = bad_open.json()["error"]
        assert error["code"] == "INVALID_TARGET"
        assert error["field"] == "targets"
        assert "db.nope" in error["message"]

        created = _create_session(client, mode="study", targets=["db.mvcc"])
        assert created.status_code == 201, created.text
        session_id = created.json()["id"]
        before = _session_data(db_path, session_id)

        bad_switch = client.patch(
            f"/api/sessions/{session_id}",
            json={"mode": "learn", "targets": ["db.nope"]},
        )
        assert bad_switch.status_code == 400, bad_switch.text
        assert bad_switch.json()["error"]["code"] == "INVALID_TARGET"
        assert bad_switch.json()["error"]["field"] == "targets"

        unchanged = client.get(f"/api/sessions/{session_id}").json()
        assert unchanged["mode"] == "study"
        assert unchanged["targets"] == ["db.mvcc"]
        after = _session_data(db_path, session_id)
        assert after.get("frozen_session_prefix") == before.get("frozen_session_prefix")
        assert after.get("readiness_gate") == before.get("readiness_gate")

        learn = _create_session(client)
        assert learn.status_code == 201, learn.text
        learn_id = learn.json()["id"]
        learn_before = _session_data(db_path, learn_id)
        bad_update_targets = client.patch(
            f"/api/sessions/{learn_id}",
            json={"targets": ["db.nope"]},
        )
        assert bad_update_targets.status_code == 400, bad_update_targets.text
        assert bad_update_targets.json()["error"]["code"] == "INVALID_TARGET"
        assert bad_update_targets.json()["error"]["field"] == "targets"
        assert client.get(f"/api/sessions/{learn_id}").json()["targets"] == ["db.mvcc"]
        update_path = client.post(
            "/api/chat/stream",
            json={
                "session_id": learn_id,
                "message": "Teach a nonexistent target.",
                "subtopic_ids": ["db.nope"],
            },
        )
        assert update_path.status_code == 400, update_path.text
        assert update_path.json()["error"]["code"] == "INVALID_TARGET"
        assert client.get(f"/api/sessions/{learn_id}").json()["targets"] == ["db.mvcc"]
        assert _session_data(db_path, learn_id)["frozen_session_prefix"] == learn_before["frozen_session_prefix"]
        assert _session_data(db_path, learn_id)["readiness_gate"] == learn_before["readiness_gate"]
        assert fake.recorded_messages == []
