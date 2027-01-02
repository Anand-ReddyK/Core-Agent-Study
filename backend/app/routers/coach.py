"""REST and SSE endpoints for the two-lane Coach & Recommendation Board.

Coach threads live in AsyncSqliteSaver under `thread_id = "coach-board"` so
cross-subject coaching stays clean without altering `sessions.subject_id NOT NULL`
(per ADR 0004).
"""

from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from langchain_core.messages import HumanMessage
from langgraph.types import Command
from pydantic import BaseModel, Field, ValidationError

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
from app.runtime.coach_graph import COACH_THREAD_ID, build_coach_graph, parse_legacy_board_decision
from app.runtime.streaming import (
    extract_chunk_deltas,
    extract_pending_interrupt,
    stream_graph_events,
)

router = APIRouter(prefix="/api/coach", tags=["coach"])

SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "X-Accel-Buffering": "no",
}


class BoardUpdateRequest(BaseModel):
    priority_items: list[dict[str, Any]] = Field(default_factory=list)
    nudge_items: list[dict[str, Any]] = Field(default_factory=list)
    coach_note: str = ""
    expected_revision: int | None = Field(default=None, ge=0, strict=True)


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
    interrupt_id: str | None = None
    resume_checkpoint: bool = False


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
        sync_checkpoints=True,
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
                expected_revision=body.expected_revision,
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


def _parse_tool_output(raw: Any) -> Any:
    if isinstance(raw, (dict, list)):
        return raw
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except Exception:
            return raw
    return raw


def _format_board_decision_event(output: Any) -> tuple[str, str] | None:
    if not isinstance(output, dict):
        return None
    status = str(output.get("status") or "").lower()
    if status == "stale":
        return ("declined", output.get("message") or "Newer Recommendation Board kept")
    if status == "rejected":
        return ("declined", "Declined board update")
    if status == "updated" or output.get("committed") is True:
        board = output.get("board") if isinstance(output.get("board"), dict) else {}
        p_count = len(board.get("priority_items") or [])
        n_count = len(board.get("nudge_items") or [])
        if output.get("automatic"):
            return ("accepted", "Recommendation Board saved")
        return ("accepted", f"Accepted board update · {p_count} priority, {n_count} nudge")
    return None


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
    board_receipts: set[str] = set()
    pending_thinking_parts: list[str] = []
    pending_tools: list[dict[str, Any]] = []
    pending_tools_by_id: dict[str, dict[str, Any]] = {}

    for idx, msg in enumerate(values.get("messages") or []):
        msg_type = str(getattr(msg, "type", "") or "").lower()
        msg_id = str(getattr(msg, "id", None) or f"coach-msg-{idx}")
        if msg_type == "human":
            pending_thinking_parts.clear()
            pending_tools = []
            pending_tools_by_id = {}
            text = extract_text_content(msg).strip()
            if text:
                messages_out.append({"id": msg_id, "role": "user", "content": text})
            continue

        if msg_type == "tool":
            tool_call_id = str(getattr(msg, "tool_call_id", "") or "")
            tool_name = str(getattr(msg, "name", "") or "tool")
            parsed_out = _parse_tool_output(getattr(msg, "content", None))
            tool_status = "error" if str(getattr(msg, "status", "") or "") == "error" else "ok"
            if tool_call_id and tool_call_id in pending_tools_by_id:
                pending_tools_by_id[tool_call_id]["output"] = parsed_out
                pending_tools_by_id[tool_call_id]["status"] = tool_status
            else:
                entry = {
                    "call_id": tool_call_id or f"coach-tool-{idx}",
                    "name": tool_name,
                    "input": None,
                    "output": parsed_out,
                    "status": tool_status,
                }
                pending_tools.append(entry)
                if tool_call_id:
                    pending_tools_by_id[tool_call_id] = entry
            if tool_name == "update_recommendation_board":
                event_info = _format_board_decision_event(parsed_out)
                if event_info:
                    event_id = parsed_out.get("receipt_id") or f"{msg_id}-decision"
                    if event_id in board_receipts:
                        continue
                    board_receipts.add(event_id)
                    event_kind, event_label = event_info
                    messages_out.append(
                        {
                            "id": event_id,
                            "role": "event",
                            "content": event_label,
                            "event_kind": event_kind,
                        }
                    )
            continue

        if msg_type == "ai":
            _, think_text = extract_chunk_deltas(msg)
            if think_text.strip():
                pending_thinking_parts.append(think_text.strip())
            raw_calls = getattr(msg, "tool_calls", None) or []
            for c_idx, tc in enumerate(raw_calls):
                if not isinstance(tc, dict):
                    continue
                call_id = str(tc.get("id") or f"coach-call-{idx}-{c_idx}")
                if call_id not in pending_tools_by_id:
                    entry = {
                        "call_id": call_id,
                        "name": str(tc.get("name") or "tool"),
                        "input": tc.get("args"),
                        "output": None,
                        "status": "ok",
                    }
                    pending_tools.append(entry)
                    pending_tools_by_id[call_id] = entry

            text = extract_text_content(msg).strip()
            if text:
                out_msg: dict[str, Any] = {
                    "id": msg_id,
                    "role": "assistant",
                    "content": text,
                }
                if pending_thinking_parts:
                    out_msg["thinking"] = "\n\n".join(pending_thinking_parts)
                if pending_tools:
                    out_msg["tool_calls"] = list(pending_tools)
                messages_out.append(out_msg)
                pending_thinking_parts.clear()
                pending_tools = []
                pending_tools_by_id = {}

    return {
        "thread_id": COACH_THREAD_ID,
        "messages": messages_out,
        "has_pending_interrupt": pending is not None,
        "pending_interrupt": pending,
        "can_resume_checkpoint": bool(not pending and state_snapshot.next),
    }


@router.post("/reset")
async def reset_coach_chat(
    request: Request,
) -> dict[str, Any]:
    _acquire_coach_lock(request)
    try:
        checkpointer = getattr(request.app.state, "checkpointer", None)
        if checkpointer is None:
            raise ApiProblem(500, "STREAM_ERROR", "Checkpointer is not initialized.")
        await checkpointer.adelete_thread(COACH_THREAD_ID)
    finally:
        request.app.state.coach_run_active = False
    return {
        "thread_id": COACH_THREAD_ID,
        "messages": [],
        "has_pending_interrupt": False,
        "pending_interrupt": None,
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
        if state_snapshot.next:
            raise ApiProblem(409, "COACH_RESUME_REQUIRED", "Resume the previous Coach turn before sending another message.")
        with closing(connect_db(db_path)) as con:
            expected_revision = get_recommendation_board(con)["revision"]

        graph_input = {
            "messages": [HumanMessage(content=body.message)],
            "provider_id": provider.id,
            "model_id": model_id,
            "thread_id": COACH_THREAD_ID,
            "board_run_id": uuid4().hex,
            "expected_board_revision": expected_revision,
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
        values = dict(getattr(state_snapshot, "values", None) or {})
        if body.resume_checkpoint:
            if pending or body.value is not None or not state_snapshot.next:
                raise ApiProblem(409, "COACH_RESUME_UNAVAILABLE", "There is no recoverable Coach turn.")
        elif pending is None:
            raise ApiProblem(
                409,
                "NO_PENDING_INTERRUPT",
                "There is no pending Recommendation Board update to resume.",
            )

        else:
            if body.interrupt_id is not None and body.interrupt_id != pending["interrupt_id"]:
                raise ApiProblem(409, "STALE_INTERRUPT", "The pending Coach update changed.")
            decision, payload = parse_legacy_board_decision(body.value)
            if decision == "edit":
                try:
                    BoardUpdateRequest.model_validate(payload)
                except ValidationError as exc:
                    raise ApiProblem(422, "INVALID_BOARD_DECISION", "The edited board has invalid fields.") from exc
        provider, model_id = resolve_provider_and_model(
            db_path,
            requested_provider_id=None if body.resume_checkpoint else body.provider_id,
            requested_model_id=None if body.resume_checkpoint else body.model_id,
            fallback_provider_id=values.get("provider_id"),
            fallback_model_id=values.get("model_id"),
            allow_first_enabled=True,
        )
        if body.resume_checkpoint:
            command = None
        else:
            update = {}
            if body.provider_id is not None or body.model_id is not None:
                update.update(provider_id=provider.id, model_id=model_id)
            command = Command(resume={
                pending["interrupt_id"]: {"legacy_interrupt": pending, "value": body.value},
            }, update=update)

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
