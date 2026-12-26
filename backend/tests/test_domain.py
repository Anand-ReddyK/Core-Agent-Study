from datetime import datetime, timezone

import pytest

from app.domain.dag import DagValidationError, validate_prerequisites_dag
from app.domain.knowledge_packs import validate_pack_draft
from app.domain.srs import apply_flashcard_review, review_interval
from app.policy import DEFAULT_APPLICATION_POLICY


def test_application_policy_defaults_have_one_owner() -> None:
    assert DEFAULT_APPLICATION_POLICY["study_cadence"] == {
        "frequency": "weekly",
        "target_session_minutes": 30,
        "days_between_nudges": 7,
        "sessions_per_week": 3,
        "preferred_days": [],
    }
    assert DEFAULT_APPLICATION_POLICY["response"] == {
        "ordinary_answer": {"min_words": 150, "max_words": 250},
        "worked_example": {"max_words": 350},
    }
    assert DEFAULT_APPLICATION_POLICY["study_time"] == {
        "max_credited_interval_seconds": 300
    }
    assert DEFAULT_APPLICATION_POLICY["compaction"] == {
        "trigger_input_tokens": 150_000,
        "reserved_output_tokens": 2_048,
        "keep_recent_turns": 3,
        "summary_max_tokens": 1_024,
    }


def test_review_interval_falls_back_to_default_policy_values() -> None:
    assert review_interval(0, 0, {"base_interval_days_by_score": {}}) == 1
    assert review_interval(4, 4, {}) == 60


@pytest.mark.parametrize(
    ("score", "streak", "expected_days"),
    [
        (0, 0, 1),
        (1, 0, 1),
        (2, 1, 3),
        (2, 2, 5),   # 3 * 1.8 = 5.4 -> 5
        (3, 1, 7),
        (3, 2, 13),  # 7 * 1.8 = 12.6 -> 13
        (4, 1, 14),
        (4, 2, 25),  # 14 * 1.8 = 25.2 -> 25
        (4, 3, 45),  # 14 * 1.8^2 = 45.36 -> 45
        (4, 4, 60),  # 14 * 1.8^3 = 81.648 -> capped at 60
        (4, 12, 60),
    ],
)
def test_review_interval_matches_legacy_formula(score: float, streak: int, expected_days: int) -> None:
    assert review_interval(score, streak) == expected_days


def test_apply_flashcard_review_updates_streak_and_resets_on_low_score() -> None:
    now = datetime(2026, 12, 21, 10, 0, 0, tzinfo=timezone.utc)

    first = apply_flashcard_review(streak=0, score=3, now=now)
    assert first.streak == 1
    assert first.interval_days == 7
    assert first.last_reviewed_at == "2026-12-21T10:00:00Z"
    assert first.due_at == "2026-12-28T10:00:00Z"

    second = apply_flashcard_review(streak=first.streak, score=4, now=now)
    assert second.streak == 2
    assert second.interval_days == 25
    assert second.due_at == "2027-01-15T10:00:00Z"

    lapse = apply_flashcard_review(streak=second.streak, score=1, now=now)
    assert lapse.streak == 0
    assert lapse.interval_days == 1
    assert lapse.due_at == "2026-12-22T10:00:00Z"

    zero = apply_flashcard_review(streak=5, score=0, now=now)
    assert zero.streak == 0
    assert zero.interval_days == 1
    assert zero.due_at == "2026-12-22T10:00:00Z"


def test_dag_accepts_valid_graph() -> None:
    nodes = {"a", "b", "c", "d"}
    edges = {"a": [], "b": ["a"], "c": ["a"], "d": ["b", "c"]}
    validate_prerequisites_dag(edges, nodes)


def test_dag_rejects_self_loop_missing_and_cycles() -> None:
    with pytest.raises(DagValidationError, match="self"):
        validate_prerequisites_dag({"a": ["a"]}, {"a"})

    with pytest.raises(DagValidationError, match="not in this subject"):
        validate_prerequisites_dag({"a": ["other"]}, {"a"})

    with pytest.raises(DagValidationError, match="cycle"):
        validate_prerequisites_dag({"a": ["b"], "b": ["a"]}, {"a", "b"})

    with pytest.raises(DagValidationError, match="cycle"):
        validate_prerequisites_dag({"a": ["b"], "b": ["c"], "c": ["a"]}, {"a", "b", "c"})


def test_pack_validation_rejects_unread_claims_even_with_one_read_source() -> None:
    draft = {
        "subtopic_id": "db.mvcc",
        "title": "MVCC",
        "version_scope": "Postgres",
        "outcomes": {"o1": "Explain snapshots"},
        "claims": [
            {
                "claim_id": "c1",
                "claim_type": "mechanism",
                "statement": "Readers see a stable snapshot.",
                "source_ids": ["READ-SRC"],
                "locators": [{"source_id": "READ-SRC", "section": "1"}],
            },
            {
                "claim_id": "c2",
                "claim_type": "mechanism",
                "statement": "Unread link claim.",
                "source_ids": ["UNREAD-SRC"],
                "locators": [{"source_id": "UNREAD-SRC", "section": "2"}],
            },
        ],
        "misconceptions": [],
    }
    errors = validate_pack_draft(
        draft,
        valid_source_ids={"READ-SRC", "UNREAD-SRC"},
        read_source_ids={"READ-SRC"},
    )
    assert any("not actually read" in error and "UNREAD-SRC" in error for error in errors)
    read_only = validate_pack_draft(
        {
            **draft,
            "claims": [draft["claims"][0]],
        },
        valid_source_ids={"READ-SRC", "UNREAD-SRC"},
        read_source_ids={"READ-SRC"},
    )
    assert read_only == []
