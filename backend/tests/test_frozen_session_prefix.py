"""HTTP/SSE tests for Frozen Session Prefix, deterministic core slices, and inspector sections (#93)."""

from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.db import connect_db, utc_now_iso
from app.domain.knowledge_packs import commit_research_batch
from app.domain.learning_records import create_learning_record
from app.main import create_app
from spec5_support import (
    parse_sse as _parse_sse,
    seed_active_pack as _seed_active_pack,
    seed_provider as _seed_provider,
    seed_subject_curriculum as _seed_subject_curriculum,
)
from study_support import FakeStudyModel


def _create_session(
    client: TestClient,
    *,
    mode: str = "learn",
    targets: list[str] | None = None,
    session_id: str | None = None,
) -> str:
    payload: dict[str, Any] = {
        "subject_id": "db",
        "mode": mode,
        "targets": ["db.mvcc"] if targets is None else targets,
        "provider_id": "openai",
        "model_id": "gpt-4o-mini",
    }
    if session_id is not None:
        payload["id"] = session_id
    resp = client.post("/api/sessions", json=payload)
    assert resp.status_code == 201, resp.text
    return str(resp.json()["id"])


def _tutor_calls(fake: FakeStudyModel, role: str) -> list[list[Any]]:
    return [
        messages
        for messages in fake.recorded_messages
        if messages and f"You are the `{role}`" in str(messages[0].content)
    ]


def _apply_mission(client: TestClient) -> None:
    resp = client.patch(
        "/api/subjects/db/mission",
        json={
            "mission": {
                "why": "Design reliable transactional storage",
                "success_looks_like": ["Explain MVCC isolation and write skew"],
                "constraints": ["Study 30 minutes on weekdays"],
                "out_of_scope": ["Distributed consensus internals"],
            },
            "confirm": True,
        },
    )
    assert resp.status_code == 200, resp.text


def _seed_rich_core_material(client: TestClient, db_path: Path) -> None:
    _apply_mission(client)
    # Prerequisite + unrelated subtopics (db.mvcc comes from seed_subject_curriculum).
    for subtopic_id, title, description, outcomes in (
        (
            "db.layers",
            "Layering Basics",
            "How modules build on lower-level primitives.",
            {"foundation_ready": "Explain layered abstractions."},
        ),
        (
            "db.files",
            "File Formats",
            "Binary storage layouts unrelated to transactions.",
            {"file_ready": "Explain on-disk page headers."},
        ),
    ):
        resp = client.post(
            "/api/curriculum/subtopics",
            json={
                "id": subtopic_id,
                "subject_id": "db",
                "topic_id": "db.tx",
                "title": title,
                "description": description,
                "outcomes": outcomes,
            },
        )
        assert resp.status_code == 201, resp.text
    prereq = client.put(
        "/api/curriculum/subtopics/db.mvcc/prerequisites",
        json={"prerequisite_ids": ["db.layers"]},
    )
    assert prereq.status_code == 200, prereq.text
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute(
                """
                INSERT INTO progress_subtopics (subtopic_id, subject_id, mastery, confidence, updated_at)
                VALUES ('db.layers', 'db', 3.2, 0.8, ?)
                ON CONFLICT(subtopic_id) DO UPDATE SET mastery = excluded.mastery,
                    confidence = excluded.confidence, updated_at = excluded.updated_at
                """,
                (utc_now_iso(),),
            )
    _seed_active_pack(db_path)

    # Current note for the target.
    note = client.put(
        "/api/subjects/db/notes/db.mvcc",
        json={"title": "MVCC Working Notes", "content_markdown": "FROZEN_NOTE_MARKER snapshot visibility."},
    )
    assert note.status_code == 200, note.text

    # Glossary slices: relationship, prerequisite, lexical match, and unrelated term.
    for term_payload in (
        {
            "term": "Snapshot Isolation",
            "definition": "Transactions read a consistent committed snapshot.",
            "tier": "must-know",
            "cluster": "Isolation levels",
            "aliases": ["SI"],
            "avoid": [{"term": "snapshot lock", "why": "Reads do not take locks."}],
            "source_ids": ["src-pg-docs"],
            "used_in": ["db.mvcc"],
            "introduced_subtopic_id": "db.mvcc",
        },
        {
            "term": "Layered Module",
            "definition": "Building block that depends only on lower layers.",
            "tier": "recognise",
            "used_in": ["db.layers"],
        },
        {
            "term": "Write Skew",
            "definition": "Anomaly where disjoint writes violate an invariant.",
            "tier": "must-know",
        },
        {
            "term": "Harmonic Cadence",
            "definition": "Unrelated music theory term.",
            "tier": "must-know",
        },
    ):
        resp = client.post("/api/subjects/db/glossary/terms", json=term_payload)
        assert resp.status_code == 201, resp.text

    # Compact resource index with gap markers, archived resource, and a hidden excerpt.
    source_resp = client.post(
        "/api/subjects/db/sources",
        json={
            "id": "src-mvcc-guide",
            "authority_type": "reference",
            "evidence_quality": "reference",
            "title": "MVCC Field Guide",
            "url": "https://example.test/mvcc-guide",
        },
    )
    assert source_resp.status_code == 201, source_resp.text
    resource = client.post(
        "/api/subjects/db/resources",
        json={
            "source_id": "src-mvcc-guide",
            "kind": "knowledge",
            "annotation": "FROZEN_RESOURCE_ANNOTATION covers isolation internals.",
        },
    )
    assert resource.status_code == 201, resource.text
    resource_id = resource.json()["id"]
    archived_source = client.post(
        "/api/subjects/db/sources",
        json={
            "id": "src-archived-guide",
            "authority_type": "reference",
            "evidence_quality": "reference",
            "title": "Archived Guide",
            "url": "https://example.test/archived",
        },
    )
    assert archived_source.status_code == 201, archived_source.text
    archived = client.post(
        "/api/subjects/db/resources",
        json={
            "source_id": "src-archived-guide",
            "kind": "knowledge",
            "annotation": "ARCHIVED_RESOURCE_MARKER",
            "archived": True,
        },
    )
    assert archived.status_code == 201, archived.text
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute(
                """
                UPDATE resources SET read_excerpt = ?, read_excerpt_fetched_at = ?
                WHERE id = ?
                """,
                ("FROZEN_READ_EXCERPT_DO_NOT_SHOW", utc_now_iso(), resource_id),
            )
    open_gap = client.post(
        "/api/subjects/db/resource-gaps",
        json={"title": "OPEN_GAP_MARKER", "status": "open"},
    )
    assert open_gap.status_code == 201, open_gap.text
    covered_gap = client.post(
        "/api/subjects/db/resource-gaps",
        json={
            "title": "COVERED_GAP_MARKER",
            "status": "covered",
            "resolving_resource_id": resource_id,
        },
    )
    assert covered_gap.status_code == 201, covered_gap.text

    # Learning Records: relevant subtopic, outcome, general, unrelated, and superseded.
    with closing(connect_db(db_path)) as con:
        create_learning_record(
            con,
            "db",
            title="LR_TARGET_SUBTOPIC_MARKER",
            what_learned="Learner explained snapshot visibility.",
            teaching_implication="Move to write skew examples.",
            subtopic_ids=["db.mvcc"],
        )
        create_learning_record(
            con,
            "db",
            title="LR_TARGET_OUTCOME_MARKER",
            what_learned="Learner connected isolation to outcomes.",
            teaching_implication="Use assessment scenario next.",
            outcome_ids=["interview_ready"],
        )
        create_learning_record(
            con,
            "db",
            title="LR_GENERAL_MARKER",
            what_learned="Learner prefers concrete examples.",
            teaching_implication="Open with a worked scenario.",
        )
        create_learning_record(
            con,
            "db",
            title="LR_UNRELATED_MARKER",
            what_learned="File header detail unrelated to target.",
            teaching_implication="Keep out of MVCC context.",
            subtopic_ids=["db.files"],
        )
        old = create_learning_record(
            con,
            "db",
            title="LR_SUPERSEDED_OLD_MARKER",
            what_learned="Old understanding.",
            teaching_implication="Old implication.",
            subtopic_ids=["db.mvcc"],
        )
        create_learning_record(
            con,
            "db",
            title="LR_SUPERSEDING_NEW_MARKER",
            what_learned="New understanding.",
            teaching_implication="New implication.",
            subtopic_ids=["db.mvcc"],
            supersedes_id=old["id"],
        )

    # Bulky material that must stay out of the frozen core.
    anchor = client.post(
        "/api/subjects/db/teaching-anchors",
        json={
            "subtopic_id": "db.mvcc",
            "title": "OMITTED_ANCHOR_TITLE",
            "scenario": "OMITTED_ANCHOR_SCENARIO",
            "explanation_hook": "OMITTED_ANCHOR_HOOK",
            "mental_model": "OMITTED_ANCHOR_MODEL",
        },
    )
    assert anchor.status_code == 201, anchor.text
    card = client.post(
        "/api/flashcards",
        json={
            "subject_id": "db",
            "subtopic_id": "db.mvcc",
            "front": "OMITTED_FLASHCARD_FRONT",
            "back": "OMITTED_FLASHCARD_BACK",
        },
    )
    assert card.status_code == 201, card.text
    now = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute(
                """
                INSERT OR IGNORE INTO sessions (id, subject_id, mode, targets_json, status, started_at, created_at, updated_at)
                VALUES ('sess-old', 'db', 'learn', '["db.mvcc"]', 'closed', ?, ?, ?)
                """,
                (now, now, now),
            )
            con.execute(
                """
                INSERT INTO session_summaries (id, session_id, subject_id, subtopic_id, covered_json, understood_json, struggled_json, summary_text, created_at)
                VALUES ('sum-omitted', 'sess-old', 'db', 'db.mvcc', '[]', '[]', '[]', 'OMITTED_SESSION_SUMMARY', ?)
                """,
                (now,),
            )
            con.execute(
                """
                INSERT INTO lesson_pages (subtopic_id, subject_id, summary_markdown, generated_reason, updated_at)
                VALUES ('db.mvcc', 'db', 'OMITTED_LESSON_PAGE_MARKER', 'on_demand', ?)
                ON CONFLICT(subtopic_id) DO UPDATE SET summary_markdown = excluded.summary_markdown
                """,
                (now,),
            )
            con.execute(
                """
                INSERT INTO visual_artifacts (artifact_id, subject_id, subtopic_id, title, description, html_content, created_at, updated_at)
                VALUES ('art-omitted', 'db', 'db.mvcc', 'OMITTED_ARTIFACT_TITLE', 'desc', '<p>OMITTED_ARTIFACT_HTML</p>', ?, ?)
                """,
                (now, now),
            )


def test_learn_prefix_is_constant_across_turns_tool_loops_reload_and_mutation(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    fake = FakeStudyModel(
        reply_text="Grounded explanation.",
        scripted_tool_calls=[
            {
                "id": "call-prefix-anchor",
                "name": "save_teaching_anchor",
                "args": {
                    "subtopic_id": "db.mvcc",
                    "title": "Prefix Stability Anchor",
                    "scenario": "Snapshot example.",
                    "explanation_hook": "Stable head.",
                    "mental_model": "Frozen system bytes.",
                },
            }
        ],
    )
    app.state.model_factory = lambda provider, model_id, session_id=None: fake

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(temp_db_paths["workbench_db"])
        assert client.put(
            "/api/settings/diagnostics",
            json={"prompt_capture_enabled": True},
        ).status_code == 200

        session_id = _create_session(client)
        opener = client.post("/api/chat/stream", json={"session_id": session_id, "opener": True})
        assert opener.status_code == 200, opener.text
        _parse_sse(opener.text)

        # Tool loop within the first turn called the model twice with the same prefix.
        calls = _tutor_calls(fake, "learn")
        assert len(calls) >= 2
        prefix = str(calls[0][0].content)
        assert all(str(messages[0].content) == prefix for messages in calls)
        assert any(isinstance(m, ToolMessage) for m in calls[1])

        # Stored frozen prefix is inspectable and matches the sent leading bytes.
        captured = client.get(f"/api/sessions/{session_id}/opening-prompt").json()
        assert captured["captured"] is True
        sections = {section["title"]: section["content"] for section in captured["sections"]}
        assert "Frozen Session Prefix" in sections
        assert sections["Frozen Session Prefix"] == prefix

        # Mutating dynamic subject material after open must not rebuild the prefix.
        assert client.put(
            "/api/subjects/db/notes/db.mvcc",
            json={"title": "Late Note", "content_markdown": "LATE_NOTE_MUST_NOT_APPEAR"},
        ).status_code == 200
        assert client.post(
            "/api/subjects/db/glossary/terms",
            json={
                "term": "Late Term",
                "definition": "LATE_GLOSSARY_MUST_NOT_APPEAR",
                "used_in": ["db.mvcc"],
            },
        ).status_code == 201
        assert client.patch(
            "/api/subjects/db/mission",
            json={
                "mission": {
                    "why": "LATE_MISSION_MUST_NOT_APPEAR",
                    "success_looks_like": ["Late success marker"],
                    "constraints": [],
                    "out_of_scope": [],
                },
                "confirm": True,
            },
        ).status_code == 200

        fake.scripted_tool_calls = []
        turn_two = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Continue with the same lesson."},
        )
        assert turn_two.status_code == 200, turn_two.text
        _parse_sse(turn_two.text)
        calls = _tutor_calls(fake, "learn")
        assert len(calls) == 3
        assert str(calls[-1][0].content) == prefix
        assert "LATE_NOTE_MUST_NOT_APPEAR" not in str(calls[-1][0].content)
        assert "LATE_GLOSSARY_MUST_NOT_APPEAR" not in str(calls[-1][0].content)
        assert "LATE_MISSION_MUST_NOT_APPEAR" not in str(calls[-1][0].content)

        # Pause then resume keeps stored prefix.
        assert client.post(f"/api/sessions/{session_id}/pause").status_code == 200
        blocked = client.post(f"/api/sessions/{session_id}/resume")
        assert blocked.status_code == 409, blocked.text
        assert blocked.json()["error"]["code"] == "pack_missing"
        pack_url = "/api/subjects/db/knowledge-packs/db.mvcc"
        stale_pack = client.get(pack_url).json()
        refreshed = client.put(pack_url, json={**stale_pack["pack"], "expected_revision": stale_pack["latest_revision"]})
        assert refreshed.status_code == 200, refreshed.text
        assert client.post(f"/api/sessions/{session_id}/resume").status_code == 200
    # Reload app + checkpointer + same temporary SQLite state.
    app2 = create_app()
    app2.state.model_factory = lambda provider, model_id, session_id=None: fake
    with TestClient(app2) as client2:
        turn_three = client2.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Reloaded session turn."},
        )
        assert turn_three.status_code == 200, turn_three.text
        _parse_sse(turn_three.text)
        calls = _tutor_calls(fake, "learn")
        assert len(calls) == 4
        assert str(calls[-1][0].content) == prefix
        reopened = client2.get(f"/api/sessions/{session_id}/opening-prompt").json()
        reopened_sections = {section["title"]: section["content"] for section in reopened["sections"]}
        assert reopened_sections["Frozen Session Prefix"] == prefix


def test_core_slices_include_required_material_exclude_bulky_material_and_are_deterministic(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    fake = FakeStudyModel(reply_text="Grounded slice explanation.")
    app.state.model_factory = lambda provider, model_id, session_id=None: fake
    db_path = temp_db_paths["workbench_db"]

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_rich_core_material(client, db_path)

        first_id = _create_session(client, session_id="sess-slices-a")
        first = client.post(
            "/api/chat/stream",
            json={"session_id": first_id, "message": "Teach me MVCC."},
        )
        assert first.status_code == 200, first.text
        _parse_sse(first.text)
        first_prompt = str(_tutor_calls(fake, "learn")[0][0].content)

        second_id = _create_session(client, session_id="sess-slices-b")
        second = client.post(
            "/api/chat/stream",
            json={"session_id": second_id, "message": "Teach me MVCC."},
        )
        assert second.status_code == 200, second.text
        _parse_sse(second.text)
        second_prompt = str(_tutor_calls(fake, "learn")[1][0].content)
        assert first_prompt == second_prompt

        # Included deterministic core slices.
        assert first_prompt.count("# Mission") == 1
        assert "## Why" in first_prompt
        assert "Design reliable transactional storage" in first_prompt
        assert "Explain MVCC isolation and write skew" in first_prompt
        assert "Out of scope" in first_prompt
        assert "- interview_ready: Explain MVCC visibility rules and write skew." in first_prompt
        assert "Layering Basics" in first_prompt
        assert "db.layers" in first_prompt
        assert "mastery=3.20" in first_prompt
        assert "MVCC keeps row versions with transaction IDs" in first_prompt
        assert "src-pg-docs" in first_prompt
        assert '"section": "13.1"' in first_prompt or '"section":"13.1"' in first_prompt
        assert "Snapshot isolation still permits write skew." in first_prompt
        assert "FROZEN_NOTE_MARKER" in first_prompt
        assert "Snapshot Isolation" in first_prompt
        assert "Layered Module" in first_prompt
        assert "Write Skew" in first_prompt
        assert "MVCC Field Guide" in first_prompt
        assert "FROZEN_RESOURCE_ANNOTATION" in first_prompt
        assert "OPEN_GAP_MARKER" in first_prompt
        assert "COVERED_GAP_MARKER" in first_prompt
        assert "LR_TARGET_SUBTOPIC_MARKER" in first_prompt
        assert "LR_TARGET_OUTCOME_MARKER" in first_prompt
        assert "LR_GENERAL_MARKER" in first_prompt
        assert "LR_SUPERSEDING_NEW_MARKER" in first_prompt

        # Excluded bulky/unrelated material.
        for omitted in (
            "OMITTED_SESSION_SUMMARY",
            "OMITTED_ANCHOR_TITLE",
            "OMITTED_ANCHOR_SCENARIO",
            "OMITTED_FLASHCARD_FRONT",
            "OMITTED_FLASHCARD_BACK",
            "OMITTED_LESSON_PAGE_MARKER",
            "OMITTED_ARTIFACT_TITLE",
            "OMITTED_ARTIFACT_HTML",
            "FROZEN_READ_EXCERPT_DO_NOT_SHOW",
            "ARCHIVED_RESOURCE_MARKER",
            "Harmonic Cadence",
            "LR_UNRELATED_MARKER",
            "LR_SUPERSEDED_OLD_MARKER",
        ):
            assert omitted not in first_prompt, f"unexpected bulky material in prefix: {omitted}"


def test_multi_target_core_slices_render_each_target_once_and_dedupe_shared_blocks(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    fake = FakeStudyModel(reply_text="Multi target explanation.")
    app.state.model_factory = lambda provider, model_id, session_id=None: fake
    db_path = temp_db_paths["workbench_db"]
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _apply_mission(client)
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
        _seed_active_pack(db_path)
        now = utc_now_iso()
        with closing(connect_db(db_path)) as con:
            with con:
                con.execute(
                    """
                    INSERT OR IGNORE INTO sources (id, authority_type, evidence_quality, status, title, url, created_at, updated_at)
                    VALUES ('src-pg-btree', 'primary_documentation', 'primary', 'active', 'PostgreSQL B-Tree Docs', 'https://www.postgresql.org/docs/current/btree.html', ?, ?)
                    """,
                    (now, now),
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
                                "claim_id": "c2",
                                "statement": "B-Tree leaves keep sorted keys.",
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

        session_id = _create_session(
            client,
            session_id="sess-multi",
            targets=["db.mvcc", "db.btree"],
        )
        stream = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Teach both targets."},
        )
        assert stream.status_code == 200, stream.text
        _parse_sse(stream.text)
        prompt = str(_tutor_calls(fake, "learn")[0][0].content)
        assert prompt.count("### Target Subtopic: MVCC Isolation (db.mvcc)") == 1
        assert prompt.count("### Target Subtopic: B-Tree Indexes (db.btree)") == 1
        assert prompt.count("# Mission") == 1
        assert prompt.count("### Relevant Glossary") <= 1
        assert prompt.count("### Resource Index") == 0 or prompt.count("### Resource Index") == 1
        assert prompt.count("### Relevant Learning Records") <= 1


def test_missing_stored_prefix_is_built_once_and_reused_on_resume_and_revise(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    fake = FakeStudyModel(
        reply_text="Grounded resume reply.",
        scripted_tool_calls=[
            {
                "id": "call-revise-anchor",
                "name": "reference_visual_artifact",
                "args": {"artifact_id": "missing-art"},
            }
        ],
    )
    app.state.model_factory = lambda provider, model_id, session_id=None: fake
    db_path = temp_db_paths["workbench_db"]
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(db_path)
        revise_id = _create_session(
            client,
            mode="revise",
            session_id="sess-revise-migrate",
        )
        # Simulate a pre-migration session that has no stored frozen prefix.
        with closing(connect_db(db_path)) as con:
            with con:
                con.execute(
                    "UPDATE sessions SET data_json = '{}' WHERE id = ?",
                    (revise_id,),
                )
        first = client.post(
            "/api/chat/stream",
            json={"session_id": revise_id, "message": "Resume revising MVCC."},
        )
        assert first.status_code == 200, first.text
        _parse_sse(first.text)
        calls = _tutor_calls(fake, "revise")
        assert len(calls) >= 2
        prefix = str(calls[0][0].content)
        assert all(str(messages[0].content) == prefix for messages in calls)
        with closing(connect_db(db_path)) as con:
            row = con.execute(
                "SELECT data_json FROM sessions WHERE id = ?",
                (revise_id,),
            ).fetchone()
        import json as _json

        stored = _json.loads(row["data_json"])["frozen_session_prefix"]
        assert stored["mode"] == "revise"
        assert stored["text"] == prefix

        # Mutate dynamic material and resume; stored bytes must stay unchanged.
        assert client.put(
            "/api/subjects/db/notes/db.mvcc",
            json={"title": "Post Migration Note", "content_markdown": "LATE_REVISE_NOTE"},
        ).status_code == 200
        assert client.post(f"/api/sessions/{revise_id}/pause").status_code == 200
        assert client.post(f"/api/sessions/{revise_id}/resume").status_code == 200
        fake.scripted_tool_calls = []
        second = client.post(
            "/api/chat/stream",
            json={"session_id": revise_id, "message": "Continue revising."},
        )
        assert second.status_code == 200, second.text
        _parse_sse(second.text)
        calls = _tutor_calls(fake, "revise")
        assert str(calls[-1][0].content) == prefix
        assert "LATE_REVISE_NOTE" not in prefix


def test_prompt_inspector_captures_first_user_turn_and_separates_transcript_section(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    fake = FakeStudyModel(reply_text="Grounded first reply.")
    app.state.model_factory = lambda provider, model_id, session_id=None: fake
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(temp_db_paths["workbench_db"])
        assert client.put(
            "/api/settings/diagnostics",
            json={"prompt_capture_enabled": True},
        ).status_code == 200
        session_id = _create_session(client)
        stream = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "INITIAL_LEARNER_PROMPT"},
        )
        assert stream.status_code == 200, stream.text
        _parse_sse(stream.text)
        actual = _tutor_calls(fake, "learn")[0]
        assert [getattr(message, "type", "") for message in actual] == ["system", "human"]
        captured = client.get(f"/api/sessions/{session_id}/opening-prompt").json()
        assert captured["captured"] is True
        assert [message["role"] for message in captured["messages"]] == ["system", "user"]
        sections = {section["title"]: section["content"] for section in captured["sections"]}
        assert sections["Frozen Session Prefix"] == str(actual[0].content)
        assert "INITIAL_LEARNER_PROMPT" in sections["Transcript"]
        assert "get_topic_context" not in sections["Tool Schemas"]


def test_learn_and_revise_retire_get_topic_context_and_inspector_shows_cache_sections(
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
        assert client.put(
            "/api/settings/diagnostics",
            json={"prompt_capture_enabled": True},
        ).status_code == 200

        learn_id = _create_session(client)
        opener = client.post("/api/chat/stream", json={"session_id": learn_id, "opener": True})
        assert opener.status_code == 200, opener.text
        _parse_sse(opener.text)
        tool_names = {tool.name for tool in fake.bound_tools}
        assert "get_topic_context" not in tool_names
        assert {"save_teaching_anchor", "record_formal_assessment", "record_learning_record"} <= tool_names
        assert "record_assessment" not in tool_names
        actual_prompt = str(_tutor_calls(fake, "learn")[0][0].content)

        captured = client.get(f"/api/sessions/{learn_id}/opening-prompt").json()
        assert captured["captured"] is True
        sections = {section["title"]: section for section in captured["sections"]}
        assert set(sections) >= {
            "Frozen Session Prefix",
            "Tail Corrections",
            "Tool Schemas",
            "Transcript",
        }
        assert sections["Frozen Session Prefix"]["content"] == actual_prompt
        assert "get_topic_context" not in sections["Tool Schemas"]["content"]
        assert "save_teaching_anchor" in sections["Tool Schemas"]["content"]
        assert "record_formal_assessment" in sections["Tool Schemas"]["content"]

        # Mutating DB after capture does not rebuild inspector sections.
        assert client.put(
            "/api/subjects/db/notes/db.mvcc",
            json={"title": "After Capture", "content_markdown": "INSPECTOR_AFTER_CAPTURE"},
        ).status_code == 200
        recaptured = client.get(f"/api/sessions/{learn_id}/opening-prompt").json()
        assert {s["title"]: s["content"] for s in recaptured["sections"]}[
            "Frozen Session Prefix"
        ] == actual_prompt
        assert "INSPECTOR_AFTER_CAPTURE" not in json.dumps(recaptured)

        fake.scripted_tool_calls = []
        revise_id = _create_session(client, mode="revise", session_id="sess-revise-tools")
        revise_stream = client.post(
            "/api/chat/stream",
            json={"session_id": revise_id, "message": "Revise MVCC."},
        )
        assert revise_stream.status_code == 200, revise_stream.text
        _parse_sse(revise_stream.text)
        revise_tool_names = {tool.name for tool in fake.bound_tools}
        assert "get_topic_context" not in revise_tool_names
        assert "record_formal_assessment" in revise_tool_names
        assert "record_assessment" not in revise_tool_names
        revise_prompt = str(_tutor_calls(fake, "revise")[0][0].content)
        assert "## Revision Rules" in revise_prompt
        assert "MVCC keeps row versions" in revise_prompt
