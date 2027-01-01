"""SSE streaming endpoints for the AI Curriculum Builder onboarding graph.

Onboarding threads live strictly in AsyncSqliteSaver (never inserting into
`sessions` or `session_turns`) because `sessions.subject_id` is NOT NULL
and references `subjects(id)`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
import uuid

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from langgraph.types import Command

from app.domain.providers import provider_secrets
from app.errors import ApiProblem
from app.interactions import matches_interaction
from app.routers.common import (
    get_allowed_doc_roots,
    get_db_path,
    make_model_resolver,
    resolve_provider_and_model,
)
from app.features.subject_authoring.onboarding_graph import build_onboarding_graph
from app.runtime.streaming import extract_pending_interrupt, stream_graph_events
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


def _build_graph(request: Request, db_path: Path) -> Any:
    checkpointer = getattr(request.app.state, "checkpointer", None)
    if checkpointer is None:
        raise ApiProblem(500, "STREAM_ERROR", "Checkpointer is not initialized.")
    builder = getattr(request.app.state, "onboarding_graph_builder", None) or build_onboarding_graph
    http_transport = getattr(request.app.state, "http_transport", None)
    return builder(
        checkpointer,
        db_path=db_path,
        model_resolver=make_model_resolver(request, db_path),
        http_transport=http_transport,
        allowed_roots=get_allowed_doc_roots(request) or None,
    )


def _stream_onboarding(
    graph: Any,
    graph_input: Any,
    config: dict[str, Any],
    *,
    thread_id: str,
    provider_id: str,
    model_id: str,
    secrets: tuple[str, ...],
):
    def _build_final(state_snapshot: Any) -> dict[str, Any]:
        values = dict(getattr(state_snapshot, "values", None) or {})
        return {
            "thread_id": thread_id,
            "created_subject_id": values.get("created_subject_id"),
            "cancelled": bool(values.get("cancelled", False)),
            "summary": values.get("summary"),
            "subject": values.get("draft_subject"),
            "search_errors": list(values.get("search_errors") or []),
            "validation_errors": list(values.get("validation_errors") or []),
            "grounding_ready": bool(values.get("grounding_ready")),
            "search_primary_ok": bool(values.get("search_primary_ok")),
            "read_sources": list(values.get("read_sources") or []),
            "provider_id": provider_id,
            "model_id": model_id,
        }

    def _build_done_extra(state_snapshot: Any, interrupted: bool) -> dict[str, Any]:
        if interrupted or state_snapshot is None:
            return {"created_subject_id": None}
        values = dict(getattr(state_snapshot, "values", None) or {})
        return {"created_subject_id": values.get("created_subject_id")}

    return stream_graph_events(
        graph,
        graph_input,
        config,
        db_path=None,
        session_id=None,
        thread_id=thread_id,
        provider_id=provider_id,
        model_id=model_id,
        secrets=secrets,
        final_payload_builder=_build_final,
        done_extra_builder=_build_done_extra,
    )


@router.post("/stream")
async def onboarding_stream(
    body: OnboardingStreamRequest,
    request: Request,
    db_path: Path = Depends(get_db_path),
) -> StreamingResponse:
    thread_id = (body.thread_id or "").strip() or f"onboarding-{uuid.uuid4().hex[:12]}"
    config = {"configurable": {"thread_id": thread_id}}
    provider, model_id = resolve_provider_and_model(
        db_path,
        requested_provider_id=body.provider_id,
        requested_model_id=body.model_id,
        allow_first_enabled=True,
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
        "local_paths": body.local_paths or [],
        "search_sources": [],
        "read_sources": [],
        "search_errors": [],
        "search_primary_ok": False,
        "grounding_ready": False,
        "validation_errors": [],
        "created_subject_id": None,
        "cancelled": False,
        "summary": None,
    }
    return StreamingResponse(
        _stream_onboarding(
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
    if body.interaction is not None and not matches_interaction(body.interaction, pending):
        raise ApiProblem(409, "STALE_INTERACTION", "Reload to see the current onboarding decision.")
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
    provider, model_id = resolve_provider_and_model(
        db_path,
        requested_provider_id=body.provider_id,
        requested_model_id=body.model_id,
        fallback_provider_id=values.get("provider_id"),
        fallback_model_id=values.get("model_id"),
        allow_first_enabled=True,
    )
    value = {body.interaction.id: body.value} if body.interaction is not None else body.value
    if body.provider_id is not None or body.model_id is not None:
        command: Command = Command(
            resume=value,
            update={"provider_id": provider.id, "model_id": model_id},
        )
    else:
        command = Command(resume=value)

    return StreamingResponse(
        _stream_onboarding(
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
        grounding_ready=bool(values.get("grounding_ready")),
        search_primary_ok=bool(values.get("search_primary_ok")),
        read_sources=list(values.get("read_sources") or []),
    )
