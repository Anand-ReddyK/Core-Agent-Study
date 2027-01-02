"""HTTP/SSE tests for the durable study timeline, summary history hooks, and focused Lesson Pages."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import closing
import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from pydantic import Field

from app.db import connect_db, dump_json, init_db, utc_now_iso
from app.domain.knowledge_packs import commit_research_batch
from app.main import create_app
from app.schema import SCHEMA_V1_SQL
from spec5_support import seed_legacy_assessment_session


def _parse_sse(raw: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for block in raw.split("\n\n"):
        if not block.strip():
            continue
        name = ""
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                name = line[len("event:") :].strip()
            elif line.startswith("data:"):
                data_lines.append(line[len("data:") :].strip())
        if name and data_lines:
            events.append((name, json.loads("\n".join(data_lines))))
    return events


class ScriptedModel(BaseChatModel):
    scripted_tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    reply_text: str = "Grounded reply from the Knowledge Pack."
    bound_tools: list[Any] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "scripted-study-timeline"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "ScriptedModel":
        return self.model_copy(update={"bound_tools": list(tools)})

    def _build_reply(self, messages: list[BaseMessage]) -> AIMessage:
        last_human = max(
            (i for i, m in enumerate(messages) if isinstance(m, HumanMessage)),
            default=-1,
        )
        since_human = messages[last_human + 1 :]
        has_tool_result = any(isinstance(m, ToolMessage) for m in since_human)
        if self.scripted_tool_calls and not has_tool_result:
            return AIMessage(
                content="Proposing this.",
                tool_calls=list(self.scripted_tool_calls),
            )
        if has_tool_result:
            tool = [m for m in since_human if isinstance(m, ToolMessage)][-1]
            return AIMessage(content=f"Done: {tool.content}")
        return AIMessage(content=self.reply_text)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=self._build_reply(messages))])

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        msg = self._build_reply(messages)
        if msg.tool_calls:
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content=msg.content,
                    tool_call_chunks=[
                        {
                            "name": tc["name"],
                            "args": json.dumps(tc["args"]),
                            "id": tc["id"],
                            "index": idx,
                        }
                        for idx, tc in enumerate(msg.tool_calls)
                    ],
                )
            )
        else:
            yield ChatGenerationChunk(message=AIMessageChunk(content=msg.content))


def _seed_provider(client: TestClient) -> None:
    if client.get("/api/providers/openai").status_code == 404:
        resp = client.post(
            "/api/providers",
            json={
                "id": "openai",
                "name": "OpenAI",
                "kind": "openai",
                "api_key": "sk-test-timeline",
                "default_model": "gpt-4o-mini",
                "is_enabled": True,
            },
        )
        assert resp.status_code == 201, resp.text


def _seed_subject(client: TestClient, *, subject_id: str = "db", subtopic_id: str = "db.mvcc") -> None:
    if client.get(f"/api/subjects/{subject_id}").status_code != 404:
        return
    resp = client.post(
        "/api/subjects",
        json={
            "id": subject_id,
            "title": "Databases",
            "description": "Storage and transactions",
            "goal": {"purpose": "Interview readiness", "urgency": "high", "target_depth": "interview"},
            "milestones": [{"id": "ready", "label": "Ready", "default_level": 3.0}],
        },
    )
    assert resp.status_code == 201, resp.text
    assert (
        client.post(
            "/api/curriculum/topics",
            json={"id": f"{subject_id}.t1", "subject_id": subject_id, "title": "Core"},
        ).status_code
        == 201
    )
    assert (
        client.post(
            "/api/curriculum/subtopics",
            json={
                "id": subtopic_id,
                "subject_id": subject_id,
                "topic_id": f"{subject_id}.t1",
                "title": "MVCC Isolation",
                "description": "Version visibility and write skew.",
            },
        ).status_code
        == 201
    )
    _seed_provider(client)


def _seed_pack(db_path: Path, *, subject_id: str = "db", subtopic_id: str = "db.mvcc") -> None:
    now = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute(
                """
                INSERT OR IGNORE INTO sources (id, authority_type, evidence_quality, status, title, url, created_at, updated_at)
                VALUES ('src-pack', 'primary_documentation', 'primary', 'active', 'DB Docs', 'https://example.test/db', ?, ?)
                """,
                (now, now),
            )
            con.execute(
                "INSERT OR IGNORE INTO source_subjects (source_id, subject_id, position) VALUES ('src-pack', ?, 0)",
                (subject_id,),
            )
            commit_research_batch(
                con,
                subject_id,
                packs=[
                    {
                        "pack_id": f"pack-{subtopic_id}",
                        "subtopic_id": subtopic_id,
                        "title": "MVCC Isolation",
                        "version_scope": "basics",
                        "outcomes": {"core": "Explain version visibility"},
                        "sources": ["src-pack"],
                        "claims": [
                            {
                                "claim_id": "c1",
                                "statement": "MVCC keeps row versions for readers.",
                                "claim_type": "mechanism",
                                "source_ids": ["src-pack"],
                                "locators": [{"source_id": "src-pack", "section": "1"}],
                            }
                        ],
                        "misconceptions": [],
                    }
                ],
                author="test",
            )


def _create_session(client: TestClient, *, mode: str, targets: list[str]) -> str:
    resp = client.post(
        "/api/sessions",
        json={
            "subject_id": "db",
            "mode": mode,
            "targets": targets,
            "provider_id": "openai",
            "model_id": "gpt-4o-mini",
        },
    )
    assert resp.status_code == 201, resp.text
    return str(resp.json()["id"])


def _timeline(client: TestClient, session_id: str) -> list[dict[str, Any]]:
    resp = client.get(f"/api/sessions/{session_id}/timeline")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["session_id"] == session_id
    return body["events"]


def test_assessment_timeline_pending_approved_adjusted_skipped_and_reload_no_duplicates(
    temp_db_paths: dict[str, Path],
) -> None:
    db_path = temp_db_paths["workbench_db"]
    proposed_args = {
        "subtopic_id": "db.mvcc",
        "score": 2,
        "context": "interview",
        "kind": "application",
        "independence": "independent",
        "unseen_scenario": True,
        "follow_up": "handled",
        "hints": 0,
        "answer_summary": "Described row version visibility.",
        "rationale": "Solid core idea with a small write-skew gap.",
    }
    model = ScriptedModel(
        scripted_tool_calls=[
            {"id": "call-assess-1", "name": "record_assessment", "args": proposed_args}
        ]
    )
    app = create_app()
    app.state.model_factory = lambda provider, model_id, session_id=None: model

    with TestClient(app) as client:
        _seed_subject(client)
        _seed_pack(db_path)
        session_id = _create_session(client, mode="interview", targets=["db.mvcc"])
        seed_legacy_assessment_session(temp_db_paths["workbench_db"], session_id)

        stream = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Explain MVCC visibility."},
        )
        assert stream.status_code == 200, stream.text
        assert any(name == "interrupt" for name, _ in _parse_sse(stream.text))
        assert client.get("/api/subjects/db/evidence?subtopic_id=db.mvcc").json() == []

        events = _timeline(client, session_id)
        assert len(events) == 1
        pending = events[0]
        assert pending["kind"] == "assessment"
        assert pending["status"] == "pending"
        assert pending["proposed_score"] == 2.0
        assert pending["recorded_score"] is None
        assert pending["rationale"] == proposed_args["rationale"]
        assert pending["payload"]["proposed"]["context"] == "interview"

        # Confirm and adjust the proposed score to 3.
        resumed = client.post(
            "/api/chat/resume",
            json={
                "session_id": session_id,
                "value": {
                    "action": "confirm",
                    "score": 3,
                    "context": "interview",
                    "kind": "application",
                    "independence": "independent",
                    "unseen_scenario": True,
                    "follow_up": "handled",
                    "hints": 0,
                    "answer_summary": "Learner confirmed sharper explanation.",
                },
            },
        )
        assert resumed.status_code == 200, resumed.text
        evidence = client.get("/api/subjects/db/evidence?subtopic_id=db.mvcc").json()
        assert len(evidence) == 1
        assert evidence[0]["score"] == 3.0
        assert evidence[0]["session_id"] == session_id

        after_adjust = _timeline(client, session_id)
        assert len(after_adjust) == 1
        adjusted = after_adjust[0]
        assert adjusted["id"] == pending["id"]
        assert adjusted["status"] == "adjusted"
        assert adjusted["proposed_score"] == 2.0
        assert adjusted["recorded_score"] == 3.0
        assert adjusted["mastery"] is not None and adjusted["mastery"] > 0
        assert adjusted["rationale"] == proposed_args["rationale"]

        # A second assessment is approved without adjustment.
        model.scripted_tool_calls = [
            {
                "id": "call-assess-2",
                "name": "record_assessment",
                "args": {**proposed_args, "score": 3, "rationale": "Applied cleanly."},
            }
        ]
        stream2 = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Now apply it."},
        )
        assert stream2.status_code == 200, stream2.text
        assert any(name == "interrupt" for name, _ in _parse_sse(stream2.text))
        resumed2 = client.post(
            "/api/chat/resume",
            json={
                "session_id": session_id,
                "value": {
                    "action": "confirm",
                    "score": 3,
                    "context": "interview",
                    "kind": "application",
                    "independence": "independent",
                    "unseen_scenario": True,
                    "follow_up": "handled",
                    "hints": 0,
                    "answer_summary": "Described row version visibility.",
                },
            },
        )
        assert resumed2.status_code == 200, resumed2.text
        approved = _timeline(client, session_id)
        assert [event["status"] for event in approved] == ["adjusted", "approved"]
        assert approved[1]["recorded_score"] == 3.0

        # A third assessment is skipped; no evidence is written for it.
        with closing(connect_db(db_path)) as con:
            evidence_before_skip = con.execute(
                "SELECT COUNT(*) FROM assessment_evidence WHERE session_id = ?",
                (session_id,),
            ).fetchone()[0]
        model.scripted_tool_calls = [
            {
                "id": "call-assess-3",
                "name": "record_assessment",
                "args": {**proposed_args, "score": 1, "rationale": "Needs revisit."},
            }
        ]
        stream3 = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Retry a weak check."},
        )
        assert stream3.status_code == 200, stream3.text
        assert any(name == "interrupt" for name, _ in _parse_sse(stream3.text))
        assert client.post(
            "/api/chat/resume",
            json={"session_id": session_id, "value": {"action": "skip"}},
        ).status_code == 200
        skipped_events = _timeline(client, session_id)
        assert len(skipped_events) == 3
        skipped = skipped_events[-1]
        assert skipped["status"] == "skipped"
        assert skipped["proposed_score"] == 1.0
        assert skipped["recorded_score"] is None
        with closing(connect_db(db_path)) as con:
            assert (
                con.execute(
                    "SELECT COUNT(*) FROM assessment_evidence WHERE session_id = ?",
                    (session_id,),
                ).fetchone()[0]
                == evidence_before_skip
            )

        # Reopening with a fresh app instance returns the exact same ordered timeline.
        assert _timeline(client, session_id) == skipped_events
    reopened = create_app()
    with TestClient(reopened) as client2:
        assert _timeline(client2, session_id) == skipped_events
        assert client2.get(f"/api/sessions/{session_id}/turns").status_code == 200
        assert _timeline(client2, session_id) == skipped_events


def test_visual_artifact_and_generated_lesson_page_events_persist_in_order(
    temp_db_paths: dict[str, Path],
) -> None:
    db_path = temp_db_paths["workbench_db"]
    model = ScriptedModel(
        scripted_tool_calls=[
            {
                "id": "call-art-1",
                "name": "generate_visual_artifact",
                "args": {
                    "title": "MVCC Version Chain",
                    "description": "Step through visible versions.",
                    "subtopic_id": "db.mvcc",
                    "html_content": "<div id='stage'><button id='next'>Next</button></div>",
                    "css_content": "#stage { padding: 8px; }",
                    "js_content": "document.getElementById('next').onclick = () => {};",
                },
            }
        ]
    )
    app = create_app()
    app.state.model_factory = lambda provider, model_id, session_id=None: model

    with TestClient(app) as client:
        _seed_subject(client)
        _seed_pack(db_path)
        session_id = _create_session(client, mode="visualize", targets=["db.mvcc"])

        stream = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Show MVCC versions."},
        )
        assert stream.status_code == 200, stream.text
        assert any(name == "artifact" for name, _ in _parse_sse(stream.text))

        events = _timeline(client, session_id)
        assert len(events) == 1
        artifact_event = events[0]
        assert artifact_event["kind"] == "visual_artifact"
        artifact_id = artifact_event["artifact_id"]
        assert artifact_id
        assert artifact_event["title"] == "MVCC Version Chain"
        assert artifact_event["payload"]["artifact_id"] == artifact_id
        assert artifact_event["payload"]["description"] == "Step through visible versions."
        assert artifact_event["status"] in {"created", "updated", "referenced"}

        # Re-referencing the same artifact updates the same durable event instead of duplicating it.
        model.scripted_tool_calls = [
            {
                "id": "call-art-ref",
                "name": "reference_visual_artifact",
                "args": {"artifact_id": artifact_id},
            }
        ]
        second = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Show that artifact again."},
        )
        assert second.status_code == 200, second.text
        after_ref = _timeline(client, session_id)
        assert [event["id"] for event in after_ref] == [artifact_event["id"]]
        assert after_ref[0]["artifact_id"] == artifact_id

        # Make the subtopic low-scoring so session close generates a Lesson Page event and link.
        with closing(connect_db(db_path)) as con:
            with con:
                now = utc_now_iso()
                con.execute(
                    """
                    INSERT INTO progress_subtopics (
                        subtopic_id, subject_id, mastery, confidence, last_score,
                        last_assessed_at, updated_at
                    ) VALUES ('db.mvcc', 'db', 1.0, 0.4, 1.0, ?, ?)
                    ON CONFLICT(subtopic_id) DO UPDATE SET
                        mastery = excluded.mastery, last_score = excluded.last_score,
                        updated_at = excluded.updated_at
                    """,
                    (now, now),
                )
        closed = client.post(f"/api/sessions/{session_id}/close")
        assert closed.status_code == 200, closed.text
        assert [p["subtopic_id"] for p in closed.json()["lesson_pages"]] == ["db.mvcc"]

        final_events = _timeline(client, session_id)
        assert [event["kind"] for event in final_events] == [
            "visual_artifact",
            "lesson_page",
        ]
        lesson_event = final_events[1]
        assert lesson_event["subtopic_id"] == "db.mvcc"
        assert lesson_event["subtopic_title"] == "MVCC Isolation"
        assert lesson_event["status"] == "generated"
        assert lesson_event["payload"]["generated_reason"] == "low_score_auto"
        assert lesson_event["payload"]["has_lesson_page"] is True
        assert lesson_event["payload"]["lesson_page_subtopic_id"] == "db.mvcc"
        assert client.get("/api/lessons/db.mvcc").status_code == 200

    # Reopening shows the same ordered timeline without duplicates.
    reopened = create_app()
    with TestClient(reopened) as client2:
        assert _timeline(client2, session_id) == final_events


def test_high_score_close_adds_no_lesson_page_event_or_link(
    temp_db_paths: dict[str, Path],
) -> None:
    db_path = temp_db_paths["workbench_db"]
    app = create_app()
    with TestClient(app) as client:
        _seed_subject(client)
        _seed_pack(db_path)
        session_id = _create_session(client, mode="learn", targets=["db.mvcc"])
        with closing(connect_db(db_path)) as con:
            with con:
                now = utc_now_iso()
                con.execute(
                    """
                    INSERT INTO progress_subtopics (
                        subtopic_id, subject_id, mastery, confidence, last_score,
                        last_assessed_at, updated_at
                    ) VALUES ('db.mvcc', 'db', 3.5, 0.8, 3.0, ?, ?)
                    ON CONFLICT(subtopic_id) DO UPDATE SET
                        mastery = excluded.mastery, last_score = excluded.last_score,
                        updated_at = excluded.updated_at
                    """,
                    (now, now),
                )

        # Close an empty session is allowed; no Lesson Page is generated and no link is added.
        closed = client.post(f"/api/sessions/{session_id}/close")
        assert closed.status_code == 200, closed.text
        assert closed.json()["lesson_pages"] == []
        assert _timeline(client, session_id) == []
        assert client.get("/api/lessons/db.mvcc").status_code == 404


def test_legacy_saved_lesson_page_and_export_are_sanitized_without_touching_study_records(
    temp_db_paths: dict[str, Path],
) -> None:
    db_path = temp_db_paths["workbench_db"]
    app = create_app()
    with TestClient(app) as client:
        _seed_subject(client)
        _seed_pack(db_path)
        # Create a real anchor, artifact, note, summary, and a legacy saved Lesson Page.
        anchor = client.post(
            "/api/subjects/db/teaching-anchors",
            json={
                "subtopic_id": "db.mvcc",
                "title": "Museum Catalogue",
                "scenario": "Curators append editions instead of overwriting.",
                "explanation_hook": "Every transaction reads its snapshot edition.",
                "mental_model": "Append-only version list.",
            },
        ).json()
        artifact = client.post(
            "/api/subjects/db/visual-artifacts",
            json={
                "title": "Version Timeline",
                "description": "Snapshot versions over transactions.",
                "subtopic_id": "db.mvcc",
                "html_content": "<div id='stage'>versions</div>",
            },
        ).json()
        client.put(
            "/api/subjects/db/notes/db.mvcc",
            json={"title": "MVCC Notes", "content_markdown": "Visible snapshots stay stable."},
        )
        legacy_markdown = (
            "# MVCC Isolation\n\n"
            "Version visibility and write skew.\n\n"
            "## Notes\n\n"
            "Visible snapshots stay stable.\n\n"
            "## Recent Session Takeaways\n\n"
            "- Old duplicated takeaway\n"
            "- revisit: old struggle\n\n"
            "## Teaching Anchors\n\n"
            "### Museum Catalogue\n\n"
            "Old copied anchor scenario.\n\n"
            "## Key Terms\n\n"
            "- **Snapshot**: Consistent read view.\n"
        )
        today = "2026-12-20T10:00:00Z"
        with closing(connect_db(db_path)) as con:
            with con:
                con.execute(
                    """
                    INSERT INTO sessions (id, subject_id, mode, targets_json, status, started_at, created_at, updated_at)
                    VALUES ('sess-legacy', 'db', 'learn', ?, 'closed', ?, ?, ?)
                    """,
                    (dump_json(["db.mvcc"]), today, today, today),
                )
                con.execute(
                    """
                    INSERT INTO session_summaries (
                        id, session_id, subject_id, subtopic_id,
                        covered_json, understood_json, struggled_json, summary_text, created_at
                    ) VALUES ('sum-legacy', 'sess-legacy', 'db', 'db.mvcc', ?, ?, ?, ?, ?)
                    """,
                    (
                        dump_json(["versions"]),
                        dump_json(["snapshots"]),
                        dump_json(["write skew"]),
                        "Legacy stored session recap.",
                        today,
                    ),
                )
                con.execute(
                    """
                    INSERT INTO lesson_pages (
                        subtopic_id, subject_id, summary_markdown,
                        embedded_artifact_ids_json, anchor_ids_json,
                        generated_reason, updated_at
                    ) VALUES ('db.mvcc', 'db', ?, ?, ?, 'manual_refresh', ?)
                    """,
                    (
                        legacy_markdown,
                        dump_json([artifact["artifact_id"]]),
                        dump_json([anchor["id"]]),
                        today,
                    ),
                )
            backing_before = {
                "summaries": [tuple(r) for r in con.execute("SELECT * FROM session_summaries ORDER BY id")],
                "anchors": [tuple(r) for r in con.execute("SELECT * FROM teaching_anchors ORDER BY id")],
                "notes": [tuple(r) for r in con.execute("SELECT * FROM notes ORDER BY id")],
                "artifacts": [tuple(r) for r in con.execute("SELECT * FROM visual_artifacts ORDER BY artifact_id")],
            }

        fetched = client.get("/api/lessons/db.mvcc")
        assert fetched.status_code == 200, fetched.text
        page = fetched.json()
        assert "Visible snapshots stay stable." in page["summary_markdown"]
        assert "Snapshot" in page["summary_markdown"]
        assert "Recent Session Takeaways" not in page["summary_markdown"]
        assert "Old duplicated takeaway" not in page["summary_markdown"]
        assert "Old copied anchor scenario." not in page["summary_markdown"]
        assert "Museum Catalogue" not in page["summary_markdown"]
        assert [a["id"] for a in page["anchors"]] == [anchor["id"]]
        assert [a["artifact_id"] for a in page["embedded_artifacts"]] == [artifact["artifact_id"]]

        exported = client.get("/api/lessons/db.mvcc/export")
        assert exported.status_code == 200, exported.text
        html = exported.text
        assert "Visible snapshots stay stable." in html
        assert "Recent Session Takeaways" not in html
        assert "Old duplicated takeaway" not in html
        assert "Museum Catalogue" in html
        assert "Curators append editions instead of overwriting." not in html
        assert "Append-only version list." not in html
        assert "Old copied anchor scenario." not in html
        assert "Version Timeline" in html
        assert "sandbox=\"allow-scripts\"" in html
        assert "data-artifact-id=\"" in html

        with closing(connect_db(db_path)) as con:
            backing_after = {
                "summaries": [tuple(r) for r in con.execute("SELECT * FROM session_summaries ORDER BY id")],
                "anchors": [tuple(r) for r in con.execute("SELECT * FROM teaching_anchors ORDER BY id")],
                "notes": [tuple(r) for r in con.execute("SELECT * FROM notes ORDER BY id")],
                "artifacts": [tuple(r) for r in con.execute("SELECT * FROM visual_artifacts ORDER BY artifact_id")],
            }
            assert con.execute("SELECT COUNT(*) FROM lesson_pages").fetchone()[0] == 1
        assert backing_after == backing_before


def test_timeline_endpoint_validates_session_and_upgrades_schema(
    temp_db_paths: dict[str, Path],
) -> None:
    db_path = temp_db_paths["workbench_db"]
    # Start from an existing v1 database and upgrade it in place.
    now = "2026-12-21T00:00:00Z"
    with connect_db(db_path) as con:
        con.executescript(SCHEMA_V1_SQL)
        con.execute("PRAGMA foreign_keys = ON")
        con.execute(
            "INSERT INTO schema_migrations (version, name, applied_at) VALUES (1, 'initial_multi_subject_schema', ?)",
            (now,),
        )
        con.commit()
    health = init_db(db_path)
    assert health["schema_version"] == 18
    with TestClient(create_app()) as client:
        assert client.get("/api/sessions/unknown/timeline").status_code == 404


def test_manual_lesson_refresh_records_one_updated_timeline_event(
    temp_db_paths: dict[str, Path],
) -> None:
    db_path = temp_db_paths["workbench_db"]
    with TestClient(create_app()) as client:
        _seed_subject(client)
        _seed_pack(db_path)
        session_id = _create_session(client, mode="learn", targets=["db.mvcc"])
        first = client.post("/api/lessons/db.mvcc/refresh")
        assert first.status_code == 200, first.text
        events = _timeline(client, session_id)
        lesson_events = [event for event in events if event["kind"] == "lesson_page"]
        assert len(lesson_events) == 1
        assert lesson_events[0]["subtopic_id"] == "db.mvcc"
        assert lesson_events[0]["payload"]["generated_reason"] == "manual_refresh"
        event_id = lesson_events[0]["id"]

        second = client.post("/api/lessons/db.mvcc/refresh")
        assert second.status_code == 200, second.text
        refreshed = [event for event in _timeline(client, session_id) if event["kind"] == "lesson_page"]
        assert [event["id"] for event in refreshed] == [event_id]
