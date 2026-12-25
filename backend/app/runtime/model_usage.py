"""Provider-reported model call usage normalization, persistence, and session usage API."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from contextlib import closing, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from langchain_core.callbacks import AsyncCallbackHandler
from langchain_core.runnables import Runnable
from langchain_core.runnables.config import ensure_config

from app.db import connect_db, utc_now_iso
from app.features.live_study.diagnostics import capture_opening_learn_prompt
from app.runtime.role_suffix import USAGE_ROLE_SUFFIXES, strip_role_suffix


@dataclass(frozen=True)
class NormalizedUsage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_input_tokens: int | None = None
    total_tokens: int | None = None

    def has_any(self) -> bool:
        return any(
            value is not None
            for value in (
                self.input_tokens,
                self.output_tokens,
                self.cached_input_tokens,
                self.total_tokens,
            )
        )


@dataclass
class UsageTrackingContext:
    session_id: str
    turn_id: str
    calls: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class BuilderUsageContext:
    run_id: str
    record_id: str
    mode: str
    attempt: int | None = None


_USAGE_CONTEXT: ContextVar[UsageTrackingContext | None] = ContextVar(
    "workbench_model_usage_context",
    default=None,
)
_BUILDER_USAGE_CONTEXT: ContextVar[BuilderUsageContext | None] = ContextVar(
    "workbench_builder_model_usage_context",
    default=None,
)


@contextmanager
def builder_usage_context(
    run_id: str,
    record_id: str,
    mode: str,
    attempt: int | None = None,
):
    """Attribute model calls made inside a Builder attempt to its run/record."""
    context = BuilderUsageContext(
        run_id=run_id,
        record_id=record_id,
        mode=mode,
        attempt=attempt,
    )
    token = _BUILDER_USAGE_CONTEXT.set(context)
    try:
        yield context
    finally:
        _BUILDER_USAGE_CONTEXT.reset(token)


@contextmanager
def track_usage_turn(session_id: str, turn_id: str):
    """Collect foreground tutor call records for one streamed assistant turn."""
    context = UsageTrackingContext(session_id=session_id, turn_id=turn_id)
    token = _USAGE_CONTEXT.set(context)
    try:
        yield context
    finally:
        _USAGE_CONTEXT.reset(token)


def begin_usage_tracking(session_id: str | None, turn_id: str):
    """Set the current turn usage collector; call end_usage_tracking(token) in finally."""
    context = UsageTrackingContext(session_id=session_id or "", turn_id=turn_id)
    token = _USAGE_CONTEXT.set(context)
    return context, token


def end_usage_tracking(token: Any) -> None:
    _USAGE_CONTEXT.reset(token)


def _to_mapping(value: Any) -> Mapping[str, Any] | None:
    if isinstance(value, Mapping):
        return value
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        try:
            dumped = model_dump()
        except Exception:
            return None
        return dumped if isinstance(dumped, Mapping) else None
    return None


def _as_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _extract_cache_read(details: Any) -> int | None:
    mapping = _to_mapping(details)
    if mapping is None:
        return None
    for key in (
        "cache_read",
        "cached_tokens",
        "cache_read_input_tokens",
        "cached_input_tokens",
    ):
        if key in mapping:
            value = _as_int(mapping.get(key))
            if value is not None:
                return value
    for key, raw_value in mapping.items():
        lowered = str(key).lower()
        if lowered.endswith("cache_read") or "cache_read" in lowered or "cached_tokens" in lowered:
            value = _as_int(raw_value)
            if value is not None:
                return value
    return None


def _from_usage_metadata(metadata: Any) -> NormalizedUsage:
    mapping = _to_mapping(metadata)
    if mapping is None:
        return NormalizedUsage()
    details = mapping.get("input_token_details")
    if details is None:
        details = mapping.get("input_tokens_details") or mapping.get("prompt_tokens_details")
    return NormalizedUsage(
        input_tokens=_as_int(mapping.get("input_tokens")),
        output_tokens=_as_int(mapping.get("output_tokens")),
        cached_input_tokens=_extract_cache_read(details) if details is not None else None,
        total_tokens=_as_int(mapping.get("total_tokens")),
    )


def _looks_like_usage(mapping: Mapping[str, Any] | None) -> bool:
    if mapping is None:
        return False
    keys = {
        "usage_metadata",
        "token_usage",
        "usage",
        "prompt_tokens",
        "completion_tokens",
        "input_tokens",
        "output_tokens",
        "prompt_token_count",
        "candidates_token_count",
        "cached_content_token_count",
        "cache_read_input_tokens",
        "cache_creation_input_tokens",
    }
    return any(key in mapping for key in keys)


def _from_raw_usage(raw: Any) -> NormalizedUsage:
    mapping = _to_mapping(raw)
    if mapping is None:
        return NormalizedUsage()

    # Google generateContent / stream usage metadata convention.
    if any(
        key in mapping
        for key in (
            "prompt_token_count",
            "candidates_token_count",
            "cached_content_token_count",
            "total_token_count",
            "tool_use_prompt_token_count",
        )
    ):
        prompt = _as_int(mapping.get("prompt_token_count"))
        tool_prompt = _as_int(mapping.get("tool_use_prompt_token_count"))
        input_tokens: int | None = None
        if prompt is not None or tool_prompt is not None:
            input_tokens = (prompt or 0) + (tool_prompt or 0)
        candidates = _as_int(mapping.get("candidates_token_count"))
        thoughts = _as_int(mapping.get("thoughts_token_count"))
        output_tokens: int | None = None
        if candidates is not None or thoughts is not None:
            output_tokens = (candidates or 0) + (thoughts or 0)
        cached = _as_int(mapping.get("cached_content_token_count"))
        if cached is not None and prompt is not None and cached > prompt:
            cached = None
        return NormalizedUsage(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_input_tokens=cached,
            total_tokens=_as_int(mapping.get("total_token_count")),
        )

    # Anthropic raw usage excludes cached tokens from input_tokens; normalize to total input.
    if "cache_read_input_tokens" in mapping or "cache_creation_input_tokens" in mapping:
        base_input = _as_int(mapping.get("input_tokens"))
        cache_read = _as_int(mapping.get("cache_read_input_tokens"))
        cache_creation = _as_int(mapping.get("cache_creation_input_tokens"))
        input_tokens = None
        if base_input is not None or cache_read is not None or cache_creation is not None:
            input_tokens = (base_input or 0) + (cache_read or 0) + (cache_creation or 0)
        output_tokens = _as_int(mapping.get("output_tokens"))
        total_tokens = _as_int(mapping.get("total_tokens"))
        if total_tokens is None and input_tokens is not None and output_tokens is not None:
            total_tokens = input_tokens + output_tokens
        return NormalizedUsage(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_input_tokens=cache_read,
            total_tokens=total_tokens,
        )

    # OpenAI chat / responses compatible convention.
    input_tokens = _as_int(mapping.get("prompt_tokens"))
    if input_tokens is None:
        input_tokens = _as_int(mapping.get("input_tokens"))
    output_tokens = _as_int(mapping.get("completion_tokens"))
    if output_tokens is None:
        output_tokens = _as_int(mapping.get("output_tokens"))
    total_tokens = _as_int(mapping.get("total_tokens"))
    details = (
        mapping.get("prompt_tokens_details")
        or mapping.get("input_tokens_details")
        or mapping.get("prompt_token_details")
    )
    cached = _extract_cache_read(details) if details is not None else None
    if cached is None:
        cached = _extract_cache_read(mapping)
    return NormalizedUsage(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cached_input_tokens=cached,
        total_tokens=total_tokens,
    )


def _merge_missing(primary: NormalizedUsage, fallback: NormalizedUsage) -> NormalizedUsage:
    return NormalizedUsage(
        input_tokens=primary.input_tokens if primary.input_tokens is not None else fallback.input_tokens,
        output_tokens=primary.output_tokens if primary.output_tokens is not None else fallback.output_tokens,
        cached_input_tokens=(
            primary.cached_input_tokens
            if primary.cached_input_tokens is not None
            else fallback.cached_input_tokens
        ),
        total_tokens=primary.total_tokens if primary.total_tokens is not None else fallback.total_tokens,
    )


def _extract_from_container(container: Any) -> NormalizedUsage:
    mapping = _to_mapping(container)
    if mapping is None:
        return NormalizedUsage()
    normalized = NormalizedUsage()
    for key in ("token_usage", "usage_metadata", "usage"):
        candidate = mapping.get(key)
        if isinstance(candidate, Mapping) or callable(getattr(candidate, "model_dump", None)):
            normalized = _merge_missing(normalized, _from_raw_usage(candidate))
    if _looks_like_usage(mapping) and not any(
        key in mapping for key in ("token_usage", "usage_metadata", "usage")
    ):
        normalized = _merge_missing(normalized, _from_raw_usage(mapping))
    return normalized


def extract_usage_from_message(message: Any) -> NormalizedUsage:
    """Normalize provider usage from a LangChain message/chunk or response payload."""
    if message is None:
        return NormalizedUsage()
    mapping = _to_mapping(message)
    if mapping is not None and "messages" not in mapping and "usage_metadata" not in mapping and (
        _looks_like_usage(mapping) or "message" in mapping
    ):
        if "message" in mapping and not _looks_like_usage(mapping):
            return extract_usage_from_message(mapping.get("message"))
        if _looks_like_usage(mapping) and not hasattr(message, "content"):
            return _from_raw_usage(mapping)

    primary = NormalizedUsage()
    metadata = getattr(message, "usage_metadata", None)
    if metadata is None and mapping is not None:
        metadata = mapping.get("usage_metadata")
    if metadata is not None:
        primary = _from_usage_metadata(metadata)

    fallback = NormalizedUsage()
    for container_name in ("response_metadata", "additional_kwargs"):
        container = getattr(message, container_name, None)
        if container is None and mapping is not None:
            container = mapping.get(container_name)
        fallback = _merge_missing(fallback, _extract_from_container(container))
    return _merge_missing(primary, fallback)


def extract_usage_from_llm_result(result: Any) -> NormalizedUsage:
    normalized = NormalizedUsage()
    generations = getattr(result, "generations", None) or []
    if generations and generations[0]:
        generation = generations[0][0]
        message = getattr(generation, "message", None)
        if message is not None:
            normalized = _merge_missing(normalized, extract_usage_from_message(message))
    llm_output = getattr(result, "llm_output", None)
    normalized = _merge_missing(normalized, _extract_from_container(llm_output))
    return normalized


def _max_reported(values: Sequence[int | None]) -> int | None:
    reported = [value for value in values if value is not None]
    return max(reported) if reported else None


def normalize_streamed_usage(
    chunk_usages: Sequence[NormalizedUsage],
    end_usage: NormalizedUsage,
) -> NormalizedUsage:
    """Combine streamed usage metadata without double-counting repeated snapshots."""
    valid = [usage for usage in chunk_usages if usage.has_any()]
    if not valid:
        return end_usage

    positive_inputs = [
        usage.input_tokens
        for usage in valid
        if usage.input_tokens is not None and usage.input_tokens > 0
    ]
    # Repeated full prompt counts across chunks are cumulative snapshots.
    cumulative = len(positive_inputs) >= 2
    outputs = [usage.output_tokens for usage in valid if usage.output_tokens is not None]
    duplicate_partials = (
        not cumulative
        and not positive_inputs
        and len(outputs) >= 2
        and len(set(outputs)) == 1
    )
    if duplicate_partials:
        # Duplicate partial snapshots with no prompt count: count once.
        output_tokens: int | None = outputs[0]
    elif cumulative:
        output_tokens = _max_reported(outputs)
    else:
        output_tokens = sum(outputs) if outputs else None

    totals = [usage.total_tokens for usage in valid if usage.total_tokens is not None]
    if cumulative or duplicate_partials or len(totals) < len(valid):
        total_tokens = _max_reported(totals)
    else:
        total_tokens = sum(totals) if totals else None

    combined = NormalizedUsage(
        input_tokens=_max_reported([usage.input_tokens for usage in valid]),
        output_tokens=output_tokens,
        cached_input_tokens=_max_reported([usage.cached_input_tokens for usage in valid]),
        total_tokens=total_tokens,
    )
    return _merge_missing(combined, end_usage)


def _classify_session(session_id: str | None) -> tuple[str | None, str, str]:
    raw = (session_id or "").strip()
    if not raw:
        return None, "tutor", "foreground"
    base = strip_role_suffix(raw)
    if base != raw:
        for suffix, role, kind in USAGE_ROLE_SUFFIXES:
            if raw.endswith(suffix):
                return base, role, kind
    if raw.startswith("onboarding-"):
        return raw, "onboarding", "foreground"
    if raw == "coach-board" or raw.startswith("coach-"):
        return raw, "coach", "foreground"
    return raw, "tutor", "foreground"


def cache_read_percent(
    input_tokens: int | None,
    cached_input_tokens: int | None,
) -> float | None:
    if input_tokens is None or cached_input_tokens is None:
        return None
    if input_tokens <= 0:
        return None
    return round((cached_input_tokens / input_tokens) * 100, 1)


def _call_from_row(row: Mapping[str, Any]) -> dict[str, Any]:
    input_tokens = _as_int(row.get("input_tokens"))
    output_tokens = _as_int(row.get("output_tokens"))
    cached_input_tokens = _as_int(row.get("cached_input_tokens"))
    total_tokens = _as_int(row.get("total_tokens"))
    return {
        "id": row.get("id"),
        "session_id": row.get("session_id"),
        "turn_id": row.get("turn_id"),
        "provider_id": row.get("provider_id"),
        "model_id": row.get("model_id"),
        "role": str(row.get("role") or "tutor"),
        "kind": str(row.get("kind") or "foreground"),
        "builder_run_id": row.get("builder_run_id"),
        "builder_record_id": row.get("builder_record_id"),
        "builder_mode": row.get("builder_mode"),
        "builder_attempt": row.get("builder_attempt"),
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cached_input_tokens": cached_input_tokens,
        "total_tokens": total_tokens,
        "cache_read_percent": cache_read_percent(input_tokens, cached_input_tokens),
        "input_complete": input_tokens is not None,
        "output_complete": output_tokens is not None,
        "cached_input_complete": cached_input_tokens is not None,
        "created_at": row.get("created_at"),
    }


def persist_usage_call(
    db_path: Path,
    *,
    session_id: str | None,
    turn_id: str | None,
    provider_id: str | None,
    model_id: str | None,
    usage: NormalizedUsage,
    created_at: str | None = None,
    builder_run_id: str | None = None,
    builder_record_id: str | None = None,
    builder_mode: str | None = None,
    builder_attempt: int | None = None,
) -> dict[str, Any]:
    """Persist one normalized model call linked to its session or Builder run."""
    resolved_session_id, role, kind = _classify_session(session_id)
    now_iso = created_at or utc_now_iso()
    if builder_run_id:
        # Builder usage belongs to the draft/edit record and run, never to an
        # orphaned/null study-session lookup.
        resolved_session_id = None
        turn_id = None
        role = "builder"
        kind = "foreground"
    with closing(connect_db(db_path)) as con:
        linked_session_id: str | None = None
        if resolved_session_id and not builder_run_id:
            row = con.execute(
                "SELECT id FROM sessions WHERE id = ?",
                (resolved_session_id,),
            ).fetchone()
            if row is not None:
                linked_session_id = str(row["id"])
        cursor = con.execute(
            """
            INSERT INTO model_usage (
                session_id, turn_id, provider_id, model_id, role, kind,
                input_tokens, output_tokens, cached_input_tokens, total_tokens,
                created_at, builder_run_id, builder_record_id, builder_mode, builder_attempt
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                linked_session_id,
                turn_id,
                provider_id,
                model_id,
                role,
                kind,
                usage.input_tokens,
                usage.output_tokens,
                usage.cached_input_tokens,
                usage.total_tokens,
                now_iso,
                builder_run_id,
                builder_record_id,
                builder_mode,
                builder_attempt,
            ),
        )
        con.commit()
        inserted_id = cursor.lastrowid
        row = con.execute(
            "SELECT * FROM model_usage WHERE id = ?",
            (inserted_id,),
        ).fetchone()
        return _call_from_row(dict(row))


def _aggregate_usage(records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    def field_stats(key: str) -> tuple[int | None, bool]:
        values = [_as_int(record.get(key)) for record in records]
        reported = [value for value in values if value is not None]
        complete = bool(records) and len(reported) == len(records)
        return (sum(reported) if reported else None, complete)

    input_tokens, input_complete = field_stats("input_tokens")
    output_tokens, output_complete = field_stats("output_tokens")
    cached_input_tokens, cached_input_complete = field_stats("cached_input_tokens")
    total_tokens, total_complete = field_stats("total_tokens")
    effective_input = input_tokens if input_complete else None
    effective_cached = cached_input_tokens if cached_input_complete else None
    return {
        "call_count": len(records),
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cached_input_tokens": cached_input_tokens,
        "total_tokens": total_tokens,
        "input_complete": input_complete,
        "output_complete": output_complete,
        "cached_input_complete": cached_input_complete,
        "total_complete": total_complete,
        "cache_read_percent": cache_read_percent(effective_input, effective_cached),
    }


def aggregate_turn_usage(calls: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    foreground = [
        call
        for call in calls
        if call.get("role") == "tutor" and call.get("kind", "foreground") == "foreground"
    ]
    if not foreground:
        return None
    aggregate = _aggregate_usage(foreground)
    aggregate["calls"] = [dict(call) for call in foreground]
    return aggregate


def build_session_usage_report(
    db_path: Path,
    session_id: str,
) -> dict[str, Any] | None:
    with closing(connect_db(db_path)) as con:
        session = con.execute(
            "SELECT id FROM sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
        if session is None:
            return None
        rows = con.execute(
            """
            SELECT * FROM model_usage
            WHERE session_id = ?
            ORDER BY id ASC
            """,
            (session_id,),
        ).fetchall()
    calls = [_call_from_row(dict(row)) for row in rows]

    groups_by_key: dict[tuple[str, str, str, str], list[dict[str, Any]]] = {}
    for call in calls:
        key = (
            str(call["provider_id"] or ""),
            str(call["model_id"] or ""),
            str(call["role"]),
            str(call["kind"]),
        )
        groups_by_key.setdefault(key, []).append(call)
    groups: list[dict[str, Any]] = []
    for (provider_id, model_id, role, kind), records in groups_by_key.items():
        aggregate = _aggregate_usage(records)
        groups.append(
            {
                "provider_id": provider_id or None,
                "model_id": model_id or None,
                "role": role,
                "kind": kind,
                **aggregate,
            }
        )

    foreground = [call for call in calls if call["kind"] == "foreground"]
    background = [call for call in calls if call["kind"] == "background"]
    return {
        "session_id": session_id,
        "calls": calls,
        "groups": groups,
        "totals": _aggregate_usage(calls),
        "by_kind": {
            "foreground": _aggregate_usage(foreground),
            "background": _aggregate_usage(background),
        },
    }


def _database_has_builder_usage_columns(con: Any) -> bool:
    columns = {
        str(row[1])
        for row in con.execute("PRAGMA table_info(model_usage)").fetchall()
    }
    return {
        "builder_run_id",
        "builder_record_id",
        "builder_mode",
        "builder_attempt",
    }.issubset(columns)


def _group_usage_calls(calls: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    groups_by_key: dict[tuple[str, str, str, str], list[dict[str, Any]]] = {}
    for call in calls:
        key = (
            str(call["provider_id"] or ""),
            str(call["model_id"] or ""),
            str(call["role"]),
            str(call["kind"]),
        )
        groups_by_key.setdefault(key, []).append(dict(call))
    groups: list[dict[str, Any]] = []
    for (provider_id, model_id, role, kind), records in groups_by_key.items():
        groups.append(
            {
                "provider_id": provider_id or None,
                "model_id": model_id or None,
                "role": role,
                "kind": kind,
                **_aggregate_usage(records),
            }
        )
    return groups


def build_builder_usage_report(
    db_path: Path,
    *,
    record_id: str | None = None,
    run_id: str | None = None,
) -> dict[str, Any]:
    """Aggregate Builder-attributed model usage by run/attempt and draft/edit record."""
    clauses = ["(builder_run_id IS NOT NULL OR role = 'builder')"]
    params: list[Any] = []
    if record_id is not None:
        clauses.append("builder_record_id = ?")
        params.append(record_id)
    if run_id is not None:
        clauses.append("builder_run_id = ?")
        params.append(run_id)
    with closing(connect_db(db_path)) as con:
        if not _database_has_builder_usage_columns(con):
            rows: list[Any] = []
        else:
            rows = con.execute(
                f"""
                SELECT * FROM model_usage
                WHERE {' AND '.join(clauses)}
                ORDER BY id ASC
                """,
                params,
            ).fetchall()
    calls = [_call_from_row(dict(row)) for row in rows]
    groups = _group_usage_calls(calls)

    by_run: dict[str, dict[str, Any]] = {}
    by_record: dict[str, dict[str, Any]] = {}
    by_attempt: dict[str, dict[str, Any]] = {}
    for call in calls:
        call_run = str(call.get("builder_run_id") or "")
        call_record = str(call.get("builder_record_id") or "")
        attempt_key = (
            f"{call_run}:{call.get('builder_attempt')}"
            if call.get("builder_attempt") is not None
            else call_run
        )
        by_run.setdefault(call_run, []).append(call)
        by_record.setdefault(call_record, []).append(call)
        by_attempt.setdefault(attempt_key, []).append(call)

    def summarize(mapping: dict[str, list[dict[str, Any]]]) -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = {}
        for key, records in mapping.items():
            first = records[0]
            aggregate = _aggregate_usage(records)
            aggregate.update(
                {
                    "calls": [dict(record) for record in records],
                    "run_ids": sorted({str(r.get("builder_run_id")) for r in records if r.get("builder_run_id")}),
                    "record_ids": sorted({str(r.get("builder_record_id")) for r in records if r.get("builder_record_id")}),
                    "attempts": sorted(
                        {
                            int(r["builder_attempt"])
                            for r in records
                            if r.get("builder_attempt") is not None
                        }
                    ),
                    "provider_id": first.get("provider_id"),
                    "model_id": first.get("model_id"),
                    "mode": first.get("builder_mode"),
                }
            )
            result[key] = aggregate
        return result

    return {
        "calls": calls,
        "groups": groups,
        "totals": _aggregate_usage(calls),
        "by_run": summarize(by_run),
        "by_record": summarize(by_record),
        "by_attempt": summarize(by_attempt),
    }


class UsageCallbackHandler(AsyncCallbackHandler):
    """Capture normalized usage per model invocation and persist it durably."""

    def __init__(
        self,
        *,
        db_path: Path,
        provider_id: str | None,
        model_id: str | None,
        session_id: str | None,
        secrets: Sequence[str | None] = (),
    ) -> None:
        self._db_path = db_path
        self._provider_id = provider_id
        self._model_id = model_id
        self._session_id = session_id
        self._secrets = tuple(secret for secret in secrets if secret)
        self._chunk_usages: list[NormalizedUsage] = []

    async def on_chat_model_start(
        self,
        serialized: dict[str, Any],
        messages: Any,
        **kwargs: Any,
    ) -> None:
        del serialized, kwargs
        try:
            await self._maybe_capture_prompt(messages)
        except Exception:
            # Prompt capture is diagnostic and must never fail a model call.
            return

    async def _maybe_capture_prompt(self, messages: Any) -> None:
        if _BUILDER_USAGE_CONTEXT.get() is not None:
            return
        resolved_session_id, role, kind = _classify_session(self._session_id)
        if (
            role != "tutor"
            or kind != "foreground"
            or not resolved_session_id
            or resolved_session_id != (self._session_id or "").strip()
        ):
            return
        if not messages:
            return
        batches = messages if isinstance(messages, (list, tuple)) else [messages]
        flattened: list[Any] = []
        for batch in batches:
            if isinstance(batch, (list, tuple)):
                flattened.extend(batch)
            else:
                flattened.append(batch)
        if not flattened:
            return
        for message in flattened:
            raw_type = (
                getattr(message, "type", None)
                or getattr(message, "role", None)
                or (message.get("role") if isinstance(message, Mapping) else None)
            )
            if str(raw_type or "").lower() != "system":
                # Only the first opening request has no conversation history.
                return
        await asyncio.to_thread(
            capture_opening_learn_prompt,
            self._db_path,
            session_id=resolved_session_id,
            messages=flattened,
            provider_id=self._provider_id,
            model_id=self._model_id,
            secrets=self._secrets,
        )

    async def on_llm_new_token(self, token: str, **kwargs: Any) -> None:
        chunk = kwargs.get("chunk")
        if chunk is not None:
            message = getattr(chunk, "message", chunk)
            usage = extract_usage_from_message(message)
            if usage.has_any():
                self._chunk_usages.append(usage)

    async def on_llm_end(self, response: Any, **kwargs: Any) -> None:
        end_usage = extract_usage_from_llm_result(response)
        usage = normalize_streamed_usage(self._chunk_usages, end_usage)
        self._chunk_usages = []
        await self._record_usage(usage)

    async def _record_usage(self, usage: NormalizedUsage) -> None:
        context = _USAGE_CONTEXT.get()
        builder_context = _BUILDER_USAGE_CONTEXT.get()
        if builder_context is not None:
            try:
                await asyncio.to_thread(
                    persist_usage_call,
                    self._db_path,
                    session_id=None,
                    turn_id=None,
                    provider_id=self._provider_id,
                    model_id=self._model_id,
                    usage=usage,
                    builder_run_id=builder_context.run_id,
                    builder_record_id=builder_context.record_id,
                    builder_mode=builder_context.mode,
                    builder_attempt=builder_context.attempt,
                )
            except Exception:
                # Usage tracking is diagnostic and must never fail a model call.
                return
            return
        resolved_session_id, role, kind = _classify_session(self._session_id)
        turn_id: str | None = None
        if (
            context is not None
            and role == "tutor"
            and kind == "foreground"
            and (context.session_id or "") == (resolved_session_id or "")
        ):
            turn_id = context.turn_id
        try:
            record = await asyncio.to_thread(
                persist_usage_call,
                self._db_path,
                session_id=self._session_id,
                turn_id=turn_id,
                provider_id=self._provider_id,
                model_id=self._model_id,
                usage=usage,
            )
        except Exception:
            # Usage tracking is diagnostic and must never fail a model call.
            return
        if (
            context is not None
            and role == "tutor"
            and kind == "foreground"
            and (context.session_id or "") == (resolved_session_id or "")
        ):
            context.calls.append(record)


def _usage_invocation_config(config: Any, handler: UsageCallbackHandler) -> dict[str, Any]:
    resolved = ensure_config(config)
    callbacks = resolved.get("callbacks")
    if callbacks is None:
        resolved["callbacks"] = [handler]
    elif isinstance(callbacks, list):
        if handler not in callbacks:
            resolved["callbacks"] = [*callbacks, handler]
    else:
        manager = callbacks.copy()
        manager.add_handler(handler, inherit=True)
        resolved["callbacks"] = manager
    return resolved


class _TrackedModelProxy:
    """Usage wrapper delegating to the original model instance without cloning its state."""

    def __init__(self, inner: Any, handler: UsageCallbackHandler) -> None:
        self._inner = inner
        self._handler = handler

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def bind_tools(self, tools: Any, **kwargs: Any) -> Any:
        bind = getattr(self._inner, "bind_tools", None)
        if not callable(bind):
            return self
        bound = bind(tools, **kwargs)
        if bound is self._inner:
            return self
        return _TrackedModelProxy(bound, self._handler)

    async def ainvoke(self, input: Any, config: Any = None, **kwargs: Any) -> Any:
        inner = self._inner
        if isinstance(inner, Runnable):
            return await inner.ainvoke(
                input,
                config=_usage_invocation_config(config, self._handler),
                **kwargs,
            )
        if isinstance(input, (list, tuple)):
            try:
                await self._handler._maybe_capture_prompt(input)
            except Exception:
                pass
        response = await inner.ainvoke(input, **kwargs)
        await self._handler._record_usage(extract_usage_from_message(response))
        return response


def wrap_model_with_usage(
    model: Any,
    *,
    db_path: Path,
    provider_id: str | None,
    model_id: str | None,
    session_id: str | None,
    secrets: Sequence[str | None] = (),
) -> Any:
    """Attach scoped usage capture to a resolved chat model without altering model state."""
    if model is None:
        return model
    if not callable(getattr(model, "ainvoke", None)):
        return model
    handler = UsageCallbackHandler(
        db_path=db_path,
        provider_id=provider_id,
        model_id=model_id,
        session_id=session_id,
        secrets=secrets,
    )
    return _TrackedModelProxy(model, handler)
