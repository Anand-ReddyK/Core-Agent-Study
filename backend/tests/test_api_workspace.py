from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app


def _setup(client: TestClient) -> None:
    for sid in ("sub-a", "sub-b"):
        assert client.post("/api/subjects", json={"id": sid, "title": sid}).status_code == 201
        assert client.post(
            "/api/curriculum/topics",
            json={"id": f"{sid}.t1", "subject_id": sid, "title": "T1"},
        ).status_code == 201
        assert client.post(
            "/api/curriculum/subtopics",
            json={"id": f"{sid}.t1.s1", "subject_id": sid, "topic_id": f"{sid}.t1", "title": "S1"},
        ).status_code == 201


def test_flashcards_crud_isolation_and_srs_review(temp_db_paths: dict[str, Path]) -> None:
    with TestClient(create_app()) as client:
        _setup(client)

        # Reject cross-subject subtopic on create
        bad = client.post(
            "/api/flashcards",
            json={
                "subject_id": "sub-a",
                "subtopic_id": "sub-b.t1.s1",
                "front": "Bad",
                "back": "Cross",
            },
        )
        assert bad.status_code == 400

        # Create due card in sub-a and future card in sub-b
        card_a = client.post(
            "/api/flashcards",
            json={
                "id": "card-a1",
                "subject_id": "sub-a",
                "subtopic_id": "sub-a.t1.s1",
                "front": "Q1",
                "back": "A1",
                "due_at": "2020-01-01T00:00:00Z",
            },
        )
        assert card_a.status_code == 201
        future_due = (datetime.now(timezone.utc) + timedelta(days=30)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        card_b = client.post(
            "/api/flashcards",
            json={
                "id": "card-b1",
                "subject_id": "sub-b",
                "subtopic_id": "sub-b.t1.s1",
                "front": "Q2",
                "back": "A2",
                "due_at": future_due,
            },
        )
        assert card_b.status_code == 201

        # Reject moving card-a1 to sub-b's subtopic
        assert client.patch(
            "/api/flashcards/card-a1",
            json={"subtopic_id": "sub-b.t1.s1"},
        ).status_code == 400

        # Filters work
        assert [c["id"] for c in client.get("/api/flashcards?subject_id=sub-a").json()] == ["card-a1"]
        assert [c["id"] for c in client.get("/api/flashcards?due_only=true").json()] == ["card-a1"]
        assert [c["id"] for c in client.get("/api/flashcards?subtopic_id=sub-b.t1.s1").json()] == ["card-b1"]

        # Curriculum shows flashcard count
        sub_a_node = client.get("/api/subjects/sub-a/curriculum").json()["topics"][0]["subtopics"][0]
        assert sub_a_node["flashcard_count"] == 1

        # SRS reviews: 3 -> streak=1, interval=7; 4 -> streak=2, interval=25; 4 -> streak=3, interval=45;
        # 4 -> streak=4, interval=60 (cap); 1 -> streak=0, interval=1; 0 -> streak=0, interval=1.
        expected_steps = [
            (3, 1, 7),
            (4, 2, 25),
            (4, 3, 45),
            (4, 4, 60),
            (1, 0, 1),
            (0, 0, 1),
            (2, 1, 3),
            (2, 2, 5),
        ]
        prev_interval = 1
        prev_streak = 0
        for score, exp_streak, exp_interval in expected_steps:
            rev = client.post("/api/flashcards/card-a1/review", json={"score": score})
            assert rev.status_code == 200
            data = rev.json()
            assert data["card"]["streak"] == exp_streak
            assert data["card"]["interval_days"] == exp_interval
            assert data["card"]["last_score"] == score
            assert data["card"]["last_reviewed_at"] is not None
            assert data["delta"]["previous_streak"] == prev_streak
            assert data["delta"]["new_streak"] == exp_streak
            assert data["delta"]["previous_interval_days"] == prev_interval
            assert data["delta"]["new_interval_days"] == exp_interval
            prev_interval = exp_interval
            prev_streak = exp_streak

        # Out-of-range score rejected
        assert client.post("/api/flashcards/card-a1/review", json={"score": 5}).status_code == 422

        # Explicit null in PATCH rejected with 422
        assert client.patch("/api/flashcards/card-a1", json={"front": None}).status_code == 422

        # Reviewing an archived card returns 409; include_archived=true returns it
        assert client.patch("/api/flashcards/card-a1", json={"archived": True}).status_code == 200
        assert client.post("/api/flashcards/card-a1/review", json={"score": 3}).status_code == 409
        assert client.get("/api/flashcards?subject_id=sub-a").json() == []
        assert [c["id"] for c in client.get("/api/flashcards?subject_id=sub-a&include_archived=true").json()] == ["card-a1"]
        assert client.patch("/api/flashcards/card-a1", json={"archived": False}).status_code == 200

        # Attach glossary term to card-a1, then delete card-a1 and confirm term survives unlinked
        term = client.post(
            "/api/subjects/sub-a/glossary/terms",
            json={"term": "Index", "definition": "Lookup structure", "card_id": "card-a1"},
        )
        assert term.status_code == 201
        assert client.delete("/api/flashcards/card-a1").status_code == 204
        gloss = client.get("/api/subjects/sub-a/glossary").json()
        assert len(gloss["terms"]) == 1
        assert gloss["terms"][0]["card_id"] is None


def test_glossary_sources_and_multi_subject_unlink(temp_db_paths: dict[str, Path]) -> None:
    with TestClient(create_app()) as client:
        _setup(client)

        # Create shared source on sub-a
        src_a = client.post(
            "/api/subjects/sub-a/sources",
            json={
                "id": "SHARED-BOOK",
                "authority_type": "authoritative_textbook",
                "evidence_quality": "primary",
                "title": "Shared Book",
                "apis": ["core"],
                "capabilities": ["technical_semantics"],
                "topics": ["basics"],
            },
        )
        assert src_a.status_code == 201
        assert src_a.json()["subject_ids"] == ["sub-a"]

        # Duplicate without attach_existing rejected
        assert client.post(
            "/api/subjects/sub-b/sources",
            json={
                "id": "SHARED-BOOK",
                "authority_type": "authoritative_textbook",
                "evidence_quality": "primary",
                "title": "Dup",
            },
        ).status_code == 409

        # Attach existing to sub-b
        attached = client.post(
            "/api/subjects/sub-b/sources",
            json={"id": "SHARED-BOOK", "attach_existing": True},
        )
        assert attached.status_code == 201
        assert sorted(attached.json()["subject_ids"]) == ["sub-a", "sub-b"]

        # Create unshared source on sub-a only
        assert client.post(
            "/api/subjects/sub-a/sources",
            json={
                "id": "ONLY-A",
                "authority_type": "primary_documentation",
                "evidence_quality": "primary",
                "title": "Only A",
            },
        ).status_code == 201

        # Reject unsafe URL schemes on create and update
        assert client.post(
            "/api/subjects/sub-a/sources",
            json={
                "id": "BAD-URL",
                "authority_type": "reference",
                "evidence_quality": "reference",
                "url": "javascript:alert(1)",
            },
        ).status_code == 422
        assert client.patch(
            "/api/subjects/sub-a/sources/ONLY-A",
            json={"url": "data:text/html,hi"},
        ).status_code == 422

        # Explicit null in PATCH rejected with 422
        assert client.patch("/api/subjects/sub-a/sources/ONLY-A", json={"title": None}).status_code == 422

        # Cross-subject patch/delete on unlinked source rejected
        assert client.patch("/api/subjects/sub-b/sources/ONLY-A", json={"title": "Nope"}).status_code == 404
        assert client.delete("/api/subjects/sub-b/sources/ONLY-A").status_code == 404

        # Patch shared source without ?update_shared=true returns 409
        assert client.patch(
            "/api/subjects/sub-a/sources/SHARED-BOOK",
            json={"title": "Should Fail"},
        ).status_code == 409

        # Patch shared source with ?update_shared=true updates child lists
        patched_src = client.patch(
            "/api/subjects/sub-a/sources/SHARED-BOOK?update_shared=true",
            json={"title": "Shared Book 2nd Ed", "topics": ["basics", "advanced"]},
        )
        assert patched_src.status_code == 200
        assert patched_src.json()["topics"] == ["basics", "advanced"]

        # Link SHARED-BOOK into glossary terms on both sub-a and sub-b
        ta = client.post(
            "/api/subjects/sub-a/glossary/terms",
            json={"term": "SharedRefA", "definition": "Term in A", "source_ids": ["SHARED-BOOK"]},
        )
        tb = client.post(
            "/api/subjects/sub-b/glossary/terms",
            json={"term": "SharedRefB", "definition": "Term in B", "source_ids": ["SHARED-BOOK"]},
        )
        assert ta.status_code == 201 and tb.status_code == 201

        # Unlink SHARED-BOOK from sub-a: glossary_sources in sub-a cleaned up, sub-b preserved!
        assert client.delete("/api/subjects/sub-a/sources/SHARED-BOOK").status_code == 204
        assert [s["id"] for s in client.get("/api/subjects/sub-a/sources").json()] == ["ONLY-A"]
        sub_a_term = next(t for t in client.get("/api/subjects/sub-a/glossary").json()["terms"] if t["term"] == "SharedRefA")
        assert sub_a_term["source_ids"] == []
        sub_b_sources = client.get("/api/subjects/sub-b/sources").json()
        assert [s["id"] for s in sub_b_sources] == ["SHARED-BOOK"]
        assert sub_b_sources[0]["subject_ids"] == ["sub-b"]
        sub_b_term = next(t for t in client.get("/api/subjects/sub-b/glossary").json()["terms"] if t["term"] == "SharedRefB")
        assert sub_b_term["source_ids"] == ["SHARED-BOOK"]
        assert client.delete(f"/api/subjects/sub-a/glossary/terms/{ta.json()['id']}").status_code == 204
        assert client.delete(f"/api/subjects/sub-b/glossary/terms/{tb.json()['id']}").status_code == 204

        # Unlink last link from sub-b: orphan source row is deleted so re-creating without attach_existing succeeds!
        assert client.delete("/api/subjects/sub-b/sources/SHARED-BOOK").status_code == 204
        assert client.get("/api/subjects/sub-b/sources").json() == []
        recreated = client.post(
            "/api/subjects/sub-b/sources",
            json={
                "id": "SHARED-BOOK",
                "authority_type": "reference",
                "evidence_quality": "reference",
                "title": "Fresh",
            },
        )
        assert recreated.status_code == 201

        # Glossary CRUD & strict subject isolation
        assert client.post("/api/flashcards", json={"id": "cb", "subject_id": "sub-b", "front": "Q", "back": "A"}).status_code == 201
        assert client.post(
            "/api/subjects/sub-a/glossary/terms",
            json={"term": "Bad Card Ref", "definition": "Cross", "card_id": "cb"},
        ).status_code == 400
        assert client.post(
            "/api/subjects/sub-a/glossary/terms",
            json={"term": "Bad Source Ref", "definition": "Cross", "source_ids": ["SHARED-BOOK"]},
        ).status_code == 400
        assert client.post(
            "/api/subjects/sub-a/glossary/terms",
            json={"term": "Bad UsedIn", "definition": "Cross", "used_in": ["sub-b.t1.s1"]},
        ).status_code == 400

        t1 = client.post(
            "/api/subjects/sub-a/glossary/terms",
            json={
                "term": "ACID",
                "definition": "Transaction properties",
                "tier": "must-know",
                "aliases": ["tx guarantees"],
                "avoid": [{"term": "BASE", "why": "opposite model"}],
                "source_ids": ["ONLY-A"],
                "introduced_subtopic_id": "sub-a.t1.s1",
                "used_in": ["sub-a.t1.s1"],
            },
        )
        assert t1.status_code == 201
        tid = t1.json()["id"]
        assert t1.json()["term_key"] == "acid"

        # Duplicate term_key within same subject rejected, allowed in other subject
        assert client.post(
            "/api/subjects/sub-a/glossary/terms",
            json={"term": "acid", "definition": "Dup"},
        ).status_code == 409
        assert client.post(
            "/api/subjects/sub-b/glossary/terms",
            json={"term": "acid", "definition": "Different domain"},
        ).status_code == 201

        # Cross-subject patch/delete rejected
        assert client.patch(f"/api/subjects/sub-b/glossary/terms/{tid}", json={"definition": "x"}).status_code == 404
        assert client.delete(f"/api/subjects/sub-b/glossary/terms/{tid}").status_code == 404

        # Explicit null in PATCH rejected with 422 (not misleading 409)
        assert client.patch(f"/api/subjects/sub-a/glossary/terms/{tid}", json={"term": None}).status_code == 422
        assert client.patch(f"/api/subjects/sub-a/glossary/terms/{tid}", json={"definition": None}).status_code == 422

        # Patch & delete valid
        t1_upd = client.patch(
            f"/api/subjects/sub-a/glossary/terms/{tid}",
            json={"aliases": ["atomicity et al."], "tier": "recognise"},
        )
        assert t1_upd.status_code == 200
        assert t1_upd.json()["aliases"] == ["atomicity et al."]
        assert t1_upd.json()["tier"] == "recognise"
        assert client.delete(f"/api/subjects/sub-a/glossary/terms/{tid}").status_code == 204


def test_glossary_format_fields_surface_cluster_ambiguity_and_links(temp_db_paths: dict[str, Path]) -> None:
    with TestClient(create_app()) as client:
        _setup(client)
        source = client.post(
            "/api/subjects/sub-a/sources",
            json={
                "id": "CLRS",
                "authority_type": "authoritative_textbook",
                "evidence_quality": "primary",
                "title": "Introduction to Algorithms",
            },
        )
        assert source.status_code == 201, source.text

        created = client.post(
            "/api/subjects/sub-a/glossary/terms",
            json={
                "term": "Write Skew",
                "definition": "Two concurrent transactions read overlapping snapshots.",
                "tier": "must-know",
                "cluster": "Concurrency control",
                "ambiguity_note": "Distinguish from lost update.",
                "aliases": ["disjoint write anomaly"],
                "avoid": [
                    {
                        "term": "dirty write",
                        "why": "Dirty write overwrites uncommitted data.",
                    }
                ],
                "source_ids": ["CLRS"],
                "used_in": ["sub-a.t1.s1"],
                "introduced_subtopic_id": "sub-a.t1.s1",
            },
        )
        assert created.status_code == 201, created.text
        data = created.json()
        assert data["cluster"] == "Concurrency control"
        assert data["ambiguity_note"] == "Distinguish from lost update."
        assert data["aliases"] == ["disjoint write anomaly"]
        assert data["avoid"] == [
            {
                "term": "dirty write",
                "why": "Dirty write overwrites uncommitted data.",
            }
        ]
        assert data["source_ids"] == ["CLRS"]
        assert data["used_in"] == ["sub-a.t1.s1"]
        assert data["introduced_subtopic_id"] == "sub-a.t1.s1"
        # Manual REST edits remain learner-owned: no agent session provenance is fabricated.
        assert data["introduced_session_id"] is None
        assert data["introduced_timestamp"] is None
        assert data["archived"] is False
        term_id = data["id"]

        fetched = client.get("/api/subjects/sub-a/glossary").json()["terms"]
        term = next(t for t in fetched if t["id"] == term_id)
        assert term["cluster"] == "Concurrency control"
        assert term["ambiguity_note"] == "Distinguish from lost update."
        assert term["avoid"] == [
            {
                "term": "dirty write",
                "why": "Dirty write overwrites uncommitted data.",
            }
        ]

        patched = client.patch(
            f"/api/subjects/sub-a/glossary/terms/{term_id}",
            json={
                "cluster": "Isolation anomalies",
                "ambiguity_note": "Say write skew explicitly in lessons.",
            },
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["cluster"] == "Isolation anomalies"
        assert patched.json()["ambiguity_note"] == "Say write skew explicitly in lessons."
        assert patched.json()["source_ids"] == ["CLRS"]
        assert patched.json()["used_in"] == ["sub-a.t1.s1"]

        # Optional cluster/ambiguity fields can be cleared explicitly.
        cleared = client.patch(
            f"/api/subjects/sub-a/glossary/terms/{term_id}",
            json={"cluster": None, "ambiguity_note": None},
        )
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["cluster"] is None
        assert cleared.json()["ambiguity_note"] is None

        # Omitted optional fields default to null without dropping other format fields.
        minimal = client.post(
            "/api/subjects/sub-a/glossary/terms",
            json={"term": "Snapshot", "definition": "A consistent view of rows."},
        )
        assert minimal.status_code == 201, minimal.text
        assert minimal.json()["cluster"] is None
        assert minimal.json()["ambiguity_note"] is None
        assert minimal.json()["introduced_session_id"] is None
        assert minimal.json()["introduced_timestamp"] is None
        assert client.delete(f"/api/subjects/sub-a/glossary/terms/{term_id}").status_code == 204


def test_session_lifecycle_transitions(temp_db_paths: dict[str, Path]) -> None:
    with TestClient(create_app()) as client:
        _setup(client)

        created = client.post(
            "/api/sessions",
            json={
                "subject_id": "sub-a",
                "mode": "study",
                "targets": ["sub-a.t1.s1"],
                "provider_id": "openai",
                "model_id": "gpt-4o",
            },
        )
        assert created.status_code == 201
        sid = created.json()["id"]
        assert created.json()["status"] == "active"
        assert created.json()["turn_count"] == 0
        assert created.json()["active_seconds"] == 0.0

        # Empty sessions (0 turns, 0 active_seconds, no summary) do not count as active study
        assert client.get("/api/subjects/sub-a").json()["stats"]["has_active_session"] is False
        assert client.get("/api/subjects/sub-b").json()["stats"]["has_active_session"] is False
        assert client.get("/api/sessions?subject_id=sub-a&exclude_empty=true").json() == []

        # An assistant reply becomes visible and starts the bounded credit interval.
        from app.config import get_settings
        from app.db import connect_db
        from app.runtime.streaming import append_session_turn

        db_path = get_settings().workbench_db_path
        append_session_turn(db_path, session_id=sid, role="user", content="Teach me graphs")
        append_session_turn(db_path, session_id=sid, role="assistant", content="Graphs connect nodes.")
        with connect_db(db_path) as con:
            con.execute(
                "UPDATE sessions SET data_json = ? WHERE id = ?",
                (
                    '{"tutor_credit_started_at": "2020-01-01T00:00:00Z", "tutor_credit_remaining_seconds": 300}',
                    sid,
                ),
            )
            con.commit()

        assert client.get("/api/subjects/sub-a").json()["stats"]["has_active_session"] is True
        non_empty = client.get("/api/sessions?subject_id=sub-a&exclude_empty=true").json()
        assert len(non_empty) == 1
        assert non_empty[0]["turn_count"] == 2
        assert non_empty[0]["active_seconds"] == 300.0

        # Cannot resume an active session
        assert client.post(f"/api/sessions/{sid}/resume").status_code == 409

        # active -> paused flushes active_seconds
        paused = client.post(f"/api/sessions/{sid}/pause")
        assert paused.status_code == 200
        assert paused.json()["status"] == "paused"
        assert paused.json()["active_seconds"] > 0
        flushed_seconds = paused.json()["active_seconds"]
        assert client.get(f"/api/sessions/{sid}").json()["active_seconds"] == flushed_seconds

        # Cannot pause an already paused session
        assert client.post(f"/api/sessions/{sid}/pause").status_code == 409

        # paused -> active
        resumed = client.post(f"/api/sessions/{sid}/resume")
        assert resumed.status_code == 200
        assert resumed.json()["status"] == "active"

        # Explicit null in PATCH rejected with 422
        assert client.patch(f"/api/sessions/{sid}", json={"mode": None}).status_code == 422

        # Patch summary/targets/mode
        patched = client.patch(
            f"/api/sessions/{sid}",
            json={"mode": "revise", "summary": "Covered basics"},
        )
        assert patched.status_code == 200
        assert patched.json()["mode"] == "revise"
        assert patched.json()["summary"] == "Covered basics"

        # Filter sessions
        assert len(client.get("/api/sessions?subject_id=sub-a&status=active").json()) == 1
        assert client.get("/api/sessions?subject_id=sub-b").json() == []

        # active -> closed
        closed = client.post(f"/api/sessions/{sid}/close")
        assert closed.status_code == 200
        assert closed.json()["status"] == "closed"
        assert closed.json()["closed_at"] is not None
        assert closed.json()["ended_at"] is not None

        # Cannot pause/resume/close a closed session
        assert client.post(f"/api/sessions/{sid}/pause").status_code == 409
        assert client.post(f"/api/sessions/{sid}/resume").status_code == 409
        assert client.post(f"/api/sessions/{sid}/close").status_code == 409
