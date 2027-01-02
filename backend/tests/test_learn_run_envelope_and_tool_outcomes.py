"""HTTP/SSE tests for the versioned Learn run envelope and typed tool outcomes (#119)."""

from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from langchain_core.messages import ToolMessage

from app.db import connect_db, load_json
from app.main import create_app
from spec5_support import (
    seed_active_pack,
    seed_legacy_assessment_session,
    seed_provider,
    seed_subject_curriculum,
)
from study_support import FakeStudyModel, parse_sse as _parse_sse

_WRITE_TABLES = (
    "notes",
    "teaching_anchors",
    "flashcards",
    "glossary_terms",
    "assessment_evidence",
    "learning_records",
    "visual_artifacts",
)


def _create_session(
    client: TestClient,
    *,
    subject_id: str = "db",
    mode: str = "learn",
    targets: list[str] | None = None,
    provider_id: str = "openai",
    model_id: str = "gpt-4o-mini",
) -> str:
    resp = client.post(
        "/api/sessions",
        json={
            "subject_id": subject_id,
            "mode": mode,
            "targets": ["db.mvcc"] if targets is None else targets,
            "provider_id": provider_id,
            "model_id": model_id,
        },
    )
    assert resp.status_code == 201, resp.text
    return str(resp.json()["id"])


def _seed_other_subject(client: TestClient) -> None:
    assert (
        client.post(
            "/api/subjects",
            json={"id": "ml", "title": "Machine Learning", "description": ""},
        ).status_code
        == 201
    )
    assert (
        client.post(
            "/api/curriculum/topics",
            json={"id": "ml.core", "subject_id": "ml", "title": "Core"},
        ).status_code
        == 201
    )
    assert (
        client.post(
            "/api/curriculum/subtopics",
            json={
                "id": "ml.regression",
                "subject_id": "ml",
                "topic_id": "ml.core",
                "title": "Neural Regression",
                "outcomes": {"ready": "Explain gradient descent."},
            },
        ).status_code
        == 201
    )


def _table_counts(db_path: Path) -> dict[str, int]:
    with closing(connect_db(db_path)) as con:
        return {
            table: int(con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            for table in _WRITE_TABLES
        }


def _session_data(db_path: Path, session_id: str) -> dict[str, Any]:
    with closing(connect_db(db_path)) as con:
        row = con.execute(
            "SELECT data_json FROM sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
    assert row is not None
    data = load_json(row["data_json"], {})
    return data if isinstance(data, dict) else {}


def _tool_end(events: list[tuple[str, dict[str, Any]]], name: str) -> dict[str, Any]:
    return next(
        data
        for event, data in events
        if event == "tool:end" and data.get("name") == name
    )


def _last_tool_message(model: FakeStudyModel) -> ToolMessage:
    for messages in reversed(model.recorded_messages):
        tool_messages = [message for message in messages if isinstance(message, ToolMessage)]
        if tool_messages:
            return tool_messages[-1]
    raise AssertionError(model.recorded_messages)


def test_learn_run_envelope_is_versioned_persisted_and_legacy_readable(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    fake = FakeStudyModel(reply_text="Grounded reply.")
    app.state.model_factory = lambda provider, model_id, session_id=None: fake
    db_path = temp_db_paths["workbench_db"]

    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(db_path)
        session_id = _create_session(client)

        response = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Explain MVCC visibility."},
        )
        assert response.status_code == 200, response.text
        events = _parse_sse(response.text)
        final_event = next(data for name, data in events if name == "final")
        done_event = next(data for name, data in events if name == "done")

        # Existing legacy done/final fields stay intact for older clients.
        for key in ("thread_id", "interrupted", "aborted", "duration_ms"):
            assert key in done_event
        assert done_event["session_id"] == session_id
        assert done_event["interrupted"] is False
        assert done_event["aborted"] is False
        assert final_event["thread_id"] == session_id
        assert final_event["provider_id"] == "openai"
        assert final_event["model_id"] == "gpt-4o-mini"
        turn = final_event["turn"]
        assert turn["content"] == "Grounded reply."
        assert turn["role"] == "assistant"

        envelope = done_event["run_envelope"]
        assert envelope["version"] == 1
        assert envelope["run_id"].startswith("run-")
        assert envelope["run_id"] != turn["id"]
        assert envelope["workflow"] == {"name": "learn", "version": 1}
        assert envelope["objective"] == "Explain MVCC visibility."
        assert envelope["subject_id"] == "db"
        assert envelope["target_subtopic_ids"] == ["db.mvcc"]
        assert envelope["provider_selection"] == {
            "provider_id": "openai",
            "model_id": "gpt-4o-mini",
        }
        allowances = envelope["remaining_allowances"]
        for key in (
            "model_calls",
            "tool_calls",
            "tokens",
            "estimated_cost_usd",
            "deadline_seconds",
            "repairs",
            "repeated_failures",
        ):
            assert key in allowances
            assert allowances[key] is not None
        assert "last_verified_milestone" in envelope
        assert envelope["status"] == "completed"

        # Envelope is persisted separately from the Session Turn and in turn metadata.
        assert turn["metadata"]["run_envelope"] == envelope
        persisted = _session_data(db_path, session_id)["run_envelope"]
        assert persisted == envelope

        turns = client.get(f"/api/sessions/{session_id}/turns").json()["turns"]
        assert turns[-1]["id"] == turn["id"]
        assert turns[-1]["metadata"]["run_envelope"] == envelope
        for legacy_key in ("id", "role", "content", "tool_calls", "position", "created_at"):
            assert legacy_key in turns[-1]


def test_learn_denied_tool_and_cross_subject_write_make_zero_writes(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    fake = FakeStudyModel(
        scripted_tool_calls=[
            {
                "id": "call-denied-tool",
                "name": "delete_subject",
                "args": {"subject_id": "ml"},
            }
        ],
        reply_text="I could not run that tool.",
    )
    app.state.model_factory = lambda provider, model_id, session_id=None: fake
    db_path = temp_db_paths["workbench_db"]

    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(db_path)
        _seed_other_subject(client)
        session_id = _create_session(client)
        before = _table_counts(db_path)

        denied = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Try an unregistered tool."},
        )
        assert denied.status_code == 200, denied.text
        denied_events = _parse_sse(denied.text)
        names = [name for name, _ in denied_events]
        assert names.index("tool:start") < names.index("tool:end")
        denied_end = _tool_end(denied_events, "delete_subject")
        assert denied_end["status"] == "error"
        denied_output = json.loads(denied_end["output"])
        assert denied_output["status"] == "error"
        assert denied_output["code"] == "TOOL_NOT_ALLOWED"
        assert denied_output["field"] == "tool"
        assert denied_output["side_effect"] == "none"
        assert "use_allowed_tool" in denied_output["allowed_actions"]

        denied_message = _last_tool_message(fake)
        assert denied_message.status == "error"
        assert json.loads(str(denied_message.content))["code"] == "TOOL_NOT_ALLOWED"
        assert _table_counts(db_path) == before

        fake.scripted_tool_calls = [
            {
                "id": "call-cross-subject-note",
                "name": "upsert_note",
                "args": {
                    "subtopic_id": "ml.regression",
                    "title": "Cross-subject write",
                    "content_markdown": "This must never be persisted.",
                },
            }
        ]
        cross = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Try writing another Subject's note."},
        )
        assert cross.status_code == 200, cross.text
        cross_events = _parse_sse(cross.text)
        cross_end = _tool_end(cross_events, "upsert_note")
        assert cross_end["status"] == "error"
        cross_output = json.loads(cross_end["output"])
        assert cross_output["status"] == "error"
        assert cross_output["code"] == "OUT_OF_SCOPE"
        assert cross_output["field"] == "subtopic_id"
        assert cross_output["side_effect"] == "none"
        assert "use_active_scope" in cross_output["allowed_actions"]

        cross_message = _last_tool_message(fake)
        assert cross_message.status == "error"
        cross_payload = json.loads(str(cross_message.content))
        assert cross_payload["code"] == "OUT_OF_SCOPE"
        assert cross_payload["field"] == "subtopic_id"
        assert _table_counts(db_path) == before


def test_learn_safe_field_error_reaches_model_without_writes(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    fake = FakeStudyModel(
        scripted_tool_calls=[
            {
                "id": "call-missing-fields",
                "name": "upsert_note",
                "args": {"subtopic_id": "db.mvcc"},
            }
        ],
        reply_text="The tool call had invalid arguments.",
    )
    app.state.model_factory = lambda provider, model_id, session_id=None: fake
    db_path = temp_db_paths["workbench_db"]

    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(db_path)
        session_id = _create_session(client)
        before = _table_counts(db_path)

        response = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Save a note without required fields."},
        )
        assert response.status_code == 200, response.text
        events = _parse_sse(response.text)
        tool_end = _tool_end(events, "upsert_note")
        assert tool_end["status"] == "error"
        payload = json.loads(tool_end["output"])
        assert payload["status"] == "error"
        assert payload["code"] == "VALIDATION_ERROR"
        assert payload["field"] == "title"
        assert payload["side_effect"] == "none"
        assert "fix_arguments" in payload["allowed_actions"]
        assert "title" in payload["message"]
        assert "db.mvcc" not in json.dumps(payload)

        tool_message = _last_tool_message(fake)
        assert tool_message.status == "error"
        model_payload = json.loads(str(tool_message.content))
        assert model_payload["status"] == "error"
        assert model_payload["code"] == "VALIDATION_ERROR"
        assert model_payload["field"] == "title"
        assert model_payload["side_effect"] == "none"
        assert "fix_arguments" in model_payload["allowed_actions"]
        assert _table_counts(db_path) == before

        # Tool-level field validation failures are also routed as safe typed errors.
        fake.scripted_tool_calls = [
            {
                "id": "call-missing-subtopic",
                "name": "upsert_note",
                "args": {
                    "subtopic_id": "db.missing",
                    "title": "Missing target",
                    "content_markdown": "Must not persist.",
                },
            }
        ]
        missing = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Save a note for a missing subtopic."},
        )
        assert missing.status_code == 200, missing.text
        missing_events = _parse_sse(missing.text)
        missing_end = _tool_end(missing_events, "upsert_note")
        assert missing_end["status"] == "error"
        missing_output = json.loads(missing_end["output"])
        assert missing_output["code"] == "SUBTOPIC_NOT_FOUND"
        assert missing_output["field"] == "subtopic_id"

        missing_message = _last_tool_message(fake)
        assert missing_message.status == "error"
        missing_model_payload = json.loads(str(missing_message.content))
        assert missing_model_payload["code"] == "SUBTOPIC_NOT_FOUND"
        assert missing_model_payload["field"] == "subtopic_id"
        assert missing_model_payload["side_effect"] == "none"
        assert "verify_subtopic_id" in missing_model_payload["allowed_actions"]
        assert _table_counts(db_path) == before


def test_learn_interrupt_stays_resumable_and_updates_same_run_envelope(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    fake = FakeStudyModel(
        scripted_tool_calls=[
            {
                "id": "call-assess-envelope",
                "name": "record_assessment",
                "args": {
                    "subtopic_id": "db.mvcc",
                    "score": 2,
                    "context": "formative",
                    "kind": "application",
                    "answer_summary": "Explained snapshot visibility.",
                    "rationale": "Confirm before recording.",
                },
            }
        ]
    )
    app.state.model_factory = lambda provider, model_id, session_id=None: fake
    db_path = temp_db_paths["workbench_db"]

    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(db_path)
        session_id = seed_legacy_assessment_session(db_path, _create_session(client))

        first = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Check my understanding."},
        )
        assert first.status_code == 200, first.text
        first_events = _parse_sse(first.text)
        interrupt = next(data for event, data in first_events if event == "interrupt")
        assert interrupt["payload"]["type"] == "assessment_confirmation"
        waiting_done = next(data for event, data in first_events if event == "done")
        assert waiting_done["interrupted"] is True
        waiting_envelope = waiting_done["run_envelope"]
        assert waiting_envelope["status"] == "waiting"
        run_id = waiting_envelope["run_id"]
        waiting_cursor = first.headers["X-Stream-Cursor"]
        assert waiting_cursor.split(":")[0] == run_id
        assert _session_data(db_path, session_id)["run_envelope"]["run_id"] == run_id
        assert _session_data(db_path, session_id)["run_envelope"]["status"] == "waiting"
        assert client.get("/api/subjects/db/evidence?subtopic_id=db.mvcc").json() == []

        resumed = client.post(
            "/api/chat/resume",
            json={
                "session_id": session_id,
                "value": {"action": "confirm", "score": 3, "context": "interview"},
            },
        )
        assert resumed.status_code == 200, resumed.text
        resumed_events = _parse_sse(resumed.text)
        completed_done = next(data for event, data in resumed_events if event == "done")
        assert completed_done["interrupted"] is False
        completed_envelope = completed_done["run_envelope"]
        assert completed_envelope["run_id"] == run_id
        assert completed_envelope["status"] == "completed"
        resumed_cursor = resumed.headers["X-Stream-Cursor"]
        assert resumed_cursor.split(":")[0] == run_id
        assert resumed_cursor != waiting_cursor
        assert f"id: {resumed_cursor.removesuffix(':0')}:1\n" in resumed.text
        old_stream = client.get(
            f"/api/sessions/{session_id}/run/stream",
            headers={"Last-Event-ID": waiting_cursor},
        )
        assert old_stream.status_code == 409
        assert old_stream.json()["error"]["code"] == "STREAM_CURSOR_EXPIRED"
        assert (
            _session_data(db_path, session_id)["run_envelope"]["status"] == "completed"
        )
        evidence = client.get("/api/subjects/db/evidence?subtopic_id=db.mvcc").json()
        assert len(evidence) == 1
        assert evidence[0]["score"] == 3


def test_learn_provider_secrets_never_reach_events_or_persisted_turns(
    temp_db_paths: dict[str, Path],
) -> None:
    secret = "sk-learn-event-secret-4321"
    app = create_app()
    fake = FakeStudyModel(
        scripted_tool_calls=[
            {
                "id": "call-secret-note",
                "name": "upsert_note",
                "args": {
                    "subtopic_id": "db.mvcc",
                    "title": f"Secret title {secret}",
                    "content_markdown": f"Secret body {secret}",
                },
            }
        ],
        reply_text=f"Saved your note with key {secret}.",
    )
    app.state.model_factory = lambda provider, model_id, session_id=None: fake
    db_path = temp_db_paths["workbench_db"]

    with TestClient(app) as client:
        assert (
            client.post(
                "/api/providers",
                json={
                    "id": "vault",
                    "name": "Vault",
                    "kind": "openai_compatible",
                    "base_url": "http://localhost:11434/v1",
                    "api_key": secret,
                    "default_model": "test-model",
                    "is_enabled": True,
                },
            ).status_code
            == 201
        )
        seed_subject_curriculum(client)
        seed_active_pack(db_path)
        session_id = _create_session(
            client,
            provider_id="vault",
            model_id="test-model",
        )

        response = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Save a note safely."},
        )
        assert response.status_code == 200, response.text
        assert secret not in response.text

        events = _parse_sse(response.text)
        tool_start = next(data for event, data in events if event == "tool:start")
        tool_end = _tool_end(events, "upsert_note")
        assert secret not in json.dumps(tool_start)
        assert secret not in json.dumps(tool_end)
        output = tool_end["output"]
        assert "[REDACTED]" in json.dumps(output)
        assert tool_end["status"] == "ok"
        output_payload = json.loads(output)
        assert "[REDACTED]" in output_payload["current_state"]["title"]
        assert secret not in output_payload["current_state"]["title"]
        token_text = "".join(
            data.get("text", "") for event, data in events if event == "token"
        )
        assert secret not in token_text
        assert "[REDACTED]" in token_text

        turns = client.get(f"/api/sessions/{session_id}/turns").json()["turns"]
        assert secret not in json.dumps(turns)
        assert secret not in json.dumps(_session_data(db_path, session_id))


def test_learn_plural_subject_references_are_rejected_centrally_with_zero_writes(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    db_path = temp_db_paths["workbench_db"]

    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(db_path)
        _seed_other_subject(client)
        db_session_id = _create_session(client)
        ml_session_id = _create_session(
            client,
            subject_id="ml",
            mode="revise",
            targets=["ml.regression"],
        )
        evidence_resp = client.post(
            "/api/subjects/ml/evidence",
            json={
                "subtopic_id": "ml.regression",
                "score": 3.0,
                "context": "formative",
                "answer_summary": "Other subject evidence.",
                "session_id": ml_session_id,
            },
        )
        assert evidence_resp.status_code == 201, evidence_resp.text
        ml_evidence_id = str(evidence_resp.json()["evidence"]["evidence_id"])
        curriculum = client.get("/api/subjects/ml/curriculum").json()
        ml_outcome = next(
            key
            for topic in curriculum.get("topics", [])
            for subtopic in topic.get("subtopics", [])
            if subtopic.get("id") == "ml.regression"
            for key in (subtopic.get("outcomes") or {})
        )
        before = _table_counts(db_path)
        base_args: dict[str, Any] = {
            "title": "Plural ownership probe",
            "what_learned": "Must never persist cross-subject references.",
            "teaching_implication": "Reject before dispatch.",
            "session_ids": [db_session_id],
        }
        cases = [
            ({"subtopic_ids": ["ml.regression"]}, "subtopic_ids"),
            ({"session_ids": [ml_session_id]}, "session_ids"),
            ({"evidence_ids": [ml_evidence_id]}, "evidence_ids"),
            ({"outcome_ids": [ml_outcome]}, "outcome_ids"),
        ]
        # Re-run each case as its own Learn run so repeated policy denials cannot
        # mask one another and every case starts with full allowances.
        for override, field in cases:
            case_model = FakeStudyModel(
                scripted_tool_calls=[
                    {
                        "id": f"call-plural-{field}",
                        "name": "record_learning_record",
                        "args": {**base_args, **override},
                    }
                ],
                reply_text="Rejected.",
            )
            app.state.model_factory = (
                lambda provider, model_id, session_id=None, current=case_model: current
            )
            response = client.post(
                "/api/chat/stream",
                json={"session_id": db_session_id, "message": f"Probe {field}."},
            )
            assert response.status_code == 200, response.text
            events = _parse_sse(response.text)
            tool_end = _tool_end(events, "record_learning_record")
            payload = json.loads(tool_end["output"])
            assert payload["status"] == "error"
            assert payload["code"] == "OUT_OF_SCOPE", (field, payload)
            assert payload["field"] == field
            assert payload["side_effect"] == "none"
        assert _table_counts(db_path) == before
        assert client.get("/api/subjects/db/learning-records").json() == []
        assert client.get("/api/subjects/ml/learning-records").json() == []
