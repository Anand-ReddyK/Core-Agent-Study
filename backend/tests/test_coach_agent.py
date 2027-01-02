"""Tests for Spec 4 Ticket #30: Two-Lane Coach & Recommendation Board."""

from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
from typing import Any, Awaitable, Callable

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from pydantic import Field

from app.config import Settings
from app.db import MIGRATIONS, connect_db, dump_json, init_db
from app.domain.coach_signals import (
    build_fallback_board,
    compute_coach_signals,
    get_recommendation_board,
    save_recommendation_board,
)
from app.main import create_app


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


def _seed_urgent_and_hobby_subjects(db_path: Path) -> None:
    init_db(db_path)
    with closing(connect_db(db_path)) as con:
        con.execute("DELETE FROM recommendation_board")
        # Urgent subject: Databases interview in 5 days
        con.execute(
            """
            INSERT INTO subjects (
                id, title, description, order_index,
                goal_json, cadence_json, milestones_json,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "databases",
                "Databases",
                "Indexing, transactions, and isolation.",
                0,
                dump_json(
                    {
                        "purpose": "Backend interview loop",
                        "urgency": "high",
                        "target_depth": "interview-ready",
                        "target_date": "2026-12-27",
                        "coaching_profile": "Direct interview prep",
                    }
                ),
                dump_json(
                    {
                        "frequency": "daily",
                        "target_session_minutes": 45,
                        "days_between_nudges": 2,
                    }
                ),
                dump_json(
                    [
                        {
                            "id": "safe-target",
                            "label": "Safe Target",
                            "default_level": 2.5,
                            "tier_thresholds": {"core": 3.0, "prepared": 2.5},
                            "is_default": True,
                        }
                    ]
                ),
                "2026-12-01T10:00:00Z",
                "2026-12-20T10:00:00Z",
            ),
        )
        # Hobby subject: Speedcubing, neglected for 20 days, low urgency, with overdue cards
        con.execute(
            """
            INSERT INTO subjects (
                id, title, description, order_index,
                goal_json, cadence_json, milestones_json,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "speedcubing",
                "Speedcubing",
                "CFOP lookahead and fingertricks.",
                1,
                dump_json(
                    {
                        "purpose": "Fun sub-20 hobby goal",
                        "urgency": "low",
                        "target_depth": "hobby",
                        "target_date": None,
                        "coaching_profile": "Gentle habit nudges",
                    }
                ),
                dump_json(
                    {
                        "frequency": "weekly",
                        "target_session_minutes": 20,
                        "days_between_nudges": 7,
                    }
                ),
                dump_json(
                    [
                        {
                            "id": "sub20",
                            "label": "Sub-20",
                            "default_level": 2.0,
                            "tier_thresholds": {"core": 2.5},
                            "is_default": True,
                        }
                    ]
                ),
                "2026-11-01T10:00:00Z",
                "2026-12-02T10:00:00Z",
            ),
        )

        # Topics & subtopics
        con.executemany(
            """
            INSERT INTO topics (id, subject_id, title, description, order_index, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            [
                ("db-txn", "databases", "Transactions", "", 0, "2026-12-01T10:00:00Z", "2026-12-01T10:00:00Z"),
                ("cube-cfop", "speedcubing", "CFOP", "", 0, "2026-11-01T10:00:00Z", "2026-11-01T10:00:00Z"),
            ],
        )
        con.executemany(
            """
            INSERT INTO subtopics (
                id, subject_id, topic_id, title, description, order_index, tier,
                outcomes_json, source_ids_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, '{}', '[]', ?, ?)
            """,
            [
                ("db-mvcc", "databases", "db-txn", "MVCC Basics", "", 0, "core", "2026-12-01T10:00:00Z", "2026-12-01T10:00:00Z"),
                ("db-isolation", "databases", "db-txn", "Isolation Levels", "", 1, "core", "2026-12-01T10:00:00Z", "2026-12-01T10:00:00Z"),
                ("cube-f2l", "speedcubing", "cube-cfop", "Intuitive F2L", "", 0, "core", "2026-11-01T10:00:00Z", "2026-11-01T10:00:00Z"),
            ],
        )
        # db-mvcc blocks db-isolation
        con.execute(
            "INSERT INTO subtopic_prerequisites (subtopic_id, prerequisite_id, position) VALUES (?, ?, 0)",
            ("db-isolation", "db-mvcc"),
        )
        # Progress: db-mvcc assessed & weak (1.5 < 3.0); cube-f2l assessed & weak (1.2 < 2.5)
        con.executemany(
            """
            INSERT INTO progress_subtopics (
                subtopic_id, subject_id, mastery, confidence, study_sessions, assessments,
                last_studied_at, last_assessed_at, archived, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
            """,
            [
                ("db-mvcc", "databases", 1.5, 0.5, 1, 2, "2026-12-20T10:00:00Z", "2026-12-20T10:00:00Z", "2026-12-20T10:00:00Z"),
                ("db-isolation", "databases", 0.0, 0.0, 0, 0, None, None, "2026-12-01T10:00:00Z"),
                ("cube-f2l", "speedcubing", 1.2, 0.3, 1, 1, "2026-12-02T10:00:00Z", "2026-12-02T10:00:00Z", "2026-12-02T10:00:00Z"),
            ],
        )
        # Sessions for activity timestamps (non-empty: include chat turns)
        con.executemany(
            """
            INSERT INTO sessions (id, subject_id, mode, status, started_at, updated_at, created_at)
            VALUES (?, ?, 'learn', 'closed', ?, ?, ?)
            """,
            [
                ("sess-db", "databases", "2026-12-20T09:00:00Z", "2026-12-20T10:00:00Z", "2026-12-20T09:00:00Z"),
                ("sess-cube", "speedcubing", "2026-12-02T09:00:00Z", "2026-12-02T10:00:00Z", "2026-12-02T09:00:00Z"),
            ],
        )
        con.executemany(
            """
            INSERT INTO session_turns (id, session_id, role, content, position, created_at)
            VALUES (?, ?, 'user', 'Study chat', 0, ?)
            """,
            [
                ("turn-db-1", "sess-db", "2026-12-20T09:05:00Z"),
                ("turn-cube-1", "sess-cube", "2026-12-02T09:05:00Z"),
            ],
        )
        # Flashcards: 2 overdue in databases, 5 overdue in speedcubing
        for i in range(2):
            con.execute(
                """
                INSERT INTO flashcards (id, subject_id, subtopic_id, front, back, due_at, archived, created_at, updated_at)
                VALUES (?, 'databases', 'db-mvcc', ?, ?, '2026-12-19T00:00:00Z', 0, '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z')
                """,
                (f"db-card-{i}", f"DB Q{i}", f"DB A{i}"),
            )
        for i in range(5):
            con.execute(
                """
                INSERT INTO flashcards (id, subject_id, subtopic_id, front, back, due_at, archived, created_at, updated_at)
                VALUES (?, 'speedcubing', 'cube-f2l', ?, ?, '2026-12-10T00:00:00Z', 0, '2026-11-01T00:00:00Z', '2026-11-01T00:00:00Z')
                """,
                (f"cube-card-{i}", f"Cube Q{i}", f"Cube A{i}"),
            )
        # Active Knowledge Pack for db-mvcc
        con.execute(
            """
            INSERT INTO knowledge_packs (
                pack_id, subject_id, subtopic_id, active_revision, latest_revision, status,
                created_at, updated_at
            ) VALUES ('pack-db-mvcc', 'databases', 'db-mvcc', 1, 1, 'active', '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z')
            """
        )
        con.execute(
            """
            INSERT INTO knowledge_pack_revisions (
                pack_id, revision, revision_id, subtopic_id, content_digest, status, data_json, created_at
            ) VALUES ('pack-db-mvcc', 1, 'rev-1', 'db-mvcc', 'abc123', 'active', '{}', '2026-12-01T00:00:00Z')
            """
        )
        con.commit()


def test_coach_signals_separates_urgent_goals_from_idle_hobby_nudges(temp_db_paths) -> None:
    db_path = temp_db_paths["workbench_db"]
    _seed_urgent_and_hobby_subjects(db_path)

    with closing(connect_db(db_path)) as con:
        signals = compute_coach_signals(con, now_iso="2026-12-22T12:00:00Z")

    priority_ids = [s["subject_id"] for s in signals["priority_candidates"]]
    nudge_ids = [s["subject_id"] for s in signals["nudge_candidates"]]
    assert priority_ids == ["databases"]
    assert nudge_ids == ["speedcubing"]

    db_sig = signals["priority_candidates"][0]
    assert db_sig["lane_hint"] == "priority"
    assert db_sig["overdue_flashcards"] == 2
    assert db_sig["days_to_deadline"] == 5
    assert db_sig["days_since_last_activity"] == 2
    assert db_sig["weak_subtopics"][0]["subtopic_id"] == "db-mvcc"
    assert db_sig["weak_subtopics"][0]["is_blocking"] is True
    assert db_sig["weak_subtopics"][0]["has_active_pack"] is True

    cube_sig = signals["nudge_candidates"][0]
    assert cube_sig["lane_hint"] == "nudge"
    assert cube_sig["overdue_flashcards"] == 5
    assert cube_sig["days_since_last_activity"] == 20
    assert cube_sig["cadence_gap_days"] == 13

    board = build_fallback_board(signals)
    assert all(item["subject_id"] == "databases" for item in board["priority_items"])
    assert all(item["subject_id"] == "speedcubing" for item in board["nudge_items"])
    assert len(board["priority_items"]) >= 1
    assert len(board["nudge_items"]) == 1


def test_recommendation_board_updates_single_row_in_place(temp_db_paths) -> None:
    db_path = temp_db_paths["workbench_db"]
    _seed_urgent_and_hobby_subjects(db_path)

    with closing(connect_db(db_path)) as con:
        empty = get_recommendation_board(con)
        assert empty["id"] == 1
        assert empty["priority_items"] == []
        assert empty["nudge_items"] == []

        save_recommendation_board(
            con,
            priority_items=[
                {
                    "id": "p1",
                    "subject_id": "databases",
                    "subject_title": "Databases",
                    "action": "revise",
                    "title": "Revise MVCC",
                    "reason": "Interview in 5 days",
                    "urgency": "high",
                }
            ],
            nudge_items=[],
            coach_note="First note",
            updated_at="2026-12-22T10:00:00Z",
        )
        save_recommendation_board(
            con,
            priority_items=[
                {
                    "id": "p2",
                    "subject_id": "databases",
                    "subject_title": "Databases",
                    "action": "flashcards",
                    "title": "Clear 2 due cards",
                    "reason": "Quick warm-up",
                    "urgency": "high",
                }
            ],
            nudge_items=[],
            coach_note="Updated note",
            updated_at="2026-12-22T12:00:00Z",
        )
        count = con.execute("SELECT COUNT(*) FROM recommendation_board").fetchone()[0]
        assert count == 1
        loaded = get_recommendation_board(con)
        assert [item["id"] for item in loaded["priority_items"]] == ["p2"]
        assert loaded["coach_note"] == "Updated note"
        assert loaded["updated_at"] == "2026-12-22T12:00:00Z"


class _FakeCoachModel(BaseChatModel):
    """Fake chat model that calls get_study_signals -> update_recommendation_board -> replies."""

    proposed_priority: list[dict[str, Any]] = Field(default_factory=list)
    proposed_nudge: list[dict[str, Any]] = Field(default_factory=list)
    proposed_note: str = "Updated for upcoming interview."
    reason: str = "Prioritized Databases interview over hobby."
    reply_text: str = "Done! Your Recommendation Board is updated."
    bound_tools: list[Any] = Field(default_factory=list)
    recorded_messages: list[list[BaseMessage]] = Field(default_factory=list)
    before_update: Callable[[], Awaitable[None]] | None = None
    repeat_update: bool = False
    stop_before_reply: bool = False
    compare: bool = False
    malformed_update: bool = False

    @property
    def _llm_type(self) -> str:
        return "fake-coach"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "_FakeCoachModel":
        return self.model_copy(update={"bound_tools": list(tools)})

    def _next_message(self, messages: list[BaseMessage]) -> AIMessage:
        self.recorded_messages.append(list(messages))
        turn_start = max(index for index, message in enumerate(messages) if isinstance(message, HumanMessage))
        tool_names = [
            getattr(m, "name", None) for m in messages[turn_start:] if isinstance(m, ToolMessage)
        ]
        signal_tool = "compare_study_options" if self.compare else "get_study_signals"
        if signal_tool not in tool_names:
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call-signals-1",
                        "name": signal_tool,
                        "args": {},
                    }
                ],
            )
        if tool_names.count("update_recommendation_board") < (2 if self.repeat_update else 1):
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call-board-1",
                        "name": "update_recommendation_board",
                        "args": {
                            "priority_items": self.proposed_priority,
                            "nudge_items": self.proposed_nudge,
                            "coach_note": [] if self.malformed_update else self.proposed_note,
                            "reason": self.reason,
                        },
                    }
                ],
            )
        if self.stop_before_reply:
            raise RuntimeError("Scripted provider failure after board save")
        return AIMessage(content=self.reply_text)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=self._next_message(messages))])

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ):
        msg = self._next_message(messages)
        if self.before_update and any(call["name"] == "update_recommendation_board" for call in msg.tool_calls):
            await self.before_update()
        chunk = AIMessageChunk(content=msg.content, tool_calls=msg.tool_calls)
        if run_manager and isinstance(msg.content, str) and msg.content:
            await run_manager.on_llm_new_token(
                msg.content,
                chunk=ChatGenerationChunk(message=chunk),
            )
        yield ChatGenerationChunk(message=chunk)


def _seed_provider(client: TestClient) -> None:
    resp = client.post(
        "/api/providers",
        json={
            "id": "fake-prov",
            "name": "Fake Provider",
            "kind": "openai",
            "base_url": "https://api.example.com/v1",
            "api_key": "sk-test",
            "default_model": "fake-model",
            "is_enabled": True,
        },
    )
    assert resp.status_code == 201, resp.text


def _make_settings(temp_db_paths: dict[str, Path]) -> Settings:
    return Settings(
        workbench_db_path=temp_db_paths["workbench_db"],
        checkpoints_db_path=temp_db_paths["checkpoints_db"],
        frontend_dist_dir=temp_db_paths["tmp_path"] / "no-dist",
        seed_from_env=False,
    )


def _seed_legacy_checkpoint(client: TestClient, app, db_path: Path, model: _FakeCoachModel, message: str):
    from app.runtime.coach_graph import COACH_THREAD_ID, build_coach_graph

    graph = build_coach_graph(app.state.checkpointer, db_path=db_path, model_resolver=lambda *args: model)
    config = {"configurable": {"thread_id": COACH_THREAD_ID}}
    client.portal.call(
        graph.ainvoke,
        {"messages": [HumanMessage(content=message)], "thread_id": COACH_THREAD_ID,
         "provider_id": "fake-prov", "model_id": "fake-model"},
        config,
    )


def test_coach_saves_replacement_before_final_without_review_or_plan(temp_db_paths):
    _seed_urgent_and_hobby_subjects(temp_db_paths["workbench_db"])
    model = _FakeCoachModel(proposed_note="Fresh Coach recommendation")
    app = create_app(_make_settings(temp_db_paths))
    app.state.model_factory = lambda *args, **kwargs: model
    with TestClient(app) as client:
        _seed_provider(client)
        original = client.post("/api/coach/refresh", json={"constraint_note": "Old board"}).json()["board"]
        response = client.post("/api/coach/stream", json={"message": "Clear today's recommendations"})
        events = _parse_sse(response.text)
        names = [name for name, _ in events]
        assert "final" in names, response.text
        assert "interrupt" not in names
        assert "progress" not in names
        result = dict(events)["final"]["board"]
        assert result["id"] == original["id"]
        assert result["revision"] == original["revision"] + 1
        assert result["priority_items"] == result["nudge_items"] == []
        assert result["coach_note"] == "Fresh Coach recommendation"
        assert client.get("/api/coach/board").json()["board"] == result


@pytest.mark.parametrize("malformed_update", [False, True])
def test_coach_multistep_progress_tracks_comparison_and_saved_board(temp_db_paths, malformed_update):
    _seed_urgent_and_hobby_subjects(temp_db_paths["workbench_db"])
    app = create_app(_make_settings(temp_db_paths))
    app.state.model_factory = lambda *args, **kwargs: _FakeCoachModel(compare=True, malformed_update=malformed_update)
    with TestClient(app) as client:
        _seed_provider(client)
        events = _parse_sse(client.post("/api/coach/stream", json={
            "message": "Compare my study options and then replace the board.",
        }).text)
        snapshots = [data for name, data in events if name == "progress"]
        assert [snapshot["revision"] for snapshot in snapshots] == [1, 2, 3]
        assert [task["status"] for task in snapshots[-1]["tasks"]] == [
            "completed", "blocked" if malformed_update else "completed",
        ]
        assert snapshots[-1]["owner"]["kind"] == "coach"
        board = client.get("/api/coach/board").json()["board"]
        assert board == dict(events)["final"]["board"]
        assert board["revision"] == (0 if malformed_update else 1)


def test_manual_edit_fences_inflight_coach_write(temp_db_paths):
    _seed_urgent_and_hobby_subjects(temp_db_paths["workbench_db"])
    app = create_app(_make_settings(temp_db_paths))
    with TestClient(app) as client:
        _seed_provider(client)
        original = client.get("/api/coach/board").json()["board"]

        async def edit():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as other:
                result = await other.put("/api/coach/board", json={
                    "coach_note": "My newer manual edit", "expected_revision": original["revision"],
                })
            assert result.status_code == 200

        app.state.model_factory = lambda *args, **kwargs: _FakeCoachModel(before_update=edit)
        events = _parse_sse(client.post("/api/coach/stream", json={"message": "Update my board"}).text)
        assert any(name == "tool:end" and data["name"] == "update_recommendation_board"
                   and data["output"]["code"] == "STALE_BOARD" for name, data in events)
        board = client.get("/api/coach/board").json()["board"]
        assert board["coach_note"] == "My newer manual edit"
        assert board["revision"] == original["revision"] + 1
        assert dict(events)["final"]["board"] == board
        assert client.put("/api/coach/board", json={
            "coach_note": "Stale manual edit", "expected_revision": original["revision"],
        }).status_code == 409


def test_coach_resumes_after_save_and_repeated_operation_keeps_one_revision(temp_db_paths):
    _seed_urgent_and_hobby_subjects(temp_db_paths["workbench_db"])
    app = create_app(_make_settings(temp_db_paths))
    scripted = _FakeCoachModel(stop_before_reply=True, repeat_update=True)
    app.state.model_factory = lambda *args, **kwargs: scripted
    with TestClient(app) as client:
        _seed_provider(client)
        before = client.get("/api/coach/board").json()["board"]
        events = _parse_sse(client.post("/api/coach/stream", json={"message": "Update once"}).text)
        assert "error" in dict(events)
        receipts = [data["output"] for name, data in events
                    if name == "tool:end" and data["name"] == "update_recommendation_board"]
        assert len(receipts) == 2 and receipts[0] == receipts[1] and receipts[0]["committed"]
        saved = client.get("/api/coach/board").json()["board"]
        assert saved["revision"] == before["revision"] + 1
        assert client.get("/api/coach/history").json()["can_resume_checkpoint"]
        scripted.stop_before_reply = False
        resumed = _parse_sse(client.post("/api/coach/resume", json={"resume_checkpoint": True}).text)
        assert dict(resumed)["final"]["board"] == saved
        assert client.get("/api/coach/board").json()["board"] == saved
        history = client.get("/api/coach/history").json()
        assert len([msg for msg in history["messages"] if msg["role"] == "event"]) == 1


def test_coach_board_rest_get_refresh_and_put_in_place(temp_db_paths) -> None:
    db_path = temp_db_paths["workbench_db"]
    _seed_urgent_and_hobby_subjects(db_path)

    app = create_app(_make_settings(temp_db_paths))
    with TestClient(app) as client:
        # Initially empty board, signals populated
        res = client.get("/api/coach/board")
        assert res.status_code == 200
        payload = res.json()
        assert payload["board"]["priority_items"] == []
        assert [s["subject_id"] for s in payload["signals"]["priority_candidates"]] == ["databases"]
        assert [s["subject_id"] for s in payload["signals"]["nudge_candidates"]] == ["speedcubing"]

        # Deterministic refresh populates singleton board without needing any LLM provider
        refreshed = client.post("/api/coach/refresh", json={"constraint_note": "Short 20m focus"})
        assert refreshed.status_code == 200
        r_data = refreshed.json()
        assert all(i["subject_id"] == "databases" for i in r_data["board"]["priority_items"])
        assert all(i["subject_id"] == "speedcubing" for i in r_data["board"]["nudge_items"])
        assert r_data["board"]["coach_note"] == "Short 20m focus"

        # Manual PUT edits in place
        manual = client.put(
            "/api/coach/board",
            json={
                "priority_items": [
                    {
                        "id": "manual-1",
                        "subject_id": "databases",
                        "subject_title": "Databases",
                        "subtopic_id": "db-mvcc",
                        "action": "interview",
                        "title": "Drill MVCC",
                        "reason": "Interview loop soon",
                        "urgency": "high",
                    }
                ],
                "nudge_items": [],
                "coach_note": "Manual override",
            },
        )
        assert manual.status_code == 200
        assert [i["id"] for i in manual.json()["board"]["priority_items"]] == ["manual-1"]
        assert manual.json()["board"]["coach_note"] == "Manual override"

        with closing(connect_db(db_path)) as con:
            assert con.execute("SELECT COUNT(*) FROM recommendation_board").fetchone()[0] == 1


def test_coach_stream_interrupt_and_resume_commits_in_place(temp_db_paths) -> None:
    db_path = temp_db_paths["workbench_db"]
    _seed_urgent_and_hobby_subjects(db_path)

    fake_model = _FakeCoachModel(
        proposed_priority=[
            {
                "id": "coach-p1",
                "subject_id": "databases",
                "subject_title": "Databases",
                "subtopic_id": "db-mvcc",
                "action": "revise",
                "title": "Revise MVCC read views",
                "reason": "Interview is in 5 days",
                "urgency": "high",
                "estimated_minutes": 25,
            }
        ],
        proposed_nudge=[
            {
                "id": "coach-n1",
                "subject_id": "speedcubing",
                "subject_title": "Speedcubing",
                "action": "flashcards",
                "title": "Easy 5m CFOP refresh",
                "reason": "Been a while",
                "urgency": "low",
                "estimated_minutes": 5,
            }
        ],
        proposed_note="Keep today light — focus on MVCC only.",
        reason="Shifted board for upcoming backend interview.",
    )

    app = create_app(_make_settings(temp_db_paths))
    app.state.model_factory = lambda provider, model_id, session_id=None: fake_model

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_legacy_checkpoint(client, app, db_path, fake_model, "I have a DB interview soon, keep today light.")
        hist = client.get("/api/coach/history")
        assert hist.status_code == 200
        pending = hist.json()["pending_interrupt"]
        intr_payload = pending["payload"]
        assert intr_payload["kind"] == "recommendation_board_update"
        assert "type" not in intr_payload
        assert intr_payload["proposed_board"]["priority_items"][0]["id"] == "coach-p1"
        assert intr_payload["current_board"]["priority_items"] == []

        # Starting another message while interrupted returns 409 PENDING_INTERRUPT
        conflict = client.post("/api/coach/stream", json={"message": "Another msg"})
        assert conflict.status_code == 409
        assert conflict.json()["error"]["code"] == "PENDING_INTERRUPT"

        # History endpoint exposes pending interrupt
        hist = client.get("/api/coach/history")
        assert hist.status_code == 200
        assert hist.json()["has_pending_interrupt"] is True
        assert hist.json()["thread_id"] == "coach-board"

        # Board has NOT changed before approval
        before = client.get("/api/coach/board").json()["board"]
        assert before["priority_items"] == []

        # Resume with edit override -> commits modified board in place
        resume_resp = client.post(
            "/api/coach/resume",
            json={
                "interrupt_id": pending["interrupt_id"],
                "value": {
                    "decision": "edit",
                    "priority_items": intr_payload["proposed_board"]["priority_items"],
                    "nudge_items": [],
                    "coach_note": "Approved with nudges cleared for today.",
                }
            },
        )
        assert resume_resp.status_code == 200
        resume_events = _parse_sse(resume_resp.text)
        assert "interrupt" not in [name for name, _ in resume_events]
        assert dict(resume_events)["done"]["interrupted"] is False
        tokens = "".join(data["text"] for name, data in resume_events if name == "token")
        assert "Recommendation Board is updated" in tokens

        after = client.get("/api/coach/board").json()["board"]
        assert [i["id"] for i in after["priority_items"]] == ["coach-p1"]
        assert after["nudge_items"] == []
        assert after["coach_note"] == "Approved with nudges cleared for today."
        assert client.post("/api/coach/resume", json={"value": "approve"}).status_code == 409
        fresh = client.post("/api/coach/stream", json={"message": "Update again"})
        assert dict(_parse_sse(fresh.text))["final"]["board"]["revision"] == after["revision"] + 1


def test_coach_stream_reject_preserves_previous_board(temp_db_paths) -> None:
    db_path = temp_db_paths["workbench_db"]
    _seed_urgent_and_hobby_subjects(db_path)

    fake_model = _FakeCoachModel(
        proposed_priority=[
            {
                "id": "should-not-commit",
                "subject_id": "databases",
                "subject_title": "Databases",
                "action": "learn",
                "title": "New item",
                "reason": "Proposed",
                "urgency": "high",
            }
        ],
        proposed_nudge=[],
        proposed_note="Should not save",
    )

    app = create_app(_make_settings(temp_db_paths))
    app.state.model_factory = lambda provider, model_id, session_id=None: fake_model

    with TestClient(app) as client:
        _seed_provider(client)
        client.post("/api/coach/refresh", json={"constraint_note": "Keep me"})
        original = client.get("/api/coach/board").json()["board"]

        _seed_legacy_checkpoint(client, app, db_path, fake_model, "Replan everything")
        assert client.post("/api/coach/resume", json={}).status_code == 422

        resume_resp = client.post("/api/coach/resume", json={"value": {"decision": "reject"}})
        assert resume_resp.status_code == 200
        assert dict(_parse_sse(resume_resp.text))["done"]["interrupted"] is False

        after = client.get("/api/coach/board").json()["board"]
        assert after["priority_items"] == original["priority_items"]
        assert after["nudge_items"] == original["nudge_items"]
        assert after["coach_note"] == "Keep me"


def test_legacy_approval_cannot_overwrite_an_edit_made_while_waiting(temp_db_paths):
    db_path = temp_db_paths["workbench_db"]
    with closing(connect_db(db_path)) as con, con:
        for version, name, sql in MIGRATIONS:
            if version > 18:
                break
            con.executescript(sql)
            con.execute("INSERT INTO schema_migrations VALUES (?, ?, ?)", (version, name, "2026-01-01T00:00:00Z"))
        con.execute(
            "INSERT INTO recommendation_board (id, coach_note, updated_at) VALUES (1, ?, ?)",
            ("Pre-upgrade board", "2026-01-01T00:00:00Z"),
        )
    app = create_app(_make_settings(temp_db_paths))
    model = _FakeCoachModel()
    app.state.model_factory = lambda *args, **kwargs: model
    with TestClient(app) as client:
        _seed_provider(client)
        migrated = client.get("/api/coach/board").json()["board"]
        assert migrated["revision"] == 1 and migrated["coach_note"] == "Pre-upgrade board"
        _seed_legacy_checkpoint(client, app, db_path, model, "Update my board")
        pending = client.get("/api/coach/history").json()["pending_interrupt"]
        assert client.post("/api/coach/resume", json={
            "interrupt_id": "older-interrupt", "value": "approve",
        }).status_code == 409
        assert client.post("/api/coach/resume", json={
            "interrupt_id": pending["interrupt_id"], "value": {"decision": "edit", "priority_items": None},
        }).status_code == 422
        newer = client.put("/api/coach/board", json={
            "coach_note": "Newer", "expected_revision": migrated["revision"],
        }).json()["board"]
        events = _parse_sse(client.post("/api/coach/resume", json={
            "interrupt_id": pending["interrupt_id"], "value": "approve",
        }).text)
        assert dict(events)["final"]["board"] == newer
        assert not client.get("/api/coach/history").json()["has_pending_interrupt"]
        assert client.get("/api/coach/board").json()["board"] == newer


def test_coach_signals_pack_date_only_expiry_and_mixed_tz_tiebreak(temp_db_paths) -> None:
    from datetime import date
    from app.domain.coach_signals import _latest_activity_by_subject, compute_coach_signals
    from app.domain.knowledge_packs import is_pack_expired

    db_path = temp_db_paths["workbench_db"]
    _seed_urgent_and_hobby_subjects(db_path)

    with closing(connect_db(db_path)) as con:
        with con:
            # Update existing active pack for db-mvcc to expire TODAY (date-only "2026-12-22"):
            # per is_pack_expired, date-only valid_until == today is NOT expired.
            con.execute(
                "UPDATE knowledge_pack_revisions SET valid_until = '2026-12-22' WHERE pack_id = 'pack-db-mvcc'"
            )
            # Mixed-timezone activity: 2026-12-20T15:00:00+05:30 == 09:30Z (earlier than 10:00Z!)
            con.execute(
                "DELETE FROM notes WHERE subject_id = 'databases'"
            )
            con.execute(
                """
                INSERT INTO notes (id, subject_id, subtopic_id, title, content_markdown, created_at, updated_at)
                VALUES ('n-tz', 'databases', 'db-mvcc', 'TZ Note', 'body', '2026-12-01T00:00:00Z', '2026-12-20T15:00:00+05:30')
                """
            )
            con.execute(
                "UPDATE sessions SET updated_at = '2026-12-20T10:00:00Z' WHERE subject_id = 'databases'"
            )

        assert is_pack_expired("2026-12-22", today=date(2026, 12, 22)) is False
        assert is_pack_expired("2026-12-21", today=date(2026, 12, 22)) is True

        signals = compute_coach_signals(con, now_iso="2026-12-22T12:00:00Z")
        db_sig = next(s for s in signals["subjects"] if s["subject_id"] == "databases")
        mvcc_item = next(w for w in db_sig["weak_subtopics"] if w["subtopic_id"] == "db-mvcc")
        assert mvcc_item["has_active_pack"] is True

        latest = _latest_activity_by_subject(con)
        assert latest["databases"] == "2026-12-20T10:00:00Z"


def test_coach_stream_rejects_concurrent_run_with_409(temp_db_paths) -> None:
    db_path = temp_db_paths["workbench_db"]
    _seed_urgent_and_hobby_subjects(db_path)

    app = create_app(_make_settings(temp_db_paths))
    with TestClient(app) as client:
        _seed_provider(client)
        app.state.coach_run_active = True
        try:
            resp = client.post("/api/coach/stream", json={"message": "Concurrent ping"})
            assert resp.status_code == 409
            assert resp.json()["error"]["code"] == "RUN_ALREADY_ACTIVE"
        finally:
            app.state.coach_run_active = False


def test_coach_reset_clears_chat_history_without_clearing_board(temp_db_paths) -> None:
    db_path = temp_db_paths["workbench_db"]
    _seed_urgent_and_hobby_subjects(db_path)

    fake_model = _FakeCoachModel(
        proposed_priority=[
            {
                "id": "pri-reset-1",
                "subject_id": "databases",
                "subject_title": "Databases",
                "action": "revise",
                "title": "Keep MVCC warm",
                "reason": "Interview soon",
                "urgency": "high",
            }
        ],
        proposed_note="Kept across chat reset.",
        reply_text="Let's focus on **Databases** today.",
    )
    app = create_app(_make_settings(temp_db_paths))
    with TestClient(app) as client:
        _seed_provider(client)
        app.state.model_factory = lambda provider, model_id, session_id=None: fake_model

        resp = client.post("/api/coach/stream", json={"message": "Quick check-in"})
        assert "final" in dict(_parse_sse(resp.text))

        hist_before = client.get("/api/coach/history").json()
        roles = [m["role"] for m in hist_before["messages"]]
        assert "user" in roles
        assert "event" in roles
        assert "assistant" in roles
        event_msg = next(m for m in hist_before["messages"] if m["role"] == "event")
        assert event_msg["event_kind"] == "accepted"
        assert "Recommendation Board saved" in event_msg["content"]
        ai_msg = next(m for m in hist_before["messages"] if m["role"] == "assistant")
        assert ai_msg["tool_calls"]

        # Reset clears chat & history while keeping the active board intact
        reset_resp = client.post("/api/coach/reset")
        assert reset_resp.status_code == 200
        assert reset_resp.json()["messages"] == []

        hist_after = client.get("/api/coach/history").json()
        assert hist_after["messages"] == []
        assert hist_after["has_pending_interrupt"] is False

        board_after = client.get("/api/coach/board").json()["board"]
        assert board_after["coach_note"] == "Kept across chat reset."



