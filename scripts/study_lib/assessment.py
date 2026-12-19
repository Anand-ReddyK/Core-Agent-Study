"""Mastery assessment, review scheduling, gates, suggestions, and anomalies."""

from __future__ import annotations

import math
import uuid
from collections import Counter
from datetime import datetime, timedelta

from .common import ACTION_SKILL, blank_progress, days_old, iso, now_utc, parse_time
from .health import health_data
from .pacing import pacing_guard_action
from .readiness import normalize_ledger_id
from .evidence import (
    EVIDENCE_CONTEXTS,
    FOLLOW_UP_STATES,
    INDEPENDENCE_LEVELS,
    KINDS,
    build_evidence_records,
    evaluate_record_for_assess,
    evidence_policy,
    is_prepared_eligible,
    prepared_missing,
    recompute_entry_metrics,
    record_to_event_data,
    review_interval as compute_review_interval,
    validate_evidence_state,
    apply_evidence_recompute,
)


class _NoEvidenceChanges(Exception):
    def __init__(self, report: dict):
        super().__init__("no evidence changes")
        self.report = report


class AssessmentMixin:
    def _session_preflight_binding(self, session: dict, target: str) -> dict | None:
        for item in session.get("preflights") or []:
            if isinstance(item, dict) and item.get("target") == target:
                return item
        ids = session.get("preflight_ids")
        if isinstance(ids, dict) and target in ids:
            return {"target": target, "preflight_id": ids[target]}
        return None

    def _previously_verified_concepts(self, target: str, entry: dict) -> set[str]:
        concepts: set[str] = set()
        default_concept = f"outcome:{target}:interview_ready"
        had_legacy_evidence = False
        for item in entry.get("history") or []:
            if not isinstance(item, dict):
                continue
            score = item.get("score")
            if score is None or float(score) < 2:
                continue
            if item.get("concept"):
                concepts.add(str(item["concept"]))
            else:
                had_legacy_evidence = True
        events = (
            self._active_tx.list_events()
            if self._active_tx is not None
            else self.store.list_events()
        )
        for event in events:
            if event.get("type") != "assessment" or target not in event.get("targets", []):
                continue
            data = event.get("data") or {}
            score = data.get("score")
            if score is None or float(score) < 2:
                continue
            if data.get("concept"):
                concepts.add(str(data["concept"]))
            else:
                had_legacy_evidence = True
        if had_legacy_evidence:
            concepts.add(default_concept)
        return concepts

    def _normalize_concepts_input(self, concept: str | None, concepts) -> list[str]:
        values: list[str] = []
        if concept is not None:
            if not isinstance(concept, str) or not concept.strip():
                raise ValueError("concept must be a non-empty string when provided")
            values.append(concept.strip())
        if concepts is not None:
            if isinstance(concepts, str):
                raw_values = [item.strip() for item in concepts.split(",") if item.strip()]
            elif isinstance(concepts, (list, tuple)):
                raw_values = list(concepts)
            else:
                raise ValueError("concepts must be a list of non-empty concept strings")
            for item in raw_values:
                if not isinstance(item, str) or not item.strip():
                    raise ValueError("concepts entries must be non-empty strings")
                values.append(item.strip())
        return list(dict.fromkeys(values))

    def _resolve_assessment_concepts(
        self, session: dict, target: str, entry: dict, concept: str | None, concepts,
        *, preview: bool = False,
    ) -> tuple[list[str], str]:
        raw_list = self._normalize_concepts_input(concept, concepts)
        default_concept = f"outcome:{target}:interview_ready"
        if session.get("mode") == "revise":
            normalized = [normalize_ledger_id(raw) for raw in raw_list]
            if preview:
                if not normalized:
                    normalized = [default_concept]
                return normalized, normalized[0]
            ledger = self.taught_ledger(target)
            allowed = list(ledger.get("allowed_concepts") or [])
            if not normalized:
                if default_concept in allowed:
                    normalized = [default_concept]
                elif allowed:
                    normalized = [allowed[0]]
                else:
                    raise ValueError(
                        f"no prior taught/assessed/trusted concepts or terms are recorded for {target}; "
                        "allowed concepts: none; run learn from a trusted pack first or use --preview "
                        "for an unscored diagnostic preview"
                    )
            outside = [item for item in normalized if item not in allowed]
            if outside:
                raise ValueError(
                    f"concept(s) {', '.join(repr(item) for item in outside)} are outside the prior "
                    f"taught/assessed/trusted scope for revise session on {target}; allowed concepts: "
                    f"{', '.join(allowed) or 'none'}; use --preview for an unscored diagnostic preview"
                )
            return normalized, normalized[0]
        if not raw_list:
            if session.get("mode") != "learn":
                return [default_concept], default_concept
            binding = self._session_preflight_binding(session, target)
            if not binding:
                return [default_concept], default_concept
            preflight_id = binding.get("preflight_id")
            record = (
                self._active_tx.get_preflight(preflight_id)
                if self._active_tx is not None and preflight_id
                else self.store.get_preflight(preflight_id) if preflight_id else None
            )
            if record is None:
                raise ValueError(
                    f"session preflight record {preflight_id!r} for {target} is missing; "
                    "finish the session and record a fresh preflight"
                )
            blueprint = record.get("assessment_blueprint") or {}
            resolved = blueprint.get("default_concept") or (
                (blueprint.get("approved_concepts") or [default_concept])[0]
            )
            return [resolved], resolved
        if session.get("mode") != "learn":
            return raw_list, raw_list[0]
        binding = self._session_preflight_binding(session, target)
        if not binding:
            # Legacy active learn sessions predating the preflight feature remain usable.
            return raw_list, raw_list[0]
        preflight_id = binding.get("preflight_id")
        record = (
            self._active_tx.get_preflight(preflight_id)
            if self._active_tx is not None and preflight_id
            else self.store.get_preflight(preflight_id) if preflight_id else None
        )
        if record is None:
            raise ValueError(
                f"session preflight record {preflight_id!r} for {target} is missing; "
                "finish the session and record a fresh preflight"
            )
        blueprint = record.get("assessment_blueprint") or {}
        approved = list(blueprint.get("approved_concepts") or [])
        previously = self._previously_verified_concepts(target, entry)
        allowed = list(dict.fromkeys([*approved, *sorted(previously)]))
        non_assessable: dict[str, str] = {}
        scope = record.get("scope") or {}
        for item in scope.get("deferred", []):
            if isinstance(item, dict) and item.get("id"):
                non_assessable[item["id"]] = "deferred"
        for item in scope.get("preview_only", []):
            if isinstance(item, dict) and item.get("id"):
                non_assessable[item["id"]] = "preview-only"
        for raw in raw_list:
            if raw not in allowed:
                if raw in non_assessable:
                    raise ValueError(
                        f"concept {raw!r} is {non_assessable[raw]} in preflight {preflight_id} "
                        f"and is non-assessable in this learn lesson"
                    )
                raise ValueError(
                    f"concept {raw!r} is not approved by preflight {preflight_id} for {target}; "
                    f"allowed concepts: {', '.join(allowed) or 'none'}"
                )
        return raw_list, raw_list[0]

    def _resolve_assessment_concept(
        self, session: dict, target: str, entry: dict, concept: str | None
    ) -> str:
        _, primary = self._resolve_assessment_concepts(session, target, entry, concept, None)
        return primary

    def review_interval(self, score: float, streak: int) -> int:
        return compute_review_interval(self.policy, score, streak)

    def validate_evidence(self) -> list[str]:
        if self._active_tx is not None:
            progress = self._active_tx.get_progress()
            evidence_rows = self._active_tx.get_assessment_evidence()
            events = self._active_tx.list_events()
            recomputations = self._active_tx.list_assessment_recomputations()
        else:
            progress = self.store.get_progress()
            evidence_rows = self.store.get_assessment_evidence()
            events = self.store.list_events()
            recomputations = self.store.list_assessment_recomputations()
        return validate_evidence_state(progress, evidence_rows, events, recomputations, self.policy)

    def recompute_evidence(self, request_id: str | None = None, force: bool = False,
                           trigger: str = "manual") -> dict:
        def operation():
            if self._active_tx is None:
                raise ValueError("evidence recomputation requires a transaction")
            report = apply_evidence_recompute(
                self._active_tx, self.policy, trigger=trigger, force=force
            )
            if not report.get("applied"):
                raise _NoEvidenceChanges(report)
            self._mark_dirty("progress")
            return report

        try:
            return self._mutate("recompute_evidence", operation, request_id=request_id)
        except _NoEvidenceChanges as noop:
            return noop.report

    def assess(self, target: str, score: float, question: str, answer: str,
               kind: str, hints: int, card_id: str | None,
               request_id: str | None = None, concept: str | None = None,
               *, context: str | None = None, concepts=None,
               independence: str | None = None, unseen_scenario: bool | None = None,
               follow_up: str | None = None, teaching_session_id: str | None = None,
               teaching_timestamp: str | None = None, preview: bool = False) -> dict:
        def operation():
            self.require_targets([target])
            if not 0 <= score <= 4:
                raise ValueError("score must be between 0 and 4")
            if hints < 0:
                raise ValueError("hints cannot be negative")
            session = self.current_session()
            if not session or session["status"] != "active":
                raise ValueError("assessments require an active session")
            if session["mode"] == "external":
                raise ValueError("external study is unverified and cannot update mastery")
            if target not in session["targets"]:
                raise ValueError("assessment target is outside the active session scope")
            if preview and session["mode"] != "revise":
                raise ValueError("--preview is only available for revise-session assessments")
            card = None
            if card_id:
                matches = [item for item in self.cards["cards"] if item["id"] == card_id]
                if not matches:
                    raise ValueError(f"unknown flashcard {card_id}")
                card = matches[0]
                if card["target"] != target:
                    raise ValueError("flashcard target does not match assessment target")
                card_status, card_item = self._card_status(card_id)
                if card_status in {"quarantined", "stale"} or (
                    card_status == "draft"
                    and (card_item is None or card_item.get("session_id") != session["id"])
                ):
                    raise ValueError(
                        f"flashcard {card_id} is {card_status or 'unregistered'} and cannot be used for trusted assessment"
                    )
            timestamp = now_utc()
            timestamp_iso = iso(timestamp)
            entry = self.progress["subtopics"].setdefault(target, blank_progress())
            resolved_concepts, primary_concept = self._resolve_assessment_concepts(
                session, target, entry, concept, concepts, preview=preview
            )
            sessions = (
                self._active_tx.list_sessions()
                if self._active_tx is not None
                else self.store.list_sessions()
            )
            if teaching_session_id is not None:
                known = {item.get("id") for item in sessions} | {session.get("id")}
                if teaching_session_id not in known:
                    raise ValueError(
                        f"unknown teaching session {teaching_session_id!r}; "
                        "pass a recorded session id or omit --teaching-session"
                    )
            prior_sessions = [
                item for item in sessions
                if item.get("id") != session.get("id") and target in (item.get("targets") or [])
            ]
            effective_context = "diagnostic" if preview else context
            resolved = evaluate_record_for_assess(
                self.policy, target=target, session=session, entry=entry,
                context=effective_context, kind=kind, hints=hints,
                independence=independence, unseen_scenario=unseen_scenario,
                follow_up=follow_up, teaching_timestamp=teaching_timestamp,
                teaching_session_id=teaching_session_id, timestamp=timestamp_iso,
                prior_sessions=prior_sessions,
            )
            evidence_id = f"evi-{uuid.uuid4().hex[:12]}"
            event_id = f"evt-{uuid.uuid4().hex[:12]}"
            record = dict(resolved)
            record.update({
                "evidence_id": evidence_id,
                "score": float(score),
                "concept": primary_concept,
                "concepts": resolved_concepts,
                "answer_summary": answer.strip(),
                "raw_event_id": event_id,
                "legacy_mapped": False,
            })
            if preview:
                record["preview"] = True
            pack_binding = self.current_pack_binding(target)
            session_pack = None
            if isinstance(session.get("knowledge_packs"), dict):
                session_pack = session["knowledge_packs"].get(target)
            if isinstance(session_pack, dict):
                if (
                    pack_binding is None
                    or int(pack_binding.get("revision")) != int(session_pack.get("revision"))
                    or pack_binding.get("digest") != session_pack.get("digest")
                ):
                    raise ValueError(
                        f"knowledge pack {session_pack.get('pack_id')} r{session_pack.get('revision')} "
                        f"bound to this session for {target} is no longer the current trusted pack; "
                        "finish the session and start a fresh preflight after the pack is refreshed"
                    )
                record["knowledge_pack"] = pack_binding
            else:
                record["knowledge_pack"] = pack_binding
            record["prepared_eligible"] = is_prepared_eligible(record, self.policy)
            cfg = evidence_policy(self.policy)
            prepared = cfg["prepared"]
            if (
                record["context"] in prepared.get("required_contexts", [])
                and float(score) >= float(prepared.get("minimum_score", 3))
                and kind == prepared.get("required_kind", "application")
                and not record["prepared_eligible"]
            ):
                missing = ", ".join(prepared_missing(record, self.policy)) or "prepared requirements"
                raise ValueError(
                    f"Prepared evidence at score {float(score):g} requires independent application, "
                    f"unseen scenario, and follow-up handling (missing: {missing})"
                )
            pacing_meta = pacing_guard_action(
                self, session, "assess", target=target,
                concepts=resolved_concepts, context=record.get("context"),
                preview=preview, at=timestamp,
            )
            previous_count = int(entry.get("assessments", 0) or 0)
            previous_assessed = entry.get("last_assessed_at")
            history = list(entry.get("history") or [])
            history.append(record)
            entry["history"] = history
            events = (
                self._active_tx.list_events()
                if self._active_tx is not None
                else self.store.list_events()
            )
            normalized_by_subtopic, _stats = build_evidence_records(
                {"subtopics": {target: entry}}, events, sessions, self.policy
            )
            normalized_records = normalized_by_subtopic.get(target, [])
            if record["context"] != "diagnostic":
                computed = recompute_entry_metrics(
                    entry, normalized_records, self.policy,
                    {item.get("id"): item.get("mode") or "learn" for item in sessions if item.get("id")},
                )
                if computed is not None:
                    entry.update(computed)
            self.save_progress()
            if self._active_tx is not None:
                self._active_tx.save_assessment_evidence(target, normalized_records)
            if card and record.get("retention_credit"):
                card["streak"] = int(card.get("streak", 0) or 0) + 1 if score >= 2 else 0
                card["interval_days"] = compute_review_interval(self.policy, score, card["streak"])
                card["due_at"] = iso(timestamp + timedelta(days=card["interval_days"]))
                card["last_score"] = score
                card["last_reviewed_at"] = timestamp_iso
                self.save_cards()
            event_data = record_to_event_data(record)
            event_data["previous_assessed_at"] = previous_assessed if previous_count else None
            event_data["hints"] = hints
            event_data["preview"] = bool(preview)
            if pacing_meta:
                event_data["pacing"] = pacing_meta
            if preview:
                self.log_health_event(
                    "scope_preview",
                    f"Out-of-scope preview diagnostic: {primary_concept or 'unattached_preview'}",
                    [target],
                    health_data(
                        "scope_preview",
                        severity="low",
                        status="recorded",
                        origin="assess_preview",
                        dedupe_key=f"scope_preview:{event_id}",
                        links={
                            "sessions": [session["id"]],
                            "targets": [target],
                            "event_ids": [event_id],
                        },
                        concept=primary_concept or "unattached_preview",
                        target=target,
                        preview=True,
                        forced_context="diagnostic",
                        assessment_event_id=event_id,
                    ),
                    timestamp=timestamp_iso,
                )
            self.log_activity(
                session, "assessment", question.strip(), [target], event_data,
                event_id=event_id,
            )
            return entry

        return self._mutate("assess", operation, request_id=request_id)

    def coverage(self, subject_id: str, milestone: str) -> tuple[bool, list[str]]:
        required_level = 2 if milestone == "interview-ready" else 3
        missing = []
        for subject, _, subtopic in self.index.values():
            if subject["id"] != subject_id:
                continue
            if milestone == "interview-ready" and subtopic["tier"] != "core":
                continue
            if milestone == "prepared" and subtopic["tier"] == "expert":
                continue
            entry = self.progress["subtopics"].get(subtopic["id"], blank_progress())
            if entry.get("assessments", 0) == 0 or entry.get("mastery", 0) < required_level:
                missing.append(subtopic["id"])
            elif milestone == "prepared" and int(entry.get("prepared_evidence", 0) or 0) < 1:
                missing.append(subtopic["id"])
        return not missing, missing

    def gate(self, subject_id: str, milestone: str, score: float, notes: str,
             request_id: str | None = None) -> dict:
        def operation():
            if not 0 <= score <= 4:
                raise ValueError("score must be between 0 and 4")
            session = self.current_session()
            if not session or session["mode"] != "interview" or session["status"] != "active":
                raise ValueError("a gate requires an active interview session")
            if not any(self.index[target][0]["id"] == subject_id for target in session["targets"]):
                raise ValueError("gate subject is outside the active interview scope")
            if subject_id not in {subject["id"] for subject in self.curriculum["subjects"]}:
                raise ValueError("unknown subject")
            if milestone not in {"interview-ready", "prepared"}:
                raise ValueError("milestone must be interview-ready or prepared")
            eligible, missing = self.coverage(subject_id, milestone)
            gates = self.progress["milestones"].setdefault(subject_id, {})
            gate = gates.setdefault(milestone, {"passed": False, "attempts": []})
            threshold = self.policy["milestones"]["gate_pass_scores"][milestone]
            gate_satisfied = eligible and score >= threshold
            timestamp = now_utc()
            qualifying = False
            if milestone == "interview-ready":
                qualifying = gate_satisfied
            elif gate_satisfied:
                spacing = self.policy["milestones"]["prepared_gate_minimum_spacing_days"]
                prior_passes = [parse_time(item["timestamp"]) for item in gate["attempts"] if item.get("gate_satisfied")]
                qualifying = any((timestamp - prior).days >= spacing for prior in prior_passes)
            attempt = {
                "timestamp": iso(timestamp), "session_id": session["id"], "score": score,
                "eligible": eligible, "missing": missing, "gate_satisfied": gate_satisfied,
                "notes": notes.strip(),
            }
            gate["attempts"].append(attempt)
            gate["passed"] = bool(gate.get("passed") or qualifying)
            gate["last_result"] = "passed" if qualifying else "recorded"
            self.save_progress()
            self.log_activity(session, "gate", f"{subject_id} {milestone} gate", [target for target in session["targets"] if self.index[target][0]["id"] == subject_id], attempt)
            return attempt | {"milestone_passed": gate["passed"]}

        return self._mutate("gate", operation, request_id=request_id)

    def due_cards(self, include_future: bool = False) -> list[dict]:
        if self._active_tx is None:
            self._refresh_state_from_store()
        threshold = now_utc() + timedelta(days=self.policy["review"]["due_soon_days"])
        trusted = self._trusted_card_ids()
        return sorted((
            card for card in self.cards["cards"]
            if card.get("archived") is not True
            and card.get("id") in trusted
            and (include_future or parse_time(card["due_at"]) <= threshold)
        ), key=lambda card: card["due_at"])

    def subject_summary(self, subject: dict) -> dict:
        subtopics = [item for item in self.index.values() if item[0]["id"] == subject["id"]]
        core = [item for item in subtopics if item[2]["tier"] == "core"]
        safe_practical = [item for item in core if item[2].get("safe_practical")]
        prepared = [item for item in subtopics if item[2]["tier"] in {"core", "prepared"}]

        def meets(items, level):
            count = 0
            for _, _, subtopic in items:
                entry = self.progress["subtopics"].get(subtopic["id"], blank_progress())
                if (
                    entry.get("assessments", 0)
                    and entry.get("mastery", 0) >= level
                    and (level < 3 or int(entry.get("prepared_evidence", 0) or 0) > 0)
                ):
                    count += 1
            return count

        entries = [self.progress["subtopics"].get(item[2]["id"], blank_progress()) for item in subtopics]
        studied = [entry["last_studied_at"] for entry in entries if entry.get("last_studied_at")]
        assessed = [entry["last_assessed_at"] for entry in entries if entry.get("last_assessed_at")]
        safe_missing = []
        for _, _, subtopic in core:
            required = 3 if subtopic.get("safe_practical") else 2
            entry = self.progress["subtopics"].get(subtopic["id"], blank_progress())
            if (
                not entry.get("assessments")
                or entry.get("mastery", 0) < required
                or (required >= 3 and int(entry.get("prepared_evidence", 0) or 0) < 1)
            ):
                safe_missing.append(subtopic["id"])
        gates = self.progress["milestones"].get(subject["id"], {})
        return {
            "id": subject["id"], "title": subject["title"],
            "core_ready": meets(core, 2), "core_total": len(core),
            "safe_practical_ready": meets(safe_practical, 3), "safe_practical_total": len(safe_practical),
            "prepared_ready": meets(prepared, 3), "prepared_total": len(prepared),
            "safe_complete": not safe_missing, "safe_missing": safe_missing,
            "average_mastery": round(sum(entry.get("mastery", 0) for entry in entries) / max(1, len(entries)), 2),
            "last_studied_at": max(studied) if studied else None,
            "last_assessed_at": max(assessed) if assessed else None,
            "last_activity_at": max(studied + assessed) if studied or assessed else None,
            "interview_ready_passed": gates.get("interview-ready", {}).get("passed", False),
            "prepared_passed": gates.get("prepared", {}).get("passed", False),
            "gate_attempts": {name: len(gates.get(name, {}).get("attempts", [])) for name in ("interview-ready", "prepared")},
        }

    def suggestions(self, available_minutes: int = 30) -> list[dict]:
        if self._active_tx is None:
            self._refresh_state_from_store()
        if available_minutes <= 0:
            raise ValueError("available minutes must be positive")
        at = now_utc()
        weights = self.policy["suggestions"]["weights"]
        estimates = self.policy["session"]["action_estimates_minutes"]
        recency = {}
        for subject in self.curriculum["subjects"]:
            summary = self.subject_summary(subject)
            dates = [value for value in (summary["last_studied_at"], summary["last_assessed_at"]) if value]
            recency[subject["id"]] = max(dates) if dates else None
        known_recency = [value for value in recency.values() if value]
        oldest = min(known_recency) if known_recency and len(known_recency) == len(recency) else None
        candidates = []
        study_history = []
        for target, entry in self.progress["subtopics"].items():
            if target not in self.index:
                continue
            studied_at = parse_time(entry.get("last_studied_at"))
            if studied_at is not None:
                study_history.append((studied_at, self.order[target], target))
        last_study = max(study_history, default=None)
        last_studied_target = last_study[2] if last_study else None
        last_topic = self.index[last_studied_target][1] if last_studied_target else None
        last_subtopic = self.index[last_studied_target][2] if last_studied_target else None

        def add(action, target, priority, reason, breakdown):
            subject, topic, subtopic = self.index[target]
            breakdown = list(breakdown)
            if recency[subject["id"]] is None or recency[subject["id"]] == oldest:
                rotation_bonus = weights["subject_rotation_bonus"]
                priority += rotation_bonus
                breakdown.append(("Subject rotation", rotation_bonus))
            candidates.append({
                "action": action, "skill": ACTION_SKILL[action], "target": target, "targets": [target],
                "subject": subject["id"], "subject_title": subject["title"], "topic": topic["id"], "title": subtopic["title"],
                "priority": round(priority, 2),
                "priority_breakdown": [{"label": label, "value": round(value, 2)} for label, value in breakdown],
                "reason": reason, "estimated_minutes": estimates[action], "curriculum_order": self.order[target],
            })

        for target, (subject, topic, subtopic) in self.index.items():
            entry = self.progress["subtopics"].get(target, blank_progress())
            mastery = entry.get("mastery", 0)
            assessments = entry.get("assessments", 0)
            studied = entry.get("study_sessions", 0)
            if entry.get("flagged_for_reevaluation") or int(entry.get("stale_evidence_count", 0) or 0) > 0:
                add("INTERVIEW", target, weights["critical_repair"],
                    "Evidence for this subtopic was marked stale by a correction; re-evaluate before relying on it or reviewing notes/cards.",
                    [("Stale evidence repair", weights["critical_repair"])])
                continue
            if assessments and mastery < self.policy["mastery"]["weak_level"]:
                weakness_bonus = (2 - mastery) * weights["weakness_bonus"]
                add("RELEARN", target, weights["critical_repair"] + weakness_bonus,
                    f"Last evidence is weak ({mastery:.2f}/4); repair the misconception before adding scope.",
                    [("Critical repair", weights["critical_repair"]), ("Weakness bonus", weakness_bonus)])
            elif entry.get("next_review_at") and assessments:
                overdue = days_old(entry["next_review_at"], at)
                if overdue is not None and overdue >= -self.policy["review"]["due_soon_days"]:
                    overdue_bonus = max(0, overdue) * weights["overdue_per_day"]
                    breakdown = [("Due review", weights["overdue_review"])]
                    if overdue_bonus:
                        breakdown.append(("Overdue time", overdue_bonus))
                    add("REVIEW", target, weights["overdue_review"] + overdue_bonus,
                        f"Retrieval is due (mastery {mastery:.2f}/4); test recall before rereading.", breakdown)
            if studied and not assessments:
                study_count_bonus = studied * weights["study_count_bonus"]
                add("INTERVIEW", target, weights["unassessed_study"] + study_count_bonus,
                    f"Studied in {studied} session(s) but has no assessment evidence.",
                    [("Unassessed study", weights["unassessed_study"]), ("Study sessions", study_count_bonus)])
            elif assessments and days_old(entry.get("last_assessed_at"), at) is not None and days_old(entry["last_assessed_at"], at) >= self.policy["mastery"]["reevaluation_days"]:
                age = days_old(entry["last_assessed_at"], at)
                age_bonus = min(age, 60)
                add("INTERVIEW", target, weights["stale_evidence"] + age_bonus,
                    f"Assessment evidence is {int(age)} days old; re-evaluate rather than assuming retention.",
                    [("Stale evidence", weights["stale_evidence"]), ("Evidence age", age_bonus)])
            prerequisites = subtopic.get("prerequisites", [])
            prerequisites_met = all(self.progress["subtopics"].get(req, blank_progress()).get("mastery", 0) >= 2 for req in prerequisites)
            if subtopic["tier"] == "core" and not studied and not assessments and prerequisites_met:
                same_topic = last_topic is not None and topic["id"] == last_topic["id"]
                builds_on_last = last_studied_target in prerequisites
                continuity_options = []
                if same_topic:
                    continuity_options.append(("Topic continuity", weights["topic_continuity_bonus"]))
                if builds_on_last:
                    continuity_options.append(("Prerequisite continuity", weights["prerequisite_continuity_bonus"]))
                continuity = max(continuity_options, key=lambda option: option[1], default=None)
                continuity_bonus = continuity[1] if continuity else 0
                reason = "Prerequisites are met and this is the next unstudied core subtopic."
                if same_topic:
                    reason += f" It continues {topic['title']} after {last_subtopic['title']}, reinforcing that lesson in a related context."
                if builds_on_last:
                    reason += f" It directly builds on the most recently studied subtopic, {last_subtopic['title']}."
                breakdown = [("New learning", weights["new_learning"])]
                if continuity:
                    breakdown.append(continuity)
                add("LEARN_NEXT", target, weights["new_learning"] + continuity_bonus, reason, breakdown)

        for subject in self.curriculum["subjects"]:
            for milestone in ("interview-ready", "prepared"):
                gate = self.progress["milestones"].get(subject["id"], {}).get(milestone, {})
                eligible, missing = self.coverage(subject["id"], milestone)
                if eligible and not gate.get("passed"):
                    required_targets = [item[2]["id"] for item in self.index.values() if item[0]["id"] == subject["id"] and (milestone == "prepared" or item[2]["tier"] == "core") and (milestone == "interview-ready" or item[2]["tier"] != "expert")]
                    target = required_targets[0]
                    candidate = {
                        "action": "MILESTONE_INTERVIEW", "skill": "interview", "target": target, "targets": required_targets,
                        "subject": subject["id"], "subject_title": subject["title"], "topic": "mixed", "title": f"{subject['title']} {milestone} gate",
                        "priority": weights["milestone"],
                        "priority_breakdown": [{"label": "Milestone gate", "value": weights["milestone"]}],
                        "reason": f"All {milestone} competency coverage is present; only the gate remains.",
                        "estimated_minutes": estimates["MILESTONE_INTERVIEW"], "curriculum_order": -1,
                    }
                    candidates.append(candidate)

        fits = [item for item in candidates if item["estimated_minutes"] <= available_minutes]
        if fits:
            candidates = fits
        for item in candidates:
            item["fits_time"] = item["estimated_minutes"] <= available_minutes
        candidates.sort(key=lambda item: (-item["priority"], item["curriculum_order"]))
        return candidates[:self.policy["suggestions"]["maximum_results"]]

    def anomalies(self, at: datetime | None = None) -> list[dict]:
        at = at or now_utc()
        settings = self.policy["activity"]
        start = at - timedelta(days=settings["analysis_window_days"])
        events = self.activity()
        recent = [event for event in events if parse_time(event["timestamp"]) >= start]
        warnings = []
        starts = [event for event in recent if event["type"] == "session_start"]
        interview_count = sum(event["mode"] == "interview" for event in starts)
        learning_count = sum(event["mode"] in {"learn", "revise"} for event in starts)
        if interview_count >= settings["interview_loop_minimum_interviews"] and learning_count == 0:
            warnings.append({"kind": "interview-loop", "title": "Interview loop", "detail": f"{interview_count} interviews in {settings['analysis_window_days']} days with no learn/revise session."})
        subject_sessions = Counter()
        subject_seconds = Counter()
        corrections = self.time_corrections()
        for event in starts:
            for subject in event.get("subjects", []):
                subject_sessions[subject] += 1
        for event in recent:
            if event["type"] not in {"session_finish", "external_study"}:
                continue
            seconds = event.get("data", {}).get("active_seconds", event.get("data", {}).get("minutes", 0) * 60)
            seconds = corrections.get(event.get("session_id"), seconds)
            for subject in event.get("subjects", []):
                subject_seconds[subject] += seconds
        total = sum(subject_sessions.values())
        total_seconds = sum(subject_seconds.values())
        if total >= settings["overfocus_minimum_sessions"] and subject_sessions:
            if total_seconds:
                subject, seconds = subject_seconds.most_common(1)[0]
                share = seconds / total_seconds
                detail = f"{subject} accounts for {share:.0%} of recent active time ({round(seconds / 60)} minutes)."
            else:
                subject, count = subject_sessions.most_common(1)[0]
                share = count / total
                detail = f"{subject} accounts for {count}/{total} recent sessions."
            if share >= settings["overfocus_share"]:
                warnings.append({"kind": "overfocus", "title": "Subject overfocus", "detail": detail})
        for subject in self.curriculum["subjects"]:
            summary = self.subject_summary(subject)
            last = summary["last_activity_at"]
            age = days_old(last, at)
            if last and age >= settings["neglect_days"] and total:
                warnings.append({"kind": "neglect", "title": f"{subject['title']} neglected", "detail": f"No recorded activity for {int(age)} days."})
        overdue = sum(1 for entry in self.progress["subtopics"].values() if entry.get("next_review_at") and parse_time(entry["next_review_at"]) <= at)
        if overdue:
            warnings.append({"kind": "overdue", "title": "Overdue retrieval", "detail": f"{overdue} subtopic(s) have due reviews."})
        stale = sum(1 for entry in self.progress["subtopics"].values() if (days_old(entry.get("last_assessed_at"), at) or 0) >= self.policy["mastery"]["stale_assessment_days"])
        if stale:
            warnings.append({"kind": "stale", "title": "Stale evidence", "detail": f"{stale} assessed subtopic(s) need re-evaluation consideration."})
        stalled = [node for node, entry in self.progress["subtopics"].items() if len(entry.get("history", [])) >= 2 and all(item["score"] < 1.5 for item in entry["history"][-2:])]
        if stalled:
            warnings.append({"kind": "stalled", "title": "Repair is stalling", "detail": f"Repeated weak evidence in {len(stalled)} subtopic(s); change the teaching approach."})
        return warnings
