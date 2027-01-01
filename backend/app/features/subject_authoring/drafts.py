"""Persisted, revisioned Subject Drafts, proposals, and atomic creation.

A Subject Draft is intentionally separate from Subjects and study sessions. The
conversational Builder (and later the AI-assisted edit Builder, #46) operates on
one shared draft document with explicitly approved section proposals. This
module owns the draft/proposal rules and exposes reusable functions for #46:
``create_draft``, ``load_draft_state``, ``apply_draft_patch``,
``resolve_proposal``, ``apply_research_result``, ``build_creation_handoff``,
and ``create_subject_from_draft``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
from typing import Any
import uuid

from app.db import connect_db, dump_json, load_json, utc_now_iso
from app.domain.resource_reads import persist_builder_read_provenance_tx
from app.errors import ApiProblem
from app.interactions import Interaction, InteractionResolution
from app.features.subject_authoring.builder_progress import builder_progress
from app.features.subject_authoring.subject_import import (
    SubjectImportError,
    _normalize_cadence,
    _normalize_goal,
    _normalize_milestones,
    _normalize_outcomes,
    _normalize_source_dict,
    import_subject_tx,
    normalize_onboarding_draft,
    parse_subject_import_request,
    validate_onboarding_draft,
)
from app.routers.subjects import (
    _build_subject_response,
    _compute_stats_map,
)
from app.schemas import StudyCadence, SubjectGoal
from app.runtime._llm_json import slugify
from app.runtime.acquisition import dedupe_read_sources
from app.features.subject_authoring.grounding import (
    locations_are_compatible,
    material_is_relevant,
    material_supports_text,
    read_provenance_maps,
    read_record_for_source,
    read_source_is_relevant,
    relevant_read_sources,
    source_meta_match,
    usable_read_for_source,
)
from app.features.subject_authoring.validation import (
    ValidationFailure,
    field_error,
    validate_proposal_against_draft,
    validate_proposal_shape,
)

_DEFAULT_MILESTONES: list[dict[str, Any]] = [
    {
        "id": "base",
        "label": "Base",
        "description": "Recall and recognise the core vocabulary and mechanics.",
        "default_level": 1.5,
    },
    {
        "id": "comfortable",
        "label": "Comfortable",
        "description": "Explain and apply the main ideas without prompts.",
        "default_level": 2.5,
    },
    {
        "id": "expert",
        "label": "Expert",
        "description": "Reason through edge cases and teach the material clearly.",
        "default_level": 3.5,
    },
]

_SOURCE_META_KEYS = ("read", "local_path", "snippet", "kind", "provenance")
_SCOPE_KEYS = frozenset({"subject.goal", "subject.title", "subject.description", "subject.id"})
_DEPENDENT_SECTIONS = frozenset({"milestones", "cadence", "topic", "subtopic", "sources"})


def scope_signature(draft: Mapping[str, Any]) -> str:
    """Canonical material-scope signature used to validate research freshness.

    The JSON key stays ``purpose`` (mapped from Mission ``why``) so stored
    keyed-search proofs retain the exact PR #61 scope semantics.
    """
    subject = draft.get("subject") or {}
    goal = subject.get("goal") or {}
    scope = {
        "title": subject.get("title") or "",
        "description": subject.get("description") or "",
        "purpose": goal.get("purpose") or goal.get("why") or "",
        "target_depth": goal.get("target_depth") or "",
    }
    return _canonical_json(scope)


def _research_after_draft_change(
    research: Mapping[str, Any],
    old_doc: Mapping[str, Any],
    new_doc: Mapping[str, Any],
) -> dict[str, Any]:
    updated = dict(research)
    if scope_signature(old_doc) != scope_signature(new_doc):
        updated["grounding_ready"] = False
        updated["search_primary_ok"] = False
        updated["read_sources"] = relevant_read_sources(
            research.get("read_sources") or [], new_doc
        )
    return updated


_MATERIAL_SCOPE_KEYS = frozenset({"subject.goal", "subject.title", "subject.description"})


def _is_material_draft_change(changed_keys: set[str]) -> bool:
    return any(
        key in _MATERIAL_SCOPE_KEYS or key == "sources" or key.startswith("sources.")
        for key in changed_keys
    )


def _legacy_research_after_draft_change(
    research: Mapping[str, Any],
    changed_keys: set[str],
    *,
    old_doc: Mapping[str, Any] | None = None,
    new_doc: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Baseline edit-draft research reset retained for existing Subject edits.

    Goal changes only invalidate keyed-search evidence when the keyed-search
    scope inputs actually change; Mission-only fields and scheduling metadata
    stay compatible with the create-draft scope proof.
    """
    updated = dict(research)
    material_keys = set(changed_keys)
    if (
        old_doc is not None
        and new_doc is not None
        and "subject.goal" in material_keys
        and scope_signature(old_doc) == scope_signature(new_doc)
    ):
        material_keys.discard("subject.goal")
    if _is_material_draft_change(material_keys):
        updated["grounding_ready"] = False
        updated["search_primary_ok"] = False
    return updated


def _value_cited_source_ids(value: Any) -> list[str]:
    ids: list[str] = []
    seen: set[str] = set()

    def add(raw: Any) -> None:
        if not isinstance(raw, list):
            return
        for item in raw:
            if isinstance(item, str) and item.strip():
                sid = item.strip()
                if sid not in seen:
                    seen.add(sid)
                    ids.append(sid)

    items = value if isinstance(value, list) else [value]
    for item in items:
        if not isinstance(item, Mapping):
            continue
        add(item.get("source_ids"))
        for sub in item.get("subtopics") or []:
            if isinstance(sub, Mapping):
                add(sub.get("source_ids"))
    return ids


def _clean_source_ids(values: Any) -> list[str]:
    if not isinstance(values, (list, tuple)):
        return []
    cleaned: list[str] = []
    for raw in values:
        if isinstance(raw, str) and raw.strip():
            sid = raw.strip()
            if sid not in cleaned:
                cleaned.append(sid)
    return cleaned


def _root_mapping_source_ids(value: Any) -> list[str] | None:
    if not isinstance(value, Mapping) or "source_ids" not in value:
        return None
    return _clean_source_ids(value.get("source_ids"))


def proposal_effective_citation_ids(proposal: Mapping[str, Any]) -> list[str]:
    """Return citations that actively support a pending or accepted proposal."""
    original_value = proposal.get("value")
    if proposal.get("accepted_value") is not None:
        effective_value = proposal.get("accepted_value")
    elif proposal.get("user_value") is not None:
        effective_value = proposal.get("user_value")
    else:
        effective_value = original_value
    nested_original = _value_cited_source_ids(original_value)
    nested_effective = _value_cited_source_ids(effective_value)
    reviewed_raw = proposal.get("reviewed_source_ids")
    reviewed = _clean_source_ids(reviewed_raw) if isinstance(reviewed_raw, list) else None
    top = list(reviewed) if reviewed is not None else _clean_source_ids(
        proposal.get("source_ids") or []
    )

    original_root = _root_mapping_source_ids(original_value)
    effective_root = _root_mapping_source_ids(effective_value)
    root_changed = (
        effective_root is not None
        and (
            original_root is None
            or set(effective_root) != set(original_root)
        )
    )
    nested_changed = set(nested_effective) != set(nested_original)
    if root_changed and reviewed is None:
        top = list(effective_root or [])
    elif nested_changed:
        removed_nested = set(nested_original) - set(nested_effective)
        top = [sid for sid in top if sid not in removed_nested]

    ordered: list[str] = []
    seen: set[str] = set()
    for sid in [*top, *nested_effective]:
        if sid not in seen:
            seen.add(sid)
            ordered.append(sid)
    return ordered


def active_citation_origins(
    draft: Mapping[str, Any],
    proposals: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, list[str]]:
    """Map active citation source ids to the draft/current recommendations they support.

    Archived subtopics and historical (superseded/stale/declined/pending)
    proposals are audit history and are intentionally excluded.
    """
    origins: dict[str, list[str]] = {}

    def add(sid: str, origin: str) -> None:
        if sid not in origins:
            origins[sid] = []
        if origin not in origins[sid]:
            origins[sid].append(origin)

    for topic in draft.get("topics") or []:
        if not isinstance(topic, Mapping):
            continue
        for sub in topic.get("subtopics") or []:
            if not isinstance(sub, Mapping) or sub.get("archived"):
                continue
            sub_id = str(sub.get("id") or "").strip()
            for raw in sub.get("source_ids") or []:
                if isinstance(raw, str) and raw.strip():
                    add(raw.strip(), f"subtopic:{sub_id or '?'}")
    for proposal in proposals or []:
        if not isinstance(proposal, Mapping):
            continue
        if str(proposal.get("status") or "") != "accepted":
            continue
        pid = str(proposal.get("id") or "").strip() or "?"
        for sid in proposal_effective_citation_ids(proposal):
            add(sid, f"proposal:{pid}")
    return origins


def active_citation_source_ids(
    draft: Mapping[str, Any],
    proposals: Sequence[Mapping[str, Any]] | None = None,
) -> list[str]:
    return list(active_citation_origins(draft, proposals).keys())


def _content_text(value: Any) -> str:
    parts: list[str] = []

    def collect(item: Any) -> None:
        if isinstance(item, str):
            parts.append(item)
        elif isinstance(item, Mapping):
            for key, child in item.items():
                if key in {"source_ids", "id", "topic_id", "target_id"}:
                    continue
                if key == "outcomes" and isinstance(child, Mapping):
                    parts.extend(str(v) for v in child.values() if isinstance(v, str))
                else:
                    collect(child)
        elif isinstance(item, list):
            for child in item:
                collect(child)

    collect(value)
    return " ".join(part for part in parts if part.strip())


def recommendation_evidence_errors(
    proposal: Mapping[str, Any],
    doc: Mapping[str, Any],
    research: Mapping[str, Any],
    *,
    require_reads: bool,
    require_citations: bool = False,
) -> list[dict[str, str]]:
    """Check the recommendation's actual content against current Read Sources."""
    section = proposal.get("section")
    value = proposal.get("accepted_value")
    if value is None:
        value = proposal.get("value")
    cited = proposal_effective_citation_ids(proposal)
    if section == "sources":
        doc, _ = apply_section_value(dict(doc), "sources", value)
    reads = research.get("read_sources") or []
    sources = {src["id"]: src for src in doc.get("sources") or [] if src.get("id")}
    usable = {
        sid: record for sid in cited
        if sid in sources and (record := usable_read_for_source(sources[sid], reads, doc)) is not None
    }
    if require_reads and cited:
        if not research.get("grounding_ready") or research.get("scope_signature") != scope_signature(doc):
            return [field_error(
                "STALE_BUILDER_RESEARCH", "proposal.source_ids",
                f"Refresh research for the current draft before using {', '.join(cited)}.",
            )]
        missing = [sid for sid in cited if sid not in usable]
        if missing:
            return [field_error(
                "UNREAD_CITATION", "proposal.source_ids",
                f"Use current Read Sources; no matching read for {', '.join(missing)}.",
            )]
    if section not in {"topic", "subtopic"}:
        return []

    items = value if isinstance(value, list) else [value]
    if section == "topic":
        items = [sub for topic in items if isinstance(topic, Mapping)
                 for sub in (topic.get("subtopics") or [topic])]
    existing = {topic["id"]: topic for topic in doc.get("topics") or []}
    existing.update(_active_subtopic_map(doc))
    reviewed = proposal.get("reviewed_source_ids")
    proposal_citations = _clean_source_ids(reviewed if isinstance(reviewed, list) else proposal.get("source_ids"))
    errors = []
    for item in items:
        if not isinstance(item, Mapping):
            continue
        prior = existing.get(item.get("id"), {})
        fields = ("description", "outcomes") if prior else ("title", "description", "outcomes")
        content = _content_text({
            key: item[key] for key in fields
            if key in item and item[key] != prior.get(key)
        })
        if not content:
            continue
        item_cited = item.get("source_ids") or [sid for sid in proposal_citations if sid in cited]
        if require_citations and not prior and not item_cited:
            errors.append(field_error(
                "BUILDER_EVIDENCE_REQUIRED", "proposal.source_ids",
                f"'{item.get('title') or item.get('id')}' needs a citation to a supporting Read Source.",
            ))
            continue
        checked = [sid for sid in item_cited if sid in usable]
        if not checked:
            continue
        unsupported = [sid for sid in checked
                       if not material_supports_text(None, {"excerpt": usable[sid].get("excerpt")}, content)]
        if unsupported:
            errors.append(field_error(
                "UNSUPPORTED_BUILDER_CONTENT", "proposal.value",
                f"Read Sources {', '.join(unsupported)} do not support '{item.get('title') or item.get('id')}'. "
                "Revise the content or cite a Read Source that supports it.",
            ))
    return errors


def _find_subtopic(draft: Mapping[str, Any], subtopic_id: str) -> Mapping[str, Any] | None:
    for topic in draft.get("topics") or []:
        if not isinstance(topic, Mapping):
            continue
        for sub in topic.get("subtopics") or []:
            if not isinstance(sub, Mapping) or sub.get("archived"):
                continue
            if str(sub.get("id") or "").strip() == subtopic_id:
                return sub
    return None


def _proposal_by_id(
    proposals: Sequence[Mapping[str, Any]] | None,
    proposal_id: str,
) -> Mapping[str, Any] | None:
    for proposal in proposals or []:
        if isinstance(proposal, Mapping) and str(proposal.get("id") or "").strip() == proposal_id:
            return proposal
    return None


def _origin_supports_read(
    draft: Mapping[str, Any],
    proposals: Sequence[Mapping[str, Any]] | None,
    origin: str,
    source: Mapping[str, Any],
    record: Mapping[str, Any],
) -> bool:
    if origin.startswith("subtopic:"):
        sid = origin.split(":", 1)[1]
        sub = _find_subtopic(draft, sid)
        if sub is None:
            return False
        content = _content_text(
            {
                "title": sub.get("title"),
                "description": sub.get("description"),
                "outcomes": sub.get("outcomes"),
            }
        )
        return material_supports_text(source, record, content)
    if origin.startswith("proposal:"):
        pid = origin.split(":", 1)[1]
        proposal = _proposal_by_id(proposals, pid)
        content = ""
        if proposal is not None:
            value = proposal.get("accepted_value")
            if value is None:
                value = proposal.get("user_value")
            if value is None:
                value = proposal.get("value")
            content = _content_text(value)
        return material_supports_text(
            source,
            record,
            content,
            scope_draft=draft,
        )
    return True


def _replacement_supports_origins(
    draft: Mapping[str, Any],
    proposals: Sequence[Mapping[str, Any]] | None,
    origin_list: Sequence[str],
    source: Mapping[str, Any],
    record: Mapping[str, Any],
) -> bool:
    origins = [origin for origin in origin_list if origin]
    if not origins:
        return True
    return all(
        _origin_supports_read(draft, proposals, origin, source, record)
        for origin in origins
    )


def read_replacement_candidates(
    draft: Mapping[str, Any],
    read_sources: Sequence[Mapping[str, Any]] | None,
    *,
    exclude_source_id: str | None = None,
    origins: Sequence[str] | None = None,
    proposals: Sequence[Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    by_id, by_url = read_provenance_maps(read_sources)
    candidates: list[dict[str, Any]] = []
    for src in draft.get("sources") or []:
        if not isinstance(src, Mapping):
            continue
        sid = str(src.get("id") or "").strip()
        if not sid or sid == exclude_source_id:
            continue
        record = read_record_for_source(src, by_id, by_url)
        if record is None or not material_is_relevant(src, record, draft):
            continue
        if origins is not None and not _replacement_supports_origins(
            draft, proposals, origins, src, record
        ):
            continue
        candidate: dict[str, Any] = {
            "source_id": sid,
            "title": str(src.get("title") or record.get("title") or sid),
            "url": src.get("url") or record.get("url"),
        }
        excerpt = record.get("excerpt")
        if isinstance(excerpt, str) and excerpt.strip():
            candidate["excerpt"] = excerpt.strip()[:300]
        candidates.append(candidate)
    return candidates


def empty_draft_document() -> dict[str, Any]:
    """Return the initial canonical Subject Draft document."""
    subject, topics, sources = normalize_onboarding_draft(
        {
            "id": "",
            "title": "",
            "description": "",
            "goal": SubjectGoal().model_dump(),
            "cadence": StudyCadence().model_dump(),
            "milestones": _DEFAULT_MILESTONES,
        },
        [],
        [],
    )
    subject["id"] = ""
    return {"subject": subject, "topics": topics, "sources": sources}


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _copy_meta(raw_sources: list[Mapping[str, Any]] | None, normalized: list[dict[str, Any]]) -> list[dict[str, Any]]:
    candidates = [src for src in (raw_sources or []) if isinstance(src, Mapping)]
    result: list[dict[str, Any]] = []
    for src in normalized:
        entry = dict(src)
        match = source_meta_match(entry, candidates)
        if match:
            for key in _SOURCE_META_KEYS:
                if key in match:
                    entry[key] = match[key]
        result.append(entry)
    return result


def normalize_draft_document(
    subject_raw: Mapping[str, Any] | None,
    topics_raw: list[Mapping[str, Any]] | None,
    sources_raw: list[Mapping[str, Any]] | None,
    *,
    previous_sources: list[Mapping[str, Any]] | None = None,
    previous_subject: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Normalize a full draft while retaining source read/provenance metadata."""
    subject, topics, sources = normalize_onboarding_draft(
        subject_raw,
        topics_raw,
        sources_raw,
        previous_subject=previous_subject,
    )
    combined_raw = list(previous_sources or []) + list(sources_raw or [])
    sources = _copy_meta(combined_raw, sources)
    return {"subject": subject, "topics": topics, "sources": sources}


def _normalize_topic(raw: Mapping[str, Any], idx: int, subject_id: str) -> dict[str, Any]:
    t_pos = raw.get("order_index")
    if t_pos is None:
        t_pos = raw.get("position")
    title = str(raw.get("title") or "").strip()
    topic_id = str(raw.get("id") or "").strip()
    if not topic_id and title:
        prefix = f"{subject_id}." if subject_id else ""
        topic_id = f"{prefix}{slugify(title, f'topic-{idx + 1}')}"
    subtopics: list[dict[str, Any]] = []
    for s_idx, sub in enumerate(raw.get("subtopics") or []):
        if not isinstance(sub, Mapping):
            continue
        s_pos = sub.get("order_index")
        if s_pos is None:
            s_pos = sub.get("position")
        sub_title = str(sub.get("title") or "").strip()
        sub_id = str(sub.get("id") or "").strip()
        if not sub_id and sub_title:
            sub_id = f"{topic_id or 'topic'}.{slugify(sub_title, f'sub-{s_idx + 1}')}"
        subtopics.append(
            {
                "id": sub_id,
                "title": sub_title,
                "description": str(sub.get("description") or "").strip(),
                "order_index": int(s_pos) if isinstance(s_pos, int) else s_idx,
                "tier": str(sub.get("tier") or "core").strip() or "core",
                "outcomes": _normalize_outcomes(sub.get("outcomes")),
                "source_ids": [
                    str(x).strip() for x in (sub.get("source_ids") or []) if str(x).strip()
                ],
                "prerequisites": [
                    str(x).strip() for x in (sub.get("prerequisites") or []) if str(x).strip()
                ],
                **({"archived": bool(sub.get("archived"))} if "archived" in sub else {}),
            }
        )
    return {
        "id": topic_id,
        "title": title,
        "description": str(raw.get("description") or "").strip(),
        "order_index": int(t_pos) if isinstance(t_pos, int) else idx,
        "subtopics": subtopics,
    }


def _canonicalize_doc(
    doc: dict[str, Any],
    *,
    previous_sources: list[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    subject_raw = dict(doc.get("subject") or {})
    subject, _, _ = normalize_onboarding_draft(subject_raw, [], [])
    # Preserve an intentionally blank id while drafting; title-derived ids are generated at submit.
    subject["id"] = str(subject_raw.get("id") or "").strip()
    if not subject["id"]:
        # Normalize kept title-derived fallback only if the caller supplied an id/title pair.
        pass
    topics = [
        _normalize_topic(topic, idx, subject["id"])
        for idx, topic in enumerate(doc.get("topics") or [])
        if isinstance(topic, Mapping)
    ]
    sources_raw = [src for src in (doc.get("sources") or []) if isinstance(src, Mapping)]
    normalized_sources = [
        _normalize_source_dict(src, idx) for idx, src in enumerate(sources_raw)
    ]
    sources = _copy_meta(list(previous_sources or []) + sources_raw, normalized_sources)
    return {"subject": subject, "topics": topics, "sources": sources}


def _merge_draft_sources(
    existing: list[dict[str, Any]],
    incoming: list[Mapping[str, Any]],
    *,
    read_sources: list[Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    result = [dict(src) for src in existing]
    by_id = {str(src.get("id") or ""): idx for idx, src in enumerate(result) if src.get("id")}
    by_url = {str(src.get("url") or ""): idx for idx, src in enumerate(result) if src.get("url")}
    for idx, raw in enumerate(incoming):
        if not isinstance(raw, Mapping):
            continue
        norm = _normalize_source_dict(dict(raw), len(result) + idx)
        sid = str(norm.get("id") or "").strip()
        url = str(norm.get("url") or "").strip()
        existing_idx = by_id.get(sid) if sid else None
        if existing_idx is not None and not locations_are_compatible(
            result[existing_idx], norm
        ):
            existing_idx = None
        if existing_idx is None and url:
            existing_idx = by_url.get(url)
            if existing_idx is not None and not locations_are_compatible(
                result[existing_idx], norm
            ):
                existing_idx = None
        meta = {key: raw[key] for key in _SOURCE_META_KEYS if key in raw}
        if existing_idx is not None:
            merged = {**result[existing_idx], **norm, **meta}
            if "read" not in meta:
                merged["read"] = bool(result[existing_idx].get("read")) or bool(norm.get("read"))
            merged["id"] = result[existing_idx].get("id") or sid
            result[existing_idx] = merged
        else:
            entry = {**norm, **meta}
            result.append(entry)
            if entry.get("id"):
                by_id[str(entry["id"])] = len(result) - 1
            if entry.get("url"):
                by_url[str(entry["url"])] = len(result) - 1
    return _sync_draft_source_reads(result, read_sources)


def _sync_draft_source_reads(
    sources: Sequence[Mapping[str, Any]],
    read_sources: Sequence[Mapping[str, Any]] | None,
) -> list[dict[str, Any]]:
    by_id, by_url = read_provenance_maps(read_sources)
    result: list[dict[str, Any]] = []
    for src in sources:
        if not isinstance(src, Mapping):
            continue
        entry = dict(src)
        entry["read"] = read_record_for_source(src, by_id, by_url) is not None
        result.append(entry)
    return result


def _proposal_keys(
    section: str,
    value: Any,
    *,
    field_key: str = "",
    topic_id: str | None = None,
    target_id: str | None = None,
) -> set[str]:
    section = section.lower()
    if section == "goal":
        return {"subject.goal"}
    if section == "milestones":
        return {"subject.milestones"}
    if section == "cadence":
        return {"subject.cadence"}
    if section == "subject":
        if isinstance(value, Mapping):
            keys = {
                f"subject.{field}"
                for field in ("id", "title", "description", "order_index")
                if field in value
            }
            return keys or {"subject"}
        return {"subject"}
    if section == "sources":
        ids: set[str] = set()
        if isinstance(value, Mapping):
            if value.get("id"):
                ids.add(str(value["id"]))
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, Mapping) and item.get("id"):
                    ids.add(str(item["id"]))
        keys = {f"sources.{sid}" for sid in ids}
        return keys or {"sources"}
    if section == "topic":
        topic_ids = set()
        subtopic_ids: set[str] = set()
        items: list[Any] = []
        if isinstance(value, Mapping):
            items = value.get("topics") if isinstance(value.get("topics"), list) else [value]
        elif isinstance(value, list):
            items = value
        for item in items:
            if isinstance(item, Mapping):
                if item.get("id"):
                    topic_ids.add(str(item["id"]))
                for sub in item.get("subtopics") or []:
                    if isinstance(sub, Mapping) and sub.get("id"):
                        subtopic_ids.add(str(sub["id"]))
        if target_id:
            topic_ids.add(str(target_id))
        keys = {f"topics.{tid}" for tid in topic_ids}
        keys.update(f"subtopics.{sid}" for sid in subtopic_ids)
        return keys or {"topics"}
    if section == "subtopic":
        ids = set()
        if target_id:
            ids.add(str(target_id))
        if isinstance(value, Mapping) and value.get("id"):
            ids.add(str(value["id"]))
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, Mapping) and item.get("id"):
                    ids.add(str(item["id"]))
        keys = {f"subtopics.{tid}" for tid in ids}
        if topic_id:
            keys.add(f"topics.{topic_id}")
        return keys or {"subtopics"}
    if field_key:
        return {field_key}
    return {section}


def _keys_overlap(a: set[str], b: set[str]) -> bool:
    for left in a:
        for right in b:
            if left == right:
                return True
            if left.startswith(f"{right}.") or right.startswith(f"{left}."):
                return True
    return False


def _source_entries(doc: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [
        dict(src)
        for src in doc.get("sources") or []
        if isinstance(src, Mapping)
    ]


def _source_patch_validation_errors(
    con: sqlite3.Connection,
    old_doc: Mapping[str, Any],
    new_doc: Mapping[str, Any],
    *,
    raw_sources: Any,
    subject_id: str | None,
) -> list[dict[str, str]]:
    """Validate explicit source IDs and source-ID ownership before mutation."""
    errors: list[dict[str, str]] = []
    old_sources = _source_entries(old_doc)
    if isinstance(raw_sources, list):
        for index, raw in enumerate(raw_sources):
            if not isinstance(raw, Mapping):
                continue
            old_id = ""
            if index < len(old_sources):
                old_id = str(old_sources[index].get("id") or "").strip()
            has_id = "id" in raw and raw.get("id") is not None
            raw_id = raw.get("id") if has_id else None
            invalid = (
                not isinstance(raw_id, str) or not raw_id.strip()
                if has_id
                else True
            )
            if not invalid:
                continue
            # Preserve older title-derived fallback documents where the stored
            # source itself also lacked an explicit ID at this slot. Explicitly
            # blanking or omitting an existing/new source ID is rejected.
            if old_id or index >= len(old_sources):
                code = "SOURCE_ID_REQUIRED"
                errors.append(
                    field_error(
                        code,
                        f"draft.sources[{index}].id"
                        if has_id
                        else f"draft.sources[{index}]",
                        "Every source needs a nonempty string id.",
                    )
                )

    new_sources = _source_entries(new_doc)
    counts: dict[str, int] = {}
    for index, src in enumerate(new_sources):
        sid = str(src.get("id") or "").strip()
        counts[sid] = counts.get(sid, 0) + 1
        if not sid:
            errors.append(
                field_error(
                    "SOURCE_ID_REQUIRED",
                    "draft.sources",
                    "Every source needs a nonempty id.",
                )
            )
        elif len(sid) > 120:
            errors.append(
                field_error(
                    "INVALID_SOURCE_ID",
                    f"draft.sources[{index}].id",
                    "Source IDs must be at most 120 characters.",
                )
            )
    for sid, count in counts.items():
        if sid and count > 1:
            errors.append(
                field_error(
                    "DUPLICATE_SOURCE_ID",
                    "draft.sources",
                    f"Duplicate source ID '{sid}'.",
                )
            )
    if con is not None:
        for index, src in enumerate(new_sources):
            sid = str(src.get("id") or "").strip()
            if not sid:
                continue
            rows = con.execute(
                """
                SELECT ss.subject_id
                FROM sources s
                LEFT JOIN source_subjects ss ON ss.source_id = s.id
                WHERE s.id = ?
                """,
                (sid,),
            ).fetchall()
            links = {
                str(row["subject_id"])
                for row in rows
                if row["subject_id"] is not None
            }
            if subject_id is None:
                if links:
                    owner = sorted(links)[0]
                    errors.append(
                        field_error(
                            "SOURCE_ID_CONFLICT",
                            f"draft.sources[{index}].id",
                            f"Source ID '{sid}' already belongs to subject '{owner}'.",
                        )
                    )
            elif any(link != subject_id for link in links):
                errors.append(
                    field_error(
                        "SOURCE_ID_CONFLICT",
                        f"draft.sources[{index}].id",
                        f"Source ID '{sid}' already belongs to another subject.",
                    )
                )
    return errors


def _source_patch_rename_map(
    old_doc: Mapping[str, Any],
    new_doc: Mapping[str, Any],
) -> tuple[dict[str, str], list[dict[str, str]]]:
    """Build an explicit, positional old->new source-ID rename map.

    Only an ID that disappeared from its old source slot and a new ID that did
    not exist anywhere in the previous source list are paired. Reorders, swaps,
    removals, and additions are never guessed from title or URL, and ambiguous
    duplicate legacy IDs are rejected instead of remapped.
    """
    old_ids = [
        str(src.get("id") or "").strip() for src in _source_entries(old_doc)
    ]
    new_ids = [
        str(src.get("id") or "").strip() for src in _source_entries(new_doc)
    ]
    old_set = {sid for sid in old_ids if sid}
    new_set = {sid for sid in new_ids if sid}
    mapping: dict[str, str] = {}
    errors: list[dict[str, str]] = []
    for index in range(min(len(old_ids), len(new_ids))):
        old_id = old_ids[index]
        new_id = new_ids[index]
        if not old_id or not new_id or old_id == new_id:
            continue
        if old_id in new_set or new_id in old_set:
            continue
        if old_ids.count(old_id) > 1 or new_ids.count(new_id) > 1:
            if old_ids.count(old_id) > 1:
                errors.append(
                    field_error(
                        "INVALID_SOURCE_ID_MAPPING",
                        f"draft.sources[{index}].id",
                        f"Cannot safely rename ambiguous duplicate source ID '{old_id}'.",
                    )
                )
            continue
        mapping[old_id] = new_id
    if len(set(mapping.values())) != len(mapping):
        errors.append(
            field_error(
                "INVALID_SOURCE_ID_MAPPING",
                "draft.sources",
                "Source ID renames must map each old ID to a unique new ID.",
            )
        )
        mapping = {}
    return mapping, errors


def _remap_source_ids_list(values: Any, mapping: Mapping[str, str]) -> Any:
    if not isinstance(values, list) or not mapping:
        return values
    result: list[Any] = []
    for item in values:
        if isinstance(item, str) and item.strip() in mapping:
            result.append(mapping[item.strip()])
        else:
            result.append(item)
    return result


def _remap_source_ids_value(value: Any, mapping: Mapping[str, str]) -> Any:
    if not mapping:
        return value
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for key, item in value.items():
            if key == "source_ids":
                result[key] = _remap_source_ids_list(item, mapping)
            elif key == "source_id" and isinstance(item, str):
                result[key] = mapping.get(item.strip(), item)
            else:
                result[key] = _remap_source_ids_value(item, mapping)
        return result
    if isinstance(value, list):
        return [_remap_source_ids_value(item, mapping) for item in value]
    return value


def _remap_snapshot_value(value: Any, mapping: Mapping[str, str]) -> Any:
    if not mapping:
        return value
    if isinstance(value, Mapping):
        result: dict[Any, Any] = {}
        for key, item in value.items():
            new_key = key
            remapped_item = item
            if isinstance(key, str) and key.startswith("sources."):
                old_id = key.split(".", 1)[1].strip()
                if old_id in mapping:
                    new_key = f"sources.{mapping[old_id]}"
                    if isinstance(item, Mapping) and item.get("id") == old_id:
                        remapped_item = {**item, "id": mapping[old_id]}
            if key == "sources":
                remapped_item = _remap_source_object_refs(item, mapping)
            elif key == "source_ids":
                remapped_item = _remap_source_ids_list(item, mapping)
            elif key == "source_id" and isinstance(item, str):
                remapped_item = mapping.get(item.strip(), item)
            result[new_key] = _remap_snapshot_value(remapped_item, mapping)
        return result
    if isinstance(value, list):
        return [_remap_snapshot_value(item, mapping) for item in value]
    return value


def _remap_proposal_value(
    value: Any,
    mapping: Mapping[str, str],
    *,
    section: str,
) -> Any:
    remapped = json.loads(json.dumps(value))
    if section == "sources":
        items = remapped if isinstance(remapped, list) else [remapped]
        for item in items:
            if (
                isinstance(item, dict)
                and isinstance(item.get("id"), str)
                and item["id"].strip() in mapping
            ):
                item["id"] = mapping[item["id"].strip()]
    return _remap_source_ids_value(remapped, mapping)


def _remap_source_object_refs(
    items: Any,
    mapping: Mapping[str, str],
) -> Any:
    if not isinstance(items, list) or not mapping:
        return items
    result: list[Any] = []
    for raw in items:
        if not isinstance(raw, Mapping):
            result.append(raw)
            continue
        entry = dict(raw)
        for key in ("source_id", "id"):
            if isinstance(entry.get(key), str) and entry[key].strip() in mapping:
                entry[key] = mapping[entry[key].strip()]
        result.append(entry)
    return result


def _remap_research_source_refs(
    research: Mapping[str, Any],
    mapping: Mapping[str, str],
) -> dict[str, Any]:
    updated = json.loads(json.dumps(dict(research)))
    if not mapping:
        return updated
    for key in ("read_sources", "search_sources"):
        if isinstance(updated.get(key), list):
            updated[key] = _remap_source_object_refs(updated[key], mapping)
    return updated


def _remap_doc_source_references(
    doc: dict[str, Any],
    mapping: Mapping[str, str],
) -> None:
    if not mapping:
        return
    for topic in doc.get("topics") or []:
        if not isinstance(topic, Mapping):
            continue
        for sub in topic.get("subtopics") or []:
            if isinstance(sub, Mapping) and isinstance(sub.get("source_ids"), list):
                sub["source_ids"] = _remap_source_ids_list(
                    sub.get("source_ids"), mapping
                )


def _remap_old_doc_for_semantic_diff(
    old_doc: Mapping[str, Any],
    mapping: Mapping[str, str],
) -> dict[str, Any]:
    if not mapping:
        return json.loads(json.dumps(dict(old_doc)))
    remapped = json.loads(json.dumps(dict(old_doc)))
    for src in remapped.get("sources") or []:
        if not isinstance(src, Mapping):
            continue
        sid = str(src.get("id") or "").strip()
        if sid in mapping:
            src["id"] = mapping[sid]
    _remap_doc_source_references(remapped, mapping)
    return remapped


def _copy_renamed_source_meta(
    old_doc: Mapping[str, Any],
    new_doc: dict[str, Any],
    mapping: Mapping[str, str],
) -> None:
    if not mapping:
        return
    old_by_id = {
        str(src.get("id") or "").strip(): src
        for src in old_doc.get("sources") or []
        if isinstance(src, Mapping) and str(src.get("id") or "").strip()
    }
    for src in new_doc.get("sources") or []:
        if not isinstance(src, dict):
            continue
        new_id = str(src.get("id") or "").strip()
        old_id = next((old for old, new in mapping.items() if new == new_id), None)
        old_src = old_by_id.get(old_id or "")
        if old_src is None or not locations_are_compatible(old_src, src):
            continue
        for key in _SOURCE_META_KEYS:
            if key in old_src and key not in src:
                src[key] = old_src[key]


def _remap_active_proposal_source_refs(
    con: sqlite3.Connection,
    draft_id: str,
    mapping: Mapping[str, str],
) -> None:
    """Keep active pending/accepted suggestions pointing at renamed sources."""
    if not mapping:
        return
    rows = con.execute(
        """
        SELECT * FROM subject_draft_proposals
        WHERE draft_id = ? AND status IN ('pending', 'accepted')
        """,
        (draft_id,),
    ).fetchall()
    for row in rows:
        keys = set(row.keys())
        section = str(row["section"] or "").strip().lower()
        updates: dict[str, Any] = {}
        for column in ("value_json", "user_value_json", "accepted_value_json"):
            if column not in keys or not row[column]:
                continue
            raw_value = load_json(row[column], None)
            if raw_value is None:
                continue
            remapped_value = _remap_proposal_value(
                raw_value, mapping, section=section
            )
            if _canonical_json(remapped_value) != _canonical_json(raw_value):
                updates[column] = dump_json(remapped_value)
        if "base_value_json" in keys and row["base_value_json"]:
            raw_base = load_json(row["base_value_json"], None)
            if isinstance(raw_base, Mapping):
                remapped_base = _remap_snapshot_value(raw_base, mapping)
                if _canonical_json(remapped_base) != _canonical_json(raw_base):
                    updates["base_value_json"] = dump_json(remapped_base)
        for column in ("source_ids_json", "reviewed_source_ids_json"):
            if column not in keys or not row[column]:
                continue
            raw_ids = load_json(row[column], None)
            if not isinstance(raw_ids, list):
                continue
            remapped_ids = _remap_source_ids_list(raw_ids, mapping)
            if remapped_ids != raw_ids:
                updates[column] = dump_json(remapped_ids)
        field_key = str(row["field_key"] or "")
        if section == "sources" and field_key.startswith("sources."):
            old_id = field_key.split(".", 1)[1].strip()
            if old_id in mapping:
                updates["field_key"] = f"sources.{mapping[old_id]}"
        if updates:
            assignments = ", ".join(f"{column} = ?" for column in updates)
            values = [updates[column] for column in updates]
            con.execute(
                f"UPDATE subject_draft_proposals SET {assignments} WHERE id = ?",
                (*values, row["id"]),
            )


def _sync_edit_source_reads(
    sources: Sequence[Mapping[str, Any]],
    read_sources: Sequence[Mapping[str, Any]] | None,
    *,
    previous_sources: Sequence[Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    if read_sources:
        return _sync_draft_source_reads(sources, read_sources)
    previous_by_id = {
        str(src.get("id") or "").strip(): src
        for src in previous_sources or []
        if isinstance(src, Mapping) and str(src.get("id") or "").strip()
    }
    result: list[dict[str, Any]] = []
    for src in sources:
        if not isinstance(src, Mapping):
            continue
        entry = dict(src)
        sid = str(src.get("id") or "").strip()
        previous = previous_by_id.get(sid)
        entry["read"] = bool(
            previous is not None
            and locations_are_compatible(previous, src)
            and previous.get("read")
        )
        result.append(entry)
    return result


def _snapshot_for_keys(doc: dict[str, Any], keys: set[str]) -> dict[str, Any]:
    subject = doc.get("subject") or {}
    snapshot: dict[str, Any] = {}
    for key in sorted(keys):
        if key == "subject.goal":
            snapshot[key] = subject.get("goal")
        elif key == "subject.milestones":
            snapshot[key] = subject.get("milestones")
        elif key == "subject.cadence":
            snapshot[key] = subject.get("cadence")
        elif key.startswith("subject."):
            field = key.split(".", 1)[1]
            snapshot[key] = subject.get(field)
        elif key == "subject":
            snapshot[key] = subject
        elif key == "sources":
            snapshot[key] = doc.get("sources")
        elif key.startswith("sources."):
            sid = key.split(".", 1)[1]
            snapshot[key] = next(
                (src for src in doc.get("sources") or [] if str(src.get("id")) == sid),
                None,
            )
        elif key == "topics":
            snapshot[key] = doc.get("topics")
        elif key.startswith("topics."):
            tid = key.split(".", 1)[1]
            topic = next(
                (t for t in doc.get("topics") or [] if str(t.get("id")) == tid),
                None,
            )
            snapshot[key] = topic if isinstance(topic, dict) else None
        elif key == "subtopics":
            snapshot[key] = [
                sub
                for topic in doc.get("topics") or []
                for sub in topic.get("subtopics") or []
            ]
        elif key.startswith("subtopics."):
            sid = key.split(".", 1)[1]
            found = None
            for topic in doc.get("topics") or []:
                for sub in topic.get("subtopics") or []:
                    if str(sub.get("id")) == sid:
                        found = sub
                        break
                if found is not None:
                    break
            snapshot[key] = found
        else:
            snapshot[key] = None
    return snapshot


def _diff_draft_keys(old: dict[str, Any], new: dict[str, Any]) -> set[str]:
    keys: set[str] = set()
    old_subject = old.get("subject") or {}
    new_subject = new.get("subject") or {}
    for field in ("id", "title", "description", "order_index"):
        if old_subject.get(field) != new_subject.get(field):
            keys.add(f"subject.{field}")
    for field in ("goal", "cadence", "milestones"):
        if _canonical_json(old_subject.get(field)) != _canonical_json(new_subject.get(field)):
            keys.add(f"subject.{field}")

    old_sources = {str(s.get("id") or ""): s for s in old.get("sources") or []}
    new_sources = {str(s.get("id") or ""): s for s in new.get("sources") or []}
    for sid in old_sources.keys() | new_sources.keys():
        if _canonical_json(old_sources.get(sid)) != _canonical_json(new_sources.get(sid)):
            keys.add(f"sources.{sid}" if sid else "sources")
    if [str(s.get("id") or "") for s in old.get("sources") or []] != [
        str(s.get("id") or "") for s in new.get("sources") or []
    ]:
        keys.add("sources")

    old_topics = {str(t.get("id") or ""): t for t in old.get("topics") or []}
    new_topics = {str(t.get("id") or ""): t for t in new.get("topics") or []}
    for tid in old_topics.keys() | new_topics.keys():
        old_topic = old_topics.get(tid) or {}
        new_topic = new_topics.get(tid) or {}
        old_meta = {k: v for k, v in old_topic.items() if k != "subtopics"}
        new_meta = {k: v for k, v in new_topic.items() if k != "subtopics"}
        if _canonical_json(old_meta) != _canonical_json(new_meta):
            keys.add(f"topics.{tid}" if tid else "topics")
        old_subs = {
            str(s.get("id") or ""): s for s in old_topic.get("subtopics") or []
        }
        new_subs = {
            str(s.get("id") or ""): s for s in new_topic.get("subtopics") or []
        }
        for sid in old_subs.keys() | new_subs.keys():
            if _canonical_json(old_subs.get(sid)) != _canonical_json(new_subs.get(sid)):
                keys.add(f"subtopics.{sid}" if sid else "subtopics")
                if sid and (sid not in old_subs or sid not in new_subs):
                    keys.add(f"topics.{tid}" if tid else "topics")
        if [str(s.get("id") or "") for s in old_topic.get("subtopics") or []] != [
            str(s.get("id") or "") for s in new_topic.get("subtopics") or []
        ]:
            keys.add(f"topics.{tid}" if tid else "topics")
    if [str(t.get("id") or "") for t in old.get("topics") or []] != [
        str(t.get("id") or "") for t in new.get("topics") or []
    ]:
        keys.add("topics")
    return keys


def apply_section_value(
    doc: dict[str, Any],
    section: str,
    value: Any,
    *,
    topic_id: str | None = None,
    target_id: str | None = None,
) -> tuple[dict[str, Any], set[str]]:
    """Apply one structured section value to a draft document."""
    previous_sources = doc.get("sources") or []
    updated = {
        "subject": json.loads(json.dumps(doc.get("subject") or {})),
        "topics": json.loads(json.dumps(doc.get("topics") or [])),
        "sources": [dict(src) for src in previous_sources if isinstance(src, Mapping)],
    }
    section = section.lower()
    subject = updated["subject"]

    if section == "goal":
        if isinstance(value, str):
            patch: dict[str, Any] = {"why": value.strip(), "purpose": value.strip()}
        elif isinstance(value, Mapping):
            patch = dict(value)
            if "purpose" not in patch and "why" not in patch and "summary" in patch:
                patch["purpose"] = patch.pop("summary")
            else:
                patch.pop("summary", None)
            if "purpose" in patch and "why" not in patch:
                patch["why"] = patch["purpose"]
        else:
            patch = {}
        current_goal = _normalize_goal(subject.get("goal") or {})
        merged_goal = dict(current_goal)
        for key, item in patch.items():
            if key == "summary":
                continue
            merged_goal[key] = item
        subject["goal"] = _normalize_goal(merged_goal, previous_goal=current_goal)
        if not subject["goal"].get("purpose") and isinstance(value, str):
            subject["goal"]["why"] = value.strip()
            subject["goal"]["purpose"] = value.strip()
    elif section == "cadence":
        if isinstance(value, str):
            patch = {"frequency": value.strip()}
        elif isinstance(value, Mapping):
            patch = dict(value)
        else:
            patch = {}
        current_cadence = dict(subject.get("cadence") or {})
        normalized = _normalize_cadence(patch)
        subject["cadence"] = {**current_cadence, **normalized}
    elif section == "milestones":
        raw_milestones = value
        if isinstance(value, Mapping) and "milestones" in value:
            raw_milestones = value.get("milestones")
        subject["milestones"] = _normalize_milestones(raw_milestones)
    elif section == "subject":
        if isinstance(value, str):
            subject["title"] = value.strip()
        elif isinstance(value, Mapping):
            for field in ("id", "title", "description"):
                if field in value and value[field] is not None:
                    subject[field] = str(value[field]).strip()
            if "order_index" in value and isinstance(value["order_index"], int):
                subject["order_index"] = value["order_index"]
            if "goal" in value:
                updated, _ = apply_section_value(updated, "goal", value["goal"])
                subject = updated["subject"]
            if "cadence" in value:
                updated, _ = apply_section_value(updated, "cadence", value["cadence"])
                subject = updated["subject"]
            if "milestones" in value:
                updated, _ = apply_section_value(updated, "milestones", value["milestones"])
                subject = updated["subject"]
    elif section == "sources":
        incoming = value if isinstance(value, list) else [value]
        updated["sources"] = _merge_draft_sources(
            updated["sources"], [item for item in incoming if isinstance(item, Mapping)]
        )
    elif section in {"topic", "curriculum"}:
        incoming_topics = value if isinstance(value, list) else [value]
        if isinstance(value, Mapping) and isinstance(value.get("topics"), list):
            incoming_topics = value["topics"]
        if len(incoming_topics) > 1:
            raise ApiProblem(
                400,
                "CURRICULUM_PROPOSAL_TOO_LARGE",
                "Curriculum proposals must add or update one Topic at a time.",
            )
        for raw_topic in incoming_topics:
            if not isinstance(raw_topic, Mapping):
                continue
            raw_copy = dict(raw_topic)
            raw_copy.pop("topic_id", None)
            topic_id_value = str(raw_copy.get("id") or target_id or "").strip()
            existing_idx = next(
                (
                    idx
                    for idx, topic in enumerate(updated["topics"])
                    if str(topic.get("id")) == topic_id_value and topic_id_value
                ),
                None,
            )
            if existing_idx is not None:
                existing = updated["topics"][existing_idx]
                merged_raw = {**existing, **raw_copy}
                if "subtopics" in raw_copy and raw_copy.get("subtopics") is not None:
                    proposed_subs = raw_copy.get("subtopics")
                    if not isinstance(proposed_subs, list):
                        raise ApiProblem(
                            400,
                            "INVALID_TOPIC_SUBTOPICS",
                            "Topic `subtopics` must be an array of Subtopic objects; "
                            "omit it for a metadata-only Topic edit so existing children are preserved.",
                        )
                    for sub_index, sub in enumerate(proposed_subs):
                        if not isinstance(sub, Mapping):
                            raise ApiProblem(
                                400,
                                "INVALID_TOPIC_SUBTOPICS",
                                "Topic `subtopics` entries must be Subtopic objects, not "
                                f"{type(sub).__name__} at index {sub_index}; omit `subtopics` "
                                "for a metadata-only Topic edit so existing children are preserved.",
                            )
                    proposed_subs = [dict(sub) for sub in proposed_subs]
                    proposed_ids = {
                        str(sub.get("id") or "").strip()
                        for sub in proposed_subs
                        if isinstance(sub, Mapping)
                    }
                    # Keep archived historical subtopics separate from active proposals.
                    for archived_sub in existing.get("subtopics") or []:
                        if (
                            isinstance(archived_sub, Mapping)
                            and archived_sub.get("archived")
                            and str(archived_sub.get("id") or "").strip() not in proposed_ids
                        ):
                            proposed_subs.append(dict(archived_sub))
                    merged_raw["subtopics"] = proposed_subs
                else:
                    # Metadata-only Topic edits (or explicit null subtopics) preserve children.
                    merged_raw["subtopics"] = existing.get("subtopics") or []
                if "order_index" not in raw_copy:
                    merged_raw["order_index"] = existing.get("order_index", existing_idx)
                updated["topics"][existing_idx] = _normalize_topic(
                    merged_raw, existing_idx, str(subject.get("id") or "")
                )
            else:
                if "order_index" not in raw_copy:
                    raw_copy["order_index"] = len(updated["topics"])
                if "subtopics" in raw_copy and raw_copy.get("subtopics") is not None:
                    if not isinstance(raw_copy.get("subtopics"), list) or any(
                        not isinstance(sub, Mapping) for sub in raw_copy.get("subtopics") or []
                    ):
                        raise ApiProblem(
                            400,
                            "INVALID_TOPIC_SUBTOPICS",
                            "New Topic `subtopics` must be an array of Subtopic objects.",
                        )
                updated["topics"].append(
                    _normalize_topic(raw_copy, len(updated["topics"]), str(subject.get("id") or ""))
                )
        updated["topics"].sort(key=lambda t: (t.get("order_index", 0), str(t.get("id") or "")))
    elif section == "subtopic":
        incoming_subs = value if isinstance(value, list) else [value]
        if len(incoming_subs) > 1:
            raise ApiProblem(
                400,
                "CURRICULUM_PROPOSAL_TOO_LARGE",
                "Curriculum proposals must add or update one Subtopic at a time.",
            )
        for raw_sub in incoming_subs:
            if not isinstance(raw_sub, Mapping):
                continue
            raw_copy = dict(raw_sub)
            sid = str(raw_copy.get("id") or target_id or "").strip()
            tid = str(
                topic_id
                or raw_copy.pop("topic_id", None)
                or ""
            ).strip()
            topics = updated["topics"]
            target_topic_idx: int | None = None
            if tid:
                target_topic_idx = next(
                    (idx for idx, topic in enumerate(topics) if str(topic.get("id")) == tid),
                    None,
                )
            if target_topic_idx is None and sid:
                target_topic_idx = next(
                    (
                        idx
                        for idx, topic in enumerate(topics)
                        if any(str(sub.get("id")) == sid for sub in topic.get("subtopics") or [])
                    ),
                    None,
                )
            if target_topic_idx is None and sid and "." in sid:
                parent = sid.rsplit(".", 1)[0]
                tid = tid or parent
                target_topic_idx = next(
                    (idx for idx, topic in enumerate(topics) if str(topic.get("id")) == parent),
                    None,
                )
            if target_topic_idx is None:
                topic_title = str(raw_copy.pop("topic_title", "") or "").strip() or tid.split(".")[-1].replace("-", " ").title() or "Curriculum"
                new_topic_id = tid or (
                    f"{subject.get('id')}.{slugify(topic_title, 'curriculum')}"
                    if subject.get("id")
                    else slugify(topic_title, "curriculum")
                )
                topics.append(
                    {
                        "id": new_topic_id,
                        "title": topic_title,
                        "description": "",
                        "order_index": len(topics),
                        "subtopics": [],
                    }
                )
                target_topic_idx = len(topics) - 1
                tid = new_topic_id
            else:
                tid = str(topics[target_topic_idx].get("id") or tid)
            topic = topics[target_topic_idx]
            subs = list(topic.get("subtopics") or [])
            existing_sub_idx = next(
                (idx for idx, sub in enumerate(subs) if sid and str(sub.get("id")) == sid),
                None,
            )
            if existing_sub_idx is not None:
                merged_sub = {**subs[existing_sub_idx], **raw_copy}
                if "order_index" not in raw_copy:
                    merged_sub["order_index"] = subs[existing_sub_idx].get(
                        "order_index", existing_sub_idx
                    )
                subs[existing_sub_idx] = _normalize_topic(
                    {"id": tid, "subtopics": [merged_sub]}, 0, str(subject.get("id") or "")
                )["subtopics"][0]
            else:
                if "order_index" not in raw_copy:
                    raw_copy["order_index"] = len(subs)
                subs.append(
                    _normalize_topic(
                        {"id": tid, "subtopics": [raw_copy]}, 0, str(subject.get("id") or "")
                    )["subtopics"][0]
                )
            topic["subtopics"] = subs
    elif section == "title":
        subject["title"] = str(value or "").strip()
    elif section == "description":
        subject["description"] = str(value or "").strip()
    elif section == "id":
        subject["id"] = str(value or "").strip()

    canonical = _canonicalize_doc(updated, previous_sources=previous_sources)
    changed = _diff_draft_keys(doc, canonical)
    return canonical, changed


def _row_to_proposal(row: sqlite3.Row) -> dict[str, Any]:
    source_ids = load_json(row["source_ids_json"], [])
    if not isinstance(source_ids, list):
        source_ids = []
    keys = set(row.keys())
    reviewed_source_ids = (
        load_json(row["reviewed_source_ids_json"], None)
        if "reviewed_source_ids_json" in keys
        and row["reviewed_source_ids_json"] is not None
        else None
    )
    if reviewed_source_ids is not None and not isinstance(reviewed_source_ids, list):
        reviewed_source_ids = None
    proposal: dict[str, Any] = {
        "id": row["id"],
        "draft_id": row["draft_id"],
        "base_revision": row["base_revision"],
        "proposal_revision": row["proposal_revision"],
        "section": row["section"],
        "field_key": row["field_key"],
        "topic_id": row["topic_id"],
        "value": load_json(row["value_json"], None),
        "summary": row["summary"],
        "rationale": row["rationale"],
        "source_ids": source_ids,
        "reviewed_source_ids": reviewed_source_ids,
        "status": row["status"],
        "stale_reason": row["stale_reason"],
        "needs_review": bool(row["needs_review"]),
        "review_reason": row["review_reason"],
        "user_value": load_json(row["user_value_json"], None)
        if row["user_value_json"]
        else None,
        "accepted_value": load_json(row["accepted_value_json"], None)
        if row["accepted_value_json"]
        else None,
        "created_at": row["created_at"],
        "resolved_at": row["resolved_at"],
    }
    proposal["effective_source_ids"] = proposal_effective_citation_ids(proposal)
    return proposal


def _row_to_message(row: sqlite3.Row) -> dict[str, Any]:
    metadata = load_json(row["metadata_json"], {})
    if not isinstance(metadata, dict):
        metadata = {}
    return {
        "id": row["id"],
        "draft_id": row["draft_id"],
        "role": row["role"],
        "content": row["content"],
        "metadata": metadata,
        "position": row["position"],
        "created_at": row["created_at"],
    }


def _fetch_draft_row(con: sqlite3.Connection, draft_id: str) -> sqlite3.Row | None:
    return con.execute("SELECT * FROM subject_drafts WHERE id = ?", (draft_id,)).fetchone()


def pending_builder_continuation(con: sqlite3.Connection, draft_id: str) -> sqlite3.Row | None:
    return con.execute(
        """
        SELECT proposal_id FROM subject_builder_continuations
        WHERE draft_id = ? AND completed_at IS NULL
        """,
        (draft_id,),
    ).fetchone()


def _load_draft_document(row: sqlite3.Row) -> dict[str, Any]:
    doc = load_json(row["draft_json"], None)
    if not isinstance(doc, dict):
        return empty_draft_document()
    if "subject" not in doc or "topics" not in doc or "sources" not in doc:
        return normalize_draft_document(
            doc.get("subject") if isinstance(doc.get("subject"), Mapping) else {},
            doc.get("topics") if isinstance(doc.get("topics"), list) else [],
            doc.get("sources") if isinstance(doc.get("sources"), list) else [],
        )
    return doc


def _proposal_interaction(
    state: dict[str, Any], proposal: dict[str, Any], decision_revision: int | None,
) -> dict[str, Any]:
    action = {
        "accepted": "accept", "declined": "decline", "changes_requested": "request_changes",
    }.get(proposal["status"])
    status = "pending" if proposal["status"] == "pending" else (
        "resolved" if action is not None else "cancelled"
    )
    revision = state["revision"] if status == "pending" else (
        decision_revision or max(1, proposal["base_revision"])
    )
    return Interaction(
        version=1, id=proposal["id"], revision=revision, kind="proposal", status=status,
        subject_id=state["subject_id"] or state["created_subject_id"],
        objective=f"Review the proposed change to {proposal['section']}.",
        prompt=proposal["summary"] or "Review the proposed change.",
        allowed_answers=["accept", "edit", "decline", "request_changes"] if status == "pending" else [],
        feedback=proposal["stale_reason"],
        resolution=InteractionResolution(action=action, revision=revision) if action is not None else None,
    ).model_dump(mode="json")


def _load_draft_messages(con: sqlite3.Connection, draft_id: str) -> list[dict[str, Any]]:
    return [
        _row_to_message(row)
        for row in con.execute(
            "SELECT * FROM subject_draft_messages WHERE draft_id = ? ORDER BY position ASC",
            (draft_id,),
        )
    ]


def load_draft_state(db_path: Path, draft_id: str) -> dict[str, Any] | None:
    """Load a complete persisted draft state, or None when absent."""
    with closing(connect_db(db_path)) as con:
        con.execute("BEGIN")
        row = _fetch_draft_row(con, draft_id)
        if row is None:
            return None
        doc = _load_draft_document(row)
        research = load_json(row["research_json"], {})
        if not isinstance(research, dict):
            research = {}
        proposal_rows = con.execute(
            "SELECT * FROM subject_draft_proposals WHERE draft_id = ? ORDER BY rowid ASC",
            (draft_id,),
        ).fetchall()
        proposals = [_row_to_proposal(proposal_row) for proposal_row in proposal_rows]
        messages = _load_draft_messages(con, draft_id)
        handoff = load_json(row["handoff_json"], None) if row["handoff_json"] else None
        continuation = pending_builder_continuation(con, draft_id) if row["status"] in {"draft", "editing"} else None
    pending = [p for p in proposals if p["status"] == "pending"]
    read_sources = list(research.get("read_sources") or [])
    search_errors = list(research.get("search_errors") or [])
    grounding_ready = bool(research.get("grounding_ready"))
    search_primary_ok = bool(research.get("search_primary_ok"))
    edit_meta = research.get("edit") if isinstance(research.get("edit"), Mapping) else None
    is_edit = bool(edit_meta) or row["status"] in {"editing", "applied"}
    state: dict[str, Any] = {
        "id": row["id"],
        "draft_id": row["id"],
        "thread_id": row["thread_id"],
        "status": row["status"],
        "revision": int(row["revision"]),
        "draft": doc,
        "subject": doc["subject"],
        "topics": doc["topics"],
        "sources": doc["sources"],
        "proposals": proposals,
        "pending_proposals": pending,
        "continuation": dict(continuation) if continuation else None,
        "latest_proposal": pending[-1] if pending else None,
        "messages": messages,
        "conversation": messages,
        "conclusion": next(
            (message["content"] for message in reversed(messages) if message["metadata"].get("builder_conclusion")),
            None,
        ),
        "research": research,
        "grounding_ready": grounding_ready,
        "search_primary_ok": search_primary_ok,
        "read_sources": read_sources,
        "search_sources": list(research.get("search_sources") or []),
        "search_errors": search_errors,
        "provider_id": row["provider_id"],
        "model_id": row["model_id"],
        "created_subject_id": row["created_subject_id"],
        "handoff": handoff,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "created_subject_at": row["created_subject_at"],
    }
    if is_edit:
        from app.features.subject_authoring.edits import load_edit_state_projection

        state.update(
            load_edit_state_projection(
                db_path,
                draft_id=row["id"],
                status=row["status"],
                doc=doc,
                edit_meta=edit_meta or {},
                created_subject_id=row["created_subject_id"],
                pending_proposal_count=len(pending),
            )
        )
        from app.features.live_study.diagnostics import get_diagnostics_settings

        debug_on = bool(get_diagnostics_settings(db_path).get("debug_mode"))
        public_research = json.loads(json.dumps(research))
        public_edit = public_research.get("edit")
        if isinstance(public_edit, dict):
            repair = public_edit.get("repair")
            if isinstance(repair, dict) and not debug_on:
                public_repair = dict(repair)
                public_repair.pop("history", None)
                public_edit["repair"] = public_repair
                public_research["edit"] = public_edit
        state["research"] = public_research
    else:
        state.update(
            {
                "mode": "create",
                "edit_id": None,
                "subject_id": None,
                "base_draft": None,
                "base_fingerprint": None,
                "diff": None,
                "has_changes": False,
                "can_apply": False,
            }
        )
        state["unmet_requirements"] = _creation_unmet_requirements(
            doc, proposals, research
        )
    state["interactions"] = [
        _proposal_interaction(state, proposal, proposal_row["decision_revision"])
        for proposal, proposal_row in zip(proposals, proposal_rows, strict=True)
    ]
    inherited_origins = active_citation_origins((edit_meta or {}).get("base_document") or {})
    sources_by_id = {source["id"]: source for source in doc["sources"]}
    current_origins = active_citation_origins(doc, proposals)
    progress = builder_progress(
        state,
        research_current=grounding_ready and research.get("scope_signature") == scope_signature(doc)
        and (is_edit or search_primary_ok),
        citations_current=all(
            sid in sources_by_id and usable_read_for_source(sources_by_id[sid], read_sources, doc) is not None
            for sid, origins in current_origins.items()
            if set(origins) - set(inherited_origins.get(sid, []))
        ),
    )
    state["progress"] = progress.model_dump(mode="json") if progress else None
    return state


def discard_subject_draft(db_path: Path, draft_id: str) -> dict[str, Any]:
    """Explicitly discard an uncreated Subject Draft without touching Subjects.

    The cancelled draft, messages, and proposals remain stored for audit/history;
    pending proposals become superseded and the draft can never be created or
    edited again. Retrying a completed discard is idempotent.
    """
    ts = utc_now_iso()
    try:
        with closing(connect_db(db_path)) as con:
            with con:
                con.execute("BEGIN IMMEDIATE")
                row = _fetch_draft_row(con, draft_id)
                if row is None:
                    raise ApiProblem(404, "DRAFT_NOT_FOUND", f"Subject Draft '{draft_id}' not found.")
                if row["status"] == "cancelled":
                    pass
                elif row["status"] != "draft":
                    raise ApiProblem(
                        409,
                        "DRAFT_NOT_EDITABLE",
                        "Only an in-progress Subject Draft can be cancelled.",
                    )
                else:
                    updated = con.execute(
                        """
                        UPDATE subject_drafts
                        SET status = 'cancelled', updated_at = ?
                        WHERE id = ? AND status = 'draft'
                        """,
                        (ts, draft_id),
                    )
                    if updated.rowcount != 1:
                        raise ApiProblem(
                            409,
                            "DRAFT_NOT_EDITABLE",
                            "This Subject Draft is no longer editable.",
                        )
                    con.execute(
                        """
                        UPDATE subject_draft_proposals
                        SET status = 'superseded', stale_reason = ?, resolved_at = ?
                        WHERE draft_id = ? AND status = 'pending'
                        """,
                        (
                            "Subject Draft was cancelled; proposal is no longer pending.",
                            ts,
                            draft_id,
                        ),
                    )
    except sqlite3.Error as exc:
        raise ApiProblem(
            500,
            "DRAFT_DISCARD_FAILED",
            "The Subject Draft could not be cancelled. Nothing was changed; retry.",
        ) from exc
    state = load_draft_state(db_path, draft_id)
    assert state is not None
    return state


def list_draft_states(
    db_path: Path,
    *,
    status: str | None = None,
    limit: int = 30,
) -> list[dict[str, Any]]:
    with closing(connect_db(db_path)) as con:
        if status:
            rows = con.execute(
                "SELECT id FROM subject_drafts WHERE status = ? ORDER BY updated_at DESC, created_at DESC LIMIT ?",
                (status, max(1, min(limit, 100))),
            ).fetchall()
        else:
            rows = con.execute(
                "SELECT id FROM subject_drafts ORDER BY updated_at DESC, created_at DESC LIMIT ?",
                (max(1, min(limit, 100)),),
            ).fetchall()
    states: list[dict[str, Any]] = []
    for row in rows:
        state = load_draft_state(db_path, row["id"])
        if state is not None:
            states.append(state)
    return states


def create_draft(
    db_path: Path,
    *,
    prompt: str | None = None,
    title: str | None = None,
    description: str | None = None,
    goal: Any = None,
    milestones: Any = None,
    cadence: Any = None,
    provider_id: str | None = None,
    model_id: str | None = None,
    local_paths: Sequence[str] | None = None,
    use_web_search: bool | None = None,
) -> dict[str, Any]:
    """Create and persist a fresh Subject Draft separate from Subject records."""
    draft_id = f"draft-{uuid.uuid4().hex[:12]}"
    ts = utc_now_iso()
    doc = empty_draft_document()
    if title:
        doc, _ = apply_section_value(doc, "subject", {"title": title})
    if description:
        doc, _ = apply_section_value(doc, "subject", {"description": description})
    if goal not in (None, ""):
        doc, _ = apply_section_value(doc, "goal", goal)
    if milestones not in (None, "", []):
        doc, _ = apply_section_value(doc, "milestones", milestones)
    if cadence not in (None, ""):
        doc, _ = apply_section_value(doc, "cadence", cadence)
    research: dict[str, Any] = {
        "grounding_ready": False,
        "read_sources": [],
        "search_sources": [],
        "search_errors": [],
        "search_primary_ok": False,
        "local_paths": list(local_paths or []),
        "use_web_search": True if use_web_search is None else bool(use_web_search),
        "query": None,
        "scope_signature": None,
    }
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute(
                """
                INSERT INTO subject_drafts (
                    id, thread_id, status, revision, draft_json, research_json,
                    handoff_json, created_subject_id, provider_id, model_id,
                    created_at, updated_at, created_subject_at
                ) VALUES (?, ?, 'draft', 1, ?, ?, NULL, NULL, ?, ?, ?, ?, NULL)
                """,
                (
                    draft_id,
                    draft_id,
                    dump_json(doc),
                    dump_json(research),
                    provider_id,
                    model_id,
                    ts,
                    ts,
                ),
            )
            if prompt and prompt.strip():
                _append_message_tx(
                    con,
                    draft_id,
                    "user",
                    prompt.strip(),
                    {"source": "initial_prompt"},
                    ts,
                )
    state = load_draft_state(db_path, draft_id)
    assert state is not None
    return state


def _append_message_tx(
    con: sqlite3.Connection,
    draft_id: str,
    role: str,
    content: str,
    metadata: dict[str, Any] | None,
    ts: str,
) -> dict[str, Any]:
    row = con.execute(
        "SELECT COALESCE(MAX(position), -1) + 1 AS pos FROM subject_draft_messages WHERE draft_id = ?",
        (draft_id,),
    ).fetchone()
    pos = int(row["pos"])
    msg_id = f"msg-{uuid.uuid4().hex[:12]}"
    con.execute(
        """
        INSERT INTO subject_draft_messages (
            id, draft_id, role, content, metadata_json, position, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (msg_id, draft_id, role, content, dump_json(metadata or {}), pos, ts),
    )
    return {
        "id": msg_id,
        "draft_id": draft_id,
        "role": role,
        "content": content,
        "metadata": metadata or {},
        "position": pos,
        "created_at": ts,
    }


def append_draft_message(
    db_path: Path,
    draft_id: str,
    role: str,
    content: str,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    ts = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute("BEGIN IMMEDIATE")
            row = _fetch_draft_row(con, draft_id)
            if row is None:
                raise ApiProblem(404, "DRAFT_NOT_FOUND", f"Subject Draft '{draft_id}' not found.")
            if row["status"] not in {"draft", "editing"}:
                raise ApiProblem(409, "DRAFT_NOT_EDITABLE", "This Subject Draft is no longer editable.")
            return _append_message_tx(con, draft_id, role, content, metadata, ts)


def _mark_overlapping_pending(
    con: sqlite3.Connection,
    draft_id: str,
    changed_keys: set[str],
    ts: str,
    *,
    reason: str,
    exclude_id: str | None = None,
) -> None:
    rows = con.execute(
        "SELECT * FROM subject_draft_proposals WHERE draft_id = ? AND status = 'pending'",
        (draft_id,),
    ).fetchall()
    for row in rows:
        if exclude_id and row["id"] == exclude_id:
            continue
        proposal = _row_to_proposal(row)
        keys = _proposal_keys(
            proposal["section"],
            proposal["value"],
            field_key=proposal["field_key"],
            topic_id=proposal["topic_id"],
        )
        if _keys_overlap(keys, changed_keys):
            con.execute(
                """
                UPDATE subject_draft_proposals
                SET status = 'stale', stale_reason = ?, resolved_at = ?
                WHERE id = ?
                """,
                (reason, ts, row["id"]),
            )


def _mark_overlapping_accepted(
    con: sqlite3.Connection,
    draft_id: str,
    changed_keys: set[str],
    ts: str,
    *,
    reason: str,
    exclude_id: str | None = None,
) -> None:
    rows = con.execute(
        "SELECT * FROM subject_draft_proposals WHERE draft_id = ? AND status = 'accepted'",
        (draft_id,),
    ).fetchall()
    for row in rows:
        if exclude_id and row["id"] == exclude_id:
            continue
        proposal = _row_to_proposal(row)
        value = (
            proposal.get("accepted_value")
            if proposal.get("accepted_value") is not None
            else proposal.get("value")
        )
        keys = _proposal_keys(
            proposal["section"],
            value,
            field_key=proposal["field_key"],
            topic_id=proposal["topic_id"],
        )
        if _keys_overlap(keys, changed_keys):
            con.execute(
                """
                UPDATE subject_draft_proposals
                SET status = 'superseded', stale_reason = ?, resolved_at = ?
                WHERE id = ?
                """,
                (reason, ts, row["id"]),
            )


def _mark_dependents_for_review(
    con: sqlite3.Connection,
    draft_id: str,
    changed_keys: set[str],
    ts: str,
) -> None:
    if not any(key in _SCOPE_KEYS for key in changed_keys):
        return
    reason = "Subject goal or scope changed; review this accepted choice again."
    rows = con.execute(
        """
        SELECT * FROM subject_draft_proposals
        WHERE draft_id = ? AND status IN ('accepted', 'pending')
        """,
        (draft_id,),
    ).fetchall()
    for row in rows:
        if row["section"] not in _DEPENDENT_SECTIONS:
            continue
        if row["status"] == "pending":
            con.execute(
                """
                UPDATE subject_draft_proposals
                SET status = 'stale', stale_reason = ?, resolved_at = ?,
                    needs_review = 1, review_reason = ?
                WHERE id = ?
                """,
                (
                    "Subject goal or scope changed; regenerate this dependent proposal against the latest scope.",
                    ts,
                    reason,
                    row["id"],
                ),
            )
        else:
            con.execute(
                """
                UPDATE subject_draft_proposals
                SET needs_review = 1, review_reason = ?
                WHERE id = ?
                """,
                (reason, row["id"]),
            )


def _patch_subtopic_shape_errors(
    topics_raw: Any,
    *,
    prefix: str = "topics",
) -> list[dict[str, str]]:
    errors: list[dict[str, str]] = []
    if not isinstance(topics_raw, list):
        return [
            field_error(
                "INVALID_TYPE",
                prefix,
                "`topics` must be an array of Topic objects.",
            )
        ]
    for t_idx, topic in enumerate(topics_raw):
        topic_field = f"{prefix}[{t_idx}]"
        if not isinstance(topic, Mapping):
            errors.append(
                field_error(
                    "INVALID_TOPIC",
                    topic_field,
                    "Topic entries must be JSON objects.",
                )
            )
            continue
        if "subtopics" in topic and topic.get("subtopics") is not None:
            subtopics = topic.get("subtopics")
            if not isinstance(subtopics, list):
                errors.append(
                    field_error(
                        "INVALID_TOPIC_SUBTOPICS",
                        f"{topic_field}.subtopics",
                        "Topic `subtopics` must be an array of Subtopic objects; omit it for a "
                        "metadata-only Topic edit so existing children are preserved.",
                    )
                )
                continue
            for s_idx, sub in enumerate(subtopics):
                if not isinstance(sub, Mapping):
                    errors.append(
                        field_error(
                            "INVALID_TOPIC_SUBTOPICS",
                            f"{topic_field}.subtopics[{s_idx}]",
                            "Subtopic entries must be JSON objects; omit `subtopics` for a "
                            "metadata-only Topic edit so existing children are preserved.",
                        )
                    )
    return errors


def _preserve_omitted_topic_subtopics(
    topics_raw: list[Any],
    old_doc: Mapping[str, Any],
) -> list[Any]:
    old_topics = {
        str(topic.get("id") or "").strip(): topic
        for topic in old_doc.get("topics") or []
        if isinstance(topic, Mapping) and str(topic.get("id") or "").strip()
    }
    result: list[Any] = []
    for topic in topics_raw:
        if not isinstance(topic, Mapping):
            result.append(topic)
            continue
        copy = dict(topic)
        tid = str(copy.get("id") or "").strip()
        if tid in old_topics and ("subtopics" not in copy or copy.get("subtopics") is None):
            copy["subtopics"] = json.loads(
                json.dumps(old_topics[tid].get("subtopics") or [])
            )
        result.append(copy)
    return result


def _raise_patch_validation(errors: list[dict[str, str]]) -> None:
    if not errors:
        return
    message = "; ".join(str(err.get("message") or "Invalid Subject Draft edit.") for err in errors)
    raise ValidationFailure("DRAFT_VALIDATION_ERROR", message, errors)


def apply_draft_patch(
    db_path: Path,
    draft_id: str,
    *,
    expected_revision: int | None = None,
    draft: Mapping[str, Any] | None = None,
    subject: Mapping[str, Any] | None = None,
    topics: list[Mapping[str, Any]] | None = None,
    sources: list[Mapping[str, Any]] | None = None,
    section: str | None = None,
    value: Any = None,
) -> dict[str, Any]:
    """Apply learner edits directly to the draft; overlapping proposals become stale."""
    ts = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute("BEGIN IMMEDIATE")
            row = _fetch_draft_row(con, draft_id)
            if row is None:
                raise ApiProblem(404, "DRAFT_NOT_FOUND", f"Subject Draft '{draft_id}' not found.")
            if row["status"] not in {"draft", "editing"}:
                raise ApiProblem(409, "DRAFT_NOT_EDITABLE", "This Subject Draft is no longer editable.")
            old_research = load_json(row["research_json"], {})
            if not isinstance(old_research, dict):
                old_research = {}
            edit_meta = (
                old_research.get("edit")
                if isinstance(old_research.get("edit"), Mapping)
                else None
            )
            is_edit_draft = bool(edit_meta) or row["status"] == "editing"
            if is_edit_draft and con.execute(
                "SELECT 1 FROM subject_draft_proposals WHERE draft_id = ? AND status = 'pending' LIMIT 1",
                (draft_id,),
            ).fetchone() is not None:
                raise ApiProblem(
                    409,
                    "PENDING_PROPOSAL_DECISION_REQUIRED",
                    "Resolve the pending proposal (accept, edit, or decline) before making new changes to this edit draft.",
                )
            current_revision = int(row["revision"])
            if expected_revision is not None and expected_revision != current_revision:
                raise ApiProblem(
                    409,
                    "DRAFT_REVISION_CONFLICT",
                    f"Subject Draft '{draft_id}' is at revision {current_revision}; reload before applying edits.",
                )
            old_doc = _load_draft_document(row)
            new_doc = json.loads(json.dumps(old_doc))
            raw_source_items: list[Any] | None = None
            if draft is not None:
                draft_topics_raw = draft.get("topics")
                if draft_topics_raw is not None:
                    _raise_patch_validation(
                        _patch_subtopic_shape_errors(draft_topics_raw, prefix="draft.topics")
                    )
                    incoming_topics = _preserve_omitted_topic_subtopics(
                        list(draft_topics_raw) if isinstance(draft_topics_raw, list) else [],
                        old_doc,
                    )
                else:
                    incoming_topics = []
                if isinstance(draft.get("sources"), list):
                    raw_source_items = list(draft.get("sources") or [])
                new_doc = normalize_draft_document(
                    draft.get("subject") if isinstance(draft.get("subject"), Mapping) else {},
                    incoming_topics,
                    draft.get("sources") if isinstance(draft.get("sources"), list) else [],
                    previous_sources=old_doc.get("sources") or [],
                    previous_subject=old_doc.get("subject")
                    if isinstance(old_doc.get("subject"), Mapping)
                    else None,
                )
            else:
                if sources is not None:
                    raw_source_items = list(sources)
                if topics is not None:
                    _raise_patch_validation(
                        _patch_subtopic_shape_errors(topics, prefix="topics")
                    )
                    topics = _preserve_omitted_topic_subtopics(list(topics), old_doc)
                section_norm = (section or "").strip().lower()
                section_alias = {
                    "topics": "topic",
                    "subtopics": "subtopic",
                }.get(section_norm, section_norm)
                if section_alias in {"topic", "curriculum", "subtopic"}:
                    section_clean = "subtopic" if section_alias == "subtopic" else "topic"
                    shape_proposal: dict[str, Any] = {
                        "section": section_clean,
                        "value": value,
                        "topic_id": value.get("topic_id") if isinstance(value, Mapping) else None,
                    }
                    lock_id = (
                        str(edit_meta.get("subject_id") or row["created_subject_id"] or "")
                        if edit_meta
                        else None
                    )
                    shape_errors = validate_proposal_shape(
                        shape_proposal,
                        lock_subject_id=lock_id or None,
                    )
                    _raise_patch_validation(shape_errors)
                if subject is not None:
                    new_doc, _ = apply_section_value(new_doc, "subject", subject)
                if topics is not None:
                    new_doc["topics"] = [
                        _normalize_topic(topic, idx, str(new_doc["subject"].get("id") or ""))
                        for idx, topic in enumerate(topics)
                        if isinstance(topic, Mapping)
                    ]
                if sources is not None:
                    normalized_sources = [
                        _normalize_source_dict(src, idx)
                        for idx, src in enumerate(sources)
                        if isinstance(src, Mapping)
                    ]
                    new_doc["sources"] = _copy_meta(
                        list(old_doc.get("sources") or []) + list(sources),
                        normalized_sources,
                    )
                if section_alias:
                    if section_alias == "sources" and raw_source_items is None:
                        if isinstance(value, list):
                            raw_source_items = list(value)
                        elif isinstance(value, Mapping):
                            raw_source_items = [value]
                    new_doc, _ = apply_section_value(
                        new_doc,
                        section_alias,
                        value,
                        topic_id=(value.get("topic_id") if isinstance(value, Mapping) else None),
                    )
                new_doc = _canonicalize_doc(new_doc, previous_sources=old_doc.get("sources") or [])
            subject_id = None
            if is_edit_draft:
                subject_id = (
                    str(edit_meta.get("subject_id") or row["created_subject_id"] or "").strip()
                    or None
                )
            source_errors = _source_patch_validation_errors(
                con,
                old_doc,
                new_doc,
                raw_sources=raw_source_items,
                subject_id=subject_id,
            )
            rename_map, rename_errors = _source_patch_rename_map(old_doc, new_doc)
            _raise_patch_validation(source_errors + rename_errors)
            _copy_renamed_source_meta(old_doc, new_doc, rename_map)
            _remap_doc_source_references(new_doc, rename_map)
            semantic_old_doc = _remap_old_doc_for_semantic_diff(old_doc, rename_map)
            changed_keys = _diff_draft_keys(old_doc, new_doc)
            semantic_changed_keys = _diff_draft_keys(semantic_old_doc, new_doc)
            if not changed_keys:
                state = load_draft_state(db_path, draft_id)
                assert state is not None
                return state
            if is_edit_draft:
                updated_research = _legacy_research_after_draft_change(
                    old_research,
                    semantic_changed_keys,
                    old_doc=semantic_old_doc,
                    new_doc=new_doc,
                )
                updated_research = _remap_research_source_refs(
                    updated_research, rename_map
                )
                new_doc["sources"] = _sync_edit_source_reads(
                    new_doc.get("sources") or [],
                    updated_research.get("read_sources") or [],
                    previous_sources=semantic_old_doc.get("sources") or [],
                )
            else:
                updated_research = _research_after_draft_change(
                    old_research, old_doc, new_doc
                )
                updated_research = _remap_research_source_refs(
                    updated_research, rename_map
                )
                new_doc["sources"] = _sync_draft_source_reads(
                    new_doc.get("sources") or [],
                    updated_research.get("read_sources") or [],
                )
                removal_errors = _draft_citation_removal_errors(
                    semantic_old_doc, new_doc, updated_research.get("read_sources") or []
                )
                if removal_errors:
                    message = (
                        "Citation removal requires changed content or explicit review of a "
                        "specific read replacement: "
                        + "; ".join(
                            str(err.get("message") or "Citation removed.")
                            for err in removal_errors
                        )
                    )
                    raise ValidationFailure(
                        "CITATION_REMOVAL_REVIEW_REQUIRED",
                        message,
                        removal_errors,
                        status_code=409,
                    )
            new_revision = current_revision + 1
            _remap_active_proposal_source_refs(con, draft_id, rename_map)
            con.execute(
                """
                UPDATE subject_drafts
                SET draft_json = ?, research_json = ?, revision = ?, updated_at = ?
                WHERE id = ?
                """,
                (dump_json(new_doc), dump_json(updated_research), new_revision, ts, draft_id),
            )
            _mark_overlapping_pending(
                con,
                draft_id,
                semantic_changed_keys,
                ts,
                reason="Draft was edited while this proposal was pending; review the latest draft or regenerate.",
            )
            _mark_overlapping_accepted(
                con,
                draft_id,
                semantic_changed_keys,
                ts,
                reason="Draft was edited directly; accepted recommendation is superseded by the current draft.",
            )
            _mark_dependents_for_review(con, draft_id, semantic_changed_keys, ts)
    state = load_draft_state(db_path, draft_id)
    assert state is not None
    return state


def apply_research_result(
    db_path: Path,
    draft_id: str,
    result: Mapping[str, Any],
) -> dict[str, Any]:
    """Persist grounding research, merge sources, and preserve user edits."""
    ts = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute("BEGIN IMMEDIATE")
            row = _fetch_draft_row(con, draft_id)
            if row is None:
                raise ApiProblem(404, "DRAFT_NOT_FOUND", f"Subject Draft '{draft_id}' not found.")
            if row["status"] not in {"draft", "editing"}:
                raise ApiProblem(409, "DRAFT_NOT_EDITABLE", "This Subject Draft is no longer editable.")
            old_doc = _load_draft_document(row)
            old_research = load_json(row["research_json"], {})
            if not isinstance(old_research, dict):
                old_research = {}
            edit_meta = (
                old_research.get("edit")
                if isinstance(old_research.get("edit"), Mapping)
                else None
            )
            is_edit = bool(edit_meta) or row["status"] == "editing"
            if is_edit and con.execute(
                "SELECT 1 FROM subject_draft_proposals WHERE draft_id = ? AND status = 'pending' LIMIT 1",
                (draft_id,),
            ).fetchone() is not None:
                raise ApiProblem(
                    409,
                    "PENDING_PROPOSAL_DECISION_REQUIRED",
                    "Resolve the pending proposal (accept, edit, or decline) before refreshing research for this edit draft.",
                )
            if is_edit:
                current_sig = scope_signature(old_doc)
                result_sig = result.get("scope_signature")
                if result_sig != current_sig:
                    raise ApiProblem(409, "STALE_BUILDER_RESEARCH", "The Subject Draft scope changed during research.")
                new_doc = json.loads(json.dumps(old_doc))
                discovered = list(result.get("search_sources") or [])
                new_read_sources = list(result.get("read_sources") or [])
                old_read_sources = list(old_research.get("read_sources") or [])
                old_sig = old_research.get("scope_signature")
                same_scope_as_old = old_sig is not None and old_sig == result_sig
                result_search_ok = bool(result.get("search_primary_ok"))
                old_search_ok = bool(old_research.get("search_primary_ok"))
                old_grounding_ready = bool(old_research.get("grounding_ready"))
                result_grounding_ready = bool(result.get("grounding_ready"))

                preserve_old_keyed = (
                    not result_search_ok
                    and same_scope_as_old
                    and old_search_ok
                    and (old_grounding_ready or bool(old_read_sources))
                )
                merged_read_sources = dedupe_read_sources([
                    *(old_read_sources if same_scope_as_old else []), *new_read_sources,
                ])

                effective_search_ok = result_search_ok or (
                    preserve_old_keyed and bool(merged_read_sources)
                )
                if result_grounding_ready:
                    effective_grounded = True
                elif new_read_sources and same_scope_as_old and old_grounding_ready:
                    effective_grounded = True
                elif (
                    not new_read_sources
                    and old_grounding_ready
                    and same_scope_as_old
                    and bool(merged_read_sources)
                ):
                    effective_grounded = True
                elif preserve_old_keyed and old_grounding_ready and bool(merged_read_sources):
                    effective_grounded = True
                else:
                    effective_grounded = False

                new_doc["sources"] = _merge_draft_sources(
                    new_doc.get("sources") or [],
                    discovered,
                    read_sources=merged_read_sources,
                )
                new_doc = _canonicalize_doc(
                    new_doc, previous_sources=old_doc.get("sources") or []
                )
                new_doc["sources"] = _merge_draft_sources(
                    new_doc.get("sources") or [], [], read_sources=merged_read_sources
                )
                changed_keys = _diff_draft_keys(old_doc, new_doc)
                research_payload = {
                    **old_research,
                    **dict(result),
                    "read_sources": merged_read_sources,
                    "search_sources": new_doc["sources"],
                    "search_errors": list(result.get("search_errors") or []),
                    "search_primary_ok": bool(effective_search_ok),
                    "grounding_ready": bool(effective_grounded),
                    "fetched_at": ts,
                    "progress_refreshes": old_research.get("progress_refreshes", 0) + 1,
                }
                new_revision = int(row["revision"]) + (1 if changed_keys else 0)
                con.execute(
                    """
                    UPDATE subject_drafts
                    SET draft_json = ?, research_json = ?, revision = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        dump_json(new_doc),
                        dump_json(research_payload),
                        new_revision,
                        ts,
                        draft_id,
                    ),
                )
                if changed_keys:
                    _mark_overlapping_pending(
                        con,
                        draft_id,
                        {
                            key
                            for key in changed_keys
                            if key == "sources" or key.startswith("sources.")
                        },
                        ts,
                        reason="Draft sources were refreshed while this proposal was pending; review or regenerate.",
                    )
            else:
                new_doc = json.loads(json.dumps(old_doc))
                discovered = list(result.get("search_sources") or [])
                current_sig = scope_signature(old_doc)
                result_sig = result.get("scope_signature")
                result_is_current = result_sig is None or result_sig == current_sig
                old_sig = old_research.get("scope_signature")
                old_matches_current = isinstance(old_sig, str) and old_sig == current_sig
                old_read_sources = relevant_read_sources(
                    old_research.get("read_sources") or [], old_doc
                )
                new_read_sources = relevant_read_sources(
                    result.get("read_sources") or [], old_doc
                )
                result_search_ok = bool(result.get("search_primary_ok")) and result_is_current
                old_keyed_ok = bool(old_research.get("search_primary_ok")) and old_matches_current

                # Keyed-search proof is bound to the exact four-field scope and is
                # independent of successful reads; same-scope failures/local evidence
                # preserve it while a scope change invalidates it. A late result
                # from older research must not clobber the current scope signature
                # or current-scope proof.
                effective_search_ok = result_search_ok or old_keyed_ok
                merged_read_sources = dedupe_read_sources(
                    [*old_read_sources, *new_read_sources]
                )

                existing_sources = [
                    dict(src)
                    for src in (new_doc.get("sources") or [])
                    if isinstance(src, Mapping)
                ]
                read_by_id, read_by_url = read_provenance_maps(merged_read_sources)
                incoming_read_sources = [
                    dict(src)
                    for src in discovered
                    if isinstance(src, Mapping)
                    and read_record_for_source(src, read_by_id, read_by_url) is not None
                ]
                old_candidates = [
                    dict(src)
                    for src in (old_research.get("search_sources") or [])
                    if isinstance(src, Mapping)
                ]
                candidate_pool = _merge_draft_sources(
                    old_candidates, discovered, read_sources=merged_read_sources
                )
                new_doc["sources"] = _merge_draft_sources(
                    existing_sources,
                    incoming_read_sources,
                    read_sources=merged_read_sources,
                )
                new_doc = _canonicalize_doc(
                    new_doc, previous_sources=old_doc.get("sources") or []
                )
                new_doc["sources"] = _merge_draft_sources(
                    new_doc.get("sources") or [], [], read_sources=merged_read_sources
                )
                changed_keys = _diff_draft_keys(old_doc, new_doc)
                research_payload = {
                    **old_research,
                    **dict(result),
                    "read_sources": merged_read_sources,
                    "search_sources": candidate_pool,
                    "search_errors": list(result.get("search_errors") or []),
                    "search_primary_ok": bool(effective_search_ok),
                    "grounding_ready": bool(merged_read_sources),
                    "fetched_at": ts,
                    "progress_refreshes": old_research.get("progress_refreshes", 0) + 1,
                }
                if old_matches_current and isinstance(old_sig, str):
                    research_payload["scope_signature"] = old_sig
                    if not result_is_current and "query" in old_research:
                        research_payload["query"] = old_research.get("query")
                elif result_is_current and isinstance(result_sig, str):
                    research_payload["scope_signature"] = result_sig
                new_revision = int(row["revision"]) + (1 if changed_keys else 0)
                con.execute(
                    """
                    UPDATE subject_drafts
                    SET draft_json = ?, research_json = ?, revision = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        dump_json(new_doc),
                        dump_json(research_payload),
                        new_revision,
                        ts,
                        draft_id,
                    ),
                )
                if changed_keys:
                    _mark_overlapping_pending(
                        con,
                        draft_id,
                        {
                            key
                            for key in changed_keys
                            if key == "sources" or key.startswith("sources.")
                        },
                        ts,
                        reason="Draft sources were refreshed while this proposal was pending; review or regenerate.",
                    )
    state = load_draft_state(db_path, draft_id)
    assert state is not None
    return state


def update_draft_research_metadata(
    db_path: Path,
    draft_id: str,
    patch: Mapping[str, Any],
) -> None:
    ts = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            row = _fetch_draft_row(con, draft_id)
            if row is None or row["status"] not in {"draft", "editing"}:
                return
            research = load_json(row["research_json"], {})
            if not isinstance(research, dict):
                research = {}
            research.update(dict(patch))
            con.execute(
                "UPDATE subject_drafts SET research_json = ?, updated_at = ? WHERE id = ?",
                (dump_json(research), ts, draft_id),
            )


def update_draft_research_edit_meta(
    db_path: Path,
    draft_id: str,
    patch: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Merge edit-session metadata under research_json['edit'] without bumping revision."""
    ts = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            row = _fetch_draft_row(con, draft_id)
            if row is None or row["status"] not in {"draft", "editing"}:
                return None
            research = load_json(row["research_json"], {})
            if not isinstance(research, dict):
                research = {}
            edit_meta = (
                dict(research.get("edit"))
                if isinstance(research.get("edit"), Mapping)
                else {}
            )
            edit_meta.update(dict(patch))
            research["edit"] = edit_meta
            con.execute(
                "UPDATE subject_drafts SET research_json = ?, updated_at = ? WHERE id = ?",
                (dump_json(research), ts, draft_id),
            )
            return edit_meta


def _sanitize_repair_data(value: Any) -> Any:
    """Redact secret-shaped strings from persisted repair diagnostics."""
    if isinstance(value, Mapping):
        return {str(k): _sanitize_repair_data(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_sanitize_repair_data(item) for item in value]
    if isinstance(value, str):
        cleaned = re.sub(r"\b(?:sk|tvly|pk)-[A-Za-z0-9_-]{6,}\b", "[REDACTED]", value)
        cleaned = re.sub(
            r"(?i)(bearer\s+)[A-Za-z0-9._~+/-]+=*", r"\1[REDACTED]", cleaned
        )
        cleaned = re.sub(
            r"(?i)([?&](?:key|api_key|token)=)[^&\s]+", r"\1[REDACTED]", cleaned
        )
        return cleaned
    return value


def save_edit_repair_state(
    db_path: Path,
    draft_id: str,
    *,
    attempts: int,
    max_attempts: int,
    exhausted: bool,
    errors: list[dict[str, Any]],
    new_history: list[dict[str, Any]],
    updated_at: str | None = None,
) -> dict[str, Any]:
    """Persist structured repair errors per edit session; never stores prompts/secrets."""
    ts = updated_at or utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            row = _fetch_draft_row(con, draft_id)
            if row is None:
                raise ApiProblem(404, "DRAFT_NOT_FOUND", f"Subject Draft '{draft_id}' not found.")
            if row["status"] not in {"draft", "editing"}:
                raise ApiProblem(409, "DRAFT_NOT_EDITABLE", "This Subject Draft is no longer editable.")
            research = load_json(row["research_json"], {})
            if not isinstance(research, dict):
                research = {}
            edit_meta = (
                dict(research.get("edit"))
                if isinstance(research.get("edit"), Mapping)
                else {}
            )
            existing_repair = (
                edit_meta.get("repair")
                if isinstance(edit_meta.get("repair"), Mapping)
                else {}
            )
            history = list(existing_repair.get("history") or [])
            history.extend(
                _sanitize_repair_data(dict(item))
                for item in new_history
                if isinstance(item, Mapping)
            )
            # Keep a generous bounded safe trace without raw prompts/model output.
            if len(history) > 100:
                history = history[-100:]
            repair_state = {
                "attempts": int(attempts),
                "max_attempts": int(max_attempts),
                "exhausted": bool(exhausted),
                "errors": [
                    _sanitize_repair_data(dict(err))
                    for err in errors
                    if isinstance(err, Mapping)
                ],
                "history": history,
                "updated_at": ts,
            }
            edit_meta["repair"] = repair_state
            research["edit"] = edit_meta
            con.execute(
                "UPDATE subject_drafts SET research_json = ?, updated_at = ? WHERE id = ?",
                (dump_json(research), ts, draft_id),
            )
            return repair_state


def save_assistant_proposal(
    db_path: Path,
    draft_id: str,
    *,
    message: str,
    proposal_raw: Mapping[str, Any] | None,
    base_revision: int,
    base_doc: dict[str, Any],
    provider_id: str | None,
    model_id: str | None,
    model_metadata: Mapping[str, Any] | None = None,
    continuation_id: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Persist one assistant turn and its single structured proposal atomically."""
    ts = utc_now_iso()
    created_proposal_id: str | None = None
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute("BEGIN IMMEDIATE")
            row = _fetch_draft_row(con, draft_id)
            if row is None:
                raise ApiProblem(404, "DRAFT_NOT_FOUND", f"Subject Draft '{draft_id}' not found.")
            if row["status"] not in {"draft", "editing"}:
                raise ApiProblem(409, "DRAFT_NOT_EDITABLE", "This Subject Draft is no longer editable.")
            if not continuation_id and pending_builder_continuation(con, draft_id):
                raise ApiProblem(409, "CONTINUATION_PENDING", "Resume the recorded proposal decision first.")
            current_doc = _load_draft_document(row)
            current_revision = int(row["revision"])
            proposal_entry: dict[str, Any] | None = None
            if proposal_raw and con.execute(
                "SELECT 1 FROM subject_draft_proposals WHERE draft_id = ? AND status = 'pending' LIMIT 1",
                (draft_id,),
            ).fetchone() is not None:
                # A new turn cannot displace a decision being reviewed.
                proposal_raw = None
            if proposal_raw:
                section = str(proposal_raw.get("section") or "subject").lower()
                value = proposal_raw.get("value")
                field_key = str(proposal_raw.get("field_key") or "").strip()
                topic_id = proposal_raw.get("topic_id")
                target_id = proposal_raw.get("target_id")
                keys = _proposal_keys(
                    section,
                    value,
                    field_key=field_key,
                    topic_id=str(topic_id) if topic_id else None,
                    target_id=str(target_id) if target_id else None,
                )
                base_snapshot = _snapshot_for_keys(base_doc, keys)
                current_snapshot = _snapshot_for_keys(current_doc, keys)
                if field_key:
                    pass
                elif len(keys) == 1:
                    field_key = next(iter(keys))
                else:
                    field_key = ",".join(sorted(keys))
                status = "pending"
                stale_reason = None
                stored_base_revision = base_revision
                if base_revision != current_revision:
                    if _canonical_json(base_snapshot) != _canonical_json(current_snapshot):
                        status = "stale"
                        stale_reason = (
                            "Draft changed while this proposal was being generated; "
                            "review the latest draft or regenerate the proposal."
                        )
                    else:
                        stored_base_revision = current_revision
                        base_snapshot = current_snapshot
                if status == "pending" and (row["status"] == "editing" or base_doc != current_doc):
                    research = load_json(row["research_json"], {})
                    evidence_errors = recommendation_evidence_errors(
                        proposal_raw, current_doc, research,
                        require_reads=(row["status"] == "editing" or
                                       scope_signature(base_doc) != scope_signature(current_doc)),
                    )
                    if evidence_errors:
                        status = "stale"
                        stale_reason = evidence_errors[0]["message"]
                proposal_id = f"prop-{uuid.uuid4().hex[:12]}"
                if status == "pending":
                    previous = con.execute(
                        """
                        SELECT * FROM subject_draft_proposals
                        WHERE draft_id = ? AND status IN ('pending', 'stale')
                        """,
                        (draft_id,),
                    ).fetchall()
                    for old_row in previous:
                        old = _row_to_proposal(old_row)
                        old_keys = _proposal_keys(
                            old["section"],
                            old["value"],
                            field_key=old["field_key"],
                            topic_id=old["topic_id"],
                        )
                        if _keys_overlap(old_keys, keys):
                            con.execute(
                                """
                                UPDATE subject_draft_proposals
                                SET status = 'superseded', stale_reason = ?, resolved_at = ?
                                WHERE id = ?
                                """,
                                ("Superseded by a newer proposal.", ts, old["id"]),
                            )
                    _mark_overlapping_pending(
                        con,
                        draft_id,
                        keys,
                        ts,
                        reason="Superseded by a newer proposal.",
                        exclude_id=proposal_id,
                    )
                source_ids = proposal_raw.get("source_ids") or []
                con.execute(
                    """
                    INSERT INTO subject_draft_proposals (
                        id, draft_id, base_revision, section, field_key, topic_id,
                        value_json, base_value_json, summary, rationale, source_ids_json,
                        status, stale_reason, needs_review, review_reason,
                        user_value_json, accepted_value_json, created_at, resolved_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, NULL, NULL, ?, NULL)
                    """,
                    (
                        proposal_id,
                        draft_id,
                        stored_base_revision,
                        section,
                        field_key,
                        str(topic_id) if topic_id else None,
                        dump_json(value),
                        dump_json(base_snapshot),
                        str(proposal_raw.get("summary") or ""),
                        str(proposal_raw.get("rationale") or ""),
                        dump_json(list(source_ids) if isinstance(source_ids, list) else []),
                        status,
                        stale_reason,
                        ts,
                    ),
                )
                proposal_entry = {
                    "id": proposal_id,
                    "draft_id": draft_id,
                    "base_revision": stored_base_revision,
                    "section": section,
                    "field_key": field_key,
                    "topic_id": str(topic_id) if topic_id else None,
                    "value": value,
                    "summary": str(proposal_raw.get("summary") or ""),
                    "rationale": str(proposal_raw.get("rationale") or ""),
                    "source_ids": list(source_ids) if isinstance(source_ids, list) else [],
                    "status": status,
                    "stale_reason": stale_reason,
                    "needs_review": False,
                    "review_reason": None,
                    "user_value": None,
                    "accepted_value": None,
                    "created_at": ts,
                    "resolved_at": None,
                }
                created_proposal_id = proposal_id
            metadata = {
                "proposal_id": created_proposal_id,
                "base_revision": base_revision,
                "revision": current_revision,
                **(dict(model_metadata or {})),
            }
            _append_message_tx(con, draft_id, "assistant", message, metadata, ts)
            if continuation_id:
                completed = con.execute(
                    """
                    UPDATE subject_builder_continuations SET completed_at = ?
                    WHERE draft_id = ? AND proposal_id = ? AND completed_at IS NULL
                    """,
                    (ts, draft_id, continuation_id),
                )
                if not completed.rowcount:
                    raise ApiProblem(409, "CONTINUATION_NOT_PENDING", "This Builder continuation has already finished.")
            provider = provider_id or row["provider_id"]
            model = model_id or row["model_id"]
            con.execute(
                """
                UPDATE subject_drafts
                SET provider_id = ?, model_id = ?, updated_at = ?
                WHERE id = ?
                """,
                (provider, model, ts, draft_id),
            )
    state = load_draft_state(db_path, draft_id)
    assert state is not None
    proposal = None
    if created_proposal_id:
        proposal = next((p for p in state["proposals"] if p["id"] == created_proposal_id), None)
    return state, proposal


def _get_proposal_row(
    con: sqlite3.Connection,
    draft_id: str,
    proposal_id: str,
) -> sqlite3.Row:
    row = con.execute(
        "SELECT * FROM subject_draft_proposals WHERE draft_id = ? AND id = ?",
        (draft_id, proposal_id),
    ).fetchone()
    if row is None:
        raise ApiProblem(404, "PROPOSAL_NOT_FOUND", f"Proposal '{proposal_id}' not found.")
    return row


def _proposal_target_id(proposal: Mapping[str, Any]) -> str | None:
    section = str(proposal.get("section") or "").strip().lower()
    field_key = str(proposal.get("field_key") or "")
    if section == "topic" and field_key.startswith("topics."):
        return field_key[len("topics.") :]
    if section == "subtopic" and field_key.startswith("subtopics."):
        return field_key[len("subtopics.") :]
    return None


def _accepted_value_choice(
    proposal: Mapping[str, Any],
    value: Any,
    has_value: bool,
) -> tuple[Any, bool]:
    if has_value and value is not None:
        return value, True
    stored_user_value = proposal.get("user_value")
    if stored_user_value is not None:
        return stored_user_value, True
    return proposal.get("value"), False


def _proposal_value_keys(proposal: Mapping[str, Any], value: Any) -> set[str]:
    return _proposal_keys(
        str(proposal.get("section") or ""),
        value,
        field_key=str(proposal.get("field_key") or ""),
        topic_id=proposal.get("topic_id"),
    )


def _subtopic_content_signature(sub: Mapping[str, Any]) -> str:
    content = {
        key: value
        for key, value in sub.items()
        if key not in {"id", "owner_index", "order_index", "source_ids"}
    }
    return _canonical_json(content)


def _without_source_ids(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            str(key): _without_source_ids(item)
            for key, item in value.items()
            if key != "source_ids"
        }
    if isinstance(value, list):
        return [_without_source_ids(item) for item in value]
    return value


def _active_subtopic_map(doc: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    result: dict[str, Mapping[str, Any]] = {}
    for topic in doc.get("topics") or []:
        if not isinstance(topic, Mapping):
            continue
        for sub in topic.get("subtopics") or []:
            if not isinstance(sub, Mapping) or sub.get("archived"):
                continue
            sid = str(sub.get("id") or "").strip()
            if sid and sid not in result:
                result[sid] = sub
    return result


def _proposal_value_content_origins(proposal: Mapping[str, Any]) -> list[str]:
    origins: list[str] = []
    pid = str(proposal.get("id") or "").strip() or "?"
    origins.append(f"proposal:{pid}")
    value = proposal.get("accepted_value")
    if value is None:
        value = proposal.get("user_value")
    if value is None:
        value = proposal.get("value")
    items = value if isinstance(value, list) else [value]
    for item in items:
        if not isinstance(item, Mapping):
            continue
        for sub in item.get("subtopics") or []:
            if not isinstance(sub, Mapping):
                continue
            sub_id = str(sub.get("id") or "").strip()
            if sub_id and sub.get("source_ids"):
                origin = f"subtopic:{sub_id}"
                if origin not in origins:
                    origins.append(origin)
        if item.get("source_ids") and item.get("id") and "subtopics" not in item:
            # A standalone subtopic proposal value.
            sub_id = str(item.get("id") or "").strip()
            origin = f"subtopic:{sub_id}"
            if origin not in origins:
                origins.append(origin)
    return origins


def _replacement_id_is_valid(
    draft: Mapping[str, Any],
    proposals: Sequence[Mapping[str, Any]] | None,
    read_sources: Sequence[Mapping[str, Any]] | None,
    source_id: str,
    origins: Sequence[str],
) -> bool:
    sources_by_id = {
        str(src.get("id") or "").strip(): src
        for src in draft.get("sources") or []
        if isinstance(src, Mapping) and str(src.get("id") or "").strip()
    }
    source = sources_by_id.get(source_id)
    if source is None:
        return False
    record = usable_read_for_source(source, read_sources, draft)
    if record is None:
        return False
    return _replacement_supports_origins(draft, proposals, origins, source, record)


def _citation_removal_error(
    draft: Mapping[str, Any],
    proposals: Sequence[Mapping[str, Any]] | None,
    read_sources: Sequence[Mapping[str, Any]] | None,
    source_id: str,
    origin: str,
    origins: Sequence[str] | None = None,
    *,
    reason: str | None = None,
) -> dict[str, Any]:
    message = reason or (
        f"Citation '{source_id}' ({origin}) still supports unchanged content; change that "
        "content or explicitly review a specific read replacement instead of removing "
        "the citation without replacement."
    )
    error = field_error("UNREVIEWED_CITATION_REMOVAL", "proposal.citations", message)
    error["source_id"] = source_id
    error["origins"] = [origin]
    if reason:
        error["replacement_review_required"] = True
    error["read_replacements"] = read_replacement_candidates(
        draft,
        read_sources,
        exclude_source_id=source_id,
        origins=list(origins or [origin]),
        proposals=proposals,
    )
    return error


def _removal_transition_errors(
    old_ids: Sequence[str],
    new_ids: Sequence[str],
    *,
    content_changed: bool,
    error_origin: str,
    support_origins: Sequence[str],
    draft: Mapping[str, Any],
    proposals: Sequence[Mapping[str, Any]] | None,
    read_sources: Sequence[Mapping[str, Any]] | None,
) -> list[dict[str, Any]]:
    old_clean = _clean_source_ids(old_ids)
    new_clean = _clean_source_ids(new_ids)
    old_set = set(old_clean)
    new_set = set(new_clean)
    removed = [sid for sid in old_clean if sid not in new_set]
    if not removed:
        return []
    replacement_ids = [sid for sid in new_clean if sid not in old_set]
    invalid_replacements = [
        sid
        for sid in replacement_ids
        if not _replacement_id_is_valid(
            draft, proposals, read_sources, sid, support_origins
        )
    ]
    if content_changed:
        if not invalid_replacements:
            return []
        bad = invalid_replacements[0]
        return [
            _citation_removal_error(
                draft,
                proposals,
                read_sources,
                removed[0],
                error_origin,
                support_origins,
                reason=(
                    f"Replacement citation '{bad}' is not a relevant Read Source that supports "
                    f"the cited content for '{removed[0]}' ({error_origin}); review a supporting "
                    "read replacement instead."
                ),
            )
        ]
    if new_clean and all(
        _replacement_id_is_valid(draft, proposals, read_sources, sid, support_origins)
        for sid in new_clean
    ):
        return []
    return [
        _citation_removal_error(
            draft,
            proposals,
            read_sources,
            sid,
            error_origin,
            support_origins,
        )
        for sid in removed
    ]


def _unread_citation_errors(
    doc: Mapping[str, Any],
    proposals: Sequence[Mapping[str, Any]] | None,
    read_sources: Sequence[Mapping[str, Any]] | None,
) -> list[dict[str, Any]]:
    errors: list[dict[str, Any]] = []
    origins = active_citation_origins(doc, proposals)
    sources_by_id = {
        str(src.get("id") or "").strip(): src
        for src in doc.get("sources") or []
        if isinstance(src, Mapping) and str(src.get("id") or "").strip()
    }
    for sid, where in origins.items():
        src = sources_by_id.get(sid)
        if src is None:
            message = (
                f"Cited source '{sid}' ({', '.join(where)}) is not present in the current draft sources."
            )
            error: dict[str, Any] = field_error(
                "MISSING_CITATION_SOURCE", "proposal.citations", message
            )
            error["source_id"] = sid
            error["origins"] = list(where)
            errors.append(error)
            continue
        if usable_read_for_source(src, read_sources, doc) is not None:
            continue
        replacements = read_replacement_candidates(
            doc,
            read_sources,
            exclude_source_id=sid,
            origins=where,
            proposals=proposals,
        )
        replacement_text = (
            " Specific read replacements available for explicit review: "
            + ", ".join(
                f"{item['source_id']} ({item['title']})" for item in replacements
            )
            + "."
            if replacements
            else " No relevant supporting read replacement is available; read this source or correct the citation first."
        )
        message = (
            f"Cited source '{sid}' ({', '.join(where)}) is not backed by a relevant Read "
            "Source." + replacement_text
        )
        error = field_error("UNREAD_CITATION", "proposal.citations", message)
        error["source_id"] = sid
        error["origins"] = list(where)
        error["read_replacements"] = replacements
        errors.append(error)
    return errors


def _subtopic_content(sub: Mapping[str, Any]) -> str:
    return _content_text(
        {
            "title": sub.get("title"),
            "description": sub.get("description"),
            "outcomes": sub.get("outcomes"),
        }
    )


def _draft_citation_removal_errors(
    old_doc: Mapping[str, Any],
    new_doc: Mapping[str, Any],
    read_sources: Sequence[Mapping[str, Any]] | None,
) -> list[dict[str, Any]]:
    errors: list[dict[str, Any]] = []
    old_subs = _active_subtopic_map(old_doc)
    new_subs = _active_subtopic_map(new_doc)
    for sid, old_sub in old_subs.items():
        new_sub = new_subs.get(sid)
        if new_sub is None:
            continue
        old_ids = _clean_source_ids(old_sub.get("source_ids") or [])
        new_ids = _clean_source_ids(new_sub.get("source_ids") or [])
        removed = [item for item in old_ids if item not in set(new_ids)]
        if not removed:
            continue
        content_changed = _subtopic_content_signature(old_sub) != _subtopic_content_signature(
            new_sub
        )
        origins = [f"subtopic:{sid}"]
        errors.extend(
            _removal_transition_errors(
                old_ids,
                new_ids,
                content_changed=content_changed,
                error_origin=f"subtopic:{sid}",
                support_origins=origins,
                draft=new_doc,
                proposals=None,
                read_sources=read_sources,
            )
        )
    return errors


def _original_proposal_citation_ids(proposal: Mapping[str, Any]) -> list[str]:
    ordered: list[str] = []
    seen: set[str] = set()
    for sid in [
        *_clean_source_ids(proposal.get("source_ids") or []),
        *_value_cited_source_ids(proposal.get("value")),
    ]:
        if sid not in seen:
            seen.add(sid)
            ordered.append(sid)
    return ordered


def _citation_removal_errors(
    old_doc: Mapping[str, Any],
    new_doc: Mapping[str, Any],
    old_accepted_proposals: Sequence[Mapping[str, Any]],
    candidate_proposal: Mapping[str, Any],
    read_sources: Sequence[Mapping[str, Any]] | None,
    *,
    support_proposals: Sequence[Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    errors = _draft_citation_removal_errors(old_doc, new_doc, read_sources)
    candidate_accepted = (
        candidate_proposal.get("accepted_value")
        if candidate_proposal.get("accepted_value") is not None
        else candidate_proposal.get("value")
    )
    candidate_effective = proposal_effective_citation_ids(candidate_proposal)
    candidate_origins = _proposal_value_content_origins(candidate_proposal)
    proposals_for_support = list(support_proposals or [])
    if candidate_proposal not in proposals_for_support:
        proposals_for_support.append(candidate_proposal)
    candidate_pid = str(candidate_proposal.get("id") or "?")

    # Pending original citations cannot be silently removed just because the
    # accepted edit omits them; content must change or a reviewed replacement
    # must support the resulting content.
    original_pending_ids = _original_proposal_citation_ids(candidate_proposal)
    if original_pending_ids:
        content_changed = _without_source_ids(
            candidate_proposal.get("value")
        ) != _without_source_ids(candidate_accepted)
        errors.extend(
            _removal_transition_errors(
                original_pending_ids,
                candidate_effective,
                content_changed=content_changed,
                error_origin=f"proposal:{candidate_pid}",
                support_origins=candidate_origins,
                draft=new_doc,
                proposals=proposals_for_support,
                read_sources=read_sources,
            )
        )

    candidate_keys = _proposal_value_keys(candidate_proposal, candidate_accepted)
    for old_proposal in old_accepted_proposals:
        old_value = (
            old_proposal.get("accepted_value")
            if old_proposal.get("accepted_value") is not None
            else old_proposal.get("value")
        )
        if not _keys_overlap(
            _proposal_value_keys(old_proposal, old_value), candidate_keys
        ):
            continue
        old_ids = proposal_effective_citation_ids(old_proposal)
        removed_old = [sid for sid in old_ids if sid not in set(candidate_effective)]
        if not removed_old:
            continue
        content_changed = _without_source_ids(old_value) != _without_source_ids(
            candidate_accepted
        )
        origin = f"proposal:{old_proposal.get('id') or '?'}"
        errors.extend(
            _removal_transition_errors(
                old_ids,
                candidate_effective,
                content_changed=content_changed,
                error_origin=origin,
                support_origins=candidate_origins,
                draft=new_doc,
                proposals=proposals_for_support,
                read_sources=read_sources,
            )
        )
    return errors


def _acceptance_citation_errors(
    old_doc: Mapping[str, Any],
    new_doc: Mapping[str, Any],
    old_accepted_proposals: Sequence[Mapping[str, Any]],
    candidate: Mapping[str, Any],
    read_sources: Sequence[Mapping[str, Any]] | None,
) -> list[dict[str, Any]]:
    candidate_proposals = candidate["candidate_proposals"]
    synthetic = candidate["synthetic_proposal"]
    errors = _unread_citation_errors(
        new_doc,
        candidate_proposals,
        read_sources,
    )
    errors.extend(
        _citation_removal_errors(
            old_doc,
            new_doc,
            old_accepted_proposals,
            synthetic,
            read_sources,
            support_proposals=candidate_proposals,
        )
    )
    return errors


def _candidate_acceptance(
    old_doc: Mapping[str, Any],
    proposal: Mapping[str, Any],
    all_proposals: Sequence[Mapping[str, Any]],
    accepted_value: Any,
    user_edited: bool,
    *,
    source_ids: Sequence[str] | None = None,
    has_source_ids: bool = False,
) -> dict[str, Any]:
    target_id = _proposal_target_id(proposal)
    new_doc, changed_keys = apply_section_value(
        json.loads(json.dumps(old_doc)),
        str(proposal.get("section") or ""),
        accepted_value,
        topic_id=str(proposal["topic_id"]) if proposal.get("topic_id") else None,
        target_id=target_id,
    )
    keys = _proposal_value_keys(proposal, accepted_value)
    original_keys = _proposal_value_keys(proposal, proposal.get("value"))
    check_keys = keys | original_keys
    superseded: list[Mapping[str, Any]] = []
    active: list[Mapping[str, Any]] = []
    for item in all_proposals:
        if not isinstance(item, Mapping):
            continue
        if item.get("id") == proposal.get("id"):
            continue
        if str(item.get("status") or "") != "accepted":
            continue
        item_value = (
            item.get("accepted_value")
            if item.get("accepted_value") is not None
            else item.get("value")
        )
        if _keys_overlap(_proposal_value_keys(item, item_value), check_keys):
            superseded.append(item)
            continue
        active.append(item)
    synthetic = {
        **dict(proposal),
        "status": "accepted",
        "accepted_value": accepted_value,
        "user_value": accepted_value if user_edited else proposal.get("user_value"),
    }
    if has_source_ids:
        synthetic["reviewed_source_ids"] = _clean_source_ids(source_ids or [])
    elif proposal.get("reviewed_source_ids") is not None:
        synthetic["reviewed_source_ids"] = _clean_source_ids(
            proposal.get("reviewed_source_ids") or []
        )
    synthetic["effective_source_ids"] = proposal_effective_citation_ids(synthetic)
    active.append(synthetic)
    return {
        "new_doc": new_doc,
        "changed_keys": changed_keys,
        "check_keys": check_keys,
        "candidate_proposals": active,
        "superseded_accepted": superseded,
        "synthetic_proposal": synthetic,
    }


def _merge_read_result_into_doc_research(
    doc: Mapping[str, Any],
    research: Mapping[str, Any],
    read_result: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    inbound_reads = relevant_read_sources(
        read_result.get("read_sources") or [], doc
    )
    merged_reads = dedupe_read_sources(
        [
            *(research.get("read_sources") or []),
            *inbound_reads,
        ]
    )
    new_doc = json.loads(json.dumps(doc))
    new_doc["sources"] = _merge_draft_sources(
        list(new_doc.get("sources") or []),
        [],
        read_sources=merged_reads,
    )
    new_research = {
        **dict(research),
        "read_sources": merged_reads,
        "grounding_ready": bool(merged_reads),
    }
    if read_result.get("search_errors"):
        new_research["search_errors"] = [
            *(research.get("search_errors") or []),
            *list(read_result.get("search_errors") or []),
        ]
    return new_doc, new_research


def _proposal_acceptance_stale(
    proposal: Mapping[str, Any],
    proposal_row: sqlite3.Row,
    old_doc: Mapping[str, Any],
    accepted_value: Any,
    current_revision: int,
) -> tuple[bool, set[str]]:
    keys = _proposal_keys(
        proposal["section"],
        accepted_value,
        field_key=proposal["field_key"],
        topic_id=proposal["topic_id"],
    )
    original_keys = _proposal_keys(
        proposal["section"],
        proposal["value"],
        field_key=proposal["field_key"],
        topic_id=proposal["topic_id"],
    )
    check_keys = keys | original_keys
    raw_base_snapshot = load_json(proposal_row["base_value_json"], {})
    base_snapshot = (
        dict(raw_base_snapshot)
        if isinstance(raw_base_snapshot, Mapping)
        else {}
    )
    for key in check_keys:
        base_snapshot.setdefault(key, None)
    current_snapshot = _snapshot_for_keys(old_doc, check_keys)
    stale = proposal["base_revision"] < current_revision and _canonical_json(
        base_snapshot
    ) != _canonical_json(current_snapshot)
    return stale, check_keys


def unread_citations_for_acceptance(
    db_path: Path,
    draft_id: str,
    proposal_id: str,
    *,
    expected_revision: int | None = None,
    value: Any = None,
    has_value: bool = False,
    source_ids: Sequence[str] | None = None,
    has_source_ids: bool = False,
) -> list[dict[str, Any]]:
    """Return unread http(s) citation sources a real pre-acceptance read can resolve.

    Non-fetch acceptance failures (revision/status mismatches, stale proposals,
    invalid values, unreviewed removals, or unsupported replacements) return no
    sources so external reads never run for an acceptance that cannot proceed.
    """
    with closing(connect_db(db_path)) as con:
        draft_row = _fetch_draft_row(con, draft_id)
        if draft_row is None or draft_row["status"] not in {"draft", "editing"}:
            return []
        current_revision = int(draft_row["revision"])
        if expected_revision is not None and expected_revision != current_revision:
            return []
        proposal_row = con.execute(
            "SELECT * FROM subject_draft_proposals WHERE draft_id = ? AND id = ?",
            (draft_id, proposal_id),
        ).fetchone()
        if proposal_row is None:
            return []
        proposal = _row_to_proposal(proposal_row)
        if proposal["status"] != "pending":
            return []
        old_doc = _load_draft_document(draft_row)
        research = load_json(draft_row["research_json"], {})
        if not isinstance(research, dict):
            research = {}
        read_sources = relevant_read_sources(
            research.get("read_sources") or [], old_doc
        )
        accepted_value, user_edited = _accepted_value_choice(
            proposal, value, has_value
        )
        stale, _ = _proposal_acceptance_stale(
            proposal, proposal_row, old_doc, accepted_value, current_revision
        )
        if stale:
            return []
        try:
            _validate_proposal_value_for_draft(
                con,
                old_doc,
                proposal,
                accepted_value,
                subject_id=None,
                lock_subject_id=None,
                action_label="acceptance",
            )
        except ValidationFailure:
            return []
        all_proposals = [
            _row_to_proposal(row)
            for row in con.execute(
                "SELECT * FROM subject_draft_proposals WHERE draft_id = ? ORDER BY rowid ASC",
                (draft_id,),
            ).fetchall()
        ]
        old_accepted = [
            item for item in all_proposals if item.get("status") == "accepted"
        ]
        try:
            candidate = _candidate_acceptance(
                old_doc,
                proposal,
                all_proposals,
                accepted_value,
                user_edited,
                source_ids=source_ids,
                has_source_ids=has_source_ids,
            )
        except ApiProblem:
            return []
        new_doc = candidate["new_doc"]
        research_for_accept = _research_after_draft_change(
            research, old_doc, new_doc
        )
        if scope_signature(old_doc) != scope_signature(new_doc):
            new_doc["sources"] = _merge_draft_sources(
                new_doc.get("sources") or [],
                [],
                read_sources=research_for_accept.get("read_sources") or [],
            )
        errors = _acceptance_citation_errors(
            old_doc,
            new_doc,
            old_accepted,
            candidate,
            research_for_accept.get("read_sources") or [],
        )
        if any(error.get("code") != "UNREAD_CITATION" for error in errors):
            return []
        sources_by_id = {
            str(src.get("id") or "").strip(): dict(src)
            for src in new_doc.get("sources") or []
            if isinstance(src, Mapping) and str(src.get("id") or "").strip()
        }
        unread: list[dict[str, Any]] = []
        seen: set[str] = set()
        for error in errors:
            if error.get("code") != "UNREAD_CITATION":
                continue
            sid = str(error.get("source_id") or "").strip()
            src = sources_by_id.get(sid)
            url = str((src or {}).get("url") or "").strip()
            if src is None or not url.startswith(("http://", "https://")):
                continue
            if sid in seen:
                continue
            seen.add(sid)
            unread.append(src)
        return unread


def _validate_proposal_value_for_draft(
    con: sqlite3.Connection,
    current_doc: Mapping[str, Any],
    proposal: Mapping[str, Any],
    value: Any,
    *,
    subject_id: str | None,
    lock_subject_id: str | None,
    action_label: str,
) -> None:
    synthetic = {
        "section": proposal.get("section"),
        "value": value,
        "field_key": proposal.get("field_key") or "",
        "topic_id": proposal.get("topic_id"),
        "target_id": _proposal_target_id(proposal),
    }
    errors = validate_proposal_against_draft(
        synthetic,
        current_doc,
        subject_id=subject_id,
        lock_subject_id=lock_subject_id,
        con=con,
    )
    if errors:
        message = (
            f"Proposal {action_label} does not validate against the current draft: "
            + "; ".join(str(err.get("message") or "Invalid proposal value.") for err in errors)
        )
        raise ValidationFailure("PROPOSAL_VALIDATION_ERROR", message, errors)


def resolve_proposal(
    db_path: Path,
    draft_id: str,
    proposal_id: str,
    *,
    decision: str,
    expected_revision: int | None = None,
    value: Any = None,
    has_value: bool = False,
    source_ids: Sequence[str] | None = None,
    has_source_ids: bool = False,
    read_result: Mapping[str, Any] | None = None,
    continuation_request: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Accept, edit, or decline one proposal against the latest draft revision."""
    decision_clean = decision.strip().lower()
    if decision_clean in {"approve", "approved"}:
        decision_clean = "accept"
    elif decision_clean in {"reject", "rejected"}:
        decision_clean = "decline"
    if decision_clean not in {"accept", "decline", "edit", "request_changes"}:
        raise ApiProblem(400, "INVALID_DECISION", f"Unsupported proposal decision '{decision}'.")
    ts = utc_now_iso()
    stale_accept = False
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute("BEGIN IMMEDIATE")
            draft_row = _fetch_draft_row(con, draft_id)
            if draft_row is None:
                raise ApiProblem(404, "DRAFT_NOT_FOUND", f"Subject Draft '{draft_id}' not found.")
            if draft_row["status"] not in {"draft", "editing"}:
                raise ApiProblem(409, "DRAFT_NOT_EDITABLE", "This Subject Draft is no longer editable.")
            research = load_json(draft_row["research_json"], {})
            if not isinstance(research, dict):
                research = {}
            edit_meta = (
                research.get("edit")
                if isinstance(research.get("edit"), Mapping)
                else None
            )
            is_edit = bool(edit_meta) or draft_row["status"] == "editing"
            subject_id = (
                str(edit_meta.get("subject_id") or draft_row["created_subject_id"] or "")
                if edit_meta
                else None
            )
            lock_subject_id = subject_id if is_edit and subject_id else None
            proposal_row = _get_proposal_row(con, draft_id, proposal_id)
            proposal = _row_to_proposal(proposal_row)
            old_doc = _load_draft_document(draft_row)
            current_revision = int(draft_row["revision"])
            if continuation_request is not None:
                request_json = _canonical_json(continuation_request)
                existing = con.execute(
                    "SELECT request_json FROM subject_builder_continuations WHERE proposal_id = ?",
                    (proposal_id,),
                ).fetchone()
                if existing is not None:
                    if existing["request_json"] != request_json:
                        raise ApiProblem(409, "DECISION_ALREADY_RECORDED", "A different decision was already recorded.")
                    state = load_draft_state(db_path, draft_id)
                    assert state is not None
                    return state
                if proposal["proposal_revision"] != continuation_request["proposal_revision"]:
                    raise ApiProblem(409, "PROPOSAL_REVISION_CONFLICT", "The proposal was edited; review the latest value.")
                if proposal["status"] not in {"pending", "stale"}:
                    raise ApiProblem(409, "PROPOSAL_NOT_PENDING", "This proposal has already been resolved.")
                if pending_builder_continuation(con, draft_id):
                    raise ApiProblem(409, "CONTINUATION_PENDING", "Resume the previous Builder decision first.")
                before = load_draft_state(db_path, draft_id)
                assert before is not None
            if expected_revision is not None and expected_revision != current_revision:
                raise ApiProblem(
                    409,
                    "DRAFT_REVISION_CONFLICT",
                    f"Subject Draft '{draft_id}' is at revision {current_revision}; reload before resolving proposals.",
                )
            if decision_clean == "edit":
                if proposal["status"] != "pending":
                    raise ApiProblem(409, "PROPOSAL_NOT_PENDING", "Only pending proposals can be edited.")
                if has_value or not has_source_ids:
                    proposed_edit_value = value
                    _validate_proposal_value_for_draft(
                        con,
                        old_doc,
                        proposal,
                        proposed_edit_value,
                        subject_id=subject_id,
                        lock_subject_id=lock_subject_id,
                        action_label="edit",
                    )
                    con.execute(
                        """
                        UPDATE subject_draft_proposals
                        SET user_value_json = ?
                        WHERE id = ?
                        """,
                        (dump_json(proposed_edit_value), proposal_id),
                    )
                if has_source_ids:
                    reviewed = _clean_source_ids(source_ids or [])
                    con.execute(
                        """
                        UPDATE subject_draft_proposals
                        SET reviewed_source_ids_json = ?
                        WHERE id = ?
                        """,
                        (dump_json(reviewed), proposal_id),
                    )
                con.execute(
                    """
                    UPDATE subject_draft_proposals SET proposal_revision = proposal_revision + 1
                    WHERE id = ?
                    """,
                    (proposal_id,),
                )
                produced_state = True
            else:
                produced_state = False
                if proposal["status"] == "stale" and decision_clean == "accept":
                    raise ApiProblem(
                        409,
                        "PROPOSAL_STALE",
                        "This proposal is stale because the draft changed. Review the latest draft or regenerate it.",
                    )
                if proposal["status"] == "accepted" and decision_clean == "accept":
                    produced_state = True
                elif proposal["status"] == "declined" and decision_clean == "decline":
                    produced_state = True
                elif proposal["status"] != "pending":
                    raise ApiProblem(
                        409,
                        "PROPOSAL_NOT_PENDING",
                        f"Proposal '{proposal_id}' is {proposal['status']} and cannot be {decision_clean}ed.",
                    )
                elif decision_clean in {"decline", "request_changes"}:
                    con.execute(
                        """
                        UPDATE subject_draft_proposals
                        SET status = ?, resolved_at = ?, decision_revision = ?
                        WHERE id = ?
                        """,
                        ("declined" if decision_clean == "decline" else "changes_requested",
                         ts, current_revision, proposal_id),
                    )
                    produced_state = True
                else:
                    accepted_value, user_edited = _accepted_value_choice(
                        proposal, value, has_value
                    )
                    stale_accept, check_keys = _proposal_acceptance_stale(
                        proposal,
                        proposal_row,
                        old_doc,
                        accepted_value,
                        current_revision,
                    )
                    if stale_accept:
                        con.execute(
                            """
                            UPDATE subject_draft_proposals
                            SET status = 'stale', stale_reason = ?, resolved_at = ?
                            WHERE id = ?
                            """,
                            (
                                "Draft changed after this proposal was generated; review the latest draft or regenerate.",
                                ts,
                                proposal_id,
                            ),
                        )
                    else:
                        _validate_proposal_value_for_draft(
                            con,
                            old_doc,
                            proposal,
                            accepted_value,
                            subject_id=subject_id,
                            lock_subject_id=lock_subject_id,
                            action_label="acceptance",
                        )
                        old_research = dict(research)
                        new_revision = current_revision + 1
                        if is_edit:
                            candidate_proposal = {**proposal, "accepted_value": accepted_value}
                            if has_source_ids:
                                candidate_proposal["reviewed_source_ids"] = _clean_source_ids(source_ids or [])
                            evidence_errors = recommendation_evidence_errors(
                                candidate_proposal, old_doc, old_research, require_reads=True,
                                require_citations=(
                                    continuation_request is not None or
                                    _without_source_ids(accepted_value) == _without_source_ids(proposal["value"])
                                ),
                            )
                            if evidence_errors:
                                raise ValidationFailure(
                                    "PROPOSAL_CITATIONS_UNREVIEWED",
                                    evidence_errors[0]["message"], evidence_errors, status_code=409,
                                )
                            target_id = _proposal_target_id(proposal)
                            new_doc, changed_keys = apply_section_value(
                                old_doc,
                                proposal["section"],
                                accepted_value,
                                topic_id=proposal["topic_id"],
                                target_id=target_id,
                            )
                            updated_research = _legacy_research_after_draft_change(
                                old_research,
                                changed_keys,
                                old_doc=old_doc,
                                new_doc=new_doc,
                            )
                            con.execute(
                                """
                                UPDATE subject_drafts
                                SET draft_json = ?, research_json = ?, revision = ?, updated_at = ?
                                WHERE id = ?
                                """,
                                (
                                    dump_json(new_doc),
                                    dump_json(updated_research),
                                    new_revision,
                                    ts,
                                    draft_id,
                                ),
                            )
                            con.execute(
                                """
                                UPDATE subject_draft_proposals
                                SET status = 'accepted', accepted_value_json = ?, needs_review = 0,
                                    review_reason = NULL, resolved_at = ?, stale_reason = NULL,
                                    user_value_json = ?, decision_revision = ?, reviewed_source_ids_json = ?
                                WHERE id = ?
                                """,
                                (
                                    dump_json(accepted_value),
                                    ts,
                                    dump_json(accepted_value) if user_edited else None,
                                    current_revision,
                                    dump_json(candidate_proposal["reviewed_source_ids"])
                                    if candidate_proposal["reviewed_source_ids"] is not None else None,
                                    proposal_id,
                                ),
                            )
                            _mark_overlapping_pending(
                                con,
                                draft_id,
                                check_keys,
                                ts,
                                reason="A related proposal was accepted; review the latest draft or regenerate.",
                                exclude_id=proposal_id,
                            )
                            _mark_overlapping_accepted(
                                con, draft_id, check_keys, ts,
                                reason="Superseded by a newer accepted recommendation.",
                                exclude_id=proposal_id,
                            )
                            _mark_dependents_for_review(con, draft_id, changed_keys, ts)
                            produced_state = True
                        else:
                            working_doc = old_doc
                            working_research = old_research
                            if read_result is not None:
                                working_doc, working_research = (
                                    _merge_read_result_into_doc_research(
                                        old_doc, old_research, read_result
                                    )
                                )
                            all_proposals = [
                                _row_to_proposal(row)
                                for row in con.execute(
                                    "SELECT * FROM subject_draft_proposals WHERE draft_id = ? ORDER BY rowid ASC",
                                    (draft_id,),
                                ).fetchall()
                            ]
                            old_accepted = [
                                item
                                for item in all_proposals
                                if item.get("status") == "accepted"
                            ]
                            candidate = _candidate_acceptance(
                                working_doc,
                                proposal,
                                all_proposals,
                                accepted_value,
                                user_edited,
                                source_ids=source_ids,
                                has_source_ids=has_source_ids,
                            )
                            new_doc = candidate["new_doc"]
                            check_keys = candidate["check_keys"]
                            scope_changed = scope_signature(working_doc) != scope_signature(
                                new_doc
                            )
                            updated_research = _research_after_draft_change(
                                working_research, working_doc, new_doc
                            )
                            updated_read_sources = (
                                updated_research.get("read_sources") or []
                            )
                            if scope_changed:
                                new_doc["sources"] = _merge_draft_sources(
                                    new_doc.get("sources") or [],
                                    [],
                                    read_sources=updated_read_sources,
                                )
                            else:
                                new_doc["sources"] = _sync_draft_source_reads(
                                    new_doc.get("sources") or [],
                                    updated_read_sources,
                                )
                            changed_keys = _diff_draft_keys(old_doc, new_doc)
                            citation_errors = _acceptance_citation_errors(
                                old_doc,
                                new_doc,
                                old_accepted,
                                candidate,
                                updated_read_sources,
                            )
                            citation_errors.extend(recommendation_evidence_errors(
                                candidate["synthetic_proposal"], working_doc, working_research,
                                require_reads=(
                                    continuation_request is not None or
                                    isinstance(working_research.get("scope_signature"), str)
                                    and working_research["scope_signature"] != scope_signature(working_doc)
                                ),
                                require_citations=(
                                    continuation_request is not None or
                                    _without_source_ids(accepted_value) == _without_source_ids(proposal["value"])
                                ),
                            ))
                            if citation_errors:
                                message = (
                                    "Proposal acceptance requires successfully read citations for the "
                                    "current draft: "
                                    + "; ".join(
                                        str(err.get("message") or "Unread citation.")
                                        for err in citation_errors
                                    )
                                )
                                raise ValidationFailure(
                                    "PROPOSAL_CITATIONS_UNREVIEWED",
                                    message,
                                    citation_errors,
                                    status_code=409,
                                )
                            con.execute(
                                """
                                UPDATE subject_drafts
                                SET draft_json = ?, research_json = ?, revision = ?, updated_at = ?
                                WHERE id = ?
                                """,
                                (
                                    dump_json(new_doc),
                                    dump_json(updated_research),
                                    new_revision,
                                    ts,
                                    draft_id,
                                ),
                            )
                            reviewed_stored = proposal.get("reviewed_source_ids")
                            if has_source_ids:
                                reviewed_stored = _clean_source_ids(source_ids or [])
                            con.execute(
                                """
                                UPDATE subject_draft_proposals
                                SET status = 'accepted', accepted_value_json = ?, needs_review = 0,
                                    review_reason = NULL, resolved_at = ?, stale_reason = NULL,
                                    user_value_json = ?, reviewed_source_ids_json = ?, decision_revision = ?
                                WHERE id = ?
                                """,
                                (
                                    dump_json(accepted_value),
                                    ts,
                                    dump_json(accepted_value) if user_edited else None,
                                    dump_json(reviewed_stored)
                                    if reviewed_stored is not None
                                    else None,
                                    current_revision,
                                    proposal_id,
                                ),
                            )
                            _mark_overlapping_pending(
                                con,
                                draft_id,
                                check_keys,
                                ts,
                                reason="A related proposal was accepted; review the latest draft or regenerate.",
                                exclude_id=proposal_id,
                            )
                            _mark_overlapping_accepted(
                                con,
                                draft_id,
                                check_keys,
                                ts,
                                reason="Superseded by a newer accepted recommendation.",
                                exclude_id=proposal_id,
                            )
                            _mark_dependents_for_review(con, draft_id, changed_keys, ts)
                            produced_state = True
            if continuation_request is not None and produced_state:
                progress = before["progress"] or {}
                outcome = {
                    "decision": decision_clean,
                    "proposal_id": proposal_id,
                    "proposal_revision": proposal["proposal_revision"],
                    "section": proposal["section"],
                    "summary": proposal["summary"][:500],
                    "feedback": continuation_request.get("feedback") or "",
                    "objective": progress.get("objective"),
                    "remaining_tasks": [
                        task["id"] for task in progress.get("tasks", [])
                        if task["required"] and task["status"] != "completed"
                        and (decision_clean != "accept" or task["id"] != "review")
                    ],
                }
                con.execute(
                    """
                    INSERT INTO subject_builder_continuations (proposal_id, draft_id, request_json, outcome_json)
                    VALUES (?, ?, ?, ?)
                    """,
                    (proposal_id, draft_id, request_json, dump_json(outcome)),
                )
    if stale_accept:
        raise ApiProblem(
            409,
            "PROPOSAL_STALE",
            "This proposal is stale because the draft changed. Review the latest draft or regenerate it.",
        )
    state = load_draft_state(db_path, draft_id)
    assert state is not None
    return state


def build_creation_handoff(
    state: Mapping[str, Any],
    *,
    created_subject_id: str,
    now_iso: str | None = None,
) -> dict[str, Any]:
    """Build a concise handoff for the edit Builder without inventing rationale."""
    ts = now_iso or utc_now_iso()
    draft = state.get("draft") or {}
    subject = draft.get("subject") or {}
    read_by_id, read_by_url = read_provenance_maps(state.get("read_sources") or [])
    draft_sources = {
        str(item.get("id") or "").strip(): item
        for item in (draft.get("sources") or [])
        if isinstance(item, Mapping) and item.get("id")
    }
    accepted: list[dict[str, Any]] = []
    for proposal in state.get("proposals") or []:
        if not isinstance(proposal, Mapping) or proposal.get("status") != "accepted":
            continue
        value = proposal.get("accepted_value")
        if value is None:
            value = proposal.get("value")
        provenance: list[dict[str, Any]] = []
        effective_ids = proposal_effective_citation_ids(proposal)
        for sid in effective_ids:
            sid_str = str(sid).strip()
            if not sid_str:
                continue
            src = draft_sources.get(sid_str) or read_by_id.get(sid_str)
            if not src:
                continue
            read_info = read_record_for_source(src, read_by_id, read_by_url)
            entry: dict[str, Any] = {
                "id": sid_str,
                "title": src.get("title") or (read_info or {}).get("title") or sid_str,
                "url": src.get("url") or (read_info or {}).get("url"),
                "read": bool(read_info),
            }
            excerpt = (read_info or {}).get("excerpt")
            if isinstance(excerpt, str) and excerpt.strip():
                entry["excerpt"] = excerpt.strip()[:500]
            provenance.append(entry)
        item: dict[str, Any] = {
            "section": proposal.get("section"),
            "field_key": proposal.get("field_key") or None,
            "summary": proposal.get("summary") or "",
            "accepted_value": value,
            "source_ids": effective_ids,
            "source_provenance": provenance,
        }
        rationale = str(proposal.get("rationale") or "").strip()
        if rationale:
            item["rationale"] = rationale
        if proposal.get("needs_review"):
            item["needs_review"] = True
        accepted.append(item)

    handoff_sources: list[dict[str, Any]] = []
    for src in draft.get("sources") or []:
        if not isinstance(src, Mapping):
            continue
        read_info = read_record_for_source(src, read_by_id, read_by_url)
        handoff_sources.append(
            {
                "id": src.get("id"),
                "title": src.get("title"),
                "url": src.get("url"),
                "read": bool(read_info),
                "authority_type": src.get("authority_type"),
                "evidence_quality": src.get("evidence_quality"),
            }
        )
    return {
        "draft_id": state.get("draft_id") or state.get("id"),
        "subject_id": created_subject_id,
        "created_at": ts,
        "goal": subject.get("goal"),
        "cadence": subject.get("cadence"),
        "milestones": [
            {
                "id": m.get("id"),
                "label": m.get("label"),
                "default_level": m.get("default_level"),
            }
            for m in (subject.get("milestones") or [])
            if isinstance(m, Mapping)
        ],
        "topics": [
            {
                "id": topic.get("id"),
                "title": topic.get("title"),
                "subtopic_ids": [
                    sub.get("id")
                    for sub in (topic.get("subtopics") or [])
                    if isinstance(sub, Mapping)
                ],
            }
            for topic in (draft.get("topics") or [])
            if isinstance(topic, Mapping)
        ],
        "accepted_recommendations": accepted,
        "sources": handoff_sources,
    }


def _subject_response_for_id(con: sqlite3.Connection, subject_id: str, now_iso: str) -> Any:
    row = con.execute("SELECT * FROM subjects WHERE id = ?", (subject_id,)).fetchone()
    if row is None:
        raise ApiProblem(404, "SUBJECT_NOT_FOUND", f"Subject '{subject_id}' not found.")
    stats = _compute_stats_map(con, now_iso, subject_id=subject_id).get(subject_id)
    from app.schemas import SubjectStats

    return _build_subject_response(row, stats or SubjectStats())


def _creation_unmet_requirements(
    doc: Mapping[str, Any],
    proposals: Sequence[Mapping[str, Any]] | None,
    research: Mapping[str, Any],
) -> list[dict[str, Any]]:
    requirements: list[dict[str, Any]] = []
    stored_sig = research.get("scope_signature")
    current_sig = scope_signature(doc)
    keyed_reasons: list[str] = []
    keyed_messages: list[str] = []
    if not isinstance(stored_sig, str) or stored_sig != current_sig:
        keyed_reasons.append("stale_scope")
        keyed_messages.append(
            "Source grounding is stale for the current Subject scope; rerun research "
            "with keyed web search."
        )
    if not bool(research.get("search_primary_ok")):
        keyed_reasons.append("keyed_search_not_succeeded")
        keyed_messages.append(
            "AI creation requires a successful keyed web search for the current Subject scope; "
            "configure a search provider in Settings and rerun research."
        )
    if keyed_messages:
        requirements.append(
            {
                "code": "KEYED_SEARCH_REQUIRED",
                "requirement": "keyed_search",
                "reasons": keyed_reasons,
                "message": " ".join(keyed_messages),
            }
        )

    raw_read_sources = research.get("read_sources")
    read_sources = raw_read_sources if isinstance(raw_read_sources, list) else []
    relevant_reads = relevant_read_sources(read_sources, doc)
    sources = [src for src in (doc.get("sources") or []) if isinstance(src, Mapping)]
    usable_matches = 0
    read_reasons: list[str] = []
    read_messages: list[str] = []
    for src in sources:
        sid = str(src.get("id") or "").strip()
        usable = usable_read_for_source(src, read_sources, doc)
        if usable is not None:
            usable_matches += 1
        if bool(src.get("read")) and usable is None:
            read_reasons.append("unverified_read_flag")
            read_messages.append(
                f"Source '{sid or src.get('url') or '?'}' is marked read without matching relevant read provenance."
            )
    if usable_matches == 0:
        if not read_sources:
            read_reasons.append("no_read_sources")
            read_messages.append("No successfully read source material is stored.")
        elif not relevant_reads:
            read_reasons.append("irrelevant_read_source")
            read_messages.append(
                "No stored Read Source is relevant to the current Subject scope; read relevant source material and rerun research."
            )
        else:
            read_reasons.append("no_matching_read_source")
            read_messages.append(
                "Stored relevant read provenance does not match a source in the current draft."
            )
        if not bool(research.get("grounding_ready")):
            read_reasons.append("grounding_not_ready")
            read_messages.append(
                "Source grounding is not ready; rerun research and successfully read relevant source material."
            )
    if read_reasons:
        requirements.append(
            {
                "code": "READ_SOURCE_REQUIRED",
                "requirement": "read_source",
                "reasons": list(dict.fromkeys(read_reasons)),
                "message": " ".join(dict.fromkeys(read_messages)),
            }
        )

    for error in _unread_citation_errors(doc, proposals, read_sources):
        requirement = dict(error)
        requirement["requirement"] = "active_citation"
        requirements.append(requirement)
    return requirements


def _published_subject_parts(
    doc: Mapping[str, Any],
    research: Mapping[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Exclude unread legacy links from the published Subject without changing the draft."""
    published_sources = [
        dict(src)
        for src in (doc.get("sources") or [])
        if isinstance(src, Mapping)
        and usable_read_for_source(
            src, research.get("read_sources") or [], doc
        )
        is not None
    ]
    allowed_ids = {
        str(src.get("id") or "").strip()
        for src in published_sources
        if str(src.get("id") or "").strip()
    }
    published_topics = json.loads(json.dumps(doc.get("topics") or []))
    for topic in published_topics:
        if not isinstance(topic, dict):
            continue
        for sub in topic.get("subtopics") or []:
            if isinstance(sub, dict) and sub.get("archived"):
                sub["source_ids"] = [
                    sid
                    for sid in (sub.get("source_ids") or [])
                    if str(sid).strip() in allowed_ids
                ]
    return published_topics, published_sources


def save_handoff_tx(con: sqlite3.Connection, draft_id: str, handoff: Mapping[str, Any]) -> None:
    con.execute(
        "UPDATE subject_drafts SET handoff_json = ? WHERE id = ?",
        (dump_json(dict(handoff)), draft_id),
    )


def require_reviewed_draft_revision(
    con: sqlite3.Connection, row: sqlite3.Row, expected_revision: int | None, *, editing: bool = False,
) -> None:
    revision = int(row["revision"])
    if expected_revision is not None and expected_revision != revision:
        raise ApiProblem(
            409, "EDIT_REVISION_CONFLICT" if editing else "DRAFT_REVISION_CONFLICT",
            f"The Subject Draft is at revision {revision}. Reload and review it before publishing.",
        )
    if expected_revision is None and con.execute(
        "SELECT 1 FROM subject_builder_continuations WHERE draft_id = ? LIMIT 1", (row["id"],),
    ).fetchone():
        raise ApiProblem(409, "DRAFT_REVISION_REQUIRED", "Review the latest draft before publishing.")


def create_subject_from_draft(
    db_path: Path,
    draft_id: str,
    *,
    expected_revision: int | None = None,
) -> dict[str, Any]:
    """Atomically promote a grounded draft to a Subject; retries are idempotent."""
    ts = utc_now_iso()
    handoff_error: str | None = None
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute("BEGIN IMMEDIATE")
            row = _fetch_draft_row(con, draft_id)
            if row is None:
                raise ApiProblem(404, "DRAFT_NOT_FOUND", f"Subject Draft '{draft_id}' not found.")
            if row["status"] == "created" and row["created_subject_id"]:
                subject = _subject_response_for_id(con, row["created_subject_id"], ts)
                state = load_draft_state(db_path, draft_id)
                assert state is not None
                subject_dict = subject.model_dump()
                return {
                    **subject_dict,
                    "created_subject_id": row["created_subject_id"],
                    "subject": subject_dict,
                    "subject_id": row["created_subject_id"],
                    "idempotent": True,
                    "draft": state,
                    "handoff": state.get("handoff"),
                    "handoff_error": None,
                }
            if row["status"] == "cancelled":
                raise ApiProblem(409, "DRAFT_CANCELLED", "This Subject Draft was cancelled.")
            if row["status"] != "draft":
                raise ApiProblem(
                    409,
                    "DRAFT_NOT_EDITABLE",
                    "Only an active Subject Draft can be created as a Subject.",
                )
            if pending_builder_continuation(con, draft_id):
                raise ApiProblem(409, "CONTINUATION_PENDING", "Resume the recorded proposal decision before creating the Subject.")
            require_reviewed_draft_revision(con, row, expected_revision)
            doc = _load_draft_document(row)
            research = load_json(row["research_json"], {})
            if not isinstance(research, dict):
                research = {}
            subject_raw = dict(doc.get("subject") or {})
            if not subject_raw.get("title") or not subject_raw.get("id"):
                raise ApiProblem(
                    400,
                    "DRAFT_VALIDATION_ERROR",
                    "Subject title and Subject ID are required before creating the Subject.",
                )
            import_req, errors = validate_onboarding_draft(
                db_path,
                subject_raw,
                doc.get("topics") or [],
                doc.get("sources") or [],
            )
            if errors or import_req is None:
                raise ApiProblem(
                    400,
                    "DRAFT_VALIDATION_ERROR",
                    "; ".join(errors or ["Invalid Subject Draft."]),
                )
            proposals = [
                _row_to_proposal(row)
                for row in con.execute(
                    "SELECT * FROM subject_draft_proposals WHERE draft_id = ? ORDER BY rowid ASC",
                    (draft_id,),
                ).fetchall()
            ]
            unmet_requirements = _creation_unmet_requirements(doc, proposals, research)
            if unmet_requirements:
                raise ApiProblem(
                    409,
                    "GROUNDING_REQUIRED",
                    "Create Subject requires grounded source material for the current draft: "
                    + "; ".join(
                        str(requirement.get("message") or "Unmet requirement.")
                        for requirement in unmet_requirements
                    ),
                    extra={"unmet_requirements": unmet_requirements},
                )
            if any(proposal["status"] == "pending" for proposal in proposals):
                raise ApiProblem(
                    409, "PENDING_PROPOSAL_DECISION_REQUIRED",
                    "Decide the pending proposal before creating the Subject.",
                )
            published_topics, published_sources = _published_subject_parts(doc, research)
            import_req, errors = parse_subject_import_request(
                subject_raw,
                published_topics,
                published_sources,
            )
            if errors or import_req is None:
                raise ApiProblem(
                    400,
                    "DRAFT_VALIDATION_ERROR",
                    "; ".join(errors or ["Invalid Subject Draft."]),
                )
            try:
                created_id = import_subject_tx(con, import_req, now_iso=ts)
                persist_builder_read_provenance_tx(
                    con,
                    created_id,
                    read_sources=research.get("read_sources") or [],
                    fetched_at=research.get("fetched_at"),
                    now_iso=ts,
                )
            except SubjectImportError as exc:
                raise ApiProblem(exc.status_code, "SUBJECT_IMPORT_ERROR", exc.detail) from exc
            from app.features.subject_authoring.edits import compact_creation_handoff

            try:
                handoff = build_creation_handoff(
                    {"draft_id": draft_id, "draft": doc, "proposals": proposals,
                     "read_sources": research.get("read_sources") or []},
                    created_subject_id=created_id, now_iso=ts,
                )
                save_handoff_tx(con, draft_id, compact_creation_handoff(handoff))
            except Exception as exc:  # A handoff failure must not lose a valid Subject.
                if not con.in_transaction:
                    raise
                handoff_error = str(exc) or "Handoff generation failed."
            promoted = con.execute(
                """
                UPDATE subject_drafts
                SET status = 'created', created_subject_id = ?, created_subject_at = ?,
                    updated_at = ?
                WHERE id = ? AND status = 'draft'
                """,
                (created_id, ts, ts, draft_id),
            )
            if promoted.rowcount != 1:
                raise ApiProblem(
                    409,
                    "DRAFT_NOT_EDITABLE",
                    "This Subject Draft is no longer active.",
                )
            subject = _subject_response_for_id(con, created_id, ts)
            topic_count = len(published_topics)
            subtopic_count = sum(len(topic.get("subtopics") or []) for topic in published_topics)
            _append_message_tx(
                con, draft_id, "assistant",
                f"Created {subject.title[:160]} with {topic_count} topic{'s' if topic_count != 1 else ''} "
                f"and {subtopic_count} subtopic{'s' if subtopic_count != 1 else ''}.",
                {"builder_conclusion": True}, ts,
            )
    state = load_draft_state(db_path, draft_id)
    assert state is not None
    subject_dict = subject.model_dump()
    return {
        **subject_dict,
        "created_subject_id": created_id,
        "subject": subject_dict,
        "subject_id": created_id,
        "idempotent": False,
        "draft": state,
        "handoff": state["handoff"],
        "handoff_error": handoff_error,
    }
