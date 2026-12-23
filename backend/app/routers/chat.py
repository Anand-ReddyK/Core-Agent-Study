"""SSE chat streaming and interrupt-resume endpoints."""

from __future__ import annotations

import asyncio
from contextlib import closing
from pathlib import Path
import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from langchain_core.messages import HumanMessage
from langgraph.types import Command

from app.db import connect_db, load_json, utc_now_iso
from app.domain.providers import provider_secrets
from app.errors import ApiProblem
from app.features.live_study.session_policy import (
    record_learner_action,
    session_has_turns,
)
from app.routers.common import (
    build_request_graph,
    get_db_path,
    make_model_resolver,
    resolve_provider_and_model,
)
from app.runtime.live_verification import (
    clear_verification_pointers,
    verify_learn_turn,
)
from app.runtime.runs import SessionRunRegistry
from app.runtime.streaming import (
    append_session_turn,
    extract_pending_interrupt,
    stream_graph_events,
)
from app.schemas import ChatResumeRequest, ChatStreamRequest

router = APIRouter(prefix="/api/chat", tags=["chat"])

SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "X-Accel-Buffering": "no",
}


def _load_open_session(db_path: Path, session_id: str) -> sqlite3.Row:
    with closing(connect_db(db_path)) as con:
        row = con.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
    if row is None:
        raise ApiProblem(404, "SESSION_NOT_FOUND", f"Session '{session_id}' not found.")
    if str(row["status"]) == "closed":
        raise ApiProblem(
            409,
            "SESSION_CLOSED",
            f"Session '{session_id}' is closed and cannot accept new messages.",
        )
    return row


def _persist_session_selection(
    db_path: Path,
    session_id: str,
    *,
    provider_id: str,
    model_id: str,
    thread_id: str,
) -> None:
    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute(
                """
                UPDATE sessions
                SET provider_id = ?, model_id = ?, thread_id = ?, updated_at = ?
                WHERE id = ?
                """,
                (provider_id, model_id, thread_id, now_iso, session_id),
            )


def _build_graph(request: Request, db_path: Path, *, mode: str | None = None):
    return build_request_graph(
        request,
        model_resolver=make_model_resolver(request, db_path),
        require_checkpointer=True,
        mode=mode,
        db_path=db_path,
    )


def _get_run_registry(request: Request) -> SessionRunRegistry:
    registry = getattr(request.app.state, "run_registry", None)
    if registry is None:
        registry = SessionRunRegistry()
        request.app.state.run_registry = registry
    return registry


def _session_targets(session: sqlite3.Row) -> list[str]:
    raw_targets = load_json(session["targets_json"], [])
    return (
        [str(item) for item in raw_targets if str(item).strip()]
        if isinstance(raw_targets, list)
        else []
    )


def _build_verification_runner(
    request: Request,
    db_path: Path,
    *,
    mode: str,
    subject_id: str,
    session_id: str,
    targets: list[str],
    provider_id: str,
    model_id: str,
):
    if mode != "learn":
        return None
    resolver = make_model_resolver(request, db_path)

    async def _verify(assistant_text: str) -> dict[str, Any] | None:
        return await verify_learn_turn(
            db_path,
            session_id,
            assistant_text=assistant_text,
            subject_id=subject_id,
            subtopic_ids=targets,
            provider_id=provider_id,
            model_id=model_id,
            model_resolver=resolver,
        )

    return _verify


def _build_turn_persisted_hook(db_path: Path, *, mode: str, session_id: str):
    if mode != "learn":
        return None

    async def _clear_pointers() -> None:
        await asyncio.to_thread(clear_verification_pointers, db_path, session_id)

    return _clear_pointers


@router.post("/stream")
async def chat_stream(
    body: ChatStreamRequest,
    request: Request,
    db_path: Path = Depends(get_db_path),
) -> StreamingResponse:
    session = _load_open_session(db_path, body.session_id)
    registry = _get_run_registry(request)
    if registry.get_active_run(body.session_id) is not None:
        raise ApiProblem(
            409,
            "RUN_ALREADY_ACTIVE",
            f"Session '{body.session_id}' already has an active run in progress.",
        )

    provider, model_id = resolve_provider_and_model(
        db_path,
        requested_provider_id=body.provider_id,
        requested_model_id=body.model_id,
        fallback_provider_id=session["provider_id"],
        fallback_model_id=session["model_id"],
    )
    thread_id = str(session["thread_id"] or session["id"])
    config = {"configurable": {"thread_id": thread_id}}
    session_mode = str(session["mode"])
    graph = _build_graph(request, db_path, mode=session_mode)
    raw_targets = _session_targets(session)
    effective_targets = (
        [str(item).strip() for item in body.subtopic_ids if str(item).strip()]
        if body.subtopic_ids is not None
        else raw_targets
    )

    state_snapshot = await graph.aget_state(config)
    if extract_pending_interrupt(state_snapshot, thread_id=thread_id) is not None:
        raise ApiProblem(
            409,
            "PENDING_INTERRUPT",
            "Resolve the pending interrupt before sending a new message.",
        )

    if body.resume_checkpoint:
        next_nodes = list(getattr(state_snapshot, "next", None) or ())
        if not next_nodes:
            raise ApiProblem(
                409,
                "NO_CHECKPOINT_TO_RESUME",
                f"Session '{body.session_id}' has no stalled checkpoint to resume.",
            )
        _persist_session_selection(
            db_path,
            body.session_id,
            provider_id=provider.id,
            model_id=model_id,
            thread_id=thread_id,
        )
        graph_input: Any = None
    elif body.opener:
        if session_mode != "learn":
            raise ApiProblem(
                409,
                "OPENER_NOT_SUPPORTED",
                "Only new learn sessions can start with a tutor opener.",
            )
        with closing(connect_db(db_path)) as con:
            if session_has_turns(con, body.session_id):
                raise ApiProblem(
                    409,
                    "OPENER_ALREADY_STARTED",
                    f"Session '{body.session_id}' already has an opener or turns.",
                )
        _persist_session_selection(
            db_path,
            body.session_id,
            provider_id=provider.id,
            model_id=model_id,
            thread_id=thread_id,
        )
        graph_input = {
            "messages": [],
            "provider_id": provider.id,
            "model_id": model_id,
            "session_id": body.session_id,
            "subject_id": str(session["subject_id"]),
            "target_subtopic_ids": effective_targets,
        }
    else:
        record_learner_action(
            db_path,
            body.session_id,
            now_iso=utc_now_iso(),
        )
        _persist_session_selection(
            db_path,
            body.session_id,
            provider_id=provider.id,
            model_id=model_id,
            thread_id=thread_id,
        )
        append_session_turn(
            db_path,
            session_id=body.session_id,
            role="user",
            content=body.message,
            provider_id=provider.id,
            model_id=model_id,
        )
        graph_input = {
            "messages": [HumanMessage(content=body.message)],
            "provider_id": provider.id,
            "model_id": model_id,
            "session_id": body.session_id,
        }
        if session_mode == "research":
            graph_input["subject_id"] = str(session["subject_id"])
            graph_input["instructions"] = body.message
            if body.topic_id is not None:
                graph_input["topic_id"] = body.topic_id
            if body.subtopic_ids is not None:
                graph_input["target_subtopic_ids"] = body.subtopic_ids
            if body.local_paths is not None:
                graph_input["local_paths"] = body.local_paths
        elif session_mode in {"interview", "learn", "revise", "visualize"}:
            graph_input["subject_id"] = str(session["subject_id"])
            graph_input["target_subtopic_ids"] = effective_targets
            if session_mode == "visualize":
                graph_input["artifact_id"] = body.artifact_id

    secrets = provider_secrets(provider)
    run = await registry.start_run(
        db_path=db_path,
        session_id=body.session_id,
        thread_id=thread_id,
        mode=session_mode,
        provider_id=provider.id,
        model_id=model_id,
        stream_factory=lambda: stream_graph_events(
            graph,
            graph_input,
            config,
            db_path=db_path,
            session_id=body.session_id,
            thread_id=thread_id,
            provider_id=provider.id,
            model_id=model_id,
            secrets=secrets,
            verification_runner=_build_verification_runner(
                request,
                db_path,
                mode=session_mode,
                subject_id=str(session["subject_id"]),
                session_id=body.session_id,
                targets=effective_targets,
                provider_id=provider.id,
                model_id=model_id,
            ),
            on_turn_persisted=_build_turn_persisted_hook(
                db_path,
                mode=session_mode,
                session_id=body.session_id,
            ),
        ),
    )
    return StreamingResponse(
        registry.subscribe(run),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


@router.post("/resume")
async def chat_resume(
    body: ChatResumeRequest,
    request: Request,
    db_path: Path = Depends(get_db_path),
) -> StreamingResponse:
    session = _load_open_session(db_path, body.session_id)
    registry = _get_run_registry(request)
    if registry.get_active_run(body.session_id) is not None:
        raise ApiProblem(
            409,
            "RUN_ALREADY_ACTIVE",
            f"Session '{body.session_id}' already has an active run in progress.",
        )

    thread_id = str(session["thread_id"] or session["id"])
    config = {"configurable": {"thread_id": thread_id}}
    session_mode = str(session["mode"])
    graph = _build_graph(request, db_path, mode=session_mode)

    state_snapshot = await graph.aget_state(config)
    pending = extract_pending_interrupt(state_snapshot, thread_id=thread_id)
    if pending is None:
        raise ApiProblem(
            409,
            "NO_PENDING_INTERRUPT",
            f"Session '{body.session_id}' has no pending interrupt to resume.",
        )

    provider, model_id = resolve_provider_and_model(
        db_path,
        requested_provider_id=body.provider_id,
        requested_model_id=body.model_id,
        fallback_provider_id=session["provider_id"],
        fallback_model_id=session["model_id"],
    )
    if body.provider_id is not None or body.model_id is not None:
        _persist_session_selection(
            db_path,
            body.session_id,
            provider_id=provider.id,
            model_id=model_id,
            thread_id=thread_id,
        )
        command: Command = Command(
            resume=body.value,
            update={"provider_id": provider.id, "model_id": model_id},
        )
    else:
        command = Command(resume=body.value)

    record_learner_action(
        db_path,
        body.session_id,
        now_iso=utc_now_iso(),
    )
    secrets = provider_secrets(provider)
    run = await registry.start_run(
        db_path=db_path,
        session_id=body.session_id,
        thread_id=thread_id,
        mode=session_mode,
        provider_id=provider.id,
        model_id=model_id,
        stream_factory=lambda: stream_graph_events(
            graph,
            command,
            config,
            db_path=db_path,
            session_id=body.session_id,
            thread_id=thread_id,
            provider_id=provider.id,
            model_id=model_id,
            secrets=secrets,
            verification_runner=_build_verification_runner(
                request,
                db_path,
                mode=session_mode,
                subject_id=str(session["subject_id"]),
                session_id=body.session_id,
                targets=_session_targets(session),
                provider_id=provider.id,
                model_id=model_id,
            ),
            on_turn_persisted=_build_turn_persisted_hook(
                db_path,
                mode=session_mode,
                session_id=body.session_id,
            ),
        ),
    )
    return StreamingResponse(
        registry.subscribe(run),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )
