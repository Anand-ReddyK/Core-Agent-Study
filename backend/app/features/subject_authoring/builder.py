"""Conversational Builder turn runtime for persisted Subject Drafts.

This module is the reusable Builder seam for #46 as well as #45: callers can
provide ``mode="edit"``, an ``existing_subject`` snapshot, and a creation
``handoff``; the same latest-draft prompt, structured single-section proposal
rules, and source-grounding flow apply.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any, Awaitable, Callable, Mapping, Sequence

import httpx
from langchain_core.messages import HumanMessage, SystemMessage

from app.db import load_json
from app.errors import ApiProblem
from app.features.subject_authoring.drafts import (
    append_draft_message,
    apply_research_result,
    apply_section_value,
    load_draft_state,
    save_assistant_proposal,
    update_draft_research_metadata,
    _canonical_json,
)
from app.features.subject_authoring.subject_import import (
    normalize_onboarding_draft,
)
from app.policy import DEFAULT_STUDY_CADENCE
from app.runtime._llm_json import extract_json_payload, extract_text_content, slugify
from app.runtime.acquisition import (
    AcquisitionError,
    fetch_url_markdown,
    read_local_document,
    web_search,
)
from app.runtime.chat_graph import ModelResolver

_MAX_BUILDER_FETCH_URLS = 3
_EXCERPT_CHAR_LIMIT = 4_000

_BUILDER_SYSTEM_PROMPT = """You are the conversational Subject Builder for a personal CS & skills study workbench.
Guide the learner through one decision at a time. You may answer free-form questions, but each turn proposes at most ONE structured draft section:
- goal, milestones, cadence, subject (id/title/description), sources, topic, or subtopic.
For curriculum, propose one Topic or one Subtopic at a time so the learner can inspect the route and prerequisites.
When the learner already has a value (including learner edits or earlier confirmed choices), propose a replacement with a reasoned summary and ask for approval instead of silently overwriting.
Use the latest draft values supplied in the payload. If the learner edited the draft while you were responding, treat their edit as authoritative and reflect it.
Use default Mastery Milestones Base, Comfortable, and Expert when useful; the learner may rename, remove, or add to them.
Prefer sources actually read and supplied in grounding.read_sources. Cite only supplied source ids in source_ids. Never invent source provenance or reasons the learner did not give.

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
      "goal": {"purpose": "...", "urgency": "low|medium|high", "target_depth": "practical|deep", "target_date": null, "coaching_profile": ""},
      "milestones": [{"id": "slug", "label": "Label", "description": "...", "default_level": 2.0}],
      "cadence": {"frequency": "daily|weekly|...", "target_session_minutes": __TARGET_SESSION_MINUTES__, "days_between_nudges": __DAYS_BETWEEN_NUDGES__, "preferred_days": []},
      "subject": {"id": "lowercase-slug", "title": "Human Title", "description": "..."},
      "sources": [{"id": "SRC-ID", "title": "Title", "url": "https://...", "authority_type": "reference", "evidence_quality": "reference"}],
      "topic": {"id": "<subject-id>.<topic-slug>", "title": "Topic Title", "description": "...", "order_index": 0, "subtopics": []},
      "subtopic": {"id": "<topic-id>.<subtopic-slug>", "title": "Subtopic Title", "description": "...", "tier": "core", "outcomes": {"o1": "..."}, "prerequisites": [], "source_ids": ["SRC-ID"]}
    }
  }
}
Rules:
- Propose at most one section per turn. If the learner only asked a question, return proposal: null and answer.
- Keep Topic, Subtopic, and Prerequisite IDs scoped to this Subject; no cycles or external references.
- Every subtopic source_id must refer to a source in the draft or proposed sources.
""".replace(
    "__TARGET_SESSION_MINUTES__",
    str(DEFAULT_STUDY_CADENCE["target_session_minutes"]),
).replace(
    "__DAYS_BETWEEN_NUDGES__",
    str(DEFAULT_STUDY_CADENCE["days_between_nudges"]),
)

_EDIT_BUILDER_INSTRUCTIONS = """
You are editing an existing Subject. Start from the live configuration and creation handoff supplied in the payload.
Preserve the Subject ID, learning history, notes, evidence, Knowledge Packs, and source links. Removed studied Subtopics are archived rather than hard-deleted; do not claim they will erase history.
Purely organizational edits (renaming, reordering, moving, removing/archiving, Study Cadence, Mastery Milestones, or goal wording) do not require new external research.
Before proposing material factual additions (new Topic/Subtopic content or new Sources), use the supplied read source excerpts, cite only supplied source_ids, and never invent provenance.
Use the handoff for the original intent, reasons actually given, and sources behind accepted choices.
Use the latest draft values supplied in the payload; if the learner edited the draft while you were responding, treat their edit as authoritative.
"""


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
        if isinstance(sub, Mapping)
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
    if section == "subtopic":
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


def scope_signature(draft: Mapping[str, Any]) -> str:
    subject = draft.get("subject") or {}
    goal = subject.get("goal") or {}
    scope = {
        "title": subject.get("title") or "",
        "description": subject.get("description") or "",
        "purpose": goal.get("purpose") or "",
        "target_depth": goal.get("target_depth") or "",
    }
    return _canonical_json(scope)


def _build_query(draft: Mapping[str, Any], hint: str) -> str:
    subject = draft.get("subject") or {}
    goal = subject.get("goal") or {}
    parts: list[str] = []
    for candidate in (
        hint,
        str(subject.get("title") or ""),
        str(subject.get("description") or ""),
        str(goal.get("purpose") or ""),
    ):
        cleaned = candidate.strip()
        if cleaned and cleaned.lower() not in " ".join(parts).lower():
            parts.append(cleaned)
    parts.append("official documentation syllabus reference")
    return " ".join(p for p in parts if p)[:240]


def _source_slug(title: str, idx: int) -> str:
    return f"WEB-{slugify(title, str(idx + 1), max_len=32).upper()}"


def _mark_read_flags(
    sources: list[dict[str, Any]],
    read_sources: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    read_ids = {
        str(item.get("source_id") or item.get("id")).strip()
        for item in read_sources
        if str(item.get("source_id") or item.get("id") or "").strip()
    }
    read_urls = {
        str(item.get("url")).strip()
        for item in read_sources
        if isinstance(item.get("url"), str) and item.get("url").strip()
    }
    marked: list[dict[str, Any]] = []
    for source in sources:
        entry = dict(source)
        sid = str(entry.get("id") or "").strip()
        url = str(entry.get("url") or "").strip()
        entry["read"] = bool((sid and sid in read_ids) or (url and url in read_urls))
        marked.append(entry)
    return marked


async def research_builder_sources(
    draft: Mapping[str, Any],
    *,
    db_path: Path,
    query_hint: str = "",
    use_web_search: bool = True,
    local_paths: Sequence[str] | None = None,
    http_transport: httpx.AsyncBaseTransport | None = None,
    allowed_roots: Sequence[str | Path] | None = None,
) -> dict[str, Any]:
    """Run Builder acquisition using the shared #44 web-search/fetch/local readers."""
    query = _build_query(draft, query_hint)
    search_errors: list[dict[str, Any]] = []
    discovered: list[dict[str, Any]] = []
    read_sources: list[dict[str, Any]] = []
    primary_ok = not use_web_search
    search_attempted = bool(use_web_search)
    search_provider: str | None = None
    used_fallback = False

    if use_web_search:
        try:
            outcome = await web_search(
                query,
                db_path=db_path,
                max_results=5,
                http_transport=http_transport,
            )
            primary_error = outcome.get("primary_error")
            primary_ok = not bool(primary_error)
            search_provider = str(outcome.get("provider") or "") or None
            used_fallback = bool(outcome.get("used_fallback"))
            if primary_error and isinstance(primary_error, Mapping):
                search_errors.append(dict(primary_error))
            raw_results = outcome.get("results") or []
            seen_ids: set[str] = set()
            for idx, item in enumerate(raw_results):
                if not isinstance(item, Mapping):
                    continue
                url = str(item.get("url") or "").strip()
                title = str(item.get("title") or url).strip()
                if not url or not url.startswith(("http://", "https://")):
                    continue
                sid = _source_slug(title, idx)
                if sid in seen_ids:
                    sid = f"{sid}-{idx + 1}"
                seen_ids.add(sid)
                discovered.append(
                    {
                        "id": sid,
                        "title": title,
                        "url": url,
                        "authority_type": "reference",
                        "evidence_quality": "reference",
                        "status": "draft",
                        "read": False,
                    }
                )
        except AcquisitionError as exc:
            search_errors.append(exc.to_dict())

    for raw_path in local_paths or []:
        try:
            doc = read_local_document(raw_path, allowed_roots=allowed_roots)
            local_src_id = f"local-{slugify(Path(doc['path']).stem, 'doc')}"
            discovered.append(
                {
                    "id": local_src_id,
                    "title": doc["title"],
                    "url": None,
                    "local_path": doc["path"],
                    "authority_type": "reference",
                    "evidence_quality": "reference",
                    "status": "draft",
                    "read": True,
                }
            )
            if doc["text"].strip():
                read_sources.append(
                    {
                        "id": local_src_id,
                        "source_id": local_src_id,
                        "title": doc["title"],
                        "url": None,
                        "local_path": doc["path"],
                        "kind": "local_document",
                        "excerpt": doc["text"][:_EXCERPT_CHAR_LIMIT],
                    }
                )
        except AcquisitionError as exc:
            err = exc.to_dict()
            err.setdefault("provider", "local_document")
            search_errors.append(err)

    fetch_pairs = [
        (str(src["url"]), str(src["id"]))
        for src in discovered
        if isinstance(src.get("url"), str)
        and src["url"].startswith(("http://", "https://"))
    ][:_MAX_BUILDER_FETCH_URLS]
    for url, source_id in fetch_pairs:
        try:
            page = await fetch_url_markdown(
                url,
                http_transport=http_transport,
                max_chars=_EXCERPT_CHAR_LIMIT,
            )
            excerpt = str(page.get("markdown") or "")[:_EXCERPT_CHAR_LIMIT]
            if excerpt.strip():
                for src in discovered:
                    if src.get("id") == source_id:
                        src["read"] = True
                read_sources.append(
                    {
                        "id": source_id,
                        "source_id": source_id,
                        "title": page.get("title") or url,
                        "url": page.get("url") or url,
                        "kind": "web_page",
                        "excerpt": excerpt,
                    }
                )
        except AcquisitionError as exc:
            err = exc.to_dict()
            err["provider"] = err.get("provider") or "fetch"
            err["settings_url"] = None
            search_errors.append(err)

    local_read = any(
        isinstance(item, Mapping) and item.get("kind") == "local_document"
        for item in read_sources
    )
    grounding_ready = bool(read_sources) and (primary_ok or local_read)
    marked = _mark_read_flags(discovered, read_sources)
    return {
        "query": query,
        "scope_signature": scope_signature(draft),
        "search_sources": marked,
        "read_sources": read_sources,
        "search_errors": search_errors,
        "search_primary_ok": bool(primary_ok),
        "grounding_ready": bool(grounding_ready),
        "local_paths": list(local_paths or []),
        "use_web_search": bool(use_web_search),
        "search_attempted": search_attempted,
        "provider": search_provider,
        "used_fallback": used_fallback,
    }


def build_builder_model_payload(
    state: Mapping[str, Any],
    *,
    mode: str = "create",
    existing_subject: Mapping[str, Any] | None = None,
    handoff: Mapping[str, Any] | None = None,
    user_message: str | None = None,
) -> dict[str, Any]:
    """Build the exact model-visible context from the latest persisted draft.

    Reused by #46 for edit Builder turns: pass ``mode="edit"``,
    ``existing_subject`` and the stored creation ``handoff``.
    """
    draft = state.get("draft") or {}
    research = state.get("research") or {}
    messages = state.get("messages") or []
    payload: dict[str, Any] = {
        "mode": mode,
        "draft_id": state.get("draft_id") or state.get("id"),
        "revision": state.get("revision"),
        "draft": draft,
        "current_values": {
            "subject": draft.get("subject") or {},
            "topics": draft.get("topics") or [],
            "sources": draft.get("sources") or [],
        },
        "proposals": [
            {
                "id": p.get("id"),
                "section": p.get("section"),
                "field_key": p.get("field_key"),
                "status": p.get("status"),
                "summary": p.get("summary"),
                "value": p.get("value"),
                "user_value": p.get("user_value"),
                "needs_review": p.get("needs_review"),
            }
            for p in (state.get("proposals") or [])
            if isinstance(p, Mapping)
        ],
        "grounding": {
            "ready": bool(state.get("grounding_ready")),
            "read_sources": state.get("read_sources") or [],
            "candidate_sources": draft.get("sources") or [],
            "search_errors": state.get("search_errors") or [],
        },
        "conversation": [
            {"role": m.get("role"), "content": m.get("content")}
            for m in messages[-30:]
            if isinstance(m, Mapping)
        ],
        "learner_message": user_message,
    }
    if handoff is not None:
        payload["handoff"] = handoff
    if existing_subject is not None:
        payload["existing_subject"] = existing_subject
    return payload


def parse_builder_response(
    raw_text: str,
    state: Mapping[str, Any],
) -> tuple[str, dict[str, Any] | None]:
    """Parse one model reply into an assistant message and at most one proposal."""
    draft = state.get("draft") or {}
    parsed = extract_json_payload(raw_text, expect_dict=True)
    if not isinstance(parsed, Mapping):
        cleaned = raw_text.strip()
        return (
            cleaned or "I could not structure the next draft step. Ask again or describe the change you want.",
            None,
        )
    message = ""
    for key in ("message", "assistant_message", "reply", "text", "content"):
        value = parsed.get(key)
        if isinstance(value, str) and value.strip():
            message = value.strip()
            break
    raw_proposal: Mapping[str, Any] | None = None
    for key in ("proposal", "proposed_change", "change", "suggestion"):
        candidate = parsed.get(key)
        if isinstance(candidate, Mapping):
            raw_proposal = candidate
            break
    if raw_proposal is None:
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
    proposal = normalize_proposal(raw_proposal, draft) if raw_proposal else None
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
) -> dict[str, Any]:
    """Run one conversational Builder turn using the latest persisted draft."""
    async def stage(stage_name: str, label: str, status: str, detail: str | None = None) -> None:
        if on_stage is not None:
            await on_stage(stage_name, label, status, detail)

    state = load_draft_state(db_path, draft_id)
    if state is None:
        raise ApiProblem(404, "DRAFT_NOT_FOUND", f"Subject Draft '{draft_id}' not found.")
    if state["status"] not in {"draft", "editing"}:
        raise ApiProblem(409, "DRAFT_NOT_EDITABLE", "This Subject Draft is no longer editable.")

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
    clean_message = (message or "").strip() or None
    if clean_message:
        state = {
            **state,
            "messages": [
                *state["messages"],
                append_draft_message(db_path, draft_id, "user", clean_message, {"action": action_clean or "message"}),
            ],
        }
    elif not force_research and not force_model:
        raise ApiProblem(400, "MESSAGE_REQUIRED", "Enter a message or choose a draft action.")

    research = state.get("research") or {}
    draft_for_research = state.get("draft") or {}
    current_sig = scope_signature(draft_for_research)
    existing_use_web = research.get("use_web_search")
    effective_use_web = bool(existing_use_web) if use_web_search is None else bool(use_web_search)
    effective_local = list(local_paths) if local_paths is not None else list(research.get("local_paths") or [])
    pre_research = is_edit and message_requests_material_research(clean_message, action_clean)
    if is_edit:
        need_research = force_research or pre_research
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
        result = await research_builder_sources(
            state.get("draft") or {},
            db_path=db_path,
            query_hint=hint,
            use_web_search=effective_use_web,
            local_paths=effective_local,
            http_transport=http_transport,
            allowed_roots=allowed_roots,
        )
        state = apply_research_result(db_path, draft_id, result)
        detail = (
            f"Grounded with {len(state.get('read_sources') or [])} read source(s)."
            if state.get("grounding_ready")
            else (
                "Source grounding incomplete; factual additions remain ungrounded."
                if is_edit
                else "Source grounding incomplete; creation stays blocked until research succeeds."
            )
        )
        await stage("research_sources", "Researching Grounded Sources", "done", detail)
        return state

    if need_research:
        hint = clean_message or ""
        if not hint:
            for item in reversed(state.get("messages") or []):
                if item.get("role") == "user" and item.get("content"):
                    hint = str(item["content"])
                    break
        state = await perform_research(hint)
    elif use_web_search is not None or local_paths is not None:
        update_draft_research_metadata(
            db_path,
            draft_id,
            {
                **({"use_web_search": bool(use_web_search)} if use_web_search is not None else {}),
                **({"local_paths": list(local_paths or [])} if local_paths is not None else {}),
            },
        )
        state = load_draft_state(db_path, draft_id) or state

    # Capture base revision immediately before the model call. Concurrent learner
    # edits are reloaded when the response is saved and overlapping proposals go stale.
    state = load_draft_state(db_path, draft_id) or state
    base_revision = state["revision"]
    base_doc = json.loads(json.dumps(state.get("draft") or {}))
    system_prompt = _BUILDER_SYSTEM_PROMPT + (_EDIT_BUILDER_INSTRUCTIONS if is_edit else "")
    payload = build_builder_model_payload(
        state,
        mode=mode,
        existing_subject=existing_subject,
        handoff=handoff,
        user_message=clean_message,
    )
    messages_payload = [
        SystemMessage(content=system_prompt),
        HumanMessage(content=json.dumps(payload, ensure_ascii=False)),
    ]
    await stage(
        "draft_section",
        "Drafting Draft Section",
        "running",
        f"Generating the next section with {model_id}...",
    )
    model = model_resolver(provider_id, model_id, draft_id)
    response = await model.ainvoke(messages_payload)
    raw_text = extract_text_content(response)
    assistant_message, proposal_raw = parse_builder_response(raw_text, state)

    # Edit turns that were not clearly organizational still research material
    # factual additions before the proposal is saved, then re-draft from read sources.
    if (
        is_edit
        and not pre_research
        and not force_research
        and proposal_requires_material_research(proposal_raw, state.get("draft") or {})
    ):
        hint = proposal_research_hint(proposal_raw, clean_message)
        state = await perform_research(hint)
        await stage(
            "draft_section",
            "Drafting Draft Section",
            "running",
            f"Generating the next section with {model_id}...",
        )
        state = load_draft_state(db_path, draft_id) or state
        base_revision = state["revision"]
        base_doc = json.loads(json.dumps(state.get("draft") or {}))
        payload = build_builder_model_payload(
            state,
            mode=mode,
            existing_subject=existing_subject,
            handoff=handoff,
            user_message=clean_message,
        )
        messages_payload = [
            SystemMessage(content=system_prompt),
            HumanMessage(content=json.dumps(payload, ensure_ascii=False)),
        ]
        model = model_resolver(provider_id, model_id, draft_id)
        response = await model.ainvoke(messages_payload)
        raw_text = extract_text_content(response)
        assistant_message, proposal_raw = parse_builder_response(raw_text, state)

    state, proposal = save_assistant_proposal(
        db_path,
        draft_id,
        message=assistant_message,
        proposal_raw=proposal_raw,
        base_revision=base_revision,
        base_doc=base_doc,
        provider_id=provider_id,
        model_id=model_id,
        model_metadata={"mode": mode} if mode != "create" else None,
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
    return {
        "state": state,
        "assistant_message": assistant_message,
        "proposal": proposal,
    }
