from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app


def _make_client() -> TestClient:
    return TestClient(create_app())


def test_subjects_crud_and_summary_stats(temp_db_paths: dict[str, Path]) -> None:
    with _make_client() as client:
        # Initially empty
        resp = client.get("/api/subjects")
        assert resp.status_code == 200
        assert resp.json() == []

        # Create subject with goal, cadence, milestones
        payload = {
            "id": "python-prep",
            "title": "Python Prep",
            "description": "Fluency and internals",
            "order_index": 1,
            "goal": {
                "purpose": "Backend interviews",
                "urgency": "high",
                "target_depth": "deep",
                "target_date": "2027-02-01",
                "coaching_profile": "direct-drills",
            },
            "cadence": {
                "frequency": "daily",
                "target_session_minutes": 45,
                "days_between_nudges": 2,
                "preferred_days": ["mon", "wed", "fri"],
            },
            "milestones": [
                {
                    "id": "working-fluency",
                    "label": "Working Fluency",
                    "description": "Comfortable writing idiomatic Python",
                    "default_level": 2.0,
                    "tier_thresholds": {"core": 2.0},
                    "subtopic_thresholds": {},
                }
            ],
        }
        created = client.post("/api/subjects", json=payload)
        assert created.status_code == 201
        body = created.json()
        assert body["id"] == "python-prep"
        assert body["goal"]["purpose"] == "Backend interviews"
        assert body["cadence"]["target_session_minutes"] == 45
        assert body["milestones"][0]["id"] == "working-fluency"
        assert body["stats"]["topic_count"] == 0
        assert body["stats"]["subtopic_count"] == 0
        assert body["stats"]["notes_count"] == 0
        assert body["stats"]["due_flashcard_count"] == 0
        assert body["stats"]["average_mastery"] == 0.0
        assert body["stats"]["has_active_session"] is False

        # Duplicate ID rejected
        dup = client.post("/api/subjects", json=payload)
        assert dup.status_code == 409

        # Invalid slug rejected
        bad = client.post("/api/subjects", json={"id": "Bad Slug!", "title": "Oops"})
        assert bad.status_code == 422

        # List includes created subject
        listed = client.get("/api/subjects")
        assert listed.status_code == 200
        assert [item["id"] for item in listed.json()] == ["python-prep"]

        # Patch updates subset of fields cleanly
        patched = client.patch(
            "/api/subjects/python-prep",
            json={
                "title": "Python Mastery",
                "goal": {
                    "purpose": "Production services",
                    "urgency": "medium",
                    "target_depth": "practical",
                },
            },
        )
        assert patched.status_code == 200
        assert patched.json()["title"] == "Python Mastery"
        assert patched.json()["goal"]["purpose"] == "Production services"
        assert patched.json()["cadence"]["frequency"] == "daily"

        # Get single
        fetched = client.get("/api/subjects/python-prep")
        assert fetched.status_code == 200
        assert fetched.json()["title"] == "Python Mastery"

        # Patch rejects explicit null for non-nullable fields
        assert client.patch("/api/subjects/python-prep", json={"title": None}).status_code == 422
        assert client.patch("/api/subjects/python-prep", json={"goal": None}).status_code == 422

        # Delete
        deleted = client.delete("/api/subjects/python-prep")
        assert deleted.status_code == 204
        assert client.get("/api/subjects/python-prep").status_code == 404


def test_subject_import_atomic_success_and_rollback(temp_db_paths: dict[str, Path]) -> None:
    with _make_client() as client:
        # Cycle in prerequisites must roll back the entire import
        cyclic_payload = {
            "subject": {"id": "cyclic-sub", "title": "Cyclic"},
            "topics": [
                {
                    "id": "cyclic-sub.t1",
                    "title": "Topic 1",
                    "subtopics": [
                        {
                            "id": "cyclic-sub.t1.a",
                            "title": "A",
                            "prerequisites": ["cyclic-sub.t1.b"],
                        },
                        {
                            "id": "cyclic-sub.t1.b",
                            "title": "B",
                            "prerequisites": ["cyclic-sub.t1.a"],
                        },
                    ],
                }
            ],
            "flashcards": [
                {"id": "cyclic-card-1", "subtopic_id": "cyclic-sub.t1.a", "front": "Q", "back": "A"}
            ],
        }
        bad = client.post("/api/subjects/import", json=cyclic_payload)
        assert bad.status_code == 400
        assert client.get("/api/subjects/cyclic-sub").status_code == 404
        assert client.get("/api/flashcards").json() == []

        # Valid full import succeeds atomically
        valid_payload = {
            "subject": {
                "id": "rust-lab",
                "title": "Rust Lab",
                "description": "Ownership and concurrency",
                "goal": {"purpose": "Systems hobby", "urgency": "low"},
                "cadence": {"frequency": "weekly", "target_session_minutes": 30},
                "milestones": [
                    {"id": "basics", "label": "Basics", "default_level": 2.0}
                ],
            },
            "sources": [
                {
                    "id": "RUST-BOOK",
                    "authority_type": "primary_documentation",
                    "evidence_quality": "primary",
                    "title": "The Rust Book",
                    "url": "https://doc.rust-lang.org/book/",
                    "apis": ["std"],
                    "capabilities": ["technical_semantics"],
                    "topics": ["ownership"],
                }
            ],
            "topics": [
                {
                    "id": "rust-lab.mem",
                    "title": "Memory",
                    "order_index": 0,
                    "subtopics": [
                        {
                            "id": "rust-lab.mem.own",
                            "title": "Ownership",
                            "order_index": 0,
                            "tier": "core",
                            "source_ids": ["RUST-BOOK"],
                        },
                        {
                            "id": "rust-lab.mem.borrow",
                            "title": "Borrowing",
                            "order_index": 2,
                            "tier": "core",
                            "prerequisites": ["rust-lab.mem.own"],
                            "source_ids": ["RUST-BOOK"],
                        },
                    ],
                }
            ],
            "flashcards": [
                {
                    "id": "rust-card-1",
                    "subtopic_id": "rust-lab.mem.own",
                    "front": "How many owners can a value have?",
                    "back": "Exactly one owner at a time.",
                    "interval_days": 0,
                    "due_at": "2020-01-01T00:00:00Z",
                }
            ],
            "glossary_terms": [
                {
                    "term": "Owner",
                    "definition": "The variable responsible for dropping a value.",
                    "tier": "must-know",
                    "aliases": ["ownership holder"],
                    "avoid": [{"term": "pointer", "why": "not interchangeable"}],
                    "source_ids": ["RUST-BOOK"],
                    "introduced_subtopic_id": "rust-lab.mem.own",
                    "used_in": ["rust-lab.mem.borrow"],
                    "card_id": "rust-card-1",
                }
            ],
            "notes": [
                {
                    "subtopic_id": "rust-lab.mem.own",
                    "title": "Ownership Notes",
                    "content_markdown": "# Ownership\nEach value has a single owner.",
                }
            ],
        }
        ok = client.post("/api/subjects/import", json=valid_payload)
        assert ok.status_code == 201
        stats = ok.json()["stats"]
        assert stats["topic_count"] == 1
        assert stats["subtopic_count"] == 2
        assert stats["notes_count"] == 1
        assert stats["due_flashcard_count"] == 1

        # Explicit order_index: 0 and interval_days: 0 were preserved
        tree = client.get("/api/subjects/rust-lab/curriculum").json()
        assert tree["topics"][0]["order_index"] == 0
        assert tree["topics"][0]["subtopics"][0]["order_index"] == 0
        assert "safe_practical" not in tree["topics"][0]["subtopics"][0]
        assert client.get("/api/flashcards?subject_id=rust-lab").json()[0]["interval_days"] == 0

        # Reject javascript: URL on import
        bad_url_import = {
            "subject": {"id": "bad-url-sub", "title": "Bad URL"},
            "sources": [
                {
                    "id": "XSS",
                    "authority_type": "reference",
                    "evidence_quality": "reference",
                    "url": "javascript:alert(1)",
                }
            ],
        }
        assert client.post("/api/subjects/import", json=bad_url_import).status_code == 422

        # Verify deleting subject cleans up orphan source
        assert client.delete("/api/subjects/rust-lab").status_code == 204
        assert client.get("/api/subjects/rust-lab").status_code == 404


def test_rest_endpoints_serve_migrated_legacy_data(temp_db_paths: dict[str, Path]) -> None:
    from app.migration import migrate_legacy_data

    repo_root = Path(__file__).resolve().parents[2]
    migrate_legacy_data(
        repo_root / "state" / "study.db",
        repo_root / "notes",
        temp_db_paths["workbench_db"],
    )

    with _make_client() as client:
        subjects = client.get("/api/subjects")
        assert subjects.status_code == 200
        by_id = {s["id"]: s for s in subjects.json()}
        assert set(by_id) == {"db", "oop", "os", "cn"}
        assert by_id["db"]["stats"]["subtopic_count"] == 21
        assert by_id["db"]["stats"]["due_flashcard_count"] == 7
        assert by_id["db"]["stats"]["notes_count"] == 2
        assert any(m["id"] == "safe-target" for m in by_id["db"]["milestones"])
        assert all(m["label"] for m in by_id["db"]["milestones"])

        tree = client.get("/api/subjects/db/curriculum")
        assert tree.status_code == 200
        first_sub = tree.json()["topics"][0]["subtopics"][0]
        assert "safe-target" in first_sub["milestone_thresholds"]
        assert client.get("/api/subjects/db/notes").status_code == 200
        assert len(client.get("/api/flashcards").json()) == 46
        assert len(client.get("/api/subjects/db/glossary").json()["terms"]) == 32
        assert len(client.get("/api/subjects/db/sources").json()) == 14
        assert len(client.get("/api/sessions").json()) == 13
        closed_sessions = client.get("/api/sessions?status=closed").json()
        active_sessions = client.get("/api/sessions?status=active").json()
        assert len(closed_sessions) == 12
        assert len(active_sessions) == 1
        assert client.post(f"/api/sessions/{closed_sessions[0]['id']}/close").status_code == 409
