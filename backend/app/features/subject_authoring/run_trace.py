"""Shared durable Builder run-trace collector and read service for create/edit turns.

Issue #66 owns capture, persistence, redaction/truncation, gating, and usage
attribution.  Issue #67 exposes read-only HTTP endpoints and additive live SSE
frames on top of the read helpers and ``on_event`` callback seam defined here.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from contextlib import closing
import inspect
import logging
import os
from pathlib import Path
import re
import time
import uuid
from typing import Any

from app.db import connect_db, dump_json, load_json, utc_now_iso
from app.domain.providers import (
    get_search_settings_record,
    is_sensitive_header,
    list_provider_records,
    provider_secrets,
    redact_secrets,
)
from app.runtime.json_safe import json_safe

logger = logging.getLogger(__name__)

PAYLOAD_UNAVAILABLE_REASON = "payload not captured — Debug Mode was off"
DEFAULT_MAX_PAYLOAD_CHARS = 16_000
MAX_PAYLOAD_CHARS_ENV = "WORKBENCH_BUILDER_TRACE_MAX_CHARS"

_SENSITIVE_KEYS = frozenset(
    {
        "api_key",
        "apikey",
        "access_token",
        "auth",
        "authorization",
        "client_secret",
        "password",
        "proxy-authorization",
        "refresh_token",
        "secret",
        "token",
        "x-api-key",
    }
)
_EXTRA_QUERY_SECRET_RE = re.compile(
    r"([?&](?:api_key|apikey|access_token|auth_token|token|secret|password)=)[^&\s\"']+",
    re.IGNORECASE,
)
_URL_USERINFO_RE = re.compile(r"(https?://)[^/\s:@]+:[^/\s@]+@")
_SKELETON_METADATA_KEYS = frozenset(
    {
        "aborted",
        "action",
        "attempt",
        "check",
        "decision",
        "error_code",
        "error_count",
        "error_codes",
        "error_message",
        "interrupted",
        "max_attempts",
        "mode",
        "node",
        "operation",
        "outcome",
        "proposal_id",
        "provider_id",
        "model_id",
        "retry_decision",
        "saved",
        "section",
        "subject_id",
        "tool_name",
    }
)
_TOOL_NAMES: dict[str, tuple[str, str]] = {
    "search_web": ("search", "search"),
    "fetch_url": ("fetch", "fetch"),
    "read_local_doc": ("read", "read"),
    "research": ("research", "research"),
    "research_sources": ("research", "research"),
}
_UNSET = object()


def resolve_max_payload_chars(value: int | None = None) -> int:
    if isinstance(value, int) and value > 0:
        return value
    raw = os.getenv(MAX_PAYLOAD_CHARS_ENV)
    if raw:
        try:
            parsed = int(raw.strip())
            if parsed > 0:
                return parsed
        except ValueError:
            pass
    return DEFAULT_MAX_PAYLOAD_CHARS


def collect_trace_secrets(
    db_path: Path,
    base_secrets: Iterable[str | None] = (),
) -> tuple[str, ...]:
    """Collect provider/search credentials that must never reach trace storage."""
    values: list[str] = []
    seen: set[str] = set()

    def add(candidate: str | None) -> None:
        cleaned = (candidate or "").strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            values.append(cleaned)

    for secret in base_secrets:
        add(secret)
    try:
        for provider in list_provider_records(db_path):
            for secret in provider_secrets(provider):
                add(secret)
    except Exception:
        pass
    try:
        search = get_search_settings_record(db_path)
        if search is not None:
            add(search.api_key)
    except Exception:
        pass
    return tuple(values)


def _redact_value(value: Any, secrets: Iterable[str | None]) -> Any:
    if isinstance(value, Mapping):
        redacted: dict[str, Any] = {}
        for key, item in value.items():
            key_text = str(key)
            if key_text.strip().lower() in _SENSITIVE_KEYS or is_sensitive_header(key_text):
                redacted[key_text] = "[REDACTED]" if item is not None else None
            else:
                redacted[key_text] = _redact_value(item, secrets)
        return redacted
    if isinstance(value, (list, tuple, set)):
        return [_redact_value(item, secrets) for item in value]
    if isinstance(value, str):
        cleaned = redact_secrets(value, secrets)
        cleaned = _URL_USERINFO_RE.sub(r"\1[REDACTED]@", cleaned)
        cleaned = _EXTRA_QUERY_SECRET_RE.sub(r"\1[REDACTED]", cleaned)
        return redact_secrets(cleaned, secrets)
    return value


def _marker(original_chars: int, original_bytes: int) -> str:
    return f"\n[TRUNCATED: original {original_chars} chars/{original_bytes} bytes]"


def _fit_preview(text: str, max_chars: int, marker: str) -> str:
    """Fit a string plus explicit marker under the serialized field cap."""
    low, high = 0, len(text)
    best: str | None = None
    while low <= high:
        mid = (low + high) // 2
        candidate = text[:mid] + marker
        if len(dump_json(candidate)) <= max_chars:
            best = candidate
            low = mid + 1
        else:
            high = mid - 1
    if best is not None:
        return best
    candidate = marker
    while candidate and len(dump_json(candidate)) > max_chars:
        candidate = candidate[:-1]
    return candidate


def _truncated_string(text: str, max_chars: int) -> tuple[str, dict[str, Any]]:
    original_chars = len(text)
    original_bytes = len(text.encode("utf-8"))
    marker = _marker(original_chars, original_bytes)
    stored = _fit_preview(text, max_chars, marker)
    serialized = dump_json(stored)
    flag = {
        "truncated": True,
        "original_chars": original_chars,
        "stored_chars": len(serialized),
        "original_bytes": original_bytes,
        "stored_bytes": len(serialized.encode("utf-8")),
    }
    return stored, flag


def _collect_string_paths(value: Any, path: tuple[Any, ...] = ()) -> list[tuple[tuple[Any, ...], str]]:
    found: list[tuple[tuple[Any, ...], str]] = []
    if isinstance(value, Mapping):
        for key, item in value.items():
            found.extend(_collect_string_paths(item, (*path, key)))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            found.extend(_collect_string_paths(item, (*path, index)))
    elif isinstance(value, str):
        found.append((path, value))
    return found


def _get_path(value: Any, path: tuple[Any, ...]) -> Any:
    current = value
    for key in path:
        current = current[key]
    return current


def _set_path(value: Any, path: tuple[Any, ...], replacement: Any) -> None:
    current = value
    for key in path[:-1]:
        current = current[key]
    current[path[-1]] = replacement


def prepare_payload(
    value: Any,
    *,
    secrets: Iterable[str | None],
    max_chars: int,
) -> tuple[Any, dict[str, Any] | None]:
    """Redact and bound one event field while preserving explicit truncation sizes."""
    if value is None:
        return None, None
    safe = _redact_value(json_safe(value), secrets)
    serialized = dump_json(safe)
    original_chars = len(serialized)
    original_bytes = len(serialized.encode("utf-8"))
    if original_chars <= max_chars:
        return safe, None

    if isinstance(safe, str):
        stored, _string_flag = _truncated_string(safe, max_chars)
        serialized_stored = dump_json(stored)
        flag = {
            "truncated": True,
            "original_chars": original_chars,
            "stored_chars": len(serialized_stored),
            "original_bytes": original_bytes,
            "stored_bytes": len(serialized_stored.encode("utf-8")),
        }
        return stored, flag

    # Preserve container shape by shortening the largest strings until the
    # serialized field fits the configured cap.
    working = json_safe(safe)
    strings = sorted(
        _collect_string_paths(working),
        key=lambda item: len(item[1]),
        reverse=True,
    )
    field_marker = _marker(original_chars, original_bytes)
    for path, text in strings:
        if len(dump_json(working)) <= max_chars:
            break
        if not path:
            continue
        low, high = 0, len(text)
        best: str | None = None
        while low <= high:
            mid = (low + high) // 2
            candidate = text[:mid] + field_marker
            _set_path(working, path, candidate)
            size = len(dump_json(working))
            if size <= max_chars:
                best = candidate
                low = mid + 1
            else:
                high = mid - 1
        if best is None:
            _set_path(working, path, field_marker)
        else:
            _set_path(working, path, best)
    stored_serialized = dump_json(working)
    if len(stored_serialized) > max_chars:
        # Pathological object with no trimmable strings: store an explicit
        # truncated JSON preview instead of silently dropping content.
        preview = _fit_preview(serialized, max_chars, field_marker)
        serialized_preview = dump_json(preview)
        flag = {
            "truncated": True,
            "original_chars": original_chars,
            "stored_chars": len(serialized_preview),
            "original_bytes": original_bytes,
            "stored_bytes": len(serialized_preview.encode("utf-8")),
        }
        return preview, flag
    flag = {
        "truncated": True,
        "original_chars": original_chars,
        "stored_chars": len(stored_serialized),
        "original_bytes": original_bytes,
        "stored_bytes": len(stored_serialized.encode("utf-8")),
    }
    return working, flag


def _skeleton_metadata(
    metadata: Mapping[str, Any] | None,
    secrets: Iterable[str | None],
) -> dict[str, Any]:
    if not isinstance(metadata, Mapping):
        return {}
    result: dict[str, Any] = {}
    for key in _SKELETON_METADATA_KEYS:
        if key not in metadata:
            continue
        value = metadata[key]
        if key == "error_message" and isinstance(value, str):
            result[key] = redact_secrets(value, secrets)
        elif isinstance(value, (bool, int, float, str)) or value is None:
            result[key] = redact_secrets(value, secrets) if isinstance(value, str) else value
        elif isinstance(value, list) and all(isinstance(item, (str, int, float, bool)) for item in value):
            result[key] = [
                redact_secrets(item, secrets) if isinstance(item, str) else item
                for item in value
            ]
    return result


def _json_or_none(value: Any) -> str | None:
    if value is None:
        return None
    return dump_json(value)


def _event_summary_from_row(row: Mapping[str, Any]) -> dict[str, Any]:
    truncation = load_json(row.get("truncation_json"), {})
    if not isinstance(truncation, dict):
        truncation = {}
    return {
        "id": row["id"],
        "run_id": row["run_id"],
        "seq": int(row["seq"]),
        "ts": row["ts"],
        "kind": row["kind"],
        "name": row["name"],
        "parent_id": row.get("parent_id"),
        "status": row["status"],
        "duration_ms": row.get("duration_ms"),
        "payload_captured": bool(row.get("payload_captured")),
        "input": load_json(row.get("input_json"), None) if row.get("input_json") is not None else None,
        "action": load_json(row.get("action_json"), None) if row.get("action_json") is not None else None,
        "output": load_json(row.get("output_json"), None) if row.get("output_json") is not None else None,
        "metadata": load_json(row.get("metadata_json"), {}) or {},
        "truncation": truncation,
        "truncated": bool(truncation),
        "truncated_fields": sorted(truncation.keys()),
    }


def _run_summary_from_row(row: Mapping[str, Any]) -> dict[str, Any]:
    metadata = load_json(row.get("metadata_json"), {})
    if not isinstance(metadata, dict):
        metadata = {}
    return {
        "run_id": row["id"],
        "record_id": row["record_id"],
        "mode": row["mode"],
        "subject_id": row.get("subject_id"),
        "action": row.get("action"),
        "status": row["status"],
        "started_at": row["started_at"],
        "finished_at": row.get("finished_at"),
        "duration_ms": row.get("duration_ms"),
        "provider_id": row.get("provider_id"),
        "model_id": row.get("model_id"),
        "debug_captured": bool(row.get("debug_captured")),
        "event_count": int(row.get("event_count") or 0),
        "aborted": bool(row.get("aborted")),
        "interrupted": bool(row.get("interrupted")),
        "error_code": row.get("error_code"),
        "error_message": row.get("error_message"),
        "metadata": metadata,
    }


def get_builder_run(db_path: Path, run_id: str) -> dict[str, Any] | None:
    with closing(connect_db(db_path)) as con:
        row = con.execute("SELECT * FROM builder_runs WHERE id = ?", (run_id,)).fetchone()
    return _run_summary_from_row(dict(row)) if row is not None else None


def list_builder_runs(
    db_path: Path,
    record_id: str,
    *,
    mode: str | None = None,
) -> list[dict[str, Any]]:
    with closing(connect_db(db_path)) as con:
        if mode:
            rows = con.execute(
                """
                SELECT * FROM builder_runs
                WHERE record_id = ? AND mode = ?
                ORDER BY started_at ASC, rowid ASC
                """,
                (record_id, mode),
            ).fetchall()
        else:
            rows = con.execute(
                """
                SELECT * FROM builder_runs
                WHERE record_id = ?
                ORDER BY started_at ASC, rowid ASC
                """,
                (record_id,),
            ).fetchall()
    return [_run_summary_from_row(dict(row)) for row in rows]


def list_builder_run_events(db_path: Path, run_id: str) -> list[dict[str, Any]]:
    with closing(connect_db(db_path)) as con:
        rows = con.execute(
            "SELECT * FROM builder_run_events WHERE run_id = ? ORDER BY seq ASC",
            (run_id,),
        ).fetchall()
    return [_event_summary_from_row(dict(row)) for row in rows]


class BuilderRunTrace:
    """Collect one Builder turn's ordered durable events and live callbacks."""

    def __init__(
        self,
        db_path: Path,
        *,
        record_id: str,
        mode: str,
        subject_id: str | None = None,
        action: str | None = None,
        provider_id: str | None = None,
        model_id: str | None = None,
        secrets: Iterable[str | None] = (),
        debug_captured: bool = False,
        on_event: Callable[[dict[str, Any]], Any] | None = None,
        max_payload_chars: int | None = None,
        run_id: str | None = None,
    ) -> None:
        self.db_path = db_path
        self.run_id = run_id or f"brun-{uuid.uuid4().hex[:12]}"
        self.record_id = record_id
        self.mode = "edit" if mode == "edit" else "create"
        self.subject_id = subject_id or None
        self.action = action
        self.provider_id = provider_id
        self.model_id = model_id
        self.secrets = tuple(secrets)
        self.debug_captured = bool(debug_captured)
        self._on_event = on_event
        self.max_payload_chars = resolve_max_payload_chars(max_payload_chars)
        self._seq = 0
        self._started_mono = time.monotonic()
        self._started_at = utc_now_iso()
        self._finished = False
        self._failure: dict[str, Any] | None = None
        self._node_stack: list[str] = []
        self._open_graph_nodes: dict[str, dict[str, Any]] = {}
        self._open_tools: dict[str, dict[str, Any]] = {}
        self._open_monos: dict[str, float] = {}
        self.on_event = on_event

    @classmethod
    async def start(
        cls,
        db_path: Path,
        *,
        record_id: str,
        mode: str,
        subject_id: str | None = None,
        action: str | None = None,
        message: str | None = None,
        provider_id: str | None = None,
        model_id: str | None = None,
        secrets: Iterable[str | None] = (),
        debug_captured: bool = False,
        use_web_search: bool | None = None,
        local_paths: Iterable[str] | None = None,
        on_event: Callable[[dict[str, Any]], Any] | None = None,
        max_payload_chars: int | None = None,
    ) -> "BuilderRunTrace":
        trace = cls(
            db_path,
            record_id=record_id,
            mode=mode,
            subject_id=subject_id,
            action=action,
            provider_id=provider_id,
            model_id=model_id,
            secrets=collect_trace_secrets(db_path, secrets),
            debug_captured=debug_captured,
            on_event=on_event,
            max_payload_chars=max_payload_chars,
        )
        clean_action = (action or "").strip().lower() or ("message" if message else None)
        trace.action = clean_action
        await trace._create_run_row()
        await trace.record_user_message(
            message=message,
            action=clean_action,
            use_web_search=use_web_search,
            local_paths=list(local_paths or []),
        )
        return trace

    async def _create_run_row(self) -> None:
        with closing(connect_db(self.db_path)) as con:
            con.execute(
                """
                INSERT INTO builder_runs (
                    id, record_id, mode, subject_id, action, status, started_at,
                    provider_id, model_id, debug_captured, event_count, metadata_json
                ) VALUES (?, ?, ?, ?, ?, 'running', ?, ?, ?, ?, 0, '{}')
                """,
                (
                    self.run_id,
                    self.record_id,
                    self.mode,
                    self.subject_id,
                    self.action,
                    self._started_at,
                    self.provider_id,
                    self.model_id,
                    1 if self.debug_captured else 0,
                ),
            )
            con.commit()

    def current_parent_id(self) -> str | None:
        return self._node_stack[-1] if self._node_stack else None

    def _prepare_metadata(
        self,
        metadata: Mapping[str, Any] | None,
        *,
        skeleton_only: bool,
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        if skeleton_only:
            prepared = _skeleton_metadata(metadata, self.secrets)
            prepared["payload_captured"] = False
            prepared["payload_unavailable_reason"] = PAYLOAD_UNAVAILABLE_REASON
            return prepared, None
        raw_metadata = dict(metadata or {})
        prepared_value, flag = prepare_payload(
            raw_metadata,
            secrets=self.secrets,
            max_chars=self.max_payload_chars,
        )
        if isinstance(prepared_value, dict):
            prepared = prepared_value
        else:
            # Metadata must remain an object for stable event contracts.
            prepared = {"value": prepared_value}
        return prepared, flag

    async def _insert_event(
        self,
        *,
        kind: str,
        name: str,
        parent_id: str | None,
        status: str,
        duration_ms: int | None,
        input_value: Any,
        action_value: Any,
        output_value: Any,
        metadata: Mapping[str, Any] | None,
        ts: str | None = None,
    ) -> dict[str, Any]:
        ts_value = ts or utc_now_iso()
        self._seq += 1
        seq = self._seq
        event_id = f"bev-{uuid.uuid4().hex[:12]}"
        truncation: dict[str, Any] = {}
        if self.debug_captured:
            input_prepared, input_flag = prepare_payload(
                input_value, secrets=self.secrets, max_chars=self.max_payload_chars
            )
            action_prepared, action_flag = prepare_payload(
                action_value, secrets=self.secrets, max_chars=self.max_payload_chars
            )
            output_prepared, output_flag = prepare_payload(
                output_value, secrets=self.secrets, max_chars=self.max_payload_chars
            )
            metadata_prepared, metadata_flag = self._prepare_metadata(
                metadata, skeleton_only=False
            )
            for field_name, flag in (
                ("input", input_flag),
                ("action", action_flag),
                ("output", output_flag),
                ("metadata", metadata_flag),
            ):
                if flag:
                    truncation[field_name] = flag
            payload_captured = True
        else:
            input_prepared = None
            action_prepared = None
            output_prepared = None
            metadata_prepared, _metadata_flag = self._prepare_metadata(
                metadata, skeleton_only=True
            )
            payload_captured = False
        with closing(connect_db(self.db_path)) as con:
            con.execute(
                """
                INSERT INTO builder_run_events (
                    id, run_id, seq, ts, kind, name, parent_id, status, duration_ms,
                    payload_captured, input_json, action_json, output_json,
                    metadata_json, truncation_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event_id,
                    self.run_id,
                    seq,
                    ts_value,
                    str(kind),
                    str(name),
                    parent_id,
                    str(status),
                    duration_ms,
                    payload_captured,
                    _json_or_none(input_prepared),
                    _json_or_none(action_prepared),
                    _json_or_none(output_prepared),
                    dump_json(metadata_prepared),
                    dump_json(truncation),
                ),
            )
            con.execute(
                "UPDATE builder_runs SET event_count = ? WHERE id = ?",
                (seq, self.run_id),
            )
            con.commit()
        if status == "running":
            self._open_monos[event_id] = time.monotonic()
        event = {
            "id": event_id,
            "run_id": self.run_id,
            "seq": seq,
            "ts": ts_value,
            "kind": str(kind),
            "name": str(name),
            "parent_id": parent_id,
            "status": str(status),
            "duration_ms": duration_ms,
            "payload_captured": payload_captured,
            "input": input_prepared,
            "action": action_prepared,
            "output": output_prepared,
            "metadata": metadata_prepared,
            "truncation": truncation,
            "truncated": bool(truncation),
            "truncated_fields": sorted(truncation.keys()),
        }
        await self._notify(event)
        return event

    async def _notify(self, event: dict[str, Any]) -> None:
        if self._on_event is None:
            return
        try:
            result = self._on_event(dict(event))
            if inspect.isawaitable(result):
                await result
        except Exception:
            logger.warning("Builder run trace listener failed", exc_info=True)

    async def record_event(
        self,
        kind: str,
        name: str,
        *,
        parent_id: Any = _UNSET,
        status: str = "ok",
        duration_ms: int | None = None,
        input: Any = None,
        action: Any = None,
        output: Any = None,
        metadata: Mapping[str, Any] | None = None,
        ts: str | None = None,
    ) -> dict[str, Any]:
        resolved_parent = self.current_parent_id() if parent_id is _UNSET else parent_id
        return await self._insert_event(
            kind=kind,
            name=name,
            parent_id=resolved_parent,
            status=status,
            duration_ms=duration_ms,
            input_value=input,
            action_value=action,
            output_value=output,
            metadata=metadata,
            ts=ts,
        )

    async def start_event(
        self,
        kind: str,
        name: str,
        *,
        parent_id: Any = _UNSET,
        input: Any = None,
        action: Any = None,
        output: Any = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        return await self.record_event(
            kind,
            name,
            parent_id=parent_id,
            status="running",
            input=input,
            action=action,
            output=output,
            metadata=metadata,
        )

    async def update_event(
        self,
        event_id: str,
        *,
        status: Any = _UNSET,
        duration_ms: Any = _UNSET,
        input: Any = _UNSET,
        action: Any = _UNSET,
        output: Any = _UNSET,
        metadata: Any = _UNSET,
    ) -> dict[str, Any] | None:
        with closing(connect_db(self.db_path)) as con:
            row = con.execute(
                "SELECT * FROM builder_run_events WHERE id = ? AND run_id = ?",
                (event_id, self.run_id),
            ).fetchone()
        if row is None:
            return None
        existing = _event_summary_from_row(dict(row))
        truncation = dict(existing["truncation"])
        next_status = existing["status"] if status is _UNSET else str(status)
        next_duration = existing["duration_ms"] if duration_ms is _UNSET else duration_ms
        payload_captured = self.debug_captured

        def merged(field_name: str, raw_new: Any) -> Any:
            current = existing.get(field_name)
            if raw_new is _UNSET:
                return current
            if isinstance(current, dict) and isinstance(raw_new, Mapping):
                return {**current, **dict(raw_new)}
            return raw_new

        if self.debug_captured:
            input_value = merged("input", input)
            action_value = merged("action", action)
            output_value = merged("output", output)
            if input is not _UNSET:
                prepared, flag = prepare_payload(
                    input_value, secrets=self.secrets, max_chars=self.max_payload_chars
                )
                input_json = _json_or_none(prepared)
                if flag:
                    truncation["input"] = flag
                else:
                    truncation.pop("input", None)
                existing["input"] = prepared
            else:
                input_json = _json_or_none(existing.get("input"))
            if action is not _UNSET:
                prepared, flag = prepare_payload(
                    action_value, secrets=self.secrets, max_chars=self.max_payload_chars
                )
                action_json = _json_or_none(prepared)
                if flag:
                    truncation["action"] = flag
                else:
                    truncation.pop("action", None)
                existing["action"] = prepared
            else:
                action_json = _json_or_none(existing.get("action"))
            if output is not _UNSET:
                prepared, flag = prepare_payload(
                    output_value, secrets=self.secrets, max_chars=self.max_payload_chars
                )
                output_json = _json_or_none(prepared)
                if flag:
                    truncation["output"] = flag
                else:
                    truncation.pop("output", None)
                existing["output"] = prepared
            else:
                output_json = _json_or_none(existing.get("output"))
            metadata_value = merged("metadata", metadata)
            metadata_prepared, metadata_flag = self._prepare_metadata(
                metadata_value, skeleton_only=False
            )
            if metadata_flag:
                truncation["metadata"] = metadata_flag
            else:
                truncation.pop("metadata", None)
            metadata_json = dump_json(metadata_prepared)
            existing["metadata"] = metadata_prepared
        else:
            input_json = None
            action_json = None
            output_json = None
            metadata_value: dict[str, Any] = dict(existing.get("metadata") or {})
            if metadata is not _UNSET and isinstance(metadata, Mapping):
                metadata_value.update(_skeleton_metadata(metadata, self.secrets))
            metadata_value["payload_captured"] = False
            metadata_value["payload_unavailable_reason"] = PAYLOAD_UNAVAILABLE_REASON
            metadata_json = dump_json(metadata_value)
            truncation = {}
            existing["metadata"] = metadata_value
        existing["status"] = next_status
        existing["duration_ms"] = next_duration
        existing["payload_captured"] = payload_captured
        existing["truncation"] = truncation
        existing["truncated"] = bool(truncation)
        existing["truncated_fields"] = sorted(truncation.keys())
        with closing(connect_db(self.db_path)) as con:
            con.execute(
                """
                UPDATE builder_run_events
                SET status = ?, duration_ms = ?, payload_captured = ?,
                    input_json = ?, action_json = ?, output_json = ?,
                    metadata_json = ?, truncation_json = ?
                WHERE id = ? AND run_id = ?
                """,
                (
                    next_status,
                    next_duration,
                    payload_captured,
                    input_json,
                    action_json,
                    output_json,
                    metadata_json,
                    dump_json(truncation),
                    event_id,
                    self.run_id,
                ),
            )
            con.commit()
        if next_status != "running":
            self._open_monos.pop(event_id, None)
        await self._notify(existing)
        return existing

    async def finish_event(
        self,
        event_id: str,
        *,
        status: str = "ok",
        duration_ms: int | None = None,
        output: Any = None,
        metadata: Any = None,
    ) -> dict[str, Any] | None:
        kwargs: dict[str, Any] = {"status": status, "duration_ms": duration_ms}
        if output is not None:
            kwargs["output"] = output
        if metadata is not None:
            kwargs["metadata"] = metadata
        return await self.update_event(event_id, **kwargs)

    async def record_user_message(
        self,
        *,
        message: str | None,
        action: str | None,
        use_web_search: bool | None = None,
        local_paths: list[str] | None = None,
    ) -> dict[str, Any]:
        action_clean = (action or "").strip().lower()
        action_label = "send" if action_clean in {"", "message"} else action_clean
        return await self.record_event(
            "user_message",
            action_label,
            parent_id=None,
            status="ok",
            input={
                "message": message,
                "provider_id": self.provider_id,
                "model_id": self.model_id,
            },
            action={
                "action": action_clean or action_label,
                "use_web_search": use_web_search,
                "local_paths": list(local_paths or []),
                "provider_id": self.provider_id,
                "model_id": self.model_id,
            },
            metadata={
                "action": action_clean or action_label,
                "mode": self.mode,
                "record_id": self.record_id,
                "subject_id": self.subject_id,
                "provider_id": self.provider_id,
                "model_id": self.model_id,
            },
        )

    async def begin_graph_node(
        self,
        stream_run_id: str,
        name: str,
        input_data: Any = None,
    ) -> dict[str, Any]:
        parent_id = self.current_parent_id()
        event = await self._insert_event(
            kind="graph_node",
            name=str(name),
            parent_id=parent_id,
            status="running",
            duration_ms=None,
            input_value=input_data,
            action_value=None,
            output_value=None,
            metadata={"node": str(name), "stream_run_id": str(stream_run_id)},
        )
        self._node_stack.append(event["id"])
        self._open_graph_nodes[str(stream_run_id)] = {
            "event_id": event["id"],
            "name": str(name),
            "started_mono": time.monotonic(),
            "parent_id": parent_id,
        }
        return event

    async def end_graph_node(
        self,
        stream_run_id: str,
        *,
        status: str = "ok",
        output_data: Any = None,
        error: str | None = None,
    ) -> dict[str, Any] | None:
        info = self._open_graph_nodes.pop(str(stream_run_id), None)
        if info is None:
            return None
        event_id = info["event_id"]
        if event_id in self._node_stack:
            self._node_stack.remove(event_id)
        duration_ms = max(0, int((time.monotonic() - info["started_mono"]) * 1000))
        metadata_patch: dict[str, Any] = {"node": info["name"]}
        if error is not None:
            metadata_patch["error_message"] = str(error)
        out = output_data
        if error is not None and out is None:
            out = {"error": str(error)}
        return await self.update_event(
            event_id,
            status=status,
            duration_ms=duration_ms,
            output=out,
            metadata=metadata_patch,
        )

    async def handle_tool_activity(
        self,
        *,
        phase: str,
        call_id: str,
        name: str,
        input_data: Any = None,
        output_data: Any = None,
        status: str | None = None,
    ) -> None:
        raw_name = str(name or "tool")
        canonical, operation = _TOOL_NAMES.get(raw_name, (raw_name, raw_name))
        phase_clean = str(phase or "").strip().lower()
        if phase_clean == "start":
            info = {
                "started_mono": time.monotonic(),
                "name": raw_name,
                "operation": operation,
                "event_id": None,
            }
            self._open_tools[str(call_id)] = info
            event = await self.start_event(
                "tool",
                canonical,
                input=input_data,
                action={"operation": operation, "tool": raw_name},
                metadata={"operation": operation, "tool_name": raw_name},
            )
            info["event_id"] = event["id"]
            return
        if phase_clean != "end":
            return
        info = self._open_tools.pop(str(call_id), None)
        final_status = str(status or "ok")
        error_code = None
        if isinstance(output_data, Mapping) and output_data.get("code"):
            error_code = str(output_data.get("code"))
        metadata: dict[str, Any] = {
            "operation": operation,
            "tool_name": raw_name,
        }
        if error_code:
            metadata["error_code"] = error_code
        if info is None:
            await self.record_event(
                "tool",
                canonical,
                status=final_status,
                input=None,
                action={"operation": operation, "tool": raw_name},
                output=output_data,
                metadata=metadata,
            )
            return
        duration_ms = max(0, int((time.monotonic() - info["started_mono"]) * 1000))
        await self.update_event(
            info["event_id"],
            status=final_status,
            duration_ms=duration_ms,
            output=output_data,
            metadata=metadata,
        )

    async def mark_error(
        self,
        *,
        code: str,
        message: str,
        detail: str | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        error_code = str(code or "STREAM_ERROR")
        error_message = str(message or error_code)
        error_detail = str(detail) if detail is not None else error_message
        self._failure = {
            "code": error_code,
            "message": error_message,
            "detail": error_detail,
        }
        merged_metadata = {
            "error_code": error_code,
            "error_message": error_message,
            **(dict(metadata or {})),
        }
        return await self.record_event(
            "error",
            error_code,
            status="error",
            action={"code": error_code, "message": error_message, "detail": error_detail},
            output={"code": error_code, "message": error_message, "detail": error_detail},
            metadata=merged_metadata,
        )

    async def _close_running_events(self, status: str) -> None:
        with closing(connect_db(self.db_path)) as con:
            rows = con.execute(
                """
                SELECT id FROM builder_run_events
                WHERE run_id = ? AND status = 'running'
                ORDER BY seq DESC
                """,
                (self.run_id,),
            ).fetchall()
        now_mono = time.monotonic()
        for row in rows:
            event_id = str(row["id"])
            started = self._open_monos.get(event_id, self._started_mono)
            duration_ms = max(0, int((now_mono - started) * 1000))
            await self.update_event(event_id, status=status, duration_ms=duration_ms)
        self._node_stack.clear()
        self._open_graph_nodes.clear()
        self._open_tools.clear()
        self._open_monos.clear()

    async def finish_run(
        self,
        *,
        aborted: bool = False,
        interrupted: bool = False,
        error_code: str | None = None,
        error_message: str | None = None,
        extra_metadata: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        if self._finished:
            summary = get_builder_run(self.db_path, self.run_id)
            return summary or {}
        failure_code = error_code or (self._failure or {}).get("code")
        failure_message = error_message or (self._failure or {}).get("message")
        if self._failure or failure_code or error_code:
            status = "failed"
            close_status = "error"
            event_status = "error"
        elif aborted:
            status = "aborted"
            close_status = "aborted"
            event_status = "aborted"
        else:
            status = "completed"
            close_status = "ok"
            event_status = "ok"
        await self._close_running_events(close_status)
        finished_at = utc_now_iso()
        duration_ms = max(0, int((time.monotonic() - self._started_mono) * 1000))
        metadata = {
            "aborted": bool(aborted),
            "interrupted": bool(interrupted),
            "status": status,
            **(dict(extra_metadata or {})),
        }
        if failure_code:
            metadata["error_code"] = failure_code
        if failure_message:
            metadata["error_message"] = failure_message
        run_end_event = await self.record_event(
            "run_end",
            "Run ended",
            parent_id=None,
            status=event_status,
            duration_ms=duration_ms,
            input={
                "run_id": self.run_id,
                "record_id": self.record_id,
                "mode": self.mode,
                "subject_id": self.subject_id,
            },
            action={
                "status": status,
                "aborted": bool(aborted),
                "interrupted": bool(interrupted),
            },
            output={
                "status": status,
                "duration_ms": duration_ms,
                "event_count": self._seq,
                "error_code": failure_code,
                "error_message": failure_message,
            },
            metadata=metadata,
        )
        run_metadata = _redact_value(json_safe(metadata), self.secrets)
        with closing(connect_db(self.db_path)) as con:
            existing_meta = con.execute(
                "SELECT metadata_json FROM builder_runs WHERE id = ?",
                (self.run_id,),
            ).fetchone()
            prior = load_json(existing_meta["metadata_json"], {}) if existing_meta else {}
            if not isinstance(prior, dict):
                prior = {}
            prior.update(run_metadata if isinstance(run_metadata, dict) else {})
            con.execute(
                """
                UPDATE builder_runs
                SET status = ?, finished_at = ?, duration_ms = ?, aborted = ?,
                    interrupted = ?, error_code = ?, error_message = ?,
                    event_count = ?, metadata_json = ?
                WHERE id = ?
                """,
                (
                    status,
                    finished_at,
                    duration_ms,
                    1 if aborted else 0,
                    1 if interrupted else 0,
                    failure_code,
                    _redact_value(failure_message, self.secrets) if failure_message else None,
                    self._seq,
                    dump_json(prior),
                    self.run_id,
                ),
            )
            con.commit()
        self._finished = True
        _ = run_end_event
        summary = get_builder_run(self.db_path, self.run_id)
        return summary or {}


__all__ = [
    "BuilderRunTrace",
    "DEFAULT_MAX_PAYLOAD_CHARS",
    "PAYLOAD_UNAVAILABLE_REASON",
    "collect_trace_secrets",
    "get_builder_run",
    "list_builder_run_events",
    "list_builder_runs",
    "prepare_payload",
    "resolve_max_payload_chars",
]
