"""Editable application policy defaults with one owner per rule.

Change study behavior defaults here instead of editing feature code. Keep
unrelated thresholds with their own owners.
"""

from __future__ import annotations

from typing import Any

DEFAULT_STUDY_CADENCE: dict[str, Any] = {
    "frequency": "weekly",
    "target_session_minutes": 30,
    "days_between_nudges": 7,
    "sessions_per_week": 3,
    "preferred_days": [],
}

DEFAULT_RESPONSE_POLICY: dict[str, Any] = {
    "ordinary_answer": {"min_words": 150, "max_words": 250},
    "worked_example": {"max_words": 350},
}

DEFAULT_STUDY_TIME_POLICY: dict[str, Any] = {
    "max_credited_interval_seconds": 300,
}

DEFAULT_COMPACTION_POLICY: dict[str, Any] = {
    "trigger_input_tokens": 150_000,
    "reserved_output_tokens": 2_048,
    "keep_recent_turns": 3,
    "summary_max_tokens": 1_024,
}

DEFAULT_APPLICATION_POLICY: dict[str, Any] = {
    "study_cadence": DEFAULT_STUDY_CADENCE,
    "response": DEFAULT_RESPONSE_POLICY,
    "study_time": DEFAULT_STUDY_TIME_POLICY,
    "compaction": DEFAULT_COMPACTION_POLICY,
}
