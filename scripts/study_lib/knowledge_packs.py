"""Reviewed knowledge packs: research-built canonical teaching input.

Knowledge packs are subtopic-level, revisioned, independently reviewed records
stored authoritatively in SQLite. Content mixes reviewed project-written
explanations, structured capability-validated claims, precise source locators,
and strictly bounded licensed excerpts. Active reviewed packs are loaded into
lesson preflight; durable content and assessments record pack provenance.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

from .common import atomic_text, iso, load_json, now_utc, parse_aware_time, write_json
from .store import StoreError, canonical_json, data_checksum

KNOWLEDGE_PACK_SCHEMA_VERSION = 1
PACK_STATUSES = ("draft", "reviewed", "active", "stale", "quarantined", "superseded")
REVIEW_DECISIONS = ("approve", "reject", "changes_requested")
REVIEW_FINDING_SEVERITIES = ("high", "medium", "low", "info")
REVIEW_FINDING_STATUSES = ("open", "resolved")
DEPENDENCY_RELATIONS = ("prerequisite", "related")
LAYERS = ("core", "supporting", "deferred")
OUTCOMES = ("interview_ready", "prepared")

DEFAULT_PACK_POLICY = {
    "schema_version": 1,
    "fresh_after_days": 365,
    "max_excerpt_chars": 600,
    "max_pack_excerpt_chars": 1200,
    "excerpt_allowed_licences": [
        "CC BY",
        "CC BY-SA",
        "CC0",
        "Public domain",
        "PostgreSQL License",
        "MIT",
        "BSD-3-Clause",
    ],
    "blocking_severities": ["high", "medium"],
    "review_result_schema_version": 1,
    "allow_provisional_instruction": False,
    "export_path": "knowledge_packs/export.json",
}


def _provisional_constraints(allowed: bool) -> list[str]:
    if allowed:
        first = "Instruction may proceed as explicitly provisional; label ungrounded explanations."
    else:
        first = (
            "Provisional instruction is disabled by policy "
            "(knowledge_packs.allow_provisional_instruction=false); start --mode learn refuses "
            "provisional_ungrounded lessons until an independently reviewed pack is published."
        )
    return [
        first,
        "Durable notes/cards/glossary/artifacts/assessments cannot become trusted or be verified through the normal path.",
        "Research and publish an independently reviewed pack for this target before normal verification/finish.",
    ]

PACK_CONTENT_KEYS = (
    "schema_version",
    "pack_id",
    "target",
    "title",
    "author",
    "version_scope",
    "valid_until",
    "licence_notes",
    "sources",
    "outcomes",
    "prerequisites",
    "related_targets",
    "dependencies",
    "claims",
    "explanations",
    "core_concepts",
    "deferred_concepts",
    "misconceptions",
    "assessment_prompts",
    "visuals",
    "excerpts",
    "conflict_resolutions",
)
PACK_LIFECYCLE_KEYS = (
    "revision",
    "revision_id",
    "digest",
    "content_digest",
    "status",
    "curriculum_fingerprint",
    "source_checksums",
    "created_at",
    "reviewed_at",
    "review_id",
    "review_decision",
    "published_at",
    "published_by",
    "publish_reason",
    "superseded_at",
    "superseded_by_revision",
    "status_reason",
    "stale_at",
    "stale_reason",
    "stale_by_correction",
    "quarantined_reason",
)
SCOPE_KEYS = (
    "subject",
    "topic",
    "api",
    "api_version",
    "implementation",
    "implementation_version",
)
CLAIM_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{1,79}$")
PACK_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{1,127}$")
GENERIC_IMPLEMENTATIONS = {
    "", "general", "generic", "universal", "all", "platform", "cross-platform",
    "general principles", "unspecified",
}


def knowledge_pack_policy(policy: dict | None) -> dict:
    raw = (policy or {}).get("knowledge_packs")
    if not isinstance(raw, dict):
        raw = {}
    merged = dict(DEFAULT_PACK_POLICY)
    for key, default in DEFAULT_PACK_POLICY.items():
        if key in raw:
            merged[key] = raw[key]
    return merged


def validate_knowledge_pack_policy(policy: dict | None) -> list[str]:
    errors: list[str] = []
    raw = (policy or {}).get("knowledge_packs")
    if raw is not None and not isinstance(raw, dict):
        return ["policy.knowledge_packs must be an object"]
    cfg = knowledge_pack_policy(policy)
    if cfg.get("schema_version") != 1:
        errors.append("policy.knowledge_packs.schema_version must be 1")
    for field in ("fresh_after_days", "max_excerpt_chars", "max_pack_excerpt_chars"):
        value = cfg.get(field)
        if not isinstance(value, (int, float)) or isinstance(value, bool) or value <= 0:
            errors.append(f"policy.knowledge_packs.{field} must be a positive number")
    if cfg.get("max_excerpt_chars", 0) > cfg.get("max_pack_excerpt_chars", 0):
        errors.append(
            "policy.knowledge_packs.max_excerpt_chars cannot exceed max_pack_excerpt_chars"
        )
    licences = cfg.get("excerpt_allowed_licences")
    if not isinstance(licences, list) or not licences or any(
        not isinstance(item, str) or not item.strip() for item in licences
    ):
        errors.append(
            "policy.knowledge_packs.excerpt_allowed_licences must be a non-empty list of strings"
        )
    blocking = cfg.get("blocking_severities")
    if not isinstance(blocking, list) or not blocking or any(
        item not in REVIEW_FINDING_SEVERITIES for item in blocking
    ):
        errors.append(
            "policy.knowledge_packs.blocking_severities must be a non-empty list of severities"
        )
    if cfg.get("review_result_schema_version") != 1:
        errors.append("policy.knowledge_packs.review_result_schema_version must be 1")
    if not isinstance(cfg.get("allow_provisional_instruction"), bool):
        errors.append("policy.knowledge_packs.allow_provisional_instruction must be a boolean")
    if not isinstance(cfg.get("export_path"), str) or not cfg["export_path"].strip():
        errors.append("policy.knowledge_packs.export_path must be a non-empty relative path")
    return errors


def _clean_text(value, field: str, errors: list[str], *, required: bool = True) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        errors.append(f"{field} must be a string")
        return ""
    text = value.strip()
    if required and not text:
        errors.append(f"{field} must be non-empty")
    return text


def _parse_date(value) -> date | None:
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    try:
        if len(raw) == 10 and raw[4] == "-" and raw[7] == "-":
            return date.fromisoformat(raw)
        parsed = parse_aware_time(raw)
        return parsed.date() if parsed is not None else None
    except ValueError:
        return None


def _valid_date(value) -> bool:
    return _parse_date(value) is not None


def normalize_pack_content(record: dict) -> dict:
    """Return the canonical content subset used for digests and storage."""

    normalized = {}
    for key in PACK_CONTENT_KEYS:
        if key in record:
            normalized[key] = record[key]
    if "dependencies" not in normalized and "depends_on" in record:
        normalized["dependencies"] = record["depends_on"]
    for list_key in (
        "sources", "prerequisites", "related_targets", "dependencies",
        "claims", "explanations", "core_concepts", "deferred_concepts",
        "misconceptions", "assessment_prompts", "visuals", "excerpts",
        "conflict_resolutions",
    ):
        if list_key not in normalized:
            normalized[list_key] = []
    if "outcomes" not in normalized:
        normalized["outcomes"] = {}
    return normalized


def pack_content_digest(record: dict) -> str:
    return data_checksum(normalize_pack_content(record))


def pack_revision_digest(pack_id: str, target: str, revision: int, content_digest: str) -> str:
    return data_checksum({
        "pack_id": pack_id,
        "target": target,
        "revision": int(revision),
        "content_digest": content_digest,
        "schema_version": KNOWLEDGE_PACK_SCHEMA_VERSION,
    })


def curriculum_target_snapshot(index: dict, target: str) -> dict | None:
    if target not in index:
        return None
    subject, topic, subtopic = index[target]
    return {
        "subject": {"id": subject.get("id"), "title": subject.get("title")},
        "subject_milestones": subject.get("milestones") or {},
        "topic": {"id": topic.get("id"), "title": topic.get("title")},
        "subtopic": {
            "id": subtopic.get("id"),
            "title": subtopic.get("title"),
            "tier": subtopic.get("tier"),
            "safe_practical": bool(subtopic.get("safe_practical")),
            "prerequisites": list(subtopic.get("prerequisites") or []),
            "source_ids": list(subtopic.get("source_ids") or []),
            "outcomes": dict(subtopic.get("outcomes") or {}),
        },
    }


def curriculum_target_fingerprint(index: dict, target: str) -> str:
    snapshot = curriculum_target_snapshot(index, target)
    return data_checksum(snapshot) if snapshot is not None else ""


def pack_source_checksums(record: dict, source_map: dict[str, dict]) -> dict[str, str]:
    result = {}
    for source_id in record.get("sources") or []:
        if isinstance(source_id, str) and source_id in source_map:
            result[source_id] = data_checksum(source_map[source_id])
    return result


def _is_concrete_implementation(value) -> bool:
    if not isinstance(value, str):
        return False
    return value.strip().casefold() not in GENERIC_IMPLEMENTATIONS


def _validate_scope(scope, label: str, errors: list[str]) -> dict:
    if not isinstance(scope, dict):
        errors.append(f"{label}: scope must be an object")
        return {}
    unknown = sorted(set(scope) - set(SCOPE_KEYS))
    if unknown:
        errors.append(f"{label}: unknown scope field(s): {', '.join(unknown)}")
    cleaned = {}
    for key in SCOPE_KEYS:
        value = scope.get(key)
        if value is None:
            continue
        if not isinstance(value, str) or not value.strip():
            errors.append(f"{label}: scope.{key} must be a non-empty string when provided")
            continue
        cleaned[key] = value.strip()
    if "subject" not in cleaned:
        errors.append(f"{label}: scope.subject is required")
    return cleaned


def validate_pack_content(record, *, index: dict, source_map: dict, policy: dict | None,
                          as_of: datetime | None = None,
                          check_sources_fresh: bool = True) -> tuple[list[str], dict]:
    """Validate pack content, capability claims, conflicts, locators, licences."""

    from .sources import CLAIM_TYPES, evaluate_claim_support, source_freshness

    errors: list[str] = []
    diagnostics: dict = {
        "claims": [],
        "excerpt_chars": 0,
        "source_errors": [],
    }
    if not isinstance(record, dict):
        return ["knowledge pack must be an object"], diagnostics
    at = as_of or now_utc()
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    cfg = knowledge_pack_policy(policy)
    errors.extend(validate_knowledge_pack_policy(policy))
    if record.get("schema_version") != KNOWLEDGE_PACK_SCHEMA_VERSION:
        errors.append(f"schema_version must be {KNOWLEDGE_PACK_SCHEMA_VERSION}")
    pack_id = record.get("pack_id")
    target = record.get("target")
    if not isinstance(target, str) or target not in index:
        errors.append(f"unknown target {target!r}")
        subject_id = None
        subtopic = {}
    else:
        subject_id = index[target][0].get("id")
        subtopic = index[target][2]
    if not isinstance(pack_id, str) or not PACK_ID_PATTERN.match(pack_id):
        errors.append("pack_id must be a stable lowercase identifier")
    elif isinstance(target, str) and pack_id != target:
        errors.append("pack_id must equal the target subtopic id (one canonical pack per subtopic)")
    _clean_text(record.get("title"), "title", errors)
    author = _clean_text(record.get("author"), "author", errors)
    _clean_text(record.get("version_scope"), "version_scope", errors)
    _clean_text(record.get("licence_notes"), "licence_notes", errors)
    valid_until = record.get("valid_until")
    if valid_until is not None and not _valid_date(valid_until):
        errors.append("valid_until must be YYYY-MM-DD or an aware ISO timestamp or null")

    # Canonical outcomes/prerequisites coverage.
    if index and target in index:
        expected_outcomes = dict(subtopic.get("outcomes") or {})
        outcomes = record.get("outcomes")
        if not isinstance(outcomes, dict) or outcomes != expected_outcomes:
            errors.append(
                "outcomes must exactly match the current curriculum outcomes for the target: "
                + json.dumps(expected_outcomes, ensure_ascii=False, sort_keys=True)
            )
        prerequisites = record.get("prerequisites")
        if not isinstance(prerequisites, list) or prerequisites != list(subtopic.get("prerequisites") or []):
            expected_prerequisites = ", ".join(subtopic.get("prerequisites") or []) or "none"
            errors.append(
                "prerequisites must exactly match the curriculum prerequisite list: "
                + expected_prerequisites
            )

    # Sources.
    sources = record.get("sources")
    source_ids: list[str] = []
    if not isinstance(sources, list) or not sources:
        errors.append("sources must be a non-empty list of registered source IDs")
    else:
        for item in sources:
            if not isinstance(item, str) or not item.strip():
                errors.append("sources entries must be non-empty source ID strings")
                continue
            source_id = item.strip()
            if source_id in source_ids:
                errors.append(f"duplicate source {source_id}")
                continue
            source_ids.append(source_id)
            source = source_map.get(source_id)
            if source is None:
                errors.append(f"unknown source {source_id}")
                continue
            if source.get("status") != "active":
                errors.append(f"source {source_id} is {source.get('status')!r}, not active")
            if check_sources_fresh:
                freshness = source_freshness(source, as_of=at, policy=policy)
                if freshness["stale"]:
                    errors.append(
                        f"source {source_id} is stale ({', '.join(freshness['reasons'])})"
                    )
    source_set = set(source_ids)

    # Related targets.
    related_targets = record.get("related_targets")
    related_ids: set[str] = set()
    if not isinstance(related_targets, list):
        errors.append("related_targets must be a list")
        related_targets = []
    for index_item, item in enumerate(related_targets):
        label = f"related_targets[{index_item}]"
        if not isinstance(item, dict):
            errors.append(f"{label} must be an object")
            continue
        related = item.get("target")
        if not isinstance(related, str) or related not in index:
            errors.append(f"{label}: unknown target {related!r}")
        elif related == target:
            errors.append(f"{label}: related target cannot be the pack target itself")
        else:
            if related in related_ids:
                errors.append(f"{label}: duplicate related target {related}")
            related_ids.add(related)
        _clean_text(item.get("reason"), f"{label}.reason", errors)

    # Claims.
    claims = record.get("claims")
    claims_by_id: dict[str, dict] = {}
    if not isinstance(claims, list) or not claims:
        errors.append("claims must be a non-empty list of structured claims")
        claims = []
    for index_item, claim in enumerate(claims):
        label = f"claim #{index_item + 1}"
        if not isinstance(claim, dict):
            errors.append(f"{label} must be an object")
            continue
        claim_id = claim.get("claim_id")
        if not isinstance(claim_id, str) or not CLAIM_ID_PATTERN.match(claim_id):
            errors.append(f"{label}: claim_id must be a stable identifier")
            claim_id = str(claim_id or f"claim-{index_item + 1}")
        label = f"claim {claim_id}"
        if claim_id in claims_by_id:
            errors.append(f"{label}: duplicate claim_id")
        claims_by_id[claim_id] = claim
        _clean_text(claim.get("statement"), f"{label}.statement", errors)
        claim_type = claim.get("claim_type")
        if claim_type not in CLAIM_TYPES:
            errors.append(f"{label}: claim_type must be one of: {', '.join(CLAIM_TYPES)}")
        scope = _validate_scope(claim.get("scope"), label, errors)
        if subject_id and scope.get("subject") and scope["subject"] != subject_id:
            errors.append(
                f"{label}: scope.subject {scope['subject']!r} does not match pack subject {subject_id!r}"
            )
        cited = claim.get("source_ids")
        cited_ids: list[str] = []
        if not isinstance(cited, list) or not cited:
            errors.append(f"{label}: source_ids must be a non-empty list")
        else:
            for source_id in cited:
                if not isinstance(source_id, str) or not source_id.strip():
                    errors.append(f"{label}: source_ids entries must be non-empty strings")
                    continue
                source_id = source_id.strip()
                if source_id not in source_set:
                    errors.append(f"{label}: source {source_id} is not listed in pack sources")
                elif source_id not in cited_ids:
                    cited_ids.append(source_id)
        locators = claim.get("locators")
        located_sources: set[str] = set()
        if not isinstance(locators, list) or not locators:
            errors.append(f"{label}: locators must be a non-empty list with precise source locators")
            locators = []
        for locator_index, locator in enumerate(locators):
            locator_label = f"{label}.locators[{locator_index}]"
            if not isinstance(locator, dict):
                errors.append(f"{locator_label} must be an object")
                continue
            locator_source = locator.get("source_id")
            if not isinstance(locator_source, str) or locator_source not in cited_ids:
                errors.append(f"{locator_label}: source_id must cite a source from claim.source_ids")
                continue
            source = source_map.get(locator_source)
            locator_url = locator.get("url")
            if not isinstance(locator_url, str) or not locator_url.strip():
                errors.append(f"{locator_label}: url is required")
            elif source is not None and locator_url.strip() not in (source.get("urls") or []):
                errors.append(
                    f"{locator_label}: url {locator_url!r} is not registered for source {locator_source}"
                )
            _clean_text(locator.get("section"), f"{locator_label}.section", errors)
            for optional_field in ("anchor", "paragraph", "note"):
                if locator.get(optional_field) is not None:
                    _clean_text(locator.get(optional_field), f"{locator_label}.{optional_field}", errors, required=False)
            if not str(locator.get("section") or "").strip():
                continue
            located_sources.add(locator_source)
        if cited_ids:
            missing_locators = sorted(set(cited_ids) - located_sources)
            if missing_locators and isinstance(locators, list) and locators:
                errors.append(
                    f"{label}: cited source(s) lack a precise locator: {', '.join(missing_locators)}"
                )
        outcome = claim.get("outcome")
        if outcome is not None and outcome not in {"interview_ready", "prepared", "supporting"}:
            errors.append(f"{label}: outcome must be interview_ready, prepared, or supporting")
        # Implementation/version-specific claims must declare concrete scope.
        if claim_type in {
            "implementation_behavior", "default_value", "exclusivity", "performance",
        }:
            if not _is_concrete_implementation(scope.get("implementation")):
                errors.append(
                    f"{label}: {claim_type} requires a concrete scope.implementation"
                )
            if not (scope.get("implementation_version") or scope.get("api_version")):
                errors.append(
                    f"{label}: {claim_type} requires scope.implementation_version or api_version"
                )
        requirements = {"claim_type": claim_type, **scope}
        support = evaluate_claim_support(
            source_map, requirements, cited_ids, as_of=at, policy=policy,
        )
        diagnostics["claims"].append({
            "claim_id": claim_id,
            "supported": support["supported"],
            "errors": support["errors"],
            "source_ids": support["source_ids"],
        })
        if cited_ids:
            for error in support["errors"]:
                errors.append(f"{label}: {error}")
        valid_outcomes = {"interview_ready", "prepared", "supporting"}
        if outcome is not None:
            if outcome not in valid_outcomes:
                pass  # reported above
            elif outcome != "supporting" and outcome not in (subtopic.get("outcomes") or {}):
                errors.append(
                    f"{label}: outcome {outcome!r} is not a curriculum outcome for {target}"
                )

    # Excerpts (bounded licensed reuse).
    excerpts = record.get("excerpts")
    if excerpts is None:
        excerpts = []
    total_excerpt_chars = 0
    if not isinstance(excerpts, list):
        errors.append("excerpts must be a list")
        excerpts = []
    seen_excerpt_ids: set[str] = set()
    allowed_licences = {
        str(item).strip().casefold() for item in cfg.get("excerpt_allowed_licences", [])
    }
    max_excerpt = int(cfg.get("max_excerpt_chars", 600))
    max_pack_excerpt = int(cfg.get("max_pack_excerpt_chars", 1200))
    for excerpt_index, excerpt in enumerate(excerpts):
        label = f"excerpt #{excerpt_index + 1}"
        if not isinstance(excerpt, dict):
            errors.append(f"{label} must be an object")
            continue
        excerpt_id = excerpt.get("excerpt_id")
        if not isinstance(excerpt_id, str) or not excerpt_id.strip():
            errors.append(f"{label}: excerpt_id is required")
        elif excerpt_id in seen_excerpt_ids:
            errors.append(f"{label}: duplicate excerpt_id {excerpt_id}")
        else:
            seen_excerpt_ids.add(excerpt_id)
        source_id = excerpt.get("source_id")
        source = source_map.get(source_id) if isinstance(source_id, str) else None
        if not isinstance(source_id, str) or source_id not in source_set or source is None:
            errors.append(f"{label}: source_id must reference a source in pack.sources")
        text_value = excerpt.get("text")
        if not isinstance(text_value, str) or not text_value.strip():
            errors.append(f"{label}: text must be non-empty")
        else:
            length = len(text_value.strip())
            total_excerpt_chars += length
            if length > max_excerpt:
                errors.append(
                    f"{label}: excerpt text length {length} exceeds max_excerpt_chars {max_excerpt}"
                )
        licence_name = excerpt.get("licence_name")
        if not isinstance(licence_name, str) or not licence_name.strip():
            errors.append(f"{label}: licence_name is required")
        if source is not None:
            source_licence = source.get("licence") if isinstance(source.get("licence"), dict) else {}
            source_name = str(source_licence.get("name") or "").strip()
            if source_name.casefold() not in allowed_licences:
                errors.append(
                    f"{label}: source licence {source_name!r} is not permitted for excerpts by policy"
                )
            if isinstance(licence_name, str) and licence_name.strip().casefold() != source_name.casefold():
                errors.append(
                    f"{label}: licence_name {licence_name!r} does not match source licence {source_name!r}"
                )
            if not str(source_licence.get("attribution_notes") or "").strip():
                errors.append(f"{label}: source licence attribution_notes are required")
        _clean_text(excerpt.get("attribution"), f"{label}.attribution", errors)
        locator = excerpt.get("locator")
        if not isinstance(locator, dict):
            errors.append(f"{label}: locator object is required")
        else:
            locator_url = locator.get("url")
            if not isinstance(locator_url, str) or (source is not None and locator_url not in (source.get("urls") or [])):
                errors.append(f"{label}: locator.url must be a registered URL for {source_id}")
            _clean_text(locator.get("section"), f"{label}.locator.section", errors)
            if locator.get("anchor") is not None:
                _clean_text(locator.get("anchor"), f"{label}.locator.anchor", errors, required=False)
    if total_excerpt_chars > max_pack_excerpt:
        errors.append(
            f"pack excerpt text total {total_excerpt_chars} exceeds max_pack_excerpt_chars {max_pack_excerpt}"
        )
    diagnostics["excerpt_chars"] = total_excerpt_chars

    # Explanations.
    explanations = record.get("explanations")
    explanation_ids: set[str] = set()
    if not isinstance(explanations, list) or not explanations:
        errors.append("explanations must be a non-empty list of reviewed project explanations")
        explanations = []
    for index_item, explanation in enumerate(explanations):
        label = f"explanation #{index_item + 1}"
        if not isinstance(explanation, dict):
            errors.append(f"{label} must be an object")
            continue
        explanation_id = explanation.get("explanation_id")
        if not isinstance(explanation_id, str) or not explanation_id.strip():
            errors.append(f"{label}: explanation_id is required")
            explanation_id = str(explanation_id or label)
        elif explanation_id in explanation_ids:
            errors.append(f"{label}: duplicate explanation_id {explanation_id}")
        explanation_ids.add(explanation_id)
        label = f"explanation {explanation_id}"
        layer = explanation.get("layer")
        if layer not in LAYERS:
            errors.append(f"{label}: layer must be one of {', '.join(LAYERS)}")
        _clean_text(explanation.get("title"), f"{label}.title", errors)
        _clean_text(explanation.get("text"), f"{label}.text", errors)
        cited = explanation.get("claim_ids")
        if not isinstance(cited, list) or not cited:
            errors.append(f"{label}: claim_ids must be a non-empty list")
        else:
            for claim_id in cited:
                if not isinstance(claim_id, str) or claim_id not in claims_by_id:
                    errors.append(f"{label}: unknown claim_id {claim_id!r}")
        outcomes = explanation.get("outcomes")
        if outcomes is not None:
            if not isinstance(outcomes, list) or any(
                item not in {"interview_ready", "prepared", "supporting"} for item in outcomes
            ):
                errors.append(f"{label}: outcomes must list interview_ready, prepared, or supporting")

    # Core and deferred concepts.
    core_concepts = record.get("core_concepts")
    concept_ids: set[str] = set()
    covered_outcomes: set[str] = set()
    if not isinstance(core_concepts, list) or not core_concepts:
        errors.append("core_concepts must be a non-empty list")
        core_concepts = []
    for index_item, concept in enumerate(core_concepts):
        label = f"core_concepts[{index_item}]"
        if not isinstance(concept, dict):
            errors.append(f"{label} must be an object")
            continue
        concept_id = concept.get("concept_id")
        if not isinstance(concept_id, str) or not concept_id.strip():
            errors.append(f"{label}: concept_id is required")
            concept_id = str(concept_id or label)
        elif concept_id in concept_ids:
            errors.append(f"{label}: duplicate concept_id {concept_id}")
        concept_ids.add(concept_id)
        label = f"core concept {concept_id}"
        _clean_text(concept.get("title"), f"{label}.title", errors)
        _clean_text(concept.get("statement"), f"{label}.statement", errors)
        layer = concept.get("layer", "core")
        if layer not in LAYERS:
            errors.append(f"{label}: layer must be one of {', '.join(LAYERS)}")
        outcome = concept.get("outcome")
        if outcome not in OUTCOMES:
            errors.append(f"{label}: outcome must be interview_ready or prepared")
        else:
            covered_outcomes.add(outcome)
        cited = concept.get("claim_ids")
        if not isinstance(cited, list) or not cited:
            errors.append(f"{label}: claim_ids must be a non-empty list")
        else:
            for claim_id in cited:
                if not isinstance(claim_id, str) or claim_id not in claims_by_id:
                    errors.append(f"{label}: unknown claim_id {claim_id!r}")
    expected_outcome_keys = {
        outcome for outcome in (subtopic.get("outcomes") or {}) if outcome in OUTCOMES
    }
    if expected_outcome_keys and not expected_outcome_keys.issubset(covered_outcomes):
        missing = sorted(expected_outcome_keys - covered_outcomes)
        errors.append(
            f"core_concepts must cover every curriculum outcome; missing: {', '.join(missing)}"
        )
    deferred_concepts = record.get("deferred_concepts")
    if deferred_concepts is None:
        deferred_concepts = []
    if not isinstance(deferred_concepts, list):
        errors.append("deferred_concepts must be a list")
        deferred_concepts = []
    for index_item, concept in enumerate(deferred_concepts):
        label = f"deferred_concepts[{index_item}]"
        if not isinstance(concept, dict):
            errors.append(f"{label} must be an object")
            continue
        concept_id = concept.get("concept_id")
        if not isinstance(concept_id, str) or not concept_id.strip():
            errors.append(f"{label}: concept_id is required")
        elif concept_id in concept_ids:
            errors.append(f"{label}: duplicate concept_id {concept_id}")
        else:
            concept_ids.add(concept_id)
        label = f"deferred concept {concept_id}"
        _clean_text(concept.get("title"), f"{label}.title", errors)
        _clean_text(concept.get("statement"), f"{label}.statement", errors)
        _clean_text(concept.get("reason"), f"{label}.reason", errors)
        for claim_id in concept.get("claim_ids") or []:
            if not isinstance(claim_id, str) or claim_id not in claims_by_id:
                errors.append(f"{label}: unknown claim_id {claim_id!r}")

    # Misconceptions.
    misconceptions = record.get("misconceptions")
    if misconceptions is None:
        misconceptions = []
    misconception_ids: set[str] = set()
    if not isinstance(misconceptions, list):
        errors.append("misconceptions must be a list")
        misconceptions = []
    for index_item, misconception in enumerate(misconceptions):
        label = f"misconceptions[{index_item}]"
        if not isinstance(misconception, dict):
            errors.append(f"{label} must be an object")
            continue
        misconception_id = misconception.get("misconception_id")
        if not isinstance(misconception_id, str) or not misconception_id.strip():
            errors.append(f"{label}: misconception_id is required")
        elif misconception_id in misconception_ids:
            errors.append(f"{label}: duplicate misconception_id {misconception_id}")
        else:
            misconception_ids.add(misconception_id)
        label = f"misconception {misconception_id}"
        _clean_text(misconception.get("misconception"), f"{label}.misconception", errors)
        _clean_text(misconception.get("correction"), f"{label}.correction", errors)
        cited = misconception.get("claim_ids")
        if not isinstance(cited, list) or not cited:
            errors.append(f"{label}: claim_ids must be a non-empty list")
        else:
            for claim_id in cited:
                if not isinstance(claim_id, str) or claim_id not in claims_by_id:
                    errors.append(f"{label}: unknown claim_id {claim_id!r}")
        for source_id in misconception.get("source_ids") or []:
            if not isinstance(source_id, str) or source_id not in source_set:
                errors.append(f"{label}: source_id {source_id!r} is not in pack.sources")

    # Assessment prompts.
    prompts = record.get("assessment_prompts")
    if not isinstance(prompts, list) or not prompts:
        errors.append("assessment_prompts must be a non-empty list of outcome-linked prompts")
        prompts = []
    prompt_ids: set[str] = set()
    prompt_outcomes: set[str] = set()
    for index_item, prompt in enumerate(prompts):
        label = f"assessment_prompts[{index_item}]"
        if not isinstance(prompt, dict):
            errors.append(f"{label} must be an object")
            continue
        prompt_id = prompt.get("prompt_id")
        if not isinstance(prompt_id, str) or not prompt_id.strip():
            errors.append(f"{label}: prompt_id is required")
        elif prompt_id in prompt_ids:
            errors.append(f"{label}: duplicate prompt_id {prompt_id}")
        else:
            prompt_ids.add(prompt_id)
        label = f"assessment prompt {prompt_id}"
        outcome = prompt.get("outcome")
        if outcome not in OUTCOMES:
            errors.append(f"{label}: outcome must be interview_ready or prepared")
        elif outcome not in (subtopic.get("outcomes") or {}):
            errors.append(f"{label}: outcome {outcome!r} is not in curriculum outcomes")
        else:
            prompt_outcomes.add(outcome)
        _clean_text(prompt.get("prompt"), f"{label}.prompt", errors)
        expected = prompt.get("expected_points")
        if not isinstance(expected, list) or not expected or any(
            not isinstance(item, str) or not item.strip() for item in expected
        ):
            errors.append(f"{label}: expected_points must be a non-empty list of strings")
        cited = prompt.get("claim_ids")
        if not isinstance(cited, list) or not cited:
            errors.append(f"{label}: claim_ids must be a non-empty list")
        else:
            for claim_id in cited:
                if not isinstance(claim_id, str) or claim_id not in claims_by_id:
                    errors.append(f"{label}: unknown claim_id {claim_id!r}")
    if expected_outcome_keys and prompt_outcomes and not expected_outcome_keys.issubset(prompt_outcomes):
        missing = sorted(expected_outcome_keys - prompt_outcomes)
        errors.append(f"assessment_prompts must cover outcomes: {', '.join(missing)}")

    # Visual guidance.
    visuals = record.get("visuals")
    if visuals is None:
        visuals = []
    if not isinstance(visuals, list):
        errors.append("visuals must be a list")
        visuals = []
    for index_item, visual in enumerate(visuals):
        label = f"visuals[{index_item}]"
        if not isinstance(visual, dict):
            errors.append(f"{label} must be an object")
            continue
        _clean_text(visual.get("pattern"), f"{label}.pattern", errors)
        _clean_text(visual.get("reason"), f"{label}.reason", errors)

    # Conflict resolutions.
    conflicts = record.get("conflict_resolutions")
    if conflicts is None:
        conflicts = []
    if not isinstance(conflicts, list):
        errors.append("conflict_resolutions must be a list")
        conflicts = []
    conflict_pairs: dict[frozenset, list[dict]] = {}
    conflict_ids: set[str] = set()
    for index_item, resolution in enumerate(conflicts):
        label = f"conflict_resolutions[{index_item}]"
        if not isinstance(resolution, dict):
            errors.append(f"{label} must be an object")
            continue
        conflict_id = resolution.get("conflict_id")
        if not isinstance(conflict_id, str) or not conflict_id.strip():
            errors.append(f"{label}: conflict_id is required")
        elif conflict_id in conflict_ids:
            errors.append(f"{label}: duplicate conflict_id {conflict_id}")
        else:
            conflict_ids.add(conflict_id)
        label = f"conflict resolution {conflict_id}"
        pair = resolution.get("source_ids")
        if not isinstance(pair, list) or len(pair) != 2 or any(
            not isinstance(item, str) for item in pair
        ) or pair[0] == pair[1]:
            errors.append(f"{label}: source_ids must list two distinct source IDs")
            continue
        if any(item not in source_set for item in pair):
            errors.append(f"{label}: source_ids must both be in pack.sources")
            continue
        declared = []
        for source_id in pair:
            source = source_map.get(source_id) or {}
            for item in source.get("conflicts") or []:
                if isinstance(item, dict) and item.get("source_id") == (
                    pair[1] if source_id == pair[0] else pair[0]
                ):
                    declared.append(item)
        if not declared:
            errors.append(
                f"{label}: sources {pair[0]} and {pair[1]} have no declared conflict in the registry"
            )
        preferred = resolution.get("preferred_source_id")
        if preferred not in pair:
            errors.append(f"{label}: preferred_source_id must be one of the conflicting sources")
        registry_preferred = [
            item.get("preferred") for item in declared if item.get("preferred")
        ]
        if registry_preferred and preferred not in registry_preferred:
            errors.append(
                f"{label}: preferred_source_id {preferred!r} disagrees with registry preferred "
                f"{registry_preferred[0]!r}"
            )
        _clean_text(resolution.get("scope"), f"{label}.scope", errors)
        _clean_text(resolution.get("resolution"), f"{label}.resolution", errors)
        for claim_id in resolution.get("claim_ids") or []:
            if not isinstance(claim_id, str) or claim_id not in claims_by_id:
                errors.append(f"{label}: unknown claim_id {claim_id!r}")
        conflict_pairs.setdefault(frozenset(pair), []).append(resolution)
    # Any declared conflict between pack sources must be explicitly resolved.
    for index_a, source_a in enumerate(source_ids):
        source = source_map.get(source_a) or {}
        for conflict in source.get("conflicts") or []:
            if not isinstance(conflict, dict):
                continue
            source_b = conflict.get("source_id")
            if source_b not in source_set or source_b == source_a:
                continue
            pair = frozenset((source_a, source_b))
            if pair not in conflict_pairs:
                errors.append(
                    f"pack cites conflicting sources {source_a} and {source_b} without a "
                    "scope-specific conflict_resolution entry"
                )
            else:
                for resolution in conflict_pairs[pair]:
                    registry_preferred = conflict.get("preferred")
                    if registry_preferred and resolution.get("preferred_source_id") != registry_preferred:
                        errors.append(
                            f"conflict_resolution {resolution.get('conflict_id')}: preferred_source_id "
                            f"must be {registry_preferred!r} per registry conflict resolution"
                        )

    # Dependencies / cross-topic prerequisites.
    dependencies = record.get("dependencies")
    if dependencies is None:
        dependencies = []
    if not isinstance(dependencies, list):
        errors.append("dependencies must be a list")
        dependencies = []
    seen_dep_targets: set[str] = set()
    for index_item, dependency in enumerate(dependencies):
        label = f"dependencies[{index_item}]"
        if not isinstance(dependency, dict):
            errors.append(f"{label} must be an object")
            continue
        dep_target = dependency.get("target")
        relation = dependency.get("relation")
        if not isinstance(dep_target, str) or dep_target not in index:
            errors.append(f"{label}: unknown target {dep_target!r}")
            continue
        if dep_target == target:
            errors.append(f"{label}: dependency cannot reference the pack target itself")
        if dep_target in seen_dep_targets:
            errors.append(f"{label}: duplicate dependency on {dep_target}")
        seen_dep_targets.add(dep_target)
        if relation not in DEPENDENCY_RELATIONS:
            errors.append(f"{label}: relation must be prerequisite or related")
        elif relation == "prerequisite" and dep_target not in (
            subtopic.get("prerequisites") or []
        ):
            errors.append(
                f"{label}: {dep_target} is not a curriculum prerequisite of {target}"
            )
        elif relation == "related" and dep_target not in related_ids:
            errors.append(
                f"{label}: {dep_target} must be declared in related_targets for relation 'related'"
            )
        dep_pack_id = dependency.get("pack_id", dep_target)
        if not isinstance(dep_pack_id, str) or dep_pack_id != dep_target:
            errors.append(f"{label}: pack_id must equal dependency target (one pack per subtopic)")
        dep_revision = dependency.get("revision")
        if dep_revision is not None and (
            not isinstance(dep_revision, int) or isinstance(dep_revision, bool) or dep_revision < 1
        ):
            errors.append(f"{label}: revision must be a positive integer when provided")
        if dependency.get("digest") is not None and (
            not isinstance(dependency.get("digest"), str) or not dependency["digest"].strip()
        ):
            errors.append(f"{label}: digest must be a non-empty string when provided")

    return errors, diagnostics


def validate_pack_review_result(result, *, pack_id: str, revision: int,
                                content_digest: str, author: str,
                                policy: dict | None = None,
                                as_of: datetime | None = None) -> dict:
    """Validate an independent knowledge-pack review result (schema version 1)."""

    cfg = knowledge_pack_policy(policy)
    errors: list[str] = []

    def text_field(obj, field: str, label: str) -> str:
        value = obj.get(field) if isinstance(obj, dict) else None
        if not isinstance(value, str) or not value.strip():
            errors.append(f"{label}.{field} must be a non-empty string")
            return ""
        return value.strip()

    if not isinstance(result, dict):
        raise ValueError("knowledge pack review result must be a JSON object")
    if result.get("schema_version") != int(cfg.get("review_result_schema_version", 1)):
        errors.append(
            f"schema_version must be {int(cfg.get('review_result_schema_version', 1))}"
        )
    if result.get("pack_id") != pack_id:
        errors.append(f"pack_id must match {pack_id!r}")
    if result.get("revision") != revision:
        errors.append(f"revision must match {revision}")
    if result.get("content_digest") != content_digest:
        errors.append(f"content_digest must match the reviewed revision ({content_digest})")
    reviewer = result.get("reviewer")
    if isinstance(reviewer, str):
        reviewer = {"identity": reviewer}
    if not isinstance(reviewer, dict):
        errors.append("reviewer must be an identity string or object")
        reviewer = {}
    identity = text_field(reviewer, "identity", "reviewer")
    kind = reviewer.get("kind") or "fresh_read_only_agent"
    if not isinstance(kind, str) or not kind.strip():
        errors.append("reviewer.kind must be a non-empty string")
        kind = ""
    if reviewer.get("fresh_context") is False:
        errors.append("reviewer.fresh_context must not be false")
    if identity and author and identity.strip().casefold() == author.strip().casefold():
        errors.append("reviewer must be independent from the pack author (identity differs)")
    if identity and identity.strip().casefold() in {"system", "author", "assistant"}:
        errors.append("reviewer identity must identify an independent reviewer")
    decision = result.get("decision")
    if decision not in REVIEW_DECISIONS:
        errors.append(f"decision must be one of: {', '.join(REVIEW_DECISIONS)}")
    reviewed_at = result.get("reviewed_at") or result.get("completed_at")
    parsed_reviewed = parse_aware_time(reviewed_at)
    if parsed_reviewed is None:
        errors.append("reviewed_at or completed_at must be an explicit aware ISO timestamp")
        reviewed_at = ""
    else:
        reviewed_at = iso(parsed_reviewed)
    for field in ("started_at", "completed_at"):
        value = result.get(field)
        if value is not None and parse_aware_time(value) is None:
            errors.append(f"{field} must be an aware ISO timestamp")
    summary = result.get("summary")
    if summary is not None and not isinstance(summary, str):
        errors.append("summary must be a string")
    checks = result.get("checks")
    normalized_checks = []
    if checks is not None:
        if not isinstance(checks, list):
            errors.append("checks must be a list")
            checks = []
        for index, check in enumerate(checks):
            label = f"checks[{index}]"
            if not isinstance(check, dict):
                errors.append(f"{label} must be an object")
                continue
            check_id = text_field(check, "id", label)
            passed = check.get("passed")
            if not isinstance(passed, bool):
                errors.append(f"{label}.passed must be a boolean")
            notes = check.get("notes", "")
            if not isinstance(notes, str):
                errors.append(f"{label}.notes must be a string")
            normalized_checks.append({
                "id": check_id,
                "passed": bool(passed),
                "notes": notes,
            })
    findings = result.get("findings", [])
    if not isinstance(findings, list):
        errors.append("findings must be a list")
        findings = []
    normalized_findings = []
    seen_ids = set()
    for index, finding in enumerate(findings):
        label = f"findings[{index}]"
        if not isinstance(finding, dict):
            errors.append(f"{label} must be an object")
            continue
        finding_id = finding.get("finding_id")
        if not isinstance(finding_id, str) or not finding_id.strip():
            errors.append(f"{label}.finding_id is required")
            finding_id = f"pf-{index + 1}"
        elif finding_id in seen_ids:
            errors.append(f"{label}.finding_id is duplicated")
        seen_ids.add(finding_id)
        severity = finding.get("severity")
        if severity not in REVIEW_FINDING_SEVERITIES:
            errors.append(f"{label}.severity must be one of {', '.join(REVIEW_FINDING_SEVERITIES)}")
        status = finding.get("status", "open")
        if status not in REVIEW_FINDING_STATUSES:
            errors.append(f"{label}.status must be open or resolved")
        finding_summary = text_field(finding, "summary", label)
        detail = finding.get("detail", "")
        if not isinstance(detail, str):
            errors.append(f"{label}.detail must be a string")
        resolution = finding.get("resolution")
        resolved_at = finding.get("resolved_at")
        if status == "resolved":
            if not isinstance(resolution, str) or not resolution.strip():
                errors.append(f"{label}.resolution is required when resolved")
            if parse_aware_time(resolved_at) is None:
                errors.append(f"{label}.resolved_at must be an aware ISO timestamp when resolved")
            resolved_at = iso(parse_aware_time(resolved_at)) if parse_aware_time(resolved_at) else resolved_at
        elif resolved_at is not None:
            errors.append(f"{label}: open finding cannot have resolved_at")
        normalized_findings.append({
            "finding_id": finding_id,
            "severity": severity,
            "status": status,
            "summary": finding_summary,
            "detail": detail,
            "affected_artifacts": list(finding.get("affected_artifacts") or []),
            "resolution": resolution if status == "resolved" else None,
            "resolved_at": resolved_at if status == "resolved" else None,
        })
    blocking = set(cfg.get("blocking_severities") or ["high", "medium"])
    open_blocking = [
        item for item in normalized_findings
        if item["status"] == "open" and item["severity"] in blocking
    ]
    failed_checks = [item for item in normalized_checks if not item["passed"]]
    if decision == "approve":
        if open_blocking:
            errors.append(
                "approve decision cannot have open blocking findings: "
                + ", ".join(
                    f"{item['finding_id']} ({item['severity']})" for item in open_blocking
                )
            )
        if failed_checks:
            errors.append(
                "approve decision requires all reviewer checks to pass: "
                + ", ".join(item["id"] for item in failed_checks)
            )
    if errors:
        raise ValueError("; ".join(errors[:20]))
    return {
        "schema_version": 1,
        "pack_id": pack_id,
        "revision": revision,
        "content_digest": content_digest,
        "reviewer": {
            "identity": identity,
            "kind": kind,
            "fresh_context": True,
            **({"model": reviewer.get("model")} if reviewer.get("model") else {}),
            **({"run_id": reviewer.get("run_id")} if reviewer.get("run_id") else {}),
        },
        "reviewer_identity": identity,
        "reviewer_kind": kind,
        "fresh_context": True,
        "decision": decision,
        "reviewed_at": reviewed_at,
        "started_at": result.get("started_at"),
        "completed_at": result.get("completed_at"),
        "summary": (summary or "").strip() if isinstance(summary, str) else "",
        "checks": normalized_checks,
        "findings": normalized_findings,
    }


def open_blocking_findings(findings: list[dict], policy: dict | None) -> list[dict]:
    blocking = set(knowledge_pack_policy(policy).get("blocking_severities") or ["high", "medium"])
    return [
        item for item in findings or []
        if isinstance(item, dict) and item.get("status") == "open"
        and item.get("severity") in blocking
    ]


def export_knowledge_packs_document(repo) -> dict:
    """Deterministic knowledge-pack export document (all revisions and reviews)."""

    packs = []
    all_reviews = repo.list_knowledge_pack_reviews()
    for pack in repo.list_knowledge_packs():
        pack = {
            key: value for key, value in pack.items()
            if key not in {"revisions", "reviews"}
        }
        revisions = repo.list_knowledge_pack_revisions(pack_id=pack["pack_id"])
        reviews = [
            review for review in all_reviews if review.get("pack_id") == pack["pack_id"]
        ]
        packs.append({
            **pack,
            "revisions": revisions,
            "reviews": reviews,
        })
    return {"schema_version": KNOWLEDGE_PACK_SCHEMA_VERSION, "packs": packs}


def _insert_export_document_conn(conn, document: dict) -> dict:
    """Insert a validated knowledge-pack export document using raw SQL."""

    if not isinstance(document, dict) or document.get("schema_version") != KNOWLEDGE_PACK_SCHEMA_VERSION:
        raise StoreError(
            f"knowledge pack export must be an object with schema_version {KNOWLEDGE_PACK_SCHEMA_VERSION}"
        )
    packs = document.get("packs")
    if not isinstance(packs, list):
        raise StoreError("knowledge pack export packs must be a list")
    inserted = {"knowledge_packs": 0, "knowledge_pack_revisions": 0, "knowledge_pack_reviews": 0}
    for pack in packs:
        if not isinstance(pack, dict):
            raise StoreError("knowledge pack export entry must be an object")
        pack_id = pack.get("pack_id")
        target = pack.get("target")
        if not isinstance(pack_id, str) or not pack_id.strip():
            raise StoreError("knowledge pack export entry missing pack_id")
        if not isinstance(target, str) or not target.strip():
            raise StoreError(f"knowledge pack {pack_id}: missing target")
        if pack.get("status") not in PACK_STATUSES:
            raise StoreError(f"knowledge pack {pack_id}: invalid status {pack.get('status')!r}")
        existing_pack = conn.execute(
            "SELECT created_at FROM knowledge_packs WHERE pack_id = ?", (pack_id,)
        ).fetchone()
        now = iso(now_utc())
        created_at = (existing_pack["created_at"] if existing_pack is not None
                      else pack.get("created_at") or now)
        updated_at = pack.get("updated_at") or now
        record = {
            key: value for key, value in pack.items()
            if key not in {"revisions", "reviews"}
        }
        record = json.loads(canonical_json(record))
        record["created_at"] = created_at
        conn.execute(
            "INSERT INTO knowledge_packs(pack_id, target, active_revision, latest_revision, status, "
            "data, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(pack_id) DO UPDATE SET target=excluded.target, "
            "active_revision=excluded.active_revision, latest_revision=excluded.latest_revision, "
            "status=excluded.status, data=excluded.data, updated_at=excluded.updated_at",
            (
                pack_id, target, pack.get("active_revision"),
                int(pack.get("latest_revision") or 0), pack.get("status"),
                canonical_json(record), created_at, updated_at,
            ),
        )
        inserted["knowledge_packs"] += 1
        revisions = pack.get("revisions") or []
        for revision in revisions:
            if not isinstance(revision, dict):
                raise StoreError(f"knowledge pack {pack_id}: revision entry must be an object")
            rev_number = revision.get("revision")
            if not isinstance(rev_number, int) or isinstance(rev_number, bool) or rev_number < 1:
                raise StoreError(f"knowledge pack {pack_id}: revision must be a positive integer")
            rev_record = dict(revision)
            # Verify immutable digest fields before storing.
            expected_content = pack_content_digest(rev_record)
            if rev_record.get("content_digest") != expected_content:
                raise StoreError(
                    f"knowledge pack {pack_id} r{rev_number}: content_digest does not match content"
                )
            expected_digest = pack_revision_digest(
                pack_id, target, rev_number, expected_content
            )
            if rev_record.get("digest") != expected_digest:
                raise StoreError(
                    f"knowledge pack {pack_id} r{rev_number}: digest does not match identity"
                )
            checksums = rev_record.get("source_checksums") or {}
            conn.execute(
                "INSERT INTO knowledge_pack_revisions(pack_id, revision, revision_id, schema_version, "
                "target, digest, content_digest, status, author, curriculum_fingerprint, valid_until, "
                "created_at, reviewed_at, published_at, superseded_at, status_reason, stale_at, "
                "stale_reason, stale_by_correction, source_checksums_json, data) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(pack_id, revision) DO UPDATE SET revision_id=excluded.revision_id, "
                "schema_version=excluded.schema_version, target=excluded.target, digest=excluded.digest, "
                "content_digest=excluded.content_digest, status=excluded.status, author=excluded.author, "
                "curriculum_fingerprint=excluded.curriculum_fingerprint, valid_until=excluded.valid_until, "
                "reviewed_at=excluded.reviewed_at, published_at=excluded.published_at, "
                "superseded_at=excluded.superseded_at, status_reason=excluded.status_reason, "
                "stale_at=excluded.stale_at, stale_reason=excluded.stale_reason, "
                "stale_by_correction=excluded.stale_by_correction, "
                "source_checksums_json=excluded.source_checksums_json, data=excluded.data",
                (
                    pack_id, rev_number,
                    rev_record.get("revision_id") or f"kpr-{pack_id}-r{rev_number}",
                    int(rev_record.get("schema_version") or 1), target,
                    rev_record.get("digest"), rev_record.get("content_digest"),
                    rev_record.get("status") or "draft", rev_record.get("author") or "",
                    rev_record.get("curriculum_fingerprint") or "",
                    rev_record.get("valid_until"), rev_record.get("created_at") or now,
                    rev_record.get("reviewed_at"), rev_record.get("published_at"),
                    rev_record.get("superseded_at"), rev_record.get("status_reason"),
                    rev_record.get("stale_at"), rev_record.get("stale_reason"),
                    rev_record.get("stale_by_correction"), canonical_json(checksums),
                    canonical_json(rev_record),
                ),
            )
            inserted["knowledge_pack_revisions"] += 1
            conn.execute(
                "DELETE FROM knowledge_pack_claims WHERE pack_id = ? AND revision = ?",
                (pack_id, rev_number),
            )
            for position, claim in enumerate(rev_record.get("claims") or []):
                if not isinstance(claim, dict):
                    continue
                conn.execute(
                    "INSERT INTO knowledge_pack_claims(pack_id, revision, claim_id, position, "
                    "claim_type, statement, scope_json, source_ids_json, locators_json, data) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        pack_id, rev_number, str(claim.get("claim_id") or ""), position,
                        str(claim.get("claim_type") or ""), str(claim.get("statement") or ""),
                        canonical_json(claim.get("scope") or {}),
                        canonical_json(claim.get("source_ids") or []),
                        canonical_json(claim.get("locators") or []), canonical_json(claim),
                    ),
                )
            conn.execute(
                "DELETE FROM knowledge_pack_dependencies WHERE pack_id = ? AND revision = ?",
                (pack_id, rev_number),
            )
            for position, dependency in enumerate(rev_record.get("dependencies") or []):
                if not isinstance(dependency, dict):
                    continue
                conn.execute(
                    "INSERT INTO knowledge_pack_dependencies(pack_id, revision, position, relation, "
                    "target, dep_pack_id, dep_revision, dep_digest, data) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        pack_id, rev_number, position, str(dependency.get("relation") or "related"),
                        str(dependency.get("target") or ""),
                        str(dependency.get("pack_id") or dependency.get("target") or ""),
                        dependency.get("revision"), dependency.get("digest"),
                        canonical_json(dependency),
                    ),
                )
        for review in pack.get("reviews") or []:
            if not isinstance(review, dict):
                raise StoreError(f"knowledge pack {pack_id}: review entry must be an object")
            review_id = review.get("review_id")
            if not isinstance(review_id, str) or not review_id.strip():
                review_id = f"kprev-{uuid.uuid4().hex[:12]}"
                review["review_id"] = review_id
            review_record = dict(review)
            conn.execute(
                "INSERT INTO knowledge_pack_reviews(review_id, pack_id, revision, content_digest, "
                "reviewer_identity, reviewer_kind, fresh_context, decision, reviewed_at, "
                "findings_json, data, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(review_id) DO UPDATE SET content_digest=excluded.content_digest, "
                "reviewer_identity=excluded.reviewer_identity, reviewer_kind=excluded.reviewer_kind, "
                "fresh_context=excluded.fresh_context, decision=excluded.decision, "
                "reviewed_at=excluded.reviewed_at, findings_json=excluded.findings_json, "
                "data=excluded.data",
                (
                    review_id, pack_id, int(review.get("revision") or 0),
                    str(review.get("content_digest") or ""),
                    str(review.get("reviewer_identity") or (review.get("reviewer") or {}).get("identity") or ""),
                    str(review.get("reviewer_kind") or (review.get("reviewer") or {}).get("kind") or "fresh_read_only_agent"),
                    1 if (review.get("fresh_context") is not False) else 0,
                    str(review.get("decision") or ""), str(review.get("reviewed_at") or ""),
                    canonical_json(review.get("findings") or []),
                    canonical_json(review_record),
                    review.get("created_at") or review.get("reviewed_at") or iso(now_utc()),
                ),
            )
            inserted["knowledge_pack_reviews"] += 1
    return inserted


def backfill_knowledge_packs_conn(conn, root: Path) -> int:
    """Populate v7 pack tables from knowledge_packs/export.json on upgrade."""

    existing = conn.execute("SELECT COUNT(*) AS n FROM knowledge_packs").fetchone()
    count = int(existing[0] if isinstance(existing, tuple) else existing["n"])
    if count > 0:
        return 0
    export_path = Path(root) / "knowledge_packs" / "export.json"
    if not export_path.is_file():
        return 0
    document = load_json(export_path)
    inserted = _insert_export_document_conn(conn, document)
    return inserted["knowledge_packs"]


def import_export_document_conn(conn, document: dict, *, merge: bool = False) -> dict:
    if not merge:
        conn.execute("DELETE FROM knowledge_pack_reviews")
        conn.execute("DELETE FROM knowledge_pack_dependencies")
        conn.execute("DELETE FROM knowledge_pack_claims")
        conn.execute("DELETE FROM knowledge_pack_revisions")
        conn.execute("DELETE FROM knowledge_packs")
    return _insert_export_document_conn(conn, document)


class KnowledgePackMixin:
    # -- repository helpers ---------------------------------------------
    def _pack_repo(self):
        return self._active_tx if self._active_tx is not None else self.store

    def _pack_policy(self) -> dict:
        return knowledge_pack_policy(self.policy)

    def _pack_snapshot_path(self) -> tuple[str, Path]:
        relative = self._pack_policy().get("export_path") or "knowledge_packs/export.json"
        return relative, self.root / relative

    def _pack_list_records(self) -> list[dict]:
        repo = self._pack_repo()
        if hasattr(repo, "list_knowledge_packs"):
            return repo.list_knowledge_packs()
        return []

    def _pack_get_record(self, pack_id: str) -> dict | None:
        repo = self._pack_repo()
        if hasattr(repo, "get_knowledge_pack"):
            return repo.get_knowledge_pack(pack_id)
        return None

    def _pack_list_revisions(self, pack_id: str | None = None,
                             status: str | None = None) -> list[dict]:
        repo = self._pack_repo()
        if hasattr(repo, "list_knowledge_pack_revisions"):
            return repo.list_knowledge_pack_revisions(pack_id=pack_id, status=status)
        return []

    def _pack_get_revision(self, pack_id: str, revision: int) -> dict | None:
        repo = self._pack_repo()
        if hasattr(repo, "get_knowledge_pack_revision"):
            return repo.get_knowledge_pack_revision(pack_id, revision)
        return None

    def _pack_list_reviews(self, pack_id: str | None = None,
                           revision: int | None = None) -> list[dict]:
        repo = self._pack_repo()
        if hasattr(repo, "list_knowledge_pack_reviews"):
            return repo.list_knowledge_pack_reviews(pack_id=pack_id, revision=revision)
        return []

    def _pack_resolve_id(self, target_or_pack: str) -> str:
        if target_or_pack in getattr(self, "index", {}):
            return target_or_pack
        if self._pack_get_record(target_or_pack) is not None:
            return target_or_pack
        raise ValueError(f"unknown knowledge pack or target {target_or_pack!r}")

    def _pack_validate(self, record: dict, *, check_sources_fresh: bool = True,
                       as_of: datetime | None = None) -> list[str]:
        errors, _diagnostics = validate_pack_content(
            record, index=self.index, source_map=self._source_map(), policy=self.policy,
            as_of=as_of or now_utc(), check_sources_fresh=check_sources_fresh,
        )
        errors.extend(validate_knowledge_pack_policy(self.policy))
        return errors

    def _pack_curriculum_fingerprint(self, target: str) -> str:
        return curriculum_target_fingerprint(self.index, target)

    # -- freshness, trust, and lifecycle propagation --------------------
    def _pack_freshness(self, revision: dict, *, as_of: datetime | None = None,
                        include_dependencies: bool = True) -> dict:
        at = as_of or now_utc()
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        today = at.astimezone(timezone.utc).date()
        cfg = self._pack_policy()
        reasons: list[str] = []
        status = revision.get("status")
        if status in {"stale", "quarantined", "superseded"}:
            reasons.append(f"status:{status}")
        target = revision.get("target") or revision.get("pack_id")
        current_curriculum = self._pack_curriculum_fingerprint(target)
        if not current_curriculum or revision.get("curriculum_fingerprint") != current_curriculum:
            reasons.append("curriculum_changed")
        valid_until = _parse_date(revision.get("valid_until"))
        if valid_until is not None and today > valid_until:
            reasons.append("valid_until_passed")
        reviewed = _parse_date(revision.get("reviewed_at") or revision.get("created_at"))
        age_days = (today - reviewed).days if reviewed else None
        if age_days is not None and age_days > int(cfg.get("fresh_after_days", 365)):
            reasons.append(f"review_age_exceeds_{int(cfg.get('fresh_after_days', 365))}_days")
        source_map = self._source_map()
        recorded = revision.get("source_checksums") if isinstance(revision.get("source_checksums"), dict) else {}
        for source_id in revision.get("sources") or []:
            source = source_map.get(source_id)
            if source is None:
                reasons.append(f"source_missing:{source_id}")
                continue
            if source.get("status") != "active":
                reasons.append(f"source_inactive:{source_id}:{source.get('status')}")
            from .sources import source_freshness
            freshness = source_freshness(source, as_of=at, policy=self.policy)
            if freshness["stale"]:
                reasons.append(f"source_stale:{source_id}:{','.join(freshness['reasons'])}")
            if recorded.get(source_id) != data_checksum(source):
                reasons.append(f"source_changed:{source_id}")
        if include_dependencies:
            for dependency in revision.get("dependencies") or []:
                if not isinstance(dependency, dict):
                    continue
                dep_target = dependency.get("target")
                dep_pack_id = dependency.get("pack_id") or dep_target
                dep_pack = self._pack_get_record(dep_pack_id)
                if dep_pack is None:
                    reasons.append(f"dependency_missing:{dep_target}")
                    continue
                dep_revision_number = dependency.get("revision")
                if dep_revision_number is None:
                    dep_revision_number = dep_pack.get("active_revision")
                if dep_revision_number is None:
                    reasons.append(f"dependency_no_active_revision:{dep_target}")
                    continue
                dep_revision = self._pack_get_revision(dep_pack_id, int(dep_revision_number))
                if dep_revision is None:
                    reasons.append(f"dependency_revision_missing:{dep_target}:r{dep_revision_number}")
                    continue
                if dep_revision.get("status") != "active":
                    reasons.append(f"dependency_not_active:{dep_target}:r{dep_revision.get('status')}")
                if dependency.get("digest") and dependency["digest"] != dep_revision.get("digest"):
                    reasons.append(f"dependency_digest_changed:{dep_target}")
                dep_freshness = self._pack_freshness(
                    dep_revision, as_of=at, include_dependencies=False,
                )
                if not dep_freshness["fresh"]:
                    reasons.append(f"dependency_stale:{dep_target}")
        return {
            "fresh": not reasons,
            "stale": bool(reasons),
            "reasons": reasons,
            "checked_at": iso(at),
            "valid_until": revision.get("valid_until"),
            "review_age_days": age_days,
        }

    def _pack_latest_review(self, pack_id: str, revision: int) -> dict | None:
        reviews = self._pack_list_reviews(pack_id=pack_id, revision=revision)
        return reviews[-1] if reviews else None

    def _pack_trust_state(self, revision: dict | None, *, as_of: datetime | None = None,
                          include_dependencies: bool = True) -> dict:
        if revision is None:
            return {
                "trusted": False,
                "reasons": ["no_revision"],
                "validation": {"valid": False, "errors": ["no revision"]},
                "freshness": {"fresh": False, "stale": True, "reasons": ["no_revision"]},
                "review": None,
            }
        cfg = self._pack_policy()
        errors = self._pack_validate(revision, check_sources_fresh=True, as_of=as_of)
        freshness = self._pack_freshness(
            revision, as_of=as_of, include_dependencies=include_dependencies
        )
        reasons: list[str] = []
        if revision.get("status") != "active":
            reasons.append(f"status:{revision.get('status')}")
        if errors:
            reasons.extend(f"invalid:{error}" for error in errors[:5])
        reasons.extend(f"stale:{reason}" for reason in freshness["reasons"])
        review = self._pack_latest_review(revision["pack_id"], revision["revision"])
        if review is None:
            reasons.append("missing_independent_review")
        else:
            if (
                review.get("decision") != "approve"
                or review.get("content_digest") != revision.get("content_digest")
            ):
                reasons.append("latest_review_not_approve_for_digest")
            if str(review.get("reviewer_identity") or "").strip().casefold() == str(
                revision.get("author") or ""
            ).strip().casefold():
                reasons.append("reviewer_not_independent")
            if not review.get("fresh_context"):
                reasons.append("review_not_fresh_context")
            blocking = open_blocking_findings(review.get("findings") or [], self.policy)
            if blocking:
                reasons.append("open_blocking_review_findings")
        trusted = not reasons
        return {
            "trusted": trusted,
            "reasons": reasons,
            "validation": {"valid": not errors, "errors": errors},
            "freshness": freshness,
            "review": review,
        }

    def _propagate_pack_staleness(self, reason: str, *, as_of: datetime | None = None) -> list[str]:
        """Mark source/curriculum/dependency-invalidated active/reviewed packs stale
        and propagate a correction to dependent content and assessment evidence."""

        tx = self._active_tx
        if tx is None:
            raise RuntimeError("knowledge pack propagation requires a transaction")
        at = as_of or now_utc()
        now_iso = iso(at)
        newly_stale: dict[str, dict] = {}
        # Iterate to a fixed point so stale dependencies cascade.
        for _ in range(20):
            changed = False
            for revision in tx.list_knowledge_pack_revisions():
                if revision.get("status") not in {"active", "reviewed"}:
                    continue
                fresh_reasons = self._pack_freshness(revision, as_of=at)["reasons"]
                source_reasons = [
                    item for item in fresh_reasons
                    if not item.startswith("status:") and not item.startswith("dependency_")
                ]
                dep_reasons = [item for item in fresh_reasons if item.startswith("dependency_")]
                if not fresh_reasons:
                    continue
                if revision.get("status") == "active" and not (
                    source_reasons or dep_reasons
                ):
                    continue
                updated = dict(revision)
                updated["status"] = "stale"
                updated["stale_at"] = now_iso
                updated["stale_reason"] = f"{reason}: {'; '.join(fresh_reasons)}"
                updated["status_reason"] = updated["stale_reason"]
                tx.save_knowledge_pack_revision(updated)
                pack = tx.get_knowledge_pack(revision["pack_id"])
                if pack is not None:
                    pack = dict(pack)
                    if pack.get("active_revision") == revision["revision"]:
                        pack["active_revision"] = None
                    pack["status"] = "stale"
                    pack["updated_at"] = now_iso
                    tx.save_knowledge_pack(pack)
                newly_stale[revision["pack_id"]] = updated
                tx.append_event({
                    "event_id": uuid.uuid4().hex[:12],
                    "timestamp": now_iso,
                    "type": "knowledge_pack_stale",
                    "message": (
                        f"Knowledge pack {revision['pack_id']} r{revision['revision']} marked stale: "
                        f"{'; '.join(fresh_reasons)}"
                    ),
                    "session_id": None,
                    "mode": "standalone",
                    "targets": [revision.get("target")] if revision.get("target") in self.index else [],
                    "subjects": [self.index[revision["target"]][0]["id"]] if revision.get("target") in self.index else [],
                    "data": {
                        "pack_id": revision["pack_id"],
                        "target": revision.get("target"),
                        "revision": revision["revision"],
                        "reasons": fresh_reasons,
                        "reason": reason,
                        "stale_at": now_iso,
                    },
                })
                changed = True
            if not changed:
                break
        if newly_stale:
            targets = sorted({
                item.get("target") for item in newly_stale.values()
                if item.get("target") in self.index
            })
            if targets:
                # A correction records stale dependent content and evidence without
                # rewriting original sessions/history.
                self.correction(
                    f"Knowledge pack invalidated ({reason}): "
                    + ", ".join(sorted(newly_stale)),
                    targets=targets,
                    packs=sorted(newly_stale),
                    actor="system:knowledge-pack",
                )
            self._mark_dirty("knowledge_packs")
            self._mark_dirty("activity")
        return sorted(newly_stale)

    def _invalidate_knowledge_packs_after_source_change(self) -> list[str]:
        return self._propagate_pack_staleness("source registry changed")

    def _invalidate_knowledge_packs_after_sync(self) -> list[str]:
        return self._propagate_pack_staleness("curriculum or policy synced")

    # -- query/context helpers ------------------------------------------
    def knowledge_pack_list(self, *, subject: str | None = None,
                            status: str | None = None,
                            target: str | None = None) -> list[dict]:
        if status is not None and status not in PACK_STATUSES:
            raise ValueError(f"status must be one of: {', '.join(PACK_STATUSES)}")
        results = []
        for pack in self._pack_list_records():
            if target is not None and pack.get("target") != target:
                continue
            if subject is not None:
                if pack.get("target") not in self.index:
                    continue
                if self.index[pack["target"]][0].get("id") != subject:
                    continue
            effective_status = pack.get("status")
            active_revision = None
            if pack.get("active_revision") is not None:
                active_revision = self._pack_get_revision(pack["pack_id"], int(pack["active_revision"]))
                if active_revision is not None:
                    trust = self._pack_trust_state(active_revision)
                    if not trust["trusted"]:
                        effective_status = "stale" if trust["freshness"]["stale"] else "invalid"
            if status is not None and effective_status != status:
                continue
            revisions = self._pack_list_revisions(pack_id=pack["pack_id"])
            latest = revisions[-1] if revisions else None
            results.append({
                **pack,
                "effective_status": effective_status,
                "latest_revision_record": latest,
                "revision_count": len(revisions),
            })
        return results

    def knowledge_pack_show(self, target_or_pack: str, revision: int | None = None) -> dict:
        pack_id = self._pack_resolve_id(target_or_pack)
        pack = self._pack_get_record(pack_id)
        if pack is None:
            raise ValueError(f"unknown knowledge pack {target_or_pack!r}")
        revisions = self._pack_list_revisions(pack_id=pack_id)
        reviews = self._pack_list_reviews(pack_id=pack_id)
        selected = None
        if revision is not None:
            selected = self._pack_get_revision(pack_id, int(revision))
            if selected is None:
                raise ValueError(f"unknown knowledge pack revision {pack_id} r{revision}")
        elif pack.get("active_revision") is not None:
            selected = self._pack_get_revision(pack_id, int(pack["active_revision"]))
        elif revisions:
            selected = revisions[-1]
        active_revision = None
        if pack.get("active_revision") is not None:
            active_revision = self._pack_get_revision(pack_id, int(pack["active_revision"]))
        return {
            **pack,
            "selected_revision": selected,
            "active_revision_record": active_revision,
            "trust": self._pack_trust_state(active_revision) if active_revision else None,
            "revisions": revisions,
            "reviews": reviews,
        }

    def knowledge_pack_validate(self, target_or_pack: str, revision: int | None = None) -> dict:
        pack_id = self._pack_resolve_id(target_or_pack)
        revisions = self._pack_list_revisions(pack_id=pack_id)
        if revision is not None:
            selected = self._pack_get_revision(pack_id, int(revision))
            if selected is None:
                raise ValueError(f"unknown knowledge pack revision {pack_id} r{revision}")
            revisions = [selected]
        elif not revisions:
            raise ValueError(f"unknown knowledge pack {target_or_pack!r}")
        else:
            pack = self._pack_get_record(pack_id)
            if pack and pack.get("latest_revision"):
                revisions = [self._pack_get_revision(pack_id, int(pack["latest_revision"]))]
        items = []
        all_errors: list[str] = []
        for item in revisions:
            if item is None:
                continue
            errors = self._pack_validate(item, check_sources_fresh=True)
            freshness = self._pack_freshness(item)
            items.append({
                "pack_id": item["pack_id"],
                "target": item.get("target"),
                "revision": item["revision"],
                "content_digest": item.get("content_digest"),
                "status": item.get("status"),
                "valid": not errors,
                "errors": errors,
                "freshness": freshness,
            })
            all_errors.extend(f"{item['pack_id']} r{item['revision']}: {error}" for error in errors)
        return {
            "ok": not all_errors,
            "pack_id": pack_id,
            "validations": items,
            "errors": all_errors,
        }

    def active_knowledge_pack(self, target: str, *, as_of: datetime | None = None) -> dict | None:
        pack = self._pack_get_record(target)
        if pack is None or pack.get("active_revision") is None:
            return None
        revision = self._pack_get_revision(target, int(pack["active_revision"]))
        if revision is None:
            return None
        trust = self._pack_trust_state(revision, as_of=as_of)
        return {
            "pack": pack,
            "revision": revision,
            "trust": trust,
            "trusted": trust["trusted"],
        }

    def current_pack_binding(self, target: str, *, as_of: datetime | None = None) -> dict | None:
        active = self.active_knowledge_pack(target, as_of=as_of)
        if active is None or not active["trusted"]:
            return None
        revision = active["revision"]
        return {
            "pack_id": revision["pack_id"],
            "target": revision.get("target"),
            "revision": int(revision["revision"]),
            "digest": revision.get("digest"),
            "content_digest": revision.get("content_digest"),
        }

    def session_pack_binding(self, target: str, session: dict | None = None) -> dict | None:
        """Pack provenance bound to a session/preflight (or current trusted pack)."""

        if session is None:
            try:
                session = self.current_session()
            except Exception:
                session = None
        if isinstance(session, dict):
            bindings = session.get("knowledge_packs")
            if isinstance(bindings, dict):
                binding = bindings.get(target)
                if isinstance(binding, dict):
                    return json.loads(json.dumps(binding))
                if target in bindings:
                    return None
        return self.current_pack_binding(target)

    def content_pack_binding(self, target: str, session: dict | None = None) -> dict | None:
        return self.session_pack_binding(target, session)

    def resolve_content_sources(self, target: str, sources: list[str] | None,
                                session: dict | None = None) -> list[str]:
        """Explicit sources win; otherwise active pack sources, then curriculum sources."""

        if sources is not None:
            return [
                str(item).strip() for item in sources
                if str(item).strip()
            ]
        binding = self.session_pack_binding(target, session)
        if binding is not None:
            revision = self._pack_get_revision(binding["pack_id"], int(binding["revision"]))
            if revision is not None and revision.get("sources"):
                source_map = self._source_map()
                technical = {
                    "technical_semantics", "implementation_behavior",
                    "quantitative", "default_value", "exclusivity", "performance",
                }
                chosen = [
                    str(item).strip() for item in revision.get("sources") or []
                    if str(item).strip()
                    and technical.intersection(
                        set((source_map.get(str(item).strip()) or {}).get("capabilities") or [])
                    )
                ]
                return chosen or [
                    str(item).strip() for item in revision.get("sources") or []
                    if str(item).strip()
                ]
        if target in getattr(self, "index", {}):
            return [
                str(item).strip()
                for item in (self.index[target][2].get("source_ids") or [])
                if str(item).strip()
            ]
        return []

    def active_pack_trusted_for(self, target: str, binding: dict | None,
                                *, as_of: datetime | None = None) -> tuple[bool, list[str]]:
        """Check whether a content/assessment provenance binding is still trusted."""

        if not isinstance(binding, dict):
            return False, [f"no knowledge-pack provenance for target {target}"]
        active = self.active_knowledge_pack(target, as_of=as_of)
        if active is None:
            return False, [f"no current knowledge pack for {target}"]
        if not active["trusted"]:
            return False, [
                f"current knowledge pack {target} is not trusted: "
                + "; ".join(active["trust"]["reasons"][:5])
            ]
        revision = active["revision"]
        reasons = []
        if binding.get("pack_id") != revision.get("pack_id"):
            reasons.append("pack_id mismatch")
        if binding.get("revision") != int(revision.get("revision")):
            reasons.append("revision mismatch")
        if binding.get("digest") != revision.get("digest"):
            reasons.append("digest mismatch")
        if reasons:
            return False, [
                f"content knowledge-pack provenance does not match current trusted pack "
                f"{revision.get('pack_id')} r{revision.get('revision')}: {', '.join(reasons)}"
            ]
        return True, []

    def knowledge_pack_context(self, target: str, *, as_of: datetime | None = None) -> tuple[dict, str]:
        """Preflight integration: active reviewed pack as canonical teaching input."""

        cfg = self._pack_policy()
        boundary = {
            "integration_version": 2,
            "authority": "state/study.db knowledge_packs + knowledge_pack_revisions/reviews; knowledge_packs/export.json is the reproducible export/rollback view",
            "schema_version": KNOWLEDGE_PACK_SCHEMA_VERSION,
            "pack_granularity": "one canonical subtopic-level pack per target; topic/curriculum views aggregate packs",
            "layers": list(LAYERS),
            "content_mix": [
                "reviewed_project_explanations",
                "structured_scope_validated_claims",
                "precise_source_locators",
                "bounded_licensed_excerpts",
            ],
            "trust_rubric": {
                "requires_independent_review": True,
                "reviewer_must_differ_from_author": True,
                "requires_maintainer_publish": True,
                "blocking_severities": list(cfg.get("blocking_severities") or ["high", "medium"]),
                "requires_active_fresh_sources_and_supported_claims": True,
            },
            "file_convention": "knowledge_packs/<subtopic-id>.json (authored import input); knowledge_packs/export.json (generated export)",
        }
        fallback_description = (
            "Provisional instruction only: use the curriculum outcomes, prerequisites, SQLite "
            "source registry views, and preflight scope; durable notes/cards/glossary/artifacts/"
            "assessment evidence remain unverified drafts and cannot be approved or verified "
            "through the normal path until a current reviewed knowledge pack exists."
        )
        pack = self._pack_get_record(target)
        if pack is None:
            return {
                "integration_version": 2,
                "schema_version": KNOWLEDGE_PACK_SCHEMA_VERSION,
                "status": "not_available",
                "provider": None,
                "pack_id": None,
                "target": target,
                "revision": None,
                "digest": None,
                "trusted": False,
                "pack": None,
                "sources": [],
                "claim_validation": {"checked": False, "valid": False, "claims": [], "errors": []},
                "freshness": {"fresh": False, "stale": True, "reasons": ["no_current_pack"]},
                "review": None,
                "validation": {"valid": False, "errors": ["no reviewed knowledge pack recorded for target"]},
                "grounding": {
                    "mode": "provisional_ungrounded",
                    "provisional_instruction_allowed": bool(cfg.get("allow_provisional_instruction", False)),
                    "durable_content_verifiable": False,
                    "constraints": _provisional_constraints(
                        bool(cfg.get("allow_provisional_instruction", False))
                    ),
                },
                "fallback": {
                    "strategy": "curriculum_outcomes_plus_resources_and_provisional_instruction",
                    "description": fallback_description,
                },
                "boundary": boundary,
                "notes": "No knowledge pack exists for this target.",
            }, "missing"
        active = self.active_knowledge_pack(target, as_of=as_of)
        revision = active["revision"] if active else None
        if revision is None:
            latest = self._pack_get_revision(pack["pack_id"], int(pack["latest_revision"])) if pack.get("latest_revision") else None
            status = "draft" if latest is None or latest.get("status") == "draft" else str(latest.get("status"))
            return {
                "integration_version": 2,
                "schema_version": KNOWLEDGE_PACK_SCHEMA_VERSION,
                "status": status,
                "provider": "sqlite-knowledge-pack",
                "pack_id": pack["pack_id"],
                "target": target,
                "revision": latest.get("revision") if latest else None,
                "digest": latest.get("digest") if latest else None,
                "trusted": False,
                "pack": None,
                "sources": list((latest or {}).get("sources") or []),
                "claim_validation": {"checked": False, "valid": False, "claims": [], "errors": []},
                "freshness": self._pack_freshness(latest) if latest else {"fresh": False, "stale": True, "reasons": ["no_revision"]},
                "review": self._pack_latest_review(pack["pack_id"], latest.get("revision")) if latest else None,
                "validation": {
                    "valid": False,
                    "errors": [
                        f"no active published pack revision (latest status {status})"
                    ],
                },
                "grounding": {
                    "mode": "provisional_ungrounded",
                    "provisional_instruction_allowed": bool(cfg.get("allow_provisional_instruction", False)),
                    "durable_content_verifiable": False,
                    "constraints": _provisional_constraints(
                        bool(cfg.get("allow_provisional_instruction", False))
                    )[:-1] + [
                        "Complete independent review and maintainer publish for the latest pack revision.",
                    ],
                },
                "fallback": {
                    "strategy": "curriculum_outcomes_plus_resources_and_provisional_instruction",
                    "description": fallback_description,
                },
                "boundary": boundary,
                "notes": f"Knowledge pack {pack['pack_id']} has no current independently reviewed active revision.",
            }, f"untrusted:{pack['pack_id']}:{status}"
        trust = active["trust"]
        validation_errors = trust["validation"]["errors"]
        if trust["trusted"]:
            status = "trusted"
            pack_content = revision
            fallback = None
            claim_validation = {
                "checked": True,
                "valid": True,
                "claims": [
                    {
                        "claim_id": claim.get("claim_id"),
                        "statement": claim.get("statement"),
                        "claim_type": claim.get("claim_type"),
                        "scope": claim.get("scope"),
                        "source_ids": claim.get("source_ids"),
                        "supported": True,
                        "locators": claim.get("locators"),
                    }
                    for claim in revision.get("claims") or []
                ],
                "errors": [],
            }
            trust_review = trust.get("review") or {}
        else:
            if trust["freshness"]["stale"]:
                status = "stale"
            elif validation_errors:
                status = "invalid"
            else:
                status = "quarantined" if revision.get("status") == "quarantined" else "untrusted"
            pack_content = None
            fallback = {
                "strategy": "curriculum_outcomes_plus_resources_and_provisional_instruction",
                "description": fallback_description,
            }
            claim_validation = {
                "checked": True,
                "valid": False,
                "claims": [],
                "errors": list(trust["reasons"]) + validation_errors,
            }
            trust_review = trust.get("review") or {}
        return {
            "integration_version": 2,
            "schema_version": KNOWLEDGE_PACK_SCHEMA_VERSION,
            "status": status,
            "provider": "sqlite-knowledge-pack",
            "pack_id": pack["pack_id"],
            "target": target,
            "revision": revision.get("revision"),
            "digest": revision.get("digest"),
            "content_digest": revision.get("content_digest"),
            "title": revision.get("title"),
            "author": revision.get("author"),
            "trusted": trust["trusted"],
            "pack": pack_content,
            "sources": list(revision.get("sources") or []),
            "source_checksums": revision.get("source_checksums") or {},
            "claim_validation": claim_validation,
            "freshness": trust["freshness"],
            "review": {
                "review_id": trust_review.get("review_id"),
                "reviewer": trust_review.get("reviewer") or {
                    "identity": trust_review.get("reviewer_identity"),
                    "kind": trust_review.get("reviewer_kind"),
                    "fresh_context": trust_review.get("fresh_context"),
                },
                "decision": trust_review.get("decision"),
                "reviewed_at": trust_review.get("reviewed_at"),
                "content_digest": trust_review.get("content_digest"),
                "summary": trust_review.get("summary"),
            } if trust_review else None,
            "validation": trust["validation"],
            "trust_reasons": trust["reasons"],
            "grounding": {
                "mode": "reviewed_pack" if trust["trusted"] else "provisional_ungrounded",
                "provisional_instruction_allowed": bool(cfg.get("allow_provisional_instruction", False)),
                "durable_content_verifiable": bool(trust["trusted"]),
                "constraints": (
                    ["Teach from this active independently reviewed pack; cite pack claims/locators; record pack provenance on content."]
                    if trust["trusted"] else _provisional_constraints(
                        bool(cfg.get("allow_provisional_instruction", False))
                    )[:-1] + [
                        "Refresh, independently review, and publish a current pack revision.",
                    ]
                ),
            },
            "fallback": fallback,
            "boundary": boundary,
            "notes": (
                "Canonical active reviewed knowledge pack loaded as teaching input."
                if trust["trusted"] else
                "Pack is not currently trusted; fallback provisional instruction only."
            ),
        }, (
            f"trusted:{pack['pack_id']}:r{revision['revision']}:{revision.get('digest')}"
            if trust["trusted"] else
            f"untrusted:{pack['pack_id']}:r{revision['revision']}:{revision.get('status')}:{','.join(trust['reasons'][:5])}"
        )

    # -- mutations -------------------------------------------------------
    def import_knowledge_pack(self, record: dict, *, request_id: str | None = None) -> dict:
        if not isinstance(record, dict):
            raise ValueError("knowledge pack must be a JSON object")
        content = normalize_pack_content(record)
        revision_value = record.get("revision")
        if revision_value is not None and (
            not isinstance(revision_value, int) or isinstance(revision_value, bool) or revision_value < 1
        ):
            raise ValueError("revision must be a positive integer when provided")

        def operation():
            tx = self._active_tx
            target = content.get("target")
            if not isinstance(target, str) or target not in self.index:
                raise ValueError(f"unknown target {target!r}")
            if content.get("pack_id") != target:
                raise ValueError("pack_id must equal the target subtopic id")
            existing_pack = tx.get_knowledge_pack(target)
            latest_revision = int(existing_pack.get("latest_revision") or 0) if existing_pack else 0
            next_revision = latest_revision + 1
            revision_number = int(revision_value) if revision_value is not None else next_revision
            if revision_number > next_revision:
                raise ValueError(
                    f"revision must be the next revision {next_revision} (or an existing identical revision)"
                )
            existing_revision = tx.get_knowledge_pack_revision(target, revision_number) if latest_revision else None
            content_digest = pack_content_digest(content)
            if existing_revision is not None:
                if existing_revision.get("content_digest") == content_digest:
                    return {
                        "created": False,
                        "pack_id": target,
                        "revision": revision_number,
                        "revision_record": existing_revision,
                        "validation": self.knowledge_pack_validate(target, revision_number),
                    }
                raise ValueError(
                    f"knowledge pack {target} revision {revision_number} already exists with different "
                    f"content; import a new revision {next_revision}"
                )
            if revision_number != next_revision:
                raise ValueError(
                    f"next revision for {target} must be {next_revision}, got {revision_number}"
                )
            errors = self._pack_validate(content, check_sources_fresh=True)
            if errors:
                raise ValueError("; ".join(errors[:20]))
            now_iso = iso(now_utc())
            source_map = self._source_map()
            revision_record = {
                **content,
                "schema_version": KNOWLEDGE_PACK_SCHEMA_VERSION,
                "pack_id": target,
                "target": target,
                "revision": revision_number,
                "revision_id": f"kpr-{target}-r{revision_number}",
                "author": str(content.get("author") or "").strip(),
                "status": "draft",
                "curriculum_fingerprint": self._pack_curriculum_fingerprint(target),
                "source_checksums": pack_source_checksums(content, source_map),
                "content_digest": content_digest,
                "digest": pack_revision_digest(target, target, revision_number, content_digest),
                "created_at": now_iso,
            }
            pack_record = {
                "pack_id": target,
                "target": target,
                "title": content.get("title"),
                "active_revision": existing_pack.get("active_revision") if existing_pack else None,
                "latest_revision": revision_number,
                "status": (
                    existing_pack.get("status")
                    if existing_pack and existing_pack.get("active_revision") is not None
                    else "draft"
                ),
                "created_at": existing_pack.get("created_at") if existing_pack else now_iso,
                "updated_at": now_iso,
            }
            saved_pack = tx.save_knowledge_pack(pack_record)
            saved_revision = tx.save_knowledge_pack_revision(revision_record)
            tx.append_event({
                "event_id": uuid.uuid4().hex[:12],
                "timestamp": now_iso,
                "type": "knowledge_pack_import",
                "message": f"Knowledge pack {target} r{revision_number} imported as draft ({content['title']})",
                "session_id": None,
                "mode": "standalone",
                "targets": [target],
                "subjects": [self.index[target][0]["id"]],
                "data": {
                    "pack_id": target,
                    "target": target,
                    "revision": revision_number,
                    "content_digest": content_digest,
                    "digest": revision_record["digest"],
                    "title": content.get("title"),
                    "author": revision_record["author"],
                    "claims": len(content.get("claims") or []),
                    "sources": list(content.get("sources") or []),
                    "status": "draft",
                },
            })
            self._mark_dirty("knowledge_packs")
            self._mark_dirty("activity")
            return {
                "created": True,
                "pack": saved_pack,
                "revision_record": saved_revision,
                "validation": self.knowledge_pack_validate(target, revision_number),
            }

        return self._mutate("knowledge_pack_import", operation, request_id=request_id)

    def review_knowledge_pack(self, target_or_pack: str, revision: int,
                              review_result: dict, *, request_id: str | None = None) -> dict:
        def operation():
            tx = self._active_tx
            pack_id = self._pack_resolve_id(target_or_pack)
            revision_record = tx.get_knowledge_pack_revision(pack_id, int(revision))
            if revision_record is None:
                raise ValueError(f"unknown knowledge pack revision {pack_id} r{revision}")
            if revision_record.get("status") not in {"draft", "reviewed"}:
                raise ValueError(
                    f"knowledge pack {pack_id} r{revision} is {revision_record.get('status')!r} and "
                    "cannot receive a new review; import a new draft revision"
                )
            normalized = validate_pack_review_result(
                review_result, pack_id=pack_id, revision=int(revision),
                content_digest=revision_record.get("content_digest") or "",
                author=revision_record.get("author") or "",
                policy=self.policy,
            )
            validation_errors = self._pack_validate(revision_record, check_sources_fresh=True)
            freshness = self._pack_freshness(revision_record, include_dependencies=False)
            if freshness["stale"]:
                validation_errors.extend(f"freshness: {item}" for item in freshness["reasons"])
            if normalized["decision"] == "approve" and validation_errors:
                raise ValueError(
                    "knowledge pack cannot be approved while automated validation fails: "
                    + "; ".join(validation_errors[:20])
                )
            now_iso = iso(now_utc())
            review_id = f"kprev-{uuid.uuid4().hex[:12]}"
            review_record = {
                **normalized,
                "review_id": review_id,
                "created_at": now_iso,
            }
            tx.save_knowledge_pack_review(review_record)
            updated = dict(revision_record)
            decision = normalized["decision"]
            if decision == "approve":
                updated["status"] = "reviewed"
                updated["review_id"] = review_id
                updated["review_decision"] = decision
                updated["reviewed_at"] = normalized["reviewed_at"]
                updated["status_reason"] = None
            elif decision == "reject":
                updated["status"] = "quarantined"
                updated["review_id"] = review_id
                updated["review_decision"] = decision
                updated["reviewed_at"] = normalized["reviewed_at"]
                summary = normalized.get("summary") or "rejected by independent review"
                updated["quarantined_reason"] = summary
                updated["status_reason"] = summary
            else:
                updated["review_id"] = review_id
                updated["review_decision"] = decision
                updated["reviewed_at"] = normalized["reviewed_at"]
                updated["status"] = "draft"
            saved_revision = tx.save_knowledge_pack_revision(updated)
            pack = tx.get_knowledge_pack(pack_id)
            if pack is None:
                pack = {
                    "pack_id": pack_id, "target": pack_id, "latest_revision": int(revision),
                    "active_revision": None, "status": "draft", "created_at": now_iso,
                }
            pack = dict(pack)
            pack["updated_at"] = now_iso
            if pack.get("active_revision") is None:
                pack["status"] = saved_revision.get("status") or "draft"
            tx.save_knowledge_pack(pack)
            blocking = open_blocking_findings(normalized.get("findings") or [], self.policy)
            tx.append_event({
                "event_id": uuid.uuid4().hex[:12],
                "timestamp": now_iso,
                "type": "knowledge_pack_review",
                "message": (
                    f"Knowledge pack {pack_id} r{revision} review {decision} by "
                    f"{normalized['reviewer_identity']}"
                ),
                "session_id": None,
                "mode": "standalone",
                "targets": [pack_id] if pack_id in self.index else [],
                "subjects": [self.index[pack_id][0]["id"]] if pack_id in self.index else [],
                "data": {
                    "pack_id": pack_id,
                    "target": updated.get("target"),
                    "revision": int(revision),
                    "review_id": review_id,
                    "decision": decision,
                    "status": saved_revision["status"],
                    "reviewer": normalized["reviewer"],
                    "content_digest": updated.get("content_digest"),
                    "open_blocking_findings": len(blocking),
                    "findings_count": len(normalized.get("findings") or []),
                },
            })
            self._mark_dirty("knowledge_packs")
            self._mark_dirty("activity")
            if decision == "reject" and pack.get("active_revision") == int(revision):
                self._propagate_pack_staleness("active pack rejected")
            return {
                "review": review_record,
                "revision_record": saved_revision,
                "validation": self.knowledge_pack_validate(pack_id, int(revision)),
            }

        return self._mutate("knowledge_pack_review", operation, request_id=request_id)

    def publish_knowledge_pack(self, target_or_pack: str, revision: int, maintainer: str,
                               reason: str, *, request_id: str | None = None) -> dict:
        maintainer_text = str(maintainer or "").strip()
        reason_text = str(reason or "").strip()
        if not maintainer_text:
            raise ValueError("maintainer identity is required to publish a knowledge pack")
        if not reason_text:
            raise ValueError("reason is required to publish a knowledge pack")

        def operation():
            tx = self._active_tx
            pack_id = self._pack_resolve_id(target_or_pack)
            revision_record = tx.get_knowledge_pack_revision(pack_id, int(revision))
            if revision_record is None:
                raise ValueError(f"unknown knowledge pack revision {pack_id} r{revision}")
            if revision_record.get("status") != "reviewed":
                raise ValueError(
                    f"knowledge pack {pack_id} r{revision} must be independently reviewed before "
                    f"publishing (status {revision_record.get('status')!r})"
                )
            review = self._pack_latest_review(pack_id, int(revision))
            if review is None or review.get("decision") != "approve":
                raise ValueError(
                    f"knowledge pack {pack_id} r{revision} lacks an approving independent review"
                )
            if review.get("content_digest") != revision_record.get("content_digest"):
                raise ValueError("approving review content_digest does not match the revision")
            if str(review.get("reviewer_identity") or "").strip().casefold() == str(
                revision_record.get("author") or ""
            ).strip().casefold():
                raise ValueError("reviewer must be independent from the pack author")
            if not review.get("fresh_context"):
                raise ValueError("approving review must declare fresh_context")
            blocking = open_blocking_findings(review.get("findings") or [], self.policy)
            if blocking:
                raise ValueError("cannot publish with open blocking review findings")
            errors = self._pack_validate(revision_record, check_sources_fresh=True)
            freshness = self._pack_freshness(revision_record, include_dependencies=True)
            if freshness["stale"]:
                errors.extend(f"freshness: {item}" for item in freshness["reasons"])
            if errors:
                raise ValueError(
                    "knowledge pack cannot be published while validation/freshness fails: "
                    + "; ".join(errors[:20])
                )
            now_iso = iso(now_utc())
            pack = tx.get_knowledge_pack(pack_id)
            if pack is None:
                pack = {
                    "pack_id": pack_id, "target": pack_id,
                    "latest_revision": int(revision), "active_revision": None,
                    "status": "draft", "created_at": now_iso,
                }
            # Supersede any previous active revision for this target.
            previous_active = None
            for other in tx.list_knowledge_pack_revisions(pack_id=pack_id, status="active"):
                if int(other["revision"]) == int(revision):
                    continue
                previous_active = other
                superseded = dict(other)
                superseded["status"] = "superseded"
                superseded["superseded_at"] = now_iso
                superseded["superseded_by_revision"] = int(revision)
                superseded["status_reason"] = f"superseded by r{revision}"
                tx.save_knowledge_pack_revision(superseded)
            updated = dict(revision_record)
            updated["status"] = "active"
            updated["published_at"] = now_iso
            updated["published_by"] = maintainer_text
            updated["publish_reason"] = reason_text
            updated["status_reason"] = None
            updated["stale_at"] = None
            updated["stale_reason"] = None
            updated["stale_by_correction"] = None
            saved_revision = tx.save_knowledge_pack_revision(updated)
            pack = dict(pack)
            pack["active_revision"] = int(revision)
            pack["latest_revision"] = max(int(pack.get("latest_revision") or 0), int(revision))
            pack["status"] = "active"
            pack["updated_at"] = now_iso
            pack["published_by"] = maintainer_text
            pack["publish_reason"] = reason_text
            saved_pack = tx.save_knowledge_pack(pack)
            tx.append_event({
                "event_id": uuid.uuid4().hex[:12],
                "timestamp": now_iso,
                "type": "knowledge_pack_publish",
                "message": (
                    f"Knowledge pack {pack_id} r{revision} published by {maintainer_text}: {reason_text}"
                ),
                "session_id": None,
                "mode": "standalone",
                "targets": [pack_id],
                "subjects": [self.index[pack_id][0]["id"]],
                "data": {
                    "pack_id": pack_id,
                    "target": pack_id,
                    "revision": int(revision),
                    "digest": updated.get("digest"),
                    "content_digest": updated.get("content_digest"),
                    "maintainer": maintainer_text,
                    "reason": reason_text,
                    "previous_active_revision": (
                        previous_active.get("revision") if previous_active else None
                    ),
                    "review_id": review.get("review_id"),
                    "reviewer": review.get("reviewer_identity"),
                },
            })
            self._mark_dirty("knowledge_packs")
            self._mark_dirty("activity")
            # A newly published revision can supersede a revision another pack
            # depends on; propagate staleness to those dependents.
            self._propagate_pack_staleness(
                f"dependency revision changed: {pack_id} r{revision}", as_of=now_utc()
            )
            return {
                "pack": tx.get_knowledge_pack(pack_id),
                "revision_record": tx.get_knowledge_pack_revision(pack_id, int(revision)),
                "review": review,
                "validation": self.knowledge_pack_validate(pack_id, int(revision)),
            }

        return self._mutate("knowledge_pack_publish", operation, request_id=request_id)

    def quarantine_knowledge_pack(self, target_or_pack: str, reason: str, *,
                                  revision: int | None = None, actor: str = "maintainer",
                                  request_id: str | None = None) -> dict:
        reason_text = str(reason or "").strip()
        actor_text = str(actor or "").strip() or "maintainer"
        if not reason_text:
            raise ValueError("reason is required to quarantine/withdraw a knowledge pack")

        def operation():
            tx = self._active_tx
            pack_id = self._pack_resolve_id(target_or_pack)
            pack = tx.get_knowledge_pack(pack_id)
            if pack is None:
                raise ValueError(f"unknown knowledge pack {pack_id!r}")
            revision_number = revision if revision is not None else pack.get("active_revision")
            if revision_number is None:
                revision_number = pack.get("latest_revision")
            selected = tx.get_knowledge_pack_revision(pack_id, int(revision_number))
            if selected is None:
                raise ValueError(f"unknown knowledge pack revision {pack_id} r{revision_number}")
            was_active = selected.get("status") == "active" or pack.get("active_revision") == int(revision_number)
            now_iso = iso(now_utc())
            updated = dict(selected)
            updated["status"] = "quarantined"
            updated["quarantined_reason"] = reason_text
            updated["status_reason"] = reason_text
            updated["stale_at"] = now_iso
            updated["stale_reason"] = reason_text
            saved_revision = tx.save_knowledge_pack_revision(updated)
            pack = dict(pack)
            pack["updated_at"] = now_iso
            if pack.get("active_revision") == int(revision_number) or was_active:
                pack["active_revision"] = None
                pack["status"] = "quarantined"
            elif pack.get("active_revision") is None:
                pack["status"] = "quarantined"
            tx.save_knowledge_pack(pack)
            tx.append_event({
                "event_id": uuid.uuid4().hex[:12],
                "timestamp": now_iso,
                "type": "knowledge_pack_quarantine",
                "message": f"Knowledge pack {pack_id} r{revision_number} quarantined: {reason_text}",
                "session_id": None,
                "mode": "standalone",
                "targets": [pack_id] if pack_id in self.index else [],
                "subjects": [self.index[pack_id][0]["id"]] if pack_id in self.index else [],
                "data": {
                    "pack_id": pack_id,
                    "target": updated.get("target"),
                    "revision": int(revision_number),
                    "actor": actor_text,
                    "reason": reason_text,
                    "was_active": was_active,
                },
            })
            self._mark_dirty("knowledge_packs")
            self._mark_dirty("activity")
            if was_active and updated.get("target") in self.index:
                self.correction(
                    f"Knowledge pack {pack_id} r{revision_number} quarantined: {reason_text}",
                    targets=[updated["target"]],
                    packs=[pack_id],
                    actor=f"system:{actor_text}",
                )
                self._propagate_pack_staleness(
                    f"dependency quarantined: {pack_id} r{revision_number}", as_of=now_utc()
                )
            return {
                "pack": tx.get_knowledge_pack(pack_id),
                "revision_record": saved_revision,
            }

        return self._mutate("knowledge_pack_quarantine", operation, request_id=request_id)

    # -- export, restore, checks, validation ----------------------------
    def export_knowledge_packs_document(self) -> dict:
        repo = self._pack_repo()
        return export_knowledge_packs_document(repo)

    def render_knowledge_packs(self) -> list[Path]:
        document = self.export_knowledge_packs_document()
        relative, path = self._pack_snapshot_path()
        if not document.get("packs") and not path.exists():
            return []
        path.parent.mkdir(parents=True, exist_ok=True)
        write_json(path, document)
        return [path]

    def restore_knowledge_packs(self, document: dict, *, merge: bool = False,
                                request_id: str | None = None) -> dict:
        def operation():
            tx = self._active_tx
            if not isinstance(document, dict) or document.get("schema_version") != KNOWLEDGE_PACK_SCHEMA_VERSION:
                raise ValueError(
                    f"knowledge pack export must be an object with schema_version {KNOWLEDGE_PACK_SCHEMA_VERSION}"
                )
            packs = document.get("packs")
            if not isinstance(packs, list):
                raise ValueError("knowledge pack export packs must be a list")
            for pack in packs:
                if not isinstance(pack, dict):
                    raise ValueError("knowledge pack export entry must be an object")
                pack_id = pack.get("pack_id")
                target = pack.get("target")
                if not isinstance(pack_id, str) or pack_id != target:
                    raise ValueError("exported pack_id must equal target")
                if target not in self.index:
                    raise ValueError(f"export references unknown target {target!r}")
                if pack.get("status") not in PACK_STATUSES:
                    raise ValueError(f"export pack {pack_id} has invalid status")
                if not isinstance(pack.get("revisions"), list):
                    raise ValueError(f"export pack {pack_id} revisions must be a list")
                for revision in pack["revisions"]:
                    if not isinstance(revision, dict):
                        raise ValueError(f"export pack {pack_id} revision must be an object")
                    number = revision.get("revision")
                    if not isinstance(number, int) or isinstance(number, bool) or number < 1:
                        raise ValueError(f"export pack {pack_id} has invalid revision")
                    if revision.get("pack_id") != pack_id or revision.get("target") != target:
                        raise ValueError(f"export pack {pack_id} r{number} identity mismatch")
                    if revision.get("status") not in PACK_STATUSES:
                        raise ValueError(f"export pack {pack_id} r{number} has invalid status")
                    content_digest = pack_content_digest(revision)
                    if revision.get("content_digest") != content_digest:
                        raise ValueError(f"export pack {pack_id} r{number} content_digest mismatch")
                    expected_digest = pack_revision_digest(pack_id, target, number, content_digest)
                    if revision.get("digest") != expected_digest:
                        raise ValueError(f"export pack {pack_id} r{number} digest mismatch")
            # Raw SQL replace/merge inside the active transaction.
            inserted = import_export_document_conn(tx.conn, document, merge=merge)
            tx.append_event({
                "event_id": uuid.uuid4().hex[:12],
                "timestamp": iso(now_utc()),
                "type": "knowledge_pack_restore",
                "message": (
                    f"Restored {inserted['knowledge_packs']} knowledge pack(s), "
                    f"{inserted['knowledge_pack_revisions']} revision(s), "
                    f"{inserted['knowledge_pack_reviews']} review(s)"
                ),
                "session_id": None,
                "mode": "standalone",
                "targets": [],
                "subjects": [],
                "data": {"inserted": inserted, "merge": bool(merge)},
            })
            self._mark_dirty("knowledge_packs")
            self._mark_dirty("activity")
            return {"inserted": inserted, "document": self.export_knowledge_packs_document()}

        return self._mutate("knowledge_pack_restore", operation, request_id=request_id)

    def check_knowledge_packs(self, *, as_of: datetime | None = None) -> dict:
        at = as_of or now_utc()
        errors = self.validate_knowledge_packs(as_of=at)
        packs = []
        stale = []
        for pack in self._pack_list_records():
            active_revision = None
            if pack.get("active_revision") is not None:
                active_revision = self._pack_get_revision(pack["pack_id"], int(pack["active_revision"]))
            trust = self._pack_trust_state(active_revision, as_of=at) if active_revision else None
            latest = self._pack_get_revision(pack["pack_id"], int(pack["latest_revision"])) if pack.get("latest_revision") else None
            freshness = self._pack_freshness(active_revision or latest, as_of=at) if (active_revision or latest) else None
            entry = {
                "pack_id": pack["pack_id"],
                "target": pack.get("target"),
                "status": pack.get("status"),
                "active_revision": pack.get("active_revision"),
                "latest_revision": pack.get("latest_revision"),
                "trusted": bool(trust and trust["trusted"]),
                "freshness": freshness,
                "validation": trust["validation"] if trust else None,
                "reasons": trust["reasons"] if trust else ["no_active_revision"],
            }
            packs.append(entry)
            if not entry["trusted"] or (freshness and freshness["stale"]):
                stale.append(entry)
        relative, path = self._pack_snapshot_path()
        expected = self.export_knowledge_packs_document()
        export_fresh = path.is_file() and load_json(path) == expected
        if expected.get("packs") and not export_fresh:
            errors = list(errors) + [
                f"{relative} is stale or missing; run: python3 scripts/study.py research render"
            ]
        all_trusted = all(entry["trusted"] for entry in packs) if packs else True
        return {
            "ok": not errors and all_trusted,
            "count": len(packs),
            "packs": packs,
            "stale_or_untrusted": stale,
            "export_path": relative,
            "export_fresh": export_fresh,
            "errors": errors,
        }

    def validate_knowledge_packs(self, *, as_of: datetime | None = None) -> list[str]:
        at = as_of or now_utc()
        errors: list[str] = []
        errors.extend(validate_knowledge_pack_policy(self.policy))
        try:
            packs = self._pack_list_records()
        except Exception as error:  # pragma: no cover - defensive schema guard
            return errors + [f"knowledge pack tables are unreadable: {error}"]
        seen_targets: set[str] = set()
        revisions_by_pack: dict[str, list[dict]] = {}
        for pack in packs:
            pack_id = pack.get("pack_id")
            if not isinstance(pack_id, str) or not pack_id:
                errors.append("knowledge pack missing pack_id")
                continue
            target = pack.get("target")
            if target not in getattr(self, "index", {}):
                errors.append(f"knowledge pack {pack_id}: unknown target {target!r}")
            if pack_id != target:
                errors.append(f"knowledge pack {pack_id}: pack_id must equal target {target!r}")
            if target in seen_targets:
                errors.append(f"knowledge pack {pack_id}: duplicate pack for target {target}")
            seen_targets.add(target)
            if pack.get("status") not in PACK_STATUSES:
                errors.append(f"knowledge pack {pack_id}: invalid status {pack.get('status')!r}")
            revisions = self._pack_list_revisions(pack_id=pack_id)
            revisions_by_pack[pack_id] = revisions
            numbers = [int(item["revision"]) for item in revisions]
            if numbers != sorted(set(numbers)):
                errors.append(f"knowledge pack {pack_id}: revisions are duplicated or unordered")
            expected_latest = max(numbers) if numbers else 0
            if int(pack.get("latest_revision") or 0) != expected_latest:
                errors.append(
                    f"knowledge pack {pack_id}: latest_revision does not match stored revisions"
                )
            active_ids = [
                int(item["revision"]) for item in revisions if item.get("status") == "active"
            ]
            if len(active_ids) > 1:
                errors.append(f"knowledge pack {pack_id}: multiple active revisions")
            active_revision = pack.get("active_revision")
            if active_revision is not None:
                if int(active_revision) not in numbers:
                    errors.append(f"knowledge pack {pack_id}: active_revision references missing revision")
                elif active_ids and int(active_revision) not in active_ids:
                    errors.append(f"knowledge pack {pack_id}: active_revision does not point to an active revision")
                elif not active_ids:
                    errors.append(f"knowledge pack {pack_id}: active_revision set but no active revision row")
            elif active_ids:
                errors.append(f"knowledge pack {pack_id}: active revision row but pack active_revision is null")
            if pack.get("status") not in PACK_STATUSES:
                continue
            reviews = self._pack_list_reviews(pack_id=pack_id)
            for revision in revisions:
                number = int(revision["revision"])
                label = f"knowledge pack {pack_id} r{number}"
                content_digest = pack_content_digest(revision)
                if revision.get("content_digest") != content_digest:
                    errors.append(f"{label}: content_digest does not match content")
                expected_digest = pack_revision_digest(
                    pack_id, str(revision.get("target")), number, content_digest
                )
                if revision.get("digest") != expected_digest:
                    errors.append(f"{label}: digest does not match identity/content")
                if revision.get("status") not in PACK_STATUSES:
                    errors.append(f"{label}: invalid status {revision.get('status')!r}")
                if not str(revision.get("author") or "").strip():
                    errors.append(f"{label}: author is required")
                if revision.get("status") in {"reviewed", "active"}:
                    content_errors = self._pack_validate(revision, check_sources_fresh=True, as_of=at)
                    for error in content_errors:
                        errors.append(f"{label}: {error}")
                    freshness = self._pack_freshness(revision, as_of=at)
                    for reason in freshness["reasons"]:
                        errors.append(f"{label}: stale/not fresh ({reason})")
                    revision_reviews = [
                        review for review in reviews
                        if int(review.get("revision") or 0) == number
                    ]
                    latest_review = revision_reviews[-1] if revision_reviews else None
                    if latest_review is None or latest_review.get("decision") != "approve":
                        errors.append(f"{label}: lacks an approving independent review")
                    else:
                        if latest_review.get("content_digest") != content_digest:
                            errors.append(f"{label}: approving review content_digest mismatch")
                        if str(latest_review.get("reviewer_identity") or "").strip().casefold() == str(
                            revision.get("author") or ""
                        ).strip().casefold():
                            errors.append(f"{label}: reviewer is not independent from author")
                        if not latest_review.get("fresh_context"):
                            errors.append(f"{label}: approving review lacks fresh_context")
                        if open_blocking_findings(latest_review.get("findings") or [], self.policy):
                            errors.append(f"{label}: approving review has open blocking findings")
                if revision.get("status") == "active":
                    if pack.get("active_revision") != number:
                        errors.append(f"{label}: active revision does not match pack pointer")
                    if not revision.get("reviewed_at"):
                        errors.append(f"{label}: active revision missing reviewed_at")
                    if not revision.get("published_at"):
                        errors.append(f"{label}: active revision missing published_at")
            for review in reviews:
                label = f"knowledge pack review {review.get('review_id')}"
                if not str(review.get("reviewer_identity") or "").strip():
                    errors.append(f"{label}: missing reviewer identity")
                if review.get("decision") not in REVIEW_DECISIONS:
                    errors.append(f"{label}: invalid decision")
                if not review.get("reviewed_at"):
                    errors.append(f"{label}: missing reviewed_at")
                revision_record = next(
                    (item for item in revisions if int(item["revision"]) == int(review.get("revision") or 0)),
                    None,
                )
                if revision_record is None:
                    errors.append(f"{label}: references missing revision")
                elif review.get("content_digest") != revision_record.get("content_digest"):
                    errors.append(f"{label}: content_digest does not match reviewed revision")
        # Export parity if packs exist or the export file exists.
        relative, path = self._pack_snapshot_path()
        expected = self.export_knowledge_packs_document()
        if expected.get("packs"):
            if not path.is_file():
                errors.append(
                    f"{relative} is missing; run: python3 scripts/study.py research render"
                )
            else:
                try:
                    current = load_json(path)
                except Exception as error:
                    errors.append(f"{relative} is unreadable: {error}")
                else:
                    if current != expected:
                        errors.append(
                            f"{relative} is stale or differs from state/study.db; "
                            "run: python3 scripts/study.py research render"
                        )
        elif path.exists():
            try:
                current = load_json(path)
            except Exception as error:
                errors.append(f"{relative} is unreadable: {error}")
            else:
                if current != expected:
                    errors.append(
                        f"{relative} is stale or differs from state/study.db; "
                        "run: python3 scripts/study.py research render"
                    )
        return errors

    def knowledge_pack_validation_errors(self, target: str) -> list[str]:
        """Errors for the current pack state of a target (used by verification)."""

        pack = self._pack_get_record(target)
        if pack is None:
            return [f"no knowledge pack recorded for {target}"]
        if pack.get("active_revision") is None:
            return [f"no active published pack for {target} (latest status {pack.get('status')})"]
        revision = self._pack_get_revision(target, int(pack["active_revision"]))
        if revision is None:
            return [f"active revision for {target} is missing"]
        trust = self._pack_trust_state(revision)
        return list(trust["reasons"])
