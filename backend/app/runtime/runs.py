
"""In-process background SessionRun registry with replayable SSE fan-out."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import closing
from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Any
import uuid

from app.db import connect_db, dump_json, load_json
from app.errors import ApiProblem
from app.features.live_study.session_policy import (
    close_credit,
    pause_credit,
    resume_credit,
)
from app.runtime.streaming import format_sse


def utc_now_iso() -> str:
    from app.db import utc_now_iso as current_now_iso

    return current_now_iso()


def _parse_sse_frame(frame: str) -> tuple[str, dict[str, Any] | None]:
    event_name = ""
    data_lines: list[str] = []
    for line in frame.splitlines():
        if line.startswith("event:"):
            event_name = line[len("event:") :].strip()
        elif line.startswith("data:"):
            data_lines.append(line[len("data:") :].strip())
    if not event_name or not data_lines:
        return event_name, None
    try:
        parsed = json.loads("\n".join(data_lines))
    except json.JSONDecodeError:
        return event_name, None
    return event_name, parsed if isinstance(parsed, dict) else None


def _update_session_status(
    db_path: Path,
    session_id: str,
    target_status: str,
    *,
    only_from: set[str] | None = None,
    close: bool = False,
) -> str | None:
    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            row = con.execute(
                "SELECT status, active_seconds, data_json FROM sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
            if row is None:
                return None
            current = str(row["status"])
            if only_from is not None and current not in only_from:
                return current
            raw_data = load_json(row["data_json"], {})
            data = raw_data if isinstance(raw_data, dict) else {}
            stored = float(row["active_seconds"] or 0.0)
            if close:
                stored = close_credit(data, stored, status=current, now_iso=now_iso)
            elif target_status == "paused":
                if current == "active":
                    stored = pause_credit(data, stored, now_iso=now_iso)
            elif target_status == "active" and current == "paused":
                resume_credit(data, now_iso=now_iso)
            if close:
                con.execute(
                    """
                    UPDATE sessions
                    SET status = ?, ended_at = COALESCE(ended_at, ?), closed_at = ?,
                        active_seconds = ?, data_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (target_status, now_iso, now_iso, round(stored, 1), dump_json(data), now_iso, session_id),
                )
            else:
                con.execute(
                    """
                    UPDATE sessions
                    SET status = ?, active_seconds = ?, data_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (target_status, round(stored, 1), dump_json(data), now_iso, session_id),
                )
            return target_status


def _get_session_status(db_path: Path, session_id: str) -> str:
    with closing(connect_db(db_path)) as con:
        row = con.execute(
            "SELECT status FROM sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
    return str(row["status"]) if row is not None else "unknown"


@dataclass
class SessionRun:
    """State and SSE event buffer for a single detached session agent run."""

    run_id: str
    session_id: str
    thread_id: str
    mode: str
    provider_id: str | None
    model_id: str | None
    started_at: str
    status: str = "running"
    finished_at: str | None = None
    current_stage: dict[str, Any] | None = None
    stages: list[dict[str, Any]] = field(default_factory=list)
    _stage_index_by_key: dict[str, int] = field(default_factory=dict)
    events: list[str] = field(default_factory=list)
    subscribers: set[asyncio.Queue[str | None]] = field(default_factory=set)
    task: asyncio.Task[None] | None = None
    turn_done: bool = False
    stop_requested: bool = False
    _closed: bool = False

    def record_stage(self, payload: dict[str, Any]) -> None:
        stage_key = str(payload.get("stage") or "").strip()
        if not stage_key:
            return
        record: dict[str, Any] = {
            "stage": stage_key,
            "label": str(payload.get("label") or stage_key),
            "status": str(payload.get("status") or "running"),
            "timestamp": str(payload.get("timestamp") or utc_now_iso()),
        }
        if payload.get("detail") is not None:
            record["detail"] = str(payload["detail"])
        if stage_key in self._stage_index_by_key:
            self.stages[self._stage_index_by_key[stage_key]] = record
        else:
            self._stage_index_by_key[stage_key] = len(self.stages)
            self.stages.append(record)
        self.current_stage = record

    def publish(self, frame: str) -> None:
        self.events.append(frame)
        for queue in list(self.subscribers):
            queue.put_nowait(frame)

    def finish_subscribers(self) -> None:
        if self._closed:
            return
        self._closed = True
        for queue in list(self.subscribers):
            queue.put_nowait(None)

    def to_info(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "status": self.status,
            "current_stage": dict(self.current_stage) if self.current_stage is not None else None,
            "stages": [dict(s) for s in self.stages],
            "started_at": self.started_at,
            "provider_id": self.provider_id,
            "model_id": self.model_id,
        }


class SessionRunRegistry:
    """In-process registry keeping session runs alive independently of SSE clients."""

    def __init__(self) -> None:
        self._runs: dict[str, SessionRun] = {}

    def get_active_run(self, session_id: str) -> SessionRun | None:
        run = self._runs.get(session_id)
        if run is None or run.status != "running" or run.turn_done:
            return None
        return run

    def get_active_run_info(self, session_id: str) -> dict[str, Any] | None:
        run = self.get_live_run(session_id)
        return run.to_info() if run is not None else None

    def get_live_run(self, session_id: str) -> SessionRun | None:
        run = self._runs.get(session_id)
        if run is None or run.status != "running":
            return None
        return run

    async def start_run(
        self,
        *,
        db_path: Path,
        session_id: str,
        thread_id: str,
        mode: str,
        provider_id: str | None,
        model_id: str | None,
        stream_factory: Callable[[], AsyncIterator[str]],
    ) -> SessionRun:
        existing = self.get_active_run(session_id)
        if existing is not None:
            raise ApiProblem(
                409,
                "RUN_ALREADY_ACTIVE",
                f"Session '{session_id}' already has an active run in progress.",
            )

        run = SessionRun(
            run_id=f"run-{uuid.uuid4().hex[:12]}",
            session_id=session_id,
            thread_id=thread_id,
            mode=mode,
            provider_id=provider_id,
            model_id=model_id,
            started_at=utc_now_iso(),
        )
        self._runs[session_id] = run

        await asyncio.to_thread(
            _update_session_status,
            db_path,
            session_id,
            "active",
            only_from={"paused"},
        )

        async def _execute() -> None:
            saw_error = False
            saw_interrupt = False
            saw_done = False
            cancelled = False
            try:
                async for frame in stream_factory():
                    event_name, payload = _parse_sse_frame(frame)
                    if event_name == "stage" and payload is not None:
                        run.record_stage(payload)
                    elif event_name == "verification" and payload is not None:
                        for stage in run.stages:
                            if stage.get("stage") == "verification":
                                stage["status"] = (
                                    "error"
                                    if payload.get("status") == "unavailable"
                                    else "done"
                                )
                                stage["detail"] = str(
                                    payload.get("note") or payload.get("error_code") or ""
                                ) or None
                    elif event_name == "error":
                        saw_error = True
                    elif event_name == "interrupt":
                        saw_interrupt = True
                    elif event_name == "done":
                        saw_done = True
                        run.turn_done = True
                        if payload is not None and payload.get("interrupted"):
                            saw_interrupt = True
                    run.publish(frame)

                if saw_error:
                    run.status = "failed"
                elif saw_interrupt:
                    run.status = "interrupted"
                else:
                    run.status = "completed"
            except asyncio.CancelledError:
                cancelled = True
                run.status = "cancelled"
                if not saw_done:
                    run.publish(
                        format_sse(
                            "done",
                            {
                                "session_id": session_id,
                                "thread_id": thread_id,
                                "interrupted": False,
                                "aborted": True,
                            },
                        )
                    )
                raise
            except Exception as exc:
                run.status = "failed"
                if not saw_done:
                    run.publish(
                        format_sse(
                            "error",
                            {
                                "code": "STREAM_ERROR",
                                "message": str(exc) or exc.__class__.__name__,
                                "detail": str(exc) or exc.__class__.__name__,
                            },
                        )
                    )
                    run.publish(
                        format_sse(
                            "done",
                            {
                                "session_id": session_id,
                                "thread_id": thread_id,
                                "interrupted": False,
                                "aborted": False,
                            },
                        )
                    )
            finally:
                run.finished_at = utc_now_iso()
                try:
                    if self._runs.get(session_id) is not run:
                        return
                    if run.stop_requested:
                        return
                    if cancelled or run.status in {"cancelled", "failed", "interrupted"}:
                        await asyncio.shield(
                            asyncio.to_thread(
                                _update_session_status,
                                db_path,
                                session_id,
                                "paused",
                                only_from={"active", "paused"},
                            )
                        )
                    elif run.status == "completed" and mode == "research":
                        await asyncio.shield(
                            asyncio.to_thread(
                                _update_session_status,
                                db_path,
                                session_id,
                                "closed",
                                only_from={"active", "paused"},
                                close=True,
                            )
                        )
                finally:
                    run.finish_subscribers()

        run.task = asyncio.create_task(_execute(), name=f"session-run-{session_id}")
        return run

    async def subscribe(self, run: SessionRun) -> AsyncIterator[str]:
        queue: asyncio.Queue[str | None] = asyncio.Queue()
        # Register before replaying so no live frame is missed between snapshot and subscribe.
        replay = list(run.events)
        already_closed = run._closed
        if not already_closed:
            run.subscribers.add(queue)
        try:
            for frame in replay:
                yield frame
            if already_closed:
                return
            while True:
                item = await queue.get()
                if item is None:
                    break
                yield item
        finally:
            run.subscribers.discard(queue)

    async def stop_run(
        self,
        db_path: Path,
        session_id: str,
        *,
        timeout: float = 5.0,
    ) -> dict[str, Any]:
        run = self.get_active_run(session_id)
        if run is None or run.task is None or run.task.done():
            return {
                "session_id": session_id,
                "stopped": False,
                "session_status": await asyncio.to_thread(_get_session_status, db_path, session_id),
                "run_status": run.status if run is not None else None,
            }

        run.stop_requested = True
        run.task.cancel()
        try:
            await asyncio.wait_for(asyncio.shield(run.task), timeout=timeout)
        except (asyncio.CancelledError, TimeoutError):
            pass

        return {
            "session_id": session_id,
            "stopped": True,
            "session_status": await asyncio.to_thread(_get_session_status, db_path, session_id),
            "run_status": run.status,
        }

    async def shutdown(self, *, timeout: float = 5.0) -> None:
        tasks = [
            run.task
            for run in self._runs.values()
            if run.task is not None and not run.task.done()
        ]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.wait(tasks, timeout=timeout)
