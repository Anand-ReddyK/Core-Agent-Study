
"""SSE chat streaming and interrupt-resume endpoints."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import aclosing, closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
import sqlite3
from typing import Any
import uuid

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from langchain_core.messages import BaseMessage, HumanMessage
from langgraph.types import Command, StateSnapshot

from app.db import active_run_fence, connect_db, load_json, utc_now_iso
from app.domain.providers import (
    ProviderRecord,
    get_provider_record,
    provider_secrets,
    redact_secrets,
    validate_usable_provider,
)
from app.domain.research_progress import require_research_progress_revision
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
from app.interactions import Interaction
from app.routers.common import (
    build_request_graph,
    get_db_path,
    make_model_resolver,
    resolve_provider_and_model,
)
from app.routers.sessions import apply_session_target_override
from app.run_attempt import AttemptStatus
from app.runtime.live_verification import verify_learn_turn
from app.runtime.chat_graph import build_chat_graph
from app.runtime.provider_fallback import FALLBACK_ERROR, FALLBACK_INTERRUPT, load_fallback_grant
from app.runtime.readiness_gate import normalize_target_ids
from app.runtime.recovery_policy import RECOVERY_MESSAGES, RESUMABLE_DETAILS, legacy_anchor_pending, legacy_research_pending
from app.runtime.run_budget import LEARN_GRAPH_RECURSION_LIMIT
from app.runtime.run_claims import RunAdmission, RunAttempt
from app.runtime.run_envelope import (
    LEARN_WORKFLOW_NAME,
    LEARN_WORKFLOW_VERSION,
    continue_learn_run_envelope,
    create_learn_run_envelope,
    load_run_envelope,
    persist_run_envelope,
)
from app.runtime.runs import SessionRun, SessionRunRegistry
from app.runtime.streaming import (
    append_session_turn,
    extract_pending_interrupt,
    stream_graph_events,
)
from app.runtime.study_questions import (
    build_detour_context,
    pending_question,
    resolved_questions,
    validate_question_answer,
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
    if (latest is not None and latest.status.stopped) or (envelope or {}).get("status") == "cancelled":
        raise ApiProblem(409, "RUN_CANCELLED", "This run was stopped. Send a new message to start a fresh run.")
    if latest is None:
        return
    if latest.status is AttemptStatus.EXPIRED:
        raise ApiProblem(409, "RUN_EXPIRED", RECOVERY_MESSAGES["deadline_seconds"])
    if latest.status is AttemptStatus.PAUSED and latest.detail not in RESUMABLE_DETAILS:
        raise _recovery_paused(latest.detail)


def _recovery_paused(detail: str | None) -> ApiProblem:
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


@dataclass
class _PreparedChatRun:
    registry: SessionRunRegistry
    run: SessionRun
    session: sqlite3.Row
    existing_learn_envelope: dict | None
    graph: Any
    config: dict[str, Any]

    def resolve_selection(
        self, db_path: Path, body: ChatStreamRequest | ChatResumeRequest,
    ) -> tuple[ProviderRecord, str]:
        return resolve_provider_and_model(
            db_path,
            requested_provider_id=body.provider_id,
            requested_model_id=body.model_id,
            fallback_provider_id=self.session["provider_id"],
            fallback_model_id=self.session["model_id"],
        )

    def require_question_scope(self, question: Interaction, state: dict, targets: list[str]) -> None:
        if (question.session_id, question.subject_id, question.run_id) != (
            self.run.session_id, self.session["subject_id"],
            (self.existing_learn_envelope or {}).get("run_id") or state.get("interaction_run_id"),
        ) or targets != state.get("target_subtopic_ids"):
            raise ApiProblem(409, "STALE_INTERACTION", "This question's study scope has changed.")


@contextmanager
def _prepare_chat_run(
    body: ChatStreamRequest | ChatResumeRequest, request: Request, db_path: Path, *, resuming: bool,
) -> Iterator[_PreparedChatRun]:
    session = _load_open_session(db_path, body.session_id)
    registry = _get_run_registry(request)
    if resuming:
        _check_resume_allowed(registry, body.session_id, load_run_envelope(db_path, body.session_id))
    # Reserve the session run before any await or session mutation so concurrent
    # main/side sends cannot both append turns and one strand orphaned state.
    run = registry.reserve_run(
        session_id=body.session_id,
        thread_id=str(session["thread_id"] or session["id"]),
        mode=str(session["mode"]),
        provider_id=None,
        model_id=None,
        turn_id=f"turn-{uuid.uuid4().hex[:12]}",
    )
    fence_token = active_run_fence.set(run.fence)
    try:
        session = _load_open_session(db_path, body.session_id)
        thread_id = run.thread_id = str(session["thread_id"] or session["id"])
        session_mode = run.mode = str(session["mode"])
        if (
            isinstance(body, ChatStreamRequest)
            and body.provider_fallback is not None
            and (session_mode != "learn" or body.resume_checkpoint)
        ):
            raise ApiProblem(400, FALLBACK_ERROR, "Authorize fallback on a new Learn run.")
        existing_learn_envelope = load_run_envelope(db_path, body.session_id) if session_mode == "learn" else None
        if resuming:
            _check_resume_allowed(registry, body.session_id, existing_learn_envelope)
        config: dict[str, Any] = {"configurable": {"thread_id": thread_id}}
        if session_mode == "learn":
            config["recursion_limit"] = LEARN_GRAPH_RECURSION_LIMIT
        graph = _build_graph(request, db_path, mode=session_mode)
        yield _PreparedChatRun(registry, run, session, existing_learn_envelope, graph, config)
    finally:
        active_run_fence.reset(fence_token)
        registry.release_run(run)


def _research_resume_run_id(
    prepared: _PreparedChatRun, snapshot: StateSnapshot, latest: RunAttempt | None,
) -> str | None:
    if prepared.run.mode != "research":
        return None
    state = snapshot.values
    checkpoint_run_id = state.get("progress_run_id")
    if checkpoint_run_id is None:  # Pre-progress checkpoint.
        return None
    admission = latest.read_admission() if latest is not None else None
    if (
        latest is None
        or latest.run_id != checkpoint_run_id
        or latest.thread_id != prepared.run.thread_id
        or state.get("session_id") != prepared.run.session_id
        or state.get("subject_id") != prepared.session["subject_id"]
        or admission is None
        or admission.mode != "research"
        or admission.subject_id != prepared.session["subject_id"]
    ):
        raise _recovery_paused("incompatible_checkpoint")
    return latest.run_id


def _admit_chat_run(
    prepared: _PreparedChatRun,
    db_path: Path,
    snapshot: StateSnapshot,
    targets: list[str],
    envelope: dict | None,
    *,
    provider_id: str,
    model_id: str,
    user_turn_id: str | None = None,
    resume_interrupt: bool = False,
    continued_run_id: str | None = None,
) -> None:
    run = prepared.run
    run.provider_id, run.model_id = provider_id, model_id
    if envelope is not None:
        run.run_id = envelope["run_id"]
    elif continued_run_id is not None:
        run.run_id = continued_run_id
    admission = RunAdmission(
        mode=run.mode,
        subject_id=str(prepared.session["subject_id"]),
        provider_id=provider_id,
        model_id=model_id,
        targets=targets,
        input_checkpoint_id=snapshot.config["configurable"].get("checkpoint_id"),
        message_count=len((snapshot.values or {}).get("messages") or []),
        detour=run.detour,
        **({"resume_interrupt": True} if resume_interrupt else {"user_turn_id": user_turn_id}),
    )
    prepared.registry.admit_run(run, admission)
    if envelope is not None:
        persist_run_envelope(db_path, run.session_id, envelope)


async def _launch_chat_stream(
    prepared: _PreparedChatRun,
    request: Request,
    db_path: Path,
    graph_input: Any,
    *,
    provider: ProviderRecord | None,
    targets: list[str],
    envelope: dict | None,
    turn_metadata: dict[str, Any],
    frozen_by_turn_id: str | None = None,
) -> StreamingResponse:
    run, registry = prepared.run, prepared.registry
    provider_id, model_id = run.provider_id, run.model_id
    assert provider_id is not None and model_id is not None
    secrets = provider_secrets(provider)
    verification_runner = _build_verification_runner(
        request, db_path, mode=run.mode, subject_id=str(prepared.session["subject_id"]),
        session_id=run.session_id, targets=targets, provider_id=provider_id, model_id=model_id,
    )

    async def stream_factory():
        async with aclosing(stream_graph_events(
            prepared.graph,
            graph_input,
            prepared.config,
            db_path=db_path,
            session_id=run.session_id,
            thread_id=run.thread_id,
            turn_id=run.turn_id,
            provider_id=provider_id,
            model_id=model_id,
            secrets=secrets,
            verification_runner=verification_runner,
            turn_metadata=turn_metadata,
            run_envelope=envelope,
            classify_tool_errors=run.mode == "learn",
        )) as frames:
            if frozen_by_turn_id is not None:
                async for frame in freeze_after_successful_main_stream(
                    frames, db_path=db_path, session_id=run.session_id, frozen_by_turn_id=frozen_by_turn_id,
                ):
                    yield frame
            else:
                async for frame in frames:
                    yield frame

    await registry.launch_run(run, db_path=db_path, stream_factory=stream_factory)
    return StreamingResponse(
        registry.subscribe(run),
        media_type="text/event-stream",
        headers={**SSE_HEADERS, "X-Stream-Cursor": run.cursor()},
    )


@router.post("/stream")
async def chat_stream(
    body: ChatStreamRequest,
    request: Request,
    db_path: Path = Depends(get_db_path),
) -> StreamingResponse:
    with _prepare_chat_run(body, request, db_path, resuming=body.resume_checkpoint) as prepared:
        run, session = prepared.run, prepared.session
        thread_id, session_mode = run.thread_id, run.mode
        provider, model_id = prepared.resolve_selection(db_path, body)
        graph, config = prepared.graph, prepared.config
        raw_targets = _session_targets(session)
        override_targets = (
            normalize_target_ids(body.subtopic_ids)
            if body.subtopic_ids is not None and session_mode in {"learn", "revise"}
            else None
        )
        effective_targets = override_targets if override_targets is not None else (
            [str(item).strip() for item in body.subtopic_ids if str(item).strip()]
            if body.subtopic_ids is not None
            else raw_targets
        )

        state_snapshot = await graph.aget_state(config)
        pending = extract_pending_interrupt(state_snapshot, thread_id=thread_id)
        question = pending_question(pending)
        side_question = requested_side_question(body)
        latest = prepared.registry.claims.latest(body.session_id)
        stalled = getattr(state_snapshot, "next", None)
        legacy_anchor = legacy_anchor_pending(session_mode, state_snapshot)
        legacy_research = legacy_research_pending(session_mode, state_snapshot)
        if body.resume_checkpoint and legacy_anchor:
            raise _recovery_paused("operation_unavailable")
        if body.resume_checkpoint and legacy_research:
            raise _recovery_paused("legacy_research_review")
        abandoned = legacy_anchor or legacy_research or (
            latest.status.abandons_checkpoint
            if latest is not None
            else bool(stalled) and pending is None
        )
        detour_messages: list[BaseMessage] = []
        if not body.resume_checkpoint and abandoned:
            # A new message must not enter an abandoned checkpoint's pending node.
            thread_id = run.thread_id = f"thread-{uuid.uuid4().hex}"
            config["configurable"]["thread_id"] = thread_id
            state_snapshot = await graph.aget_state(config)
        elif (
            session_mode == "learn" and question is not None and question.assessment_subtopic_id is None
            and not (body.resume_checkpoint or body.opener)
        ):
            if side_question is not None:
                raise ApiProblem(
                    409, "PENDING_INTERACTION", "Answer or stop the study question before sending a Side Question.",
                )
            if body.provider_fallback is not None or effective_targets != raw_targets:
                raise ApiProblem(409, "PENDING_INTERACTION", "Answer or stop the question before changing Learn scope.")
            prepared.require_question_scope(question, state_snapshot.values, raw_targets)
            detour_messages = build_detour_context(
                db_path, question, frozen_prefix=state_snapshot.values.get("frozen_prefix") or "",
            )
            # A detour is a separate read-only conversation attempt, leaving the Learn checkpoint and budget intact.
            thread_id = run.thread_id = f"thread-{uuid.uuid4().hex}"
            run.mode, run.detour = "study", True
            prepared.graph = graph = build_chat_graph(
                request.app.state.checkpointer, model_resolver=make_model_resolver(request, db_path),
            )
            config["configurable"]["thread_id"] = thread_id
            state_snapshot = await graph.aget_state(config)
        elif pending is not None:
            raise ApiProblem(
                409,
                "PENDING_INTERRUPT",
                "Resolve the pending interrupt before sending a new message.",
            )
        continued_run_id = None
        if body.resume_checkpoint:
            if not stalled:
                raise ApiProblem(
                    409,
                    "NO_CHECKPOINT_TO_RESUME",
                    f"Session '{body.session_id}' has no stalled checkpoint to resume.",
                )
            if latest is None:
                raise _recovery_paused("incompatible_checkpoint")
            continued_run_id = _research_resume_run_id(prepared, state_snapshot, latest)
            if latest.detail in {"assessment_receipt_available", "assessment_commit_not_found"}:
                checkpoint = state_snapshot.values
                if (
                    effective_targets != raw_targets or raw_targets != checkpoint.get("target_subtopic_ids")
                    or session["subject_id"] != checkpoint.get("subject_id")
                    or (provider.id, model_id) != (checkpoint.get("provider_id"), checkpoint.get("model_id"))
                ):
                    raise ApiProblem(409, "STALE_ASSESSMENT", "Resume with the assessment's original scope and model.")
                continued_run_id = latest.run_id
            if continued_run_id is not None and (provider.id, model_id) != (
                state_snapshot.values.get("provider_id"), state_snapshot.values.get("model_id"),
            ):
                raise ApiProblem(409, "INTERACTION_SELECTION_CHANGED", "Resume with the original Research model.")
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
        if session_mode == "learn" and not run.detour:
            objective = (
                "Start a guided Learn session."
                if body.opener
                else str(body.message or "").strip()
            )
            if body.resume_checkpoint:
                learn_envelope = continue_learn_run_envelope(
                    prepared.existing_learn_envelope,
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
                    previous_envelope=prepared.existing_learn_envelope,
                )
                if body.provider_fallback is not None:
                    learn_envelope["provider_fallback"] = body.provider_fallback.model_dump()
        user_turn_id = f"turn-{uuid.uuid4().hex[:12]}" if not (body.resume_checkpoint or body.opener) else None
        _admit_chat_run(
            prepared, db_path, state_snapshot, effective_targets, learn_envelope,
            provider_id=provider.id, model_id=model_id, user_turn_id=user_turn_id,
            continued_run_id=continued_run_id,
        )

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
            if not run.detour:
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
                "messages": [*detour_messages, HumanMessage(content=model_message_content, id=user_turn_id)],
                "provider_id": provider.id,
                "model_id": model_id,
                "session_id": body.session_id,
            }
            if learn_envelope is not None:
                graph_input["run_envelope"] = learn_envelope
            if session_mode == "research":
                graph_input["subject_id"] = str(session["subject_id"])
                graph_input["instructions"] = body.message
                graph_input["activation_version"] = 1
                graph_input["progress_run_id"] = run.run_id
                graph_input["progress_turn_id"] = user_turn_id
                graph_input["progress_objective"] = redact_secrets(body.message, provider_secrets(provider))
                graph_input["topic_id"] = body.topic_id
                graph_input["topic_title"] = None
                graph_input["target_subtopic_ids"] = body.subtopic_ids or []
                graph_input["local_paths"] = body.local_paths or []
            elif session_mode in {"interview", "learn", "revise", "visualize"}:
                graph_input["subject_id"] = str(session["subject_id"])
                graph_input["target_subtopic_ids"] = effective_targets
                if session_mode in {"revise", "interview"}:
                    graph_input["interaction_run_id"] = run.run_id
                if session_mode == "visualize":
                    graph_input["artifact_id"] = body.artifact_id

        return await _launch_chat_stream(
            prepared, request, db_path, graph_input, provider=provider, targets=effective_targets, envelope=learn_envelope,
            turn_metadata=turn_metadata, frozen_by_turn_id=main_user_turn_id if is_main_send else None,
        )


@router.post("/resume")
async def chat_resume(
    body: ChatResumeRequest,
    request: Request,
    db_path: Path = Depends(get_db_path),
) -> StreamingResponse:
    with _prepare_chat_run(body, request, db_path, resuming=True) as prepared:
        run, session = prepared.run, prepared.session
        thread_id, session_mode = run.thread_id, run.mode
        targets = _session_targets(session)
        state_snapshot = await prepared.graph.aget_state(prepared.config)
        if legacy_anchor_pending(session_mode, state_snapshot):
            raise _recovery_paused("operation_unavailable")
        if legacy_research_pending(session_mode, state_snapshot):
            raise _recovery_paused("legacy_research_review")
        pending = extract_pending_interrupt(state_snapshot, thread_id=thread_id)
        state = state_snapshot.values
        question = pending_question(pending)
        resume_value = body.value
        if body.interaction is not None:
            ref = body.interaction
            current_ref = question.model_dump() if question is not None else (pending or {}).get("interaction") or {}
            if (current_ref.get("id"), current_ref.get("revision")) != (ref.id, ref.revision):
                if any(item.id == ref.id and item.revision == ref.revision
                       for item in resolved_questions(state.get("messages") or [])):
                    raise ApiProblem(409, "INTERACTION_ALREADY_RESOLVED", "This answer was already recorded.")
                raise ApiProblem(409, "STALE_INTERACTION", "Reload to see the current interaction.")
        elif question is not None:
            raise ApiProblem(409, "INTERACTION_REQUIRED", "Answer the current question using its ID and revision.")
        if question is not None:
            prepared.require_question_scope(question, state, targets)
            resume_value = validate_question_answer(question, resume_value).model_dump(mode="json")
            if (body.provider_id or session["provider_id"], body.model_id or session["model_id"]) != (
                state.get("provider_id"), state.get("model_id"),
            ):
                raise ApiProblem(409, "INTERACTION_SELECTION_CHANGED", "Resume with the question's original model.")
        if pending is None:
            raise ApiProblem(
                409,
                "NO_PENDING_INTERRUPT",
                f"Session '{body.session_id}' has no pending interrupt to resume.",
            )
        payload = pending.get("payload")
        fallback_pause = isinstance(payload, dict) and payload.get("type") == FALLBACK_INTERRUPT
        progress_run_id = None
        if session_mode == "research":
            latest = prepared.registry.claims.latest(body.session_id)
            progress_run_id = _research_resume_run_id(prepared, state_snapshot, latest)
        if progress_run_id is not None:
            if not isinstance(payload, dict) or payload.get("kind") != "research_activation_conflict":
                raise _recovery_paused("incompatible_checkpoint")
            require_research_progress_revision(
                db_path, body.session_id, progress_run_id,
                body.expected_progress, payload.get("expected_progress"),
            )
            allowed = ("keep",) if payload["scope_changed"] else ("keep", "replace")
            if resume_value not in allowed:
                raise ApiProblem(400, "INVALID_RESEARCH_DECISION", "Choose an available Research conflict decision.")
            if (body.provider_id or session["provider_id"], body.model_id or session["model_id"]) != (
                state.get("provider_id"), state.get("model_id"),
            ):
                raise ApiProblem(409, "INTERACTION_SELECTION_CHANGED", "Resume with the original Research model.")
        elif session_mode == "research" and isinstance(payload, dict) and "expected_progress" in payload:
            raise _recovery_paused("incompatible_checkpoint")
        elif body.expected_progress is not None:
            raise ApiProblem(409, "STALE_PROGRESS", "No matching Research review is pending.")
        checkpoint_envelope = state.get("run_envelope") or {}
        if fallback_pause:
            resume_value = body.value.get("action") if isinstance(body.value, dict) else None
            if resume_value not in ("authorize_provider_fallback", "retry_selected_model"):
                raise ApiProblem(400, FALLBACK_ERROR, "Choose how to continue the paused provider fallback.")
            if body.provider_id is not None or body.model_id is not None:
                raise ApiProblem(400, FALLBACK_ERROR, "Resume with the original selected model.")
            provider_id, model_id = session["provider_id"], session["model_id"]
            if session_mode != "learn" or not provider_id or not model_id or (
                provider_id, model_id, str(session["subject_id"]), targets,
            ) != (
                state.get("provider_id"), state.get("model_id"),
                state.get("subject_id"), state.get("target_subtopic_ids"),
            ):
                raise ApiProblem(409, FALLBACK_ERROR, "Restore the original selected model and Learn targets to resume.")
            envelope = prepared.existing_learn_envelope or {}
            if (
                not envelope.get("run_id")
                or envelope["run_id"] != checkpoint_envelope.get("run_id")
                or envelope.get("subject_id") != session["subject_id"]
                or envelope.get("workflow") != checkpoint_envelope.get("workflow")
            ):
                raise _recovery_paused("incompatible_checkpoint")
            if resume_value == "authorize_provider_fallback":
                previous = load_fallback_grant(envelope)
                grant = body.provider_fallback
                if (
                    previous is None or grant is None
                    or grant.provider_id != previous.provider_id
                    or grant.subject_id != session["subject_id"]
                ):
                    raise ApiProblem(400, FALLBACK_ERROR, "Authorize a corrected fallback for the same provider and Subject.")
            elif body.provider_fallback is not None:
                raise ApiProblem(400, FALLBACK_ERROR, "Retrying the selected model does not take a fallback grant.")

            # The original selection identifies the Run. Only a retry needs a usable original provider.
            provider = get_provider_record(db_path, provider_id)
            if resume_value == "retry_selected_model":
                try:
                    validate_usable_provider(provider, provider_id=provider_id)
                except ApiProblem as problem:
                    raise ApiProblem(
                        problem.status_code, problem.code,
                        "Restore the original provider in Settings and retry, authorize the fallback, or stop this Run.",
                        provider_id=problem.provider_id, field=problem.field,
                    ) from None
        else:
            if body.provider_fallback is not None:
                raise ApiProblem(400, FALLBACK_ERROR, "Authorize fallback on a new Learn run or its fallback pause.")
            provider, model_id = prepared.resolve_selection(db_path, body)
            provider_id = provider.id

        checkpoint_workflow = checkpoint_envelope.get("workflow")
        if session_mode == "learn" and checkpoint_workflow and checkpoint_workflow != {
            "name": LEARN_WORKFLOW_NAME, "version": LEARN_WORKFLOW_VERSION,
        }:
            raise ApiProblem(409, "RUN_RECOVERY_PAUSED", RECOVERY_MESSAGES["incompatible_checkpoint"])

        update_fields: dict[str, Any] = {}
        if question is None and (body.provider_id is not None or body.model_id is not None):
            _persist_session_selection(
                db_path,
                body.session_id,
                provider_id=provider_id,
                model_id=model_id,
                thread_id=thread_id,
            )
            update_fields.update({"provider_id": provider_id, "model_id": model_id})
        learn_envelope: dict[str, Any] | None = None
        if session_mode == "learn":
            learn_envelope = continue_learn_run_envelope(
                prepared.existing_learn_envelope,
                run_id=run.run_id,
                objective="Resume Learn session.",
                subject_id=str(session["subject_id"]),
                target_subtopic_ids=targets,
                provider_id=provider_id,
                model_id=model_id,
            )
            if fallback_pause:
                if body.provider_fallback is not None:
                    learn_envelope["provider_fallback"] = body.provider_fallback.model_dump()
                else:
                    learn_envelope.pop("provider_fallback", None)
            if question is None:
                update_fields["run_envelope"] = learn_envelope
        _admit_chat_run(
            prepared, db_path, state_snapshot, targets, learn_envelope,
            provider_id=provider_id, model_id=model_id, resume_interrupt=True,
            continued_run_id=question.run_id if question is not None else progress_run_id,
        )
        if body.interaction is not None:
            # The Study Question's public ID is distinct from its native interrupt ID.
            resume_value = {pending["interrupt_id"]: resume_value}
        command: Command = (
            Command(resume=resume_value, update=update_fields)
            if update_fields
            else Command(resume=resume_value)
        )

        record_learner_action(
            db_path,
            body.session_id,
            now_iso=utc_now_iso(),
        )
        resume_metadata = resume_side_question_metadata(db_path, body.session_id)
        return await _launch_chat_stream(
            prepared, request, db_path, command, provider=provider, targets=targets, envelope=learn_envelope,
            turn_metadata=resume_metadata,
        )
