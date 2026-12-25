"""Read-only Builder debug run-list and run-detail response builders (#67).

Both ``/api/subject-drafts/{id}/debug`` and ``/api/subject-edits/{id}/debug``
share these functions so New Subject and Edit Subject return identical shapes.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.features.subject_authoring.run_trace import (
    get_builder_run,
    list_builder_run_events,
    list_builder_runs,
)
from app.runtime.model_usage import build_builder_usage_report


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _prompts_from_events(
    events: list[dict[str, Any]],
    run: dict[str, Any],
) -> list[dict[str, Any]]:
    prompts: list[dict[str, Any]] = []
    for event in events:
        if event.get("kind") != "llm_attempt":
            continue
        event_input = _as_dict(event.get("input"))
        raw_output = event.get("output")
        event_output = _as_dict(raw_output)
        metadata = _as_dict(event.get("metadata"))
        attempt = event_input.get("attempt")
        if attempt is None:
            attempt = metadata.get("attempt")
        provider_id = (
            event_input.get("provider_id")
            or metadata.get("provider_id")
            or run.get("provider_id")
        )
        model_id = (
            event_input.get("model_id")
            or metadata.get("model_id")
            or run.get("model_id")
        )
        prompts.append(
            {
                "event_id": event.get("id"),
                "seq": event.get("seq"),
                "status": event.get("status"),
                "duration_ms": event.get("duration_ms"),
                "attempt": attempt,
                "provider_id": provider_id,
                "model_id": model_id,
                "messages": event_input.get("messages"),
                "payload_captured": bool(event.get("payload_captured")),
                "payload_unavailable_reason": metadata.get("payload_unavailable_reason"),
                "truncated": bool(event.get("truncated")),
                "truncated_fields": list(event.get("truncated_fields") or []),
                "raw_text": event_output.get("raw_text"),
                "reasoning": event_output.get("reasoning"),
                "retry_decision": (
                    event_output.get("retry_decision")
                    or metadata.get("retry_decision")
                ),
                "validation_errors": (
                    event_output.get("validation_errors")
                    if raw_output is not None
                    else None
                ),
                "usage": event_output.get("usage"),
            }
        )
    return prompts


def list_debug_runs(
    db_path: Path,
    record_id: str,
    *,
    mode: str,
) -> dict[str, Any]:
    """Return scoped run summaries oldest-to-newest plus the newest run ID."""
    runs = list_builder_runs(db_path, record_id, mode=mode)
    return {
        "runs": runs,
        "latest_run_id": runs[-1]["run_id"] if runs else None,
    }


def get_debug_usage(
    db_path: Path,
    record_id: str,
    *,
    mode: str,
) -> dict[str, Any]:
    """Return all-runs usage totals scoped to one draft/edit record."""
    return build_builder_usage_report(
        db_path,
        record_id=record_id,
        mode=mode,
    )


def get_debug_run_detail(
    db_path: Path,
    record_id: str,
    run_id: str,
    *,
    mode: str,
) -> dict[str, Any] | None:
    """Return one scoped run's detail, or None when absent/out of scope."""
    run = get_builder_run(db_path, run_id)
    if (
        run is None
        or run.get("record_id") != record_id
        or run.get("mode") != mode
    ):
        return None
    events = list_builder_run_events(db_path, run_id)
    return {
        "run": run,
        "events": events,
        "usage": build_builder_usage_report(
            db_path,
            record_id=record_id,
            run_id=run_id,
        ),
        "prompts": _prompts_from_events(events, run),
        "validation": [
            event for event in events if event.get("kind") == "validation"
        ],
    }


__all__ = ["get_debug_run_detail", "get_debug_usage", "list_debug_runs"]
