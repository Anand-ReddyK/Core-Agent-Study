"""Real-graph tests for the Learning Record study tool, validation, prompts, and close policy (#91)."""

from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import HumanMessage, ToolMessage

from app.db import connect_db, utc_now_iso
from app.domain.knowledge_packs import commit_research_batch
from app.main import create_app
from study_support import FakeStudyModel, FakeSummaryModel, parse_sse as _parse_sse


POLICY_PHRASES = (
    "record_learning_record",
    "qualifying",
    "after evidence is observed",
    "routine coverage",
    "session close",
    "never auto-create",
    "Supersede rather than delete",
    "supersedes_id",
    "short title",
    "1-3 sentences",
    "supporting evidence",
)


SUMMARY_RESPONSE = json.dumps(
    {
        "covered": ["MVCC snapshot visibility"],
        "understood": ["readers do not block writers"],
        "struggled": ["write skew"],
        "summary_text": "Covered MVCC snapshot visibility and write skew.",
    }
)


def _seed_provider(client: TestClient) -> None:
    if client.get("/api/providers/openai").status_code == 404:
        resp = client.post(
            "/api/providers",
            json={
                "id": "openai",
                "name": "OpenAI",
                "kind": "openai",
                "api_key": "sk-test-learning-records",
                "default_model": "gpt-4o-mini",
                "is_enabled": True,
            },
        )
        assert resp.status_code == 201, resp.text


def _seed_subject(
    client: TestClient,
    subject_id: str = "db",
    *,
    subtopic_ids: tuple[str, ...] | None = None,
) -> None:
    resp = client.post(
        "/api/subjects",
        json={
            "id": subject_id,
            "title": subject_id.title(),
            "description": "Database internals study track",
            "goal": {
                "purpose": "Backend engineering interviews",
                "urgency": "high",
                "target_depth": "deep",
                "coaching_profile": "direct",
            },
            "milestones": [
                {
                    "id": "interview-ready",
                    "label": "Interview Ready",
                    "description": "Explain anomalies independently",
                    "default_level": 3,
                }
            ],
        },
    )
    assert resp.status_code == 201, resp.text
    topic_id = f"{subject_id}.tx"
    assert (
        client.post(
            "/api/curriculum/topics",
            json={"id": topic_id, "subject_id": subject_id, "title": "Transactions"},
        ).status_code
        == 201
    )
    subtopics = subtopic_ids or (f"{subject_id}.mvcc", f"{subject_id}.wal")
    for idx, subtopic_id in enumerate(subtopics):
        title = subtopic_id.rsplit(".", 1)[-1].upper()
        created = client.post(
            "/api/curriculum/subtopics",
            json={
                "id": subtopic_id,
                "subject_id": subject_id,
                "topic_id": topic_id,
                "title": title,
                "description": f"Mastering {title}",
                "outcomes": {f"o{idx + 1}": f"Explain and apply {title} cleanly."},
            },
        )
        assert created.status_code == 201, created.text


def _seed_active_pack(
    db_path: Path,
    *,
    subject_id: str = "db",
    subtopic_id: str = "db.mvcc",
) -> None:
    now_iso = utc_now_iso()
    source_id = f"src-{subject_id}-{subtopic_id.rsplit('.', 1)[-1]}"
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute(
                """
                INSERT OR IGNORE INTO sources (
                    id, authority_type, evidence_quality, status, title, url, created_at, updated_at
                ) VALUES (?, 'primary_documentation', 'primary', 'active', 'PostgreSQL MVCC Docs',
                          'https://www.postgresql.org/docs/current/mvcc.html', ?, ?)
                """,
                (source_id, now_iso, now_iso),
            )
            con.execute(
                "INSERT OR IGNORE INTO source_subjects (source_id, subject_id, position) VALUES (?, ?, 0)",
                (source_id, subject_id),
            )
            commit_research_batch(
                con,
                subject_id,
                packs=[
                    {
                        "pack_id": f"{subject_id}.{subtopic_id}.pack",
                        "subtopic_id": subtopic_id,
                        "title": subtopic_id.rsplit(".", 1)[-1].upper(),
                        "version_scope": "PostgreSQL 16",
                        "valid_until": None,
                        "outcomes": {"o1": "Explain and apply MVCC cleanly."},
                        "sources": [source_id],
                        "claims": [
                            {
                                "claim_id": "c1",
                                "statement": "MVCC keeps row versions with transaction IDs so readers do not block writers.",
                                "claim_type": "mechanism",
                                "source_ids": [source_id],
                                "locators": [{"source_id": source_id, "section": "13.1"}],
                            }
                        ],
                        "misconceptions": [
                            {
                                "misconception": "Snapshot isolation prevents all anomalies.",
                                "correction": "Snapshot isolation still permits write skew.",
                                "source_ids": [source_id],
                            }
                        ],
                    }
                ],
                author="test",
            )


def _create_session(
    client: TestClient,
    *,
    subject_id: str = "db",
    mode: str = "learn",
    targets: list[str] | None = None,
) -> str:
    resp = client.post(
        "/api/sessions",
        json={
            "subject_id": subject_id,
            "mode": mode,
            "targets": targets if targets is not None else [f"{subject_id}.mvcc"],
            "provider_id": "openai",
            "model_id": "gpt-4o-mini",
        },
    )
    assert resp.status_code == 201, resp.text
    return str(resp.json()["id"])


def _seed_evidence(
    client: TestClient,
    *,
    subject_id: str = "db",
    subtopic_id: str = "db.mvcc",
    session_id: str | None = None,
) -> str:
    payload: dict[str, Any] = {
        "subtopic_id": subtopic_id,
        "score": 3.0,
        "context": "formative",
        "kind": "application",
        "independence": "independent",
        "unseen_scenario": True,
        "follow_up": "handled",
        "hints": 0,
        "answer_summary": "Explained the snapshot visibility invariant independently.",
    }
    if session_id is not None:
        payload["session_id"] = session_id
    resp = client.post(f"/api/subjects/{subject_id}/evidence", json=payload)
    assert resp.status_code == 201, resp.text
    return str(resp.json()["evidence"]["evidence_id"])


def _tool_outputs(events: list[tuple[str, dict[str, Any]]], name: str) -> list[dict[str, Any]]:
    return [
        json.loads(data["output"])
        for event, data in events
        if event == "tool:end" and data.get("name") == name
    ]


def _run_stream(client: TestClient, session_id: str, message: str) -> list[tuple[str, dict[str, Any]]]:
    resp = client.post(
        "/api/chat/stream",
        json={"session_id": session_id, "message": message},
    )
    assert resp.status_code == 200, resp.text
    return _parse_sse(resp.text)


@pytest.mark.parametrize("mode", ["learn", "revise", "interview"])
def test_prompt_and_tool_description_show_learning_record_policy(
    mode: str,
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    fake = FakeStudyModel(reply_text="Grounded reply.")
    app.state.model_factory = lambda provider, model_id, session_id=None: fake
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject(client)
        _seed_active_pack(temp_db_paths["workbench_db"])
        session_id = _create_session(client, mode=mode)
        _run_stream(client, session_id, "Teach me MVCC")
        assert fake.recorded_messages
        prompt = str(fake.recorded_messages[0][0].content)
        for phrase in POLICY_PHRASES:
            assert phrase in prompt, f"missing {phrase!r} in {mode} system prompt"
        tool = next(t for t in fake.bound_tools if t.name == "record_learning_record")
        description = str(tool.description)
        for phrase in POLICY_PHRASES:
            assert phrase in description, f"missing {phrase!r} in tool description"


@pytest.mark.parametrize("mode", ["learn", "revise", "interview"])
def test_scripted_model_creates_learning_record_through_real_graph(
    mode: str,
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject(client)
        _seed_active_pack(temp_db_paths["workbench_db"])
        session_id = _create_session(client, mode=mode)
        evidence_id = _seed_evidence(
            client, subject_id="db", subtopic_id="db.mvcc", session_id=session_id
        )
        before_evidence = client.get("/api/subjects/db/evidence").json()
        before_progress = client.get("/api/subjects/db/curriculum").json()["topics"][0][
            "subtopics"
        ][0]

        fake = FakeStudyModel(
            scripted_tool_calls=[
                {
                    "id": "call-lr-create",
                    "name": "record_learning_record",
                    "args": {
                        "title": "MVCC snapshot invariant",
                        "what_learned": (
                            "The learner traced row versions and explained why readers see a "
                            "consistent snapshot without blocking writers."
                        ),
                        "teaching_implication": (
                            "Skip re-teaching version visibility basics and move on to write skew."
                        ),
                        "record_type": "understanding",
                        "source": "agent",
                        "evidence_ids": [evidence_id],
                        "session_ids": [session_id],
                        "subtopic_ids": ["db.mvcc", "db.wal"],
                        "outcome_ids": ["o1", "o2"],
                        "data": {"confidence": "high"},
                    },
                }
            ]
        )
        app.state.model_factory = lambda provider, model_id, session_id=None: fake
        events = _run_stream(client, session_id, "Because readers use my snapshot, write skew still matters.")

        outputs = _tool_outputs(events, "record_learning_record")
        assert len(outputs) == 1
        ack = outputs[0]
        assert set(ack) == {
            "status",
            "action",
            "record_id",
            "display_id",
            "record_number",
            "supersedes_id",
        }
        assert ack["status"] == "recorded"
        assert ack["action"] == "created"
        assert ack["record_id"].startswith("lr-")
        assert ack["display_id"] == "0001-mvcc-snapshot-invariant"
        assert ack["record_number"] == 1
        assert ack["supersedes_id"] is None

        records = client.get("/api/subjects/db/learning-records").json()
        assert len(records) == 1
        record = records[0]
        assert record["id"] == ack["record_id"]
        assert record["record_number"] == 1
        assert record["display_id"] == "0001-mvcc-snapshot-invariant"
        assert record["title"] == "MVCC snapshot invariant"
        assert record["what_learned"].startswith("The learner traced row versions")
        assert record["teaching_implication"].startswith("Skip re-teaching")
        assert record["evidence_ids"] == [evidence_id]
        assert record["session_ids"] == [session_id]
        assert record["subtopic_ids"] == ["db.mvcc", "db.wal"]
        assert record["outcome_ids"] == ["o1", "o2"]
        assert record["record_type"] == "understanding"
        assert record["source"] == "agent"
        assert record["status"] == "active"
        assert record["author"] == "agent"
        assert record["provenance"] == {"mode": mode, "session_id": session_id}
        assert record["data"] == {"confidence": "high"}

        # Learning Records never mutate raw evidence or derived progress.
        assert client.get("/api/subjects/db/evidence").json() == before_evidence
        after_progress = client.get("/api/subjects/db/curriculum").json()["topics"][0][
            "subtopics"
        ][0]
        assert after_progress["mastery"] == before_progress["mastery"]
        assert after_progress["confidence"] == before_progress["confidence"]
        assert after_progress["assessments"] == before_progress["assessments"]


@pytest.mark.parametrize("mode", ["learn", "revise", "interview"])
def test_tool_requires_supporting_evidence_and_allows_current_session_for_learner_claims(
    mode: str,
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject(client)
        _seed_active_pack(temp_db_paths["workbench_db"])
        session_id = _create_session(client, mode=mode)
        evidence_id = _seed_evidence(
            client, subject_id="db", subtopic_id="db.mvcc", session_id=session_id
        )
        fake = FakeStudyModel(
            scripted_tool_calls=[
                {
                    "id": "call-lr-no-support",
                    "name": "record_learning_record",
                    "args": {
                        "title": "Unsupported insight",
                        "what_learned": "No supporting evidence or session was linked.",
                        "teaching_implication": "Must be rejected.",
                        "subtopic_ids": ["db.mvcc"],
                        "outcome_ids": ["o1"],
                    },
                }
            ]
        )
        app.state.model_factory = lambda provider, model_id, session_id=None: fake
        events = _run_stream(client, session_id, "Record an unsupported insight.")
        failures = _tool_outputs(events, "record_learning_record")
        assert len(failures) == 1
        assert failures[0]["status"] == "error"
        assert failures[0]["code"] == "SUPPORTING_EVIDENCE_REQUIRED"
        assert failures[0]["field"] == "evidence_ids"
        assert client.get("/api/subjects/db/learning-records").json() == []

        # Evidence alone is a valid support link.
        fake.scripted_tool_calls = [
            {
                "id": "call-lr-evidence-only",
                "name": "record_learning_record",
                "args": {
                    "title": "Evidence-backed insight",
                    "what_learned": "The learner explained the invariant on an unseen scenario.",
                    "teaching_implication": "Move on to the next anomaly.",
                    "evidence_ids": [evidence_id],
                },
            }
        ]
        evidence_events = _run_stream(client, session_id, "Record the evidenced insight.")
        evidence_ack = _tool_outputs(evidence_events, "record_learning_record")[0]
        assert evidence_ack["status"] == "recorded"
        assert evidence_ack["record_number"] == 1

        # A learner claim may link the validated current session as its support.
        fake.scripted_tool_calls = [
            {
                "id": "call-lr-learner-claim",
                "name": "record_learning_record",
                "args": {
                    "title": "Disclosed MVCC prior knowledge",
                    "what_learned": "The learner reported prior knowledge of snapshot isolation.",
                    "teaching_implication": "Skip snapshot visibility basics.",
                    "record_type": "prior_knowledge",
                    "source": "learner_requested",
                },
            }
        ]
        claim_events = _run_stream(client, session_id, "I already know snapshot isolation.")
        claim_ack = _tool_outputs(claim_events, "record_learning_record")[0]
        assert claim_ack["status"] == "recorded"
        claim_record = next(
            record
            for record in client.get("/api/subjects/db/learning-records").json()
            if record["id"] == claim_ack["record_id"]
        )
        assert claim_record["session_ids"] == [session_id]
        assert claim_record["evidence_ids"] == []
        assert claim_record["record_type"] == "prior_knowledge"


@pytest.mark.parametrize("mode", ["learn", "revise", "interview"])
def test_tool_enforces_concise_learning_record_bounds(
    mode: str,
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject(client)
        _seed_active_pack(temp_db_paths["workbench_db"])
        session_id = _create_session(client, mode=mode)
        evidence_id = _seed_evidence(
            client, subject_id="db", subtopic_id="db.mvcc", session_id=session_id
        )
        common: dict[str, Any] = {
            "record_type": "understanding",
            "evidence_ids": [evidence_id],
            "session_ids": [session_id],
        }
        fake = FakeStudyModel(
            scripted_tool_calls=[
                {
                    "id": "call-lr-long-title",
                    "name": "record_learning_record",
                    "args": {
                        **common,
                        "title": "x" * 121,
                        "what_learned": "Concise learning text.",
                        "teaching_implication": "Concise teaching implication.",
                    },
                },
                {
                    "id": "call-lr-long-learned",
                    "name": "record_learning_record",
                    "args": {
                        **common,
                        "title": "Long learned text",
                        "what_learned": "x" * 601,
                        "teaching_implication": "Concise teaching implication.",
                    },
                },
                {
                    "id": "call-lr-long-implication",
                    "name": "record_learning_record",
                    "args": {
                        **common,
                        "title": "Long implication text",
                        "what_learned": "Concise learning text.",
                        "teaching_implication": "x" * 601,
                    },
                },
            ]
        )
        app.state.model_factory = lambda provider, model_id, session_id=None: fake
        events = _run_stream(client, session_id, "Try overlong Learning Records.")
        failures = _tool_outputs(events, "record_learning_record")
        assert len(failures) == 3
        assert {(f["code"], f["field"]) for f in failures} == {
            ("VALIDATION_ERROR", "title"),
            ("VALIDATION_ERROR", "what_learned"),
            ("VALIDATION_ERROR", "teaching_implication"),
        }
        assert client.get("/api/subjects/db/learning-records").json() == []


@pytest.mark.parametrize("mode", ["learn", "revise", "interview"])
def test_scripted_model_supersedes_learning_record_through_real_graph(
    mode: str,
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject(client)
        _seed_active_pack(temp_db_paths["workbench_db"])
        session_id = _create_session(client, mode=mode)
        evidence_id = _seed_evidence(
            client, subject_id="db", subtopic_id="db.mvcc", session_id=session_id
        )
        fake = FakeStudyModel(
            scripted_tool_calls=[
                {
                    "id": "call-lr-original",
                    "name": "record_learning_record",
                    "args": {
                        "title": "MVCC snapshot invariant",
                        "what_learned": "Readers see a consistent row-version snapshot.",
                        "teaching_implication": "Move past visibility onto write skew.",
                        "evidence_ids": [evidence_id],
                        "session_ids": [session_id],
                        "subtopic_ids": ["db.mvcc"],
                        "outcome_ids": ["o1"],
                    },
                }
            ]
        )
        app.state.model_factory = lambda provider, model_id, session_id=None: fake
        first_events = _run_stream(client, session_id, "Explain snapshot visibility.")
        original = _tool_outputs(first_events, "record_learning_record")[0]
        original_id = original["record_id"]

        fake.scripted_tool_calls = [
            {
                "id": "call-lr-supersede",
                "name": "record_learning_record",
                "args": {
                    "title": "Corrected MVCC snapshot invariant",
                    "what_learned": (
                        "Clarified that snapshot isolation prevents dirty reads but still allows write skew."
                    ),
                    "teaching_implication": (
                        "Emphasize predicate conflicts and serializable isolation next."
                    ),
                    "record_type": "understanding",
                    "source": "learner_requested",
                    "evidence_ids": [evidence_id],
                    "session_ids": [session_id],
                    "subtopic_ids": ["db.mvcc"],
                    "outcome_ids": ["o1"],
                    "supersedes_id": original_id,
                },
            }
        ]
        second_events = _run_stream(client, session_id, "I need to correct that snapshot claim.")
        replacement = _tool_outputs(second_events, "record_learning_record")[0]
        assert replacement["status"] == "recorded"
        assert replacement["action"] == "superseded"
        assert replacement["record_id"] != original_id
        assert replacement["display_id"] == "0002-corrected-mvcc-snapshot-invariant"
        assert replacement["record_number"] == 2
        assert replacement["supersedes_id"] == original_id

        records = client.get("/api/subjects/db/learning-records").json()
        assert [r["record_number"] for r in records] == [1, 2]
        old = client.get(f"/api/subjects/db/learning-records/{original_id}").json()
        assert old["status"] == "superseded"
        assert old["superseded_by_id"] == replacement["record_id"]
        assert old["title"] == "MVCC snapshot invariant"
        assert old["what_learned"] == "Readers see a consistent row-version snapshot."
        assert old["teaching_implication"] == "Move past visibility onto write skew."
        assert old["record_type"] == "understanding"
        assert old["source"] == "agent"
        assert old["provenance"] == {"mode": mode, "session_id": session_id}

        new = client.get(
            f"/api/subjects/db/learning-records/{replacement['record_id']}"
        ).json()
        assert new["status"] == "active"
        assert new["supersedes_id"] == original_id
        assert new["superseded_by_id"] is None
        assert new["record_type"] == "understanding"
        assert new["source"] == "learner_requested"
        assert new["author"] == "agent"
        assert [entry["id"] for entry in new["chain"]] == [
            original_id,
            replacement["record_id"],
        ]

        # An already-superseded record cannot be superseded again; state stays unchanged.
        fake.scripted_tool_calls = [
            {
                "id": "call-lr-resupersede",
                "name": "record_learning_record",
                "args": {
                    "title": "Illegal second supersession",
                    "what_learned": "Attempted duplicate supersession.",
                    "teaching_implication": "Should be rejected.",
                    "supersedes_id": original_id,
                    "session_ids": [session_id],
                },
            }
        ]
        third_events = _run_stream(client, session_id, "Try correcting the old record again.")
        rejected = _tool_outputs(third_events, "record_learning_record")
        assert len(rejected) == 1
        assert rejected[0]["status"] == "error"
        assert rejected[0]["code"] == "ALREADY_SUPERSEDED"
        assert rejected[0]["field"] == "supersedes_id"
        assert [r["record_number"] for r in client.get("/api/subjects/db/learning-records").json()] == [1, 2]
        assert client.get(f"/api/subjects/db/learning-records/{original_id}").json()[
            "superseded_by_id"
        ] == replacement["record_id"]
        assert client.get(
            f"/api/subjects/db/learning-records/{replacement['record_id']}"
        ).json()["status"] == "active"


def test_scripted_model_rejects_invalid_learning_record_references_with_unchanged_state(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject(client)
        _seed_subject(client, "other", subtopic_ids=("other.t.s1",))
        _seed_active_pack(temp_db_paths["workbench_db"])
        session_id = _create_session(client, mode="learn")
        other_session_id = _create_session(
            client,
            subject_id="other",
            mode="revise",
            targets=["other.t.s1"],
        )
        evidence_id = _seed_evidence(
            client, subject_id="db", subtopic_id="db.mvcc", session_id=session_id
        )
        other_evidence_id = _seed_evidence(
            client,
            subject_id="other",
            subtopic_id="other.t.s1",
            session_id=other_session_id,
        )
        fake = FakeStudyModel(
            scripted_tool_calls=[
                {
                    "id": "call-lr-baseline",
                    "name": "record_learning_record",
                    "args": {
                        "title": "Baseline insight",
                        "what_learned": "Baseline demonstrated understanding.",
                        "teaching_implication": "Build on baseline insight.",
                        "evidence_ids": [evidence_id],
                        "session_ids": [session_id],
                        "subtopic_ids": ["db.mvcc"],
                        "outcome_ids": ["o1"],
                    },
                }
            ]
        )
        app.state.model_factory = lambda provider, model_id, session_id=None: fake
        baseline_events = _run_stream(client, session_id, "Baseline explanation.")
        baseline = _tool_outputs(baseline_events, "record_learning_record")[0]
        baseline_id = baseline["record_id"]
        baseline_record = next(
            record
            for record in client.get("/api/subjects/db/learning-records").json()
            if record["id"] == baseline_id
        )

        base_args: dict[str, Any] = {
            "title": "Invalid insight",
            "what_learned": "Should never persist.",
            "teaching_implication": "Should never change teaching.",
            "session_ids": [session_id],
        }
        fake.scripted_tool_calls = [
            {
                "id": "call-invalid-evidence-missing",
                "name": "record_learning_record",
                "args": {**base_args, "evidence_ids": ["ev-missing"]},
            },
            {
                "id": "call-invalid-evidence-other-subject",
                "name": "record_learning_record",
                "args": {**base_args, "evidence_ids": [other_evidence_id]},
            },
            {
                "id": "call-invalid-session-other-subject",
                "name": "record_learning_record",
                "args": {**base_args, "session_ids": [other_session_id]},
            },
            {
                "id": "call-invalid-subtopic",
                "name": "record_learning_record",
                "args": {**base_args, "subtopic_ids": ["other.t.s1"]},
            },
            {
                "id": "call-invalid-outcome",
                "name": "record_learning_record",
                "args": {**base_args, "outcome_ids": ["missing-outcome"]},
            },
            {
                "id": "call-invalid-evidence-subtopic-mismatch",
                "name": "record_learning_record",
                "args": {
                    **base_args,
                    "evidence_ids": [evidence_id],
                    "subtopic_ids": ["db.wal"],
                },
            },
            {
                "id": "call-invalid-supersedes-missing",
                "name": "record_learning_record",
                "args": {**base_args, "supersedes_id": "lr-missing"},
            },
            {
                "id": "call-invalid-record-type",
                "name": "record_learning_record",
                "args": {**base_args, "record_type": "coverage"},
            },
            {
                "id": "call-invalid-title",
                "name": "record_learning_record",
                "args": {**base_args, "title": "   "},
            },
        ]
        all_calls = list(fake.scripted_tool_calls)
        failures: list[dict[str, Any]] = []
        for batch_start in range(0, len(all_calls), 3):
            fake.scripted_tool_calls = all_calls[batch_start : batch_start + 3]
            failure_events = _run_stream(
                client, session_id, f"Attempt invalid Learning Records {batch_start}."
            )
            failures.extend(_tool_outputs(failure_events, "record_learning_record"))
        assert len(failures) == 9
        for failure in failures:
            assert failure["status"] == "error"
            assert failure["error"]
        assert {(f["code"], f["field"]) for f in failures} == {
            ("INVALID_EVIDENCE", "evidence_ids"),
            ("OUT_OF_SCOPE", "evidence_ids"),
            ("OUT_OF_SCOPE", "session_ids"),
            ("OUT_OF_SCOPE", "subtopic_ids"),
            ("INVALID_OUTCOME", "outcome_ids"),
            ("LEARNING_RECORD_NOT_FOUND", "supersedes_id"),
            ("INVALID_RECORD_TYPE", "record_type"),
            ("TITLE_REQUIRED", "title"),
        }

        listed = client.get("/api/subjects/db/learning-records").json()
        assert [record["id"] for record in listed] == [baseline_id]
        assert listed[0] == baseline_record
        assert client.get("/api/subjects/other/learning-records").json() == []

        # Failed validations did not consume a record number.
        fake.scripted_tool_calls = [
            {
                "id": "call-lr-next",
                "name": "record_learning_record",
                "args": {
                    "title": "Next valid insight",
                    "what_learned": "Now a valid demonstrated understanding exists.",
                    "teaching_implication": "Continue from this valid insight.",
                    "evidence_ids": [evidence_id],
                    "session_ids": [session_id],
                    "subtopic_ids": ["db.mvcc"],
                    "outcome_ids": ["o1"],
                },
            }
        ]
        next_events = _run_stream(client, session_id, "Record the valid follow-up.")
        next_ack = _tool_outputs(next_events, "record_learning_record")[0]
        assert next_ack["status"] == "recorded"
        assert next_ack["record_number"] == 2
        assert [r["record_number"] for r in client.get("/api/subjects/db/learning-records").json()] == [1, 2]


def test_session_close_and_summary_never_auto_create_learning_records(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    summary_model = FakeSummaryModel(default_response=SUMMARY_RESPONSE)
    study_model = FakeStudyModel(reply_text="Great coverage recap.")
    app.state.model_factory = (
        lambda provider, model_id, session_id=None: summary_model
        if session_id and session_id.endswith(":summary")
        else study_model
    )
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject(client)
        _seed_active_pack(temp_db_paths["workbench_db"])

        # Routine coverage session: no record tool call and no auto record at close.
        first_session = _create_session(client, mode="learn")
        _run_stream(
            client,
            first_session,
            "We covered snapshot visibility and I mostly followed the explanation.",
        )
        assert client.get("/api/subjects/db/learning-records").json() == []
        closed = client.post(f"/api/sessions/{first_session}/close")
        assert closed.status_code == 200, closed.text
        assert closed.json()["status"] == "closed"
        assert closed.json()["session_summary"] is not None
        assert closed.json()["session_summary"]["covered"] == ["MVCC snapshot visibility"]
        assert client.get("/api/subjects/db/learning-records").json() == []
        assert summary_model.recorded_messages
        summary_prompt = str(summary_model.recorded_messages[0][0].content)
        assert "never auto-create Learning Records" in summary_prompt

        # A session where the agent explicitly recorded one record keeps exactly that one at close.
        second_session = _create_session(client, mode="learn")
        evidence_id = _seed_evidence(
            client, subject_id="db", subtopic_id="db.mvcc", session_id=second_session
        )
        study_model.scripted_tool_calls = [
            {
                "id": "call-lr-before-close",
                "name": "record_learning_record",
                "args": {
                    "title": "Write skew insight",
                    "what_learned": "Learner explained write skew under snapshot isolation.",
                    "teaching_implication": "Move on to serializable isolation.",
                    "evidence_ids": [evidence_id],
                    "session_ids": [second_session],
                    "subtopic_ids": ["db.mvcc"],
                    "outcome_ids": ["o1"],
                },
            }
        ]
        _run_stream(client, second_session, "Snapshot isolation still allows write skew.")
        before_close = client.get("/api/subjects/db/learning-records").json()
        assert len(before_close) == 1
        second_close = client.post(f"/api/sessions/{second_session}/close")
        assert second_close.status_code == 200, second_close.text
        assert second_close.json()["session_summary"] is not None
        after_close = client.get("/api/subjects/db/learning-records").json()
        assert after_close == before_close
        assert summary_model.recorded_messages[1][0].content
        assert "never auto-create Learning Records" in str(
            summary_model.recorded_messages[1][0].content
        )


@pytest.mark.asyncio
async def test_tool_rejects_missing_subject_through_real_graph(
    temp_db_paths: dict[str, Path],
) -> None:
    from app.db import init_db
    from app.runtime.revise_graph import build_revise_graph

    db_path = temp_db_paths["workbench_db"]
    init_db(db_path)
    fake = FakeStudyModel(
        scripted_tool_calls=[
            {
                "id": "call-lr-missing-subject",
                "name": "record_learning_record",
                "args": {
                    "title": "Orphan insight",
                    "what_learned": "Subject does not exist.",
                    "teaching_implication": "Must reject.",
                },
            }
        ]
    )
    graph = build_revise_graph(
        None,
        db_path=db_path,
        model_resolver=lambda provider, model_id, session_id=None: fake,
    )
    result = await graph.ainvoke(
        {
            "messages": [HumanMessage(content="Record an insight for a missing Subject.")],
            "provider_id": "openai",
            "model_id": "gpt-4o-mini",
            "session_id": "",
            "subject_id": "missing-subject",
            "target_subtopic_ids": [],
        }
    )
    tool_messages = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    assert len(tool_messages) == 1
    payload = json.loads(str(tool_messages[0].content))
    assert payload == {
        "status": "error",
        "error": "Subject 'missing-subject' not found",
        "code": "SUBJECT_NOT_FOUND",
        "field": "subject_id",
    }
    with closing(connect_db(db_path)) as con:
        assert con.execute("SELECT COUNT(*) FROM learning_records").fetchone()[0] == 0


def _seed_misconception(
    db_path: Path,
    *,
    misconception_id: str,
    subject_id: str = "db",
    subtopic_id: str = "db.mvcc",
    text: str = "Snapshot isolation prevents all anomalies.",
    status: str = "open",
    remediation: str = "Re-teach write skew with a concrete anomaly example.",
    resolution: str | None = None,
    resolved_at: str | None = None,
) -> None:
    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute(
                """
                INSERT INTO misconceptions (
                    id, subject_id, subtopic_id, session_id, text, status, remediation,
                    resolved_at, resolution, created_at, updated_at
                ) VALUES (?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    misconception_id,
                    subject_id,
                    subtopic_id,
                    text,
                    status,
                    remediation,
                    resolved_at,
                    resolution,
                    now_iso,
                    now_iso,
                ),
            )


@pytest.mark.parametrize("mode", ["learn", "revise", "interview"])
def test_scripted_model_resolves_corrected_misconception_with_linked_learning_record_through_real_graph(
    mode: str,
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject(client)
        _seed_active_pack(temp_db_paths["workbench_db"])
        session_id = _create_session(client, mode=mode)
        evidence_id = _seed_evidence(
            client, subject_id="db", subtopic_id="db.mvcc", session_id=session_id
        )
        _seed_misconception(
            temp_db_paths["workbench_db"],
            misconception_id="misc-open",
            text="Snapshot isolation prevents all anomalies.",
        )
        _seed_misconception(
            temp_db_paths["workbench_db"],
            misconception_id="misc-legacy-resolved",
            text="Legacy corrected misconception.",
            status="resolved",
            resolution="Legacy resolution note.",
            resolved_at="2026-12-20T10:00:00Z",
        )

        fake = FakeStudyModel(
            scripted_tool_calls=[
                {
                    "id": "call-misc-correct",
                    "name": "record_learning_record",
                    "args": {
                        "title": "Snapshot isolation permits write skew",
                        "what_learned": (
                            "The learner corrected that snapshot isolation prevents every anomaly; "
                            "it still allows write skew between disjoint reads and writes."
                        ),
                        "teaching_implication": (
                            "Move on to serializable isolation and predicate conflicts instead of "
                            "re-teaching snapshot visibility."
                        ),
                        "record_type": "misconception_correction",
                        "source": "agent",
                        "misconception_id": "misc-open",
                        "resolution": (
                            "Snapshot isolation still permits write skew; verify with a two-bank-account "
                            "anomaly and use serializable isolation when needed."
                        ),
                        "evidence_ids": [evidence_id],
                        "session_ids": [session_id],
                        "subtopic_ids": ["db.mvcc"],
                        "outcome_ids": ["o1"],
                        "data": {"confidence": "high"},
                    },
                }
            ]
        )
        app.state.model_factory = lambda provider, model_id, session_id=None: fake
        events = _run_stream(client, session_id, "Correct my misconception about snapshot isolation.")

        outputs = _tool_outputs(events, "record_learning_record")
        assert len(outputs) == 1
        ack = outputs[0]
        assert ack["status"] == "recorded"
        assert ack["action"] == "created"
        assert ack["misconception_id"] == "misc-open"
        assert ack["misconception_status"] == "resolved"

        records = client.get("/api/subjects/db/learning-records").json()
        assert len(records) == 1
        record = records[0]
        assert record["id"] == ack["record_id"]
        assert record["record_type"] == "misconception_correction"
        assert record["evidence_ids"] == [evidence_id]
        assert record["session_ids"] == [session_id]
        assert record["subtopic_ids"] == ["db.mvcc"]
        assert record["outcome_ids"] == ["o1"]
        detail = client.get(
            f"/api/subjects/db/learning-records/{ack['record_id']}"
        ).json()
        assert detail["data"] == {
            "confidence": "high",
            "misconception_id": "misc-open",
            "resolution": (
                "Snapshot isolation still permits write skew; verify with a two-bank-account "
                "anomaly and use serializable isolation when needed."
            ),
        }

        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            resolved = con.execute(
                "SELECT * FROM misconceptions WHERE id = 'misc-open'"
            ).fetchone()
            assert resolved is not None
            assert resolved["status"] == "resolved"
            assert resolved["resolution"].startswith("Snapshot isolation still permits write skew")
            assert resolved["resolved_at"] is not None
            assert resolved["learning_record_id"] == record["id"]
            assert resolved["text"] == "Snapshot isolation prevents all anomalies."
            assert resolved["remediation"] == "Re-teach write skew with a concrete anomaly example."

            legacy = con.execute(
                "SELECT * FROM misconceptions WHERE id = 'misc-legacy-resolved'"
            ).fetchone()
            assert legacy is not None
            assert legacy["status"] == "resolved"
            assert legacy["resolution"] == "Legacy resolution note."
            assert legacy["resolved_at"] == "2026-12-20T10:00:00Z"
            assert legacy["learning_record_id"] is None

        context = client.get("/api/subjects/db/subtopics/db.mvcc/context").json()
        assert "misc-open" not in [item["id"] for item in context["misconceptions"]]


def test_misconception_correction_rejects_invalid_writes_without_changing_state(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject(client)
        _seed_subject(client, "other", subtopic_ids=("other.t.s1",))
        _seed_active_pack(temp_db_paths["workbench_db"])
        session_id = _create_session(client, mode="learn")
        evidence_id = _seed_evidence(
            client, subject_id="db", subtopic_id="db.mvcc", session_id=session_id
        )
        _seed_misconception(
            temp_db_paths["workbench_db"],
            misconception_id="misc-open",
            text="Snapshot isolation prevents all anomalies.",
        )
        _seed_misconception(
            temp_db_paths["workbench_db"],
            misconception_id="misc-legacy-resolved",
            text="Legacy resolved misconception.",
            status="resolved",
            resolution="Already corrected.",
            resolved_at="2026-12-20T10:00:00Z",
        )
        _seed_misconception(
            temp_db_paths["workbench_db"],
            misconception_id="misc-other",
            subject_id="other",
            subtopic_id="other.t.s1",
            text="Other subject misconception.",
        )

        base: dict[str, Any] = {
            "title": "Rejected correction",
            "what_learned": "Should never persist.",
            "teaching_implication": "Should never change future teaching.",
            "record_type": "misconception_correction",
            "resolution": "Resolved note that should roll back with any failure.",
            "session_ids": [session_id],
        }
        fake = FakeStudyModel(
            scripted_tool_calls=[
                {
                    "id": "call-misc-no-linkage",
                    "name": "record_learning_record",
                    "args": {
                        **base,
                        "misconception_id": None,
                        "resolution": None,
                    },
                },
                {
                    "id": "call-misc-missing-resolution",
                    "name": "record_learning_record",
                    "args": {
                        **base,
                        "misconception_id": "misc-open",
                        "resolution": "   ",
                    },
                },
                {
                    "id": "call-misc-wrong-type",
                    "name": "record_learning_record",
                    "args": {
                        **base,
                        "record_type": "understanding",
                        "misconception_id": "misc-open",
                    },
                },
                {
                    "id": "call-misc-resolution-without-id",
                    "name": "record_learning_record",
                    "args": {
                        **base,
                        "misconception_id": None,
                    },
                },
                {
                    "id": "call-misc-missing",
                    "name": "record_learning_record",
                    "args": {**base, "misconception_id": "misc-missing"},
                },
                {
                    "id": "call-misc-other-subject",
                    "name": "record_learning_record",
                    "args": {**base, "misconception_id": "misc-other"},
                },
                {
                    "id": "call-misc-subtopic-mismatch",
                    "name": "record_learning_record",
                    "args": {
                        **base,
                        "misconception_id": "misc-open",
                        "subtopic_ids": ["db.wal"],
                    },
                },
                {
                    "id": "call-misc-invalid-evidence",
                    "name": "record_learning_record",
                    "args": {
                        **base,
                        "misconception_id": "misc-open",
                        "evidence_ids": ["ev-missing"],
                    },
                },
                {
                    "id": "call-misc-legacy",
                    "name": "record_learning_record",
                    "args": {
                        **base,
                        "misconception_id": "misc-legacy-resolved",
                    },
                },
            ]
        )
        app.state.model_factory = lambda provider, model_id, session_id=None: fake
        all_calls = list(fake.scripted_tool_calls)
        failures: list[dict[str, Any]] = []
        for batch_start in range(0, len(all_calls), 3):
            fake.scripted_tool_calls = all_calls[batch_start : batch_start + 3]
            events = _run_stream(
                client, session_id, f"Attempt invalid misconception corrections {batch_start}."
            )
            failures.extend(_tool_outputs(events, "record_learning_record"))
        assert len(failures) == 9
        for failure in failures:
            assert failure["status"] == "error"
            assert failure["error"]
        assert {(f["code"], f["field"]) for f in failures} == {
            ("VALIDATION_ERROR", "misconception_id"),
            ("RESOLUTION_REQUIRED", "resolution"),
            ("INVALID_RECORD_TYPE", "record_type"),
            ("VALIDATION_ERROR", "misconception_id"),
            ("MISCONCEPTION_NOT_FOUND", "misconception_id"),
            ("INVALID_EVIDENCE", "evidence_ids"),
            ("MISCONCEPTION_SUBTOPIC_MISMATCH", "misconception_id"),
            ("MISCONCEPTION_ALREADY_RESOLVED", "misconception_id"),
        }
        assert client.get("/api/subjects/db/learning-records").json() == []
        assert client.get("/api/subjects/other/learning-records").json() == []

        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            open_row = con.execute(
                "SELECT * FROM misconceptions WHERE id = 'misc-open'"
            ).fetchone()
            assert open_row["status"] == "open"
            assert open_row["resolution"] is None
            assert open_row["resolved_at"] is None
            assert open_row["learning_record_id"] is None
            legacy = con.execute(
                "SELECT * FROM misconceptions WHERE id = 'misc-legacy-resolved'"
            ).fetchone()
            assert legacy["resolution"] == "Already corrected."
            assert legacy["learning_record_id"] is None

        # Failed writes did not consume a record number.
        fake.scripted_tool_calls = [
            {
                "id": "call-misc-valid-next",
                "name": "record_learning_record",
                "args": {
                    **base,
                    "title": "Snapshot isolation permits write skew",
                    "what_learned": "The learner corrected the snapshot isolation misconception.",
                    "teaching_implication": "Teach predicate conflicts and serializable isolation next.",
                    "misconception_id": "misc-open",
                    "evidence_ids": [evidence_id],
                    "session_ids": [session_id],
                    "subtopic_ids": ["db.mvcc"],
                    "outcome_ids": ["o1"],
                },
            }
        ]
        next_events = _run_stream(client, session_id, "Record the valid correction.")
        next_ack = _tool_outputs(next_events, "record_learning_record")[0]
        assert next_ack["status"] == "recorded"
        assert next_ack["record_number"] == 1
        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            linked = con.execute(
                "SELECT learning_record_id FROM misconceptions WHERE id = 'misc-open'"
            ).fetchone()
            assert linked["learning_record_id"] == next_ack["record_id"]


def test_misconception_correction_rolls_back_record_and_resolution_together(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject(client)
        _seed_active_pack(temp_db_paths["workbench_db"])
        session_id = _create_session(client, mode="learn")
        evidence_id = _seed_evidence(
            client, subject_id="db", subtopic_id="db.mvcc", session_id=session_id
        )
        _seed_misconception(
            temp_db_paths["workbench_db"],
            misconception_id="misc-open",
            text="Snapshot isolation prevents all anomalies.",
        )
        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            with con:
                con.execute(
                    """
                    CREATE TRIGGER fail_misconception_update
                    BEFORE UPDATE ON misconceptions
                    BEGIN
                        SELECT RAISE(ABORT, 'misconception update exploded');
                    END
                    """
                )

        args: dict[str, Any] = {
            "title": "Snapshot isolation permits write skew",
            "what_learned": "The learner corrected the snapshot isolation misconception.",
            "teaching_implication": "Teach predicate conflicts and serializable isolation next.",
            "record_type": "misconception_correction",
            "source": "agent",
            "misconception_id": "misc-open",
            "resolution": "Snapshot isolation still permits write skew.",
            "evidence_ids": [evidence_id],
            "session_ids": [session_id],
            "subtopic_ids": ["db.mvcc"],
            "outcome_ids": ["o1"],
        }
        fake = FakeStudyModel(
            scripted_tool_calls=[
                {
                    "id": "call-misc-trigger-fail",
                    "name": "record_learning_record",
                    "args": args,
                }
            ]
        )
        app.state.model_factory = lambda provider, model_id, session_id=None: fake
        events = _run_stream(client, session_id, "Try resolving with a broken misconception table.")
        failures = _tool_outputs(events, "record_learning_record")
        assert len(failures) == 1
        assert failures[0]["status"] == "error"
        assert failures[0]["code"] == "DATABASE_WRITE_FAILED"
        assert failures[0]["field"] == "misconception_id"
        assert client.get("/api/subjects/db/learning-records").json() == []
        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            row = con.execute(
                "SELECT * FROM misconceptions WHERE id = 'misc-open'"
            ).fetchone()
            assert row["status"] == "open"
            assert row["resolution"] is None
            assert row["learning_record_id"] is None
            with con:
                con.execute("DROP TRIGGER fail_misconception_update")

        # After the fault clears, the same correction succeeds as record #1.
        retry_events = _run_stream(client, session_id, "Retry the correction now.")
        retry_ack = _tool_outputs(retry_events, "record_learning_record")[0]
        assert retry_ack["status"] == "recorded"
        assert retry_ack["record_number"] == 1
        records = client.get("/api/subjects/db/learning-records").json()
        assert [record["id"] for record in records] == [retry_ack["record_id"]]


def test_database_failure_while_inserting_record_does_not_blame_misconception_field(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject(client)
        _seed_active_pack(temp_db_paths["workbench_db"])
        session_id = _create_session(client, mode="learn")
        evidence_id = _seed_evidence(
            client, subject_id="db", subtopic_id="db.mvcc", session_id=session_id
        )
        _seed_misconception(
            temp_db_paths["workbench_db"],
            misconception_id="misc-open",
            text="Snapshot isolation prevents all anomalies.",
        )
        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            with con:
                con.execute(
                    """
                    CREATE TRIGGER fail_learning_record_insert
                    BEFORE INSERT ON learning_records
                    BEGIN
                        SELECT RAISE(ABORT, 'learning record insert exploded');
                    END
                    """
                )
        fake = FakeStudyModel(
            scripted_tool_calls=[
                {
                    "id": "call-misc-record-insert-fail",
                    "name": "record_learning_record",
                    "args": {
                        "title": "Snapshot isolation permits write skew",
                        "what_learned": "The learner corrected the snapshot isolation misconception.",
                        "teaching_implication": "Teach predicate conflicts next.",
                        "record_type": "misconception_correction",
                        "misconception_id": "misc-open",
                        "resolution": "Snapshot isolation still permits write skew.",
                        "evidence_ids": [evidence_id],
                        "session_ids": [session_id],
                        "subtopic_ids": ["db.mvcc"],
                    },
                }
            ]
        )
        app.state.model_factory = lambda provider, model_id, session_id=None: fake
        events = _run_stream(client, session_id, "Try resolving with a broken record insert.")
        failures = _tool_outputs(events, "record_learning_record")
        assert len(failures) == 1
        assert failures[0]["status"] == "error"
        assert failures[0]["code"] == "DATABASE_WRITE_FAILED"
        assert failures[0]["field"] is None
        assert client.get("/api/subjects/db/learning-records").json() == []
        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            row = con.execute(
                "SELECT * FROM misconceptions WHERE id = 'misc-open'"
            ).fetchone()
            assert row["status"] == "open"
            assert row["resolution"] is None
            assert row["learning_record_id"] is None
            with con:
                con.execute("DROP TRIGGER fail_learning_record_insert")


@pytest.mark.parametrize("mode", ["learn", "revise", "interview"])
def test_tool_cannot_bypass_confirmed_mission_flow_and_policy_guides_links(
    mode: str,
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject(client)
        _seed_active_pack(temp_db_paths["workbench_db"])
        session_id = _create_session(client, mode=mode)
        fake = FakeStudyModel(
            scripted_tool_calls=[
                {
                    "id": "call-mission-tool-bypass",
                    "name": "record_learning_record",
                    "args": {
                        "title": "Unconfirmed mission shift",
                        "what_learned": "Should never bypass the confirmed Mission flow.",
                        "teaching_implication": "Should never persist.",
                        "record_type": "mission_change",
                        "source": "mission_change",
                        "data": {"mission": {"why": "Bypass confirmed Mission"}},
                    },
                },
                {
                    "id": "call-mission-source-bypass",
                    "name": "record_learning_record",
                    "args": {
                        "title": "Mission source bypass",
                        "what_learned": "Should never bypass the confirmed Mission flow.",
                        "teaching_implication": "Should never persist.",
                        "record_type": "understanding",
                        "source": "mission_change",
                    },
                },
            ]
        )
        app.state.model_factory = lambda provider, model_id, session_id=None: fake
        events = _run_stream(client, session_id, "Try writing Mission records through the study tool.")
        failures = _tool_outputs(events, "record_learning_record")
        assert len(failures) == 2
        assert {(f["code"], f["field"]) for f in failures} == {
            ("MISSION_CHANGE_REQUIRES_CONFIRMATION", "record_type"),
            ("MISSION_CHANGE_REQUIRES_CONFIRMATION", "source"),
        }
        assert client.get("/api/subjects/db/learning-records").json() == []
        assert client.get("/api/subjects/db/mission").json()["mission"]["why"] == (
            "Backend engineering interviews"
        )

        prompt = str(fake.recorded_messages[0][0].content)
        tool = next(t for t in fake.bound_tools if t.name == "record_learning_record")
        description = str(tool.description)
        for text in (prompt, description):
            assert "misconception_id" in text
            assert "resolution" in text
            assert "mission_change" in text
            assert "confirmed Subject Mission" in text


def test_notes_and_session_summaries_stay_separate_regression_after_mission_and_misconception_records(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    summary_model = FakeSummaryModel(default_response=SUMMARY_RESPONSE)
    study_model = FakeStudyModel(reply_text="Snapshot visibility recap.")
    app.state.model_factory = (
        lambda provider, model_id, session_id=None: summary_model
        if session_id and session_id.endswith(":summary")
        else study_model
    )
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject(client)
        note = client.put(
            "/api/subjects/db/notes/db.mvcc",
            json={"title": "MVCC Notes", "content_markdown": "# MVCC\nSnapshot visibility notes."},
        )
        assert note.status_code == 200, note.text
        note_id = note.json()["id"]

        session_id = _create_session(client, mode="revise", targets=["db.mvcc"])
        _run_stream(client, session_id, "Review snapshot visibility and write skew.")
        assert client.get("/api/subjects/db/learning-records").json() == []
        closed = client.post(f"/api/sessions/{session_id}/close")
        assert closed.status_code == 200, closed.text
        summary = closed.json()["session_summary"]
        assert summary is not None
        assert summary["summary_text"] == "Covered MVCC snapshot visibility and write skew."
        assert client.get("/api/subjects/db/learning-records").json() == []

        # Notes remain editable mutable working notes, never converted to records.
        updated_note = client.put(
            "/api/subjects/db/notes/db.mvcc",
            json={"title": "MVCC Notes", "content_markdown": "# MVCC\nEditable working notes."},
        )
        assert updated_note.status_code == 200, updated_note.text
        assert updated_note.json()["id"] == note_id
        assert updated_note.json()["content_markdown"] == "# MVCC\nEditable working notes."
        assert client.get("/api/subjects/db/learning-records").json() == []

        # A confirmed Mission change adds one record without touching notes or summaries.
        confirmed = client.patch(
            "/api/subjects/db/mission",
            json={
                "why": "Design reliable transactional storage",
                "success_looks_like": ["Explain MVCC isolation"],
                "confirm": True,
            },
        )
        assert confirmed.status_code == 200, confirmed.text
        records = client.get("/api/subjects/db/learning-records").json()
        assert [record["record_type"] for record in records] == ["mission_change"]

        notes_after = client.get("/api/subjects/db/notes").json()
        assert len(notes_after) == 1
        assert notes_after[0]["id"] == note_id
        assert notes_after[0]["content_markdown"] == "# MVCC\nEditable working notes."
        summary_after = client.get(f"/api/sessions/{session_id}/summary")
        assert summary_after.status_code == 200, summary_after.text
        assert summary_after.json()["id"] == summary["id"]
        assert summary_after.json()["summary_text"] == summary["summary_text"]
        subject_summaries = client.get("/api/subjects/db/session-summaries").json()
        assert [item["id"] for item in subject_summaries] == [summary["id"]]
