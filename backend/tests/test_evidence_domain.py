"""Domain tests for assessment evidence scoring, EWMA mastery, confidence, SRS, and milestones."""

from __future__ import annotations

from contextlib import closing
import math
from pathlib import Path

import pytest

from app.db import connect_db, dump_json, init_db, utc_now_iso
from app.domain.evidence import (
    DEFAULT_EVIDENCE_POLICY,
    EVIDENCE_CONTEXTS,
    FOLLOW_UP_STATES,
    INDEPENDENCE_LEVELS,
    KINDS,
    compute_delayed,
    confidence_qualified,
    evidence_policy,
    get_subject_milestone_progress,
    is_prepared_eligible,
    list_subject_evidence,
    record_assessment_evidence,
    record_quality,
    recompute_entry_metrics,
    validate_record_fields,
)


def _setup_db(tmp_path: Path) -> Path:
    db_path = tmp_path / "workbench.db"
    init_db(db_path)
    return db_path


def _seed_subject(
    db_path: Path,
    subject_id: str = "db",
    *,
    milestones: list[dict] | None = None,
    subtopics: list[dict] | None = None,
) -> None:
    now = utc_now_iso()
    if milestones is None:
        milestones = [
            {
                "id": "foundations",
                "label": "Foundations",
                "default_level": 2.0,
                "tier_thresholds": {"core": 2.0},
                "subtopic_thresholds": {},
            },
            {
                "id": "prepared",
                "label": "Prepared",
                "default_level": 3.0,
                "requires_prepared_evidence": 1,
                "tier_thresholds": {"core": 3.0},
                "subtopic_thresholds": {},
            },
        ]
    if subtopics is None:
        subtopics = [
            {"id": "db.s1", "title": "Indexes", "tier": "core"},
            {"id": "db.s2", "title": "Transactions", "tier": "core"},
        ]
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute(
                """
                INSERT INTO subjects (id, title, description, order_index, goal_json, cadence_json, milestones_json, created_at, updated_at)
                VALUES (?, ?, ?, 0, '{}', '{}', ?, ?, ?)
                """,
                (subject_id, subject_id.title(), "desc", dump_json(milestones), now, now),
            )
            con.execute(
                """
                INSERT INTO topics (id, subject_id, title, description, order_index, created_at, updated_at)
                VALUES (?, ?, ?, '', 0, ?, ?)
                """,
                (f"{subject_id}.t1", subject_id, "Topic 1", now, now),
            )
            for idx, st in enumerate(subtopics):
                con.execute(
                    """
                    INSERT INTO subtopics (id, subject_id, topic_id, title, description, order_index, tier, created_at, updated_at)
                    VALUES (?, ?, ?, ?, '', ?, ?, ?, ?)
                    """,
                    (
                        st["id"],
                        subject_id,
                        f"{subject_id}.t1",
                        st["title"],
                        idx,
                        st.get("tier", "core"),
                        now,
                        now,
                    ),
                )


def _seed_session(
    db_path: Path,
    session_id: str,
    *,
    subject_id: str = "db",
    mode: str = "interview",
    started_at: str = "2026-04-01T10:00:00Z",
) -> None:
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute(
                """
                INSERT INTO sessions (id, subject_id, mode, targets_json, status, started_at, created_at, updated_at)
                VALUES (?, ?, ?, '[]', 'active', ?, ?, ?)
                """,
                (session_id, subject_id, mode, started_at, started_at, started_at),
            )


def test_constants_and_fresh_db_default_policy(tmp_path: Path) -> None:
    assert EVIDENCE_CONTEXTS == (
        "diagnostic",
        "formative",
        "immediate_correction",
        "interview",
        "retention",
    )
    assert INDEPENDENCE_LEVELS == ("independent", "hinted", "assisted")
    assert FOLLOW_UP_STATES == ("handled", "partial", "missed", "not_assessed")
    assert KINDS == ("recall", "application", "retention")

    db_path = _setup_db(tmp_path)
    with closing(connect_db(db_path)) as con:
        cfg = evidence_policy(con)
    assert cfg["contexts"]["diagnostic"]["mastery_weight"] == 0.0
    assert cfg["contexts"]["diagnostic"]["counts_as_assessment"] is False
    assert cfg["contexts"]["interview"]["mastery_weight"] == 1.0
    assert cfg["retention"]["minimum_delay_hours"] == 24
    assert evidence_policy(None) == DEFAULT_EVIDENCE_POLICY


def test_diagnostic_is_strictly_non_scoring(tmp_path: Path) -> None:
    db_path = _setup_db(tmp_path)
    _seed_subject(db_path)
    _seed_session(db_path, "sess-1", mode="interview")

    with closing(connect_db(db_path)) as con:
        diag1 = record_assessment_evidence(
            con,
            subject_id="db",
            subtopic_id="db.s1",
            score=1.0,
            context="diagnostic",
            kind="recall",
            independence="independent",
            unseen_scenario=True,
            follow_up="not_assessed",
            answer_summary="Cold diagnostic before teaching",
            session_id="sess-1",
            timestamp="2026-04-01T10:05:00Z",
        )
        assert diag1["evidence"]["context"] == "diagnostic"
        assert diag1["evidence"]["prepared_eligible"] is False
        assert diag1["evidence"]["retention_credit"] is False
        assert diag1["progress"]["mastery"] == 0.0
        assert diag1["progress"]["confidence"] == 0.0
        assert diag1["progress"]["assessments"] == 0
        assert diag1["progress"]["next_review_at"] is None

        scored = record_assessment_evidence(
            con,
            subject_id="db",
            subtopic_id="db.s1",
            score=3.0,
            context="interview",
            kind="application",
            independence="independent",
            unseen_scenario=True,
            follow_up="handled",
            session_id="sess-1",
            timestamp="2026-04-01T10:20:00Z",
        )
        before = scored["progress"]
        assert before["mastery"] == 3.0
        assert before["assessments"] == 1
        assert before["confidence"] > 0.0

        diag2 = record_assessment_evidence(
            con,
            subject_id="db",
            subtopic_id="db.s1",
            score=0.0,
            context="diagnostic",
            kind="recall",
            independence="independent",
            unseen_scenario=True,
            follow_up="missed",
            session_id="sess-1",
            timestamp="2026-04-01T10:30:00Z",
        )
        after = diag2["progress"]
        assert after["mastery"] == before["mastery"]
        assert after["confidence"] == before["confidence"]
        assert after["assessments"] == before["assessments"]
        assert after["last_score"] == before["last_score"]
        assert after["last_assessed_at"] == before["last_assessed_at"]
        assert after["next_review_at"] == before["next_review_at"]
        assert after["lapses"] == before["lapses"]
        assert after["total_hints"] == before["total_hints"]

        rows = list_subject_evidence(con, "db", subtopic_id="db.s1")
        assert len(rows) == 3
        assert [r["position"] for r in rows] == [0, 1, 2]


def test_ewma_context_weights_and_same_session_decay() -> None:
    policy = {
        "evidence": {},
        "mastery": {"mode_alpha": {"learn": 0.35, "revise": 0.35, "interview": 0.35}},
    }
    records = [
        {
            "session_id": "s1",
            "session_mode": "learn",
            "context": "diagnostic",
            "kind": "recall",
            "score": 0,
            "hints": 0,
            "independence": "independent",
            "unseen_scenario": True,
            "follow_up": "not_assessed",
            "timestamp": "2026-04-01T09:50:00Z",
        },
        {
            "session_id": "s1",
            "session_mode": "learn",
            "context": "formative",
            "kind": "recall",
            "score": 4,
            "hints": 0,
            "independence": "independent",
            "unseen_scenario": False,
            "follow_up": "not_assessed",
            "timestamp": "2026-04-01T10:00:00Z",
        },
        {
            "session_id": "s1",
            "session_mode": "learn",
            "context": "formative",
            "kind": "recall",
            "score": 4,
            "hints": 0,
            "independence": "independent",
            "unseen_scenario": False,
            "follow_up": "not_assessed",
            "timestamp": "2026-04-01T10:05:00Z",
        },
        {
            "session_id": "s1",
            "session_mode": "learn",
            "context": "immediate_correction",
            "kind": "recall",
            "score": 4,
            "hints": 0,
            "independence": "independent",
            "unseen_scenario": False,
            "follow_up": "not_assessed",
            "timestamp": "2026-04-01T10:10:00Z",
        },
        {
            "session_id": "s2",
            "session_mode": "interview",
            "context": "interview",
            "kind": "application",
            "score": 4,
            "hints": 0,
            "independence": "independent",
            "unseen_scenario": True,
            "follow_up": "handled",
            "timestamp": "2026-04-02T10:00:00Z",
        },
    ]
    metrics = recompute_entry_metrics({}, records, policy)
    assert metrics is not None
    # Step 1 (formative 4): 4 * 0.5 = 2.0
    # Step 2 (same-session formative 4): 2.0 + (0.35 * 0.5 * 0.35) * (4 - 2) = 2.1225
    # Step 3 (same-session immediate_correction 4): 2.1225 + (0.35 * 0.25 * 0.35**2) * (4 - 2.1225)
    # Step 4 (interview 4): prev + (0.35 * 1.0) * (4 - prev)
    expected = 2.1225
    expected = expected + (0.35 * 0.25 * (0.35**2)) * (4.0 - expected)
    expected = expected + 0.35 * (4.0 - expected)
    assert metrics["mastery"] == round(expected, 4)
    assert metrics["assessments"] == 4
    assert metrics["prepared_evidence"] == 1
    assert metrics["evidence_summary"]["contexts"]["diagnostic"] == 1


def test_delayed_threshold_retention_credit_and_srs_schedule(tmp_path: Path) -> None:
    policy = {"evidence": {}}
    assert (
        compute_delayed(
            policy,
            teaching_timestamp="2026-04-01T10:00:00Z",
            assessment_timestamp="2026-04-02T09:00:00Z",
            teaching_source="prior_session",
            teaching_session_id="learn-1",
            session_id="rev-1",
        )
        is False
    )
    assert (
        compute_delayed(
            policy,
            teaching_timestamp="2026-04-01T10:00:00Z",
            assessment_timestamp="2026-04-02T10:00:00Z",
            teaching_source="prior_session",
            teaching_session_id="learn-1",
            session_id="rev-1",
        )
        is True
    )
    assert (
        compute_delayed(
            policy,
            teaching_timestamp="2026-04-01T10:00:00Z",
            assessment_timestamp="2026-04-03T10:00:00Z",
            teaching_source="current_session",
            teaching_session_id="same-1",
            session_id="same-1",
        )
        is False
    )

    db_path = _setup_db(tmp_path)
    _seed_subject(db_path)
    _seed_session(db_path, "learn-1", mode="learn", started_at="2026-04-01T10:00:00Z")
    _seed_session(db_path, "ret-1", mode="revise", started_at="2026-04-02T09:00:00Z")
    _seed_session(db_path, "ret-2", mode="revise", started_at="2026-04-02T10:00:00Z")
    _seed_session(db_path, "ret-3", mode="revise", started_at="2026-04-10T10:00:00Z")

    with closing(connect_db(db_path)) as con:
        too_soon = record_assessment_evidence(
            con,
            subject_id="db",
            subtopic_id="db.s1",
            score=3.0,
            context="retention",
            kind="retention",
            independence="independent",
            unseen_scenario=True,
            follow_up="handled",
            session_id="ret-1",
            teaching_session_id="learn-1",
            teaching_timestamp="2026-04-01T10:00:00Z",
            timestamp="2026-04-02T09:00:00Z",
        )
        assert too_soon["evidence"]["delayed"] is False
        assert too_soon["evidence"]["retention_credit"] is False
        assert too_soon["progress"]["recall_streak"] == 0
        assert too_soon["progress"]["next_review_at"] is None
        # First assessment uses context initial_mastery_weight (1.0), matching legacy evidence.py
        assert too_soon["progress"]["mastery"] == 3.0

        # Subsequent unqualified retention uses unqualified_retention_mastery_weight (0.5)
        unqual_metrics = recompute_entry_metrics(
            {},
            [
                {
                    "session_id": "i1",
                    "session_mode": "interview",
                    "context": "interview",
                    "kind": "application",
                    "score": 2.0,
                    "hints": 0,
                    "independence": "independent",
                    "unseen_scenario": True,
                    "follow_up": "handled",
                    "timestamp": "2026-04-01T10:00:00Z",
                },
                {
                    "session_id": "ret-x",
                    "session_mode": "revise",
                    "context": "retention",
                    "kind": "retention",
                    "score": 4.0,
                    "hints": 0,
                    "independence": "independent",
                    "unseen_scenario": True,
                    "follow_up": "handled",
                    "delayed": False,
                    "retention_credit": False,
                    "timestamp": "2026-04-01T12:00:00Z",
                },
            ],
            policy,
        )
        assert unqual_metrics is not None
        # 2.0 + (0.35 * 0.5) * (4.0 - 2.0) = 2.35
        assert unqual_metrics["mastery"] == 2.35

        qual1 = record_assessment_evidence(
            con,
            subject_id="db",
            subtopic_id="db.s1",
            score=3.0,
            context="retention",
            kind="retention",
            independence="independent",
            unseen_scenario=True,
            follow_up="handled",
            session_id="ret-2",
            teaching_session_id="learn-1",
            teaching_timestamp="2026-04-01T10:00:00Z",
            timestamp="2026-04-02T10:00:00Z",
        )
        assert qual1["evidence"]["delayed"] is True
        assert qual1["evidence"]["retention_credit"] is True
        assert qual1["progress"]["recall_streak"] == 1
        # srs.review_interval(3.0, 1) == 7 days
        assert qual1["progress"]["next_review_at"] == "2026-04-09T10:00:00Z"

        qual2 = record_assessment_evidence(
            con,
            subject_id="db",
            subtopic_id="db.s1",
            score=3.0,
            context="retention",
            kind="retention",
            independence="independent",
            unseen_scenario=True,
            follow_up="handled",
            session_id="ret-3",
            teaching_session_id="learn-1",
            teaching_timestamp="2026-04-01T10:00:00Z",
            timestamp="2026-04-10T10:00:00Z",
        )
        assert qual2["progress"]["recall_streak"] == 2
        # srs.review_interval(3.0, 2) == round(7 * 1.8) == 13 days
        assert qual2["progress"]["next_review_at"] == "2026-04-23T10:00:00Z"


def test_prepared_eligible_and_confidence_growth_with_hint_penalty() -> None:
    policy = {"evidence": {}}
    base = {
        "context": "interview",
        "kind": "application",
        "score": 3,
        "independence": "independent",
        "hints": 0,
        "unseen_scenario": True,
        "follow_up": "handled",
    }
    assert is_prepared_eligible(base, policy) is True
    assert is_prepared_eligible({**base, "context": "formative"}, policy) is False
    assert is_prepared_eligible({**base, "kind": "recall"}, policy) is False
    assert is_prepared_eligible({**base, "score": 2}, policy) is False
    assert is_prepared_eligible({**base, "independence": "hinted"}, policy) is False
    assert is_prepared_eligible({**base, "hints": 1}, policy) is False
    assert is_prepared_eligible({**base, "unseen_scenario": False}, policy) is False
    assert is_prepared_eligible({**base, "follow_up": "partial"}, policy) is False

    assert record_quality({"score": 4, "hints": 0}, policy) == 1.0
    assert record_quality({"score": 4, "hints": 2}, policy) == pytest.approx(1.0 / 1.5)
    assert confidence_qualified(base, policy) is True
    assert confidence_qualified({**base, "context": "formative"}, policy) is False
    assert confidence_qualified({**base, "independence": "hinted"}, policy) is False
    assert confidence_qualified({**base, "hints": 1}, policy) is False

    one_day = recompute_entry_metrics(
        {},
        [{**base, "score": 4, "session_id": "s1", "timestamp": "2026-04-01T10:00:00Z"}],
        policy,
    )
    two_days = recompute_entry_metrics(
        {},
        [
            {**base, "score": 4, "session_id": "s1", "timestamp": "2026-04-01T10:00:00Z"},
            {**base, "score": 4, "session_id": "s2", "timestamp": "2026-04-02T10:00:00Z"},
        ],
        policy,
    )
    assert one_day is not None and two_days is not None
    assert one_day["confidence"] == round((1.0 - math.exp(-0.5)) ** 2, 4)
    assert two_days["confidence"] == round((1.0 - math.exp(-1.0)) ** 2, 4)
    assert two_days["confidence"] > one_day["confidence"]


def test_milestone_evaluation_for_tiered_and_hobby_subjects(tmp_path: Path) -> None:
    db_path = _setup_db(tmp_path)
    _seed_subject(
        db_path,
        subject_id="db",
        milestones=[
            {
                "id": "foundations",
                "label": "Foundations",
                "default_level": 2.0,
                "tier_thresholds": {"core": 2.0},
                "subtopic_thresholds": {"db.s1": 2.0, "db.s2": 2.0},
            },
            {
                "id": "prepared",
                "label": "Prepared",
                "default_level": 3.0,
                "requires_prepared_evidence": 1,
                "tier_thresholds": {"core": 3.0},
                "subtopic_thresholds": {"db.s1": 3.0, "db.s2": 3.0},
            },
        ],
        subtopics=[
            {"id": "db.s1", "title": "Indexes", "tier": "core"},
            {"id": "db.s2", "title": "Transactions", "tier": "core"},
        ],
    )
    _seed_subject(
        db_path,
        subject_id="cube",
        milestones=[
            {
                "id": "first-solve",
                "label": "First Unassisted Solve",
                "default_level": 2.0,
            }
        ],
        subtopics=[
            {"id": "cube.daisy", "title": "Daisy & Cross", "tier": "core"},
        ],
    )

    with closing(connect_db(db_path)) as con:
        record_assessment_evidence(
            con,
            subject_id="db",
            subtopic_id="db.s1",
            score=3.0,
            context="interview",
            kind="application",
            independence="independent",
            unseen_scenario=True,
            follow_up="handled",
        )
        m_db = {m["id"]: m for m in get_subject_milestone_progress(con, "db")}
        assert m_db["foundations"]["met"] == 1
        assert m_db["foundations"]["total"] == 2
        assert m_db["foundations"]["passed"] is False

        record_assessment_evidence(
            con,
            subject_id="db",
            subtopic_id="db.s2",
            score=3.0,
            context="interview",
            kind="application",
            independence="independent",
            unseen_scenario=True,
            follow_up="handled",
        )
        m_db = {m["id"]: m for m in get_subject_milestone_progress(con, "db")}
        assert m_db["foundations"]["passed"] is True
        assert m_db["prepared"]["passed"] is True
        assert m_db["prepared"]["met"] == 2

        rows = con.execute(
            "SELECT milestone, passed FROM milestones WHERE subject_id = 'db' ORDER BY position"
        ).fetchall()
        assert [(r["milestone"], int(r["passed"])) for r in rows] == [
            ("foundations", 1),
            ("prepared", 1),
        ]

        record_assessment_evidence(
            con,
            subject_id="cube",
            subtopic_id="cube.daisy",
            score=2.5,
            context="interview",
            kind="application",
            independence="independent",
            unseen_scenario=True,
            follow_up="handled",
        )
        m_cube = get_subject_milestone_progress(con, "cube")
        assert len(m_cube) == 1
        assert m_cube[0]["id"] == "first-solve"
        assert m_cube[0]["passed"] is True


def test_validation_rejects_bad_inputs_and_cross_subject(tmp_path: Path) -> None:
    db_path = _setup_db(tmp_path)
    _seed_subject(db_path, subject_id="db")
    _seed_subject(
        db_path,
        subject_id="os",
        subtopics=[{"id": "os.vm", "title": "Virtual Memory", "tier": "core"}],
    )

    with closing(connect_db(db_path)) as con:
        with pytest.raises(ValueError, match="not found in subject"):
            record_assessment_evidence(
                con,
                subject_id="db",
                subtopic_id="os.vm",
                score=3.0,
            )
        with pytest.raises(ValueError, match="hints > 0"):
            record_assessment_evidence(
                con,
                subject_id="db",
                subtopic_id="db.s1",
                score=3.0,
                hints=1,
                independence="independent",
            )
        with pytest.raises(ValueError, match="score"):
            record_assessment_evidence(
                con,
                subject_id="db",
                subtopic_id="db.s1",
                score=5.0,
            )
        with pytest.raises(ValueError, match="teaching_timestamp"):
            record_assessment_evidence(
                con,
                subject_id="db",
                subtopic_id="db.s1",
                score=3.0,
                teaching_timestamp="2026-04-05T10:00:00Z",
                timestamp="2026-04-01T10:00:00Z",
            )
        # Hinting a score-3 interview answer should succeed and simply set prepared_eligible=False
        hinted = record_assessment_evidence(
            con,
            subject_id="db",
            subtopic_id="db.s1",
            score=3.0,
            context="interview",
            kind="application",
            independence="hinted",
            hints=1,
            unseen_scenario=True,
            follow_up="handled",
        )
        assert hinted["evidence"]["prepared_eligible"] is False

    # validate_record_fields preserves strict prepared check by default
    errs = validate_record_fields(
        {
            "evidence_id": "ev-1",
            "context": "interview",
            "kind": "application",
            "score": 3,
            "hints": 0,
            "concept": "c1",
            "concepts": ["c1"],
            "teaching_session_id": "s1",
            "teaching_timestamp": "2026-04-01T10:00:00Z",
            "timestamp": "2026-04-01T10:05:00Z",
            "independence": "independent",
            "unseen_scenario": False,
            "follow_up": "handled",
            "answer_summary": "seen scenario",
        },
        {"evidence": {}},
    )
    assert any("Prepared evidence" in e for e in errs)


def test_sessionless_multiday_assessments_do_not_collapse(temp_db_paths: dict[str, Path]) -> None:
    db_path = temp_db_paths["workbench_db"]
    init_db(db_path)
    _seed_subject(db_path, "db")

    with closing(connect_db(db_path)) as con:
        r1 = record_assessment_evidence(
            con,
            subject_id="db",
            subtopic_id="db.s1",
            score=3.0,
            context="interview",
            kind="application",
            independence="independent",
            unseen_scenario=True,
            follow_up="handled",
            hints=0,
            session_id=None,
            timestamp="2026-04-01T10:00:00Z",
        )
        r2 = record_assessment_evidence(
            con,
            subject_id="db",
            subtopic_id="db.s1",
            score=4.0,
            context="interview",
            kind="application",
            independence="independent",
            unseen_scenario=True,
            follow_up="handled",
            hints=0,
            session_id=None,
            timestamp="2026-04-04T10:00:00Z",
        )
        assert r1["evidence"]["concept"] == "outcome:db.s1:mastery"
        assert r2["progress"]["independent_sessions"] == 2
        assert r2["progress"]["independent_days"] == 2
        assert r2["progress"]["confidence"] > r1["progress"]["confidence"]


def test_prior_research_session_does_not_grant_retention_credit(temp_db_paths: dict[str, Path]) -> None:
    db_path = temp_db_paths["workbench_db"]
    init_db(db_path)
    _seed_subject(db_path, "db")

    with closing(connect_db(db_path)) as con:
        with con:
            con.execute(
                """
                INSERT INTO sessions (id, subject_id, mode, targets_json, status, started_at, ended_at, created_at, updated_at)
                VALUES ('res-old', 'db', 'research', ?, 'closed', ?, ?, ?, ?)
                """,
                (
                    dump_json(["db.s1"]),
                    "2026-04-01T08:00:00Z",
                    "2026-04-01T09:00:00Z",
                    "2026-04-01T08:00:00Z",
                    "2026-04-01T09:00:00Z",
                ),
            )
            con.execute(
                """
                INSERT INTO sessions (id, subject_id, mode, targets_json, status, started_at, created_at, updated_at)
                VALUES ('rev-now', 'db', 'revise', ?, 'active', ?, ?, ?)
                """,
                (
                    dump_json(["db.s1"]),
                    "2026-04-05T10:00:00Z",
                    "2026-04-05T10:00:00Z",
                    "2026-04-05T10:00:00Z",
                ),
            )
        rec = record_assessment_evidence(
            con,
            subject_id="db",
            subtopic_id="db.s1",
            score=3.0,
            context="retention",
            kind="retention",
            independence="independent",
            hints=0,
            session_id="rev-now",
            timestamp="2026-04-05T10:05:00Z",
        )
        assert rec["evidence"]["teaching_session_id"] == "rev-now"
        assert rec["evidence"]["delayed"] is False
        assert rec["evidence"]["retention_credit"] is False
        assert rec["progress"]["confidence"] == 0.0

