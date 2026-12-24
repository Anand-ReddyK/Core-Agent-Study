"""Test helpers for installing an independently reviewed fixture knowledge pack."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from study_lib.common import iso, now_utc
from study_lib.knowledge_packs import pack_content_digest
from study_lib.sources import source_freshness


def _choose_source(study, target):
    subject, _topic, subtopic = study.index[target]
    subject_id = subject["id"]
    candidates = []
    for source_id in subtopic.get("source_ids", []):
        source = study.get_source(source_id)
        if (
            source is not None
            and "technical_semantics" in (source.get("capabilities") or [])
            and (not source.get("subjects") or subject_id in source.get("subjects"))
        ):
            candidates.append(source)
    if not candidates:
        candidates = [
            source for source in study._source_records()
            if "technical_semantics" in (source.get("capabilities") or [])
            and (not source.get("subjects") or subject_id in source.get("subjects"))
        ]
    for source in sorted(candidates, key=lambda item: str(item.get("id"))):
        if source.get("status") != "active":
            continue
        if source_freshness(source, policy=study.policy)["stale"]:
            continue
        if not source.get("urls"):
            continue
        if source.get("authority_type") in {"aggregator", "anecdote", "company_guidance", "reference"}:
            continue
        return source
    raise AssertionError(f"no active primary technical source available for fixture pack {target}")


def build_fixture_pack(study, target, revision=1):
    subject, _topic, subtopic = study.index[target]
    source = _choose_source(study, target)
    source_id = source["id"]
    url = source["urls"][0]
    outcomes = dict(subtopic.get("outcomes") or {})
    outcome_keys = [key for key in outcomes if key in ("interview_ready", "prepared")]
    if not outcome_keys:
        outcome_keys = ["interview_ready"]
    valid_until = (now_utc().date() + timedelta(days=400)).isoformat()
    claim = {
        "claim_id": "C-TEST-1",
        "statement": "Fixture technical statement grounded in a registered primary source.",
        "claim_type": "technical_semantics",
        "scope": {"subject": subject["id"]},
        "source_ids": [source_id],
        "outcome": "interview_ready",
        "locators": [{
            "source_id": source_id,
            "url": url,
            "section": "Fixture locator section",
            "anchor": "#fixture",
        }],
    }
    concepts = []
    prompts = []
    for index, outcome in enumerate(outcome_keys):
        concepts.append({
            "concept_id": f"pack:fixture:{index}",
            "title": f"Fixture concept for {outcome}",
            "statement": "Fixture reviewed concept statement.",
            "layer": "core",
            "outcome": outcome,
            "claim_ids": ["C-TEST-1"],
        })
        prompts.append({
            "prompt_id": f"fixture-prompt-{index}",
            "outcome": outcome,
            "prompt": f"Fixture assessment prompt for {outcome}.",
            "expected_points": ["Fixture expected point."],
            "claim_ids": ["C-TEST-1"],
        })
    return {
        "schema_version": 1,
        "pack_id": target,
        "target": target,
        "revision": revision,
        "title": f"Fixture reviewed pack for {target}",
        "author": "fixture-pack-author",
        "version_scope": "Fixture scope bound to the cited primary source.",
        "valid_until": valid_until,
        "licence_notes": "Test fixture written explanation; no source excerpts stored.",
        "sources": [source_id],
        "outcomes": outcomes,
        "prerequisites": list(subtopic.get("prerequisites") or []),
        "related_targets": [],
        "dependencies": [],
        "claims": [claim],
        "explanations": [{
            "explanation_id": "exp:fixture",
            "title": "Fixture explanation",
            "layer": "core",
            "text": "Fixture reviewed explanation grounded in claim C-TEST-1.",
            "claim_ids": ["C-TEST-1"],
            "outcomes": outcome_keys,
        }],
        "core_concepts": concepts,
        "deferred_concepts": [],
        "misconceptions": [],
        "assessment_prompts": prompts,
        "visuals": [],
        "excerpts": [],
        "conflict_resolutions": [],
    }


def ensure_reviewed_pack(study, target):
    """Ensure a current independently reviewed/active pack exists for target.

    Returns the active pack binding. Uses the same import/review/publish API
    path as production research workflow (no direct SQL state writes).
    """

    binding = study.current_pack_binding(target)
    if binding is not None:
        return binding
    pack = study._pack_get_record(target)
    existing = None
    if pack is None:
        revision = 1
    else:
        latest = int(pack.get("latest_revision") or 0)
        latest_revision = study._pack_get_revision(target, latest) if latest else None
        candidate_digest = pack_content_digest(build_fixture_pack(study, target, revision=latest))
        if (
            latest_revision is not None
            and latest_revision.get("status") in {"draft", "reviewed"}
            and latest_revision.get("content_digest") == candidate_digest
        ):
            revision = latest
            existing = latest_revision
        else:
            revision = latest + 1
    record = build_fixture_pack(study, target, revision=revision)
    if existing is None:
        imported = study.import_knowledge_pack(record)
        revision_record = imported["revision_record"]
    else:
        revision_record = existing
    if revision_record.get("status") == "draft":
        review = {
            "schema_version": 1,
            "pack_id": target,
            "revision": revision,
            "content_digest": revision_record["content_digest"],
            "reviewer": {
                "identity": "fixture-independent-reviewer",
                "kind": "fresh_read_only_agent",
                "fresh_context": True,
                "model": "test-fixture",
            },
            "decision": "approve",
            "reviewed_at": iso(now_utc()),
            "checks": [{"id": "technical_truth", "passed": True, "notes": "fixture"}],
            "findings": [],
        }
        study.review_knowledge_pack(target, revision, review)
    revision_record = study._pack_get_revision(target, revision)
    if revision_record.get("status") == "reviewed":
        study.publish_knowledge_pack(
            target, revision, "fixture-maintainer", "fixture pack publish",
        )
    binding = study.current_pack_binding(target)
    if binding is None:
        raise AssertionError(f"fixture pack for {target} failed to become active/trusted")
    return binding
