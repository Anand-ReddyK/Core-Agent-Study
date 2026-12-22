"""SSE chat streaming and interrupt-resume endpoints."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from langchain_core.messages import HumanMessage
from langgraph.types import Command

from app.db import connect_db, utc_now_iso
from app.domain.providers import (
    ProviderRecord,
    get_provider_record,
    provider_secrets,
    validate_usable_provider,
)
from app.errors import ApiProblem
from app.routers.common import build_request_graph, get_db_path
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


def _resolve_provider_and_model(
    db_path: Path,
    session: sqlite3.Row,
    *,
    requested_provider_id: str | None,
    requested_model_id: str | None,
) -> tuple[ProviderRecord, str]:
    session_provider_id = session["provider_id"]
    provider_id = (
        requested_provider_id.strip()
        if requested_provider_id is not None
        else session_provider_id
    )
    if not provider_id:
        raise ApiProblem(
            400,
            "PROVIDER_NOT_FOUND",
            "No provider is selected for this session. Choose a provider in the Model Picker.",
            field="provider_id",
        )

    provider = validate_usable_provider(
        get_provider_record(db_path, provider_id),
        provider_id=provider_id,
    )

    if requested_model_id is not None:
        model_id = requested_model_id.strip()
    elif requested_provider_id is not None and provider_id != session_provider_id:
        model_id = (provider.default_model or "").strip()
    else:
        model_id = (session["model_id"] or provider.default_model or "").strip()

    if not model_id:
        raise ApiProblem(
            400,
            "MODEL_NOT_SPECIFIED",
            f"No model specified for provider '{provider_id}'. Select a model in the Model Picker.",
            provider_id=provider_id,
            field="model_id",
        )

    return provider, model_id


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


def _make_model_resolver(request: Request, db_path: Path):
    def resolve(provider_id: str, model_id: str, session_id: str) -> Any:
        provider = validate_usable_provider(
            get_provider_record(db_path, provider_id),
            provider_id=provider_id,
        )
        factory = getattr(request.app.state, "model_factory", None)
        if factory is not None:
            return factory(provider, model_id, session_id=session_id)
        from app.runtime.model_factory import build_chat_model

        return build_chat_model(provider, model_id, session_id=session_id)

    return resolve


def _build_graph(request: Request, db_path: Path, *, mode: str | None = None):
    return build_request_graph(
        request,
        model_resolver=_make_model_resolver(request, db_path),
        require_checkpointer=True,
        mode=mode,
        db_path=db_path,
    )


@router.post("/stream")
async def chat_stream(
    body: ChatStreamRequest,
    request: Request,
    db_path: Path = Depends(get_db_path),
) -> StreamingResponse:
    session = _load_open_session(db_path, body.session_id)
    provider, model_id = _resolve_provider_and_model(
        db_path,
        session,
        requested_provider_id=body.provider_id,
        requested_model_id=body.model_id,
    )
    thread_id = str(session["thread_id"] or session["id"])
    config = {"configurable": {"thread_id": thread_id}}
    session_mode = str(session["mode"])
    graph = _build_graph(request, db_path, mode=session_mode)

    state_snapshot = await graph.aget_state(config)
    if extract_pending_interrupt(state_snapshot, thread_id=thread_id) is not None:
        raise ApiProblem(
            409,
            "PENDING_INTERRUPT",
            "Resolve the pending interrupt before sending a new message.",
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

    graph_input: dict[str, Any] = {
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
    event_stream = stream_graph_events(
        graph,
        graph_input,
        config,
        db_path=db_path,
        session_id=body.session_id,
        thread_id=thread_id,
        provider_id=provider.id,
        model_id=model_id,
        secrets=provider_secrets(provider),
    )
    return StreamingResponse(
        event_stream,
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
    thread_id = str(session["thread_id"] or session["id"])
    config = {"configurable": {"thread_id": thread_id}}
    graph = _build_graph(request, db_path, mode=str(session["mode"]))

    state_snapshot = await graph.aget_state(config)
    pending = extract_pending_interrupt(state_snapshot, thread_id=thread_id)
    if pending is None:
        raise ApiProblem(
            409,
            "NO_PENDING_INTERRUPT",
            f"Session '{body.session_id}' has no pending interrupt to resume.",
        )

    provider, model_id = _resolve_provider_and_model(
        db_path,
        session,
        requested_provider_id=body.provider_id,
        requested_model_id=body.model_id,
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

    event_stream = stream_graph_events(
        graph,
        command,
        config,
        db_path=db_path,
        session_id=body.session_id,
        thread_id=thread_id,
        provider_id=provider.id,
        model_id=model_id,
        secrets=provider_secrets(provider),
    )
    return StreamingResponse(
        event_stream,
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )
