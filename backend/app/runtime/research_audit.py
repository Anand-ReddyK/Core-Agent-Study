"""Knowledge Pack shape, evidence and required coverage checks."""

from __future__ import annotations

from collections import Counter
from typing import Any

from app.domain.knowledge_packs import _cited_draft_source_ids, validate_pack_draft
from app.runtime._llm_json import dedupe_strs
from app.runtime.evidence_audit import ClaimVerdict, Critic, EvidenceClaim, EvidenceDefect, audit_claims


def defect(target_id: str, code: str, message: str, claim_id: str | None = None) -> EvidenceDefect:
    return {"subtopic_id": target_id, "claim_id": claim_id, "code": code, "message": message}


def defect_messages(defects: list[EvidenceDefect]) -> list[str]:
    messages = []
    for item in defects:
        context = " / ".join(value for value in (item["subtopic_id"], item["claim_id"]) if value)
        prefix = f"[{context}] " if context else ""
        messages.append(f"{prefix}{item['message']}")
    return dedupe_strs(messages)


async def audit_research_packs(
    packs: list[dict[str, Any]],
    targets: list[dict[str, Any]],
    read_sources: list[dict[str, Any]],
    *,
    parse_errors: list[str],
    critic: Critic,
    previous: dict[str, ClaimVerdict] | None,
    wisdom_source_ids: set[str],
) -> tuple[list[EvidenceDefect], dict[str, list[str]], dict[str, ClaimVerdict]]:
    defects = [defect("", "parse_error", message) for message in parse_errors]
    if not targets:
        defects.append(defect("", "no_targets", "No in-scope Research targets were selected."))
    target_lookup = {item["id"]: item for item in targets}
    pack_ids = Counter(str(pack.get("subtopic_id") or "").strip() for pack in packs)
    reads = {item["source_id"]: item for item in read_sources}
    claims: list[EvidenceClaim] = []
    claim_ids_by_target: dict[str, list[str]] = {}
    for pack in packs:
        target_id = str(pack.get("subtopic_id") or "").strip()
        if target_id not in target_lookup:
            defects.append(defect(target_id, "out_of_scope", "Draft does not identify a selected subtopic."))
            continue
        if pack_ids[target_id] != 1:
            defects.append(defect(target_id, "duplicate_target", "Return exactly one pack for this target."))
            continue
        target = target_lookup[target_id]
        required = _required_outcomes(target)
        scope = {
            "target": target["title"], "description": target["description"],
            "version_scope": pack.get("version_scope"),
        }
        # Check shape independently of provenance so a bad citation can be repaired at claim level.
        reference_ids = set(reads)
        for claim in _items(pack.get("claims")):
            reference_ids.update(_ids(claim.get("source_ids")))
            for locator in _items(claim.get("locators")):
                if isinstance(locator.get("source_id"), str):
                    reference_ids.add(locator["source_id"].strip())
        shape_errors = validate_pack_draft(pack, valid_source_ids=reference_ids)
        raw_sources = pack.get("sources", [])
        if not isinstance(raw_sources, list) or any(
            not isinstance(sid, str) or not sid.strip() for sid in raw_sources
        ):
            shape_errors.append("'sources' must be a list of Read Source IDs.")
        if shape_errors:
            defects.extend(defect(target_id, "invalid_draft", message) for message in shape_errors)
            continue

        unread = set(_ids(raw_sources)) - reads.keys()
        if unread:
            defects.append(defect(
                target_id, "unread_source", f"Pack cites sources that were not actually read: {', '.join(sorted(unread))}.",
            ))
        wisdom_listed = (set(_ids(raw_sources)) & wisdom_source_ids) - _cited_draft_source_ids({
            "claims": pack["claims"], "misconceptions": pack.get("misconceptions"),
        })
        if wisdom_listed:
            defects.append(defect(
                target_id, "wisdom_citation",
                f"Wisdom resources are supplementary context; remove pack citations: {', '.join(sorted(wisdom_listed))}.",
            ))
        missing_outcomes = sorted(key for key in required if key not in _outcomes(pack["outcomes"]))
        if missing_outcomes:
            defects.append(defect(target_id, "missing_outcomes", f"Pack must include required outcomes: {', '.join(missing_outcomes)}."))

        by_id = {claim["claim_id"].strip(): claim for claim in pack["claims"]}
        claim_ids_by_target[target_id] = list(by_id)
        for claim_id, claim in by_id.items():
            claims.append(EvidenceClaim(
                target_id, claim_id, claim["statement"], _ids(claim["source_ids"]),
                claim["locators"], {**scope, "claim_scope": claim.get("scope")}, required,
            ))
        for position, item in enumerate(pack.get("misconceptions") or [], start=1):
            item_id = f"misconceptions[{position}]"
            linked = _ids(item.get("claim_ids"))
            if set(linked) - by_id.keys():
                defects.append(defect(target_id, "unknown_claim", "Correction refers to a missing claim.", item_id))
                continue
            cited = _ids(item.get("source_ids")) or [
                sid for claim_id in linked for sid in _ids(by_id[claim_id]["source_ids"])
            ]
            claims.append(EvidenceClaim(
                target_id, item_id, item["correction"], cited, [], scope, {},
                contributes_to_coverage=False,
            ))

    support_defects, covered, cache = await audit_claims(
        claims, read_sources, critic=critic, previous=previous, wisdom_source_ids=wisdom_source_ids,
    )
    defects.extend(support_defects)
    for target_id, target in target_lookup.items():
        if target_id not in covered:
            defects.append(defect(target_id, "missing_coverage", "No supported claim covers this required target."))
        elif missing := sorted(_required_outcomes(target).keys() - covered[target_id]):
            defects.append(defect(target_id, "missing_coverage", f"Supported claims do not cover required outcomes: {', '.join(missing)}."))

    bad_claims = {(item["subtopic_id"], item["claim_id"]) for item in support_defects}
    verified = {
        target_id: [claim_id for claim_id in ids if (target_id, claim_id) not in bad_claims]
        for target_id, ids in claim_ids_by_target.items()
    }
    unique = {
        (item["subtopic_id"], item["claim_id"], item["code"], item["message"]): item for item in defects
    }
    return list(unique.values()), verified, cache


def _items(value: Any) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _ids(value: Any) -> list[str]:
    return dedupe_strs(item for item in value if isinstance(item, str)) if isinstance(value, list) else []


def _outcomes(value: dict[str, Any]) -> set[str]:
    return {key for key, description in value.items() if isinstance(description, str) and description.strip()}


def _required_outcomes(target: dict[str, Any]) -> dict[str, str]:
    outcomes = target.get("outcomes")
    return {key: outcomes[key] for key in _outcomes(outcomes)} if isinstance(outcomes, dict) else {}
