
"""In-process background SessionRun registry with replayable SSE fan-out."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack, aclosing, closing
from dataclasses import dataclass, field
from functools import partial
import json
import logging
from pathlib import Path
from typing import Any
import uuid

from app.db import (
    RunFence,
    RunOwnershipLost,
    active_run_fence,
    check_run_ownership,
    connect_db,
    stream_ownership_check,
    utc_now_iso,
)
from app.errors import ApiProblem
from app.features.live_study.session_policy import transition_session_status
from app.run_attempt import AttemptStatus
from app.runtime.run_envelope import (
    load_run_envelope,
    mark_run_envelope_status,
    persist_run_envelope,
    sync_envelope_active_time,
)
from app.runtime.run_claims import RunAdmission, RunClaims
from app.runtime.streaming import format_sse


logger = logging.getLogger(__name__)
REPLAY_EVENT_LIMIT = 1024
_STAGE_DETAIL_KEYS = ("search_errors", "evidence_coverage", "defects", "repair_attempts", "stop_reason")
_MAX_STAGE_DETAIL_DEPTH = 6
_MAX_STAGE_DETAIL_ITEMS = 200
_MAX_STAGE_DETAIL_TEXT_CHARS = 2000


def _bounded_stage_detail_value(value: Any, *, depth: int) -> Any:
    if depth > _MAX_STAGE_DETAIL_DEPTH:
        return None
    if isinstance(value, str):
        if len(value) <= _MAX_STAGE_DETAIL_TEXT_CHARS:
            return value
        return value[: _MAX_STAGE_DETAIL_TEXT_CHARS - 1].rstrip() + "…"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, list):
        return [
            _bounded_stage_detail_value(item, depth=depth + 1)
            for item in value[:_MAX_STAGE_DETAIL_ITEMS]
        ]
    if isinstance(value, dict):
        return {
            str(key): _bounded_stage_detail_value(item, depth=depth + 1)
            for key, item in list(value.items())[:_MAX_STAGE_DETAIL_ITEMS]
        }
    return None


def _bounded_stage_details(payload: dict[str, Any]) -> dict[str, Any] | None:
    raw = payload.get("details")
    if not isinstance(raw, dict):
        return None
    details: dict[str, Any] = {}
    for key in _STAGE_DETAIL_KEYS:
        if key not in raw:
            continue
        value = _bounded_stage_detail_value(raw[key], depth=0)
        if value is not None or raw[key] is None:
            details[key] = value
    return details or None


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


def _get_session_status(db_path: Path, session_id: str) -> str:
    with closing(connect_db(db_path)) as con:
        row = con.execute(
            "SELECT status FROM sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
    return str(row["status"]) if row is not None else "unknown"


async def _settle_claim(write: Callable[[], None]) -> None:
    """Keep the execution alive until its terminal SQLite write drains."""
    settlement = asyncio.create_task(asyncio.to_thread(write))
    try:
        await asyncio.shield(settlement)
    except asyncio.CancelledError:
        await settlement
        raise


def _settle_aborted_run_envelope(
    db_path: Path,
    session_id: str,
    *,
    status: str,
    detail: str,
) -> dict[str, Any] | None:
    """Ensure a Learn Run Envelope settles to a terminal status before SSE done."""
    try:
        envelope = load_run_envelope(db_path, session_id)
        if not isinstance(envelope, dict):
            return None
        if envelope.get("status") != status:
            synced = sync_envelope_active_time(envelope)
            envelope = mark_run_envelope_status(
                synced,
                status,
                detail=detail,
            )
            persist_run_envelope(db_path, session_id, envelope)
        return envelope
    except Exception:
        logger.warning(
            "Failed to settle run envelope for session %s on %s",
            session_id,
            status,
            exc_info=True,
        )
        return None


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
    fence: RunFence
    turn_id: str | None = None
    detour: bool = False
    status: str = "running"
    finished_at: str | None = None
    current_stage: dict[str, Any] | None = None
    stages: list[dict[str, Any]] = field(default_factory=list)
    _stage_index_by_key: dict[str, int] = field(default_factory=dict)
    stream_attempt_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    sequence: int = 0
    events: deque[str] = field(default_factory=lambda: deque(maxlen=REPLAY_EVENT_LIMIT))
    _changed: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task[None] | None = None
    turn_done: bool = False
    task_started: bool = False
    shutting_down: bool = False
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
        details = _bounded_stage_details(payload)
        if details is not None:
            record["details"] = details
        if stage_key in self._stage_index_by_key:
            self.stages[self._stage_index_by_key[stage_key]] = record
        else:
            self._stage_index_by_key[stage_key] = len(self.stages)
            self.stages.append(record)
        self.current_stage = record

    def publish(self, frame: str) -> None:
        self.sequence += 1
        self.events.append(f"id: {self.cursor(self.sequence)}\n{frame}")
        self._changed.set()

    def cursor(self, sequence: int = 0) -> str:
        return f"{self.run_id}:{self.stream_attempt_id}:{sequence}"

    def retains(self, sequence: int) -> bool:
        return self.sequence - len(self.events) <= sequence <= self.sequence

    def finish_subscribers(self) -> None:
        self._closed = True
        self._changed.set()

    def to_info(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "stream_cursor": self.cursor(),
            "status": self.status,
            "current_stage": dict(self.current_stage) if self.current_stage is not None else None,
            "stages": [dict(s) for s in self.stages],
            "started_at": self.started_at,
            "provider_id": self.provider_id,
            "model_id": self.model_id,
        }


class SessionRunRegistry:
    """In-process registry keeping session runs alive independently of SSE clients."""

    def __init__(self, db_path: Path) -> None:
        self.claims = RunClaims(db_path)
        self._runs: dict[str, SessionRun] = {}
        # Runs whose turn finished but whose verification is still settling.
        self._background_runs: dict[str, list[SessionRun]] = {}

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
        if run is not None and not run._closed and (
            run.task is not None or self.claims.status(run.fence) is AttemptStatus.ACTIVE
        ):
            return run
        for background in reversed(self._background_runs.get(session_id, [])):
            if background.status == "running":
                return background
        return None

    def get_replay(self, session_id: str, cursor: str) -> tuple[SessionRun, int]:
        _, _, raw_sequence = cursor.rpartition(":")
        runs = [self._runs.get(session_id), *self._background_runs.get(session_id, [])]
        if raw_sequence.isascii() and raw_sequence.isdecimal() and len(raw_sequence) <= 16:
            sequence = int(raw_sequence)
            for run in runs:
                if run is not None and run.cursor(sequence) == cursor:
                    if run.retains(sequence):
                        return run, sequence
                    break
        raise ApiProblem(
            409, "STREAM_CURSOR_EXPIRED",
            "This stream cursor is unavailable. Reload the session turns to restore its state.",
        )

    def reserve_run(
        self,
        *,
        session_id: str,
        thread_id: str,
        mode: str,
        provider_id: str | None,
        model_id: str | None,
        turn_id: str,
    ) -> SessionRun:
        if self.get_active_run(session_id) is not None:
            raise ApiProblem(
                409,
                "RUN_ALREADY_ACTIVE",
                f"Session '{session_id}' already has an active run in progress.",
            )
        run_id = f"run-{uuid.uuid4().hex[:12]}"
        fence = self.claims.reserve(session_id, run_id, thread_id, turn_id)
        return SessionRun(
            run_id=run_id,
            session_id=session_id,
            thread_id=thread_id,
            mode=mode,
            provider_id=provider_id,
            model_id=model_id,
            started_at=utc_now_iso(),
            fence=fence,
            turn_id=turn_id,
        )

    def admit_run(self, run: SessionRun, admission: RunAdmission) -> None:
        self.claims.admit(run.fence, run_id=run.run_id, thread_id=run.thread_id, admission=admission)
        # Keep the previous stream available until a new attempt passes admission.
        session_id = run.session_id
        existing = self._runs.get(session_id)
        if existing is not None and existing.status == "running":
            self._background_runs.setdefault(session_id, []).append(existing)
        self._runs[session_id] = run

    def release_run(self, run: SessionRun) -> None:
        if run.task is None:
            self.claims.release(run.fence)
            run.finish_subscribers()
            if self._runs.get(run.session_id) is run:
                self._runs.pop(run.session_id, None)

    def track_recovered_run(self, run: SessionRun) -> None:
        self._runs[run.session_id] = run

    async def launch_run(
        self,
        run: SessionRun,
        *,
        db_path: Path,
        stream_factory: Callable[[], AsyncIterator[str]],
    ) -> SessionRun:
        session_id = run.session_id
        thread_id = run.thread_id
        mode = run.mode

        await asyncio.to_thread(
            transition_session_status,
            db_path,
            session_id,
            target_status="active",
            allowed_from={"paused"},
        )
        await asyncio.to_thread(check_run_ownership)

        def settle_foreground(status: AttemptStatus) -> None:
            if status is not AttemptStatus.COMPLETED or run.detour:
                transition_session_status(
                    db_path, session_id, target_status="paused",
                    allowed_from={"active", "paused"},
                )
            token = active_run_fence.set(None)
            try:
                # A stopped claim stays exclusive until the producer closes its graph stream.
                settled = self.claims.finish(run.fence, status, active_only=True)
            finally:
                active_run_fence.reset(token)
            if settled is None:
                raise RunOwnershipLost()

        def finish_run() -> None:
            if self.claims.status(run.fence) is AttemptStatus.ACTIVE:
                if run.status in {"cancelled", "failed", "interrupted"}:
                    transition_session_status(
                        db_path, session_id, target_status="paused",
                        allowed_from={"active", "paused"},
                    )
                elif run.status == "completed" and mode == "research":
                    transition_session_status(
                        db_path, session_id, target_status="closed",
                        allowed_from={"active", "paused"}, close=True,
                    )
            self.claims.finish(
                run.fence, AttemptStatus.WAITING if run.status == "interrupted" else AttemptStatus(run.status),
            )

        async def _execute() -> None:
            run.task_started = True
            fence_token = active_run_fence.set(run.fence)
            saw_error = False
            saw_interrupt = False
            saw_done = False
            last_turn_id: str | None = run.turn_id
            try:
                async with AsyncExitStack() as stack:
                    check_ownership = stack.enter_context(stream_ownership_check())
                    check_ownership()
                    frames = await stack.enter_async_context(aclosing(stream_factory()))
                    async for frame in frames:
                        if not saw_done:
                            check_ownership()
                        event_name, payload = _parse_sse_frame(frame)
                        if payload is not None:
                            raw_turn_id = payload.get("turn_id")
                            if isinstance(raw_turn_id, str) and raw_turn_id:
                                last_turn_id = raw_turn_id
                        if event_name == "stage" and payload is not None:
                            run.record_stage(payload)
                        elif event_name == "verification" and payload is not None:
                            for stage in run.stages:
                                if stage.get("stage") == "verification":
                                    stage["status"] = (
                                        "error" if payload.get("status") == "unavailable" else "done"
                                    )
                                    stage["detail"] = str(
                                        payload.get("note") or payload.get("error_code") or ""
                                    ) or None
                        elif event_name == "error":
                            saw_error = saw_error or not (payload or {}).get("recoverable", False)
                        elif event_name == "interrupt":
                            saw_interrupt = True
                        elif event_name == "done":
                            saw_interrupt = saw_interrupt or bool((payload or {}).get("interrupted"))
                            # Settle the foreground claim before allowing overlapping verification.
                            if mode != "research":
                                status = (
                                    AttemptStatus.FAILED if saw_error
                                    else AttemptStatus.WAITING if saw_interrupt
                                    else AttemptStatus.COMPLETED
                                )
                                await _settle_claim(partial(settle_foreground, status))
                            saw_done = True
                            run.turn_done = True
                        run.publish(frame)

                if saw_error:
                    run.status = "failed"
                elif saw_interrupt:
                    run.status = "interrupted"
                else:
                    run.status = "completed"
            except (asyncio.CancelledError, RunOwnershipLost):
                run.status = "cancelled"
                if not saw_done and not run.shutting_down:
                    done_payload: dict[str, Any] = {
                        "session_id": session_id,
                        "thread_id": thread_id,
                        "interrupted": False,
                        "aborted": True,
                    }
                    if mode == "learn":
                        if last_turn_id:
                            done_payload["turn_id"] = last_turn_id
                        envelope = await asyncio.to_thread(load_run_envelope, db_path, session_id)
                        if envelope is not None and envelope.get("status") == "cancelled":
                            done_payload["run_envelope"] = envelope
                    run.publish(format_sse("done", done_payload))
            except Exception as exc:
                run.status = "failed"
                if not saw_done:
                    message = "The session stream stopped before completion."
                    logger.warning("Session stream failed for %s (%s)", session_id, type(exc).__name__)
                    run.publish(
                        format_sse(
                            "error",
                            {
                                "code": "STREAM_ERROR",
                                "message": message,
                                "detail": message,
                            },
                        )
                    )
                    done_payload = {
                        "session_id": session_id,
                        "thread_id": thread_id,
                        "interrupted": False,
                        "aborted": False,
                    }
                    if mode == "learn":
                        if last_turn_id:
                            done_payload["turn_id"] = last_turn_id
                        envelope = await asyncio.to_thread(
                            _settle_aborted_run_envelope,
                            db_path,
                            session_id,
                            status="failed",
                            detail="STREAM_ERROR",
                        )
                        if envelope is not None:
                            done_payload["run_envelope"] = envelope
                    run.publish(format_sse("done", done_payload))
            finally:
                active_run_fence.reset(fence_token)
                run.finished_at = utc_now_iso()
                try:
                    if not run.shutting_down and (not saw_done or mode == "research"):
                        await _settle_claim(finish_run)
                finally:
                    background = self._background_runs.get(session_id, [])
                    if run in background:
                        background.remove(run)
                        if not background:
                            self._background_runs.pop(session_id, None)
                    run.finish_subscribers()

        token = active_run_fence.set(None)
        try:
            run.task = asyncio.create_task(_execute(), name=f"session-run-{session_id}")
        finally:
            active_run_fence.reset(token)
        return run

    async def subscribe(self, run: SessionRun, after: int = 0) -> AsyncIterator[str]:
        while True:
            if not run.retains(after):
                yield format_sse("stream:reset", {})
                return
            if after < run.sequence:
                index = after - (run.sequence - len(run.events))
                after += 1
                yield run.events[index]
            elif run._closed:
                return
            else:
                # Producer and subscribers share one loop; no publish can interleave
                # between checking sequence and clearing the notification.
                run._changed.clear()
                await run._changed.wait()

    async def stop_run(
        self,
        db_path: Path,
        session_id: str,
        *,
        timeout: float = 5.0,
    ) -> dict[str, Any]:
        stopped_attempt = await asyncio.to_thread(self.claims.request_stop, session_id)
        run = self.get_active_run(session_id)
        if run is not None and (run.task is None or run.task.done()):
            run = None
        if stopped_attempt is not None and (run is None or run.fence.attempt_id != stopped_attempt):
            return {
                "session_id": session_id,
                "stopped": True,
                "session_status": await asyncio.to_thread(_get_session_status, db_path, session_id),
                "run_status": "cancelled",
            }
        if run is None or stopped_attempt is None:
            # A turn may be complete while late verification is still settling.
            pending = self._runs.get(session_id)
            if pending is not None and pending.status == "running" and pending.turn_done:
                return {
                    "session_id": session_id,
                    "stopped": True,
                    "session_status": await asyncio.to_thread(
                        _get_session_status, db_path, session_id
                    ),
                    "run_status": pending.status,
                }
            return {
                "session_id": session_id,
                "stopped": False,
                "session_status": await asyncio.to_thread(_get_session_status, db_path, session_id),
                "run_status": pending.status if pending is not None else None,
            }

        if run.task_started and not run.task.cancelling():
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

    async def wait_for_pending_runs(self, session_id: str, *, timeout: float = 5.0) -> None:
        runs = [
            run
            for run in [*self._background_runs.get(session_id, []), self._runs.get(session_id)]
            if run is not None and run.task is not None and not run.task.done()
        ]
        if not runs:
            return
        await asyncio.wait(runs, timeout=timeout)

    async def shutdown(self, *, timeout: float = 5.0) -> None:
        runs = [
            *self._runs.values(),
            *(run for background in self._background_runs.values() for run in background),
        ]
        tasks = []
        for run in runs:
            if run.task is not None and not run.task.done():
                run.shutting_down = True
                if not run.task.cancelling():
                    run.task.cancel()
                tasks.append(run.task)
        if tasks:
            _, pending = await asyncio.wait(tasks, timeout=timeout)
            if pending:
                return
        self.claims.close()
