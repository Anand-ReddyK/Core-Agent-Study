"""Topic/section-batched LangGraph research agent with interrupt() approval."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from contextlib import closing
from pathlib import Path
import sqlite3
from typing import Annotated, Any, TypedDict
import uuid

import httpx
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command, interrupt

from app.db import connect_db, load_json
from app.domain.knowledge_packs import (
    commit_research_batch,
    list_subject_source_ids,
    validate_pack_draft,
)
from app.errors import ApiProblem
from app.runtime._llm_json import (
    dedupe_strs as _dedupe_strs,
    extract_json_payload as _extract_json_payload,
    extract_text_content as _extract_text_content,
    slugify as _slugify,
)
from app.runtime.acquisition import (
    AcquisitionError,
    fetch_url_markdown,
    read_local_document,
    web_search,
)
from app.runtime.chat_graph import ModelResolver
from app.runtime.streaming import emit_stage, emit_tool_activity

_MAX_FETCH_URLS = 3
_EXCERPT_CHAR_LIMIT = 4_000
_SUPPORTED_CLAIM_TYPES = (
    "technical_semantics",
    "implementation_behavior",
    "default_value",
    "exclusivity",
    "performance",
    "fact",
    "definition",
    "invariant",
    "tradeoff",
    "procedure",
)


class ResearchState(TypedDict, total=False):
    """Checkpointed state for the Topic-batch research LangGraph workflow."""

    messages: Annotated[list[BaseMessage], add_messages]
    provider_id: str
    model_id: str
    session_id: str
    subject_id: str
    subject_title: str | None
    subject_goal: dict[str, Any]
    subject_milestones: list[dict[str, Any]]
    topic_id: str | None
    topic_title: str | None
    target_subtopic_ids: list[str]
    target_subtopics: list[dict[str, Any]]
    local_paths: list[str]
    instructions: str
    sources: list[dict[str, Any]]
    read_sources: list[dict[str, Any]]
    grounding_ready: bool
    packs: list[dict[str, Any]]
    search_errors: list[dict[str, Any]]
    validation_errors: list[str]
    gathered_context: str
    decision: str | None


def _dedupe_sources(sources: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    by_id: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for src in sources:
        if not isinstance(src, dict):
            continue
        sid = str(src.get("id") or "").strip()
        if not sid:
            continue
        normalized = dict(src)
        normalized["id"] = sid
        if sid not in by_id:
            order.append(sid)
            by_id[sid] = normalized
        else:
            merged = dict(by_id[sid])
            for key, val in normalized.items():
                if val is not None and val != "" and (merged.get(key) in (None, "")):
                    merged[key] = val
            by_id[sid] = merged
    return [by_id[sid] for sid in order]


def _apply_read_provenance(
    sources: Iterable[dict[str, Any]],
    read_sources: Iterable[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Mark source entries read and mirror read excerpts onto URL-equivalent source IDs."""
    read_list = [dict(item) for item in read_sources if isinstance(item, dict)]
    read_ids = {
        str(item.get("source_id") or item.get("id")).strip()
        for item in read_list
        if str(item.get("source_id") or item.get("id") or "").strip()
    }
    read_urls = {
        str(item.get("url")).strip()
        for item in read_list
        if isinstance(item.get("url"), str) and item.get("url").strip()
    }
    marked_sources: list[dict[str, Any]] = []
    for source in sources:
        if not isinstance(source, dict):
            continue
        entry = dict(source)
        sid = str(entry.get("id") or "").strip()
        url = str(entry.get("url") or "").strip()
        entry["read"] = bool((sid and sid in read_ids) or (url and url in read_urls))
        marked_sources.append(entry)

    by_url = {
        str(item.get("url")).strip(): item
        for item in read_list
        if isinstance(item.get("url"), str) and item.get("url").strip()
    }
    seen_ids = {
        str(item.get("source_id") or item.get("id")).strip()
        for item in read_list
        if str(item.get("source_id") or item.get("id") or "").strip()
    }
    for entry in marked_sources:
        if not entry.get("read"):
            continue
        sid = str(entry.get("id") or "").strip()
        url = str(entry.get("url") or "").strip()
        if not sid or sid in seen_ids:
            continue
        read_entry = by_url.get(url)
        if not read_entry:
            continue
        mirrored = dict(read_entry)
        mirrored["id"] = sid
        mirrored["source_id"] = sid
        mirrored["title"] = entry.get("title") or read_entry.get("title") or sid
        read_list.append(mirrored)
        seen_ids.add(sid)
    return marked_sources, read_list


def _grounding_errors(
    packs: Any,
    read_sources: Iterable[dict[str, Any]],
) -> list[str]:
    read_ids = {
        str(item.get("source_id") or item.get("id")).strip()
        for item in read_sources
        if isinstance(item, dict) and str(item.get("source_id") or item.get("id") or "").strip()
    }
    if not read_ids:
        return [
            "Knowledge Pack drafts require at least one successfully read source. "
            "Configure a working search provider, fetch a registered source, or read an approved local document before approving."
        ]
    errors: list[str] = []
    if not isinstance(packs, list):
        return errors
    for pack in packs:
        if not isinstance(pack, dict):
            continue
        cited: set[str] = set()
        for src in pack.get("sources") or []:
            if isinstance(src, str) and src.strip():
                cited.add(src.strip())
            elif isinstance(src, dict):
                sid = src.get("source_id") or src.get("id")
                if isinstance(sid, str) and sid.strip():
                    cited.add(sid.strip())
        for claim in pack.get("claims") or []:
            if not isinstance(claim, dict):
                continue
            for scoped in claim.get("source_ids") or []:
                if isinstance(scoped, str) and scoped.strip():
                    cited.add(scoped.strip())
        subtopic_id = str(pack.get("subtopic_id") or "<unknown>")
        if not (cited & read_ids):
            available = ", ".join(sorted(read_ids))
            errors.append(
                f"[{subtopic_id}] Pack must cite at least one successfully read source ({available}); offered links alone cannot activate a pack."
            )
    return errors


def _select_topic_subtopics(
    con: Any,
    subject_id: str,
    topic_id: str,
) -> tuple[str | None, list[dict[str, Any]]]:
    topic_row = con.execute(
        "SELECT id, title FROM topics WHERE id = ? AND subject_id = ?",
        (topic_id, subject_id),
    ).fetchone()
    if topic_row is None:
        return None, []
    rows = con.execute(
        """
        SELECT
            s.id, s.title, s.description, s.topic_id, s.outcomes_json,
            kp.status AS kp_status, kp.active_revision AS active_revision
        FROM subtopics s
        LEFT JOIN knowledge_packs kp ON kp.subtopic_id = s.id AND kp.subject_id = s.subject_id
        WHERE s.subject_id = ? AND s.topic_id = ?
        ORDER BY s.order_index ASC, s.id ASC
        """,
        (subject_id, topic_id),
    ).fetchall()
    unpacked = [
        r
        for r in rows
        if not (
            r["kp_status"] == "active"
            and r["active_revision"] is not None
            and int(r["active_revision"]) >= 1
        )
    ]
    chosen = unpacked if unpacked else rows
    return (
        str(topic_row["title"]),
        [
            {
                "id": str(r["id"]),
                "title": str(r["title"]),
                "description": str(r["description"] or ""),
                "topic_id": str(r["topic_id"]),
                "outcomes": load_json(r["outcomes_json"], {}),
            }
            for r in chosen
        ],
    )


def _resolve_targets_from_db(
    db_path: Path,
    state: ResearchState,
) -> dict[str, Any]:
    with closing(connect_db(db_path)) as con:
        subject_id = (state.get("subject_id") or "").strip()
        session_targets: list[str] = []
        session_id = state.get("session_id") or ""
        if session_id:
            sess_row = con.execute(
                "SELECT subject_id, targets_json FROM sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
            if sess_row is not None:
                if not subject_id:
                    subject_id = str(sess_row["subject_id"])
                loaded = load_json(sess_row["targets_json"], [])
                if isinstance(loaded, list):
                    session_targets = [str(x).strip() for x in loaded if str(x).strip()]

        topic_id = (state.get("topic_id") or "").strip() or None
        topic_title: str | None = state.get("topic_title")
        if topic_id and not topic_title:
            t_row = con.execute(
                "SELECT title FROM topics WHERE id = ? AND subject_id = ?",
                (topic_id, subject_id),
            ).fetchone()
            if t_row is not None:
                topic_title = str(t_row["title"])

        subject_row = con.execute(
            "SELECT title, goal_json, milestones_json FROM subjects WHERE id = ?",
            (subject_id,),
        ).fetchone()
        subject_title = str(subject_row["title"]) if subject_row is not None else subject_id
        subject_goal = load_json(subject_row["goal_json"], {}) if subject_row is not None else {}
        subject_milestones = (
            load_json(subject_row["milestones_json"], []) if subject_row is not None else []
        )

        explicit_subtopics = _dedupe_strs(state.get("target_subtopic_ids") or [])
        resolved: list[dict[str, Any]] = []

        if explicit_subtopics or (not topic_id and session_targets):
            candidates = explicit_subtopics or session_targets
            seen_ids: set[str] = set()
            for entry in candidates:
                is_topic = con.execute(
                    "SELECT id, title FROM topics WHERE id = ? AND subject_id = ?",
                    (entry, subject_id),
                ).fetchone()
                if is_topic is not None:
                    t_title, t_subs = _select_topic_subtopics(con, subject_id, entry)
                    if topic_id is None:
                        topic_id = str(is_topic["id"])
                        topic_title = t_title
                    for sub in t_subs:
                        if sub["id"] not in seen_ids:
                            seen_ids.add(sub["id"])
                            resolved.append(sub)
                    continue

                sub_row = con.execute(
                    """
                    SELECT s.id, s.title, s.description, s.topic_id, s.outcomes_json,
                           t.title AS topic_title
                    FROM subtopics s
                    JOIN topics t ON t.id = s.topic_id
                    WHERE s.id = ? AND s.subject_id = ?
                    """,
                    (entry, subject_id),
                ).fetchone()
                if sub_row is not None and str(sub_row["id"]) not in seen_ids:
                    seen_ids.add(str(sub_row["id"]))
                    if topic_id is None:
                        topic_id = str(sub_row["topic_id"])
                        topic_title = str(sub_row["topic_title"])
                    resolved.append(
                        {
                            "id": str(sub_row["id"]),
                            "title": str(sub_row["title"]),
                            "description": str(sub_row["description"] or ""),
                            "topic_id": str(sub_row["topic_id"]),
                            "outcomes": load_json(sub_row["outcomes_json"], {}),
                        }
                    )
        elif topic_id:
            topic_title, resolved = _select_topic_subtopics(con, subject_id, topic_id)

        instructions = (state.get("instructions") or "").strip()
        if not instructions:
            for msg in reversed(state.get("messages") or []):
                if isinstance(msg, HumanMessage):
                    instructions = _extract_text_content(msg).strip()
                    break

        return {
            "subject_id": subject_id,
            "subject_title": subject_title,
            "subject_goal": subject_goal if isinstance(subject_goal, dict) else {},
            "subject_milestones": subject_milestones if isinstance(subject_milestones, list) else [],
            "topic_id": topic_id,
            "topic_title": topic_title,
            "target_subtopic_ids": [s["id"] for s in resolved],
            "target_subtopics": resolved,
            "instructions": instructions,
        }


def _load_registered_sources(db_path: Path, subject_id: str) -> list[dict[str, Any]]:
    with closing(connect_db(db_path)) as con:
        rows = con.execute(
            """
            SELECT s.id, s.title, s.url, s.authority_type, s.evidence_quality, s.status
            FROM sources s
            JOIN source_subjects ss ON ss.source_id = s.id
            WHERE ss.subject_id = ?
            ORDER BY s.id ASC
            """,
            (subject_id,),
        ).fetchall()
    return [
        {
            "id": str(r["id"]),
            "title": str(r["title"] or r["id"]),
            "url": r["url"],
            "authority_type": str(r["authority_type"]),
            "evidence_quality": str(r["evidence_quality"]),
            "status": str(r["status"]),
            "registered": True,
        }
        for r in rows
    ]


def _normalize_draft_packs(
    parsed: Any,
    target_subtopic_ids: list[str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    extra_sources: list[dict[str, Any]] = []
    packs: list[dict[str, Any]] = []
    parse_errors: list[str] = []

    if parsed is None:
        parse_errors.append("Model response did not contain valid JSON Knowledge Pack drafts.")
        return packs, extra_sources, parse_errors

    if isinstance(parsed, dict):
        if isinstance(parsed.get("sources"), list):
            extra_sources = [s for s in parsed["sources"] if isinstance(s, dict)]
        if isinstance(parsed.get("packs"), list):
            raw_packs = parsed["packs"]
        elif "claims" in parsed or "subtopic_id" in parsed or "target" in parsed:
            raw_packs = [parsed]
        else:
            parse_errors.append("JSON draft object must contain a 'packs' array.")
            return packs, extra_sources, parse_errors
    elif isinstance(parsed, list):
        raw_packs = parsed
    else:
        parse_errors.append("JSON draft must be an object or array of Knowledge Pack drafts.")
        return packs, extra_sources, parse_errors

    for idx, item in enumerate(raw_packs):
        if not isinstance(item, dict):
            parse_errors.append(f"packs[{idx}] must be an object.")
            continue
        pack = dict(item)
        if not pack.get("subtopic_id") and isinstance(pack.get("target"), str):
            pack["subtopic_id"] = pack["target"]
        if not pack.get("subtopic_id") and idx < len(target_subtopic_ids):
            pack["subtopic_id"] = target_subtopic_ids[idx]
        packs.append(pack)

    return packs, extra_sources, parse_errors


def _validate_batch_drafts(
    db_path: Path,
    subject_id: str,
    packs: Any,
    sources: list[dict[str, Any]],
) -> list[str]:
    if not isinstance(packs, list) or len(packs) == 0:
        return ["At least one Knowledge Pack draft is required before approval."]
    with closing(connect_db(db_path)) as con:
        registered_ids = list_subject_source_ids(con, subject_id)
    candidate_ids = {
        str(s.get("id")).strip()
        for s in sources
        if isinstance(s, dict) and str(s.get("id") or "").strip()
    }
    valid_source_ids = registered_ids | candidate_ids
    errors: list[str] = []
    for pack in packs:
        errors.extend(validate_pack_draft(pack, valid_source_ids=valid_source_ids))
    return errors


def _derive_outcome_keys(state: ResearchState) -> list[str]:
    keys: list[str] = []
    for target in state.get("target_subtopics") or []:
        outcomes = target.get("outcomes")
        if isinstance(outcomes, dict):
            for k in outcomes.keys():
                if isinstance(k, str) and k.strip():
                    keys.append(k.strip())
    if not keys:
        for milestone in state.get("subject_milestones") or []:
            if isinstance(milestone, dict):
                mid = str(milestone.get("id") or milestone.get("label") or "").strip()
                if mid:
                    keys.append(_slugify(mid, "outcome"))
    if not keys:
        goal = state.get("subject_goal") or {}
        if isinstance(goal, dict):
            depth = str(goal.get("target_depth") or "").strip()
            if depth:
                keys.append(_slugify(depth, "core"))
    return _dedupe_strs(keys) or ["core"]


def _build_draft_prompt(state: ResearchState) -> list[BaseMessage]:
    targets = state.get("target_subtopics") or []
    sources = state.get("sources") or []
    outcome_keys = _derive_outcome_keys(state)
    outcomes_example = ", ".join(f'"{k}": "..."' for k in outcome_keys[:4])
    claim_types_str = "|".join(_SUPPORTED_CLAIM_TYPES)
    target_lines = [
        f"- {t['id']}: {t['title']}"
        + (f" — {t['description']}" if t.get("description") else "")
        for t in targets
    ]
    source_lines = [
        f"- {s['id']}: {s.get('title') or s['id']} ({s.get('url') or s.get('local_path') or 'no-url'}) "
        + ("[read]" if s.get("read") else "[offered link only]")
        for s in sources
    ]
    system_prompt = (
        "You are a technical CS research agent drafting curated Knowledge Packs. "
        "Return ONLY valid JSON with shape:\n"
        '{"sources": [{"id": "...", "title": "...", "url": "...", "authority_type": "reference", "evidence_quality": "reference"}], '
        '"packs": [{"subtopic_id": "...", "title": "...", "version_scope": "...", '
        f'"valid_until": "YYYY-MM-DD", "outcomes": {{{outcomes_example}}}, '
        f'"sources": ["SOURCE_ID"], "claims": [{{"claim_id": "C-1", "claim_type": "{claim_types_str}", '
        '"statement": "...", "scope": {}, "source_ids": ["SOURCE_ID"], '
        '"locators": [{"source_id": "SOURCE_ID", "section": "...", "url": "..."}]}], '
        '"misconceptions": [{"misconception_id": "M-1", "misconception": "...", "correction": "...", '
        '"claim_ids": ["C-1"], "source_ids": ["SOURCE_ID"]}]}]}.\n'
        "Every claim MUST cite valid source_ids from the gathered or proposed sources and non-empty locators covering every cited source_id. "
        "Prefer sources marked [read] and cite them for grounded packs; offered links alone are not sufficient research material."
    )
    user_parts = [
        f"Subject: {state.get('subject_title') or state.get('subject_id')}",
        f"Topic: {state.get('topic_title') or state.get('topic_id') or '(custom batch)'}",
        "Target subtopics:\n" + ("\n".join(target_lines) or "(none)"),
        "Available sources:\n" + ("\n".join(source_lines) or "(none)"),
    ]
    if state.get("instructions"):
        user_parts.append(f"Learner instructions: {state['instructions']}")
    if state.get("gathered_context"):
        user_parts.append("Gathered source excerpts:\n" + state["gathered_context"])
    return [
        SystemMessage(content=system_prompt),
        HumanMessage(content="\n\n".join(user_parts)),
    ]


def _select_fetch_urls(
    registered_urls: list[str],
    discovered_urls: list[str],
    limit: int = _MAX_FETCH_URLS,
) -> list[str]:
    """Reserve fetch slots for newly discovered search URLs so registered sources don't starve them."""
    chosen: list[str] = []
    reg_quota = 1 if discovered_urls else limit
    for url in _dedupe_strs(registered_urls)[:reg_quota]:
        if url not in chosen:
            chosen.append(url)
    for url in _dedupe_strs(discovered_urls):
        if len(chosen) >= limit:
            break
        if url not in chosen:
            chosen.append(url)
    for url in _dedupe_strs(registered_urls):
        if len(chosen) >= limit:
            break
        if url not in chosen:
            chosen.append(url)
    return chosen


def build_research_graph(
    checkpointer: BaseCheckpointSaver | None,
    *,
    db_path: Path,
    model_resolver: ModelResolver | None = None,
    http_transport: httpx.AsyncBaseTransport | None = None,
    allowed_roots: Sequence[str | Path] | None = None,
) -> CompiledStateGraph:
    """Build the Topic-batch research LangGraph workflow with human review interrupt()."""

    async def resolve_targets_node(state: ResearchState) -> dict[str, Any]:
        await emit_stage(
            "resolve_targets",
            "Resolving Research Targets",
            "running",
            "Loading subject, topic, and subtopic definitions...",
        )
        result = _resolve_targets_from_db(db_path, state)
        subtopic_count = len(result.get("target_subtopics") or [])
        await emit_stage(
            "resolve_targets",
            "Resolving Research Targets",
            "done",
            f"Resolved {subtopic_count} subtopic(s).",
        )
        return result

    async def gather_sources_node(state: ResearchState) -> dict[str, Any]:
        subject_id = state.get("subject_id") or ""
        subject_label = (state.get("subject_title") or subject_id).strip()
        await emit_stage(
            "gather_sources",
            "Gathering Sources",
            "running",
            "Loading registered sources...",
        )
        sources = _load_registered_sources(db_path, subject_id)
        search_errors: list[dict[str, Any]] = []
        read_sources: list[dict[str, Any]] = []
        context_sections: list[str] = []
        registered_urls: list[str] = []
        discovered_urls: list[str] = []
        fetched_count = 0

        for src in sources:
            url = src.get("url")
            if isinstance(url, str) and url.startswith(("http://", "https://")):
                registered_urls.append(url)

        for raw_path in state.get("local_paths") or []:
            call_id = f"local-{uuid.uuid4().hex[:8]}"
            await emit_tool_activity(
                phase="start",
                call_id=call_id,
                name="read_local_doc",
                input_data={"path": raw_path},
            )
            try:
                doc = read_local_document(raw_path, allowed_roots=allowed_roots)
                local_src_id = f"local-{_slugify(Path(doc['path']).stem, 'doc')}"
                sources.append(
                    {
                        "id": local_src_id,
                        "title": doc["title"],
                        "url": None,
                        "local_path": doc["path"],
                        "authority_type": "reference",
                        "evidence_quality": "reference",
                        "status": "active",
                        "read": True,
                    }
                )
                excerpt = doc["text"][:_EXCERPT_CHAR_LIMIT]
                context_sections.append(
                    f"### Local Document: {doc['title']} ({local_src_id})\n{excerpt}"
                )
                if excerpt.strip():
                    read_sources.append(
                        {
                            "id": local_src_id,
                            "source_id": local_src_id,
                            "title": doc["title"],
                            "url": None,
                            "local_path": doc["path"],
                            "kind": "local_document",
                            "excerpt": excerpt,
                        }
                    )
                await emit_tool_activity(
                    phase="end",
                    call_id=call_id,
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
                    call_id=call_id,
                    name="read_local_doc",
                    output_data=err_dict,
                    status="error",
                )

        topic_label = state.get("topic_title") or ""
        subtopic_labels = [s["title"] for s in (state.get("target_subtopics") or [])]
        query_terms = " ".join(p for p in [subject_label, topic_label, *subtopic_labels[:2]] if p).strip()
        if query_terms:
            call_id = f"search-{uuid.uuid4().hex[:8]}"
            await emit_tool_activity(
                phase="start",
                call_id=call_id,
                name="search_web",
                input_data={"query": query_terms, "max_results": 5},
            )
            try:
                search_data = await web_search(
                    query_terms,
                    db_path=db_path,
                    max_results=5,
                    http_transport=http_transport,
                )
                if search_data.get("primary_error"):
                    search_errors.append(search_data["primary_error"])
                raw_results = search_data.get("results") or []
                for idx, item in enumerate(raw_results):
                    url = str(item.get("url") or "").strip()
                    title = str(item.get("title") or url).strip()
                    snippet = str(item.get("snippet") or "").strip()
                    if not url:
                        continue
                    src_id = f"web-{_slugify(title, f'result-{idx + 1}')}"
                    sources.append(
                        {
                            "id": src_id,
                            "title": title,
                            "url": url,
                            "snippet": snippet,
                            "authority_type": "reference",
                            "evidence_quality": "reference",
                            "status": "draft",
                        }
                    )
                    if url not in registered_urls and url not in discovered_urls:
                        discovered_urls.append(url)
                await emit_tool_activity(
                    phase="end",
                    call_id=call_id,
                    name="search_web",
                    output_data={
                        "provider": search_data.get("provider"),
                        "used_fallback": bool(search_data.get("used_fallback")),
                        "result_count": len(raw_results),
                        "primary_error": search_data.get("primary_error"),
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

        urls_to_fetch = _select_fetch_urls(registered_urls, discovered_urls)
        source_id_by_url: dict[str, str] = {}
        for src in sources:
            src_url = str(src.get("url") or "").strip()
            src_id = str(src.get("id") or "").strip()
            if src_url and src_id and src_url not in source_id_by_url:
                source_id_by_url[src_url] = src_id
        for url in urls_to_fetch:
            call_id = f"fetch-{uuid.uuid4().hex[:8]}"
            await emit_tool_activity(
                phase="start",
                call_id=call_id,
                name="fetch_url",
                input_data={"url": url},
            )
            try:
                page = await fetch_url_markdown(
                    url,
                    http_transport=http_transport,
                    max_chars=_EXCERPT_CHAR_LIMIT,
                )
                heading = page.get("title") or url
                excerpt = str(page.get("markdown") or "")[:_EXCERPT_CHAR_LIMIT]
                context_sections.append(f"### Web Page: {heading} ({url})\n{excerpt}")
                source_id = source_id_by_url.get(url)
                if source_id and excerpt.strip():
                    read_sources.append(
                        {
                            "id": source_id,
                            "source_id": source_id,
                            "title": heading,
                            "url": page.get("url") or url,
                            "kind": "web_page",
                            "excerpt": excerpt,
                        }
                    )
                fetched_count += 1
                await emit_tool_activity(
                    phase="end",
                    call_id=call_id,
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
                if exc.code in {"auth_error", "quota_exceeded", "network_error"}:
                    search_errors.append(err_dict)
                await emit_tool_activity(
                    phase="end",
                    call_id=call_id,
                    name="fetch_url",
                    output_data=err_dict,
                    status="error",
                )

        deduped_sources = _dedupe_sources(sources)
        deduped_sources, read_sources = _apply_read_provenance(deduped_sources, read_sources)
        grounding_ready = bool(read_sources)
        await emit_stage(
            "gather_sources",
            "Gathering Sources",
            "done",
            (
                f"Loaded {len(deduped_sources)} source(s); fetched {fetched_count} page(s); "
                f"{len(read_sources)} source(s) actually read."
            ),
        )
        return {
            "sources": deduped_sources,
            "read_sources": read_sources,
            "grounding_ready": grounding_ready,
            "search_errors": search_errors,
            "gathered_context": "\n\n".join(context_sections),
        }

    async def draft_packs_node(state: ResearchState) -> dict[str, Any]:
        if model_resolver is None:
            raise RuntimeError("Model resolver is required to execute research graph.")
        subtopic_count = len(state.get("target_subtopic_ids") or state.get("target_subtopics") or [])
        model_label = state.get("model_id") or "model"
        await emit_stage(
            "draft_packs",
            "Drafting Knowledge Packs",
            "running",
            f"Generating drafts for {subtopic_count} subtopic(s) with {model_label}...",
        )
        model = model_resolver(
            state["provider_id"],
            state["model_id"],
            state["session_id"],
        )
        prompt_messages = _build_draft_prompt(state)
        response = await model.ainvoke(prompt_messages)
        raw_text = _extract_text_content(response)
        parsed = _extract_json_payload(raw_text)
        packs, extra_sources, parse_errors = _normalize_draft_packs(
            parsed,
            state.get("target_subtopic_ids") or [],
        )
        merged_sources = _dedupe_sources([*(state.get("sources") or []), *extra_sources])
        merged_sources, read_sources = _apply_read_provenance(
            merged_sources,
            state.get("read_sources") or [],
        )
        validation_errors = list(parse_errors)
        if packs:
            validation_errors.extend(
                _validate_batch_drafts(db_path, state.get("subject_id") or "", packs, merged_sources)
            )
            validation_errors.extend(_grounding_errors(packs, read_sources))
        elif not validation_errors:
            validation_errors.append("No Knowledge Pack drafts were generated.")
        summary_detail = (
            f"Drafted {len(packs)} pack(s) with {len(validation_errors)} validation issue(s)."
            if validation_errors
            else f"Drafted {len(packs)} valid pack(s)."
        )
        await emit_stage(
            "draft_packs",
            "Drafting Knowledge Packs",
            "done",
            summary_detail,
        )
        return {
            "sources": merged_sources,
            "read_sources": read_sources,
            "grounding_ready": bool(read_sources),
            "packs": packs,
            "validation_errors": validation_errors,
        }

    async def review_and_commit_node(state: ResearchState) -> Command:
        payload: dict[str, Any] = {
            "kind": "research_pack_review",
            "subject_id": state.get("subject_id"),
            "topic_id": state.get("topic_id"),
            "topic_title": state.get("topic_title"),
            "target_subtopic_ids": state.get("target_subtopic_ids") or [],
            "packs": state.get("packs") or [],
            "sources": state.get("sources") or [],
            "read_sources": state.get("read_sources") or [],
            "grounding_ready": bool(state.get("grounding_ready")),
            "search_errors": state.get("search_errors") or [],
            "validation_errors": state.get("validation_errors") or [],
        }
        await emit_stage(
            "review_and_commit",
            "Review & Commit",
            "running",
            "Waiting for review…",
        )
        resume_val = interrupt(payload)

        await emit_stage(
            "review_and_commit",
            "Review & Commit",
            "validating",
            "Validating review decision and packs...",
        )

        if not isinstance(resume_val, dict):
            await emit_stage(
                "review_and_commit",
                "Review & Commit",
                "running",
                "Invalid review payload; waiting for review…",
            )
            return Command(
                goto="review_and_commit",
                update={
                    "validation_errors": [
                        "Resume payload must be an object with decision 'approve' or 'reject'."
                    ]
                },
            )

        decision = str(resume_val.get("decision") or "").strip().lower()
        if decision == "reject":
            await emit_stage(
                "review_and_commit",
                "Review & Commit",
                "done",
                "Research batch rejected. No Knowledge Packs were saved.",
            )
            return Command(
                goto=END,
                update={
                    "decision": "reject",
                    "validation_errors": [],
                    "messages": [
                        AIMessage(content="Research batch rejected. No Knowledge Packs were saved.")
                    ],
                },
            )

        if decision != "approve":
            await emit_stage(
                "review_and_commit",
                "Review & Commit",
                "running",
                f"Unsupported decision '{decision}'; waiting for review…",
            )
            return Command(
                goto="review_and_commit",
                update={
                    "validation_errors": [
                        f"Unsupported decision '{decision}'. Expected 'approve' or 'reject'."
                    ]
                },
            )

        submitted_packs = resume_val.get("packs")
        if submitted_packs is None:
            submitted_packs = state.get("packs") or []
        submitted_sources = resume_val.get("sources")
        if submitted_sources is None:
            submitted_sources = state.get("sources") or []
        elif not isinstance(submitted_sources, list):
            await emit_stage(
                "review_and_commit",
                "Review & Commit",
                "running",
                "Validation issues found; waiting for review…",
            )
            return Command(
                goto="review_and_commit",
                update={
                    "packs": submitted_packs if isinstance(submitted_packs, list) else state.get("packs") or [],
                    "validation_errors": ["'sources' must be a list of source objects."],
                },
            )
        merged_sources = _dedupe_sources(submitted_sources)
        merged_sources, read_sources = _apply_read_provenance(
            merged_sources,
            state.get("read_sources") or [],
        )

        errors = _validate_batch_drafts(
            db_path,
            state.get("subject_id") or "",
            submitted_packs,
            merged_sources,
        )
        errors.extend(_grounding_errors(submitted_packs, read_sources))
        if errors:
            await emit_stage(
                "review_and_commit",
                "Review & Commit",
                "running",
                f"{len(errors)} validation issue(s) found; waiting for review…",
            )
            return Command(
                goto="review_and_commit",
                update={
                    "packs": submitted_packs if isinstance(submitted_packs, list) else state.get("packs") or [],
                    "sources": merged_sources,
                    "read_sources": read_sources,
                    "grounding_ready": bool(read_sources),
                    "validation_errors": errors,
                },
            )

        await emit_stage(
            "review_and_commit",
            "Review & Commit",
            "committing",
            f"Saving {len(submitted_packs)} Knowledge Pack(s)...",
        )
        try:
            with closing(connect_db(db_path)) as con:
                committed = commit_research_batch(
                    con,
                    state.get("subject_id") or "",
                    packs=submitted_packs,
                    sources=merged_sources,
                    author="agent:research",
                    reviewer_identity="user:workbench",
                )
        except (ApiProblem, ValueError, sqlite3.IntegrityError) as exc:
            err_msg = exc.message if isinstance(exc, ApiProblem) else str(exc)
            await emit_stage(
                "review_and_commit",
                "Review & Commit",
                "running",
                f"Commit failed: {err_msg}",
            )
            return Command(
                goto="review_and_commit",
                update={
                    "packs": submitted_packs,
                    "sources": merged_sources,
                    "validation_errors": [err_msg],
                },
            )

        await emit_stage(
            "review_and_commit",
            "Review & Commit",
            "done",
            f"Saved {len(committed['packs'])} Knowledge Pack(s).",
        )
        pack_lines = [
            f"- {p['subtopic_id']} (rev {p['revision']}, {p['claim_count']} claims)"
            for p in committed["packs"]
        ]
        summary = (
            f"Approved and saved {len(committed['packs'])} Knowledge Pack(s):\n"
            + "\n".join(pack_lines)
        )
        return Command(
            goto=END,
            update={
                "decision": "approve",
                "packs": submitted_packs,
                "sources": merged_sources,
                "read_sources": read_sources,
                "grounding_ready": bool(read_sources),
                "validation_errors": [],
                "messages": [AIMessage(content=summary)],
            },
        )

    builder = StateGraph(ResearchState)
    builder.add_node("resolve_targets", resolve_targets_node)
    builder.add_node("gather_sources", gather_sources_node)
    builder.add_node("draft_packs", draft_packs_node)
    builder.add_node("review_and_commit", review_and_commit_node)

    builder.add_edge(START, "resolve_targets")
    builder.add_edge("resolve_targets", "gather_sources")
    builder.add_edge("gather_sources", "draft_packs")
    builder.add_edge("draft_packs", "review_and_commit")

    return builder.compile(checkpointer=checkpointer)
