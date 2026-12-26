"""HTTP/SSE tests for Resource Agent trusted session scope and request contract."""

from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from app.db import connect_db, utc_now_iso
from app.domain.knowledge_packs import commit_research_batch
from app.main import create_app
from spec5_support import parse_sse as _parse_sse, seed_provider
from study_support import FakeStudyModel


MCVCC_PAGE_URL = "https://web.example.test/neural-regression-scope"
MCVCC_PAGE_HTML = (
    "<html><head><title>Neural Regression Scope</title></head><body>"
    "<p>SECRET_ML_WEB_CLAIM neural regression gradient descent updates weights.</p>"
    "</body></html>"
)


def _create_session(
    client: TestClient,
    *,
    subject_id: str = "db",
    mode: str = "revise",
    targets: list[str] | None = None,
) -> str:
    resp = client.post(
        "/api/sessions",
        json={
            "subject_id": subject_id,
            "mode": mode,
            "targets": ["db.mvcc"] if targets is None else targets,
            "provider_id": "openai",
            "model_id": "gpt-4o-mini",
        },
    )
    assert resp.status_code == 201, resp.text
    return str(resp.json()["id"])


def _seed_subject(
    client: TestClient,
    db_path: Path,
    *,
    subject_id: str,
    subject_title: str,
    topic_id: str,
    subtopic_id: str,
    subtopic_title: str,
    source_id: str,
    source_url: str,
    claim_text: str,
) -> None:
    resp = client.post(
        "/api/subjects",
        json={
            "id": subject_id,
            "title": subject_title,
            "description": f"{subject_title} study track",
            "goal": {
                "purpose": "Backend engineering interviews",
                "urgency": "high",
                "target_depth": "deep",
            },
            "milestones": [
                {
                    "id": "interview-ready",
                    "label": "Interview Ready",
                    "description": "Explain independently",
                    "default_level": 3,
                }
            ],
        },
    )
    assert resp.status_code == 201, resp.text
    assert (
        client.post(
            "/api/curriculum/topics",
            json={"id": topic_id, "subject_id": subject_id, "title": subtopic_title},
        ).status_code
        == 201
    )
    assert (
        client.post(
            "/api/curriculum/subtopics",
            json={
                "id": subtopic_id,
                "subject_id": subject_id,
                "topic_id": topic_id,
                "title": subtopic_title,
                "description": f"{subtopic_title} description.",
                "outcomes": {"ready": f"Explain {subtopic_title}."},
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
                ) VALUES (?, 'primary_documentation', 'primary', 'active', ?, ?, ?, ?)
                """,
                (source_id, subtopic_title, source_url, now_iso, now_iso),
            )
            con.execute(
                "INSERT INTO source_subjects (source_id, subject_id, position) VALUES (?, ?, 0)",
                (source_id, subject_id),
            )
            commit_research_batch(
                con,
                subject_id,
                packs=[
                    {
                        "pack_id": f"{subject_id}.{subtopic_id}.pack",
                        "subtopic_id": subtopic_id,
                        "title": subtopic_title,
                        "version_scope": "General",
                        "valid_until": None,
                        "outcomes": {"ready": f"Explain {subtopic_title}."},
                        "sources": [source_id],
                        "claims": [
                            {
                                "claim_id": "c1",
                                "statement": claim_text,
                                "claim_type": "mechanism",
                                "source_ids": [source_id],
                                "locators": [{"source_id": source_id, "section": "1"}],
                            }
                        ],
                        "misconceptions": [],
                    }
                ],
                author="test",
            )


def _configure_search(client: TestClient) -> None:
    resp = client.put(
        "/api/settings/search",
        json={
            "provider": "tavily",
            "api_key": "tvly-scope-test-key",
            "is_enabled": True,
            "fallback_enabled": False,
        },
    )
    assert resp.status_code == 200, resp.text


def _recording_transport(requests: list[httpx.Request]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if "api.tavily.com" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "title": "Neural Regression Scope",
                            "url": MCVCC_PAGE_URL,
                            "content": "Neural regression gradient descent updates weights.",
                        }
                    ]
                },
            )
        if str(request.url).startswith(MCVCC_PAGE_URL.split("/neural")[0]):
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text=MCVCC_PAGE_HTML,
            )
        return httpx.Response(404, text="unexpected url")

    return httpx.MockTransport(handler)


class _ResourceModel(FakeStudyModel):
    reply_text: str = json.dumps(
        {
            "answer": "SECRET_ML_WEB_CLAIM neural regression gradient descent updates weights.",
            "suggested_next_step": "Continue teaching neural regression.",
        }
    )


def _counts(db_path: Path) -> dict[str, int]:
    tables = (
        "subjects",
        "topics",
        "subtopics",
        "sources",
        "source_subjects",
        "resources",
        "knowledge_packs",
        "knowledge_pack_revisions",
        "notes",
    )
    with closing(connect_db(db_path)) as con:
        return {
            table: int(con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            for table in tables
        }


def _run_consult_tool(
    client: TestClient,
    tutor_model: FakeStudyModel,
    session_id: str,
    *,
    args: dict[str, Any],
    call_id: str = "call-resource-scope",
) -> dict[str, Any]:
    tutor_model.scripted_tool_calls = [
        {"id": call_id, "name": "consult_resource_agent", "args": args}
    ]
    response = client.post(
        "/api/chat/stream",
        json={"session_id": session_id, "message": "Continue the lesson."},
    )
    assert response.status_code == 200, response.text
    events = _parse_sse(response.text)
    end = next(
        d for ev, d in events if ev == "tool:end" and d.get("name") == "consult_resource_agent"
    )
    output = end["output"]
    return output if isinstance(output, dict) else json.loads(output)


def test_resource_agent_empty_target_session_rejects_cross_subject_and_payload_target_spoofing(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    tutor_model = FakeStudyModel(reply_text="Could not look that up.")
    resource_model = _ResourceModel()
    app.state.model_factory = lambda provider, model_id, session_id=None: (
        resource_model if (session_id or "").endswith(":resource") else tutor_model
    )
    requests: list[httpx.Request] = []
    app.state.http_transport = _recording_transport(requests)

    with TestClient(app) as client:
        seed_provider(client)
        _configure_search(client)
        _seed_subject(
            client,
            temp_db_paths["workbench_db"],
            subject_id="db",
            subject_title="Databases",
            topic_id="db.tx",
            subtopic_id="db.mvcc",
            subtopic_title="MVCC Isolation",
            source_id="src-db",
            source_url="https://db.example.test/mvcc",
            claim_text="DB_MVCC_CLAIM snapshot visibility keeps readers and writers independent.",
        )
        _seed_subject(
            client,
            temp_db_paths["workbench_db"],
            subject_id="ml",
            subject_title="Machine Learning",
            topic_id="ml.foundations",
            subtopic_id="ml.regression",
            subtopic_title="Neural Regression",
            source_id="src-ml",
            source_url="https://ml.example.test/regression",
            claim_text="SECRET_ML_CLAIM neural regression gradient descent updates weights.",
        )
        assert (
            client.post(
                "/api/curriculum/subtopics",
                json={
                    "id": "db.files",
                    "subject_id": "db",
                    "topic_id": "db.tx",
                    "title": "File Formats",
                    "description": "Binary page layouts.",
                    "outcomes": {"ready": "Explain file layouts."},
                },
            ).status_code
            == 201
        )
        assert (
            client.put(
                "/api/subjects/db/notes/db.files",
                json={
                    "title": "SECRET_DB_FILES Notes",
                    "content_markdown": "SECRET_DB_FILES binary page layout note.",
                },
            ).status_code
            == 200
        )
        empty_session = _create_session(client, subject_id="db", mode="revise", targets=[])
        before = _counts(temp_db_paths["workbench_db"])

        # 1. Model-supplied cross-subject subject/targets on a session with no trusted targets.
        leaked = _run_consult_tool(
            client,
            tutor_model,
            empty_session,
            args={
                "intent": "Explain neural regression with gradient descent",
                "question": "How does neural regression gradient descent update weights?",
                "material_types": ["claims"],
                "subject_id": "ml",
                "target_subtopic_ids": ["ml.regression"],
            },
        )
        assert leaked["status"] == "error", leaked
        assert "SECRET_ML_CLAIM" not in json.dumps(leaked)
        assert leaked["excerpts"] == []
        assert leaked["citations"] == []
        assert leaked["changed"] is False
        assert not resource_model.recorded_messages

        # 2. Model-supplied same-subject payload target on a session with no trusted targets.
        target_spoof = _run_consult_tool(
            client,
            tutor_model,
            empty_session,
            args={
                "intent": "Explain file formats",
                "question": "SECRET_DB_FILES page layout",
                "material_types": ["notes"],
                "subject_id": "db",
                "target_subtopic_ids": ["db.files"],
            },
            call_id="call-resource-target-spoof",
        )
        assert target_spoof["status"] == "error", target_spoof
        assert "SECRET_DB_FILES" not in json.dumps(target_spoof)
        assert target_spoof["excerpts"] == []
        assert target_spoof["changed"] is False

        # 3. Neither spoofing attempt may search the web or mutate any subject material.
        web_spoof = _run_consult_tool(
            client,
            tutor_model,
            empty_session,
            args={
                "intent": "Teach neural regression gradient descent",
                "question": "How does neural regression gradient descent update weights?",
                "material_types": ["resource"],
                "subject_id": "ml",
                "target_subtopic_ids": ["ml.regression"],
            },
            call_id="call-resource-web-spoof",
        )
        assert web_spoof["status"] == "error", web_spoof
        assert not requests
        assert not resource_model.recorded_messages
        assert _counts(temp_db_paths["workbench_db"]) == before


def test_resource_agent_learn_and_revise_enforce_trusted_subject_targets_and_canonical_contract(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    tutor_model = FakeStudyModel(reply_text="Used trusted local scope.")
    resource_model = _ResourceModel()
    app.state.model_factory = lambda provider, model_id, session_id=None: (
        resource_model if (session_id or "").endswith(":resource") else tutor_model
    )
    requests: list[httpx.Request] = []
    app.state.http_transport = _recording_transport(requests)

    with TestClient(app) as client:
        seed_provider(client)
        _configure_search(client)
        _seed_subject(
            client,
            temp_db_paths["workbench_db"],
            subject_id="db",
            subject_title="Databases",
            topic_id="db.tx",
            subtopic_id="db.mvcc",
            subtopic_title="MVCC Isolation",
            source_id="src-db",
            source_url="https://db.example.test/mvcc",
            claim_text="DB_MVCC_CLAIM snapshot visibility keeps readers and writers independent.",
        )
        _seed_subject(
            client,
            temp_db_paths["workbench_db"],
            subject_id="ml",
            subject_title="Machine Learning",
            topic_id="ml.foundations",
            subtopic_id="ml.regression",
            subtopic_title="Neural Regression",
            source_id="src-ml",
            source_url="https://ml.example.test/regression",
            claim_text="SECRET_ML_CLAIM neural regression gradient descent updates weights.",
        )
        assert (
            client.post(
                "/api/curriculum/subtopics",
                json={
                    "id": "db.files",
                    "subject_id": "db",
                    "topic_id": "db.tx",
                    "title": "File Formats",
                    "description": "Binary page layouts.",
                    "outcomes": {"ready": "Explain file layouts."},
                },
            ).status_code
            == 201
        )
        canonical_fields = {
            "intent",
            "question",
            "teaching_context",
            "material_types",
            "depth",
            "response_budget",
            "subject_id",
            "target_subtopic_ids",
        }

        for mode in ("learn", "revise"):
            session_id = _create_session(
                client,
                subject_id="db",
                mode=mode,
                targets=["db.mvcc"],
            )

            # Canonical same-subject request still works, even with nested spoofed state supplied.
            valid = _run_consult_tool(
                client,
                tutor_model,
                session_id,
                args={
                    "intent": "Explain MVCC snapshot visibility",
                    "question": "DB_MVCC_CLAIM snapshot visibility readers writers",
                    "teaching_context": "Teaching MVCC isolation",
                    "material_types": ["claims"],
                    "depth": "standard",
                    "response_budget": 3000,
                    "subject_id": "db",
                    "target_subtopic_ids": ["db.mvcc"],
                    "state": {
                        "subject_id": "ml",
                        "target_subtopic_ids": ["ml.regression"],
                    },
                },
                call_id=f"call-resource-valid-{mode}",
            )
            assert valid["status"] == "ok", valid
            assert valid["subject_id"] == "db"
            assert valid["target_subtopic_ids"] == ["db.mvcc"]
            assert "DB_MVCC_CLAIM" in json.dumps(valid)
            assert "SECRET_ML_CLAIM" not in json.dumps(valid)

            consult_tool = next(
                tool for tool in tutor_model.bound_tools if tool.name == "consult_resource_agent"
            )
            schema_properties = set(
                consult_tool.tool_call_schema.model_json_schema()["properties"]
            )
            assert schema_properties == canonical_fields, schema_properties

            # Cross-subject spoof is rejected on trusted state, leaking/searching/writing nothing.
            spoof = _run_consult_tool(
                client,
                tutor_model,
                session_id,
                args={
                    "intent": "Teach neural regression",
                    "question": "How does neural regression gradient descent update weights?",
                    "material_types": ["resource"],
                    "subject_id": "ml",
                    "target_subtopic_ids": ["ml.regression"],
                },
                call_id=f"call-resource-subject-spoof-{mode}",
            )
            assert spoof["status"] == "error", spoof
            assert spoof["code"] == "OUT_OF_SCOPE", spoof
            assert spoof["field"] == "subject_id", spoof
            assert "SECRET_ML" not in json.dumps(spoof)
            assert spoof["excerpts"] == []
            assert spoof["changed"] is False

            # Same-subject payload target outside the trusted target/prerequisite scope is rejected.
            out_of_scope = _run_consult_tool(
                client,
                tutor_model,
                session_id,
                args={
                    "intent": "Explain file formats",
                    "question": "DB_MVCC_CLAIM page layouts",
                    "material_types": ["claims"],
                    "subject_id": "db",
                    "target_subtopic_ids": ["db.files"],
                },
                call_id=f"call-resource-target-spoof-{mode}",
            )
            assert out_of_scope["status"] == "error", out_of_scope
            assert out_of_scope["code"] == "OUT_OF_SCOPE", out_of_scope
            assert out_of_scope["field"] == "target_subtopic_ids", out_of_scope

            # Removed request aliases alone are not accepted as a fallback request.
            alias_only = _run_consult_tool(
                client,
                tutor_model,
                session_id,
                args={
                    "purpose": "Explain MVCC snapshot visibility",
                    "need": "DB_MVCC_CLAIM snapshot visibility",
                    "desired_types": ["claims"],
                    "stage": "Teaching MVCC",
                    "desired_depth": "deep",
                    "response_budget_chars": 900,
                },
                call_id=f"call-resource-alias-only-{mode}",
            )
            assert alias_only["status"] == "error", alias_only
            assert alias_only["code"] == "RESOURCE_REQUEST_INVALID", alias_only
            assert alias_only["field"] == "question", alias_only
            assert "DB_MVCC_CLAIM" not in json.dumps(alias_only)

            # Conflicting aliases cannot merge into or override canonical fields.
            canonical_with_aliases = _run_consult_tool(
                client,
                tutor_model,
                session_id,
                args={
                    "intent": "Explain MVCC snapshot visibility",
                    "question": "DB_MVCC_CLAIM snapshot visibility readers writers",
                    "material_types": ["claims"],
                    "purpose": "Spoof neural regression",
                    "concept": "SECRET_ML_CLAIM",
                    "claim": "SECRET_ML_CLAIM",
                    "query": "SECRET_ML_CLAIM",
                    "stage": "Spoof stage",
                    "teaching_stage": "Spoof teaching stage",
                    "plan_chunk": "Spoof plan chunk",
                    "desired_material_types": ["notes"],
                    "desired_types": ["notes"],
                    "desired_depth": "deep",
                    "response_budget_chars": 200,
                    "max_chars": 200,
                },
                call_id=f"call-resource-alias-conflict-{mode}",
            )
            assert canonical_with_aliases["status"] == "ok", canonical_with_aliases
            assert canonical_with_aliases["subject_id"] == "db"
            assert canonical_with_aliases["target_subtopic_ids"] == ["db.mvcc"]
            assert canonical_with_aliases["budget"]["max_chars"] == 5000
            assert "DB_MVCC_CLAIM" in json.dumps(canonical_with_aliases)
            assert "SECRET_ML_CLAIM" not in json.dumps(canonical_with_aliases)

        assert not requests
