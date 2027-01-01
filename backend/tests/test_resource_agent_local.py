"""HTTP/SSE tests for the stateless Resource Agent local lookup and tool contract (#97)."""

from __future__ import annotations

from contextlib import closing
import json
import re
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage

from app.db import connect_db, utc_now_iso
from app.domain.knowledge_packs import commit_research_batch
from app.main import create_app
from spec5_support import parse_sse as _parse_sse, seed_provider
from study_support import FakeStudyModel


def _create_session(
    client: TestClient,
    *,
    mode: str = "learn",
    targets: list[str] | None = None,
) -> str:
    resp = client.post(
        "/api/sessions",
        json={
            "subject_id": "db",
            "mode": mode,
            "targets": ["db.mvcc"] if targets is None else targets,
            "provider_id": "openai",
            "model_id": "gpt-4o-mini",
        },
    )
    assert resp.status_code == 201, resp.text
    return str(resp.json()["id"])


def _seed_study_subject(
    client: TestClient,
    db_path: Path,
    *,
    claim_text: str = "MVCC keeps row versions with transaction IDs so readers do not block writers.",
) -> None:
    resp = client.post(
        "/api/subjects",
        json={
            "id": "db",
            "title": "Databases",
            "description": "Database internals study track",
            "goal": {
                "purpose": "Backend engineering interviews",
                "urgency": "high",
                "target_depth": "deep",
            },
            "milestones": [
                {
                    "id": "interview-ready",
                    "label": "Interview Ready",
                    "description": "Explain anomalies and trade-offs independently",
                    "default_level": 3,
                }
            ],
        },
    )
    assert resp.status_code == 201, resp.text
    assert (
        client.post(
            "/api/curriculum/topics",
            json={"id": "db.tx", "subject_id": "db", "title": "Transactions"},
        ).status_code
        == 201
    )
    assert (
        client.post(
            "/api/curriculum/subtopics",
            json={
                "id": "db.mvcc",
                "subject_id": "db",
                "topic_id": "db.tx",
                "title": "MVCC Isolation",
                "description": "Multi-version concurrency control and snapshot isolation.",
                "outcomes": {"interview_ready": "Explain MVCC visibility rules and write skew."},
            },
        ).status_code
        == 201
    )
    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute(
                """
                INSERT INTO sources (
                    id, authority_type, evidence_quality, status, title, url, created_at, updated_at
                ) VALUES (
                    'src-pg-docs', 'primary_documentation', 'primary', 'active',
                    'PostgreSQL MVCC Docs', 'https://www.postgresql.org/docs/current/mvcc.html', ?, ?
                )
                """,
                (now_iso, now_iso),
            )
            con.execute(
                "INSERT INTO source_subjects (source_id, subject_id, position) VALUES ('src-pg-docs', 'db', 0)"
            )
            commit_research_batch(
                con,
                "db",
                packs=[
                    {
                        "pack_id": "db.db.mvcc.pack",
                        "subtopic_id": "db.mvcc",
                        "title": "MVCC Isolation",
                        "version_scope": "PostgreSQL 16",
                        "valid_until": None,
                        "outcomes": {
                            "interview_ready": "Explain MVCC visibility rules and write skew."
                        },
                        "sources": ["src-pg-docs"],
                        "claims": [
                            {
                                "claim_id": "c1",
                                "statement": claim_text,
                                "claim_type": "mechanism",
                                "source_ids": ["src-pg-docs"],
                                "locators": [{"source_id": "src-pg-docs", "section": "13.1"}],
                            }
                        ],
                        "misconceptions": [
                            {
                                "misconception": "Snapshot isolation prevents all serializability anomalies.",
                                "correction": "Snapshot isolation still permits write skew.",
                                "source_ids": ["src-pg-docs"],
                            }
                        ],
                    }
                ],
                author="test",
            )


class _ResourceModel(FakeStudyModel):
    """Resource agent model that records request messages and returns configured text."""

    reply_text: str = json.dumps(
        {
            "answer": "Local material explains MVCC snapshot visibility and write skew.",
            "suggested_next_step": "Use the cited local material to continue teaching.",
        }
    )


def test_learn_resource_agent_tool_returns_local_cited_result_without_transcript_and_records_usage(
    temp_db_paths,
) -> None:
    app = create_app()
    tutor_model = FakeStudyModel(
        scripted_tool_calls=[
            {
                "id": "call-resource-1",
                "name": "consult_resource_agent",
                "args": {
                    "intent": "Explain MVCC snapshot visibility accurately",
                    "question": "What does MVCC snapshot visibility guarantee for readers and writers?",
                    "teaching_context": "Teaching MVCC visibility rules",
                    "material_types": ["claims", "glossary", "notes"],
                    "depth": "standard",
                    "response_budget": 3000,
                },
            }
        ],
        reply_text="Grounded in the local material.",
    )
    resource_model = _ResourceModel()
    factory_calls: list[tuple[str, str, str]] = []

    def model_factory(provider: Any, model_id: str, session_id: str | None = None) -> Any:
        factory_calls.append((provider.id, model_id, session_id or ""))
        if (session_id or "").endswith(":resource"):
            return resource_model
        return tutor_model

    app.state.model_factory = model_factory

    with TestClient(app) as client:
        seed_provider(client)
        _seed_study_subject(client, temp_db_paths["workbench_db"])
        client.put(
            "/api/subjects/db/notes/db.mvcc",
            json={
                "title": "MVCC Working Notes",
                "content_markdown": "Snapshot visibility lets readers see a consistent version chain.",
            },
        )
        client.post(
            "/api/subjects/db/glossary/terms",
            json={
                "term": "Snapshot Isolation",
                "definition": "Transactions read from a consistent committed snapshot.",
                "tier": "must-know",
                "used_in": ["db.mvcc"],
            },
        )

        session_id = _create_session(client)
        response = client.post(
            "/api/chat/stream",
            json={
                "session_id": session_id,
                "message": "TRANSCRIPT_SECRET_LEARNER_MESSAGE teach me MVCC visibility",
            },
        )
        assert response.status_code == 200, response.text
        events = _parse_sse(response.text)

        tool_starts = [d for ev, d in events if ev == "tool:start"]
        tool_ends = {d["name"]: d for ev, d in events if ev == "tool:end"}
        assert any(d.get("name") == "consult_resource_agent" for d in tool_starts)
        assert "consult_resource_agent" in tool_ends
        payload = json.loads(tool_ends["consult_resource_agent"]["output"])
        assert payload["match_type"] == "local"
        assert payload["changed"] is False
        assert payload["answer"]
        assert payload["citations"]
        assert any(citation.get("source_id") == "src-pg-docs" for citation in payload["citations"])
        assert {hit["material_type"] for hit in payload["excerpts"]} >= {"claims", "glossary", "notes"}

        consult_tool = next(t for t in tutor_model.bound_tools if t.name == "consult_resource_agent")
        assert "related learning needs" in str(consult_tool.description)
        assert "Never pass" in str(consult_tool.description)
        assert "consult_resource_agent" in str(tutor_model.recorded_messages[0][0].content)

        # Resource model uses its dedicated role suffix and never receives the session transcript.
        assert resource_model.recorded_messages
        resource_messages = resource_model.recorded_messages[-1]
        assert all(
            isinstance(message, (SystemMessage, HumanMessage))
            for message in resource_messages
        )
        combined_resource_prompt = "\n".join(
            str(getattr(message, "content", "")) for message in resource_messages
        )
        assert "TRANSCRIPT_SECRET_LEARNER_MESSAGE" not in combined_resource_prompt
        assert "What does MVCC snapshot visibility guarantee" in combined_resource_prompt
        assert "src-pg-docs" in combined_resource_prompt

        # Events expose local lookup activity/stage telemetry.
        assert any(
            ev == "stage" and d.get("stage") == "resource_lookup" for ev, d in events
        )
        assert any(
            d.get("name") == "resource_local_search" for ev, d in events if ev == "tool:start"
        )

        # Usage is recorded under the dedicated resource role/kind on the base session.
        usage = client.get(f"/api/sessions/{session_id}/usage").json()
        resource_calls = [call for call in usage["calls"] if call["role"] == "resource"]
        assert resource_calls, usage
        assert resource_calls[-1]["kind"] == "background"
        assert resource_calls[-1]["session_id"] == session_id
        assert resource_calls[-1]["provider_id"] == "openai"


def test_resource_agent_local_lookup_hits_all_material_types_prerequisites_and_excludes_unrelated_scope(
    temp_db_paths,
) -> None:
    app = create_app()
    app.state.allowed_doc_roots = [temp_db_paths["tmp_path"]]
    tutor_model = FakeStudyModel(
        scripted_tool_calls=[
            {
                "id": "call-resource-all-types",
                "name": "consult_resource_agent",
                "args": {
                    "intent": "Use every local material type while teaching MVCC",
                    "question": "MATERIAL_HIT_ALL local evidence",
                    "material_types": [
                        "claims",
                        "glossary",
                        "resource_excerpt",
                        "lesson_page",
                        "agent_notes",
                        "learning_record",
                        "teaching_anchor",
                        "due_cards",
                        "artifact_reference",
                    ],
                    "response_budget": 6000,
                },
            }
        ],
    )
    resource_model = _ResourceModel()

    def model_factory(provider: Any, model_id: str, session_id: str | None = None) -> Any:
        return resource_model if (session_id or "").endswith(":resource") else tutor_model

    app.state.model_factory = model_factory

    with TestClient(app) as client:
        seed_provider(client)
        _seed_study_subject(
            client,
            temp_db_paths["workbench_db"],
            claim_text="MATERIAL_HIT_ALL MVCC claim keeps row versions visible to readers.",
        )
        for sub_id, title in (
            ("db.layers", "Layering Basics"),
            ("db.files", "File Formats"),
        ):
            resp = client.post(
                "/api/curriculum/subtopics",
                json={
                    "id": sub_id,
                    "subject_id": "db",
                    "topic_id": "db.tx",
                    "title": title,
                    "description": f"{title} description",
                    "outcomes": {f"{sub_id}_ready": f"Explain {title}."},
                },
            )
            assert resp.status_code == 201, resp.text
        prereq_resp = client.put(
            "/api/curriculum/subtopics/db.mvcc/prerequisites",
            json={"prerequisite_ids": ["db.layers"]},
        )
        assert prereq_resp.status_code == 200, prereq_resp.text

        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            with con:
                commit_research_batch(
                    con,
                    "db",
                    packs=[
                        {
                            "pack_id": "db.db.layers.pack",
                            "subtopic_id": "db.layers",
                            "title": "Layering Basics",
                            "version_scope": "General",
                            "valid_until": None,
                            "outcomes": {"foundation_ready": "Explain layered abstractions."},
                            "sources": ["src-pg-docs"],
                            "claims": [
                                {
                                    "claim_id": "pre-c1",
                                    "statement": "PREREQ_SCOPE_MARKER layered module depends only on lower layers.",
                                    "claim_type": "definition",
                                    "source_ids": ["src-pg-docs"],
                                    "locators": [{"source_id": "src-pg-docs", "section": "layers"}],
                                }
                            ],
                            "misconceptions": [],
                        }
                    ],
                    author="test",
                )

        for term_payload in (
            {
                "term": "MATERIAL_HIT_ALL Snapshot Isolation",
                "definition": "MATERIAL_HIT_ALL transactions read a consistent committed snapshot.",
                "tier": "must-know",
                "used_in": ["db.mvcc"],
            },
            {
                "term": "MATERIAL_HIT_ALL Unrelated Term",
                "definition": "MATERIAL_HIT_ALL unrelated file format term.",
                "tier": "must-know",
                "used_in": ["db.files"],
            },
        ):
            resp = client.post("/api/subjects/db/glossary/terms", json=term_payload)
            assert resp.status_code == 201, resp.text

        local_doc = temp_db_paths["tmp_path"] / "mvcc-guide.md"
        local_doc.write_text(
            "# MVCC Guide\n\nMATERIAL_HIT_ALL snapshot read excerpt with visibility details.\n",
            encoding="utf-8",
        )
        src_resp = client.post(
            "/api/subjects/db/sources",
            json={
                "id": "src-local-mvcc",
                "authority_type": "reference",
                "evidence_quality": "reference",
                "title": "MATERIAL_HIT_ALL MVCC Field Guide",
                "local_path": str(local_doc),
            },
        )
        assert src_resp.status_code == 201, src_resp.text
        res_resp = client.post(
            "/api/subjects/db/resources",
            json={
                "source_id": "src-local-mvcc",
                "kind": "knowledge",
                "annotation": "MATERIAL_HIT_ALL local resource annotation.",
            },
        )
        assert res_resp.status_code == 201, res_resp.text
        read_resp = client.post(f"/api/subjects/db/resources/{res_resp.json()['id']}/read")
        assert read_resp.status_code == 200, read_resp.text
        assert "MATERIAL_HIT_ALL" in (read_resp.json()["read_excerpt"] or "")

        note_resp = client.put(
            "/api/subjects/db/notes/db.mvcc",
            json={
                "title": "MATERIAL_HIT_ALL Working Notes",
                "content_markdown": "MATERIAL_HIT_ALL current note content for MVCC.",
            },
        )
        assert note_resp.status_code == 200, note_resp.text
        lesson_resp = client.post("/api/lessons/db.mvcc/refresh")
        assert lesson_resp.status_code == 200, lesson_resp.text
        assert "MATERIAL_HIT_ALL" in lesson_resp.json()["summary_markdown"]

        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            from app.domain.learning_records import create_learning_record

            create_learning_record(
                con,
                "db",
                title="MATERIAL_HIT_ALL Learning Record",
                what_learned="MATERIAL_HIT_ALL learner explains snapshot visibility.",
                teaching_implication="Reuse the worked scenario next.",
                subtopic_ids=["db.mvcc"],
            )

        anchor_resp = client.post(
            "/api/subjects/db/teaching-anchors",
            json={
                "subtopic_id": "db.mvcc",
                "title": "MATERIAL_HIT_ALL Ledger Analogy",
                "scenario": "MATERIAL_HIT_ALL readers inspect a pinned ledger edition.",
                "explanation_hook": "Every transaction sees its arrival snapshot.",
                "mental_model": "Immutable version chain filtered by snapshot.",
            },
        )
        assert anchor_resp.status_code == 201, anchor_resp.text

        card_resp = client.post(
            "/api/flashcards",
            json={
                "subject_id": "db",
                "subtopic_id": "db.mvcc",
                "front": "MATERIAL_HIT_ALL why does snapshot isolation allow write skew?",
                "back": "MATERIAL_HIT_ALL disjoint updates on overlapping snapshots.",
                "due_at": "2020-01-01T00:00:00Z",
            },
        )
        assert card_resp.status_code == 201, card_resp.text

        artifact_resp = client.post(
            "/api/subjects/db/visual-artifacts",
            json={
                "title": "MATERIAL_HIT_ALL MVCC Timeline",
                "description": "MATERIAL_HIT_ALL interactive version timeline.",
                "subtopic_id": "db.mvcc",
                "html_content": "<div>ARTIFACT_HTML_ONLY_MARKER</div>",
            },
        )
        assert artifact_resp.status_code == 201, artifact_resp.text

        client.put(
            "/api/subjects/db/notes/db.files",
            json={
                "title": "MATERIAL_HIT_ALL Unrelated Notes",
                "content_markdown": "MATERIAL_HIT_ALL file format notes.",
            },
        )
        client.post(
            "/api/subjects/db/teaching-anchors",
            json={
                "subtopic_id": "db.files",
                "title": "MATERIAL_HIT_ALL Unrelated Anchor",
                "scenario": "MATERIAL_HIT_ALL unrelated.",
            },
        )
        client.put(
            "/api/subjects/db/notes/db.layers",
            json={
                "title": "PREREQ_SCOPE_MARKER Prerequisite Notes",
                "content_markdown": "PREREQ_SCOPE_MARKER note on prerequisite layering.",
            },
        )

        session_id = _create_session(client)
        response = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Teach me MVCC"},
        )
        assert response.status_code == 200, response.text
        events = _parse_sse(response.text)
        tool_ends = [d for ev, d in events if ev == "tool:end"]
        consult_ends = [d for d in tool_ends if d.get("name") == "consult_resource_agent"]
        assert consult_ends, tool_ends
        payload = (
            consult_ends[-1]["output"]
            if isinstance(consult_ends[-1]["output"], dict)
            else json.loads(consult_ends[-1]["output"])
        )
        assert payload["match_type"] == "local", payload
        assert payload["changed"] is False
        all_types = {hit["material_type"] for hit in payload["excerpts"]}
        assert all_types == {
            "claims",
            "glossary",
            "resource",
            "lesson_page",
            "notes",
            "record",
            "anchor",
            "card",
            "artifact",
        }, payload["excerpts"]
        resource_hit = next(hit for hit in payload["excerpts"] if hit["material_type"] == "resource")
        assert "MATERIAL_HIT_ALL snapshot read excerpt" in resource_hit["excerpt"]
        assert any(
            citation.get("local_path") == str(local_doc)
            for citation in payload["citations"]
            if citation.get("material_type") == "resource"
        )
        assert "ARTIFACT_HTML_ONLY_MARKER" not in json.dumps(payload)
        for excerpt in payload["excerpts"]:
            assert "Unrelated" not in excerpt["title"]
            assert "file format notes" not in excerpt["excerpt"]
        assert payload["citations"]
        assert any(citation.get("source_ids") == ["src-pg-docs"] for citation in payload["citations"])

        tutor_model.scripted_tool_calls = [
            {
                "id": "call-resource-prereq",
                "name": "consult_resource_agent",
                "args": {
                    "intent": "Check prerequisite grounding for layering",
                    "question": "PREREQ_SCOPE_MARKER layers",
                    "material_types": ["claims", "notes"],
                    "response_budget": 3000,
                },
            }
        ]
        tutor_model.reply_text = "Prerequisite explained."
        prereq_response = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Brief prerequisite detour please"},
        )
        assert prereq_response.status_code == 200, prereq_response.text
        prereq_events = _parse_sse(prereq_response.text)
        prereq_tool_end = next(
            d for ev, d in prereq_events if ev == "tool:end" and d["name"] == "consult_resource_agent"
        )
        prereq_payload = json.loads(prereq_tool_end["output"])
        assert prereq_payload["match_type"] == "local", prereq_payload
        hit_subtopics = {hit.get("subtopic_id") for hit in prereq_payload["excerpts"]}
        assert "db.layers" in hit_subtopics, prereq_payload["excerpts"]
        assert {hit["material_type"] for hit in prereq_payload["excerpts"]} >= {"claims", "notes"}


def test_resource_agent_model_role_settings_override_fallback_and_revise_tool_binding(
    temp_db_paths,
) -> None:
    app = create_app()
    tutor_model = FakeStudyModel(
        scripted_tool_calls=[
            {
                "id": "call-resource-revise",
                "name": "consult_resource_agent",
                "args": {
                    "intent": "Refresh MVCC visibility during revision",
                    "question": "MVCC row versions readers writers",
                    "material_types": ["claims"],
                    "response_budget": 2500,
                },
            }
        ],
        reply_text="Revised with local material.",
    )
    resource_model = _ResourceModel()
    calls: list[tuple[str, str, str]] = []

    def model_factory(provider: Any, model_id: str, session_id: str | None = None) -> Any:
        calls.append((provider.id, model_id, session_id or ""))
        if (session_id or "").endswith(":resource"):
            return resource_model
        return tutor_model

    app.state.model_factory = model_factory

    with TestClient(app) as client:
        seed_provider(client)
        _seed_study_subject(client, temp_db_paths["workbench_db"])
        cheap = client.post(
            "/api/providers",
            json={
                "id": "cheap",
                "name": "Cheap",
                "kind": "openai",
                "api_key": "sk-cheap-test",
                "default_model": "cheap-model",
                "is_enabled": True,
            },
        )
        assert cheap.status_code == 201, cheap.text

        assert client.get("/api/settings/resource-agent").json() == {
            "provider_id": None,
            "model_id": None,
            "configured": False,
        }
        configured = client.put(
            "/api/settings/resource-agent",
            json={"provider_id": "cheap", "model_id": None},
        )
        assert configured.status_code == 200, configured.text
        assert configured.json() == {
            "provider_id": "cheap",
            "model_id": "cheap-model",
            "configured": True,
        }

        revise_id = _create_session(client, mode="revise")
        revise_response = client.post(
            "/api/chat/stream",
            json={"session_id": revise_id, "message": "Quick MVCC refresher"},
        )
        assert revise_response.status_code == 200, revise_response.text
        revise_events = _parse_sse(revise_response.text)
        assert any(
            ev == "tool:end" and d.get("name") == "consult_resource_agent"
            for ev, d in revise_events
        )
        bound_names = {getattr(tool, "name", "") for tool in tutor_model.bound_tools}
        assert "consult_resource_agent" in bound_names
        assert "get_topic_context" not in bound_names
        resource_calls = [
            call for call in calls if call[2].endswith(":resource")
        ]
        assert resource_calls
        assert resource_calls[-1] == ("cheap", "cheap-model", f"{revise_id}:resource")
        usage = client.get(f"/api/sessions/{revise_id}/usage").json()
        assert any(
            call["role"] == "resource"
            and call["kind"] == "background"
            and call["provider_id"] == "cheap"
            and call["model_id"] == "cheap-model"
            for call in usage["calls"]
        ), usage

        # Clearing the setting falls back to the session provider/model for the next invocation.
        cleared = client.put(
            "/api/settings/resource-agent",
            json={"provider_id": None, "model_id": None},
        )
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["configured"] is False
        tutor_model.scripted_tool_calls = [
            {
                "id": "call-resource-fallback",
                "name": "consult_resource_agent",
                "args": {
                    "intent": "Refresh MVCC visibility again",
                    "question": "MVCC readers writers",
                    "material_types": ["claims"],
                    "response_budget": 2500,
                },
            }
        ]
        fallback_response = client.post(
            "/api/chat/stream",
            json={"session_id": revise_id, "message": "One more quick MVCC point"},
        )
        assert fallback_response.status_code == 200, fallback_response.text
        fallback_resource_calls = [
            call for call in calls if call[2].endswith(":resource")
        ]
        assert fallback_resource_calls[-1] == (
            "openai",
            "gpt-4o-mini",
            f"{revise_id}:resource",
        )


def test_resource_agent_response_budget_malformed_none_multi_target_and_scope_errors_without_mutations(
    temp_db_paths,
) -> None:
    app = create_app()
    tutor_model = FakeStudyModel(
        scripted_tool_calls=[],
        reply_text="Done consulting.",
    )
    resource_model = _ResourceModel()
    resource_call_count = {"value": 0}

    def model_factory(provider: Any, model_id: str, session_id: str | None = None) -> Any:
        if (session_id or "").endswith(":resource"):
            resource_call_count["value"] += 1
            return resource_model
        return tutor_model

    app.state.model_factory = model_factory

    with TestClient(app) as client:
        seed_provider(client)
        _seed_study_subject(client, temp_db_paths["workbench_db"])
        client.post(
            "/api/providers",
            json={
                "id": "cheap",
                "name": "Cheap",
                "kind": "openai",
                "api_key": "sk-cheap-test",
                "default_model": "cheap-model",
                "is_enabled": True,
            },
        )
        client.put(
            "/api/settings/resource-agent",
            json={"provider_id": "cheap", "model_id": "cheap-model"},
        )
        client.put(
            "/api/subjects/db/notes/db.mvcc",
            json={
                "title": "BOUNDED_MARKER Working Notes",
                "content_markdown": "BOUNDED_MARKER snapshot visibility note for bounded replies.",
            },
        )
        client.post(
            "/api/curriculum/subtopics",
            json={
                "id": "db.wal",
                "subject_id": "db",
                "topic_id": "db.tx",
                "title": "Write-Ahead Log",
                "description": "Durability log.",
                "outcomes": {"wal_ready": "Explain WAL flushing."},
            },
        )
        client.put(
            "/api/subjects/db/notes/db.wal",
            json={
                "title": "MULTI_TARGET_HIT WAL Notes",
                "content_markdown": "MULTI_TARGET_HIT WAL record durability.",
            },
        )
        client.post(
            "/api/curriculum/subtopics",
            json={
                "id": "db.files",
                "subject_id": "db",
                "topic_id": "db.tx",
                "title": "File Formats",
                "description": "Binary layouts.",
                "outcomes": {"files_ready": "Explain page layouts."},
            },
        )

        session_id = _create_session(client, mode="revise")
        with closing(connect_db(temp_db_paths["workbench_db"])) as con, con:
            # A generated note ID can contain the no-match query's "999" token.
            con.execute(
                "UPDATE notes SET id = 'note-abcdef999abc' WHERE subject_id = 'db' AND subtopic_id = 'db.mvcc'"
            )

            def counts() -> dict[str, int]:
                return {
                    table: int(con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
                    for table in (
                        "subjects",
                        "topics",
                        "subtopics",
                        "resources",
                        "knowledge_packs",
                        "knowledge_pack_revisions",
                        "notes",
                        "visual_artifacts",
                    )
                }

            before = counts()

        def call_tool(args: dict[str, Any]) -> dict[str, Any]:
            tutor_model.scripted_tool_calls = [
                {
                    "id": f"call-resource-{len(tutor_model.scripted_tool_calls)}-{args.get('question', '')}",
                    "name": "consult_resource_agent",
                    "args": args,
                }
            ]
            response = client.post(
                "/api/chat/stream",
                json={"session_id": session_id, "message": "Next check"},
            )
            assert response.status_code == 200, response.text
            events = _parse_sse(response.text)
            ends = [
                d
                for ev, d in events
                if ev == "tool:end" and d.get("name") == "consult_resource_agent"
            ]
            assert ends, events
            output = ends[-1]["output"]
            return output if isinstance(output, dict) else json.loads(output)

        # Empty model output safely falls back to deterministic local material.
        resource_model.reply_text = ""
        calls_before = resource_call_count["value"]
        payload = call_tool(
            {
                "intent": "Explain bounded local material",
                "question": "BOUNDED_MARKER snapshot visibility",
                "material_types": ["notes"],
                "response_budget": 900,
            }
        )
        assert payload["status"] == "ok"
        assert payload["match_type"] == "local"
        assert payload["model_status"] == "rejected_empty"
        assert "BOUNDED_MARKER" in payload["answer"]
        assert len(json.dumps(payload, ensure_ascii=False)) <= 900, len(
            json.dumps(payload, ensure_ascii=False)
        )
        assert payload["changed"] is False
        assert payload["added_or_changed"] is False
        assert payload["added_resource_ids"] == []
        assert payload["new_resource_ids"] == []
        assert payload["new_active_revision"] is None
        assert payload["budget"]["max_chars"] == 900
        assert call_tool.__name__  # keep helper alive
        assert resource_call_count["value"] == calls_before + 1

        # Oversized model output is rejected safely and constrained to the requested budget.
        resource_model.reply_text = json.dumps({"answer": "OVERSIZED " * 2000})
        oversized = call_tool(
            {
                "intent": "Explain bounded local material",
                "question": "BOUNDED_MARKER snapshot",
                "material_types": ["notes"],
                "response_budget": 700,
            }
        )
        assert oversized["match_type"] == "local"
        assert oversized["model_status"] == "rejected_oversized"
        assert "OVERSIZED" not in oversized["answer"]
        assert len(json.dumps(oversized, ensure_ascii=False)) <= 700

        # Malformed JSON is rejected safely; plain bounded prose is accepted.
        resource_model.reply_text = "{not-valid-json"
        malformed = call_tool(
            {
                "intent": "Explain bounded local material",
                "question": "BOUNDED_MARKER snapshot",
                "material_types": ["notes"],
                "response_budget": 700,
            }
        )
        assert malformed["model_status"] == "rejected_malformed"
        assert "{not-valid-json" not in json.dumps(malformed)

        resource_model.reply_text = "Plain bounded synthesis."
        plain = call_tool(
            {
                "intent": "Explain bounded local material",
                "question": "BOUNDED_MARKER snapshot",
                "material_types": ["notes"],
                "response_budget": 900,
            }
        )
        assert plain["model_status"] == "accepted"
        assert "Plain bounded synthesis" in plain["answer"]

        resource_model.reply_text = (
            "The Knowledge Pack and Topic Context (consult_resource_agent) ground this."
        )
        neutral = call_tool(
            {
                "intent": "Explain bounded local material",
                "question": "BOUNDED_MARKER snapshot",
                "material_types": ["notes"],
                "response_budget": 900,
            }
        )
        assert "Knowledge Pack" not in neutral["answer"]
        assert "Topic Context" not in neutral["answer"]
        assert "consult_resource_agent" not in neutral["answer"]
        assert "source material" in neutral["answer"]

        # No local match returns structured none and does not call the model or mutate material.
        resource_model.reply_text = "SHOULD_NOT_BE_CALLED"
        calls_before_none = resource_call_count["value"]
        none_payload = call_tool(
            {
                "intent": "Find unrelated subject material",
                "question": "ZZZ_NO_LOCAL_MATERIAL_999",
                "material_types": ["notes", "claims"],
                "response_budget": 1000,
            }
        )
        assert none_payload["status"] == "ok", none_payload
        assert none_payload["match_type"] == "none"
        assert none_payload["excerpts"] == []
        assert none_payload["citations"] == []
        assert none_payload["answer"] == ""
        assert none_payload["suggested_next_step"]
        assert none_payload["changed"] is False
        assert resource_call_count["value"] == calls_before_none

        # Missing need is rejected.
        empty_error = call_tool({"intent": "", "question": ""})
        assert empty_error["status"] == "error"
        assert empty_error["code"] == "RESOURCE_REQUEST_INVALID"

        # Unknown material types are rejected.
        unknown_material = call_tool(
            {
                "intent": "Look up local material",
                "question": "BOUNDED_MARKER",
                "material_types": ["vector_embeddings"],
            }
        )
        assert unknown_material["status"] == "error"
        assert unknown_material["code"] == "RESOURCE_REQUEST_INVALID"

        # Invalid subtopic ID is rejected as INVALID_TARGET; valid but unrelated scope gets OUT_OF_SCOPE.
        invalid_target = call_tool(
            {
                "intent": "Look up local material",
                "question": "BOUNDED_MARKER",
                "target_subtopic_ids": ["db.missing"],
            }
        )
        assert invalid_target["status"] == "error"
        assert invalid_target["code"] == "INVALID_TARGET"

        unrelated = call_tool(
            {
                "intent": "Look up local material",
                "question": "BOUNDED_MARKER",
                "target_subtopic_ids": ["db.files"],
            }
        )
        assert unrelated["status"] == "error"
        assert unrelated["code"] == "OUT_OF_SCOPE"

        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            after = {
                table: int(con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
                for table in before
            }
        assert after == before

        # Multi-target validation: both active targets are searched when explicitly requested.
        multi_session = _create_session(
            client,
            mode="revise",
            targets=["db.mvcc", "db.wal"],
        )
        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            pass
        # Switch current session via a fresh tool call on multi-target revise session.
        resource_model.reply_text = json.dumps({"answer": "Both targets found."})
        tutor_model.scripted_tool_calls = [
            {
                "id": "call-resource-multi",
                "name": "consult_resource_agent",
                "args": {
                    "intent": "Compare WAL and MVCC notes",
                    "question": "MULTI_TARGET_HIT",
                    "target_subtopic_ids": ["db.mvcc", "db.wal"],
                    "material_types": ["notes"],
                    "response_budget": 2500,
                },
            }
        ]
        multi_response = client.post(
            "/api/chat/stream",
            json={"session_id": multi_session, "message": "Compare both targets"},
        )
        assert multi_response.status_code == 200, multi_response.text
        multi_events = _parse_sse(multi_response.text)
        multi_end = next(
            d
            for ev, d in multi_events
            if ev == "tool:end" and d.get("name") == "consult_resource_agent"
        )
        multi_payload = (
            multi_end["output"]
            if isinstance(multi_end["output"], dict)
            else json.loads(multi_end["output"])
        )
        assert multi_payload["match_type"] == "local", multi_payload
        assert set(multi_payload["target_subtopic_ids"]) == {"db.mvcc", "db.wal"}
        assert {hit.get("subtopic_id") for hit in multi_payload["excerpts"]} >= {
            "db.mvcc",
            "db.wal",
        }


def test_resource_agent_neutralizes_internal_wording_variants_in_learner_text(
    temp_db_paths,
) -> None:
    app = create_app()
    tutor_model = FakeStudyModel(
        scripted_tool_calls=[
            {
                "id": "call-resource-wording",
                "name": "consult_resource_agent",
                "args": {
                    "intent": "Explain MVCC visibility with neutral learner wording",
                    "question": "What does MVCC snapshot visibility guarantee for readers?",
                    "material_types": ["claims"],
                    "response_budget": 4000,
                },
            }
        ],
        reply_text="Grounded reply.",
    )
    resource_model = _ResourceModel()
    resource_model.reply_text = json.dumps(
        {
            "answer": (
                "The Active Pack and frozen prefix, a bare pack, a Knowledge Pack and "
                "Topic Context, plus session prefix, Resource Agent, and "
                "consult_resource_agent. A package remains readable."
            ),
            "suggested_next_step": "Use the frozen prefix and active pack source lookup.",
        }
    )

    def model_factory(provider: Any, model_id: str, session_id: str | None = None) -> Any:
        return resource_model if (session_id or "").endswith(":resource") else tutor_model

    app.state.model_factory = model_factory

    with TestClient(app) as client:
        seed_provider(client)
        _seed_study_subject(
            client,
            temp_db_paths["workbench_db"],
            claim_text=(
                "MVCC snapshot visibility guarantee means row versions do not block "
                "readers or writers."
            ),
        )
        session_id = _create_session(client)
        response = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Teach me MVCC visibility."},
        )
        assert response.status_code == 200, response.text
        events = _parse_sse(response.text)
        tool_end = next(
            d
            for ev, d in events
            if ev == "tool:end" and d.get("name") == "consult_resource_agent"
        )
        payload = (
            tool_end["output"]
            if isinstance(tool_end["output"], dict)
            else json.loads(tool_end["output"])
        )
        assert payload["status"] == "ok", payload
        assert payload["model_status"] == "accepted", payload

        internal_terms = (
            "active pack",
            "frozen session prefix",
            "frozen prefix",
            "session prefix",
            "knowledge pack",
            "topic context",
            "consult_resource_agent",
            "resource agent",
        )
        for field in ("answer", "suggested_next_step"):
            text = payload[field]
            lowered = text.lower()
            for term in internal_terms:
                assert term not in lowered, f"{term!r} leaked in {field}: {text!r}"
            assert re.search(r"\bpacks?\b", lowered) is None, text
        combined = f"{payload['answer']}\n{payload['suggested_next_step']}".lower()
        assert "source material" in combined
        assert "session context" in combined
        assert "session material" in combined
        assert "local material lookup" in combined
        assert "source lookup" in combined
        assert "package remains readable" in combined
