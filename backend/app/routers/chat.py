
"""SSE chat streaming and interrupt-resume endpoints."""

from __future__ import annotations

from contextlib import aclosing, closing
from pathlib import Path
import sqlite3
from typing import Any
import uuid

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from langchain_core.messages import HumanMessage
from langgraph.types import Command

from app.db import active_run_fence, connect_db, load_json, utc_now_iso
from app.domain.providers import provider_secrets
from app.errors import ApiProblem
from app.features.live_study.session_policy import (
    record_learner_action,
    session_has_turns,
)
from app.features.side_questions import (
    build_quoted_main_content,
    build_side_question_model_content,
    freeze_after_successful_main_stream,
    generate_side_question_title,
    get_side_question_title_settings,
    normalize_side_question_quote,
    prepare_side_question_group,
    requested_side_question,
    resume_side_question_metadata,
    side_turn_metadata,
    update_side_question_group_title,
)
from app.routers.common import (
    build_request_graph,
    get_db_path,
    make_model_resolver,
    resolve_provider_and_model,
)
from app.routers.sessions import apply_session_target_override
from app.runtime.live_verification import verify_learn_turn
from app.runtime.readiness_gate import normalize_target_ids
from app.runtime.recovery_policy import RECOVERY_MESSAGES, RESUMABLE_ANCHOR_DETAILS, legacy_anchor_pending
from app.runtime.run_budget import LEARN_GRAPH_RECURSION_LIMIT
from app.runtime.run_envelope import (
    LEARN_WORKFLOW_NAME,
    LEARN_WORKFLOW_VERSION,
    continue_learn_run_envelope,
    create_learn_run_envelope,
    load_run_envelope,
    persist_run_envelope,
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
    return request.app.state.run_registry


def _session_targets(session: sqlite3.Row) -> list[str]:
    raw_targets = load_json(session["targets_json"], [])
    return (
        [str(item) for item in raw_targets if str(item).strip()]
        if isinstance(raw_targets, list)
        else []
    )


def _check_resume_allowed(registry: SessionRunRegistry, session_id: str, envelope: dict | None) -> None:
    latest = registry.claims.latest(session_id)
    status = latest["status"] if latest is not None else None
    if status in {"cancelled", "stopping"} or (envelope or {}).get("status") == "cancelled":
        raise ApiProblem(409, "RUN_CANCELLED", "This run was stopped. Send a new message to start a fresh run.")
    if status == "expired":
        raise ApiProblem(409, "RUN_EXPIRED", RECOVERY_MESSAGES["deadline_seconds"])
    if status == "paused" and latest["detail"] not in RESUMABLE_ANCHOR_DETAILS:
        raise _recovery_paused(latest["detail"])


def _recovery_paused(detail: str) -> ApiProblem:
    code = "OPERATION_UNAVAILABLE" if detail == "operation_unavailable" else "RUN_RECOVERY_PAUSED"
    return ApiProblem(409, code, RECOVERY_MESSAGES.get(detail, RECOVERY_MESSAGES["recovery_unavailable"]))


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


@router.post("/stream")
async def chat_stream(
    body: ChatStreamRequest,
    request: Request,
    db_path: Path = Depends(get_db_path),
) -> StreamingResponse:
    session = _load_open_session(db_path, body.session_id)
    registry = _get_run_registry(request)
    thread_id = str(session["thread_id"] or session["id"])
    session_mode = str(session["mode"])
    if body.resume_checkpoint:
        _check_resume_allowed(registry, body.session_id, load_run_envelope(db_path, body.session_id))
    # Reserve the session run before any await or session mutation so concurrent
    # main/side sends cannot both append turns and one strand orphaned state.
    assistant_turn_id = f"turn-{uuid.uuid4().hex[:12]}"
    run = registry.reserve_run(
        session_id=body.session_id,
        thread_id=thread_id,
        mode=session_mode,
        provider_id=None,
        model_id=None,
        turn_id=assistant_turn_id,
    )
    fence_token = active_run_fence.set(run.fence)
    launched = False
    try:
        session = _load_open_session(db_path, body.session_id)
        thread_id = run.thread_id = str(session["thread_id"] or session["id"])
        session_mode = run.mode = str(session["mode"])
        provider, model_id = resolve_provider_and_model(
            db_path,
            requested_provider_id=body.provider_id,
            requested_model_id=body.model_id,
            fallback_provider_id=session["provider_id"],
            fallback_model_id=session["model_id"],
        )
        run.provider_id, run.model_id = provider.id, model_id
        existing_learn_envelope = load_run_envelope(db_path, body.session_id) if session_mode == "learn" else None
        if body.resume_checkpoint:
            _check_resume_allowed(registry, body.session_id, existing_learn_envelope)
        raw_targets = _session_targets(session)
        override_targets = (
            normalize_target_ids(body.subtopic_ids)
            if body.subtopic_ids is not None and session_mode in {"learn", "revise"}
            else None
        )
        config = {"configurable": {"thread_id": thread_id}}
        if session_mode == "learn":
            config["recursion_limit"] = LEARN_GRAPH_RECURSION_LIMIT
        graph = _build_graph(request, db_path, mode=session_mode)
        effective_targets = override_targets if override_targets is not None else (
            [str(item).strip() for item in body.subtopic_ids if str(item).strip()]
            if body.subtopic_ids is not None
            else raw_targets
        )

        state_snapshot = await graph.aget_state(config)
        pending = extract_pending_interrupt(state_snapshot, thread_id=thread_id)
        latest = registry.claims.latest(body.session_id)
        stalled = getattr(state_snapshot, "next", None)
        legacy_anchor = legacy_anchor_pending(session_mode, state_snapshot)
        if body.resume_checkpoint and legacy_anchor:
            raise _recovery_paused("operation_unavailable")
        abandoned = legacy_anchor or (
            latest["status"] in {"cancelled", "paused", "expired"}
            if latest is not None
            else bool(stalled) and pending is None
        )
        if not body.resume_checkpoint and abandoned:
            # A new message must not enter an abandoned checkpoint's pending node.
            thread_id = run.thread_id = f"thread-{uuid.uuid4().hex}"
            config["configurable"]["thread_id"] = thread_id
            state_snapshot = await graph.aget_state(config)
        elif pending is not None:
            raise ApiProblem(
                409,
                "PENDING_INTERRUPT",
                "Resolve the pending interrupt before sending a new message.",
            )
        if body.resume_checkpoint:
            if not stalled:
                raise ApiProblem(
                    409,
                    "NO_CHECKPOINT_TO_RESUME",
                    f"Session '{body.session_id}' has no stalled checkpoint to resume.",
                )
            if latest is None:
                raise _recovery_paused("incompatible_checkpoint")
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
        if override_targets is not None and override_targets != normalize_target_ids(raw_targets):
            apply_session_target_override(db_path, body.session_id, targets=override_targets)

        side_question = requested_side_question(body)
        turn_metadata: dict[str, Any] = {}
        is_main_send = False
        main_user_turn_id: str | None = None
        side_quote: dict[str, Any] | None = None
        side_group: dict[str, Any] | None = None
        side_group_created = False
        model_message_content = body.message
        # Validate and prepare quote/group before creating or persisting a Learn
        # Run Envelope so a rejected side question leaves the previous envelope intact.
        if not body.resume_checkpoint and not body.opener:
            if side_question is not None:
                side_quote = normalize_side_question_quote(
                    db_path,
                    body.session_id,
                    side_question.get("quote"),
                )
                side_group, side_group_created = prepare_side_question_group(
                    db_path,
                    body.session_id,
                    group_id=side_question.get("group_id"),
                    quote=side_quote,
                    question=body.message,
                )
            else:
                is_main_send = True
                main_quote = normalize_side_question_quote(
                    db_path,
                    body.session_id,
                    getattr(body, "quote", None),
                )
                if main_quote is not None:
                    turn_metadata = {"quote": main_quote}
                model_message_content = build_quoted_main_content(
                    body.message,
                    main_quote,
                )

        learn_envelope: dict[str, Any] | None = None
        if session_mode == "learn":
            objective = (
                "Start a guided Learn session."
                if body.opener
                else str(body.message or "").strip()
            )
            if body.resume_checkpoint:
                learn_envelope = continue_learn_run_envelope(
                    existing_learn_envelope,
                    run_id=run.run_id,
                    objective=objective or "Resume stalled Learn checkpoint.",
                    subject_id=str(session["subject_id"]),
                    target_subtopic_ids=effective_targets,
                    provider_id=provider.id,
                    model_id=model_id,
                )
            else:
                learn_envelope = create_learn_run_envelope(
                    run_id=run.run_id,
                    objective=objective,
                    subject_id=str(session["subject_id"]),
                    target_subtopic_ids=effective_targets,
                    provider_id=provider.id,
                    model_id=model_id,
                    previous_envelope=existing_learn_envelope,
                )
        run.run_id = learn_envelope["run_id"] if learn_envelope else run.run_id
        user_turn_id = f"turn-{uuid.uuid4().hex[:12]}" if not (body.resume_checkpoint or body.opener) else None
        registry.claims.admit(
            run.fence, run_id=run.run_id, thread_id=thread_id,
            admission={
                "mode": session_mode, "subject_id": str(session["subject_id"]),
                "provider_id": provider.id, "model_id": model_id, "targets": effective_targets,
                "user_turn_id": user_turn_id,
                "input_checkpoint_id": state_snapshot.config["configurable"].get("checkpoint_id"),
                "message_count": len((state_snapshot.values or {}).get("messages") or []),
            },
        )
        if learn_envelope is not None:
            persist_run_envelope(db_path, body.session_id, learn_envelope)

        if body.resume_checkpoint:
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
            graph_input: Any = None
        elif body.opener:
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
            if learn_envelope is not None:
                graph_input["run_envelope"] = learn_envelope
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
            if side_group is not None:
                group = side_group
                group_id = str(group["id"])
                if side_group_created:
                    title_settings = get_side_question_title_settings(db_path)
                    if title_settings.get("configured"):
                        generated_title = await generate_side_question_title(
                            make_model_resolver(request, db_path),
                            provider_id=str(title_settings["provider_id"]),
                            model_id=str(title_settings["model_id"]),
                            session_id=body.session_id,
                            question=body.message,
                            quote_text=(side_quote or {}).get("text"),
                        )
                        if generated_title:
                            updated_group = update_side_question_group_title(
                                db_path,
                                body.session_id,
                                group_id,
                                generated_title,
                                source="model",
                            )
                            if updated_group is not None:
                                group = updated_group
                turn_metadata = side_turn_metadata(group_id, side_quote)
                model_message_content = build_side_question_model_content(
                    body.message,
                    side_quote,
                )
            user_turn = append_session_turn(
                db_path,
                session_id=body.session_id,
                role="user",
                content=body.message,
                provider_id=provider.id,
                model_id=model_id,
                metadata=dict(turn_metadata),
                turn_id=user_turn_id,
            )
            main_user_turn_id = str(user_turn["id"])
            graph_input = {
                "messages": [HumanMessage(content=model_message_content, id=user_turn_id)],
                "provider_id": provider.id,
                "model_id": model_id,
                "session_id": body.session_id,
            }
            if learn_envelope is not None:
                graph_input["run_envelope"] = learn_envelope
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
        verification_runner = _build_verification_runner(
            request,
            db_path,
            mode=session_mode,
            subject_id=str(session["subject_id"]),
            session_id=body.session_id,
            targets=effective_targets,
            provider_id=provider.id,
            model_id=model_id,
        )

        async def _stream_factory():
            async with aclosing(stream_graph_events(
                graph,
                graph_input,
                config,
                db_path=db_path,
                session_id=body.session_id,
                thread_id=thread_id,
                turn_id=assistant_turn_id,
                provider_id=provider.id,
                model_id=model_id,
                secrets=secrets,
                verification_runner=verification_runner,
                turn_metadata=turn_metadata,
                run_envelope=learn_envelope,
                classify_tool_errors=session_mode == "learn",
            )) as frames:
                if is_main_send:
                    async for frame in freeze_after_successful_main_stream(
                        frames, db_path=db_path, session_id=body.session_id,
                        frozen_by_turn_id=main_user_turn_id,
                    ):
                        yield frame
                else:
                    async for frame in frames:
                        yield frame

        run = await registry.launch_run(
            run,
            db_path=db_path,
            stream_factory=_stream_factory,
        )
        launched = True
        return StreamingResponse(
            registry.subscribe(run),
            media_type="text/event-stream",
            headers={**SSE_HEADERS, "X-Stream-Cursor": run.cursor()},
        )
    finally:
        active_run_fence.reset(fence_token)
        if not launched:
            registry.release_run(run)


@router.post("/resume")
async def chat_resume(
    body: ChatResumeRequest,
    request: Request,
    db_path: Path = Depends(get_db_path),
) -> StreamingResponse:
    session = _load_open_session(db_path, body.session_id)
    registry = _get_run_registry(request)
    thread_id = str(session["thread_id"] or session["id"])
    session_mode = str(session["mode"])
    _check_resume_allowed(registry, body.session_id, load_run_envelope(db_path, body.session_id))
    assistant_turn_id = f"turn-{uuid.uuid4().hex[:12]}"
    run = registry.reserve_run(
        session_id=body.session_id,
        thread_id=thread_id,
        mode=session_mode,
        provider_id=None,
        model_id=None,
        turn_id=assistant_turn_id,
    )
    fence_token = active_run_fence.set(run.fence)
    launched = False
    try:
        session = _load_open_session(db_path, body.session_id)
        thread_id = run.thread_id = str(session["thread_id"] or session["id"])
        session_mode = run.mode = str(session["mode"])
        provider, model_id = resolve_provider_and_model(
            db_path,
            requested_provider_id=body.provider_id,
            requested_model_id=body.model_id,
            fallback_provider_id=session["provider_id"],
            fallback_model_id=session["model_id"],
        )
        run.provider_id, run.model_id = provider.id, model_id
        existing_learn_envelope = load_run_envelope(db_path, body.session_id) if session_mode == "learn" else None
        _check_resume_allowed(registry, body.session_id, existing_learn_envelope)
        config = {"configurable": {"thread_id": thread_id}}
        if session_mode == "learn":
            config["recursion_limit"] = LEARN_GRAPH_RECURSION_LIMIT
        graph = _build_graph(request, db_path, mode=session_mode)

        state_snapshot = await graph.aget_state(config)
        if legacy_anchor_pending(session_mode, state_snapshot):
            raise _recovery_paused("operation_unavailable")
        pending = extract_pending_interrupt(state_snapshot, thread_id=thread_id)
        if pending is None:
            raise ApiProblem(
                409,
                "NO_PENDING_INTERRUPT",
                f"Session '{body.session_id}' has no pending interrupt to resume.",
            )
        checkpoint_workflow = (state_snapshot.values.get("run_envelope") or {}).get("workflow")
        if session_mode == "learn" and checkpoint_workflow and checkpoint_workflow != {
            "name": LEARN_WORKFLOW_NAME, "version": LEARN_WORKFLOW_VERSION,
        }:
            raise ApiProblem(409, "RUN_RECOVERY_PAUSED", RECOVERY_MESSAGES["incompatible_checkpoint"])

        update_fields: dict[str, Any] = {}
        if body.provider_id is not None or body.model_id is not None:
            _persist_session_selection(
                db_path,
                body.session_id,
                provider_id=provider.id,
                model_id=model_id,
                thread_id=thread_id,
            )
            update_fields.update({"provider_id": provider.id, "model_id": model_id})
        learn_envelope: dict[str, Any] | None = None
        if session_mode == "learn":
            learn_envelope = continue_learn_run_envelope(
                existing_learn_envelope,
                run_id=run.run_id,
                objective="Resume Learn session.",
                subject_id=str(session["subject_id"]),
                target_subtopic_ids=_session_targets(session),
                provider_id=provider.id,
                model_id=model_id,
            )
            update_fields["run_envelope"] = learn_envelope
        run.run_id = learn_envelope["run_id"] if learn_envelope else run.run_id
        registry.claims.admit(
            run.fence, run_id=run.run_id, thread_id=thread_id,
            admission={
                "mode": session_mode, "subject_id": str(session["subject_id"]),
                "provider_id": provider.id, "model_id": model_id, "targets": _session_targets(session),
                "resume_interrupt": True,
                "input_checkpoint_id": state_snapshot.config["configurable"].get("checkpoint_id"),
                "message_count": len((state_snapshot.values or {}).get("messages") or []),
            },
        )
        if learn_envelope is not None:
            persist_run_envelope(db_path, body.session_id, learn_envelope)
        command: Command = (
            Command(resume=body.value, update=update_fields)
            if update_fields
            else Command(resume=body.value)
        )

        record_learner_action(
            db_path,
            body.session_id,
            now_iso=utc_now_iso(),
        )
        secrets = provider_secrets(provider)
        resume_metadata = resume_side_question_metadata(db_path, body.session_id)
        verification_runner = _build_verification_runner(
            request,
            db_path,
            mode=session_mode,
            subject_id=str(session["subject_id"]),
            session_id=body.session_id,
            targets=_session_targets(session),
            provider_id=provider.id,
            model_id=model_id,
        )

        async def _resume_stream_factory():
            async with aclosing(stream_graph_events(
                graph,
                command,
                config,
                db_path=db_path,
                session_id=body.session_id,
                thread_id=thread_id,
                turn_id=assistant_turn_id,
                provider_id=provider.id,
                model_id=model_id,
                secrets=secrets,
                verification_runner=verification_runner,
                turn_metadata=resume_metadata,
                run_envelope=learn_envelope,
                classify_tool_errors=session_mode == "learn",
            )) as frames:
                async for frame in frames:
                    yield frame

        run = await registry.launch_run(
            run,
            db_path=db_path,
            stream_factory=_resume_stream_factory,
        )
        launched = True
        return StreamingResponse(
            registry.subscribe(run),
            media_type="text/event-stream",
            headers={**SSE_HEADERS, "X-Stream-Cursor": run.cursor()},
        )
    finally:
        active_run_fence.reset(fence_token)
        if not launched:
            registry.release_run(run)
