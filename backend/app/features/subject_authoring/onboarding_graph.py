"""AI Curriculum Builder LangGraph workflow for isolated Subject onboarding."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import json
from pathlib import Path
from typing import Any, TypedDict
import uuid

import httpx
from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import interrupt

from app.features.subject_authoring.subject_import import (
    SubjectImportError,
    import_subject_atomic,
    normalize_onboarding_draft,
    validate_onboarding_draft,
)
from app.policy import DEFAULT_STUDY_CADENCE
from app.runtime._llm_json import (
    extract_json_payload,
    extract_text_content,
    slugify,
)
from app.runtime.acquisition import (
    AcquisitionError,
    fetch_url_markdown,
    read_local_document,
    web_search,
)
from app.runtime.chat_graph import ModelResolver
from app.runtime.streaming import emit_stage, emit_tool_activity

_MAX_BUILDER_FETCH_URLS = 3
_EXCERPT_CHAR_LIMIT = 4_000

_QUESTION_MAP: dict[str, str] = {
    "goal": "What is your Subject Goal (why are you learning this, urgency, and target depth)?",
    "milestones": "What Mastery Milestones define success for this Subject?",
    "cadence": "What Study Cadence fits your schedule (frequency and session length)?",
}

_SYSTEM_PROMPT = """You are the AI Curriculum Builder for a personal CS & skills study workbench.
Draft an isolated Subject curriculum as a single JSON object (no prose outside JSON) matching:
{
  "subject": {
    "id": "lowercase-slug",
    "title": "Human Title",
    "description": "Concise scope summary",
    "goal": {"purpose": "...", "urgency": "low|medium|high", "target_depth": "practical|deep", "target_date": null},
    "cadence": {"frequency": "daily|weekly|...", "target_session_minutes": __TARGET_SESSION_MINUTES__, "days_between_nudges": __DAYS_BETWEEN_NUDGES__},
    "milestones": [{"id": "slug", "label": "Label", "description": "...", "default_level": 2.0}]
  },
  "sources": [
    {"id": "SRC-ID", "title": "Title", "url": "https://...", "authority_type": "primary_documentation|authoritative_textbook|primary_standard|peer_reviewed|company_guidance|reference", "evidence_quality": "primary|company-guidance|reference"}
  ],
  "topics": [
    {
      "id": "<subject-id>.<topic-slug>",
      "title": "Topic Title",
      "description": "...",
      "order_index": 0,
      "subtopics": [
        {
          "id": "<subject-id>.<topic-slug>.<subtopic-slug>",
          "title": "Subtopic Title",
          "description": "...",
          "order_index": 0,
          "tier": "core|prepared|expert",
          "outcomes": {"o1": "Learner can ..."},
          "prerequisites": [],
          "source_ids": ["SRC-ID"]
        }
      ]
    }
  ]
}
Rules:
- Keep all Topic, Subtopic, and Prerequisite IDs strictly scoped to this Subject (no cycles, no self-prerequisites, no external subtopic IDs).
- Every subtopic source_id must exist in `sources`.
- Only use valid http:// or https:// URLs in `sources`.""".replace(
    "__TARGET_SESSION_MINUTES__",
    str(DEFAULT_STUDY_CADENCE["target_session_minutes"]),
).replace(
    "__DAYS_BETWEEN_NUDGES__",
    str(DEFAULT_STUDY_CADENCE["days_between_nudges"]),
)


class OnboardingState(TypedDict, total=False):
    """Checkpointed state for a single Subject onboarding workflow thread."""

    thread_id: str
    provider_id: str
    model_id: str
    prompt: str
    goal: Any
    milestones: Any
    cadence: Any
    use_web_search: bool
    local_paths: list[str]
    brief_ready: bool
    search_primary_ok: bool
    grounding_ready: bool
    search_sources: list[dict[str, Any]]
    read_sources: list[dict[str, Any]]
    search_errors: list[dict[str, Any]]
    draft_subject: dict[str, Any]
    draft_topics: list[dict[str, Any]]
    draft_sources: list[dict[str, Any]]
    validation_errors: list[str]
    review_response: Any
    review_outcome: str
    created_subject_id: str | None
    cancelled: bool
    summary: str | None


def _has_goal(value: Any) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, Mapping):
        purpose = value.get("purpose") or value.get("summary")
        return isinstance(purpose, str) and bool(purpose.strip())
    return False


def _has_milestones(value: Any) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, list):
        for item in value:
            if isinstance(item, str) and item.strip():
                return True
            if isinstance(item, Mapping):
                label = item.get("label") or item.get("title") or item.get("name")
                if isinstance(label, str) and label.strip():
                    return True
    return False


def _has_cadence(value: Any) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, Mapping):
        freq = value.get("frequency")
        if isinstance(freq, str) and freq.strip():
            return True
        if value.get("target_session_minutes") is not None or value.get("sessions_per_week") is not None:
            return True
    return False


def _missing_brief_fields(goal: Any, milestones: Any, cadence: Any) -> list[str]:
    missing: list[str] = []
    if not _has_goal(goal):
        missing.append("goal")
    if not _has_milestones(milestones):
        missing.append("milestones")
    if not _has_cadence(cadence):
        missing.append("cadence")
    return missing


def _source_slug(title: str, idx: int) -> str:
    cleaned = slugify(title, str(idx + 1), max_len=32).upper()
    return f"WEB-{cleaned}"


def _build_search_query(prompt: str, goal: Any) -> str:
    purpose = ""
    if isinstance(goal, str):
        purpose = goal.strip()
    elif isinstance(goal, Mapping):
        purpose = str(goal.get("purpose") or "").strip()
    parts = [prompt.strip()]
    if purpose and purpose.lower() not in prompt.lower():
        parts.append(purpose)
    parts.append("official documentation syllabus reference")
    return " ".join(p for p in parts if p)[:240]


def _merge_sources(
    draft_sources: list[dict[str, Any]],
    discovered_sources: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    merged = list(draft_sources)
    seen_ids = {s.get("id") for s in merged if s.get("id")}
    seen_urls = {s.get("url") for s in merged if s.get("url")}
    for src in discovered_sources:
        sid = src.get("id")
        url = src.get("url")
        if (sid and sid in seen_ids) or (url and url in seen_urls):
            continue
        merged.append(src)
        if sid:
            seen_ids.add(sid)
        if url:
            seen_urls.add(url)
    return merged

def _mark_source_read_flags(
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


def _append_read_source_for_source_urls(
    sources: list[dict[str, Any]],
    read_sources: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Mirror read provenance onto source IDs whose URL matches a read page."""
    by_url = {
        str(item.get("url")).strip(): item
        for item in read_sources
        if isinstance(item.get("url"), str) and item.get("url").strip()
    }
    result = [dict(item) for item in read_sources]
    seen_ids = {
        str(item.get("source_id") or item.get("id")).strip()
        for item in result
        if str(item.get("source_id") or item.get("id") or "").strip()
    }
    for source in sources:
        url = str(source.get("url") or "").strip()
        sid = str(source.get("id") or "").strip()
        read_entry = by_url.get(url)
        if not read_entry or not sid or sid in seen_ids:
            continue
        mirrored = dict(read_entry)
        mirrored["id"] = sid
        mirrored["source_id"] = sid
        mirrored["title"] = source.get("title") or read_entry.get("title") or sid
        result.append(mirrored)
        seen_ids.add(sid)
    return result


def _apply_brief_defaults(
    subject_raw: dict[str, Any],
    goal: Any,
    milestones: Any,
    cadence: Any,
) -> dict[str, Any]:
    merged = dict(subject_raw)
    if not _has_goal(merged.get("goal")) and _has_goal(goal):
        merged["goal"] = goal
    if not _has_milestones(merged.get("milestones")) and _has_milestones(milestones):
        merged["milestones"] = milestones
    if not _has_cadence(merged.get("cadence")) and _has_cadence(cadence):
        merged["cadence"] = cadence
    return merged


def build_onboarding_graph(
    checkpointer: BaseCheckpointSaver | None,
    *,
    db_path: Path,
    model_resolver: ModelResolver | None = None,
    http_transport: httpx.AsyncBaseTransport | None = None,
    allowed_roots: Sequence[str | Path] | None = None,
) -> CompiledStateGraph:
    """Build the compiled AI Curriculum Builder LangGraph workflow."""

    async def collect_brief(state: OnboardingState) -> dict[str, Any]:
        goal = state.get("goal")
        milestones = state.get("milestones")
        cadence = state.get("cadence")
        prompt = str(state.get("prompt") or "").strip()
        use_web_search = bool(state.get("use_web_search", False))

        await emit_stage(
            "collect_brief",
            "Collecting Subject Brief",
            "running",
            "Checking goal, milestones, and cadence...",
        )
        missing = _missing_brief_fields(goal, milestones, cadence)
        if not missing:
            await emit_stage(
                "collect_brief",
                "Collecting Subject Brief",
                "done",
                "Subject brief complete.",
            )
            return {"brief_ready": True, "cancelled": False}

        await emit_stage(
            "collect_brief",
            "Collecting Subject Brief",
            "running",
            f"Waiting for {len(missing)} missing detail(s)…",
        )
        answers = interrupt(
            {
                "kind": "curriculum_onboarding_questions",
                "missing_fields": missing,
                "questions": [
                    {"field": field, "question": _QUESTION_MAP[field]}
                    for field in missing
                ],
                "prompt": prompt,
                "collected": {
                    "goal": goal,
                    "milestones": milestones,
                    "cadence": cadence,
                },
            }
        )
        if isinstance(answers, Mapping):
            if str(answers.get("decision") or "").strip().lower() == "reject":
                await emit_stage(
                    "collect_brief",
                    "Collecting Subject Brief",
                    "done",
                    "Onboarding cancelled.",
                )
                return {"cancelled": True, "brief_ready": False}
            if answers.get("goal") is not None:
                goal = answers["goal"]
            if answers.get("milestones") is not None:
                milestones = answers["milestones"]
            if answers.get("cadence") is not None:
                cadence = answers["cadence"]
            if isinstance(answers.get("prompt"), str) and answers["prompt"].strip():
                prompt = answers["prompt"].strip()
            if "use_web_search" in answers and isinstance(answers["use_web_search"], bool):
                use_web_search = answers["use_web_search"]

        still_missing = _missing_brief_fields(goal, milestones, cadence)
        if not still_missing:
            await emit_stage(
                "collect_brief",
                "Collecting Subject Brief",
                "done",
                "Subject brief complete.",
            )
        return {
            "prompt": prompt,
            "goal": goal,
            "milestones": milestones,
            "cadence": cadence,
            "use_web_search": use_web_search,
            "brief_ready": not still_missing,
            "cancelled": False,
        }

    def _after_collect(state: OnboardingState) -> str:
        if state.get("cancelled"):
            return "cancel"
        if not state.get("brief_ready"):
            return "collect_brief"
        return "research_sources"

    async def research_sources(state: OnboardingState) -> dict[str, Any]:
        prompt_text = str(state.get("prompt") or "")
        goal_scope = state.get("goal")
        draft_subject = state.get("draft_subject")
        if isinstance(draft_subject, Mapping):
            scope_bits = [prompt_text]
            title = str(draft_subject.get("title") or "").strip()
            description = str(draft_subject.get("description") or "").strip()
            if title:
                scope_bits.append(title)
            if description:
                scope_bits.append(description)
            prompt_text = " ".join(part for part in scope_bits if part)
            if isinstance(draft_subject.get("goal"), Mapping):
                goal_scope = draft_subject.get("goal")
        query = _build_search_query(prompt_text, goal_scope)
        search_errors: list[dict[str, Any]] = []
        discovered: list[dict[str, Any]] = []
        read_sources: list[dict[str, Any]] = []
        primary_ok = False
        await emit_stage(
            "research_sources",
            "Researching Grounded Sources",
            "running",
            f"Searching for '{query[:80]}'...",
        )
        call_id = f"search-{uuid.uuid4().hex[:8]}"
        await emit_tool_activity(
            phase="start",
            call_id=call_id,
            name="search_web",
            input_data={"query": query, "max_results": 5},
        )
        try:
            outcome = await web_search(
                query,
                db_path=db_path,
                max_results=5,
                http_transport=http_transport,
            )
            primary_error = outcome.get("primary_error")
            primary_ok = not bool(primary_error)
            if primary_error:
                search_errors.append(primary_error)
            raw_results = outcome.get("results") or []
            seen_ids: set[str] = set()
            for idx, item in enumerate(raw_results):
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
            await emit_tool_activity(
                phase="end",
                call_id=call_id,
                name="search_web",
                output_data={
                    "provider": outcome.get("provider"),
                    "used_fallback": bool(outcome.get("used_fallback")),
                    "result_count": len(raw_results),
                    "primary_error": primary_error,
                },
                status="ok",
            )
        except AcquisitionError as exc:
            err_dict = exc.to_dict()
            search_errors.append(err_dict)
            await emit_tool_activity(
                phase="end",
                call_id=call_id,
                name="search_web",
                output_data=err_dict,
                status="error",
            )

        for raw_path in state.get("local_paths") or []:
            local_call_id = f"local-{uuid.uuid4().hex[:8]}"
            await emit_tool_activity(
                phase="start",
                call_id=local_call_id,
                name="read_local_doc",
                input_data={"path": raw_path},
            )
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
                await emit_tool_activity(
                    phase="end",
                    call_id=local_call_id,
                    name="read_local_doc",
                    output_data={
                        "source_id": local_src_id,
                        "title": doc["title"],
                        "chars": len(doc["text"]),
                    },
                    status="ok",
                )
            except AcquisitionError as exc:
                err_dict = exc.to_dict()
                search_errors.append(err_dict)
                await emit_tool_activity(
                    phase="end",
                    call_id=local_call_id,
                    name="read_local_doc",
                    output_data=err_dict,
                    status="error",
                )

        fetch_pairs = [
            (str(src["url"]), str(src["id"]))
            for src in discovered
            if isinstance(src.get("url"), str) and src["url"].startswith(("http://", "https://"))
        ][:_MAX_BUILDER_FETCH_URLS]
        for url, source_id in fetch_pairs:
            fetch_call_id = f"fetch-{uuid.uuid4().hex[:8]}"
            await emit_tool_activity(
                phase="start",
                call_id=fetch_call_id,
                name="fetch_url",
                input_data={"url": url},
            )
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
                await emit_tool_activity(
                    phase="end",
                    call_id=fetch_call_id,
                    name="fetch_url",
                    output_data={
                        "url": page.get("url") or url,
                        "title": page.get("title") or "",
                        "chars": len(page.get("markdown") or ""),
                        "truncated": bool(page.get("truncated")),
                    },
                    status="ok",
                )
            except AcquisitionError as exc:
                err_dict = exc.to_dict()
                err_dict["provider"] = err_dict.get("provider") or "fetch"
                err_dict["settings_url"] = None
                search_errors.append(err_dict)
                await emit_tool_activity(
                    phase="end",
                    call_id=fetch_call_id,
                    name="fetch_url",
                    output_data=err_dict,
                    status="error",
                )

        grounding_ready = bool(primary_ok and read_sources)
        marked_sources = _mark_source_read_flags(discovered, read_sources)
        detail = (
            f"Grounded with {len(read_sources)} read source(s)."
            if grounding_ready
            else "Source grounding incomplete; creation stays blocked until research succeeds."
        )
        await emit_stage(
            "research_sources",
            "Researching Grounded Sources",
            "done",
            detail,
        )
        result: dict[str, Any] = {
            "search_sources": marked_sources,
            "read_sources": read_sources,
            "search_errors": search_errors,
            "search_primary_ok": primary_ok,
            "grounding_ready": grounding_ready,
        }
        existing_draft_sources = state.get("draft_sources")
        if isinstance(existing_draft_sources, list) and existing_draft_sources:
            mirror_read = _append_read_source_for_source_urls(marked_sources, read_sources)
            merged = _merge_sources(existing_draft_sources, marked_sources)
            result["draft_sources"] = _mark_source_read_flags(merged, mirror_read)
            result["read_sources"] = mirror_read
        return result

    async def draft_curriculum(state: OnboardingState) -> dict[str, Any]:
        if model_resolver is None:
            raise RuntimeError("Model resolver is required to execute onboarding graph.")
        model_label = str(state.get("model_id") or "model")
        await emit_stage(
            "draft_curriculum",
            "Drafting Curriculum",
            "running",
            f"Generating curriculum draft with {model_label}...",
        )
        model = model_resolver(
            str(state.get("provider_id") or ""),
            str(state.get("model_id") or ""),
            str(state.get("thread_id") or "onboarding"),
        )
        discovered_sources = list(state.get("search_sources") or [])
        read_sources = list(state.get("read_sources") or [])
        brief_payload = {
            "prompt": state.get("prompt") or "",
            "goal": state.get("goal"),
            "milestones": state.get("milestones"),
            "cadence": state.get("cadence"),
            "candidate_sources": discovered_sources,
            "read_sources": read_sources,
            "grounding_ready": bool(state.get("grounding_ready")),
        }
        messages = [
            SystemMessage(content=_SYSTEM_PROMPT),
            HumanMessage(content=json.dumps(brief_payload, ensure_ascii=False)),
        ]
        response = await model.ainvoke(messages)
        parsed = extract_json_payload(extract_text_content(response), expect_dict=True)

        validation_errors: list[str] = []
        if parsed is None:
            validation_errors.append(
                "Model did not return a valid JSON curriculum draft. Edit the draft below or cancel."
            )
            subject_raw: dict[str, Any] = _apply_brief_defaults(
                {}, state.get("goal"), state.get("milestones"), state.get("cadence")
            )
            topics_raw: list[dict[str, Any]] = []
            sources_raw: list[dict[str, Any]] = discovered_sources
        else:
            raw_subj = parsed.get("subject") if isinstance(parsed.get("subject"), Mapping) else {}
            subject_raw = _apply_brief_defaults(
                dict(raw_subj),
                state.get("goal"),
                state.get("milestones"),
                state.get("cadence"),
            )
            topics_raw = parsed.get("topics") if isinstance(parsed.get("topics"), list) else []
            sources_raw = parsed.get("sources") if isinstance(parsed.get("sources"), list) else []

        norm_subject, norm_topics, norm_sources = normalize_onboarding_draft(
            subject_raw, topics_raw, sources_raw
        )
        norm_sources = _merge_sources(norm_sources, discovered_sources)
        read_sources = _append_read_source_for_source_urls(norm_sources, read_sources)
        norm_sources = _mark_source_read_flags(norm_sources, read_sources)
        _, check_errors = validate_onboarding_draft(
            db_path, norm_subject, norm_topics, norm_sources
        )
        validation_errors.extend(check_errors)

        draft_detail = (
            f"Drafted {len(norm_topics)} topic(s) with {len(validation_errors)} issue(s)."
            if validation_errors
            else f"Drafted {len(norm_topics)} valid topic(s)."
        )
        await emit_stage(
            "draft_curriculum",
            "Drafting Curriculum",
            "done",
            draft_detail,
        )
        return {
            "draft_subject": norm_subject,
            "draft_topics": norm_topics,
            "draft_sources": norm_sources,
            "validation_errors": validation_errors,
            "search_errors": list(state.get("search_errors") or []),
            "read_sources": read_sources,
        }

    async def review_draft(state: OnboardingState) -> dict[str, Any]:
        await emit_stage(
            "review_draft",
            "Reviewing Curriculum Draft",
            "running",
            "Waiting for review…",
        )
        decision_payload = interrupt(
            {
                "kind": "curriculum_onboarding_review",
                "subject": state.get("draft_subject") or {},
                "topics": state.get("draft_topics") or [],
                "sources": state.get("draft_sources") or [],
                "search_errors": state.get("search_errors") or [],
                "validation_errors": state.get("validation_errors") or [],
                "grounding_ready": bool(state.get("grounding_ready")),
                "read_sources": state.get("read_sources") or [],
            }
        )
        return {"review_response": decision_payload}

    async def process_review(state: OnboardingState) -> dict[str, Any]:
        await emit_stage(
            "review_draft",
            "Reviewing Curriculum Draft",
            "validating",
            "Validating reviewed curriculum...",
        )
        resp = state.get("review_response")
        if not isinstance(resp, Mapping):
            await emit_stage(
                "review_draft",
                "Reviewing Curriculum Draft",
                "running",
                "Invalid review payload; waiting for review…",
            )
            return {
                "review_outcome": "retry",
                "validation_errors": [
                    "Resume payload must be a JSON object with 'decision': 'approve' or 'reject'."
                ],
            }

        decision = str(resp.get("decision") or "").strip().lower()
        if decision == "reject":
            await emit_stage(
                "review_draft",
                "Reviewing Curriculum Draft",
                "done",
                "Curriculum onboarding cancelled.",
            )
            return {"review_outcome": "rejected"}

        subj_in = resp["subject"] if "subject" in resp and resp["subject"] is not None else state.get("draft_subject")
        topics_in = resp["topics"] if "topics" in resp and resp["topics"] is not None else state.get("draft_topics")
        sources_in = resp["sources"] if "sources" in resp and resp["sources"] is not None else state.get("draft_sources")
        norm_subject, norm_topics, norm_sources = normalize_onboarding_draft(
            subj_in if isinstance(subj_in, Mapping) else {},
            topics_in if isinstance(topics_in, list) else [],
            sources_in if isinstance(sources_in, list) else [],
        )

        if decision == "retry_research":
            await emit_stage(
                "review_draft",
                "Reviewing Curriculum Draft",
                "running",
                "Refreshing grounded source research…",
            )
            return {
                "review_outcome": "retry_research",
                "draft_subject": norm_subject,
                "draft_topics": norm_topics,
                "draft_sources": norm_sources,
                "validation_errors": [],
            }

        if decision != "approve":
            await emit_stage(
                "review_draft",
                "Reviewing Curriculum Draft",
                "running",
                f"Unsupported decision '{decision}'; waiting for review…",
            )
            return {
                "review_outcome": "retry",
                "validation_errors": [
                    f"Unsupported decision '{decision}'. Expected 'approve', 'retry_research', or 'reject'."
                ],
            }

        import_req, errors = validate_onboarding_draft(
            db_path, norm_subject, norm_topics, norm_sources
        )
        all_errors = list(errors or [])
        if not bool(state.get("grounding_ready")) or not state.get("read_sources"):
            all_errors.append(
                "AI creation requires grounded source material. Configure a working search provider "
                "and retry source research before creating the Subject."
            )
        if all_errors or import_req is None:
            await emit_stage(
                "review_draft",
                "Reviewing Curriculum Draft",
                "running",
                f"{len(all_errors or [1])} validation issue(s) found; waiting for review…",
            )
            return {
                "review_outcome": "retry",
                "draft_subject": norm_subject,
                "draft_topics": norm_topics,
                "draft_sources": norm_sources,
                "validation_errors": all_errors or ["Invalid curriculum draft."],
            }

        try:
            created_id = import_subject_atomic(db_path, import_req)
        except SubjectImportError as exc:
            await emit_stage(
                "review_draft",
                "Reviewing Curriculum Draft",
                "running",
                f"Save failed: {exc.detail}",
            )
            return {
                "review_outcome": "retry",
                "draft_subject": norm_subject,
                "draft_topics": norm_topics,
                "draft_sources": norm_sources,
                "validation_errors": [exc.detail],
            }

        await emit_stage(
            "review_draft",
            "Reviewing Curriculum Draft",
            "done",
            f"Created Subject '{import_req.subject.title}'.",
        )
        topic_count = len(import_req.topics)
        subtopic_count = sum(len(t.subtopics) for t in import_req.topics)
        return {
            "review_outcome": "approved",
            "draft_subject": norm_subject,
            "draft_topics": norm_topics,
            "draft_sources": norm_sources,
            "validation_errors": [],
            "created_subject_id": created_id,
            "cancelled": False,
            "summary": (
                f"Created Subject '{import_req.subject.title}' ({created_id}) "
                f"with {topic_count} topic(s) and {subtopic_count} subtopic(s)."
            ),
        }

    def _after_review(state: OnboardingState) -> str:
        outcome = state.get("review_outcome")
        if outcome == "approved":
            return END
        if outcome == "rejected":
            return "cancel"
        if outcome == "retry_research":
            return "research_sources"
        return "review_draft"

    def _after_research(state: OnboardingState) -> str:
        if state.get("draft_subject"):
            return "review_draft"
        return "draft_curriculum"

    async def cancel_onboarding(_state: OnboardingState) -> dict[str, Any]:
        return {
            "created_subject_id": None,
            "cancelled": True,
            "summary": "Curriculum onboarding cancelled; no Subject was created.",
        }

    builder = StateGraph(OnboardingState)
    builder.add_node("collect_brief", collect_brief)
    builder.add_node("research_sources", research_sources)
    builder.add_node("draft_curriculum", draft_curriculum)
    builder.add_node("review_draft", review_draft)
    builder.add_node("process_review", process_review)
    builder.add_node("cancel", cancel_onboarding)

    builder.add_edge(START, "collect_brief")
    builder.add_conditional_edges(
        "collect_brief",
        _after_collect,
        {
            "cancel": "cancel",
            "collect_brief": "collect_brief",
            "research_sources": "research_sources",
        },
    )
    builder.add_conditional_edges(
        "research_sources",
        _after_research,
        {
            "review_draft": "review_draft",
            "draft_curriculum": "draft_curriculum",
        },
    )
    builder.add_edge("draft_curriculum", "review_draft")
    builder.add_edge("review_draft", "process_review")
    builder.add_conditional_edges(
        "process_review",
        _after_review,
        {
            END: END,
            "cancel": "cancel",
            "review_draft": "review_draft",
            "research_sources": "research_sources",
        },
    )
    builder.add_edge("cancel", END)

    return builder.compile(checkpointer=checkpointer)
