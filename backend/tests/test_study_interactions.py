"""Structured learner answers through the public chat and transcript APIs."""

import json

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.main import create_app
from spec5_support import seed_active_pack, seed_provider, seed_subject_curriculum
from study_support import FakeStudyModel, parse_sse
from test_learn_run_envelope_and_tool_outcomes import _create_session


class QuestionModel(FakeStudyModel):
    def _build_reply(self, messages):
        if isinstance(messages[-1], HumanMessage) and "## Assistant Turn to Verify" in messages[-1].content:
            return AIMessage(content='{"status":"verified","note":"Checked."}')
        self.recorded_messages.append(messages)
        if isinstance(messages[-1], ToolMessage):
            answer = json.loads(messages[-1].content)
            return AIMessage(content=f"Received {answer['answer']['kind']}.")
        learner_message = next(m for m in reversed(messages) if isinstance(m, HumanMessage))
        if learner_message.content != "Quiz me.":
            return AIMessage(content="A prose question?")
        return AIMessage(content="", tool_calls=[{
            "id": "check-mvcc",
            "name": "ask_study_question",
            "args": {
                "question_type": "understanding_check",
                "prompt": "How does a snapshot affect visibility?",
                "instructions": "Use a concrete example.<think>Private assessment deliberation.</think>",
                "allowed_answers": ["text", "code", "choice", "unknown", "hint"],
                "choices": [{"id": "before", "label": "Before the snapshot"}],
                "hint": "Think about the transaction that made the write.",
            },
        }])


def test_learn_structured_question_is_checkpointed_before_notification(temp_db_paths):
    app = create_app()
    model = QuestionModel()
    app.state.model_factory = lambda *args, **kwargs: model
    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(temp_db_paths["workbench_db"])
        session_id = _create_session(client)
        response = client.post("/api/chat/stream", json={"session_id": session_id, "message": "Quiz me."})
        assert response.status_code == 200, response.text
        assert "Private assessment deliberation" not in response.text
        assert "Think about the transaction" not in response.text
        events = parse_sse(response.text)
        assert [name for name, _ in events][-2:] == ["interaction", "done"], events
        interaction, done = [payload for _, payload in events[-2:]]
        assert interaction["version"] == 1
        assert interaction["revision"] == 1
        assert interaction["kind"] == "question"
        assert interaction["status"] == "pending"
        assert interaction["subject_id"] == "db"
        assert interaction["objective"] == "Quiz me."
        assert interaction["question_type"] == "understanding_check"
        assert interaction["instructions"] == "Use a concrete example."
        assert interaction["feedback"] is None
        assert done["run_envelope"]["status"] == "waiting"
        assert done["run_envelope"]["active_since"] is None
        snapshot = client.get(f"/api/sessions/{session_id}/turns").json()
        assert snapshot["interactions"] == [interaction]
        assert not snapshot["has_pending_interrupt"]
        replay = client.get(f"/api/sessions/{session_id}/run/stream", headers={
            "Last-Event-ID": response.headers["X-Stream-Cursor"],
        })
        assert replay.status_code == 200
        assert dict(parse_sse(replay.text))["interaction"] == interaction
        assert len(model.recorded_messages) == 1


def test_learn_practice_question_can_follow_a_write_in_the_same_batch(temp_db_paths):
    class MixedPracticeModel(QuestionModel):
        def _build_reply(self, messages):
            reply = super()._build_reply(messages)
            if reply.tool_calls:
                reply.tool_calls.insert(0, {
                    "id": "recall-card", "name": "create_flashcard",
                    "args": {"subtopic_id": "db.mvcc", "front": "What is MVCC?", "back": "Versioned reads."},
                })
            return reply

    app = create_app()
    app.state.model_factory = lambda *args, **kwargs: MixedPracticeModel()
    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(temp_db_paths["workbench_db"])
        session_id = _create_session(client)
        response = client.post("/api/chat/stream", json={"session_id": session_id, "message": "Quiz me."})
        assert response.status_code == 200, response.text
        events = dict(parse_sse(response.text))
        assert events["interaction"]["question_type"] == "understanding_check"
        card, = client.get("/api/flashcards").json()
        assert card["front"] == "What is MVCC?"
        assert client.get("/api/subjects/db/evidence").json() == []


def test_plain_chat_and_detours_do_not_answer_or_replace_the_question(temp_db_paths):
    app = create_app()
    model = QuestionModel()
    app.state.model_factory = lambda *args, **kwargs: model
    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(temp_db_paths["workbench_db"])
        session_id = _create_session(client)
        turn_url = f"/api/sessions/{session_id}/turns"

        def chat(message, **options):
            response = client.post("/api/chat/stream", json={"session_id": session_id, "message": message, **options})
            assert response.status_code == 200, response.text
            return dict(parse_sse(response.text))

        first = chat("Explain briefly.")
        assert first["final"]["turn"]["content"] == "A prose question?"
        assert client.get(turn_url).json()["interactions"] == []
        issued = chat("Quiz me.")
        question = issued["interaction"]
        main_thread = client.get(turn_url).json()["thread_id"]

        detour = chat("What does snapshot mean?", quote="A prose question?")
        assert detour["final"]["turn"]["content"] == "A prose question?"
        assert detour["final"]["thread_id"] != main_thread
        assert "run_envelope" not in detour["done"]
        assert "interaction" not in detour
        snapshot = client.get(turn_url).json()
        assert snapshot["interactions"] == [question]
        assert snapshot["thread_id"] == main_thread
        assert snapshot["turns"][-3]["metadata"]["interactions"] == [question]
        assert snapshot["turns"][1]["content"] == "A prose question?"
        legacy = client.post("/api/chat/resume", json={"session_id": session_id, "value": "Continue"})
        assert legacy.status_code == 409
        assert legacy.json()["error"]["code"] == "INTERACTION_REQUIRED"
        answer = client.post("/api/chat/resume", json={
            "session_id": session_id, "interaction": {key: question[key] for key in ("id", "revision", "version")},
            "value": {"kind": "text", "value": "My answer"},
        })
        frames = dict(parse_sse(answer.text))
        assert frames["interaction"]["status"] == "resolved"
        envelope = frames["done"]["run_envelope"]
        assert envelope["run_id"] == question["run_id"]
        assert envelope["remaining_allowances"]["model_calls"] == (
            issued["done"]["run_envelope"]["remaining_allowances"]["model_calls"] - 1
        )


@pytest.mark.parametrize("side_request", [
    {"side_question": {"group_id": "sq-quoted", "quote": "A prose question?"}},
    {"side_question_group_id": "sq-legacy", "quote": "A prose question?"},
])
def test_pending_learn_question_rejects_side_questions_without_changing_the_session(temp_db_paths, side_request):
    app = create_app()
    model = QuestionModel()
    app.state.model_factory = lambda *args, **kwargs: model
    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(temp_db_paths["workbench_db"])
        session_id = _create_session(client)
        session_url = f"/api/sessions/{session_id}"
        start = client.post("/api/chat/stream", json={"session_id": session_id, "message": "Quiz me."})
        question = dict(parse_sse(start.text))["interaction"]
        before = client.get(f"{session_url}/turns").json()
        selection_fields = ("provider_id", "model_id", "thread_id", "targets", "updated_at")
        session_before = client.get(session_url).json()

        rejected = client.post("/api/chat/stream", json={
            "session_id": session_id, "message": "Can you explain the example?", **side_request,
        })
        assert rejected.status_code == 409, rejected.text
        assert rejected.json()["error"]["code"] == "PENDING_INTERACTION"
        assert client.get(f"{session_url}/turns").json() == before
        session_after = client.get(session_url).json()
        assert {key: session_after[key] for key in selection_fields} == {
            key: session_before[key] for key in selection_fields
        }
        assert len(model.recorded_messages) == 1

        answer = client.post("/api/chat/resume", json={
            "session_id": session_id,
            "interaction": {key: question[key] for key in ("id", "revision", "version")},
            "value": {"kind": "text", "value": "My answer"},
        })
        assert answer.status_code == 200, answer.text
        frames = dict(parse_sse(answer.text))
        assert frames["interaction"]["status"] == "resolved"
        assert frames["done"]["run_envelope"]["run_id"] == question["run_id"]


def test_detour_and_answer_reject_a_question_with_changed_learn_targets(temp_db_paths):
    app = create_app()
    model = QuestionModel()
    app.state.model_factory = lambda *args, **kwargs: model
    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(temp_db_paths["workbench_db"])
        session_id = _create_session(client)
        session_url = f"/api/sessions/{session_id}"
        start = client.post("/api/chat/stream", json={"session_id": session_id, "message": "Quiz me."})
        question = dict(parse_sse(start.text))["interaction"]
        changed = client.patch(session_url, json={"targets": []})
        assert changed.status_code == 200, changed.text
        before = client.get(f"{session_url}/turns").json()

        detour = client.post("/api/chat/stream", json={"session_id": session_id, "message": "What's MVCC?"})
        answer = client.post("/api/chat/resume", json={
            "session_id": session_id,
            "interaction": {key: question[key] for key in ("id", "revision", "version")},
            "value": {"kind": "unknown"},
        })
        for response in (detour, answer):
            assert response.status_code == 409, response.text
            assert response.json()["error"]["code"] == "STALE_INTERACTION"
        assert client.get(f"{session_url}/turns").json() == before
        assert len(model.recorded_messages) == 1


@pytest.mark.parametrize("answer", [
    {"kind": "text", "value": "An earlier committed write remains visible."},
    {"kind": "choice", "value": "before"},
    {"kind": "code", "value": "if visible:\n    return row\n"},
    {"kind": "unknown"},
])
def test_one_correlated_answer_continues_learn_after_restart(temp_db_paths, answer):
    def scripted_app():
        app = create_app()
        app.state.model_factory = lambda *args, **kwargs: model
        return app

    model = QuestionModel()
    with TestClient(scripted_app()) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(temp_db_paths["workbench_db"])
        session_id = _create_session(client)
        start = client.post("/api/chat/stream", json={"session_id": session_id, "message": "Quiz me."})
        question = dict(parse_sse(start.text))["interaction"]
    turn_url = f"/api/sessions/{session_id}/turns"
    ref = {key: question[key] for key in ("id", "revision", "version")}

    with TestClient(scripted_app()) as client:
        def respond(value, interaction=ref):
            return client.post("/api/chat/resume", json={
                "session_id": session_id, "interaction": interaction, "value": value,
            })

        assert client.get(turn_url).json()["interactions"] == [question]
        assert respond(answer, {**ref, "revision": 99}).json()["error"]["code"] == "STALE_INTERACTION"
        invalid = respond({"kind": "choice", "value": "invented"})
        assert invalid.status_code == 422
        assert invalid.json()["error"]["field"] == "value.value"
        assert len(model.recorded_messages) == 1

        hint_frames = dict(parse_sse(respond({"kind": "hint"}).text))
        hinted = hint_frames["interaction"]
        assert hinted["id"] == question["id"]
        assert hinted["revision"] == 2
        assert hinted["feedback"] == "Think about the transaction that made the write."
        assert "hint" not in hinted["allowed_answers"]
        assert client.get(turn_url).json()["interactions"] == [hinted]
        assert respond(answer).status_code == 409
        assert len(model.recorded_messages) == 1

        answer_ref = {**ref, "revision": 2}
        response = respond(answer, answer_ref)
        assert response.status_code == 200, response.text
        events = parse_sse(response.text)
        assert [name for name, _ in events if name in {"interaction", "final", "done"}] == [
            "interaction", "final", "done",
        ], events
        frames = dict(events)
        resolved, final, done = (frames[name] for name in ("interaction", "final", "done"))
        assert resolved["status"] == "resolved"
        assert resolved["resolution"]["answer"] == {"value": None, **answer}
        assert [entry["action"] for entry in resolved["history"]] == ["hint", "answer"]
        assert final["turn"]["content"] == f"Received {answer['kind']}."
        assert done["run_envelope"]["run_id"] == question["run_id"]
        assert done["run_envelope"]["status"] == "completed"
        assert done["run_envelope"]["remaining_allowances"]["tool_calls"] == (
            hint_frames["done"]["run_envelope"]["remaining_allowances"]["tool_calls"]
        )
        duplicate = respond(answer, answer_ref)
        assert duplicate.status_code == 409
        assert duplicate.json()["error"]["code"] == "INTERACTION_ALREADY_RESOLVED"
        assert client.get(turn_url).json()["interactions"] == [resolved]
        assert len(model.recorded_messages) == 2


def test_stopping_a_question_after_a_detour_prevents_response(temp_db_paths):
    app = create_app()
    model = QuestionModel()
    app.state.model_factory = lambda *args, **kwargs: model
    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        seed_active_pack(temp_db_paths["workbench_db"])
        session_id = _create_session(client)
        session_url = f"/api/sessions/{session_id}"
        start = client.post("/api/chat/stream", json={"session_id": session_id, "message": "Quiz me."})
        question = dict(parse_sse(start.text))["interaction"]
        detour = client.post("/api/chat/stream", json={"session_id": session_id, "message": "What's MVCC?"})
        assert detour.status_code == 200, detour.text
        stopped = client.post(f"{session_url}/stop")
        assert stopped.json()["run_status"] == "cancelled"
        assert client.get(f"{session_url}/turns").json()["interactions"] == [{**question, "status": "cancelled"}]
        rejected = client.post("/api/chat/resume", json={
            "session_id": session_id, "interaction": {key: question[key] for key in ("version", "id", "revision")},
            "value": {"kind": "unknown"},
        })
        assert rejected.status_code == 409
        assert rejected.json()["error"]["code"] == "RUN_CANCELLED"
        assert len(model.recorded_messages) == 2
