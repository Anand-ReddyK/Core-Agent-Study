"""HTTP/SSE tests for bounded Learn runs, budgets and completion checks (#120)."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from typing import Any
import uuid

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, BaseMessage
from pydantic import Field

from app.db import connect_db, load_json, set_utc_clock
from app.main import create_app
from app.runtime.run_budget import get_active_run_budget
from spec5_support import seed_active_pack, seed_legacy_assessment_session, seed_provider, seed_subject_curriculum
from study_support import FakeStudyModel, parse_sse as _parse_sse


def _create_session(client: TestClient) -> str:
    session_id = f"sess-budget-{uuid.uuid4().hex[:12]}"
    resp = client.post(
        "/api/sessions",
        json={
            "id": session_id,
            "subject_id": "db",
            "mode": "learn",
            "targets": ["db.mvcc"],
            "provider_id": "openai",
            "model_id": "gpt-4o-mini",
        },
    )
    assert resp.status_code == 201, resp.text
    return str(resp.json()["id"])


def _session_data(db_path: Path, session_id: str) -> dict[str, Any]:
    with closing(connect_db(db_path)) as con:
        row = con.execute(
            "SELECT data_json FROM sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
    assert row is not None
    data = load_json(row["data_json"], {})
    return data if isinstance(data, dict) else {}


def _mutate_envelope(db_path: Path, session_id: str, mutator) -> None:
    data = _session_data(db_path, session_id)
    envelope = data["run_envelope"]
    mutator(envelope)
    data["run_envelope"] = envelope
    with closing(connect_db(db_path)) as con:
        con.execute(
            "UPDATE sessions SET data_json = ? WHERE id = ?",
            (json.dumps(data, ensure_ascii=False), session_id),
        )
        con.commit()


def _done(events: list[tuple[str, dict[str, Any]]]) -> dict[str, Any]:
    return next(data for name, data in events if name == "done")


def _assessment_interrupt_tool_call() -> dict[str, Any]:
    return {
        "id": "call-assess-budget",
        "name": "record_assessment",
        "args": {
            "subtopic_id": "db.mvcc",
            "score": 2,
            "context": "formative",
            "kind": "application",
            "independence": "independent",
            "unseen_scenario": True,
            "follow_up": "handled",
            "hints": 0,
            "answer_summary": "Explained snapshot visibility.",
            "rationale": "Confirm before recording.",
        },
    }


class _RepeatedToolModel(FakeStudyModel):
    """Always emits the same study write so the Learn loop must bound it."""

    def _build_reply(self, messages: list[BaseMessage]) -> AIMessage:
        self.recorded_messages.append(list(messages))
        call_number = len(self.recorded_messages)
        return AIMessage(
            content="Saving again.",
            tool_calls=[
                {
                    "id": f"call-repeat-{call_number}",
                    "name": "upsert_note",
                    "args": {
                        "subtopic_id": "db.mvcc",
                        "title": "Repeated Note",
                        "content_markdown": "Same content every time.",
                    },
                }
            ],
        )


class _RepeatedResourceConsultModel(FakeStudyModel):
    """Uses nested Resource Agent lookups that share the parent model budget."""

    def _build_reply(self, messages: list[BaseMessage]) -> AIMessage:
        self.recorded_messages.append(list(messages))
        call_number = len(self.recorded_messages)
        tool_calls = []
        for index in range(2):
            tool_calls.append(
                {
                    "id": f"call-resource-loop-{call_number}-{index}",
                    "name": "consult_resource_agent",
                    "args": {
                        "intent": f"MVCC row versions transaction IDs {call_number}-{index}",
                        "question": f"MVCC row versions transaction IDs {call_number}-{index}",
                        "teaching_context": "MVCC snapshot visibility",
                        "material_types": ["claims"],
                        "depth": "standard",
                        "response_budget": 3000,
                    },
                }
            )
        return AIMessage(
            content="Looking up local material.",
            tool_calls=tool_calls,
        )


class _VaryingResourceModel(FakeStudyModel):
    """Returns a distinct grounded answer per nested Resource Agent call."""

    def _build_reply(self, messages: list[BaseMessage]) -> AIMessage:
        self.recorded_messages.append(list(messages))
        call_number = len(self.recorded_messages)
        return AIMessage(
            content=json.dumps(
                {
                    "answer": (
                        "MVCC snapshot visibility keeps readers on a consistent "
                        f"committed view (call {call_number})."
                    ),
                    "suggested_next_step": "Use the cited local material.",
                }
            )
        )


class _HugeTokenModel(FakeStudyModel):
    def _build_reply(self, messages: list[BaseMessage]) -> AIMessage:
        self.recorded_messages.append(list(messages))
        return AIMessage(
            content="Spent the token allowance.",
            usage_metadata={"input_tokens": 50_000, "output_tokens": 20_000, "total_tokens": 70_000},
        )


class _SequenceModel(FakeStudyModel):
    replies: list[AIMessage] = Field(default_factory=list)

    def _build_reply(self, messages: list[BaseMessage]) -> AIMessage:
        self.recorded_messages.append(list(messages))
        if self.replies:
            return self.replies.pop(0)
        return AIMessage(content="Done.")


@pytest.fixture
def advance_clock() -> Iterator[Callable[[float], None]]:
    now = datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)

    def advance(seconds: float) -> None:
        nonlocal now
        now += timedelta(seconds=seconds)

    set_utc_clock(lambda: now.isoformat())
    yield advance
    set_utc_clock(None)


class _TimedReplyModel(FakeStudyModel):
    before_reply: Callable[[], None]

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ):
        self.before_reply()
        async for chunk in super()._astream(
            messages,
            stop=stop,
            run_manager=run_manager,
            **kwargs,
        ):
            yield chunk


class _ManyAnchorModel(FakeStudyModel):
    def _build_reply(self, messages: list[BaseMessage]) -> AIMessage:
        self.recorded_messages.append(list(messages))
        call_number = len(self.recorded_messages)
        return AIMessage(
            content="Saving anchors.",
            tool_calls=[
                {
                    "id": f"call-many-{call_number}-{index}",
                    "name": "save_teaching_anchor",
                    "args": {
                        "subtopic_id": "db.mvcc",
                        "title": f"Ledger Anomaly {call_number}-{index}",
                    },
                }
                for index in range(5)
            ],
        )


def test_learn_repeated_tool_calls_stop_at_bounded_budget_without_false_success(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    model = _RepeatedToolModel()
    app.state.model_factory = lambda provider, model_id, session_id=None: model
    db_path = temp_db_paths["workbench_db"]

    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(db_path)
        session_id = _create_session(client)

        response = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Keep saving the note."},
        )
        assert response.status_code == 200, response.text
        events = _parse_sse(response.text)
        done = _done(events)
        envelope = done["run_envelope"]

        # Bounded independent caps: default Learn model=8 and tool=15 calls.
        assert 1 <= len(model.recorded_messages) <= 8
        tool_ends = [data for name, data in events if name == "tool:end"]
        assert len(tool_ends) <= 15
        assert envelope["status"] != "completed"
        assert envelope["status"] == "exhausted"
        assert envelope["status_detail"] == "repeated_failures"
        assert envelope["remaining_allowances"]["repeated_failures"] == 0
        assert envelope["last_verified_milestone"] is not None
        persisted = _session_data(db_path, session_id)["run_envelope"]
        assert persisted["status"] == envelope["status"]
        assert persisted["remaining_allowances"]["repeated_failures"] == 0
        final = next(data for name, data in events if name == "final")
        assert "Stopped this Learn run" in final["turn"]["content"]
        assert final["turn"]["metadata"]["run_envelope"]["status"] != "completed"


def test_learn_nested_resource_lookup_reserves_same_parent_model_budget(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    outer_model = _RepeatedResourceConsultModel()
    resource_model = _VaryingResourceModel()

    def model_factory(provider: Any, model_id: str, session_id: str | None = None):
        if session_id and str(session_id).endswith(":resource"):
            return resource_model
        return outer_model

    app.state.model_factory = model_factory
    db_path = temp_db_paths["workbench_db"]

    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(db_path)
        session_id = _create_session(client)

        response = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Keep consulting local material."},
        )
        assert response.status_code == 200, response.text
        events = _parse_sse(response.text)
        envelope = _done(events)["run_envelope"]

        # 3 outer + 5 nested model calls consume the default model_calls=8 budget;
        # the last nested lookup is blocked and must not return a false success.
        assert len(outer_model.recorded_messages) == 3
        assert len(resource_model.recorded_messages) == 5
        assert envelope["status"] == "exhausted"
        assert envelope["status_detail"] == "model_calls"
        assert envelope["remaining_allowances"]["model_calls"] == 0
        assert envelope["remaining_allowances"]["tool_calls"] == 9
        persisted = _session_data(db_path, session_id)["run_envelope"]
        assert persisted["remaining_allowances"]["model_calls"] == 0
        tool_ends = [
            data
            for name, data in events
            if name == "tool:end" and data.get("name") == "consult_resource_agent"
        ]
        budget_denials = [
            json.loads(data["output"])
            for data in tool_ends
            if isinstance(data.get("output"), str)
            and "BUDGET_EXHAUSTED" in data["output"]
        ]
        assert budget_denials, tool_ends
        assert budget_denials[0]["code"] == "BUDGET_EXHAUSTED"
        assert budget_denials[0]["field"] == "model_calls"


def test_learn_token_and_unknown_cost_caps_are_independent_and_explicit(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    huge_tokens = _HugeTokenModel()
    current_model: dict[str, Any] = {"model": huge_tokens}
    app.state.model_factory = lambda provider, model_id, session_id=None: current_model["model"]
    db_path = temp_db_paths["workbench_db"]

    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(db_path)
        session_id = seed_legacy_assessment_session(db_path, _create_session(client))

        token_response = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Use too many tokens."},
        )
        assert token_response.status_code == 200, token_response.text
        token_events = _parse_sse(token_response.text)
        token_envelope = _done(token_events)["run_envelope"]
        assert token_envelope["status"] == "exhausted"
        assert token_envelope["status_detail"] == "tokens"
        assert token_envelope["remaining_allowances"]["tokens"] == 0
        assert token_envelope["usage_accounting"]["reported_token_calls"] == 1
        assert token_envelope["usage_accounting"]["unknown_cost_calls"] == 1
        assert token_envelope["remaining_allowances"]["estimated_cost_usd"] < 2.0
        assert len(huge_tokens.recorded_messages) == 1

        # Unknown provider cost is not treated as zero under a tiny spending cap.
        interrupt_model = FakeStudyModel(
            scripted_tool_calls=[_assessment_interrupt_tool_call()],
            reply_text="Done.",
        )
        current_model["model"] = interrupt_model
        waiting_response = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Check my understanding."},
        )
        assert waiting_response.status_code == 200, waiting_response.text
        waiting_events = _parse_sse(waiting_response.text)
        assert any(name == "interrupt" for name, _ in waiting_events)

        def cap_cost(envelope: dict[str, Any]) -> None:
            envelope["remaining_allowances"]["estimated_cost_usd"] = 0.000001
            envelope["allowance_limits"]["estimated_cost_usd"] = 0.000001

        _mutate_envelope(db_path, session_id, cap_cost)
        current_model["model"] = FakeStudyModel(reply_text="This reply costs too much.")
        resumed = client.post(
            "/api/chat/resume",
            json={
                "session_id": session_id,
                "value": {"action": "confirm", "score": 3},
            },
        )
        assert resumed.status_code == 200, resumed.text
        resumed_events = _parse_sse(resumed.text)
        cost_envelope = _done(resumed_events)["run_envelope"]
        assert cost_envelope["status"] == "exhausted"
        assert cost_envelope["status_detail"] == "estimated_cost_usd"
        assert cost_envelope["remaining_allowances"]["estimated_cost_usd"] == 0
        assert cost_envelope["remaining_allowances"]["tokens"] > 0
        assert cost_envelope["usage_accounting"]["estimated_cost_calls"] >= 1
        assert cost_envelope["usage_accounting"]["unknown_cost_calls"] >= 1
        assert cost_envelope["last_verified_milestone"] is not None


def test_learn_active_time_excludes_learner_wait_and_enforces_deadline(
    temp_db_paths: dict[str, Path],
    advance_clock: Callable[[float], None],
) -> None:
    app = create_app()
    first_model = _TimedReplyModel(
        scripted_tool_calls=[_assessment_interrupt_tool_call()],
        reply_text="Done.",
        before_reply=lambda: advance_clock(1),
    )
    current_model: dict[str, Any] = {"model": first_model}
    app.state.model_factory = lambda provider, model_id, session_id=None: current_model["model"]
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
        assert any(name == "interrupt" for name, _ in first_events)
        waiting_envelope = _done(first_events)["run_envelope"]
        assert waiting_envelope["status"] == "waiting"
        assert waiting_envelope["active_since"] is None
        assert waiting_envelope["active_elapsed_seconds"] == 1
        assert waiting_envelope["remaining_allowances"]["deadline_seconds"] == 179

        advance_clock(181)  # The learner waits longer than the entire deadline.
        current_model["model"] = _TimedReplyModel(
            reply_text="Done.", before_reply=lambda: advance_clock(2)
        )
        resumed = client.post(
            "/api/chat/resume",
            json={
                "session_id": session_id,
                "value": {"action": "confirm", "score": 3},
            },
        )
        assert resumed.status_code == 200, resumed.text
        completed_envelope = _done(_parse_sse(resumed.text))["run_envelope"]
        assert completed_envelope["run_id"] == waiting_envelope["run_id"]
        assert completed_envelope["status"] == "completed"
        assert completed_envelope["active_since"] is None
        assert completed_envelope["active_elapsed_seconds"] == 3
        assert completed_envelope["remaining_allowances"]["deadline_seconds"] == 177

        # A resumed model response can consume the entire active deadline.
        current_model["model"] = FakeStudyModel(
            scripted_tool_calls=[_assessment_interrupt_tool_call()],
            reply_text="Done.",
        )
        second_session_id = seed_legacy_assessment_session(db_path, _create_session(client))
        second_first = client.post(
            "/api/chat/stream",
            json={"session_id": second_session_id, "message": "Check understanding."},
        )
        assert second_first.status_code == 200, second_first.text
        assert any(name == "interrupt" for name, _ in _parse_sse(second_first.text))

        current_model["model"] = _TimedReplyModel(
            reply_text="Too late.", before_reply=lambda: advance_clock(181)
        )
        timed_out = client.post(
            "/api/chat/resume",
            json={
                "session_id": second_session_id,
                "value": {"action": "confirm", "score": 3},
            },
        )
        assert timed_out.status_code == 200, timed_out.text
        timeout_events = _parse_sse(timed_out.text)
        timeout_envelope = _done(timeout_events)["run_envelope"]
        assert timeout_envelope["status"] == "exhausted"
        assert timeout_envelope["status_detail"] == "deadline_seconds"
        assert timeout_envelope["active_elapsed_seconds"] == 181
        assert timeout_envelope["remaining_allowances"]["deadline_seconds"] == 0
        assert timeout_envelope["last_verified_milestone"] is not None
        timeout_final = next(data for name, data in timeout_events if name == "final")
        assert "Stopped this Learn run" in timeout_final["turn"]["content"]


def test_learn_repairs_bounded_and_premature_completion_is_rejected(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    models: dict[str, Any] = {}
    app.state.model_factory = lambda provider, model_id, session_id=None: models["model"]
    db_path = temp_db_paths["workbench_db"]

    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(db_path)

        # A malformed write followed by a targeted correction can complete.
        repair_session = _create_session(client)
        models["model"] = _SequenceModel(
            replies=[
                AIMessage(
                    content="Saving note.",
                    tool_calls=[
                        {
                            "id": "call-bad-note",
                            "name": "upsert_note",
                            "args": {"subtopic_id": "db.mvcc"},
                        }
                    ],
                ),
                AIMessage(
                    content="Fixing arguments.",
                    tool_calls=[
                        {
                            "id": "call-fixed-note",
                            "name": "upsert_note",
                            "args": {
                                "subtopic_id": "db.mvcc",
                                "title": "Fixed Note",
                                "content_markdown": "Valid content after repair.",
                            },
                        }
                    ],
                ),
                AIMessage(content="Saved the note after correcting the arguments."),
            ]
        )
        repaired = client.post(
            "/api/chat/stream",
            json={"session_id": repair_session, "message": "Save a note."},
        )
        assert repaired.status_code == 200, repaired.text
        repair_envelope = _done(_parse_sse(repaired.text))["run_envelope"]
        assert repair_envelope["status"] == "completed"
        assert repair_envelope["remaining_allowances"]["repairs"] == 1
        assert repair_envelope["last_verified_milestone"]["entity_type"] == "note"
        note = client.get("/api/subjects/db/notes/db.mvcc").json()
        assert note["title"] == "Fixed Note"

        # A final "done" response with an unresolved defect cannot complete.
        premature_session = _create_session(client)
        premature_model = _SequenceModel(
            replies=[
                AIMessage(
                    content="Saving note.",
                    tool_calls=[
                        {
                            "id": "call-bad-note-2",
                            "name": "upsert_note",
                            "args": {"subtopic_id": "db.mvcc"},
                        }
                    ],
                ),
                AIMessage(content="Everything is saved and complete!"),
                AIMessage(content="Everything is saved and complete!"),
                AIMessage(content="Everything is saved and complete!"),
            ]
        )
        models["model"] = premature_model
        before_notes = client.get("/api/subjects/db/notes/db.mvcc").json()
        premature = client.post(
            "/api/chat/stream",
            json={"session_id": premature_session, "message": "Save an invalid note."},
        )
        assert premature.status_code == 200, premature.text
        premature_events = _parse_sse(premature.text)
        premature_envelope = _done(premature_events)["run_envelope"]
        assert premature_envelope["status"] != "completed"
        assert premature_envelope["status"] == "exhausted"
        assert premature_envelope["status_detail"] in {"repairs", "repeated_failures"}
        assert premature_envelope["remaining_allowances"]["repairs"] == 0
        assert premature_envelope["last_verified_milestone"] is None
        assert premature_envelope["remaining_requirements"]
        assert 1 <= len(premature_model.recorded_messages) <= 8
        assert client.get("/api/subjects/db/notes/db.mvcc").json() == before_notes
        premature_final = next(
            data for name, data in premature_events if name == "final"
        )
        assert "Stopped this Learn run" in premature_final["turn"]["content"]
        assert "Remaining work" in premature_final["turn"]["content"]


def test_learn_preserves_verified_milestone_across_new_runs(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    current_model: dict[str, Any] = {
        "model": FakeStudyModel(
            scripted_tool_calls=[
                {
                    "id": "call-anchor-preserved",
                    "name": "save_teaching_anchor",
                    "args": {
                        "subtopic_id": "db.mvcc",
                        "title": "Ledger Editions",
                        "scenario": "Append a new edition while old readers keep theirs.",
                    },
                }
            ],
            reply_text="Saved the teaching anchor.",
        )
    }
    app.state.model_factory = lambda provider, model_id, session_id=None: current_model["model"]
    db_path = temp_db_paths["workbench_db"]

    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(db_path)
        session_id = _create_session(client)

        first = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Create a teaching anchor."},
        )
        assert first.status_code == 200, first.text
        first_envelope = _done(_parse_sse(first.text))["run_envelope"]
        milestone = first_envelope["last_verified_milestone"]
        assert first_envelope["status"] == "completed"
        assert milestone["entity_type"] == "teaching_anchor"
        first_run_id = first_envelope["run_id"]

        current_model["model"] = FakeStudyModel(
            reply_text="Now explain snapshot isolation."
        )
        second = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Explain snapshot isolation."},
        )
        assert second.status_code == 200, second.text
        second_events = _parse_sse(second.text)
        second_envelope = _done(second_events)["run_envelope"]
        assert second_envelope["status"] == "completed"
        assert second_envelope["run_id"] != first_run_id
        assert second_envelope["last_verified_milestone"] == milestone
        # New runs receive fresh independent allowances.
        assert second_envelope["remaining_allowances"]["model_calls"] == 7
        second_final = next(data for name, data in second_events if name == "final")
        assert second_final["turn"]["metadata"]["run_envelope"]["last_verified_milestone"] == milestone
        persisted = _session_data(db_path, session_id)["run_envelope"]
        assert persisted["last_verified_milestone"] == milestone


def test_learn_tool_call_cap_is_independent_and_denies_extra_dispatches(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    model = _ManyAnchorModel()
    app.state.model_factory = lambda provider, model_id, session_id=None: model
    db_path = temp_db_paths["workbench_db"]

    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(db_path)
        session_id = _create_session(client)

        response = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Save many anchors."},
        )
        assert response.status_code == 200, response.text
        events = _parse_sse(response.text)
        envelope = _done(events)["run_envelope"]
        assert envelope["status"] == "exhausted"
        assert envelope["status_detail"] == "tool_calls"
        assert envelope["remaining_allowances"]["tool_calls"] == 0
        assert len(model.recorded_messages) <= 8
        anchors = client.get(
            "/api/subjects/db/teaching-anchors?subtopic_id=db.mvcc"
        ).json()
        assert len(anchors) == 15
        tool_ends = [data for name, data in events if name == "tool:end"]
        budget_denials = [
            json.loads(data["output"])
            for data in tool_ends
            if data.get("status") == "error"
            and isinstance(data.get("output"), str)
            and "BUDGET_EXHAUSTED" in data["output"]
        ]
        assert budget_denials
        assert budget_denials[0]["code"] == "BUDGET_EXHAUSTED"
        assert budget_denials[0]["field"] == "tool_calls"
        assert "report_partial" in budget_denials[0]["allowed_actions"]


def test_learn_parallel_committed_write_is_preserved_when_sibling_hits_tool_limit(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    first_model = FakeStudyModel(
        scripted_tool_calls=[_assessment_interrupt_tool_call()],
        reply_text="Done.",
    )
    resume_model = _SequenceModel(
        replies=[
            AIMessage(
                content="Save one anchor and a sibling note.",
                tool_calls=[
                    {
                        "id": "call-parallel-anchor",
                        "name": "save_teaching_anchor",
                        "args": {
                            "subtopic_id": "db.mvcc",
                            "title": "Parallel Commit Anchor",
                            "scenario": "Two siblings run; one commits.",
                        },
                    },
                    {
                        "id": "call-parallel-note",
                        "name": "upsert_note",
                        "args": {
                            "subtopic_id": "db.mvcc",
                            "title": "Rejected sibling note",
                            "content_markdown": "This sibling is over the tool limit.",
                        },
                    },
                ],
            ),
            AIMessage(content="Done."),
        ]
    )
    holder: dict[str, Any] = {"model": first_model}
    app.state.model_factory = lambda provider, model_id, session_id=None: holder["model"]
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
        waiting = _done(_parse_sse(first.text))["run_envelope"]
        assert waiting["status"] == "waiting"
        assert any(
            key.startswith("call-assess")
            for key in waiting["progress"]["pending_tool_calls"]
        )

        def limit_tool_calls(envelope: dict[str, Any]) -> None:
            envelope["remaining_allowances"]["tool_calls"] = 1
            envelope["allowance_limits"]["tool_calls"] = 1

        _mutate_envelope(db_path, session_id, limit_tool_calls)
        holder["model"] = resume_model
        resumed = client.post(
            "/api/chat/resume",
            json={
                "session_id": session_id,
                "value": {"action": "confirm", "score": 3},
            },
        )
        assert resumed.status_code == 200, resumed.text
        events = _parse_sse(resumed.text)
        envelope = _done(events)["run_envelope"]

        anchors = client.get(
            "/api/subjects/db/teaching-anchors?subtopic_id=db.mvcc"
        ).json()
        assert len(anchors) == 1
        assert envelope["status"] == "exhausted"
        assert envelope["status_detail"] == "tool_calls"
        assert envelope["remaining_allowances"]["tool_calls"] == 0
        milestone = envelope["last_verified_milestone"]
        assert milestone is not None
        assert milestone["tool"] == "save_teaching_anchor"
        assert milestone["entity_type"] == "teaching_anchor"
        assert milestone["entity_id"] == anchors[0]["id"]

        anchor_ends = [
            data
            for name, data in events
            if name == "tool:end" and data.get("name") == "save_teaching_anchor"
        ]
        assert anchor_ends
        assert all(data.get("status") == "ok" for data in anchor_ends)
        assert any(
            json.loads(data["output"]).get("entity_id") == anchors[0]["id"]
            for data in anchor_ends
            if isinstance(data.get("output"), str)
        )


def test_learn_rejected_sibling_batch_stops_before_extra_validation_events_and_dispatch(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    invalid_calls = [
        {
            "id": f"call-invalid-sibling-{index}",
            "name": "upsert_note",
            "args": {"subtopic_id": "db.mvcc"},
        }
        for index in range(12)
    ]
    tool_calls = [
        *invalid_calls[:3],
        {
            "id": "call-rejected-valid-sibling",
            "name": "save_teaching_anchor",
            "args": {
                "subtopic_id": "db.mvcc",
                "title": "Must Not Dispatch After Stop",
            },
        },
        *invalid_calls[3:],
    ]
    model = _SequenceModel(replies=[AIMessage(content="Rejected batch.", tool_calls=tool_calls)])
    app.state.model_factory = lambda provider, model_id, session_id=None: model
    db_path = temp_db_paths["workbench_db"]

    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(db_path)
        session_id = _create_session(client)

        response = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Emit a rejected batch."},
        )
        assert response.status_code == 200, response.text
        events = _parse_sse(response.text)
        envelope = _done(events)["run_envelope"]

        assert envelope["status"] == "exhausted"
        assert envelope["status_detail"] == "repeated_failures"
        assert envelope["remaining_allowances"]["repeated_failures"] == 0
        anchors = client.get(
            "/api/subjects/db/teaching-anchors?subtopic_id=db.mvcc"
        ).json()
        assert anchors == []
        starts = [data for name, data in events if name == "tool:start"]
        ends = [data for name, data in events if name == "tool:end"]
        assert 1 <= len(starts) <= 3
        assert 1 <= len(ends) <= 3
        assert not any(
            data.get("call_id") == "call-rejected-valid-sibling"
            for name, data in events
            if name in {"tool:start", "tool:end"}
        )


def test_learn_zero_token_and_cost_caps_block_normal_model_dispatch(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    models: dict[str, FakeStudyModel] = {}
    zero_caps: dict[str, str] = {}

    def model_factory(provider: Any, model_id: str, session_id: str | None = None):
        key = str(session_id or "")
        model = models.get(key)
        if model is None:
            model = FakeStudyModel(reply_text="Fallback verification reply.")
        cap = zero_caps.get(key)
        if cap is not None:
            budget = get_active_run_budget()
            if budget is not None:
                budget.allowances[cap] = 0
                budget.limits[cap] = 0
        return model

    app.state.model_factory = model_factory
    db_path = temp_db_paths["workbench_db"]

    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(db_path)
        for field in ("tokens", "estimated_cost_usd"):
            session_id = _create_session(client)
            model = FakeStudyModel(reply_text="Must not be dispatched.")
            models[session_id] = model
            zero_caps[session_id] = field

            response = client.post(
                "/api/chat/stream",
                json={"session_id": session_id, "message": f"Zero {field} cap."},
            )
            assert response.status_code == 200, response.text
            envelope = _done(_parse_sse(response.text))["run_envelope"]
            assert envelope["status"] == "exhausted"
            assert envelope["status_detail"] == field
            assert envelope["remaining_allowances"][field] == 0
            assert envelope["usage_accounting"]["model_calls_started"] == 0
            assert model.recorded_messages == []


def test_learn_zero_token_and_cost_caps_block_resumed_model_dispatch(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    holder: dict[str, Any] = {}
    app.state.model_factory = lambda provider, model_id, session_id=None: holder["model"]
    db_path = temp_db_paths["workbench_db"]

    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(db_path)
        for field in ("tokens", "estimated_cost_usd"):
            session_id = seed_legacy_assessment_session(db_path, _create_session(client))
            holder["model"] = FakeStudyModel(
                scripted_tool_calls=[_assessment_interrupt_tool_call()],
                reply_text="Waiting.",
            )
            first = client.post(
                "/api/chat/stream",
                json={"session_id": session_id, "message": "Check understanding."},
            )
            assert first.status_code == 200, first.text
            assert _done(_parse_sse(first.text))["run_envelope"]["status"] == "waiting"

            def zero_cap(envelope: dict[str, Any], target: str = field) -> None:
                envelope["remaining_allowances"][target] = 0
                envelope["allowance_limits"][target] = 0

            _mutate_envelope(db_path, session_id, zero_cap)
            second_model = FakeStudyModel(reply_text="Must not be dispatched on resume.")
            holder["model"] = second_model
            resumed = client.post(
                "/api/chat/resume",
                json={
                    "session_id": session_id,
                    "value": {"action": "confirm", "score": 3},
                },
            )
            assert resumed.status_code == 200, resumed.text
            envelope = _done(_parse_sse(resumed.text))["run_envelope"]
            assert envelope["status"] == "exhausted"
            assert envelope["status_detail"] == field
            assert envelope["remaining_allowances"][field] == 0
            assert second_model.recorded_messages == []


def test_learn_pack_missing_preserves_blocked_remaining_requirements(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    fake = FakeStudyModel(reply_text="Must not be called without a pack.")
    app.state.model_factory = lambda provider, model_id, session_id=None: fake
    db_path = temp_db_paths["workbench_db"]

    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(db_path)
        session_id = _create_session(client)
        with closing(connect_db(db_path)) as con:
            con.execute(
                "UPDATE knowledge_pack_revisions SET valid_until = '2020-01-01' "
                "WHERE pack_id = 'db.db.mvcc.pack'"
            )
            row = con.execute(
                "SELECT data_json FROM sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
            data = load_json(row["data_json"], {})
            data["readiness_gate"]["ready"] = False
            con.execute(
                "UPDATE sessions SET data_json = ? WHERE id = ?",
                (json.dumps(data, ensure_ascii=False), session_id),
            )
            con.commit()

        response = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Teach me MVCC."},
        )
        assert response.status_code == 200, response.text
        events = _parse_sse(response.text)
        envelope = _done(events)["run_envelope"]
        assert envelope["status"] == "blocked"
        assert envelope["status_detail"] == "pack_missing"
        requirements = envelope["remaining_requirements"]
        assert any(
            item.get("code") == "PACK_MISSING" and item.get("field") == "pack_missing"
            for item in requirements
            if isinstance(item, dict)
        )
        final = next(data for name, data in events if name == "final")
        assert (
            final["turn"]["metadata"]["run_envelope"]["remaining_requirements"]
            == requirements
        )
        persisted = _session_data(db_path, session_id)["run_envelope"]
        assert persisted["status"] == "blocked"
        assert persisted["remaining_requirements"] == requirements
        assert fake.recorded_messages == []


def test_learn_unresolved_policy_defect_survives_unrelated_tool_success(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    models: dict[str, Any] = {}
    app.state.model_factory = lambda provider, model_id, session_id=None: models["model"]
    db_path = temp_db_paths["workbench_db"]

    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(db_path)

        session_id = _create_session(client)
        models["model"] = _SequenceModel(
            replies=[
                AIMessage(
                    content="Try forbidden tool.",
                    tool_calls=[
                        {
                            "id": "call-policy-delete",
                            "name": "delete_subject",
                            "args": {"subject_id": "db"},
                        }
                    ],
                ),
                AIMessage(
                    content="Save unrelated anchor.",
                    tool_calls=[
                        {
                            "id": "call-policy-anchor",
                            "name": "save_teaching_anchor",
                            "args": {
                                "subtopic_id": "db.mvcc",
                                "title": "Saved Despite Policy Defect",
                            },
                        }
                    ],
                ),
                AIMessage(content="Everything is done."),
            ]
        )
        response = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Try denied tool then anchor."},
        )
        assert response.status_code == 200, response.text
        envelope = _done(_parse_sse(response.text))["run_envelope"]
        assert envelope["status"] == "blocked"
        assert envelope["status_detail"] == "TOOL_NOT_ALLOWED"
        defects = envelope["progress"]["unresolved_defects"]
        assert any(
            defect.get("code") == "TOOL_NOT_ALLOWED"
            and defect.get("tool") == "delete_subject"
            for defect in defects
        )
        assert any(
            item.get("code") == "TOOL_NOT_ALLOWED"
            for item in envelope["remaining_requirements"]
        )
        milestone = envelope["last_verified_milestone"]
        assert milestone is not None
        assert milestone["entity_type"] == "teaching_anchor"
        anchors = client.get(
            "/api/subjects/db/teaching-anchors?subtopic_id=db.mvcc"
        ).json()
        assert len(anchors) == 1

        # A later unrelated tool failure must not erase the unresolved policy defect either.
        failure_session_id = _create_session(client)
        models["model"] = _SequenceModel(
            replies=[
                AIMessage(
                    content="Try forbidden tool.",
                    tool_calls=[
                        {
                            "id": "call-policy-delete-2",
                            "name": "delete_subject",
                            "args": {"subject_id": "db"},
                        }
                    ],
                ),
                AIMessage(
                    content="Try invalid note.",
                    tool_calls=[
                        {
                            "id": "call-policy-invalid",
                            "name": "upsert_note",
                            "args": {"subtopic_id": "db.mvcc"},
                        }
                    ],
                ),
                AIMessage(content="Everything is done."),
            ]
        )
        failed = client.post(
            "/api/chat/stream",
            json={"session_id": failure_session_id, "message": "Try denied then invalid."},
        )
        assert failed.status_code == 200, failed.text
        failed_envelope = _done(_parse_sse(failed.text))["run_envelope"]
        assert failed_envelope["status"] == "blocked"
        failed_defects = failed_envelope["progress"]["unresolved_defects"]
        assert any(
            defect.get("code") == "TOOL_NOT_ALLOWED"
            and defect.get("tool") == "delete_subject"
            for defect in failed_defects
        )
        assert any(
            defect.get("code") == "VALIDATION_ERROR" for defect in failed_defects
        )


def test_learn_pending_tool_reservation_replays_once_with_digest_safety(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    holder: dict[str, Any] = {}
    app.state.model_factory = lambda provider, model_id, session_id=None: holder["model"]
    db_path = temp_db_paths["workbench_db"]

    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(db_path)

        session_id = seed_legacy_assessment_session(db_path, _create_session(client))
        holder["model"] = FakeStudyModel(
            scripted_tool_calls=[_assessment_interrupt_tool_call()],
            reply_text="Waiting.",
        )
        first = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Check understanding."},
        )
        assert first.status_code == 200, first.text
        waiting = _done(_parse_sse(first.text))["run_envelope"]
        pending = waiting["progress"]["pending_tool_calls"]
        assert len(pending) == 1
        assert waiting["remaining_allowances"]["tool_calls"] == 14
        holder["model"] = FakeStudyModel(reply_text="Completed after replay.")
        resumed = client.post(
            "/api/chat/resume",
            json={
                "session_id": session_id,
                "value": {"action": "confirm", "score": 3},
            },
        )
        assert resumed.status_code == 200, resumed.text
        completed = _done(_parse_sse(resumed.text))["run_envelope"]
        assert completed["status"] == "completed"
        assert completed["remaining_allowances"]["tool_calls"] == 14
        assert completed["progress"]["pending_tool_calls"] == {}

        changed_session_id = seed_legacy_assessment_session(db_path, _create_session(client))
        holder["model"] = FakeStudyModel(
            scripted_tool_calls=[_assessment_interrupt_tool_call()],
            reply_text="Waiting.",
        )
        changed_first = client.post(
            "/api/chat/stream",
            json={"session_id": changed_session_id, "message": "Check understanding."},
        )
        assert changed_first.status_code == 200, changed_first.text
        changed_waiting = _done(_parse_sse(changed_first.text))["run_envelope"]
        pending_call_id = next(iter(changed_waiting["progress"]["pending_tool_calls"]))

        def change_pending_digest(envelope: dict[str, Any]) -> None:
            envelope["progress"]["pending_tool_calls"][pending_call_id][
                "args_digest"
            ] = "changed-arguments"

        _mutate_envelope(db_path, changed_session_id, change_pending_digest)
        holder["model"] = FakeStudyModel(reply_text="Completed changed arguments.")
        changed_resumed = client.post(
            "/api/chat/resume",
            json={
                "session_id": changed_session_id,
                "value": {"action": "confirm", "score": 3},
            },
        )
        assert changed_resumed.status_code == 200, changed_resumed.text
        changed_completed = _done(_parse_sse(changed_resumed.text))["run_envelope"]
        assert changed_completed["status"] == "completed"
        assert changed_completed["remaining_allowances"]["tool_calls"] == 13
        assert changed_completed["progress"]["pending_tool_calls"] == {}


def test_learn_pending_tool_replay_is_blocked_when_deadline_exhausted(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    holder: dict[str, Any] = {}
    app.state.model_factory = lambda provider, model_id, session_id=None: holder["model"]
    db_path = temp_db_paths["workbench_db"]

    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(db_path)
        session_id = seed_legacy_assessment_session(db_path, _create_session(client))
        holder["model"] = FakeStudyModel(
            scripted_tool_calls=[_assessment_interrupt_tool_call()],
            reply_text="Waiting.",
        )
        first = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Check understanding."},
        )
        assert first.status_code == 200, first.text
        assert _done(_parse_sse(first.text))["run_envelope"]["status"] == "waiting"

        def exhaust_deadline(envelope: dict[str, Any]) -> None:
            envelope["remaining_allowances"]["deadline_seconds"] = 0
            envelope["allowance_limits"]["deadline_seconds"] = 0

        _mutate_envelope(db_path, session_id, exhaust_deadline)
        second_model = FakeStudyModel(reply_text="Must not dispatch after deadline.")
        holder["model"] = second_model
        resumed = client.post(
            "/api/chat/resume",
            json={
                "session_id": session_id,
                "value": {"action": "confirm", "score": 3},
            },
        )
        assert resumed.status_code == 200, resumed.text
        events = _parse_sse(resumed.text)
        envelope = _done(events)["run_envelope"]
        assert envelope["status"] == "exhausted"
        assert envelope["status_detail"] == "deadline_seconds"
        assert envelope["remaining_allowances"]["deadline_seconds"] == 0
        assert envelope["progress"]["pending_tool_calls"] == {}
        assert client.get("/api/subjects/db/evidence?subtopic_id=db.mvcc").json() == []
        assert second_model.recorded_messages == []
