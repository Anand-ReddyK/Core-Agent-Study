"""Stateless Resource Agent: scoped deterministic local lookup, tool contract, and web research (#97/#98).

The Resource Agent receives a structured request (never the session transcript),
searches local subject material deterministically and lexically, falls back to
URL-safe search/fetch/read provenance when local material misses, and can
auto-commit a grounded active-target Knowledge Pack revision with a bounded
Resource read excerpt.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import closing
import copy
from dataclasses import dataclass
import hashlib
from pathlib import Path
import re
import sqlite3
from typing import Any
import uuid

from langchain_core.messages import HumanMessage, SystemMessage

from app.db import connect_db, dump_json, load_json, utc_now_iso
from app.domain import resources as resource_domain
from app.domain.knowledge_packs import (
    commit_research_batch,
    get_pack_detail,
    list_subject_source_ids,
    list_subject_wisdom_source_ids,
    validate_pack_draft,
)
from app.domain.lesson_page_render import strip_legacy_lesson_sections
from app.domain.learning_records import list_learning_records
from app.domain.providers import (
    get_provider_record,
    validate_usable_provider,
)
from app.domain.resource_reads import (
    resource_read_fields,
    source_location_from_row,
    store_verified_read_tx,
)
from app.domain.topic_context import (
    format_glossary_prompt_line,
    load_subject_glossary_terms,
)
from app.errors import ApiProblem
from app.runtime._llm_json import extract_json_payload, extract_text_content, slugify
from app.runtime.acquisition import _EXCERPT_CHAR_LIMIT, acquire_sources
from app.runtime.streaming import emit_stage, emit_tool_activity

RESOURCE_SESSION_SUFFIX = ":resource"
_RESOURCE_REQUEST_ALIAS_FIELDS: tuple[str, ...] = (
    "purpose",
    "concept",
    "claim",
    "query",
    "need",
    "stage",
    "teaching_stage",
    "plan_chunk",
    "desired_material_types",
    "desired_types",
    "desired_depth",
    "response_budget_chars",
    "max_chars",
    "subtopic_ids",
)
RESOURCE_AGENT_MODEL_SETTING_KEY = "resource_agent_model"
RESOURCE_AGENT_TIMEOUT_SECONDS = 30.0
MAX_RESPONSE_BUDGET_CHARS = 16_000
# Smallest useful, fully valid cited response; lower requests clamp to this floor.
MIN_RESPONSE_BUDGET_CHARS = 700
DEFAULT_RESPONSE_BUDGET_CHARS = 5_000
DEFAULT_DEPTH_BUDGETS: dict[str, int] = {
    "shallow": 2_000,
    "standard": 5_000,
    "deep": 10_000,
}
MAX_EXCERPTS = 24
MAX_EXCERPTS_PER_TYPE = 3
MAX_EXCERPT_CHARS = 700

MATERIAL_TYPES: tuple[str, ...] = (
    "claims",
    "glossary",
    "resource",
    "lesson_page",
    "notes",
    "record",
    "anchor",
    "card",
    "artifact",
)
_MATERIAL_TYPE_ALIASES: dict[str, str] = {
    "claim": "claims",
    "claims": "claims",
    "pack": "claims",
    "packs": "claims",
    "pack_claims": "claims",
    "knowledge_pack": "claims",
    "knowledge_packs": "claims",
    "knowledge_pack_claims": "claims",
    "misconception": "claims",
    "misconceptions": "claims",
    "outcome": "claims",
    "outcomes": "claims",
    "glossary": "glossary",
    "glossaries": "glossary",
    "term": "glossary",
    "terms": "glossary",
    "resource": "resource",
    "resources": "resource",
    "resource_excerpt": "resource",
    "resource_excerpts": "resource",
    "excerpt": "resource",
    "excerpts": "resource",
    "lesson_page": "lesson_page",
    "lesson_pages": "lesson_page",
    "lesson": "lesson_page",
    "lessons": "lesson_page",
    "page": "lesson_page",
    "pages": "lesson_page",
    "note": "notes",
    "notes": "notes",
    "agent_note": "notes",
    "agent_notes": "notes",
    "record": "record",
    "records": "record",
    "learning_record": "record",
    "learning_records": "record",
    "anchor": "anchor",
    "anchors": "anchor",
    "teaching_anchor": "anchor",
    "teaching_anchors": "anchor",
    "card": "card",
    "cards": "card",
    "flashcard": "card",
    "flashcards": "card",
    "due_card": "card",
    "due_cards": "card",
    "artifact": "artifact",
    "artifacts": "artifact",
    "artifact_reference": "artifact",
    "artifact_references": "artifact",
    "visual_artifact": "artifact",
    "visual_artifacts": "artifact",
}

_STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "could",
        "do",
        "does",
        "for",
        "from",
        "how",
        "i",
        "in",
        "is",
        "it",
        "me",
        "need",
        "of",
        "on",
        "or",
        "please",
        "should",
        "tell",
        "that",
        "the",
        "this",
        "to",
        "was",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "with",
        "would",
        "you",
    }
)

_SCOPE_EXTRA_STOPWORDS: frozenset[str] = frozenset(
    {
        "about",
        "accurately",
        "accurate",
        "answer",
        "budget",
        "check",
        "chunk",
        "claim",
        "claims",
        "concept",
        "content",
        "current",
        "depth",
        "describe",
        "detail",
        "details",
        "explain",
        "find",
        "general",
        "give",
        "information",
        "learn",
        "learning",
        "local",
        "look",
        "lookup",
        "material",
        "materials",
        "need",
        "needed",
        "needs",
        "off",
        "page",
        "pages",
        "plan",
        "please",
        "provide",
        "question",
        "read",
        "related",
        "response",
        "search",
        "show",
        "source",
        "sources",
        "specific",
        "stage",
        "subject",
        "subjects",
        "teach",
        "teaching",
        "tell",
        "topic",
        "unrelated",
        "web",
    }
)

_WEB_RESEARCHER = Callable[
    [Mapping[str, Any], Mapping[str, Any], Sequence[dict[str, Any]]],
    Awaitable[dict[str, Any] | None],
]


@dataclass(frozen=True)
class ResourceRequest:
    subject_id: str
    target_subtopic_ids: tuple[str, ...]
    scope_subtopic_ids: tuple[str, ...]
    intent: str
    teaching_context: str
    need: str
    material_types: tuple[str, ...]
    depth: str
    response_budget: int
    active_target_subtopic_ids: tuple[str, ...] = ()

    def query_text(self) -> str:
        return " ".join(part for part in (self.need, self.intent, self.teaching_context) if part)


def _setting_payload(db_path: Path) -> dict[str, Any]:
    with closing(connect_db(db_path)) as con:
        row = con.execute(
            "SELECT value FROM meta WHERE key = ?",
            (RESOURCE_AGENT_MODEL_SETTING_KEY,),
        ).fetchone()
    if row is None:
        return {"provider_id": None, "model_id": None, "configured": False}
    parsed = load_json(row["value"], {})
    if not isinstance(parsed, dict):
        parsed = {}
    provider_id = parsed.get("provider_id")
    model_id = parsed.get("model_id")
    provider_id = provider_id.strip() if isinstance(provider_id, str) and provider_id.strip() else None
    model_id = model_id.strip() if isinstance(model_id, str) and model_id.strip() else None
    return {
        "provider_id": provider_id,
        "model_id": model_id,
        "configured": bool(provider_id and model_id),
    }


def get_resource_agent_model_settings(db_path: Path) -> dict[str, Any]:
    return _setting_payload(db_path)


def set_resource_agent_model_settings(
    db_path: Path,
    *,
    provider_id: str | None,
    model_id: str | None,
) -> dict[str, Any]:
    now = utc_now_iso()
    payload = {"provider_id": provider_id, "model_id": model_id}
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute(
                """
                INSERT INTO meta (key, value, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (RESOURCE_AGENT_MODEL_SETTING_KEY, dump_json(payload), now),
            )
    return get_resource_agent_model_settings(db_path)


def resolve_resource_agent_model(
    db_path: Path,
    *,
    fallback_provider_id: str,
    fallback_model_id: str,
) -> tuple[str, str]:
    """Use the configured resource model role when usable, otherwise session selection."""
    settings = get_resource_agent_model_settings(db_path)
    configured_provider = str(settings.get("provider_id") or "").strip()
    configured_model = str(settings.get("model_id") or "").strip()
    if configured_provider and configured_model:
        try:
            validate_usable_provider(
                get_provider_record(db_path, configured_provider),
                provider_id=configured_provider,
            )
            return configured_provider, configured_model
        except ApiProblem:
            pass
    return fallback_provider_id, fallback_model_id


def _normalize_material_types(value: Any) -> tuple[list[str], str | None]:
    if value is None:
        return list(MATERIAL_TYPES), None
    if isinstance(value, str):
        raw_items: list[str] = [part.strip() for part in value.split(",") if part.strip()]
    elif isinstance(value, (list, tuple, set)):
        raw_items = [str(item).strip() for item in value if str(item).strip()]
    else:
        return [], "material_types must be a list of material type names."
    if not raw_items:
        return list(MATERIAL_TYPES), None
    normalized: list[str] = []
    invalid: list[str] = []
    for raw in raw_items:
        key = raw.casefold().replace(" ", "_").replace("-", "_")
        canonical = _MATERIAL_TYPE_ALIASES.get(key)
        if canonical is None:
            invalid.append(raw)
            continue
        if canonical not in normalized:
            normalized.append(canonical)
    if invalid:
        return [], f"Unsupported material_types: {', '.join(sorted(invalid))}."
    if not normalized:
        return list(MATERIAL_TYPES), None
    return normalized, None


def _clean_text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _normalize_depth_and_budget(raw_depth: Any, raw_budget: Any) -> tuple[str, int]:
    depth = (_clean_text(raw_depth) or "standard").casefold()
    if depth not in DEFAULT_DEPTH_BUDGETS:
        depth = "standard"
    budget = DEFAULT_DEPTH_BUDGETS.get(depth, DEFAULT_RESPONSE_BUDGET_CHARS)
    if raw_budget is not None and not isinstance(raw_budget, bool):
        try:
            parsed_budget = int(raw_budget)
        except (TypeError, ValueError):
            parsed_budget = budget
        if parsed_budget > 0:
            budget = max(MIN_RESPONSE_BUDGET_CHARS, min(MAX_RESPONSE_BUDGET_CHARS, parsed_budget))
    return depth, budget


def _response_budget_for_raw(raw: Mapping[str, Any]) -> int:
    _depth, budget = _normalize_depth_and_budget(raw.get("depth"), raw.get("response_budget"))
    return budget


def _dedupe_strings(values: Sequence[Any]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        cleaned = _clean_text(value)
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)
    return result


def _load_prerequisite_edges(con: sqlite3.Connection, subject_id: str) -> dict[str, list[str]]:
    rows = con.execute(
        """
        SELECT sp.subtopic_id, sp.prerequisite_id
        FROM subtopic_prerequisites sp
        JOIN subtopics st ON st.id = sp.subtopic_id AND st.subject_id = ?
        JOIN subtopics pt ON pt.id = sp.prerequisite_id AND pt.subject_id = ?
        ORDER BY sp.subtopic_id ASC, sp.position ASC, sp.prerequisite_id ASC
        """,
        (subject_id, subject_id),
    ).fetchall()
    edges: dict[str, list[str]] = {}
    for row in rows:
        edges.setdefault(str(row["subtopic_id"]), []).append(str(row["prerequisite_id"]))
    return edges


def _prerequisite_closure(target_ids: Sequence[str], edges: Mapping[str, Sequence[str]]) -> list[str]:
    ordered: list[str] = []
    seen: set[str] = set()
    queue: list[str] = list(target_ids)
    while queue:
        current = queue.pop(0)
        for prereq in edges.get(current, ()):
            if prereq in seen:
                continue
            seen.add(prereq)
            ordered.append(prereq)
            queue.append(prereq)
    return ordered


def _error_response(
    code: str,
    message: str,
    *,
    field: str | None = None,
) -> dict[str, Any]:
    return {
        "status": "error",
        "error": message,
        "code": code,
        "field": field,
        "match_type": "none",
        "answer": "",
        "excerpts": [],
        "citations": [],
        "changed": False,
        "added_or_changed": False,
        "added_resource_ids": [],
        "new_resource_ids": [],
        "new_active_revision": None,
        "suggested_next_step": "",
    }


def _alias_has_payload(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, set, dict)):
        return bool(value)
    return True


def prepare_resource_request(
    con: sqlite3.Connection,
    raw: Mapping[str, Any],
    state: Mapping[str, Any],
) -> tuple[ResourceRequest | None, dict[str, Any] | None]:
    """Validate and normalize the structured tool request against trusted session scope."""
    for alias_field in _RESOURCE_REQUEST_ALIAS_FIELDS:
        if alias_field in raw and _alias_has_payload(raw.get(alias_field)):
            return None, _error_response(
                "RESOURCE_REQUEST_INVALID",
                f"'{alias_field}' is not a supported Resource Agent request field; "
                "use the canonical request fields.",
                field=alias_field,
            )
    session_id = _clean_text(state.get("session_id"))
    state_subject_id = _clean_text(state.get("subject_id"))
    session_subject_id = ""
    session_targets: list[str] = []
    if session_id:
        session_row = con.execute(
            "SELECT subject_id, targets_json FROM sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
        if session_row is not None:
            session_subject_id = _clean_text(session_row["subject_id"])
            loaded_targets = load_json(session_row["targets_json"], [])
            if isinstance(loaded_targets, list):
                session_targets = _dedupe_strings(loaded_targets)
    if state_subject_id and session_subject_id and state_subject_id != session_subject_id:
        return None, _error_response(
            "RESOURCE_REQUEST_INVALID",
            "The session subject does not match the trusted graph subject.",
            field="subject_id",
        )
    subject_id = state_subject_id or session_subject_id
    if not subject_id:
        return None, _error_response(
            "RESOURCE_REQUEST_INVALID",
            "subject_id is required for a Resource Agent lookup.",
            field="subject_id",
        )
    raw_subject = raw.get("subject_id")
    if raw_subject is not None:
        if not isinstance(raw_subject, str):
            return None, _error_response(
                "RESOURCE_REQUEST_INVALID",
                "subject_id must be a string.",
                field="subject_id",
            )
        requested_subject = raw_subject.strip()
        if requested_subject and requested_subject != subject_id:
            return None, _error_response(
                "OUT_OF_SCOPE",
                f"Requested subject '{requested_subject}' is not the active subject.",
                field="subject_id",
            )
    subject_row = con.execute(
        "SELECT id, title FROM subjects WHERE id = ?",
        (subject_id,),
    ).fetchone()
    if subject_row is None:
        return None, _error_response(
            "SUBJECT_NOT_FOUND",
            f"Subject '{subject_id}' not found.",
            field="subject_id",
        )

    state_targets_raw = state.get("target_subtopic_ids")
    state_targets = (
        _dedupe_strings(state_targets_raw)
        if isinstance(state_targets_raw, (list, tuple))
        else []
    )
    active_targets = state_targets or session_targets
    if not active_targets:
        return None, _error_response(
            "RESOURCE_REQUEST_INVALID",
            "No active target subtopic is bound to the trusted session context.",
            field="target_subtopic_ids",
        )

    if raw.get("subtopic_ids") is not None:
        return None, _error_response(
            "RESOURCE_REQUEST_INVALID",
            "Use target_subtopic_ids; subtopic_ids is not a supported request alias.",
            field="target_subtopic_ids",
        )
    explicit_raw = raw.get("target_subtopic_ids")
    explicit_targets: list[str] = []
    if isinstance(explicit_raw, (list, tuple)):
        explicit_targets = _dedupe_strings(explicit_raw)
    elif isinstance(explicit_raw, str) and explicit_raw.strip():
        explicit_targets = _dedupe_strings([explicit_raw])
    elif explicit_raw is not None:
        return None, _error_response(
            "RESOURCE_REQUEST_INVALID",
            "target_subtopic_ids must be a list or string of subtopic IDs.",
            field="target_subtopic_ids",
        )

    edges = _load_prerequisite_edges(con, subject_id)
    prerequisite_ids = _prerequisite_closure(active_targets, edges)
    allowed_scope = set(active_targets) | set(prerequisite_ids)
    target_scope_ids = explicit_targets or active_targets

    check_ids = _dedupe_strings([*active_targets, *explicit_targets])
    if check_ids:
        placeholders = ",".join("?" for _ in check_ids)
        found = {
            str(row["id"])
            for row in con.execute(
                f"SELECT id FROM subtopics WHERE subject_id = ? AND id IN ({placeholders})",
                (subject_id, *check_ids),
            ).fetchall()
        }
        invalid = [item for item in check_ids if item not in found]
        if invalid:
            return None, _error_response(
                "INVALID_TARGET",
                f"Subtopic(s) not found in subject '{subject_id}': {', '.join(invalid)}",
                field="target_subtopic_ids",
            )
    if explicit_targets:
        out_of_scope = [item for item in explicit_targets if item not in allowed_scope]
        if out_of_scope:
            return None, _error_response(
                "OUT_OF_SCOPE",
                "Requested subtopic(s) are outside the active targets and their prerequisites: "
                + ", ".join(out_of_scope),
                field="target_subtopic_ids",
            )

    need = _clean_text(raw.get("question"))
    intent = _clean_text(raw.get("intent"))
    if not need and not intent:
        return None, _error_response(
            "RESOURCE_REQUEST_INVALID",
            "A question or intent is required for a Resource Agent lookup.",
            field="question",
        )
    if not intent:
        intent = need
    if not need:
        need = intent

    teaching_context = _clean_text(raw.get("teaching_context"))

    material_input = raw.get("material_types")
    material_types, material_error = _normalize_material_types(material_input)
    if material_error is not None:
        return None, _error_response(
            "RESOURCE_REQUEST_INVALID",
            material_error,
            field="material_types",
        )

    depth, budget = _normalize_depth_and_budget(
        raw.get("depth"),
        raw.get("response_budget"),
    )

    scope_subtopic_ids = _dedupe_strings([*active_targets, *prerequisite_ids])
    request = ResourceRequest(
        subject_id=subject_id,
        target_subtopic_ids=tuple(target_scope_ids),
        scope_subtopic_ids=tuple(scope_subtopic_ids),
        intent=intent,
        teaching_context=teaching_context,
        need=need,
        material_types=tuple(material_types),
        depth=depth,
        response_budget=budget,
        active_target_subtopic_ids=tuple(active_targets),
    )
    return request, None


def _normalize_search_text(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (value or "").casefold()).strip()


def _query_tokens(value: str) -> list[str]:
    tokens = _normalize_search_text(value).split()
    meaningful = [token for token in tokens if token not in _STOPWORDS]
    return meaningful or tokens


def _score_candidate(
    *,
    query_text: str,
    query_tokens: Sequence[str],
    query_token_set: set[str],
    fields: Sequence[str],
    keys: Sequence[str] = (),
) -> int:
    corpus = _normalize_search_text(" ".join(part for part in [*fields, *keys] if part))
    if not corpus or not query_text:
        return 0
    score = 0
    if len(query_text) >= 3 and query_text in corpus:
        score += 100
    for key in keys:
        normalized_key = _normalize_search_text(key)
        if len(normalized_key) >= 2 and (
            normalized_key == query_text
            or (len(normalized_key) >= 3 and normalized_key in query_text)
        ):
            score += 80
            break
    corpus_words = set(corpus.split())
    matched = 0
    for token in set(query_token_set):
        if token in corpus_words:
            score += 10
            matched += 1
        elif len(token) >= 3 and token in corpus:
            score += 4
            matched += 1
    if query_token_set and matched == len(query_token_set):
        score += 20
    return score


def _bounded_excerpt(text: Any, limit: int = MAX_EXCERPT_CHARS) -> str:
    collapsed = " ".join(str(text or "").split())
    if len(collapsed) > limit:
        return collapsed[: max(0, limit - 1)].rstrip() + "…"
    return collapsed


def _scope_metadata(
    con: sqlite3.Connection,
    request: ResourceRequest,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]], set[str]]:
    placeholders = ",".join("?" for _ in request.scope_subtopic_ids)
    rows = con.execute(
        f"""
        SELECT s.id, s.title, s.description, s.outcomes_json, s.topic_id,
               t.title AS topic_title, p.mastery
        FROM subtopics s
        JOIN topics t ON t.id = s.topic_id
        LEFT JOIN progress_subtopics p ON p.subtopic_id = s.id AND p.subject_id = s.subject_id
        WHERE s.subject_id = ? AND s.id IN ({placeholders})
        ORDER BY t.order_index ASC, s.order_index ASC, s.id ASC
        """,
        (request.subject_id, *request.scope_subtopic_ids),
    ).fetchall()
    by_id: dict[str, dict[str, Any]] = {}
    outcome_ids: set[str] = set()
    for row in rows:
        outcomes = load_json(row["outcomes_json"], {})
        if isinstance(outcomes, dict):
            outcome_ids.update(
                str(key).strip()
                for key, value in outcomes.items()
                if str(key).strip() and value is not None
            )
        by_id[str(row["id"])] = {
            "id": str(row["id"]),
            "title": str(row["title"]),
            "description": str(row["description"] or ""),
            "topic_id": str(row["topic_id"]),
            "topic_title": str(row["topic_title"]),
            "outcomes": outcomes if isinstance(outcomes, dict) else {},
            "mastery": float(row["mastery"]) if row["mastery"] is not None else None,
        }
    subject_row = con.execute(
        "SELECT id, title FROM subjects WHERE id = ?",
        (request.subject_id,),
    ).fetchone()
    target_order = list(request.target_subtopic_ids)
    prereq_order = [
        subtopic_id
        for subtopic_id in request.scope_subtopic_ids
        if subtopic_id not in set(target_order)
    ]
    scope_info: dict[str, Any] = {
        "subject": {
            "id": str(subject_row["id"]) if subject_row is not None else request.subject_id,
            "title": str(subject_row["title"]) if subject_row is not None else request.subject_id,
        },
        "target_subtopic_ids": target_order,
        "active_target_subtopic_ids": list(
            request.active_target_subtopic_ids or request.target_subtopic_ids
        ),
        "prerequisite_subtopic_ids": prereq_order,
        "subtopics": [
            {
                **by_id[sid],
                "role": "target" if sid in target_order else "prerequisite",
            }
            for sid in [*target_order, *prereq_order]
            if sid in by_id
        ],
    }
    return scope_info, by_id, outcome_ids


def _make_hit(
    *,
    material_type: str,
    item_id: str,
    title: str,
    excerpt: str,
    citation: dict[str, Any],
    score: int,
    subtopic_id: str | None = None,
    item_type: str | None = None,
) -> dict[str, Any]:
    hit: dict[str, Any] = {
        "material_type": material_type,
        "id": item_id,
        "title": _bounded_excerpt(title, 180) or item_id,
        "excerpt": _bounded_excerpt(excerpt),
        "_score": score,
    }
    if item_type is not None:
        hit["item_type"] = item_type
    if subtopic_id is not None:
        hit["subtopic_id"] = subtopic_id
    citation = {
        "material_type": material_type,
        "title": _bounded_excerpt(citation.get("title") or title, 180),
        **{k: v for k, v in citation.items() if k not in {"material_type", "title"}},
    }
    hit["_citation"] = citation
    return hit


def _search_resources(
    con: sqlite3.Connection,
    request: ResourceRequest,
    query_text: str,
    tokens: Sequence[str],
    token_set: set[str],
) -> list[dict[str, Any]]:
    rows = con.execute(
        """
        SELECT * FROM resources
        WHERE subject_id = ? AND archived = 0
        ORDER BY order_index ASC, created_at ASC, id ASC
        """,
        (request.subject_id,),
    ).fetchall()
    hits: list[dict[str, Any]] = []
    for row in rows:
        source = con.execute(
            "SELECT * FROM sources WHERE id = ?",
            (row["source_id"],),
        ).fetchone()
        verified_excerpt, _fetched_at, _checksum = resource_read_fields(row, source)
        source_data = load_json(source["data_json"], {}) if source is not None else {}
        if not isinstance(source_data, dict):
            source_data = {}
        source_title = str(source["title"] or row["source_id"]) if source is not None else str(row["source_id"])
        source_url = str(source["url"]) if source is not None and source["url"] else None
        local_path = source_data.get("local_path") if isinstance(source_data.get("local_path"), str) else None
        fields = [
            str(row["annotation"] or ""),
            str(row["when_to_use"] or ""),
            str(row["kind"] or ""),
            source_title,
            source_url or "",
            local_path or "",
            verified_excerpt or "",
        ]
        keys = [str(row["id"]), str(row["source_id"])]
        score = _score_candidate(
            query_text=query_text,
            query_tokens=tokens,
            query_token_set=token_set,
            fields=fields,
            keys=keys,
        )
        if score <= 0:
            continue
        parts = [str(row["annotation"] or "").strip()]
        if row["when_to_use"]:
            parts.append(f"When to use: {str(row['when_to_use']).strip()}")
        if verified_excerpt:
            parts.append(f"Read excerpt: {verified_excerpt.strip()}")
        citation = {
            "material_type": "resource",
            "title": source_title,
            "source_id": str(row["source_id"]),
            "source_ids": [str(row["source_id"])],
            "resource_id": str(row["id"]),
            "locator": {
                "resource_id": str(row["id"]),
                "source_id": str(row["source_id"]),
            },
        }
        if source_url:
            citation["url"] = source_url
        if local_path:
            citation["local_path"] = local_path
        hits.append(
            _make_hit(
                material_type="resource",
                item_id=str(row["id"]),
                title=source_title,
                excerpt=" | ".join(part for part in parts if part),
                citation=citation,
                score=score,
            )
        )
    return hits


def _search_glossary(
    con: sqlite3.Connection,
    request: ResourceRequest,
    query_text: str,
    tokens: Sequence[str],
    token_set: set[str],
) -> list[dict[str, Any]]:
    scope_set = set(request.scope_subtopic_ids)
    hits: list[dict[str, Any]] = []
    for term in load_subject_glossary_terms(con, request.subject_id):
        used_in = {str(item) for item in (term.get("used_in") or [])}
        introduced = term.get("introduced_subtopic_id")
        if used_in:
            if not (used_in & scope_set):
                continue
        elif introduced is not None and str(introduced) not in scope_set:
            continue
        fields = [
            str(term.get("term") or ""),
            str(term.get("definition") or ""),
            str(term.get("cluster") or ""),
            str(term.get("ambiguity_note") or ""),
            " ".join(str(alias) for alias in (term.get("aliases") or [])),
            " ".join(
                str(item.get("term") or "")
                for item in (term.get("avoid") or [])
                if isinstance(item, dict)
            ),
        ]
        keys = [
            str(term.get("term_key") or ""),
            *[str(alias) for alias in (term.get("aliases") or [])],
        ]
        score = _score_candidate(
            query_text=query_text,
            query_tokens=tokens,
            query_token_set=token_set,
            fields=fields,
            keys=keys,
        )
        if score <= 0:
            continue
        source_ids = [str(item) for item in (term.get("source_ids") or []) if str(item)]
        citation = {
            "material_type": "glossary",
            "title": str(term.get("term") or ""),
            "source_ids": source_ids,
            "locator": {
                "glossary_term_id": term.get("id"),
                "term_key": str(term.get("term_key") or ""),
            },
        }
        if source_ids:
            citation["source_id"] = source_ids[0]
        hits.append(
            _make_hit(
                material_type="glossary",
                item_id=str(term.get("id")),
                title=str(term.get("term") or ""),
                excerpt=format_glossary_prompt_line(term),
                citation=citation,
                score=score,
            )
        )
    return hits


def _search_lesson_pages(
    con: sqlite3.Connection,
    request: ResourceRequest,
    scope_by_id: Mapping[str, dict[str, Any]],
    query_text: str,
    tokens: Sequence[str],
    token_set: set[str],
) -> list[dict[str, Any]]:
    if not request.scope_subtopic_ids:
        return []
    placeholders = ",".join("?" for _ in request.scope_subtopic_ids)
    rows = con.execute(
        f"""
        SELECT * FROM lesson_pages
        WHERE subject_id = ? AND subtopic_id IN ({placeholders})
        ORDER BY subtopic_id ASC
        """,
        (request.subject_id, *request.scope_subtopic_ids),
    ).fetchall()
    hits: list[dict[str, Any]] = []
    for row in rows:
        subtopic_id = str(row["subtopic_id"])
        subtopic_title = str(scope_by_id.get(subtopic_id, {}).get("title") or subtopic_id)
        summary = strip_legacy_lesson_sections(str(row["summary_markdown"] or ""))
        fields = [subtopic_title, summary]
        score = _score_candidate(
            query_text=query_text,
            query_tokens=tokens,
            query_token_set=token_set,
            fields=fields,
            keys=[subtopic_id],
        )
        if score <= 0:
            continue
        citation = {
            "material_type": "lesson_page",
            "title": f"Lesson Page: {subtopic_title}",
            "source_ids": [],
            "locator": {
                "lesson_page_subtopic_id": subtopic_id,
                "subtopic_id": subtopic_id,
            },
        }
        hits.append(
            _make_hit(
                material_type="lesson_page",
                item_id=subtopic_id,
                title=f"Lesson Page: {subtopic_title}",
                excerpt=summary,
                citation=citation,
                score=score,
                subtopic_id=subtopic_id,
            )
        )
    return hits


def _search_notes(
    con: sqlite3.Connection,
    request: ResourceRequest,
    query_text: str,
    tokens: Sequence[str],
    token_set: set[str],
) -> list[dict[str, Any]]:
    if not request.scope_subtopic_ids:
        return []
    placeholders = ",".join("?" for _ in request.scope_subtopic_ids)
    rows = con.execute(
        f"""
        SELECT * FROM notes
        WHERE subject_id = ? AND subtopic_id IN ({placeholders})
        ORDER BY subtopic_id ASC, id ASC
        """,
        (request.subject_id, *request.scope_subtopic_ids),
    ).fetchall()
    hits: list[dict[str, Any]] = []
    for row in rows:
        title = str(row["title"] or "")
        content = str(row["content_markdown"] or "")
        score = _score_candidate(
            query_text=query_text,
            query_tokens=tokens,
            query_token_set=token_set,
            fields=[title, content, str(row["subtopic_id"] or "")],
            keys=[str(row["id"]), str(row["subtopic_id"] or "")],
        )
        if score <= 0:
            continue
        citation = {
            "material_type": "notes",
            "title": title or f"Notes: {row['subtopic_id']}",
            "source_ids": [],
            "locator": {
                "note_id": str(row["id"]),
                "subtopic_id": str(row["subtopic_id"]),
            },
        }
        hits.append(
            _make_hit(
                material_type="notes",
                item_id=str(row["id"]),
                title=title or str(row["subtopic_id"] or ""),
                excerpt=f"{title}\n{content}".strip(),
                citation=citation,
                score=score,
                subtopic_id=str(row["subtopic_id"]) if row["subtopic_id"] is not None else None,
            )
        )
    return hits


def _search_records(
    con: sqlite3.Connection,
    request: ResourceRequest,
    outcome_ids: set[str],
    query_text: str,
    tokens: Sequence[str],
    token_set: set[str],
) -> list[dict[str, Any]]:
    scope_subtopics = set(request.scope_subtopic_ids)
    hits: list[dict[str, Any]] = []
    try:
        records = list_learning_records(con, request.subject_id)
    except ApiProblem:
        return []
    for record in records:
        if str(record.get("status") or "active") != "active":
            continue
        record_subtopics = {str(item) for item in (record.get("subtopic_ids") or [])}
        record_outcomes = {str(item) for item in (record.get("outcome_ids") or [])}
        is_general = not record_subtopics and not record_outcomes
        matches_scope = bool(
            record_subtopics & scope_subtopics
            or record_outcomes & outcome_ids
            or is_general
        )
        if not matches_scope:
            continue
        fields = [
            str(record.get("title") or ""),
            str(record.get("what_learned") or ""),
            str(record.get("teaching_implication") or ""),
            str(record.get("record_type") or ""),
            str(record.get("source") or ""),
        ]
        score = _score_candidate(
            query_text=query_text,
            query_tokens=tokens,
            query_token_set=token_set,
            fields=fields,
            keys=[str(record.get("id") or ""), str(record.get("display_id") or "")],
        )
        if score <= 0:
            continue
        citation = {
            "material_type": "record",
            "title": str(record.get("title") or ""),
            "source_ids": [],
            "locator": {
                "learning_record_id": str(record.get("id") or ""),
                "display_id": str(record.get("display_id") or ""),
            },
        }
        hits.append(
            _make_hit(
                material_type="record",
                item_id=str(record.get("id") or ""),
                title=str(record.get("title") or ""),
                excerpt=(
                    f"{record.get('title', '')}: {record.get('what_learned', '')} "
                    f"| Teaching implication: {record.get('teaching_implication', '')}"
                ),
                citation=citation,
                score=score,
            )
        )
    return hits


def _search_claims(
    con: sqlite3.Connection,
    request: ResourceRequest,
    scope_by_id: Mapping[str, dict[str, Any]],
    query_text: str,
    tokens: Sequence[str],
    token_set: set[str],
    *,
    emitted_outcomes: set[str] | None = None,
) -> list[dict[str, Any]]:
    hits: list[dict[str, Any]] = []
    seen_outcomes = emitted_outcomes if emitted_outcomes is not None else set()
    # Deterministic target/prerequisite order.
    ordered_scope = [
        sid for sid in [*request.target_subtopic_ids, *request.scope_subtopic_ids] if sid in scope_by_id
    ]
    ordered_scope = list(dict.fromkeys(ordered_scope))
    for subtopic_id in ordered_scope:
        detail = get_pack_detail(con, request.subject_id, subtopic_id)
        subtopic_meta = scope_by_id.get(subtopic_id, {})
        if detail is None:
            # Subtopic outcomes are still local pack-scope material.
            outcomes = subtopic_meta.get("outcomes") if isinstance(subtopic_meta.get("outcomes"), dict) else {}
            for outcome_key, statement in outcomes.items():
                marker = f"{subtopic_id}:{outcome_key}"
                if marker in seen_outcomes:
                    continue
                seen_outcomes.add(marker)
                text = str(statement or "")
                excerpt = f"{outcome_key}: {text}".strip()
                score = _score_candidate(
                    query_text=query_text,
                    query_tokens=tokens,
                    query_token_set=token_set,
                    fields=[excerpt, str(subtopic_meta.get("title") or "")],
                    keys=[str(outcome_key), subtopic_id],
                )
                if score <= 0:
                    continue
                citation = {
                    "material_type": "claims",
                    "item_type": "outcome",
                    "title": str(subtopic_meta.get("title") or subtopic_id),
                    "source_ids": [],
                    "locator": {
                        "outcome_id": str(outcome_key),
                        "subtopic_id": subtopic_id,
                    },
                }
                hits.append(
                    _make_hit(
                        material_type="claims",
                        item_id=f"{subtopic_id}:outcome:{outcome_key}",
                        title=str(subtopic_meta.get("title") or subtopic_id),
                        excerpt=excerpt,
                        citation=citation,
                        score=score,
                        subtopic_id=subtopic_id,
                        item_type="outcome",
                    )
                )
            continue
        pack_body = detail.get("pack") if isinstance(detail.get("pack"), dict) else {}
        pack_title = str(pack_body.get("title") or subtopic_meta.get("title") or subtopic_id)
        pack_sources = _dedupe_strings(pack_body.get("sources") or [])
        for claim in detail.get("claims") or []:
            if not isinstance(claim, dict):
                continue
            claim_id = str(claim.get("claim_id") or "")
            statement = str(claim.get("statement") or "")
            claim_sources = _dedupe_strings(claim.get("source_ids") or []) or pack_sources
            locators = claim.get("locators") if isinstance(claim.get("locators"), list) else []
            scope_json = dump_json(claim.get("scope") or {})
            fields = [
                statement,
                claim_id,
                str(claim.get("claim_type") or ""),
                scope_json,
                " ".join(claim_sources),
                pack_title,
                str(subtopic_meta.get("title") or ""),
            ]
            score = _score_candidate(
                query_text=query_text,
                query_tokens=tokens,
                query_token_set=token_set,
                fields=fields,
                keys=[claim_id, *claim_sources],
            )
            if score <= 0:
                continue
            citation = {
                "material_type": "claims",
                "item_type": "claim",
                "title": pack_title,
                "source_ids": claim_sources,
                "locator": locators[0]
                if locators
                else {"claim_id": claim_id, "pack_id": detail.get("pack_id")},
                "locators": locators,
                "claim_id": claim_id,
                "pack_id": str(detail.get("pack_id") or ""),
                "revision": detail.get("revision"),
                "revision_id": str(detail.get("revision_id") or ""),
                "subtopic_id": subtopic_id,
            }
            if claim_sources:
                citation["source_id"] = claim_sources[0]
            hits.append(
                _make_hit(
                    material_type="claims",
                    item_id=f"{detail.get('pack_id')}:{detail.get('revision')}:{claim_id}",
                    title=pack_title,
                    excerpt=statement,
                    citation=citation,
                    score=score,
                    subtopic_id=subtopic_id,
                    item_type="claim",
                )
            )
        for idx, item in enumerate(pack_body.get("misconceptions") or []):
            if not isinstance(item, dict):
                continue
            misconception = str(item.get("misconception") or "")
            correction = str(item.get("correction") or "")
            item_sources = _dedupe_strings(item.get("source_ids") or []) or pack_sources
            fields = [misconception, correction, pack_title, str(subtopic_meta.get("title") or "")]
            score = _score_candidate(
                query_text=query_text,
                query_tokens=tokens,
                query_token_set=token_set,
                fields=fields,
                keys=[*item_sources, str(item.get("misconception_id") or "")],
            )
            if score <= 0:
                continue
            item_id = str(item.get("misconception_id") or f"misconception-{idx + 1}")
            citation = {
                "material_type": "claims",
                "item_type": "misconception",
                "title": pack_title,
                "source_ids": item_sources,
                "locator": {
                    "misconception_id": item_id,
                    "pack_id": str(detail.get("pack_id") or ""),
                    "revision": detail.get("revision"),
                },
                "pack_id": str(detail.get("pack_id") or ""),
                "revision": detail.get("revision"),
                "revision_id": str(detail.get("revision_id") or ""),
                "subtopic_id": subtopic_id,
            }
            if item_sources:
                citation["source_id"] = item_sources[0]
            hits.append(
                _make_hit(
                    material_type="claims",
                    item_id=f"{detail.get('pack_id')}:{detail.get('revision')}:{item_id}",
                    title=pack_title,
                    excerpt=f"Myth: {misconception} Correction: {correction}",
                    citation=citation,
                    score=score,
                    subtopic_id=subtopic_id,
                    item_type="misconception",
                )
            )
        outcome_maps = [
            pack_body.get("outcomes") if isinstance(pack_body.get("outcomes"), dict) else {},
            subtopic_meta.get("outcomes") if isinstance(subtopic_meta.get("outcomes"), dict) else {},
        ]
        for outcome_map in outcome_maps:
            for outcome_key, statement in outcome_map.items():
                marker = f"{subtopic_id}:{outcome_key}"
                if marker in seen_outcomes:
                    continue
                seen_outcomes.add(marker)
                text = str(statement or "")
                excerpt = f"{outcome_key}: {text}".strip()
                score = _score_candidate(
                    query_text=query_text,
                    query_tokens=tokens,
                    query_token_set=token_set,
                    fields=[excerpt, pack_title, str(subtopic_meta.get("title") or "")],
                    keys=[str(outcome_key), subtopic_id],
                )
                if score <= 0:
                    continue
                citation = {
                    "material_type": "claims",
                    "item_type": "outcome",
                    "title": pack_title,
                    "source_ids": pack_sources,
                    "locator": {
                        "outcome_id": str(outcome_key),
                        "pack_id": str(detail.get("pack_id") or ""),
                        "revision": detail.get("revision"),
                        "subtopic_id": subtopic_id,
                    },
                    "pack_id": str(detail.get("pack_id") or ""),
                    "subtopic_id": subtopic_id,
                }
                if pack_sources:
                    citation["source_id"] = pack_sources[0]
                hits.append(
                    _make_hit(
                        material_type="claims",
                        item_id=f"{subtopic_id}:outcome:{outcome_key}",
                        title=pack_title,
                        excerpt=excerpt,
                        citation=citation,
                        score=score,
                        subtopic_id=subtopic_id,
                        item_type="outcome",
                    )
                )
    return hits


def _search_anchors(
    con: sqlite3.Connection,
    request: ResourceRequest,
    query_text: str,
    tokens: Sequence[str],
    token_set: set[str],
) -> list[dict[str, Any]]:
    if not request.scope_subtopic_ids:
        return []
    placeholders = ",".join("?" for _ in request.scope_subtopic_ids)
    rows = con.execute(
        f"""
        SELECT * FROM teaching_anchors
        WHERE subject_id = ? AND subtopic_id IN ({placeholders})
        ORDER BY created_at ASC, id ASC
        """,
        (request.subject_id, *request.scope_subtopic_ids),
    ).fetchall()
    hits: list[dict[str, Any]] = []
    for row in rows:
        title = str(row["title"] or "")
        fields = [
            title,
            str(row["scenario"] or ""),
            str(row["explanation_hook"] or ""),
            str(row["mental_model"] or ""),
        ]
        score = _score_candidate(
            query_text=query_text,
            query_tokens=tokens,
            query_token_set=token_set,
            fields=fields,
            keys=[str(row["id"]), str(row["subtopic_id"])],
        )
        if score <= 0:
            continue
        citation = {
            "material_type": "anchor",
            "title": title,
            "source_ids": [],
            "locator": {
                "anchor_id": str(row["id"]),
                "subtopic_id": str(row["subtopic_id"]),
            },
        }
        hits.append(
            _make_hit(
                material_type="anchor",
                item_id=str(row["id"]),
                title=title,
                excerpt=(
                    f"{title}: {row['scenario']} | Hook: {row['explanation_hook']} "
                    f"| Mental model: {row['mental_model']}"
                ),
                citation=citation,
                score=score,
                subtopic_id=str(row["subtopic_id"]),
            )
        )
    return hits


def _search_cards(
    con: sqlite3.Connection,
    request: ResourceRequest,
    query_text: str,
    tokens: Sequence[str],
    token_set: set[str],
    *,
    now_iso: str,
) -> list[dict[str, Any]]:
    if not request.scope_subtopic_ids:
        return []
    placeholders = ",".join("?" for _ in request.scope_subtopic_ids)
    rows = con.execute(
        f"""
        SELECT * FROM flashcards
        WHERE subject_id = ? AND archived = 0
          AND subtopic_id IN ({placeholders})
          AND (due_at IS NULL OR due_at <= ?)
        ORDER BY CASE WHEN due_at IS NULL THEN 1 ELSE 0 END, due_at ASC, id ASC
        """,
        (request.subject_id, *request.scope_subtopic_ids, now_iso),
    ).fetchall()
    hits: list[dict[str, Any]] = []
    for row in rows:
        front = str(row["front"] or "")
        back = str(row["back"] or "")
        score = _score_candidate(
            query_text=query_text,
            query_tokens=tokens,
            query_token_set=token_set,
            fields=[front, back, str(row["subtopic_id"] or "")],
            keys=[str(row["id"]), str(row["subtopic_id"] or "")],
        )
        if score <= 0:
            continue
        citation = {
            "material_type": "card",
            "title": front,
            "source_ids": [],
            "locator": {
                "card_id": str(row["id"]),
                "subtopic_id": str(row["subtopic_id"]) if row["subtopic_id"] is not None else None,
                "due_at": str(row["due_at"]) if row["due_at"] is not None else None,
            },
        }
        hits.append(
            _make_hit(
                material_type="card",
                item_id=str(row["id"]),
                title=front,
                excerpt=f"Q: {front} A: {back}",
                citation=citation,
                score=score,
                subtopic_id=str(row["subtopic_id"]) if row["subtopic_id"] is not None else None,
            )
        )
    return hits


def _search_artifacts(
    con: sqlite3.Connection,
    request: ResourceRequest,
    query_text: str,
    tokens: Sequence[str],
    token_set: set[str],
) -> list[dict[str, Any]]:
    rows = con.execute(
        """
        SELECT artifact_id, subject_id, subtopic_id, title, description
        FROM visual_artifacts
        WHERE subject_id = ?
        ORDER BY updated_at DESC, artifact_id ASC
        """,
        (request.subject_id,),
    ).fetchall()
    scope_set = set(request.scope_subtopic_ids)
    hits: list[dict[str, Any]] = []
    for row in rows:
        subtopic_id = str(row["subtopic_id"]) if row["subtopic_id"] is not None else None
        if subtopic_id is not None and subtopic_id not in scope_set:
            continue
        title = str(row["title"] or "")
        description = str(row["description"] or "")
        score = _score_candidate(
            query_text=query_text,
            query_tokens=tokens,
            query_token_set=token_set,
            fields=[title, description],
            keys=[str(row["artifact_id"]), subtopic_id or ""],
        )
        if score <= 0:
            continue
        citation = {
            "material_type": "artifact",
            "title": title,
            "source_ids": [],
            "locator": {
                "artifact_id": str(row["artifact_id"]),
                "subtopic_id": subtopic_id,
            },
            "artifact_id": str(row["artifact_id"]),
        }
        hits.append(
            _make_hit(
                material_type="artifact",
                item_id=str(row["artifact_id"]),
                title=title,
                excerpt=f"{title}: {description}".strip(),
                citation=citation,
                score=score,
                subtopic_id=subtopic_id,
            )
        )
    return hits


def lookup_local_material(
    con: sqlite3.Connection,
    request: ResourceRequest,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Deterministically search scoped local material using lexical matching only."""
    scope_info, scope_by_id, outcome_ids = _scope_metadata(con, request)
    query_text = _normalize_search_text(request.query_text())
    tokens = _query_tokens(request.query_text())
    token_set = set(tokens)
    now_iso = utc_now_iso()
    hits_by_type: dict[str, list[dict[str, Any]]] = {}
    emitted_outcomes: set[str] = set()
    for material_type in request.material_types:
        if material_type == "claims":
            hits = _search_claims(
                con,
                request,
                scope_by_id,
                query_text,
                tokens,
                token_set,
                emitted_outcomes=emitted_outcomes,
            )
        elif material_type == "glossary":
            hits = _search_glossary(con, request, query_text, tokens, token_set)
        elif material_type == "resource":
            hits = _search_resources(con, request, query_text, tokens, token_set)
        elif material_type == "lesson_page":
            hits = _search_lesson_pages(con, request, scope_by_id, query_text, tokens, token_set)
        elif material_type == "notes":
            hits = _search_notes(con, request, query_text, tokens, token_set)
        elif material_type == "record":
            hits = _search_records(
                con,
                request,
                outcome_ids,
                query_text,
                tokens,
                token_set,
            )
        elif material_type == "anchor":
            hits = _search_anchors(con, request, query_text, tokens, token_set)
        elif material_type == "card":
            hits = _search_cards(
                con,
                request,
                query_text,
                tokens,
                token_set,
                now_iso=now_iso,
            )
        elif material_type == "artifact":
            hits = _search_artifacts(con, request, query_text, tokens, token_set)
        else:
            hits = []
        hits.sort(key=lambda hit: (-int(hit.get("_score") or 0), str(hit.get("id") or "")))
        hits_by_type[material_type] = hits[:MAX_EXCERPTS_PER_TYPE]

    type_order = {material_type: idx for idx, material_type in enumerate(request.material_types)}
    combined: list[dict[str, Any]] = [
        hit for hits in hits_by_type.values() for hit in hits
    ]
    combined.sort(
        key=lambda hit: (
            -int(hit.get("_score") or 0),
            type_order.get(str(hit.get("material_type") or ""), len(type_order)),
            str(hit.get("id") or ""),
        )
    )
    selected = combined[:MAX_EXCERPTS]
    selected.sort(
        key=lambda hit: (
            type_order.get(str(hit.get("material_type") or ""), len(type_order)),
            -int(hit.get("_score") or 0),
            str(hit.get("id") or ""),
        )
    )
    return scope_info, selected


def _local_hit_corpus_text(hit: Mapping[str, Any]) -> str:
    parts = [str(hit.get("title") or ""), str(hit.get("excerpt") or "")]
    citation = hit.get("_citation")
    if isinstance(citation, Mapping):
        parts.append(str(citation.get("title") or ""))
        source_ids = citation.get("source_ids")
        if isinstance(source_ids, list):
            parts.extend(str(item) for item in source_ids)
        source_id = citation.get("source_id")
        if source_id:
            parts.append(str(source_id))
        locator = citation.get("locator")
        if isinstance(locator, Mapping):
            parts.append(dump_json(locator))
    subtopic_id = hit.get("subtopic_id")
    if subtopic_id:
        parts.append(str(subtopic_id))
    return _normalize_search_text(" ".join(part for part in parts if part))


def _local_need_tokens(request: ResourceRequest) -> list[str]:
    return list(dict.fromkeys(_query_tokens(request.need)))


def _token_matches_corpus(token: str, corpus: str, corpus_words: set[str]) -> bool:
    if token in corpus_words:
        return True
    return len(token) >= 3 and token in corpus


def local_hits_are_sufficient(
    request: ResourceRequest,
    hits: Sequence[Mapping[str, Any]],
) -> bool:
    """Return whether local hits cover enough of the requested need without web material."""
    if not hits:
        return False
    need_tokens = _local_need_tokens(request)
    if not need_tokens:
        return True
    corpus = " ".join(_local_hit_corpus_text(hit) for hit in hits).strip()
    if not corpus:
        return False
    corpus_words = set(corpus.split())
    matched = sum(
        1 for token in need_tokens if _token_matches_corpus(token, corpus, corpus_words)
    )
    return bool(matched) and (matched / len(need_tokens)) >= 0.6


def _neutralize_learner_text(value: str) -> str:
    """Keep internal tool/pack/context names out of learner-facing Resource Agent prose."""
    replacements = (
        (r"consult[\s_-]+resource[\s_-]+agent", "local material lookup"),
        (r"active[\s_-]+knowledge[\s_-]+packs?", "current source material"),
        (r"knowledge[\s_-]+packs?", "source material"),
        (r"active[\s_-]+packs?", "current source material"),
        (r"topic[\s_-]+contexts?", "session material"),
        (r"frozen[\s_-]+session[\s_-]+prefix(?:es)?", "session context"),
        (r"frozen[\s_-]+prefix(?:es)?", "session context"),
        (r"session[\s_-]+prefix(?:es)?", "session context"),
        (r"resource[\s_-]+agents?", "source lookup"),
        (r"packs?", "source material"),
    )
    text = value
    for pattern, neutral in replacements:
        text = re.sub(rf"\b{pattern}\b", neutral, text, flags=re.IGNORECASE)
    return text


def _material_prompt_text(scope_info: Mapping[str, Any], hits: Sequence[Mapping[str, Any]]) -> str:
    lines: list[str] = []
    subject = scope_info.get("subject") if isinstance(scope_info.get("subject"), dict) else {}
    lines.append(f"Subject: {subject.get('title')} ({subject.get('id')})")
    for subtopic in scope_info.get("subtopics") or []:
        if not isinstance(subtopic, Mapping):
            continue
        mastery = subtopic.get("mastery")
        mastery_text = f", mastery={mastery:.2f}" if isinstance(mastery, (int, float)) else ""
        lines.append(
            f"- {subtopic.get('role', 'target')} subtopic {subtopic.get('id')}: "
            f"{subtopic.get('title')} ({subtopic.get('topic_title')}){mastery_text}"
        )
        outcomes = subtopic.get("outcomes")
        if isinstance(outcomes, Mapping) and outcomes:
            for key, value in outcomes.items():
                lines.append(f"  outcome {key}: {value}")
    lines.append("")
    lines.append("Local material matches:")
    for hit in hits:
        citation = hit.get("_citation") if isinstance(hit.get("_citation"), Mapping) else {}
        locator = citation.get("locator")
        lines.append(
            f"- [{hit.get('material_type')}] {hit.get('id')} | {hit.get('title')} | "
            f"excerpt: {hit.get('excerpt')} | sources: {citation.get('source_ids') or []} | "
            f"locator: {dump_json(locator) if locator is not None else 'null'}"
        )
    return "\n".join(lines)


def _build_resource_messages(
    request: ResourceRequest,
    scope_info: Mapping[str, Any],
    hits: Sequence[Mapping[str, Any]],
    *,
    include_claims: bool = False,
) -> list[SystemMessage | HumanMessage]:
    response_shape = '{"answer": "bounded synthesized answer", "suggested_next_step": "optional next step"}'
    if include_claims:
        response_shape = (
            '{"answer": "bounded synthesized answer", '
            '"suggested_next_step": "optional next step", '
            '"claims": [{"statement": "grounded factual claim", '
            '"source_ids": ["SOURCE_ID"], "locators": [{"source_id": "SOURCE_ID", '
            '"section": "Read excerpt"}]}]}'
        )
    system = SystemMessage(
        content=(
            "You are the stateless Resource Agent. Synthesize a concise, sufficient teaching answer "
            "using ONLY the structured request and local source material provided. Do not invent facts "
            "or citations. Never mention internal tool, pack, or context names in learner-facing prose. "
            "Respond with ONLY a JSON object: "
            f"{response_shape}.\n"
            f"Response budget: at most {request.response_budget} characters total for the answer. "
            "Desired depth: "
            f"{request.depth}."
        )
    )
    lines = [
        "## Structured Request",
        f"Subject ID: {request.subject_id}",
        f"Target subtopic IDs: {', '.join(request.target_subtopic_ids)}",
        f"Intent/purpose: {request.intent}",
        f"Teaching stage/plan chunk: {request.teaching_context or 'not provided'}",
        f"Concept/question/claim needed: {request.need}",
        f"Desired material types: {', '.join(request.material_types)}",
        f"Desired depth: {request.depth}",
        f"Response budget (characters): {request.response_budget}",
        "",
        "## Scoped Context",
        _material_prompt_text(scope_info, hits),
        "",
        "## Required Response Shape",
        f"Return JSON: {response_shape}",
    ]
    human = HumanMessage(content="\n".join(lines))
    return [system, human]


def _truncate_text(value: str, limit: int) -> str:
    text = value.strip()
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    if limit == 1:
        return "…"
    return text[: limit - 1].rstrip() + "…"


def _deterministic_answer(hits: Sequence[Mapping[str, Any]], limit: int) -> str:
    if not hits:
        return ""
    parts: list[str] = []
    for hit in hits[:4]:
        title = str(hit.get("title") or "").strip()
        excerpt = str(hit.get("excerpt") or "").strip()
        parts.append(f"{title}: {excerpt}" if title and title not in excerpt else excerpt)
    return _truncate_text(" ".join(part for part in parts if part), limit)


def _parse_model_answer(
    raw_output: str,
    *,
    budget: int,
) -> tuple[str | None, str | None, str]:
    """Return (answer, suggested_next_step, status) or (None, None, rejected_reason)."""
    raw = (raw_output or "").strip()
    if not raw:
        return None, None, "rejected_empty"
    if len(raw) > max(4 * budget, 8_000):
        return None, None, "rejected_oversized"
    answer_limit = max(80, budget - 400)
    if raw.startswith("{") or raw.startswith("```"):
        parsed = extract_json_payload(raw, expect_dict=True)
        if not isinstance(parsed, dict):
            return None, None, "rejected_malformed"
        answer = parsed.get("answer")
        if answer is None:
            answer = parsed.get("synthesized_answer") or parsed.get("summary")
        if not isinstance(answer, str) or not answer.strip():
            return None, None, "rejected_empty"
        answer_text = _clean_text(answer)
        if len(answer_text) > answer_limit:
            return None, None, "rejected_oversized"
        suggested = parsed.get("suggested_next_step")
        if suggested is None:
            suggested = parsed.get("next_step")
        suggested_text = _clean_text(suggested) if isinstance(suggested, str) else ""
        if len(suggested_text) > 500:
            suggested_text = _truncate_text(suggested_text, 500)
        return answer_text, suggested_text or None, "accepted"
    if raw.startswith(("[", "}")):
        return None, None, "rejected_malformed"
    if len(raw) > answer_limit:
        return None, None, "rejected_oversized"
    return raw, None, "accepted"


def _clip_nested_strings(value: Any, limit: int) -> Any:
    if isinstance(value, str):
        return _truncate_text(value, limit)
    if isinstance(value, list):
        return [_clip_nested_strings(item, limit) for item in value]
    if isinstance(value, dict):
        return {key: _clip_nested_strings(item, limit) for key, item in value.items()}
    return value


def _response_used_chars(response: Mapping[str, Any]) -> int:
    answer = str(response.get("answer") or "")
    excerpts = response.get("excerpts")
    excerpt_chars = 0
    if isinstance(excerpts, list):
        excerpt_chars = sum(
            len(str(item.get("excerpt") or ""))
            for item in excerpts
            if isinstance(item, Mapping)
        )
    return len(answer) + excerpt_chars


def _shrink_nested_longest(
    container: Any,
    *,
    floor: int,
    threshold: int,
) -> bool:
    """Halve the longest string in a nested JSON structure in place."""
    if isinstance(container, dict):
        best_key: Any = None
        best_len = 0
        for key, value in container.items():
            if isinstance(value, str) and len(value) > threshold and len(value) > best_len:
                best_key = key
                best_len = len(value)
        if best_key is not None:
            text = str(container[best_key])
            container[best_key] = _truncate_text(text, max(floor, len(text) // 2))
            return True
        for value in container.values():
            if isinstance(value, (dict, list)) and _shrink_nested_longest(
                value, floor=floor, threshold=threshold
            ):
                return True
    elif isinstance(container, list):
        best_idx: int | None = None
        best_len = 0
        for idx, value in enumerate(container):
            if isinstance(value, str) and len(value) > threshold and len(value) > best_len:
                best_idx = idx
                best_len = len(value)
        if best_idx is not None:
            text = str(container[best_idx])
            container[best_idx] = _truncate_text(text, max(floor, len(text) // 2))
            return True
        for value in container:
            if isinstance(value, (dict, list)) and _shrink_nested_longest(
                value, floor=floor, threshold=threshold
            ):
                return True
    return False


def _shrink_search_error_details(
    errors: Any,
    *,
    floor: int,
    threshold: int,
) -> bool:
    """Trim long error details while preserving stable codes and providers."""
    if not isinstance(errors, list):
        return False
    protected = {"code", "provider", "status_code"}
    best_entry: dict[str, Any] | None = None
    best_field = ""
    best_len = 0
    for entry in errors:
        if not isinstance(entry, dict):
            continue
        for field, value in entry.items():
            if field in protected or not isinstance(value, str):
                continue
            if len(value) > threshold and len(value) > best_len:
                best_entry = entry
                best_field = field
                best_len = len(value)
    if best_entry is None:
        return False
    text = str(best_entry[best_field])
    best_entry[best_field] = _truncate_text(text, max(floor, len(text) // 2))
    return True


def _bound_response(response: dict[str, Any], budget: int) -> dict[str, Any]:
    budget = max(1, int(budget))
    budget_obj = response.get("budget")
    if not isinstance(budget_obj, dict):
        budget_obj = {}
    budget_obj["max_chars"] = budget
    budget_obj.setdefault("used_chars", 0)
    response["budget"] = budget_obj

    answer_limit = max(80, min(2_500, budget // 2))
    excerpt_limit = min(MAX_EXCERPT_CHARS, max(80, budget // 6))
    suggested_limit = min(500, max(40, budget // 6))
    error_limit = min(600, max(80, budget // 3))
    nested_limit = min(500, max(120, budget // 4))

    response["answer"] = _truncate_text(str(response.get("answer") or ""), answer_limit)
    response["suggested_next_step"] = _truncate_text(
        str(response.get("suggested_next_step") or ""), suggested_limit
    )
    if isinstance(response.get("error"), str):
        response["error"] = _truncate_text(response["error"], error_limit)

    excerpts = response.get("excerpts")
    if isinstance(excerpts, list):
        cleaned_excerpts: list[dict[str, Any]] = []
        for item in excerpts:
            if not isinstance(item, dict):
                continue
            for field in ("material_type", "item_type", "subtopic_id"):
                if isinstance(item.get(field), str):
                    item[field] = _truncate_text(item[field], 120)
            for field in ("id", "title"):
                if isinstance(item.get(field), str):
                    item[field] = _truncate_text(item[field], 160)
            item["excerpt"] = _truncate_text(str(item.get("excerpt") or ""), excerpt_limit)
            cleaned_excerpts.append(item)
        response["excerpts"] = cleaned_excerpts
        excerpts = cleaned_excerpts

    citations = response.get("citations")
    if isinstance(citations, list):
        cleaned_citations: list[dict[str, Any]] = []
        for item in citations:
            if not isinstance(item, dict):
                continue
            cleaned_citations.append(_clip_nested_strings(item, nested_limit))
        response["citations"] = cleaned_citations
        citations = cleaned_citations

    for list_field in (
        "target_subtopic_ids",
        "scope_subtopic_ids",
        "added_resource_ids",
        "new_resource_ids",
    ):
        raw_list = response.get(list_field)
        if isinstance(raw_list, list):
            response[list_field] = [
                _truncate_text(item, 160) for item in raw_list if isinstance(item, str)
            ]

    if isinstance(response.get("subject_id"), str):
        response["subject_id"] = _truncate_text(response["subject_id"], 160)

    revision = response.get("new_active_revision")
    if isinstance(revision, dict):
        response["new_active_revision"] = _clip_nested_strings(revision, nested_limit)

    search_errors = response.get("search_errors")
    if isinstance(search_errors, list):
        clipped_errors: list[dict[str, Any]] = []
        for item in search_errors[:8]:
            if isinstance(item, Mapping):
                clipped_errors.append(_clip_nested_strings(dict(item), nested_limit))
        response["search_errors"] = clipped_errors
        search_errors = clipped_errors

    def refresh() -> int:
        budget_obj["used_chars"] = _response_used_chars(response)
        return len(dump_json(response))

    approached = 0
    while refresh() > budget and approached < 1_000:
        approached += 1
        answer = str(response.get("answer") or "")
        if len(answer) > 80:
            response["answer"] = _truncate_text(answer, max(40, len(answer) // 2))
            continue

        changed = False
        for excerpt in sorted(
            [item for item in (response.get("excerpts") or []) if isinstance(item, dict)],
            key=lambda item: len(str(item.get("excerpt") or "")),
            reverse=True,
        ):
            text = str(excerpt.get("excerpt") or "")
            if len(text) > 40:
                excerpt["excerpt"] = _truncate_text(text, max(20, len(text) // 2))
                changed = True
                break
        if changed:
            continue

        error_text = str(response.get("error") or "")
        if len(error_text) > 60:
            response["error"] = _truncate_text(error_text, max(30, len(error_text) // 2))
            continue

        suggested = str(response.get("suggested_next_step") or "")
        if len(suggested) > 40:
            response["suggested_next_step"] = _truncate_text(
                suggested, max(20, len(suggested) // 2)
            )
            continue

        if _shrink_search_error_details(
            response.get("search_errors"), floor=8, threshold=20
        ):
            continue
        if _shrink_nested_longest(response.get("citations"), floor=8, threshold=20):
            continue

        changed = False
        for excerpt in response.get("excerpts") or []:
            if not isinstance(excerpt, dict):
                continue
            for field in (
                "excerpt",
                "title",
                "id",
                "material_type",
                "item_type",
                "subtopic_id",
            ):
                value = str(excerpt.get(field) or "")
                if len(value) > 12:
                    excerpt[field] = _truncate_text(value, max(6, len(value) // 2))
                    changed = True
                    break
            if changed:
                break
        if changed:
            continue

        if _shrink_nested_longest(
            response.get("new_active_revision"), floor=4, threshold=12
        ):
            continue

        changed = False
        for list_field in (
            "target_subtopic_ids",
            "scope_subtopic_ids",
            "added_resource_ids",
            "new_resource_ids",
        ):
            items = response.get(list_field)
            if not isinstance(items, list):
                continue
            for idx, item in enumerate(items):
                if isinstance(item, str) and len(item) > 12:
                    items[idx] = _truncate_text(item, max(6, len(item) // 2))
                    changed = True
                    break
            if changed:
                break
        if changed:
            continue
        if isinstance(response.get("subject_id"), str) and len(response["subject_id"]) > 12:
            response["subject_id"] = _truncate_text(
                str(response["subject_id"]), max(6, len(str(response["subject_id"])) // 2)
            )
            continue

        errors_list = response.get("search_errors") if isinstance(response.get("search_errors"), list) else []
        if len(errors_list) > 1:
            errors_list.pop()
            continue

        citations_list = (
            response.get("citations") if isinstance(response.get("citations"), list) else []
        )
        excerpts_list = (
            response.get("excerpts") if isinstance(response.get("excerpts"), list) else []
        )
        if len(citations_list) > 1:
            citations_list.pop()
            if len(excerpts_list) > 1:
                excerpts_list.pop()
            continue
        if len(excerpts_list) > 1:
            excerpts_list.pop()
            continue

        answer = str(response.get("answer") or "")
        if len(answer) > 40:
            response["answer"] = _truncate_text(answer, max(40, len(answer) // 2))
            continue
        suggested = str(response.get("suggested_next_step") or "")
        if len(suggested) > 20:
            response["suggested_next_step"] = _truncate_text(
                suggested, max(20, len(suggested) // 2)
            )
            continue
        if excerpts_list:
            excerpts_list.pop()
            continue
        if citations_list:
            citations_list.pop()
            continue
        if _shrink_search_error_details(response.get("search_errors"), floor=1, threshold=1):
            continue
        if _shrink_nested_longest(
            response.get("new_active_revision"), floor=1, threshold=1
        ):
            continue
        changed = False
        for list_field in (
            "added_resource_ids",
            "new_resource_ids",
            "scope_subtopic_ids",
            "target_subtopic_ids",
        ):
            items = response.get(list_field)
            if isinstance(items, list) and len(items) > 1:
                items.pop()
                changed = True
                break
        if changed:
            continue
        answer = str(response.get("answer") or "")
        if len(answer) > 1:
            response["answer"] = _truncate_text(answer, max(1, len(answer) // 2))
            continue
        suggested = str(response.get("suggested_next_step") or "")
        if len(suggested) > 1:
            response["suggested_next_step"] = _truncate_text(
                suggested, max(1, len(suggested) // 2)
            )
            continue
        if isinstance(response.get("error"), str) and len(response["error"]) > 1:
            response["error"] = _truncate_text(response["error"], max(1, len(response["error"]) // 2))
            continue
        if errors_list:
            errors_list.pop()
            continue
        changed = False
        for code_field in ("error_code", "field", "code", "model_status"):
            value = response.get(code_field)
            if isinstance(value, str) and len(value) > 24:
                response[code_field] = _truncate_text(
                    value, max(8, len(value) // 2)
                )
                changed = True
                break
        if changed:
            continue
        if isinstance(response.get("subject_id"), str) and len(response["subject_id"]) > 1:
            response["subject_id"] = _truncate_text(
                str(response["subject_id"]), max(1, len(str(response["subject_id"])) // 2)
            )
            continue
        break

    refresh()
    return response


def _material_excerpts_and_citations(
    hits: Sequence[Mapping[str, Any]],
    *,
    max_chars: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    excerpts: list[dict[str, Any]] = []
    citations: list[dict[str, Any]] = []
    seen_citations: set[str] = set()
    for hit in hits:
        excerpt: dict[str, Any] = {
            "material_type": str(hit.get("material_type") or ""),
            "id": str(hit.get("id") or ""),
            "title": str(hit.get("title") or ""),
            "excerpt": _truncate_text(str(hit.get("excerpt") or ""), max_chars),
        }
        if hit.get("item_type"):
            excerpt["item_type"] = str(hit["item_type"])
        if hit.get("subtopic_id"):
            excerpt["subtopic_id"] = str(hit["subtopic_id"])
        excerpts.append(excerpt)
        citation = hit.get("_citation")
        if isinstance(citation, Mapping):
            citation_dict = dict(citation)
            key = dump_json(citation_dict)
            if key not in seen_citations:
                seen_citations.add(key)
                citations.append(citation_dict)
    return excerpts, citations


_WEB_AGENT_AUTHOR = "agent:resource-agent"
_WEB_AGENT_REVIEWER = "agent:resource-review"
_WEB_READ_SOURCE_LIMIT = _EXCERPT_CHAR_LIMIT


class _ResourceWebValidationError(Exception):
    """Validated web-research mutation failure; nothing is persisted."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _web_cannot_verify_text() -> str:
    return (
        "I could not verify this from reliable source material, so I cannot verify it "
        "or treat it as settled."
    )


def _sanitize_web_errors(errors: Sequence[Any] | None) -> list[dict[str, Any]]:
    cleaned: list[dict[str, Any]] = []
    for item in errors or []:
        if not isinstance(item, Mapping):
            continue
        entry: dict[str, Any] = {}
        for key in ("code", "provider", "status_code", "message", "settings_url", "url"):
            if key in item and item[key] is not None:
                entry[key] = item[key]
        if entry:
            cleaned.append(entry)
    return cleaned[:8]


def _web_failure(
    code: str,
    message: str,
    *,
    search_errors: Sequence[Mapping[str, Any]] | None = None,
    answer_text: str | None = None,
) -> dict[str, Any]:
    safe_message = _clean_text(message) or "Could not verify the requested material."
    return {
        "match_type": "none",
        "hits": [],
        "answer": _web_cannot_verify_text() if answer_text is None else answer_text,
        "suggested_next_step": (
            "I could not verify this from reliable source material; continue without changing "
            "source material."
            if answer_text == ""
            else "Tell the learner this could not be verified and continue without changing source material."
        ),
        "changed": False,
        "added_or_changed": False,
        "added_resource_ids": [],
        "new_resource_ids": [],
        "new_active_revision": None,
        "error_code": code,
        "error": safe_message,
        "search_errors": _sanitize_web_errors(search_errors),
        "model_status": "not_called",
    }


def _web_cited_suggestion(
    *,
    hit: dict[str, Any],
    answer: str,
    suggested: str | None,
    default_step: str,
    model_status: str,
    search_errors: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "match_type": "web",
        "hits": [hit],
        "answer": answer,
        "suggested_next_step": suggested or default_step,
        "changed": False,
        "added_or_changed": False,
        "added_resource_ids": [],
        "new_resource_ids": [],
        "new_active_revision": None,
        "model_status": model_status,
        "search_errors": list(search_errors),
    }


def _scope_corpus_text(
    con: sqlite3.Connection,
    request: ResourceRequest,
    scope_info: Mapping[str, Any],
) -> str:
    parts: list[str] = []
    for subtopic in scope_info.get("subtopics") or []:
        if not isinstance(subtopic, Mapping):
            continue
        parts.extend(
            [
                str(subtopic.get("id") or ""),
                str(subtopic.get("title") or ""),
                str(subtopic.get("description") or ""),
                str(subtopic.get("topic_title") or ""),
            ]
        )
        outcomes = subtopic.get("outcomes")
        if isinstance(outcomes, Mapping):
            for key, value in outcomes.items():
                parts.extend([str(key), str(value)])
    subtopic_ids = [
        str(subtopic.get("id"))
        for subtopic in scope_info.get("subtopics") or []
        if isinstance(subtopic, Mapping) and str(subtopic.get("id") or "").strip()
    ]
    if not subtopic_ids:
        subtopic_ids = list(request.scope_subtopic_ids)
    for subtopic_id in subtopic_ids:
        detail = get_pack_detail(con, request.subject_id, subtopic_id)
        if detail is None:
            continue
        pack_body = detail.get("pack") if isinstance(detail.get("pack"), Mapping) else {}
        parts.extend(
            [
                str(detail.get("subtopic_id") or ""),
                str(pack_body.get("title") or ""),
                str(pack_body.get("version_scope") or ""),
            ]
        )
        outcomes = pack_body.get("outcomes")
        if isinstance(outcomes, Mapping):
            for key, value in outcomes.items():
                parts.extend([str(key), str(value)])
        for claim in detail.get("claims") or []:
            if isinstance(claim, Mapping):
                parts.append(str(claim.get("statement") or ""))
        for misconception in pack_body.get("misconceptions") or []:
            if isinstance(misconception, Mapping):
                parts.extend(
                    [
                        str(misconception.get("misconception") or ""),
                        str(misconception.get("correction") or ""),
                    ]
                )
    return " ".join(part for part in parts if part)


def _scope_tokens(text: str) -> set[str]:
    return {
        token
        for token in _query_tokens(text)
        if len(token) >= 2 and token not in _SCOPE_EXTRA_STOPWORDS
    }


def _subtopic_identity(
    subtopic_id: str,
    title: str,
    subject_id: str,
) -> tuple[set[str], str]:
    """Return distinctive ID anchors and the normalized full title phrase."""
    subject_tokens = set(_normalize_search_text(subject_id).split())
    normalized_id = _normalize_search_text(
        subtopic_id.replace(".", " ").replace("_", " ").replace("-", " ")
    )
    id_tokens = {
        token
        for token in _scope_tokens(normalized_id)
        if token not in subject_tokens
    }
    title_phrase = _normalize_search_text(title)
    if len(title_phrase.split()) < 2:
        title_phrase = ""
    return id_tokens, title_phrase


def _scope_subtopic_identity_map(
    subtopics: Sequence[Mapping[str, Any]],
    subtopic_ids: Sequence[str],
    subject_id: str,
) -> dict[str, tuple[set[str], str]]:
    by_id: dict[str, tuple[set[str], str]] = {}
    for item in subtopics:
        if not isinstance(item, Mapping):
            continue
        subtopic_id = _clean_text(item.get("id"))
        if not subtopic_id:
            continue
        by_id[subtopic_id] = _subtopic_identity(
            subtopic_id,
            _clean_text(item.get("title")),
            subject_id,
        )
    for subtopic_id in subtopic_ids:
        if subtopic_id not in by_id:
            by_id[subtopic_id] = _subtopic_identity(subtopic_id, "", subject_id)
    return by_id


def _explicit_subtopic_mentions(
    subtopics: Sequence[Mapping[str, Any]],
    subject_id: str,
    text: str,
) -> list[str]:
    normalized = f" {_normalize_search_text(text)} "
    if not normalized.strip():
        return []
    tokens = set(normalized.split())
    mentions: list[str] = []
    for item in subtopics:
        if not isinstance(item, Mapping):
            continue
        subtopic_id = _clean_text(item.get("id"))
        if not subtopic_id:
            continue
        id_tokens, title_phrase = _subtopic_identity(
            subtopic_id,
            _clean_text(item.get("title")),
            subject_id,
        )
        named_by_id = bool(id_tokens & tokens)
        named_by_title = bool(title_phrase and f" {title_phrase} " in normalized)
        if (named_by_id or named_by_title) and subtopic_id not in mentions:
            mentions.append(subtopic_id)
    return mentions


def _identity_subtopics_in_tokens(
    tokens: set[str],
    scope_ids: Sequence[str],
    identity_by_id: Mapping[str, tuple[set[str], str]],
) -> list[str]:
    matched: list[str] = []
    for subtopic_id in scope_ids:
        id_tokens, title_phrase = identity_by_id.get(subtopic_id, (set(), ""))
        if id_tokens & tokens:
            matched.append(subtopic_id)
            continue
        if title_phrase and set(title_phrase.split()) <= tokens:
            matched.append(subtopic_id)
    return matched


def _strong_subtopic_support(
    tokens: set[str],
    subtopic_id: str,
    corpus: set[str],
    identity_by_id: Mapping[str, tuple[set[str], str]],
) -> bool:
    if not tokens:
        return False
    id_tokens, title_phrase = identity_by_id.get(subtopic_id, (set(), ""))
    if id_tokens & tokens:
        return True
    if title_phrase and set(title_phrase.split()) <= tokens:
        return True
    return len(tokens & corpus) >= 2


def _unique_top_subtopic(scores: Mapping[str, int]) -> str | None:
    if not scores:
        return None
    best_score = max(scores.values())
    if best_score <= 0:
        return None
    top_ids = [subtopic_id for subtopic_id, score in scores.items() if score == best_score]
    if len(top_ids) != 1:
        return None
    return top_ids[0]


def _select_web_target(
    *,
    request: ResourceRequest,
    scope_subtopics: Sequence[Mapping[str, Any]],
    subtopic_corpora: Mapping[str, set[str]],
    identity_by_id: Mapping[str, tuple[set[str], str]],
    read_excerpt: str,
    proposals: Sequence[Mapping[str, Any]],
) -> str | None:
    """Select one target only when question/intent, claims, and read evidence agree."""
    scope_ids = list(subtopic_corpora.keys())
    if not scope_ids:
        return None

    question_mentions = _explicit_subtopic_mentions(
        scope_subtopics,
        request.subject_id,
        request.need,
    )
    intent_mentions = _explicit_subtopic_mentions(
        scope_subtopics,
        request.subject_id,
        request.intent,
    )
    if question_mentions and intent_mentions:
        if not any(
            mention in intent_mentions for mention in question_mentions
        ):
            return None
    mention_ids = question_mentions or intent_mentions
    if len(mention_ids) > 1:
        return None

    claim_text = " ".join(
        str(proposal.get("statement") or "")
        for proposal in proposals
        if isinstance(proposal, Mapping)
    )
    claim_tokens = _scope_tokens(claim_text)
    evidence_tokens = _scope_tokens(read_excerpt)
    asked_tokens = _scope_tokens(
        " ".join(part for part in (request.need, request.intent) if part)
    )

    claim_scores = {
        subtopic_id: len(claim_tokens & subtopic_corpora[subtopic_id])
        for subtopic_id in scope_ids
    }
    evidence_scores = {
        subtopic_id: len(evidence_tokens & subtopic_corpora[subtopic_id])
        for subtopic_id in scope_ids
    }
    query_scores = {
        subtopic_id: len(asked_tokens & subtopic_corpora[subtopic_id])
        for subtopic_id in scope_ids
    }
    claim_top = _unique_top_subtopic(claim_scores)
    evidence_top = _unique_top_subtopic(evidence_scores)
    if claim_top is None or evidence_top is None or claim_top != evidence_top:
        return None
    claim_anchors = _identity_subtopics_in_tokens(
        claim_tokens,
        scope_ids,
        identity_by_id,
    )
    evidence_anchors = _identity_subtopics_in_tokens(
        evidence_tokens,
        scope_ids,
        identity_by_id,
    )
    if len(claim_anchors) > 1 or len(evidence_anchors) > 1:
        return None
    if claim_anchors and claim_anchors[0] != evidence_top:
        return None
    if evidence_anchors and evidence_anchors[0] != evidence_top:
        return None
    if not _strong_subtopic_support(
        claim_tokens,
        evidence_top,
        subtopic_corpora[evidence_top],
        identity_by_id,
    ):
        return None
    if not _strong_subtopic_support(
        evidence_tokens,
        evidence_top,
        subtopic_corpora[evidence_top],
        identity_by_id,
    ):
        return None

    if mention_ids:
        target = mention_ids[0]
        return target if target == evidence_top else None

    query_top = _unique_top_subtopic(query_scores)
    if query_top != evidence_top:
        return None
    if not _strong_subtopic_support(
        asked_tokens,
        evidence_top,
        subtopic_corpora[evidence_top],
        identity_by_id,
    ):
        return None
    return evidence_top


def _capture_active_pack(
    con: sqlite3.Connection,
    subject_id: str,
    subtopic_id: str,
) -> dict[str, Any] | None:
    detail = get_pack_detail(con, subject_id, subtopic_id)
    if detail is None:
        return None
    if str(detail.get("status") or "") != "active":
        return None
    active_revision = detail.get("active_revision")
    if active_revision is None or int(active_revision) < 1:
        return None
    return {
        "pack_id": str(detail.get("pack_id") or ""),
        "subtopic_id": subtopic_id,
        "revision": int(active_revision),
        "revision_id": str(detail.get("revision_id") or ""),
        "content_digest": str(detail.get("content_digest") or ""),
    }


def _registered_subject_sources(con: sqlite3.Connection, subject_id: str) -> list[dict[str, Any]]:
    rows = con.execute(
        """
        SELECT s.id, s.title, s.url, s.authority_type, s.evidence_quality, s.status, s.data_json
        FROM sources s
        JOIN source_subjects ss ON ss.source_id = s.id
        WHERE ss.subject_id = ?
        ORDER BY ss.position ASC, s.id ASC
        """,
        (subject_id,),
    ).fetchall()
    sources: list[dict[str, Any]] = []
    for row in rows:
        url = _clean_text(row["url"])
        if not url.startswith(("http://", "https://")):
            continue
        data = load_json(row["data_json"], {})
        entry: dict[str, Any] = {
            "id": str(row["id"]),
            "title": str(row["title"] or row["id"]),
            "url": url,
            "authority_type": str(row["authority_type"] or "reference"),
            "evidence_quality": str(row["evidence_quality"] or "reference"),
            "status": str(row["status"] or "active"),
            "read": False,
            "registered": True,
        }
        if isinstance(data, Mapping) and isinstance(data.get("local_path"), str):
            entry["local_path"] = data["local_path"]
        sources.append(entry)
    return sources


def _plan_web_source(
    db_path: Path,
    subject_id: str,
    *,
    read_source: Mapping[str, Any],
    read_url: str,
    read_title: str,
) -> dict[str, Any]:
    with closing(connect_db(db_path)) as con:
        existing = con.execute(
            """
            SELECT s.* FROM sources s
            JOIN source_subjects ss ON ss.source_id = s.id
            WHERE ss.subject_id = ? AND TRIM(COALESCE(s.url, '')) = ?
            ORDER BY ss.position ASC, s.id ASC
            LIMIT 1
            """,
            (subject_id, read_url),
        ).fetchone()
        if existing is not None:
            existing_data = load_json(existing["data_json"], {})
            existing_local_path = (
                _clean_text(existing_data.get("local_path"))
                if isinstance(existing_data, Mapping)
                else ""
            )
            return {
                "existing": True,
                "source_id": str(existing["id"]),
                "title": str(existing["title"] or read_title or existing["id"]),
                "url": read_url,
                "location": {
                    "url": read_url,
                    "local_path": existing_local_path or None,
                },
                "candidate": None,
            }
        preferred = _clean_text(
            read_source.get("source_id") or read_source.get("id")
        )
        base_id = preferred or f"web-{slugify(read_title or read_url, 'source', max_len=32)}"
        base_id = re.sub(r"[^A-Za-z0-9._:-]+", "-", base_id).strip("-") or "web-source"
        source_id = base_id
        if con.execute("SELECT 1 FROM sources WHERE id = ?", (source_id,)).fetchone():
            digest = hashlib.sha256(read_url.encode("utf-8")).hexdigest()[:8]
            source_id = f"{base_id}-{digest}"
            suffix = 1
            while con.execute("SELECT 1 FROM sources WHERE id = ?", (source_id,)).fetchone():
                source_id = f"{base_id}-{digest}-{suffix}"
                suffix += 1
        return {
            "existing": False,
            "source_id": source_id,
            "title": read_title or read_url,
            "url": read_url,
            "location": {"url": read_url, "local_path": None},
            "candidate": {
                "id": source_id,
                "title": read_title or read_url,
                "url": read_url,
                "authority_type": "reference",
                "evidence_quality": "reference",
                "status": "active",
            },
        }


def _extract_model_claims(raw_output: str) -> tuple[Any, bool]:
    raw = (raw_output or "").strip()
    if not raw.startswith(("{", "```")):
        return None, False
    parsed = extract_json_payload(raw, expect_dict=True)
    if not isinstance(parsed, dict):
        return None, False
    if "claims" in parsed:
        return parsed.get("claims"), True
    if "claim" in parsed:
        value = parsed.get("claim")
        if isinstance(value, list):
            return value, True
        return ([value] if value is not None else []), True
    return None, False


def _claim_supported_by_excerpt(statement: str, excerpt: str) -> bool:
    claim_tokens = _scope_tokens(statement)
    excerpt_tokens = _scope_tokens(excerpt)
    if not claim_tokens or not excerpt_tokens:
        return False
    overlap = claim_tokens & excerpt_tokens
    if not overlap:
        return False
    return len(overlap) >= min(2, len(claim_tokens))


def _web_read_locator(source_id: str, read_url: str) -> dict[str, Any]:
    return {
        "source_id": source_id,
        "url": read_url,
        "section": "Read excerpt",
    }


def _build_web_claim_proposals(
    raw_claims: Any,
    has_explicit_claims: bool,
    answer: str,
    excerpt: str,
    *,
    source_id: str,
    read_url: str,
) -> list[dict[str, Any]]:
    if has_explicit_claims:
        if not isinstance(raw_claims, list) or not raw_claims:
            raise _ResourceWebValidationError(
                "CLAIM_VALIDATION_FAILED",
                "The synthesized claims were empty or malformed.",
            )
        if len(raw_claims) > 10:
            raise _ResourceWebValidationError(
                "CLAIM_VALIDATION_FAILED",
                "Too many synthesized claims were returned.",
            )
        if not answer or not _claim_supported_by_excerpt(answer, excerpt):
            raise _ResourceWebValidationError(
                "CLAIM_VALIDATION_FAILED",
                "The synthesized answer was not grounded in the successfully read source excerpt; no source material was changed.",
            )
        proposals: list[dict[str, Any]] = []
        for item in raw_claims:
            if not isinstance(item, Mapping):
                raise _ResourceWebValidationError(
                    "CLAIM_VALIDATION_FAILED",
                    "Each synthesized claim must be an object.",
                )
            statement = _neutralize_learner_text(
                _clean_text(item.get("statement") or item.get("claim") or item.get("text"))
            )
            if not statement:
                raise _ResourceWebValidationError(
                    "CLAIM_VALIDATION_FAILED",
                    "A synthesized claim was empty.",
                )
            if len(statement) > 2000:
                raise _ResourceWebValidationError(
                    "CLAIM_VALIDATION_FAILED",
                    "A synthesized claim exceeded the bounded claim length.",
                )
            if not _claim_supported_by_excerpt(statement, excerpt):
                raise _ResourceWebValidationError(
                    "CLAIM_VALIDATION_FAILED",
                    "A synthesized claim was not grounded in the successfully read source excerpt.",
                )
            raw_sources = item.get("source_ids")
            if raw_sources is None and isinstance(item.get("source_id"), str):
                raw_sources = [item.get("source_id")]
            if not isinstance(raw_sources, list) or not raw_sources:
                raise _ResourceWebValidationError(
                    "CLAIM_VALIDATION_FAILED",
                    "A synthesized claim must cite a read source ID.",
                )
            source_ids = _dedupe_strings(raw_sources)
            if not source_ids or any(sid != source_id for sid in source_ids):
                raise _ResourceWebValidationError(
                    "CLAIM_VALIDATION_FAILED",
                    "A synthesized claim cited an unread or unknown source.",
                )
            raw_locators = item.get("locators")
            if raw_locators is not None and not isinstance(raw_locators, list):
                raise _ResourceWebValidationError(
                    "CLAIM_VALIDATION_FAILED",
                    "Claim locators must be a non-empty list when provided.",
                )
            locators: list[Any] = []
            for locator in raw_locators or []:
                if isinstance(locator, str):
                    if locator.strip():
                        locators.append(locator.strip())
                    else:
                        raise _ResourceWebValidationError(
                            "CLAIM_VALIDATION_FAILED",
                            "Claim locators must be non-empty.",
                        )
                elif isinstance(locator, Mapping):
                    locator_dict = dict(locator)
                    if not locator_dict:
                        raise _ResourceWebValidationError(
                            "CLAIM_VALIDATION_FAILED",
                            "Claim locators must not be empty.",
                        )
                    locator_source = _clean_text(locator_dict.get("source_id"))
                    if locator_source and locator_source != source_id:
                        raise _ResourceWebValidationError(
                            "CLAIM_VALIDATION_FAILED",
                            "A claim locator referenced an unread source.",
                        )
                    locator_url = _clean_text(locator_dict.get("url"))
                    if locator_url and locator_url != read_url:
                        raise _ResourceWebValidationError(
                            "CLAIM_VALIDATION_FAILED",
                            "A claim locator referenced an unread URL.",
                        )
                    if not locator_source and not locator_url:
                        raise _ResourceWebValidationError(
                            "CLAIM_VALIDATION_FAILED",
                            "A claim locator must identify the read source ID or URL.",
                        )
                    locators.append(locator_dict)
                else:
                    raise _ResourceWebValidationError(
                        "CLAIM_VALIDATION_FAILED",
                        "Claim locators must be objects or non-empty strings.",
                    )
            if not locators:
                locators = [_web_read_locator(source_id, read_url)]
            scope = item.get("scope") if isinstance(item.get("scope"), Mapping) else {}
            claim_type = _clean_text(item.get("claim_type")) or "fact"
            claim_id = _clean_text(item.get("claim_id")) or None
            proposal: dict[str, Any] = {
                "statement": statement,
                "claim_type": claim_type,
                "scope": copy.deepcopy(dict(scope)),
                "source_ids": [source_id],
                "locators": locators,
            }
            if claim_id is not None:
                proposal["claim_id"] = _truncate_text(claim_id, 80)
            proposals.append(proposal)
        return proposals

    statement = _neutralize_learner_text(_truncate_text(_clean_text(answer), 1200))
    if not statement:
        raise _ResourceWebValidationError(
            "CLAIM_VALIDATION_FAILED",
            "No grounded claim could be synthesized from the read source.",
        )
    if not _claim_supported_by_excerpt(statement, excerpt):
        raise _ResourceWebValidationError(
            "CLAIM_VALIDATION_FAILED",
            "The synthesized answer was not grounded in the successfully read source excerpt.",
        )
    return [
        {
            "statement": statement,
            "claim_type": "fact",
            "scope": {},
            "source_ids": [source_id],
            "locators": [_web_read_locator(source_id, read_url)],
        }
    ]


def _next_web_claim_id(existing_ids: set[str], offset: int) -> str:
    index = offset + 1
    while f"resource-claim-{index}" in existing_ids:
        index += 1
    return f"resource-claim-{index}"


async def _synthesize_web_answer(
    db_path: Path,
    request: ResourceRequest,
    scope_info: Mapping[str, Any],
    hit: Mapping[str, Any],
    *,
    model_resolver: Any | None,
) -> tuple[str, str | None, str, Any, bool]:
    fallback_budget = max(80, min(1200, request.response_budget // 2))
    if model_resolver is None:
        return _deterministic_answer([hit], fallback_budget), None, "unavailable", None, False
    session_context = (
        scope_info.get("session_context")
        if isinstance(scope_info.get("session_context"), Mapping)
        else {}
    )
    session_id = _clean_text(session_context.get("session_id"))
    fallback_provider_id = _clean_text(session_context.get("provider_id"))
    fallback_model_id = _clean_text(session_context.get("model_id"))
    if (not fallback_provider_id or not fallback_model_id) and session_id:
        with closing(connect_db(db_path)) as con:
            session_row = con.execute(
                "SELECT provider_id, model_id FROM sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
        if session_row is not None:
            fallback_provider_id = str(session_row["provider_id"] or "").strip()
            fallback_model_id = str(session_row["model_id"] or "").strip()
    provider_id, model_id = resolve_resource_agent_model(
        db_path,
        fallback_provider_id=fallback_provider_id,
        fallback_model_id=fallback_model_id,
    )
    resource_session_id = f"{session_id}{RESOURCE_SESSION_SUFFIX}" if session_id else "resource"
    messages = _build_resource_messages(
        request,
        scope_info,
        [hit],
        include_claims=True,
    )
    try:
        model = model_resolver(provider_id, model_id, resource_session_id)
        response = await asyncio.wait_for(
            model.ainvoke(messages),
            timeout=RESOURCE_AGENT_TIMEOUT_SECONDS,
        )
        raw_text = extract_text_content(response)
        parsed_answer, parsed_suggested, status = _parse_model_answer(
            raw_text,
            budget=request.response_budget,
        )
        if not parsed_answer:
            raise _ResourceWebValidationError(
                "MODEL_VALIDATION_FAILED",
                "The synthesized response was empty, oversized, or malformed; no source material was changed.",
            )
        claims_raw, has_claims = _extract_model_claims(raw_text)
        return (
            parsed_answer,
            parsed_suggested,
            status,
            claims_raw if has_claims else None,
            has_claims,
        )
    except _ResourceWebValidationError:
        raise
    except Exception as exc:
        raise _ResourceWebValidationError(
            "MODEL_VALIDATION_FAILED",
            "The synthesized response could not be validated; no source material was changed.",
        ) from exc


def _commit_web_claim(
    db_path: Path,
    *,
    request: ResourceRequest,
    target_subtopic_id: str,
    base_pack: Mapping[str, Any],
    source_plan: Mapping[str, Any],
    read_url: str,
    read_title: str,
    read_excerpt: str,
    proposals: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    now_iso = utc_now_iso()
    source_id = str(source_plan["source_id"])
    planned_location = (
        source_plan.get("location")
        if isinstance(source_plan.get("location"), Mapping)
        else {}
    )
    expected_location = {
        "url": _clean_text(planned_location.get("url")) or read_url,
        "local_path": _clean_text(planned_location.get("local_path")) or None,
    }
    with closing(connect_db(db_path)) as con:
        try:
            con.execute("BEGIN IMMEDIATE")
            detail = get_pack_detail(con, request.subject_id, target_subtopic_id)
            if detail is None or str(detail.get("status") or "") != "active":
                raise _ResourceWebValidationError(
                    "PACK_REVISION_CHANGED",
                    "The active source material for this topic is no longer available; no changes were saved.",
                )
            if (
                str(detail.get("pack_id") or "") != str(base_pack.get("pack_id") or "")
                or int(detail.get("active_revision") or 0) != int(base_pack.get("revision") or 0)
                or str(detail.get("revision_id") or "") != str(base_pack.get("revision_id") or "")
                or str(detail.get("content_digest") or "")
                != str(base_pack.get("content_digest") or "")
            ):
                raise _ResourceWebValidationError(
                    "PACK_REVISION_CHANGED",
                    "The active source material changed while researching; retry from the latest revision.",
                )
            pack_body = (
                copy.deepcopy(detail.get("pack"))
                if isinstance(detail.get("pack"), dict)
                else {}
            )
            if not pack_body:
                raise _ResourceWebValidationError(
                    "PACK_VALIDATION_ERROR",
                    "The active source material could not be loaded for validation.",
                )
            pack_body["pack_id"] = str(detail.get("pack_id") or pack_body.get("pack_id") or "")
            pack_body["subtopic_id"] = target_subtopic_id
            existing_claims = (
                pack_body.get("claims") if isinstance(pack_body.get("claims"), list) else []
            )
            existing_claim_ids = {
                str(claim.get("claim_id"))
                for claim in existing_claims
                if isinstance(claim, Mapping) and claim.get("claim_id")
            }
            new_claims: list[dict[str, Any]] = []
            for proposal in proposals:
                requested_claim_id = _clean_text(proposal.get("claim_id"))
                if requested_claim_id and requested_claim_id not in existing_claim_ids:
                    claim_id = requested_claim_id
                else:
                    claim_id = _next_web_claim_id(existing_claim_ids, len(new_claims))
                existing_claim_ids.add(claim_id)
                scope_payload = copy.deepcopy(dict(proposal.get("scope") or {}))
                supplied_scope = _clean_text(scope_payload.get("subtopic_id"))
                if supplied_scope and supplied_scope != target_subtopic_id:
                    raise _ResourceWebValidationError(
                        "CLAIM_VALIDATION_FAILED",
                        "A synthesized claim was scoped to a different subtopic than the active target; no source material was changed.",
                    )
                scope_payload["subtopic_id"] = target_subtopic_id
                new_claims.append(
                    {
                        "claim_id": claim_id,
                        "claim_type": str(proposal.get("claim_type") or "fact"),
                        "statement": str(proposal["statement"]),
                        "scope": scope_payload,
                        "source_ids": list(proposal["source_ids"]),
                        "locators": copy.deepcopy(list(proposal["locators"])),
                    }
                )
            for claim in new_claims:
                if claim["source_ids"] != [source_id] or not claim["locators"]:
                    raise _ResourceWebValidationError(
                        "CLAIM_VALIDATION_FAILED",
                        "New claims must cite only the successfully read source with non-empty locators.",
                    )
            pack_body["claims"] = [*copy.deepcopy(existing_claims), *new_claims]
            pack_sources = _dedupe_strings(pack_body.get("sources") or [])
            if source_id not in pack_sources:
                pack_sources.append(source_id)
            pack_body["sources"] = pack_sources
            pack_body["author"] = _WEB_AGENT_AUTHOR

            if source_plan.get("existing"):
                source_row_now = con.execute(
                    """
                    SELECT s.* FROM sources s
                    JOIN source_subjects ss ON ss.source_id = s.id
                    WHERE ss.subject_id = ? AND s.id = ?
                    """,
                    (request.subject_id, source_id),
                ).fetchone()
                if source_row_now is None:
                    raise _ResourceWebValidationError(
                        "SOURCE_IDENTITY_CHANGED",
                        "The registered source identity changed while researching; no changes were saved.",
                    )
                source_location_now = source_location_from_row(source_row_now)
                if (
                    source_location_now.get("url") != read_url
                    or source_location_now != expected_location
                ):
                    raise _ResourceWebValidationError(
                        "SOURCE_IDENTITY_CHANGED",
                        "The registered source identity changed while researching; no changes were saved.",
                    )
            else:
                if con.execute("SELECT 1 FROM sources WHERE id = ?", (source_id,)).fetchone():
                    raise _ResourceWebValidationError(
                        "SOURCE_IDENTITY_CHANGED",
                        "The source identity was taken while researching; no changes were saved.",
                    )

            valid_source_ids = list_subject_source_ids(con, request.subject_id) | {source_id}
            wisdom_source_ids = list_subject_wisdom_source_ids(con, request.subject_id)
            validation_errors = validate_pack_draft(
                pack_body,
                valid_source_ids=valid_source_ids,
                wisdom_source_ids=wisdom_source_ids,
            )
            if validation_errors:
                raise _ResourceWebValidationError(
                    "PACK_VALIDATION_ERROR",
                    "; ".join(validation_errors),
                )

            candidate_sources = (
                [dict(source_plan["candidate"])] if source_plan.get("candidate") else []
            )
            committed = commit_research_batch(
                con,
                request.subject_id,
                packs=[pack_body],
                sources=candidate_sources,
                author=_WEB_AGENT_AUTHOR,
                reviewer_identity=_WEB_AGENT_REVIEWER,
                reviewer_kind="agent",
                review_note=(
                    "Automated Resource Agent revision committed after a successful web read "
                    "of verified source material."
                ),
            )
            source_row = con.execute(
                "SELECT * FROM sources WHERE id = ?", (source_id,)
            ).fetchone()
            if source_row is None:
                raise _ResourceWebValidationError(
                    "SOURCE_IDENTITY_CHANGED",
                    "The source record could not be confirmed after saving.",
                )
            actual_location = source_location_from_row(source_row)
            if (
                actual_location.get("url") != read_url
                or actual_location != expected_location
            ):
                raise _ResourceWebValidationError(
                    "SOURCE_IDENTITY_CHANGED",
                    "The source identity changed while researching; no changes were saved.",
                )
            resource_row = con.execute(
                "SELECT * FROM resources WHERE subject_id = ? AND source_id = ?",
                (request.subject_id, source_id),
            ).fetchone()
            annotation = _truncate_text(
                f"Read source: {source_plan.get('title') or read_title or source_id}",
                500,
            ) or source_id
            when_to_use = _truncate_text(
                f"Use when teaching: {request.need}",
                500,
            ) or None
            if resource_row is None:
                resource_row = resource_domain.create_resource(
                    con,
                    request.subject_id,
                    source_id=source_id,
                    kind="knowledge",
                    annotation=annotation,
                    when_to_use=when_to_use,
                    community_opt_out_note=None,
                    order_index=None,
                    archived=False,
                    now_iso=now_iso,
                )
            else:
                resource_id = str(resource_row["id"])
                con.execute(
                    """
                    UPDATE resources
                    SET archived = 0,
                        annotation = CASE
                            WHEN TRIM(COALESCE(annotation, '')) = '' THEN ?
                            ELSE annotation
                        END,
                        when_to_use = COALESCE(when_to_use, ?),
                        updated_at = ?
                    WHERE id = ? AND subject_id = ?
                    """,
                    (annotation, when_to_use, now_iso, resource_id, request.subject_id),
                )
            resource_id = str(resource_row["id"])
            stored = store_verified_read_tx(
                con,
                resource_id,
                source_id,
                location=actual_location,
                excerpt=read_excerpt,
                fetched_at=now_iso,
                now_iso=now_iso,
            )
            if stored is None:
                raise _ResourceWebValidationError(
                    "READ_PROVENANCE_FAILED",
                    "The verified read excerpt could not be persisted; no changes were saved.",
                )
            committed_pack = committed["packs"][0]
            revision_info = {
                **committed_pack,
                "active_revision": committed_pack["revision"],
                "created_at": now_iso,
            }
            con.commit()
            return {
                "resource_id": resource_id,
                "source_id": source_id,
                "new_active_revision": revision_info,
            }
        except _ResourceWebValidationError as exc:
            if con.in_transaction:
                con.rollback()
            return {"error_code": exc.code, "error": exc.message}
        except ApiProblem as exc:
            if con.in_transaction:
                con.rollback()
            return {"error_code": exc.code, "error": exc.message}
        except (sqlite3.Error, ValueError, TypeError) as exc:
            if con.in_transaction:
                con.rollback()
            return {
                "error_code": "PACK_VALIDATION_ERROR",
                "error": "Could not save verified source material; no changes were made.",
            }


async def research_resource_web(
    db_path: Path,
    *,
    request: ResourceRequest,
    scope_info: Mapping[str, Any],
    model_resolver: Any | None = None,
    http_transport: Any | None = None,
    allowed_roots: Sequence[str | Path] | None = None,
) -> dict[str, Any]:
    """Search/read the web under provenance rules, then auto-commit active-target ground truth."""
    with closing(connect_db(db_path)) as con:
        scope_text = _scope_corpus_text(con, request, scope_info)
        asked_text = " ".join(
            part for part in (request.need, request.intent) if part
        )
        asked_tokens = _scope_tokens(asked_text)
        scope_subtopics = [
            item
            for item in (scope_info.get("subtopics") or [])
            if isinstance(item, Mapping) and _clean_text(item.get("id"))
        ]
        scope_overlap = asked_tokens & _scope_tokens(scope_text)
        explicit_scope_mentions = _explicit_subtopic_mentions(
            scope_subtopics,
            request.subject_id,
            asked_text,
        )
        if (
            not asked_tokens
            or not scope_overlap
            or (not explicit_scope_mentions and len(scope_overlap) < 2)
        ):
            return _web_failure(
                "OUT_OF_SCOPE",
                "The lookup is unrelated to the active study material; no source material was changed.",
                answer_text="",
            )
        active_targets = set(
            request.active_target_subtopic_ids or request.target_subtopic_ids
        )
        mutable_candidates = [
            sid for sid in request.target_subtopic_ids if sid in active_targets
        ]
        base_packs: dict[str, dict[str, Any]] = {}
        subtopic_corpora: dict[str, set[str]] = {}
        for subtopic in scope_subtopics:
            subtopic_id = _clean_text(subtopic.get("id"))
            if not subtopic_id:
                continue
            subtopic_corpora[subtopic_id] = _scope_tokens(
                _scope_corpus_text(con, request, {"subtopics": [subtopic]})
            )
        for subtopic_id in request.scope_subtopic_ids:
            if subtopic_id not in subtopic_corpora:
                subtopic_corpora[subtopic_id] = _scope_tokens(
                    _scope_corpus_text(
                        con,
                        request,
                        {"subtopics": [{"id": subtopic_id}]},
                    )
                )
        for target_id in mutable_candidates:
            base_pack = _capture_active_pack(con, request.subject_id, target_id)
            if base_pack is not None:
                base_packs[target_id] = base_pack
        registered_sources = _registered_subject_sources(con, request.subject_id)

    await emit_stage(
        "resource_lookup",
        "Checking source material",
        "running",
        "Searching external sources.",
    )
    try:
        acquired = await acquire_sources(
            db_path=db_path,
            query=request.need or request.intent,
            use_web_search=True,
            seed_sources=registered_sources,
            source_id_prefix="web-",
            max_search_results=5,
            max_fetch_urls=3,
            excerpt_chars=_WEB_READ_SOURCE_LIMIT,
            http_transport=http_transport,
            allowed_roots=allowed_roots,
            include_context_sections=False,
            local_source_status="active",
            on_tool_activity=emit_tool_activity,
            stop_on_search_failure=True,
        )
    except Exception:
        await emit_stage(
            "resource_lookup",
            "Checking source material",
            "done",
            "Could not verify external source material.",
        )
        return _web_failure(
            "web_research_failed",
            "External source research could not be completed; no source material was changed.",
        )

    search_errors = _sanitize_web_errors(acquired.get("search_errors") or [])
    search_primary_ok = bool(acquired.get("search_primary_ok"))
    search_ok = bool(search_primary_ok or acquired.get("used_fallback"))
    if acquired.get("search_attempted") and not search_ok:
        provider_error = next(
            (
                error
                for error in search_errors
                if error.get("provider") not in {"fetch", "local_document"}
            ),
            None,
        )
        code = str(provider_error.get("code") if provider_error else "network_error")
        message = str(
            provider_error.get("message")
            if provider_error
            else "Web search failed; no source material was changed."
        )
        await emit_stage(
            "resource_lookup",
            "Checking source material",
            "done",
            "Could not verify external source material.",
        )
        return _web_failure(code, message, search_errors=search_errors)

    read_candidates: list[dict[str, Any]] = []
    for item in acquired.get("read_sources") or []:
        if not isinstance(item, Mapping):
            continue
        if str(item.get("kind") or "") != "web_page":
            continue
        url = _clean_text(item.get("url"))
        excerpt = str(item.get("excerpt") or "").strip()
        if not url.startswith(("http://", "https://")) or not excerpt:
            continue
        read_candidates.append(dict(item))
    if not read_candidates:
        fetch_errors = [
            error for error in search_errors if error.get("provider") == "fetch"
        ]
        discovered_urls = [
            str(source.get("url") or "").strip()
            for source in acquired.get("sources") or []
            if isinstance(source, Mapping) and not source.get("registered")
        ]
        target_fetch_errors = [
            error for error in fetch_errors if str(error.get("url") or "") in discovered_urls
        ]
        fetch_error = (
            target_fetch_errors[-1]
            if target_fetch_errors
            else (fetch_errors[-1] if fetch_errors and not discovered_urls else None)
        )
        if fetch_error is not None:
            code = str(fetch_error.get("code") or "network_error")
            message = str(
                fetch_error.get("message")
                or "The source page could not be read; no source material was changed."
            )
        else:
            code = "read_failed"
            message = (
                "No reliable source page could be successfully read; no source material was changed."
            )
        await emit_stage(
            "resource_lookup",
            "Checking source material",
            "done",
            "Could not verify external source material.",
        )
        return _web_failure(code, message, search_errors=search_errors)

    need_tokens = _scope_tokens(
        " ".join(part for part in (request.need, request.intent) if part)
    )
    registered_ids = {
        _clean_text(source.get("id"))
        for source in registered_sources
        if isinstance(source, Mapping) and _clean_text(source.get("id"))
    }

    def _read_candidate_key(pair: tuple[int, dict[str, Any]]) -> tuple[int, int, int]:
        index, candidate = pair
        text = f"{candidate.get('title') or ''} {candidate.get('excerpt') or ''}"
        score = len(need_tokens & _scope_tokens(text))
        source_key = _clean_text(candidate.get("source_id") or candidate.get("id"))
        return (score, 0 if source_key in registered_ids else 1, -index)

    read_source = max(enumerate(read_candidates), key=_read_candidate_key)[1]
    read_url = _clean_text(read_source.get("url"))
    read_title = _clean_text(read_source.get("title")) or read_url
    read_excerpt = str(read_source.get("excerpt") or "").strip()[:_WEB_READ_SOURCE_LIMIT]
    if not read_excerpt:
        await emit_stage(
            "resource_lookup",
            "Checking source material",
            "done",
            "Could not verify external source material.",
        )
        return _web_failure(
            "read_failed",
            "The source read returned no usable excerpt; no source material was changed.",
            search_errors=search_errors,
        )
    source_plan = _plan_web_source(
        db_path,
        request.subject_id,
        read_source=read_source,
        read_url=read_url,
        read_title=read_title,
    )
    source_id = str(source_plan["source_id"])
    if not _clean_text(source_plan.get("title")):
        source_plan["title"] = read_title or source_id
    citation = {
        "material_type": "resource",
        "title": source_plan["title"],
        "source_id": source_id,
        "source_ids": [source_id],
        "url": read_url,
        "locator": _web_read_locator(source_id, read_url),
    }
    hit = _make_hit(
        material_type="resource",
        item_id=source_id,
        title=source_plan["title"],
        excerpt=_bounded_excerpt(read_excerpt, 2000),
        citation=citation,
        score=100,
        item_type="web_read",
    )
    try:
        answer, suggested, model_status, raw_claims, has_explicit_claims = (
            await _synthesize_web_answer(
                db_path,
                request,
                scope_info,
                hit,
                model_resolver=model_resolver,
            )
        )
    except _ResourceWebValidationError as exc:
        await emit_stage(
            "resource_lookup",
            "Checking source material",
            "done",
            "Could not verify a grounded synthesis from the read source.",
        )
        return _web_failure(exc.code, exc.message, search_errors=search_errors)
    answer_neutral = _neutralize_learner_text(answer)
    try:
        proposals = _build_web_claim_proposals(
            raw_claims,
            has_explicit_claims,
            answer_neutral,
            read_excerpt,
            source_id=source_id,
            read_url=read_url,
        )
    except _ResourceWebValidationError as exc:
        await emit_stage(
            "resource_lookup",
            "Checking source material",
            "done",
            "Could not verify a grounded claim from the read source.",
        )
        return _web_failure(exc.code, exc.message, search_errors=search_errors)

    identity_by_id = _scope_subtopic_identity_map(
        scope_subtopics,
        list(subtopic_corpora.keys()),
        request.subject_id,
    )
    resolved_target = _select_web_target(
        request=request,
        scope_subtopics=scope_subtopics,
        subtopic_corpora=subtopic_corpora,
        identity_by_id=identity_by_id,
        read_excerpt=read_excerpt,
        proposals=proposals,
    )
    if resolved_target is not None:
        hit["subtopic_id"] = resolved_target
    selected_target = (
        resolved_target
        if resolved_target in active_targets and resolved_target in mutable_candidates
        else None
    )

    if not search_primary_ok:
        await emit_stage(
            "resource_lookup",
            "Checking source material",
            "done",
            f"Read external source material from {len(read_candidates)} page(s) as a suggestion only.",
        )
        return _web_cited_suggestion(
            hit=hit,
            answer=answer_neutral,
            suggested=suggested,
            default_step="Use this cited material as a suggestion only; no active source material was changed.",
            model_status=model_status,
            search_errors=search_errors,
        )

    if selected_target is None:
        await emit_stage(
            "resource_lookup",
            "Checking source material",
            "done",
            f"Read external source material from {len(read_candidates)} page(s).",
        )
        return _web_cited_suggestion(
            hit=hit,
            answer=answer_neutral,
            suggested=suggested,
            default_step="Use this cited material as a suggestion only; no active source material was changed.",
            model_status=model_status,
            search_errors=search_errors,
        )

    base_pack = base_packs.get(selected_target)
    if base_pack is None:
        await emit_stage(
            "resource_lookup",
            "Checking source material",
            "done",
            f"Read external source material from {len(read_candidates)} page(s).",
        )
        return _web_cited_suggestion(
            hit=hit,
            answer=answer_neutral,
            suggested=suggested,
            default_step="Run research for this topic before treating new material as settled ground truth.",
            model_status=model_status,
            search_errors=search_errors,
        )

    commit_result = _commit_web_claim(
        db_path,
        request=request,
        target_subtopic_id=selected_target,
        base_pack=base_pack,
        source_plan=source_plan,
        read_url=read_url,
        read_title=read_title,
        read_excerpt=read_excerpt,
        proposals=proposals,
    )
    if commit_result.get("error_code"):
        await emit_stage(
            "resource_lookup",
            "Checking source material",
            "done",
            "Could not verify or save new source material.",
        )
        return _web_failure(
            str(commit_result["error_code"]),
            str(commit_result.get("error") or "Validation failed; no source material was changed."),
            search_errors=search_errors,
        )
    await emit_stage(
        "resource_lookup",
        "Checking source material",
        "done",
        f"Read external source material from {len(read_candidates)} page(s) and saved a grounded revision.",
    )
    resource_id = str(commit_result["resource_id"])
    return {
        "match_type": "web",
        "hits": [hit],
        "answer": answer_neutral,
        "suggested_next_step": suggested
        or "Use the cited source material to continue teaching.",
        "changed": True,
        "added_or_changed": True,
        "added_resource_ids": [resource_id],
        "new_resource_ids": [resource_id],
        "new_active_revision": commit_result["new_active_revision"],
        "model_status": model_status,
        "search_errors": search_errors,
    }


def build_resource_web_researcher(
    db_path: Path,
    *,
    model_resolver: Any | None = None,
    http_transport: Any | None = None,
    allowed_roots: Sequence[str | Path] | None = None,
) -> _WEB_RESEARCHER:
    """Build the default web fallback for the Resource Agent seam."""

    async def _research(
        request: Mapping[str, Any] | ResourceRequest,
        scope_info: Mapping[str, Any],
        existing_hits: Sequence[dict[str, Any]],
    ) -> dict[str, Any]:
        del existing_hits
        if not isinstance(request, ResourceRequest):
            return _web_failure(
                "RESOURCE_REQUEST_INVALID",
                "Invalid Resource Agent request.",
            )
        return await research_resource_web(
            db_path,
            request=request,
            scope_info=scope_info,
            model_resolver=model_resolver,
            http_transport=http_transport,
            allowed_roots=allowed_roots,
        )

    return _research


async def execute_resource_agent(
    db_path: Path,
    *,
    raw_request: Mapping[str, Any],
    state: Mapping[str, Any],
    model_resolver: Any | None,
    web_researcher: _WEB_RESEARCHER | None = None,
) -> dict[str, Any]:
    """Run one isolated Resource Agent invocation and return its bounded response."""
    raw_budget = _response_budget_for_raw(raw_request)
    with closing(connect_db(db_path)) as con:
        request, error = prepare_resource_request(con, raw_request, state)
        if error is not None or request is None:
            payload = error or _error_response(
                "RESOURCE_REQUEST_INVALID",
                "Invalid Resource Agent request.",
            )
            payload["budget"] = {"max_chars": raw_budget, "used_chars": 0}
            return _bound_response(payload, raw_budget)
        lookup_call_id = f"resource-search-{uuid.uuid4().hex[:8]}"
        read_call_id = f"resource-read-{uuid.uuid4().hex[:8]}"
        await emit_stage("resource_lookup", "Checking local material", "running")
        await emit_tool_activity(
            phase="start",
            call_id=lookup_call_id,
            name="resource_local_search",
            input_data={
                "subject_id": request.subject_id,
                "target_subtopic_ids": list(request.target_subtopic_ids),
                "material_types": list(request.material_types),
                "query": request.need,
            },
        )
        scope_info, hits = lookup_local_material(con, request)
        await emit_tool_activity(
            phase="end",
            call_id=lookup_call_id,
            name="resource_local_search",
            output_data={
                "match_count": len(hits),
                "material_types": sorted({str(hit.get("material_type")) for hit in hits}),
            },
            status="ok",
        )
        await emit_tool_activity(
            phase="start",
            call_id=read_call_id,
            name="resource_local_read",
            input_data={
                "match_ids": [str(hit.get("id")) for hit in hits],
                "match_count": len(hits),
            },
        )
        await emit_tool_activity(
            phase="end",
            call_id=read_call_id,
            name="resource_local_read",
            output_data={
                "excerpt_count": len(hits),
                "cited": len(hits),
            },
            status="ok",
        )
        await emit_stage(
            "resource_lookup",
            "Checking local material",
            "done",
            f"Found {len(hits)} local match(es)." if hits else "No matching local material found.",
        )

    local_hits = [item for item in hits if isinstance(item, dict)]
    local_sufficient = local_hits_are_sufficient(request, local_hits)
    excerpt_max_chars = min(MAX_EXCERPT_CHARS, max(160, request.response_budget // 6))
    excerpts, citations = _material_excerpts_and_citations(
        local_hits,
        max_chars=excerpt_max_chars,
    )
    changed = False
    added_resource_ids: list[str] = []
    new_active_revision: dict[str, Any] | None = None
    added_or_changed = False
    match_type = "local" if local_hits else "none"
    suggested_next_step = (
        "Use the cited local material to continue teaching."
        if local_hits
        else "No local material matched; research the active subtopic before teaching a new claim."
    )

    answer = ""
    model_status = "not_called"
    web_failure_fields: dict[str, Any] = {}
    needs_web = web_researcher is not None and (
        not local_hits or not local_sufficient
    )
    if needs_web:
        web_scope_info = dict(scope_info)
        web_scope_info["target_subtopic_ids"] = list(request.target_subtopic_ids)
        web_scope_info["active_target_subtopic_ids"] = list(
            request.active_target_subtopic_ids or request.target_subtopic_ids
        )
        web_scope_info["session_context"] = {
            "session_id": _clean_text(state.get("session_id")),
            "provider_id": _clean_text(state.get("provider_id")),
            "model_id": _clean_text(state.get("model_id")),
        }
        try:
            web_result = await web_researcher(request, web_scope_info, list(local_hits))
        except Exception:
            web_result = None
        if isinstance(web_result, dict):
            raw_web_hits = web_result.get("hits")
            web_hit_list = (
                [item for item in raw_web_hits if isinstance(item, dict)]
                if isinstance(raw_web_hits, list)
                else []
            )
            web_result_match = str(web_result.get("match_type") or "")
            web_usable = bool(web_hit_list) or (
                web_result_match in {"web", "mixed"}
                and bool(
                    web_result.get("answer")
                    or web_result.get("new_active_revision")
                    or web_result.get("changed")
                )
            )
            if web_usable:
                combined_hits = list(local_hits)
                seen_hit_keys = {
                    (str(hit.get("material_type") or ""), str(hit.get("id") or ""))
                    for hit in combined_hits
                }
                for web_hit in web_hit_list:
                    hit_key = (
                        str(web_hit.get("material_type") or ""),
                        str(web_hit.get("id") or ""),
                    )
                    if hit_key not in seen_hit_keys:
                        seen_hit_keys.add(hit_key)
                        combined_hits.append(web_hit)
                hits = combined_hits
                excerpts, citations = _material_excerpts_and_citations(
                    combined_hits,
                    max_chars=excerpt_max_chars,
                )
                if web_result.get("model_status"):
                    model_status = str(web_result["model_status"])
                if web_result.get("answer"):
                    answer = str(web_result["answer"])
                elif not answer:
                    answer = _deterministic_answer(
                        combined_hits,
                        max(80, request.response_budget // 2),
                    )
                if web_result.get("suggested_next_step"):
                    suggested_next_step = str(web_result["suggested_next_step"])
                if local_hits and web_hit_list:
                    match_type = "mixed"
                elif web_hit_list:
                    match_type = "web"
                elif web_result_match in {"web", "mixed"}:
                    match_type = "mixed" if local_hits else "web"
                elif local_hits:
                    match_type = "local"
                else:
                    match_type = "none"
                added_resource_ids = [
                    str(item)
                    for item in (web_result.get("added_resource_ids") or [])
                    if str(item)
                ]
                new_active_revision = (
                    web_result.get("new_active_revision")
                    if isinstance(web_result.get("new_active_revision"), dict)
                    else None
                )
                changed = bool(web_result.get("changed"))
                added_or_changed = bool(web_result.get("added_or_changed", changed))
                for field in ("error_code", "error", "search_errors"):
                    if field in web_result and web_result.get(field) is not None:
                        web_failure_fields[field] = web_result[field]
            else:
                if web_result.get("model_status"):
                    model_status = str(web_result["model_status"])
                for field in ("error_code", "error", "search_errors"):
                    if field in web_result and web_result.get(field) is not None:
                        web_failure_fields[field] = web_result[field]
                if local_hits:
                    match_type = "local"
                    answer = str(web_result.get("answer") or "")
                    if web_result.get("suggested_next_step"):
                        suggested_next_step = str(web_result["suggested_next_step"])
                else:
                    match_type = "none"
                    excerpts, citations = [], []
                    answer = str(web_result.get("answer") or "")
                    if web_result.get("suggested_next_step"):
                        suggested_next_step = str(web_result["suggested_next_step"])
        else:
            if not local_hits:
                match_type = "none"
                excerpts, citations = [], []
                suggested_next_step = (
                    "I could not verify this from reliable source material; continue without "
                    "changing source material."
                )
            else:
                match_type = "local"
                answer = ""
                suggested_next_step = (
                    "I could not verify this from reliable source material; continue without "
                    "changing source material."
                )

    if not needs_web and local_hits:
        if model_resolver is None:
            model_status = "unavailable"
            answer = _deterministic_answer(local_hits, max(80, request.response_budget // 2))
        else:
            fallback_provider_id = _clean_text(state.get("provider_id"))
            fallback_model_id = _clean_text(state.get("model_id"))
            if not fallback_provider_id or not fallback_model_id:
                session_id = _clean_text(state.get("session_id"))
                if session_id:
                    with closing(connect_db(db_path)) as con:
                        session_row = con.execute(
                            "SELECT provider_id, model_id FROM sessions WHERE id = ?",
                            (session_id,),
                        ).fetchone()
                    if session_row is not None:
                        fallback_provider_id = str(session_row["provider_id"] or "").strip()
                        fallback_model_id = str(session_row["model_id"] or "").strip()
            provider_id, model_id = resolve_resource_agent_model(
                db_path,
                fallback_provider_id=fallback_provider_id,
                fallback_model_id=fallback_model_id,
            )
            session_id = _clean_text(state.get("session_id"))
            resource_session_id = (
                f"{session_id}{RESOURCE_SESSION_SUFFIX}"
                if session_id
                else "resource"
            )
            messages = _build_resource_messages(request, scope_info, local_hits)
            try:
                model = model_resolver(provider_id, model_id, resource_session_id)
                response = await asyncio.wait_for(
                    model.ainvoke(messages),
                    timeout=RESOURCE_AGENT_TIMEOUT_SECONDS,
                )
                raw_text = extract_text_content(response)
                parsed_answer, parsed_suggested, status = _parse_model_answer(
                    raw_text,
                    budget=request.response_budget,
                )
                model_status = status
                if parsed_answer:
                    answer = parsed_answer
                    if parsed_suggested:
                        suggested_next_step = parsed_suggested
                else:
                    answer = _deterministic_answer(
                        local_hits, max(80, request.response_budget // 2)
                    )
            except Exception:
                model_status = "unavailable"
                answer = _deterministic_answer(
                    local_hits, max(80, request.response_budget // 2)
                )

    response_payload: dict[str, Any] = {
        "status": "ok",
        "match_type": match_type,
        "subject_id": request.subject_id,
        "target_subtopic_ids": list(request.target_subtopic_ids),
        "scope_subtopic_ids": list(request.scope_subtopic_ids),
        "answer": answer,
        "excerpts": excerpts,
        "citations": citations,
        "changed": changed,
        "added_or_changed": added_or_changed,
        "added_resource_ids": added_resource_ids,
        "new_resource_ids": list(added_resource_ids),
        "new_active_revision": new_active_revision,
        "suggested_next_step": suggested_next_step,
        "model_status": model_status,
        "budget": {
            "max_chars": request.response_budget,
            "used_chars": len(answer) + sum(len(item["excerpt"]) for item in excerpts),
        },
        **web_failure_fields,
    }
    response_payload["answer"] = _neutralize_learner_text(
        str(response_payload.get("answer") or "")
    )
    response_payload["suggested_next_step"] = _neutralize_learner_text(
        str(response_payload.get("suggested_next_step") or "")
    )
    response_payload = _bound_response(response_payload, request.response_budget)
    return response_payload


__all__ = [
    "DEFAULT_DEPTH_BUDGETS",
    "MATERIAL_TYPES",
    "RESOURCE_AGENT_MODEL_SETTING_KEY",
    "RESOURCE_SESSION_SUFFIX",
    "ResourceRequest",
    "build_resource_web_researcher",
    "execute_resource_agent",
    "get_resource_agent_model_settings",
    "local_hits_are_sufficient",
    "lookup_local_material",
    "prepare_resource_request",
    "research_resource_web",
    "resolve_resource_agent_model",
    "set_resource_agent_model_settings",
]