"""Pure source-grounding policy helpers shared by draft persistence and Builder flows.

Keeps read-source eligibility, identity-safe read provenance matching, and
relevance/support checks out of SQLite transaction code so creation gates,
research refreshes, proposal acceptance, and retry prioritization agree.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import json
import re
from typing import Any

from app.runtime.acquisition import dedupe_read_sources
from app.runtime.source_identity import (
    ReadMaps,
    locations_are_compatible,
    read_provenance_maps,
    read_record_for_source,
)

_RELEVANCE_WORD_RE = re.compile(r"[a-z0-9]+")
# Only grammatical/boilerplate words are stopwords. Subject words such as
# "backend", "interview", "prep", and "core" carry meaning and must participate
# in relevance matching.
_RELEVANCE_STOPWORDS = frozenset(
    {
        "a", "an", "the", "and", "or", "of", "to", "in", "on", "at", "by", "for",
        "with", "from", "as", "is", "are", "was", "were", "be", "been", "being",
        "it", "its", "this", "that", "these", "those", "your", "you", "we", "our",
        "i", "my", "me", "how", "what", "why", "when", "where", "who", "which",
        "can", "will", "would", "should", "could", "do", "does", "did", "not", "no",
        "yes", "if", "then", "than", "into", "about", "using", "use", "used", "via",
        "per", "more", "most", "less", "least", "very", "also", "just", "only",
        "all", "any", "some", "each", "every", "both", "other", "another", "such",
        "so", "up", "down", "out", "over", "under", "again", "once", "here",
        "there",
    }
)


def sync_draft_source_reads(
    sources: Sequence[Mapping[str, Any]],
    read_sources: Sequence[Mapping[str, Any]] | None,
) -> list[dict[str, Any]]:
    by_id, by_url = read_provenance_maps(read_sources)
    return [
        {**src, "read": read_record_for_source(src, by_id, by_url) is not None}
        for src in sources if isinstance(src, Mapping)
    ]


def merge_decision_reads(
    doc: Mapping[str, Any],
    research: Mapping[str, Any],
    read_result: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    inbound = relevant_read_sources(read_result.get("read_sources") or [], doc)
    merged = dedupe_read_sources([*(research.get("read_sources") or []), *inbound])
    new_doc = json.loads(json.dumps(doc))
    new_doc["sources"] = sync_draft_source_reads(new_doc.get("sources") or [], merged)
    new_research = {**research, "read_sources": merged, "grounding_ready": bool(merged)}
    if read_result.get("search_errors"):
        new_research["search_errors"] = [
            *(research.get("search_errors") or []),
            *read_result["search_errors"],
        ]
    return new_doc, new_research


def relevance_tokens(text: str) -> set[str]:
    """Return normalized meaningful tokens for relevance/support checks."""
    tokens: set[str] = set()
    for raw in _RELEVANCE_WORD_RE.findall(text.lower()):
        if raw in _RELEVANCE_STOPWORDS:
            continue
        if len(raw) > 3 and raw.endswith("s"):
            raw = raw[:-1]
        if len(raw) < 2 and not raw.isalpha():
            continue
        tokens.add(raw)
    return tokens


def tokens_overlap(left: set[str], right: set[str]) -> bool:
    if left & right:
        return True
    for item in left:
        if len(item) < 5:
            continue
        prefix = item[:5]
        if any(len(other) >= 5 and other[:5] == prefix for other in right):
            return True
    return False


def draft_scope_text(draft: Mapping[str, Any]) -> str:
    subject = draft.get("subject") or {}
    goal = subject.get("goal") or {}
    # Scope semantics intentionally stay on the legacy keyed-search inputs.
    # Mission why maps 1:1 into legacy purpose; success/constraints/out-of-scope
    # must not widen source relevance implicitly.
    purpose = goal.get("purpose") or goal.get("why")
    return " ".join(
        str(value or "")
        for value in (
            subject.get("title"),
            subject.get("description"),
            purpose,
        )
    )


def draft_scope_tokens(draft: Mapping[str, Any]) -> set[str]:
    return relevance_tokens(draft_scope_text(draft))


def _steps_text(source: Mapping[str, Any] | None) -> str:
    if not isinstance(source, Mapping):
        return ""
    # Local filesystem paths are user/environment placements, not source
    # content. Their directory names must not fabricate scope relevance or
    # citation support (e.g. a temp directory named after the subject scope).
    return " ".join(
        str(source.get(key) or "")
        for key in ("title", "excerpt", "snippet", "url")
    )


def material_is_relevant(
    source: Mapping[str, Any] | None,
    read_record: Mapping[str, Any] | None,
    draft: Mapping[str, Any],
) -> bool:
    """True when a source/read pair overlaps the current scope and is usable."""
    scope_text = draft_scope_text(draft).strip()
    if not scope_text:
        return True
    scope_tokens = draft_scope_tokens(draft)
    if not scope_tokens:
        return False
    text = " ".join(
        part for part in (_steps_text(source), _steps_text(read_record)) if part.strip()
    )
    return tokens_overlap(relevance_tokens(text), scope_tokens)


def read_source_is_relevant(read_record: Mapping[str, Any], draft: Mapping[str, Any]) -> bool:
    return material_is_relevant(read_record, read_record, draft)


def relevant_read_sources(
    read_sources: Sequence[Mapping[str, Any]] | None,
    draft: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """Filter read provenance to material that remains relevant to this scope."""
    if not draft_scope_text(draft).strip():
        return [dict(item) for item in read_sources or [] if isinstance(item, Mapping)]
    if not draft_scope_tokens(draft):
        return []
    kept: list[dict[str, Any]] = []
    for item in read_sources or []:
        if not isinstance(item, Mapping):
            continue
        if read_source_is_relevant(item, draft):
            kept.append(dict(item))
    return kept


def material_supports_text(
    source: Mapping[str, Any] | None,
    read_record: Mapping[str, Any] | None,
    content_text: str,
    *,
    scope_draft: Mapping[str, Any] | None = None,
) -> bool:
    """True when read material plausibly supports the cited content or scope."""
    content_tokens = relevance_tokens(content_text)
    read_text = " ".join(
        part for part in (_steps_text(source), _steps_text(read_record)) if part.strip()
    )
    read_tokens = relevance_tokens(read_text)
    if not read_tokens:
        return False
    if content_tokens and tokens_overlap(read_tokens, content_tokens):
        return True
    if scope_draft is not None:
        scope_tokens = draft_scope_tokens(scope_draft)
        if scope_tokens and tokens_overlap(read_tokens, scope_tokens):
            return True
    return False


def source_meta_match(
    source: Mapping[str, Any],
    candidates: Sequence[Mapping[str, Any]],
) -> Mapping[str, Any] | None:
    """Find prior source metadata for a normalized source without crossing locations.

    Later candidates in a combined previous+incoming list represent the latest
    submitted source metadata, so exact-id matches prefer the last compatible one.
    """
    sid = str(source.get("id") or "").strip()
    url = str(source.get("url") or "").strip()
    if sid:
        for candidate in reversed(candidates):
            if not isinstance(candidate, Mapping):
                continue
            cid = str(candidate.get("id") or "").strip()
            if cid == sid and locations_are_compatible(source, candidate):
                return candidate
    if url:
        for candidate in reversed(candidates):
            if not isinstance(candidate, Mapping):
                continue
            curl = str(candidate.get("url") or "").strip()
            cid = str(candidate.get("id") or "").strip()
            if curl == url and (not cid or not sid or cid == sid):
                if locations_are_compatible(source, candidate):
                    return candidate
    return None


def usable_read_for_source(
    source: Mapping[str, Any],
    read_sources: Sequence[Mapping[str, Any]] | None,
    draft: Mapping[str, Any],
) -> Mapping[str, Any] | None:
    """Return the matching read record only if it is relevant Read Source material."""
    by_id, by_url = read_provenance_maps(read_sources)
    record = read_record_for_source(source, by_id, by_url)
    if record is None:
        return None
    if not material_is_relevant(source, record, draft):
        return None
    return record
