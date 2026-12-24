"""Conversational Builder turn runtime for persisted Subject Drafts.

This module is the reusable Builder seam for #46 as well as #45: callers can
provide ``mode="edit"``, an ``existing_subject`` snapshot, and a creation
``handoff``; the same latest-draft prompt, structured single-section proposal
rules, and source-grounding flow apply.
"""

from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import re
from typing import Any, Awaitable, Callable, Mapping, Sequence

import httpx
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from app.db import connect_db, load_json, utc_now_iso
from app.errors import ApiProblem
from app.features.subject_authoring.drafts import (
    append_draft_message,
    apply_research_result,
    apply_section_value,
    load_draft_state,
    save_assistant_proposal,
    save_edit_repair_state,
    scope_signature,
    update_draft_research_metadata,
    _canonical_json,
)
from app.features.subject_authoring.validation import (
    field_error,
    validate_proposal_against_draft,
)
from app.features.subject_authoring.subject_import import (
    normalize_onboarding_draft,
)
from app.policy import DEFAULT_STUDY_CADENCE
from app.runtime._llm_json import extract_json_payload, extract_text_content, slugify
from app.runtime.acquisition import acquire_sources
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


def _proposal_cited_source_ids(proposal: Mapping[str, Any]) -> set[str]:
    ids: set[str] = set()
    for sid in proposal.get("source_ids") or []:
        if isinstance(sid, str) and sid.strip():
            ids.add(sid.strip())
    value = proposal.get("value")
    items = value if isinstance(value, list) else [value]
    for item in items:
        if not isinstance(item, Mapping):
            continue
        for sid in item.get("source_ids") or []:
            if isinstance(sid, str) and sid.strip():
                ids.add(sid.strip())
        for sub in item.get("subtopics") or []:
            if isinstance(sub, Mapping):
                for sid in sub.get("source_ids") or []:
                    if isinstance(sid, str) and sid.strip():
                        ids.add(sid.strip())
    return ids


def _proposal_is_grounded(proposal: Mapping[str, Any], state: Mapping[str, Any]) -> bool:
    if not bool(state.get("grounding_ready")):
        return False
    cited = _proposal_cited_source_ids(proposal)
    if not cited:
        return bool(state.get("read_sources"))
    draft = state.get("draft") or {}
    sources_by_id = {
        str(src.get("id") or "").strip(): src
        for src in draft.get("sources") or []
        if isinstance(src, Mapping) and src.get("id")
    }
    read_ids: set[str] = set()
    read_urls: set[str] = set()
    for item in state.get("read_sources") or []:
        if not isinstance(item, Mapping):
            continue
        sid = str(item.get("source_id") or item.get("id") or "").strip()
        url = str(item.get("url") or "").strip()
        if sid:
            read_ids.add(sid)
        if url:
            read_urls.add(url)
    for sid in cited:
        source = sources_by_id.get(sid)
        source_url = str((source or {}).get("url") or "").strip()
        if sid in read_ids:
            continue
        if source_url and source_url in read_urls:
            continue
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
        str(goal.get("purpose") or ""),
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
    read_ids: set[str] = set()
    read_urls: set[str] = set()
    for item in research.get("read_sources") or []:
        if not isinstance(item, Mapping):
            continue
        sid = str(item.get("source_id") or item.get("id") or "").strip()
        url = str(item.get("url") or "").strip()
        if sid:
            read_ids.add(sid)
        if url:
            read_urls.add(url)

    def is_read(source: Mapping[str, Any]) -> bool:
        sid = str(source.get("id") or "").strip()
        url = str(source.get("url") or "").strip()
        return bool((sid and sid in read_ids) or (url and url in read_urls))

    draft = state.get("draft") or {}
    cited_ids: list[str] = []

    def add_cited(raw_ids: Any) -> None:
        if not isinstance(raw_ids, list):
            return
        for sid in raw_ids:
            if isinstance(sid, str) and sid.strip() and sid.strip() not in cited_ids:
                cited_ids.append(sid.strip())

    for topic in draft.get("topics") or []:
        if not isinstance(topic, Mapping):
            continue
        for sub in topic.get("subtopics") or []:
            if isinstance(sub, Mapping) and not sub.get("archived"):
                add_cited(sub.get("source_ids") or [])
    for proposal in state.get("proposals") or []:
        if not isinstance(proposal, Mapping) or proposal.get("status") != "accepted":
            continue
        add_cited(list(_proposal_cited_source_ids(proposal)))
        if proposal.get("accepted_value") is not None:
            add_cited(
                list(
                    _proposal_cited_source_ids(
                        {"value": proposal.get("accepted_value")}
                    )
                )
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


def _without_archived_subtopics(doc: Mapping[str, Any]) -> dict[str, Any]:
    """Copy a Subject document without archived historical subtopics in active curriculum."""
    cloned = json.loads(json.dumps(doc))
    topics = cloned.get("topics")
    if isinstance(topics, list):
        for topic in topics:
            if isinstance(topic, dict) and isinstance(topic.get("subtopics"), list):
                topic["subtopics"] = [
                    sub
                    for sub in topic["subtopics"]
                    if not (isinstance(sub, dict) and sub.get("archived"))
                ]
    return cloned


def _handoff_without_archived_topics(handoff: Mapping[str, Any]) -> dict[str, Any]:
    # Handoff snapshots carry active topic/subtopic ids; archived history stays in draft state.
    return dict(handoff)


def build_builder_model_payload(
    state: Mapping[str, Any],
    *,
    mode: str = "create",
    existing_subject: Mapping[str, Any] | None = None,
    handoff: Mapping[str, Any] | None = None,
    user_message: str | None = None,
    validation_feedback: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the exact model-visible context from the latest persisted draft.

    Reused by #46 for edit Builder turns: pass ``mode="edit"``,
    ``existing_subject`` and the stored creation ``handoff``.
    """
    draft = _without_archived_subtopics(state.get("draft") or {})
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
            "keyed_search_ok": bool(state.get("search_primary_ok")),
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
        payload["handoff"] = _handoff_without_archived_topics(handoff)
    if existing_subject is not None:
        payload["existing_subject"] = _without_archived_subtopics(existing_subject)
    if validation_feedback is not None:
        payload["validation_feedback"] = dict(validation_feedback)
    return payload


def _extract_builder_response_parts(
    raw_text: str,
) -> tuple[str, Mapping[str, Any] | None, list[dict[str, str]]]:
    parsed = extract_json_payload(raw_text, expect_dict=True)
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
    state: Mapping[str, Any],
) -> tuple[str, Mapping[str, Any] | None, dict[str, Any] | None, list[dict[str, str]]]:
    message, raw_proposal, issues = _extract_builder_response_parts(raw_text)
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
    message, _raw_proposal, proposal, issues = _parse_builder_response_for_turn(raw_text, state)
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
    has_pending = bool(state.get("pending_proposals"))
    if is_edit and has_pending and (force_research or force_model):
        raise ApiProblem(
            409,
            "PENDING_PROPOSAL_DECISION_REQUIRED",
            "Resolve the pending proposal (accept, edit, or decline) before generating new changes or research.",
        )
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
        result = await research_builder_sources(
            state.get("draft") or {},
            db_path=db_path,
            query_hint=hint,
            use_web_search=effective_use_web,
            local_paths=effective_local,
            candidate_sources=list(
                (state.get("research") or {}).get("search_sources") or []
            ),
            priority_source_ids=builder_research_priority_ids(state),
            http_transport=http_transport,
            allowed_roots=allowed_roots,
        )
        state = apply_research_result(db_path, draft_id, result)
        research_ready = bool(state.get("grounding_ready")) and (
            is_edit or bool(state.get("search_primary_ok"))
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
        )
        state = load_draft_state(db_path, draft_id) or state

    system_prompt = _BUILDER_SYSTEM_PROMPT + (_EDIT_BUILDER_INSTRUCTIONS if is_edit else "")
    max_attempts = 3

    async def invoke_attempt(
        feedback: Mapping[str, Any] | None,
        previous_raw_text: str | None,
    ) -> tuple[
        int,
        dict[str, Any],
        str,
        Mapping[str, Any] | None,
        dict[str, Any] | None,
        list[dict[str, str]],
        str,
    ]:
        nonlocal state
        state = load_draft_state(db_path, draft_id) or state
        base_revision = state["revision"]
        base_doc = json.loads(json.dumps(state.get("draft") or {}))
        base_payload = build_builder_model_payload(
            state,
            mode=mode,
            existing_subject=existing_subject,
            handoff=handoff,
            user_message=clean_message,
            validation_feedback=feedback,
        )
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
            messages_payload = [
                SystemMessage(content=system_prompt),
                HumanMessage(content=json.dumps(base_payload, ensure_ascii=False)),
                AIMessage(content=previous_raw_text[-8000:]),
                HumanMessage(content=json.dumps(feedback_payload, ensure_ascii=False)),
            ]
        else:
            messages_payload = [
                SystemMessage(content=system_prompt),
                HumanMessage(content=json.dumps(base_payload, ensure_ascii=False)),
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
        response_message, raw_proposal, proposal, issues = _parse_builder_response_for_turn(
            raw_text, state
        )
        return (
            base_revision,
            base_doc,
            response_message,
            raw_proposal,
            proposal,
            issues,
            raw_text,
        )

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

    while attempts < max_attempts:
        attempts += 1
        (
            base_revision,
            base_doc,
            assistant_message,
            _raw_proposal,
            proposal,
            issues,
            previous_raw_text,
        ) = await invoke_attempt(feedback, previous_raw_text)
        validation_errors: list[dict[str, str]] = []
        if issues:
            validation_errors = [dict(err) for err in issues]
        elif proposal is not None:
            state = load_draft_state(db_path, draft_id) or state
            pending_now = list(state.get("pending_proposals") or [])
            if is_edit and pending_now:
                validation_errors = [
                    field_error(
                        "PENDING_PROPOSAL_DECISION_REQUIRED",
                        "proposal",
                        "A proposal is already pending decision. Do not propose new changes or replace it; "
                        "answer the learner's discussion with proposal: null, or ask them to accept, edit, "
                        "decline, or discard the pending proposal first.",
                    )
                ]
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
            if attempts < max_attempts:
                continue
            exhausted = True
            proposal_for_save = None
            if any(
                err.get("code") == "PENDING_PROPOSAL_DECISION_REQUIRED"
                for err in validation_errors
            ):
                assistant_message = (
                    "A proposal is still awaiting your decision. Accept, edit, decline, or discard it "
                    "before I propose new changes; the draft is unchanged."
                )
            else:
                assistant_message = (
                    "I couldn't produce a valid proposal after a few attempts, so the draft is "
                    "unchanged. Please rephrase your request or ask me to try again."
                )
            break

        # Valid proposal (or discussion reply without proposal). Material factual
        # additions in edit mode research once before saving and re-draft from reads.
        if (
            proposal is not None
            and is_edit
            and not research_redrafted
            and not force_research
            and proposal_requires_material_research(proposal, state.get("draft") or {})
        ):
            if attempts < max_attempts:
                hint = proposal_research_hint(proposal, clean_message)
                state = await perform_research(hint)
                research_redrafted = True
                feedback = None
                previous_raw_text = None
                continue
            proposal_for_save = None
            assistant_message = (
                "I could not finish grounding this factual addition in successfully read source material, "
                "so I have not saved an applicable proposal. Configure or retry research first."
            )
            break
        proposal_for_save = proposal
        break

    if is_edit and proposal_for_save is not None:
        has_citations = bool(_proposal_cited_source_ids(proposal_for_save))
        if proposal_requires_material_research(proposal_for_save, state.get("draft") or {}) or has_citations:
            if not _proposal_is_grounded(proposal_for_save, state):
                proposal_for_save = None
                assistant_message = (
                    "I could not ground this factual addition in successfully read source material, "
                    "so I have not saved an applicable proposal. Configure or retry research first."
                )

    model_metadata: dict[str, Any] | None = {"mode": mode} if mode != "create" else None
    if exhausted:
        model_metadata = {
            **(model_metadata or {}),
            "validation_exhausted": True,
            "attempts": attempts,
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
