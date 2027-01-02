"""HTTP and SSE endpoints for AI-assisted edits to existing Subjects (#46)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

from app.domain.providers import provider_secrets
from app.errors import ApiProblem
from app.features.subject_authoring.builder import accept_proposal_with_citation_reads, research_builder_sources
from app.routers.subject_drafts import (
    SSE_HEADERS,
    _resolve_model,
    _resolve_request_choice,
    _stream_draft_turn,
    record_builder_decision,
    resume_builder_decision,
)
from app.features.subject_authoring.drafts import (
    apply_draft_patch,
    apply_research_result,
    load_draft_state,
    resolve_proposal,
)
from app.features.subject_authoring.edits import (
    apply_subject_edit,
    create_edit_draft,
    discard_subject_edit,
    list_edit_states,
)
from app.features.subject_authoring.debug_api import (
    get_debug_run_detail,
    get_debug_usage,
    list_debug_runs,
)
from app.features.subject_authoring.validation import (
    ValidationFailure,
    validation_error_payload,
)
from app.routers.common import (
    get_allowed_doc_roots,
    get_db_path,
    resolve_provider_and_model,
)
from app.schemas import (
    SubjectEditApplyRequest,
    SubjectDraftDecisionRequest,
    SubjectDraftProposalResolveRequest,
    SubjectDraftResearchRequest,
    SubjectDraftUpdateRequest,
    SubjectEditCreateRequest,
    SubjectEditStreamRequest,
)

router = APIRouter(tags=["subject-edits"])


def _require_edit_state(db_path: Path, edit_id: str) -> dict[str, Any]:
    state = load_draft_state(db_path, edit_id)
    if state is None or state.get("mode") != "edit":
        raise ApiProblem(404, "EDIT_NOT_FOUND", f"Subject edit '{edit_id}' not found.")
    return state


_PENDING_BLOCKED_ACTIONS = {"regenerate", "regenerate_proposal", "research", "retry_research"}


def _block_pending_action(state: dict[str, Any], action: str | None) -> None:
    normalized = (action or "").strip().lower()
    if state.get("pending_proposals") and normalized in _PENDING_BLOCKED_ACTIONS:
        raise ApiProblem(
            409,
            "PENDING_PROPOSAL_DECISION_REQUIRED",
            "Resolve the pending proposal (accept, edit, or decline) before generating new changes or research.",
        )


@router.get("/api/subject-edits")
def list_subject_edits(
    subject_id: str | None = None,
    status: str | None = None,
    db_path: Path = Depends(get_db_path),
) -> list[dict[str, Any]]:
    return list_edit_states(db_path, subject_id=subject_id, status=status)


@router.post("/api/subject-edits", status_code=201)
def create_subject_edit(
    body: SubjectEditCreateRequest,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    if not body.subject_id:
        raise ApiProblem(400, "SUBJECT_REQUIRED", "A Subject ID is required to start an edit.")
    return create_edit_draft(
        db_path,
        body.subject_id,
        provider_id=body.provider_id,
        model_id=body.model_id,
        local_paths=body.local_paths,
        use_web_search=body.use_web_search,
        prompt=body.initial_prompt,
    )


@router.post("/api/subject-edits/stream")
async def stream_new_subject_edit(
    body: SubjectEditStreamRequest,
    request: Request,
    db_path: Path = Depends(get_db_path),
) -> StreamingResponse:
    edit_id = body.edit_id or body.draft_id
    state = None
    if edit_id:
        state = _require_edit_state(db_path, edit_id)
    else:
        subject_id = (body.subject_id or "").strip()
        if not subject_id:
            raise ApiProblem(400, "SUBJECT_REQUIRED", "A Subject ID is required to start an edit.")
        provider, model_id = resolve_provider_and_model(
            db_path,
            requested_provider_id=body.provider_id,
            requested_model_id=body.model_id,
            allow_first_enabled=True,
        )
        created = create_edit_draft(
            db_path,
            subject_id,
            provider_id=provider.id,
            model_id=model_id,
            local_paths=body.local_paths,
            use_web_search=body.use_web_search,
        )
        edit_id = created["edit_id"]
        state = created
    if state is not None and state["status"] != "editing":
        raise ApiProblem(409, "EDIT_NOT_EDITABLE", "This Subject edit is no longer editable.")
    if state is not None:
        _block_pending_action(state, body.action)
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
            edit_id,
            body,
            provider_id=provider.id,
            model_id=model_id,
            secrets=provider_secrets(provider),
            action=body.action,
        ),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


@router.get("/api/subject-edits/{edit_id}")
def get_subject_edit(
    edit_id: str,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    return _require_edit_state(db_path, edit_id)


@router.get("/api/subject-edits/{edit_id}/debug")
def get_subject_edit_debug(
    edit_id: str,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    _require_edit_state(db_path, edit_id)
    return list_debug_runs(db_path, edit_id, mode="edit")


@router.get("/api/subject-edits/{edit_id}/debug/runs/{run_id}")
def get_subject_edit_debug_run(
    edit_id: str,
    run_id: str,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    _require_edit_state(db_path, edit_id)
    detail = get_debug_run_detail(db_path, edit_id, run_id, mode="edit")
    if detail is None:
        raise ApiProblem(404, "RUN_NOT_FOUND", f"Builder run '{run_id}' not found.")
    return detail


@router.get("/api/subject-edits/{edit_id}/debug/usage")
def get_subject_edit_debug_usage(
    edit_id: str,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    _require_edit_state(db_path, edit_id)
    return get_debug_usage(db_path, edit_id, mode="edit")


@router.patch("/api/subject-edits/{edit_id}")
def patch_subject_edit(
    edit_id: str,
    body: SubjectDraftUpdateRequest,
    db_path: Path = Depends(get_db_path),
) -> Any:
    _require_edit_state(db_path, edit_id)
    try:
        return apply_draft_patch(
            db_path,
            edit_id,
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


@router.post("/api/subject-edits/{edit_id}/messages")
async def stream_subject_edit_message(
    edit_id: str,
    body: SubjectEditStreamRequest,
    request: Request,
    db_path: Path = Depends(get_db_path),
) -> StreamingResponse:
    state = _require_edit_state(db_path, edit_id)
    if state["status"] != "editing":
        raise ApiProblem(409, "EDIT_NOT_EDITABLE", "This Subject edit is no longer editable.")
    _block_pending_action(state, body.action)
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
            edit_id,
            body,
            provider_id=provider.id,
            model_id=model_id,
            secrets=provider_secrets(provider),
            action=body.action,
        ),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


@router.post("/api/subject-edits/{edit_id}/research")
async def research_subject_edit(
    edit_id: str,
    request: Request,
    body: SubjectDraftResearchRequest | None = None,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    payload = body or SubjectDraftResearchRequest()
    state = _require_edit_state(db_path, edit_id)
    if state["status"] != "editing":
        raise ApiProblem(409, "EDIT_NOT_EDITABLE", "This Subject edit is no longer editable.")
    if state.get("pending_proposals"):
        raise ApiProblem(
            409,
            "PENDING_PROPOSAL_DECISION_REQUIRED",
            "Resolve the pending proposal (accept, edit, or decline) before refreshing research for this edit draft.",
        )
    expected = payload.expected_revision if payload.expected_revision is not None else payload.revision
    if expected is not None and expected != state["revision"]:
        raise ApiProblem(
            409,
            "EDIT_REVISION_CONFLICT",
            f"Subject edit '{edit_id}' is at revision {state['revision']}; reload before refreshing research.",
        )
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
    result = await research_builder_sources(
        state.get("draft") or {},
        db_path=db_path,
        query_hint=hint,
        use_web_search=bool(use_web),
        local_paths=paths,
        http_transport=getattr(request.app.state, "http_transport", None),
        allowed_roots=get_allowed_doc_roots(request) or None,
    )
    return apply_research_result(db_path, edit_id, result)


@router.post("/api/subject-edits/{edit_id}/proposals/{proposal_id}/decision")
async def decide_edit_proposal(
    edit_id: str, proposal_id: str, body: SubjectDraftDecisionRequest, request: Request,
    db_path: Path = Depends(get_db_path),
) -> Any:
    return await record_builder_decision(request, db_path, _require_edit_state(db_path, edit_id), proposal_id, body)


@router.post("/api/subject-edits/{edit_id}/continuations/{proposal_id}")
async def resume_edit_proposal(
    edit_id: str, proposal_id: str, request: Request, db_path: Path = Depends(get_db_path),
) -> Response:
    return resume_builder_decision(request, db_path, _require_edit_state(db_path, edit_id), proposal_id)


@router.post("/api/subject-edits/{edit_id}/proposals/{proposal_id}/accept")
async def accept_subject_edit_proposal(
    edit_id: str,
    proposal_id: str,
    request: Request,
    body: SubjectDraftProposalResolveRequest | None = None,
    db_path: Path = Depends(get_db_path),
) -> Any:
    _require_edit_state(db_path, edit_id)
    payload = body or SubjectDraftProposalResolveRequest()
    value, has_value, source_ids, has_source_ids = _resolve_request_choice(payload)
    try:
        return await accept_proposal_with_citation_reads(
            db_path,
            edit_id,
            proposal_id,
            expected_revision=payload.expected_rev,
            value=value,
            has_value=has_value,
            source_ids=source_ids,
            has_source_ids=has_source_ids,
            http_transport=getattr(request.app.state, "http_transport", None),
            allowed_roots=get_allowed_doc_roots(request) or None,
        )
    except ValidationFailure as exc:
        return JSONResponse(
            status_code=exc.status_code,
            content=validation_error_payload(exc),
        )


@router.post("/api/subject-edits/{edit_id}/proposals/{proposal_id}/decline")
def decline_subject_edit_proposal(
    edit_id: str,
    proposal_id: str,
    body: SubjectDraftProposalResolveRequest | None = None,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    _require_edit_state(db_path, edit_id)
    payload = body or SubjectDraftProposalResolveRequest()
    return resolve_proposal(
        db_path,
        edit_id,
        proposal_id,
        decision="decline",
        expected_revision=payload.expected_rev,
    )


@router.post("/api/subject-edits/{edit_id}/proposals/{proposal_id}/edit")
def edit_subject_edit_proposal(
    edit_id: str,
    proposal_id: str,
    body: SubjectDraftProposalResolveRequest,
    db_path: Path = Depends(get_db_path),
) -> Any:
    _require_edit_state(db_path, edit_id)
    value, _ = body.resolved_value()
    try:
        return resolve_proposal(
            db_path,
            edit_id,
            proposal_id,
            decision="edit",
            expected_revision=body.expected_rev,
            value=value,
            has_value=True,
        )
    except ValidationFailure as exc:
        return JSONResponse(
            status_code=exc.status_code,
            content=validation_error_payload(exc),
        )


@router.post("/api/subject-edits/{edit_id}/apply")
def apply_subject_edit_endpoint(
    edit_id: str,
    body: SubjectEditApplyRequest | None = None,
    db_path: Path = Depends(get_db_path),
) -> Any:
    _require_edit_state(db_path, edit_id)
    payload = body or SubjectEditApplyRequest()
    try:
        return apply_subject_edit(
            db_path,
            edit_id,
            expected_revision=payload.expected_rev,
            review_fingerprint=payload.review_fingerprint,
        )
    except ValidationFailure as exc:
        return JSONResponse(
            status_code=exc.status_code,
            content=validation_error_payload(exc),
        )


@router.post("/api/subject-edits/{edit_id}/discard")
def discard_subject_edit_endpoint(
    edit_id: str,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    _require_edit_state(db_path, edit_id)
    return discard_subject_edit(db_path, edit_id)


@router.get("/api/subject-edits/{edit_id}/diff")
def get_subject_edit_diff(
    edit_id: str,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    state = _require_edit_state(db_path, edit_id)
    return {
        "edit_id": edit_id,
        "subject_id": state.get("subject_id"),
        "revision": state.get("revision"),
        "review_fingerprint": state.get("review_fingerprint"),
        "diff": state.get("diff"),
        "has_changes": bool(state.get("has_changes")),
        "can_apply": bool(state.get("can_apply")),
    }


@router.get("/api/subject-edits/{edit_id}/handoff")
def get_subject_edit_handoff(
    edit_id: str,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    state = _require_edit_state(db_path, edit_id)
    return {
        "edit_id": edit_id,
        "subject_id": state.get("subject_id"),
        "handoff": state.get("handoff"),
    }


subject_edits_router = router

__all__ = ["subject_edits_router"]
