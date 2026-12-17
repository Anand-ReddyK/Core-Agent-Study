"""Mandatory lesson preflight: context assembly, versioned records, and guards."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from pathlib import Path

from .common import (
    blank_progress,
    days_old,
    iso,
    load_json,
    now_utc,
)
from .store import data_checksum

PREFLIGHT_SCHEMA_VERSION = 1
PREFLIGHT_DEPTHS = ("safe", "interview-ready", "prepared", "expert")
DEPTH_RANK = {"interview-ready": 0, "prepared": 1, "expert": 2}
DEPTH_LEVEL_KEYS = {
    "interview-ready": "interview_ready_level",
    "prepared": "prepared_level",
    "expert": None,
}
KNOWLEDGE_PACK_INTEGRATION_VERSION = 1
NOTES_EXCERPT_LIMIT = 1600

CROSS_SUBJECT_PREVIEWS = {
    "db": [
        (
            "os.sync.races",
            "Operating-system races and locks are the systems-side context for DB concurrency control; preview only.",
        ),
        (
            "os.processes.states",
            "A DBMS runs transactions inside OS processes and threads; mention only as context.",
        ),
    ],
    "oop": [
        (
            "os.memory.allocation",
            "Objects have runtime storage in OS-managed memory; keep as a non-assessable preview.",
        ),
        (
            "db.modeling.er",
            "Class and relational models share modelling ideas; do not assess database material in an OOP lesson.",
        ),
    ],
    "os": [
        (
            "db.transactions.concurrency",
            "Database concurrency control builds on OS scheduling and locks; preview only.",
        ),
        (
            "oop.design.concurrent",
            "Concurrent object design connects to OS threads; mention only as context.",
        ),
    ],
    "cn": [
        (
            "os.processes.threads",
            "Network stacks run in processes and threads with socket system calls; preview only.",
        ),
        (
            "os.foundations.system-calls",
            "Socket calls cross the user/kernel boundary like other system calls; keep as context.",
        ),
    ],
}


def resource_entries(root: Path) -> dict[str, dict]:
    """Parse annotated source entries from resources.md."""

    path = Path(root) / "resources.md"
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8")
    headers = list(re.finditer(r"(?m)^### \[([A-Z0-9-]+)\]\s*$", text))
    entries: dict[str, dict] = {}
    for index, match in enumerate(headers):
        source_id = match.group(1)
        end = headers[index + 1].start() if index + 1 < len(headers) else len(text)
        block = text[match.end():end]
        next_section = re.search(r"(?m)^## ", block)
        if next_section:
            block = block[: next_section.start()]
        fields: dict[str, str] = {}
        for field in re.finditer(r"(?m)^- \*\*([^:]+):\*\*\s*(.*)$", block):
            fields[field.group(1).strip()] = field.group(2).strip()
        entries[source_id] = {
            "id": source_id,
            "url": fields.get("URL", ""),
            "type": fields.get("Type", ""),
            "use": fields.get("Use", ""),
            "caution": fields.get("Caution", ""),
        }
    return entries


def evidence_quality(source_type: str) -> str:
    value = (source_type or "").lower()
    if "primary" in value or "authoritative" in value or "peer-reviewed" in value:
        return "primary"
    if "company" in value:
        return "company-guidance"
    if "anecdote" in value:
        return "anecdote"
    if "aggregator" in value:
        return "aggregator"
    return "reference"


PREFLIGHT_SOURCE_FALLBACK = {
    "title": "",
    "authority_type": "reference",
    "authority_label": "",
    "evidence_quality": "missing",
    "urls": [],
    "use": "",
    "caution": "",
    "subjects": [],
    "apis": [],
    "topics": [],
    "implementation": "",
    "implementation_scope": "",
    "version_scope": "",
    "versions": [],
    "capabilities": [],
    "suitable_uses": [],
    "unsuitable_uses": [],
    "licence": {"name": "unspecified", "url": None, "attribution_notes": ""},
    "accessed_at": None,
    "reviewed_at": None,
    "review_by": None,
    "status": "missing",
    "conflicts": [],
}


class PreflightMixin:
    def _sync_config_from_store(self) -> None:
        """Reload authoritative curriculum/policy documents before preflight decisions."""

        if self._active_tx is not None:
            curriculum = self._active_tx.get_document("curriculum")
            policy = self._active_tx.get_document("policy")
        else:
            curriculum = self.store.get_document("curriculum")
            policy = self.store.get_document("policy")
        if curriculum is not None and (
            curriculum != getattr(self, "curriculum", None)
            or (policy or {}) != getattr(self, "policy", {})
        ):
            self.curriculum = curriculum
            self.policy = policy or {}
            if hasattr(self, "_rebuild_index"):
                self._rebuild_index()

    # -- context helpers -------------------------------------------------
    def _file_checksum(self, path: Path) -> str:
        if not path.is_file():
            return "missing"
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def _prerequisite_subtopics(self, target: str) -> dict[str, dict]:
        """Recursive prerequisite subtopics keyed by id, preserving encounter order."""

        found: dict[str, dict] = {}
        stack = list(self.index[target][2].get("prerequisites", []))
        while stack:
            prereq = stack.pop(0)
            if prereq in found or prereq not in self.index:
                continue
            subject, topic, subtopic = self.index[prereq]
            found[prereq] = {
                "subject": subject["id"],
                "topic": topic["id"],
                "subtopic": subtopic,
            }
            for nested in subtopic.get("prerequisites", []):
                if nested not in found:
                    stack.append(nested)
        return found

    def _source_context(self, root_sources: list[str], prereq_sources: list[str]) -> tuple[dict, list[str]]:
        from .sources import source_freshness
        records = self._source_map()
        ordered_ids = list(dict.fromkeys([*root_sources, *prereq_sources]))
        missing = [source_id for source_id in ordered_ids if source_id not in records]
        entries = {}
        for source_id in ordered_ids:
            source = records.get(source_id)
            if source is None:
                entries[source_id] = {
                    "id": source_id,
                    **PREFLIGHT_SOURCE_FALLBACK,
                    "url": "",
                    "type": "",
                    "exists": False,
                    "stale": True,
                    "fresh": False,
                    "freshness_reasons": ["missing"],
                }
            else:
                freshness = source_freshness(source, policy=self.policy)
                entries[source_id] = {
                    **source,
                    "url": (source.get("urls") or [""])[0],
                    "type": source.get("authority_label") or source.get("evidence_quality", ""),
                    "exists": True,
                    "stale": freshness["stale"],
                    "fresh": freshness["fresh"],
                    "freshness_reasons": freshness["reasons"],
                }
        return entries, missing

    def _knowledge_pack_context(self, target: str) -> tuple[dict, str]:
        from .sources import (
            CLAIM_TYPES,
            evaluate_claim_support,
            source_freshness,
        )

        relative = f"knowledge_packs/{target}.json"
        path = self.root / relative
        boundary = {
            "integration_version": KNOWLEDGE_PACK_INTEGRATION_VERSION,
            "field": "knowledge_pack.pack",
            "expected_schema_version": 1,
            "expected_sections": [
                "core_concepts",
                "deferred_concepts",
                "sources",
                "claims",
                "misconceptions",
                "assessment_prompts",
                "visuals",
            ],
            "source_interface": {
                "authority": "sources are registered in state/study.db (structured source registry); resources.json is the compatibility export and resources.md is generated",
                "sources_field": "list of registered active source IDs (strings or {id/source_id})",
                "claims_field": "optional list of claims validated through source capabilities; a source ID alone never proves a claim",
                "claim_fields": [
                    "claim_id", "statement", "claim_type", "source_ids",
                    "scope: subject, topic, api, api_version, implementation, implementation_version",
                ],
                "claim_types": list(CLAIM_TYPES),
                "evaluator": "sources.py:evaluate_claim_support (same interface as source check-claim and verify-session provenance)",
            },
            "precedence": "researched knowledge pack when available; otherwise canonical curriculum outcomes and the SQLite source registry (generated resources.md)",
            "file_convention": "knowledge_packs/<subtopic-id>.json",
        }
        fallback_description = (
            "Use the curriculum outcomes, prerequisites, JSON structure from the source registry "
            "(generated resources.md), and visual library guidance in this preflight."
        )
        if not path.exists():
            return (
                {
                    "integration_version": KNOWLEDGE_PACK_INTEGRATION_VERSION,
                    "status": "not_available",
                    "provider": None,
                    "path": relative,
                    "digest": None,
                    "pack": None,
                    "boundary": boundary,
                    "claim_validation": {"checked": False, "valid": True, "claims": []},
                    "fallback": {
                        "strategy": "curriculum_outcomes_plus_resources_md",
                        "description": fallback_description,
                    },
                    "notes": "Researched knowledge packs define this slot later; no pack is required to run a lesson.",
                },
                f"missing:{relative}",
            )
        raw = path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        try:
            pack = load_json(path)
        except Exception as error:
            return (
                {
                    "integration_version": KNOWLEDGE_PACK_INTEGRATION_VERSION,
                    "status": "invalid",
                    "provider": "local-knowledge-pack",
                    "path": relative,
                    "digest": digest,
                    "pack": None,
                    "error": str(error),
                    "boundary": boundary,
                    "claim_validation": {"checked": False, "valid": False, "claims": [], "errors": [str(error)]},
                    "fallback": {
                        "strategy": "curriculum_outcomes_plus_resources_md",
                        "description": "Pack could not be parsed; fall back to curriculum and the source registry views.",
                    },
                    "notes": "Invalid optional knowledge pack; preflight still records the boundary and fallback.",
                },
                f"invalid:{relative}:{digest}",
            )
        valid = (
            isinstance(pack, dict)
            and pack.get("schema_version") == 1
            and pack.get("target", target) == target
        )
        if not valid:
            return (
                {
                    "integration_version": KNOWLEDGE_PACK_INTEGRATION_VERSION,
                    "status": "invalid",
                    "provider": "local-knowledge-pack",
                    "path": relative,
                    "digest": digest,
                    "pack": None,
                    "error": "knowledge pack must be an object with schema_version 1 and matching target",
                    "boundary": boundary,
                    "claim_validation": {
                        "checked": False, "valid": False, "claims": [],
                        "errors": ["knowledge pack must be an object with schema_version 1 and matching target"],
                    },
                    "fallback": {
                        "strategy": "curriculum_outcomes_plus_resources_md",
                        "description": "Pack shape is incompatible; fall back to curriculum and the source registry views.",
                    },
                    "notes": "Invalid optional knowledge pack; preflight still records the boundary and fallback.",
                },
                f"invalid:{relative}:{digest}",
            )

        registry = self._source_map()
        validation_errors: list[str] = []
        pack_sources = pack.get("sources")
        source_ids_seen: list[str] = []
        if isinstance(pack_sources, list):
            for entry in pack_sources:
                if isinstance(entry, str) and entry.strip():
                    source_id = entry.strip()
                elif isinstance(entry, dict):
                    source_id = entry.get("source_id") or entry.get("id")
                    source_id = source_id.strip() if isinstance(source_id, str) else ""
                else:
                    source_id = ""
                if not source_id:
                    validation_errors.append("pack source entry must be a string ID or object with id/source_id")
                    continue
                if source_id not in registry:
                    validation_errors.append(f"pack references unknown unregistered source {source_id}")
                    continue
                source = registry[source_id]
                if source.get("status") != "active":
                    validation_errors.append(
                        f"pack source {source_id} is {source.get('status')!r}, not active"
                    )
                freshness = source_freshness(source, policy=self.policy)
                if freshness["stale"]:
                    validation_errors.append(
                        f"pack source {source_id} is stale ({', '.join(freshness['reasons'])})"
                    )
                if source_id not in source_ids_seen:
                    source_ids_seen.append(source_id)
        elif pack_sources is not None:
            validation_errors.append("pack sources must be a list")

        claims = pack.get("claims")
        claim_results: list[dict] = []
        if claims is not None and not isinstance(claims, list):
            validation_errors.append("pack claims must be a list")
            claims = []
        for index, claim in enumerate(claims or []):
            if not isinstance(claim, dict):
                validation_errors.append(f"pack claim #{index + 1} must be an object")
                continue
            scope = claim.get("scope") if isinstance(claim.get("scope"), dict) else {}
            requirements = {"claim_type": claim.get("claim_type")}
            for key in ("subject", "topic", "api", "api_version", "implementation", "implementation_version"):
                if key in claim and claim.get(key) is not None:
                    requirements[key] = claim.get(key)
                elif key in scope and scope.get(key) is not None:
                    requirements[key] = scope.get(key)
            if isinstance(claim.get("requirements"), dict):
                requirements.update(claim["requirements"])
            cited = claim.get("source_ids") or claim.get("sources") or []
            result = evaluate_claim_support(
                registry, requirements, cited, as_of=now_utc(), policy=self.policy,
            )
            claim_results.append({
                "claim_id": claim.get("claim_id") or f"claim-{index + 1}",
                "statement": claim.get("statement"),
                "requirements": requirements,
                "source_ids": result["source_ids"],
                "supported": result["supported"],
                "errors": result["errors"],
                "sources": result["sources"],
            })
            if not result["supported"]:
                prefix = claim.get("claim_id") or f"claim-{index + 1}"
                validation_errors.extend(f"claim {prefix}: {error}" for error in result["errors"])
        claim_validation = {
            "checked": bool(claims is not None and claims),
            "valid": not validation_errors,
            "source_ids": source_ids_seen,
            "claims": claim_results,
            "errors": validation_errors,
        }
        if validation_errors:
            return (
                {
                    "integration_version": KNOWLEDGE_PACK_INTEGRATION_VERSION,
                    "status": "invalid",
                    "provider": "local-knowledge-pack",
                    "path": relative,
                    "digest": digest,
                    "pack": None,
                    "error": "; ".join(validation_errors[:10]),
                    "boundary": boundary,
                    "claim_validation": claim_validation,
                    "fallback": {
                        "strategy": "curriculum_outcomes_plus_resources_md",
                        "description": "Pack source references or claims are unsupported; fall back to curriculum and the source registry views.",
                    },
                    "notes": "Pack claims must be supported by registered source capabilities; invalid pack falls back.",
                },
                f"invalid:{relative}:{digest}",
            )
        return (
            {
                "integration_version": KNOWLEDGE_PACK_INTEGRATION_VERSION,
                "status": "available",
                "provider": "local-knowledge-pack",
                "path": relative,
                "digest": digest,
                "pack": pack,
                "boundary": boundary,
                "claim_validation": claim_validation,
                "fallback": None,
                "notes": "External researched pack loaded through the versioned integration boundary; claims validate against source capabilities.",
            },
            f"available:{relative}:{digest}",
        )

    def _preflight_checksums(self, target: str, depth: str) -> tuple[dict, dict]:
        subject, topic, subtopic = self.index[target]
        prerequisite_defs = self._prerequisite_subtopics(target)
        target_definition = {
            "subject_id": subject["id"],
            "subject_title": subject["title"],
            "subject_milestones": subject.get("milestones", {}),
            "topic_id": topic["id"],
            "topic_title": topic["title"],
            "subtopic": subtopic,
        }
        prereq_definitions = {
            prereq_id: {
                "subject_id": data["subject"],
                "topic_id": data["topic"],
                "subtopic": data["subtopic"],
            }
            for prereq_id, data in sorted(prerequisite_defs.items())
        }
        root_sources = list(subtopic.get("source_ids", []))
        prereq_sources = [
            source
            for data in prerequisite_defs.values()
            for source in data["subtopic"].get("source_ids", [])
        ]
        source_entries, _missing_sources = self._source_context(root_sources, prereq_sources)
        policy_subset = {
            "default_target": self.policy.get("default_target"),
            "session": self.policy.get("session", {}),
            "mastery": self.policy.get("mastery", {}),
            "milestones": self.policy.get("milestones", {}),
            "evidence": self.policy.get("evidence", {}),
            "artifacts": {
                "default_visual_library": self.policy.get("artifacts", {}).get(
                    "default_visual_library", "artifacts/library/manifest.json"
                )
            },
        }
        relative_manifest = self.policy.get("artifacts", {}).get(
            "default_visual_library", "artifacts/library/manifest.json"
        )
        manifest_path = self.root / relative_manifest
        knowledge_pack, knowledge_digest = self._knowledge_pack_context(target)
        checksums = {
            "target_definition": data_checksum(target_definition),
            "prerequisites": data_checksum(prereq_definitions),
            "sources": data_checksum({
                "target_source_ids": root_sources,
                "prerequisite_source_ids": prereq_sources,
                "entries": source_entries,
            }),
            "policy": data_checksum(policy_subset),
            "visual_library": self._file_checksum(manifest_path),
            "knowledge_pack": data_checksum({
                "digest": knowledge_digest,
                "integration_version": KNOWLEDGE_PACK_INTEGRATION_VERSION,
            }),
            "depth": data_checksum(depth),
            "schema_version": data_checksum(PREFLIGHT_SCHEMA_VERSION),
        }
        fingerprint = data_checksum({
            "target": target,
            "depth": depth,
            "schema_version": PREFLIGHT_SCHEMA_VERSION,
            "checksums": checksums,
        })
        return checksums, {
            "fingerprint": fingerprint,
            "checksums": checksums,
            "target_definition": target_definition,
            "prerequisite_definitions": prereq_definitions,
            "source_entries": source_entries,
            "policy_subset": policy_subset,
            "manifest_path": manifest_path,
            "manifest_relative": relative_manifest,
            "knowledge_pack": knowledge_pack,
            "root_sources": root_sources,
            "prereq_sources": prereq_sources,
            "knowledge_digest": knowledge_digest,
        }

    def _required_mastery_for_prerequisite(self, subtopic: dict) -> int:
        mastery_policy = self.policy.get("mastery", {})
        prepared_level = int(mastery_policy.get("prepared_level", 3))
        interview_ready = int(mastery_policy.get("interview_ready_level", 2))
        return prepared_level if subtopic.get("safe_practical") else interview_ready

    def _preflight_prerequisites(self, target: str, at) -> dict:
        subtopic = self.index[target][2]
        stale_days = float(self.policy.get("mastery", {}).get("stale_assessment_days", 21))
        items = []
        primers = []
        blockers = []
        for prereq_id in subtopic.get("prerequisites", []):
            subject, topic, prereq = self.index[prereq_id]
            entry = self.progress["subtopics"].get(prereq_id, blank_progress())
            assessments = int(entry.get("assessments", 0) or 0)
            study_sessions = int(entry.get("study_sessions", 0) or 0)
            mastery = float(entry.get("mastery", 0) or 0)
            required = self._required_mastery_for_prerequisite(prereq)
            age = days_old(entry.get("last_assessed_at"), at) if entry.get("last_assessed_at") else None
            stale = bool(age is not None and age >= stale_days)
            if assessments == 0 and study_sessions == 0:
                evidence_status = "missing"
                decision = "blocker"
                reason = (
                    f"No study or assessment evidence for prerequisite {prereq_id}; "
                    "learn and verify it before the target lesson."
                )
            elif assessments == 0:
                evidence_status = "unassessed"
                decision = "primer"
                reason = (
                    f"Prerequisite {prereq_id} was studied but has no assessment evidence; "
                    "open with a short primer/check and record evidence."
                )
            elif mastery < required:
                evidence_status = "weak"
                decision = "primer"
                reason = (
                    f"Prerequisite {prereq_id} mastery {mastery:.2f} is below required level {required}; "
                    "repair it with a bounded primer before the target."
                )
            elif stale:
                evidence_status = "stale"
                decision = "primer"
                reason = (
                    f"Prerequisite {prereq_id} evidence is {int(age)} days old; recheck it briefly before the target."
                )
            else:
                evidence_status = "met"
                decision = "met"
                reason = f"Prerequisite evidence meets level {required} (mastery {mastery:.2f})."
            item = {
                "id": prereq_id,
                "title": prereq["title"],
                "subject": subject["id"],
                "topic": topic["id"],
                "tier": prereq.get("tier", "core"),
                "safe_practical": bool(prereq.get("safe_practical")),
                "required_mastery": required,
                "evidence": {
                    "mastery": round(mastery, 4),
                    "assessments": assessments,
                    "study_sessions": study_sessions,
                    "last_score": entry.get("last_score"),
                    "last_studied_at": entry.get("last_studied_at"),
                    "last_assessed_at": entry.get("last_assessed_at"),
                    "evidence_age_days": round(age, 2) if age is not None else None,
                    "stale": stale,
                    "status": evidence_status,
                },
                "decision": decision,
                "reason": reason,
            }
            if decision == "primer":
                primer_minutes = max(5, int(self.policy.get("session", {}).get("short_minutes", 15) / 3))
                plan = {
                    "prerequisite": prereq_id,
                    "title": prereq["title"],
                    "required_mastery": required,
                    "estimated_minutes": primer_minutes,
                    "action": (
                        f"Start with a short primer/retrieval check for {prereq_id} ({prereq['title']}) "
                        f"to confirm level {required}; record any evidence under the prerequisite target, "
                        "then re-enter the target scope."
                    ),
                }
                item["primer"] = plan
                primers.append(plan)
            elif decision == "blocker":
                plan = {
                    "prerequisite": prereq_id,
                    "title": prereq["title"],
                    "required_mastery": required,
                    "action": (
                        f"Learn and assess {prereq_id} ({prereq['title']}) at level {required} "
                        f"before starting {target}; then refresh this preflight."
                    ),
                    "suggested_target": prereq_id,
                }
                item["blocker"] = plan
                blockers.append(plan)
            items.append(item)
        if blockers:
            overall = "blocker"
            summary = f"Blocked by {len(blockers)} missing prerequisite(s): " + ", ".join(item["prerequisite"] for item in blockers)
        elif primers:
            overall = "primer"
            summary = f"Proceed with {len(primers)} prerequisite primer(s): " + ", ".join(item["prerequisite"] for item in primers)
        elif items:
            overall = "ready"
            summary = "All prerequisite evidence is sufficient."
        else:
            overall = "ready"
            summary = "No prerequisites are required for this target."
        return {
            "items": items,
            "decision": overall,
            "summary": summary,
            "missing": [
                item["id"] for item in items if item["decision"] != "met"
            ],
            "met": [item["id"] for item in items if item["decision"] == "met"],
            "primers": primers,
            "blockers": blockers,
            "primer_plan": primers,
            "blocker_plan": blockers,
        }

    def _preflight_sources(self, context: dict) -> dict:
        entries = context["source_entries"]
        root_sources = [source for source in context["root_sources"]]
        prereq_ids = set(context["prerequisite_definitions"])
        prereq_source_ids = list(dict.fromkeys(context["prereq_sources"]))
        target_entries = [entries[source] for source in root_sources if source in entries]
        prerequisite_entries = [
            entries[source] for source in prereq_source_ids if source in entries
        ]
        missing = [
            source for source, entry in entries.items() if not entry.get("exists")
        ]
        return {
            "target": target_entries,
            "prerequisites": prerequisite_entries,
            "all": [entries[source] for source in entries],
            "missing_source_ids": missing,
            "prerequisite_subtopics": sorted(prereq_ids),
            "note": "Use primary sources for technical truth; interview reports guide question style only.",
        }

    def _preflight_glossary(self, target: str, prerequisite_ids: list[str]) -> dict:
        subject_id = self.index[target][0]["id"]
        data = self.visible_glossary(subject_id)
        terms = []
        for entry in (data or {}).get("terms", []):
            if not isinstance(entry, dict) or not isinstance(entry.get("term"), str):
                continue
            introduced = entry.get("introduced_in") if isinstance(entry.get("introduced_in"), dict) else {}
            introduced_target = introduced.get("subtopic")
            used_in = [item for item in (entry.get("used_in") or []) if isinstance(item, str)]
            relations = []
            if introduced_target == target or target in used_in:
                relations.append("target")
            for prereq_id in prerequisite_ids:
                if introduced_target == prereq_id or prereq_id in used_in:
                    relations.append(f"prerequisite:{prereq_id}")
            if not relations:
                continue
            aliases = [item for item in (entry.get("aliases") or []) if isinstance(item, str)]
            avoid = [
                {"term": item.get("term"), "why": item.get("why")}
                for item in (entry.get("avoid") or [])
                if isinstance(item, dict)
            ]
            terms.append({
                "term": entry.get("term"),
                "tier": entry.get("tier"),
                "definition": entry.get("definition"),
                "aliases": aliases,
                "avoid": avoid,
                "relations": relations,
            })
        terms.sort(key=lambda item: (str(item["term"]).casefold(), str(item["term"])))
        return {
            "subject": subject_id,
            "terms": terms,
            "count": len(terms),
            "note": "Vocabulary exposure context only; glossary entries are never mastery evidence.",
        }

    def _preflight_previous_context(self, target: str, at) -> dict:
        subject, topic, subtopic = self.index[target]
        notes_path = self.root / "notes" / subject["id"] / topic["id"] / f"{target}.md"
        trusted = self.trusted_notes(target)
        notes_exists = bool(trusted)
        notes_excerpt = None
        notes_truncated = False
        if trusted:
            text = "\n\n".join(item["text"] for item in trusted).strip()
            if len(text) > NOTES_EXCERPT_LIMIT:
                notes_excerpt = "…" + text[-NOTES_EXCERPT_LIMIT:]
                notes_truncated = True
            else:
                notes_excerpt = text
        prior_notes = [
            {
                "timestamp": item.get("timestamp"),
                "text": item["text"][:240],
                "session_id": item.get("session_id"),
                "content_id": item.get("content_id"),
            }
            for item in trusted
        ][-3:]
        events = self.activity()
        misconceptions = []
        for event in events:
            if event.get("type") != "assessment" or target not in event.get("targets", []):
                continue
            data = event.get("data") or {}
            score = data.get("score")
            if score is None or score >= 2:
                continue
            misconceptions.append({
                "timestamp": event.get("timestamp"),
                "question": event.get("message"),
                "answer_summary": data.get("answer_summary"),
                "score": score,
                "kind": data.get("kind"),
                "hints": data.get("hints"),
                "concept": data.get("concept"),
                "session_id": event.get("session_id"),
                "source": "assessment_event",
            })
        entry = self.progress["subtopics"].get(target, blank_progress())
        if not misconceptions:
            for item in (entry.get("history") or [])[-5:]:
                if not isinstance(item, dict):
                    continue
                score = item.get("score")
                if score is None or score >= 2:
                    continue
                misconceptions.append({
                    "timestamp": item.get("timestamp"),
                    "question": None,
                    "answer_summary": None,
                    "score": score,
                    "kind": item.get("kind"),
                    "hints": item.get("hints"),
                    "concept": item.get("concept"),
                    "session_id": item.get("session_id"),
                    "source": "progress_history",
                })
        misconceptions = misconceptions[-3:]
        flags = []
        if entry.get("lapses", 0):
            flags.append(f"lapses:{entry['lapses']}")
        if entry.get("recall_streak", 0):
            flags.append(f"recall_streak:{entry['recall_streak']}")
        if entry.get("history"):
            recent = [item for item in entry["history"][-2:] if isinstance(item, dict)]
            if len(recent) == 2 and all(float(item.get("score", 0) or 0) < 1.5 for item in recent):
                flags.append("stalled_repair")
        return {
            "notes_path": str(notes_path.relative_to(self.root)),
            "notes_exists": notes_exists,
            "notes_excerpt": notes_excerpt,
            "notes_truncated": notes_truncated,
            "prior_notes": prior_notes,
            "misconceptions": misconceptions,
            "evidence": {
                "mastery": round(float(entry.get("mastery", 0) or 0), 4),
                "assessments": int(entry.get("assessments", 0) or 0),
                "study_sessions": int(entry.get("study_sessions", 0) or 0),
                "last_score": entry.get("last_score"),
                "last_assessed_at": entry.get("last_assessed_at"),
                "last_studied_at": entry.get("last_studied_at"),
                "flags": flags,
            },
            "note": "Previous notes and weak evidence are context, not new mastery evidence.",
        }

    def _preflight_pacing(self) -> dict:
        session = self.policy.get("session", {})
        budget = int(session.get("default_minutes", 30))
        short = int(session.get("short_minutes", 15))
        long = int(session.get("long_minutes", 45))
        max_new = int(session.get("max_new_subtopics_per_session", 1))
        idle_gap = session.get("idle_gap_minutes")
        orientation = max(1, min(max(1, budget - 3), int(round(budget * 0.1)) or 1))
        midpoint = max(orientation, min(budget, max(orientation, int(round(budget * 0.5)))))
        application = max(midpoint, min(budget, max(midpoint, int(round(budget * 0.8)))))
        wrap = max(application, min(budget, max(application, budget - 2)))
        checkpoints = [
            {
                "at_minute": orientation,
                "label": "Orientation check",
                "expectation": "Start with one concrete question/problem to reveal the learner's current model; do not diagnose the whole curriculum.",
            },
            {
                "at_minute": midpoint,
                "label": "Midpoint check",
                "expectation": "Ask a short retrieval or prediction check for the core outcome; correct the misconception precisely.",
            },
            {
                "at_minute": application,
                "label": "End-of-lesson application",
                "expectation": "Run an outcome-linked explanation and application check using preflight-approved concepts.",
            },
            {
                "at_minute": wrap,
                "label": "Summary and next step",
                "expectation": "Save notes/flashcards, record assessments, finish the session, and suggest the next action.",
            },
        ]
        # Keep checkpoints strictly increasing while respecting the configured budget.
        last = 0
        for checkpoint in checkpoints:
            minimum = last + 1 if last else 1
            checkpoint["at_minute"] = min(max(checkpoint["at_minute"], minimum), max(budget, minimum))
            last = checkpoint["at_minute"]
        return {
            "budget_minutes": budget,
            "short_minutes": short,
            "long_minutes": long,
            "max_new_subtopics_per_session": max_new,
            "idle_gap_minutes": idle_gap,
            "checkpoints": checkpoints,
            "guidance": "Keep learn sessions to ~25-35 active minutes unless the learner explicitly asks for longer; frame survey subtopics as a map and treat previews as non-assessable.",
        }

    def _preflight_visuals(self, context: dict, subject_id: str, target: str, subtopic: dict) -> dict:
        manifest_path = context["manifest_path"]
        manifest_relative = context["manifest_relative"]
        manifest = load_json(manifest_path, None) if manifest_path.is_file() else None
        patterns = []
        if isinstance(manifest, dict) and isinstance(manifest.get("patterns"), list):
            text = " ".join([
                target,
                subtopic.get("title", ""),
                *[str(value) for value in (subtopic.get("outcomes") or {}).values()],
            ]).lower()
            suggestions: dict[str, str] = {}
            if "retrieval-card" in {item.get("id") for item in manifest["patterns"] if isinstance(item, dict)}:
                suggestions["retrieval-card"] = "Useful for the end-of-lesson one-unit retrieval check."
            if any(word in text for word in (
                "compare", "comparison", "advantage", "purpose", "versus", " vs", "difference",
                "trade-off", "pros", "cons", "alternatives", "contrast",
            )):
                suggestions.setdefault(
                    "comparison-grid",
                    "The outcome asks for comparison/trade-off reasoning; use a small comparison grid.",
                )
            if any(word in text for word in (
                "process", "thread", "state", "sequence", "handshake", "protocol", "trace",
                "timeline", "journey", "schedul", "step", "flow", "algorithm", "replacement",
                "paging", "request", "lifecycle", "transaction", "lock", "deadlock", "recovery",
            )):
                suggestions.setdefault(
                    "step-sequence",
                    "A step trace or sequence helps make the transition/timeline inspectable.",
                )
            if subject_id in {"db", "oop"} or any(word in text for word in (
                "model", "relation", "relationship", "inheritance", "interface", "class",
                "schema", "uml", "er", "layer", "architecture", "hierarchy",
            )):
                suggestions.setdefault(
                    "mermaid-static-diagram",
                    "Relationships/hierarchy in this subject fit a static diagram when it clarifies structure.",
                )
            for pattern in manifest["patterns"]:
                if not isinstance(pattern, dict):
                    continue
                pattern_id = pattern.get("id")
                suggested = pattern_id in suggestions
                patterns.append({
                    "id": pattern_id,
                    "path": pattern.get("path"),
                    "purpose": pattern.get("purpose"),
                    "good_for": pattern.get("good_for", []),
                    "not_good_for": pattern.get("not_good_for", []),
                    "suggested": suggested,
                    "reason": suggestions.get(pattern_id),
                })
        return {
            "manifest_path": manifest_relative,
            "available": bool(patterns),
            "guidance": "Select a pattern only when its good_for matches the teaching goal and not_good_for does not; reuse or copy the minimum useful code, or build a custom visual.",
            "patterns": patterns,
            "suggested_patterns": [item["id"] for item in patterns if item["suggested"]],
            "note": "A visual artifact is teaching support, never mastery evidence.",
        }

    def _preflight_scope_and_blueprint(
        self,
        target: str,
        subject: dict,
        subtopic: dict,
        depth: str,
        prerequisite_ids: list[str],
    ) -> tuple[dict, dict, dict]:
        tier = subtopic.get("tier", "core")
        practical = bool(subtopic.get("safe_practical"))
        mastery_policy = self.policy.get("mastery", {})
        interview_level = int(mastery_policy.get("interview_ready_level", 2))
        prepared_level = int(mastery_policy.get("prepared_level", 3))
        if depth not in PREFLIGHT_DEPTHS:
            raise ValueError(f"depth must be one of {', '.join(PREFLIGHT_DEPTHS)}")
        safe_effective = None
        if tier == "core":
            safe_effective = "prepared" if practical else "interview-ready"
        if depth == "safe" and safe_effective is None:
            raise ValueError(
                f"target {target} has tier {tier!r} beyond the Safe Target; "
                "pass --depth prepared or --depth expert explicitly"
            )
        effective = safe_effective if depth == "safe" else depth
        if effective is None:
            effective = "prepared"
        explicit_override = bool(
            depth != "safe" and (safe_effective is None or effective != safe_effective)
        )
        exceeds_safe = bool(
            tier != "core"
            or effective == "expert"
            or (
                safe_effective is not None
                and DEPTH_RANK[effective] > DEPTH_RANK[safe_effective]
            )
        )
        below_safe = bool(
            safe_effective == "prepared" and DEPTH_RANK[effective] < DEPTH_RANK["prepared"]
        )
        within_safe = not exceeds_safe and not below_safe
        outcomes = subtopic.get("outcomes") or {}
        core_outcomes = ["interview_ready"]
        if effective in {"prepared", "expert"}:
            core_outcomes.append("prepared")
        if effective == "expert":
            core_outcomes.append("expert_extension")
        deferred_outcomes = [
            outcome for outcome in ("interview_ready", "prepared")
            if outcome not in core_outcomes and outcomes.get(outcome)
        ]
        if "expert_extension" not in core_outcomes:
            deferred_outcomes.append("expert_extension")
        expert_statement = (subject.get("milestones") or {}).get("expert") or (
            f"Optional expert extension for {subtopic['title']}: deepen internals, trade-offs, and unfamiliar transfer."
        )

        def outcome_statement(outcome: str) -> str:
            if outcome == "expert_extension":
                return expert_statement
            return outcomes.get(outcome) or f"Curriculum outcome {outcome} for {subtopic['title']}."

        def outcome_level(outcome: str) -> int:
            if outcome == "prepared":
                return prepared_level
            if outcome == "expert_extension":
                return 4
            return interview_level

        core_scope = []
        for outcome in core_outcomes:
            concept_id = f"outcome:{target}:{outcome}"
            core_scope.append({
                "id": concept_id,
                "concept_id": concept_id,
                "kind": "outcome",
                "outcome": outcome,
                "label": f"{outcome.replace('_', '-')} outcome",
                "statement": outcome_statement(outcome),
                "assessable": True,
                "required_level": outcome_level(outcome),
                "source": "subject.milestones.expert" if outcome == "expert_extension" else "curriculum.outcomes",
            })
        deferred_scope = []
        for outcome in deferred_outcomes:
            concept_id = f"outcome:{target}:{outcome}"
            deferred_scope.append({
                "id": concept_id,
                "concept_id": concept_id,
                "kind": "outcome",
                "outcome": outcome,
                "label": f"{outcome.replace('_', '-')} outcome",
                "statement": outcome_statement(outcome),
                "assessable": False,
                "reason": (
                    f"Deferred: depth {depth!r} does not include {outcome}; "
                    "refresh preflight with a deeper explicit depth before teaching or assessing it."
                ),
            })
        preview_only = []
        for preview_id, reason in CROSS_SUBJECT_PREVIEWS.get(subject["id"], []):
            if preview_id == target or preview_id not in self.index:
                continue
            preview_subject, preview_topic, preview = self.index[preview_id]
            preview_only.append({
                "id": f"preview:{preview_id}",
                "subtopic_id": preview_id,
                "kind": "cross_subject_preview",
                "subject": preview_subject["id"],
                "topic": preview_topic["id"],
                "title": preview["title"],
                "assessable": False,
                "reason": reason,
            })
        constraints = []
        if tier == "core":
            if practical:
                constraints.append(
                    f"Safe Target requires interview_ready at level {interview_level} and prepared practical at level {prepared_level}."
                )
            else:
                constraints.append(
                    f"Safe Target requires interview_ready at level {interview_level}; the prepared outcome is deferred unless a deeper depth is requested."
                )
        else:
            constraints.append(
                f"Target tier {tier!r} lies beyond the default Safe Target; an explicit depth override is required."
            )
        if explicit_override:
            constraints.append(
                f"Explicit depth override: requested {depth!r}, effective scope {effective!r}."
            )
        if below_safe:
            constraints.append(
                f"Requested depth is below the Safe Practical requirement (prepared level {prepared_level})."
            )
        if deferred_scope:
            constraints.append(
                "Deferred and preview-only material is non-assessable in this lesson."
            )
        constraints.append(
            "Only preflight-approved core concepts or previously verified concepts may be assessed during learn sessions."
        )
        safe_target = {
            "default": self.policy.get("default_target", "safe"),
            "safe_practical": practical,
            "required_level": prepared_level if practical else interview_level,
            "interview_ready_level": interview_level,
            "safe_practical_level": prepared_level,
            "safe_effective_depth": safe_effective,
            "within_safe_target": within_safe,
            "exceeds_safe_target": exceeds_safe,
            "below_safe_target": below_safe,
            "explicit_depth_override": explicit_override,
            "constraints": constraints,
        }
        curriculum = {
            "subject": {"id": subject["id"], "title": subject["title"]},
            "topic": {"id": self.index[target][1]["id"], "title": self.index[target][1]["title"]},
            "target": {
                "id": target,
                "title": subtopic["title"],
                "tier": tier,
                "safe_practical": practical,
                "prerequisites": list(subtopic.get("prerequisites", [])),
                "source_ids": list(subtopic.get("source_ids", [])),
            },
            "outcomes": dict(outcomes),
            "tier": tier,
            "safe_practical": practical,
            "depth": {
                "requested": depth,
                "effective": effective,
                "explicit_override": explicit_override,
                "within_safe_target": within_safe,
                "exceeds_safe_target": exceeds_safe,
                "below_safe_target": below_safe,
            },
            "safe_target": safe_target,
            "outcomes_in_scope": {
                outcome: outcome_statement(outcome) for outcome in core_outcomes
            },
            "outcomes_deferred": {
                outcome: outcome_statement(outcome) for outcome in deferred_outcomes
            },
        }
        blueprint_concepts = []
        blueprint_items = []
        for entry in core_scope:
            outcome = entry["outcome"]
            if outcome == "interview_ready":
                assessment_kind = "recall"
                strategy = (
                    "Ask for an in-own-words explanation and a concrete standard example; "
                    "follow with one short why/what-if check."
                )
            elif outcome == "prepared":
                assessment_kind = "application"
                strategy = (
                    "Give an unfamiliar scenario/application problem; require reasoning, trade-offs, "
                    "and one follow-up."
                )
            else:
                assessment_kind = "application"
                strategy = (
                    "Test unfamiliar transfer, internals/trade-offs, and justification at expert depth."
                )
            blueprint_concepts.append({
                "id": entry["id"],
                "concept_id": entry["concept_id"],
                "outcome": outcome,
                "outcome_statement": entry["statement"],
                "required_level": entry["required_level"],
                "assessable": True,
                "kind": assessment_kind,
                "strategy": strategy,
                "scope": "core",
            })
            blueprint_items.append({
                "id": f"blueprint:{entry['id']}",
                "concept_id": entry["concept_id"],
                "outcome": outcome,
                "outcome_statement": entry["statement"],
                "kind": assessment_kind,
                "target_level": entry["required_level"],
                "assessable": True,
                "strategy": strategy,
            })
        default_concept = f"outcome:{target}:interview_ready"
        blueprint = {
            "target": target,
            "outcomes": {
                **{key: outcome_statement(key) for key in core_outcomes},
            },
            "concepts": blueprint_concepts,
            "items": blueprint_items,
            "approved_concepts": [item["concept_id"] for item in blueprint_concepts],
            "deferred_concepts": [item["concept_id"] for item in deferred_scope],
            "non_assessable_previews": [item["id"] for item in preview_only],
            "default_concept": default_concept,
            "note": "Assessments in a learn session validate concepts against approved_concepts or previously verified evidence.",
        }
        scope = {
            "core": core_scope,
            "deferred": deferred_scope,
            "preview_only": preview_only,
            "primer_prerequisites": list(prerequisite_ids),
            "note": "Core material is assessable; deferred and cross-subject preview-only material must not be assessed in this lesson.",
        }
        return curriculum, scope, blueprint

    def build_preflight_record_data(self, target: str, depth: str = "safe") -> dict:
        """Assemble the complete context payload for a target without recording it."""

        if depth not in PREFLIGHT_DEPTHS:
            raise ValueError(f"depth must be one of {', '.join(PREFLIGHT_DEPTHS)}")
        self._sync_config_from_store()
        self.require_targets([target])
        subject, topic, subtopic = self.index[target]
        if self._active_tx is not None:
            progress = self._active_tx.get_progress()
        else:
            progress = self.store.get_progress()
        previous_progress = self.progress
        self.progress = progress
        try:
            at = now_utc()
            context_checksums, context = self._preflight_checksums(target, depth)
            prerequisites = self._preflight_prerequisites(target, at)
            curriculum, scope, blueprint = self._preflight_scope_and_blueprint(
                target, subject, subtopic, depth, [item["id"] for item in prerequisites["items"]]
            )
            scope["primer_prerequisites"] = [
                item["prerequisite"] for item in prerequisites["primers"]
            ]
            scope["blocked_prerequisites"] = [
                item["prerequisite"] for item in prerequisites["blockers"]
            ]
            sources = self._preflight_sources(context)
            glossary = self._preflight_glossary(target, [item["id"] for item in prerequisites["items"]])
            previous_context = self._preflight_previous_context(target, at)
            pacing = self._preflight_pacing()
            visuals = self._preflight_visuals(context, subject["id"], target, subtopic)
            current = self.current_session()
            active_session = None
            if current:
                bindings = current.get("preflight_ids") or {}
                active_session = {
                    "id": current.get("id"),
                    "mode": current.get("mode"),
                    "status": current.get("status"),
                    "targets": current.get("targets", []),
                    "covers_target": target in current.get("targets", []),
                    "preflight_bound": target in bindings or any(
                        isinstance(item, dict) and item.get("target") == target
                        for item in current.get("preflights", [])
                    ),
                }
            record = {
                "schema_version": PREFLIGHT_SCHEMA_VERSION,
                "target": target,
                "depth": depth,
                "recorded_at": iso(at),
                "subject": {"id": subject["id"], "title": subject["title"]},
                "topic": {"id": topic["id"], "title": topic["title"]},
                "curriculum": curriculum,
                "safe_target": curriculum["safe_target"],
                "fingerprint": context["fingerprint"],
                "context_checksums": context_checksums,
                "decision": prerequisites["decision"],
                "prerequisites": prerequisites,
                "sources": sources,
                "knowledge_pack": context["knowledge_pack"],
                "glossary": glossary,
                "previous_context": previous_context,
                "scope": scope,
                "assessment_blueprint": blueprint,
                "pacing": pacing,
                "visuals": visuals,
                "active_session": active_session,
            }
            return record
        finally:
            self.progress = previous_progress

    # -- recording -------------------------------------------------------
    def preflight(self, target: str, depth: str | None = "safe",
                  request_id: str | None = None) -> dict:
        if depth is None:
            depth = "safe"

        def operation():
            data = self.build_preflight_record_data(target, depth)
            preflight_id = f"pf-{uuid.uuid4().hex[:12]}"
            version = self._active_tx.next_preflight_version(target)
            record = {
                **data,
                "preflight_id": preflight_id,
                "version": version,
            }
            self._active_tx.save_preflight(record)
            scope_summary = {
                "core": [item["id"] for item in record["scope"]["core"]],
                "deferred": [item["id"] for item in record["scope"]["deferred"]],
                "preview_only": [item["id"] for item in record["scope"]["preview_only"]],
            }
            self.log_activity(
                None,
                "preflight",
                f"Lesson preflight v{version} recorded for {target} ({depth})",
                [target],
                {
                    "preflight_id": preflight_id,
                    "version": version,
                    "schema_version": PREFLIGHT_SCHEMA_VERSION,
                    "depth": depth,
                    "effective_depth": record["curriculum"]["depth"]["effective"],
                    "fingerprint": record["fingerprint"],
                    "decision": record["decision"],
                    "prerequisites": {
                        "decision": record["prerequisites"]["decision"],
                        "missing": record["prerequisites"]["missing"],
                        "primers": [item["prerequisite"] for item in record["prerequisites"]["primers"]],
                        "blockers": [item["prerequisite"] for item in record["prerequisites"]["blockers"]],
                    },
                    "scope": scope_summary,
                },
            )
            return record

        return self._mutate("preflight", operation, request_id=request_id)

    def get_preflight(self, preflight_id: str) -> dict | None:
        if self._active_tx is not None:
            return self._active_tx.get_preflight(preflight_id)
        return self.store.get_preflight(preflight_id)

    def current_preflight(self, target: str) -> dict | None:
        if self._active_tx is not None:
            return self._active_tx.get_current_preflight(target)
        return self.store.get_current_preflight(target)

    def preflight_history(self, target: str | None = None, current_only: bool = False) -> list[dict]:
        if self._active_tx is not None:
            return self._active_tx.list_preflights(target=target, current_only=current_only)
        return self.store.list_preflights(target=target, current_only=current_only)

    # -- staleness and start validation ----------------------------------
    def preflight_staleness(self, record: dict) -> list[str]:
        self._sync_config_from_store()
        target = record.get("target")
        depth = record.get("depth")
        if target not in self.index:
            return ["target_missing"]
        if depth not in PREFLIGHT_DEPTHS:
            return ["depth_invalid"]
        reasons = []
        if record.get("schema_version") != PREFLIGHT_SCHEMA_VERSION:
            reasons.append("schema_version")
        stored = record.get("context_checksums") or {}
        fresh, _context = self._preflight_checksums(target, depth)
        for key in (
            "target_definition",
            "prerequisites",
            "sources",
            "policy",
            "visual_library",
            "knowledge_pack",
            "depth",
            "schema_version",
        ):
            if stored.get(key) != fresh.get(key):
                reasons.append(key)
        expected = data_checksum({
            "target": target,
            "depth": depth,
            "schema_version": PREFLIGHT_SCHEMA_VERSION,
            "checksums": fresh,
        })
        if record.get("fingerprint") != expected and not reasons:
            reasons.append("fingerprint")
        return reasons

    def validate_preflight_for_start(self, target: str, depth: str | None = None) -> dict:
        record = self.current_preflight(target)
        if record is None:
            command = f"python3 scripts/study.py preflight --target {target}"
            raise ValueError(
                f"learning target {target} has no recorded lesson preflight; run: {command}"
            )
        if depth is not None and record.get("depth") != depth:
            raise ValueError(
                f"current preflight for {target} is for depth {record.get('depth')!r}, not {depth!r}; "
                f"refresh it with: python3 scripts/study.py preflight --target {target} --depth {depth}"
            )
        reasons = self.preflight_staleness(record)
        if reasons:
            detail = ", ".join(reasons)
            refresh = f"python3 scripts/study.py preflight --target {target}"
            if record.get("depth") and record.get("depth") != "safe":
                refresh += f" --depth {record.get('depth')}"
            raise ValueError(
                f"preflight for {target} is stale ({detail}); refresh it with: {refresh}"
            )
        if record.get("decision") == "blocker":
            blockers = record.get("prerequisites", {}).get("blockers", [])
            missing = ", ".join(item.get("prerequisite", "") for item in blockers) or ", ".join(
                record.get("prerequisites", {}).get("missing", [])
            )
            raise ValueError(
                f"preflight for {target} is blocked by missing prerequisite evidence: {missing}; "
                "learn and assess the prerequisite(s), then refresh the preflight"
            )
        return record

    def preflight_summary(self, record: dict) -> str:
        target = record["target"]
        curriculum = record["curriculum"]
        depth = curriculum["depth"]
        lines = [
            f"Preflight {record['preflight_id']} v{record['version']} for {target} — {curriculum['target']['title']}",
            f"Subject: {curriculum['subject']['title']} / {curriculum['topic']['title']} | tier: {curriculum['tier']}"
            f"{' | safe_practical' if curriculum['safe_practical'] else ''}",
            f"Depth: requested {depth['requested']} -> effective {depth['effective']} | "
            f"Safe Target within={curriculum['safe_target']['within_safe_target']} "
            f"exceeds={curriculum['safe_target']['exceeds_safe_target']} | decision: {record['decision']}",
            "Safe Target constraints: " + "; ".join(curriculum["safe_target"]["constraints"]),
            f"Prerequisites: {record['prerequisites']['summary']}",
        ]
        for item in record["prerequisites"]["items"]:
            evidence = item["evidence"]
            lines.append(
                f"  - {item['id']} ({item['title']}): {item['decision']} — mastery {evidence['mastery']:.2f}/4, "
                f"assessments {evidence['assessments']}, status {evidence['status']}: {item['reason']}"
            )
        lines.append(f"Sources: {len(record['sources']['all'])} canonical reference(s)")
        for source in record["sources"]["all"]:
            lines.append(
                f"  - [{source['id']}] {source['evidence_quality']} {source['url']}".rstrip()
            )
        knowledge = record["knowledge_pack"]
        lines.append(
            f"Knowledge pack: {knowledge['status']} (integration v{knowledge['integration_version']}, "
            f"fallback: {knowledge.get('fallback', {}).get('strategy') if knowledge.get('fallback') else 'none'})"
        )
        glossary = record["glossary"]
        lines.append(
            f"Glossary ({glossary['count']} target-related term(s)): "
            + (", ".join(f"{term['term']} [{term['tier']}]" for term in glossary["terms"]) or "none")
        )
        previous = record["previous_context"]
        lines.append(
            f"Previous context: notes {'yes' if previous['notes_exists'] else 'no'} "
            f"({previous['notes_path']}), prior notes {len(previous['prior_notes'])}, "
            f"misconceptions {len(previous['misconceptions'])} (mastery {previous['evidence']['mastery']:.2f}/4)"
        )
        lines.append(
            f"Scope: core {len(record['scope']['core'])}, deferred {len(record['scope']['deferred'])}, "
            f"preview-only {len(record['scope']['preview_only'])}"
        )
        for item in record["scope"]["core"]:
            lines.append(f"  + core [{item['required_level']}] {item['id']}: {item['statement']}")
        for item in record["scope"]["deferred"]:
            lines.append(f"  - deferred {item['id']}: {item['reason']}")
        for item in record["scope"]["preview_only"]:
            lines.append(f"  ~ preview-only (non-assessable) {item['id']}: {item['reason']}")
        blueprint = record["assessment_blueprint"]
        lines.append(f"Assessment blueprint ({len(blueprint['items'])} item(s), default concept {blueprint['default_concept']}):")
        for item in blueprint["items"]:
            lines.append(
                f"  - [{item['kind']} L{item['target_level']}] {item['concept_id']} -> {item['outcome_statement']}"
            )
        pacing = record["pacing"]
        lines.append(
            f"Pacing: {pacing['budget_minutes']}m budget (short {pacing['short_minutes']}m, long {pacing['long_minutes']}m); "
            "checkpoints "
            + ", ".join(f"{item['at_minute']}m {item['label']}" for item in pacing["checkpoints"])
        )
        visuals = record["visuals"]
        lines.append(
            f"Visuals: {visuals['manifest_path']} available={visuals['available']} suggested="
            + (", ".join(visuals["suggested_patterns"]) or "none")
        )
        return "\n".join(lines)

    # -- validation ------------------------------------------------------
    def validate_preflights(self) -> list[str]:
        errors = []
        with self.store._read_connection() as repo:
            rows = repo.conn.execute(
                "SELECT * FROM preflights ORDER BY target, version"
            ).fetchall()
        current_by_target: dict[str, int] = {}
        previous_version: dict[str, int] = {}
        required_sections = (
            "schema_version", "preflight_id", "version", "target", "depth", "recorded_at",
            "curriculum", "safe_target", "fingerprint", "context_checksums", "decision",
            "prerequisites", "sources", "knowledge_pack", "glossary", "previous_context",
            "scope", "assessment_blueprint", "pacing", "visuals",
        )
        for row in rows:
            preflight_id = row["preflight_id"]
            label = f"preflight {preflight_id}"
            try:
                data = json.loads(row["data"])
            except Exception as error:
                errors.append(f"{label}: invalid JSON payload: {error}")
                continue
            if not isinstance(data, dict):
                errors.append(f"{label}: payload must be an object")
                continue
            for section in required_sections:
                if section not in data:
                    errors.append(f"{label}: missing required section {section}")
            if data.get("schema_version") != PREFLIGHT_SCHEMA_VERSION:
                errors.append(f"{label}: unsupported schema_version {data.get('schema_version')!r}")
            if data.get("preflight_id") != preflight_id:
                errors.append(f"{label}: row preflight_id does not match payload")
            if data.get("target") != row["target"] or data.get("version") != row["version"]:
                errors.append(f"{label}: row target/version does not match payload")
            if data.get("depth") != row["depth"]:
                errors.append(f"{label}: row depth does not match payload")
            if data.get("fingerprint") != row["fingerprint"]:
                errors.append(f"{label}: row fingerprint does not match payload")
            if data.get("schema_version") != row["schema_version"]:
                errors.append(f"{label}: row schema_version does not match payload")
            if data_checksum(data) != row["payload_checksum"]:
                errors.append(f"{label}: payload checksum does not match stored record")
            if data.get("target") not in self.index:
                if row["current"]:
                    errors.append(f"{label}: current preflight references unknown target {data.get('target')}")
            if data.get("depth") not in PREFLIGHT_DEPTHS:
                errors.append(f"{label}: invalid depth {data.get('depth')!r}")
            if data.get("decision") not in {"ready", "primer", "blocker"}:
                errors.append(f"{label}: invalid decision {data.get('decision')!r}")
            version = int(row["version"])
            if version < 1:
                errors.append(f"{label}: version must be positive")
            if row["target"] in previous_version and version <= previous_version[row["target"]]:
                errors.append(f"{label}: versions for target are not increasing")
            previous_version[row["target"]] = version
            if row["current"]:
                current_by_target[row["target"]] = current_by_target.get(row["target"], 0) + 1
            scope = data.get("scope") if isinstance(data.get("scope"), dict) else {}
            for key in ("core", "deferred", "preview_only"):
                if not isinstance(scope.get(key), list):
                    errors.append(f"{label}: scope.{key} must be a list")
            core = scope.get("core") if isinstance(scope.get("core"), list) else []
            deferred = scope.get("deferred") if isinstance(scope.get("deferred"), list) else []
            preview = scope.get("preview_only") if isinstance(scope.get("preview_only"), list) else []
            if any(not isinstance(item, dict) or not item.get("assessable") for item in core):
                errors.append(f"{label}: scope.core entries must be assessable")
            if any(not isinstance(item, dict) or item.get("assessable") for item in deferred):
                errors.append(f"{label}: scope.deferred entries must be non-assessable")
            if any(not isinstance(item, dict) or item.get("assessable") for item in preview):
                errors.append(f"{label}: scope.preview_only entries must be non-assessable")
            blueprint = data.get("assessment_blueprint") if isinstance(data.get("assessment_blueprint"), dict) else {}
            core_ids = {item.get("id") for item in core if isinstance(item, dict)}
            concept_ids = {
                item.get("concept_id") for item in blueprint.get("concepts", [])
                if isinstance(item, dict)
            }
            if concept_ids != core_ids:
                errors.append(f"{label}: assessment blueprint concepts do not match scope.core")
            if blueprint.get("default_concept") not in concept_ids:
                errors.append(f"{label}: default_concept is not an approved core concept")
            for item in blueprint.get("items", []):
                if not isinstance(item, dict) or item.get("concept_id") not in concept_ids:
                    errors.append(f"{label}: blueprint item references an unapproved concept")
            checksums = data.get("context_checksums")
            if not isinstance(checksums, dict) or not checksums:
                errors.append(f"{label}: context_checksums must be a non-empty object")
            fingerprint = data_checksum({
                "target": row["target"],
                "depth": row["depth"],
                "schema_version": row["schema_version"],
                "checksums": checksums,
            }) if isinstance(checksums, dict) else None
            if fingerprint != row["fingerprint"]:
                errors.append(f"{label}: fingerprint does not match checksums/target/depth")
        for target, count in current_by_target.items():
            if count > 1:
                errors.append(f"preflight: target {target} has {count} current preflight records")
        return errors
