"""Evidence checks for current Builder recommendations and staged curriculum."""

from collections.abc import Iterator, Mapping, Sequence
from typing import Any

from app.features.subject_authoring.grounding import (
    material_supports_text,
    relevance_tokens,
    tokens_overlap,
    usable_read_for_source,
)
from app.features.subject_authoring.validation import field_error


def clean_source_ids(values: Any) -> list[str]:
    if not isinstance(values, (list, tuple)):
        return []
    return list(dict.fromkeys(raw.strip() for raw in values if isinstance(raw, str) and raw.strip()))


def value_cited_source_ids(value: Any) -> list[str]:
    ids: list[str] = []

    def add(raw: Any) -> None:
        if isinstance(raw, list):
            ids.extend(clean_source_ids(raw))

    items = value if isinstance(value, list) else [value]
    for item in items:
        if not isinstance(item, Mapping):
            continue
        add(item.get("source_ids"))
        for sub in item.get("subtopics") or []:
            if isinstance(sub, Mapping):
                add(sub.get("source_ids"))
    return list(dict.fromkeys(ids))


def proposal_evidence_value(proposal: Mapping[str, Any]) -> Any:
    for key in ("accepted_value", "user_value", "value"):
        if proposal.get(key) is not None:
            return proposal[key]
    return None


def _root_source_ids(value: Any) -> list[str] | None:
    if not isinstance(value, Mapping) or "source_ids" not in value:
        return None
    return clean_source_ids(value.get("source_ids"))


def proposal_effective_citation_ids(proposal: Mapping[str, Any]) -> list[str]:
    """Return citations that actively support a pending or accepted proposal."""
    original = proposal.get("value")
    effective = proposal_evidence_value(proposal)
    original_nested = set(value_cited_source_ids(original))
    effective_nested = value_cited_source_ids(effective)
    reviewed = proposal.get("reviewed_source_ids")
    top = clean_source_ids(reviewed if isinstance(reviewed, list) else proposal.get("source_ids"))
    original_root = _root_source_ids(original)
    effective_root = _root_source_ids(effective)
    root_changed = effective_root is not None and (
        original_root is None or set(effective_root) != set(original_root)
    )
    if root_changed and not isinstance(reviewed, list):
        top = list(effective_root or [])
    else:
        removed = original_nested - set(effective_nested)
        top = [sid for sid in top if sid not in removed]
    return list(dict.fromkeys([*top, *effective_nested]))


def citation_errors(
    doc: Mapping[str, Any],
    research: Mapping[str, Any],
    cited: Sequence[str],
    *,
    current_scope: bool,
) -> list[dict[str, str]]:
    if not cited:
        return []
    if not current_scope:
        return [field_error(
            "STALE_BUILDER_RESEARCH", "proposal.source_ids",
            f"Refresh research for the current draft before using {', '.join(cited)}.",
        )]
    sources = {src["id"]: src for src in doc.get("sources") or [] if src.get("id")}
    reads = research.get("read_sources") or []
    missing = [
        sid for sid in cited
        if sid not in sources or usable_read_for_source(sources[sid], reads, doc) is None
    ]
    if missing:
        return [field_error(
            "UNREAD_CITATION", "proposal.source_ids",
            f"Use current Read Sources; no matching read for {', '.join(missing)}.",
        )]
    return []


def _curriculum_items(doc: Mapping[str, Any]) -> Iterator[tuple[tuple[str, str], Mapping[str, Any]]]:
    for topic in doc.get("topics") or []:
        yield ("topic", topic["id"]), topic
        for subtopic in topic.get("subtopics") or []:
            if not subtopic.get("archived"):
                yield ("subtopic", subtopic["id"]), subtopic


def curriculum_evidence_errors(
    baseline: Mapping[str, Any],
    current: Mapping[str, Any],
    research: Mapping[str, Any],
    citations: Mapping[tuple[str, str], Sequence[str]],
    *,
    current_scope: bool,
    allow_renames: bool,
    active_citations_only: bool = False,
) -> list[dict[str, str]]:
    """Check changed curriculum, or recheck the content behind existing Active Citations."""
    previous = dict(_curriculum_items(baseline))
    sources = {src["id"]: src for src in current.get("sources") or [] if src.get("id")}
    reads = research.get("read_sources") or []
    errors = []
    for key, item in _curriculum_items(current):
        prior = previous.get(key, {})
        title = item.get("title") if item.get("title") != prior.get("title") else None
        description = item.get("description") if item.get("description") != prior.get("description") else None
        prior_outcomes = prior.get("outcomes") or {}
        outcomes = [
            value for name, value in (item.get("outcomes") or {}).items()
            if value != prior_outcomes.get(name)
        ]
        content = " ".join(part for part in (title, description, *outcomes) if part)
        if not content:
            continue
        grouping = key[0] == "topic" and bool(item.get("subtopics"))
        nested_citations = [
            sid for child in item.get("subtopics") or [] if not child.get("archived")
            for sid in (child.get("source_ids") or citations.get(("subtopic", child["id"])) or [])
        ] if grouping else []
        item_cited = list(dict.fromkeys(item.get("source_ids") or citations.get(key) or nested_citations))
        if (
            allow_renames and title and not description and not any(outcomes)
            and not (item.get("source_ids") or citations.get(key))
            and tokens_overlap(relevance_tokens(prior.get("title") or ""), relevance_tokens(title))
        ):
            # Preserve uncited legacy label edits that retain the subject of the existing item.
            continue
        label = item.get("title") or item["id"]
        if not item_cited:
            if active_citations_only:
                # A learner may explicitly rewrite content to remove its dependence on a citation.
                continue
            errors.append(field_error(
                "BUILDER_EVIDENCE_REQUIRED", "proposal.source_ids",
                f"'{label}' needs a citation to a supporting Read Source.",
            ))
            continue
        invalid = citation_errors(current, research, item_cited, current_scope=current_scope)
        if invalid:
            errors.extend(invalid)
            continue
        records = [usable_read_for_source(sources[sid], reads, current) for sid in item_cited]
        # Do not let an unchanged field or a renamed title mask unsupported new prose.
        if prior or active_citations_only:
            checked_text = [part for part in (title, description, *outcomes) if part]
        else:
            checked_text = [content]
        # A new grouping label can use scope, but its cited claims need direct support.
        scope_only_text = title if active_citations_only else (content if not description else None)
        if any(
            not any(material_supports_text(
                        None, {"excerpt": record.get("excerpt")}, text,
                        scope_draft=current if grouping and not prior and text == scope_only_text else None,
                    )
                    for record in records if record is not None)
            for text in checked_text
        ):
            errors.append(field_error(
                "UNSUPPORTED_BUILDER_CONTENT", "proposal.value",
                f"Read Sources {', '.join(item_cited)} do not support '{label}'. "
                "Revise the content or cite a Read Source that supports it.",
            ))
    return errors
