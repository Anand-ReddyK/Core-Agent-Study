"""HTTP regression tests for the teach-aligned Mission model (#87)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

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
