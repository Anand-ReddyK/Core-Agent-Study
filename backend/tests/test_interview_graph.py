"""End-to-end HTTP SSE + Resume tests for the interview LangGraph agent and evidence REST router."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import closing
import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from pydantic import Field

from app.db import connect_db, dump_json, utc_now_iso
from app.main import create_app
from spec5_support import seed_legacy_assessment_session


def _parse_sse(raw: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for block in raw.split("\n\n"):
        if not block.strip():
            continue
        event_name = ""
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                event_name = line[len("event:") :].strip()
            elif line.startswith("data:"):
                data_lines.append(line[len("data:") :].strip())
        if event_name and data_lines:
            events.append((event_name, json.loads("\n".join(data_lines))))
    return events


class FakeInterviewModel(BaseChatModel):
    """Deterministic model that calls record_assessment on first turn, then summarizes tool output."""

    tool_call_args: dict[str, Any] = Field(default_factory=dict)
    recorded_messages: list[list[BaseMessage]] = Field(default_factory=list)
    bound_tools: list[Any] = Field(default_factory=list)
    call_record_tool: bool = True

    @property
    def _llm_type(self) -> str:
        return "fake-interview"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "FakeInterviewModel":
        return self.model_copy(update={"bound_tools": list(tools)})

    def _build_reply(self, messages: list[BaseMessage]) -> AIMessage:
        self.recorded_messages.append(list(messages))
        last_human_idx = max(
            (i for i, m in enumerate(messages) if isinstance(m, HumanMessage)),
            default=-1,
        )
        since_human = messages[last_human_idx + 1 :]
        has_tool_result = any(isinstance(m, ToolMessage) for m in since_human)
        if self.call_record_tool and not has_tool_result:
            return AIMessage(
                content="Let me propose recording this assessment.",
                tool_calls=[
                    {
                        "id": "call-assess-1",
                        "name": "record_assessment",
                        "args": dict(self.tool_call_args),
                    }
                ],
            )
        if has_tool_result:
            last_tool = [m for m in messages if isinstance(m, ToolMessage)][-1]
            return AIMessage(content=f"Done. Tool result: {last_tool.content}")
        return AIMessage(content="Walk me through your approach.")

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        msg = self._build_reply(messages)
        return ChatResult(generations=[ChatGeneration(message=msg)])

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        msg = self._build_reply(messages)
        chunk = AIMessageChunk(content=msg.content, tool_calls=msg.tool_calls)
        if msg.tool_calls:
            # Emit tool call cleanly on a chunk matching LangChain's streaming format
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content=msg.content,
                    tool_call_chunks=[
                        {
                            "name": tc["name"],
                            "args": json.dumps(tc["args"]),
                            "id": tc["id"],
                            "index": idx,
                        }
                        for idx, tc in enumerate(msg.tool_calls)
                    ],
                )
            )
        else:
            yield ChatGenerationChunk(message=chunk)


def _seed_provider(client: TestClient) -> None:
    if client.get("/api/providers/openai").status_code == 404:
        resp = client.post(
            "/api/providers",
            json={
                "id": "openai",
                "name": "OpenAI",
                "kind": "openai",
                "api_key": "sk-test-interview",
                "default_model": "gpt-4o-mini",
                "is_enabled": True,
            },
        )
        assert resp.status_code == 201, resp.text


def _seed_interview_subject(
    client: TestClient,
    *,
    subject_id: str,
    title: str,
    description: str,
    goal: dict[str, Any],
    milestones: list[dict[str, Any]],
    subtopic_id: str,
    subtopic_title: str,
    outcomes: dict[str, str] | None = None,
) -> str:
    resp = client.post(
        "/api/subjects",
        json={
            "id": subject_id,
            "title": title,
            "description": description,
            "goal": goal,
            "milestones": milestones,
        },
    )
    assert resp.status_code == 201, resp.text
    t_resp = client.post(
        "/api/curriculum/topics",
        json={"id": f"{subject_id}.t1", "subject_id": subject_id, "title": "Core"},
    )
    assert t_resp.status_code == 201, t_resp.text
    st_resp = client.post(
        "/api/curriculum/subtopics",
        json={
            "id": subtopic_id,
            "subject_id": subject_id,
            "topic_id": f"{subject_id}.t1",
            "title": subtopic_title,
            "description": f"Mastering {subtopic_title}",
            "tier": "core",
            "outcomes": outcomes or {"apply": f"Apply {subtopic_title} cleanly"},
        },
    )
    assert st_resp.status_code == 201, st_resp.text
    _seed_provider(client)
    s_resp = client.post(
        "/api/sessions",
        json={
            "subject_id": subject_id,
            "mode": "interview",
            "targets": [subtopic_id],
            "provider_id": "openai",
            "model_id": "gpt-4o-mini",
        },
    )
    assert s_resp.status_code == 201, s_resp.text
    return str(s_resp.json()["id"])


def test_evidence_rest_endpoints(temp_db_paths: dict[str, Path]) -> None:
    app = create_app()
    with TestClient(app) as client:
        _seed_interview_subject(
            client,
            subject_id="db-prep",
            title="Databases",
            description="Backend DB prep",
            goal={"purpose": "Technical interview prep", "urgency": "high", "target_depth": "interview"},
            milestones=[{"id": "safe-target", "label": "Safe Target", "default_level": 2.0}],
            subtopic_id="db.mvcc",
            subtopic_title="MVCC",
        )

        # Missing subject returns 404
        assert client.get("/api/subjects/nope/evidence").status_code == 404
        assert client.get("/api/subjects/nope/milestones").status_code == 404

        # Initially empty evidence and 0/1 milestone
        assert client.get("/api/subjects/db-prep/evidence").json() == []
        m0 = client.get("/api/subjects/db-prep/milestones").json()
        assert len(m0) == 1
        assert m0[0]["id"] == "safe-target"
        assert m0[0]["passed"] is False

        # Bad score rejected with 400
        bad = client.post(
            "/api/subjects/db-prep/evidence",
            json={"subtopic_id": "db.mvcc", "score": 9.0, "context": "interview"},
        )
        assert bad.status_code == 400

        # Valid POST commits evidence and updates milestones
        created = client.post(
            "/api/subjects/db-prep/evidence",
            json={
                "subtopic_id": "db.mvcc",
                "score": 3.0,
                "context": "interview",
                "kind": "application",
                "independence": "independent",
                "unseen_scenario": True,
                "follow_up": "handled",
                "answer_summary": "Explained snapshot visibility clearly",
            },
        )
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["evidence"]["score"] == 3.0
        assert body["progress"]["mastery"] == 3.0
        assert body["milestones"][0]["passed"] is True

        ev_list = client.get("/api/subjects/db-prep/evidence", params={"subtopic_id": "db.mvcc"}).json()
        assert len(ev_list) == 1
        assert ev_list[0]["answer_summary"] == "Explained snapshot visibility clearly"


def test_interview_prompt_parameterized_by_subject_goal_and_milestones(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    recorded_prompts: dict[str, str] = {}

    def make_model(provider: Any, model_id: str, session_id: str | None = None) -> FakeInterviewModel:
        model = FakeInterviewModel(call_record_tool=False)
        model._llm_type  # noqa: B018
        recorded_prompts[f"__model_{session_id}"] = ""  # placeholder

        orig_astream = model._astream

        async def capturing_astream(messages, *args, **kwargs):
            sys_msgs = [m.content for m in messages if isinstance(m, SystemMessage)]
            if sys_msgs and session_id:
                recorded_prompts[session_id] = str(sys_msgs[0])
            async for item in orig_astream(messages, *args, **kwargs):
                yield item

        object.__setattr__(model, "_astream", capturing_astream)
        return model

    app.state.model_factory = make_model
    with TestClient(app) as client:
        s_db = _seed_interview_subject(
            client,
            subject_id="db-prep",
            title="Databases",
            description="Production relational databases",
            goal={
                "purpose": "Senior backend interview preparation",
                "urgency": "high",
                "target_depth": "interview",
                "coaching_profile": "rigorous",
            },
            milestones=[
                {"id": "safe-target", "label": "Safe Target", "default_level": 2.0},
                {"id": "prepared", "label": "Prepared", "default_level": 3.0},
            ],
            subtopic_id="db.mvcc",
            subtopic_title="MVCC Isolation",
        )
        # Seed a note and teaching anchor for db.mvcc to verify local context loading
        client.put(
            "/api/subjects/db-prep/notes/db.mvcc",
            json={"title": "MVCC Note", "content_markdown": "Readers never block writers via row versions."},
        )
        now = utc_now_iso()
        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            with con:
                con.execute(
                    """
                    INSERT INTO teaching_anchors (id, subject_id, subtopic_id, title, explanation_hook, created_at, updated_at)
                    VALUES ('anc-1', 'db-prep', 'db.mvcc', 'Photocopy Snapshot', 'Each txn reads its own photo.', ?, ?)
                    """,
                    (now, now),
                )

        s_cube = _seed_interview_subject(
            client,
            subject_id="rubiks-cube",
            title="Rubik's Cube",
            description="Relaxed 3x3 speedcubing hobby",
            goal={
                "purpose": "Fun weekend hobby mastery",
                "urgency": "low",
                "target_depth": "practical",
                "coaching_profile": "gentle",
            },
            milestones=[
                {"id": "first-solve", "label": "First Unassisted Solve", "default_level": 2.0},
            ],
            subtopic_id="cube.f2l",
            subtopic_title="Intuitive F2L",
        )

        with client.stream(
            "POST",
            "/api/chat/stream",
            json={"session_id": s_db, "message": "Quiz me on MVCC"},
        ) as resp:
            assert resp.status_code == 200
            _ = resp.read()

        with client.stream(
            "POST",
            "/api/chat/stream",
            json={"session_id": s_cube, "message": "Check my F2L understanding"},
        ) as resp:
            assert resp.status_code == 200
            _ = resp.read()

    db_prompt = recorded_prompts[s_db]
    cube_prompt = recorded_prompts[s_cube]
    assert "Senior backend interview preparation" in db_prompt
    assert "Safe Target" in db_prompt
    assert "Prepared" in db_prompt
    assert "MVCC Isolation" in db_prompt
    assert "Photocopy Snapshot" in db_prompt
    assert "Readers never block writers" in db_prompt
    assert "non-scoring" in db_prompt.lower()
    assert "diagnostic" in db_prompt.lower()

    assert "Fun weekend hobby mastery" in cube_prompt
    assert "First Unassisted Solve" in cube_prompt
    assert "Intuitive F2L" in cube_prompt
    assert "Senior backend interview preparation" not in cube_prompt


def test_interview_record_assessment_interrupt_override_skip_and_diagnostic(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()

    def make_model(provider: Any, model_id: str, session_id: str | None = None) -> FakeInterviewModel:
        return FakeInterviewModel(
            tool_call_args={
                "subtopic_id": "db.wal",
                "score": 2,
                "context": "interview",
                "kind": "application",
                "independence": "independent",
                "unseen_scenario": True,
                "follow_up": "handled",
                "hints": 0,
                "concept": "write-ahead-logging",
                "answer_summary": "Described fsync before page flush",
                "rationale": "Solid core intuition, slight gap on checkpoint recovery",
            }
        )

    app.state.model_factory = make_model
    with TestClient(app) as client:
        session_id = _seed_interview_subject(
            client,
            subject_id="db-wal",
            title="Databases WAL",
            description="Crash recovery",
            goal={"purpose": "Interview readiness", "urgency": "high", "target_depth": "interview"},
            milestones=[{"id": "safe-target", "label": "Safe Target", "default_level": 3.0}],
            subtopic_id="db.wal",
            subtopic_title="Write-Ahead Logging",
        )
        # Seed a prior teaching session >24h earlier so retention credit can also be verified
        seed_legacy_assessment_session(temp_db_paths["workbench_db"], session_id)
        old_ts = "2025-01-01T10:00:00Z"
        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            with con:
                con.execute(
                    """
                    INSERT INTO sessions (id, subject_id, mode, targets_json, status, started_at, ended_at, created_at, updated_at)
                    VALUES ('prior-learn', 'db-wal', 'learn', ?, 'closed', ?, ?, ?, ?)
                    """,
                    (dump_json(["db.wal"]), old_ts, old_ts, old_ts, old_ts),
                )

        # 1) Stream -> pauses at assessment_confirmation interrupt
        with client.stream(
            "POST",
            "/api/chat/stream",
            json={"session_id": session_id, "message": "I flush WAL before data pages."},
        ) as resp:
            assert resp.status_code == 200
            events = _parse_sse(resp.read().decode("utf-8"))

        interrupt_events = [d for name, d in events if name == "interrupt"]
        assert len(interrupt_events) == 1
        payload = interrupt_events[0]["payload"]
        assert payload["type"] == "assessment_confirmation"
        assert payload["subject_id"] == "db-wal"
        assert payload["session_id"] == session_id
        assert payload["subtopic_id"] == "db.wal"
        assert payload["subtopic_title"] == "Write-Ahead Logging"
        assert payload["proposed"]["score"] == 2
        assert payload["proposed"]["context"] == "interview"
        interaction = interrupt_events[0]["interaction"]
        assert interaction["kind"] == "confirmation"
        assert interaction["subject_id"] == "db-wal"
        turn_snapshot = client.get(f"/api/sessions/{session_id}/turns").json()
        assert turn_snapshot["pending_interrupt"]["interaction"] == interaction
        ref = {key: interaction[key] for key in ("version", "id", "revision")}
        stale = client.post("/api/chat/resume", json={
            "session_id": session_id, "interaction": {**ref, "revision": 99}, "value": {"action": "skip"},
        })
        assert stale.status_code == 409

        # Nothing committed yet while paused
        assert client.get("/api/subjects/db-wal/evidence").json() == []

        # 2) Resume with SKIP -> still nothing committed
        with client.stream(
            "POST",
            "/api/chat/resume",
            json={"session_id": session_id, "interaction": ref, "value": {"action": "skip"}},
        ) as resp:
            assert resp.status_code == 200
            resume_events = _parse_sse(resp.read().decode("utf-8"))
        assert any(name == "done" and not d["interrupted"] for name, d in resume_events)
        assert client.get("/api/subjects/db-wal/evidence").json() == []

        # 3) Run again and confirm as overridden score=3, context='retention' -> commits, updates EWMA, SRS, milestones
        with client.stream(
            "POST",
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Retry WAL checkpoint explanation."},
        ) as resp:
            assert resp.status_code == 200
            events2 = _parse_sse(resp.read().decode("utf-8"))
        assert any(name == "interrupt" for name, _ in events2)

        with client.stream(
            "POST",
            "/api/chat/resume",
            json={
                "session_id": session_id,
                "value": {
                    "action": "confirm",
                    "score": 3,
                    "context": "retention",
                    "kind": "retention",
                    "independence": "independent",
                    "hints": 0,
                    "answer_summary": "Learner confirmed solid retention answer",
                },
            },
        ) as resp:
            assert resp.status_code == 200
            resume2 = _parse_sse(resp.read().decode("utf-8"))
        assert any(name == "done" and not d["interrupted"] for name, d in resume2)

        ev_rows = client.get("/api/subjects/db-wal/evidence", params={"subtopic_id": "db.wal"}).json()
        assert len(ev_rows) == 1
        assert ev_rows[0]["score"] == 3.0
        assert ev_rows[0]["context"] == "retention"
        assert ev_rows[0]["retention_credit"] is True
        assert ev_rows[0]["answer_summary"] == "Learner confirmed solid retention answer"

        milestones = client.get("/api/subjects/db-wal/milestones").json()
        assert milestones[0]["passed"] is True

        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            prog_before = dict(
                con.execute("SELECT * FROM progress_subtopics WHERE subtopic_id = 'db.wal'").fetchone()
            )
        assert prog_before["mastery"] == 3.0
        assert prog_before["confidence"] > 0.0
        assert prog_before["next_review_at"] is not None

        # 4) Confirming context='diagnostic' leaves mastery/confidence/schedule unchanged
        with client.stream(
            "POST",
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Quick diagnostic check."},
        ) as resp:
            assert resp.status_code == 200
            events3 = _parse_sse(resp.read().decode("utf-8"))
        assert any(name == "interrupt" for name, _ in events3)

        with client.stream(
            "POST",
            "/api/chat/resume",
            json={
                "session_id": session_id,
                "value": {
                    "action": "confirm",
                    "score": 0,
                    "context": "diagnostic",
                },
            },
        ) as resp:
            assert resp.status_code == 200
            _ = resp.read()

        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            prog_after = dict(
                con.execute("SELECT * FROM progress_subtopics WHERE subtopic_id = 'db.wal'").fetchone()
            )
        assert prog_after["mastery"] == prog_before["mastery"]
        assert prog_after["confidence"] == prog_before["confidence"]
        assert prog_after["next_review_at"] == prog_before["next_review_at"]
        assert prog_after["assessments"] == prog_before["assessments"]

        # Two evidence rows total now (1 retention + 1 diagnostic)
        assert len(client.get("/api/subjects/db-wal/evidence").json()) == 2


def test_interview_graph_ignores_expired_knowledge_pack_claims(temp_db_paths: dict[str, Path]) -> None:
    from app.runtime.interview_graph import _build_interview_system_prompt, _load_interview_context

    db_path = temp_db_paths["workbench_db"]
    app = create_app()
    with TestClient(app) as client:
        _seed_interview_subject(
            client,
            subject_id="db-wal",
            title="DB WAL",
            description="Recovery",
            goal={"purpose": "Master WAL", "urgency": "high", "target_depth": "practical"},
            milestones=[{"id": "foundations", "label": "Foundations", "default_level": 2.0}],
            subtopic_id="db.wal",
            subtopic_title="Write-Ahead Logging",
        )
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute(
                """
                INSERT INTO knowledge_packs (pack_id, subject_id, subtopic_id, status, active_revision, latest_revision, created_at, updated_at)
                VALUES ('kp-exp', 'db-wal', 'db.wal', 'active', 1, 1, '2020-01-01T00:00:00Z', '2020-01-01T00:00:00Z')
                """
            )
            con.execute(
                """
                INSERT INTO knowledge_pack_revisions (
                    revision_id, pack_id, revision, subtopic_id, content_digest, status, valid_until, data_json, created_at
                ) VALUES ('rev-exp-1', 'kp-exp', 1, 'db.wal', 'deadbeef', 'active', '2020-01-02', ?, '2020-01-01T00:00:00Z')
                """,
                (dump_json({"title": "Expired WAL Pack", "version_scope": "old"}),),
            )
            con.execute(
                """
                INSERT INTO knowledge_pack_claims (
                    claim_id, pack_id, revision, position, claim_type, statement, scope_json, source_ids_json, locators_json, data_json
                ) VALUES ('c-exp', 'kp-exp', 1, 0, 'fact', 'EXPIRED_CLAIM_SHOULD_NOT_APPEAR', '{}', '[]', '[]', '{}')
                """
            )

    ctx = _load_interview_context(db_path, "db-wal", ["db.wal"], "")
    prompt = _build_interview_system_prompt(ctx)
    assert "EXPIRED_CLAIM_SHOULD_NOT_APPEAR" not in prompt
    assert "NOT ready/expired" in prompt
