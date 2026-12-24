"""HTTP/SSE tests for live study reuse, Learn opener, controls, and bounded time."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from pydantic import Field

from app.db import connect_db, set_utc_clock, utc_now_iso
from app.features.live_study.session_policy import (
    SessionMutation,
    mutate_session_row,
    record_tutor_reply_visible,
)
from app.domain.knowledge_packs import commit_research_batch
from app.main import create_app


@pytest.fixture(autouse=True)
def _reset_clock():
    yield
    set_utc_clock(None)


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


class _Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 22, 10, 0, 0, tzinfo=timezone.utc)

    def iso(self) -> str:
        return self.now.isoformat().replace("+00:00", "Z")

    def advance(self, seconds: float) -> str:
        self.now += timedelta(seconds=seconds)
        return self.iso()


class _ClockModel(BaseChatModel):
    reply_text: str = "Here is the grounded explanation from your Knowledge Pack."
    clock: Any = None
    advance_seconds: float = 0.0
    recorded_messages: list[list[BaseMessage]] = Field(default_factory=list)
    started_event: Any = None
    release_event: Any = None
    model_config = {"arbitrary_types_allowed": True}

    @property
    def _llm_type(self) -> str:
        return "clock-study"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "_ClockModel":
        return self.model_copy(update={"recorded_messages": self.recorded_messages})

    def _advance(self) -> None:
        if self.clock is not None and self.advance_seconds > 0:
            self.clock.advance(self.advance_seconds)

    @staticmethod
    def _is_sidecar(messages: list[BaseMessage]) -> bool:
        return bool(messages) and "live verification sidecar" in str(messages[0].content)

    @staticmethod
    def _sidecar_reply() -> AIMessage:
        return AIMessage(
            content=json.dumps(
                {
                    "status": "verified",
                    "note": "Grounded.",
                    "claim_id": None,
                    "source_ids": [],
                    "locator": None,
                    "pointer": None,
                }
            )
        )

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        if self._is_sidecar(messages):
            return ChatResult(generations=[ChatGeneration(message=self._sidecar_reply())])
        self.recorded_messages.append(list(messages))
        self._advance()
        return ChatResult(
            generations=[ChatGeneration(message=AIMessage(content=self.reply_text))]
        )

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        if self._is_sidecar(messages):
            return ChatResult(generations=[ChatGeneration(message=self._sidecar_reply())])
        if self.started_event is not None:
            self.started_event.set()
        if self.release_event is not None:
            await self.release_event.wait()
        self.recorded_messages.append(list(messages))
        self._advance()
        return ChatResult(
            generations=[ChatGeneration(message=AIMessage(content=self.reply_text))]
        )

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        if self._is_sidecar(messages):
            yield ChatGenerationChunk(message=AIMessageChunk(content=self._sidecar_reply().content))
            return
        if self.started_event is not None:
            self.started_event.set()
        if self.release_event is not None:
            await self.release_event.wait()
        self.recorded_messages.append(list(messages))
        self._advance()
        yield ChatGenerationChunk(message=AIMessageChunk(content=self.reply_text))


def _seed_provider(client: TestClient) -> None:
    if client.get("/api/providers/openai").status_code == 404:
        assert (
            client.post(
                "/api/providers",
                json={
                    "id": "openai",
                    "name": "OpenAI",
                    "kind": "openai",
                    "api_key": "sk-test-live-study",
                    "default_model": "gpt-4o-mini",
                    "is_enabled": True,
                },
            ).status_code
            == 201
        )


def _seed_subject(client: TestClient) -> None:
    if client.get("/api/subjects/db").status_code != 404:
        return
    assert client.post("/api/subjects", json={"id": "db", "title": "Databases"}).status_code == 201
    assert (
        client.post(
            "/api/curriculum/topics",
            json={"id": "db.tx", "subject_id": "db", "title": "Transactions"},
        ).status_code
        == 201
    )
    for sid, title in (("db.mvcc", "MVCC Isolation"), ("db.locks", "Locking")):
        assert (
            client.post(
                "/api/curriculum/subtopics",
                json={
                    "id": sid,
                    "subject_id": "db",
                    "topic_id": "db.tx",
                    "title": title,
                },
            ).status_code
            == 201
        )


def _seed_active_pack(db_path: Path, subtopic_id: str = "db.mvcc") -> None:
    now = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute(
                """
                INSERT OR IGNORE INTO sources (id, authority_type, evidence_quality, status, title, url, created_at, updated_at)
                VALUES ('src-db', 'primary_documentation', 'primary', 'active', 'DB Docs', 'https://example.test/db', ?, ?)
                """,
                (now, now),
            )
            con.execute(
                "INSERT OR IGNORE INTO source_subjects (source_id, subject_id, position) VALUES ('src-db', 'db', 0)"
            )
            commit_research_batch(
                con,
                "db",
                packs=[
                    {
                        "pack_id": f"pack-{subtopic_id}",
                        "subtopic_id": subtopic_id,
                        "title": "Databases",
                        "version_scope": "basics",
                        "outcomes": {"core": "Explain it"},
                        "sources": ["src-db"],
                        "claims": [
                            {
                                "claim_id": "c1",
                                "statement": "MVCC keeps versions for readers.",
                                "claim_type": "mechanism",
                                "source_ids": ["src-db"],
                                "locators": [{"source_id": "src-db", "section": "1"}],
                            }
                        ],
                        "misconceptions": [],
                    }
                ],
                author="test",
            )


def _create_learn_session(client: TestClient, targets: list[str]) -> httpx.Response:
    return client.post(
        "/api/sessions",
        json={
            "subject_id": "db",
            "mode": "learn",
            "targets": targets,
            "provider_id": "openai",
            "model_id": "gpt-4o-mini",
        },
    )


def test_learn_reuses_active_and_paused_session_then_closed_starts_new(
    temp_db_paths: dict[str, Path],
) -> None:
    with TestClient(create_app()) as client:
        _seed_provider(client)
        _seed_subject(client)
        _seed_active_pack(temp_db_paths["workbench_db"])
        _seed_active_pack(temp_db_paths["workbench_db"], subtopic_id="db.locks")

        first = _create_learn_session(client, ["db.mvcc"])
        assert first.status_code == 201, first.text
        sid = first.json()["id"]

        active_reuse = _create_learn_session(client, ["db.mvcc"])
        assert active_reuse.status_code == 200, active_reuse.text
        assert active_reuse.json()["id"] == sid
        assert len(client.get("/api/sessions?subject_id=db").json()) == 1

        paused = client.post(f"/api/sessions/{sid}/pause")
        assert paused.status_code == 200
        paused_reuse = _create_learn_session(client, ["db.mvcc"])
        assert paused_reuse.status_code == 200
        assert paused_reuse.json()["id"] == sid
        assert paused_reuse.json()["status"] == "paused"

        other_target = _create_learn_session(client, ["db.locks"])
        assert other_target.status_code == 201
        assert other_target.json()["id"] != sid

        assert client.post(f"/api/sessions/{sid}/close").status_code == 200
        new_after_close = _create_learn_session(client, ["db.mvcc"])
        assert new_after_close.status_code == 201
        assert new_after_close.json()["id"] != sid
        closed_row = next(
            row
            for row in client.get("/api/sessions?subject_id=db").json()
            if row["id"] == sid
        )
        assert closed_row["status"] == "closed"
        assert client.get(f"/api/sessions/{sid}/turns").json()["session_status"] == "closed"


def test_learn_opener_streams_once_without_learner_placeholder(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    model = _ClockModel()
    app.state.model_factory = lambda provider, model_id, session_id=None: model

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject(client)
        _seed_active_pack(temp_db_paths["workbench_db"])

        sid = _create_learn_session(client, ["db.mvcc"]).json()["id"]
        opener = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "opener": True},
        )
        assert opener.status_code == 200, opener.text
        events = _parse_sse(opener.text)
        assert any(name == "final" for name, _ in events)
        assert any(name == "done" for name, _ in events)
        final_turn = next(data for name, data in events if name == "final")["turn"]
        assert final_turn["role"] == "assistant"
        assert model.recorded_messages
        system_prompt = str(model.recorded_messages[0][0].content)
        assert "Deterministic Topic Context" in system_prompt
        assert "Knowledge Pack" in system_prompt

        turns = client.get(f"/api/sessions/{sid}/turns").json()
        assert len(turns["turns"]) == 1
        assert turns["turns"][0]["role"] == "assistant"
        assert all(turn["role"] != "user" for turn in turns["turns"])

        second = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "opener": True},
        )
        assert second.status_code == 409
        assert second.json()["error"]["code"] == "OPENER_ALREADY_STARTED"
        assert len(client.get(f"/api/sessions/{sid}/turns").json()["turns"]) == 1
        assert len(model.recorded_messages) == 1

        # Reopening/reconnecting only reads persisted turns; no new turn or opener.
        assert client.get(f"/api/sessions/{sid}").json()["status"] == "active"
        assert len(client.get(f"/api/sessions/{sid}/turns").json()["turns"]) == 1


def test_study_time_excludes_model_wait_is_capped_and_preserves_allowance(
    temp_db_paths: dict[str, Path],
) -> None:
    clock = _Clock()
    set_utc_clock(clock.iso)
    app = create_app()
    model = _ClockModel(clock=clock, advance_seconds=60.0)
    app.state.model_factory = lambda provider, model_id, session_id=None: model

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject(client)
        _seed_active_pack(temp_db_paths["workbench_db"])

        sid = _create_learn_session(client, ["db.mvcc"]).json()["id"]
        # Model wait is 60s; reply becomes visible at 10:01 and only then starts credit.
        opener = client.post("/api/chat/stream", json={"session_id": sid, "opener": True})
        assert opener.status_code == 200
        assert client.get(f"/api/sessions/{sid}").json()["active_seconds"] == 0.0

        clock.advance(120)
        live = client.get(f"/api/sessions/{sid}").json()
        assert live["active_seconds"] == 120.0
        assert live["active_interval_started_at"] is not None
        assert live["active_interval_remaining_seconds"] == 180.0

        paused = client.post(f"/api/sessions/{sid}/pause")
        assert paused.status_code == 200
        assert paused.json()["active_seconds"] == 120.0
        assert paused.json()["active_interval_started_at"] is None
        assert paused.json()["active_interval_remaining_seconds"] == 180.0

        # One hour of idle gap while paused does not accrue or backfill.
        clock.advance(3600)
        assert client.get(f"/api/sessions/{sid}").json()["active_seconds"] == 120.0

        resumed = client.post(f"/api/sessions/{sid}/resume")
        assert resumed.status_code == 200
        assert resumed.json()["active_seconds"] == 120.0
        clock.advance(60)
        after_resume = client.get(f"/api/sessions/{sid}").json()
        assert after_resume["active_seconds"] == 180.0
        assert after_resume["active_interval_remaining_seconds"] == 120.0

        # Learner action stops credit at 180 + 30 + 60; model wait is excluded.
        clock.advance(30)
        turn_resp = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": "Give me an example"},
        )
        assert turn_resp.status_code == 200
        # Resumed allowance credited 30 more (total 210); 60s model wait is not credited.
        assert client.get(f"/api/sessions/{sid}").json()["active_seconds"] == 210.0

        clock.advance(1000)
        capped = client.get(f"/api/sessions/{sid}").json()
        assert capped["active_seconds"] == 510.0
        assert capped["active_interval_remaining_seconds"] == 0.0
        assert capped["active_interval_started_at"] is None

        # End flush preserves the bounded total and closes permanently.
        ended = client.post(f"/api/sessions/{sid}/close")
        assert ended.status_code == 200
        assert ended.json()["status"] == "closed"
        assert ended.json()["active_seconds"] == 510.0


@pytest.mark.asyncio
async def test_stop_reply_cancels_generation_without_ending_session(
    temp_db_paths: dict[str, Path],
) -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    app = create_app()
    model = _ClockModel(started_event=started, release_event=release)
    app.state.model_factory = lambda provider, model_id, session_id=None: model

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            assert (
                await client.post(
                    "/api/providers",
                    json={
                        "id": "openai",
                        "name": "OpenAI",
                        "kind": "openai",
                        "api_key": "sk-test",
                        "default_model": "gpt-4o-mini",
                        "is_enabled": True,
                    },
                )
            ).status_code == 201
            assert (await client.post("/api/subjects", json={"id": "db", "title": "DB"})).status_code == 201
            await client.post(
                "/api/curriculum/topics",
                json={"id": "db.tx", "subject_id": "db", "title": "Tx"},
            )
            await client.post(
                "/api/curriculum/subtopics",
                json={"id": "db.mvcc", "subject_id": "db", "topic_id": "db.tx", "title": "MVCC"},
            )
            _seed_active_pack(temp_db_paths["workbench_db"])
            sid = (
                await client.post(
                    "/api/sessions",
                    json={
                        "subject_id": "db",
                        "mode": "learn",
                        "targets": ["db.mvcc"],
                        "provider_id": "openai",
                        "model_id": "gpt-4o-mini",
                    },
                )
            ).json()["id"]

            stream_task = asyncio.create_task(
                client.post("/api/chat/stream", json={"session_id": sid, "opener": True})
            )
            await asyncio.wait_for(started.wait(), timeout=5.0)
            stop_resp = await client.post(f"/api/sessions/{sid}/stop")
            assert stop_resp.status_code == 200, stop_resp.text
            stop_body = stop_resp.json()
            assert stop_body["stopped"] is True
            assert stop_body["session_status"] == "active"
            await asyncio.wait_for(stream_task, timeout=5.0)
            release.set()

            after_stop = (await client.get(f"/api/sessions/{sid}")).json()
            assert after_stop["status"] == "active"
            assert after_stop["ended_at"] is None
            assert after_stop["closed_at"] is None
            turns = (await client.get(f"/api/sessions/{sid}/turns")).json()
            assert turns["session_status"] == "active"
            assert turns["turns"][-1]["metadata"]["aborted"] is True

            # Session remains usable after Stop reply; End closes permanently.
            ended = await client.post(f"/api/sessions/{sid}/close")
            assert ended.status_code == 200
            assert ended.json()["status"] == "closed"
            assert ended.json()["ended_at"] is not None
            closed_stream = await client.post(
                "/api/chat/stream",
                json={"session_id": sid, "message": "Can I still talk?"},
            )
            assert closed_stream.status_code == 409
            assert closed_stream.json()["error"]["code"] == "SESSION_CLOSED"


def test_paused_reply_visibility_preserves_preserved_allowance(
    temp_db_paths: dict[str, Path],
) -> None:
    clock = _Clock()
    set_utc_clock(clock.iso)
    app = create_app()
    model = _ClockModel(clock=clock, advance_seconds=0.0)
    app.state.model_factory = lambda provider, model_id, session_id=None: model
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject(client)
        _seed_active_pack(temp_db_paths["workbench_db"])
        sid = _create_learn_session(client, ["db.mvcc"]).json()["id"]
        opener = client.post("/api/chat/stream", json={"session_id": sid, "opener": True})
        assert opener.status_code == 200

        clock.advance(120)
        paused = client.post(f"/api/sessions/{sid}/pause")
        assert paused.status_code == 200
        assert paused.json()["active_interval_remaining_seconds"] == 180.0

        # A reply finishing after Pause must not re-arm the remaining allowance at the full cap.
        record_tutor_reply_visible(
            temp_db_paths["workbench_db"], sid, at_iso=clock.iso()
        )
        clock.advance(3600)
        current = client.get(f"/api/sessions/{sid}").json()
        assert current["status"] == "paused"
        assert current["active_seconds"] == 120.0
        assert current["active_interval_remaining_seconds"] == 180.0


def test_concurrent_session_mutations_preserve_each_other_fields(
    temp_db_paths: dict[str, Path],
) -> None:
    import threading

    app = create_app()
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject(client)
        _seed_active_pack(temp_db_paths["workbench_db"])
        sid = _create_learn_session(client, ["db.mvcc"]).json()["id"]

    barrier = threading.Barrier(6)

    def write_key(index: int) -> None:
        barrier.wait()

        def mutate(data: dict[str, Any], _row: Any, _con: Any) -> SessionMutation:
            data[f"key-{index}"] = index
            return SessionMutation()

        mutate_session_row(
            temp_db_paths["workbench_db"],
            sid,
            mutate,
        )

    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(write_key, range(6)))

    with closing(connect_db(temp_db_paths["workbench_db"])) as con:
        row = con.execute("SELECT data_json FROM sessions WHERE id = ?", (sid,)).fetchone()
    data = json.loads(row["data_json"])
    for index in range(6):
        assert data[f"key-{index}"] == index
