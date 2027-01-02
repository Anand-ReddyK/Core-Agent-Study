"""Assessment evidence scoring, EWMA mastery, confidence, SRS scheduling, and milestones."""

from __future__ import annotations

from collections import Counter
import copy
from datetime import datetime, timedelta, timezone
import math
import sqlite3
from typing import Any
import uuid

from app.db import dump_json, load_json, parse_iso_utc, utc_now_iso
from app.domain.srs import DEFAULT_REVIEW_POLICY, review_interval

DEFAULT_TARGET_THRESHOLD = 2.0

EVIDENCE_CONTEXTS = (
    "diagnostic",
    "formative",
    "immediate_correction",
    "interview",
    "retention",
)
INDEPENDENCE_LEVELS = ("independent", "hinted", "assisted")
FOLLOW_UP_STATES = ("handled", "partial", "missed", "not_assessed")
KINDS = ("recall", "application", "retention")
EVIDENCE_MAPPING_VERSION = "legacy-evidence-v1"

DEFAULT_MODE_ALPHA: dict[str, float] = {
    "learn": 0.35,
    "revise": 0.35,
    "interview": 0.35,
    "study": 0.35,
}

DEFAULT_EVIDENCE_POLICY: dict[str, Any] = {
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


def _merge_defaults(defaults: Any, overrides: Any) -> Any:
    result = copy.deepcopy(defaults)
    if not isinstance(overrides, dict):
        return result
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _merge_defaults(result[key], value)
        else:
            result[key] = value
    return result


def threshold_for_subtopic(
    milestone: dict[str, Any] | None,
    subtopic_id: str,
    subtopic_tier: str,
    *,
    default: float = DEFAULT_TARGET_THRESHOLD,
) -> float:
    """Resolve the mastery target for a subtopic under a milestone definition."""
    if not milestone:
        return default
    sub_raw = milestone.get("subtopic_thresholds")
    sub_map = sub_raw if isinstance(sub_raw, dict) else {}
    tier_raw = milestone.get("tier_thresholds")
    tier_map = tier_raw if isinstance(tier_raw, dict) else {}
    if subtopic_id in sub_map:
        return float(sub_map[subtopic_id])
    if subtopic_tier in tier_map:
        return float(tier_map[subtopic_tier])
    if milestone.get("default_level") is not None:
        return float(milestone["default_level"])
    return default


_parse_time = parse_iso_utc


def _parse_aware_time(raw: str | None) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    return dt.astimezone(timezone.utc)


def _iso_utc(dt: datetime) -> str:
    aware = dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    return aware.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _load_full_policy(con: sqlite3.Connection) -> dict[str, Any]:
    policy: dict[str, Any] = {}
    rows = con.execute(
        "SELECT key, value_json FROM policy_config WHERE key IN ('evidence', 'review', 'mastery')"
    ).fetchall()
    for row in rows:
        parsed = load_json(row["value_json"], None)
        if isinstance(parsed, dict):
            policy[str(row["key"])] = parsed
    return policy


def evidence_policy(con_or_policy: sqlite3.Connection | dict[str, Any] | None) -> dict[str, Any]:
    """Return merged evidence policy from a SQLite connection, policy dict, or defaults."""
    if isinstance(con_or_policy, sqlite3.Connection):
        row = con_or_policy.execute(
            "SELECT value_json FROM policy_config WHERE key = 'evidence'"
        ).fetchone()
        raw_ev = load_json(row["value_json"], {}) if row is not None else {}
        policy_dict: dict[str, Any] = {"evidence": raw_ev if isinstance(raw_ev, dict) else {}}
    elif isinstance(con_or_policy, dict):
        if "evidence" in con_or_policy:
            policy_dict = con_or_policy
        else:
            policy_dict = {"evidence": con_or_policy}
    else:
        policy_dict = {}

    cfg = _merge_defaults(DEFAULT_EVIDENCE_POLICY, policy_dict.get("evidence", {}))
    contexts = cfg.setdefault("contexts", {})
    for name, defaults in DEFAULT_EVIDENCE_POLICY["contexts"].items():
        contexts[name] = _merge_defaults(defaults, contexts.get(name, {}))
    return cfg


def _review_policy(policy: dict[str, Any] | None) -> dict[str, Any]:
    raw = (policy or {}).get("review")
    if isinstance(raw, dict) and raw:
        return _merge_defaults(DEFAULT_REVIEW_POLICY, raw)
    return copy.deepcopy(DEFAULT_REVIEW_POLICY)


def _initial_review_interval(policy: dict[str, Any] | None) -> int:
    review = _review_policy(policy)
    fallback = DEFAULT_REVIEW_POLICY["initial_interval_days"]
    return max(1, int(round(float(review.get("initial_interval_days", fallback) or fallback))))


def record_quality(record: dict[str, Any], policy: dict[str, Any] | None) -> float:
    cfg = evidence_policy(policy)
    score = max(0.0, min(4.0, float(record.get("score", 0) or 0)))
    quality = score / 4.0
    hints = max(0, int(record.get("hints", 0) or 0))
    if hints:
        penalty = float(cfg["confidence"].get("hint_penalty", 0.25))
        quality /= 1.0 + penalty * hints
    return max(0.0, min(1.0, quality))


def confidence_qualified(record: dict[str, Any], policy: dict[str, Any] | None) -> bool:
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
    policy: dict[str, Any] | None,
    *,
    teaching_timestamp: str | None,
    assessment_timestamp: str | None,
    teaching_source: str | None,
    teaching_session_id: str | None,
    session_id: str | None,
) -> bool:
    cfg = evidence_policy(policy)
    taught = _parse_time(teaching_timestamp)
    assessed = _parse_time(assessment_timestamp)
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


def is_prepared_eligible(record: dict[str, Any], policy: dict[str, Any] | None) -> bool:
    cfg = evidence_policy(policy)
    prepared = cfg["prepared"]
    if record.get("context") not in prepared.get("required_contexts", []):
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


def _prepared_missing(record: dict[str, Any], policy: dict[str, Any] | None) -> list[str]:
    cfg = evidence_policy(policy)
    prepared = cfg["prepared"]
    missing: list[str] = []
    if record.get("context") not in prepared.get("required_contexts", []):
        missing.append("context in " + "/".join(prepared.get("required_contexts", [])))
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


def validate_record_fields(
    record: dict[str, Any],
    policy: dict[str, Any] | None,
    *,
    legacy_mapped: bool = False,
    label: str = "assessment",
    strict_prepared: bool = True,
) -> list[str]:
    errors: list[str] = []
    cfg = evidence_policy(policy)
    required_fields = (
        "context",
        "kind",
        "score",
        "hints",
        "concept",
        "concepts",
        "teaching_session_id",
        "teaching_timestamp",
        "independence",
        "unseen_scenario",
        "follow_up",
        "answer_summary",
        "evidence_id",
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
        not isinstance(concepts, list)
        or not concepts
        or any(not isinstance(item, str) or not item.strip() for item in concepts)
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
    teaching_timestamp = record.get("teaching_timestamp")
    if teaching_timestamp is not None:
        strict_time = _parse_aware_time(teaching_timestamp)
        if strict_time is None and not legacy_mapped:
            errors.append(f"{label}: teaching_timestamp must be an ISO-8601 timestamp with timezone")
        elif strict_time is None and _parse_time(teaching_timestamp) is None:
            errors.append(f"{label}: teaching_timestamp is not a valid timestamp")
    if record.get("timestamp") is not None and _parse_time(record.get("timestamp")) is None:
        errors.append(f"{label}: timestamp is not a valid timestamp")
    if (
        not legacy_mapped
        and teaching_timestamp
        and record.get("timestamp")
        and _parse_aware_time(teaching_timestamp) is not None
        and _parse_time(record.get("timestamp")) is not None
        and _parse_aware_time(teaching_timestamp) > _parse_time(record.get("timestamp"))  # type: ignore[operator]
    ):
        errors.append(f"{label}: teaching_timestamp cannot be after assessment timestamp")
    if record.get("score") is not None and not legacy_mapped:
        score_value = float(record.get("score") or 0)
        if strict_prepared:
            required = (
                context in cfg["prepared"].get("required_contexts", [])
                and score_value >= float(cfg["prepared"].get("minimum_score", 3))
                and record.get("kind") == cfg["prepared"].get("required_kind", "application")
            )
            if required and not is_prepared_eligible(record, policy):
                missing = ", ".join(_prepared_missing(record, policy)) or "prepared requirements"
                errors.append(
                    f"{label}: Prepared evidence at score {score_value:g} requires independent application, "
                    f"unseen scenario, and follow-up handling (missing: {missing})"
                )
        if record.get("prepared_eligible") and not is_prepared_eligible(record, policy):
            errors.append(f"{label}: prepared_eligible is true without the required evidence fields")
        if context == "diagnostic" and (record.get("prepared_eligible") or record.get("retention_credit")):
            errors.append(f"{label}: diagnostic evidence cannot carry mastery or retention credit")
        if record.get("retention_credit") and (
            context != "retention"
            or not record.get("delayed")
            or independence != "independent"
            or hints != 0
        ):
            errors.append(f"{label}: retention_credit requires delayed independent retention evidence")
    return errors


def recompute_entry_metrics(
    entry: dict[str, Any],
    records: list[dict[str, Any]],
    policy: dict[str, Any] | None,
    session_modes: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    """Compute mastery, confidence, and review metrics from ordered evidence records.

    Returns None when there is no non-diagnostic evidence (diagnostics never
    change mastery, confidence, or review scheduling).
    """
    cfg = evidence_policy(policy)
    contexts = cfg["contexts"]
    session_modes = session_modes or {}
    stale_records = [r for r in records if r.get("stale")]
    active_records = [r for r in records if not r.get("stale")]
    non_diagnostic = [r for r in active_records if r.get("context") != "diagnostic"]
    if not non_diagnostic and not stale_records:
        return None

    raw_mode_alpha = ((policy or {}).get("mastery") or {}).get("mode_alpha") or {}
    mode_alpha = {**DEFAULT_MODE_ALPHA, **raw_mode_alpha} if isinstance(raw_mode_alpha, dict) else DEFAULT_MODE_ALPHA
    same_session_decay = float(cfg.get("same_session_decay", 0.35))
    same_session_contexts = set(cfg.get("same_session_contexts", []))

    mastery = 0.0
    assessments = 0
    total_hints = 0
    lapses = 0
    dimensions: dict[str, dict[str, Any]] = {}
    prepared_evidence = 0
    retention_reviews = 0
    retention_streak = 0
    last_retention_at: str | None = None
    last_retention_score: float | None = None
    last_assessed_at: str | None = None
    last_score: float | None = None
    context_counts: Counter[str] = Counter()
    legacy_mapped_count = 0
    session_quality: dict[str, tuple[float, str]] = {}
    session_context_counts: Counter[tuple[str, str]] = Counter()

    for record in active_records:
        context = str(record.get("context") or "")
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
        session_id = str(record.get("session_id") or record.get("evidence_id") or "_unknown")
        mode = str(record.get("session_mode") or session_modes.get(session_id) or "learn")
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
                effective_alpha *= same_session_decay**prior
            updated = mastery + effective_alpha * (score - mastery)
        mastery = max(0.0, min(4.0, updated))

        bucket_key = "learning_check" if context in same_session_contexts else context
        session_context_counts[(session_id, bucket_key)] += 1

        if is_prepared_eligible(record, policy):
            prepared_evidence += 1
        if confidence_qualified(record, policy) and session_id not in session_quality:
            session_quality[session_id] = (
                record_quality(record, policy),
                str(record.get("timestamp") or ""),
            )
        if context == "retention" and qualified_retention:
            retention_reviews += 1
            if score >= 2:
                retention_streak += 1
            else:
                retention_streak = 0
            last_retention_at = record.get("timestamp")
            last_retention_score = score

        kind_key = str(record.get("kind") or "recall")
        dimension = dimensions.setdefault(kind_key, {"count": 0, "score": 0.0})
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
    days = {
        parsed.date().isoformat() if (parsed := _parse_time(ts)) else "unknown"
        for _quality, ts in session_quality.values()
    }
    days_count = len(days)
    mean_quality = (
        sum(quality for quality, _ts in session_quality.values()) / sessions_count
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

    next_review_at: str | None = None
    rev_policy = _review_policy(policy)
    if last_retention_at:
        interval = review_interval(float(last_retention_score or 0), retention_streak, policy=rev_policy)
        parsed = _parse_time(last_retention_at)
        if parsed is not None:
            next_review_at = _iso_utc(parsed + timedelta(days=interval))
    elif entry.get("study_sessions", 0) and entry.get("last_studied_at"):
        parsed = _parse_time(str(entry.get("last_studied_at")))
        if parsed is not None:
            next_review_at = _iso_utc(parsed + timedelta(days=_initial_review_interval(policy)))
    if not non_diagnostic and stale_records:
        next_review_at = entry.get("next_review_at")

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
    rounded_dimensions = {
        kind: {"count": int(val["count"]), "score": round(float(val["score"]), 4)}
        for kind, val in dimensions.items()
    }
    return {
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
        "dimensions": rounded_dimensions,
        "evidence_summary": summary,
        "stale_evidence_count": len(stale_records),
        "flagged_for_reevaluation": bool(stale_records),
    }


def _row_to_evidence_dict(row: sqlite3.Row) -> dict[str, Any]:
    data = load_json(row["data_json"], {})
    if not isinstance(data, dict):
        data = {}
    record: dict[str, Any] = {
        "evidence_id": str(row["evidence_id"]),
        "subject_id": str(row["subject_id"]),
        "subtopic_id": str(row["subtopic_id"]),
        "position": int(row["position"]),
        "session_id": row["session_id"],
        "timestamp": str(row["timestamp"]),
        "score": float(row["score"]),
        "kind": str(row["kind"]),
        "context": str(row["context"]),
        "concept": row["concept"],
        "concepts": load_json(row["concepts_json"], []),
        "teaching_session_id": row["teaching_session_id"],
        "teaching_timestamp": row["teaching_timestamp"],
        "teaching_source": row["teaching_source"],
        "independence": row["independence"],
        "unseen_scenario": (
            None if row["unseen_scenario"] is None else bool(row["unseen_scenario"])
        ),
        "follow_up": row["follow_up"],
        "hints": int(row["hints"]),
        "answer_summary": str(row["answer_summary"] or ""),
        "delayed": bool(row["delayed"]) if row["delayed"] is not None else False,
        "retention_credit": (
            bool(row["retention_credit"]) if row["retention_credit"] is not None else False
        ),
        "prepared_eligible": (
            bool(row["prepared_eligible"]) if row["prepared_eligible"] is not None else False
        ),
        "legacy_mapped": bool(row["legacy_mapped"]),
    }
    if data.get("stale"):
        record["stale"] = True
        for key in ("stale_by_correction", "stale_reason", "stale_at", "needs_reevaluation"):
            if key in data:
                record[key] = data[key]
    if data.get("session_mode"):
        record["session_mode"] = str(data["session_mode"])
    return record


def list_subject_evidence(
    con: sqlite3.Connection,
    subject_id: str,
    subtopic_id: str | None = None,
) -> list[dict[str, Any]]:
    """List assessment evidence rows for a subject (optionally filtered by subtopic)."""
    if subtopic_id is not None:
        rows = con.execute(
            """
            SELECT * FROM assessment_evidence
            WHERE subject_id = ? AND subtopic_id = ?
            ORDER BY position ASC, id ASC
            """,
            (subject_id, subtopic_id),
        ).fetchall()
    else:
        rows = con.execute(
            """
            SELECT * FROM assessment_evidence
            WHERE subject_id = ?
            ORDER BY subtopic_id ASC, position ASC, id ASC
            """,
            (subject_id,),
        ).fetchall()
    return [_row_to_evidence_dict(r) for r in rows]


def _progress_dict_from_row(row: sqlite3.Row | None, subject_id: str, subtopic_id: str) -> dict[str, Any]:
    if row is None:
        return {
            "subtopic_id": subtopic_id,
            "subject_id": subject_id,
            "mastery": 0.0,
            "confidence": 0.0,
            "study_sessions": 0,
            "assessments": 0,
            "last_studied_at": None,
            "last_assessed_at": None,
            "last_score": None,
            "next_review_at": None,
            "recall_streak": 0,
            "lapses": 0,
            "total_hints": 0,
            "prepared_evidence": 0,
            "retention_reviews": 0,
            "independent_sessions": 0,
            "independent_days": 0,
            "last_retention_at": None,
            "dimensions": {},
            "evidence_summary": {},
        }
    data = load_json(row["data_json"], {})
    if not isinstance(data, dict):
        data = {}
    return {
        "subtopic_id": str(row["subtopic_id"]),
        "subject_id": str(row["subject_id"]),
        "mastery": float(row["mastery"]),
        "confidence": float(row["confidence"]),
        "study_sessions": int(row["study_sessions"]),
        "assessments": int(row["assessments"]),
        "last_studied_at": row["last_studied_at"],
        "last_assessed_at": row["last_assessed_at"],
        "last_score": float(row["last_score"]) if row["last_score"] is not None else None,
        "next_review_at": row["next_review_at"],
        "recall_streak": int(row["recall_streak"]),
        "lapses": int(row["lapses"]),
        "total_hints": int(row["total_hints"]),
        "prepared_evidence": int(data.get("prepared_evidence", 0) or 0),
        "retention_reviews": int(data.get("retention_reviews", 0) or 0),
        "independent_sessions": int(data.get("independent_sessions", 0) or 0),
        "independent_days": int(data.get("independent_days", 0) or 0),
        "last_retention_at": data.get("last_retention_at"),
        "dimensions": load_json(row["dimensions_json"], {}),
        "evidence_summary": data.get("evidence_summary", {}),
    }


def _evaluate_milestones(con: sqlite3.Connection, subject_id: str) -> list[dict[str, Any]]:
    subj = con.execute(
        "SELECT milestones_json FROM subjects WHERE id = ?",
        (subject_id,),
    ).fetchone()
    if subj is None:
        return []
    raw_milestones = load_json(subj["milestones_json"], [])
    if not isinstance(raw_milestones, list) or not raw_milestones:
        return []

    sub_rows = con.execute(
        """
        SELECT s.id, s.tier,
               COALESCE(p.mastery, 0.0) AS mastery,
               COALESCE(p.archived, 0) AS archived,
               COALESCE(p.data_json, '{}') AS p_data_json
        FROM subtopics s
        LEFT JOIN progress_subtopics p ON p.subtopic_id = s.id
        WHERE s.subject_id = ?
        ORDER BY s.order_index ASC, s.id ASC
        """,
        (subject_id,),
    ).fetchall()
    active_subs = [r for r in sub_rows if not bool(r["archived"])]

    results: list[dict[str, Any]] = []
    for idx, mdef in enumerate(raw_milestones):
        if not isinstance(mdef, dict):
            continue
        mid = str(mdef.get("id") or "").strip()
        if not mid:
            continue
        label = str(mdef.get("label") or mid)
        default_level = (
            float(mdef["default_level"])
            if mdef.get("default_level") is not None
            else DEFAULT_TARGET_THRESHOLD
        )
        req_prepared = int(mdef.get("requires_prepared_evidence") or 0)

        met = 0
        total = 0
        for srow in active_subs:
            sid = str(srow["id"])
            tier = str(srow["tier"] or "core")
            target = threshold_for_subtopic(mdef, sid, tier)
            total += 1
            mastery = float(srow["mastery"])
            p_data = load_json(srow["p_data_json"], {})
            prepared_ev = int(p_data.get("prepared_evidence", 0) or 0) if isinstance(p_data, dict) else 0
            if mastery + 1e-9 >= target and (req_prepared <= 0 or prepared_ev >= req_prepared):
                met += 1

        passed = total > 0 and met == total
        results.append(
            {
                "id": mid,
                "label": label,
                "description": str(mdef.get("description") or ""),
                "position": int(mdef.get("order") if mdef.get("order") is not None else idx),
                "default_level": default_level,
                "requires_prepared_evidence": req_prepared if req_prepared > 0 else None,
                "met": met,
                "total": total,
                "passed": passed,
            }
        )
    return results


def get_subject_milestone_progress(con: sqlite3.Connection, subject_id: str) -> list[dict[str, Any]]:
    """Compute met/total subtopics and passed status per milestone in subjects.milestones_json."""
    return _evaluate_milestones(con, subject_id)


def _sync_milestones_table(con: sqlite3.Connection, subject_id: str, now_iso: str) -> list[dict[str, Any]]:
    evaluated = _evaluate_milestones(con, subject_id)
    for item in evaluated:
        last_result = "passed" if item["passed"] else f"{item['met']}/{item['total']}"
        data_json = dump_json(
            {
                "label": item["label"],
                "met": item["met"],
                "total": item["total"],
                "default_level": item["default_level"],
                "requires_prepared_evidence": item["requires_prepared_evidence"],
            }
        )
        con.execute(
            """
            INSERT INTO milestones (subject_id, milestone, position, passed, last_result, data_json, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(subject_id, milestone) DO UPDATE SET
                position = excluded.position,
                passed = excluded.passed,
                last_result = excluded.last_result,
                data_json = excluded.data_json,
                updated_at = excluded.updated_at
            """,
            (
                subject_id,
                item["id"],
                item["position"],
                1 if item["passed"] else 0,
                last_result,
                data_json,
                now_iso,
            ),
        )
    return evaluated


def _resolve_teaching_provenance(
    con: sqlite3.Connection,
    *,
    subject_id: str,
    subtopic_id: str,
    session_id: str | None,
    teaching_session_id: str | None,
    teaching_timestamp: str | None,
    assessment_timestamp: str,
) -> tuple[str | None, str, str]:
    if teaching_session_id is not None or teaching_timestamp is not None:
        source = "explicit" if teaching_timestamp is not None else "prior_session"
        if teaching_session_id is not None and session_id is not None and teaching_session_id == session_id:
            source = "current_session"
        return teaching_session_id, teaching_timestamp or assessment_timestamp, source

    # Find the most recent prior teaching session targeting this subtopic.
    assessed_dt = _parse_time(assessment_timestamp)
    rows = con.execute(
        """
        SELECT id, started_at, ended_at, closed_at, targets_json
        FROM sessions
        WHERE subject_id = ? AND id IS NOT ? AND mode IN ('learn', 'revise', 'study')
        """,
        (subject_id, session_id or ""),
    ).fetchall()
    candidates: list[tuple[datetime | None, str, str]] = []
    for row in rows:
        targets = load_json(row["targets_json"], [])
        if isinstance(targets, list) and subtopic_id in targets:
            ended = str(row["ended_at"] or row["closed_at"] or row["started_at"])
            ended_dt = _parse_time(ended)
            candidates.append((ended_dt, ended, str(row["id"])))
    candidates.sort(
        key=lambda item: (item[0] is not None, item[0] or datetime.min.replace(tzinfo=timezone.utc), item[1]),
        reverse=True,
    )
    for ended_dt, ended, cand_id in candidates:
        if (ended_dt is not None and assessed_dt is not None and ended_dt <= assessed_dt) or (
            (ended_dt is None or assessed_dt is None) and ended <= assessment_timestamp
        ):
            return cand_id, ended, "prior_session"

    if session_id:
        srow = con.execute(
            "SELECT started_at FROM sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
        if srow is not None:
            return session_id, str(srow["started_at"]), "current_session"

    return None, assessment_timestamp, "current_session"


def record_assessment_evidence(
    con: sqlite3.Connection,
    *,
    subject_id: str,
    subtopic_id: str,
    score: float,
    context: str = "interview",
    kind: str = "application",
    independence: str = "independent",
    unseen_scenario: bool | None = True,
    follow_up: str = "handled",
    hints: int = 0,
    concept: str | None = None,
    concepts: list[str] | None = None,
    answer_summary: str = "",
    session_id: str | None = None,
    teaching_session_id: str | None = None,
    teaching_timestamp: str | None = None,
    timestamp: str | None = None,
    in_transaction: bool = False,
) -> dict[str, Any]:
    """Validate, persist, and score one assessment_evidence record atomically."""
    sub_row = con.execute(
        "SELECT id, subject_id, title FROM subtopics WHERE id = ? AND subject_id = ?",
        (subtopic_id, subject_id),
    ).fetchone()
    if sub_row is None:
        raise ValueError(f"Subtopic '{subtopic_id}' not found in subject '{subject_id}'")

    full_policy = _load_full_policy(con)
    ev_cfg = evidence_policy(full_policy)
    now_iso = utc_now_iso()
    ts = timestamp or now_iso

    eff_concept = (concept or "").strip() or f"outcome:{subtopic_id}:mastery"
    if concepts is None:
        eff_concepts = [eff_concept]
    else:
        eff_concepts = [str(c).strip() for c in concepts if str(c).strip()] or [eff_concept]
        if eff_concept not in eff_concepts:
            eff_concepts.insert(0, eff_concept)

    eff_session_id = session_id or None
    session_mode: str | None = None
    if eff_session_id is not None:
        srow = con.execute("SELECT id, mode FROM sessions WHERE id = ?", (eff_session_id,)).fetchone()
        if srow is not None:
            session_mode = str(srow["mode"])
        else:
            eff_session_id = None

    eff_teaching_sid, eff_teaching_ts, teaching_source = _resolve_teaching_provenance(
        con,
        subject_id=subject_id,
        subtopic_id=subtopic_id,
        session_id=eff_session_id,
        teaching_session_id=teaching_session_id,
        teaching_timestamp=teaching_timestamp,
        assessment_timestamp=ts,
    )
    if eff_teaching_sid is not None:
        exists = con.execute("SELECT 1 FROM sessions WHERE id = ?", (eff_teaching_sid,)).fetchone()
        if exists is None:
            eff_teaching_sid = None

    delayed = compute_delayed(
        full_policy,
        teaching_timestamp=eff_teaching_ts,
        assessment_timestamp=ts,
        teaching_source=teaching_source,
        teaching_session_id=eff_teaching_sid,
        session_id=eff_session_id,
    )
    retention_credit = bool(
        context == "retention"
        and ev_cfg["contexts"].get(context, {}).get("retention_credit_eligible", False)
        and delayed
        and (not ev_cfg["retention"].get("requires_independence", True) or independence == "independent")
        and int(hints) == 0
    )
    evidence_id = f"ev-{uuid.uuid4().hex[:12]}"
    candidate = {
        "evidence_id": evidence_id,
        "context": context,
        "kind": kind,
        "score": float(score) if isinstance(score, (int, float)) and not isinstance(score, bool) else score,
        "hints": hints,
        "concept": eff_concept,
        "concepts": eff_concepts,
        "teaching_session_id": eff_teaching_sid,
        "teaching_timestamp": eff_teaching_ts,
        "timestamp": ts,
        "independence": independence,
        "unseen_scenario": unseen_scenario,
        "follow_up": follow_up,
        "answer_summary": answer_summary,
        "delayed": delayed,
        "retention_credit": retention_credit,
    }
    prepared_eligible = False if context == "diagnostic" else is_prepared_eligible(candidate, full_policy)
    candidate["prepared_eligible"] = prepared_eligible

    errors = validate_record_fields(candidate, full_policy, strict_prepared=False)
    if errors:
        raise ValueError("; ".join(errors))

    extra_data: dict[str, Any] = {}
    if session_mode:
        extra_data["session_mode"] = session_mode

    try:
        if not in_transaction:
            con.execute("BEGIN IMMEDIATE")
        pos_row = con.execute(
            "SELECT COALESCE(MAX(position), -1) + 1 AS next_pos FROM assessment_evidence WHERE subtopic_id = ?",
            (subtopic_id,),
        ).fetchone()
        next_pos = int(pos_row["next_pos"])

        con.execute(
            """
            INSERT INTO assessment_evidence (
                evidence_id, subject_id, subtopic_id, position, session_id, timestamp,
                score, kind, context, concept, concepts_json,
                teaching_session_id, teaching_timestamp, teaching_source,
                independence, unseen_scenario, follow_up, hints, answer_summary,
                delayed, retention_credit, prepared_eligible, legacy_mapped, data_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
            """,
            (
                evidence_id,
                subject_id,
                subtopic_id,
                next_pos,
                eff_session_id,
                ts,
                float(score),
                kind,
                context,
                eff_concept,
                dump_json(eff_concepts),
                eff_teaching_sid,
                eff_teaching_ts,
                teaching_source,
                independence,
                None if unseen_scenario is None else (1 if unseen_scenario else 0),
                follow_up,
                int(hints),
                answer_summary,
                1 if delayed else 0,
                1 if retention_credit else 0,
                1 if prepared_eligible else 0,
                dump_json(extra_data),
            ),
        )

        result = _recompute_assessment(con, subject_id, subtopic_id, evidence_id, full_policy, now_iso)
        if not in_transaction:
            con.commit()
        return result
    except Exception:
        if not in_transaction:
            con.rollback()
        raise


def revise_assessment_score(con: sqlite3.Connection, *, evidence: dict[str, Any], score: float) -> dict[str, Any]:
    """Supersede the effective score in its original chronological position."""
    if not 0 <= score <= 4:
        raise ValueError("Score must be within 0–4.")
    policy = _load_full_policy(con)
    prepared = is_prepared_eligible({**evidence, "score": score}, policy)
    con.execute(
        "UPDATE assessment_evidence SET score = ?, prepared_eligible = ? WHERE evidence_id = ? AND subject_id = ?",
        (score, int(prepared), evidence["evidence_id"], evidence["subject_id"]),
    )
    return _recompute_assessment(
        con, evidence["subject_id"], evidence["subtopic_id"], evidence["evidence_id"], policy, utc_now_iso(),
    )


def _recompute_assessment(
    con: sqlite3.Connection, subject_id: str, subtopic_id: str, evidence_id: str,
    full_policy: dict[str, Any], now_iso: str,
) -> dict[str, Any]:
    # Recompute progress strictly from effective evidence in its original order.
    all_rows = con.execute(
        """
        SELECT * FROM assessment_evidence
        WHERE subject_id = ? AND subtopic_id = ?
        ORDER BY position ASC, id ASC
        """,
        (subject_id, subtopic_id),
    ).fetchall()
    all_records = [_row_to_evidence_dict(r) for r in all_rows]
    existing_prog = con.execute(
        "SELECT * FROM progress_subtopics WHERE subtopic_id = ?",
        (subtopic_id,),
    ).fetchone()
    entry_base = _progress_dict_from_row(existing_prog, subject_id, subtopic_id)

    session_ids = {r["session_id"] for r in all_records if r.get("session_id")}
    session_modes: dict[str, str] = {}
    if session_ids:
        placeholders = ",".join("?" for _ in session_ids)
        s_rows = con.execute(
            f"SELECT id, mode FROM sessions WHERE id IN ({placeholders})",
            list(session_ids),
        ).fetchall()
        session_modes = {str(r["id"]): str(r["mode"]) for r in s_rows}

    metrics = recompute_entry_metrics(entry_base, all_records, full_policy, session_modes=session_modes)
    if metrics is not None:
        existing_data = load_json(existing_prog["data_json"], {}) if existing_prog is not None else {}
        if not isinstance(existing_data, dict):
            existing_data = {}
        merged_data = {
            **existing_data,
            "prepared_evidence": metrics["prepared_evidence"],
            "retention_reviews": metrics["retention_reviews"],
            "independent_sessions": metrics["independent_sessions"],
            "independent_days": metrics["independent_days"],
            "last_retention_at": metrics["last_retention_at"],
            "evidence_summary": metrics["evidence_summary"],
            "stale_evidence_count": metrics["stale_evidence_count"],
            "flagged_for_reevaluation": metrics["flagged_for_reevaluation"],
        }
        con.execute(
            """
            INSERT INTO progress_subtopics (
                subtopic_id, subject_id, mastery, confidence,
                study_sessions, assessments, last_studied_at, last_assessed_at,
                last_score, next_review_at, recall_streak, lapses, total_hints,
                archived, dimensions_json, data_json, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(subtopic_id) DO UPDATE SET
                mastery = excluded.mastery,
                confidence = excluded.confidence,
                assessments = excluded.assessments,
                last_assessed_at = excluded.last_assessed_at,
                last_score = excluded.last_score,
                next_review_at = excluded.next_review_at,
                recall_streak = excluded.recall_streak,
                lapses = excluded.lapses,
                total_hints = excluded.total_hints,
                dimensions_json = excluded.dimensions_json,
                data_json = excluded.data_json,
                updated_at = excluded.updated_at
            """,
            (
                subtopic_id,
                subject_id,
                metrics["mastery"],
                metrics["confidence"],
                entry_base["study_sessions"],
                metrics["assessments"],
                entry_base["last_studied_at"],
                metrics["last_assessed_at"],
                metrics["last_score"],
                metrics["next_review_at"],
                metrics["recall_streak"],
                metrics["lapses"],
                metrics["total_hints"],
                int(existing_prog["archived"]) if existing_prog is not None else 0,
                dump_json(metrics["dimensions"]),
                dump_json(merged_data),
                now_iso,
            ),
        )
        milestone_status = _sync_milestones_table(con, subject_id, now_iso)
    else:
        milestone_status = _evaluate_milestones(con, subject_id)

    updated_prog_row = con.execute(
        "SELECT * FROM progress_subtopics WHERE subtopic_id = ?",
        (subtopic_id,),
    ).fetchone()
    inserted_row = con.execute(
        "SELECT * FROM assessment_evidence WHERE evidence_id = ?",
        (evidence_id,),
    ).fetchone()

    return {
        "evidence": _row_to_evidence_dict(inserted_row),
        "progress": _progress_dict_from_row(updated_prog_row, subject_id, subtopic_id),
        "milestones": milestone_status,
    }
