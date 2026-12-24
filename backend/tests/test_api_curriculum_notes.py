from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app


def _seed_two_subjects(client: TestClient) -> None:
    for sid, title, milestones in (
        (
            "sub-a",
            "Subject A",
            [
                {
                    "id": "m1",
                    "label": "Milestone 1",
                    "default_level": 2.0,
                    "tier_thresholds": {"core": 2.0, "prepared": 3.0},
                    "subtopic_thresholds": {"sub-a.t1.s2": 3.5},
                }
            ],
        ),
        ("sub-b", "Subject B", []),
    ):
        assert client.post(
            "/api/subjects",
            json={"id": sid, "title": title, "milestones": milestones},
        ).status_code == 201


def test_curriculum_crud_and_dag_isolation(temp_db_paths: dict[str, Path]) -> None:
    with TestClient(create_app()) as client:
        _seed_two_subjects(client)

        # Create topics in both subjects
        assert client.post(
            "/api/curriculum/topics",
            json={"id": "sub-a.t1", "subject_id": "sub-a", "title": "Topic A1", "order_index": 1},
        ).status_code == 201
        assert client.post(
            "/api/curriculum/topics",
            json={"id": "sub-b.t1", "subject_id": "sub-b", "title": "Topic B1", "order_index": 1},
        ).status_code == 201

        # Cross-subject topic assignment rejected
        bad_sub = client.post(
            "/api/curriculum/subtopics",
            json={
                "id": "sub-a.t1.wrong",
                "subject_id": "sub-a",
                "topic_id": "sub-b.t1",
                "title": "Wrong Topic",
            },
        )
        assert bad_sub.status_code == 400

        # Valid subtopics
        for sid, tid, subid, title, idx in (
            ("sub-a", "sub-a.t1", "sub-a.t1.s1", "S1", 1),
            ("sub-a", "sub-a.t1", "sub-a.t1.s2", "S2", 2),
            ("sub-a", "sub-a.t1", "sub-a.t1.s3", "S3", 3),
            ("sub-b", "sub-b.t1", "sub-b.t1.s1", "B1", 1),
        ):
            r = client.post(
                "/api/curriculum/subtopics",
                json={
                    "id": subid,
                    "subject_id": sid,
                    "topic_id": tid,
                    "title": title,
                    "order_index": idx,
                    "tier": "core",
                },
            )
            assert r.status_code == 201

        # Chain prerequisites: s2 -> s1, s3 -> s2
        assert client.put(
            "/api/curriculum/subtopics/sub-a.t1.s2/prerequisites",
            json={"prerequisite_ids": ["sub-a.t1.s1"]},
        ).status_code == 200
        assert client.put(
            "/api/curriculum/subtopics/sub-a.t1.s3/prerequisites",
            json={"prerequisite_ids": ["sub-a.t1.s2"]},
        ).status_code == 200

        # Reject self-loop
        assert client.put(
            "/api/curriculum/subtopics/sub-a.t1.s1/prerequisites",
            json={"prerequisite_ids": ["sub-a.t1.s1"]},
        ).status_code == 400

        # Reject 2-node cycle
        assert client.put(
            "/api/curriculum/subtopics/sub-a.t1.s1/prerequisites",
            json={"prerequisite_ids": ["sub-a.t1.s2"]},
        ).status_code == 400

        # Reject 3-node cycle
        assert client.put(
            "/api/curriculum/subtopics/sub-a.t1.s1/prerequisites",
            json={"prerequisite_ids": ["sub-a.t1.s3"]},
        ).status_code == 400

        # Reject cross-subject prerequisite
        assert client.put(
            "/api/curriculum/subtopics/sub-a.t1.s1/prerequisites",
            json={"prerequisite_ids": ["sub-b.t1.s1"]},
        ).status_code == 400

        # Reject moving subtopic to a topic in another subject
        assert client.patch(
            "/api/curriculum/subtopics/sub-a.t1.s1",
            json={"topic_id": "sub-b.t1"},
        ).status_code == 400

        # Inspect tree including milestone thresholds
        tree = client.get("/api/subjects/sub-a/curriculum")
        assert tree.status_code == 200
        topics = tree.json()["topics"]
        assert len(topics) == 1
        subs = topics[0]["subtopics"]
        assert [s["id"] for s in subs] == ["sub-a.t1.s1", "sub-a.t1.s2", "sub-a.t1.s3"]
        assert subs[0]["milestone_thresholds"] == {"m1": 2.0}
        assert subs[1]["milestone_thresholds"] == {"m1": 3.5}
        assert subs[1]["prerequisites"] == ["sub-a.t1.s1"]

        # Archive subtopic
        archived = client.patch(
            "/api/curriculum/subtopics/sub-a.t1.s3",
            json={"archived": True, "title": "S3 Archived"},
        )
        assert archived.status_code == 200
        assert archived.json()["archived"] is True
        assert "safe_practical" not in archived.json()

        # Explicit null in PATCH rejected with 422
        assert client.patch("/api/curriculum/topics/sub-a.t1", json={"title": None}).status_code == 422
        assert client.patch("/api/curriculum/subtopics/sub-a.t1.s3", json={"title": None}).status_code == 422

        # Cross-subject or missing source_ids rejected with 400 on create/update
        assert client.post(
            "/api/subjects/sub-b/sources",
            json={
                "id": "ONLY-B",
                "authority_type": "reference",
                "evidence_quality": "reference",
                "title": "Only B",
            },
        ).status_code == 201
        assert client.post(
            "/api/curriculum/subtopics",
            json={
                "id": "sub-a.t1.badsrc",
                "subject_id": "sub-a",
                "topic_id": "sub-a.t1",
                "title": "Bad Src",
                "source_ids": ["ONLY-B"],
            },
        ).status_code == 400
        assert client.patch(
            "/api/curriculum/subtopics/sub-a.t1.s1",
            json={"source_ids": ["ONLY-B"]},
        ).status_code == 400

        # Delete subtopic and topic
        assert client.delete("/api/curriculum/subtopics/sub-a.t1.s3").status_code == 204
        assert client.delete("/api/curriculum/topics/sub-b.t1").status_code == 204
        assert client.get("/api/subjects/sub-b/curriculum").json()["topics"] == []


def test_notes_crud_and_subject_isolation(temp_db_paths: dict[str, Path]) -> None:
    with TestClient(create_app()) as client:
        _seed_two_subjects(client)
        client.post("/api/curriculum/topics", json={"id": "sub-a.t1", "subject_id": "sub-a", "title": "T1"})
        client.post("/api/curriculum/subtopics", json={"id": "sub-a.t1.s1", "subject_id": "sub-a", "topic_id": "sub-a.t1", "title": "S1"})

        # Cross-subject upsert rejected
        assert client.put(
            "/api/subjects/sub-b/notes/sub-a.t1.s1",
            json={"title": "Leak", "content_markdown": "nope"},
        ).status_code == 404

        # Absent note returns 404
        assert client.get("/api/subjects/sub-a/notes/sub-a.t1.s1").status_code == 404

        # Create via upsert
        created = client.put(
            "/api/subjects/sub-a/notes/sub-a.t1.s1",
            json={"title": "S1 Notes", "content_markdown": "# Hello"},
        )
        assert created.status_code == 200
        assert created.json()["content_markdown"] == "# Hello"

        # Update via upsert
        updated = client.put(
            "/api/subjects/sub-a/notes/sub-a.t1.s1",
            json={"title": "S1 Notes v2", "content_markdown": "# Updated"},
        )
        assert updated.status_code == 200
        assert updated.json()["title"] == "S1 Notes v2"

        # Cross-subject read/delete rejected
        assert client.get("/api/subjects/sub-b/notes/sub-a.t1.s1").status_code == 404
        assert client.delete("/api/subjects/sub-b/notes/sub-a.t1.s1").status_code == 404
        assert client.get("/api/subjects/sub-b/notes").json() == []
        assert len(client.get("/api/subjects/sub-a/notes").json()) == 1

        # Curriculum note presence flag flips true
        subs = client.get("/api/subjects/sub-a/curriculum").json()["topics"][0]["subtopics"]
        assert subs[0]["has_note"] is True

        # Delete
        assert client.delete("/api/subjects/sub-a/notes/sub-a.t1.s1").status_code == 204
        assert client.get("/api/subjects/sub-a/notes/sub-a.t1.s1").status_code == 404


def test_manual_subtopic_create_requires_descriptive_outcome_and_legacy_seams_remain(
    temp_db_paths: dict[str, Path],
) -> None:
    with TestClient(create_app()) as client:
        _seed_two_subjects(client)
        assert (
            client.post(
                "/api/curriculum/topics",
                json={"id": "sub-a.t1", "subject_id": "sub-a", "title": "T1"},
            ).status_code
            == 201
        )
        base_payload = {
            "id": "sub-a.t1.manual",
            "subject_id": "sub-a",
            "topic_id": "sub-a.t1",
            "title": "Manual Subtopic",
            "require_intended_outcomes": True,
        }
        for outcomes in ({}, {"o1": "   "}):
            rejected = client.post(
                "/api/curriculum/subtopics",
                json={**base_payload, "outcomes": outcomes},
            )
            assert rejected.status_code == 422
            body = rejected.json()
            assert body["error"]["code"] == "OUTCOMES_REQUIRED"
            assert body["error"]["field"] == "outcomes"
            assert "Intended Outcome" in body["detail"]
        assert (
            client.get("/api/subjects/sub-a/curriculum").json()["topics"][0]["subtopics"]
            == []
        )

        created = client.post(
            "/api/curriculum/subtopics",
            json={
                **base_payload,
                "outcomes": {"o1": "Explain the invocation boundary."},
            },
        )
        assert created.status_code == 201, created.text
        assert created.json()["outcomes"] == {"o1": "Explain the invocation boundary."}

        # Low-level legacy/fixture creation and updates stay permissive.
        legacy = client.post(
            "/api/curriculum/subtopics",
            json={
                "id": "sub-a.t1.legacy",
                "subject_id": "sub-a",
                "topic_id": "sub-a.t1",
                "title": "Legacy Subtopic",
                "description": "Still editable",
                "outcomes": {},
            },
        )
        assert legacy.status_code == 201, legacy.text
        assert legacy.json()["outcomes"] == {}
        renamed = client.patch(
            "/api/curriculum/subtopics/sub-a.t1.legacy",
            json={"title": "Renamed Legacy", "outcomes": {}},
        )
        assert renamed.status_code == 200, renamed.text
        assert renamed.json()["title"] == "Renamed Legacy"
        assert renamed.json()["outcomes"] == {}
        assert renamed.json()["description"] == "Still editable"
