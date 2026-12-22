"""SSE streaming endpoints for the AI Curriculum Builder onboarding graph.

Onboarding threads live strictly in AsyncSqliteSaver (never inserting into
`sessions` or `session_turns`) because `sessions.subject_id` is NOT NULL
and references `subjects(id)`.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterable
from pathlib import Path
from typing import Any
import uuid

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from langgraph.types import Command

from app.domain.providers import (
    ProviderRecord,
    get_provider_record,
    list_provider_records,
    provider_secrets,
    validate_usable_provider,
)
from app.errors import ApiProblem
from app.routers.common import get_db_path
from app.runtime.onboarding_graph import build_onboarding_graph
from app.runtime.streaming import (
    ThinkTagSanitizer,
    _redact_value,
    _serialize_tool_output,
    _to_json_safe,
    extract_chunk_deltas,
    extract_pending_interrupt,
    format_sse,
    map_stream_error,
)
from app.schemas import (
    OnboardingResumeRequest,
    OnboardingStateResponse,
    OnboardingStreamRequest,
)

router = APIRouter(prefix="/api/onboarding", tags=["onboarding"])

SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "X-Accel-Buffering": "no",
}


def _resolve_onboarding_provider_and_model(
    db_path: Path,
    *,
    requested_provider_id: str | None,
    requested_model_id: str | None,
    fallback_provider_id: str | None = None,
    fallback_model_id: str | None = None,
) -> tuple[ProviderRecord, str]:
    provider_id = (requested_provider_id or "").strip() or (fallback_provider_id or "").strip()
    if provider_id:
        provider = validate_usable_provider(
            get_provider_record(db_path, provider_id),
            provider_id=provider_id,
        )
    else:
        enabled = [rec for rec in list_provider_records(db_path) if rec.is_enabled]
        if not enabled:
            raise ApiProblem(
                400,
                "PROVIDER_NOT_FOUND",
                "No enabled provider is configured. Add a provider in Settings.",
                field="provider_id",
            )
        provider = validate_usable_provider(enabled[0], provider_id=enabled[0].id)

    if requested_model_id is not None and requested_model_id.strip():
        model_id = requested_model_id.strip()
    elif (
        requested_provider_id is None
        or requested_provider_id.strip() == (fallback_provider_id or "").strip()
    ) and (fallback_model_id or "").strip():
        model_id = (fallback_model_id or "").strip()
    else:
        model_id = (provider.default_model or "").strip()

    if not model_id:
        raise ApiProblem(
            400,
            "MODEL_NOT_SPECIFIED",
            f"No model specified for provider '{provider.id}'. Select a model in Settings.",
            provider_id=provider.id,
            field="model_id",
        )

    return provider, model_id


def _make_model_resolver(request: Request, db_path: Path):
    def resolve(provider_id: str, model_id: str, thread_id: str) -> Any:
        provider = validate_usable_provider(
            get_provider_record(db_path, provider_id),
            provider_id=provider_id,
        )
        factory = getattr(request.app.state, "model_factory", None)
        if factory is not None:
            return factory(provider, model_id, session_id=thread_id)
        from app.runtime.model_factory import build_chat_model

        return build_chat_model(provider, model_id, session_id=thread_id)

    return resolve


def _build_graph(request: Request, db_path: Path) -> Any:
    checkpointer = getattr(request.app.state, "checkpointer", None)
    if checkpointer is None:
        raise ApiProblem(500, "STREAM_ERROR", "Checkpointer is not initialized.")
    builder = getattr(request.app.state, "onboarding_graph_builder", None) or build_onboarding_graph
    http_transport = getattr(request.app.state, "http_transport", None)
    return builder(
        checkpointer,
        db_path=db_path,
        model_resolver=_make_model_resolver(request, db_path),
        http_transport=http_transport,
    )


async def _stream_onboarding_events(
    graph: Any,
    graph_input: Any,
    config: dict[str, Any],
    *,
    thread_id: str,
    provider_id: str,
    model_id: str,
    secrets: Iterable[str | None] = (),
) -> AsyncIterator[str]:
    sanitizer = ThinkTagSanitizer()
    streamed_run_ids: set[str] = set()

    def _emit_deltas(text_raw: str, think_raw: str) -> list[str]:
        frames: list[str] = []
        if think_raw:
            frames.append(format_sse("thinking", {"text": think_raw, "thread_id": thread_id}))
        if text_raw:
            clean_text, inline_think = sanitizer.feed(text_raw)
            if inline_think:
                frames.append(
                    format_sse("thinking", {"text": inline_think, "thread_id": thread_id})
                )
            if clean_text:
                frames.append(format_sse("token", {"text": clean_text, "thread_id": thread_id}))
        return frames

    def _flush() -> list[str]:
        frames: list[str] = []
        clean_tail, think_tail = sanitizer.flush()
        if think_tail:
            frames.append(format_sse("thinking", {"text": think_tail, "thread_id": thread_id}))
        if clean_tail:
            frames.append(format_sse("token", {"text": clean_tail, "thread_id": thread_id}))
        return frames

    try:
        async for event in graph.astream_events(graph_input, config=config, version="v2"):
            kind = event.get("event")
            run_id = str(event.get("run_id") or "")
            data = event.get("data") or {}

            if kind == "on_chat_model_stream":
                text_raw, think_raw = extract_chunk_deltas(data.get("chunk"))
                if text_raw or think_raw:
                    streamed_run_ids.add(run_id)
                for frame in _emit_deltas(text_raw, think_raw):
                    yield frame

            elif kind == "on_chat_model_end":
                if run_id not in streamed_run_ids:
                    text_raw, think_raw = extract_chunk_deltas(data.get("output"))
                    for frame in _emit_deltas(text_raw, think_raw):
                        yield frame
                for frame in _flush():
                    yield frame

            elif kind == "on_tool_start":
                call_id = run_id or f"call-{uuid.uuid4().hex[:10]}"
                yield format_sse(
                    "tool:start",
                    {
                        "call_id": call_id,
                        "name": str(event.get("name") or "tool"),
                        "input": _to_json_safe(data.get("input")),
                        "thread_id": thread_id,
                    },
                )

            elif kind == "on_tool_end":
                call_id = run_id or f"call-{uuid.uuid4().hex[:10]}"
                raw_output = data.get("output")
                status = "error" if getattr(raw_output, "status", None) == "error" else "ok"
                safe_output = _serialize_tool_output(raw_output)
                if status == "error":
                    safe_output = _redact_value(safe_output, secrets)
                yield format_sse(
                    "tool:end",
                    {
                        "call_id": call_id,
                        "name": str(event.get("name") or "tool"),
                        "output": safe_output,
                        "status": status,
                        "thread_id": thread_id,
                    },
                )

        for frame in _flush():
            yield frame

        state_snapshot = await graph.aget_state(config)
        pending = extract_pending_interrupt(state_snapshot, thread_id=thread_id)
        if pending is not None:
            yield format_sse("interrupt", {**pending, "thread_id": thread_id})
            yield format_sse(
                "done",
                {
                    "thread_id": thread_id,
                    "interrupted": True,
                    "aborted": False,
                    "created_subject_id": None,
                },
            )
            return

        values = dict(getattr(state_snapshot, "values", None) or {})
        created_subject_id = values.get("created_subject_id")
        yield format_sse(
            "final",
            {
                "thread_id": thread_id,
                "created_subject_id": created_subject_id,
                "cancelled": bool(values.get("cancelled", False)),
                "summary": values.get("summary"),
                "subject": values.get("draft_subject"),
                "search_errors": list(values.get("search_errors") or []),
                "validation_errors": list(values.get("validation_errors") or []),
                "provider_id": provider_id,
                "model_id": model_id,
            },
        )
        yield format_sse(
            "done",
            {
                "thread_id": thread_id,
                "interrupted": False,
                "aborted": False,
                "created_subject_id": created_subject_id,
            },
        )

    except Exception as exc:
        code, message = map_stream_error(exc, secrets=secrets)
        yield format_sse("error", {"code": code, "message": message, "detail": message})
        yield format_sse(
            "done",
            {
                "thread_id": thread_id,
                "interrupted": False,
                "aborted": False,
                "created_subject_id": None,
            },
        )


@router.post("/stream")
async def onboarding_stream(
    body: OnboardingStreamRequest,
    request: Request,
    db_path: Path = Depends(get_db_path),
) -> StreamingResponse:
    thread_id = (body.thread_id or "").strip() or f"onboarding-{uuid.uuid4().hex[:12]}"
    config = {"configurable": {"thread_id": thread_id}}
    provider, model_id = _resolve_onboarding_provider_and_model(
        db_path,
        requested_provider_id=body.provider_id,
        requested_model_id=body.model_id,
    )
    graph = _build_graph(request, db_path)

    state_snapshot = await graph.aget_state(config)
    if extract_pending_interrupt(state_snapshot, thread_id=thread_id) is not None:
        raise ApiProblem(
            409,
            "PENDING_INTERRUPT",
            "Resolve the pending onboarding interrupt before starting a new draft.",
        )

    graph_input = {
        "thread_id": thread_id,
        "provider_id": provider.id,
        "model_id": model_id,
        "prompt": body.prompt,
        "goal": body.goal,
        "milestones": body.milestones,
        "cadence": body.cadence,
        "use_web_search": body.use_web_search,
        "search_sources": [],
        "search_errors": [],
        "validation_errors": [],
        "created_subject_id": None,
        "cancelled": False,
        "summary": None,
    }
    return StreamingResponse(
        _stream_onboarding_events(
            graph,
            graph_input,
            config,
            thread_id=thread_id,
            provider_id=provider.id,
            model_id=model_id,
            secrets=provider_secrets(provider),
        ),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


@router.post("/resume")
async def onboarding_resume(
    body: OnboardingResumeRequest,
    request: Request,
    db_path: Path = Depends(get_db_path),
) -> StreamingResponse:
    thread_id = body.thread_id.strip()
    config = {"configurable": {"thread_id": thread_id}}
    graph = _build_graph(request, db_path)

    state_snapshot = await graph.aget_state(config)
    pending = extract_pending_interrupt(state_snapshot, thread_id=thread_id)
    if pending is None:
        raise ApiProblem(
            409,
            "NO_PENDING_INTERRUPT",
            f"Onboarding thread '{thread_id}' has no pending interrupt to resume.",
        )
    if (
        body.interrupt_id
        and pending.get("interrupt_id")
        and body.interrupt_id != pending["interrupt_id"]
    ):
        raise ApiProblem(
            409,
            "INTERRUPT_MISMATCH",
            f"Interrupt ID '{body.interrupt_id}' does not match pending interrupt.",
        )

    values = dict(getattr(state_snapshot, "values", None) or {})
    provider, model_id = _resolve_onboarding_provider_and_model(
        db_path,
        requested_provider_id=body.provider_id,
        requested_model_id=body.model_id,
        fallback_provider_id=values.get("provider_id"),
        fallback_model_id=values.get("model_id"),
    )
    if body.provider_id is not None or body.model_id is not None:
        command: Command = Command(
            resume=body.value,
            update={"provider_id": provider.id, "model_id": model_id},
        )
    else:
        command = Command(resume=body.value)

    return StreamingResponse(
        _stream_onboarding_events(
            graph,
            command,
            config,
            thread_id=thread_id,
            provider_id=provider.id,
            model_id=model_id,
            secrets=provider_secrets(provider),
        ),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


@router.get("/{thread_id}", response_model=OnboardingStateResponse)
async def get_onboarding_state(
    thread_id: str,
    request: Request,
    db_path: Path = Depends(get_db_path),
) -> OnboardingStateResponse:
    cleaned = thread_id.strip()
    config = {"configurable": {"thread_id": cleaned}}
    graph = _build_graph(request, db_path)
    state_snapshot = await graph.aget_state(config)
    values = dict(getattr(state_snapshot, "values", None) or {})
    pending = extract_pending_interrupt(state_snapshot, thread_id=cleaned)
    if not values and pending is None:
        raise ApiProblem(
            404,
            "ONBOARDING_NOT_FOUND",
            f"Onboarding thread '{cleaned}' not found.",
        )
    return OnboardingStateResponse(
        thread_id=cleaned,
        has_pending_interrupt=pending is not None,
        pending_interrupt=pending,
        created_subject_id=values.get("created_subject_id"),
        cancelled=bool(values.get("cancelled", False)),
        summary=values.get("summary"),
        search_errors=list(values.get("search_errors") or []),
        validation_errors=list(values.get("validation_errors") or []),
    )
