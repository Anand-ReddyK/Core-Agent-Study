"""Conversational Builder turn runtime for persisted Subject Drafts.

This module is the reusable Builder seam for #46 as well as #45: callers can
provide ``mode="edit"``, an ``existing_subject`` snapshot, and a creation
``handoff``; the same latest-draft prompt, structured single-section proposal
rules, and source-grounding flow apply.
"""

from __future__ import annotations

import asyncio
from contextlib import closing, nullcontext
from functools import partial
import json
import logging
from pathlib import Path
import re
import time
import uuid
from typing import Any, Awaitable, Callable, Mapping, Sequence

import httpx
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from app.db import connect_db, load_json, utc_now_iso
from app.errors import ApiProblem
from app.features.live_study.diagnostics import serialize_prompt_messages
from app.features.subject_authoring.builder_context import (
    build_builder_model_payload,
    read_builder_context,
)
from app.features.subject_authoring.builder_decisions import require_unchanged_decision
from app.features.subject_authoring.drafts import (
    active_citation_source_ids,
    apply_research_result,
    apply_section_value,
    load_draft_state,
    proposal_effective_citation_ids,
    recommendation_evidence_errors,
    resolve_proposal,
    save_assistant_proposal,
    save_edit_repair_state,
    scope_signature,
    unread_citations_for_acceptance,
    update_draft_research_metadata,
    _canonical_json,
)
from app.features.subject_authoring.run_trace import (
    collect_trace_secrets,
    prepare_payload,
    resolve_max_payload_chars,
)
from app.features.subject_authoring.validation import (
    field_error,
    validate_proposal_against_draft,
)
from app.features.subject_authoring.subject_import import (
    normalize_onboarding_draft,
)
from app.policy import DEFAULT_STUDY_CADENCE
from app.progress import BuilderProgressSnapshot
from app.schemas import SubjectDraftDecisionRequest, SubjectDraftProposalResolveRequest
from app.runtime._llm_json import extract_json_payload, extract_text_content, slugify
from app.features.subject_authoring.grounding import (
    read_provenance_maps,
    read_record_for_source,
)
from app.runtime.acquisition import acquire_sources
from app.runtime.chat_graph import ModelResolver
from app.runtime.context_compaction import estimate_messages_tokens
from app.runtime.model_usage import (
    builder_usage_context,
    build_builder_usage_report,
    cache_read_percent,
    extract_usage_from_message,
)
from app.runtime.streaming import emit_progress, emit_thinking, emit_tool_activity, extract_chunk_deltas

logger = logging.getLogger(__name__)

_MAX_BUILDER_FETCH_URLS = 3
_MAX_BUILDER_CONTEXT_READS = 2
_EXCERPT_CHAR_LIMIT = 4_000
# shortcut: coalesce within the local workbench worker; use a shared claim if it gains multiple workers.
_citation_acceptances: dict[
    tuple[asyncio.AbstractEventLoop, Path, str, str, str], asyncio.Task[dict[str, Any]]
] = {}

_BUILDER_SYSTEM_PROMPT = """You are the conversational Subject Builder for a personal CS & skills study workbench.
Guide the learner through one decision at a time. You may answer free-form questions, but each turn proposes at most ONE structured draft section:
- Mission (goal section: why, success looks like observable bullets, constraints, out of scope, plus legacy scheduling fields), milestones, cadence, subject (id/title/description), sources, topic, or subtopic.
For curriculum, propose one Topic or one Subtopic at a time so the learner can inspect the route and prerequisites.
When the learner already has a value (including learner edits or earlier confirmed choices), propose a replacement with a reasoned summary and ask for approval instead of silently overwriting; Mission edits always require explicit confirmation before overwriting.
Use the latest draft values supplied in the payload. The curriculum is an index with previews; missing details are not empty fields. If the learner edited the draft while you were responding, treat their edit as authoritative and reflect it.
Use default Mastery Milestones Base, Comfortable, and Expert when useful; the learner may rename, remove, or add to them.
Prefer sources actually read and supplied in grounding.read_sources. Cite only supplied source ids in source_ids. Never invent source provenance or reasons the learner did not give.
Give each new curriculum recommendation a citation to a Read Source whose excerpt supports it. Declined, stale, and superseded recommendations are history.

If you need exact values missing from the summary, return ONLY {"read_context":{"section":"...","id":"..."}} instead of a reply or proposal. Read a topic, subtopic, source, or displayed proposal by exact id; omit id for draft, research, existing_subject, or handoff. Prefer the smallest matching section. You can make up to two reads per turn. Use context_read_result and the current revision in your next reply; historical proposals and research candidates are not active evidence.
Use latest_decision as prior learner guidance. Only proposal_decision calls for continuing a just-recorded decision.

Return ONLY one JSON object (no prose outside JSON) matching:
{
  "message": "Short conversational reply to the learner.",
  "proposal": null | {
    "section": "goal|milestones|cadence|subject|sources|topic|subtopic",
    "summary": "One-sentence summary of what is being proposed and why (only reasons actually supported by the conversation/sources).",
    "rationale": "Optional actual reason/reasons given; omit or leave empty if none.",
    "source_ids": ["SOURCE-ID"],
    "topic_id": "optional parent topic id for a subtopic proposal",
    "value": {
      "goal": {"why": "...", "success_looks_like": ["Observable outcome the learner can demonstrate"], "constraints": ["Time or scope constraint"], "out_of_scope": ["Explicitly excluded area"], "purpose": "...", "urgency": "low|medium|high", "target_depth": "practical|deep", "target_date": null, "coaching_profile": ""},
      "milestones": [{"id": "slug", "label": "Label", "description": "...", "default_level": 2.0}],
      "cadence": {"frequency": "daily|weekly|...", "target_session_minutes": __TARGET_SESSION_MINUTES__, "sessions_per_week": __SESSIONS_PER_WEEK__, "days_between_nudges": __DAYS_BETWEEN_NUDGES__, "preferred_days": []},
      "subject": {"id": "lowercase-slug", "title": "Human Title", "description": "..."},
      "sources": [{"id": "SRC-ID", "title": "Title", "url": "https://...", "authority_type": "reference", "evidence_quality": "reference"}],
      "topic": {"id": "<subject-id>.<topic-slug>", "title": "Topic Title", "description": "...", "order_index": 0, "subtopics": []},
      "subtopic": {"id": "<topic-id>.<subtopic-slug>", "title": "Subtopic Title", "description": "...", "tier": "core", "outcomes": {"o1": "Learner can explain ... and verify ..."}, "prerequisites": [], "source_ids": ["SRC-ID"]}
    }
  }
}
Rules:
- Propose at most one section per turn. If the learner only asked a question, return proposal: null and answer.
- Keep Topic, Subtopic, and Prerequisite IDs scoped to this Subject; no cycles or external references.
- Every subtopic source_id must refer to a source in the draft or proposed sources.
- When proposing Study Cadence, ask about and include sessions_per_week.
- Topic proposals that only update Topic metadata (id/title/description/order_index) must omit `subtopics` or set it to null so existing children are preserved. Never send `subtopics` as an array of Subtopic ID strings; include complete Subtopic objects only when intentionally adding, updating, or removing children.
- Use the existing `outcomes` map for Intended Outcomes. Every NEW subtopic must include at least one nonempty, descriptive and verifiable Intended Outcome stating what the learner should be able to do or understand. Do not add a separate "Done When" or completion-criteria field; Mastery Milestones remain the measurable thresholds.
- When a proposal materially changes Subject-wide scope (for example Subject Goal, description, or target depth), explicitly review the Intended Outcomes of only the affected subtopics and explain that review in the proposal summary/rationale if outcomes should change. Do not add outcomes as blanket backfill for a rename, reorder, move, repair, or unchanged legacy subtopic; existing legacy subtopics with empty outcomes remain usable until materially affected.
- If a pending proposal is already present, answer the learner's discussion question with proposal: null; never replace, supersede, or apply the pending proposal.
- On `proposal_decision`, continue the original objective using the remaining tasks and feedback. Accept already applied the displayed value; feedback guides the next step only. Request changes left the draft unchanged and calls for a revised proposal. Decline left the draft unchanged; do not repeat it. If a discussion message would modify the pending proposal, ask the learner to use Request changes. If there is no remaining work, explain the current draft result and stop without proposing another change. Never claim that a draft decision changed the live Subject.
- If you receive a tool-style `validation_feedback` result, fix every structured error against the current draft and return the complete JSON object again. Validation errors are objective requirements; do not repeat malformed arrays such as string Subtopic IDs.
""".replace(
    "__TARGET_SESSION_MINUTES__",
    str(DEFAULT_STUDY_CADENCE["target_session_minutes"]),
).replace(
    "__SESSIONS_PER_WEEK__",
    str(DEFAULT_STUDY_CADENCE["sessions_per_week"]),
).replace(
    "__DAYS_BETWEEN_NUDGES__",
    str(DEFAULT_STUDY_CADENCE["days_between_nudges"]),
)

_EDIT_BUILDER_INSTRUCTIONS = """
You are editing an existing Subject. Start from the live configuration and creation handoff supplied in the payload.
Preserve the Subject ID, learning history, notes, evidence, Knowledge Packs, and source links. Removed studied Subtopics are archived rather than hard-deleted; do not claim they will erase history.
Archived subtopics are historical records, not active curriculum; preserve them and do not treat them as live proposals.
Metadata-only Topic edits must omit `subtopics` (or set it to null) so existing child Subtopics are preserved; never send Subtopic ID strings or a partial Subtopic array. Send full Subtopic objects only for deliberate child changes.
Purely organizational edits (renaming, reordering, moving, removing/archiving, Study Cadence, Mastery Milestones, or goal wording) do not require new external research and must not trigger blanket outcomes backfill. Existing legacy subtopics with empty outcomes stay usable when unchanged.
Every NEW Subtopic must include nonempty `outcomes` (Intended Outcomes) describing what the learner should be able to do or understand; do not add a separate Done When or completion field.
For subject-wide material scope changes (Subject Goal, description, target depth), explicitly review the Intended Outcomes only of affected subtopics and explain in the summary/rationale which affected outcomes should change or why they remain valid. Do not rewrite unrelated legacy subtopics.
Before proposing material factual additions (new Topic/Subtopic content or new Sources), use the supplied read source excerpts, cite only supplied source_ids, and never invent provenance.
Use the handoff for the original intent, reasons actually given, sources behind accepted choices, and the dated applied-edit summaries/durable decisions; the latest explicit learner instruction wins.
Use the latest draft values supplied in the payload; if the learner edited the draft while you were responding, treat their edit as authoritative.
If a proposal is already pending, answer discussion questions without proposing changes (proposal: null) and never replace, supersede, or auto-apply the pending decision.
If the payload carries `validation_feedback`, fix every structured field error and return the complete JSON object again; never repeat a malformed child array.
"""


def _proposal_is_grounded(proposal: Mapping[str, Any], state: Mapping[str, Any]) -> bool:
    if not bool(state.get("grounding_ready")):
        return False
    cited = set(proposal_effective_citation_ids(proposal))
    if not cited:
        return bool(state.get("read_sources"))
    draft = state.get("draft") or {}
    sources_by_id = {
        str(src.get("id") or "").strip(): src
        for src in draft.get("sources") or []
        if isinstance(src, Mapping) and src.get("id")
    }
    read_by_id, read_by_url = read_provenance_maps(state.get("read_sources") or [])
    for sid in cited:
        source = sources_by_id.get(sid)
        if source is not None:
            if read_record_for_source(source, read_by_id, read_by_url) is None:
                return False
            continue
        if sid not in read_by_id:
            return False
    return True


def message_requests_material_research(message: str | None, action: str | None) -> bool:
    """Classify edit-turn intent so organizational edits skip external search."""
    if (action or "").strip().lower() in {"research", "retry_research"}:
        return True
    if not message:
        return False
    text = message.lower()
    organizational = re.search(
        r"\b(rename|reword|reorder|re-order|move|remove|delete|archive|drop|merge|split|"
        r"clean\s*up|simplify|clarify|reorganize|change\s+(?:the\s+)?(?:title|name|goal|"
        r"description|cadence|milestones?|frequency)|update\s+(?:the\s+)?(?:title|name|goal|"
        r"description|cadence|milestones?|frequency))\b",
        text,
    )
    if organizational:
        return False
    return bool(
        re.search(
            r"\b(add|new|include|introduce|cover|expand|research|source|sources|"
            r"topic|topics|subtopic|subtopics|material|curriculum|teach)\b",
            text,
        )
    )


def proposal_requires_material_research(
    proposal: Mapping[str, Any] | None,
    draft: Mapping[str, Any],
) -> bool:
    """Detect proposals that add new curriculum/source material requiring fresh grounding."""
    if not isinstance(proposal, Mapping):
        return False
    section = str(proposal.get("section") or "").strip().lower()
    value = proposal.get("value")
    if section == "sources":
        return True
    existing_topics = {
        str(topic.get("id") or "")
        for topic in draft.get("topics") or []
        if isinstance(topic, Mapping)
    }
    existing_subs = {
        str(sub.get("id") or "")
        for topic in draft.get("topics") or []
        if isinstance(topic, Mapping)
        for sub in topic.get("subtopics") or []
        if isinstance(sub, Mapping) and not sub.get("archived")
    }
    if section == "topic":
        items = value if isinstance(value, list) else [value]
        for item in items:
            if not isinstance(item, Mapping):
                continue
            tid = str(item.get("id") or "").strip()
            if tid and tid not in existing_topics:
                return True
            for sub in item.get("subtopics") or []:
                if isinstance(sub, Mapping):
                    sid = str(sub.get("id") or "").strip()
                    if sid and sid not in existing_subs:
                        return True
        return False
    elif section == "subtopic":
        items = value if isinstance(value, list) else [value]
        for item in items:
            if isinstance(item, Mapping):
                sid = str(item.get("id") or "").strip()
                if sid and sid not in existing_subs:
                    return True
        return False
    return False


def proposal_research_hint(proposal: Mapping[str, Any] | None, message: str | None) -> str:
    parts = [message or ""]
    if isinstance(proposal, Mapping):
        value = proposal.get("value")
        items = value if isinstance(value, list) else [value]
        for item in items:
            if isinstance(item, Mapping):
                for key in ("title", "name", "id"):
                    candidate = str(item.get(key) or "").strip()
                    if candidate:
                        parts.append(candidate)
                        break
    return " ".join(part for part in parts if part.strip())[:240]


def _build_query(draft: Mapping[str, Any], hint: str) -> str:
    subject = draft.get("subject") or {}
    goal = subject.get("goal") or {}
    parts: list[str] = []
    for candidate in (
        hint,
        str(subject.get("title") or ""),
        str(subject.get("description") or ""),
        str(goal.get("purpose") or goal.get("why") or ""),
    ):
        cleaned = candidate.strip()
        if cleaned and cleaned.lower() not in " ".join(parts).lower():
            parts.append(cleaned)
    parts.append("official documentation syllabus reference")
    return " ".join(p for p in parts if p)[:240]


def _source_slug(title: str, idx: int) -> str:
    return f"WEB-{slugify(title, str(idx + 1), max_len=32).upper()}"


def _dedupe_research_sources(
    *groups: Sequence[Mapping[str, Any]] | None,
) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_urls: set[str] = set()
    for group in groups:
        for raw in group or []:
            if not isinstance(raw, Mapping):
                continue
            source = dict(raw)
            sid = str(source.get("id") or "").strip()
            url = str(source.get("url") or "").strip()
            if (sid and sid in seen_ids) or (url and url in seen_urls):
                continue
            merged.append(source)
            if sid:
                seen_ids.add(sid)
            if url:
                seen_urls.add(url)
    return merged


def builder_research_seed_sources(state: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Combine current draft sources with internal research candidates for retries."""
    draft = state.get("draft") or {}
    research = state.get("research") or {}
    return _dedupe_research_sources(
        draft.get("sources") if isinstance(draft, Mapping) else [],
        research.get("search_sources") if isinstance(research, Mapping) else [],
    )


def builder_research_priority_ids(state: Mapping[str, Any]) -> list[str]:
    """Order unresolved active citations first, then other unread retry candidates."""
    research = state.get("research") or {}
    seed_sources = builder_research_seed_sources(state)
    seed_by_id = {
        str(src.get("id") or "").strip(): src
        for src in seed_sources
        if str(src.get("id") or "").strip()
    }
    read_by_id, read_by_url = read_provenance_maps(research.get("read_sources") or [])

    def is_read(source: Mapping[str, Any]) -> bool:
        return read_record_for_source(source, read_by_id, read_by_url) is not None

    draft = state.get("draft") or {}
    cited_ids = active_citation_source_ids(
        draft, state.get("proposals") or []
    )

    priority: list[str] = []
    seen: set[str] = set()

    def consider(sid: str) -> None:
        source = seed_by_id.get(sid)
        if source is None or sid in seen or is_read(source):
            return
        seen.add(sid)
        priority.append(sid)

    for sid in cited_ids:
        consider(sid)
    for source in seed_sources:
        sid = str(source.get("id") or "").strip()
        if sid:
            consider(sid)
    return priority


async def research_builder_sources(
    draft: Mapping[str, Any],
    *,
    db_path: Path,
    query_hint: str = "",
    use_web_search: bool = True,
    local_paths: Sequence[str] | None = None,
    candidate_sources: Sequence[Mapping[str, Any]] | None = None,
    priority_source_ids: Sequence[str] | None = None,
    http_transport: httpx.AsyncBaseTransport | None = None,
    allowed_roots: Sequence[str | Path] | None = None,
    on_tool_activity: Callable[..., Awaitable[None]] | None = None,
) -> dict[str, Any]:
    """Run Builder acquisition using the shared search, local, fetch, and read pipeline."""
    query = _build_query(draft, query_hint)
    draft_sources = [
        dict(src)
        for src in (draft.get("sources") or [])
        if isinstance(src, Mapping) and str(src.get("id") or "").strip()
    ]
    seed_sources = _dedupe_research_sources(draft_sources, candidate_sources)
    acquired = await acquire_sources(
        db_path=db_path,
        query=query,
        use_web_search=use_web_search,
        local_paths=local_paths,
        seed_sources=seed_sources,
        priority_source_ids=priority_source_ids or (),
        source_id_prefix="WEB-",
        max_search_results=5,
        max_fetch_urls=_MAX_BUILDER_FETCH_URLS,
        excerpt_chars=_EXCERPT_CHAR_LIMIT,
        http_transport=http_transport,
        allowed_roots=allowed_roots,
        on_tool_activity=on_tool_activity,
    )
    return {
        "query": query,
        "scope_signature": scope_signature(draft),
        "search_sources": acquired["sources"],
        "read_sources": acquired["read_sources"],
        "search_errors": acquired["search_errors"],
        "search_primary_ok": acquired["search_primary_ok"],
        "grounding_ready": acquired["grounding_ready"],
        "local_paths": list(local_paths or []),
        "use_web_search": bool(use_web_search),
        "search_attempted": acquired["search_attempted"],
        "provider": acquired["provider"],
        "used_fallback": acquired["used_fallback"],
    }


async def attempt_proposal_citation_reads(
    db_path: Path,
    draft_id: str,
    proposal_id: str,
    *,
    expected_revision: int | None = None,
    expected_proposal_revision: int | None = None,
    value: Any = None,
    has_value: bool = False,
    source_ids: Sequence[str] | None = None,
    has_source_ids: bool = False,
    http_transport: httpx.AsyncBaseTransport | None = None,
    allowed_roots: Sequence[str | Path] | None = None,
) -> dict[str, Any] | None:
    """Attempt real reads for unresolved active citations before proposal acceptance."""
    unread = unread_citations_for_acceptance(
        db_path,
        draft_id,
        proposal_id,
        expected_revision=expected_revision,
        expected_proposal_revision=expected_proposal_revision,
        value=value,
        has_value=has_value,
        source_ids=source_ids,
        has_source_ids=has_source_ids,
    )
    if not unread:
        return None
    acquired = await acquire_sources(
        db_path=db_path,
        query=None,
        use_web_search=False,
        local_paths=[],
        seed_sources=unread,
        priority_source_ids=[
            str(src.get("id") or "").strip() for src in unread if src.get("id")
        ],
        source_id_prefix="WEB-",
        max_search_results=1,
        max_fetch_urls=_MAX_BUILDER_FETCH_URLS,
        excerpt_chars=_EXCERPT_CHAR_LIMIT,
        http_transport=http_transport,
        allowed_roots=allowed_roots,
    )
    if not acquired.get("read_sources"):
        return None
    return acquired


async def accept_proposal_with_citation_reads(
    db_path: Path,
    draft_id: str,
    proposal_id: str,
    *,
    expected_revision: int | None,
    expected_proposal_revision: int | None,
    value: Any,
    has_value: bool,
    source_ids: Sequence[str] | None,
    has_source_ids: bool,
    http_transport: httpx.AsyncBaseTransport | None,
    allowed_roots: Sequence[str | Path] | None,
    continuation_request: Mapping[str, Any],
) -> dict[str, Any]:
    choice = _canonical_json([expected_proposal_revision, continuation_request])
    key = (asyncio.get_running_loop(), db_path.resolve(), draft_id, proposal_id, choice)

    async def read_and_accept() -> dict[str, Any]:
        read_result = await attempt_proposal_citation_reads(
            db_path, draft_id, proposal_id,
            expected_revision=expected_revision,
            expected_proposal_revision=expected_proposal_revision,
            value=value, has_value=has_value, source_ids=source_ids, has_source_ids=has_source_ids,
            http_transport=http_transport, allowed_roots=allowed_roots,
        )
        return resolve_proposal(
            db_path, draft_id, proposal_id, decision="accept",
            expected_revision=expected_revision, expected_proposal_revision=expected_proposal_revision,
            value=value, has_value=has_value,
            source_ids=source_ids, has_source_ids=has_source_ids,
            read_result=read_result, continuation_request=continuation_request,
        )

    def observe_result(task: asyncio.Task[dict[str, Any]]) -> None:
        # The operation may finish after both HTTP waiters disconnect.
        if _citation_acceptances.get(key) is task:
            del _citation_acceptances[key]
        if not task.cancelled():
            task.exception()

    task = _citation_acceptances.get(key)
    if task is None or task.done():
        task = asyncio.create_task(read_and_accept())
        _citation_acceptances[key] = task
        task.add_done_callback(observe_result)
    return await asyncio.shield(task)


async def record_builder_decision(
    db_path: Path,
    draft_id: str,
    proposal_id: str,
    body: SubjectDraftDecisionRequest | SubjectDraftProposalResolveRequest,
    *,
    legacy_action: str | None = None,
    http_transport: httpx.AsyncBaseTransport | None = None,
    allowed_roots: Sequence[str | Path] | None = None,
) -> dict[str, Any]:
    if isinstance(body, SubjectDraftDecisionRequest):
        decision = body.decision
        revision = body.revision
        proposal_revision = body.proposal_revision
        feedback = body.feedback
        value, has_value = body.value, "value" in body.model_fields_set
        source_ids, has_source_ids = body.source_ids, "source_ids" in body.model_fields_set
    else:
        assert legacy_action is not None
        decision = legacy_action
        revision = body.expected_rev
        # An unversioned legacy request can only refer to the original value.
        proposal_revision = body.proposal_revision
        feedback = body.feedback if body.feedback is not None else (body.reason or "")[:4000]
        value, has_value = body.resolved_value()
        source_ids, has_source_ids = body.resolved_source_ids()
        if decision == "decline":
            value, has_value, source_ids, has_source_ids = None, False, None, False
    choice = dict(
        expected_revision=revision, expected_proposal_revision=proposal_revision,
        value=value, has_value=has_value,
        source_ids=source_ids, has_source_ids=has_source_ids,
    )
    if decision == "edit":
        return resolve_proposal(
            db_path, draft_id, proposal_id, decision=decision,
            **choice,
        )
    if decision != "accept" and (has_value or has_source_ids):
        raise ApiProblem(400, "INVALID_DECISION", "Use feedback to describe changes to an unaccepted proposal.")
    # Preserve the receipt's original wire shape for replay across upgrades.
    request = body.model_dump(exclude_unset=True) if isinstance(body, SubjectDraftDecisionRequest) else {
        "decision": decision, "proposal_revision": proposal_revision or 1,
        **({"revision": revision} if revision is not None else {}),
        **({"feedback": feedback} if feedback or "feedback" in body.model_fields_set else {}),
        **({"value": value} if has_value else {}),
        **({"source_ids": source_ids} if has_source_ids else {}),
    }
    if decision == "accept":
        return await accept_proposal_with_citation_reads(
            db_path, draft_id, proposal_id, http_transport=http_transport,
            allowed_roots=allowed_roots, continuation_request=request, **choice,
        )
    return resolve_proposal(
        db_path, draft_id, proposal_id, decision=decision, continuation_request=request, **choice,
    )


def _extract_builder_response_parts(
    raw_text: str,
    parsed: Any,
) -> tuple[str, Mapping[str, Any] | None, list[dict[str, str]]]:
    if not isinstance(parsed, Mapping):
        cleaned = raw_text.strip()
        return (
            cleaned or "I could not structure the next draft step. Ask again or describe the change you want.",
            None,
            [],
        )
    issues: list[dict[str, str]] = []
    message = ""
    for key in ("message", "assistant_message", "reply", "text", "content"):
        value = parsed.get(key)
        if isinstance(value, str) and value.strip():
            message = value.strip()
            break
    raw_proposal: Mapping[str, Any] | None = None
    invalid_proposal_field = False
    for key in ("proposal", "proposed_change", "change", "suggestion"):
        if key not in parsed:
            continue
        candidate = parsed.get(key)
        if isinstance(candidate, Mapping):
            raw_proposal = candidate
            break
        if candidate is not None:
            issues.append(
                field_error(
                    "INVALID_PROPOSAL",
                    "proposal",
                    f"`{key}` must be a JSON object or null; received {type(candidate).__name__}.",
                )
            )
            invalid_proposal_field = True
            break
    if raw_proposal is None and not invalid_proposal_field:
        if parsed.get("section") is not None and (
            "value" in parsed or "proposed_value" in parsed or "new_value" in parsed
        ):
            raw_proposal = parsed
        else:
            for key in (
                "goal",
                "milestones",
                "cadence",
                "subject",
                "sources",
                "source",
                "topic",
                "topics",
                "subtopic",
                "subtopics",
                "subject_title",
                "title",
                "description",
                "curriculum",
            ):
                if key in parsed and parsed[key] is not None:
                    raw_proposal = {
                        "section": key,
                        "value": parsed.get(key),
                        "summary": parsed.get("summary")
                        or parsed.get("proposal_summary")
                        or "",
                        "rationale": parsed.get("rationale")
                        or parsed.get("reason")
                        or "",
                        "source_ids": parsed.get("source_ids") or [],
                    }
                    break
            if raw_proposal is None and isinstance(parsed.get("subject"), Mapping):
                raw_proposal = {
                    "section": "subject",
                    "value": parsed.get("subject"),
                }
    if not message:
        if raw_proposal is not None:
            message = "Here is the next proposed update to review."
        else:
            message = "I have updated the conversation without changing the draft."
    return message, raw_proposal, issues


def _proposal_normalize_issue(
    raw_proposal: Mapping[str, Any],
) -> list[dict[str, str]]:
    section_raw = str(
        raw_proposal.get("section")
        or raw_proposal.get("field")
        or raw_proposal.get("kind")
        or raw_proposal.get("target")
        or ""
    ).strip().lower()
    section_map = {"topics": "topic", "subtopics": "subtopic", "curriculum": "topic"}
    section = section_map.get(section_raw, section_raw)
    value: Any = None
    if "value" in raw_proposal:
        value = raw_proposal.get("value")
    else:
        for key in ("proposed_value", "new_value", "proposed", "after", "draft_value"):
            if key in raw_proposal:
                value = raw_proposal.get(key)
                break
    if section in {"topic", "subtopic"}:
        if isinstance(value, list) and len(value) > 1:
            return [
                field_error(
                    "CURRICULUM_PROPOSAL_TOO_LARGE",
                    "proposal.value",
                    "Curriculum proposals must add or update one Topic or Subtopic at a time.",
                )
            ]
        if isinstance(value, Mapping) and isinstance(value.get("topics"), list) and len(value["topics"]) > 1:
            return [
                field_error(
                    "CURRICULUM_PROPOSAL_TOO_LARGE",
                    "proposal.value",
                    "Curriculum proposals must add or update one Topic or Subtopic at a time.",
                )
            ]
    if not section or section not in {
        "goal",
        "milestones",
        "cadence",
        "subject",
        "sources",
        "topic",
        "subtopic",
    }:
        return [
            field_error(
                "INVALID_PROPOSAL_SECTION",
                "proposal.section",
                "Proposal `section` must be one of: goal, milestones, cadence, subject, sources, topic, subtopic.",
            )
        ]
    if value is None:
        return [
            field_error(
                "INVALID_PROPOSAL_VALUE",
                "proposal.value",
                "A proposal must include a non-null `value`.",
            )
        ]
    return [
        field_error(
            "INVALID_PROPOSAL",
            "proposal",
            "The model returned a proposal that could not be normalized into one structured draft section.",
        )
    ]


def _parse_builder_response_for_turn(
    raw_text: str,
    parsed: Any,
    state: Mapping[str, Any],
) -> tuple[str, Mapping[str, Any] | None, dict[str, Any] | None, list[dict[str, str]]]:
    message, raw_proposal, issues = _extract_builder_response_parts(raw_text, parsed)
    if issues:
        return message, raw_proposal, None, issues
    proposal: dict[str, Any] | None = None
    if raw_proposal is not None:
        proposal = normalize_proposal(raw_proposal, state.get("draft") or {})
        if proposal is None:
            issues = _proposal_normalize_issue(raw_proposal)
    return message, raw_proposal, proposal, issues


def parse_builder_response(
    raw_text: str,
    state: Mapping[str, Any],
) -> tuple[str, dict[str, Any] | None]:
    """Parse one model reply into an assistant message and at most one proposal."""
    parsed = extract_json_payload(raw_text, expect_dict=True)
    message, _raw_proposal, proposal, issues = _parse_builder_response_for_turn(raw_text, parsed, state)
    if issues:
        return message, None
    return message, proposal

def normalize_proposal(
    raw: Mapping[str, Any],
    draft: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    section_raw = str(
        raw.get("section")
        or raw.get("field")
        or raw.get("kind")
        or raw.get("target")
        or ""
    ).strip().lower()
    value: Any = None
    if "value" in raw:
        value = raw.get("value")
    else:
        for key in ("proposed_value", "new_value", "proposed", "after", "draft_value"):
            if key in raw:
                value = raw.get(key)
                break
    forced_field: str | None = None
    section_map = {
        "goal": "goal",
        "goals": "goal",
        "subject_goal": "goal",
        "milestones": "milestones",
        "milestone": "milestones",
        "mastery_milestones": "milestones",
        "cadence": "cadence",
        "study_cadence": "cadence",
        "subject": "subject",
        "metadata": "subject",
        "subject_metadata": "subject",
        "title": "subject",
        "subject_title": "subject",
        "description": "subject",
        "subject_description": "subject",
        "id": "subject",
        "subject_id": "subject",
        "source": "sources",
        "sources": "sources",
        "topic": "topic",
        "topics": "topic",
        "curriculum": "topic",
        "subtopic": "subtopic",
        "subtopics": "subtopic",
    }
    if section_raw in {"title", "subject_title"}:
        forced_field = "title"
    elif section_raw in {"description", "subject_description"}:
        forced_field = "description"
    elif section_raw in {"id", "subject_id"}:
        forced_field = "id"
    section = section_map.get(section_raw, section_raw)
    if not section and isinstance(raw.get("subject"), Mapping):
        section = "subject"
    if not section:
        return None
    if value is None:
        for key in (section_raw, section, "subject", "sources", "topics"):
            if key and key in raw and key not in {
                "section",
                "field",
                "kind",
                "target",
                "summary",
                "rationale",
                "reason",
                "source_ids",
                "message",
            }:
                candidate = raw.get(key)
                if candidate is not None:
                    value = candidate
                    break
    if section == "curriculum":
        section = "topic"
    if section == "topics":
        section = "topic"
    if section == "subtopics":
        section = "subtopic"
    if section == "topic" and isinstance(value, Mapping) and isinstance(value.get("topics"), list):
        value = value.get("topics")
    if forced_field is not None and section == "subject":
        if isinstance(value, Mapping):
            value = {forced_field: value.get(forced_field, value)} if forced_field in value else {forced_field: value}
        else:
            value = {forced_field: value}
    if section == "goal" and value is None and isinstance(raw.get("goal"), Mapping):
        value = raw.get("goal")
    if value is None:
        return None
    summary = ""
    for key in ("summary", "proposal_summary", "headline"):
        candidate = raw.get(key)
        if isinstance(candidate, str) and candidate.strip():
            summary = candidate.strip()
            break
    rationale = ""
    for key in ("rationale", "reason", "why"):
        candidate = raw.get(key)
        if isinstance(candidate, str) and candidate.strip():
            rationale = candidate.strip()
            break
    if not summary and rationale:
        summary = rationale
    if not summary:
        summary = f"Proposed update to {section}."
    source_ids: list[str] = []
    raw_sources = raw.get("source_ids")
    if isinstance(raw_sources, list):
        for item in raw_sources:
            if isinstance(item, str) and item.strip():
                source_ids.append(item.strip())
            elif isinstance(item, Mapping):
                sid = item.get("id") or item.get("source_id")
                if sid:
                    source_ids.append(str(sid))
    elif isinstance(raw_sources, str) and raw_sources.strip():
        source_ids = [raw_sources.strip()]
    elif raw.get("source_id"):
        source_ids = [str(raw.get("source_id")).strip()]
    topic_id = raw.get("topic_id")
    if topic_id is None and isinstance(value, Mapping):
        topic_id = value.get("topic_id")
    target_id = raw.get("target_id")
    if target_id is None and isinstance(value, Mapping) and value.get("id"):
        target_id = value.get("id")
    if section in {"topic", "subtopic"}:
        if isinstance(value, list) and len(value) > 1:
            return None
        if isinstance(value, Mapping) and isinstance(value.get("topics"), list) and len(value["topics"]) > 1:
            return None
    return {
        "section": section,
        "value": value,
        "field_key": raw.get("field_key") or "",
        "topic_id": str(topic_id) if topic_id else None,
        "target_id": str(target_id) if target_id else None,
        "summary": summary,
        "rationale": rationale,
        "source_ids": source_ids,
    }


def _trace_usage_payload(usage: Any) -> dict[str, Any]:
    return {
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "cached_input_tokens": usage.cached_input_tokens,
        "total_tokens": usage.total_tokens,
        "cache_read_percent": cache_read_percent(
            usage.input_tokens, usage.cached_input_tokens
        ),
    }


def _extract_builder_reasoning(response: Any, raw_text: str) -> str | None:
    try:
        _text, thinking = extract_chunk_deltas(response)
    except Exception:
        thinking = ""
    if not thinking and raw_text:
        matches = re.findall(r"<think>(.*?)</think>", raw_text, flags=re.IGNORECASE | re.DOTALL)
        if matches:
            thinking = "".join(matches)
    return thinking or None


async def run_builder_turn(
    db_path: Path,
    draft_id: str,
    *,
    model_resolver: ModelResolver,
    provider_id: str,
    model_id: str,
    message: str | None = None,
    action: str | None = None,
    use_web_search: bool | None = None,
    local_paths: Sequence[str] | None = None,
    http_transport: httpx.AsyncBaseTransport | None = None,
    allowed_roots: Sequence[str | Path] | None = None,
    mode: str = "create",
    existing_subject: Mapping[str, Any] | None = None,
    handoff: Mapping[str, Any] | None = None,
    on_stage: Callable[..., Awaitable[None]] | None = None,
    run_trace: Any | None = None,
    run_id: str | None = None,
    decision: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Run one conversational Builder turn using the latest persisted draft."""
    resolved_run_id = run_id or getattr(run_trace, "run_id", None)
    trace_secrets = tuple(getattr(run_trace, "secrets", ()) or ())
    if not trace_secrets:
        trace_secrets = collect_trace_secrets(db_path)
    trace_max_chars = resolve_max_payload_chars(
        getattr(run_trace, "max_payload_chars", None) if run_trace is not None else None
    )
    turn_started_mono = time.monotonic()
    trace_stages: list[dict[str, Any]] = []
    trace_stage_index: dict[str, int] = {}
    trace_thinking_parts: list[str] = []
    trace_tool_order: list[str] = []
    trace_tool_calls: dict[str, dict[str, Any]] = {}
    thinking_emitted = False

    def prepare_normal_trace(value: Any) -> Any:
        prepared, _flag = prepare_payload(
            value,
            secrets=trace_secrets,
            max_chars=trace_max_chars,
        )
        return prepared

    async def trace_record(kind: str, name: str, **kwargs: Any) -> Any:
        if run_trace is None:
            return None
        try:
            return await run_trace.record_event(kind, name, **kwargs)
        except Exception:
            logger.warning("Builder trace record failed for %s/%s", kind, name, exc_info=True)
            return None

    async def trace_update(event_id: str | None, **kwargs: Any) -> Any:
        if run_trace is None or not event_id:
            return None
        try:
            return await run_trace.update_event(event_id, **kwargs)
        except Exception:
            logger.warning("Builder trace update failed for %s", event_id, exc_info=True)
            return None

    async def trace_start(kind: str, name: str, **kwargs: Any) -> Any:
        if run_trace is None:
            return None
        try:
            return await run_trace.start_event(kind, name, **kwargs)
        except Exception:
            logger.warning("Builder trace start failed for %s/%s", kind, name, exc_info=True)
            return None

    async def stage(stage_name: str, label: str, status: str, detail: str | None = None) -> None:
        stage_record: dict[str, Any] = {
            "stage": stage_name,
            "label": label,
            "status": status,
            "timestamp": utc_now_iso(),
        }
        if detail is not None:
            stage_record["detail"] = detail
        if stage_name in trace_stage_index:
            trace_stages[trace_stage_index[stage_name]] = stage_record
        else:
            trace_stage_index[stage_name] = len(trace_stages)
            trace_stages.append(stage_record)
        if on_stage is not None:
            await on_stage(stage_name, label, status, detail)

    async def record_thinking(reasoning: str | None) -> None:
        nonlocal thinking_emitted
        if not reasoning or not reasoning.strip():
            return
        safe_reasoning = prepare_normal_trace(reasoning)
        if not isinstance(safe_reasoning, str):
            safe_reasoning = str(safe_reasoning or "")
        trace_thinking_parts.append(safe_reasoning)
        prefix = "\n\n" if thinking_emitted else ""
        thinking_emitted = True
        live_text = prepare_normal_trace(f"{prefix}{safe_reasoning}")
        try:
            await emit_thinking(
                live_text if isinstance(live_text, str) else f"{prefix}{safe_reasoning}"
            )
        except Exception:
            logger.warning("Builder thinking frame emission failed", exc_info=True)

    async def publish_progress(state: Mapping[str, Any]) -> None:
        if progress := state.get("progress"):
            await emit_progress(BuilderProgressSnapshot.model_validate(progress))

    await stage(
        "builder",
        "Subject Builder",
        "running",
        "Preparing the next Builder turn...",
    )

    state = load_draft_state(db_path, draft_id)
    if state is None:
        raise ApiProblem(404, "DRAFT_NOT_FOUND", f"Subject Draft '{draft_id}' not found.")
    if state["status"] not in {"draft", "editing"}:
        raise ApiProblem(409, "DRAFT_NOT_EDITABLE", "This Subject Draft is no longer editable.")
    if state.get("continuation") and decision is None:
        raise ApiProblem(409, "CONTINUATION_PENDING", "Resume the recorded proposal decision first.")
    expected_decision = (state["latest_decision"] or {}).get("proposal_id")
    verify_turn = partial(require_unchanged_decision, draft_id=draft_id, expected_decision=expected_decision)

    is_edit = state.get("mode") == "edit" or state["status"] == "editing"
    if is_edit:
        mode = "edit"
        if existing_subject is None:
            existing_subject = state.get("base_draft") or state.get("draft")
        if handoff is None:
            handoff = state.get("handoff")

    action_clean = (action or "").strip().lower()
    force_research = action_clean in {"retry_research", "research"}
    force_model = action_clean in {"regenerate", "regenerate_proposal"}
    has_pending = bool(state.get("pending_proposals"))
    if is_edit and has_pending and (force_research or force_model):
        raise ApiProblem(
            409,
            "PENDING_PROPOSAL_DECISION_REQUIRED",
            "Resolve the pending proposal (accept, edit, or decline) before generating new changes or research.",
        )
    clean_message = (message or "").strip() or None
    pending_message = None
    if decision is not None:
        clean_message = str(decision.get("feedback") or "").strip() or None
    elif clean_message:
        pending_message = {
            "id": f"msg-{uuid.uuid4().hex[:12]}",
            "role": "user",
            "content": clean_message,
            "metadata": {
                "action": action_clean or "message",
                "builder_run_id": resolved_run_id,
                "builder_discussion": has_pending,
                "builder_research": is_edit and message_requests_material_research(clean_message, action_clean),
            },
        }
    elif not force_research and not force_model:
        raise ApiProblem(400, "MESSAGE_REQUIRED", "Enter a message or choose a draft action.")

    def reload_turn_state() -> dict[str, Any]:
        snapshot = load_draft_state(db_path, draft_id, pending_message=pending_message)
        if snapshot is None or snapshot["status"] not in {"draft", "editing"}:
            raise ApiProblem(409, "DRAFT_NOT_EDITABLE", "This Subject Draft is no longer editable.")
        if (snapshot["latest_decision"] or {}).get("proposal_id") != expected_decision:
            raise ApiProblem(409, "CONTINUATION_PENDING", "A proposal decision superseded this Builder turn.")
        return snapshot

    if pending_message:
        state = reload_turn_state()
    await publish_progress(state)

    research = state.get("research") or {}
    draft_for_research = state.get("draft") or {}
    current_sig = scope_signature(draft_for_research)
    existing_use_web = research.get("use_web_search")
    effective_use_web = bool(existing_use_web) if use_web_search is None else bool(use_web_search)
    effective_local = list(local_paths) if local_paths is not None else list(research.get("local_paths") or [])
    pre_research = (
        is_edit
        and not has_pending
        and message_requests_material_research(clean_message, action_clean)
    )
    if is_edit:
        need_research = (force_research or pre_research) and not has_pending
    else:
        need_research = (
            force_research
            or research.get("query") is None
            or research.get("scope_signature") != current_sig
        )

    async def perform_research(hint: str) -> dict[str, Any]:
        nonlocal state
        await stage(
            "research_sources",
            "Researching Grounded Sources",
            "running",
            "Searching for source material...",
        )

        async def record_tool_activity(**kwargs: Any) -> None:
            phase = str(kwargs.get("phase") or "").strip().lower()
            call_id = str(kwargs.get("call_id") or "")
            tool_name = str(kwargs.get("name") or "tool")
            safe_input = prepare_normal_trace(kwargs.get("input_data"))
            safe_output = prepare_normal_trace(kwargs.get("output_data"))
            if phase == "start":
                if call_id and call_id not in trace_tool_calls:
                    trace_tool_order.append(call_id)
                if call_id:
                    trace_tool_calls[call_id] = {
                        "call_id": call_id,
                        "name": tool_name,
                        "input": safe_input,
                        "status": "running",
                    }
            elif phase == "end":
                entry = trace_tool_calls.get(call_id)
                if entry is None:
                    if call_id:
                        trace_tool_order.append(call_id)
                    entry = {
                        "call_id": call_id or f"tool-{len(trace_tool_order)}",
                        "name": tool_name,
                        "input": None,
                    }
                    trace_tool_calls[call_id] = entry
                entry["name"] = tool_name
                entry["output"] = safe_output
                entry["status"] = str(kwargs.get("status") or "ok")
            live_kwargs = {
                **kwargs,
                "input_data": safe_input,
                "output_data": safe_output,
            }
            try:
                await emit_tool_activity(**live_kwargs)
            except Exception:
                logger.warning("Builder tool activity emission failed", exc_info=True)
            if run_trace is None:
                return
            try:
                await run_trace.handle_tool_activity(**kwargs)
            except Exception:
                logger.warning("Builder trace tool capture failed", exc_info=True)

        research_started = time.monotonic()
        research_event = await trace_start(
            "tool",
            "research",
            input={
                "query_hint": hint,
                "use_web_search": effective_use_web,
                "local_paths": list(effective_local),
                "candidate_source_count": (
                    len((state.get("research") or {}).get("search_sources") or [])
                ),
                "priority_source_ids": (
                    [] if is_edit else builder_research_priority_ids(state)
                ),
            },
            action={"operation": "research", "tool": "research_sources"},
            metadata={"operation": "research", "tool_name": "research_sources"},
        )
        try:
            result = await research_builder_sources(
                state.get("draft") or {},
                db_path=db_path,
                query_hint=hint,
                use_web_search=effective_use_web,
                local_paths=effective_local,
                candidate_sources=(
                    []
                    if is_edit
                    else list(
                        (state.get("research") or {}).get("search_sources") or []
                    )
                ),
                priority_source_ids=(
                    [] if is_edit else builder_research_priority_ids(state)
                ),
                http_transport=http_transport,
                allowed_roots=allowed_roots,
                on_tool_activity=record_tool_activity,
            )
            apply_research_result(db_path, draft_id, result, verify_turn=verify_turn)
            state = reload_turn_state()
        except Exception as exc:
            if research_event is not None:
                await trace_update(
                    research_event.get("id"),
                    status="error",
                    duration_ms=max(0, int((time.monotonic() - research_started) * 1000)),
                    output={
                        "error": str(exc),
                        "error_code": getattr(exc, "code", type(exc).__name__),
                    },
                    metadata={"operation": "research", "error_code": getattr(exc, "code", type(exc).__name__)},
                )
            raise
        research_ready = bool(state.get("grounding_ready")) and (
            is_edit or bool(state.get("search_primary_ok"))
        )
        research_latency_ms = max(0, int((time.monotonic() - research_started) * 1000))
        if research_event is not None:
            read_sources = list(state.get("read_sources") or result.get("read_sources") or [])
            sources = list(result.get("search_sources") or state.get("search_sources") or [])
            urls = sorted(
                {
                    str(src.get("url") or "").strip()
                    for src in [*read_sources, *sources]
                    if isinstance(src, Mapping) and str(src.get("url") or "").strip()
                }
            )
            await trace_update(
                research_event.get("id"),
                status="ok",
                duration_ms=research_latency_ms,
                output={
                    "query": result.get("query"),
                    "scope_signature": result.get("scope_signature"),
                    "provider": result.get("provider"),
                    "used_fallback": bool(result.get("used_fallback")),
                    "search_attempted": bool(result.get("search_attempted")),
                    "search_primary_ok": bool(state.get("search_primary_ok")),
                    "grounding_ready": bool(state.get("grounding_ready")),
                    "search_errors": list(result.get("search_errors") or []),
                    "read_sources": read_sources,
                    "sources": sources,
                    "urls": urls,
                },
            )
        await trace_record(
            "validation",
            "Grounding check",
            status="ok" if research_ready else "error",
            input={
                "check": "grounding",
                "query_hint": hint,
                "use_web_search": effective_use_web,
                "local_paths": list(effective_local),
                "mode": mode,
            },
            action={
                "check": "grounding",
                "decision": "grounded" if research_ready else "ungrounded",
            },
            output={
                "grounding_ready": bool(state.get("grounding_ready")),
                "search_primary_ok": bool(state.get("search_primary_ok")),
                "research_ready": research_ready,
                "read_source_count": len(state.get("read_sources") or []),
                "search_errors": list(result.get("search_errors") or []),
            },
            metadata={
                "check": "grounding",
                "outcome": "grounded" if research_ready else "ungrounded",
                "decision": "grounded" if research_ready else "ungrounded",
            },
        )
        detail = (
            f"Grounded with {len(state.get('read_sources') or [])} read source(s)."
            if research_ready
            else (
                "Source grounding incomplete; factual additions remain ungrounded."
                if is_edit
                else "Source grounding incomplete; creation stays blocked until a keyed search succeeds."
            )
        )
        await stage("research_sources", "Researching Grounded Sources", "done", detail)
        await publish_progress(state)
        return state

    if need_research:
        hint = clean_message or ""
        if not hint:
            for item in reversed(state.get("messages") or []):
                if item.get("role") == "user" and item.get("content"):
                    hint = str(item["content"])
                    break
        state = await perform_research(hint)
    elif (use_web_search is not None or local_paths is not None) and not (is_edit and has_pending):
        update_draft_research_metadata(
            db_path,
            draft_id,
            {
                **({"use_web_search": bool(use_web_search)} if use_web_search is not None else {}),
                **({"local_paths": list(local_paths or [])} if local_paths is not None else {}),
            },
            verify_turn=verify_turn,
        )
        state = reload_turn_state()

    system_prompt = _BUILDER_SYSTEM_PROMPT + (_EDIT_BUILDER_INSTRUCTIONS if is_edit else "")
    previous_proposal = next(
        (item for item in state["proposals"] if decision and item["id"] == decision["proposal_id"]),
        None,
    )
    max_attempts = 3
    context_reads: list[Any] = []

    async def invoke_attempt(
        feedback: Mapping[str, Any] | None,
        previous_raw_text: str | None,
        attempt_number: int,
    ) -> tuple[int, dict[str, Any], str, dict[str, Any]]:
        nonlocal state
        state = reload_turn_state()
        base_revision = state["revision"]
        base_doc = json.loads(json.dumps(state.get("draft") or {}))
        base_payload = build_builder_model_payload(
            state,
            mode=mode,
            existing_subject=existing_subject,
            handoff=handoff,
            user_message=clean_message,
        )
        if decision is not None:
            base_payload.pop("latest_decision", None)
            base_payload["proposal_decision"] = {
                key: value for key, value in decision.items() if key not in {"objective", "remaining_tasks"}
            }
            base_payload.pop("learner_message", None)
            if decision.get("objective"):
                base_payload["objective"] = str(decision["objective"])[:1000]
            base_payload.setdefault("remaining_tasks", decision.get("remaining_tasks", []))
        context_text = json.dumps(base_payload, ensure_ascii=False, separators=(",", ":"))
        messages_payload = [
            SystemMessage(content=system_prompt),
            HumanMessage(content=context_text),
        ]
        for request in context_reads:
            result = read_builder_context(
                state, request, existing_subject=existing_subject, handoff=handoff,
            )
            messages_payload.append(HumanMessage(
                content=json.dumps({"context_read_result": result}, ensure_ascii=False),
            ))
        if feedback is not None and previous_raw_text is not None:
            validation_payload = {
                "attempt": feedback.get("attempt"),
                "max_attempts": feedback.get("max_attempts", max_attempts),
                "errors": feedback.get("errors") or [],
            }
            feedback_payload = {
                "tool_result": {
                    "tool": "validate_proposal_against_draft",
                    "ok": False,
                    **validation_payload,
                },
                "validation_feedback": validation_payload,
                "instruction": (
                    "Your previous proposal did not validate against the current draft. "
                    "Fix every structured field error above and return the complete JSON object "
                    "again. Do not mutate the draft directly, and do not repeat malformed child "
                    "arrays such as Subtopic ID strings."
                ),
            }
            messages_payload.extend([
                AIMessage(content=previous_raw_text[-8000:]),
                HumanMessage(content=json.dumps(feedback_payload, ensure_ascii=False)),
            ])
        context_size = {
            "context_chars": len(context_text),
            "estimated_input_tokens": estimate_messages_tokens(messages_payload),
        }
        serialized_messages = (
            serialize_prompt_messages(messages_payload, secrets=trace_secrets)
            if run_trace is not None
            else []
        )
        await stage(
            "draft_section",
            "Drafting Draft Section",
            "running",
            f"Generating the next section with {model_id}...",
        )
        with closing(connect_db(db_path)) as con:
            verify_turn(con)
        llm_started = time.monotonic()
        try:
            model = model_resolver(provider_id, model_id, draft_id)
            usage_scope = (
                builder_usage_context(
                    resolved_run_id,
                    draft_id,
                    mode,
                    attempt=attempt_number,
                )
                if resolved_run_id
                else nullcontext()
            )
            with usage_scope:
                response = await model.ainvoke(messages_payload)
        except Exception as exc:
            error_code = getattr(exc, "code", None) or type(exc).__name__
            await trace_record(
                "llm_attempt",
                f"LLM attempt {attempt_number}",
                status="error",
                duration_ms=max(0, int((time.monotonic() - llm_started) * 1000)),
                input={
                    "attempt": attempt_number,
                    "provider_id": provider_id,
                    "model_id": model_id,
                    "messages": serialized_messages,
                    **context_size,
                },
                action={
                    "attempt": attempt_number,
                    "provider_id": provider_id,
                    "model_id": model_id,
                },
                output={
                    "error": str(exc),
                    "error_code": error_code,
                    "error_type": type(exc).__name__,
                },
                metadata={
                    "attempt": attempt_number,
                    "max_attempts": max_attempts,
                    "provider_id": provider_id,
                    "model_id": model_id,
                    "error_code": str(error_code),
                    "error_message": str(exc),
                },
            )
            raise
        llm_duration_ms = max(0, int((time.monotonic() - llm_started) * 1000))
        raw_text = extract_text_content(response)
        usage_norm = extract_usage_from_message(response)
        reasoning = _extract_builder_reasoning(response, raw_text)
        await record_thinking(reasoning)
        attempt_trace = {
            "messages": serialized_messages,
            "context_size": context_size,
            "reasoning": reasoning,
            "usage": _trace_usage_payload(usage_norm),
            "duration_ms": llm_duration_ms,
            "provider_id": provider_id,
            "model_id": model_id,
        }
        return base_revision, base_doc, raw_text, attempt_trace

    attempts = 0
    feedback: dict[str, Any] | None = None
    previous_raw_text: str | None = None
    assistant_message = ""
    proposal_for_save: dict[str, Any] | None = None
    exhausted = False
    terminal_errors: list[dict[str, str]] = []
    new_history: list[dict[str, Any]] = []
    base_revision = int(state["revision"])
    base_doc = json.loads(json.dumps(state.get("draft") or {}))
    research_redrafted = bool(pre_research)
    dropped_ungrounded = False
    evidence_error: str | None = None
    latest_llm_event_id: str | None = None

    async def record_attempt(
        *,
        attempt_number: int,
        base_revision_value: int,
        response_message: str,
        raw_proposal: Mapping[str, Any] | None,
        proposal_value: Mapping[str, Any] | None,
        issues: list[dict[str, str]],
        validation_errors: list[dict[str, str]],
        raw_text: str,
        attempt_trace: dict[str, Any],
        retry_decision: str,
        outcome: str,
    ) -> None:
        nonlocal latest_llm_event_id
        if run_trace is None:
            return
        proposal_summary: dict[str, Any] | None = None
        if isinstance(proposal_value, Mapping):
            proposal_summary = {
                "section": proposal_value.get("section"),
                "summary": proposal_value.get("summary"),
                "rationale": proposal_value.get("rationale"),
                "source_ids": list(proposal_value.get("source_ids") or []),
                "topic_id": proposal_value.get("topic_id"),
                "field_key": proposal_value.get("field_key"),
            }
        error_codes = [
            str(err.get("code"))
            for err in validation_errors
            if isinstance(err, Mapping) and err.get("code")
        ]
        trace_provider = attempt_trace.get("provider_id") or provider_id
        trace_model = attempt_trace.get("model_id") or model_id
        llm_event = await trace_record(
            "llm_attempt",
            f"LLM attempt {attempt_number}",
            status="ok",
            duration_ms=attempt_trace.get("duration_ms"),
            input={
                "attempt": attempt_number,
                "provider_id": trace_provider,
                "model_id": trace_model,
                "messages": attempt_trace.get("messages") or [],
                **attempt_trace["context_size"],
            },
            action={
                "attempt": attempt_number,
                "provider_id": trace_provider,
                "model_id": trace_model,
            },
            output={
                "raw_text": raw_text,
                "reasoning": attempt_trace.get("reasoning"),
                "reply": response_message,
                "raw_proposal": raw_proposal,
                "proposal": proposal_summary,
                "parse_issues": issues,
                "validation_errors": validation_errors,
                "usage": attempt_trace.get("usage") or {},
                "retry_decision": retry_decision,
            },
            metadata={
                "attempt": attempt_number,
                "max_attempts": max_attempts,
                "provider_id": trace_provider,
                "model_id": trace_model,
                "retry_decision": retry_decision,
                "outcome": outcome,
                "section": (
                    proposal_value.get("section")
                    if isinstance(proposal_value, Mapping)
                    else None
                ),
                "error_count": len(validation_errors),
                "error_codes": error_codes,
            },
        )
        if isinstance(llm_event, Mapping) and llm_event.get("id"):
            latest_llm_event_id = str(llm_event.get("id"))
        if outcome == "context_read":
            return
        await trace_record(
            "validation",
            "Proposal validation",
            status="error" if validation_errors else "ok",
            input={
                "attempt": attempt_number,
                "proposal_section": (
                    proposal_value.get("section")
                    if isinstance(proposal_value, Mapping)
                    else None
                ),
                "proposal_summary": (
                    proposal_value.get("summary")
                    if isinstance(proposal_value, Mapping)
                    else None
                ),
                "revision": base_revision_value,
                "has_proposal": proposal_value is not None,
            },
            action={
                "check": "validate_proposal_against_draft",
                "decision": outcome,
                "retry_decision": retry_decision,
            },
            output={
                "attempt": attempt_number,
                "max_attempts": max_attempts,
                "valid": not validation_errors,
                "errors": validation_errors,
            },
            metadata={
                "check": "proposal_validation",
                "attempt": attempt_number,
                "outcome": outcome,
                "retry_decision": retry_decision,
                "error_count": len(validation_errors),
                "error_codes": error_codes,
                "section": (
                    proposal_value.get("section")
                    if isinstance(proposal_value, Mapping)
                    else None
                ),
            },
        )

    while attempts < max_attempts:
        call_number = attempts + len(context_reads) + 1
        base_revision, base_doc, raw_text, attempt_trace = await invoke_attempt(
            feedback, previous_raw_text, call_number,
        )
        parsed = extract_json_payload(raw_text, expect_dict=True)
        if isinstance(parsed, Mapping) and "read_context" in parsed:
            can_read = len(context_reads) < _MAX_BUILDER_CONTEXT_READS
            await record_attempt(
                attempt_number=call_number,
                base_revision_value=base_revision,
                response_message="",
                raw_proposal=None,
                proposal_value=None,
                issues=[],
                validation_errors=[],
                raw_text=raw_text,
                attempt_trace=attempt_trace,
                retry_decision="read_context" if can_read else "context_read_limit",
                outcome="context_read",
            )
            if can_read:
                context_reads.append(parsed["read_context"])
                continue
            assistant_message = (
                "I couldn't finish reviewing the draft within this turn. "
                "Ask about a specific section to continue."
            )
            break
        attempts += 1
        previous_raw_text = raw_text
        (
            assistant_message,
            _raw_proposal,
            proposal,
            issues,
        ) = _parse_builder_response_for_turn(raw_text, parsed, state)
        validation_errors: list[dict[str, str]] = []
        evidence_errors: list[dict[str, str]] = []
        if issues:
            validation_errors = [dict(err) for err in issues]
        elif proposal is not None:
            state = reload_turn_state()
            pending_now = list(state.get("pending_proposals") or [])
            if pending_now:
                validation_errors = [
                    field_error(
                        "PENDING_PROPOSAL_DECISION_REQUIRED",
                        "proposal",
                        "A proposal is already pending decision. Do not propose new changes or replace it; "
                        "answer the learner's discussion with proposal: null, or ask them to accept, edit, "
                        "decline, or discard the pending proposal first.",
                    )
                ]
            elif (
                decision is not None and decision["decision"] != "accept" and previous_proposal
                and proposal.get("section") == previous_proposal.get("section")
                and proposal.get("topic_id") == previous_proposal.get("topic_id")
                and proposal.get("value") == previous_proposal.get("value")
            ):
                validation_errors = [field_error(
                    "PROPOSAL_DECISION_REPEATED", "proposal.value",
                    "The learner did not accept this value. Use the feedback to propose a different value or reply without a proposal.",
                )]
            else:
                subject_id = str(state.get("subject_id") or "") or None
                lock_subject_id = subject_id if is_edit and subject_id else None
                with closing(connect_db(db_path)) as con:
                    validation_errors = validate_proposal_against_draft(
                        proposal,
                        state.get("draft") or {},
                        subject_id=subject_id,
                        lock_subject_id=lock_subject_id,
                        con=con,
                    )
                validation_errors = [dict(err) for err in validation_errors]
                material = proposal_requires_material_research(proposal, state["draft"])
                if not validation_errors:
                    evidence_errors = recommendation_evidence_errors(
                        proposal, state["draft"], state["research"], allow_renames=is_edit,
                    )
                    if is_edit and material and not evidence_errors and not _proposal_is_grounded(proposal, state):
                        evidence_errors = [field_error(
                            "BUILDER_EVIDENCE_REQUIRED", "proposal.source_ids",
                            "Use current, successfully read sources to support the factual addition.",
                        )]
                    validation_errors.extend(evidence_errors)
                    if evidence_errors:
                        evidence_error = evidence_errors[0]["message"]
        if validation_errors:
            terminal_errors = validation_errors
            new_history.append(
                {
                    "attempt": attempts,
                    "stage": "generation",
                    "errors": validation_errors,
                    "timestamp": utc_now_iso(),
                }
            )
            feedback = {
                "attempt": attempts,
                "max_attempts": max_attempts,
                "errors": validation_errors,
            }
            pending_blocked = any(
                err.get("code") == "PENDING_PROPOSAL_DECISION_REQUIRED"
                for err in validation_errors
            )
            validation_outcome = "pending_blocked" if pending_blocked else "invalid"
            if attempts < max_attempts:
                await record_attempt(
                    attempt_number=call_number,
                    base_revision_value=base_revision,
                    response_message=assistant_message,
                    raw_proposal=_raw_proposal,
                    proposal_value=proposal,
                    issues=issues,
                    validation_errors=validation_errors,
                    raw_text=previous_raw_text or "",
                    attempt_trace=attempt_trace,
                    retry_decision="retry_validation_feedback",
                    outcome=validation_outcome,
                )
                if is_edit and not research_redrafted and not force_research and any(
                    error["code"] in {"STALE_BUILDER_RESEARCH", "UNREAD_CITATION", "BUILDER_EVIDENCE_REQUIRED"}
                    for error in evidence_errors
                ):
                    state = await perform_research(proposal_research_hint(proposal, clean_message))
                    research_redrafted = True
                continue
            exhausted = True
            proposal_for_save = None
            if pending_blocked:
                assistant_message = (
                    "A proposal is still awaiting your decision. Accept, edit, decline, or discard it "
                    "before I propose new changes; the draft is unchanged."
                )
            else:
                assistant_message = (
                    "I couldn't produce a valid proposal after a few attempts, so the draft is "
                    "unchanged. Please rephrase your request or ask me to try again."
                )
                if evidence_error:
                    assistant_message += f" {evidence_error}"
            await record_attempt(
                attempt_number=call_number,
                base_revision_value=base_revision,
                response_message=assistant_message,
                raw_proposal=_raw_proposal,
                proposal_value=proposal,
                issues=issues,
                validation_errors=validation_errors,
                raw_text=previous_raw_text or "",
                attempt_trace=attempt_trace,
                retry_decision="exhausted",
                outcome=validation_outcome,
            )
            break

        proposal_for_save = proposal
        await record_attempt(
            attempt_number=call_number,
            base_revision_value=base_revision,
            response_message=assistant_message,
            raw_proposal=_raw_proposal,
            proposal_value=proposal,
            issues=issues,
            validation_errors=[],
            raw_text=previous_raw_text or "",
            attempt_trace=attempt_trace,
            retry_decision="accept" if proposal is not None else "accept_no_proposal",
            outcome="valid" if proposal is not None else "no_proposal",
        )
        break

    if is_edit and proposal_for_save is not None:
        has_citations = bool(proposal_effective_citation_ids(proposal_for_save))
        requires_material = proposal_requires_material_research(
            proposal_for_save, state.get("draft") or {}
        )
        if requires_material or has_citations:
            grounded = _proposal_is_grounded(proposal_for_save, state)
            citations = proposal_effective_citation_ids(proposal_for_save)
            await trace_record(
                "validation",
                "Grounding check",
                status="ok" if grounded else "error",
                input={
                    "check": "grounding",
                    "proposal_section": proposal_for_save.get("section"),
                    "proposal_summary": proposal_for_save.get("summary"),
                    "source_ids": citations,
                    "requires_material_research": bool(requires_material),
                    "has_citations": has_citations,
                },
                action={
                    "check": "grounding",
                    "decision": "grounded" if grounded else "ungrounded",
                },
                output={
                    "grounded": grounded,
                    "source_ids": citations,
                    "read_source_count": len(state.get("read_sources") or []),
                },
                metadata={
                    "check": "grounding",
                    "outcome": "grounded" if grounded else "ungrounded",
                    "decision": "grounded" if grounded else "ungrounded",
                },
            )
            if not grounded:
                proposal_for_save = None
                dropped_ungrounded = True
                assistant_message = (
                    "I could not ground this factual addition in successfully read source material, "
                    "so I have not saved an applicable proposal. Configure or retry research first."
                )
                await trace_update(
                    latest_llm_event_id,
                    output={"retry_decision": "discard_ungrounded"},
                    metadata={
                        "retry_decision": "discard_ungrounded",
                        "attempt": call_number,
                    },
                )

    model_metadata: dict[str, Any] | None = {"mode": mode} if mode != "create" else None
    if exhausted:
        model_metadata = {
            **(model_metadata or {}),
            "validation_exhausted": True,
            "attempts": attempts,
        }
    if evidence_error and proposal_for_save is None:
        model_metadata = {
            **(model_metadata or {}), "builder_evidence_error": prepare_normal_trace(evidence_error),
        }
    if resolved_run_id:
        usage_report = build_builder_usage_report(db_path, run_id=resolved_run_id)
        model_metadata = {
            **(model_metadata or {}),
            "builder_run_id": resolved_run_id,
        }
        if usage_report["totals"]["call_count"] > 0:
            model_metadata["usage"] = {
                **usage_report["totals"],
                "calls": usage_report["calls"],
            }
    thinking_text = "\n\n".join(part for part in trace_thinking_parts if part.strip())
    safe_thinking = prepare_normal_trace(thinking_text) if thinking_text else None
    if safe_thinking is not None and not isinstance(safe_thinking, str):
        safe_thinking = str(safe_thinking)
    trace_tool_list = [
        dict(trace_tool_calls[call_id])
        for call_id in trace_tool_order
        if call_id in trace_tool_calls
    ]
    safe_tool_list = prepare_normal_trace(trace_tool_list)
    model_metadata = {
        **(model_metadata or {}),
        "thinking": safe_thinking or None,
        "tool_calls": safe_tool_list if safe_tool_list is not None else [],
        "stages": [dict(stage_record) for stage_record in trace_stages],
        "duration_ms": max(0, int((time.monotonic() - turn_started_mono) * 1000)),
    }
    state, proposal = save_assistant_proposal(
        db_path,
        draft_id,
        message=assistant_message,
        proposal_raw=proposal_for_save,
        base_revision=base_revision,
        base_doc=base_doc,
        provider_id=provider_id,
        model_id=model_id,
        model_metadata=model_metadata,
        continuation_id=str(decision["proposal_id"]) if decision is not None else None,
        verify_turn=verify_turn,
        user_message=pending_message,
    )
    saved = proposal is not None
    if run_trace is not None:
        no_op_reason = None
        if not saved:
            if exhausted:
                no_op_reason = "validation_exhausted"
            elif dropped_ungrounded:
                no_op_reason = "grounding_failed"
            else:
                no_op_reason = "no_proposal"
        await trace_record(
            "proposal_saved",
            "Proposal saved" if saved else "No proposal saved",
            status="ok",
            input={
                "candidate_section": (
                    proposal_for_save.get("section")
                    if isinstance(proposal_for_save, Mapping)
                    else None
                ),
                "candidate_summary": (
                    proposal_for_save.get("summary")
                    if isinstance(proposal_for_save, Mapping)
                    else None
                ),
                "had_candidate": proposal_for_save is not None,
            },
            action={
                "decision": "saved" if saved else "no_op",
                "reason": no_op_reason,
            },
            output={
                "saved": saved,
                "proposal_id": proposal.get("id") if proposal else None,
                "section": proposal.get("section") if proposal else None,
                "status": proposal.get("status") if proposal else None,
                "summary": proposal.get("summary") if proposal else None,
                "revision": state.get("revision"),
                "reason": no_op_reason,
            },
            metadata={
                "saved": saved,
                "section": (
                    proposal.get("section")
                    if proposal
                    else (
                        proposal_for_save.get("section")
                        if isinstance(proposal_for_save, Mapping)
                        else None
                    )
                ),
                "proposal_id": proposal.get("id") if proposal else None,
                "outcome": "saved" if saved else (no_op_reason or "no_proposal"),
            },
        )
    if is_edit:
        save_edit_repair_state(
            db_path,
            draft_id,
            attempts=attempts,
            max_attempts=max_attempts,
            exhausted=exhausted,
            errors=terminal_errors if exhausted else [],
            new_history=new_history,
            updated_at=utc_now_iso(),
        )
        state = load_draft_state(db_path, draft_id) or state
        repair_codes = [
            str(err.get("code"))
            for err in (terminal_errors if exhausted else [])
            if isinstance(err, Mapping) and err.get("code")
        ]
        await trace_record(
            "validation",
            "Edit repair decision",
            status="error" if exhausted else "ok",
            input={
                "check": "edit_repair",
                "attempts": attempts,
                "max_attempts": max_attempts,
                "exhausted": exhausted,
            },
            action={
                "check": "edit_repair",
                "decision": "exhausted" if exhausted else "clean",
            },
            output={
                "attempts": attempts,
                "max_attempts": max_attempts,
                "exhausted": exhausted,
                "errors": terminal_errors if exhausted else [],
                "history": new_history,
            },
            metadata={
                "check": "edit_repair",
                "attempt": attempts,
                "max_attempts": max_attempts,
                "outcome": "exhausted" if exhausted else "clean",
                "retry_decision": "exhausted" if exhausted else "accept",
                "error_count": len(terminal_errors) if exhausted else 0,
                "error_codes": repair_codes,
            },
        )
    await stage(
        "draft_section",
        "Drafting Draft Section",
        "done",
        (
            f"Proposed update to {proposal.get('section')}."
            if proposal
            else "Replied without changing the draft."
        ),
    )
    await publish_progress(state)
    return {
        "state": state,
        "assistant_message": assistant_message,
        "proposal": proposal,
    }
