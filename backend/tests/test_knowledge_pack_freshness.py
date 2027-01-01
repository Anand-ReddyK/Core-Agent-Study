"""Public Knowledge Pack freshness, readiness, and restore regressions."""

from contextlib import closing
import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.db import MIGRATIONS, connect_db, set_utc_clock
from app.main import create_app
from study_support import FakeStudyModel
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


def _write_v15_packs(db_path: Path, *, extra_locator: bool = False, source_state: str = "current") -> None:
    """Use v15 tables and the values produced by its Research pack writer."""
    now = "2026-12-01T00:00:00Z"
    with closing(connect_db(db_path)) as con, con:
        for version, name, sql in MIGRATIONS[:15]:
            con.executescript(sql)
            con.execute("INSERT INTO schema_migrations VALUES (?, ?, ?)", (version, name, now))
        con.execute(
            "INSERT INTO subjects (id, title, created_at, updated_at) VALUES ('cn', 'CN', ?, ?)",
            (now, now),
        )
        con.execute(
            """INSERT INTO topics (id, subject_id, title, created_at, updated_at)
               VALUES ('cn.foundations', 'cn', 'Foundations', ?, ?)""",
            (now, now),
        )
        con.execute(
            """INSERT INTO subtopics (id, subject_id, topic_id, title, created_at, updated_at)
               VALUES (?, 'cn', 'cn.foundations', 'OSI & TCP/IP Models', ?, ?)""",
            (TARGET, now, now),
        )
        first = _sample_pack(TARGET)
        source_url = first["claims"][0]["locators"][0]["url"]
        sources = {"CNP3": source_url}
        if extra_locator:
            sources["ANNEX"] = "https://example.org/annex"
            first["claims"][0]["locators"].append({"source_id": "ANNEX", "section": "Appendix"})
        for source_id, url in sources.items():
            con.execute(
                """INSERT INTO sources (id, authority_type, evidence_quality, url, created_at, updated_at)
                   VALUES (?, 'authoritative_textbook', 'primary', ?, ?, ?)""",
                (source_id, url, now, now),
            )
            con.execute("INSERT INTO source_subjects (source_id, subject_id) VALUES (?, 'cn')", (source_id,))
        con.execute(
            """INSERT INTO knowledge_packs (
                   pack_id, subject_id, subtopic_id, active_revision, latest_revision, status, created_at, updated_at
               ) VALUES (?, 'cn', ?, 2, 2, 'active', ?, ?)""",
            (TARGET, TARGET, now, now),
        )
        checksum = hashlib.sha256(f"CNP3|{source_url}||active|{now}".encode()).hexdigest()
        checksums = {} if source_state == "missing_checksum" else {"CNP3": checksum}
        for revision, title, status in [(1, first["title"], "superseded"), (2, "Updated approval", "active")]:
            reviewed_at = f"2026-12-01T00:00:0{revision}Z"
            content = {
                **{key: value for key, value in first.items() if key != "subtopic_id"},
                "schema_version": 1, "target": TARGET, "title": title,
            }
            canonical = json.dumps(content, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
            digest = hashlib.sha256(canonical.encode()).hexdigest()
            payload = {
                **content, "subtopic_id": TARGET, "pack_id": TARGET,
                "revision": revision, "author": "agent:research",
            }
            con.execute(
                """INSERT INTO knowledge_pack_revisions (
                       pack_id, revision, revision_id, subtopic_id, content_digest, status,
                       author, created_at, reviewed_at, published_at, source_checksums_json, data_json
                   ) VALUES (?, ?, ?, ?, ?, ?, 'agent:research', ?, ?, ?, ?, ?)""",
                (TARGET, revision, f"{TARGET}@r{revision}", TARGET, digest, status,
                 now, reviewed_at, now, json.dumps(checksums), json.dumps(payload)),
            )
            con.execute(
                """INSERT INTO knowledge_pack_reviews (
                       review_id, pack_id, revision, content_digest, reviewer_identity, reviewer_kind,
                       fresh_context, decision, reviewed_at, created_at
                   ) VALUES (?, ?, ?, ?, 'user:workbench', 'human', 1, 'approved', ?, ?)""",
                (f"review-{revision}", TARGET, revision, digest, reviewed_at, now),
            )
        if source_state == "changed":
            con.execute("UPDATE sources SET url = 'https://example.org/pre-upgrade' WHERE id = 'CNP3'")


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
    if legacy:
        _write_v15_packs(temp_db_paths["workbench_db"])
        revision_one_approval = {
            "actor": "user:workbench", "kind": "human", "reviewed_at": "2026-12-01T00:00:01Z",
        }
        revision_two_approval = {
            "actor": "user:workbench", "kind": "human", "reviewed_at": "2026-12-01T00:00:02Z",
        }
    now = "2027-01-01T12:00:00Z"
    set_utc_clock(lambda: now)
    try:
        with TestClient(create_app()) as client:
            if not legacy:
                _seed_subject_with_topic(client)
                _seed_source(client)
                first = client.put(PACK_URL, json=_sample_pack(TARGET))
                assert first.status_code == 200, first.text
                revision_one_approval = first.json()["approval"]
                now = "2027-01-01T12:00:01Z"
                second = client.put(PACK_URL, json=_sample_pack(TARGET, title="Updated approval"))
                assert second.status_code == 200, second.text
                revision_two_approval = second.json()["approval"]

            _assert_readiness(client, True)
            before = client.get(PACK_URL).json()
            assert before["revisions"][1]["restorable"] is True
            assert before["approval"] == revision_two_approval
            assert before["approval"]["actor"] == ("user:workbench" if legacy else "user:manual-edit")
            assert before["approval"]["reviewed_at"] != revision_one_approval["reviewed_at"]
            restore_url = f"{PACK_URL}/revisions/1/restore"
            active = 2
            if restored_before_change:
                restored = client.post(restore_url, json={"expected_revision": active})
                assert restored.status_code == 200, restored.text
                assert restored.json()["approval"] == revision_one_approval
                assert restored.json()["approval"] != before["approval"]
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
    finally:
        set_utc_clock(None)


def test_v15_approved_pack_uses_upgrade_curriculum_for_learn_and_restore(
    temp_db_paths: dict[str, Path],
) -> None:
    _write_v15_packs(temp_db_paths["workbench_db"])
    with TestClient(create_app()) as client:
        _assert_readiness(client, True)
        before = client.get(PACK_URL).json()
        assert before["revisions"][1]["restorable"] is True
        assert before["verification"] is None
        _seed_provider_and_search(client)
        session = client.post("/api/sessions", json={
            "subject_id": "cn", "mode": "learn", "targets": [TARGET],
            "provider_id": "openai", "model_id": "gpt-4o-mini",
        })
        assert session.status_code == 201, session.text
        session_id = session.json()["id"]
        changed = client.patch(f"/api/curriculum/subtopics/{TARGET}", json={"title": "New scope"})
        assert changed.status_code == 200, changed.text

    # Restart before the first post-edit read; startup must not reset the baseline.
    app = create_app()
    model = FakeStudyModel()
    app.state.model_factory = lambda *args, **kwargs: model
    with TestClient(app) as client:
        _assert_readiness(client, False)
        after = client.get(PACK_URL).json()
        assert after["stale_reason"] == "Curriculum scope has changed."
        assert after["approval"] == before["approval"]
        assert after["content_digest"] == before["content_digest"]
        assert after["revisions"][1]["restorable"] is False
        restored = client.post(f"{PACK_URL}/revisions/1/restore", json={"expected_revision": 2})
        assert restored.status_code == 409, restored.text
        assert restored.json()["error"]["code"] == "PACK_RESTORE_UNAVAILABLE"
        assert client.get(PACK_URL).json()["latest_revision"] == 2
        stream = client.post("/api/chat/stream", json={"session_id": session_id, "message": "Teach me the layers."})
        assert stream.status_code == 200, stream.text
        done = next(data for name, data in _parse_sse(stream.text) if name == "done")
        assert done["run_envelope"]["status"] == "blocked"
        assert done["run_envelope"]["status_detail"] == "pack_missing"
        assert not model.recorded_messages


@pytest.mark.parametrize(("source_state", "ready"), [("current", True), ("changed", False), ("missing_checksum", False)])
def test_v15_checksum_keys_cover_pack_sources_but_not_locator_only_sources(
    temp_db_paths: dict[str, Path], source_state: str, ready: bool,
) -> None:
    _write_v15_packs(temp_db_paths["workbench_db"], extra_locator=True, source_state=source_state)
    with TestClient(create_app()) as client:
        _assert_readiness(client, ready)
        detail = client.get(PACK_URL).json()
        assert detail["revisions"][1]["restorable"] is False
        if not ready:
            assert detail["stale_reason"] == "A cited source changed or is no longer available."


@pytest.mark.parametrize(
    ("change_url", "change", "stale_reason"),
    [
        (SOURCE_URL, {"url": "https://example.org/replacement"}, "A cited source changed or is no longer available."),
        (f"/api/curriculum/subtopics/{TARGET}", {"title": "New scope"}, "Curriculum scope has changed."),
    ],
    ids=["source", "curriculum"],
)
def test_v16_approvals_allow_learn_and_restore_until_evidence_changes(
    temp_db_paths: dict[str, Path], change_url: str, change: dict[str, str], stale_reason: str,
) -> None:
    fixture = Path(__file__).with_name("fixtures") / "v16_approved_packs.sql"
    with closing(connect_db(temp_db_paths["workbench_db"])) as con, con:
        for version, name, sql in MIGRATIONS[:16]:
            con.executescript(sql)
            con.execute("INSERT INTO schema_migrations VALUES (?, ?, ?)", (version, name, "2027-01-01T00:00:00Z"))
        con.executescript(fixture.read_text(encoding="utf-8"))

    app = create_app()
    model = FakeStudyModel()
    app.state.model_factory = lambda *args, **kwargs: model
    with TestClient(app) as client:
        _assert_readiness(client, True)
        before = client.get(PACK_URL).json()
        assert before["active_revision"] == 3
        assert before["restored_from_revision"] == 1
        assert before["revisions"][1]["restorable"] is True
        assert before["approval"]["actor"] == "user:manual-edit"
        assert before["verification"] is None
        _seed_provider_and_search(client)
        session = client.post("/api/sessions", json={
            "subject_id": "cn", "mode": "learn", "targets": [TARGET],
            "provider_id": "openai", "model_id": "gpt-4o-mini",
        })
        assert session.status_code == 201, session.text
        stream = client.post("/api/chat/stream", json={
            "session_id": session.json()["id"], "message": "Teach me the layers.",
        })
        assert stream.status_code == 200, stream.text
        assert model.reply_text in stream.text
        assert model.recorded_messages

        restored = client.post(f"{PACK_URL}/revisions/2/restore", json={"expected_revision": 3})
        assert restored.status_code == 200, restored.text
        restored_pack = restored.json()
        assert restored_pack["active_revision"] == 4
        assert restored_pack["restored_from_revision"] == 2
        assert restored_pack["pack"]["title"] == "Updated approval"
        assert restored_pack["content_digest"] == before["revisions"][1]["content_digest"]
        assert restored_pack["approval"]["actor"] == "user:manual-edit"
        assert restored_pack["verification"] is None
        _assert_readiness(client, True)

        changed = client.patch(change_url, json=change)
        assert changed.status_code == 200, changed.text
        _assert_readiness(client, False)
        after = client.get(PACK_URL).json()
        assert after["stale_reason"] == stale_reason
        assert after["approval"] == restored_pack["approval"]
        for revision in (2, 3):
            refused = client.post(f"{PACK_URL}/revisions/{revision}/restore", json={"expected_revision": 4})
            assert refused.status_code == 409, refused.text
            assert refused.json()["error"]["code"] == "PACK_RESTORE_UNAVAILABLE"
        assert client.get(PACK_URL).json()["latest_revision"] == 4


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
