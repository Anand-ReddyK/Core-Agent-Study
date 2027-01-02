
"""REST endpoints for deterministic study session lifecycle management."""

import asyncio
from contextlib import closing
import logging
from pathlib import Path
import sqlite3
from typing import Any
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, ValidationError

from app.config import DEFAULT_LESSON_PAGE_THRESHOLD
from app.db import (
    connect_db,
    parse_iso_utc,
    session_is_non_empty_sql,
    utc_now_iso,
)
from app.features.live_study.diagnostics import clear_prompt_captures
from app.features.live_study.session_policy import (
    compute_active_seconds,
    find_resumable_learn_session,
    interval_view,
    transition_session_status,
)
from app.features.side_questions import list_side_question_groups
from app.domain.lesson_pages import auto_generate_low_score_lessons
from app.domain.research_progress import list_research_progress
from app.errors import ApiProblem, api_error_response
from app.interactions import Interaction
from app.run_attempt import AttemptStatus
from app.features.study_history.timeline import list_formal_assessments, record_lesson_page_event
from app.routers.common import (
    build_request_graph,
    dump_json,
    ensure_subject_exists,
    get_db_path,
    load_json,
    make_model_resolver,
)
from app.runtime.model_usage import build_session_usage_report
from app.runtime.recovery_policy import RECOVERY_MESSAGES, legacy_anchor_pending, legacy_research_pending
from app.runtime.runs import SessionRunRegistry
from app.runtime.readiness_gate import (
    READINESS_GATE_KEY,
    build_gate_data_for_new_session,
    build_gate_record,
    evaluate_learn_gate,
    format_gate_blocked_message,
    normalize_target_ids,
    recheck_gate_for_open_cycle,
)
from app.runtime.study_questions import ASSESSMENT_CONTRACT_KEY, AUTONOMOUS_ASSESSMENT_CONTRACT
from app.runtime.session_prefix import (
    FROZEN_PREFIX_KEY,
    build_prefix_data_for_new_session,
    ensure_frozen_prefix,
)
from app.runtime.session_summary import generate_and_save_session_summary
from app.runtime.streaming import extract_pending_interrupt
from app.runtime.study_questions import pending_question, resolved_questions
from app.schemas import (
    ActiveRunOut,
    SessionCreate,
    SessionResponse,
    SessionStatus,
    SessionStopResponse,
    SessionTurnOut,
    SessionTurnsResponse,
    SessionUpdate,
    LessonPageResponse,
)


router = APIRouter(prefix="/api/sessions", tags=["sessions"])

logger = logging.getLogger(__name__)


class ToolCallStateUpdate(BaseModel):
    undone: bool
    undone_message: str | None = None

SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "X-Accel-Buffering": "no",
}


def _get_run_registry(request: Request | None) -> SessionRunRegistry | None:
    if request is None:
        return None
    return getattr(request.app.state, "run_registry", None)


_SESSION_SELECT_SQL = """
SELECT s.*,
       COALESCE(tc.turn_count, 0) AS turn_count,
       tc.first_turn_at AS first_turn_at
FROM sessions s
LEFT JOIN (
    SELECT session_id, COUNT(*) AS turn_count, MIN(created_at) AS first_turn_at
    FROM session_turns
    GROUP BY session_id
) tc ON tc.session_id = s.id
"""


def _row_data(row: sqlite3.Row) -> dict[str, Any]:
    raw = load_json(row["data_json"], {})
    return raw if isinstance(raw, dict) else {}


def _is_row_non_empty(row: sqlite3.Row, turn_count: int) -> bool:
    if turn_count > 0:
        return True
    if float(row["active_seconds"] or 0.0) > 0:
        return True
    summary = row["summary"]
    return bool(summary and str(summary).strip())


def _compute_active_seconds(
    row: sqlite3.Row,
    *,
    turn_count: int,
    first_turn_at: str | None,
    now_iso: str,
) -> float:
    stored = float(row["active_seconds"] or 0.0)
    if not _is_row_non_empty(row, turn_count):
        return 0.0
    return compute_active_seconds(
        stored,
        status=str(row["status"]),
        data=_row_data(row),
        now_iso=now_iso,
    )


def _fetch_session_row(con: sqlite3.Connection, session_id: str) -> sqlite3.Row | None:
    return con.execute(f"{_SESSION_SELECT_SQL} WHERE s.id = ?", (session_id,)).fetchone()


def _row_to_session(
    row: sqlite3.Row,
    registry: SessionRunRegistry | None = None,
    *,
    now_iso: str | None = None,
) -> SessionResponse:
    active_info = registry.get_active_run_info(str(row["id"])) if registry is not None else None
    current_stage = active_info.get("current_stage") if isinstance(active_info, dict) else None
    active_stage_label = (
        str(current_stage.get("label") or current_stage.get("stage"))
        if isinstance(current_stage, dict)
        else None
    )
    keys = set(row.keys())
    turn_count = int(row["turn_count"]) if "turn_count" in keys else 0
    first_turn_at = row["first_turn_at"] if "first_turn_at" in keys else None
    resolved_now = now_iso or utc_now_iso()
    active_seconds = _compute_active_seconds(
        row,
        turn_count=turn_count,
        first_turn_at=first_turn_at,
        now_iso=resolved_now,
    )
    interval_started, interval_remaining = interval_view(
        _row_data(row),
        status=str(row["status"]),
        now_iso=resolved_now,
    )
    return SessionResponse(
        id=row["id"],
        subject_id=row["subject_id"],
        mode=row["mode"],
        targets=load_json(row["targets_json"], []),
        status=row["status"],
        provider_id=row["provider_id"],
        model_id=row["model_id"],
        thread_id=row["thread_id"],
        started_at=row["started_at"],
        ended_at=row["ended_at"],
        closed_at=row["closed_at"],
        active_seconds=active_seconds,
        wall_seconds=float(row["wall_seconds"]),
        active_interval_started_at=interval_started,
        active_interval_remaining_seconds=interval_remaining,
        summary=row["summary"],
        turn_count=turn_count,
        is_running=active_info is not None,
        active_stage=active_stage_label,
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _transition(
    db_path: Path,
    session_id: str,
    *,
    allowed_from: set[str],
    target_status: str,
    close: bool = False,
) -> SessionResponse:
    now_iso = utc_now_iso()
    transition = transition_session_status(
        db_path,
        session_id,
        target_status=target_status,
        allowed_from=allowed_from,
        close=close,
        now_iso=now_iso,
    )
    if transition.outcome == "not_found":
        raise ApiProblem(404, "SESSION_NOT_FOUND", f"Session '{session_id}' not found")
    if transition.outcome == "conflict":
        current = transition.current_status or "unknown"
        raise ApiProblem(
            status.HTTP_409_CONFLICT,
            "INVALID_SESSION_TRANSITION",
            f"Cannot transition session '{session_id}' from '{current}' to '{target_status}'",
        )
    with closing(connect_db(db_path)) as con:
        row = _fetch_session_row(con, session_id)
    if row is None:
        raise ApiProblem(404, "SESSION_NOT_FOUND", f"Session '{session_id}' not found")
    return _row_to_session(row, now_iso=now_iso)


@router.get("", response_model=list[SessionResponse])
def list_sessions(
    request: Request,
    subject_id: str | None = Query(default=None),
    session_status: SessionStatus | None = Query(default=None, alias="status"),
    exclude_empty: bool = Query(default=False),
    db_path: Path = Depends(get_db_path),
) -> list[SessionResponse]:
    registry = _get_run_registry(request)
    clauses: list[str] = []
    params: list[object] = []
    if subject_id is not None:
        clauses.append("s.subject_id = ?")
        params.append(subject_id)
    if session_status is not None:
        clauses.append("s.status = ?")
        params.append(session_status)
    if exclude_empty:
        clauses.append(session_is_non_empty_sql("s"))
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        rows = con.execute(
            f"{_SESSION_SELECT_SQL} {where_sql} ORDER BY s.started_at DESC, s.id DESC",
            params,
        ).fetchall()
        return [_row_to_session(row, registry, now_iso=now_iso) for row in rows]


@router.post("", response_model=SessionResponse, status_code=status.HTTP_201_CREATED)
def create_session(
    payload: SessionCreate,
    db_path: Path = Depends(get_db_path),
) -> SessionResponse | JSONResponse:
    now_iso = utc_now_iso()
    session_id = payload.id or f"sess-{uuid.uuid4().hex[:12]}"
    try:
        with closing(connect_db(db_path)) as con:
            with con:
                ensure_subject_exists(con, payload.subject_id)
                if payload.mode == "learn" and payload.targets and payload.id is None:
                    existing = find_resumable_learn_session(
                        con,
                        payload.subject_id,
                        payload.targets,
                    )
                    if existing is not None:
                        existing_id = str(existing["id"])
                        existing_targets = [
                            str(item).strip()
                            for item in load_json(existing["targets_json"], [])
                            if str(item).strip()
                        ]
                        record = recheck_gate_for_open_cycle(
                            db_path,
                            existing_id,
                            mode="learn",
                            subject_id=payload.subject_id,
                            target_ids=existing_targets,
                        )
                        readiness = record.get("readiness")
                        if not isinstance(readiness, dict):
                            readiness = {}
                        if not record.get("ready"):
                            return api_error_response(
                                status.HTTP_409_CONFLICT,
                                "pack_missing",
                                format_gate_blocked_message(readiness),
                                extra={"readiness": readiness},
                            )
                        ensure_frozen_prefix(
                            db_path,
                            existing_id,
                            mode="learn",
                            subject_id=payload.subject_id,
                            target_ids=existing_targets,
                        )
                        existing_row = _fetch_session_row(con, existing_id)
                        assert existing_row is not None
                        existing_response = _row_to_session(existing_row, now_iso=now_iso)
                        return JSONResponse(
                            content=existing_response.model_dump(mode="json"),
                            status_code=status.HTTP_200_OK,
                        )
                learn_readiness: dict[str, Any] | None = None
                if payload.mode == "learn":
                    learn_readiness = evaluate_learn_gate(
                        con, payload.subject_id, payload.targets
                    )
                    if payload.targets and not learn_readiness["ready"]:
                        return api_error_response(
                            status.HTTP_409_CONFLICT,
                            "pack_missing",
                            format_gate_blocked_message(learn_readiness),
                            extra={"readiness": learn_readiness},
                        )
                session_data: dict[str, Any] = {}
                if payload.mode == "interview":
                    session_data[ASSESSMENT_CONTRACT_KEY] = AUTONOMOUS_ASSESSMENT_CONTRACT
                if payload.mode in {"learn", "revise"}:
                    session_data = build_prefix_data_for_new_session(
                        db_path,
                        mode=payload.mode,
                        subject_id=payload.subject_id,
                        target_ids=payload.targets,
                    )
                if payload.mode == "learn" and learn_readiness is not None:
                    session_data.update(
                        build_gate_data_for_new_session(
                            readiness=learn_readiness,
                            mode="learn",
                            subject_id=payload.subject_id,
                            target_ids=payload.targets,
                        )
                    )
                con.execute(
                    """
                    INSERT INTO sessions (
                        id, subject_id, mode, targets_json, status,
                        provider_id, model_id, thread_id,
                        data_json, started_at, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, 'active', ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        session_id,
                        payload.subject_id,
                        payload.mode,
                        dump_json(payload.targets),
                        payload.provider_id,
                        payload.model_id,
                        session_id,
                        dump_json(session_data),
                        now_iso,
                        now_iso,
                        now_iso,
                    ),
                )
                row = _fetch_session_row(con, session_id)
                assert row is not None
                return _row_to_session(row, now_iso=now_iso)
    except sqlite3.IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Session '{session_id}' already exists",
        ) from exc


@router.get("/{session_id}", response_model=SessionResponse)
def get_session(
    session_id: str,
    request: Request,
    db_path: Path = Depends(get_db_path),
) -> SessionResponse:
    registry = _get_run_registry(request)
    with closing(connect_db(db_path)) as con:
        row = _fetch_session_row(con, session_id)
        if row is None:
            raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found")
        return _row_to_session(row, registry)


def _prepare_session_identity_data(
    con: sqlite3.Connection,
    db_path: Path,
    *,
    subject_id: str,
    previous_mode: str,
    next_mode: str,
    next_targets: list[str],
    current_data: Any,
) -> tuple[dict[str, Any], bool, dict[str, Any] | None]:
    """Build gate/prefix metadata for a new session mode/target identity.

    Returns (next_data, changed, blocked_readiness). When blocked_readiness is
    not None the caller must not persist the identity change.
    """
    next_data = dict(current_data) if isinstance(current_data, dict) else {}
    data_changed = False
    if next_mode == "learn":
        readiness = evaluate_learn_gate(con, subject_id, next_targets)
        if next_targets and not readiness["ready"]:
            return next_data, False, readiness
        next_data[READINESS_GATE_KEY] = build_gate_record(
            readiness=readiness,
            mode="learn",
            subject_id=subject_id,
            target_ids=next_targets,
            success_emitted=False,
        )
        data_changed = True
    elif str(next_mode) != str(previous_mode):
        if next_data.pop(READINESS_GATE_KEY, None) is not None:
            data_changed = True
    # Prompt-inspector snapshots belong to the mode/targets identity; drop any
    # stale opening/latest snapshot before the new identity can capture again.
    if clear_prompt_captures(next_data):
        data_changed = True
    if str(next_mode) in {"learn", "revise"}:
        # Treat an explicit mode/target change as a new open: replace the old
        # frozen prefix with one for the new identity.
        next_data.pop(FROZEN_PREFIX_KEY, None)
        next_data.update(
            build_prefix_data_for_new_session(
                db_path,
                mode=str(next_mode),
                subject_id=subject_id,
                target_ids=next_targets,
                formal_assessments=next_data.get(ASSESSMENT_CONTRACT_KEY) == AUTONOMOUS_ASSESSMENT_CONTRACT,
            )
        )
        data_changed = True
    elif next_data.pop(FROZEN_PREFIX_KEY, None) is not None:
        data_changed = True
    return next_data, data_changed, None


def apply_session_target_override(
    db_path: Path,
    session_id: str,
    *,
    targets: list[str],
) -> None:
    """Apply a per-turn target override as a session target update/new open."""
    requested_targets = normalize_target_ids(targets)
    with closing(connect_db(db_path)) as con:
        with con:
            row = con.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
            if row is None:
                raise ApiProblem(404, "SESSION_NOT_FOUND", f"Session '{session_id}' not found")
            previous_targets = [
                str(item).strip()
                for item in load_json(row["targets_json"], [])
                if str(item).strip()
            ]
            if normalize_target_ids(requested_targets) == normalize_target_ids(previous_targets):
                return
            next_data, data_changed, blocked = _prepare_session_identity_data(
                con,
                db_path,
                subject_id=str(row["subject_id"]),
                previous_mode=str(row["mode"]),
                next_mode=str(row["mode"]),
                next_targets=requested_targets,
                current_data=load_json(row["data_json"], {}),
            )
            if blocked is not None:
                raise ApiProblem(
                    409,
                    "pack_missing",
                    format_gate_blocked_message(blocked),
                    extra={"readiness": blocked},
                )
            now_iso = utc_now_iso()
            set_clauses = ["targets_json = ?", "updated_at = ?"]
            params: list[Any] = [dump_json(requested_targets), now_iso]
            if data_changed:
                set_clauses.append("data_json = ?")
                params.append(dump_json(next_data))
            params.append(session_id)
            con.execute(
                f"UPDATE sessions SET {', '.join(set_clauses)} WHERE id = ?",
                tuple(params),
            )


@router.patch("/{session_id}", response_model=SessionResponse)
def update_session(
    session_id: str,
    payload: SessionUpdate,
    db_path: Path = Depends(get_db_path),
) -> SessionResponse | JSONResponse:
    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            row = con.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found")
            updates = payload.model_dump(exclude_unset=True)
            previous_mode = str(row["mode"])
            previous_targets = load_json(row["targets_json"], [])
            next_mode = updates.get("mode", row["mode"])
            next_targets = (
                updates["targets"]
                if "targets" in updates and payload.targets is not None
                else previous_targets
            )
            mode_changed = str(next_mode) != previous_mode
            targets_changed = "targets" in updates and next_targets != previous_targets
            next_data = load_json(row["data_json"], {})
            next_data = next_data if isinstance(next_data, dict) else {}
            data_changed = False
            if mode_changed or targets_changed:
                next_data, data_changed, blocked = _prepare_session_identity_data(
                    con,
                    db_path,
                    subject_id=str(row["subject_id"]),
                    previous_mode=previous_mode,
                    next_mode=str(next_mode),
                    next_targets=next_targets,
                    current_data=next_data,
                )
                if blocked is not None:
                    return api_error_response(
                        status.HTTP_409_CONFLICT,
                        "pack_missing",
                        format_gate_blocked_message(blocked),
                        extra={"readiness": blocked},
                    )
            set_clauses = [
                "mode = ?",
                "targets_json = ?",
                "summary = ?",
                "provider_id = ?",
                "model_id = ?",
                "updated_at = ?",
            ]
            params: list[Any] = [
                next_mode,
                dump_json(next_targets),
                updates["summary"] if "summary" in updates else row["summary"],
                updates["provider_id"] if "provider_id" in updates else row["provider_id"],
                updates["model_id"] if "model_id" in updates else row["model_id"],
                now_iso,
            ]
            if data_changed:
                set_clauses.append("data_json = ?")
                params.append(dump_json(next_data))
            params.append(session_id)
            con.execute(
                f"UPDATE sessions SET {', '.join(set_clauses)} WHERE id = ?",
                tuple(params),
            )
            updated = _fetch_session_row(con, session_id)
            assert updated is not None
            return _row_to_session(updated, now_iso=now_iso)


@router.get("/{session_id}/usage")
def get_session_usage(
    session_id: str,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    report = build_session_usage_report(db_path, session_id)
    if report is None:
        raise ApiProblem(404, "SESSION_NOT_FOUND", f"Session '{session_id}' not found.")
    return report


@router.get("/{session_id}/turns", response_model=SessionTurnsResponse)
async def list_session_turns(
    session_id: str,
    request: Request,
    db_path: Path = Depends(get_db_path),
) -> SessionTurnsResponse:
    with closing(connect_db(db_path)) as con:
        session = con.execute(
            "SELECT id, mode, thread_id FROM sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
    if session is None:
        raise ApiProblem(404, "SESSION_NOT_FOUND", f"Session '{session_id}' not found")
    thread_id = session["thread_id"] or session_id
    mode = str(session["mode"])
    graph = build_request_graph(
        request, require_checkpointer=False, mode=mode, db_path=db_path,
    )
    state_snapshot = await graph.aget_state({"configurable": {"thread_id": thread_id}}) if graph is not None else None

    # A producer may settle while reading its checkpoint. Read the committed
    # turns afterwards so a snapshot that sees no producer includes its result.
    with closing(connect_db(db_path)) as con:
        con.execute("BEGIN")
        session = con.execute(
            "SELECT id, mode, status, thread_id, data_json FROM sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
        if session is None:
            raise ApiProblem(404, "SESSION_NOT_FOUND", f"Session '{session_id}' not found")
        rows = con.execute(
            "SELECT * FROM session_turns WHERE session_id = ? ORDER BY position ASC",
            (session_id,),
        ).fetchall()
        progress_history = list_research_progress(con, session_id) if session["mode"] == "research" else []
        assessments = list_formal_assessments(con, session_id)
    if mode != session["mode"] or thread_id != (session["thread_id"] or session_id):
        thread_id = session["thread_id"] or session_id
        mode = str(session["mode"])
        state_snapshot = None
    side_question_groups = list_side_question_groups(
        session["data_json"],
        session_status=str(session["status"]),
    )

    turns = [
        SessionTurnOut(
            id=row["id"],
            session_id=row["session_id"],
            role=row["role"],
            content=row["content"],
            thinking=row["thinking"],
            tool_calls=load_json(row["tool_calls_json"], []),
            provider_id=row["provider_id"],
            model_id=row["model_id"],
            metadata=load_json(row["metadata_json"], {}),
            position=int(row["position"]),
            created_at=row["created_at"],
        )
        for row in rows
    ]
    pending_interrupt = (
        extract_pending_interrupt(state_snapshot, thread_id=thread_id)
        if state_snapshot is not None else None
    )
    interactions: dict[str, Interaction] = {}
    for turn in turns:
        items = turn.metadata.get("interactions")
        for item in items if isinstance(items, list) else []:
            try:
                interaction = Interaction.model_validate(item)
            except ValidationError:
                continue
            interactions[interaction.id] = interaction
    if state_snapshot is not None:
        for interaction in resolved_questions((state_snapshot.values or {}).get("messages", [])):
            interactions[interaction.id] = interaction

    registry = _get_run_registry(request)
    active_info = await asyncio.to_thread(registry.get_active_run_info, session_id) if registry is not None else None
    attempt = await asyncio.to_thread(registry.claims.latest, session_id) if registry is not None else None
    recovery = None
    if attempt is not None:
        if attempt.status.stopped or attempt.status.abandons_checkpoint:
            pending_interrupt = None
        detail = attempt.detail
        if detail in RECOVERY_MESSAGES:
            recovery = {"status": attempt.status, "detail": detail, "message": RECOVERY_MESSAGES[detail]}
    if (attempt is None or attempt.status in {AttemptStatus.WAITING, AttemptStatus.FAILED}) and legacy_anchor_pending(mode, state_snapshot):
        pending_interrupt = None
        detail = "operation_unavailable"
        recovery = {"status": "paused", "detail": detail, "message": RECOVERY_MESSAGES[detail]}
    retired_research = legacy_research_pending(mode, state_snapshot)
    if retired_research:
        pending_interrupt = None
        detail = "legacy_research_review"
        recovery = {"status": "paused", "detail": detail, "message": RECOVERY_MESSAGES[detail]}
    active_run = ActiveRunOut.model_validate(active_info) if active_info is not None else None
    stalled_at: list[str] = []
    if active_run is None and pending_interrupt is None and state_snapshot is not None and not retired_research:
        stalled_at = [str(node) for node in (getattr(state_snapshot, "next", None) or ())]
    if stalled_at and attempt is None and recovery is None:
        detail = "incompatible_checkpoint"
        recovery = {"status": "paused", "detail": detail, "message": RECOVERY_MESSAGES[detail]}

    question = pending_question(pending_interrupt)
    if question is not None:
        saved = interactions.get(question.id)
        if saved is None or (saved.status == "pending" and saved.revision <= question.revision):
            interactions[question.id] = question
        else:
            question = saved if saved.status == "pending" else None
        pending_interrupt = None
    for interaction in interactions.values():
        if interaction.status == "pending" and (question is None or interaction.id != question.id or session["status"] == "closed"):
            interaction.status = "cancelled"

    return SessionTurnsResponse(
        session_id=session_id,
        thread_id=thread_id,
        session_status=str(session["status"]),
        turns=turns,
        has_pending_interrupt=pending_interrupt is not None,
        pending_interrupt=pending_interrupt,
        interactions=list(interactions.values()),
        assessment_receipts=assessments,
        active_run=active_run,
        stalled_at=stalled_at,
        run_recovery=recovery,
        side_question_groups=side_question_groups,
        progress=progress_history[0] if progress_history else None,
        progress_history=progress_history[1:],
    )


@router.patch("/{session_id}/turns/{turn_id}/tool-calls/{call_id}")
def update_turn_tool_call_state(
    session_id: str,
    turn_id: str,
    call_id: str,
    payload: ToolCallStateUpdate,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    with closing(connect_db(db_path)) as con:
        try:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute(
                "SELECT tool_calls_json FROM session_turns WHERE id = ? AND session_id = ?",
                (turn_id, session_id),
            ).fetchone()
            if row is None:
                raise ApiProblem(
                    404,
                    "TURN_NOT_FOUND",
                    f"Turn '{turn_id}' not found in session '{session_id}'",
                )
            tool_calls = load_json(row["tool_calls_json"], [])
            if not isinstance(tool_calls, list):
                tool_calls = []
            matched: dict[str, Any] | None = None
            for entry in tool_calls:
                if isinstance(entry, dict) and entry.get("call_id") == call_id:
                    entry["undone"] = payload.undone
                    if payload.undone_message is not None:
                        entry["undone_message"] = payload.undone_message
                    else:
                        entry.pop("undone_message", None)
                    matched = entry
                    break
            if matched is None:
                raise ApiProblem(
                    404,
                    "TOOL_CALL_NOT_FOUND",
                    f"Tool call '{call_id}' not found in turn '{turn_id}'",
                )
            con.execute(
                "UPDATE session_turns SET tool_calls_json = ? WHERE id = ? AND session_id = ?",
                (dump_json(tool_calls), turn_id, session_id),
            )
            con.commit()
            return matched
        except Exception:
            if con.in_transaction:
                con.rollback()
            raise


@router.get("/{session_id}/run/stream")
async def stream_active_session_run(
    session_id: str,
    request: Request,
    db_path: Path = Depends(get_db_path),
) -> StreamingResponse:
    with closing(connect_db(db_path)) as con:
        session = con.execute("SELECT id FROM sessions WHERE id = ?", (session_id,)).fetchone()
    if session is None:
        raise ApiProblem(404, "SESSION_NOT_FOUND", f"Session '{session_id}' not found")
    registry = _get_run_registry(request)
    cursor = request.headers.get("Last-Event-ID")
    after = 0
    run = None
    if registry is not None:
        if cursor is not None:
            run, after = registry.get_replay(session_id, cursor)
        else:
            run = await asyncio.to_thread(registry.get_live_run, session_id)
    if registry is None or run is None:
        raise ApiProblem(
            404,
            "NO_ACTIVE_RUN",
            f"Session '{session_id}' has no active run to stream.",
        )
    return StreamingResponse(
        registry.subscribe(run, after=after),
        media_type="text/event-stream",
        headers={**SSE_HEADERS, "X-Stream-Cursor": run.cursor()},
    )


@router.post("/{session_id}/stop", response_model=SessionStopResponse)
async def stop_session_run(
    session_id: str,
    request: Request,
    db_path: Path = Depends(get_db_path),
) -> SessionStopResponse:
    with closing(connect_db(db_path)) as con:
        session = con.execute("SELECT id, status FROM sessions WHERE id = ?", (session_id,)).fetchone()
    if session is None:
        raise ApiProblem(404, "SESSION_NOT_FOUND", f"Session '{session_id}' not found")
    registry = _get_run_registry(request)
    if registry is None:
        return SessionStopResponse(
            session_id=session_id,
            stopped=False,
            session_status=str(session["status"]),
            run_status=None,
        )
    result = await registry.stop_run(db_path, session_id)
    return SessionStopResponse.model_validate(result)


@router.post("/{session_id}/pause", response_model=SessionResponse)
def pause_session(session_id: str, db_path: Path = Depends(get_db_path)) -> SessionResponse:
    return _transition(db_path, session_id, allowed_from={"active"}, target_status="paused")


@router.post("/{session_id}/resume", response_model=SessionResponse)
def resume_session(
    session_id: str,
    db_path: Path = Depends(get_db_path),
) -> SessionResponse | JSONResponse:
    with closing(connect_db(db_path)) as con:
        cached_row = con.execute(
            "SELECT status, mode, subject_id, targets_json FROM sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
    if (
        cached_row is not None
        and str(cached_row["status"]) == "paused"
        and str(cached_row["mode"]) == "learn"
    ):
        subject_id = str(cached_row["subject_id"])
        targets = [
            str(item).strip()
            for item in load_json(cached_row["targets_json"], [])
            if str(item).strip()
        ]
        record = recheck_gate_for_open_cycle(
            db_path,
            session_id,
            mode="learn",
            subject_id=subject_id,
            target_ids=targets,
        )
        readiness = record["readiness"]
        if not record.get("ready"):
            return api_error_response(
                status.HTTP_409_CONFLICT,
                "pack_missing",
                format_gate_blocked_message(readiness),
                extra={"readiness": readiness},
            )
        response = _transition(
            db_path, session_id, allowed_from={"paused"}, target_status="active"
        )
        ensure_frozen_prefix(
            db_path,
            session_id,
            mode="learn",
            subject_id=subject_id,
            target_ids=targets,
        )
        return response

    response = _transition(db_path, session_id, allowed_from={"paused"}, target_status="active")
    with closing(connect_db(db_path)) as con:
        row = con.execute(
            "SELECT mode, subject_id, targets_json, data_json FROM sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
    if row is not None and str(row["mode"]) in {"learn", "revise"}:
        targets = [
            str(item).strip()
            for item in load_json(row["targets_json"], [])
            if str(item).strip()
        ]
        ensure_frozen_prefix(
            db_path,
            session_id,
            mode=str(row["mode"]),
            subject_id=str(row["subject_id"]),
            target_ids=targets,
        )
    return response


class SessionCloseResponse(SessionResponse):
    session_summary: dict[str, Any] | None = None
    lesson_pages: list[LessonPageResponse] = Field(default_factory=list)


@router.post("/{session_id}/close", response_model=SessionCloseResponse)
async def close_session(
    session_id: str,
    request: Request,
    db_path: Path = Depends(get_db_path),
) -> SessionCloseResponse:
    registry = _get_run_registry(request)
    if registry is not None:
        if registry.get_active_run(session_id) is not None:
            await registry.stop_run(db_path, session_id)
        else:
            await registry.wait_for_pending_runs(session_id)
    closed = _transition(
        db_path,
        session_id,
        allowed_from={"active", "paused"},
        target_status="closed",
        close=True,
    )
    summary = await generate_and_save_session_summary(
        db_path,
        session_id,
        model_resolver=make_model_resolver(request, db_path),
    )
    if summary is not None:
        with closing(connect_db(db_path)) as con:
            row = _fetch_session_row(con, session_id)
            if row is not None:
                closed = _row_to_session(row)
    lesson_pages: list[dict[str, Any]] = []
    if summary is not None or closed.turn_count > 0:
        settings = getattr(request.app.state, "settings", None)
        default_threshold = float(
            getattr(settings, "lesson_page_threshold", DEFAULT_LESSON_PAGE_THRESHOLD)
            if settings is not None
            else DEFAULT_LESSON_PAGE_THRESHOLD
        )
        try:
            lesson_pages = auto_generate_low_score_lessons(
                db_path,
                session_id,
                default_threshold=default_threshold,
            )
        except Exception:
            logger.warning(
                "Lesson Page auto-generation failed on close for session %s",
                session_id,
                exc_info=True,
            )
    for page in lesson_pages:
        try:
            record_lesson_page_event(
                db_path,
                session_id=session_id,
                subject_id=str(page.get("subject_id") or closed.subject_id),
                page=page,
            )
        except Exception:
            logger.warning(
                "Failed to record Lesson Page timeline event for session %s",
                session_id,
                exc_info=True,
            )
    return SessionCloseResponse(
        **closed.model_dump(),
        session_summary=summary,
        lesson_pages=[LessonPageResponse(**page) for page in lesson_pages],
    )
