"""HTTP and SSE endpoints for persisted conversational Subject Drafts."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import StreamingResponse

from app.domain.providers import provider_secrets
from app.errors import ApiProblem
from app.features.subject_authoring.builder import (
    research_builder_sources,
    run_builder_turn,
)
from app.features.subject_authoring.drafts import (
    apply_draft_patch,
    apply_research_result,
    create_draft,
    create_subject_from_draft,
    list_draft_states,
    load_draft_state,
    resolve_proposal,
)
from app.routers.common import (
    get_allowed_doc_roots,
    get_db_path,
    make_model_resolver,
    resolve_provider_and_model,
)
from app.runtime.streaming import format_sse, map_stream_error
from app.schemas import (
    SubjectDraftCreateRequest,
    SubjectDraftCreateSubjectRequest,
    SubjectDraftMessageRequest,
    SubjectDraftProposalResolveRequest,
    SubjectDraftResearchRequest,
    SubjectDraftUpdateRequest,
)

SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "X-Accel-Buffering": "no",
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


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
    return {
        **state,
        "thread_id": state.get("thread_id") or state.get("draft_id"),
        "subject": draft.get("subject") or {},
        "topics": draft.get("topics") or [],
        "sources": draft.get("sources") or [],
        "proposal": effective_proposal,
        "assistant_message": assistant_message,
        "created_subject_id": state.get("created_subject_id"),
        "cancelled": False,
        "summary": None,
        "provider_id": provider_id or state.get("provider_id"),
        "model_id": model_id or state.get("model_id"),
        "search_errors": state.get("search_errors") or [],
        "validation_errors": [],
    }


def _interrupt_payload(
    state: dict[str, Any],
    proposal: dict[str, Any] | None,
) -> dict[str, Any]:
    thread_id = state.get("thread_id") or state.get("draft_id")
    draft = state.get("draft") or {}
    return {
        "interrupt_id": proposal.get("id") if proposal else None,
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
            "messages": state.get("messages") or [],
            "conversation": state.get("conversation") or [],
            "grounding_ready": bool(state.get("grounding_ready")),
            "read_sources": state.get("read_sources") or [],
            "search_errors": state.get("search_errors") or [],
            "validation_errors": [],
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
) -> AsyncIterator[str]:
    started = asyncio.get_running_loop().time()
    queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()

    async def on_stage(stage: str, label: str, status: str, detail: str | None = None) -> None:
        payload: dict[str, Any] = {
            "stage": stage,
            "label": label,
            "status": status,
            "timestamp": _now_iso(),
            "thread_id": draft_id,
        }
        if detail is not None:
            payload["detail"] = detail
        await queue.put(("stage", payload))

    async def worker() -> None:
        try:
            result = await run_builder_turn(
                db_path,
                draft_id,
                model_resolver=make_model_resolver(request, db_path),
                provider_id=provider_id,
                model_id=model_id,
                message=body.message_text,
                action=action or body.action,
                use_web_search=body.use_web_search,
                local_paths=body.local_paths,
                http_transport=getattr(request.app.state, "http_transport", None),
                allowed_roots=get_allowed_doc_roots(request) or None,
                on_stage=on_stage,
            )
            await queue.put(("result", result))
        except Exception as exc:  # noqa: BLE001 - mapped to safe SSE error below
            await queue.put(("error", exc))
        finally:
            await queue.put(("__end__", None))

    yield format_sse(
        "stage",
        {
            "stage": "builder",
            "label": "Subject Builder",
            "status": "running",
            "detail": "Preparing the next Builder turn...",
            "timestamp": _now_iso(),
            "thread_id": draft_id,
        },
    )
    task = asyncio.create_task(worker())
    try:
        while True:
            kind, payload = await queue.get()
            if kind == "__end__":
                break
            if kind == "stage":
                yield format_sse("stage", payload)
            elif kind == "error":
                code, message = map_stream_error(payload, secrets=secrets)
                yield format_sse(
                    "error",
                    {"code": code, "message": message, "detail": message},
                )
                yield format_sse(
                    "done",
                    {
                        "thread_id": draft_id,
                        "draft_id": draft_id,
                        "interrupted": False,
                        "aborted": True,
                        "created_subject_id": None,
                    },
                )
                await task
                return
            elif kind == "result":
                state = payload["state"]
                assistant_message = payload.get("assistant_message") or ""
                proposal = payload.get("proposal")
                chunk_size = 180
                for idx in range(0, len(assistant_message), chunk_size):
                    yield format_sse(
                        "token",
                        {
                            "text": assistant_message[idx : idx + chunk_size],
                            "thread_id": draft_id,
                            "draft_id": draft_id,
                        },
                    )
                if proposal is not None:
                    yield format_sse("interrupt", _interrupt_payload(state, proposal))
                yield format_sse(
                    "final",
                    _final_payload(
                        state,
                        provider_id=provider_id,
                        model_id=model_id,
                        assistant_message=assistant_message,
                        proposal=proposal,
                    ),
                )
                duration_ms = int((asyncio.get_running_loop().time() - started) * 1000)
                yield format_sse(
                    "done",
                    {
                        "thread_id": draft_id,
                        "draft_id": draft_id,
                        "interrupted": proposal is not None,
                        "aborted": False,
                        "created_subject_id": state.get("created_subject_id"),
                        "duration_ms": duration_ms,
                    },
                )
    finally:
        if not task.done():
            task.cancel()
            try:
                await task
            except BaseException:
                pass


async def _stream_draft_research(
    request: Request,
    db_path: Path,
    draft_id: str,
    body: SubjectDraftResearchRequest,
) -> AsyncIterator[str]:
    state = load_draft_state(db_path, draft_id)
    if state is None:
        raise ApiProblem(404, "DRAFT_NOT_FOUND", f"Subject Draft '{draft_id}' not found.")
    if state["status"] not in {"draft", "editing"}:
        raise ApiProblem(409, "DRAFT_NOT_EDITABLE", "This Subject Draft is no longer editable.")
    yield format_sse(
        "stage",
        {
            "stage": "research_sources",
            "label": "Researching Grounded Sources",
            "status": "running",
            "detail": "Searching for source material...",
            "timestamp": _now_iso(),
            "thread_id": draft_id,
        },
    )
    research = state.get("research") or {}
    use_web = body.use_web_search
    if use_web is None:
        use_web = bool(research.get("use_web_search", True))
    paths = body.local_paths if body.local_paths is not None else list(research.get("local_paths") or [])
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
    state = apply_research_result(db_path, draft_id, result)
    detail = (
        f"Grounded with {len(state.get('read_sources') or [])} read source(s)."
        if state.get("grounding_ready")
        else "Source grounding incomplete; creation stays blocked until research succeeds."
    )
    yield format_sse(
        "stage",
        {
            "stage": "research_sources",
            "label": "Researching Grounded Sources",
            "status": "done",
            "detail": detail,
            "timestamp": _now_iso(),
            "thread_id": draft_id,
        },
    )
    yield format_sse("final", _final_payload(state))
    yield format_sse(
        "done",
        {
            "thread_id": draft_id,
            "draft_id": draft_id,
            "interrupted": False,
            "aborted": False,
            "created_subject_id": state.get("created_subject_id"),
        },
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

    @router.patch("/{draft_id}")
    def patch_subject_draft(
        draft_id: str,
        body: SubjectDraftUpdateRequest,
        db_path: Path = Depends(get_db_path),
    ) -> dict[str, Any]:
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

    @router.post("/{draft_id}/turn")
    async def stream_subject_draft_turn_alias(
        draft_id: str,
        body: SubjectDraftMessageRequest,
        request: Request,
        db_path: Path = Depends(get_db_path),
    ) -> StreamingResponse:
        return await stream_subject_draft_message(draft_id, body, request, db_path)

    @router.post("/{draft_id}/stream")
    async def stream_subject_draft_existing_alias(
        draft_id: str,
        body: SubjectDraftMessageRequest,
        request: Request,
        db_path: Path = Depends(get_db_path),
    ) -> StreamingResponse:
        return await stream_subject_draft_message(draft_id, body, request, db_path)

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
            http_transport=getattr(request.app.state, "http_transport", None) if request else None,
            allowed_roots=(get_allowed_doc_roots(request) or None) if request else None,
        )
        return apply_research_result(db_path, draft_id, result)

    @router.post("/{draft_id}/research/stream")
    async def research_subject_draft_stream(
        draft_id: str,
        body: SubjectDraftResearchRequest | None,
        request: Request,
        db_path: Path = Depends(get_db_path),
    ) -> StreamingResponse:
        payload = body or SubjectDraftResearchRequest()
        return StreamingResponse(
            _stream_draft_research(request, db_path, draft_id, payload),
            media_type="text/event-stream",
            headers=SSE_HEADERS,
        )

    @router.post("/{draft_id}/proposals/{proposal_id}/accept")
    def accept_subject_draft_proposal(
        draft_id: str,
        proposal_id: str,
        body: SubjectDraftProposalResolveRequest | None = None,
        db_path: Path = Depends(get_db_path),
    ) -> dict[str, Any]:
        payload = body or SubjectDraftProposalResolveRequest()
        value, has_value = payload.resolved_value()
        return resolve_proposal(
            db_path,
            draft_id,
            proposal_id,
            decision="accept",
            expected_revision=payload.expected_rev,
            value=value,
            has_value=has_value,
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
    ) -> dict[str, Any]:
        value, _ = body.resolved_value()
        return resolve_proposal(
            db_path,
            draft_id,
            proposal_id,
            decision="edit",
            expected_revision=body.expected_rev,
            value=value,
            has_value=True,
        )

    @router.patch("/{draft_id}/proposals/{proposal_id}")
    def patch_subject_draft_proposal(
        draft_id: str,
        proposal_id: str,
        body: SubjectDraftProposalResolveRequest,
        db_path: Path = Depends(get_db_path),
    ) -> dict[str, Any]:
        decision = (body.decision or ("accept" if body.resolved_value()[1] else "edit")).strip().lower()
        value, has_value = body.resolved_value()
        return resolve_proposal(
            db_path,
            draft_id,
            proposal_id,
            decision=decision,
            expected_revision=body.expected_rev,
            value=value,
            has_value=has_value and decision not in {"decline", "reject"},
        )

    @router.post("/{draft_id}/resume")
    async def resume_subject_draft_alias(
        draft_id: str,
        body: dict[str, Any],
        db_path: Path = Depends(get_db_path),
    ) -> StreamingResponse:
        state = load_draft_state(db_path, draft_id)
        if state is None:
            raise ApiProblem(404, "DRAFT_NOT_FOUND", f"Subject Draft '{draft_id}' not found.")
        proposal_id = str(body.get("proposal_id") or body.get("interrupt_id") or "").strip()
        if not proposal_id:
            pending = state.get("pending_proposals") or []
            if pending:
                proposal_id = str(pending[-1].get("id") or "")
        value_obj = body.get("value")
        decision = str(body.get("decision") or "").strip().lower()
        resolved_value: Any = None
        has_value = False
        if isinstance(value_obj, dict):
            decision = str(value_obj.get("decision") or decision).strip().lower() or decision
            for key in ("value", "edited_value", "proposed_value"):
                if key in value_obj and value_obj[key] is not None:
                    resolved_value = value_obj[key]
                    has_value = True
                    break
            if not decision:
                decision = "accept" if has_value else "accept"
        elif value_obj is not None and decision in {"accept", "edit"}:
            resolved_value = value_obj
            has_value = True
        if decision in {"approve", "approved", "accept", "accepted"}:
            decision = "accept"
        elif decision in {"reject", "rejected", "decline", "declined"}:
            decision = "decline"
        elif not decision:
            decision = "accept"
        if not proposal_id:
            raise ApiProblem(400, "PROPOSAL_REQUIRED", "No proposal is pending to resume.")
        expected_rev = body.get("expected_revision") if isinstance(body.get("expected_revision"), int) else None
        state = resolve_proposal(
            db_path,
            draft_id,
            proposal_id,
            decision=decision,
            expected_revision=expected_rev,
            value=resolved_value,
            has_value=has_value and decision != "decline",
        )

        async def gen() -> AsyncIterator[str]:
            yield format_sse("final", _final_payload(state))
            yield format_sse(
                "done",
                {
                    "thread_id": draft_id,
                    "draft_id": draft_id,
                    "interrupted": bool(state.get("pending_proposals")),
                    "aborted": False,
                    "created_subject_id": state.get("created_subject_id"),
                },
            )

        return StreamingResponse(gen(), media_type="text/event-stream", headers=SSE_HEADERS)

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
onboarding_drafts_router = build_subject_drafts_router("/api/onboarding/drafts")

__all__ = [
    "build_subject_drafts_router",
    "onboarding_drafts_router",
    "subject_drafts_router",
]
