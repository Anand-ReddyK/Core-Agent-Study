"""Non-Learn tool failures through the public chat and transcript APIs."""

from fastapi.testclient import TestClient

from app.main import create_app
from spec5_support import seed_provider, seed_subject_curriculum
from study_support import FakeStudyModel, parse_sse


def test_revise_tool_exception_is_redacted_and_persists_as_failed(temp_db_paths):
    secret = "sk-test-spec5"  # Configured by seed_provider.

    class FailingVisualModel(FakeStudyModel):
        def _build_reply(self, messages):
            raise RuntimeError(f"Visual provider failed for {secret}")

    revise_model = FakeStudyModel(
        scripted_tool_calls=[
            {
                "id": "call-visualize",
                "name": "visualize",
                "args": {"concept": "Draw MVCC snapshots."},
            }
        ],
    )
    visual_model = FailingVisualModel()

    def model_factory(provider, model_id, *, session_id=None):
        return visual_model if str(session_id).endswith(":visualize") else revise_model

    app = create_app()
    app.state.model_factory = model_factory
    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        session = client.post(
            "/api/sessions",
            json={
                "subject_id": "db",
                "mode": "revise",
                "targets": ["db.mvcc"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        )
        assert session.status_code == 201, session.text
        session_id = session.json()["id"]

        response = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Show me MVCC snapshots."},
        )
        assert response.status_code == 200, response.text
        assert secret not in response.text
        events = parse_sse(response.text)
        assert [name for name, _ in events][-2:] == ["error", "done"]

        transcript = client.get(f"/api/sessions/{session_id}/turns")
        assert transcript.status_code == 200, transcript.text
        assert secret not in transcript.text
        turn = transcript.json()["turns"][-1]
        assert turn["role"] == "assistant"
        assert turn["metadata"]["aborted"] is True
        saved_call, = turn["tool_calls"]

        activity = [(name, data) for name, data in events if name.startswith("tool:")]
        assert [name for name, _ in activity] == ["tool:start", "tool:end"]
        (_, start), (_, end) = activity
        assert end["call_id"] == saved_call["call_id"] == start["call_id"]
        assert end["name"] == saved_call["name"] == start["name"] == "visualize"
        assert saved_call["input"] == start["input"]
        assert end["status"] == saved_call["status"] == "error"
        assert end["output"] == saved_call["output"] == "Visual provider failed for [REDACTED]"
        assert events.index(("tool:end", end)) < len(events) - 2
