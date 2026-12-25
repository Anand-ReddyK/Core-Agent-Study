"""HTTP/SSE tests for record-scoped all-runs Builder usage and multi-run totals."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.main import create_app
from app.runtime.model_usage import build_builder_usage_report
from test_builder_debug_api import (
    DebugBuilderModel,
    _app_with_model,
    _edit_proposal_response,
    _goal_response,
    _parse_sse,
    _seed_provider,
    _seed_subject_with_curriculum,
    _table_counts,
)


def _discussion_response(message: str, usage: dict[str, Any]) -> dict[str, Any]:
    return {
        "content": json.dumps({"message": message, "proposal": None}),
        "usage": usage,
    }


def _run_id_from_stream(response_text: str) -> str:
    frames = _parse_sse(response_text)
    debug_frames = [data for name, data in frames if name == "debug"]
    assert debug_frames, "debug capture should stream additive frames"
    assert frames[-1][0] == "done"
    assert debug_frames[-1]["kind"] == "run_end"
    return str(debug_frames[0]["run_id"])


def test_multi_run_debug_usage_totals_for_create_and_edit_keep_run_and_public_scope(
    temp_db_paths: dict[str, Path],
) -> None:
    model = DebugBuilderModel(
        responses=[
            _goal_response(),
            _discussion_response(
                "Noted. Keep discussing the goal without changing the draft.",
                {
                    "input_tokens": 80,
                    "output_tokens": 16,
                    "total_tokens": 96,
                    "input_token_details": {"cache_read": 0},
                },
            ),
            _edit_proposal_response(
                "Graph Theory",
                reasoning="Rename topic while preserving children.",
                usage={
                    "input_tokens": 100,
                    "output_tokens": 10,
                    "total_tokens": 110,
                    "input_token_details": {"cache_read": 0},
                },
            ),
            _discussion_response(
                "The topic proposal is still waiting for a decision.",
                {
                    "input_tokens": 80,
                    "output_tokens": 16,
                    "total_tokens": 96,
                    "input_token_details": {"cache_read": 18},
                },
            ),
        ]
    )
    app = _app_with_model(model, temp_db_paths["tmp_path"])
    db_path = temp_db_paths["workbench_db"]

    with TestClient(app) as client:
        assert client.put("/api/settings/diagnostics", json={"debug_mode": True}).status_code == 200
        _seed_provider(client)
        _seed_subject_with_curriculum(client)

        draft = client.post(
            "/api/subject-drafts",
            json={"title": "Multi-run usage draft", "description": "Create usage scope"},
        )
        assert draft.status_code == 201, draft.text
        draft_id = draft.json()["draft_id"]

        first_create = client.post(
            f"/api/subject-drafts/{draft_id}/messages",
            json={
                "message": "Set the subject goal.",
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
                "use_web_search": False,
            },
        )
        assert first_create.status_code == 200, first_create.text
        create_run_one = _run_id_from_stream(first_create.text)

        second_create = client.post(
            f"/api/subject-drafts/{draft_id}/messages",
            json={
                "message": "Keep the goal discussion only.",
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
                "use_web_search": False,
            },
        )
        assert second_create.status_code == 200, second_create.text
        create_run_two = _run_id_from_stream(second_create.text)
        assert create_run_two != create_run_one

        draft_runs = client.get(f"/api/subject-drafts/{draft_id}/debug").json()
        assert [run["run_id"] for run in draft_runs["runs"]] == [
            create_run_one,
            create_run_two,
        ]

        before_draft_state = client.get(f"/api/subject-drafts/{draft_id}").json()
        before_counts = _table_counts(db_path)
        draft_usage_response = client.get(f"/api/subject-drafts/{draft_id}/debug/usage")
        assert draft_usage_response.status_code == 200, draft_usage_response.text
        draft_usage = draft_usage_response.json()
        assert draft_usage == build_builder_usage_report(db_path, record_id=draft_id)
        assert draft_usage["totals"]["call_count"] == 2
        assert draft_usage["totals"]["input_tokens"] == 200
        assert draft_usage["totals"]["output_tokens"] == 40
        assert draft_usage["totals"]["cached_input_tokens"] == 30
        assert draft_usage["totals"]["total_tokens"] == 240
        assert [call["builder_run_id"] for call in draft_usage["calls"]] == [
            create_run_one,
            create_run_two,
        ]
        assert all(call["builder_record_id"] == draft_id for call in draft_usage["calls"])
        assert all(call["builder_mode"] == "create" for call in draft_usage["calls"])
        assert set(draft_usage["by_run"]) == {create_run_one, create_run_two}
        assert draft_usage["by_run"][create_run_one]["input_tokens"] == 120
        assert draft_usage["by_run"][create_run_one]["call_count"] == 1
        assert draft_usage["by_run"][create_run_two]["input_tokens"] == 80
        assert draft_usage["by_run"][create_run_two]["call_count"] == 1
        assert draft_usage["by_record"][draft_id]["total_tokens"] == 240
        assert set(draft_usage["by_attempt"]) == {
            f"{create_run_one}:1",
            f"{create_run_two}:1",
        }

        # Per-run detail retains its own run-scoped usage slice.
        create_one_detail = client.get(
            f"/api/subject-drafts/{draft_id}/debug/runs/{create_run_one}"
        ).json()
        create_two_detail = client.get(
            f"/api/subject-drafts/{draft_id}/debug/runs/{create_run_two}"
        ).json()
        assert create_one_detail["usage"]["totals"]["call_count"] == 1
        assert create_one_detail["usage"]["totals"]["input_tokens"] == 120
        assert create_one_detail["usage"]["totals"]["cached_input_tokens"] == 30
        assert create_two_detail["usage"]["totals"]["call_count"] == 1
        assert create_two_detail["usage"]["totals"]["input_tokens"] == 80
        assert create_two_detail["usage"]["totals"]["output_tokens"] == 16
        assert create_one_detail["prompts"]
        assert create_two_detail["prompts"]
        assert create_one_detail["validation"]
        assert create_two_detail["validation"]

        # Debug usage reads stay read-only and never touch study-session tables.
        assert client.get(f"/api/subject-drafts/{draft_id}").json() == before_draft_state
        after_counts = _table_counts(db_path)
        assert after_counts == before_counts
        assert after_counts.get("sessions", 0) == 0
        assert after_counts.get("session_turns", 0) == 0
        assert after_counts.get("session_events", 0) == 0

        # Edit mode gets the same record-scoped all-runs capability.
        edit = client.post("/api/subject-edits", json={"subject_id": "algo"})
        assert edit.status_code == 201, edit.text
        edit_id = edit.json()["edit_id"]

        first_edit = client.post(
            f"/api/subject-edits/{edit_id}/messages",
            json={
                "message": "Rename the Graphs topic to Graph Theory.",
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
                "use_web_search": False,
            },
        )
        assert first_edit.status_code == 200, first_edit.text
        edit_run_one = _run_id_from_stream(first_edit.text)

        second_edit = client.post(
            f"/api/subject-edits/{edit_id}/messages",
            json={
                "message": "Just answer a discussion question about the pending proposal.",
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
                "use_web_search": False,
            },
        )
        assert second_edit.status_code == 200, second_edit.text
        edit_run_two = _run_id_from_stream(second_edit.text)
        assert edit_run_two != edit_run_one

        edit_runs = client.get(f"/api/subject-edits/{edit_id}/debug").json()
        assert [run["run_id"] for run in edit_runs["runs"]] == [
            edit_run_one,
            edit_run_two,
        ]

        before_edit_state = client.get(f"/api/subject-edits/{edit_id}").json()
        before_edit_counts = _table_counts(db_path)
        edit_usage_response = client.get(f"/api/subject-edits/{edit_id}/debug/usage")
        assert edit_usage_response.status_code == 200, edit_usage_response.text
        edit_usage = edit_usage_response.json()
        assert edit_usage == build_builder_usage_report(db_path, record_id=edit_id)
        assert edit_usage["totals"]["call_count"] == 2
        assert edit_usage["totals"]["input_tokens"] == 180
        assert edit_usage["totals"]["output_tokens"] == 26
        assert edit_usage["totals"]["cached_input_tokens"] == 18
        assert edit_usage["totals"]["total_tokens"] == 206
        assert [call["builder_run_id"] for call in edit_usage["calls"]] == [
            edit_run_one,
            edit_run_two,
        ]
        assert all(call["builder_record_id"] == edit_id for call in edit_usage["calls"])
        assert all(call["builder_mode"] == "edit" for call in edit_usage["calls"])
        assert set(edit_usage["by_run"]) == {edit_run_one, edit_run_two}
        assert edit_usage["by_run"][edit_run_one]["total_tokens"] == 110
        assert edit_usage["by_run"][edit_run_two]["total_tokens"] == 96
        assert edit_usage["by_record"][edit_id]["input_tokens"] == 180

        edit_one_detail = client.get(
            f"/api/subject-edits/{edit_id}/debug/runs/{edit_run_one}"
        ).json()
        edit_two_detail = client.get(
            f"/api/subject-edits/{edit_id}/debug/runs/{edit_run_two}"
        ).json()
        assert edit_one_detail["usage"]["totals"]["total_tokens"] == 110
        assert edit_two_detail["usage"]["totals"]["total_tokens"] == 96
        assert edit_one_detail["prompts"]
        assert edit_one_detail["validation"]
        assert edit_two_detail["prompts"]
        assert edit_two_detail["validation"]
        assert client.get(f"/api/subject-edits/{edit_id}").json() == before_edit_state
        assert _table_counts(db_path) == before_edit_counts

        # Public build_builder_usage_report stays unscoped across records/modes.
        all_usage = build_builder_usage_report(db_path)
        assert all_usage["totals"]["call_count"] == 4
        assert all_usage["totals"]["input_tokens"] == 380
        assert all_usage["totals"]["total_tokens"] == 446
        assert set(all_usage["by_record"]) == {draft_id, edit_id}
        assert set(all_usage["by_run"]) == {
            create_run_one,
            create_run_two,
            edit_run_one,
            edit_run_two,
        }

        # Record ownership and 404 behavior match the rest of the debug API.
        assert client.get(f"/api/subject-drafts/{edit_id}/debug/usage").status_code == 404
        assert client.get(f"/api/subject-edits/{draft_id}/debug/usage").status_code == 404
        assert client.get("/api/subject-drafts/missing/debug/usage").status_code == 404
        assert client.get("/api/subject-edits/missing/debug/usage").status_code == 404
        other_draft = client.post("/api/subject-drafts", json={"title": "Other usage draft"}).json()
        other_usage = client.get(
            f"/api/subject-drafts/{other_draft['draft_id']}/debug/usage"
        ).json()
        assert other_usage["calls"] == []
        assert other_usage["totals"]["call_count"] == 0
