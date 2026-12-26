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

from app.db import utc_now_iso
from app.features.live_study.session_policy import load_session_data, update_session_record


RUN_ENVELOPE_VERSION = 1
RUN_ENVELOPE_DATA_KEY = "run_envelope"
RUN_ENVELOPE_METADATA_KEY = "run_envelope"
LEARN_WORKFLOW_NAME = "learn"
LEARN_WORKFLOW_VERSION = 1

_TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled", "blocked"})


def default_learn_allowances() -> dict[str, Any]:
    """Initial finite allowances; #120 enforces/reserves these centrally."""
    return {
        "model_calls": 12,
        "tool_calls": 24,
        "tokens": 60_000,
        "estimated_cost_usd": 2.0,
        "deadline_seconds": 600,
        "repairs": 2,
        "repeated_failures": 2,
    }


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
    moment = now or utc_now_iso()
    allowances = (
        dict(remaining_allowances)
        if remaining_allowances is not None
        else default_learn_allowances()
    )
    return {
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
        "last_verified_milestone": copy.deepcopy(last_verified_milestone),
        "status": status,
        "status_detail": None,
        "started_at": moment,
        "updated_at": moment,
        "finished_at": moment if status in _TERMINAL_STATUSES else None,
    }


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
    moment = now or utc_now_iso()
    updated = copy.deepcopy(dict(previous_envelope))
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
    if not isinstance(updated.get("remaining_allowances"), Mapping):
        updated["remaining_allowances"] = default_learn_allowances()
    if "last_verified_milestone" not in updated:
        updated["last_verified_milestone"] = None
    updated["status"] = "running"
    updated["status_detail"] = None
    updated["updated_at"] = moment
    updated["finished_at"] = None
    return updated


def mark_run_envelope_status(
    envelope: Mapping[str, Any],
    status: str,
    *,
    detail: str | None = None,
    now: str | None = None,
) -> dict[str, Any]:
    """Return an updated envelope snapshot for one lifecycle transition."""
    moment = now or utc_now_iso()
    updated = copy.deepcopy(dict(envelope))
    updated["status"] = str(status)
    updated["status_detail"] = str(detail) if detail is not None else None
    updated["updated_at"] = moment
    if status in _TERMINAL_STATUSES:
        updated["finished_at"] = moment
    else:
        updated["finished_at"] = None
    return updated


def persist_run_envelope(db_path: Path, session_id: str, envelope: Mapping[str, Any]) -> None:
    """Persist the latest run envelope under the session data record."""
    if not session_id or not isinstance(envelope, Mapping):
        return
    snapshot = copy.deepcopy(dict(envelope))

    def mutate(_existing: dict[str, Any] | None) -> dict[str, Any]:
        return snapshot

    update_session_record(
        db_path,
        session_id,
        RUN_ENVELOPE_DATA_KEY,
        mutate,
    )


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
