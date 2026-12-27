"""Classify an abandoned conversation attempt before any LangGraph dispatch."""

from contextlib import aclosing, closing
import logging
from pathlib import Path
import sqlite3
from typing import Any

from starlette.requests import HTTPConnection

from app.db import RunFence, RunOwnershipLost, active_run_fence, connect_db, load_json, utc_now_iso
from app.domain.providers import get_provider_record, provider_secrets, redact_secrets
from app.errors import ApiProblem
from app.features.live_study.session_policy import transition_session_status
from app.features.side_questions import freeze_after_successful_main_stream, resume_side_question_metadata
from app.routers.common import build_request_graph, make_model_resolver, resolve_provider_and_model
from app.runtime.anchor_operations import ANCHOR_TOOL, check_anchor_payload
from app.runtime.readiness_gate import evaluate_learn_gate
from app.runtime.run_budget import LEARN_GRAPH_RECURSION_LIMIT
from app.runtime.run_envelope import (
    LEARN_WORKFLOW_NAME,
    LEARN_WORKFLOW_VERSION,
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
from app.runtime.tool_outcomes import RECOVERABLE_READ_TOOLS, authorize_tool_dispatch, read_only_recovery


logger = logging.getLogger(__name__)
RESUMABLE_ANCHOR_DETAILS = frozenset({"anchor_receipt_available", "anchor_commit_not_found"})
RECOVERY_MESSAGES = {
    "admission_interrupted": "The accepted turn did not reach a matching checkpoint. Check the transcript before sending again.",
    "incompatible_checkpoint": "The saved workflow or scope no longer matches the session. Start a new turn.",
    "unknown_commit": "The last operation may have changed saved work. Review saved work before starting a new turn.",
    "anchor_receipt_available": "The Teaching Anchor change was saved. Resume to recover its original result.",
    "anchor_commit_not_found": "No Teaching Anchor change committed. Resume to continue the original operation.",
    "deadline_seconds": "The recovered run exhausted its original active-time allowance.",
    "recovery_unavailable": "The checkpoint could not be recovered safely. Check the transcript and saved work.",
}


def _safe_read(db_path: Path, state: dict[str, Any], nodes: tuple[str, ...]) -> bool:
    if nodes in {("model",), ("check_readiness",), ("check_completion",)}:
        return True
    if nodes != ("tools",):
        return False
    messages = state.get("messages") or []
    calls = getattr(messages[-1], "tool_calls", None) if messages else None
    return bool(calls) and all(
        call["name"] in RECOVERABLE_READ_TOOLS
        and not authorize_tool_dispatch(
            db_path, state, tool_name=call["name"], tool_registered=True,
            allowed_tool_names=RECOVERABLE_READ_TOOLS, args=call["args"],
        )
        for call in calls
    )


def _anchor_recovery(con: sqlite3.Connection, state: dict[str, Any], nodes: tuple[str, ...], row: sqlite3.Row) -> str:
    if nodes != ("dispatch_serial_tool",):
        return "unknown_commit"
    cursor = state.get("tool_cursor")
    operation = (state.get("anchor_operations") or {}).get(str(cursor))
    if not operation or operation.get("run_id") != row["run_id"] or not isinstance(cursor, int):
        return "unknown_commit"
    calls = next(
        (message.tool_calls for message in reversed(state["messages"]) if getattr(message, "tool_calls", None)),
        [],
    )
    if not 0 <= cursor < len(calls) or calls[cursor]["name"] != ANCHOR_TOOL:
        return "unknown_commit"
    try:
        check_anchor_payload(operation, calls[cursor]["args"])
    except ApiProblem:
        return "unknown_commit"
    result = con.execute(
        """SELECT result_json FROM study_operations
           WHERE run_id = ? AND slot = ? AND subject_id = ? AND action = ? AND payload_digest = ?""",
        (row["run_id"], operation["slot"], operation["subject_id"], operation["action"], operation["payload_digest"]),
    ).fetchone()
    if result is None:
        return "unknown_commit"
    return "anchor_receipt_available" if result["result_json"] is not None else "anchor_commit_not_found"


async def _recover_attempt(connection: HTTPConnection, registry: SessionRunRegistry, row: sqlite3.Row) -> None:
    claims = registry.claims
    db_path = claims.db_path
    session_id, thread_id = row["session_id"], row["thread_id"]
    fence = RunFence(db_path, row["id"], claims.owner_id)
    if row["status"] == "stopping":
        claims.finish(fence, "cancelled")
        return
    admission = load_json(row["admission_json"], {})
    envelope = load_run_envelope(db_path, session_id)
    if envelope and envelope.get("run_id") != row["run_id"]:
        envelope = None

    def pause(detail: str, status: str = "paused") -> None:
        snapshot = None
        if envelope is not None:
            snapshot = mark_run_envelope_status(
                sync_envelope_active_time(envelope),
                "exhausted" if status == "expired" else "blocked",
                detail=detail,
            )
        transition_session_status(db_path, session_id, target_status="paused", allowed_from={"active"})
        claims.classify(row, status, detail, snapshot)

    with closing(connect_db(db_path)) as con:
        session = con.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        turn = con.execute("SELECT metadata_json FROM session_turns WHERE id = ?", (row["turn_id"],)).fetchone()
        user_turn = con.execute(
            "SELECT metadata_json FROM session_turns WHERE id = ? AND session_id = ?",
            (admission.get("user_turn_id"), session_id),
        ).fetchone()
    if session is None or session["status"] == "closed":
        claims.finish(fence, "paused", detail="incompatible_checkpoint")
        return
    if turn is not None:
        metadata = load_json(turn["metadata_json"], {})
        if not metadata.get("interrupted"):
            terminal = metadata.get("run_envelope")
            claims.classify(
                row, "failed" if metadata.get("aborted") else "completed", "turn_already_saved",
                terminal if isinstance(terminal, dict) and terminal.get("run_id") == row["run_id"] else None,
            )
            return

    mode = session["mode"]
    if mode != admission.get("mode") or session["subject_id"] != admission.get("subject_id"):
        pause("incompatible_checkpoint")
        return
    metadata = load_json(user_turn["metadata_json"], {}) if user_turn else resume_side_question_metadata(db_path, session_id)
    graph = build_request_graph(
        connection, model_resolver=make_model_resolver(connection, db_path),
        mode=mode, db_path=db_path,
    )
    config = {"configurable": {"thread_id": thread_id}}
    if mode == "learn":
        config["recursion_limit"] = LEARN_GRAPH_RECURSION_LIMIT
    snapshot = await graph.aget_state(config)
    state = snapshot.values
    if not state or (session["thread_id"] or session_id) != thread_id:
        pause("admission_interrupted")
        return
    pending = extract_pending_interrupt(snapshot, thread_id=thread_id)
    if mode != "learn":
        if pending is not None and (
            admission.get("resume_interrupt")
            or admission.get("input_checkpoint_id") != snapshot.config["configurable"].get("checkpoint_id")
        ):
            transition_session_status(db_path, session_id, target_status="paused", allowed_from={"active"})
            claims.classify(row, "waiting", "interrupt", None)
        else:
            pause("incompatible_checkpoint")
        return
    checkpoint_envelope = state.get("run_envelope") or {}
    if envelope is None or checkpoint_envelope.get("run_id") != row["run_id"]:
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
        or admission.get("targets") != targets
    ):
        pause("incompatible_checkpoint")
        return
    if pending is not None:
        # A graph interrupt freezes active time even if the projection did not commit.
        waited_since = max(snapshot.created_at or "", envelope.get("updated_at") or "")
        waiting = mark_run_envelope_status(
            sync_envelope_active_time(envelope, now=waited_since),
            "waiting", detail=envelope.get("status_detail") or "interrupt",
        )
        transition_session_status(db_path, session_id, target_status="paused", allowed_from={"active"})
        claims.classify(row, "waiting", "interrupt", waiting)
        return

    nodes = tuple(snapshot.next)
    if not nodes:
        terminal = checkpoint_envelope if checkpoint_envelope.get("status") != "running" else envelope
        if terminal.get("status") not in {"completed", "blocked", "partial", "exhausted"}:
            pause("recovery_unavailable")
            return
        text = redact_secrets(
            _extract_trailing_ai_text(snapshot, admission["message_count"]),
            provider_secrets(get_provider_record(db_path, admission["provider_id"])),
        )
        token = active_run_fence.set(fence)
        try:
            persist_run_envelope(db_path, session_id, terminal)
            append_session_turn(
                db_path, session_id=session_id, role="assistant", content=text, turn_id=row["turn_id"],
                provider_id=admission["provider_id"], model_id=admission["model_id"],
                metadata={**metadata, "run_envelope": terminal, "recovered": True},
            )
        finally:
            active_run_fence.reset(token)
        claims.classify(row, "completed", "checkpoint_result_recovered", terminal)
        return

    envelope = sync_envelope_active_time(envelope)
    if envelope["remaining_allowances"]["deadline_seconds"] <= 0:
        pause("deadline_seconds", "expired")
        return
    if not _safe_read(db_path, state, nodes):
        with closing(connect_db(db_path)) as con:
            detail = _anchor_recovery(con, state, nodes, row)
        pause(detail)
        return
    with closing(connect_db(db_path)) as con:
        ready = evaluate_learn_gate(con, session["subject_id"], targets)["ready"]
    if not ready and nodes != ("check_readiness",):
        pause("incompatible_checkpoint")
        return
    if any(
        state.get(key) != selection.get(key)
        or session[key] != selection.get(key)
        or admission.get(key) != selection.get(key)
        for key in ("provider_id", "model_id")
    ):
        pause("incompatible_checkpoint")
        return
    try:
        provider, model_id = resolve_provider_and_model(
            db_path, requested_provider_id=selection["provider_id"],
            requested_model_id=selection["model_id"],
        )
    except ApiProblem:
        pause("recovery_unavailable")
        return

    run = SessionRun(
        run_id=row["run_id"], session_id=session_id, thread_id=thread_id, mode=mode,
        provider_id=provider.id, model_id=model_id, turn_id=row["turn_id"],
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
                    frozen_by_turn_id=admission["user_turn_id"],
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


async def recover_session_runs(connection: HTTPConnection, registry: SessionRunRegistry) -> None:
    for row in registry.claims.adopt_abandoned():
        try:
            await _recover_attempt(connection, registry, row)
        except RunOwnershipLost:
            registry.claims.finish(RunFence(registry.claims.db_path, row["id"], registry.claims.owner_id), "paused")
        except Exception as exc:
            logger.warning("Recovery paused session %s (%s)", row["session_id"], type(exc).__name__)
            registry.claims.classify(row, "paused", "recovery_unavailable", None)
        finally:
            fence = RunFence(registry.claims.db_path, row["id"], registry.claims.owner_id)
            if registry.get_active_run(row["session_id"]) is None and registry.claims.status(fence) == "stopping":
                registry.claims.finish(fence, "cancelled")
