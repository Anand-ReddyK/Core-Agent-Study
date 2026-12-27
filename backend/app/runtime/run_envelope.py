"""Versioned run envelope persisted independently from Session Turns (#119).

A run spans model/tool execution and survives graph interrupts and resumes. The
envelope records the objective, trusted Subject/targets, workflow version,
provider selection, remaining allowances, and last verified milestone. #119
persists these fields and leaves budget enforcement/progress verification to
the central policy added in #120.
"""

from __future__ import annotations

from collections.abc import Mapping
import copy
from pathlib import Path
from typing import Any

import app.db as app_db
from app.db import dump_json, parse_iso_utc, utc_now_iso
from app.features.live_study.session_policy import SessionMutation, load_session_data, mutate_session_row


RUN_ENVELOPE_VERSION = 1
RUN_ENVELOPE_DATA_KEY = "run_envelope"
RUN_ENVELOPE_METADATA_KEY = "run_envelope"
LEARN_WORKFLOW_NAME = "learn"
LEARN_WORKFLOW_VERSION = 1

TERMINAL_RUN_STATUSES = frozenset(
    {"completed", "failed", "cancelled", "blocked", "partial", "exhausted"}
)
WAITING_STATUS = "waiting"


def now_iso() -> str:
    """Precise run clock that still honors the app's controlled-clock override."""
    if getattr(app_db, "_clock_override", None) is not None:
        return utc_now_iso()
    return app_db.datetime.now(app_db.timezone.utc).isoformat()


def default_learn_allowances() -> dict[str, Any]:
    """Central finite Learn workflow defaults (#120)."""
    return {
        "model_calls": 8,
        "tool_calls": 15,
        "tokens": 60_000,
        "estimated_cost_usd": 2.0,
        "deadline_seconds": 180,
        "repairs": 2,
        "repeated_failures": 3,
    }


def default_run_progress() -> dict[str, Any]:
    return {
        "graph_steps": 0,
        "no_progress_streak": 0,
        "repairs_used": 0,
        "unresolved_defects": [],
        "last_tool": None,
        "completed_tool_calls": 0,
        "failed_tool_calls": 0,
        "pending_tool_calls": {},
        "verified_actions": [],
        "needs_repair": False,
    }


def default_usage_accounting() -> dict[str, Any]:
    return {
        "model_calls_started": 0,
        "reported_token_calls": 0,
        "estimated_token_calls": 0,
        "reported_cost_calls": 0,
        "estimated_cost_calls": 0,
        "unknown_cost_calls": 0,
    }


def ensure_envelope_fields(envelope: Mapping[str, Any]) -> dict[str, Any]:
    """Backfill additive run budget/progress fields on persisted envelopes."""
    updated = copy.deepcopy(dict(envelope))
    allowances = updated.get("remaining_allowances")
    merged_allowances = default_learn_allowances()
    if isinstance(allowances, Mapping):
        merged_allowances.update(
            {str(key): value for key, value in allowances.items() if value is not None}
        )
    updated["remaining_allowances"] = merged_allowances
    limits = updated.get("allowance_limits")
    if not isinstance(limits, Mapping):
        limits = copy.deepcopy(merged_allowances)
    else:
        merged_limits = copy.deepcopy(merged_allowances)
        merged_limits.update({str(key): copy.deepcopy(value) for key, value in limits.items()})
        limits = merged_limits
    updated["allowance_limits"] = copy.deepcopy(dict(limits))
    progress = updated.get("progress")
    merged_progress = default_run_progress()
    if isinstance(progress, Mapping):
        merged_progress.update(copy.deepcopy(dict(progress)))
    updated["progress"] = merged_progress
    accounting = updated.get("usage_accounting")
    merged_accounting = default_usage_accounting()
    if isinstance(accounting, Mapping):
        merged_accounting.update(copy.deepcopy(dict(accounting)))
    updated["usage_accounting"] = merged_accounting
    if not isinstance(updated.get("active_elapsed_seconds"), (int, float)):
        updated["active_elapsed_seconds"] = 0.0
    if "active_since" not in updated:
        updated["active_since"] = updated.get("started_at") if updated.get("status") == "running" else None
    if "remaining_requirements" not in updated or not isinstance(updated.get("remaining_requirements"), list):
        updated["remaining_requirements"] = []
    return updated


def _elapsed_since(start: str | None, end: str | None) -> float:
    start_dt = parse_iso_utc(start)
    end_dt = parse_iso_utc(end)
    if start_dt is None or end_dt is None:
        return 0.0
    return max(0.0, (end_dt - start_dt).total_seconds())


def sync_envelope_active_time(
    envelope: Mapping[str, Any],
    *,
    now: str | None = None,
) -> dict[str, Any]:
    """Accrue active execution time and deduct it from the remaining deadline."""
    updated = ensure_envelope_fields(envelope)
    moment = now or now_iso()
    active_since = updated.get("active_since")
    if updated.get("status") == "running" and isinstance(active_since, str) and active_since:
        elapsed = _elapsed_since(active_since, moment)
        if elapsed > 0:
            updated["active_elapsed_seconds"] = round(
                float(updated.get("active_elapsed_seconds") or 0.0) + elapsed,
                6,
            )
            allowances = updated["remaining_allowances"]
            deadline = allowances.get("deadline_seconds")
            if isinstance(deadline, (int, float)) and not isinstance(deadline, bool):
                allowances["deadline_seconds"] = round(max(0.0, float(deadline) - elapsed), 6)
        updated["active_since"] = moment
    updated["updated_at"] = moment
    return updated


def pause_envelope_active_time(
    envelope: Mapping[str, Any],
    *,
    now: str | None = None,
) -> dict[str, Any]:
    """Sync active time, then stop accruing while waiting or terminal."""
    moment = now or now_iso()
    updated = sync_envelope_active_time(envelope, now=moment)
    updated["active_since"] = None
    return updated


def resume_envelope_active_time(
    envelope: Mapping[str, Any],
    *,
    now: str | None = None,
) -> dict[str, Any]:
    """Resume active time without charging the learner wait gap."""
    moment = now or now_iso()
    updated = ensure_envelope_fields(envelope)
    updated["active_since"] = moment
    updated["updated_at"] = moment
    return updated


def create_run_envelope(
    *,
    run_id: str,
    workflow: str,
    workflow_version: int,
    objective: str,
    subject_id: str,
    target_subtopic_ids: list[str] | None,
    provider_selection: Mapping[str, Any],
    remaining_allowances: Mapping[str, Any] | None = None,
    last_verified_milestone: Any = None,
    status: str = "running",
    now: str | None = None,
) -> dict[str, Any]:
    """Create a fresh versioned run envelope."""
    moment = now or now_iso()
    allowances = (
        dict(remaining_allowances)
        if remaining_allowances is not None
        else default_learn_allowances()
    )
    envelope = {
        "version": RUN_ENVELOPE_VERSION,
        "run_id": str(run_id),
        "workflow": {"name": str(workflow), "version": int(workflow_version)},
        "objective": str(objective or ""),
        "subject_id": str(subject_id or ""),
        "target_subtopic_ids": [
            str(item).strip()
            for item in (target_subtopic_ids or [])
            if str(item).strip()
        ],
        "provider_selection": {
            "provider_id": str(provider_selection.get("provider_id") or ""),
            "model_id": str(provider_selection.get("model_id") or ""),
        },
        "remaining_allowances": allowances,
        "allowance_limits": copy.deepcopy(allowances),
        "last_verified_milestone": copy.deepcopy(last_verified_milestone),
        "status": status,
        "status_detail": None,
        "started_at": moment,
        "updated_at": moment,
        "finished_at": moment if status in TERMINAL_RUN_STATUSES else None,
        "active_elapsed_seconds": 0.0,
        "active_since": moment if status == "running" else None,
        "progress": default_run_progress(),
        "usage_accounting": default_usage_accounting(),
        "remaining_requirements": [],
    }
    return ensure_envelope_fields(envelope)


def _is_matching_learn_envelope(envelope: Any, subject_id: str | None = None) -> bool:
    if not isinstance(envelope, Mapping):
        return False
    if envelope.get("version") != RUN_ENVELOPE_VERSION:
        return False
    workflow = envelope.get("workflow")
    if not isinstance(workflow, Mapping):
        return False
    if workflow.get("name") != LEARN_WORKFLOW_NAME or workflow.get("version") != LEARN_WORKFLOW_VERSION:
        return False
    if subject_id and str(envelope.get("subject_id") or "") != subject_id:
        return False
    return True


def create_learn_run_envelope(
    *,
    run_id: str,
    objective: str,
    subject_id: str,
    target_subtopic_ids: list[str] | None,
    provider_id: str,
    model_id: str,
    previous_envelope: Any = None,
    now: str | None = None,
) -> dict[str, Any]:
    """Start a new Learn run envelope, preserving only the last verified milestone."""
    previous_milestone = None
    if _is_matching_learn_envelope(previous_envelope, subject_id):
        previous_milestone = previous_envelope.get("last_verified_milestone")
    return create_run_envelope(
        run_id=run_id,
        workflow=LEARN_WORKFLOW_NAME,
        workflow_version=LEARN_WORKFLOW_VERSION,
        objective=objective,
        subject_id=subject_id,
        target_subtopic_ids=target_subtopic_ids,
        provider_selection={"provider_id": provider_id, "model_id": model_id},
        last_verified_milestone=previous_milestone,
        now=now,
    )


def continue_learn_run_envelope(
    previous_envelope: Any,
    *,
    run_id: str,
    objective: str,
    subject_id: str,
    target_subtopic_ids: list[str] | None,
    provider_id: str,
    model_id: str,
    now: str | None = None,
) -> dict[str, Any]:
    """Resume the existing Learn run envelope, or start one for legacy sessions."""
    if not _is_matching_learn_envelope(previous_envelope, subject_id):
        return create_learn_run_envelope(
            run_id=run_id,
            objective=objective,
            subject_id=subject_id,
            target_subtopic_ids=target_subtopic_ids,
            provider_id=provider_id,
            model_id=model_id,
            previous_envelope=previous_envelope,
            now=now,
        )
    moment = now or now_iso()
    updated = ensure_envelope_fields(previous_envelope)
    updated["run_id"] = str(updated.get("run_id") or run_id)
    updated["workflow"] = {
        "name": LEARN_WORKFLOW_NAME,
        "version": LEARN_WORKFLOW_VERSION,
    }
    if objective and not str(updated.get("objective") or "").strip():
        updated["objective"] = str(objective)
    updated["subject_id"] = str(subject_id)
    updated["target_subtopic_ids"] = [
        str(item).strip()
        for item in (target_subtopic_ids or [])
        if str(item).strip()
    ]
    updated["provider_selection"] = {
        "provider_id": str(provider_id),
        "model_id": str(model_id),
    }
    if "last_verified_milestone" not in updated:
        updated["last_verified_milestone"] = None
    updated["status"] = "running"
    updated["status_detail"] = None
    updated["updated_at"] = moment
    updated["finished_at"] = None
    # A learner wait consumes neither active execution time nor a retry.
    updated["active_since"] = moment
    return updated


def mark_run_envelope_status(
    envelope: Mapping[str, Any],
    status: str,
    *,
    detail: str | None = None,
    now: str | None = None,
) -> dict[str, Any]:
    """Return an updated envelope snapshot for one lifecycle transition."""
    moment = now or now_iso()
    updated = copy.deepcopy(dict(envelope))
    updated["status"] = str(status)
    updated["status_detail"] = str(detail) if detail is not None else None
    updated["updated_at"] = moment
    if status in TERMINAL_RUN_STATUSES:
        updated["finished_at"] = moment
        updated["active_since"] = None
    elif status == WAITING_STATUS:
        updated["finished_at"] = None
        updated["active_since"] = None
    else:
        updated["finished_at"] = None
    return updated


def persist_run_envelope(db_path: Path, session_id: str, envelope: Mapping[str, Any]) -> None:
    """Persist the latest run envelope under the session data record."""
    if not session_id or not isinstance(envelope, Mapping):
        return
    snapshot = copy.deepcopy(dict(envelope))

    def mutate(data, session, con) -> SessionMutation:
        write_run_envelope(con, session, data, snapshot)
        return SessionMutation()

    mutate_session_row(db_path, session_id, mutate)


def write_run_envelope(con, session, data, snapshot: dict[str, Any]) -> None:
    """Write both Run projections inside the caller's workbench transaction."""
    run_id = snapshot["run_id"]
    subject_id = snapshot["subject_id"]
    if session["subject_id"] != subject_id:
        raise ValueError("Run subject does not match its session.")
    saved = con.execute(
        """
        INSERT INTO study_runs (id, session_id, subject_id, envelope_json) VALUES (?, ?, ?, ?)
        ON CONFLICT (id) DO UPDATE SET envelope_json = excluded.envelope_json
        WHERE study_runs.session_id = excluded.session_id AND study_runs.subject_id = excluded.subject_id
        """,
        (run_id, session["id"], subject_id, dump_json(snapshot)),
    )
    if saved.rowcount != 1:
        raise ValueError("Run ID does not belong to this session.")
    data[RUN_ENVELOPE_DATA_KEY] = snapshot


def load_run_envelope(db_path: Path, session_id: str) -> dict[str, Any] | None:
    """Load the currently persisted run envelope when its version is readable."""
    data = load_session_data(db_path, session_id)
    if not isinstance(data, dict):
        return None
    envelope = data.get(RUN_ENVELOPE_DATA_KEY)
    if not isinstance(envelope, dict):
        return None
    if envelope.get("version") != RUN_ENVELOPE_VERSION:
        return None
    return copy.deepcopy(envelope)
