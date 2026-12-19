"""Start-time readiness checks, quarantine separation, and taught-concept ledger."""

from __future__ import annotations

from collections import Counter

from .common import iso, now_utc
from .glossary import canonical_term

READINESS_SCHEMA_VERSION = 1
READINESS_MODES = ("learn", "revise", "interview")
LEDGER_SCHEMA_VERSION = 1
QUARANTINE_NOTE = (
    "Quarantined, draft, and stale content is NOT teaching material and cannot be "
    "used as a teaching or revision basis or counted as taught."
)
CANONICALIZATION_NOTE = (
    "Ledger IDs are normalized consistently: assessment, pack, and outcome concepts "
    "keep their exact concept IDs (trimmed); glossary terms use canonical "
    "'term:<subject>:<trimmed-lowercased-term>' IDs. Preview assessments are excluded "
    "from the ledger because they are unscored diagnostic exposure only."
)


def canonical_term_id(subject_id: str, term: str) -> str:
    return f"term:{str(subject_id).strip().casefold()}:{canonical_term(str(term))}"


def normalize_ledger_id(raw: str) -> str:
    """Normalize one assessment/ledger concept or term ID."""

    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("concept IDs must be non-empty strings")
    value = raw.strip()
    parts = value.split(":", 2)
    if len(parts) == 3 and parts[0].strip().casefold() == "term":
        subject = parts[1].strip().casefold()
        term = parts[2].strip()
        if not subject or not term:
            raise ValueError(
                f"invalid glossary term ID {raw!r}; expected 'term:<subject>:<term>'"
            )
        return f"term:{subject}:{canonical_term(term)}"
    return value


def content_trust_label(item: dict, trusted: bool) -> str:
    if trusted:
        return "trusted_teaching"
    data = item.get("data") or {}
    if data.get("archived") is True:
        return "non_teaching_archived"
    status = str(item.get("status") or "unknown")
    if status == "approved":
        return "non_teaching_untrusted_pack_binding"
    if status in {"quarantined", "draft", "stale"}:
        return f"non_teaching_{status}"
    return f"non_teaching_{status}"


def content_teaching_metadata(item: dict, trusted: bool) -> dict:
    """Machine-readable and human-clear teaching/non-teaching markers for content."""

    allowed = bool(trusted)
    data = item.get("data") or {}
    if allowed:
        note = "Teaching material: approved content is trusted for teaching/revision views."
    elif data.get("archived") is True:
        note = (
            "NOT teaching material: archived content is excluded from active/trusted/"
            "teaching/revision views; its historical review and schedule evidence is preserved."
        )
    else:
        status = str(item.get("status") or "unknown")
        legacy = " (legacy)" if item.get("legacy") else ""
        note = (
            f"NOT teaching material: {status}{legacy} content is excluded from trusted "
            "teaching/revision views until it is reviewed/approved or corrected."
        )
    return {
        "trusted": allowed,
        "teaching_allowed": allowed,
        "trust_label": content_trust_label(item, allowed),
        "teaching_note": note,
    }


class ReadinessMixin:
    def provisional_instruction_allowed(self) -> bool:
        """True only when policy explicitly enables provisional ungrounded start."""

        return bool(self._pack_policy().get("allow_provisional_instruction", False))

    # -- taught-concept ledger ------------------------------------------
    def taught_ledger(self, target: str) -> dict:
        """Derive an audit-friendly per-target taught/trusted concept ledger."""

        self.require_targets([target])
        subject_id = self.index[target][0]["id"]
        repo = self._repo()
        events = self.activity()
        content_items = repo.list_content_items()
        teaching_allowed_ids = {
            item["content_id"]
            for item in content_items
            if self.is_content_trusted(item)
        }

        assessment_entries: list[dict] = []
        seen_assessment: set[tuple[str, str | None]] = set()
        for event in events:
            if event.get("type") != "assessment":
                continue
            if target not in (event.get("targets") or []):
                continue
            data = event.get("data") or {}
            if data.get("preview"):
                continue
            raw_concepts: list[str] = []
            if isinstance(data.get("concepts"), list):
                raw_concepts.extend(
                    str(item).strip() for item in data["concepts"]
                    if isinstance(item, str) and item.strip()
                )
            if isinstance(data.get("concept"), str) and data["concept"].strip():
                raw_concepts.insert(0, data["concept"].strip())
            if not raw_concepts:
                raw_concepts = [f"outcome:{target}:interview_ready"]
            for raw in raw_concepts:
                try:
                    concept_id = normalize_ledger_id(raw)
                except ValueError:
                    continue
                key = (concept_id, event.get("event_id"))
                if key in seen_assessment:
                    continue
                seen_assessment.add(key)
                assessment_entries.append({
                    "id": concept_id,
                    "kind": "assessment_concept",
                    "source": "assessment_event",
                    "event_id": event.get("event_id"),
                    "session_id": event.get("session_id"),
                    "timestamp": event.get("timestamp"),
                    "score": data.get("score"),
                    "context": data.get("context"),
                    "mode": event.get("mode"),
                })

        glossary_entries: list[dict] = []
        non_teaching_glossary_entries: list[dict] = []
        glossary_doc = self._read_glossary(subject_id)
        items_by_id = {item["content_id"]: item for item in content_items}
        for entry in glossary_doc.get("terms") or []:
            if not isinstance(entry, dict) or not isinstance(entry.get("term"), str):
                continue
            if entry.get("archived") is True:
                continue
            introduced = entry.get("introduced_in") if isinstance(entry.get("introduced_in"), dict) else {}
            used_in = [value for value in (entry.get("used_in") or []) if isinstance(value, str)]
            if introduced.get("subtopic") != target and target not in used_in:
                continue
            term_key = canonical_term(entry["term"])
            content_id = f"glossary:{subject_id}:{term_key}"
            if content_id not in teaching_allowed_ids:
                item = items_by_id.get(content_id) or {}
                non_teaching_glossary_entries.append({
                    "id": canonical_term_id(subject_id, entry["term"]),
                    "kind": "glossary_term",
                    "source": "non_teaching_glossary_record",
                    "subject": subject_id,
                    "term": entry["term"],
                    "status": item.get("status"),
                    "legacy": bool(item.get("legacy")),
                    "teaching_allowed": False,
                    "content_id": content_id,
                })
                continue
            item = items_by_id.get(content_id) or {}
            item_data = item.get("data") or {}
            glossary_entries.append({
                "id": canonical_term_id(subject_id, entry["term"]),
                "kind": "glossary_term",
                "source": "trusted_glossary_record",
                "subject": subject_id,
                "term": entry["term"],
                "tier": entry.get("tier"),
                "definition": entry.get("definition"),
                "content_id": content_id,
                "event_id": item_data.get("event_id"),
                "session_id": introduced.get("session_id"),
                "timestamp": introduced.get("timestamp"),
            })

        pack_context, _digest = self.knowledge_pack_context(target)
        pack_entries: list[dict] = []
        binding = None
        if pack_context.get("trusted") and isinstance(pack_context.get("pack"), dict):
            content = pack_context["pack"]
            binding = {
                "pack_id": pack_context.get("pack_id"),
                "target": target,
                "revision": pack_context.get("revision"),
                "digest": pack_context.get("digest"),
                "content_digest": pack_context.get("content_digest"),
            }
            for concept in content.get("core_concepts") or []:
                if not isinstance(concept, dict):
                    continue
                raw_id = concept.get("concept_id") or concept.get("id")
                if not isinstance(raw_id, str) or not raw_id.strip():
                    continue
                pack_entries.append({
                    "id": normalize_ledger_id(raw_id),
                    "kind": "trusted_pack_concept",
                    "source": "trusted_knowledge_pack",
                    "pack_id": pack_context.get("pack_id"),
                    "revision": pack_context.get("revision"),
                    "digest": pack_context.get("digest"),
                    "title": concept.get("title"),
                    "outcome": concept.get("outcome"),
                })
            for outcome in (content.get("outcomes") or {}).keys():
                if not isinstance(outcome, str) or not outcome.strip():
                    continue
                pack_entries.append({
                    "id": f"outcome:{target}:{outcome}",
                    "kind": "trusted_outcome_concept",
                    "source": "trusted_knowledge_pack",
                    "pack_id": pack_context.get("pack_id"),
                    "revision": pack_context.get("revision"),
                    "digest": pack_context.get("digest"),
                    "outcome": outcome,
                })

        trusted_content = [
            {
                "content_id": item["content_id"],
                "content_type": item.get("content_type"),
                "status": item.get("status"),
            }
            for item in content_items
            if item.get("target") == target and item["content_id"] in teaching_allowed_ids
        ]
        entries = [*assessment_entries, *glossary_entries, *pack_entries]
        allowed_concepts = sorted({entry["id"] for entry in entries})
        return {
            "schema_version": LEDGER_SCHEMA_VERSION,
            "target": target,
            "subject": subject_id,
            "canonicalization": CANONICALIZATION_NOTE,
            "entries": entries,
            "assessment_concepts": assessment_entries,
            "glossary_terms": glossary_entries,
            "non_teaching_glossary_terms": non_teaching_glossary_entries,
            "trusted_pack_concepts": pack_entries,
            "trusted_content": trusted_content,
            "allowed_concepts": allowed_concepts,
            "allowed_terms": sorted(
                concept for concept in allowed_concepts if concept.startswith("term:")
            ),
            "count": len(allowed_concepts),
        }

    # -- readiness -------------------------------------------------------
    def _content_counts_for_target(self, target: str) -> tuple[dict, dict]:
        subject_id = self.index[target][0]["id"]
        items = self._repo().list_content_items()
        trusted = {"notes": 0, "cards": 0, "glossary": 0, "artifacts": 0}
        non_teaching_by_type = {"notes": 0, "cards": 0, "glossary": 0, "artifacts": 0}
        type_keys = {
            "note": "notes",
            "flashcard": "cards",
            "glossary_term": "glossary",
            "artifact": "artifacts",
        }
        status_counts: Counter = Counter()
        legacy_non_teaching = 0
        legacy_total = 0
        non_teaching_total = 0
        relevant = []
        for item in items:
            item_type = item.get("content_type")
            target_match = item.get("target") == target
            if item_type == "glossary_term":
                data = item.get("data") or {}
                introduced = data.get("introduced_in") if isinstance(data.get("introduced_in"), dict) else {}
                used_in = data.get("used_in") if isinstance(data.get("used_in"), list) else []
                subject = data.get("subject")
                target_match = subject == subject_id and (
                    item.get("target") == target
                    or introduced.get("subtopic") == target
                    or target in used_in
                )
            if not target_match:
                continue
            relevant.append(item)
            key = type_keys.get(item_type, item_type or "other")
            allowed = self.is_content_trusted(item)
            if item.get("legacy"):
                legacy_total += 1
            if allowed:
                trusted[key] = trusted.get(key, 0) + 1
            else:
                non_teaching_total += 1
                status = str(item.get("status") or "unknown")
                status_counts[status] += 1
                if item.get("legacy"):
                    legacy_non_teaching += 1
                non_teaching_by_type[key] = non_teaching_by_type.get(key, 0) + 1
        trusted["total"] = sum(trusted.values())
        non_teaching = {
            "quarantined": int(status_counts.get("quarantined", 0)),
            "draft": int(status_counts.get("draft", 0)),
            "stale": int(status_counts.get("stale", 0)),
            "legacy": int(legacy_non_teaching),
            "legacy_total": int(legacy_total),
            "approved_untrusted": int(status_counts.get("approved", 0)),
            "other": int(sum(
                count for status, count in status_counts.items()
                if status not in {"quarantined", "draft", "stale", "approved"}
            )),
            "total": int(non_teaching_total),
            "by_type": non_teaching_by_type,
            "note": QUARANTINE_NOTE,
        }
        return trusted, non_teaching

    def _pack_readiness_summary(self, target: str) -> tuple[dict, dict | None, str]:
        context, _digest = self.knowledge_pack_context(target)
        binding = self.current_pack_binding(target) if context.get("trusted") else None
        status = context.get("status")
        trust_reasons = list(context.get("trust_reasons") or [])
        if not trust_reasons:
            freshness = context.get("freshness") if isinstance(context.get("freshness"), dict) else {}
            trust_reasons.extend(freshness.get("reasons") or [])
            validation = context.get("validation") if isinstance(context.get("validation"), dict) else {}
            trust_reasons.extend(validation.get("errors") or [])
        if status == "not_available":
            trust_reasons = ["no_knowledge_pack_recorded"]
        trust_reasons = list(dict.fromkeys(str(item) for item in trust_reasons if str(item).strip()))
        summary = {
            "status": status,
            "trusted": bool(context.get("trusted")),
            "pack_id": context.get("pack_id"),
            "revision": context.get("revision"),
            "digest": context.get("digest"),
            "content_digest": context.get("content_digest"),
            "binding": binding,
            "grounding": context.get("grounding"),
            "freshness": context.get("freshness"),
            "review": context.get("review"),
            "trust_reasons": trust_reasons,
        }
        canonical = context.get("pack") if context.get("trusted") else None
        return summary, canonical, str(status or "not_available")

    def _research_remediation(self, target: str, mode: str, pack_status: str) -> dict:
        return {
            "action": "run_research_workflow",
            "skill": "research",
            "priority": 1,
            "blocking": True,
            "target": target,
            "reason": (
                f"Target {target} has no current trusted independently reviewed published "
                f"knowledge pack (status: {pack_status}). Author/import a draft pack, have a "
                "fresh independent read-only reviewer distinct from the author review it "
                "(never self-approve), and publish it with an explicit maintainer identity."
            ),
            "steps": [
                "Author or refresh knowledge_packs/<subtopic-id>.json grounded in registered primary sources.",
                "Run research validate --file ... and research import --file ... to create a draft revision.",
                "In a fresh read-only reviewer context distinct from the author, follow workflows/knowledge-pack-contract.md and submit research review --target <id> --revision <n> --reviewer-file ...; never self-approve.",
                "Maintainer publishes with explicit identity/reason: research publish --target <id> --revision <n> --maintainer <maintainer> --reason \"...\".",
                f"Reload readiness and start from the canonical pack: readiness --target {target} --mode {mode}"
                + (f"; preflight --target {target}" if mode == "learn" else "") + ".",
            ],
            "commands": [
                f"python3 scripts/study.py research list --json",
                f"python3 scripts/study.py research show --target {target}",
                f"python3 scripts/study.py research validate --file knowledge_packs/{target}.json --json",
                f"python3 scripts/study.py research import --file knowledge_packs/{target}.json",
                f"python3 scripts/study.py research review --target {target} --revision <n> --reviewer-file /tmp/pack-review.json --json",
                f"python3 scripts/study.py research publish --target {target} --revision <n> --maintainer <maintainer> --reason \"<rationale>\"",
                f"python3 scripts/study.py readiness --target {target} --mode {mode}",
            ],
        }

    def _review_content_remediation(self, target: str, non_teaching: dict) -> dict:
        return {
            "action": "review_or_approve_material",
            "priority": 2,
            "blocking": False,
            "target": target,
            "reason": (
                f"{non_teaching['total']} quarantined/draft/stale/legacy content item(s) exist for "
                f"{target}; they are NOT teaching material until explicitly reviewed and approved "
                "(or corrected when stale). Approving legacy content is an explicit review step and "
                "does not replace the required independently reviewed knowledge pack."
            ),
            "commands": [
                f"python3 scripts/study.py content list --target {target} --json",
                "python3 scripts/study.py content show --id <content-id>",
                "python3 scripts/study.py content set-status --id <content-id> --status approved --reviewer <reviewer> --reason \"<why verified>\"",
                "python3 scripts/study.py correction --reason \"<why wrong>\" --target <subtopic-id>",
            ],
        }

    def _scope_context(self, target: str, pack_summary: dict, canonical_pack: dict | None) -> dict:
        subject, topic, subtopic = self.index[target]
        core_concepts = []
        deferred_concepts = []
        if isinstance(canonical_pack, dict):
            for concept in canonical_pack.get("core_concepts") or []:
                if not isinstance(concept, dict):
                    continue
                core_concepts.append({
                    "concept_id": concept.get("concept_id") or concept.get("id"),
                    "title": concept.get("title"),
                    "statement": concept.get("statement"),
                    "outcome": concept.get("outcome"),
                    "claim_ids": list(concept.get("claim_ids") or []),
                })
            for concept in canonical_pack.get("deferred_concepts") or []:
                if not isinstance(concept, dict):
                    continue
                deferred_concepts.append({
                    "concept_id": concept.get("concept_id") or concept.get("id"),
                    "title": concept.get("title"),
                    "statement": concept.get("statement"),
                    "outcome": concept.get("outcome"),
                    "reason": concept.get("reason"),
                })
        return {
            "target": target,
            "title": subtopic.get("title"),
            "subject": {"id": subject["id"], "title": subject["title"]},
            "topic": {"id": topic["id"], "title": topic["title"]},
            "tier": subtopic.get("tier"),
            "safe_practical": bool(subtopic.get("safe_practical")),
            "prerequisites": list(subtopic.get("prerequisites") or []),
            "source_ids": list(subtopic.get("source_ids") or []),
            "outcomes": dict(subtopic.get("outcomes") or {}),
            "pack_trusted": bool(pack_summary.get("trusted")),
            "pack_id": pack_summary.get("pack_id"),
            "revision": pack_summary.get("revision"),
            "core_concepts": core_concepts,
            "deferred_concepts": deferred_concepts,
            "note": (
                "Scope comes from the curriculum and the current trusted reviewed pack; "
                "deferred/preview material is non-assessable and quarantined material is not teaching content."
            ),
        }

    def _terminology_context(self, target: str) -> dict:
        subject_id = self.index[target][0]["id"]
        data = self.visible_glossary(subject_id)
        prerequisite_ids = set(self.index[target][2].get("prerequisites") or [])
        terms = []
        for entry in data.get("terms") or []:
            if not isinstance(entry, dict) or not isinstance(entry.get("term"), str):
                continue
            introduced = entry.get("introduced_in") if isinstance(entry.get("introduced_in"), dict) else {}
            introduced_target = introduced.get("subtopic")
            used_in = [item for item in (entry.get("used_in") or []) if isinstance(item, str)]
            relations = []
            if introduced_target == target or target in used_in:
                relations.append("target")
            for prereq_id in sorted(prerequisite_ids):
                if introduced_target == prereq_id or prereq_id in used_in:
                    relations.append(f"prerequisite:{prereq_id}")
            terms.append({
                "term": entry.get("term"),
                "term_id": canonical_term_id(subject_id, entry["term"]),
                "tier": entry.get("tier"),
                "definition": entry.get("definition"),
                "aliases": [item for item in (entry.get("aliases") or []) if isinstance(item, str)],
                "avoid": [
                    {"term": item.get("term"), "why": item.get("why")}
                    for item in (entry.get("avoid") or []) if isinstance(item, dict)
                ],
                "relations": relations,
                "content_id": f"glossary:{subject_id}:{canonical_term(entry['term'])}",
            })
        terms.sort(key=lambda item: (str(item["term"]).casefold(), str(item["term"])))
        return {
            "subject": subject_id,
            "terms": terms,
            "count": len(terms),
            "trusted_only": True,
            "note": (
                "Canonical approved glossary terminology context; vocabulary exposure only and never "
                "mastery evidence. Quarantined/draft/stale terms are excluded."
            ),
        }

    def _post_pack_remediation(self, target: str, mode: str) -> dict:
        if mode == "revise":
            return {
                "action": "relearn_via_learn",
                "skill": "learn",
                "priority": 3,
                "blocking": False,
                "target": target,
                "reason": (
                    "If the concept was never taught in trusted material, leave revision and run "
                    "learn from the canonical pack to establish a trusted taught-concept ledger."
                ),
                "commands": [
                    f"python3 scripts/study.py readiness --target {target} --mode learn --json",
                    f"python3 scripts/study.py preflight --target {target}",
                    f"python3 scripts/study.py start --mode learn --targets {target}",
                ],
            }
        if mode == "interview":
            return {
                "action": "refresh_readiness_and_start_interview",
                "skill": "interview",
                "priority": 3,
                "blocking": False,
                "target": target,
                "reason": (
                    "After the trusted pack is published, reload readiness so the interview loads its "
                    "canonical scope/terminology context and then start the interview from the pack."
                ),
                "commands": [
                    f"python3 scripts/study.py readiness --target {target} --mode interview --json",
                    f"python3 scripts/study.py start --mode interview --targets {target}",
                ],
            }
        return {
            "action": "refresh_readiness_and_preflight",
            "skill": "learn",
            "priority": 3,
            "blocking": False,
            "target": target,
            "reason": (
                "After the trusted pack is published, reload readiness/preflight and start "
                "learn from the canonical reviewed pack."
            ),
            "commands": [
                f"python3 scripts/study.py readiness --target {target} --mode learn --json",
                f"python3 scripts/study.py preflight --target {target}",
                f"python3 scripts/study.py start --mode learn --targets {target}",
            ],
        }

    def _learn_remediation(self, target: str, mode: str, *, pack_trusted: bool) -> list[dict]:
        return [self._post_pack_remediation(target, mode)]

    def readiness(self, targets: str | list[str], mode: str = "revise") -> dict:
        """Read-only readiness assessment for learn/revise/interview starts."""

        if isinstance(targets, str):
            targets = [targets]
        target_list = list(dict.fromkeys(targets or []))
        if mode not in READINESS_MODES:
            raise ValueError(f"mode must be one of {list(READINESS_MODES)}")
        if hasattr(self, "_sync_config_from_store"):
            self._sync_config_from_store()
        self.require_targets(target_list)
        provisional_allowed = self.provisional_instruction_allowed()
        target_results = []
        aggregate_reasons: list[str] = []
        aggregate_codes: list[str] = []
        aggregate_remediation: list[dict] = []
        for target in target_list:
            subject, topic, subtopic = self.index[target]
            pack_summary, canonical_pack, pack_status = self._pack_readiness_summary(target)
            pack_trusted = bool(pack_summary["trusted"] and pack_summary.get("binding"))
            trusted_counts, non_teaching_counts = self._content_counts_for_target(target)
            ledger = self.taught_ledger(target)
            scope_context = self._scope_context(target, pack_summary, canonical_pack)
            terminology_context = self._terminology_context(target)
            entries = ledger["entries"]
            has_taught_concepts = any(
                entry["kind"] in {"assessment_concept", "glossary_term"} for entry in entries
            )
            reasons: list[str] = []
            codes: list[str] = []
            remediation: list[dict] = []
            warnings: list[str] = []
            provisional = False

            if mode == "revise":
                if not pack_trusted:
                    codes.append("no_current_trusted_knowledge_pack")
                    codes.append(f"knowledge_pack_{pack_status}")
                    reasons.append(
                        f"Target {target} has no current trusted independently reviewed published "
                        f"knowledge pack (status: {pack_status}); trusted content counts: "
                        f"notes={trusted_counts['notes']}, cards={trusted_counts['cards']}, "
                        f"glossary={trusted_counts['glossary']}, artifacts={trusted_counts['artifacts']}. "
                        "Run the research workflow (draft -> fresh independent review -> maintainer publish) "
                        "to create a trusted pack. " + QUARANTINE_NOTE
                    )
                    if non_teaching_counts["total"]:
                        reasons.append(
                            f"{non_teaching_counts['total']} non-teaching item(s) exist for {target} "
                            f"(quarantined={non_teaching_counts['quarantined']}, "
                            f"draft={non_teaching_counts['draft']}, stale={non_teaching_counts['stale']}, "
                            f"legacy={non_teaching_counts['legacy']}); quarantined legacy material is NOT "
                            "teaching material and never makes revise ready."
                        )
                    remediation.append(self._research_remediation(target, mode, pack_status))
                if non_teaching_counts["total"]:
                    remediation.append(self._review_content_remediation(target, non_teaching_counts))
                if mode == "revise":
                    remediation.extend(self._learn_remediation(target, mode, pack_trusted=pack_trusted))
                ready = pack_trusted
            elif mode == "learn":
                if pack_trusted:
                    ready = True
                elif provisional_allowed:
                    ready = True
                    provisional = True
                    warnings.append(
                        "No current trusted knowledge pack; provisional instruction is allowed only "
                        "because policy knowledge_packs.allow_provisional_instruction is explicitly "
                        "true. Durable content/assessments cannot pass verification or normal finish."
                    )
                    remediation.append(self._research_remediation(target, mode, pack_status))
                else:
                    ready = False
                    codes.extend([
                        "no_current_trusted_knowledge_pack",
                        f"knowledge_pack_{pack_status}",
                        "provisional_instruction_disabled",
                    ])
                    reasons.append(
                        f"Target {target} has no current trusted independently reviewed published "
                        f"knowledge pack (status: {pack_status}); start --mode learn refuses "
                        "provisional_ungrounded lessons unless policy "
                        "knowledge_packs.allow_provisional_instruction is explicitly true. "
                        "Run the research workflow (draft -> fresh independent review -> maintainer publish). "
                        + QUARANTINE_NOTE
                    )
                    remediation.append(self._research_remediation(target, mode, pack_status))
                if non_teaching_counts["total"]:
                    remediation.append(self._review_content_remediation(target, non_teaching_counts))
                remediation.extend(self._learn_remediation(target, mode, pack_trusted=pack_trusted))
            else:  # interview: gated on a current trusted reviewed pack and its scope/terminology
                if not pack_trusted:
                    codes.extend([
                        "no_current_trusted_knowledge_pack",
                        f"knowledge_pack_{pack_status}",
                    ])
                    reasons.append(
                        f"Target {target} has no current trusted independently reviewed published "
                        f"knowledge pack (status: {pack_status}); interview requires trusted pack scope "
                        "and terminology context. Run the research workflow (draft -> fresh independent review "
                        "-> maintainer publish). " + QUARANTINE_NOTE
                    )
                    remediation.append(self._research_remediation(target, mode, pack_status))
                if non_teaching_counts["total"]:
                    remediation.append(self._review_content_remediation(target, non_teaching_counts))
                remediation.extend(self._learn_remediation(target, mode, pack_trusted=pack_trusted))
                ready = pack_trusted

            if ready and mode == "revise" and not has_taught_concepts:
                warnings.append(
                    "No prior taught assessment concepts or approved glossary terms are recorded; "
                    "revision may use only the trusted pack concepts/outcomes in the ledger."
                )
            if ready and mode == "learn" and not pack_trusted and provisional:
                pass
            decision = "ready" if ready else "blocked"
            target_result = {
                "target": target,
                "subject": subject["id"],
                "topic": topic["id"],
                "title": subtopic.get("title"),
                "mode": mode,
                "ready": bool(ready),
                "decision": decision,
                "blocked_reasons": reasons,
                "blocked_reason_codes": list(dict.fromkeys(codes)),
                "warnings": warnings,
                "remediation": remediation,
                "knowledge_pack": pack_summary,
                "canonical_pack": canonical_pack,
                "scope": scope_context,
                "terminology": terminology_context,
                "trusted_content_counts": trusted_counts,
                "non_teaching_counts": non_teaching_counts,
                "taught_ledger": ledger,
                "allowed_concepts": ledger["allowed_concepts"],
                "provisional": provisional,
                "quarantine_note": QUARANTINE_NOTE,
            }
            target_results.append(target_result)
            aggregate_reasons.extend(f"{target}: {item}" for item in reasons)
            aggregate_codes.extend(codes)
            aggregate_remediation.extend(remediation)
        overall_ready = all(item["ready"] for item in target_results)
        result = {
            "schema_version": READINESS_SCHEMA_VERSION,
            "mode": mode,
            "checked_at": iso(now_utc()),
            "read_only": True,
            "target": target_list[0] if len(target_list) == 1 else None,
            "targets": target_results,
            "ready": bool(overall_ready),
            "decision": "ready" if overall_ready else "blocked",
            "blocked_reasons": aggregate_reasons,
            "blocked_reason_codes": list(dict.fromkeys(aggregate_codes)),
            "remediation": aggregate_remediation,
            "warnings": [
                f"{item['target']}: {warning}"
                for item in target_results
                for warning in item["warnings"]
            ],
            "provisional_instruction_allowed": provisional_allowed,
            "taught_ledger": {
                item["target"]: item["taught_ledger"] for item in target_results
            },
            "allowed_concepts": sorted({
                concept
                for item in target_results
                for concept in item["allowed_concepts"]
            }),
            "teaching_policy": {
                "quarantined_is_teaching_material": False,
                "note": QUARANTINE_NOTE,
                "canonicalization": CANONICALIZATION_NOTE,
            },
        }
        if len(target_results) == 1:
            single = target_results[0]
            result.update({
                "target_result": single,
                "knowledge_pack": single["knowledge_pack"],
                "canonical_pack": single["canonical_pack"],
                "scope": single["scope"],
                "terminology": single["terminology"],
                "trusted_content_counts": single["trusted_content_counts"],
                "non_teaching_counts": single["non_teaching_counts"],
            })
        return result

    def readiness_block_message(self, result: dict) -> str:
        mode = result.get("mode")
        target_text = ", ".join(item["target"] for item in result.get("targets") or [])
        parts = [
            f"{str(mode).capitalize()} start blocked for {target_text}: "
            "a current trusted independently reviewed published knowledge pack is required."
        ]
        if result.get("blocked_reasons"):
            parts.append("Reasons: " + "; ".join(result["blocked_reasons"]))
        actions = []
        for action in result.get("remediation") or []:
            if action.get("blocking"):
                actions.append(
                    f"{action['action']} ({action.get('skill') or 'workflow'}): {action.get('reason')}"
                )
        if actions:
            parts.append("Remediation: " + " | ".join(actions))
        parts.append(
            "Next step: run the research workflow (author/import draft -> fresh independent read-only "
            "reviewer distinct from author -> maintainer publish with explicit identity), then rerun "
            f"readiness --mode {mode} and start from the canonical pack. {QUARANTINE_NOTE}"
        )
        return " ".join(parts)

    def readiness_summary(self, result: dict) -> str:
        mode = result.get("mode")
        lines = [
            f"Readiness ({mode}): {str(result.get('decision', '')).upper()} "
            f"(ready={bool(result.get('ready'))}, read-only)",
            QUARANTINE_NOTE,
        ]
        if not result.get("targets"):
            lines.append(f"Blocked reasons: {'; '.join(result.get('blocked_reasons') or ['unknown'])}")
            return "\n".join(lines)
        for item in result["targets"]:
            pack = item["knowledge_pack"]
            binding = pack.get("binding")
            trusted_counts = item["trusted_content_counts"]
            non_teaching = item["non_teaching_counts"]
            lines.append(
                f"- {item['target']} ({item.get('title')}): {item['decision'].upper()}"
                + (" [provisional opt-in]" if item.get("provisional") else "")
            )
            lines.append(
                "  Knowledge pack: "
                f"status={pack.get('status')} trusted={bool(pack.get('trusted'))} "
                f"pack={pack.get('pack_id')} r{pack.get('revision')} "
                f"binding={'yes' if binding else 'none'} "
                f"grounding={(pack.get('grounding') or {}).get('mode')}"
            )
            if pack.get("trust_reasons"):
                lines.append("  Pack trust reasons: " + "; ".join(pack["trust_reasons"][:6]))
            lines.append(
                "  Trusted teaching content: "
                f"notes={trusted_counts['notes']}, cards={trusted_counts['cards']}, "
                f"glossary={trusted_counts['glossary']}, artifacts={trusted_counts['artifacts']} "
                f"(total={trusted_counts['total']})"
            )
            lines.append(
                "  Non-teaching material (NOT teaching material): "
                f"quarantined={non_teaching['quarantined']}, draft={non_teaching['draft']}, "
                f"stale={non_teaching['stale']}, legacy={non_teaching['legacy']}, "
                f"total={non_teaching['total']}"
            )
            ledger = item["taught_ledger"]
            lines.append(
                f"  Taught-concept ledger (allowed {ledger['count']}): "
                + (", ".join(ledger["allowed_concepts"]) or "none")
            )
            scope = item.get("scope") or {}
            lines.append(
                "  Scope: "
                f"tier={scope.get('tier')} outcomes={list((scope.get('outcomes') or {}).keys())} "
                f"pack_concepts={len(scope.get('core_concepts') or [])} "
                f"deferred={len(scope.get('deferred_concepts') or [])}"
            )
            terminology = item.get("terminology") or {}
            lines.append(
                f"  Terminology ({terminology.get('subject')}, trusted approved {terminology.get('count', 0)}): "
                + (", ".join(term["term"] for term in (terminology.get("terms") or [])) or "none")
            )
            for reason in item["blocked_reasons"]:
                lines.append(f"  BLOCKED: {reason}")
            for warning in item["warnings"]:
                lines.append(f"  Warning: {warning}")
            if item["remediation"]:
                lines.append("  Remediation actions:")
                for index, action in enumerate(item["remediation"], 1):
                    lines.append(
                        f"    {index}. {action['action']}"
                        + (f" [skill={action['skill']}]" if action.get("skill") else "")
                        + f"{' BLOCKING' if action.get('blocking') else ''}: {action.get('reason')}"
                    )
                    for command in action.get("commands") or []:
                        lines.append(f"       $ {command}")
        if result.get("blocked_reasons"):
            lines.append("Blocked reasons: " + " | ".join(result["blocked_reasons"]))
        return "\n".join(lines)
