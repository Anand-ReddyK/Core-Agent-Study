"""HTTP tests for Learning Record persistence, read APIs, and isolation (#90)."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient

from app.db import connect_db
from app.domain.learning_records import (
    LearningRecordError,
    create_learning_record,
)
from app.main import create_app


def _seed_subject(
    client: TestClient,
    subject_id: str = "algos",
    *,
    subtopics: tuple[tuple[str, str, dict[str, str]], ...] | None = None,
) -> None:
    assert client.post(
        "/api/subjects",
        json={"id": subject_id, "title": subject_id.title(), "milestones": []},
    ).status_code == 201
    topic_id = f"{subject_id}.graphs"
    assert client.post(
        "/api/curriculum/topics",
        json={"id": topic_id, "subject_id": subject_id, "title": "Graphs"},
    ).status_code == 201
    rows = subtopics or (
        (f"{subject_id}.graphs.bfs", "BFS", {"o1": "Trace BFS queue and visited states."}),
        (f"{subject_id}.graphs.dfs", "DFS", {"o2": "Explain DFS backtracking order."}),
    )
    for sub_id, title, outcomes in rows:
        created = client.post(
            "/api/curriculum/subtopics",
            json={
                "id": sub_id,
                "subject_id": subject_id,
                "topic_id": topic_id,
                "title": title,
                "outcomes": outcomes,
            },
        )
        assert created.status_code == 201, created.text


def _seed_session(client: TestClient, subject_id: str, session_id: str) -> None:
    created = client.post(
        "/api/sessions",
        json={"id": session_id, "subject_id": subject_id, "mode": "learn"},
    )
    assert created.status_code == 201, created.text


def _seed_evidence(
    client: TestClient,
    subject_id: str,
    subtopic_id: str,
    *,
    session_id: str | None = None,
) -> str:
    payload: dict[str, object] = {
        "subtopic_id": subtopic_id,
        "score": 3.0,
        "context": "formative",
        "kind": "application",
        "independence": "independent",
        "unseen_scenario": True,
        "follow_up": "handled",
        "hints": 0,
        "answer_summary": "Explained the queue invariant independently.",
    }
    if session_id is not None:
        payload["session_id"] = session_id
    response = client.post(f"/api/subjects/{subject_id}/evidence", json=payload)
    assert response.status_code == 201, response.text
    return str(response.json()["evidence"]["evidence_id"])


def _create_record(db_path: Path, subject_id: str, **kwargs: object) -> dict:
    with closing(connect_db(db_path)) as con:
        row = create_learning_record(
            con,
            subject_id,
            title=kwargs.pop("title", "BFS queue invariant"),
            what_learned=kwargs.pop(
                "what_learned",
                "The learner traced BFS level order and explained why FIFO keeps distances minimal.",
            ),
            teaching_implication=kwargs.pop(
                "teaching_implication",
                "Skip re-teaching queue mechanics and teach shortest-path reconstruction next.",
            ),
            **kwargs,
        )
        return dict(row)


def test_learning_records_schema_migration_exposes_v10_table(temp_db_paths: dict[str, Path]) -> None:
    with TestClient(create_app()) as client:
        health = client.get("/api/health").json()
        assert health["db"]["schema_version"] == 11

    with closing(connect_db(temp_db_paths["workbench_db"])) as con:
        columns = {row[1] for row in con.execute("PRAGMA table_info(learning_records)").fetchall()}
        assert {
            "id",
            "subject_id",
            "record_number",
            "slug",
            "title",
            "what_learned",
            "teaching_implication",
            "evidence_ids_json",
            "session_ids_json",
            "subtopic_ids_json",
            "outcome_ids_json",
            "record_type",
            "source",
            "status",
            "superseded_by_id",
            "supersedes_id",
            "author",
            "provenance_json",
            "data_json",
            "created_at",
            "updated_at",
        } <= columns


def test_create_through_internal_seam_and_read_list_detail_with_numbering_and_links(
    temp_db_paths: dict[str, Path],
) -> None:
    db_path = temp_db_paths["workbench_db"]
    with TestClient(create_app()) as client:
        _seed_subject(client)
        _seed_subject(client, "other")
        _seed_session(client, "algos", "sess-1")
        evidence_id = _seed_evidence(
            client, "algos", "algos.graphs.bfs", session_id="sess-1"
        )
        before_progress = client.get("/api/subjects/algos/curriculum").json()["topics"][0][
            "subtopics"
        ][0]
        before_evidence = client.get("/api/subjects/algos/evidence").json()

        first = _create_record(
            db_path,
            "algos",
            evidence_ids=[evidence_id],
            session_ids=["sess-1"],
            subtopic_ids=["algos.graphs.bfs", "algos.graphs.dfs"],
            outcome_ids=["o1", "o2"],
            record_type="understanding",
            source="agent",
            author="agent",
            provenance={"mode": "learn", "session_id": "sess-1"},
            data={"confidence": "high"},
        )
        assert first["id"].startswith("lr-")
        assert first["record_number"] == 1
        assert first["slug"] == "bfs-queue-invariant"
        assert first["status"] == "active"
        assert first["evidence_ids"] == [evidence_id]

        # Writing a Learning Record never changes raw evidence or derived progress.
        after_progress = client.get("/api/subjects/algos/curriculum").json()["topics"][0][
            "subtopics"
        ][0]
        assert after_progress["mastery"] == before_progress["mastery"]
        assert after_progress["confidence"] == before_progress["confidence"]
        assert after_progress["assessments"] == before_progress["assessments"]
        assert client.get("/api/subjects/algos/evidence").json() == before_evidence

        second = _create_record(
            db_path,
            "algos",
            title="DFS coloring invariant",
            slug="dfs-coloring",
        )
        assert second["record_number"] == 2

        listed = client.get("/api/subjects/algos/learning-records")
        assert listed.status_code == 200, listed.text
        items = listed.json()
        assert [item["record_number"] for item in items] == [1, 2]
        body = items[0]
        assert "number" not in body
        assert body["display_id"] == "0001-bfs-queue-invariant"
        assert body["display_number"] == "0001"
        assert body["title"] == "BFS queue invariant"
        assert body["what_learned"].startswith("The learner traced BFS")
        assert body["teaching_implication"].startswith("Skip re-teaching")
        assert body["evidence_ids"] == [evidence_id]
        assert body["session_ids"] == ["sess-1"]
        assert body["subtopic_ids"] == ["algos.graphs.bfs", "algos.graphs.dfs"]
        assert body["outcome_ids"] == ["o1", "o2"]
        assert body["record_type"] == "understanding"
        assert body["source"] == "agent"
        assert body["status"] == "active"
        assert body["superseded_by_id"] is None
        assert body["supersedes_id"] is None
        assert body["author"] == "agent"
        assert body["provenance"] == {"mode": "learn", "session_id": "sess-1"}
        assert body["data"] == {"confidence": "high"}
        assert body["created_at"].endswith("Z")

        detail = client.get(f"/api/subjects/algos/learning-records/{first['id']}")
        assert detail.status_code == 200, detail.text
        detail_body = detail.json()
        assert detail_body["id"] == first["id"]
        assert "number" not in detail_body
        assert detail_body["superseded_by"] is None
        assert detail_body["supersedes"] is None
        assert [entry["id"] for entry in detail_body["chain"]] == [first["id"]]
        assert detail_body["chain"][0]["record_number"] == 1
        assert "number" not in detail_body["chain"][0]

        # Numbering and filtering are isolated per Subject.
        assert client.get("/api/subjects/other/learning-records").json() == []
        assert client.get(
            f"/api/subjects/other/learning-records/{first['id']}"
        ).status_code == 404
        assert client.get("/api/subjects/algos/learning-records/missing").status_code == 404
        other_first = _create_record(db_path, "other", title="Other first")
        assert other_first["record_number"] == 1

        # Filtering by linked subtopic and outcome is deterministic and persists multi-links.
        by_sub = client.get(
            "/api/subjects/algos/learning-records?subtopic_id=algos.graphs.dfs"
        )
        assert [item["id"] for item in by_sub.json()] == [first["id"]]
        by_outcome = client.get("/api/subjects/algos/learning-records?outcome_id=o2")
        assert [item["id"] for item in by_outcome.json()] == [first["id"]]
        assert client.get(
            "/api/subjects/algos/learning-records?subtopic_id=algos.graphs.bfs&outcome_id=o2"
        ).json()[0]["id"] == first["id"]


def test_read_apis_return_empty_list_for_legacy_subjects(temp_db_paths: dict[str, Path]) -> None:
    with TestClient(create_app()) as client:
        _seed_subject(client)
        response = client.get("/api/subjects/algos/learning-records")
        assert response.status_code == 200
        assert response.json() == []


def _expect_error(db_path: Path, subject_id: str, **kwargs: object) -> LearningRecordError:
    try:
        _create_record(db_path, subject_id, **kwargs)
    except LearningRecordError as exc:
        return exc
    raise AssertionError("expected LearningRecordError")


def test_validation_rejects_invalid_content_references_and_leaves_state_unchanged(
    temp_db_paths: dict[str, Path],
) -> None:
    db_path = temp_db_paths["workbench_db"]
    with TestClient(create_app()) as client:
        _seed_subject(client)
        _seed_subject(client, "other", subtopics=(("other.t.s1", "Other S1", {"ox": "Explain X."}),))
        _seed_session(client, "algos", "sess-a")
        _seed_session(client, "other", "sess-b")
        ev_a = _seed_evidence(client, "algos", "algos.graphs.bfs", session_id="sess-a")
        ev_b = _seed_evidence(client, "other", "other.t.s1", session_id="sess-b")

        baseline = _create_record(
            db_path,
            "algos",
            title="Baseline insight",
            evidence_ids=[ev_a],
            session_ids=["sess-a"],
            subtopic_ids=["algos.graphs.bfs"],
            outcome_ids=["o1"],
        )
        assert baseline["record_number"] == 1

        cases = [
            ({"title": "   "}, "TITLE_REQUIRED", "title"),
            ({"what_learned": ""}, "WHAT_LEARNED_REQUIRED", "what_learned"),
            (
                {"teaching_implication": "  "},
                "TEACHING_IMPLICATION_REQUIRED",
                "teaching_implication",
            ),
            ({"record_type": "coverage"}, "INVALID_RECORD_TYPE", "record_type"),
            ({"source": "auto_close"}, "INVALID_SOURCE", "source"),
            ({"evidence_ids": ["ev-missing"]}, "INVALID_EVIDENCE", "evidence_ids"),
            ({"evidence_ids": [ev_b]}, "INVALID_EVIDENCE", "evidence_ids"),
            (
                {
                    "evidence_ids": [ev_a],
                    "subtopic_ids": ["algos.graphs.dfs"],
                },
                "INVALID_EVIDENCE",
                "evidence_ids",
            ),
            ({"session_ids": ["sess-b"]}, "INVALID_SESSION", "session_ids"),
            ({"session_ids": ["sess-missing"]}, "INVALID_SESSION", "session_ids"),
            ({"subtopic_ids": ["other.t.s1"]}, "INVALID_SUBTOPIC", "subtopic_ids"),
            ({"outcome_ids": ["missing-outcome"]}, "INVALID_OUTCOME", "outcome_ids"),
            ({"outcome_ids": ["ox"]}, "INVALID_OUTCOME", "outcome_ids"),
            ({"supersedes_id": "lr-missing"}, "LEARNING_RECORD_NOT_FOUND", "supersedes_id"),
            ({"provenance": ["not", "object"]}, "VALIDATION_ERROR", "provenance"),
        ]
        for overrides, expected_code, expected_field in cases:
            exc = _expect_error(db_path, "algos", **overrides)
            assert exc.code == expected_code, (overrides, exc)
            assert exc.field == expected_field, (overrides, exc.field)

        missing_subject = _expect_error(db_path, "no-such-subject", title="No subject")
        assert missing_subject.code == "SUBJECT_NOT_FOUND"
        assert missing_subject.field == "subject_id"

        # Every failed validation left records and numbering untouched.
        listed = client.get("/api/subjects/algos/learning-records").json()
        assert [item["id"] for item in listed] == [baseline["id"]]
        assert client.get("/api/subjects/other/learning-records").json() == []

        next_record = _create_record(
            db_path,
            "algos",
            title="Disclosed prior knowledge",
            record_type="prior_knowledge",
            source="learner_requested",
            outcome_ids=["o1", "o1"],
        )
        assert next_record["record_number"] == 2
        assert next_record["record_type"] == "prior_knowledge"
        assert next_record["source"] == "learner_requested"
        assert next_record["outcome_ids"] == ["o1"]

        fabricated_missions = [
            (
                {
                    "record_type": "mission_change",
                    "source": "mission_change",
                    "data": {"mission": {"why": "Design reliable storage"}},
                },
                "MISSION_CHANGE_REQUIRES_CONFIRMATION",
                "provenance",
            ),
            (
                {
                    "record_type": "mission_change",
                    "source": "mission_change",
                    "provenance": {"flow": "mission_update"},
                    "data": {
                        "flow": "mission_update",
                        "mission": {"why": "Design reliable storage"},
                    },
                },
                "MISSION_PREVIOUS_SNAPSHOT_REQUIRED",
                "data",
            ),
            (
                {
                    "record_type": "mission_change",
                    "source": "mission_change",
                    "provenance": {"flow": "mission_update"},
                    "data": {
                        "flow": "mission_update",
                        "mission": {},
                        "previous_mission": {},
                    },
                },
                "MISSION_CHANGE_UNCHANGED",
                "data",
            ),
            (
                {
                    "record_type": "mission_change",
                    "source": "mission_change",
                    "provenance": {"flow": "mission_update"},
                    "data": {
                        "flow": "mission_update",
                        "mission": {"why": "Design reliable storage"},
                        "previous_mission": {"why": "Be ready for interviews"},
                    },
                },
                "MISSION_SNAPSHOT_MISMATCH",
                "data",
            ),
        ]
        for overrides, expected_code, expected_field in fabricated_missions:
            exc = _expect_error(db_path, "algos", **overrides)
            assert exc.code == expected_code, (overrides, exc)
            assert exc.field == expected_field, (overrides, exc.field)
        assert [
            item["record_number"]
            for item in client.get("/api/subjects/algos/learning-records").json()
        ] == [1, 2]

        confirmed = client.patch(
            "/api/subjects/algos/mission",
            json={
                "why": "Design reliable storage",
                "success_looks_like": ["Explain storage trade-offs"],
                "confirm": True,
            },
        )
        assert confirmed.status_code == 200, confirmed.text
        records = client.get("/api/subjects/algos/learning-records").json()
        assert [item["record_number"] for item in records] == [1, 2, 3]
        mission = records[2]
        assert mission["record_type"] == "mission_change"
        assert mission["source"] == "mission_change"
        assert mission["provenance"]["flow"] == "mission_update"
        assert mission["data"]["mission"]["why"] == "Design reliable storage"
        assert mission["supersedes_id"] is None


def test_supersession_keeps_history_links_chains_and_never_reuses_numbers(
    temp_db_paths: dict[str, Path],
) -> None:
    db_path = temp_db_paths["workbench_db"]
    with TestClient(create_app()) as client:
        _seed_subject(client)
        _seed_subject(client, "other")
        first = _create_record(db_path, "algos", title="Initial BFS insight")
        first_snapshot = dict(first)

        second = _create_record(
            db_path,
            "algos",
            title="Corrected BFS insight",
            what_learned="Clarified that BFS discovers shortest paths on unweighted graphs.",
            supersedes_id=first["id"],
        )
        assert second["record_number"] == 2
        assert second["status"] == "active"
        assert second["supersedes_id"] == first["id"]
        assert second["superseded_by_id"] is None

        old_detail = client.get(
            f"/api/subjects/algos/learning-records/{first['id']}"
        ).json()
        assert old_detail["status"] == "superseded"
        assert old_detail["superseded_by_id"] == second["id"]
        assert old_detail["superseded_by"]["id"] == second["id"]
        assert old_detail["superseded_by"]["record_number"] == 2
        assert "number" not in old_detail["superseded_by"]
        assert old_detail["superseded_by"]["display_id"] == "0002-corrected-bfs-insight"
        assert old_detail["supersedes"] is None
        assert [entry["id"] for entry in old_detail["chain"]] == [first["id"], second["id"]]
        assert [entry["record_number"] for entry in old_detail["chain"]] == [1, 2]
        # Supersession preserves the historical record content.
        for key in (
            "title",
            "what_learned",
            "teaching_implication",
            "evidence_ids",
            "session_ids",
            "subtopic_ids",
            "outcome_ids",
            "record_type",
            "source",
            "author",
            "provenance",
            "data",
            "created_at",
        ):
            assert old_detail[key] == first_snapshot[key]

        new_detail = client.get(
            f"/api/subjects/algos/learning-records/{second['id']}"
        ).json()
        assert new_detail["supersedes"]["id"] == first["id"]
        assert new_detail["supersedes"]["record_number"] == 1
        assert new_detail["superseded_by"] is None
        assert [entry["id"] for entry in new_detail["chain"]] == [first["id"], second["id"]]

        already = _expect_error(
            db_path, "algos", title="Duplicate supersession", supersedes_id=first["id"]
        )
        assert already.code == "ALREADY_SUPERSEDED"
        assert already.field == "supersedes_id"
        assert len(client.get("/api/subjects/algos/learning-records").json()) == 2

        third = _create_record(
            db_path, "algos", title="Third synthesis", supersedes_id=second["id"]
        )
        assert third["record_number"] == 3
        chain = client.get(
            f"/api/subjects/algos/learning-records/{third['id']}"
        ).json()["chain"]
        assert [entry["id"] for entry in chain] == [first["id"], second["id"], third["id"]]
        assert [entry["status"] for entry in chain] == ["superseded", "superseded", "active"]
        # Earlier forward link is immutable; only the immediate prior record points to #3.
        assert client.get(
            f"/api/subjects/algos/learning-records/{first['id']}"
        ).json()["superseded_by_id"] == second["id"]

        # No hard-delete API and no public write routes.
        assert client.delete(
            f"/api/subjects/algos/learning-records/{first['id']}"
        ).status_code == 405
        assert client.post(
            "/api/subjects/algos/learning-records",
            json={"title": "Manual", "what_learned": "x", "teaching_implication": "y"},
        ).status_code == 405
        assert len(client.get("/api/subjects/algos/learning-records").json()) == 3

        # Cross-subject detail lookup is isolated while the other subject numbers from 1.
        assert client.get(
            f"/api/subjects/other/learning-records/{first['id']}"
        ).status_code == 404
        other = _create_record(db_path, "other", title="Other record")
        assert other["record_number"] == 1


def test_v9_to_v11_migration_keeps_legacy_notes_summaries_misconceptions_and_creates_no_records(
    temp_db_paths: dict[str, Path],
) -> None:
    from app.db import MIGRATIONS, init_db

    db_path = temp_db_paths["workbench_db"]
    now = "2026-12-21T00:00:00Z"
    with closing(connect_db(db_path)) as con:
        for version, name, sql in MIGRATIONS[:9]:
            con.executescript(sql)
            con.execute(
                "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                (version, name, now),
            )
        con.execute(
            "INSERT INTO subjects (id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
            ("legacy", "Legacy Subject", now, now),
        )
        con.execute(
            "INSERT INTO topics (id, subject_id, title, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
            ("legacy.t1", "legacy", "Legacy Topic", now, now),
        )
        con.execute(
            "INSERT INTO subtopics (id, subject_id, topic_id, title, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            ("legacy.t1.s1", "legacy", "legacy.t1", "Legacy Subtopic", now, now),
        )
        con.execute(
            "INSERT INTO notes (id, subject_id, subtopic_id, title, content_markdown, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("note-1", "legacy", "legacy.t1.s1", "Notes", "# Existing notes", now, now),
        )
        con.execute(
            "INSERT INTO sessions (id, subject_id, mode, started_at, summary, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("sess-1", "legacy", "learn", now, "Auto summary recap", now, now),
        )
        con.execute(
            "INSERT INTO session_summaries (id, session_id, subject_id, subtopic_id, summary_text, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            ("summary-1", "sess-1", "legacy", "legacy.t1.s1", "Covered queue basics.", now),
        )
        con.execute(
            """
            INSERT INTO misconceptions (
                id, subject_id, subtopic_id, session_id, text, status, remediation,
                resolved_at, resolution, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "misc-legacy",
                "legacy",
                "legacy.t1.s1",
                "sess-1",
                "Legacy misconception row.",
                "resolved",
                "Legacy remediation.",
                "2026-12-21T01:00:00Z",
                "Legacy resolution note.",
                now,
                now,
            ),
        )
        con.commit()

    first = init_db(db_path)
    second = init_db(db_path)
    assert first["schema_version"] == 11
    assert second["schema_version"] == 11

    with TestClient(create_app()) as client:
        assert client.get("/api/subjects/legacy/learning-records").json() == []
        assert len(client.get("/api/subjects/legacy/notes").json()) == 1
        assert len(client.get("/api/subjects/legacy/session-summaries").json()) == 1
        assert client.get("/api/subjects/legacy/notes").json()[0]["content_markdown"] == "# Existing notes"

    with closing(connect_db(db_path)) as con:
        misc = con.execute(
            "SELECT * FROM misconceptions WHERE id = 'misc-legacy'"
        ).fetchone()
        assert misc is not None
        assert misc["status"] == "resolved"
        assert misc["resolution"] == "Legacy resolution note."
        assert misc["resolved_at"] == "2026-12-21T01:00:00Z"
        assert misc["text"] == "Legacy misconception row."
        assert misc["learning_record_id"] is None
        columns = {row[1] for row in con.execute("PRAGMA table_info(misconceptions)").fetchall()}
        assert "learning_record_id" in columns
