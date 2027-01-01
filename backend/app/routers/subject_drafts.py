"""HTTP and SSE endpoints for persisted conversational Subject Drafts."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
import uuid

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from langgraph.checkpoint.memory import MemorySaver

from app.domain.providers import provider_secrets
from app.errors import ApiProblem
from app.features.subject_authoring.builder import (
    attempt_proposal_citation_reads,
    builder_research_priority_ids,
    research_builder_sources,
)
from app.features.live_study.diagnostics import get_diagnostics_settings
from app.features.subject_authoring.builder_graph import build_builder_turn_graph
from app.features.subject_authoring.debug_api import (
    get_debug_run_detail,
    get_debug_usage,
    list_debug_runs,
)
from app.features.subject_authoring.run_trace import BuilderRunTrace
from app.features.subject_authoring.drafts import (
    apply_draft_patch,
    apply_research_result,
    create_draft,
    create_subject_from_draft,
    discard_subject_draft,
    list_draft_states,
    load_draft_state,
    resolve_proposal,
)
from app.features.subject_authoring.validation import (
    ValidationFailure,
    validation_error_payload,
)
from app.routers.common import (
    get_allowed_doc_roots,
    get_db_path,
    make_model_resolver,
    resolve_provider_and_model,
)
from app.runtime.streaming import stream_builder_graph_turn
from app.schemas import (
    SubjectDraftCreateRequest,
    SubjectDraftCreateSubjectRequest,
    SubjectDraftDecisionRequest,
    SubjectDraftMessageRequest,
    SubjectDraftProposalResolveRequest,
    SubjectDraftResearchRequest,
    SubjectDraftUpdateRequest,
)

SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "X-Accel-Buffering": "no",
}


def _resolve_model(
    request: Request,
    db_path: Path,
    *,
    body_provider_id: str | None,
    body_model_id: str | None,
    state: dict[str, Any] | None,
):
    fallback_provider = state.get("provider_id") if state else None
    fallback_model = state.get("model_id") if state else None
    try:
        return resolve_provider_and_model(
            db_path,
            requested_provider_id=body_provider_id,
            requested_model_id=body_model_id,
            fallback_provider_id=fallback_provider,
            fallback_model_id=fallback_model,
            allow_first_enabled=True,
        )
    except ApiProblem:
        raise


def _resolve_request_choice(
    payload: SubjectDraftProposalResolveRequest,
) -> tuple[Any, bool, list[str] | None, bool]:
    value, has_value = payload.resolved_value()
    source_ids, has_source_ids = payload.resolved_source_ids()
    return value, has_value, source_ids, has_source_ids


def _research_request_options(
    state: dict[str, Any],
    payload: SubjectDraftResearchRequest,
) -> tuple[str, bool, list[str]]:
    research = state.get("research") or {}
    use_web = payload.use_web_search
    if use_web is None:
        use_web = bool(research.get("use_web_search", True))
    paths = (
        payload.local_paths
        if payload.local_paths is not None
        else list(research.get("local_paths") or [])
    )
    hint = ""
    for item in reversed(state.get("messages") or []):
        if item.get("role") == "user" and item.get("content"):
            hint = str(item["content"])
            break
    return hint, bool(use_web), paths


def _latest_assistant_metadata(state: dict[str, Any]) -> dict[str, Any]:
    for item in reversed(state.get("messages") or []):
        if not isinstance(item, dict) or item.get("role") != "assistant":
            continue
        metadata = item.get("metadata")
        return dict(metadata) if isinstance(metadata, dict) else {}
    return {}


def _final_payload(
    state: dict[str, Any],
    *,
    provider_id: str | None = None,
    model_id: str | None = None,
    assistant_message: str | None = None,
    proposal: dict[str, Any] | None = None,
) -> dict[str, Any]:
    draft = state.get("draft") or {}
    effective_proposal = proposal
    if effective_proposal is None and state.get("latest_proposal"):
        effective_proposal = state["latest_proposal"]
    assistant_metadata = _latest_assistant_metadata(state)
    return {
        **state,
        "thread_id": state.get("thread_id") or state.get("draft_id"),
        "subject": draft.get("subject") or {},
        "topics": draft.get("topics") or [],
        "sources": draft.get("sources") or [],
        "proposal": effective_proposal,
        "assistant_message": assistant_message,
        "usage": assistant_metadata.get("usage"),
        "created_subject_id": state.get("created_subject_id"),
        "cancelled": False,
        "summary": None,
        "provider_id": provider_id or state.get("provider_id"),
        "model_id": model_id or state.get("model_id"),
        "search_errors": state.get("search_errors") or [],
        "validation_errors": state.get("validation_errors") or [],
    }


def _interrupt_payload(
    state: dict[str, Any],
    proposal: dict[str, Any] | None,
) -> dict[str, Any]:
    thread_id = state.get("thread_id") or state.get("draft_id")
    draft = state.get("draft") or {}
    assistant_metadata = _latest_assistant_metadata(state)
    return {
        "interrupt_id": proposal.get("id") if proposal else None,
        "interaction": next((item for item in state.get("interactions", []) if item["id"] == (proposal or {}).get("id")), None),
        "thread_id": thread_id,
        "draft_id": state.get("draft_id"),
        "payload": {
            "kind": "subject_draft_proposal",
            "draft_id": state.get("draft_id"),
            "thread_id": thread_id,
            "proposal": proposal,
            "proposals": state.get("proposals") or [],
            "draft": draft,
            "subject": draft.get("subject") or {},
            "topics": draft.get("topics") or [],
            "sources": draft.get("sources") or [],
            "revision": state.get("revision"),
            "continuation": state.get("continuation"),
            "progress": state.get("progress"),
            "messages": state.get("messages") or [],
            "conversation": state.get("conversation") or [],
            "grounding_ready": bool(state.get("grounding_ready")),
            "search_primary_ok": bool(state.get("search_primary_ok")),
            "read_sources": state.get("read_sources") or [],
            "search_errors": state.get("search_errors") or [],
            "validation_errors": state.get("validation_errors") or [],
            "usage": assistant_metadata.get("usage"),
            "status": state.get("status"),
            "mode": state.get("mode"),
            "subject_id": state.get("subject_id"),
            "diff": state.get("diff"),
            "has_changes": bool(state.get("has_changes")),
            "can_apply": bool(state.get("can_apply")),
        },
    }


async def _stream_draft_turn(
    request: Request,
    db_path: Path,
    draft_id: str,
    body: SubjectDraftMessageRequest,
    *,
    provider_id: str,
    model_id: str,
    secrets: tuple[str, ...],
    action: str | None = None,
    continuation_id: str | None = None,
) -> AsyncIterator[str]:
    """Stream one Draft/Edit Builder turn through the shared SSE/LangGraph runtime."""
    state = load_draft_state(db_path, draft_id)
    is_edit = bool(
        state
        and (
            state.get("mode") == "edit"
            or state.get("status") in {"editing", "applied"}
        )
    )
    mode = "edit" if is_edit else "create"
    subject_id = state.get("subject_id") if state else None
    effective_action = action or body.action or ("message" if body.message_text else None)
    debug_captured = bool(get_diagnostics_settings(db_path).get("debug_mode"))
    # Draft/Edit turns are single-shot Builder runs: an ephemeral checkpointer
    # keeps them out of the study-session checkpoint threads entirely.
    turn_thread_id = f"builder-turn-{draft_id}-{uuid.uuid4().hex[:12]}"
    config = {"configurable": {"thread_id": turn_thread_id}}
    graph_input = {
        "draft_id": draft_id,
        "message": body.message_text,
        "action": action or body.action,
        "use_web_search": body.use_web_search,
        "local_paths": body.local_paths,
        "provider_id": provider_id,
        "model_id": model_id,
        "continuation_id": continuation_id,
    }

    def _result_from_snapshot(state_snapshot: Any) -> dict[str, Any]:
        values = getattr(state_snapshot, "values", None)
        if not isinstance(values, dict):
            return {}
        result = values.get("result")
        return result if isinstance(result, dict) else {}

    def _final_payload_builder(state_snapshot: Any) -> dict[str, Any]:
        result = _result_from_snapshot(state_snapshot)
        state = result.get("state") or {}
        return _final_payload(
            state,
            provider_id=provider_id,
            model_id=model_id,
            assistant_message=result.get("assistant_message") or "",
            proposal=result.get("proposal"),
        )

    def _pre_final_frames(state_snapshot: Any) -> list[tuple[str, dict[str, Any]]]:
        result = _result_from_snapshot(state_snapshot)
        if not result:
            return []
        state = result.get("state") or {}
        assistant_message = result.get("assistant_message") or ""
        proposal = result.get("proposal")
        frames: list[tuple[str, dict[str, Any]]] = []
        chunk_size = 180
        for idx in range(0, len(assistant_message), chunk_size):
            frames.append(
                (
                    "token",
                    {
                        "text": assistant_message[idx : idx + chunk_size],
                        "thread_id": draft_id,
                        "draft_id": draft_id,
                    },
                )
            )
        if proposal is not None:
            frames.append(("interrupt", _interrupt_payload(state, proposal)))
        return frames

    def _done_extra(state_snapshot: Any, interrupted: bool) -> dict[str, Any]:
        if state_snapshot is None:
            return {
                "draft_id": draft_id,
                "interrupted": False,
                "aborted": True,
                "created_subject_id": None,
            }
        result = _result_from_snapshot(state_snapshot)
        state = result.get("state") or {}
        proposal = result.get("proposal")
        return {
            "draft_id": draft_id,
            "interrupted": proposal is not None or bool(interrupted),
            "aborted": False,
            "created_subject_id": state.get("created_subject_id"),
        }

    trace_kwargs = {
        "db_path": db_path,
        "record_id": draft_id,
        "mode": mode,
        "subject_id": subject_id,
        "action": effective_action,
        "message": body.message_text,
        "provider_id": provider_id,
        "model_id": model_id,
        "secrets": secrets,
        "debug_captured": debug_captured,
        "use_web_search": body.use_web_search,
        "local_paths": body.local_paths,
    }
    stream_kwargs = {
        "db_path": None,
        "session_id": None,
        "thread_id": draft_id,
        "provider_id": provider_id,
        "model_id": model_id,
        "secrets": secrets,
        "model_text_stream": False,
        "pre_final_frames_builder": _pre_final_frames,
        "final_payload_builder": _final_payload_builder,
        "done_extra_builder": _done_extra,
    }

    def build_graph(builder_trace: Any) -> Any:
        return build_builder_turn_graph(
            MemorySaver(),
            db_path=db_path,
            model_resolver=make_model_resolver(request, db_path),
            http_transport=getattr(request.app.state, "http_transport", None),
            allowed_roots=get_allowed_doc_roots(request) or None,
            builder_trace=builder_trace,
        )

    async for frame in stream_builder_graph_turn(
        trace_factory=BuilderRunTrace.start,
        trace_kwargs=trace_kwargs,
        graph_factory=build_graph,
        graph_input=graph_input,
        config=config,
        stream_kwargs=stream_kwargs,
    ):
        yield frame


async def record_builder_decision(
    request: Request, db_path: Path, state: dict[str, Any],
    proposal_id: str, body: SubjectDraftDecisionRequest,
) -> Any:
    draft_id = state["draft_id"]
    has_value = "value" in body.model_fields_set
    has_source_ids = "source_ids" in body.model_fields_set
    if body.decision != "accept" and (has_value or has_source_ids):
        raise ApiProblem(400, "INVALID_DECISION", "Use feedback to describe changes to an unaccepted proposal.")
    try:
        read_result = None
        if body.decision == "accept" and state["mode"] == "create":
            proposal = next((item for item in state["pending_proposals"] if item["id"] == proposal_id), None)
            if proposal and proposal["proposal_revision"] == body.proposal_revision:
                read_result = await attempt_proposal_citation_reads(
                    db_path, draft_id, proposal_id, expected_revision=body.revision,
                    value=body.value, has_value=has_value, source_ids=body.source_ids,
                    has_source_ids=has_source_ids,
                    http_transport=getattr(request.app.state, "http_transport", None),
                    allowed_roots=get_allowed_doc_roots(request) or None,
                )
        return resolve_proposal(
            db_path, draft_id, proposal_id, decision=body.decision,
            expected_revision=body.revision, value=body.value, has_value=has_value,
            source_ids=body.source_ids, has_source_ids=has_source_ids, read_result=read_result,
            continuation_request=body.model_dump(exclude_unset=True),
        )
    except ValidationFailure as exc:
        return JSONResponse(status_code=exc.status_code, content=validation_error_payload(exc))


def resume_builder_decision(
    request: Request, db_path: Path, state: dict[str, Any], proposal_id: str,
) -> Response:
    continuation = state["continuation"]
    if not continuation or continuation["proposal_id"] != proposal_id:
        if any(item["id"] == proposal_id and item["resolved_at"] for item in state["proposals"]):
            return Response(status_code=204)
        raise ApiProblem(404, "CONTINUATION_NOT_FOUND", "This Builder continuation was not found.")
    provider, model_id = _resolve_model(
        request, db_path, body_provider_id=None, body_model_id=None, state=state,
    )
    return StreamingResponse(
        _stream_draft_turn(
            request, db_path, state["draft_id"], SubjectDraftMessageRequest(),
            provider_id=provider.id, model_id=model_id, secrets=provider_secrets(provider),
            action="continue_decision", continuation_id=proposal_id,
        ),
        media_type="text/event-stream", headers=SSE_HEADERS,
    )


def build_subject_drafts_router(prefix: str = "/api/subject-drafts") -> APIRouter:
    router = APIRouter(prefix=prefix, tags=["subject-drafts"])

    @router.get("")
    def list_subject_drafts(
        status: str | None = None,
        db_path: Path = Depends(get_db_path),
    ) -> list[dict[str, Any]]:
        return list_draft_states(db_path, status=status)

    @router.post("", status_code=201)
    def create_subject_draft(
        request: Request,
        body: SubjectDraftCreateRequest | None = None,
        db_path: Path = Depends(get_db_path),
    ) -> dict[str, Any]:
        payload = body or SubjectDraftCreateRequest()
        prompt = payload.prompt if payload.prompt is not None else payload.message
        state = create_draft(
            db_path,
            prompt=prompt,
            title=payload.title,
            description=payload.description,
            goal=payload.goal,
            milestones=payload.milestones,
            cadence=payload.cadence,
            provider_id=payload.provider_id,
            model_id=payload.model_id,
            local_paths=payload.local_paths,
            use_web_search=payload.use_web_search,
        )
        return state

    @router.post("/stream")
    async def stream_new_subject_draft(
        body: SubjectDraftMessageRequest,
        request: Request,
        db_path: Path = Depends(get_db_path),
    ) -> StreamingResponse:
        if body.draft_id:
            state = load_draft_state(db_path, body.draft_id)
            if state is None:
                raise ApiProblem(404, "DRAFT_NOT_FOUND", f"Subject Draft '{body.draft_id}' not found.")
            if state["status"] != "draft":
                raise ApiProblem(409, "DRAFT_NOT_EDITABLE", "This Subject Draft is no longer editable.")
            draft_id = body.draft_id
        else:
            if body.message_text is None and not body.action:
                raise ApiProblem(400, "MESSAGE_REQUIRED", "Enter a prompt to start a Subject Draft.")
            state = None
            draft_id = ""
        if state is None:
            provider, model_id = resolve_provider_and_model(
                db_path,
                requested_provider_id=body.provider_id,
                requested_model_id=body.model_id,
                allow_first_enabled=True,
            )
            created = create_draft(
                db_path,
                prompt=None,
                provider_id=provider.id,
                model_id=model_id,
                local_paths=body.local_paths,
                use_web_search=body.use_web_search,
            )
            draft_id = created["draft_id"]
            state = created
        else:
            provider, model_id = _resolve_model(
                request,
                db_path,
                body_provider_id=body.provider_id,
                body_model_id=body.model_id,
                state=state,
            )
        return StreamingResponse(
            _stream_draft_turn(
                request,
                db_path,
                draft_id,
                body,
                provider_id=provider.id,
                model_id=model_id,
                secrets=provider_secrets(provider),
            ),
            media_type="text/event-stream",
            headers=SSE_HEADERS,
        )

    @router.get("/{draft_id}")
    def get_subject_draft(
        draft_id: str,
        db_path: Path = Depends(get_db_path),
    ) -> dict[str, Any]:
        state = load_draft_state(db_path, draft_id)
        if state is None:
            raise ApiProblem(404, "DRAFT_NOT_FOUND", f"Subject Draft '{draft_id}' not found.")
        return state

    @router.get("/{draft_id}/debug")
    def get_subject_draft_debug(
        draft_id: str,
        db_path: Path = Depends(get_db_path),
    ) -> dict[str, Any]:
        state = load_draft_state(db_path, draft_id)
        if state is None or state.get("mode") != "create":
            raise ApiProblem(404, "DRAFT_NOT_FOUND", f"Subject Draft '{draft_id}' not found.")
        return list_debug_runs(db_path, draft_id, mode="create")

    @router.get("/{draft_id}/debug/runs/{run_id}")
    def get_subject_draft_debug_run(
        draft_id: str,
        run_id: str,
        db_path: Path = Depends(get_db_path),
    ) -> dict[str, Any]:
        state = load_draft_state(db_path, draft_id)
        if state is None or state.get("mode") != "create":
            raise ApiProblem(404, "DRAFT_NOT_FOUND", f"Subject Draft '{draft_id}' not found.")
        detail = get_debug_run_detail(db_path, draft_id, run_id, mode="create")
        if detail is None:
            raise ApiProblem(404, "RUN_NOT_FOUND", f"Builder run '{run_id}' not found.")
        return detail

    @router.get("/{draft_id}/debug/usage")
    def get_subject_draft_debug_usage(
        draft_id: str,
        db_path: Path = Depends(get_db_path),
    ) -> dict[str, Any]:
        state = load_draft_state(db_path, draft_id)
        if state is None or state.get("mode") != "create":
            raise ApiProblem(404, "DRAFT_NOT_FOUND", f"Subject Draft '{draft_id}' not found.")
        return get_debug_usage(db_path, draft_id, mode="create")

    @router.patch("/{draft_id}")
    def patch_subject_draft(
        draft_id: str,
        body: SubjectDraftUpdateRequest,
        db_path: Path = Depends(get_db_path),
    ) -> Any:
        try:
            return apply_draft_patch(
                db_path,
                draft_id,
                expected_revision=body.expected_rev,
                draft=body.draft,
                subject=body.subject,
                topics=body.topics,
                sources=body.sources,
                section=body.section,
                value=body.value,
            )
        except ValidationFailure as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content=validation_error_payload(exc),
            )

    @router.post("/{draft_id}/messages")
    async def stream_subject_draft_message(
        draft_id: str,
        body: SubjectDraftMessageRequest,
        request: Request,
        db_path: Path = Depends(get_db_path),
    ) -> StreamingResponse:
        state = load_draft_state(db_path, draft_id)
        if state is None:
            raise ApiProblem(404, "DRAFT_NOT_FOUND", f"Subject Draft '{draft_id}' not found.")
        if state["status"] != "draft":
            raise ApiProblem(409, "DRAFT_NOT_EDITABLE", "This Subject Draft is no longer editable.")
        provider, model_id = _resolve_model(
            request,
            db_path,
            body_provider_id=body.provider_id,
            body_model_id=body.model_id,
            state=state,
        )
        return StreamingResponse(
            _stream_draft_turn(
                request,
                db_path,
                draft_id,
                body,
                provider_id=provider.id,
                model_id=model_id,
                secrets=provider_secrets(provider),
            ),
            media_type="text/event-stream",
            headers=SSE_HEADERS,
        )

    @router.post("/{draft_id}/research")
    async def research_subject_draft(
        draft_id: str,
        request: Request,
        body: SubjectDraftResearchRequest | None = None,
        db_path: Path = Depends(get_db_path),
    ) -> dict[str, Any]:
        payload = body or SubjectDraftResearchRequest()
        state = load_draft_state(db_path, draft_id)
        if state is None:
            raise ApiProblem(404, "DRAFT_NOT_FOUND", f"Subject Draft '{draft_id}' not found.")
        if state["status"] != "draft":
            raise ApiProblem(409, "DRAFT_NOT_EDITABLE", "This Subject Draft is no longer editable.")
        if payload.expected_revision is not None or payload.revision is not None:
            expected = payload.expected_revision if payload.expected_revision is not None else payload.revision
            if expected != state["revision"]:
                raise ApiProblem(
                    409,
                    "DRAFT_REVISION_CONFLICT",
                    f"Subject Draft '{draft_id}' is at revision {state['revision']}; reload before refreshing research.",
                )
        hint, use_web, paths = _research_request_options(state, payload)
        result = await research_builder_sources(
            state.get("draft") or {},
            db_path=db_path,
            query_hint=hint,
            use_web_search=use_web,
            local_paths=paths,
            candidate_sources=list(
                (state.get("research") or {}).get("search_sources") or []
            ),
            priority_source_ids=builder_research_priority_ids(state),
            http_transport=getattr(request.app.state, "http_transport", None) if request else None,
            allowed_roots=(get_allowed_doc_roots(request) or None) if request else None,
        )
        return apply_research_result(db_path, draft_id, result)

    def require_creation_draft(db_path: Path, draft_id: str) -> dict[str, Any]:
        state = load_draft_state(db_path, draft_id)
        if state is None or state["mode"] != "create":
            raise ApiProblem(404, "DRAFT_NOT_FOUND", f"Subject Draft '{draft_id}' not found.")
        return state

    @router.post("/{draft_id}/proposals/{proposal_id}/decision")
    async def decide_creation_proposal(
        draft_id: str, proposal_id: str, body: SubjectDraftDecisionRequest, request: Request,
        db_path: Path = Depends(get_db_path),
    ) -> Any:
        return await record_builder_decision(request, db_path, require_creation_draft(db_path, draft_id), proposal_id, body)

    @router.post("/{draft_id}/continuations/{proposal_id}")
    async def resume_creation_proposal(
        draft_id: str, proposal_id: str, request: Request, db_path: Path = Depends(get_db_path),
    ) -> Response:
        return resume_builder_decision(request, db_path, require_creation_draft(db_path, draft_id), proposal_id)

    @router.post("/{draft_id}/proposals/{proposal_id}/accept")
    async def accept_subject_draft_proposal(
        draft_id: str,
        proposal_id: str,
        request: Request,
        body: SubjectDraftProposalResolveRequest | None = None,
        db_path: Path = Depends(get_db_path),
    ) -> Any:
        payload = body or SubjectDraftProposalResolveRequest()
        value, has_value, source_ids, has_source_ids = _resolve_request_choice(payload)
        try:
            read_result = await attempt_proposal_citation_reads(
                db_path,
                draft_id,
                proposal_id,
                expected_revision=payload.expected_rev,
                value=value,
                has_value=has_value,
                source_ids=source_ids,
                has_source_ids=has_source_ids,
                http_transport=getattr(request.app.state, "http_transport", None),
                allowed_roots=get_allowed_doc_roots(request) or None,
            )
            return resolve_proposal(
                db_path,
                draft_id,
                proposal_id,
                decision="accept",
                expected_revision=payload.expected_rev,
                value=value,
                has_value=has_value,
                source_ids=source_ids,
                has_source_ids=has_source_ids,
                read_result=read_result,
            )
        except ValidationFailure as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content=validation_error_payload(exc),
            )

    @router.post("/{draft_id}/proposals/{proposal_id}/decline")
    def decline_subject_draft_proposal(
        draft_id: str,
        proposal_id: str,
        body: SubjectDraftProposalResolveRequest | None = None,
        db_path: Path = Depends(get_db_path),
    ) -> dict[str, Any]:
        payload = body or SubjectDraftProposalResolveRequest()
        return resolve_proposal(
            db_path,
            draft_id,
            proposal_id,
            decision="decline",
            expected_revision=payload.expected_rev,
        )

    @router.post("/{draft_id}/proposals/{proposal_id}/edit")
    def edit_subject_draft_proposal(
        draft_id: str,
        proposal_id: str,
        body: SubjectDraftProposalResolveRequest,
        db_path: Path = Depends(get_db_path),
    ) -> Any:
        value, has_value, source_ids, has_source_ids = _resolve_request_choice(body)
        try:
            return resolve_proposal(
                db_path,
                draft_id,
                proposal_id,
                decision="edit",
                expected_revision=body.expected_rev,
                value=value,
                has_value=has_value,
                source_ids=source_ids,
                has_source_ids=has_source_ids,
            )
        except ValidationFailure as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content=validation_error_payload(exc),
            )

    @router.post("/{draft_id}/discard")
    def discard_subject_draft_endpoint(
        draft_id: str,
        db_path: Path = Depends(get_db_path),
    ) -> dict[str, Any]:
        return discard_subject_draft(db_path, draft_id)

    @router.post("/{draft_id}/create")
    def create_subject_from_subject_draft(
        draft_id: str,
        response: Response,
        body: SubjectDraftCreateSubjectRequest | None = None,
        db_path: Path = Depends(get_db_path),
    ) -> dict[str, Any]:
        payload = body or SubjectDraftCreateSubjectRequest()
        result = create_subject_from_draft(
            db_path,
            draft_id,
            expected_revision=payload.expected_rev,
        )
        response.status_code = 200 if result.get("idempotent") else 201
        return result

    @router.get("/{draft_id}/handoff")
    def get_subject_draft_handoff(
        draft_id: str,
        db_path: Path = Depends(get_db_path),
    ) -> dict[str, Any]:
        state = load_draft_state(db_path, draft_id)
        if state is None:
            raise ApiProblem(404, "DRAFT_NOT_FOUND", f"Subject Draft '{draft_id}' not found.")
        return {
            "draft_id": draft_id,
            "created_subject_id": state.get("created_subject_id"),
            "handoff": state.get("handoff"),
        }

    return router


subject_drafts_router = build_subject_drafts_router("/api/subject-drafts")

__all__ = [
    "build_subject_drafts_router",
    "subject_drafts_router",
]
