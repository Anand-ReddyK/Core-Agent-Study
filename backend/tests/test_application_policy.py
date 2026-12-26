"""HTTP tests for editable application response, timing, and compaction policy."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.db import set_utc_clock
from app.domain.application_policy import load_application_policy
from app.features.live_study.session_policy import max_credited_interval_seconds
from app.main import create_app


def test_policy_endpoints_override_defaults_and_drive_study_time(
    temp_db_paths: dict[str, Path],
) -> None:
    set_utc_clock(None)
    app = create_app()
    with TestClient(app) as client:
        defaults = client.get("/api/settings/policy")
        assert defaults.status_code == 200, defaults.text
        body = defaults.json()
        assert body["response"]["ordinary_answer"] == {"min_words": 150, "max_words": 250}
        assert body["study_time"]["max_credited_interval_seconds"] == 300
        assert body["compaction"]["trigger_input_tokens"] == 150_000
        assert body["compaction"]["summary_max_tokens"] == 1_024

        updated = client.put(
            "/api/settings/policy",
            json={
                "response": {
                    "ordinary_answer": {"min_words": 120, "max_words": 210},
                    "worked_example": {"max_words": 420},
                },
                "study_time": {"max_credited_interval_seconds": 90},
                "compaction": {
                    "trigger_input_tokens": 80_000,
                    "reserved_output_tokens": 1_024,
                    "keep_recent_turns": 4,
                    "summary_max_tokens": 640,
                },
            },
        )
        assert updated.status_code == 200, updated.text
        result = updated.json()
        assert result["response"]["ordinary_answer"] == {
            "min_words": 120,
            "max_words": 210,
        }
        assert result["response"]["worked_example"] == {"max_words": 420}
        assert result["study_time"]["max_credited_interval_seconds"] == 90
        assert result["compaction"]["trigger_input_tokens"] == 80_000
        assert result["compaction"]["summary_max_tokens"] == 640

        patched = client.patch(
            "/api/settings/policy",
            json={"study_time": {"max_credited_interval_seconds": 60}},
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["response"]["ordinary_answer"]["max_words"] == 210
        assert max_credited_interval_seconds(temp_db_paths["workbench_db"]) == 60
        assert load_application_policy(temp_db_paths["workbench_db"])["study_time"][
            "max_credited_interval_seconds"
        ] == 60

        invalid = client.put(
            "/api/settings/policy",
            json={"response": {"unknown": {}}},
        )
        assert invalid.status_code == 422
        invalid_summary = client.put(
            "/api/settings/policy",
            json={"compaction": {"summary_max_tokens": 0}},
        )
        assert invalid_summary.status_code == 422
        empty = client.put("/api/settings/policy", json={})
        assert empty.status_code == 422
