"""Classify an abandoned conversation attempt before any LangGraph dispatch."""

from collections.abc import Callable
from contextlib import aclosing, closing
import logging
from typing import Any

from app.db import RunFence, RunOwnershipLost, active_run_fence, connect_db, load_json, utc_now_iso
from app.domain.providers import get_provider_record, provider_secrets, redact_secrets, validate_usable_provider
from app.domain.research_progress import read_activation_receipt
from app.errors import ApiProblem
from app.features.live_study.session_policy import transition_session_status
from app.features.side_questions import freeze_after_successful_main_stream, resume_side_question_metadata
from app.run_attempt import AttemptStatus
from app.runtime.readiness_gate import evaluate_learn_gate
from app.runtime.recovery_policy import (
    anchor_recovery_detail, assessment_recovery_detail, is_safe_read, legacy_anchor_pending, legacy_research_pending,
)
from app.runtime.run_budget import LEARN_GRAPH_RECURSION_LIMIT
from app.runtime.run_claims import RunAttempt
from app.runtime.run_envelope import (
    LEARN_WORKFLOW_NAME,
    LEARN_WORKFLOW_VERSION,
    TERMINAL_RUN_STATUSES,
    load_run_envelope,
    mark_run_envelope_status,
    persist_run_envelope,
    resume_envelope_active_time,
    sync_envelope_active_time,
)
from app.runtime.runs import SessionRun, SessionRunRegistry
from app.runtime.streaming import (
    _extract_trailing_ai_text,
    append_session_turn,
    extract_pending_interrupt,
    stream_graph_events,
)
from app.runtime.tool_outcomes import read_only_recovery


logger = logging.getLogger(__name__)


async def _recover_attempt(
    registry: SessionRunRegistry, attempt: RunAttempt, build_graph: Callable[[str], Any],
) -> None:
    claims = registry.claims
    db_path = claims.db_path
    session_id, thread_id = attempt.session_id, attempt.thread_id
    fence = RunFence(db_path, attempt.id, claims.owner_id)
    if attempt.status.stopped:
        claims.finish(fence, AttemptStatus.CANCELLED)
        return
    envelope = load_run_envelope(db_path, session_id)
    if envelope and envelope.get("run_id") != attempt.run_id:
        envelope = None
    if envelope is not None and envelope.get("status") == "cancelled":
        claims.classify(attempt, AttemptStatus.CANCELLED, "terminal_checkpoint", envelope)
        return

    def pause(detail: str, status: AttemptStatus = AttemptStatus.PAUSED, *, snapshot: dict | None = None) -> None:
        if snapshot is None and envelope is not None:
            snapshot = envelope
            if envelope.get("status") not in TERMINAL_RUN_STATUSES:
                snapshot = mark_run_envelope_status(
                    sync_envelope_active_time(envelope),
                    "exhausted" if status is AttemptStatus.EXPIRED else "blocked",
                    detail=detail,
                )
        transition_session_status(db_path, session_id, target_status="paused", allowed_from={"active"})
        claims.classify(attempt, status, detail, snapshot)

    admission = attempt.read_admission()
    with closing(connect_db(db_path)) as con:
        session = con.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        turn = con.execute("SELECT metadata_json FROM session_turns WHERE id = ?", (attempt.turn_id,)).fetchone()
        user_turn = con.execute(
            "SELECT metadata_json FROM session_turns WHERE id = ? AND session_id = ?",
            (admission.user_turn_id, session_id),
        ).fetchone() if admission is not None and admission.user_turn_id is not None else None
    if session is None or session["status"] == "closed":
        claims.finish(fence, AttemptStatus.PAUSED, detail="incompatible_checkpoint")
        return
    if turn is not None:
        metadata = load_json(turn["metadata_json"], {})
        if not metadata.get("interrupted"):
            terminal = metadata.get("run_envelope")
            claims.classify(
                attempt, AttemptStatus.FAILED if metadata.get("aborted") else AttemptStatus.COMPLETED,
                "turn_already_saved",
                terminal if isinstance(terminal, dict) and terminal.get("run_id") == attempt.run_id else None,
            )
            return

    if admission is not None and admission.detour:
        pause("admission_interrupted")
        return

    mode = session["mode"]
    if admission is None or mode != admission.mode or session["subject_id"] != admission.subject_id:
        pause("incompatible_checkpoint")
        return
    metadata = load_json(user_turn["metadata_json"], {}) if user_turn else resume_side_question_metadata(db_path, session_id)
    graph = build_graph(mode)
    config = {"configurable": {"thread_id": thread_id}}
    if mode == "learn":
        config["recursion_limit"] = LEARN_GRAPH_RECURSION_LIMIT
    snapshot = await graph.aget_state(config)
    state = snapshot.values
    if not state or (session["thread_id"] or session_id) != thread_id:
        pause("admission_interrupted")
        return
    pending = extract_pending_interrupt(snapshot, thread_id=thread_id)
    if legacy_research_pending(mode, snapshot):
        pause("legacy_research_review")
        return
    if (
        mode == "research"
        and tuple(snapshot.next) == ("activate_verified",)
        and state.get("activation_version") == 1
        and state.get("activation_scope") is not None
        and state.get("progress_run_id") == attempt.run_id
        and state.get("session_id") == session_id
        and state.get("subject_id") == session["subject_id"]
        and (state.get("provider_id"), state.get("model_id")) == (admission.provider_id, admission.model_id)
    ):
        with closing(connect_db(db_path)) as con:
            receipt = read_activation_receipt(con, session_id, attempt.run_id)
        pause("research_receipt_available" if receipt is not None else "research_commit_not_found")
        return
    if mode != "learn":
        if pending is not None and (
            admission.resume_interrupt
            or admission.input_checkpoint_id != snapshot.config["configurable"].get("checkpoint_id")
        ):
            transition_session_status(db_path, session_id, target_status="paused", allowed_from={"active"})
            claims.classify(attempt, AttemptStatus.WAITING, "interrupt", None)
        else:
            detail = None
            if (
                mode in {"revise", "interview"}
                and state.get("session_id") == session_id
                and state.get("subject_id") == session["subject_id"]
                and state.get("target_subtopic_ids") == admission.targets == load_json(session["targets_json"], [])
                and (state.get("provider_id"), state.get("model_id")) == (admission.provider_id, admission.model_id)
            ):
                with closing(connect_db(db_path)) as con:
                    detail = assessment_recovery_detail(con, state, tuple(snapshot.next), run_id=attempt.run_id)
            pause(detail or "incompatible_checkpoint")
        return
    checkpoint_envelope = state.get("run_envelope") or {}
    if envelope is None or checkpoint_envelope.get("run_id") != attempt.run_id:
        pause("admission_interrupted")
        return
    targets = load_json(session["targets_json"], [])
    selection = envelope.get("provider_selection") or {}
    if (
        envelope.get("workflow") != {"name": LEARN_WORKFLOW_NAME, "version": LEARN_WORKFLOW_VERSION}
        or checkpoint_envelope.get("workflow") != envelope["workflow"]
        or state.get("subject_id") != session["subject_id"]
        or state.get("session_id") != session_id
        or envelope.get("target_subtopic_ids") != targets
        or state.get("target_subtopic_ids") != targets
        or admission.targets != targets
    ):
        pause("incompatible_checkpoint")
        return
    nodes = tuple(snapshot.next)
    terminal = envelope if envelope.get("status") in TERMINAL_RUN_STATUSES else checkpoint_envelope
    terminal_status = terminal.get("status")
    if terminal_status == "cancelled":
        claims.classify(attempt, AttemptStatus.CANCELLED, "terminal_checkpoint", terminal)
        return
    if terminal_status in TERMINAL_RUN_STATUSES and (nodes or terminal_status == "failed"):
        if terminal_status == "exhausted" and terminal.get("status_detail") == "deadline_seconds":
            pause("deadline_seconds", AttemptStatus.EXPIRED, snapshot=terminal)
        else:
            pause("terminal_checkpoint", snapshot=terminal)
        return
    if legacy_anchor_pending(mode, snapshot):
        pause("operation_unavailable")
        return
    if pending is not None:
        # A graph interrupt freezes active time even if the projection did not commit.
        waited_since = max(snapshot.created_at or "", envelope.get("updated_at") or "")
        waiting = mark_run_envelope_status(
            sync_envelope_active_time(envelope, now=waited_since),
            "waiting", detail=envelope.get("status_detail") or "interrupt",
        )
        transition_session_status(db_path, session_id, target_status="paused", allowed_from={"active"})
        claims.classify(attempt, AttemptStatus.WAITING, "interrupt", waiting)
        return

    if not nodes:
        if terminal_status not in TERMINAL_RUN_STATUSES:
            pause("recovery_unavailable")
            return
        text = redact_secrets(
            _extract_trailing_ai_text(snapshot, admission.message_count),
            provider_secrets(get_provider_record(db_path, admission.provider_id)),
        )
        token = active_run_fence.set(fence)
        try:
            persist_run_envelope(db_path, session_id, terminal)
            append_session_turn(
                db_path, session_id=session_id, role="assistant", content=text, turn_id=attempt.turn_id,
                provider_id=admission.provider_id, model_id=admission.model_id,
                metadata={**metadata, "run_envelope": terminal, "recovered": True},
            )
        finally:
            active_run_fence.reset(token)
        claims.classify(attempt, AttemptStatus.COMPLETED, "checkpoint_result_recovered", terminal)
        return

    if envelope.get("status") != "running":
        pause("recovery_unavailable")
        return
    envelope = sync_envelope_active_time(envelope)
    if envelope["remaining_allowances"]["deadline_seconds"] <= 0:
        pause("deadline_seconds", AttemptStatus.EXPIRED)
        return
    if not is_safe_read(db_path, state, nodes):
        with closing(connect_db(db_path)) as con:
            detail = assessment_recovery_detail(con, state, nodes, run_id=attempt.run_id)
            if detail is None:
                detail = anchor_recovery_detail(con, state, nodes, attempt.run_id)
        pause(detail)
        return
    with closing(connect_db(db_path)) as con:
        ready = evaluate_learn_gate(con, session["subject_id"], targets)["ready"]
    if not ready and nodes != ("check_readiness",):
        pause("incompatible_checkpoint")
        return
    provider_id, model_id = selection.get("provider_id"), selection.get("model_id")
    if any(
        pair != (provider_id, model_id)
        for pair in (
            (state.get("provider_id"), state.get("model_id")),
            (session["provider_id"], session["model_id"]),
            (admission.provider_id, admission.model_id),
        )
    ):
        pause("incompatible_checkpoint")
        return
    if not provider_id or not model_id:
        pause("recovery_unavailable")
        return
    try:
        provider = validate_usable_provider(get_provider_record(db_path, provider_id), provider_id=provider_id)
    except ApiProblem:
        pause("recovery_unavailable")
        return

    run = SessionRun(
        run_id=attempt.run_id, session_id=session_id, thread_id=thread_id, mode=mode,
        provider_id=provider.id, model_id=model_id, turn_id=attempt.turn_id,
        started_at=utc_now_iso(), fence=fence,
    )
    envelope = resume_envelope_active_time(envelope)

    async def frames():
        async with aclosing(stream_graph_events(
            graph, None, config, db_path=db_path, session_id=session_id, thread_id=thread_id,
            provider_id=provider.id, model_id=model_id, turn_id=run.turn_id,
            secrets=provider_secrets(provider), run_envelope=envelope,
            classify_tool_errors=True, turn_metadata=metadata,
        )) as events:
            if user_turn is not None and not metadata.get("side_question_group_id"):
                async for frame in freeze_after_successful_main_stream(
                    events, db_path=db_path, session_id=session_id,
                    frozen_by_turn_id=admission.user_turn_id,
                ):
                    yield frame
            else:
                async for frame in events:
                    yield frame

    fence_token = active_run_fence.set(fence)
    policy_token = read_only_recovery.set(True)
    try:
        persist_run_envelope(db_path, session_id, envelope)
        await registry.launch_run(run, db_path=db_path, stream_factory=frames)
        registry.track_recovered_run(run)
    finally:
        read_only_recovery.reset(policy_token)
        active_run_fence.reset(fence_token)


async def recover_session_runs(registry: SessionRunRegistry, *, build_graph: Callable[[str], Any]) -> None:
    for attempt in registry.claims.adopt_abandoned():
        fence = RunFence(registry.claims.db_path, attempt.id, registry.claims.owner_id)
        try:
            await _recover_attempt(registry, attempt, build_graph)
        except RunOwnershipLost:
            registry.claims.finish(fence, AttemptStatus.PAUSED)
        except Exception as exc:
            logger.warning("Recovery paused session %s (%s)", attempt.session_id, type(exc).__name__)
            registry.claims.classify(attempt, AttemptStatus.PAUSED, "recovery_unavailable", None)
        finally:
            if registry.get_active_run(attempt.session_id) is None and registry.claims.status(fence) is AttemptStatus.STOPPING:
                registry.claims.finish(fence, AttemptStatus.CANCELLED)
