"""Public Knowledge Pack freshness, readiness, and restore regressions."""

from contextlib import closing
import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.db import connect_db
from app.main import create_app
from test_research_gate_and_graph import (
    _FakeResearchChatModel,
    _make_research_transport,
    _parse_sse,
    _sample_pack,
    _seed_provider_and_search,
    _seed_source,
    _seed_subject_with_topic,
)


TARGET = "cn.foundations.models"
SUBJECT_URL = "/api/subjects/cn"
PACK_URL = f"{SUBJECT_URL}/knowledge-packs/{TARGET}"
SOURCE_URL = f"{SUBJECT_URL}/sources/CNP3"


def _assert_readiness(client: TestClient, ready: bool) -> None:
    detail = client.get(PACK_URL).json()
    summary = client.get(f"{SUBJECT_URL}/knowledge-packs").json()
    item = next(item for item in summary["items"] if item["subtopic_id"] == TARGET)
    readiness = client.get(f"{SUBJECT_URL}/readiness", params={"target": TARGET}).json()
    assert readiness["ready"] is ready, readiness
    assert item["has_active_pack"] is ready, item
    assert summary["packed_count"] == int(ready)
    assert item["status"] == detail["status"] == ("active" if ready else "stale")
    if not ready:
        blocked = client.post("/api/sessions", json={"subject_id": "cn", "mode": "learn", "targets": [TARGET]})
        assert blocked.status_code == 409, blocked.text
        assert blocked.json()["error"]["code"] == "pack_missing"


def test_manual_approval_loses_readiness_and_restore_when_curriculum_changes(
    temp_db_paths: dict[str, Path],
) -> None:
    with TestClient(create_app()) as client:
        _seed_subject_with_topic(client)
        _seed_source(client)
        first = client.put(PACK_URL, json=_sample_pack(TARGET))
        assert first.status_code == 200, first.text
        assert first.json()["approval"]["actor"] == "user:manual-edit"
        second = client.put(PACK_URL, json=_sample_pack(TARGET, title="Updated approval"))
        assert second.status_code == 200, second.text
        assert second.json()["revisions"][1]["restorable"] is True
        _assert_readiness(client, True)

        changed = client.patch(f"/api/curriculum/subtopics/{TARGET}", json={"title": "New scope"})
        assert changed.status_code == 200, changed.text
        _assert_readiness(client, False)
        detail = client.get(PACK_URL).json()
        assert detail["stale_reason"] == "Curriculum scope has changed."
        assert detail["approval"] == second.json()["approval"]
        assert detail["revisions"][1]["restorable"] is False

        restore = client.post(f"{PACK_URL}/revisions/1/restore", json={"expected_revision": 2})
        assert restore.status_code == 409, restore.text
        assert restore.json()["error"]["code"] == "PACK_RESTORE_UNAVAILABLE"
        assert client.get(PACK_URL).json()["latest_revision"] == 2


@pytest.mark.parametrize("legacy", [False, True], ids=["manual", "legacy"])
@pytest.mark.parametrize("restored_before_change", [False, True], ids=["as-saved", "restored"])
def test_approved_revisions_cannot_restore_after_a_grounding_source_changes(
    temp_db_paths: dict[str, Path], legacy: bool, restored_before_change: bool,
) -> None:
    with TestClient(create_app()) as client:
        _seed_subject_with_topic(client)
        _seed_source(client)
        first = client.put(PACK_URL, json=_sample_pack(TARGET))
        assert first.status_code == 200, first.text
        second = client.put(PACK_URL, json=_sample_pack(TARGET, title="Updated approval"))
        assert second.status_code == 200, second.text
        if legacy:
            # Recreate the persisted format from pre-verification Research.
            with closing(connect_db(temp_db_paths["workbench_db"])) as con, con:
                row = con.execute("SELECT url, status, updated_at FROM sources WHERE id = 'CNP3'").fetchone()
                old_material = f"CNP3|{row['url']}||{row['status']}|{row['updated_at']}"
                con.execute(
                    """UPDATE knowledge_pack_revisions SET curriculum_fingerprint = NULL, source_checksums_json = ?""",
                    (json.dumps({"CNP3": hashlib.sha256(old_material.encode()).hexdigest()}),),
                )
                con.execute("UPDATE knowledge_pack_reviews SET reviewer_identity = 'user:workbench'")

        _assert_readiness(client, True)
        before = client.get(PACK_URL).json()
        assert before["revisions"][1]["restorable"] is True
        assert before["approval"]["actor"] == ("user:workbench" if legacy else "user:manual-edit")
        restore_url = f"{PACK_URL}/revisions/1/restore"
        active = 2
        if restored_before_change:
            restored = client.post(restore_url, json={"expected_revision": active})
            assert restored.status_code == 200, restored.text
            assert restored.json()["approval"] == before["approval"]
            assert restored.json()["verification"] is None
            active = 3

        changed = client.patch(SOURCE_URL, json={"url": "https://example.org/replacement"})
        assert changed.status_code == 200, changed.text
        _assert_readiness(client, False)
        detail = client.get(PACK_URL).json()
        assert detail["stale_reason"] == "A cited source changed or is no longer available."
        assert detail["revisions"][-1]["restorable"] is False
        restore = client.post(restore_url, json={"expected_revision": active})
        assert restore.status_code == 409, restore.text
        assert restore.json()["error"]["code"] == "PACK_RESTORE_UNAVAILABLE"
        assert client.get(PACK_URL).json()["latest_revision"] == active


def test_restore_missing_revision_leaves_active_revision_intact(temp_db_paths: dict[str, Path]) -> None:
    with TestClient(create_app()) as client:
        _seed_subject_with_topic(client)
        _seed_source(client)
        saved = client.put(PACK_URL, json=_sample_pack(TARGET))
        assert saved.status_code == 200, saved.text

        missing = client.post(f"{PACK_URL}/revisions/99/restore", json={"expected_revision": 1})
        assert missing.status_code == 404, missing.text
        assert missing.json()["error"]["code"] == "PACK_REVISION_NOT_FOUND"
        assert client.get(PACK_URL).json() == saved.json()


@pytest.mark.parametrize("condition", ["expired", "source_changed"])
def test_research_activation_leaves_no_revision_for_expired_or_changed_evidence(
    temp_db_paths: dict[str, Path], condition: str,
) -> None:
    draft = _sample_pack(TARGET)
    if condition == "expired":
        draft["valid_until"] = "2000-01-01"
    app = create_app()
    app.state.http_transport = _make_research_transport()
    app.state.model_factory = lambda *args, **kwargs: _FakeResearchChatModel(
        response_text=json.dumps({"packs": [draft]}),
    )
    with TestClient(app) as client:
        _seed_subject_with_topic(client)
        _seed_source(client)
        _seed_provider_and_search(client)
        if condition == "source_changed":
            saved = client.put(PACK_URL, json=_sample_pack(TARGET, title="Protected approval"))
            assert saved.status_code == 200, saved.text
        session = client.post("/api/sessions", json={
            "subject_id": "cn", "mode": "research", "targets": [TARGET],
            "provider_id": "openai", "model_id": "gpt-4o-mini",
        })
        assert session.status_code == 201, session.text
        sid = session.json()["id"]
        response = client.post("/api/chat/stream", json={"session_id": sid, "message": "Research reference models."})
        assert response.status_code == 200, response.text
        if condition == "source_changed":
            conflict = next(data["payload"] for event, data in _parse_sse(response.text) if event == "interrupt")
            assert conflict["kind"] == "research_activation_conflict"
            changed = client.patch(SOURCE_URL, json={"url": "https://example.org/changed-during-research"})
            assert changed.status_code == 200, changed.text
            response = client.post("/api/chat/resume", json={
                "session_id": sid, "expected_progress": conflict["expected_progress"], "value": "replace",
            })
            assert response.status_code == 200, response.text
            reason = "A registered source changed during Research."
            detail = client.get(PACK_URL).json()
            assert detail["latest_revision"] == 1
            assert detail["approval"] == saved.json()["approval"]
        else:
            reason = "A drafted Knowledge Pack has already expired."
            assert client.get(PACK_URL).status_code == 404

        assert f"{reason} No Knowledge Packs were saved." in response.text
        turns = client.get(f"/api/sessions/{sid}/turns").json()
        activation = next(task for task in turns["progress"]["tasks"] if task["id"] == "activate")
        assert activation["status"] == "blocked"
        assert activation["reason"] == reason
        assert client.get(f"{SUBJECT_URL}/knowledge-packs").json()["packed_count"] == 0
