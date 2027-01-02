
"""SSE formatting, chunk normalization, and LangGraph streaming runtime."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from contextlib import aclosing, closing
import copy
from dataclasses import dataclass, replace
import json
import logging
from pathlib import Path
import time
from typing import Any
import uuid

import httpx
from langchain_core.callbacks.manager import adispatch_custom_event
from langgraph.errors import GraphBubbleUp

from app.db import RunOwnershipLost, active_run_fence, check_run_ownership, connect_db, load_json, utc_now_iso
from app.domain.providers import get_provider_record, provider_secrets, redact_secrets
from app.errors import ApiProblem
from app.features.live_study.session_policy import record_tutor_reply_visible
from app.interactions import graph_decision_interaction, verification_review
from app.progress import ProgressSnapshot
from app.runtime._llm_json import extract_text_content
from app.runtime.json_safe import json_safe as _to_json_safe
from app.runtime.model_usage import (
    aggregate_turn_usage,
    begin_usage_tracking,
    end_usage_tracking,
)
from app.runtime.provider_fallback import (
    FALLBACK_INTERRUPT,
    FallbackDenied,
    check_fallback_recipient,
    load_fallback_grant,
)
from app.runtime.run_budget import (
    RunBudget,
    RunBudgetExceeded,
    reset_active_run_budget,
    set_active_run_budget,
)
from app.runtime.run_envelope import (
    RUN_ENVELOPE_METADATA_KEY,
    load_run_envelope,
    mark_run_envelope_status,
    persist_run_envelope,
)
from app.runtime.study_questions import QUESTION_TOOL, pending_question, resolved_questions
from app.runtime.assessments import FORMAL_ASSESSMENT_TOOL


OPEN_THINK_TAG = "<think>"
CLOSE_THINK_TAG = "</think>"

logger = logging.getLogger(__name__)


def format_sse(event: str, data: dict[str, Any]) -> str:
    """Format a normalized Server-Sent Event frame with UTF-8 JSON payload."""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@dataclass(frozen=True, slots=True)
class StreamEvent:
    """Typed normalized SSE event produced by the shared graph runtime."""

    event: str
    data: dict[str, Any]


class BuilderDebugFrameBuffer:
    """Buffer live Builder debug events for additive SSE frames (#67)."""

    def __init__(self, *, enabled: bool) -> None:
        self.enabled = bool(enabled)
        self._events: list[StreamEvent] = []

    async def on_event(self, event: dict[str, Any]) -> None:
        if self.enabled:
            self._events.append(StreamEvent("debug", dict(event)))

    def drain(self) -> list[StreamEvent]:
        queued, self._events = self._events, []
        return queued


async def emit_stage(
    stage: str,
    label: str,
    status: str,
    detail: str | None = None,
    *,
    details: dict[str, Any] | None = None,
) -> None:
    """Emit a normalized custom stage event (no-op outside runnable context)."""
    payload: dict[str, Any] = {
        "stage": stage,
        "label": label,
        "status": status,
        "timestamp": utc_now_iso(),
    }
    if detail is not None:
        payload["detail"] = detail
    if details is not None:
        payload["details"] = details
    try:
        await adispatch_custom_event("stage", payload)
    except RuntimeError:
        return


async def emit_model_replacement(attempt_id: str, reason: str) -> None:
    try:
        await adispatch_custom_event("model_replace", {"attempt_id": attempt_id, "reason": reason})
    except RuntimeError:
        return


async def emit_progress(snapshot: ProgressSnapshot | None) -> None:
    if snapshot is not None:
        await adispatch_custom_event("progress", snapshot.model_dump(mode="json"))


async def emit_tool_activity(
    *,
    phase: str,
    call_id: str,
    name: str,
    input_data: Any = None,
    output_data: Any = None,
    status: str | None = None,
) -> None:
    """Emit a normalized custom tool_activity event (no-op outside runnable context)."""
    payload: dict[str, Any] = {
        "phase": phase,
        "call_id": call_id,
        "name": name,
    }
    if input_data is not None:
        payload["input"] = _to_json_safe(input_data)
    if output_data is not None:
        payload["output"] = _to_json_safe(output_data)
    if status is not None:
        payload["status"] = status
    try:
        await adispatch_custom_event("tool_activity", payload)
    except RuntimeError:
        return


async def emit_thinking(text: str) -> None:
    """Emit captured model reasoning as a normalized custom thinking event."""
    cleaned = (text or "").strip()
    if not cleaned:
        return
    try:
        await adispatch_custom_event("thinking", {"text": text})
    except RuntimeError:
        return


def _split_partial_tag(buffer: str, tag: str) -> tuple[str, str]:
    """Split buffer into (safe_prefix, held_suffix) for a partial tag boundary."""
    lower_buf = buffer.lower()
    lower_tag = tag.lower()
    start = max(0, len(buffer) - len(tag) + 1)
    for idx in range(start, len(buffer)):
        if lower_buf[idx] == "<" and lower_tag.startswith(lower_buf[idx:]):
            return buffer[:idx], buffer[idx:]
    return buffer, ""


class ThinkTagSanitizer:
    """Stateful streaming parser splitting inline <think>...</think> blocks from text."""

    def __init__(self) -> None:
        self.in_think = False
        self.buffer = ""

    def feed(self, chunk: str) -> tuple[str, str]:
        if not chunk:
            return "", ""
        self.buffer += chunk
        text_parts: list[str] = []
        think_parts: list[str] = []

        while self.buffer:
            tag = CLOSE_THINK_TAG if self.in_think else OPEN_THINK_TAG
            target = think_parts if self.in_think else text_parts
            lower_buf = self.buffer.lower()
            idx = lower_buf.find(tag)
            if idx != -1:
                if idx > 0:
                    target.append(self.buffer[:idx])
                self.buffer = self.buffer[idx + len(tag) :]
                self.in_think = not self.in_think
                continue
            emit, held = _split_partial_tag(self.buffer, tag)
            if emit:
                target.append(emit)
            self.buffer = held
            break

        return "".join(text_parts), "".join(think_parts)

    def flush(self) -> tuple[str, str]:
        if not self.buffer:
            return "", ""
        remainder = self.buffer
        self.buffer = ""
        if self.in_think:
            return "", remainder
        return remainder, ""


def _extract_reasoning_value(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in ("thinking", "reasoning", "reasoning_content", "text"):
            candidate = value.get(key)
            if isinstance(candidate, str) and candidate:
                return candidate
        summary = value.get("summary")
        if isinstance(summary, list):
            return "".join(_extract_reasoning_value(item) for item in summary)
        return ""
    if isinstance(value, list):
        return "".join(_extract_reasoning_value(item) for item in value)
    return ""


def _extract_kwargs_reasoning(mapping: Any) -> str:
    if not isinstance(mapping, dict):
        return ""
    primary = _extract_reasoning_value(mapping.get("reasoning_content"))
    secondary = _extract_reasoning_value(mapping.get("reasoning"))
    if primary and secondary:
        return primary if primary == secondary else f"{primary}{secondary}"
    return primary or secondary


def extract_chunk_deltas(chunk: Any) -> tuple[str, str]:
    """Extract normalized (text_delta, thinking_delta) from a LangChain message/chunk."""
    if chunk is None:
        return "", ""

    text_parts: list[str] = []
    think_parts: list[str] = []

    content = chunk if isinstance(chunk, str) else getattr(chunk, "content", None)
    if isinstance(content, str):
        text_parts.append(content)
    elif isinstance(content, list):
        for item in content:
            if isinstance(item, str):
                text_parts.append(item)
            elif isinstance(item, dict):
                block_type = str(item.get("type") or "").lower()
                if block_type in {"thinking", "reasoning", "reasoning_content"}:
                    extracted = _extract_reasoning_value(item)
                    if extracted:
                        think_parts.append(extracted)
                elif block_type == "text" or (not block_type and "text" in item):
                    text_val = item.get("text")
                    if isinstance(text_val, str):
                        text_parts.append(text_val)

    block_think = "".join(think_parts)
    kw_think = _extract_kwargs_reasoning(getattr(chunk, "additional_kwargs", None))
    if not kw_think:
        kw_think = _extract_kwargs_reasoning(getattr(chunk, "response_metadata", None))
    if kw_think and kw_think != block_think:
        think_parts.append(kw_think)

    return "".join(text_parts), "".join(think_parts)


def _serialize_tool_output(output: Any) -> Any:
    if output is not None and hasattr(output, "content") and not isinstance(output, (str, dict, list)):
        return _to_json_safe(getattr(output, "content"))
    return _to_json_safe(output)


def _tool_output_looks_like_error(output: Any) -> bool:
    candidate = output
    if isinstance(candidate, str):
        stripped = candidate.strip()
        if not (stripped.startswith("{") and stripped.endswith("}")):
            return False
        try:
            candidate = json.loads(stripped)
        except json.JSONDecodeError:
            return False
    if not isinstance(candidate, dict):
        return False
    return candidate.get("status") == "error" or bool(candidate.get("error"))


def _extract_artifact(output: Any) -> dict[str, Any] | None:
    candidate: Any = output
    if candidate is not None and hasattr(candidate, "content") and not isinstance(candidate, (str, dict, list)):
        candidate = getattr(candidate, "content")
    if isinstance(candidate, str):
        stripped = candidate.strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            try:
                candidate = json.loads(stripped)
            except json.JSONDecodeError:
                return None
        else:
            return None
    if not isinstance(candidate, dict):
        return None
    is_artifact = (
        candidate.get("__artifact__") is True
        or ("artifact_id" in candidate and "kind" in candidate and "content" in candidate)
        or (
            "artifact_id" in candidate
            and candidate.get("kind") == "visual_artifact"
            and ("html_content" in candidate or "description" in candidate)
        )
    )
    if not is_artifact:
        return None
    raw_content = candidate.get("content")
    if raw_content is None and "html_content" in candidate:
        raw_content = candidate.get("html_content")
    content = (
        raw_content
        if isinstance(raw_content, str)
        else json.dumps(_to_json_safe(raw_content if raw_content is not None else ""), ensure_ascii=False)
    )
    title_raw = candidate.get("title")
    artifact: dict[str, Any] = {
        "artifact_id": str(candidate.get("artifact_id") or f"art-{uuid.uuid4().hex[:10]}"),
        "title": str(title_raw) if title_raw is not None else None,
        "kind": str(candidate.get("kind") or ("visual_artifact" if "html_content" in candidate else "html")),
        "content": content,
    }
    for key in (
        "description",
        "html_content",
        "css_content",
        "js_content",
        "shared_css_tokens_enabled",
        "subject_id",
        "subtopic_id",
    ):
        if key in candidate:
            artifact[key] = _to_json_safe(candidate[key])
    return artifact


def extract_pending_interrupt(state_snapshot: Any, thread_id: str | None = None) -> dict[str, Any] | None:
    """Extract the first pending LangGraph interrupt from a StateSnapshot."""
    if state_snapshot is None:
        return None

    candidates: list[Any] = []
    top_interrupts = getattr(state_snapshot, "interrupts", None)
    if top_interrupts:
        candidates.extend(top_interrupts)
    else:
        for task in getattr(state_snapshot, "tasks", None) or ():
            task_interrupts = getattr(task, "interrupts", None)
            if task_interrupts:
                candidates.extend(task_interrupts)

    if not candidates:
        return None

    intr = candidates[0]
    if isinstance(intr, dict):
        interrupt_id = intr.get("id") or intr.get("interrupt_id")
        payload = intr.get("value", intr.get("payload"))
    else:
        interrupt_id = getattr(intr, "id", None)
        payload = getattr(intr, "value", intr)

    result = {
        "interrupt_id": str(interrupt_id) if interrupt_id is not None else None,
        "payload": _to_json_safe(payload),
        "thread_id": thread_id or "",
    }
    values = getattr(state_snapshot, "values", None)
    if not isinstance(values, dict):
        values = {}
    safe_payload = result["payload"]
    if isinstance(safe_payload, dict) and safe_payload.get("type") == FALLBACK_INTERRUPT:
        try:
            grant = load_fallback_grant(values.get("run_envelope"))
        except FallbackDenied:
            grant = None
        if grant is not None:
            safe_payload["fallback_grant"] = grant.model_dump(mode="json")
        else:
            safe_payload["actions"] = ["retry_selected_model"]
    decision = graph_decision_interaction(
        result["interrupt_id"], safe_payload, values,
    )
    if decision is not None:
        result["interaction"] = decision.model_dump(mode="json")
    return result


def _redact_value(value: Any, secrets: Iterable[str | None]) -> Any:
    if isinstance(value, str):
        return redact_secrets(value, secrets)
    if isinstance(value, dict):
        return {k: _redact_value(v, secrets) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact_value(v, secrets) for v in value]
    return value


def map_stream_error(
    exc: BaseException,
    *,
    secrets: Iterable[str | None] = (),
) -> tuple[str, str]:
    """Map provider/runtime exceptions to actionable error codes without leaking keys."""
    if isinstance(exc, ApiProblem):
        return exc.code, redact_secrets(exc.message, secrets)

    status_code = getattr(exc, "status_code", None)
    if status_code is None:
        response = getattr(exc, "response", None)
        status_code = getattr(response, "status_code", None)

    raw_msg = str(exc) or exc.__class__.__name__
    safe_msg = redact_secrets(raw_msg, secrets)
    lowered = safe_msg.lower()

    if status_code in {401, 403} or any(
        hint in lowered for hint in ("invalid api key", "invalid_api_key", "unauthorized", "authentication failed")
    ):
        return "INVALID_API_KEY", f"Authentication failed for provider. Check your API key in Settings. ({safe_msg})"

    if status_code == 429 or any(
        hint in lowered for hint in ("rate limit", "rate_limit", "too many requests")
    ):
        return "RATE_LIMITED", f"Provider rate limit reached. Wait a moment or switch models. ({safe_msg})"

    if (
        isinstance(exc, (httpx.RequestError, TimeoutError, ConnectionError))
        or exc.__class__.__name__ in {"APIConnectionError", "APITimeoutError"}
        or any(
            hint in lowered
            for hint in (
                "timed out",
                "connection error",
                "connection refused",
                "unreachable",
                "connecterror",
                "name or service not known",
            )
        )
    ):
        return "ENDPOINT_UNREACHABLE", f"Could not reach provider endpoint. Verify base_url and network access. ({safe_msg})"

    return "STREAM_ERROR", safe_msg


def append_session_turn(
    db_path: Path,
    *,
    session_id: str,
    role: str,
    content: str,
    thinking: str | None = None,
    tool_calls: list[dict[str, Any]] | None = None,
    provider_id: str | None = None,
    model_id: str | None = None,
    metadata: dict[str, Any] | None = None,
    turn_id: str | None = None,
) -> dict[str, Any]:
    """Atomically persist a session turn with the next monotonic position."""
    resolved_id = turn_id or f"turn-{uuid.uuid4().hex[:12]}"
    created_at = utc_now_iso()
    safe_tools = _to_json_safe(tool_calls or [])
    safe_meta = _to_json_safe(metadata or {})
    tool_calls_json = json.dumps(safe_tools, ensure_ascii=False)
    metadata_json = json.dumps(safe_meta, ensure_ascii=False)

    with closing(connect_db(db_path)) as con:
        try:
            con.execute("BEGIN IMMEDIATE")
            next_pos = int(
                con.execute(
                    "SELECT COALESCE(MAX(position), -1) + 1 FROM session_turns WHERE session_id = ?",
                    (session_id,),
                ).fetchone()[0]
            )
            con.execute(
                """
                INSERT INTO session_turns (
                    id, session_id, role, content, thinking, tool_calls_json,
                    provider_id, model_id, metadata_json, position, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    resolved_id,
                    session_id,
                    role,
                    content,
                    thinking,
                    tool_calls_json,
                    provider_id,
                    model_id,
                    metadata_json,
                    next_pos,
                    created_at,
                ),
            )
            con.execute(
                "UPDATE sessions SET updated_at = ? WHERE id = ?",
                (created_at, session_id),
            )
            con.commit()
        except Exception:
            if con.in_transaction:
                con.rollback()
            raise

    if role == "assistant" and not safe_meta.get("aborted") and not safe_meta.get("error_code"):
        try:
            record_tutor_reply_visible(db_path, session_id, at_iso=created_at)
        except Exception:
            logger.warning(
                "Failed to start study-time credit for session %s",
                session_id,
                exc_info=True,
            )

    return {
        "id": resolved_id,
        "session_id": session_id,
        "role": role,
        "content": content,
        "thinking": thinking,
        "tool_calls": safe_tools,
        "provider_id": provider_id,
        "model_id": model_id,
        "metadata": safe_meta,
        "position": next_pos,
        "created_at": created_at,
    }


def update_session_turn_metadata(
    db_path: Path,
    session_id: str,
    turn_id: str,
    metadata_patch: dict[str, Any],
) -> bool:
    """Merge metadata fields into an already-persisted assistant turn."""
    with closing(connect_db(db_path)) as con:
        try:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute(
                "SELECT metadata_json FROM session_turns WHERE id = ? AND session_id = ?",
                (turn_id, session_id),
            ).fetchone()
            if row is None:
                con.rollback()
                return False
            metadata = load_json(row["metadata_json"], {})
            if not isinstance(metadata, dict):
                metadata = {}
            metadata.update(_to_json_safe(metadata_patch))
            con.execute(
                "UPDATE session_turns SET metadata_json = ? WHERE id = ? AND session_id = ?",
                (json.dumps(metadata, ensure_ascii=False), turn_id, session_id),
            )
            con.commit()
            return True
        except Exception:
            if con.in_transaction:
                con.rollback()
            raise


def _upsert_artifact(
    artifacts: list[dict[str, Any]],
    artifact: dict[str, Any],
) -> bool:
    """Replace an artifact entry by ID; return False when the payload is unchanged."""
    artifact_id = artifact.get("artifact_id")
    previous: dict[str, Any] | None = None
    kept: list[dict[str, Any]] = []
    for existing in artifacts:
        if existing.get("artifact_id") == artifact_id:
            previous = existing
        else:
            kept.append(existing)
    kept.append(artifact)
    artifacts[:] = kept
    return previous != artifact


def _collect_tool_calls(
    tool_order: list[str],
    tool_calls_by_id: dict[str, dict[str, Any]],
    *,
    mark_running_aborted: bool = False,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for call_id in tool_order:
        record = dict(tool_calls_by_id[call_id])
        if mark_running_aborted and record.get("status") == "running":
            record["status"] = "aborted"
        items.append(record)
    return items


def _extract_trailing_ai_text(
    state_snapshot: Any,
    pre_msg_count: int,
) -> str:
    """Return text of a newly appended trailing AIMessage (e.g. from a non-LLM node)."""
    values = getattr(state_snapshot, "values", None)
    if not isinstance(values, dict):
        return ""
    messages = values.get("messages")
    if not isinstance(messages, list) or len(messages) <= pre_msg_count:
        return ""
    last = messages[-1]
    msg_type = str(getattr(last, "type", "") or "").lower()
    role = str(getattr(last, "role", "") or "").lower() if not msg_type else ""
    if msg_type != "ai" and role != "assistant":
        return ""
    return extract_text_content(last).strip()


def _extract_stop_notice_text(state_snapshot: Any) -> str:
    values = getattr(state_snapshot, "values", None)
    if not isinstance(values, dict):
        return ""
    messages = values.get("messages")
    if not isinstance(messages, list) or not messages:
        return ""
    last = messages[-1]
    if getattr(last, "name", None) != "learn_run_stop":
        return ""
    return extract_text_content(last).strip()


async def stream_graph_event_frames(
    graph: Any,
    graph_input: Any,
    config: dict[str, Any],
    *,
    db_path: Path | None = None,
    session_id: str | None = None,
    thread_id: str,
    provider_id: str | None,
    model_id: str | None,
    turn_id: str | None = None,
    secrets: Iterable[str | None] = (),
    final_payload_builder: Callable[[Any], dict[str, Any]] | None = None,
    done_extra_builder: Callable[[Any, bool], dict[str, Any]] | None = None,
    pre_final_frames_builder: Callable[[Any], Iterable[tuple[str, dict[str, Any]]]] | None = None,
    model_text_stream: bool = True,
    verification_runner: Callable[[str], Awaitable[dict[str, Any] | None]] | None = None,
    turn_metadata: dict[str, Any] | None = None,
    builder_trace: Any | None = None,
    run_envelope: dict[str, Any] | None = None,
    classify_tool_errors: bool = False,
    sync_checkpoints: bool = False,
) -> AsyncIterator[StreamEvent]:
    """Run a LangGraph graph via astream_events(v2) and yield typed SSE events.

    When session_id is None (non-session workflows such as onboarding), turn persistence
    is skipped and SSE frames carry thread_id instead of turn_id.
    """
    persist_turns = bool(session_id and db_path is not None)
    secrets = tuple(str(secret) for secret in secrets if secret)
    assistant_turn_id = turn_id or f"turn-{uuid.uuid4().hex[:12]}"
    current_run_envelope = (
        copy.deepcopy(run_envelope) if isinstance(run_envelope, dict) else None
    )
    if db_path is not None:
        try:
            fallback_grant = load_fallback_grant(current_run_envelope)
            if fallback_grant is not None:
                alternate = get_provider_record(db_path, fallback_grant.provider_id)
                check_fallback_recipient(alternate, fallback_grant)
                secrets += provider_secrets(alternate)
        except FallbackDenied:
            pass  # No authorized alternate will receive model input for this grant.

    def _persist_live_envelope(snapshot: dict[str, Any]) -> None:
        nonlocal current_run_envelope
        current_run_envelope = snapshot
        if persist_turns and db_path is not None and session_id is not None:
            try:
                persist_run_envelope(db_path, session_id, snapshot)
            except Exception:
                if active_run_fence.get() is not None:
                    raise
                logger.warning(
                    "Failed to persist live run envelope for session %s",
                    session_id,
                    exc_info=True,
                )

    budget = (
        RunBudget(current_run_envelope, on_change=_persist_live_envelope)
        if isinstance(current_run_envelope, dict)
        else None
    )
    budget_token = set_active_run_budget(budget)
    usage_context, usage_token = begin_usage_tracking(session_id, assistant_turn_id)
    frame_scope = (
        {"turn_id": assistant_turn_id} if session_id is not None else {"thread_id": thread_id}
    )
    sanitizer = ThinkTagSanitizer()
    content_parts: list[str] = []
    thinking_parts: list[str] = []
    tool_order: list[str] = []
    tool_calls_by_id: dict[str, dict[str, Any]] = {}
    artifacts: list[dict[str, Any]] = []
    stages: list[dict[str, Any]] = []
    verification: dict[str, Any] | None = None
    stage_index_by_key: dict[str, int] = {}
    current_stage: dict[str, Any] | None = None
    streamed_run_ids: set[str] = set()
    model_output_starts: dict[str, tuple[int, int, ThinkTagSanitizer]] = {}
    abandoned_models: set[str] = set()
    stream_started_mono = time.monotonic()

    pre_msg_count = 0
    try:
        pre_snapshot = await graph.aget_state(config)
        pre_values = getattr(pre_snapshot, "values", None)
        if isinstance(pre_values, dict) and isinstance(pre_values.get("messages"), list):
            pre_msg_count = len(pre_values["messages"])
    except Exception:
        pre_msg_count = 0

    def _emit_normalized_deltas(text_raw: str, think_raw: str) -> list[StreamEvent]:
        frames: list[StreamEvent] = []
        if think_raw:
            think_raw = redact_secrets(think_raw, secrets)
        if text_raw:
            text_raw = redact_secrets(text_raw, secrets)
        if think_raw:
            thinking_parts.append(think_raw)
            frames.append(StreamEvent("thinking", {"text": think_raw, **frame_scope}))
        if text_raw:
            clean_text, inline_think = sanitizer.feed(text_raw)
            if inline_think:
                thinking_parts.append(inline_think)
                frames.append(StreamEvent("thinking", {"text": inline_think, **frame_scope}))
            if clean_text:
                content_parts.append(clean_text)
                frames.append(StreamEvent("token", {"text": clean_text, **frame_scope}))
        return frames

    def _flush_sanitizer() -> list[StreamEvent]:
        frames: list[StreamEvent] = []
        clean_tail, think_tail = sanitizer.flush()
        clean_tail = redact_secrets(clean_tail, secrets) if clean_tail else clean_tail
        think_tail = redact_secrets(think_tail, secrets) if think_tail else think_tail
        if think_tail:
            thinking_parts.append(think_tail)
            frames.append(StreamEvent("thinking", {"text": think_tail, **frame_scope}))
        if clean_tail:
            content_parts.append(clean_tail)
            frames.append(StreamEvent("token", {"text": clean_tail, **frame_scope}))
        return frames

    completed = False
    fence = active_run_fence.get()

    async def _set_run_envelope(status: str, *, detail: str | None = None) -> None:
        nonlocal current_run_envelope
        if budget is not None:
            if status == "waiting":
                current_run_envelope = budget.mark_waiting(detail=detail)
            elif status in {"failed", "cancelled"}:
                current_run_envelope = budget.mark_existing_status(status, detail=detail)
            else:
                current_run_envelope = budget.mark_terminal(status=status, detail=detail)
            # The live budget callback already persisted this snapshot synchronously.
            return
        elif current_run_envelope is None:
            return
        else:
            current_run_envelope = mark_run_envelope_status(
                current_run_envelope,
                status,
                detail=detail,
            )
        if persist_turns and db_path is not None and session_id is not None:
            try:
                await asyncio.to_thread(
                    persist_run_envelope,
                    db_path,
                    session_id,
                    current_run_envelope,
                )
            except Exception:
                logger.warning(
                    "Failed to persist run envelope for session %s",
                    session_id,
                    exc_info=True,
                )

    def _active_stage_info() -> dict[str, Any] | None:
        if current_stage is not None and current_stage.get("status") == "running":
            return current_stage
        for entry in reversed(stages):
            if entry.get("status") == "running":
                return entry
        return current_stage or (stages[-1] if stages else None)

    base_turn_metadata = _to_json_safe(turn_metadata or {})

    def _build_metadata(**extra: Any) -> dict[str, Any]:
        meta: dict[str, Any] = dict(base_turn_metadata)
        meta["duration_ms"] = max(0, int((time.monotonic() - stream_started_mono) * 1000))
        if artifacts:
            meta["artifacts"] = artifacts
        if stages:
            meta["stages"] = [dict(s) for s in stages]
        if verification is not None:
            meta["verification"] = dict(verification)
        turn_usage = aggregate_turn_usage(usage_context.calls)
        if turn_usage is not None:
            meta["usage"] = turn_usage
        if current_run_envelope is not None:
            meta[RUN_ENVELOPE_METADATA_KEY] = copy.deepcopy(current_run_envelope)
        meta.update(extra)
        return _redact_value(meta, secrets)

    async def _persist_aborted_turn(
        *,
        fallback_content: str | None = None,
        force_persist: bool = False,
        **extra_metadata: Any,
    ) -> None:
        if not persist_turns or db_path is None or session_id is None:
            return
        _flush_sanitizer()
        partial_content = "".join(content_parts)
        partial_thinking = "".join(thinking_parts) or None
        partial_tools = _collect_tool_calls(tool_order, tool_calls_by_id, mark_running_aborted=True)
        if not partial_content and fallback_content is not None and (
            force_persist or stages or partial_thinking or partial_tools or artifacts
        ):
            partial_content = fallback_content
        if partial_content or partial_thinking or partial_tools or artifacts or stages:
            await asyncio.shield(
                asyncio.to_thread(
                    append_session_turn,
                    db_path,
                    session_id=session_id,
                    role="assistant",
                    content=partial_content,
                    thinking=partial_thinking,
                    tool_calls=partial_tools,
                    provider_id=provider_id,
                    model_id=model_id,
                    metadata=_build_metadata(aborted=True, **extra_metadata),
                    turn_id=assistant_turn_id,
                )
            )

    async def _persist_stopped_turn() -> None:
        stopped_stage = _active_stage_info()
        if stopped_stage is None:
            await _persist_aborted_turn(fallback_content="Stopped before completion.", force_persist=True)
        else:
            await _persist_aborted_turn(
                fallback_content=f"Stopped during {stopped_stage['label']}.",
                force_persist=True,
                stopped_at_stage=stopped_stage["stage"],
            )

    def _done_frame(state_snapshot: Any, *, interrupted: bool, aborted: bool = False) -> StreamEvent:
        payload: dict[str, Any] = {
            "thread_id": thread_id,
            "interrupted": interrupted,
            "aborted": aborted,
            "duration_ms": max(0, int((time.monotonic() - stream_started_mono) * 1000)),
        }
        if session_id is not None:
            payload["session_id"] = session_id
            if current_run_envelope is not None:
                payload["turn_id"] = assistant_turn_id
        if current_run_envelope is not None:
            payload[RUN_ENVELOPE_METADATA_KEY] = copy.deepcopy(current_run_envelope)
        if done_extra_builder is not None:
            payload.update(done_extra_builder(state_snapshot, interrupted))
        return StreamEvent("done", _redact_value(payload, secrets))

    try:
        durability = {"durability": "sync"} if sync_checkpoints or budget is not None or fence is not None else {}
        async for event in graph.astream_events(graph_input, config=config, version="v2", **durability):
            kind = event.get("event")
            run_id = str(event.get("run_id") or "")
            data = event.get("data") or {}

            if builder_trace is not None and kind in {
                "on_chain_start",
                "on_chain_end",
                "on_chain_error",
            }:
                metadata = event.get("metadata") or {}
                node_name = metadata.get("langgraph_node")
                if (
                    isinstance(node_name, str)
                    and node_name
                    and str(event.get("name") or "") == node_name
                    and metadata.get("langgraph_checkpoint_ns")
                ):
                    try:
                        if kind == "on_chain_start":
                            await builder_trace.begin_graph_node(
                                run_id,
                                node_name,
                                data.get("input"),
                            )
                        elif kind == "on_chain_end":
                            await builder_trace.end_graph_node(
                                run_id,
                                status="ok",
                                output_data=data.get("output"),
                            )
                        else:
                            await builder_trace.end_graph_node(
                                run_id,
                                status="error",
                                error=str(data.get("error") or "Graph node failed"),
                            )
                    except Exception:
                        logger.warning(
                            "Builder trace graph-node capture failed for %s",
                            node_name,
                            exc_info=True,
                        )
                    continue

            if kind in {"on_chat_model_stream", "on_chat_model_end"}:
                metadata = event.get("metadata") or {}
                attempt_id = metadata.get("provider_model_attempt")
                if not model_text_stream or metadata.get("provider_internal") or attempt_id in abandoned_models:
                    continue
                if kind == "on_chat_model_stream":
                    if attempt_id and attempt_id not in model_output_starts:
                        model_output_starts[attempt_id] = (len(content_parts), len(thinking_parts), copy.copy(sanitizer))
                    text_raw, think_raw = extract_chunk_deltas(data.get("chunk"))
                    if text_raw or think_raw:
                        streamed_run_ids.add(run_id)
                    for frame in _emit_normalized_deltas(text_raw, think_raw):
                        yield frame
                else:
                    model_output_starts.pop(attempt_id, None)
                    if run_id not in streamed_run_ids:
                        output = data.get("output")
                        text_raw, think_raw = extract_chunk_deltas(output)
                        for frame in _emit_normalized_deltas(text_raw, think_raw):
                            yield frame
                    for frame in _flush_sanitizer():
                        yield frame

            elif kind == "on_tool_start":
                raw_call_id = run_id or f"call-{uuid.uuid4().hex[:10]}"
                call_id = redact_secrets(str(raw_call_id), secrets)
                name = redact_secrets(str(event.get("name") or "tool"), secrets)
                if name == QUESTION_TOOL:
                    continue  # Its structured interaction is the public record; tool inputs contain unrevealed hints.
                safe_input = _redact_value(_to_json_safe(data.get("input")), secrets)
                tool_calls_by_id[call_id] = {
                    "call_id": call_id,
                    "name": name,
                    "input": safe_input,
                    "status": "running",
                }
                tool_order.append(call_id)
                yield StreamEvent(
                    "tool:start",
                    {
                        "call_id": call_id,
                        "name": name,
                        "input": safe_input,
                        **frame_scope,
                    },
                )

            elif kind in {"on_tool_end", "on_tool_error"}:
                raw_call_id = run_id or f"call-{uuid.uuid4().hex[:10]}"
                call_id = redact_secrets(str(raw_call_id), secrets)
                name = redact_secrets(str(event.get("name") or "tool"), secrets)
                if name == QUESTION_TOOL:
                    continue
                raw_output = data.get("output")
                if kind == "on_tool_error":
                    error = data.get("error")
                    if classify_tool_errors:
                        if (
                            not isinstance(error, Exception)
                            or isinstance(error, (GraphBubbleUp, RunOwnershipLost, RunBudgetExceeded))
                        ):
                            continue
                        from app.runtime.tool_outcomes import RECOVERABLE_READ_TOOLS, read_failure_payload

                        if name not in RECOVERABLE_READ_TOOLS:
                            continue
                        raw_output = json.dumps(read_failure_payload(name))
                    else:
                        raw_output = str(error or "Tool execution failed")
                safe_output = _redact_value(_serialize_tool_output(raw_output), secrets)
                if name == "update_recommendation_board" and isinstance(safe_output, str):
                    try:
                        safe_output = json.loads(safe_output)
                    except json.JSONDecodeError:
                        pass
                status = (
                    "error"
                    if kind == "on_tool_error"
                    or getattr(raw_output, "status", None) == "error"
                    or (
                        (classify_tool_errors or name == FORMAL_ASSESSMENT_TOOL)
                        and _tool_output_looks_like_error(safe_output)
                    )
                    else "ok"
                )
                if call_id not in tool_calls_by_id:
                    tool_calls_by_id[call_id] = {
                        "call_id": call_id,
                        "name": name,
                        "input": None,
                    }
                    tool_order.append(call_id)
                tool_calls_by_id[call_id]["output"] = safe_output
                tool_calls_by_id[call_id]["status"] = status
                yield StreamEvent(
                    "tool:end",
                    {
                        "call_id": call_id,
                        "name": name,
                        "output": safe_output,
                        "status": status,
                        **frame_scope,
                    },
                )
                artifact = _extract_artifact(raw_output) if kind == "on_tool_end" else None
                if artifact is not None and session_id is not None:
                    artifact = _redact_value(artifact, secrets)
                    if _upsert_artifact(artifacts, artifact):
                        yield StreamEvent("artifact", {**artifact, **frame_scope})

            elif kind == "on_custom_event":
                custom_name = str(event.get("name") or "")
                if custom_name == "model_replace" and model_text_stream:
                    attempt_id = data["attempt_id"]
                    abandoned_models.add(attempt_id)
                    start = model_output_starts.pop(attempt_id, None)
                    if start is not None:
                        content_start, thinking_start, sanitizer = start
                        del content_parts[content_start:]
                        del thinking_parts[thinking_start:]
                    yield StreamEvent("model:replace", {
                        **frame_scope, **data, "content": "".join(content_parts), "thinking": "".join(thinking_parts),
                    })
                elif custom_name == "progress" and isinstance(data, dict):
                    yield StreamEvent("progress", data)
                elif custom_name == "stage" and isinstance(data, dict):
                    stage_key = redact_secrets(str(data.get("stage") or "").strip(), secrets)
                    if stage_key:
                        stage_record: dict[str, Any] = {
                            "stage": stage_key,
                            "label": redact_secrets(str(data.get("label") or stage_key), secrets),
                            "status": str(data.get("status") or "running"),
                            "timestamp": str(data.get("timestamp") or utc_now_iso()),
                        }
                        if data.get("detail") is not None:
                            stage_record["detail"] = redact_secrets(str(data["detail"]), secrets)
                        if isinstance(data.get("details"), dict):
                            stage_record["details"] = _redact_value(data["details"], secrets)
                        if stage_key in stage_index_by_key:
                            stages[stage_index_by_key[stage_key]] = stage_record
                        else:
                            stage_index_by_key[stage_key] = len(stages)
                            stages.append(stage_record)
                        current_stage = stage_record
                        yield StreamEvent("stage", {**stage_record, **frame_scope})
                elif custom_name == "thinking" and isinstance(data, dict):
                    thinking_text = str(data.get("text") or "")
                    if thinking_text:
                        thinking_text = redact_secrets(thinking_text, secrets)
                        thinking_parts.append(thinking_text)
                        yield StreamEvent("thinking", {"text": thinking_text, **frame_scope})
                elif custom_name == "tool_activity" and isinstance(data, dict):
                    phase = str(data.get("phase") or "").strip().lower()
                    raw_call_id = str(data.get("call_id") or f"call-{uuid.uuid4().hex[:10]}")
                    call_id = redact_secrets(raw_call_id, secrets)
                    tool_name = redact_secrets(str(data.get("name") or "tool"), secrets)
                    if tool_name == QUESTION_TOOL:
                        continue
                    if phase == "start":
                        safe_input = _redact_value(_to_json_safe(data.get("input")), secrets)
                        tool_calls_by_id[call_id] = {
                            "call_id": call_id,
                            "name": tool_name,
                            "input": safe_input,
                            "status": "running",
                        }
                        if call_id not in tool_order:
                            tool_order.append(call_id)
                        yield StreamEvent(
                            "tool:start",
                            {
                                "call_id": call_id,
                                "name": tool_name,
                                "input": safe_input,
                                **frame_scope,
                            },
                        )
                    elif phase == "end":
                        status = str(data.get("status") or "ok")
                        safe_output = _redact_value(_to_json_safe(data.get("output")), secrets)
                        if call_id not in tool_calls_by_id:
                            tool_calls_by_id[call_id] = {
                                "call_id": call_id,
                                "name": tool_name,
                                "input": None,
                            }
                            tool_order.append(call_id)
                        tool_calls_by_id[call_id]["output"] = safe_output
                        tool_calls_by_id[call_id]["status"] = status
                        yield StreamEvent(
                            "tool:end",
                            {
                                "call_id": call_id,
                                "name": tool_name,
                                "output": safe_output,
                                "status": status,
                                **frame_scope,
                            },
                        )

        for frame in _flush_sanitizer():
            yield frame

        async def _run_verification(content: str) -> dict[str, Any] | None:
            # Background verification is not part of the Learn run budget.
            set_active_run_budget(None)
            if verification_runner is None:
                return None
            try:
                verification_result = await verification_runner(content)
            except Exception:
                logger.warning(
                    "Live verification runner failed for session %s",
                    session_id,
                )
                verification_result = {
                    "status": "unavailable",
                    "note": "Live verification failed before checking this reply; this reply was not checked.",
                    "pointer": None,
                    "claim_id": None,
                    "source_ids": [],
                    "locator": None,
                    "error_code": "VERIFIER_ERROR",
                }
            if isinstance(verification_result, dict):
                verification_result = _redact_value(verification_result, secrets)
                projected_review = (
                    verification_review(assistant_turn_id, session_id, current_run_envelope, verification_result)
                    if session_id is not None and current_run_envelope is not None
                    and not base_turn_metadata.get("side_question_group_id") else None
                )
                review = (
                    _redact_value(projected_review.model_dump(mode="json"), secrets)
                    if projected_review is not None else None
                )
                stage_status = (
                    "error"
                    if verification_result.get("status") == "unavailable"
                    else "done"
                )
                for stage in stages:
                    if stage.get("stage") == "verification":
                        stage["status"] = stage_status
                        stage["detail"] = str(
                            verification_result.get("note")
                            or verification_result.get("error_code")
                            or ""
                        ) or None
                if persist_turns and db_path is not None and session_id is not None:
                    try:
                        await asyncio.to_thread(
                            update_session_turn_metadata,
                            db_path,
                            session_id,
                            assistant_turn_id,
                            {
                                "verification": dict(verification_result),
                                "stages": [dict(stage) for stage in stages],
                                **({"interactions": [*turn_interactions, review]} if review else {}),
                            },
                        )
                    except Exception:
                        logger.warning(
                            "Failed to attach verification metadata for session %s",
                            session_id,
                            exc_info=True,
                        )
                return {**verification_result, **({"review": review} if review else {})}
            stages[:] = [stage for stage in stages if stage.get("stage") != "verification"]
            if persist_turns and db_path is not None and session_id is not None:
                try:
                    await asyncio.to_thread(
                        update_session_turn_metadata,
                        db_path,
                        session_id,
                        assistant_turn_id,
                        {"stages": [dict(stage) for stage in stages]},
                    )
                except Exception:
                    logger.warning(
                        "Failed to clear verification stage for session %s",
                        session_id,
                        exc_info=True,
                    )
            return None

        def _maybe_start_verification(content: str) -> asyncio.Task[dict[str, Any] | None] | None:
            if (
                verification_runner is None
                or not persist_turns
                or db_path is None
                or session_id is None
                or not content.strip()
            ):
                return None
            token = active_run_fence.set(None)
            try:
                return asyncio.create_task(_run_verification(content))
            finally:
                active_run_fence.reset(token)

        def _verification_applicable(
            content: str,
            state_snapshot: Any,
            *,
            status: str | None = None,
        ) -> bool:
            values = getattr(state_snapshot, "values", None)
            pack_missing = isinstance(values, dict) and bool(
                values.get("pack_missing_readiness")
            )
            envelope_status = status or (
                current_run_envelope.get("status")
                if isinstance(current_run_envelope, dict)
                else None
            )
            if envelope_status in {"exhausted", "partial", "blocked", "failed", "cancelled"}:
                return False
            return (
                verification_runner is not None
                and persist_turns
                and db_path is not None
                and session_id is not None
                and bool(content.strip())
                and not pack_missing
            )

        def _mark_verification_running() -> dict[str, Any]:
            record: dict[str, Any] = {
                "stage": "verification",
                "label": "Verifying reply",
                "status": "running",
                "timestamp": utc_now_iso(),
            }
            if "verification" in stage_index_by_key:
                stages[stage_index_by_key["verification"]] = record
            else:
                stage_index_by_key["verification"] = len(stages)
                stages.append(record)
            nonlocal current_stage
            current_stage = record
            return record

        async def _await_verification(
            task: asyncio.Task[dict[str, Any] | None] | None,
        ) -> AsyncIterator[StreamEvent]:
            if task is None:
                return
            try:
                verification_result = await asyncio.shield(task)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning(
                    "Live verification task failed for session %s",
                    session_id,
                    exc_info=True,
                )
                return
            if isinstance(verification_result, dict):
                nonlocal verification
                review = verification_result.pop("review", None)
                verification = verification_result
                if review is not None:
                    yield StreamEvent("interaction", {**review, **frame_scope})
                yield StreamEvent("verification", {**verification, **frame_scope})

        state_snapshot = await graph.aget_state(config)
        pending = extract_pending_interrupt(state_snapshot, thread_id=thread_id)
        question = pending_question(pending)
        messages = (state_snapshot.values or {}).get("messages") or []
        answered = [item.model_dump(mode="json") for item in resolved_questions(messages[pre_msg_count:])]
        turn_interactions = [*answered, question.model_dump(mode="json")] if question is not None else answered
        interaction_metadata = {"interactions": answered} if answered else {}
        final_content = "".join(content_parts)
        final_thinking = "".join(thinking_parts) or None
        final_tools = _collect_tool_calls(tool_order, tool_calls_by_id)

        if pending is not None:
            pending_payload = pending.get("payload") if isinstance(pending, dict) else None
            interrupt_detail = (
                str(pending_payload.get("type") or "")
                if isinstance(pending_payload, dict)
                else ""
            )
            await _set_run_envelope("waiting", detail=interrupt_detail or "interrupt")
            verification_stage = (
                _mark_verification_running()
                if _verification_applicable(final_content, state_snapshot)
                else None
            )
            if persist_turns and db_path is not None and session_id is not None:
                if final_content or final_thinking or final_tools or artifacts or stages or question is not None:
                    interruption_metadata = (
                        {"interactions": turn_interactions}
                        if question is not None else {"interrupt": pending, **interaction_metadata}
                    )
                    await asyncio.to_thread(
                        append_session_turn,
                        db_path,
                        session_id=session_id,
                        role="assistant",
                        content=final_content,
                        thinking=final_thinking,
                        tool_calls=final_tools,
                        provider_id=provider_id,
                        model_id=model_id,
                        metadata=_build_metadata(interrupted=True, **interruption_metadata),
                        turn_id=assistant_turn_id,
                    )
            if verification_stage is not None:
                yield StreamEvent("stage", {**verification_stage, **frame_scope})
            if interrupt_detail == FALLBACK_INTERRUPT:
                # Older clients surface provider guidance via error frames.
                yield StreamEvent("error", _redact_value({
                    "code": pending_payload["code"],
                    "message": pending_payload["message"],
                    "recoverable": True,
                }, secrets))
            for interaction in answered:
                yield StreamEvent("interaction", _redact_value(interaction, secrets))
            if question is not None:
                yield StreamEvent("interaction", _redact_value(question.model_dump(mode="json"), secrets))
            else:
                yield StreamEvent("interrupt", {**_redact_value(pending, secrets), **frame_scope})
            yield _done_frame(state_snapshot, interrupted=True)
            completed = True
            # Start the sidecar only after done reaches the run registry so the
            # next turn can overlap verification without tripping the active-run guard.
            verification_task = (
                _maybe_start_verification(final_content)
                if verification_stage is not None
                else None
            )
            async for frame in _await_verification(verification_task):
                yield frame
            return

        if not final_content:
            trailing_text = _extract_trailing_ai_text(state_snapshot, pre_msg_count)
            if trailing_text:
                trailing_text = redact_secrets(trailing_text, secrets)
                content_parts.append(trailing_text)
                final_content = trailing_text
                yield StreamEvent("token", {"text": trailing_text, **frame_scope})
        else:
            stop_notice = _extract_stop_notice_text(state_snapshot)
            if stop_notice:
                stop_notice = redact_secrets(stop_notice, secrets)
                if not final_content.endswith(stop_notice):
                    separator = "" if final_content.endswith(("\n", " ")) else "\n\n"
                    appended = separator + stop_notice
                    content_parts.append(appended)
                    final_content += appended
                    yield StreamEvent("token", {"text": appended, **frame_scope})

        if pre_final_frames_builder is not None:
            for event_name, payload in pre_final_frames_builder(state_snapshot) or ():
                yield StreamEvent(event_name, _redact_value(payload, secrets))

        final_status = "completed"
        final_detail = None
        if budget is not None:
            budget.sync_active_time()
            final_status, final_detail = budget.resolve_terminal_status()
        verification_stage = (
            _mark_verification_running()
            if _verification_applicable(
                final_content,
                state_snapshot,
                status=final_status,
            )
            else None
        )
        await _set_run_envelope(final_status, detail=final_detail)
        if final_payload_builder is not None:
            if verification_stage is not None:
                yield StreamEvent("stage", {**verification_stage, **frame_scope})
            yield StreamEvent(
                "final",
                _redact_value(final_payload_builder(state_snapshot), secrets),
            )
        elif persist_turns and db_path is not None and session_id is not None:
            turn_out = await asyncio.to_thread(
                append_session_turn,
                db_path,
                session_id=session_id,
                role="assistant",
                content=final_content,
                thinking=final_thinking,
                tool_calls=final_tools,
                provider_id=provider_id,
                model_id=model_id,
                metadata=_build_metadata(**interaction_metadata),
                turn_id=assistant_turn_id,
            )
            if verification_stage is not None:
                yield StreamEvent("stage", {**verification_stage, **frame_scope})
            final_payload = {
                "turn": turn_out,
                "provider_id": provider_id,
                "model_id": model_id,
                "thread_id": thread_id,
            }
            turn_usage = (turn_out.get("metadata") or {}).get("usage")
            if turn_usage is not None:
                final_payload["usage"] = turn_usage
            for interaction in answered:
                yield StreamEvent("interaction", _redact_value(interaction, secrets))
            yield StreamEvent("final", _redact_value(final_payload, secrets))

        yield _done_frame(state_snapshot, interrupted=False)
        completed = True
        # Start the sidecar only after done reaches the run registry so the
        # next turn can overlap verification without tripping the active-run guard.
        verification_task = (
            _maybe_start_verification(final_content)
            if verification_stage is not None
            else None
        )
        async for frame in _await_verification(verification_task):
            yield frame

    except RunOwnershipLost:
        raise
    except Exception as exc:
        check_run_ownership()
        completed = True
        code, message = map_stream_error(exc, secrets=secrets)
        await _set_run_envelope("failed", detail=code)
        stopped_stage = _active_stage_info()
        extra_meta: dict[str, Any] = {"error_code": code}
        if persist_turns:
            # The answer may already be committed even if its follow-up model reply failed.
            try:
                failed_snapshot = await graph.aget_state(config)
                failed_messages = (failed_snapshot.values or {}).get("messages") or []
                accepted = resolved_questions(failed_messages[pre_msg_count:])
                if accepted:
                    extra_meta["interactions"] = [item.model_dump(mode="json") for item in accepted]
            except Exception:
                logger.warning("Could not read accepted interaction history for session %s", session_id)
        if stopped_stage is not None:
            extra_meta["stopped_at_stage"] = stopped_stage["stage"]
            fallback_msg = f"Failed during {stopped_stage['label']}: {message}"
        else:
            fallback_msg = f"Failed: {message}"
        await _persist_aborted_turn(
            fallback_content=fallback_msg,
            force_persist=True,
            **extra_meta,
        )
        yield StreamEvent(
            "error",
            _redact_value(
                {"code": code, "message": message, "detail": message},
                secrets,
            ),
        )
        yield _done_frame(None, interrupted=False)

    finally:
        if not completed:
            if fence is not None and db_path is not None:
                stopped_fence = replace(fence, allow_stopped_turn=True)
                with closing(connect_db(db_path)) as con:
                    try:
                        stopped_fence.check(con)
                    except RunOwnershipLost:
                        stopped_fence = None
                    already_saved = con.execute(
                        "SELECT 1 FROM session_turns WHERE id = ?", (assistant_turn_id,),
                    ).fetchone()
                if stopped_fence is not None and already_saved is None:
                    if session_id is not None and current_run_envelope is not None:
                        current_run_envelope = load_run_envelope(db_path, session_id)
                    token = active_run_fence.set(stopped_fence)
                    try:
                        await _persist_stopped_turn()
                    finally:
                        active_run_fence.reset(token)
            elif current_run_envelope is not None:
                try:
                    await asyncio.shield(
                        _set_run_envelope("cancelled", detail="aborted")
                    )
                except asyncio.CancelledError:
                    pass
            if fence is None:
                await _persist_stopped_turn()
        end_usage_tracking(usage_token)
        reset_active_run_budget(budget_token)


async def stream_graph_events(
    graph: Any,
    graph_input: Any,
    config: dict[str, Any],
    *,
    db_path: Path | None = None,
    session_id: str | None = None,
    thread_id: str,
    provider_id: str | None,
    model_id: str | None,
    turn_id: str | None = None,
    secrets: Iterable[str | None] = (),
    final_payload_builder: Callable[[Any], dict[str, Any]] | None = None,
    done_extra_builder: Callable[[Any, bool], dict[str, Any]] | None = None,
    pre_final_frames_builder: Callable[[Any], Iterable[tuple[str, dict[str, Any]]]] | None = None,
    model_text_stream: bool = True,
    verification_runner: Callable[[str], Awaitable[dict[str, Any] | None]] | None = None,
    turn_metadata: dict[str, Any] | None = None,
    builder_trace: Any | None = None,
    run_envelope: dict[str, Any] | None = None,
    classify_tool_errors: bool = False,
    sync_checkpoints: bool = False,
) -> AsyncIterator[str]:
    """Run a LangGraph graph via astream_events(v2) and yield normalized SSE frames."""
    async with aclosing(
        stream_graph_event_frames(
            graph,
            graph_input,
            config,
            db_path=db_path,
            session_id=session_id,
            thread_id=thread_id,
            provider_id=provider_id,
            model_id=model_id,
            turn_id=turn_id,
            secrets=secrets,
            final_payload_builder=final_payload_builder,
            done_extra_builder=done_extra_builder,
            pre_final_frames_builder=pre_final_frames_builder,
            model_text_stream=model_text_stream,
            verification_runner=verification_runner,
            turn_metadata=turn_metadata,
            builder_trace=builder_trace,
            run_envelope=run_envelope,
            classify_tool_errors=classify_tool_errors,
            sync_checkpoints=sync_checkpoints,
        )
    ) as events:
        async for event in events:
            yield format_sse(event.event, event.data)


async def stream_builder_graph_turn(
    *,
    trace_factory: Callable[..., Awaitable[Any]],
    trace_kwargs: dict[str, Any],
    graph_factory: Callable[[Any], Any],
    graph_input: Any,
    config: dict[str, Any],
    stream_kwargs: dict[str, Any],
) -> AsyncIterator[str]:
    """Own Builder trace/debug lifecycle over the shared typed graph event stream."""
    trace_options = dict(trace_kwargs)
    debug_captured = bool(trace_options.get("debug_captured"))
    debug_frames = BuilderDebugFrameBuffer(enabled=debug_captured)
    trace_options["on_event"] = debug_frames.on_event if debug_captured else None
    trace = await trace_factory(**trace_options)
    graph = graph_factory(trace)
    options = dict(stream_kwargs)
    options["builder_trace"] = trace
    completed = False
    failed = False
    aborted = False
    interrupted = False
    try:
        async with aclosing(
            stream_graph_event_frames(graph, graph_input, config, **options)
        ) as events:
            async for event in events:
                if event.event == "error":
                    failed = True
                    await trace.mark_error(
                        code=str(event.data.get("code") or "STREAM_ERROR"),
                        message=str(event.data.get("message") or ""),
                        detail=event.data.get("detail"),
                    )
                elif event.event == "done":
                    interrupted = bool(event.data.get("interrupted"))
                    if event.data.get("aborted") and not failed:
                        aborted = True
                if event.event == "done" and debug_captured:
                    # Finish before ``done`` only when live debug is active so
                    # the run_end event can stream as the final debug frame while
                    # the default non-debug frame ordering stays unchanged.
                    await asyncio.shield(
                        trace.finish_run(aborted=aborted, interrupted=interrupted)
                    )
                for debug_event in debug_frames.drain():
                    yield format_sse(debug_event.event, debug_event.data)
                yield format_sse(event.event, event.data)
        completed = True
    except asyncio.CancelledError:
        aborted = True
        raise
    except Exception as exc:
        failed = True
        await trace.mark_error(
            code="STREAM_ERROR",
            message=str(exc) or exc.__class__.__name__,
        )
        raise
    finally:
        if not completed and not failed and not aborted:
            aborted = True
        try:
            await asyncio.shield(
                trace.finish_run(aborted=aborted, interrupted=interrupted)
            )
        except asyncio.CancelledError:
            pass
        except Exception:
            pass
