"""Explicit assessment-evidence contexts, derived metrics, and migration/recompute."""

from __future__ import annotations

import copy
import math
import uuid
from collections import Counter
from datetime import timedelta

from .common import iso, now_utc, parse_aware_time, parse_time

EVIDENCE_CONTEXTS = (
    "diagnostic",
    "formative",
    "immediate_correction",
    "interview",
    "retention",
)
INDEPENDENCE_LEVELS = ("independent", "hinted", "assisted")
FOLLOW_UP_STATES = ("handled", "partial", "missed", "not_assessed")
SCENARIO_STATUSES = ("unseen", "seen", "unknown")
KINDS = ("recall", "application", "retention")
EVIDENCE_SCHEMA_VERSION = 1
EVIDENCE_MAPPING_VERSION = "legacy-evidence-v1"

DEFAULT_EVIDENCE_POLICY = {
    "schema_version": 1,
    "mapping_version": EVIDENCE_MAPPING_VERSION,
    "contexts": {
        "diagnostic": {
            "mastery_weight": 0.0,
            "initial_mastery_weight": 0.0,
            "confidence_eligible": False,
            "retention_credit_eligible": False,
            "counts_as_assessment": False,
        },
        "formative": {
            "mastery_weight": 0.5,
            "initial_mastery_weight": 0.5,
            "confidence_eligible": False,
            "retention_credit_eligible": False,
            "counts_as_assessment": True,
        },
        "immediate_correction": {
            "mastery_weight": 0.25,
            "initial_mastery_weight": 0.25,
            "confidence_eligible": False,
            "retention_credit_eligible": False,
            "counts_as_assessment": True,
        },
        "interview": {
            "mastery_weight": 1.0,
            "initial_mastery_weight": 1.0,
            "confidence_eligible": True,
            "retention_credit_eligible": False,
            "counts_as_assessment": True,
        },
        "retention": {
            "mastery_weight": 1.0,
            "initial_mastery_weight": 1.0,
            "confidence_eligible": True,
            "retention_credit_eligible": True,
            "counts_as_assessment": True,
        },
    },
    "same_session_decay": 0.35,
    "same_session_contexts": ["formative", "immediate_correction"],
    "unqualified_retention_mastery_weight": 0.5,
    "retention": {
        "minimum_delay_hours": 24,
        "requires_independence": True,
        "requires_delayed": True,
    },
    "confidence": {
        "session_scale": 2.0,
        "day_scale": 2.0,
        "hint_penalty": 0.25,
        "require_independence": True,
        "require_delayed_retention": True,
    },
    "prepared": {
        "minimum_score": 3,
        "required_contexts": ["interview", "retention"],
        "required_kind": "application",
        "require_independence": True,
        "require_unseen_scenario": True,
        "required_follow_up": "handled",
    },
    "legacy_mapping": {
        "learn": "formative",
        "revise": "formative",
        "revise_retention_if_delayed_independent": True,
        "interview": "interview",
        "fallback": "formative",
    },
}

DERIVED_FIELDS = (
    "mastery",
    "confidence",
    "assessments",
    "recall_streak",
    "lapses",
    "total_hints",
    "last_assessed_at",
    "last_score",
    "next_review_at",
    "prepared_evidence",
    "retention_reviews",
    "independent_sessions",
    "independent_days",
    "last_retention_at",
    "dimensions",
    "evidence_summary",
    "stale_evidence_count",
    "flagged_for_reevaluation",
)
STALE_EVIDENCE_FIELDS = (
    "stale", "stale_by_correction", "stale_reason", "stale_at", "needs_reevaluation",
)


def _merge_defaults(defaults, overrides):
    result = copy.deepcopy(defaults)
    if not isinstance(overrides, dict):
        return result
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _merge_defaults(result[key], value)
        else:
            result[key] = value
    return result


def evidence_policy(policy: dict | None) -> dict:
    cfg = _merge_defaults(DEFAULT_EVIDENCE_POLICY, (policy or {}).get("evidence", {}))
    # Make sure every named context has a complete configuration.
    contexts = cfg.setdefault("contexts", {})
    for name, defaults in DEFAULT_EVIDENCE_POLICY["contexts"].items():
        contexts[name] = _merge_defaults(defaults, contexts.get(name, {}))
    return cfg


def validate_policy_evidence(policy: dict | None) -> list[str]:
    errors: list[str] = []
    raw = (policy or {}).get("evidence")
    cfg = evidence_policy(policy)
    if raw is not None and not isinstance(raw, dict):
        return ["policy.evidence must be an object"]
    for name in EVIDENCE_CONTEXTS:
        config = cfg["contexts"].get(name)
        if not isinstance(config, dict):
            errors.append(f"policy.evidence.contexts.{name} must be an object")
            continue
        for key in ("mastery_weight", "initial_mastery_weight"):
            value = config.get(key)
            if not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0:
                errors.append(f"policy.evidence.contexts.{name}.{key} must be a non-negative number")
        for key in ("confidence_eligible", "retention_credit_eligible", "counts_as_assessment"):
            if not isinstance(config.get(key), bool):
                errors.append(f"policy.evidence.contexts.{name}.{key} must be a boolean")
    if cfg["contexts"]["diagnostic"].get("mastery_weight") != 0:
        errors.append("policy.evidence.contexts.diagnostic.mastery_weight must be 0")
    if cfg["contexts"]["diagnostic"].get("initial_mastery_weight") != 0:
        errors.append("policy.evidence.contexts.diagnostic.initial_mastery_weight must be 0")
    if cfg["contexts"]["diagnostic"].get("confidence_eligible"):
        errors.append("policy.evidence.contexts.diagnostic.confidence_eligible must be false")
    if cfg["contexts"]["diagnostic"].get("retention_credit_eligible"):
        errors.append("policy.evidence.contexts.diagnostic.retention_credit_eligible must be false")
    if not isinstance(cfg.get("same_session_decay"), (int, float)) or not 0 < cfg["same_session_decay"] <= 1:
        errors.append("policy.evidence.same_session_decay must be in (0, 1]")
    if not isinstance(cfg.get("unqualified_retention_mastery_weight"), (int, float)) or not (
        0 <= cfg["unqualified_retention_mastery_weight"] <= 1
    ):
        errors.append("policy.evidence.unqualified_retention_mastery_weight must be in [0, 1]")
    if not isinstance(cfg["retention"].get("minimum_delay_hours"), (int, float)) or cfg["retention"]["minimum_delay_hours"] <= 0:
        errors.append("policy.evidence.retention.minimum_delay_hours must be positive")
    for key in ("session_scale", "day_scale"):
        if not isinstance(cfg["confidence"].get(key), (int, float)) or cfg["confidence"][key] <= 0:
            errors.append(f"policy.evidence.confidence.{key} must be positive")
    prepared = cfg["prepared"]
    if not isinstance(prepared.get("minimum_score"), (int, float)) or not 0 <= prepared["minimum_score"] <= 4:
        errors.append("policy.evidence.prepared.minimum_score must be between 0 and 4")
    required_contexts = prepared.get("required_contexts")
    if not isinstance(required_contexts, list) or not required_contexts or any(
        item not in EVIDENCE_CONTEXTS for item in required_contexts
    ):
        errors.append("policy.evidence.prepared.required_contexts must list valid evidence contexts")
    if prepared.get("required_kind") not in KINDS:
        errors.append("policy.evidence.prepared.required_kind must be a valid kind")
    if prepared.get("required_follow_up") not in FOLLOW_UP_STATES:
        errors.append("policy.evidence.prepared.required_follow_up must be a valid follow_up state")
    review = (policy or {}).get("review", {})
    maximum = review.get("maximum_interval_days")
    if maximum is not None and (not isinstance(maximum, (int, float)) or maximum <= 0):
        errors.append("policy.review.maximum_interval_days must be positive")
    return errors


def review_interval(policy: dict, score: float, streak: int) -> int:
    review = (policy or {}).get("review", {})
    buckets = review.get("base_interval_days_by_score", {})
    bucket = str(max(0, min(4, int(round(float(score))))))
    base = float(buckets.get(bucket, 1))
    if float(score) >= 2 and streak > 1:
        multiplier = float(review.get("streak_multiplier", 1.8))
        max_streak = max(1, int(review.get("maximum_streak_for_interval", 10) or 10))
        steps = max(0, min(int(streak) - 1, max_streak - 1))
        base *= multiplier ** steps
    maximum = float(review.get("maximum_interval_days", 60))
    return min(maximum, max(1, int(round(base))))


def initial_review_interval(policy: dict) -> int:
    review = (policy or {}).get("review", {})
    return max(1, int(round(float(review.get("initial_interval_days", 1) or 1))))


def record_quality(record: dict, policy: dict) -> float:
    cfg = evidence_policy(policy)
    score = max(0.0, min(4.0, float(record.get("score", 0) or 0)))
    quality = score / 4.0
    hints = max(0, int(record.get("hints", 0) or 0))
    if hints:
        penalty = float(cfg["confidence"].get("hint_penalty", 0.25))
        quality /= 1.0 + penalty * hints
    return max(0.0, min(1.0, quality))


def confidence_qualified(record: dict, policy: dict) -> bool:
    cfg = evidence_policy(policy)
    context = record.get("context")
    config = cfg["contexts"].get(context)
    if not config or not config.get("confidence_eligible"):
        return False
    if cfg["confidence"].get("require_independence", True) and record.get("independence") != "independent":
        return False
    if context == "retention" and cfg["confidence"].get("require_delayed_retention", True) and not record.get("delayed"):
        return False
    if int(record.get("hints", 0) or 0) > 0 and record.get("independence") == "independent":
        return False
    return True


def compute_delayed(
    policy: dict,
    *,
    teaching_timestamp: str | None,
    assessment_timestamp: str | None,
    teaching_source: str | None,
    teaching_session_id: str | None,
    session_id: str | None,
) -> bool:
    cfg = evidence_policy(policy)
    taught = parse_time(teaching_timestamp)
    assessed = parse_time(assessment_timestamp)
    if taught is None or assessed is None:
        return False
    elapsed_hours = (assessed - taught).total_seconds() / 3600.0
    minimum = float(cfg["retention"].get("minimum_delay_hours", 24))
    if elapsed_hours + 1e-9 < minimum:
        return False
    if teaching_source == "explicit":
        return True
    if teaching_session_id and session_id and teaching_session_id == session_id:
        return False
    return True


def is_prepared_eligible(record: dict, policy: dict) -> bool:
    cfg = evidence_policy(policy)
    prepared = cfg["prepared"]
    context = record.get("context")
    if context not in prepared.get("required_contexts", []):
        return False
    if float(record.get("score", 0) or 0) < float(prepared.get("minimum_score", 3)):
        return False
    if record.get("kind") != prepared.get("required_kind", "application"):
        return False
    if prepared.get("require_independence", True) and record.get("independence") != "independent":
        return False
    if int(record.get("hints", 0) or 0) != 0:
        return False
    if prepared.get("require_unseen_scenario", True) and record.get("unseen_scenario") is not True:
        return False
    if record.get("follow_up") != prepared.get("required_follow_up", "handled"):
        return False
    return True


def prepared_missing(record: dict, policy: dict) -> list[str]:
    cfg = evidence_policy(policy)
    prepared = cfg["prepared"]
    missing: list[str] = []
    if record.get("context") not in prepared.get("required_contexts", []):
        missing.append(
            "context in " + "/".join(prepared.get("required_contexts", []))
        )
    if record.get("kind") != prepared.get("required_kind", "application"):
        missing.append(f"kind={prepared.get('required_kind', 'application')}")
    if prepared.get("require_independence", True) and record.get("independence") != "independent":
        missing.append("independence=independent")
    if int(record.get("hints", 0) or 0) != 0:
        missing.append("zero hints")
    if prepared.get("require_unseen_scenario", True) and record.get("unseen_scenario") is not True:
        missing.append("unseen scenario")
    if record.get("follow_up") != prepared.get("required_follow_up", "handled"):
        missing.append(f"follow_up={prepared.get('required_follow_up', 'handled')}")
    return missing


def conservative_context(policy: dict, mode: str | None, kind: str | None,
                         delayed: bool, independent: bool) -> tuple[str, str]:
    cfg = evidence_policy(policy)
    mapping = cfg.get("legacy_mapping", {})
    if mode == "interview":
        return str(mapping.get("interview", "interview")), "legacy_mode_interview"
    if mode == "revise":
        if (
            mapping.get("revise_retention_if_delayed_independent", True)
            and kind == "retention"
            and delayed
            and independent
        ):
            return "retention", "legacy_revise_delayed_independent_retention"
        return str(mapping.get("revise", "formative")), "legacy_mode_revise_conservative"
    if mode == "learn":
        return str(mapping.get("learn", "formative")), "legacy_mode_learn_conservative"
    return str(mapping.get("fallback", "formative")), "legacy_fallback_conservative"


def default_concept(target: str) -> str:
    return f"outcome:{target}:interview_ready"


def _compact_record(record: dict) -> dict:
    keys = (
        "evidence_id", "position", "session_id", "timestamp", "score", "kind", "hints",
        "concept", "concepts", "context", "independence", "unseen_scenario", "follow_up",
        "answer_summary", "teaching_session_id", "teaching_timestamp", "teaching_source",
        "session_mode", "delayed", "retention_credit", "prepared_eligible",
        "preview", "legacy_mapped", "legacy_mapping", "raw_event_id",
        "stale", "stale_by_correction", "stale_reason", "stale_at", "needs_reevaluation",
    )
    return {key: record[key] for key in keys if key in record}


def _match_event(item: dict, target: str, events: list[dict], used: set[str]) -> dict | None:
    def score_equal(left, right):
        try:
            return abs(float(left) - float(right)) < 1e-9
        except (TypeError, ValueError):
            return left == right

    candidate_events = []
    for event in events:
        if event.get("type") != "assessment" or target not in event.get("targets", []):
            continue
        if event.get("event_id") in used:
            continue
        candidate_events.append(event)
    session_id = item.get("session_id")
    timestamp = item.get("timestamp")
    score = item.get("score")
    kind = item.get("kind")
    for event in candidate_events:
        data = event.get("data") or {}
        if (
            event.get("session_id") == session_id
            and event.get("timestamp") == timestamp
            and score_equal(data.get("score"), score)
            and data.get("kind") == kind
        ):
            return event
    for event in candidate_events:
        data = event.get("data") or {}
        if (
            event.get("session_id") == session_id
            and event.get("timestamp") == timestamp
            and score_equal(data.get("score"), score)
        ):
            return event
    for event in candidate_events:
        data = event.get("data") or {}
        if event.get("session_id") == session_id and score_equal(data.get("score"), score) and data.get("kind") == kind:
            return event
    return None


def build_evidence_records(progress: dict, events: list[dict], sessions: list[dict],
                           policy: dict) -> tuple[dict[str, list[dict]], dict]:
    """Build normalized evidence records for every progress-history entry.

    Legacy history payloads are never mutated here; the returned records carry
    the conservative context mapping and derived flags used for metrics and the
    assessment_evidence table.
    """

    cfg = evidence_policy(policy)
    mapping_version = str(cfg.get("mapping_version", EVIDENCE_MAPPING_VERSION))
    session_by_id = {session.get("id"): session for session in sessions if session.get("id")}
    used_event_ids: set[str] = set()
    result: dict[str, list[dict]] = {}
    stats = {"evidence_count": 0, "legacy_mapped_count": 0, "contexts": Counter(), "subtopics": 0}
    for subtopic_id, entry in (progress.get("subtopics") or {}).items():
        history = entry.get("history") or []
        if not isinstance(history, list) or not history:
            continue
        records: list[dict] = []
        target = subtopic_id
        for position, item in enumerate(history):
            raw = item if isinstance(item, dict) else {}
            event = _match_event(raw, target, events, used_event_ids)
            if event is not None:
                used_event_ids.add(event["event_id"])
            event_data = (event or {}).get("data") or {}
            session_id = raw.get("session_id")
            session = session_by_id.get(session_id) or {}
            mode = (event or {}).get("mode") or session.get("mode") or "learn"
            if mode == "standalone":
                mode = session.get("mode") or "learn"
            timestamp = raw.get("timestamp") or (event or {}).get("timestamp")
            score = raw.get("score", event_data.get("score"))
            kind = raw.get("kind") or event_data.get("kind") or "recall"
            hints = int(raw.get("hints", event_data.get("hints", 0)) or 0)
            concept = raw.get("concept") or event_data.get("concept") or default_concept(target)
            raw_concepts = raw.get("concepts") or event_data.get("concepts")
            if isinstance(raw_concepts, list) and raw_concepts:
                concepts = [str(item) for item in raw_concepts if isinstance(item, str)]
            else:
                concepts = [str(concept)]
            if str(concept) not in concepts:
                concepts.insert(0, str(concept))
            answer_summary = raw.get("answer_summary")
            if answer_summary is None:
                answer_summary = event_data.get("answer_summary", "")
            new_record = "context" in raw and raw.get("context") is not None
            # Teaching provenance defaults.
            teaching_session_id = raw.get("teaching_session_id")
            teaching_timestamp = raw.get("teaching_timestamp")
            teaching_source = raw.get("teaching_source")
            # Ensure legacy records always carry usable provenance even when
            # older session metadata is missing.
            if new_record:
                if not teaching_session_id:
                    teaching_session_id = session_id
                if not teaching_timestamp:
                    running = session_by_id.get(session_id) or {}
                    teaching_timestamp = running.get("started_at") or timestamp
                if not teaching_source:
                    teaching_source = "current_session" if teaching_session_id == session_id else "prior_session"
            else:
                current_session = session_by_id.get(session_id) or {}
                current_start = current_session.get("started_at")
                prior = []
                for candidate in sessions:
                    cid = candidate.get("id")
                    if not cid or cid == session_id:
                        continue
                    if target not in (candidate.get("targets") or []):
                        continue
                    ended = candidate.get("ended_at") or candidate.get("closed_at") or candidate.get("started_at")
                    if not ended:
                        continue
                    if current_start and ended > current_start:
                        continue
                    if timestamp and ended > timestamp:
                        continue
                    prior.append((ended, cid, candidate))
                if mode == "learn":
                    teaching_session_id = session_id
                    teaching_timestamp = current_start or timestamp
                    teaching_source = "current_session"
                elif prior:
                    prior.sort(key=lambda item: (item[0], item[1]))
                    ended, cid, candidate = prior[-1]
                    teaching_session_id = cid
                    teaching_timestamp = ended
                    teaching_source = "prior_session"
                else:
                    teaching_session_id = session_id
                    teaching_timestamp = current_start or timestamp
                    teaching_source = "current_session"
            if not teaching_session_id:
                teaching_session_id = "legacy-session"
            if not teaching_timestamp:
                teaching_timestamp = timestamp or "1970-01-01T00:00:00Z"
            delayed = compute_delayed(
                policy,
                teaching_timestamp=teaching_timestamp,
                assessment_timestamp=timestamp,
                teaching_source=teaching_source,
                teaching_session_id=teaching_session_id,
                session_id=session_id,
            )
            independence = raw.get("independence")
            if independence is None:
                independence = "hinted" if hints > 0 else "independent"
            unseen_scenario = raw.get("unseen_scenario")
            follow_up = raw.get("follow_up")
            if new_record:
                if follow_up is None:
                    follow_up = "not_assessed"
                context = raw.get("context")
                legacy_mapped = False
                legacy_mapping = raw.get("legacy_mapping")
                evidence_id = raw.get("evidence_id") or f"legacy:{subtopic_id}:{position}"
                raw_event_id = raw.get("raw_event_id") or ((event or {}).get("event_id"))
                if raw.get("unseen_scenario") is None and raw.get("scenario") in {"unseen", "seen", "unknown"}:
                    unseen_scenario = {"unseen": True, "seen": False, "unknown": None}[raw["scenario"]]
            else:
                legacy_mapped = True
                legacy_mapping = {
                    "version": mapping_version,
                    "source_mode": mode,
                    "source_kind": kind,
                }
                context, rule = conservative_context(policy, mode, kind, delayed, independence == "independent")
                legacy_mapping["rule"] = rule
                follow_up = raw.get("follow_up") or event_data.get("follow_up") or "not_assessed"
                if unseen_scenario is not None and not isinstance(unseen_scenario, bool):
                    unseen_scenario = None
                evidence_id = raw.get("evidence_id") or f"legacy:{subtopic_id}:{position}"
                raw_event_id = (event or {}).get("event_id")
            retention_credit = bool(
                context == "retention"
                and cfg["contexts"].get(context, {}).get("retention_credit_eligible", False)
                and delayed
                and (not cfg["retention"].get("requires_independence", True) or independence == "independent")
                and hints == 0
            )
            record = {
                "evidence_id": evidence_id,
                "position": position,
                "session_id": session_id,
                "timestamp": timestamp,
                "score": score,
                "kind": kind,
                "hints": hints,
                "concept": str(concept),
                "concepts": concepts,
                "context": context,
                "independence": independence,
                "unseen_scenario": unseen_scenario,
                "follow_up": follow_up,
                "answer_summary": answer_summary if isinstance(answer_summary, str) else "",
                "teaching_session_id": teaching_session_id,
                "teaching_timestamp": teaching_timestamp,
                "teaching_source": teaching_source,
                "session_mode": mode,
                "delayed": bool(delayed),
                "retention_credit": retention_credit,
                "legacy_mapped": legacy_mapped,
                "legacy_mapping": legacy_mapping if legacy_mapped else raw.get("legacy_mapping"),
                "raw_event_id": raw_event_id,
            }
            if raw.get("preview") or event_data.get("preview"):
                record["preview"] = True
            record["prepared_eligible"] = is_prepared_eligible(record, policy)
            if any(key in raw for key in STALE_EVIDENCE_FIELDS):
                record["stale"] = bool(raw.get("stale"))
                for key in STALE_EVIDENCE_FIELDS:
                    if key == "stale":
                        continue
                    if raw.get(key) is not None:
                        record[key] = raw.get(key)
            if "evidence_id" not in raw and not new_record:
                pass  # evidence_id is generated for the normalized record only.
            records.append(_compact_record(record))
        result[subtopic_id] = records
        stats["subtopics"] += 1
        stats["evidence_count"] += len(records)
        stats["legacy_mapped_count"] += sum(1 for record in records if record.get("legacy_mapped"))
        for record in records:
            stats["contexts"][record.get("context")] += 1
    stats["contexts"] = dict(sorted(stats["contexts"].items()))
    return result, stats


def recompute_entry_metrics(entry: dict, records: list[dict], policy: dict,
                            session_modes: dict[str, str] | None = None) -> dict | None:
    """Compute mastery, confidence, and review metrics from evidence records.

    Returns the derived field mapping, or None when there is no non-diagnostic
    evidence (diagnostics never change mastery or scheduling).
    """

    cfg = evidence_policy(policy)
    contexts = cfg["contexts"]
    session_modes = session_modes or {}
    stale_records = [record for record in records if record.get("stale")]
    active_records = [record for record in records if not record.get("stale")]
    non_diagnostic = [record for record in active_records if record.get("context") != "diagnostic"]
    if not non_diagnostic and not stale_records:
        return None
    mode_alpha = (policy or {}).get("mastery", {}).get("mode_alpha", {})
    same_session_decay = float(cfg.get("same_session_decay", 0.35))
    same_session_contexts = set(cfg.get("same_session_contexts", []))
    mastery = 0.0
    assessments = 0
    total_hints = 0
    lapses = 0
    dimensions: dict[str, dict] = {}
    prepared_evidence = 0
    retention_reviews = 0
    retention_streak = 0
    last_retention_at = None
    last_retention_score = None
    last_assessed_at = None
    last_score = None
    context_counts = Counter()
    legacy_mapped_count = 0
    session_quality: dict[str, tuple[float, str]] = {}
    session_context_counts: Counter = Counter()
    for record in active_records:
        context = record.get("context")
        context_counts[context] += 1
        if record.get("legacy_mapped"):
            legacy_mapped_count += 1
        if context == "diagnostic":
            continue
        config = contexts.get(context)
        if not config:
            raise ValueError(f"unknown evidence context: {context!r}")
        if not config.get("counts_as_assessment", True):
            continue
        score = float(record.get("score", 0) or 0)
        hints = max(0, int(record.get("hints", 0) or 0))
        session_id = record.get("session_id") or "_unknown"
        mode = record.get("session_mode") or session_modes.get(session_id) or "learn"
        base_alpha = float(mode_alpha.get(mode, mode_alpha.get("learn", 0.35)))
        assessments += 1
        total_hints += hints
        if score < 2:
            lapses += 1
        qualified_retention = bool(context == "retention" and record.get("retention_credit"))
        weight = float(config.get("mastery_weight", 0.0))
        if context == "retention" and not qualified_retention:
            weight = float(cfg.get("unqualified_retention_mastery_weight", weight))
        if assessments == 1:
            updated = score * float(config.get("initial_mastery_weight", weight))
        else:
            effective_alpha = base_alpha * weight
            if context in same_session_contexts:
                prior = session_context_counts[(session_id, "learning_check")]
                effective_alpha *= same_session_decay ** prior
            updated = mastery + effective_alpha * (score - mastery)
        mastery = max(0.0, min(4.0, updated))
        session_context_counts[(session_id, "learning_check" if context in same_session_contexts else context)] += 1
        if is_prepared_eligible(record, policy):
            prepared_evidence += 1
        if confidence_qualified(record, policy) and session_id not in session_quality:
            session_quality[session_id] = (record_quality(record, policy), record.get("timestamp") or "")
        if context == "retention" and qualified_retention:
            retention_reviews += 1
            if score >= 2:
                retention_streak += 1
            else:
                retention_streak = 0
            last_retention_at = record.get("timestamp")
            last_retention_score = score
        dimension = dimensions.setdefault(record.get("kind") or "recall", {"count": 0, "score": 0.0})
        if dimension["count"] == 0:
            dimension["score"] = score
        else:
            dimension["score"] = dimension["score"] + base_alpha * (score - dimension["score"])
        dimension["count"] += 1
        last_assessed_at = record.get("timestamp")
        last_score = score
    if assessments == 0 and not stale_records:
        return None
    sessions_count = len(session_quality)
    days = set()
    for quality, timestamp in session_quality.values():
        parsed = parse_time(timestamp)
        days.add(parsed.date().isoformat() if parsed else "unknown")
    days_count = len(days)
    mean_quality = (
        sum(quality for quality, _ in session_quality.values()) / sessions_count
        if sessions_count
        else 0.0
    )
    confidence_cfg = cfg["confidence"]
    if sessions_count:
        session_factor = 1.0 - math.exp(-sessions_count / float(confidence_cfg.get("session_scale", 2.0)))
        day_factor = 1.0 - math.exp(-days_count / float(confidence_cfg.get("day_scale", 2.0)))
        confidence = session_factor * day_factor * mean_quality
    else:
        confidence = 0.0
    next_review_at = None
    if last_retention_at:
        interval = review_interval(policy, float(last_retention_score or 0), retention_streak)
        parsed = parse_time(last_retention_at)
        if parsed is not None:
            next_review_at = iso(parsed + timedelta(days=interval))
    elif entry.get("study_sessions", 0) and entry.get("last_studied_at"):
        parsed = parse_time(entry.get("last_studied_at"))
        if parsed is not None:
            next_review_at = iso(parsed + timedelta(days=initial_review_interval(policy)))
    if not non_diagnostic and stale_records:
        next_review_at = entry.get("next_review_at")
    latest_correction = None
    for record in stale_records:
        if record.get("stale_by_correction"):
            latest_correction = record.get("stale_by_correction")
    summary = {
        "contexts": dict(sorted(context_counts.items())),
        "legacy_mapped": legacy_mapped_count,
        "last_context": active_records[-1].get("context") if active_records else None,
        "stale_count": len(stale_records),
        "confidence_basis": {
            "sessions": sessions_count,
            "days": days_count,
            "mean_quality": round(mean_quality, 4),
            "session_scale": float(confidence_cfg.get("session_scale", 2.0)),
            "day_scale": float(confidence_cfg.get("day_scale", 2.0)),
        },
    }
    dimensions = {
        kind: {"count": int(value["count"]), "score": round(float(value["score"]), 4)}
        for kind, value in dimensions.items()
    }
    result = {
        "mastery": round(mastery, 4),
        "confidence": round(confidence, 4),
        "assessments": assessments,
        "recall_streak": retention_streak,
        "lapses": lapses,
        "total_hints": total_hints,
        "last_assessed_at": last_assessed_at,
        "last_score": last_score,
        "next_review_at": next_review_at,
        "prepared_evidence": prepared_evidence,
        "retention_reviews": retention_reviews,
        "independent_sessions": sessions_count,
        "independent_days": days_count,
        "last_retention_at": last_retention_at,
        "dimensions": dimensions,
        "evidence_summary": summary,
        "stale_evidence_count": len(stale_records),
        "flagged_for_reevaluation": bool(stale_records),
    }
    if latest_correction:
        result["last_correction_id"] = latest_correction
    return result


def validate_record_fields(record: dict, policy: dict, *, legacy_mapped: bool = False,
                           label: str = "assessment") -> list[str]:
    errors: list[str] = []
    cfg = evidence_policy(policy)
    required_fields = (
        "context", "kind", "score", "hints", "concept", "concepts",
        "teaching_session_id", "teaching_timestamp", "independence",
        "unseen_scenario", "follow_up", "answer_summary", "evidence_id",
    )
    missing_fields = [field for field in required_fields if field not in record]
    if missing_fields:
        errors.append(f"{label}: missing required evidence fields: {', '.join(missing_fields)}")
    context = record.get("context")
    if context not in EVIDENCE_CONTEXTS:
        errors.append(f"{label}: invalid context {context!r}")
    kind = record.get("kind")
    if kind is not None and kind not in KINDS:
        errors.append(f"{label}: invalid kind {kind!r}")
    score = record.get("score")
    if score is not None:
        try:
            value = float(score)
            if not 0 <= value <= 4:
                errors.append(f"{label}: score outside 0–4")
        except (TypeError, ValueError):
            errors.append(f"{label}: score must be numeric")
    hints = record.get("hints", 0)
    if not isinstance(hints, int) or isinstance(hints, bool) or hints < 0:
        errors.append(f"{label}: hints must be a non-negative integer")
        hints = 0
    independence = record.get("independence")
    if independence not in INDEPENDENCE_LEVELS:
        errors.append(f"{label}: invalid independence {independence!r}")
    follow_up = record.get("follow_up")
    if follow_up not in FOLLOW_UP_STATES:
        errors.append(f"{label}: invalid follow_up {follow_up!r}")
    unseen = record.get("unseen_scenario")
    if unseen not in (True, False, None):
        errors.append(f"{label}: unseen_scenario must be true, false, or null")
    if hints > 0 and independence == "independent":
        errors.append(f"{label}: hints > 0 cannot be recorded as independent")
    concepts = record.get("concepts")
    if concepts is not None and (
        not isinstance(concepts, list) or not concepts or any(not isinstance(item, str) or not item.strip() for item in concepts)
    ):
        errors.append(f"{label}: concepts must be a non-empty list of strings")
    if record.get("concept") is not None and not str(record.get("concept")).strip():
        errors.append(f"{label}: concept must be a non-empty string")
    if record.get("answer_summary") is not None and not isinstance(record.get("answer_summary"), str):
        errors.append(f"{label}: answer_summary must be a string")
    teaching_session = record.get("teaching_session_id")
    if teaching_session is not None and (
        not isinstance(teaching_session, str) or not teaching_session.strip()
    ):
        errors.append(f"{label}: teaching_session_id must be non-empty")
    elif "teaching_session_id" in record and not teaching_session:
        errors.append(f"{label}: teaching_session_id is required")
    teaching_timestamp = record.get("teaching_timestamp")
    if teaching_timestamp is not None:
        strict_time = parse_aware_time(teaching_timestamp)
        if strict_time is None and not legacy_mapped:
            errors.append(f"{label}: teaching_timestamp must be an ISO-8601 timestamp with timezone")
        elif strict_time is None and parse_time(teaching_timestamp) is None:
            errors.append(f"{label}: teaching_timestamp is not a valid timestamp")
    elif "teaching_timestamp" in record and not teaching_timestamp:
        errors.append(f"{label}: teaching_timestamp is required")
    if record.get("timestamp") is not None and parse_time(record.get("timestamp")) is None:
        errors.append(f"{label}: timestamp is not a valid timestamp")
    if (
        not legacy_mapped
        and teaching_timestamp and record.get("timestamp")
        and parse_aware_time(teaching_timestamp) is not None and parse_time(record.get("timestamp")) is not None
        and parse_aware_time(teaching_timestamp) > parse_time(record.get("timestamp"))
    ):
        errors.append(f"{label}: teaching_timestamp cannot be after assessment timestamp")
    if record.get("score") is not None and not legacy_mapped:
        score_value = float(record.get("score") or 0)
        required = (
            context in cfg["prepared"].get("required_contexts", [])
            and score_value >= float(cfg["prepared"].get("minimum_score", 3))
            and record.get("kind") == cfg["prepared"].get("required_kind", "application")
        )
        if required and not is_prepared_eligible(record, policy):
            missing = ", ".join(prepared_missing(record, policy)) or "prepared requirements"
            errors.append(
                f"{label}: Prepared evidence at score {score_value:g} requires independent application, "
                f"unseen scenario, and follow-up handling (missing: {missing})"
            )
        if record.get("prepared_eligible") and not is_prepared_eligible(record, policy):
            errors.append(f"{label}: prepared_eligible is true without the required evidence fields")
        if context == "diagnostic":
            if record.get("prepared_eligible") or record.get("retention_credit"):
                errors.append(f"{label}: diagnostic evidence cannot carry mastery or retention credit")
        if record.get("retention_credit"):
            if context != "retention" or not record.get("delayed") or independence != "independent" or hints != 0:
                errors.append(
                    f"{label}: retention_credit requires delayed independent retention evidence"
                )
    else:
        if record.get("prepared_eligible") and not is_prepared_eligible(record, policy):
            errors.append(f"{label}: legacy assessment claims prepared evidence without required fields")
    if "preview" in record:
        if not isinstance(record.get("preview"), bool):
            errors.append(f"{label}: preview flag must be a boolean")
        elif record.get("preview") and context != "diagnostic":
            errors.append(f"{label}: preview assessments must use diagnostic context")
    if "stale" in record and not isinstance(record.get("stale"), bool):
        errors.append(f"{label}: stale flag must be a boolean")
    if record.get("stale"):
        if not record.get("stale_by_correction"):
            errors.append(f"{label}: stale evidence requires stale_by_correction")
        if record.get("stale_at") is not None and parse_aware_time(record.get("stale_at")) is None:
            errors.append(f"{label}: stale_at must be an ISO-8601 timestamp with timezone")
    return errors


def validate_evidence_state(progress: dict, evidence_rows: list[dict], events: list[dict],
                            recomputations: list[dict], policy: dict) -> list[str]:
    errors = validate_policy_evidence(policy)
    rows_by_key = {
        (row.get("subtopic_id"), int(row.get("position", -1))): row
        for row in evidence_rows
        if isinstance(row, dict)
    }
    seen_keys: set[tuple[str, int]] = set()
    for subtopic_id, entry in (progress.get("subtopics") or {}).items():
        history = entry.get("history") or []
        if not isinstance(history, list):
            errors.append(f"{subtopic_id}: history must be a list")
            continue
        for position, item in enumerate(history):
            if not isinstance(item, dict):
                errors.append(f"{subtopic_id}[{position}]: history entry must be an object")
                continue
            row = rows_by_key.get((subtopic_id, position))
            if row is not None:
                seen_keys.add((subtopic_id, position))
                for history_key, row_key in (
                    ("session_id", "session_id"), ("timestamp", "timestamp"),
                    ("kind", "kind"), ("hints", "hints"),
                ):
                    if history_key not in item:
                        continue
                    expected = item.get(history_key)
                    actual = row.get(row_key)
                    if history_key == "hints":
                        expected = int(expected or 0)
                        actual = int(actual or 0)
                    if expected != actual:
                        errors.append(
                            f"{subtopic_id}[{position}]: assessment_evidence {row_key} disagrees with history"
                        )
                if "score" in item:
                    try:
                        if float(item.get("score")) != float(row.get("score")):
                            errors.append(f"{subtopic_id}[{position}]: assessment_evidence score disagrees with history")
                    except (TypeError, ValueError):
                        if item.get("score") != row.get("score"):
                            errors.append(f"{subtopic_id}[{position}]: assessment_evidence score disagrees with history")
            has_context = "context" in item and item.get("context") is not None
            if has_context:
                label = f"{subtopic_id}[{position}]"
                record = dict(item)
                record.setdefault("concepts", [item.get("concept")] if item.get("concept") else [])
                errors.extend(validate_record_fields(record, policy, legacy_mapped=bool(item.get("legacy_mapped")), label=label))
                if row is None:
                    errors.append(f"{label}: missing normalized assessment_evidence row")
                else:
                    if row.get("context") != item.get("context"):
                        errors.append(f"{label}: assessment_evidence context mismatch")
                    if row.get("evidence_id") and item.get("evidence_id") and row.get("evidence_id") != item.get("evidence_id"):
                        errors.append(f"{label}: assessment_evidence id mismatch")
                    if bool(row.get("legacy_mapped")) != bool(item.get("legacy_mapped")):
                        errors.append(f"{label}: assessment_evidence legacy_mapped mismatch")
                    for field in (
                        "concept", "concepts", "independence", "unseen_scenario",
                        "follow_up", "delayed", "retention_credit", "prepared_eligible",
                    ):
                        if row.get(field) != item.get(field):
                            errors.append(f"{label}: assessment_evidence {field} disagrees with history")
                    for field in STALE_EVIDENCE_FIELDS:
                        default = False if field in {"stale", "needs_reevaluation"} else None
                        if row.get(field, default) != item.get(field, default):
                            errors.append(f"{label}: assessment_evidence {field} disagrees with history")
            elif row is not None:
                label = f"{subtopic_id}[{position}] normalized"
                errors.extend(validate_record_fields(dict(row), policy, legacy_mapped=bool(row.get("legacy_mapped")), label=label))
                if row.get("legacy_mapped") is False:
                    errors.append(f"{label}: legacy history lacks context but row is not marked legacy_mapped")
    for (subtopic_id, position), row in rows_by_key.items():
        if (subtopic_id, position) in seen_keys:
            continue
        history = ((progress.get("subtopics") or {}).get(subtopic_id) or {}).get("history") or []
        if position >= len(history):
            errors.append(f"{subtopic_id}[{position}]: assessment_evidence row has no matching history entry")
        else:
            label = f"{subtopic_id}[{position}] normalized"
            errors.extend(validate_record_fields(dict(row), policy, legacy_mapped=bool(row.get("legacy_mapped")), label=label))
    for event in events:
        if event.get("type") != "assessment":
            continue
        data = event.get("data") or {}
        if "context" not in data or data.get("context") is None:
            continue
        record = dict(data)
        record.setdefault("timestamp", event.get("timestamp"))
        record.setdefault("session_id", event.get("session_id"))
        record.setdefault("kind", "recall")
        errors.extend(
            validate_record_fields(
                record, policy,
                legacy_mapped=bool(data.get("legacy_mapped")),
                label=f"assessment event {event.get('event_id')}",
            )
        )
    for row in recomputations:
        if not isinstance(row, dict):
            errors.append("assessment_recomputations row must be an object")
            continue
        if not row.get("run_id") or not row.get("mapping_version") or not row.get("trigger"):
            errors.append("assessment_recomputations row missing run_id/mapping_version/trigger")
        if not isinstance(row.get("changes"), (list, dict)):
            errors.append(f"assessment_recomputations {row.get('run_id')}: changes must be structured")
    return errors


def recompute_progress_metrics(progress: dict, evidence_by_subtopic: dict[str, list[dict]],
                               policy: dict, sessions: list[dict]) -> tuple[dict, list[dict], dict]:
    """Return updated progress copy, per-subtopic changes, and stats."""

    session_modes = {
        session.get("id"): session.get("mode") or "learn"
        for session in sessions
        if session.get("id")
    }
    updated = copy.deepcopy(progress)
    updated.setdefault("subtopics", {})
    changes: list[dict] = []
    for subtopic_id, records in evidence_by_subtopic.items():
        entry = updated["subtopics"].get(subtopic_id)
        if not isinstance(entry, dict):
            entry = {}
            updated["subtopics"][subtopic_id] = entry
        computed = recompute_entry_metrics(entry, records, policy, session_modes)
        if computed is None:
            continue
        before = {field: copy.deepcopy(entry.get(field)) for field in DERIVED_FIELDS}
        changed_fields = []
        for field in DERIVED_FIELDS:
            value = computed.get(field)
            if entry.get(field) != value:
                changed_fields.append(field)
            entry[field] = value
        if changed_fields:
            changes.append({
                "subtopic_id": subtopic_id,
                "changed_fields": changed_fields,
                "before": before,
                "after": {field: copy.deepcopy(entry.get(field)) for field in DERIVED_FIELDS},
                "evidence_count": len(records),
                "contexts": dict(sorted(Counter(record.get("context") for record in records).items())),
            })
    stats = {
        "subtopics": len(evidence_by_subtopic),
        "evidence_count": sum(len(records) for records in evidence_by_subtopic.values()),
        "legacy_mapped_count": sum(
            1 for records in evidence_by_subtopic.values() for record in records if record.get("legacy_mapped")
        ),
        "contexts": dict(sorted(Counter(
            record.get("context")
            for records in evidence_by_subtopic.values()
            for record in records
        ).items())),
    }
    return updated, changes, stats


def evidence_fingerprints(policy: dict, evidence_by_subtopic: dict[str, list[dict]]) -> dict:
    cfg = evidence_policy(policy)
    keys = (
        "session_id", "timestamp", "score", "kind", "hints", "concept", "concepts",
        "context", "independence", "unseen_scenario", "follow_up",
        "teaching_session_id", "teaching_timestamp", "teaching_source",
        "delayed", "retention_credit", "prepared_eligible", "legacy_mapped",
        "stale", "stale_by_correction", "stale_reason", "stale_at", "needs_reevaluation",
    )
    records = {
        subtopic_id: [{key: record.get(key) for key in keys} for record in items]
        for subtopic_id, items in sorted(evidence_by_subtopic.items())
    }
    # Use the same canonical checksum helper as storage documents.
    import json
    import hashlib
    policy_fingerprint = hashlib.sha256(
        json.dumps(cfg, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    records_fp = hashlib.sha256(
        json.dumps(records, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return {
        "mapping_version": str(cfg.get("mapping_version", EVIDENCE_MAPPING_VERSION)),
        "policy_fingerprint": policy_fingerprint,
        "records_fingerprint": records_fp,
    }


def _rows_match(existing: list[dict], expected_by_subtopic: dict[str, list[dict]]) -> bool:
    expected = []
    for subtopic_id, records in sorted(expected_by_subtopic.items()):
        for position, record in enumerate(records):
            row = dict(record)
            row["subtopic_id"] = subtopic_id
            row["position"] = position
            expected.append(row)
    if len(existing) != len(expected):
        return False
    existing_sorted = sorted(
        existing, key=lambda row: (str(row.get("subtopic_id")), int(row.get("position", -1)))
    )
    keys = (
        "subtopic_id", "position", "evidence_id", "session_id", "timestamp", "score",
        "kind", "context", "concept", "concepts", "independence", "unseen_scenario",
        "follow_up", "hints", "answer_summary", "teaching_session_id",
        "teaching_timestamp", "teaching_source", "delayed", "retention_credit",
        "prepared_eligible", "legacy_mapped",
        "stale", "stale_by_correction", "stale_reason", "stale_at", "needs_reevaluation",
    )
    for actual, wanted in zip(existing_sorted, expected):
        for key in keys:
            if actual.get(key) != wanted.get(key):
                return False
    return True


def needs_evidence_mapping(repo, policy: dict) -> bool:
    progress = repo.get_progress()
    events = repo.list_events()
    sessions = repo.list_sessions()
    evidence_by, stats = build_evidence_records(progress, events, sessions, policy)
    if not stats["evidence_count"]:
        return False
    return not _rows_match(repo.get_assessment_evidence(), evidence_by)


def apply_evidence_recompute(repo, policy: dict, *, trigger: str = "recompute",
                             force: bool = False) -> dict:
    """Map legacy evidence and/or recalculate derived metrics in the current tx.

    ``repo`` is a ``Repository``/``Transaction`` or ``StudyStore`` exposing the
    progress, event, session, evidence, and recomputation methods.
    """

    progress = repo.get_progress()
    events = repo.list_events()
    sessions = repo.list_sessions()
    cfg = evidence_policy(policy)
    evidence_by, build_stats = build_evidence_records(progress, events, sessions, policy)
    if not evidence_by:
        return {
            "applied": False,
            "trigger": trigger,
            "skipped_reason": "no_assessment_history",
            "evidence_count": 0,
            "legacy_mapped_count": 0,
            "contexts": {},
            "changed_count": 0,
            "changes": [],
            "populated_fields": [],
            "null_fields": [],
            "idempotent": True,
        }
    updated, changes, recompute_stats = recompute_progress_metrics(
        progress, evidence_by, policy, sessions
    )
    fingerprints = evidence_fingerprints(policy, evidence_by)
    existing_rows = repo.get_assessment_evidence()
    needs_mapping = not _rows_match(existing_rows, evidence_by)
    previous_runs = repo.list_assessment_recomputations()
    latest_same = bool(previous_runs) and (
        previous_runs[-1].get("mapping_version") == fingerprints["mapping_version"]
        and previous_runs[-1].get("policy_fingerprint") == fingerprints["policy_fingerprint"]
        and previous_runs[-1].get("records_fingerprint") == fingerprints["records_fingerprint"]
    )
    if not changes and not needs_mapping and latest_same:
        return {
            "applied": False,
            "trigger": trigger,
            "skipped_reason": "already_current",
            "mapping_version": fingerprints["mapping_version"],
            "policy_fingerprint": fingerprints["policy_fingerprint"],
            "records_fingerprint": fingerprints["records_fingerprint"],
            "evidence_count": build_stats["evidence_count"],
            "legacy_mapped_count": build_stats["legacy_mapped_count"],
            "contexts": build_stats["contexts"],
            "changed_count": 0,
            "changes": [],
            "idempotent": True,
        }
    if not changes and not needs_mapping and not force:
        return {
            "applied": False,
            "trigger": trigger,
            "skipped_reason": "no_metric_changes",
            "mapping_version": fingerprints["mapping_version"],
            "policy_fingerprint": fingerprints["policy_fingerprint"],
            "records_fingerprint": fingerprints["records_fingerprint"],
            "evidence_count": build_stats["evidence_count"],
            "legacy_mapped_count": build_stats["legacy_mapped_count"],
            "contexts": build_stats["contexts"],
            "changed_count": 0,
            "changes": [],
            "idempotent": True,
        }
    if changes:
        repo.save_progress(updated)
    for subtopic_id, records in evidence_by.items():
        repo.save_assessment_evidence(subtopic_id, records)
    applied_trigger = "initial_mapping" if (trigger == "migration" and not changes and latest_same is False and build_stats["legacy_mapped_count"] and not previous_runs) else trigger
    run_id = f"recomp-{uuid.uuid4().hex[:12]}"
    change_summaries = [
        {
            "subtopic_id": change["subtopic_id"],
            "changed_fields": change["changed_fields"],
            "before": change["before"],
            "after": change["after"],
            "evidence_count": change["evidence_count"],
            "contexts": change["contexts"],
        }
        for change in changes
    ]
    summary = {
        "mapping_only": not changes,
        "legacy_mapped": build_stats["legacy_mapped_count"],
        "contexts": build_stats["contexts"],
        "changed_subtopics": len(changes),
        "changed_fields": sorted({
            field for change in changes for field in change["changed_fields"]
        }),
        "before": {
            change["subtopic_id"]: change["before"] for change in changes
        },
        "after": {
            change["subtopic_id"]: change["after"] for change in changes
        },
    }
    run = {
        "run_id": run_id,
        "run_at": iso(now_utc()),
        "mapping_version": fingerprints["mapping_version"],
        "policy_fingerprint": fingerprints["policy_fingerprint"],
        "records_fingerprint": fingerprints["records_fingerprint"],
        "trigger": applied_trigger,
        "subtopic_count": build_stats["subtopics"],
        "evidence_count": build_stats["evidence_count"],
        "legacy_mapped_count": build_stats["legacy_mapped_count"],
        "changed_count": len(changes),
        "contexts": build_stats["contexts"],
        "changes": change_summaries,
        "summary": summary,
    }
    repo.save_assessment_recomputation(run)
    return {
        "applied": True,
        "run_id": run_id,
        "run_at": run["run_at"],
        "trigger": applied_trigger,
        "mapping_version": fingerprints["mapping_version"],
        "policy_fingerprint": fingerprints["policy_fingerprint"],
        "records_fingerprint": fingerprints["records_fingerprint"],
        "evidence_count": build_stats["evidence_count"],
        "legacy_mapped_count": build_stats["legacy_mapped_count"],
        "contexts": build_stats["contexts"],
        "changed_count": len(changes),
        "changes": change_summaries,
        "summary": summary,
        "audit_table": "assessment_recomputations",
        "populated_fields": sorted(
            {field for change in changes for field in change["changed_fields"]}
        ),
        "null_fields": [],
        "idempotent": False,
    }


def evidence_rows_for_subtopic(subtopic_id: str, records: list[dict]) -> list[dict]:
    rows = []
    for record in records:
        row = copy.deepcopy(record)
        row["subtopic_id"] = subtopic_id
        rows.append(row)
    return rows


def record_to_event_data(record: dict) -> dict:
    data = dict(record)
    data.pop("position", None)
    data.pop("legacy_mapped", None)
    data.pop("legacy_mapping", None)
    data.pop("raw_event_id", None)
    return data


def evaluate_record_for_assess(policy: dict, *, target: str, session: dict, entry: dict,
                               context: str | None, kind: str, hints: int,
                               independence: str | None, unseen_scenario: bool | None,
                               follow_up: str | None, teaching_timestamp: str | None,
                               teaching_session_id: str | None, timestamp: str,
                               prior_sessions: list[dict] | None = None) -> dict:
    """Resolve evidence context and flags for a new assessment."""

    cfg = evidence_policy(policy)
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {list(KINDS)}")
    if context is not None and context not in EVIDENCE_CONTEXTS:
        raise ValueError(f"context must be one of {list(EVIDENCE_CONTEXTS)}")
    if independence is not None and independence not in INDEPENDENCE_LEVELS:
        raise ValueError(f"independence must be one of {list(INDEPENDENCE_LEVELS)}")
    if follow_up is not None and follow_up not in FOLLOW_UP_STATES:
        raise ValueError(f"follow_up must be one of {list(FOLLOW_UP_STATES)}")
    if unseen_scenario not in (True, False, None):
        raise ValueError("unseen_scenario must be true, false, or None")
    resolved_independence = independence
    if resolved_independence is None:
        resolved_independence = "hinted" if hints > 0 else "independent"
    if hints > 0 and resolved_independence == "independent":
        raise ValueError("hints > 0 cannot be recorded as independent evidence")
    resolved_follow_up = follow_up or "not_assessed"
    # Automatic diagnostic classification for material that has not been taught.
    untaught = (
        session.get("mode") != "learn"
        and int(entry.get("study_sessions", 0) or 0) == 0
        and not entry.get("last_studied_at")
        and not any(
            isinstance(record, dict) and record.get("context") != "diagnostic"
            for record in (entry.get("history") or [])
        )
    )
    if context is None:
        if untaught:
            context = "diagnostic"
        elif session.get("mode") == "interview":
            context = "interview"
        elif session.get("mode") == "revise" and kind == "retention":
            context = "retention"
        else:
            context = "formative"
    elif untaught and context != "diagnostic":
        context = "diagnostic"
    # Resolve teaching provenance.
    teaching_source = "current_session"
    if teaching_timestamp is not None:
        parsed = parse_aware_time(teaching_timestamp)
        if parsed is None:
            raise ValueError("--taught-at must be an ISO-8601 timestamp with timezone")
        assessed = parse_time(timestamp)
        if assessed is not None and parsed > assessed:
            raise ValueError("teaching timestamp cannot be after the assessment timestamp")
        teaching_timestamp = iso(parsed)
        teaching_source = "explicit"
        if teaching_session_id is None:
            teaching_session_id = session["id"]
    if teaching_timestamp is None and teaching_session_id is not None:
        by_id = {item.get("id"): item for item in (prior_sessions or []) if isinstance(item, dict)}
        by_id[session.get("id")] = session
        chosen = by_id.get(teaching_session_id)
        if chosen is not None:
            teaching_timestamp = (
                chosen.get("ended_at") or chosen.get("closed_at") or chosen.get("started_at")
                or session.get("started_at") or timestamp
            )
            teaching_source = (
                "current_session" if teaching_session_id == session.get("id") else "prior_session"
            )
    if teaching_timestamp is None:
        prior_records = []
        for candidate in prior_sessions or []:
            if not isinstance(candidate, dict):
                continue
            if candidate.get("id") == session.get("id"):
                continue
            ended = candidate.get("ended_at") or candidate.get("closed_at") or candidate.get("started_at")
            if ended and ended <= timestamp:
                prior_records.append((ended, candidate.get("id")))
        if prior_records:
            prior_records.sort()
            teaching_timestamp, derived_session = prior_records[-1]
            teaching_source = "prior_session"
            teaching_session_id = teaching_session_id or derived_session
        elif entry.get("last_studied_at"):
            studied = parse_time(entry.get("last_studied_at"))
            started = parse_time(session.get("started_at"))
            if studied is not None and (started is None or studied < started):
                teaching_timestamp = entry.get("last_studied_at")
                teaching_source = "prior_session"
                if teaching_session_id is None:
                    prior_history_ids = [
                        record.get("session_id")
                        for record in entry.get("history") or []
                        if isinstance(record, dict)
                        and record.get("session_id")
                        and record.get("session_id") != session.get("id")
                    ]
                    teaching_session_id = prior_history_ids[-1] if prior_history_ids else "prior-study"
            else:
                teaching_timestamp = session.get("started_at") or timestamp
                teaching_source = "current_session"
                teaching_session_id = teaching_session_id or session.get("id")
        else:
            teaching_timestamp = session.get("started_at") or timestamp
            teaching_source = "current_session"
            teaching_session_id = teaching_session_id or session.get("id")
    if teaching_session_id is not None:
        if not isinstance(teaching_session_id, str) or not teaching_session_id.strip():
            raise ValueError("teaching_session_id must be a non-empty string")
    delayed = compute_delayed(
        policy,
        teaching_timestamp=teaching_timestamp,
        assessment_timestamp=timestamp,
        teaching_source=teaching_source,
        teaching_session_id=teaching_session_id,
        session_id=session.get("id"),
    )
    record = {
        "session_id": session.get("id"),
        "timestamp": timestamp,
        "score": None,
        "kind": kind,
        "hints": hints,
        "context": context,
        "independence": resolved_independence,
        "unseen_scenario": unseen_scenario,
        "follow_up": resolved_follow_up,
        "teaching_session_id": teaching_session_id,
        "teaching_timestamp": teaching_timestamp,
        "teaching_source": teaching_source,
        "session_mode": session.get("mode") or "learn",
        "delayed": bool(delayed),
    }
    record["retention_credit"] = bool(
        context == "retention"
        and cfg["contexts"].get(context, {}).get("retention_credit_eligible", False)
        and delayed
        and (not cfg["retention"].get("requires_independence", True) or resolved_independence == "independent")
        and hints == 0
    )
    return record
