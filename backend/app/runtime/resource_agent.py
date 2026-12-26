"""Stateless Resource Agent: scoped deterministic local lookup and tool contract (#97).

The Resource Agent receives a structured request (never the session transcript),
searches local subject material deterministically and lexically, optionally
synthesizes a compact bounded answer through its configurable model role, and
returns cited material to the calling study agent. Web research and active-pack
auto-commit hooks belong to #98 and stay behind ``web_researcher``/response slots.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
import re
import sqlite3
from typing import Any
import uuid

from langchain_core.messages import HumanMessage, SystemMessage

from app.db import connect_db, dump_json, load_json, utc_now_iso
from app.domain.knowledge_packs import get_pack_detail
from app.domain.lesson_page_render import strip_legacy_lesson_sections
from app.domain.learning_records import list_learning_records
from app.domain.providers import (
    get_provider_record,
    validate_usable_provider,
)
from app.domain.resource_reads import resource_read_fields
from app.domain.topic_context import (
    format_glossary_prompt_line,
    load_subject_glossary_terms,
)
from app.errors import ApiProblem
from app.runtime._llm_json import extract_json_payload, extract_text_content
from app.runtime.streaming import emit_stage, emit_tool_activity

RESOURCE_SESSION_SUFFIX = ":resource"
RESOURCE_AGENT_MODEL_SETTING_KEY = "resource_agent_model"
RESOURCE_AGENT_TIMEOUT_SECONDS = 30.0
MAX_RESPONSE_BUDGET_CHARS = 16_000
MIN_RESPONSE_BUDGET_CHARS = 200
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


def prepare_resource_request(
    con: sqlite3.Connection,
    raw: Mapping[str, Any],
    state: Mapping[str, Any],
) -> tuple[ResourceRequest | None, dict[str, Any] | None]:
    """Validate and normalize the structured tool request against subject scope."""
    subject_id = (
        _clean_text(raw.get("subject_id"))
        or _clean_text(state.get("subject_id"))
        or ""
    )
    session_id = _clean_text(state.get("session_id"))
    if not subject_id and session_id:
        session_row = con.execute(
            "SELECT subject_id FROM sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
        if session_row is not None:
            subject_id = str(session_row["subject_id"])
    if not subject_id:
        return None, _error_response(
            "RESOURCE_REQUEST_INVALID",
            "subject_id is required for a Resource Agent lookup.",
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
    if not state_targets and session_id:
        session_row = con.execute(
            "SELECT targets_json FROM sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
        if session_row is not None:
            loaded = load_json(session_row["targets_json"], [])
            if isinstance(loaded, list):
                state_targets = _dedupe_strings(loaded)

    explicit_raw = raw.get("target_subtopic_ids")
    if explicit_raw is None:
        explicit_raw = raw.get("subtopic_ids")
    explicit_targets: list[str] = []
    if isinstance(explicit_raw, (list, tuple)):
        explicit_targets = _dedupe_strings(explicit_raw)
    elif isinstance(explicit_raw, str) and explicit_raw.strip():
        explicit_targets = _dedupe_strings([explicit_raw])

    active_targets = state_targets or explicit_targets
    if not active_targets:
        return None, _error_response(
            "RESOURCE_REQUEST_INVALID",
            "target_subtopic_ids must identify at least one active target subtopic.",
            field="target_subtopic_ids",
        )

    edges = _load_prerequisite_edges(con, subject_id)
    prerequisite_ids = _prerequisite_closure(active_targets, edges)
    allowed_scope = set(active_targets) | set(prerequisite_ids)
    if explicit_targets and not state_targets:
        active_targets = explicit_targets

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
    if explicit_targets and state_targets:
        out_of_scope = [item for item in explicit_targets if item not in allowed_scope]
        if out_of_scope:
            return None, _error_response(
                "OUT_OF_SCOPE",
                "Requested subtopic(s) are outside the active targets and their prerequisites: "
                + ", ".join(out_of_scope),
                field="target_subtopic_ids",
            )

    need = " ".join(
        part
        for part in (
            _clean_text(raw.get("question")),
            _clean_text(raw.get("concept")),
            _clean_text(raw.get("claim")),
            _clean_text(raw.get("query")),
            _clean_text(raw.get("need")),
        )
        if part
    )
    intent = _clean_text(raw.get("intent")) or _clean_text(raw.get("purpose"))
    if not need and not intent:
        return None, _error_response(
            "RESOURCE_REQUEST_INVALID",
            "A concept, question, or claim is required for a Resource Agent lookup.",
            field="question",
        )
    if not intent:
        intent = need
    if not need:
        need = intent

    teaching_context = " ".join(
        part
        for part in (
            _clean_text(raw.get("teaching_context")),
            _clean_text(raw.get("teaching_stage")),
            _clean_text(raw.get("stage")),
            _clean_text(raw.get("plan_chunk")),
        )
        if part
    )

    material_input = raw.get("material_types")
    if material_input is None:
        material_input = raw.get("desired_material_types")
    if material_input is None:
        material_input = raw.get("desired_types")
    material_types, material_error = _normalize_material_types(material_input)
    if material_error is not None:
        return None, _error_response(
            "RESOURCE_REQUEST_INVALID",
            material_error,
            field="material_types",
        )

    depth = (
        _clean_text(raw.get("depth")) or _clean_text(raw.get("desired_depth")) or "standard"
    ).casefold()
    if depth not in DEFAULT_DEPTH_BUDGETS:
        depth = "standard"

    raw_budget = raw.get("response_budget")
    if raw_budget is None:
        raw_budget = raw.get("response_budget_chars")
    if raw_budget is None:
        raw_budget = raw.get("max_chars")
    budget = DEFAULT_DEPTH_BUDGETS.get(depth, DEFAULT_RESPONSE_BUDGET_CHARS)
    if raw_budget is not None and not isinstance(raw_budget, bool):
        try:
            parsed_budget = int(raw_budget)
        except (TypeError, ValueError):
            parsed_budget = budget
        if parsed_budget > 0:
            budget = max(MIN_RESPONSE_BUDGET_CHARS, min(MAX_RESPONSE_BUDGET_CHARS, parsed_budget))

    scope_subtopic_ids = _dedupe_strings([*active_targets, *prerequisite_ids])
    request = ResourceRequest(
        subject_id=subject_id,
        target_subtopic_ids=tuple(active_targets),
        scope_subtopic_ids=tuple(scope_subtopic_ids),
        intent=intent,
        teaching_context=teaching_context,
        need=need,
        material_types=tuple(material_types),
        depth=depth,
        response_budget=budget,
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
    key_corpus = _normalize_search_text(" ".join(part for part in keys if part))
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
    del key_corpus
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
        source_snippet = ""
        for key in ("snippet", "excerpt"):
            candidate = source_data.get(key)
            if isinstance(candidate, str) and candidate.strip():
                source_snippet = candidate.strip()
                break
        fields = [
            str(row["annotation"] or ""),
            str(row["when_to_use"] or ""),
            str(row["kind"] or ""),
            source_title,
            source_url or "",
            local_path or "",
            verified_excerpt or "",
            source_snippet,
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
        elif source_snippet:
            parts.append(source_snippet)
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


def _neutralize_learner_text(value: str) -> str:
    """Keep internal tool/pack/context names out of learner-facing Resource Agent prose."""
    replacements = (
        ("consult_resource_agent", "local material lookup"),
        ("frozen session prefix", "session context"),
        ("knowledge pack", "source material"),
        ("topic context", "session material"),
        ("resource agent", "source lookup"),
    )
    text = value
    for internal, neutral in replacements:
        text = re.sub(re.escape(internal), neutral, text, flags=re.IGNORECASE)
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
) -> list[SystemMessage | HumanMessage]:
    system = SystemMessage(
        content=(
            "You are the stateless Resource Agent. Synthesize a concise, sufficient teaching answer "
            "using ONLY the structured request and local source material provided. Do not invent facts "
            "or citations. Never mention internal tool, pack, or context names in learner-facing prose. "
            "Respond with ONLY a JSON object: "
            '{"answer": "bounded synthesized answer", "suggested_next_step": "optional next step"}.\n'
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
        'Return JSON: {"answer": "...", "suggested_next_step": "..."}',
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


def _bound_response(response: dict[str, Any], budget: int) -> dict[str, Any]:
    answer_limit = max(80, min(2_500, budget // 2))
    excerpt_limit = min(MAX_EXCERPT_CHARS, max(120, budget // 6))
    response["answer"] = _truncate_text(str(response.get("answer") or ""), answer_limit)
    for excerpt in response.get("excerpts") or []:
        excerpt["excerpt"] = _truncate_text(str(excerpt.get("excerpt") or ""), excerpt_limit)
    if len(str(response.get("suggested_next_step") or "")) > 500:
        response["suggested_next_step"] = _truncate_text(
            str(response.get("suggested_next_step") or ""), 500
        )

    def size() -> int:
        return len(dump_json(response))

    approached = 0
    while size() > budget and approached < 200:
        approached += 1
        answer = str(response.get("answer") or "")
        excerpts = response.get("excerpts") or []
        citations = response.get("citations") or []
        suggested = str(response.get("suggested_next_step") or "")
        if len(answer) > 60:
            response["answer"] = _truncate_text(answer, max(40, len(answer) // 2))
            continue
        changed = False
        for excerpt in sorted(
            excerpts, key=lambda item: len(str(item.get("excerpt") or "")), reverse=True
        ):
            text = str(excerpt.get("excerpt") or "")
            if len(text) > 60:
                excerpt["excerpt"] = _truncate_text(text, max(40, len(text) // 2))
                changed = True
                break
        if changed:
            continue
        if len(citations) > 1:
            citations.pop()
            if len(excerpts) > 1:
                excerpts.pop()
            continue
        if len(excerpts) > 1:
            excerpts.pop()
            continue
        if len(suggested) > 20:
            response["suggested_next_step"] = _truncate_text(suggested, max(1, len(suggested) // 2))
            continue
        if excerpts:
            text = str(excerpts[0].get("excerpt") or "")
            if len(text) > 1:
                excerpts[0]["excerpt"] = _truncate_text(text, max(1, len(text) // 2))
                continue
            for field in ("title", "id"):
                value = str(excerpts[0].get(field) or "")
                if len(value) > 4:
                    excerpts[0][field] = _truncate_text(value, max(1, len(value) // 2))
                    changed = True
                    break
            if changed:
                continue
        for citation in citations:
            title = str(citation.get("title") or "")
            if len(title) > 4:
                citation["title"] = _truncate_text(title, max(1, len(title) // 2))
                changed = True
                break
            locator = citation.get("locator")
            if isinstance(locator, dict):
                for key, value in locator.items():
                    if isinstance(value, str) and len(value) > 4:
                        locator[key] = _truncate_text(value, max(1, len(value) // 2))
                        changed = True
                        break
                if changed:
                    break
        if changed:
            continue
        if len(answer) > 1:
            response["answer"] = _truncate_text(answer, max(1, len(answer) // 2))
            continue
        if len(suggested) > 1:
            response["suggested_next_step"] = _truncate_text(suggested, 1)
            continue
        if len(citations) > 1:
            citations.pop()
            continue
        break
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


async def execute_resource_agent(
    db_path: Path,
    *,
    raw_request: Mapping[str, Any],
    state: Mapping[str, Any],
    model_resolver: Any | None,
    web_researcher: _WEB_RESEARCHER | None = None,
) -> dict[str, Any]:
    """Run one isolated Resource Agent invocation and return its bounded response."""
    with closing(connect_db(db_path)) as con:
        request, error = prepare_resource_request(con, raw_request, state)
        if error is not None or request is None:
            return error or _error_response(
                "RESOURCE_REQUEST_INVALID",
                "Invalid Resource Agent request.",
            )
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

    excerpts, citations = _material_excerpts_and_citations(
        hits,
        max_chars=min(MAX_EXCERPT_CHARS, max(160, request.response_budget // 6)),
    )
    changed = False
    added_resource_ids: list[str] = []
    new_active_revision: dict[str, Any] | None = None
    added_or_changed = False
    match_type = "local" if hits else "none"
    suggested_next_step = (
        "Use the cited local material to continue teaching."
        if hits
        else "No local material matched; research the active subtopic before teaching a new claim."
    )

    answer = ""
    model_status = "not_called"
    if hits:
        if model_resolver is None:
            model_status = "unavailable"
            answer = _deterministic_answer(hits, max(80, request.response_budget // 2))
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
            messages = _build_resource_messages(request, scope_info, hits)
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
                    answer = _deterministic_answer(hits, max(80, request.response_budget // 2))
            except Exception:
                model_status = "unavailable"
                answer = _deterministic_answer(hits, max(80, request.response_budget // 2))

    # #98 extension seam: only after local lookup misses and web fallback is wired in.
    if not hits and web_researcher is not None:
        try:
            web_result = await web_researcher(request, scope_info, [])
        except Exception:
            web_result = None
        if isinstance(web_result, dict):
            web_hits = web_result.get("hits")
            if isinstance(web_hits, list):
                hits = [item for item in web_hits if isinstance(item, dict)]
                web_excerpts, web_citations = _material_excerpts_and_citations(
                    hits,
                    max_chars=min(MAX_EXCERPT_CHARS, max(160, request.response_budget // 6)),
                )
                excerpts, citations = web_excerpts, web_citations
            if web_result.get("answer"):
                answer = str(web_result["answer"])
            if web_result.get("suggested_next_step"):
                suggested_next_step = str(web_result["suggested_next_step"])
            if web_result.get("match_type") in {"web", "mixed"}:
                match_type = str(web_result["match_type"])
            added_resource_ids = [
                str(item) for item in (web_result.get("added_resource_ids") or []) if str(item)
            ]
            new_active_revision = (
                web_result.get("new_active_revision")
                if isinstance(web_result.get("new_active_revision"), dict)
                else None
            )
            changed = bool(web_result.get("changed"))
            added_or_changed = changed
        elif not hits:
            match_type = "none"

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
    }
    response_payload["answer"] = _neutralize_learner_text(
        str(response_payload.get("answer") or "")
    )
    response_payload["suggested_next_step"] = _neutralize_learner_text(
        str(response_payload.get("suggested_next_step") or "")
    )
    response_payload = _bound_response(response_payload, request.response_budget)
    response_payload["budget"]["used_chars"] = len(str(response_payload.get("answer") or "")) + sum(
        len(str(item.get("excerpt") or "")) for item in response_payload.get("excerpts") or []
    )
    return response_payload


__all__ = [
    "DEFAULT_DEPTH_BUDGETS",
    "MATERIAL_TYPES",
    "RESOURCE_AGENT_MODEL_SETTING_KEY",
    "RESOURCE_SESSION_SUFFIX",
    "ResourceRequest",
    "execute_resource_agent",
    "get_resource_agent_model_settings",
    "lookup_local_material",
    "prepare_resource_request",
    "resolve_resource_agent_model",
    "set_resource_agent_model_settings",
]
