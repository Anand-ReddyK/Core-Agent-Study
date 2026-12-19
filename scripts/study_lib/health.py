"""Project-health event taxonomy, validation, backfill, and maintainer view.

Project-health events are operational/maintainer-facing diagnostics. They are
appended to the shared ``events`` table with structured, validated metadata and
must never modify learner mastery, confidence, scheduling, scores, or progress.
"""

from __future__ import annotations

import html
import json
import uuid
from collections import Counter, defaultdict
from pathlib import Path

from .common import atomic_text, iso, now_utc

HEALTH_SCHEMA_VERSION = 1
HEALTH_EVENT_TYPE_ORDER = (
    "technical_correction",
    "claim_or_content_rejected",
    "prerequisite_repair",
    "learner_overload",
    "scope_preview",
    "assessment_override",
    "session_overrun",
    "tool_failure",
    "verification_failure",
)
HEALTH_EVENT_TYPES = set(HEALTH_EVENT_TYPE_ORDER)
PACING_HEALTH_TYPES = {"prerequisite_repair", "learner_overload", "session_overrun"}
HEALTH_SEVERITIES = ("info", "low", "medium", "high")
HEALTH_STATUS_BY_TYPE = {
    "technical_correction": {"recorded", "resolved"},
    "claim_or_content_rejected": {"quarantined", "rejected", "resolved"},
    "prerequisite_repair": {"recorded", "resolved"},
    "learner_overload": {"open", "resolved"},
    "scope_preview": {"recorded", "resolved"},
    "assessment_override": {"recorded", "resolved"},
    "session_overrun": {"open", "resolved"},
    "tool_failure": {"failed", "resolved"},
    "verification_failure": {"failed", "rejected", "resolved"},
}
HEALTH_LINK_KEYS = (
    "sessions", "targets", "subjects", "content_ids", "verification_ids",
    "finding_ids", "correction_ids", "pack_ids", "source_ids", "artifacts",
    "event_ids",
)
HEALTH_DEFAULT_POLICY = {
    "schema_version": 1,
    "retention": "indefinite",
    "auto_delete": False,
    "project_health_path": "artifacts/project-health.html",
    "generated_data_path": "artifacts/project-health-data.js",
    "recent_events_limit": 100,
}
MAX_HEALTH_MESSAGE_CHARS = 500
MAX_HEALTH_STRING_CHARS = 1000
FORBIDDEN_HEALTH_KEY_FRAGMENTS = (
    "answer", "transcript", "raw_text", "secret", "password", "passwd",
    "api_key", "token", "excerpt",
)
HEALTH_RETENTION_NOTE = (
    "Operational/project-health event history is retained in authoritative SQLite "
    "indefinitely by default with no automatic deletion; records store structured "
    "metadata/identifiers/short summaries only (no raw learner answers, transcripts, "
    "secrets, or large source excerpts)."
)
HEALTH_PRIVACY_NOTE = (
    "Maintainer-facing operational diagnostics only. Health metrics never modify "
    "learner mastery, confidence, review scheduling, scores, or assessment counts, "
    "and tool/agent failures are never framed as learner weaknesses."
)


def health_policy(policy: dict | None) -> dict:
    raw = (policy or {}).get("health") if isinstance(policy, dict) else None
    merged = dict(HEALTH_DEFAULT_POLICY)
    if isinstance(raw, dict):
        merged.update(raw)
    return merged


def validate_policy_health(policy: dict | None) -> list[str]:
    errors: list[str] = []
    raw = (policy or {}).get("health") if isinstance(policy, dict) else None
    if not isinstance(raw, dict):
        return ["policy.health must be an object with retention/view settings"]
    if raw.get("schema_version") != 1:
        errors.append("policy.health.schema_version must be 1")
    if raw.get("retention") != "indefinite":
        errors.append("policy.health.retention must be 'indefinite' (no automatic deletion)")
    if raw.get("auto_delete") is not False:
        errors.append("policy.health.auto_delete must be false (no silent deletion/purge)")
    for key, suffix in (("project_health_path", ".html"), ("generated_data_path", ".js")):
        value = raw.get(key)
        if not isinstance(value, str) or not value.strip():
            errors.append(f"policy.health.{key} must be a non-empty relative path")
        elif Path(value).is_absolute() or ".." in Path(value).parts or not value.endswith(suffix):
            errors.append(f"policy.health.{key} must be a safe relative {suffix} path")
    limit = raw.get("recent_events_limit")
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        errors.append("policy.health.recent_events_limit must be a positive integer")
    return errors


def _norm_links(links: dict | None) -> dict:
    normalized = {}
    source = links if isinstance(links, dict) else {}
    for key in HEALTH_LINK_KEYS:
        values = source.get(key) or []
        if isinstance(values, str):
            values = [values]
        seen = []
        for value in values:
            text = str(value).strip()
            if text and text not in seen:
                seen.append(text)
        normalized[key] = seen
    return normalized


def health_data(event_type: str, *, severity: str, status: str, origin: str,
                dedupe_key: str, links: dict | None = None, **extra) -> dict:
    """Build a canonical project-health event data object."""

    data = {
        "schema_version": HEALTH_SCHEMA_VERSION,
        "health_event": True,
        "severity": severity,
        "status": status,
        "origin": origin,
        "dedupe_key": dedupe_key,
        "links": _norm_links(links),
    }
    data.update(extra)
    return data


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _nonempty_str(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _string_list(value, *, allow_empty=True) -> bool:
    if not isinstance(value, list):
        return False
    if any(not isinstance(item, str) or not item.strip() for item in value):
        return False
    return bool(value) or allow_empty


def _forbidden_keys(value, path="data"):
    found = []
    if isinstance(value, dict):
        for key, item in value.items():
            lowered = str(key).casefold()
            if any(fragment in lowered for fragment in FORBIDDEN_HEALTH_KEY_FRAGMENTS):
                found.append(f"{path}.{key}")
            found.extend(_forbidden_keys(item, f"{path}.{key}"))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            found.extend(_forbidden_keys(item, f"{path}[{index}]"))
    elif isinstance(value, str) and len(value) > MAX_HEALTH_STRING_CHARS:
        found.append(f"{path} exceeds {MAX_HEALTH_STRING_CHARS} characters")
    return found


def validate_health_event_schema(event: dict) -> list[str]:
    """Validate one canonical health event's schema. Returns error strings."""

    errors: list[str] = []
    event_type = event.get("type")
    if event_type not in HEALTH_EVENT_TYPES:
        return []
    message = event.get("message")
    if not _nonempty_str(message):
        errors.append("health event requires a non-empty message")
    elif len(message) > MAX_HEALTH_MESSAGE_CHARS:
        errors.append(f"health event message exceeds {MAX_HEALTH_MESSAGE_CHARS} characters")
    if not isinstance(event.get("targets", []), list) or not isinstance(event.get("subjects", []), list):
        errors.append("health event targets/subjects must be lists")
    data = event.get("data")
    if not isinstance(data, dict):
        return errors + ["health event data must be an object"]
    if data.get("schema_version") != HEALTH_SCHEMA_VERSION:
        errors.append(f"health event data.schema_version must be {HEALTH_SCHEMA_VERSION}")
    legacy_pacing = event_type in PACING_HEALTH_TYPES and "health_event" not in data
    if legacy_pacing:
        # Historical #6 pacing events predate the health envelope; validate their
        # type-specific fields below and validate the envelope only when present.
        pass
    else:
        if data.get("health_event") is not True:
            errors.append("health event data.health_event must be true")
        severity = data.get("severity")
        if severity not in HEALTH_SEVERITIES:
            errors.append(f"health event severity must be one of {list(HEALTH_SEVERITIES)}")
        status = data.get("status")
        if status not in HEALTH_STATUS_BY_TYPE[event_type]:
            errors.append(
                f"health event status for {event_type} must be one of "
                f"{sorted(HEALTH_STATUS_BY_TYPE[event_type])}"
            )
        if not _nonempty_str(data.get("origin")):
            errors.append("health event data.origin must be a non-empty string")
        if not _nonempty_str(data.get("dedupe_key")):
            errors.append("health event data.dedupe_key must be a non-empty string")
        links = data.get("links")
        if not isinstance(links, dict):
            errors.append("health event data.links must be an object")
        else:
            unknown = sorted(set(links) - set(HEALTH_LINK_KEYS))
            if unknown:
                errors.append(f"health event data.links has unknown key(s): {', '.join(unknown)}")
            for key in HEALTH_LINK_KEYS:
                if key in links and not _string_list(links.get(key)):
                    errors.append(f"health event data.links.{key} must be a list of non-empty strings")

    links = data.get("links") if isinstance(data.get("links"), dict) else {}

    def link_list(name: str) -> list[str]:
        value = links.get(name)
        if isinstance(value, list):
            return [str(item) for item in value if str(item).strip()]
        return []

    if event_type == "technical_correction":
        if not _nonempty_str(data.get("correction_id")):
            errors.append("technical_correction requires correction_id")
        elif data["correction_id"] not in link_list("correction_ids"):
            errors.append("technical_correction links.correction_ids must include correction_id")
        if not _nonempty_str(data.get("reason")):
            errors.append("technical_correction requires a non-empty reason")
        if not _nonempty_str(data.get("actor")):
            errors.append("technical_correction requires a non-empty actor")
    elif event_type == "claim_or_content_rejected":
        if not _nonempty_str(data.get("reason")):
            errors.append("claim_or_content_rejected requires a non-empty reason")
        if not any(link_list(name) for name in ("content_ids", "verification_ids", "finding_ids")):
            errors.append(
                "claim_or_content_rejected requires content_ids, verification_ids, or finding_ids links"
            )
    elif event_type == "prerequisite_repair":
        repair_type = data.get("repair_type")
        if repair_type not in {"prerequisite", "overload"}:
            errors.append("prerequisite_repair requires repair_type 'prerequisite' or 'overload'")
        target = data.get("target")
        if not _nonempty_str(target):
            errors.append("prerequisite_repair requires target")
        elif "targets" in links and target not in link_list("targets"):
            errors.append("prerequisite_repair links.targets must include target")
        if repair_type == "prerequisite":
            if not _nonempty_str(data.get("prerequisite")):
                errors.append("prerequisite_repair prerequisite repair requires prerequisite")
            if not _is_number(data.get("minutes")) or float(data.get("minutes")) <= 0:
                errors.append("prerequisite_repair prerequisite repair requires positive minutes")
        elif repair_type == "overload":
            if not _nonempty_str(data.get("concept")):
                errors.append("prerequisite_repair overload repair requires concept")
            minutes = data.get("minutes")
            if minutes is not None and (not _is_number(minutes) or float(minutes) <= 0):
                errors.append("prerequisite_repair overload minutes must be positive when provided")
    elif event_type == "learner_overload":
        if not _nonempty_str(data.get("concept")):
            errors.append("learner_overload requires concept")
        if not _nonempty_str(data.get("reason")):
            errors.append("learner_overload requires a non-empty reason")
        target = data.get("target")
        if not _nonempty_str(target):
            errors.append("learner_overload requires target")
        elif "targets" in links and target not in link_list("targets"):
            errors.append("learner_overload links.targets must include target")
    elif event_type == "scope_preview":
        if not _nonempty_str(data.get("concept")):
            errors.append("scope_preview requires concept")
        if not _nonempty_str(data.get("target")):
            errors.append("scope_preview requires target")
        if data.get("preview") is not True:
            errors.append("scope_preview requires preview: true")
        assessment_event_id = data.get("assessment_event_id")
        if not _nonempty_str(assessment_event_id):
            errors.append("scope_preview requires assessment_event_id")
        elif "event_ids" in links and assessment_event_id not in link_list("event_ids"):
            errors.append("scope_preview links.event_ids must include assessment_event_id")
        if "sessions" in links and not link_list("sessions") and event.get("session_id") is None:
            errors.append("scope_preview requires a session link or session_id")
    elif event_type == "assessment_override":
        if not _nonempty_str(data.get("maintainer")):
            errors.append("assessment_override requires maintainer identity")
        if not _nonempty_str(data.get("reason")):
            errors.append("assessment_override requires a non-empty reason")
        if not _nonempty_str(data.get("override_intent")):
            errors.append("assessment_override requires override_intent")
        if "links" in data:
            if not link_list("sessions"):
                errors.append("assessment_override requires links.sessions")
            if not link_list("verification_ids"):
                errors.append("assessment_override requires links.verification_ids")
    elif event_type == "session_overrun":
        if data.get("threshold") not in {"checkpoint", "hard_limit"}:
            errors.append("session_overrun threshold must be 'checkpoint' or 'hard_limit'")
        for field in ("engaged_seconds", "limit_seconds", "over_seconds"):
            if not _is_number(data.get(field)) or float(data.get(field)) < 0:
                errors.append(f"session_overrun requires non-negative numeric {field}")
        if not _nonempty_str(data.get("source")):
            errors.append("session_overrun requires source")
        if not _nonempty_str(data.get("violation_key")):
            errors.append("session_overrun requires violation_key")
        if "health_event" in data and not link_list("sessions") and event.get("session_id") is None:
            errors.append("session_overrun requires a session link or session_id")
    elif event_type == "tool_failure":
        if not _nonempty_str(data.get("tool")):
            errors.append("tool_failure requires tool")
        if not _nonempty_str(data.get("reason")):
            errors.append("tool_failure requires a non-empty reason")
        if "health_event" in data:
            if not any(link_list(name) for name in ("artifacts", "content_ids", "sessions", "event_ids", "targets")):
                errors.append(
                    "tool_failure requires at least one artifact/content/session/event/target link"
                )
    elif event_type == "verification_failure":
        if not _nonempty_str(data.get("verification_id")):
            errors.append("verification_failure requires verification_id")
        elif data["verification_id"] not in link_list("verification_ids"):
            errors.append("verification_failure links.verification_ids must include verification_id")
        if data.get("status") not in {"failed", "rejected", "resolved"}:
            errors.append("verification_failure status must be 'failed', 'rejected', or 'resolved'")
        if not _nonempty_str(data.get("verification_status")):
            errors.append("verification_failure requires verification_status")
        if not link_list("sessions"):
            errors.append("verification_failure requires links.sessions")

    if not legacy_pacing:
        forbidden = _forbidden_keys(data)
        for item in forbidden[:5]:
            errors.append(f"health event data may not store raw/large content ({item})")
    return errors


def validate_health_event_links(event: dict, repo, *, targets: set[str] | None = None,
                                subjects: set[str] | None = None,
                                tolerate_missing: set[str] | frozenset[str] | None = None) -> list[str]:
    """Validate referenced link IDs against authoritative records.

    ``tolerate_missing`` names link keys whose targets are DB-only audit tables
    (for example verification runs/findings/corrections) that legacy JSON
    exports do not preserve after a rollback. All other link references are
    always checked, including on historical/backfilled events.
    """

    tolerate = set(tolerate_missing or ())
    errors: list[str] = []
    data = event.get("data") or {}
    links = data.get("links") if isinstance(data.get("links"), dict) else {}
    for session_id in links.get("sessions") or []:
        if repo.get_session(session_id) is None:
            errors.append(f"links.sessions references unknown session {session_id!r}")
    if targets is not None:
        for target in links.get("targets") or []:
            if target not in targets:
                errors.append(f"links.targets references unknown target {target!r}")
        for target in event.get("targets") or []:
            if target not in targets:
                errors.append(f"event targets reference unknown target {target!r}")
    if subjects is not None:
        for subject in links.get("subjects") or []:
            if subject not in subjects:
                errors.append(f"links.subjects references unknown subject {subject!r}")
    for content_id in links.get("content_ids") or []:
        if "content_ids" not in tolerate and repo.get_content_item(content_id) is None:
            errors.append(f"links.content_ids references unknown content {content_id!r}")
    for verification_id in links.get("verification_ids") or []:
        if "verification_ids" not in tolerate and repo.get_verification_run(verification_id) is None:
            errors.append(f"links.verification_ids references unknown verification run {verification_id!r}")
    for finding_id in links.get("finding_ids") or []:
        if "finding_ids" not in tolerate and repo.get_finding(finding_id) is None:
            errors.append(f"links.finding_ids references unknown finding {finding_id!r}")
    for correction_id in links.get("correction_ids") or []:
        if "correction_ids" not in tolerate and repo.get_correction(correction_id) is None:
            errors.append(f"links.correction_ids references unknown correction {correction_id!r}")
    for pack_id in links.get("pack_ids") or []:
        if "pack_ids" not in tolerate and repo.get_knowledge_pack(pack_id) is None:
            errors.append(f"links.pack_ids references unknown knowledge pack {pack_id!r}")
    for source_id in links.get("source_ids") or []:
        if "source_ids" not in tolerate and repo.get_source(source_id) is None:
            errors.append(f"links.source_ids references unknown source {source_id!r}")
    for event_id in links.get("event_ids") or []:
        if "event_ids" not in tolerate and repo.get_event(event_id) is None:
            errors.append(f"links.event_ids references unknown event {event_id!r}")
    return errors


def _curriculum_maps(curriculum: dict | None) -> tuple[dict, dict, dict, set, set]:
    target_subject: dict[str, str] = {}
    target_topic: dict[str, str] = {}
    subject_titles: dict[str, str] = {}
    for subject in (curriculum or {}).get("subjects", []):
        subject_id = subject.get("id")
        subject_titles[subject_id] = subject.get("title") or subject_id
        for topic in subject.get("topics", []):
            for subtopic in topic.get("subtopics", []):
                target_subject[subtopic["id"]] = subject_id
                target_topic[subtopic["id"]] = topic.get("id")
    return target_subject, target_topic, subject_titles, set(target_subject), set(subject_titles)


def _sort_counts(counter: Counter) -> dict:
    return {
        key: int(value)
        for key, value in sorted(counter.items(), key=lambda item: (-item[1], str(item[0])))
    }


def build_health_payload(repo, curriculum: dict | None, policy: dict | None) -> dict:
    """Build the deterministic maintainer-facing project-health payload."""

    policy_cfg = health_policy(policy)
    target_subject, target_topic, subject_titles, target_ids, subject_ids = _curriculum_maps(curriculum)
    events = repo.list_events()
    health_events = [event for event in events if event.get("type") in HEALTH_EVENT_TYPES]
    content_items = repo.list_content_items()
    verification_runs = repo.list_verification_runs()
    findings = repo.list_findings()
    sessions = repo.list_sessions()
    packs = repo.list_knowledge_packs()
    sources = repo.list_sources()
    blocking_severities = set(
        ((policy or {}).get("verification") or {}).get("blocking_severities") or ["high"]
    )

    by_type = {event_type: 0 for event_type in HEALTH_EVENT_TYPE_ORDER}
    by_severity = {severity: 0 for severity in HEALTH_SEVERITIES}
    by_status: Counter = Counter()
    target_counts: Counter = Counter()
    topic_counts: Counter = Counter()
    subject_counts: Counter = Counter()
    correction_targets: dict[str, list[str]] = defaultdict(list)
    correction_contents: dict[str, list[str]] = defaultdict(list)
    correction_sources: dict[str, list[str]] = defaultdict(list)
    correction_ids_by_key: dict[str, set[str]] = defaultdict(set)
    correction_events_by_key: dict[str, set[str]] = defaultdict(set)

    linked_sessions: Counter = Counter()
    linked_packs: Counter = Counter()
    linked_sources: Counter = Counter()
    linked_artifacts: Counter = Counter()
    linked_content_ids: set[str] = set()
    linked_corrections: set[str] = set()
    linked_verifications: set[str] = set()

    for event in health_events:
        event_type = event["type"]
        data = event.get("data") or {}
        by_type[event_type] += 1
        severity = data.get("severity")
        if severity in by_severity:
            by_severity[severity] += 1
        status = data.get("status")
        if status:
            by_status[str(status)] += 1
        links = data.get("links") if isinstance(data.get("links"), dict) else {}
        event_targets = set(event.get("targets") or []) | set(links.get("targets") or [])
        event_subjects = set(event.get("subjects") or []) | set(links.get("subjects") or [])
        mapped_subjects = {
            target_subject[target] for target in event_targets if target in target_subject
        }
        for target in event_targets:
            target_counts[target] += 1
            if target in target_topic:
                topic_counts[target_topic[target]] += 1
        for subject in event_subjects | mapped_subjects:
            if subject in subject_ids:
                subject_counts[subject] += 1
        for session_id in set(links.get("sessions") or []) | (
            {event["session_id"]} if event.get("session_id") else set()
        ):
            linked_sessions[session_id] += 1
        for pack_id in links.get("pack_ids") or []:
            linked_packs[pack_id] += 1
        for source_id in links.get("source_ids") or []:
            linked_sources[source_id] += 1
        for artifact in links.get("artifacts") or []:
            linked_artifacts[artifact] += 1
        linked_content_ids.update(links.get("content_ids") or [])
        linked_corrections.update(links.get("correction_ids") or [])
        linked_verifications.update(links.get("verification_ids") or [])
        if event_type == "technical_correction":
            correction_id = data.get("correction_id")
            event_id = event["event_id"]
            for target in event_targets:
                correction_targets[target].append(event_id)
                correction_ids_by_key[("target", target)].add(str(correction_id))
                correction_events_by_key[("target", target)].add(event_id)
            for content_id in links.get("content_ids") or []:
                correction_contents[content_id].append(event_id)
                correction_ids_by_key[("content", content_id)].add(str(correction_id))
                correction_events_by_key[("content", content_id)].add(event_id)
            for source_id in links.get("source_ids") or []:
                correction_sources[source_id].append(event_id)
                correction_ids_by_key[("source", source_id)].add(str(correction_id))
                correction_events_by_key[("source", source_id)].add(event_id)

    repeated = []
    for kind, buckets in (
        ("target", correction_targets), ("content", correction_contents),
        ("source", correction_sources),
    ):
        for identifier, event_ids in buckets.items():
            if len(event_ids) > 1:
                repeated.append({
                    "kind": kind,
                    "id": identifier,
                    "count": len(event_ids),
                    "correction_ids": sorted(correction_ids_by_key[(kind, identifier)]),
                    "event_ids": sorted(correction_events_by_key[(kind, identifier)]),
                })
    repeated.sort(key=lambda item: (-item["count"], item["kind"], item["id"]))

    quarantined_items = [item for item in content_items if item.get("status") == "quarantined"]
    quarantined_by_type = Counter(item.get("content_type") for item in quarantined_items)
    quarantined_by_target = Counter(item.get("target") for item in quarantined_items)
    quarantined_legacy = sum(1 for item in quarantined_items if item.get("legacy"))
    quarantined = {
        "total": len(quarantined_items),
        "legacy": quarantined_legacy,
        "non_legacy": len(quarantined_items) - quarantined_legacy,
        "by_type": _sort_counts(quarantined_by_type),
        "by_target": _sort_counts(quarantined_by_target),
    }

    open_findings = [item for item in findings if item.get("status") == "open"]
    open_by_severity = Counter(item.get("severity") for item in open_findings)
    high_findings = [
        {
            "finding_id": item.get("finding_id"),
            "session_id": item.get("session_id"),
            "verification_id": item.get("verification_id"),
            "severity": item.get("severity"),
            "summary": item.get("summary"),
            "affected_artifacts": list(item.get("affected_artifacts") or []),
            "reviewer": item.get("reviewer"),
            "created_at": item.get("created_at"),
            "updated_at": item.get("updated_at"),
        }
        for item in open_findings
        if item.get("severity") in blocking_severities
    ]
    high_findings.sort(key=lambda item: (item.get("created_at") or "", item.get("finding_id") or ""))
    unresolved_high = {
        "count": len(high_findings),
        "prominent": True,
        "blocking_severities": sorted(blocking_severities),
        "finding_ids": [item["finding_id"] for item in high_findings],
        "session_ids": sorted({item["session_id"] for item in high_findings if item.get("session_id")}),
        "findings": high_findings,
    }

    run_status_counts: Counter = Counter(item.get("status") for item in verification_runs)
    verification_failure_events = by_type["verification_failure"]
    open_findings_by_severity = {
        severity: int(open_by_severity.get(severity, 0))
        for severity in ("high", "medium", "low", "info")
    }
    verification = {
        "total_runs": len(verification_runs),
        "by_status": _sort_counts(run_status_counts),
        "verified_runs": int(run_status_counts.get("verified", 0)),
        "failed_runs": int(run_status_counts.get("failed", 0))
        + int(run_status_counts.get("automated_failed", 0)),
        "rejected_runs": int(run_status_counts.get("rejected", 0)),
        "pending_runs": int(run_status_counts.get("pending_review", 0)),
        "overridden_runs": int(run_status_counts.get("overridden", 0)),
        "open_findings_total": len(open_findings),
        "open_findings_by_severity": open_findings_by_severity,
        "unresolved_high_finding_count": len(high_findings),
        "verification_failure_events": verification_failure_events,
    }

    artifact_items = [item for item in content_items if item.get("content_type") == "artifact"]
    artifact_status_counts = {status: 0 for status in ("passed", "failed", "skipped", "not_run", "missing")}
    for item in artifact_items:
        evidence = (item.get("data") or {}).get("test_evidence")
        status = evidence.get("status") if isinstance(evidence, dict) else None
        artifact_status_counts[status if status in artifact_status_counts else "missing"] += 1
    completed_failure_runs = (
        int(run_status_counts.get("failed", 0))
        + int(run_status_counts.get("automated_failed", 0))
        + int(run_status_counts.get("rejected", 0))
    )
    artifact_total = len(artifact_items)
    verification_total = len(verification_runs)
    tool_failure_events = by_type["tool_failure"]
    agent_tool_reliability = {
        "definitions": {
            "tool_failure_events": "Canonical tool_failure health events (failed artifact test evidence or validated operational tool failure writers).",
            "artifact_test_failure_rate": "Artifacts with failed test evidence / all recorded artifacts (missing evidence counted in denominator).",
            "verification_failure_rate": "Verification runs with failed/automated_failed/rejected status / all verification runs.",
        },
        "tool_failure_events": tool_failure_events,
        "verification_failure_events": verification_failure_events,
        "artifact_tests": {
            "total": artifact_total,
            **artifact_status_counts,
            "denominator": artifact_total,
        },
        "artifact_test_failure_rate": {
            "numerator": artifact_status_counts["failed"],
            "denominator": artifact_total,
            "value": round(artifact_status_counts["failed"] / artifact_total, 6)
            if artifact_total else None,
        },
        "verification_runs": {
            "total": verification_total,
            "passed": int(run_status_counts.get("verified", 0)),
            "failed": completed_failure_runs,
        },
        "verification_failure_rate": {
            "numerator": completed_failure_runs,
            "denominator": verification_total,
            "value": round(completed_failure_runs / verification_total, 6)
            if verification_total else None,
        },
    }

    sessions_by_id = {session.get("id"): session for session in sessions}
    session_links = []
    for session_id in sorted(linked_sessions):
        session = sessions_by_id.get(session_id)
        session_links.append({
            "id": session_id,
            "path": (session or {}).get("path"),
            "status": (session or {}).get("status"),
            "mode": (session or {}).get("mode"),
            "targets": list((session or {}).get("targets") or []),
            "health_event_count": int(linked_sessions[session_id]),
        })
    packs_by_id = {record.get("pack_id") or record.get("id"): record for record in packs}
    pack_links = []
    for pack_id in sorted(linked_packs):
        record = packs_by_id.get(pack_id)
        revisions = []
        if record is not None and hasattr(repo, "list_knowledge_pack_revisions"):
            for revision in repo.list_knowledge_pack_revisions(pack_id=pack_id):
                revisions.append({
                    "revision": revision.get("revision"),
                    "revision_id": revision.get("revision_id"),
                    "status": revision.get("status"),
                    "content_digest": revision.get("content_digest"),
                    "digest": revision.get("digest"),
                    "published_at": revision.get("published_at"),
                })
        pack_links.append({
            "pack_id": pack_id,
            "target": (record or {}).get("target"),
            "status": (record or {}).get("status"),
            "active_revision": (record or {}).get("active_revision"),
            "latest_revision": (record or {}).get("latest_revision"),
            "revisions": revisions,
            "health_event_count": int(linked_packs[pack_id]),
        })
    sources_by_id = {record.get("id"): record for record in sources}
    source_links = []
    for source_id in sorted(linked_sources):
        record = sources_by_id.get(source_id) or {}
        source_links.append({
            "id": source_id,
            "status": record.get("status"),
            "authority_type": record.get("authority_type"),
            "implementation": record.get("implementation"),
            "version_scope": record.get("version_scope"),
            "versions": list(record.get("versions") or []),
            "health_event_count": int(linked_sources[source_id]),
        })
    content_by_id = {item.get("content_id"): item for item in content_items}
    artifact_links = []
    artifact_paths = set(linked_artifacts)
    for content_id in linked_content_ids:
        item = content_by_id.get(content_id)
        if item and item.get("content_type") == "artifact" and item.get("path"):
            artifact_paths.add(item["path"])
    for path in sorted(artifact_paths):
        content_id = f"artifact:{path}"
        item = content_by_id.get(content_id)
        event_count = sum(
            1 for event in health_events
            if path in ((event.get("data") or {}).get("links") or {}).get("artifacts", [])
            or content_id in ((event.get("data") or {}).get("links") or {}).get("content_ids", [])
        )
        artifact_links.append({
            "path": path,
            "content_id": content_id if item else None,
            "target": (item or {}).get("target"),
            "status": (item or {}).get("status"),
            "health_event_count": event_count,
        })
    correction_links = []
    corrections_by_id = {item.get("correction_id"): item for item in repo.list_corrections()}
    for correction_id in sorted(linked_corrections):
        record = corrections_by_id.get(correction_id)
        correction_links.append({
            "correction_id": correction_id,
            "created_at": (record or {}).get("created_at"),
            "actor": (record or {}).get("actor"),
            "affected_targets": list((record or {}).get("affected_targets") or []),
            "affected_content_count": len((record or {}).get("affected_content") or []),
            "affected_session_count": len((record or {}).get("affected_sessions") or []),
        })
    verification_links = []
    runs_by_id = {item.get("verification_id"): item for item in verification_runs}
    for verification_id in sorted(linked_verifications):
        record = runs_by_id.get(verification_id)
        verification_links.append({
            "verification_id": verification_id,
            "session_id": (record or {}).get("session_id"),
            "status": (record or {}).get("status"),
            "verified": bool((record or {}).get("verified")),
            "override": bool((record or {}).get("override")),
            "created_at": (record or {}).get("created_at"),
            "open_findings": (record or {}).get("open_findings") or {},
        })

    recent_limit = int(policy_cfg.get("recent_events_limit") or 100)
    recent_events = []
    for event in health_events[-recent_limit:]:
        data = event.get("data") or {}
        recent_events.append({
            "event_id": event.get("event_id"),
            "timestamp": event.get("timestamp"),
            "type": event.get("type"),
            "message": event.get("message"),
            "session_id": event.get("session_id"),
            "mode": event.get("mode"),
            "targets": event.get("targets") or [],
            "subjects": event.get("subjects") or [],
            "severity": data.get("severity"),
            "status": data.get("status"),
            "origin": data.get("origin"),
            "dedupe_key": data.get("dedupe_key"),
            "backfilled": bool(data.get("backfilled")),
            "links": data.get("links") or {},
            "data": data,
        })

    return {
        "schema_version": HEALTH_SCHEMA_VERSION,
        "view": "project-health",
        "audience": "maintainer",
        "learner_facing": False,
        "notes": {
            "non_punitive": HEALTH_PRIVACY_NOTE,
            "retention": HEALTH_RETENTION_NOTE,
        },
        "retention": {
            "mode": "indefinite",
            "auto_delete": False,
            "policy_retention": policy_cfg.get("retention"),
        },
        "frequency": {
            "total": len(health_events),
            "by_type": by_type,
            "by_severity": by_severity,
            "by_status": _sort_counts(by_status),
        },
        "affected": {
            "targets": _sort_counts(target_counts),
            "topics": _sort_counts(topic_counts),
            "subjects": _sort_counts(subject_counts),
        },
        "affected_targets": _sort_counts(target_counts),
        "affected_subjects": _sort_counts(subject_counts),
        "repeated_corrections": {
            "corrections_total": by_type["technical_correction"],
            "detected": bool(repeated),
            "repeated": repeated,
        },
        "quarantined_content": quarantined,
        "unresolved_high_findings": unresolved_high,
        "verification": verification,
        "agent_tool_reliability": agent_tool_reliability,
        "links": {
            "sessions": session_links,
            "knowledge_packs": pack_links,
            "sources": source_links,
            "artifacts": artifact_links,
            "corrections": correction_links,
            "verification_runs": verification_links,
        },
        "recent_events": recent_events,
    }


def render_project_health_data(payload: dict) -> str:
    return "window.PROJECT_HEALTH_DATA = " + json.dumps(
        payload, ensure_ascii=False, sort_keys=True, indent=2,
    ) + ";\n"


def render_project_health_html(payload: dict | None = None,
                               html_relative: str = "artifacts/project-health.html",
                               data_relative: str = "artifacts/project-health-data.js") -> str:
    """Return a deterministic standalone maintainer project-health page."""

    payload = payload or {}
    html_parent = Path(html_relative).parent
    data_href = Path(data_relative).relative_to(html_parent).as_posix() if data_relative.startswith(
        str(html_parent) + "/"
    ) else "../" + Path(data_relative).as_posix()
    js_href = Path("artifacts/assets/project-health.js").relative_to(html_parent).as_posix() if str(
        html_parent
    ) != "." else "artifacts/assets/project-health.js"
    unresolved = payload.get("unresolved_high_findings") or {}
    high_count = int(unresolved.get("count", 0) or 0)
    frequency = payload.get("frequency") or {}
    quarantined = payload.get("quarantined_content") or {}
    static_parts = []
    if high_count:
        finding_items = "".join(
            "<li><code>" + html.escape(str(item.get("finding_id") or "")) + "</code> ["
            + html.escape(str(item.get("severity") or "")) + "] session <code>"
            + html.escape(str(item.get("session_id") or "")) + "</code>: "
            + html.escape(str(item.get("summary") or "")) + "</li>"
            for item in (unresolved.get("findings") or [])
        )
        static_parts.append(
            '<section class="panel alert" aria-labelledby="static-high-title">'
            f'<h2 id="static-high-title">Unresolved high-severity verification findings: {high_count}</h2>'
            '<p>Open blocking findings prevent normal session finish and require maintainer action. '
            'They are operational diagnostics, never learner weaknesses.</p>'
            f'<ul>{finding_items}</ul></section>'
        )
    else:
        static_parts.append(
            '<section class="panel" aria-labelledby="static-high-title">'
            '<h2 id="static-high-title">Unresolved high-severity verification findings: 0</h2>'
            '<p class="muted">No open blocking verification findings.</p></section>'
        )
    static_parts.append(
        '<section class="panel"><h2>Project-health snapshot</h2>'
        f'<p>Events: {int(frequency.get("total", 0) or 0)} · '
        f'Quarantined content: {int(quarantined.get("total", 0) or 0)}</p>'
        '<p class="muted">Maintainer-facing operational diagnostics; health events never modify '
        'learner mastery, confidence, scheduling, scores, or assessment counts.</p></section>'
    )
    static_content = "\n".join(static_parts)
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light dark">
  <title>CS Core · Project Health (Maintainer)</title>
  <style>
    :root {{ color-scheme: light dark; --bg:#f7f7f5; --panel:#ffffff; --ink:#1d2420; --muted:#5f6b63; --border:#d9ded8; --high:#a4241c; --high-bg:#fdeceb; --accent:#225c46; }}
    @media (prefers-color-scheme: dark) {{ :root {{ --bg:#151916; --panel:#1e2421; --ink:#eef2ee; --muted:#a9b5ad; --border:#354139; --high:#ff8f86; --high-bg:#3b1f1c; --accent:#7fd2ad; }} }}
    * {{ box-sizing: border-box; }}
    body {{ margin:0; background:var(--bg); color:var(--ink); font:15px/1.5 system-ui, -apple-system, Segoe UI, sans-serif; }}
    main {{ max-width: 1120px; margin: 0 auto; padding: 28px 20px 60px; }}
    header {{ display:flex; flex-wrap:wrap; gap:12px; align-items:flex-start; justify-content:space-between; margin-bottom:22px; }}
    h1 {{ margin:0 0 4px; font-size:28px; }}
    h2 {{ margin:0 0 10px; font-size:19px; }}
    h3 {{ margin:0 0 8px; font-size:15px; }}
    p {{ margin:0 0 10px; }}
    a {{ color:var(--accent); }}
    .muted {{ color:var(--muted); }}
    .panel {{ background:var(--panel); border:1px solid var(--border); border-radius:12px; padding:18px; margin:0 0 18px; }}
    .alert {{ border:2px solid var(--high); background:var(--high-bg); }}
    .alert h2 {{ color:var(--high); }}
    .grid {{ display:grid; grid-template-columns:repeat(auto-fit, minmax(230px,1fr)); gap:14px; }}
    .kpi {{ font-size:26px; font-weight:700; }}
    .kpi-label {{ color:var(--muted); font-size:13px; }}
    table {{ width:100%; border-collapse:collapse; font-size:14px; }}
    th, td {{ text-align:left; padding:7px 8px; border-bottom:1px solid var(--border); vertical-align:top; }}
    th {{ color:var(--muted); font-weight:600; }}
    code {{ font-size:12.5px; }}
    ul {{ margin:0; padding-left:20px; }}
    .tag {{ display:inline-block; padding:1px 7px; border-radius:999px; border:1px solid var(--border); font-size:12px; }}
    .empty {{ color:var(--muted); font-style:italic; }}
  </style>
</head>
<body>
  <main data-project-health-page>
    <header>
      <div>
        <h1>Project health</h1>
        <p class="muted">Maintainer-facing operational and agent/tool diagnostics. Never learner weaknesses and never mastery evidence.</p>
      </div>
      <div><a href="dashboard.html">← Learner dashboard</a></div>
    </header>
    <noscript><p>This generated project-health view needs JavaScript for the full tables. Data: <code>{data_href}</code>.</p></noscript>
    <div id="project-health-root">
{static_content}
    </div>
  </main>
  <script src="{data_href}"></script>
  <script src="{js_href}"></script>
</body>
</html>
"""


def project_health_paths(policy: dict | None, root: Path) -> tuple[Path, Path, str, str]:
    cfg = health_policy(policy)
    html_rel = cfg["project_health_path"]
    data_rel = cfg["generated_data_path"]
    return root / html_rel, root / data_rel, html_rel, data_rel


def generate_project_health_files(root: Path, repo, curriculum: dict | None,
                                  policy: dict | None) -> list[Path]:
    root = Path(root)
    payload = build_health_payload(repo, curriculum, policy)
    html_path, data_path, html_rel, data_rel = project_health_paths(policy, root)
    atomic_text(data_path, render_project_health_data(payload))
    atomic_text(html_path, render_project_health_html(payload, html_rel, data_rel))
    return [html_path, data_path]


def _health_data_subject_map(repo) -> tuple[dict[str, str], set[str]]:
    mapping: dict[str, str] = {}
    try:
        rows = repo.conn.execute(
            "SELECT subtopic_id, subject_id FROM curriculum_subtopics"
        ).fetchall()
        for row in rows:
            mapping[row["subtopic_id"]] = row["subject_id"]
    except Exception:
        pass
    subjects = {value for value in mapping.values()}
    try:
        rows = repo.conn.execute("SELECT subject_id FROM curriculum_subjects").fetchall()
        subjects.update(row["subject_id"] for row in rows)
    except Exception:
        pass
    return mapping, subjects


def _existing_health_index(repo) -> dict:
    events = repo.list_events()
    index = {
        "events": events,
        "dedupe": set(),
        "by_type": defaultdict(list),
        "covered_content": set(),
        "covered_tool_content": set(),
        "covered_artifact_events": set(),
        "covered_assessment_events": set(),
        "covered_corrections": set(),
        "covered_verifications": set(),
    }
    for event in events:
        event_type = event.get("type")
        if event_type not in HEALTH_EVENT_TYPES:
            continue
        data = event.get("data") or {}
        links = data.get("links") if isinstance(data.get("links"), dict) else {}
        if data.get("dedupe_key"):
            index["dedupe"].add((event_type, data["dedupe_key"]))
        index["by_type"][event_type].append(event)
        if event_type == "claim_or_content_rejected":
            index["covered_content"].update(links.get("content_ids") or [])
        if event_type == "tool_failure":
            index["covered_artifact_events"].update(links.get("event_ids") or [])
            index["covered_tool_content"].update(links.get("content_ids") or [])
        if event_type == "scope_preview":
            index["covered_assessment_events"].update(links.get("event_ids") or [])
        if event_type == "technical_correction":
            index["covered_corrections"].update(links.get("correction_ids") or [])
            if data.get("correction_id"):
                index["covered_corrections"].add(data["correction_id"])
        if event_type == "verification_failure":
            index["covered_verifications"].update(links.get("verification_ids") or [])
            if data.get("verification_id"):
                index["covered_verifications"].add(data["verification_id"])
    return index


def build_health_backfill_plan(repo, *, timestamp: str | None = None) -> dict:
    """Compute missing canonical health events from authoritative history."""

    timestamp = timestamp or iso(now_utc())
    index = _existing_health_index(repo)
    subject_map, subject_ids = _health_data_subject_map(repo)
    sessions = {session["id"]: session for session in repo.list_sessions()}
    content_items = {item["content_id"]: item for item in repo.list_content_items()}
    findings = {item["finding_id"]: item for item in repo.list_findings()}
    verifications = {item["verification_id"]: item for item in repo.list_verification_runs()}
    existing_canonical_events = sum(
        len(index["by_type"][event_type]) for event_type in HEALTH_EVENT_TYPE_ORDER
    )
    planned: list[dict] = []
    skipped: Counter = Counter()
    seen_content = set(index["covered_content"])

    def add_event(event_type, message, *, targets, subjects, data, event_timestamp):
        event_id = uuid.uuid4().hex[:12]
        event = {
            "event_id": event_id,
            "timestamp": event_timestamp or timestamp,
            "type": event_type,
            "message": message[:MAX_HEALTH_MESSAGE_CHARS],
            "session_id": None,
            "mode": "standalone",
            "targets": [target for target in dict.fromkeys(targets or [])],
            "subjects": [subject for subject in dict.fromkeys(subjects or []) if subject in subject_ids or not subject_ids],
            "data": data,
        }
        planned.append(event)
        index["dedupe"].add((event_type, data["dedupe_key"]))
        index["by_type"][event_type].append(event)
        return event

    def subjects_for(targets):
        return sorted({subject_map[target] for target in targets if target in subject_map})

    # 1. Technical corrections.
    for correction in sorted(
        repo.list_corrections(), key=lambda item: (item.get("created_at") or "", item.get("correction_id") or "")
    ):
        correction_id = correction.get("correction_id")
        if not correction_id or correction_id in index["covered_corrections"]:
            skipped["technical_correction"] += 1
            continue
        targets = [
            target for target in (correction.get("affected_targets") or [])
            if target in subject_map or not subject_map
        ]
        content_ids = [
            content_id for content_id in (correction.get("stale_content_ids") or [])
            if content_id in content_items
        ]
        session_ids = [
            session_id for session_id in (correction.get("affected_sessions") or [])
            if session_id in sessions
        ]
        source_ids = sorted({
            source_id
            for content_id in content_ids
            for source_id in (content_items.get(content_id, {}).get("sources") or [])
            if repo.get_source(source_id) is not None
        })
        pack_ids = [
            pack_id for pack_id in (correction.get("pack_ids") or [])
            if repo.get_knowledge_pack(pack_id) is not None
        ]
        data = health_data(
            "technical_correction",
            severity="medium",
            status="recorded",
            origin="backfill",
            dedupe_key=f"technical_correction:{correction_id}",
            links={
                "sessions": session_ids,
                "targets": targets,
                "content_ids": content_ids,
                "correction_ids": [correction_id],
                "pack_ids": pack_ids,
                "source_ids": source_ids,
            },
            backfilled=True,
            backfill_source="corrections",
            correction_id=correction_id,
            reason=(correction.get("reason") or "technical correction recorded")[:MAX_HEALTH_STRING_CHARS],
            actor=correction.get("actor") or "maintainer",
            stale_content_count=len(content_ids),
            affected_assessment_count=len(correction.get("affected_assessments") or []),
            affected_session_count=len(session_ids),
        )
        add_event(
            "technical_correction",
            f"Backfilled technical correction {correction_id}: {correction.get('reason') or ''}".strip(),
            targets=targets, subjects=subjects_for(targets), data=data,
            event_timestamp=correction.get("created_at"),
        )
        index["covered_corrections"].add(correction_id)

    # 2. Verification failures, overrides, and rejected content claims.
    for run in sorted(
        repo.list_verification_runs(),
        key=lambda item: (item.get("created_at") or "", item.get("verification_id") or ""),
    ):
        verification_id = run.get("verification_id")
        session_id = run.get("session_id")
        session = sessions.get(session_id) or {}
        targets = [
            target for target in (session.get("targets") or [])
            if target in subject_map or not subject_map
        ]
        open_counts = run.get("open_findings") or {}
        blocking = set(
            (run.get("reviewer_meta") or {}).get("blocking_severities") or []
        )
        findings_for_run = [
            finding for finding in findings.values()
            if finding.get("session_id") == session_id
            and finding.get("verification_id") == verification_id
        ]
        finding_ids = [finding["finding_id"] for finding in findings_for_run]
        failed_checks = [
            check.get("id") for check in (run.get("automated_checks") or [])
            if isinstance(check, dict) and not check.get("passed")
        ]
        quarantined_ids = [
            content_id for content_id in (run.get("content_quarantined") or [])
            if content_id in content_items
        ]
        run_status = run.get("status")
        if run_status in {"failed", "rejected", "automated_failed"}:
            dedupe = f"verification_failure:{verification_id}"
            if (("verification_failure", dedupe) in index["dedupe"]) or (
                verification_id in index["covered_verifications"]
            ):
                skipped["verification_failure"] += 1
            else:
                status = "rejected" if run_status == "rejected" or run.get("reviewer_decision") == "reject" else "failed"
                severity = "high" if status == "rejected" or failed_checks or open_counts.get("high") else "medium"
                data = health_data(
                    "verification_failure",
                    severity=severity,
                    status=status,
                    origin="backfill",
                    dedupe_key=dedupe,
                    links={
                        "sessions": [session_id] if session_id in sessions else [],
                        "targets": targets,
                        "verification_ids": [verification_id],
                        "finding_ids": finding_ids,
                        "content_ids": quarantined_ids,
                    },
                    backfilled=True,
                    backfill_source="verification_runs",
                    verification_id=verification_id,
                    session_id=session_id,
                    verification_status=run_status,
                    reviewer_decision=run.get("reviewer_decision"),
                    failed_checks=failed_checks,
                    open_findings=open_counts,
                )
                add_event(
                    "verification_failure",
                    f"Backfilled verification failure {verification_id}: {run_status}",
                    targets=targets, subjects=subjects_for(targets), data=data,
                    event_timestamp=run.get("created_at"),
                )
                index["covered_verifications"].add(verification_id)
        if run.get("override") or run_status == "overridden":
            dedupe = f"assessment_override:{verification_id}"
            if ("assessment_override", dedupe) in index["dedupe"]:
                skipped["assessment_override"] += 1
            else:
                data = health_data(
                    "assessment_override",
                    severity="high",
                    status="recorded",
                    origin="backfill",
                    dedupe_key=dedupe,
                    links={
                        "sessions": [session_id] if session_id in sessions else [],
                        "targets": targets,
                        "verification_ids": [verification_id],
                        "finding_ids": finding_ids,
                    },
                    backfilled=True,
                    backfill_source="verification_runs",
                    maintainer=run.get("override_maintainer") or "maintainer",
                    reason=(run.get("override_reason") or "maintainer verification override")[:MAX_HEALTH_STRING_CHARS],
                    override_intent="maintainer_override",
                    verification_id=verification_id,
                    session_id=session_id,
                    previous_verification_id=run.get("previous_verification_id"),
                    open_findings=open_counts,
                )
                add_event(
                    "assessment_override",
                    f"Backfilled maintainer override for {session_id or verification_id}",
                    targets=targets, subjects=subjects_for(targets), data=data,
                    event_timestamp=run.get("override_at") or run.get("created_at"),
                )
        if run.get("reviewer_decision") == "reject" or quarantined_ids or open_counts.get("high"):
            dedupe = f"claim_or_content_rejected:verification:{verification_id}"
            if ("claim_or_content_rejected", dedupe) in index["dedupe"]:
                skipped["claim_or_content_rejected"] += 1
            else:
                data = health_data(
                    "claim_or_content_rejected",
                    severity="high" if run.get("reviewer_decision") == "reject" or open_counts.get("high") else "medium",
                    status="quarantined" if quarantined_ids else "rejected",
                    origin="backfill",
                    dedupe_key=dedupe,
                    links={
                        "sessions": [session_id] if session_id in sessions else [],
                        "targets": targets,
                        "verification_ids": [verification_id],
                        "finding_ids": finding_ids,
                        "content_ids": quarantined_ids,
                    },
                    backfilled=True,
                    backfill_source="verification_runs",
                    reason=(
                        run.get("quarantine_reason")
                        or (
                            f"reviewer decision reject with {len(quarantined_ids)} quarantined content item(s)"
                            if quarantined_ids else
                            f"verification open high findings ({open_counts.get('high', 0)})"
                        )
                    )[:MAX_HEALTH_STRING_CHARS],
                    verification_id=verification_id,
                    session_id=session_id,
                    content_ids=quarantined_ids,
                )
                add_event(
                    "claim_or_content_rejected",
                    f"Backfilled rejected/quarantined content from verification {verification_id}",
                    targets=targets, subjects=subjects_for(targets), data=data,
                    event_timestamp=run.get("created_at"),
                )
                seen_content.update(quarantined_ids)

    # 3. Historical content_status quarantine events and unrecorded quarantined items.
    for event in index["events"]:
        if event.get("type") != "content_status":
            continue
        data_event = event.get("data") or {}
        if data_event.get("new_status") != "quarantined":
            continue
        content_id = data_event.get("content_id")
        dedupe = f"claim_or_content_rejected:content_status:{event.get('event_id')}"
        if ("claim_or_content_rejected", dedupe) in index["dedupe"]:
            skipped["claim_or_content_rejected"] += 1
            continue
        targets = [
            target for target in (event.get("targets") or [])
            if target in subject_map or not subject_map
        ]
        item = content_items.get(content_id) or {}
        session_id = item.get("session_id")
        data = health_data(
            "claim_or_content_rejected",
            severity="medium",
            status="quarantined",
            origin="backfill",
            dedupe_key=dedupe,
            links={
                "sessions": [session_id] if session_id in sessions else [],
                "targets": targets,
                "content_ids": [content_id] if content_id in content_items else [],
                "event_ids": [event["event_id"]],
            },
            backfilled=True,
            backfill_source="content_status_events",
            reason=(data_event.get("reason") or "content quarantined")[:MAX_HEALTH_STRING_CHARS],
            content_id=content_id,
            content_type=data_event.get("content_type") or item.get("content_type"),
        )
        add_event(
            "claim_or_content_rejected",
            f"Backfilled quarantined content {content_id}",
            targets=targets, subjects=subjects_for(targets), data=data,
            event_timestamp=event.get("timestamp"),
        )
        if content_id:
            seen_content.add(content_id)

    for content_id, item in sorted(content_items.items()):
        if item.get("status") != "quarantined" or item.get("legacy"):
            continue
        if content_id in seen_content:
            skipped["claim_or_content_rejected"] += 1
            continue
        target = item.get("target")
        targets = [target] if target in subject_map or not subject_map else []
        session_id = item.get("session_id")
        dedupe = f"claim_or_content_rejected:content_item:{content_id}"
        if ("claim_or_content_rejected", dedupe) in index["dedupe"]:
            skipped["claim_or_content_rejected"] += 1
            continue
        data = health_data(
            "claim_or_content_rejected",
            severity="medium",
            status="quarantined",
            origin="backfill",
            dedupe_key=dedupe,
            links={
                "sessions": [session_id] if session_id in sessions else [],
                "targets": targets,
                "content_ids": [content_id],
            },
            backfilled=True,
            backfill_source="content_items",
            reason=(item.get("quarantined_reason") or "content quarantined")[:MAX_HEALTH_STRING_CHARS],
            content_id=content_id,
            content_type=item.get("content_type"),
        )
        add_event(
            "claim_or_content_rejected",
            f"Backfilled quarantined content item {content_id}",
            targets=targets, subjects=subjects_for(targets), data=data,
            event_timestamp=item.get("updated_at") or item.get("created_at"),
        )
        seen_content.add(content_id)

    # 4. Scope preview diagnostics recorded as preview assessments.
    for event in index["events"]:
        if event.get("type") != "assessment":
            continue
        data_event = event.get("data") or {}
        if not data_event.get("preview"):
            continue
        dedupe = f"scope_preview:{event['event_id']}"
        if ("scope_preview", dedupe) in index["dedupe"]:
            skipped["scope_preview"] += 1
            continue
        targets = [
            target for target in (event.get("targets") or [])
            if target in subject_map or not subject_map
        ]
        session_id = event.get("session_id")
        concept = data_event.get("concept") or "unattached_preview"
        data = health_data(
            "scope_preview",
            severity="low",
            status="recorded",
            origin="backfill",
            dedupe_key=dedupe,
            links={
                "sessions": [session_id] if session_id in sessions else [],
                "targets": targets,
                "event_ids": [event["event_id"]],
            },
            backfilled=True,
            backfill_source="assessment_events",
            concept=concept,
            target=targets[0] if targets else (session_id or "unknown"),
            preview=True,
            forced_context="diagnostic",
            assessment_event_id=event["event_id"],
        )
        add_event(
            "scope_preview",
            f"Backfilled out-of-scope preview diagnostic: {concept}",
            targets=targets, subjects=list(event.get("subjects") or subjects_for(targets)),
            data=data, event_timestamp=event.get("timestamp"),
        )

    # 5. Tool failures from historical failed artifact test evidence.
    covered_artifact_events = set(index["covered_artifact_events"])
    for event in index["events"]:
        if event.get("type") != "artifact":
            continue
        data_event = event.get("data") or {}
        evidence = data_event.get("test_evidence")
        if not isinstance(evidence, dict) or evidence.get("status") != "failed":
            continue
        event_id = event["event_id"]
        dedupe = f"tool_failure:artifact_event:{event_id}"
        if ("tool_failure", dedupe) in index["dedupe"] or event_id in covered_artifact_events:
            skipped["tool_failure"] += 1
            continue
        targets = [
            target for target in (event.get("targets") or [])
            if target in subject_map or not subject_map
        ]
        session_id = event.get("session_id")
        content_id = f"artifact:{data_event.get('path')}" if data_event.get("path") else None
        path = data_event.get("path")
        data = health_data(
            "tool_failure",
            severity="high",
            status="failed",
            origin="backfill",
            dedupe_key=dedupe,
            links={
                "sessions": [session_id] if session_id in sessions else [],
                "targets": targets,
                "content_ids": [content_id] if content_id in content_items else [],
                "artifacts": [path] if path else [],
                "event_ids": [event_id],
            },
            backfilled=True,
            backfill_source="artifact_events",
            tool=(evidence.get("command") or "artifact_verifier"),
            reason=(evidence.get("summary") or "artifact test evidence failed")[:MAX_HEALTH_STRING_CHARS],
            test_status=evidence.get("status"),
            exit_code=evidence.get("exit_code"),
            command=evidence.get("command"),
            artifact_path=path,
        )
        add_event(
            "tool_failure",
            f"Backfilled failed artifact check for {path or 'artifact'}",
            targets=targets, subjects=subjects_for(targets), data=data,
            event_timestamp=event.get("timestamp"),
        )
        covered_artifact_events.add(event_id)

    for content_id, item in sorted(content_items.items()):
        if item.get("content_type") != "artifact":
            continue
        evidence = (item.get("data") or {}).get("test_evidence")
        if not isinstance(evidence, dict) or evidence.get("status") != "failed":
            continue
        event_id = (item.get("data") or {}).get("event_id")
        if event_id in covered_artifact_events or content_id in index["covered_tool_content"]:
            skipped["tool_failure"] += 1
            continue
        dedupe = f"tool_failure:content_item:{content_id}"
        if ("tool_failure", dedupe) in index["dedupe"]:
            skipped["tool_failure"] += 1
            continue
        target = item.get("target")
        targets = [target] if target in subject_map or not subject_map else []
        session_id = item.get("session_id")
        path = item.get("path")
        data = health_data(
            "tool_failure",
            severity="high",
            status="failed",
            origin="backfill",
            dedupe_key=dedupe,
            links={
                "sessions": [session_id] if session_id in sessions else [],
                "targets": targets,
                "content_ids": [content_id],
                "artifacts": [path] if path else [],
            },
            backfilled=True,
            backfill_source="content_items",
            tool=(evidence.get("command") or "artifact_verifier"),
            reason=(evidence.get("summary") or "artifact test evidence failed")[:MAX_HEALTH_STRING_CHARS],
            test_status=evidence.get("status"),
            exit_code=evidence.get("exit_code"),
            command=evidence.get("command"),
            artifact_path=path,
        )
        add_event(
            "tool_failure",
            f"Backfilled failed artifact evidence for {path or content_id}",
            targets=targets, subjects=subjects_for(targets), data=data,
            event_timestamp=item.get("updated_at") or item.get("created_at"),
        )

    by_type_planned = Counter(event["type"] for event in planned)
    return {
        "planned_events": planned,
        "events_planned": len(planned),
        "by_type": {event_type: int(by_type_planned.get(event_type, 0)) for event_type in HEALTH_EVENT_TYPE_ORDER},
        "skipped_existing": {event_type: int(skipped.get(event_type, 0)) for event_type in HEALTH_EVENT_TYPE_ORDER},
        "existing_canonical_events": existing_canonical_events,
    }


def apply_health_backfill(repo, *, trigger: str = "cli", actor: str = "maintainer",
                          reason: str = "project-health event backfill",
                          timestamp: str | None = None, record_audit: bool = True,
                          audit_even_if_empty: bool = False) -> dict:
    created_at = timestamp or iso(now_utc())
    plan = build_health_backfill_plan(repo, timestamp=created_at)
    created_events = []
    for event in plan["planned_events"]:
        errors = validate_health_event_schema(event)
        if errors:
            raise ValueError(
                f"invalid backfill health event {event.get('type')}: {'; '.join(errors)}"
            )
        if hasattr(repo, "append_event"):
            created_events.append(repo.append_event(event))
        else:
            created_events.append(repo.insert_event(event))
    event_ids = [event["event_id"] for event in created_events]
    applied = bool(created_events)
    report = {
        "schema_version": HEALTH_SCHEMA_VERSION,
        "run_id": None,
        "created_at": created_at,
        "trigger": trigger,
        "actor": actor,
        "reason": reason,
        "applied": applied,
        "events_created": len(created_events),
        "events_existing": plan["existing_canonical_events"],
        "by_type": plan["by_type"],
        "skipped_existing": plan["skipped_existing"],
        "event_ids": event_ids,
        "idempotent": True,
        "preserves_original_history": True,
        "never_changes_learner_progress": True,
    }
    if record_audit and (applied or audit_even_if_empty):
        run_id = f"hbf-{uuid.uuid4().hex[:12]}"
        report["run_id"] = run_id
        audit = {
            "schema_version": HEALTH_SCHEMA_VERSION,
            "run_id": run_id,
            "created_at": created_at,
            "trigger": trigger,
            "actor": actor,
            "reason": reason,
            "applied": applied,
            "events_created": len(created_events),
            "events_existing": plan["existing_canonical_events"],
            "by_type": plan["by_type"],
            "skipped_existing": plan["skipped_existing"],
            "event_ids": event_ids,
            "idempotent": True,
            "preserves_original_history": True,
            "never_changes_learner_progress": True,
        }
        repo.save_health_backfill(audit)
    return report


def validate_health_state(repo, curriculum: dict | None, policy: dict | None,
                          root: Path) -> list[str]:
    """Validate health policy, event schemas/links, audit rows, and view freshness."""

    errors = validate_policy_health(policy)
    target_subject, _, _, target_ids, subject_ids = _curriculum_maps(curriculum)
    events = repo.list_events()
    for event in events:
        if event.get("type") not in HEALTH_EVENT_TYPES:
            continue
        for error in validate_health_event_schema(event):
            errors.append(f"health event {event.get('event_id')}: {error}")
        # Backfilled events preserve historical references; only DB-only audit
        # references that legacy JSON rollback drops are tolerated as absent.
        # Sessions, targets, subjects, content, packs, sources, and events are
        # still checked even on historical backfilled events.
        backfilled = bool((event.get("data") or {}).get("backfilled"))
        for error in validate_health_event_links(
            event, repo, targets=target_ids, subjects=subject_ids,
            tolerate_missing={"verification_ids", "finding_ids", "correction_ids"}
            if backfilled else None,
        ):
            errors.append(f"health event {event.get('event_id')}: {error}")
    if hasattr(repo, "list_health_backfills"):
        for row in repo.list_health_backfills():
            if not isinstance(row, dict) or not row.get("run_id"):
                errors.append("health backfill audit row is malformed")
                continue
            if row.get("schema_version") != HEALTH_SCHEMA_VERSION:
                errors.append(f"health backfill run {row.get('run_id')}: unexpected schema_version")
            for key in ("event_ids", "by_type", "skipped_existing"):
                if not isinstance(row.get(key), (list, dict)):
                    errors.append(f"health backfill run {row.get('run_id')}: missing {key}")
            if int(row.get("events_created", 0) or 0) != len(row.get("event_ids") or []):
                errors.append(f"health backfill run {row.get('run_id')}: event_ids count mismatch")
    html_path, data_path, html_rel, data_rel = project_health_paths(policy, root)
    payload = build_health_payload(repo, curriculum, policy)
    expected_data = render_project_health_data(payload)
    if not data_path.is_file():
        errors.append(f"generated project-health data view {data_rel} is missing; run health render")
    elif data_path.read_text(encoding="utf-8") != expected_data:
        errors.append(
            f"generated project-health data view {data_rel} is stale or hand-edited; "
            "run health render"
        )
    if not html_path.is_file():
        errors.append(f"generated project-health page {html_rel} is missing; run health render")
    elif html_path.read_text(encoding="utf-8") != render_project_health_html(payload, html_rel, data_rel):
        errors.append(
            f"generated project-health page {html_rel} is stale or hand-edited; "
            "run health render"
        )
    return errors


def health_summary_text(payload: dict) -> str:
    lines = []
    unresolved = payload.get("unresolved_high_findings") or {}
    count = int(unresolved.get("count", 0) or 0)
    if count:
        lines.append(
            f"UNRESOLVED HIGH-SEVERITY VERIFICATION FINDINGS: {count} "
            "(blocking normal finish; maintainer action required)"
        )
        for finding in unresolved.get("findings") or []:
            lines.append(
                f"  - {finding.get('finding_id')} [{finding.get('severity')}] "
                f"session {finding.get('session_id')}: {finding.get('summary')}"
            )
    else:
        lines.append("Unresolved high-severity verification findings: 0")
    frequency = payload.get("frequency") or {}
    lines.append(
        f"Project-health events: {frequency.get('total', 0)} "
        f"({', '.join(f'{key}={value}' for key, value in (frequency.get('by_type') or {}).items())})"
    )
    lines.append(
        f"Severity: {', '.join(f'{key}={value}' for key, value in (frequency.get('by_severity') or {}).items())}"
    )
    affected = payload.get("affected") or {}
    targets = affected.get("targets") or {}
    subjects = affected.get("subjects") or {}
    lines.append(
        "Affected targets: " + (", ".join(f"{key} ({value})" for key, value in list(targets.items())[:8]) or "none")
    )
    lines.append(
        "Affected subjects: " + (", ".join(f"{key} ({value})" for key, value in subjects.items()) or "none")
    )
    quarantined = payload.get("quarantined_content") or {}
    lines.append(
        f"Quarantined content: {quarantined.get('total', 0)} "
        f"(legacy {quarantined.get('legacy', 0)}, non-legacy {quarantined.get('non_legacy', 0)})"
    )
    repeated = payload.get("repeated_corrections") or {}
    repeated_items = repeated.get("repeated") or []
    if repeated_items:
        lines.append(
            "Repeated corrections: "
            + ", ".join(f"{item['kind']} {item['id']} x{item['count']}" for item in repeated_items[:8])
        )
    else:
        lines.append("Repeated corrections: none detected")
    reliability = payload.get("agent_tool_reliability") or {}
    lines.append(
        f"Agent/tool reliability: tool_failure events={reliability.get('tool_failure_events', 0)}, "
        f"verification_failure events={reliability.get('verification_failure_events', 0)}, "
        f"artifact tests={reliability.get('artifact_tests')}"
    )
    lines.append("Maintainer-facing operational diagnostics; never learner mastery/scores; retention: indefinite.")
    return "\n".join(lines)


class HealthMixin:
    def log_health_event(self, event_type: str, message: str, targets: list[str],
                         data: dict, timestamp: str | None = None,
                         event_id: str | None = None) -> dict:
        return self.log_activity(
            None, event_type, message, targets, data,
            timestamp=timestamp, event_id=event_id,
        )

    def health_payload(self) -> dict:
        self._refresh_state_from_store()
        with self.store._read_connection() as repo:
            return build_health_payload(repo, self.curriculum, self.policy)

    def health_summary_text(self, payload: dict | None = None) -> str:
        return health_summary_text(payload if payload is not None else self.health_payload())

    def generate_project_health(self) -> Path:
        cfg = health_policy(self.policy)
        data_rel = cfg["generated_data_path"]
        if self._active_tx is not None:
            return self.root / data_rel
        with self._export_lock():
            self._refresh_state_from_store()
            with self.store._read_connection() as repo:
                written = generate_project_health_files(
                    self.root, repo, self.curriculum, self.policy,
                )
            for path in written:
                if path.name == Path(data_rel).name:
                    return path
            return self.root / data_rel

    def health_backfill(self, *, reason: str = "project-health event backfill",
                        actor: str = "maintainer", request_id: str | None = None) -> dict:
        class _NoHealthChanges(Exception):
            def __init__(self, report: dict):
                super().__init__("no health changes")
                self.report = report

        def operation():
            report = apply_health_backfill(
                self._active_tx, trigger="cli", actor=actor, reason=reason,
                record_audit=True, audit_even_if_empty=False,
            )
            if not report["applied"]:
                raise _NoHealthChanges(report)
            self._mark_dirty("activity")
            return report

        try:
            return self._mutate("health_backfill", operation, request_id=request_id)
        except _NoHealthChanges as noop:
            return noop.report

    def health_record(self, event_type: str, message: str, targets: list[str],
                      data: dict, standalone: bool = True,
                      request_id: str | None = None) -> dict:
        if event_type not in HEALTH_EVENT_TYPES:
            raise ValueError(
                f"health record requires a canonical health event type: "
                f"{', '.join(HEALTH_EVENT_TYPE_ORDER)}"
            )
        if not isinstance(data, dict):
            raise ValueError("health record data must be an object")

        def operation():
            if targets:
                self.require_targets(targets)
            session = None if standalone else self.current_session()
            if not standalone:
                if not session or session.get("status") != "active":
                    raise ValueError("non-standalone health events require an active session")
            stored = self.log_activity(session, event_type, message, targets, data)
            return {
                "event_id": stored["event_id"],
                "type": stored["type"],
                "message": stored["message"],
                "targets": stored["targets"],
                "session_id": stored.get("session_id"),
                "timestamp": stored["timestamp"],
                "data": stored.get("data") or {},
            }

        return self._mutate("health_record", operation, request_id=request_id)

    def health_render(self) -> dict:
        paths = self.generate_project_health()
        cfg = health_policy(self.policy)
        data_rel = cfg["generated_data_path"]
        html_rel = cfg["project_health_path"]
        return {"path": data_rel, "html_path": html_rel, "written": [html_rel, data_rel]}

    def validate_health(self) -> list[str]:
        with self.store._read_connection() as repo:
            return validate_health_state(repo, self.curriculum, self.policy, self.root)
