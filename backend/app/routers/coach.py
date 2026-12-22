"""REST and SSE endpoints for the two-lane Coach & Recommendation Board.

Coach threads live in AsyncSqliteSaver under `thread_id = "coach-board"` so
cross-subject coaching stays clean without altering `sessions.subject_id NOT NULL`
(per ADR 0004).
"""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from langchain_core.messages import HumanMessage
from langgraph.types import Command
from pydantic import BaseModel, Field

from app.db import connect_db
from app.domain.coach_signals import (
    build_fallback_board,
    compute_coach_signals,
    get_recommendation_board,
    save_recommendation_board,
)
from app.domain.providers import provider_secrets
from app.errors import ApiProblem
from app.routers.common import (
    get_db_path,
    make_model_resolver,
    resolve_provider_and_model,
)
from app.runtime._llm_json import extract_text_content
from app.runtime.coach_graph import COACH_THREAD_ID, build_coach_graph
from app.runtime.streaming import extract_pending_interrupt, stream_graph_events

router = APIRouter(prefix="/api/coach", tags=["coach"])

SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "X-Accel-Buffering": "no",
}


class BoardUpdateRequest(BaseModel):
    priority_items: list[dict[str, Any]] = Field(default_factory=list)
    nudge_items: list[dict[str, Any]] = Field(default_factory=list)
    coach_note: str = ""


class BoardRefreshRequest(BaseModel):
    constraint_note: str = ""


class CoachStreamRequest(BaseModel):
    message: str = Field(min_length=1)
    provider_id: str | None = None
    model_id: str | None = None


class CoachResumeRequest(BaseModel):
    value: Any = None
    provider_id: str | None = None
    model_id: str | None = None


def _build_graph(request: Request, db_path: Path) -> Any:
    checkpointer = getattr(request.app.state, "checkpointer", None)
    if checkpointer is None:
        raise ApiProblem(500, "STREAM_ERROR", "Checkpointer is not initialized.")
    return build_coach_graph(
        checkpointer,
        db_path=db_path,
        model_resolver=make_model_resolver(request, db_path),
    )


def _board_and_signals(db_path: Path) -> dict[str, Any]:
    with closing(connect_db(db_path)) as con:
        return {
            "board": get_recommendation_board(con),
            "signals": compute_coach_signals(con),
        }


def _stream_coach(
    graph: Any,
    graph_input: Any,
    config: dict[str, Any],
    *,
    db_path: Path,
    provider_id: str,
    model_id: str,
    secrets: tuple[str, ...],
):
    def _build_final(_state_snapshot: Any) -> dict[str, Any]:
        payload = _board_and_signals(db_path)
        return {
            "thread_id": COACH_THREAD_ID,
            "board": payload["board"],
            "signals": payload["signals"],
            "provider_id": provider_id,
            "model_id": model_id,
        }

    return stream_graph_events(
        graph,
        graph_input,
        config,
        db_path=None,
        session_id=None,
        thread_id=COACH_THREAD_ID,
        provider_id=provider_id,
        model_id=model_id,
        secrets=secrets,
        final_payload_builder=_build_final,
    )


@router.get("/board")
async def get_board(db_path: Path = Depends(get_db_path)) -> dict[str, Any]:
    return _board_and_signals(db_path)


@router.put("/board")
async def update_board(
    body: BoardUpdateRequest,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    try:
        with closing(connect_db(db_path)) as con:
            board = save_recommendation_board(
                con,
                priority_items=body.priority_items,
                nudge_items=body.nudge_items,
                coach_note=body.coach_note,
            )
            signals = compute_coach_signals(con)
    except ValueError as exc:
        raise ApiProblem(400, "INVALID_BOARD_ITEM", str(exc)) from exc
    return {"board": board, "signals": signals}


@router.post("/refresh")
async def refresh_board(
    body: BoardRefreshRequest | None = None,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    note = body.constraint_note if body is not None else ""
    with closing(connect_db(db_path)) as con:
        signals = compute_coach_signals(con)
        draft = build_fallback_board(signals, constraint_note=note)
        board = save_recommendation_board(
            con,
            priority_items=draft["priority_items"],
            nudge_items=draft["nudge_items"],
            coach_note=draft["coach_note"],
        )
    return {"board": board, "signals": signals}


@router.get("/history")
async def get_coach_history(
    request: Request,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    config = {"configurable": {"thread_id": COACH_THREAD_ID}}
    graph = _build_graph(request, db_path)
    state_snapshot = await graph.aget_state(config)
    values = dict(getattr(state_snapshot, "values", None) or {})
    pending = extract_pending_interrupt(state_snapshot, thread_id=COACH_THREAD_ID)

    messages_out: list[dict[str, Any]] = []
    for idx, msg in enumerate(values.get("messages") or []):
        msg_type = str(getattr(msg, "type", "") or "").lower()
        if msg_type == "human":
            role = "user"
        elif msg_type == "ai":
            role = "assistant"
        else:
            continue
        text = extract_text_content(msg).strip()
        if not text:
            continue
        messages_out.append(
            {
                "id": str(getattr(msg, "id", None) or f"coach-msg-{idx}"),
                "role": role,
                "content": text,
            }
        )

    return {
        "thread_id": COACH_THREAD_ID,
        "messages": messages_out,
        "has_pending_interrupt": pending is not None,
        "pending_interrupt": pending,
    }


async def _guarded_stream(request: Request, event_gen: Any):
    try:
        async for chunk in event_gen:
            yield chunk
    finally:
        request.app.state.coach_run_active = False


def _acquire_coach_lock(request: Request) -> None:
    if getattr(request.app.state, "coach_run_active", False):
        raise ApiProblem(
            409,
            "RUN_ALREADY_ACTIVE",
            "A coach conversation turn is already running. Wait for it to finish before starting another.",
        )
    request.app.state.coach_run_active = True


@router.post("/stream")
async def coach_stream(
    body: CoachStreamRequest,
    request: Request,
    db_path: Path = Depends(get_db_path),
) -> StreamingResponse:
    _acquire_coach_lock(request)
    try:
        config = {"configurable": {"thread_id": COACH_THREAD_ID}}
        provider, model_id = resolve_provider_and_model(
            db_path,
            requested_provider_id=body.provider_id,
            requested_model_id=body.model_id,
            allow_first_enabled=True,
        )
        graph = _build_graph(request, db_path)
        state_snapshot = await graph.aget_state(config)
        if extract_pending_interrupt(state_snapshot, thread_id=COACH_THREAD_ID) is not None:
            raise ApiProblem(
                409,
                "PENDING_INTERRUPT",
                "Approve, edit, or dismiss the pending Recommendation Board update before sending another message.",
            )

        graph_input = {
            "messages": [HumanMessage(content=body.message)],
            "provider_id": provider.id,
            "model_id": model_id,
            "thread_id": COACH_THREAD_ID,
        }
        event_gen = _stream_coach(
            graph,
            graph_input,
            config,
            db_path=db_path,
            provider_id=provider.id,
            model_id=model_id,
            secrets=provider_secrets(provider),
        )
    except Exception:
        request.app.state.coach_run_active = False
        raise
    return StreamingResponse(
        _guarded_stream(request, event_gen),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


@router.post("/resume")
async def coach_resume(
    body: CoachResumeRequest,
    request: Request,
    db_path: Path = Depends(get_db_path),
) -> StreamingResponse:
    _acquire_coach_lock(request)
    try:
        config = {"configurable": {"thread_id": COACH_THREAD_ID}}
        graph = _build_graph(request, db_path)
        state_snapshot = await graph.aget_state(config)
        pending = extract_pending_interrupt(state_snapshot, thread_id=COACH_THREAD_ID)
        if pending is None:
            raise ApiProblem(
                409,
                "NO_PENDING_INTERRUPT",
                "There is no pending Recommendation Board update to resume.",
            )

        values = dict(getattr(state_snapshot, "values", None) or {})
        provider, model_id = resolve_provider_and_model(
            db_path,
            requested_provider_id=body.provider_id,
            requested_model_id=body.model_id,
            fallback_provider_id=values.get("provider_id"),
            fallback_model_id=values.get("model_id"),
            allow_first_enabled=True,
        )
        if body.provider_id is not None or body.model_id is not None:
            command: Command = Command(
                resume=body.value,
                update={"provider_id": provider.id, "model_id": model_id},
            )
        else:
            command = Command(resume=body.value)

        event_gen = _stream_coach(
            graph,
            command,
            config,
            db_path=db_path,
            provider_id=provider.id,
            model_id=model_id,
            secrets=provider_secrets(provider),
        )
    except Exception:
        request.app.state.coach_run_active = False
        raise
    return StreamingResponse(
        _guarded_stream(request, event_gen),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )
