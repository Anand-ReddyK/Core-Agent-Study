"""HTTP regression tests for the teach-aligned Mission model (#87)."""

from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.db import connect_db
from app.main import create_app


def _client() -> TestClient:
    return TestClient(create_app())


def _seed_subject(client: TestClient) -> dict:
    response = client.post(
        "/api/subjects",
        json={
            "id": "db",
            "title": "Databases",
            "description": "Database internals",
            "goal": {
                "purpose": "Be ready for backend systems interviews",
                "urgency": "high",
                "target_depth": "deep",
                "target_date": "2027-02-01",
                "coaching_profile": "direct and rigorous",
                "legacy_default_target": "safe",
            },
            "cadence": {"frequency": "weekly", "target_session_minutes": 45},
            "milestones": [{"id": "ready", "label": "Interview Ready", "default_level": 2.5}],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_mission_fields_render_canonical_markdown_and_export(temp_db_paths: dict[str, Path]) -> None:
    with _client() as client:
        created = _seed_subject(client)
        goal = created["goal"]
        assert goal["purpose"] == "Be ready for backend systems interviews"
        assert goal["why"] == "Be ready for backend systems interviews"
        assert goal["success_looks_like"] == []
        assert goal["constraints"] == []
        assert goal["out_of_scope"] == []
        assert "Mission" in created["mission_markdown"]
        assert "Be ready for backend systems interviews" in created["mission_markdown"]

        fetched = client.get("/api/subjects/db/mission")
        assert fetched.status_code == 200, fetched.text
        body = fetched.json()
        assert body["subject_id"] == "db"
        assert body["mission"]["why"] == "Be ready for backend systems interviews"
        assert body["goal"]["purpose"] == "Be ready for backend systems interviews"
        assert body["markdown"] == body["mission_markdown"]
        assert "# Mission" in body["markdown"]
        assert "## Why" in body["markdown"]

        exported = client.get("/api/subjects/db/mission?format=markdown")
        assert exported.status_code == 200
        assert exported.headers["content-type"].startswith("text/markdown")
        assert "# Mission" in exported.text

        updated = client.patch(
            "/api/subjects/db/mission",
            json={
                "mission": {
                    "why": "Design reliable transactional storage",
                    "success_looks_like": [
                        "Explain MVCC isolation and write skew",
                        "Implement a working B-tree page split",
                    ],
                    "constraints": ["Study 30 minutes on weekdays"],
                    "out_of_scope": ["Distributed consensus internals"],
                },
                "confirm": True,
            },
        )
        assert updated.status_code == 200, updated.text
        updated_body = updated.json()
        mission = updated_body["mission"]
        assert mission["why"] == "Design reliable transactional storage"
        assert mission["purpose"] == "Design reliable transactional storage"
        assert mission["success_looks_like"] == [
            "Explain MVCC isolation and write skew",
            "Implement a working B-tree page split",
        ]
        assert mission["constraints"] == ["Study 30 minutes on weekdays"]
        assert mission["out_of_scope"] == ["Distributed consensus internals"]
        # Legacy scheduling fields and Subject metadata survive Mission changes.
        assert mission["urgency"] == "high"
        assert mission["target_depth"] == "deep"
        assert mission["target_date"] == "2027-02-01"
        assert mission["coaching_profile"] == "direct and rigorous"
        assert mission["legacy_default_target"] == "safe"
        markdown = updated_body["markdown"]
        assert "# Mission" in markdown
        assert "## Why\nDesign reliable transactional storage" in markdown
        assert "## Success looks like\n- Explain MVCC isolation and write skew" in markdown
        assert "## Constraints\n- Study 30 minutes on weekdays" in markdown
        assert "## Out of scope\n- Distributed consensus internals" in markdown
        subject = client.get("/api/subjects/db").json()
        assert subject["cadence"]["target_session_minutes"] == 45
        assert subject["milestones"][0]["label"] == "Interview Ready"


def test_nested_mission_patch_preserves_omitted_fields_and_explicit_clear(
    temp_db_paths: dict[str, Path],
) -> None:
    with _client() as client:
        _seed_subject(client)
        created = client.patch(
            "/api/subjects/db/mission",
            json={
                "mission": {
                    "why": "Design reliable transactional storage",
                    "success_looks_like": ["Explain MVCC isolation"],
                    "constraints": ["Study 30 minutes on weekdays"],
                    "out_of_scope": ["Distributed consensus internals"],
                },
                "confirm": True,
            },
        )
        assert created.status_code == 200, created.text

        # Nested changes use the same confirmation gate and preserve omitted fields.
        unconfirmed = client.patch(
            "/api/subjects/db/mission",
            json={"mission": {"why": "Ship a storage engine", "success_looks_like": ["Deploy WAL"]}},
        )
        assert unconfirmed.status_code == 409, unconfirmed.text
        assert unconfirmed.json()["error"]["code"] == "MISSION_CONFIRMATION_REQUIRED"
        unchanged = client.get("/api/subjects/db/mission").json()["mission"]
        assert unchanged["constraints"] == ["Study 30 minutes on weekdays"]
        assert unchanged["out_of_scope"] == ["Distributed consensus internals"]

        partial = client.patch(
            "/api/subjects/db/mission",
            json={
                "mission": {
                    "why": "Ship a storage engine",
                    "success_looks_like": ["Deploy WAL"],
                },
                "confirm_mission_change": True,
            },
        )
        assert partial.status_code == 200, partial.text
        mission = partial.json()["mission"]
        assert mission["why"] == "Ship a storage engine"
        assert mission["success_looks_like"] == ["Deploy WAL"]
        assert mission["constraints"] == ["Study 30 minutes on weekdays"]
        assert mission["out_of_scope"] == ["Distributed consensus internals"]

        # Nested single-field PATCH also preserves every other Mission field.
        updated_constraints = client.patch(
            "/api/subjects/db/mission",
            json={"mission": {"constraints": ["Evening study only"]}, "confirm": True},
        )
        assert updated_constraints.status_code == 200, updated_constraints.text
        single_field = updated_constraints.json()["mission"]
        assert single_field["constraints"] == ["Evening study only"]
        assert single_field["why"] == "Ship a storage engine"
        assert single_field["success_looks_like"] == ["Deploy WAL"]
        assert single_field["out_of_scope"] == ["Distributed consensus internals"]

        explicit_clear = client.put(
            "/api/subjects/db/mission",
            json={
                "mission": {"constraints": [], "out_of_scope": []},
                "confirm": True,
            },
        )
        assert explicit_clear.status_code == 200, explicit_clear.text
        cleared = explicit_clear.json()["mission"]
        assert cleared["why"] == "Ship a storage engine"
        assert cleared["success_looks_like"] == ["Deploy WAL"]
        assert cleared["constraints"] == []
        assert cleared["out_of_scope"] == []

        # PUT preserves omitted fields too, matching PATCH partial updates.
        put_partial = client.put(
            "/api/subjects/db/mission",
            json={"mission": {"constraints": ["Weekend study"]}, "confirm": True},
        )
        assert put_partial.status_code == 200, put_partial.text
        put_mission = put_partial.json()["mission"]
        assert put_mission["constraints"] == ["Weekend study"]
        assert put_mission["why"] == "Ship a storage engine"
        assert put_mission["success_looks_like"] == ["Deploy WAL"]


def test_mission_query_confirm_parameter_does_not_bypass_confirmation(
    temp_db_paths: dict[str, Path],
) -> None:
    with _client() as client:
        _seed_subject(client)
        first = client.patch(
            "/api/subjects/db/mission",
            json={
                "why": "Pass backend interviews",
                "success_looks_like": ["Explain ACID trade-offs"],
                "confirm": True,
            },
        )
        assert first.status_code == 200, first.text

        mission_bypass = client.patch(
            "/api/subjects/db/mission?confirm=true",
            json={"why": "Bypass Mission", "success_looks_like": ["Bypass outcome"]},
        )
        assert mission_bypass.status_code == 409, mission_bypass.text
        assert (
            client.put(
                "/api/subjects/db/mission?confirm=true",
                json={"why": "Bypass PUT", "success_looks_like": ["Bypass outcome"]},
            ).status_code
            == 409
        )
        subject_bypass = client.patch(
            "/api/subjects/db?confirm=true",
            json={"goal": {"why": "Bypass Subject", "success_looks_like": ["Bypass outcome"]}},
        )
        assert subject_bypass.status_code == 409, subject_bypass.text
        assert client.get("/api/subjects/db/mission").json()["mission"]["why"] == (
            "Pass backend interviews"
        )


def test_subject_import_normalizes_mission_aliases_and_whitespace(
    temp_db_paths: dict[str, Path],
) -> None:
    with _client() as client:
        imported = client.post(
            "/api/subjects/import",
            json={
                "subject": {
                    "id": "normalized-import",
                    "title": "Normalized Import",
                    "goal": {
                        "why": "   ",
                        "purpose": "  Legacy reason  ",
                        "success_looks_like": ["  Explain indexes  "],
                        "constraints": ["  Weekday study  "],
                        "out_of_scope": [],
                        "urgency": " high ",
                        "target_depth": " deep ",
                        "target_date": " 2027-02-01 ",
                        "coaching_profile": "  direct  ",
                    },
                }
            },
        )
        assert imported.status_code == 201, imported.text
        goal = imported.json()["goal"]
        assert goal["why"] == "Legacy reason"
        assert goal["purpose"] == "Legacy reason"
        assert goal["success_looks_like"] == ["Explain indexes"]
        assert goal["constraints"] == ["Weekday study"]
        assert goal["urgency"] == "high"
        assert goal["target_depth"] == "deep"
        assert goal["target_date"] == "2027-02-01"
        assert goal["coaching_profile"] == "direct"


def test_mission_edit_requires_confirmation_before_overwriting(temp_db_paths: dict[str, Path]) -> None:
    with _client() as client:
        _seed_subject(client)
        # Give the Subject a complete existing Mission.
        first = client.patch(
            "/api/subjects/db/mission",
            json={
                "why": "Pass backend interviews",
                "success_looks_like": ["Explain ACID trade-offs"],
                "constraints": [],
                "out_of_scope": ["Frontend UI"],
                "confirm": True,
            },
        )
        assert first.status_code == 200, first.text

        unconfirmed = client.patch(
            "/api/subjects/db/mission",
            json={"why": "Ship a side project", "success_looks_like": ["Deploy Postgres"]},
        )
        assert unconfirmed.status_code == 409, unconfirmed.text
        conflict = unconfirmed.json()
        assert conflict["error"]["code"] == "MISSION_CONFIRMATION_REQUIRED"
        assert conflict["confirmation_required"] is True
        assert conflict["existing_mission"]["why"] == "Pass backend interviews"
        assert conflict["proposed_mission"]["why"] == "Ship a side project"
        assert "Ship a side project" in conflict["preview_markdown"]
        unchanged = client.get("/api/subjects/db/mission").json()["mission"]
        assert unchanged["why"] == "Pass backend interviews"
        assert unchanged["success_looks_like"] == ["Explain ACID trade-offs"]

        confirmed = client.patch(
            "/api/subjects/db/mission",
            json={
                "why": "Ship a side project",
                "success_looks_like": ["Deploy Postgres"],
                "confirm_mission_change": True,
            },
        )
        assert confirmed.status_code == 200, confirmed.text
        # Unspecified fields are preserved unless explicitly changed.
        assert confirmed.json()["mission"]["constraints"] == []
        assert confirmed.json()["mission"]["out_of_scope"] == ["Frontend UI"]
        assert confirmed.json()["mission"]["why"] == "Ship a side project"

        # A subject PATCH that changes Mission fields uses the same gate.
        blocked_patch = client.patch(
            "/api/subjects/db",
            json={"goal": {"why": "Become a DBA", "success_looks_like": ["Operate replicas"]}},
        )
        assert blocked_patch.status_code == 409, blocked_patch.text
        assert blocked_patch.json()["error"]["code"] == "MISSION_CONFIRMATION_REQUIRED"
        assert client.get("/api/subjects/db/mission").json()["mission"]["why"] == "Ship a side project"
        allowed_patch = client.patch(
            "/api/subjects/db",
            json={
                "goal": {
                    "why": "Become a DBA",
                    "success_looks_like": ["Operate replicas"],
                    "urgency": "medium",
                },
                "confirm_mission_change": True,
            },
        )
        assert allowed_patch.status_code == 200, allowed_patch.text
        patched_goal = allowed_patch.json()["goal"]
        assert patched_goal["why"] == "Become a DBA"
        assert patched_goal["success_looks_like"] == ["Operate replicas"]
        assert patched_goal["urgency"] == "medium"
        assert patched_goal["target_depth"] == "deep"


def test_legacy_only_patch_preserves_mission_without_confirmation(temp_db_paths: dict[str, Path]) -> None:
    with _client() as client:
        _seed_subject(client)
        patched = client.patch(
            "/api/subjects/db",
            json={"goal": {"urgency": "low", "target_date": "2028-01-01"}},
        )
        assert patched.status_code == 200, patched.text
        goal = patched.json()["goal"]
        assert goal["urgency"] == "low"
        assert goal["target_date"] == "2028-01-01"
        assert goal["why"] == "Be ready for backend systems interviews"
        assert goal["purpose"] == "Be ready for backend systems interviews"


def test_mission_validation_rejects_incomplete_or_malformed_fields(temp_db_paths: dict[str, Path]) -> None:
    with _client() as client:
        _seed_subject(client)
        cases = [
            {"why": "", "success_looks_like": ["Do a thing"], "confirm": True},
            {"why": "   ", "success_looks_like": ["Do a thing"], "confirm": True},
            {"why": "Learn SQL", "success_looks_like": [], "confirm": True},
            {"why": "Learn SQL", "success_looks_like": ["  "], "confirm": True},
            {"why": "Learn SQL", "success_looks_like": "Explain indexes", "confirm": True},
            {"why": "Learn SQL", "success_looks_like": ["Explain indexes"], "constraints": [""], "confirm": True},
            {"mission": {"why": "Learn SQL", "success_looks_like": ["Explain indexes"], "out_of_scope": [1]}, "confirm": True},
        ]
        for payload in cases:
            response = client.patch("/api/subjects/db/mission", json=payload)
            assert response.status_code == 422, (payload, response.status_code, response.text)

        # Invalid mission fields on Subject creation also reject cleanly.
        invalid_create = client.post(
            "/api/subjects",
            json={
                "id": "bad-mission",
                "title": "Bad Mission",
                "goal": {"why": "Reason", "success_looks_like": [""]},
            },
        )
        assert invalid_create.status_code == 422
        assert client.get("/api/subjects/bad-mission").status_code == 404

        # GET/PATCH for a missing Subject stays 404.
        assert client.get("/api/subjects/missing/mission").status_code == 404
        assert (
            client.patch(
                "/api/subjects/missing/mission",
                json={"why": "Reason", "success_looks_like": ["Outcome"], "confirm": True},
            ).status_code
            == 404
        )


def _inject_goal_extensions(db_path: Path, subject_id: str, extensions: dict) -> None:
    with closing(connect_db(db_path)) as con:
        with con:
            row = con.execute(
                "SELECT goal_json FROM subjects WHERE id = ?", (subject_id,)
            ).fetchone()
            goal = json.loads(row["goal_json"])
            goal.update(extensions)
            con.execute(
                "UPDATE subjects SET goal_json = ? WHERE id = ?",
                (json.dumps(goal), subject_id),
            )


def test_goal_extension_keys_survive_public_http_edits(
    temp_db_paths: dict[str, Path],
) -> None:
    extensions = {
        "custom_key": "keep",
        "nested_extension": {"tracks": ["mvcc", "btree"], "enabled": True},
    }
    with _client() as client:
        created = client.post(
            "/api/subjects",
            json={
                "id": "extensions",
                "title": "Extensions",
                "goal": {
                    "why": "Keep extension metadata",
                    "success_looks_like": ["Round-trip unknown goal keys"],
                    **extensions,
                },
            },
        )
        assert created.status_code == 201, created.text
        assert created.json()["goal"]["custom_key"] == "keep"
        assert created.json()["goal"]["nested_extension"] == extensions["nested_extension"]
        fetched_created = client.get("/api/subjects/extensions")
        assert fetched_created.status_code == 200
        assert fetched_created.json()["goal"]["custom_key"] == "keep"

        _seed_subject(client)
        _inject_goal_extensions(temp_db_paths["workbench_db"], "db", extensions)

        # Stored/migrated extension keys are visible on every public read surface.
        fetched = client.get("/api/subjects/db")
        assert fetched.status_code == 200, fetched.text
        assert fetched.json()["goal"]["custom_key"] == "keep"
        assert fetched.json()["goal"]["nested_extension"] == extensions["nested_extension"]
        listed = client.get("/api/subjects")
        assert listed.status_code == 200
        listed_goal = next(item["goal"] for item in listed.json() if item["id"] == "db")
        assert listed_goal["custom_key"] == "keep"
        mission = client.get("/api/subjects/db/mission")
        assert mission.status_code == 200, mission.text
        assert mission.json()["mission"]["custom_key"] == "keep"
        assert mission.json()["goal"]["nested_extension"] == extensions["nested_extension"]

        # Legacy-only and extension updates through PATCH /subjects keep stored keys.
        legacy_patch = client.patch(
            "/api/subjects/db", json={"goal": {"urgency": "low"}}
        )
        assert legacy_patch.status_code == 200, legacy_patch.text
        assert legacy_patch.json()["goal"]["custom_key"] == "keep"
        assert legacy_patch.json()["goal"]["nested_extension"] == extensions["nested_extension"]

        extension_patch = client.patch(
            "/api/subjects/db",
            json={"goal": {"custom_key": "updated", "new_extension": {"n": 2}}},
        )
        assert extension_patch.status_code == 200, extension_patch.text
        extension_goal = extension_patch.json()["goal"]
        assert extension_goal["custom_key"] == "updated"
        assert extension_goal["new_extension"] == {"n": 2}
        assert extension_goal["nested_extension"] == extensions["nested_extension"]
        assert extension_goal["why"] == "Be ready for backend systems interviews"

        # PATCH /mission keeps extensions while updating Mission fields.
        mission_patch = client.patch(
            "/api/subjects/db/mission",
            json={
                "mission": {
                    "why": "Design reliable transactional storage",
                    "success_looks_like": ["Explain MVCC isolation"],
                },
                "confirm": True,
            },
        )
        assert mission_patch.status_code == 200, mission_patch.text
        mission_goal = mission_patch.json()["mission"]
        assert mission_goal["custom_key"] == "updated"
        assert mission_goal["new_extension"] == {"n": 2}
        assert mission_goal["nested_extension"] == extensions["nested_extension"]

        # Subject goal PATCH with Mission confirmation keeps extensions too.
        goal_patch = client.patch(
            "/api/subjects/db",
            json={
                "goal": {
                    "why": "Lead backend architecture",
                    "success_looks_like": ["Design storage systems"],
                    "custom_key": "still-kept",
                },
                "confirm": True,
            },
        )
        assert goal_patch.status_code == 200, goal_patch.text
        patched_goal = goal_patch.json()["goal"]
        assert patched_goal["why"] == "Lead backend architecture"
        assert patched_goal["custom_key"] == "still-kept"
        assert patched_goal["new_extension"] == {"n": 2}

        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            stored_goal = json.loads(
                con.execute(
                    "SELECT goal_json FROM subjects WHERE id = 'db'"
                ).fetchone()["goal_json"]
            )
        assert stored_goal["custom_key"] == "still-kept"
        assert stored_goal["nested_extension"] == extensions["nested_extension"]

        # Extensions never bypass validation of known Goal/Mission fields.
        rejected = client.patch(
            "/api/subjects/db",
            json={
                "goal": {
                    "why": "Invalid mission",
                    "success_looks_like": [""],
                    "custom_key": "must-not-persist",
                },
                "confirm": True,
            },
        )
        assert rejected.status_code == 422, rejected.text
        unchanged = client.get("/api/subjects/db").json()["goal"]
        assert unchanged["custom_key"] == "still-kept"
        assert unchanged["why"] == "Lead backend architecture"


def test_goal_extension_keys_survive_public_import_and_validation(
    temp_db_paths: dict[str, Path],
) -> None:
    with _client() as client:
        imported = client.post(
            "/api/subjects/import",
            json={
                "subject": {
                    "id": "extension-import",
                    "title": "Extension Import",
                    "goal": {
                        "why": "Preserve imported metadata",
                        "success_looks_like": ["Round-trip imported extensions"],
                        "urgency": " high ",
                        "custom_key": "imported",
                        "nested_extension": {"owner": "builder", "level": 2},
                    },
                }
            },
        )
        assert imported.status_code == 201, imported.text
        goal = imported.json()["goal"]
        assert goal["custom_key"] == "imported"
        assert goal["nested_extension"] == {"owner": "builder", "level": 2}
        assert goal["urgency"] == "high"
        fetched = client.get("/api/subjects/extension-import")
        assert fetched.status_code == 200
        assert fetched.json()["goal"]["custom_key"] == "imported"
        assert fetched.json()["goal"]["nested_extension"] == {"owner": "builder", "level": 2}

        invalid_import = client.post(
            "/api/subjects/import",
            json={
                "subject": {
                    "id": "invalid-extension-import",
                    "title": "Invalid Extension Import",
                    "goal": {
                        "why": "Invalid response must not bypass validation",
                        "success_looks_like": [""],
                        "custom_key": "should-not-leak",
                    },
                }
            },
        )
        assert invalid_import.status_code == 422, invalid_import.text
        assert client.get("/api/subjects/invalid-extension-import").status_code == 404
