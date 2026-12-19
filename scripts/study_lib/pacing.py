"""Enforceable learning-session pacing state machine, policy validation, and status.

Pacing state is stored on the session JSON record (``session["pacing"]``) and
each transition/adaptation is also emitted as a structured event in the shared
SQLite event graph.  No schema migration is required: legacy/unphased sessions
remain readable and finishable and are explicitly reported as legacy/unphased.
"""

from __future__ import annotations

import copy
import math
import uuid
from datetime import datetime

from .common import engaged_seconds, iso, now_utc, parse_time
from .health import health_data

PACING_SCHEMA_VERSION = 1
PHASES = ("preflight", "orientation", "instruction", "consolidation", "assessment", "finished")
ACTIVE_PHASES = ("orientation", "instruction", "consolidation", "assessment")
TARGET_PHASES = ("orientation", "instruction", "consolidation", "assessment")
PHASE_LABELS = {
    "preflight": "preflight",
    "orientation": "orientation",
    "instruction": "instruction",
    "consolidation": "consolidation",
    "assessment": "assessment",
    "finished": "finished",
}

DEFAULT_PACING_POLICY = {
    "schema_version": 1,
    "default_minutes": 30,
    "checkpoint_minutes": 25,
    "hard_limit_minutes": 35,
    "extension_minutes": 20,
    "max_extensions": 2,
    "depth_extension_cycles": 1,
    "max_new_core_concepts": 3,
    "max_new_claims": 8,
    "max_new_terms": 6,
    "prerequisite_repair_budget_minutes": 8,
    "max_prerequisite_repair_cycles": 1,
    "max_planned_teaching_cycles": 3,
    "overload": {
        "max_repair_cycles": 1,
        "block_new_instruction": True,
    },
}

LEGAL_TRANSITIONS = {
    "preflight": {"orientation"},
    "orientation": {"instruction", "consolidation"},
    "instruction": {"consolidation"},
    "consolidation": {"instruction", "assessment"},
    "assessment": {"consolidation"},
    "finished": set(),
}

MATERIAL_EVENT_TYPES = {
    "note", "flashcard", "artifact", "glossary_add", "glossary_update",
    "glossary_archive", "assessment",
}
TEACHING_ACTIONS = {
    "note", "flashcard", "artifact", "glossary_add", "glossary_update",
    "glossary_archive", "glossary_use", "assess",
}
GLOSSARY_MUTATION_ACTIONS = {"glossary_add", "glossary_update", "glossary_archive"}
OVERLOAD_REPAIR_ROLES = {"overload_consolidation", "overload_repair"}


def _is_number(value) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _clean_number(value):
    """Preserve integer-valued numbers as ints while keeping valid fractions."""

    number = float(value)
    return int(number) if number.is_integer() else number


def pacing_policy(policy: dict | None) -> dict:
    """Return the effective pacing configuration with defaults for old records."""

    result = copy.deepcopy(DEFAULT_PACING_POLICY)
    raw = (policy or {}).get("pacing")
    if isinstance(raw, dict):
        for key, value in raw.items():
            if key == "overload" and isinstance(value, dict):
                result["overload"].update(value)
            else:
                result[key] = value
    return result


def validate_policy_pacing(policy: dict | None) -> list[str]:
    errors: list[str] = []
    raw = (policy or {}).get("pacing")
    if not isinstance(raw, dict):
        return ["policy.pacing must be an object with validated numeric pacing thresholds"]
    if raw.get("schema_version") != 1:
        errors.append("policy.pacing.schema_version must be 1")

    positive_numbers = (
        "default_minutes", "checkpoint_minutes", "hard_limit_minutes",
        "extension_minutes", "prerequisite_repair_budget_minutes",
    )
    for key in positive_numbers:
        value = raw.get(key)
        if not _is_number(value):
            errors.append(f"policy.pacing.{key} must be a positive number")
        elif float(value) <= 0:
            errors.append(f"policy.pacing.{key} must be positive")

    positive_ints = (
        "depth_extension_cycles", "max_new_core_concepts", "max_new_claims",
        "max_new_terms", "max_planned_teaching_cycles",
    )
    for key in positive_ints:
        value = raw.get(key)
        if not _is_int(value):
            errors.append(f"policy.pacing.{key} must be a positive integer")
        elif value <= 0:
            errors.append(f"policy.pacing.{key} must be positive")

    non_negative_ints = ("max_extensions", "max_prerequisite_repair_cycles")
    for key in non_negative_ints:
        value = raw.get(key)
        if not _is_int(value):
            errors.append(f"policy.pacing.{key} must be a non-negative integer")
        elif value < 0:
            errors.append(f"policy.pacing.{key} cannot be negative")

    overload = raw.get("overload")
    if not isinstance(overload, dict):
        errors.append("policy.pacing.overload must be an object")
    else:
        repair = overload.get("max_repair_cycles")
        if not _is_int(repair):
            errors.append("policy.pacing.overload.max_repair_cycles must be an integer 0 or 1")
        elif repair not in (0, 1):
            errors.append("policy.pacing.overload.max_repair_cycles must be 0 or 1 (at most one repair cycle)")
        if overload.get("block_new_instruction") is not True:
            errors.append("policy.pacing.overload.block_new_instruction must be true")

    if all(_is_number(raw.get(key)) for key in ("default_minutes", "checkpoint_minutes", "hard_limit_minutes")):
        default = float(raw["default_minutes"])
        checkpoint = float(raw["checkpoint_minutes"])
        hard = float(raw["hard_limit_minutes"])
        if hard < checkpoint:
            errors.append("policy.pacing.hard_limit_minutes must be >= checkpoint_minutes")
        if checkpoint > default:
            errors.append("policy.pacing.checkpoint_minutes must not exceed default_minutes")
        if default > hard:
            errors.append("policy.pacing.default_minutes must not exceed hard_limit_minutes")
    if _is_number(raw.get("extension_minutes")) and float(raw["extension_minutes"]) <= 0:
        errors.append("policy.pacing.extension_minutes must be positive")
    if _is_number(raw.get("prerequisite_repair_budget_minutes")) and float(raw["prerequisite_repair_budget_minutes"]) <= 0:
        errors.append("policy.pacing.prerequisite_repair_budget_minutes must be positive")
    if _is_number(raw.get("default_minutes")) and float(raw["default_minutes"]) <= 0:
        errors.append("policy.pacing.default_minutes must be positive")
    if _is_number(raw.get("checkpoint_minutes")) and float(raw["checkpoint_minutes"]) <= 0:
        errors.append("policy.pacing.checkpoint_minutes must be positive")
    if _is_number(raw.get("hard_limit_minutes")) and float(raw["hard_limit_minutes"]) <= 0:
        errors.append("policy.pacing.hard_limit_minutes must be positive")
    return errors


def build_preflight_pacing(policy: dict | None, *, scope: dict | None = None,
                           glossary: dict | None = None,
                           prerequisites: dict | None = None) -> dict:
    """Compute the pacing plan attached to a preflight record."""

    errors = validate_policy_pacing(policy)
    if errors:
        raise ValueError("; ".join(errors))
    session = (policy or {}).get("session", {})
    cfg = pacing_policy(policy)
    # Pacing policy owns the numeric default budget/checkpoint/hard thresholds
    # (single authoring input); preflight plans are computed within these caps.
    budget = _clean_number(cfg["default_minutes"])
    short = int(session.get("short_minutes", 15))
    long = int(session.get("long_minutes", 45))
    max_new_subtopics = int(session.get("max_new_subtopics_per_session", 1))
    idle_gap = session.get("idle_gap_minutes")
    # Compute lesson checkpoints as strict fractions of the policy-owned budget
    # so every validated positive (integer or fractional) budget stays positive,
    # strictly increasing, and within the budget/hard limit.
    minute_values = [
        _clean_number(float(budget) * ratio) for ratio in (0.1, 0.5, 0.8, 0.95)
    ]
    checkpoints = [
        {
            "at_minute": minute_values[0],
            "label": "Orientation check",
            "expectation": "Start with one concrete question/problem to reveal the learner's current model; do not diagnose the whole curriculum.",
        },
        {
            "at_minute": minute_values[1],
            "label": "Midpoint check",
            "expectation": "Ask a short retrieval or prediction check for the core outcome; correct the misconception precisely.",
        },
        {
            "at_minute": minute_values[2],
            "label": "End-of-lesson application",
            "expectation": "Run an outcome-linked explanation and application check using preflight-approved concepts.",
        },
        {
            "at_minute": minute_values[3],
            "label": "Summary and next step",
            "expectation": "Save notes/flashcards, record assessments, finish the session, and suggest the next action.",
        },
    ]

    core_scope = [item for item in (scope or {}).get("core", []) if isinstance(item, dict)]
    primer_plan = [
        item for item in (prerequisites or {}).get("primer_plan", []) if isinstance(item, dict)
    ]
    planned_cycles = max(1, min(int(cfg["max_planned_teaching_cycles"]), len(core_scope) or 1))
    max_core_concepts = max(1, min(int(cfg["max_new_core_concepts"]), len(core_scope) or 1))
    max_claims = int(cfg["max_new_claims"])
    max_terms = int(cfg["max_new_terms"])
    primer_prerequisites = [item.get("prerequisite") for item in primer_plan if item.get("prerequisite")]
    max_repair_cycles = min(
        int(cfg["max_prerequisite_repair_cycles"]),
        max(1, len(primer_prerequisites)) if primer_prerequisites else 0,
    )
    repair_budget = _clean_number(cfg["prerequisite_repair_budget_minutes"])
    checkpoint_minutes = _clean_number(cfg["checkpoint_minutes"])
    hard_limit_minutes = _clean_number(cfg["hard_limit_minutes"])
    extension_minutes = _clean_number(cfg["extension_minutes"])
    depth_extension_cycles = int(cfg["depth_extension_cycles"])
    explanation = (
        f"New learn sessions run preflight -> orientation -> instruction -> consolidation -> "
        f"assessment -> finished on engaged learner time (idle gaps over {idle_gap}m and paused "
        f"time do not consume budget). checkpoint at {checkpoint_minutes:g}m requires moving "
        f"instruction to consolidation unless a learner-approved extension is logged; the hard "
        f"limit at {hard_limit_minutes:g}m blocks start/entry/resume of instruction without a "
        f"bounded extension (+{extension_minutes:g}m, max {cfg['max_extensions']}). "
        f"Planned teaching cycles: {planned_cycles}; limits: <= {max_core_concepts} new core "
        f"concept(s), <= {max_claims} new claims, <= {max_terms} new term(s). A learner overload "
        f"stops new material and permits at most {cfg['overload']['max_repair_cycles']} simplified "
        f"repair/consolidation cycle for the overloaded concept. Prerequisite repair is bounded to "
        f"{repair_budget:g}m and {max_repair_cycles} cycle(s). Explicit learner-approved overrides "
        f"record the reason and resulting budget. Existing legacy/unphased sessions are grandfathered."
    )
    return {
        "schema_version": PACING_SCHEMA_VERSION,
        "budget_minutes": budget,
        "short_minutes": short,
        "long_minutes": long,
        "max_new_subtopics_per_session": max_new_subtopics,
        "idle_gap_minutes": idle_gap,
        "checkpoint_minutes": checkpoint_minutes,
        "hard_limit_minutes": hard_limit_minutes,
        "extension_minutes": extension_minutes,
        "max_extensions": int(cfg["max_extensions"]),
        "depth_extension_cycles": depth_extension_cycles,
        "planned_teaching_cycles": planned_cycles,
        "limits": {
            "max_new_core_concepts": max_core_concepts,
            "max_new_claims": max_claims,
            "max_new_terms": max_terms,
            "max_planned_teaching_cycles": int(cfg["max_planned_teaching_cycles"]),
            "prerequisite_repair_budget_minutes": repair_budget,
            "max_prerequisite_repair_cycles": max_repair_cycles,
            "overload_max_repair_cycles": int(cfg["overload"]["max_repair_cycles"]),
        },
        "prerequisite_repair": {
            "required": bool(primer_prerequisites),
            "prerequisites": primer_prerequisites,
            "budget_minutes": repair_budget,
            "max_cycles": max_repair_cycles,
        },
        "overload": copy.deepcopy(cfg["overload"]),
        "checkpoints": checkpoints,
        "guidance": (
            f"Keep learn sessions within the bound pacing plan (checkpoint {checkpoint_minutes:g}m, "
            f"hard limit {hard_limit_minutes:g}m) unless the learner explicitly extends it; "
            "frame survey subtopics as a map and treat previews as non-assessable."
        ),
        "explanation": explanation,
    }


def build_session_pacing(policy: dict | None, preflight_records: dict[str, dict],
                         targets: list[str], timestamp: str) -> dict:
    """Bind preflight pacing plans into a new learn session's pacing state."""

    cfg = pacing_policy(policy)
    plans: dict[str, dict] = {}
    for target in targets:
        record = preflight_records.get(target) or {}
        pacing = record.get("pacing") if isinstance(record.get("pacing"), dict) else {}
        plans[target] = {
            "preflight_id": record.get("preflight_id"),
            "preflight_version": record.get("version"),
            "preflight_fingerprint": record.get("fingerprint"),
            "depth": record.get("depth"),
            "budget_minutes": pacing.get("budget_minutes", cfg["default_minutes"]),
            "checkpoint_minutes": pacing.get("checkpoint_minutes", cfg["checkpoint_minutes"]),
            "hard_limit_minutes": pacing.get("hard_limit_minutes", cfg["hard_limit_minutes"]),
            "extension_minutes": pacing.get("extension_minutes", cfg["extension_minutes"]),
            "max_extensions": pacing.get("max_extensions", cfg["max_extensions"]),
            "depth_extension_cycles": pacing.get("depth_extension_cycles", cfg["depth_extension_cycles"]),
            "planned_teaching_cycles": pacing.get("planned_teaching_cycles", 1),
            "limits": pacing.get("limits") or {
                "max_new_core_concepts": cfg["max_new_core_concepts"],
                "max_new_claims": cfg["max_new_claims"],
                "max_new_terms": cfg["max_new_terms"],
                "max_planned_teaching_cycles": cfg["max_planned_teaching_cycles"],
                "prerequisite_repair_budget_minutes": cfg["prerequisite_repair_budget_minutes"],
                "max_prerequisite_repair_cycles": cfg["max_prerequisite_repair_cycles"],
                "overload_max_repair_cycles": cfg["overload"]["max_repair_cycles"],
            },
            "prerequisite_repair": pacing.get("prerequisite_repair") or {
                "required": False, "prerequisites": [],
                "budget_minutes": cfg["prerequisite_repair_budget_minutes"],
                "max_cycles": 0,
            },
        }
    values = list(plans.values())
    if not values:
        values = [{
            "budget_minutes": cfg["default_minutes"],
            "checkpoint_minutes": cfg["checkpoint_minutes"],
            "hard_limit_minutes": cfg["hard_limit_minutes"],
            "extension_minutes": cfg["extension_minutes"],
            "max_extensions": cfg["max_extensions"],
            "depth_extension_cycles": cfg["depth_extension_cycles"],
            "planned_teaching_cycles": 1,
            "limits": {
                "max_new_core_concepts": cfg["max_new_core_concepts"],
                "max_new_claims": cfg["max_new_claims"],
                "max_new_terms": cfg["max_new_terms"],
                "max_planned_teaching_cycles": cfg["max_planned_teaching_cycles"],
                "prerequisite_repair_budget_minutes": cfg["prerequisite_repair_budget_minutes"],
                "max_prerequisite_repair_cycles": 0,
            },
            "prerequisite_repair": {
                "required": False, "prerequisites": [],
                "budget_minutes": cfg["prerequisite_repair_budget_minutes"],
                "max_cycles": 0,
            },
        }]
    budgets = [value["budget_minutes"] for value in values]
    checkpoint = min(float(value["checkpoint_minutes"]) for value in values)
    hard = min(float(value["hard_limit_minutes"]) for value in values)
    extension_minutes = min(float(value["extension_minutes"]) for value in values)
    max_extensions = min(int(value["max_extensions"]) for value in values)
    depth_cycles = min(int(value.get("depth_extension_cycles", cfg["depth_extension_cycles"])) for value in values)
    limits = {
        "max_new_core_concepts": min(
            int(cfg["max_new_core_concepts"]),
            sum(int(value["limits"].get("max_new_core_concepts", 1)) for value in values),
        ),
        "max_new_claims": min(
            int(cfg["max_new_claims"]),
            sum(int(value["limits"].get("max_new_claims", cfg["max_new_claims"])) for value in values),
        ),
        "max_new_terms": min(
            int(cfg["max_new_terms"]),
            sum(int(value["limits"].get("max_new_terms", cfg["max_new_terms"])) for value in values),
        ),
        "max_planned_teaching_cycles": min(
            int(cfg["max_planned_teaching_cycles"]),
            sum(int(value["limits"].get("max_planned_teaching_cycles", 1)) for value in values),
        ),
        "prerequisite_repair_budget_minutes": min(
            float(cfg["prerequisite_repair_budget_minutes"]),
            sum(float(value["prerequisite_repair"].get("budget_minutes", cfg["prerequisite_repair_budget_minutes"])) for value in values),
        ),
        "max_prerequisite_repair_cycles": min(
            int(cfg["max_prerequisite_repair_cycles"]),
            sum(int(value["prerequisite_repair"].get("max_cycles", 0)) for value in values),
        ),
        "overload_max_repair_cycles": int(cfg["overload"]["max_repair_cycles"]),
    }
    planned_cycles = min(
        int(cfg["max_planned_teaching_cycles"]),
        sum(int(value.get("planned_teaching_cycles", 1)) for value in values),
    )
    prerequisites = sorted({
        str(item)
        for value in values
        for item in ((value.get("prerequisite_repair") or {}).get("prerequisites") or [])
        if item
    })
    preflight_ids = {
        target: value.get("preflight_id")
        for target, value in plans.items()
        if value.get("preflight_id")
    }
    preflight_times = [
        record.get("recorded_at")
        for record in preflight_records.values()
        if isinstance(record.get("recorded_at"), str)
    ]
    entered_preflight = min(preflight_times) if preflight_times else timestamp
    return {
        "schema_version": PACING_SCHEMA_VERSION,
        "paced": True,
        "legacy": False,
        "phase": "orientation",
        "phase_history": [
            {
                "phase": "preflight",
                "entered_at": entered_preflight,
                "exited_at": timestamp,
                "reason": "bound preflight pacing plan",
                "auto": False,
                "trigger": "session_start",
                "event_seq": 0,
                "preflight_ids": preflight_ids,
                "targets": list(targets),
            },
            {
                "phase": "orientation",
                "entered_at": timestamp,
                "exited_at": None,
                "reason": "learn session started",
                "auto": False,
                "trigger": "session_start",
                "event_seq": 0,
            },
        ],
        "budget": {
            "budget_minutes": _clean_number(max(budgets)),
            "checkpoint_minutes": _clean_number(checkpoint),
            "hard_limit_minutes": _clean_number(hard),
            "extension_minutes": _clean_number(extension_minutes),
            "max_extensions": max_extensions,
            "depth_extension_cycles": depth_cycles,
            "extensions_count": 0,
            "time_extensions_count": 0,
            "depth_extensions_count": 0,
            "time_extension_minutes": 0,
            "depth_extension_count": 0,
        },
        "limits": limits,
        "planned_teaching_cycles": planned_cycles,
        "preflight_plans": plans,
        "extensions": [],
        "overload": {
            "active": False,
            "event_count": 0,
            "concepts": [],
            "last_concept": None,
            "target": None,
            "stopped_at": None,
            "repair_cycles_used": 0,
            "repair_cycle_limit": int(cfg["overload"]["max_repair_cycles"]),
            "repairs": [],
        },
        "prerequisite_repair": {
            "budget_minutes": limits["prerequisite_repair_budget_minutes"],
            "max_cycles": limits["max_prerequisite_repair_cycles"],
            "prerequisites": prerequisites,
            "used_seconds": 0,
            "used_minutes": 0,
            "cycles": 0,
            "items": [],
        },
        "counts": {
            "new_core_concepts": [],
            "new_terms": [],
            "new_claims": 0,
            "notes": 0,
            "cards": 0,
            "artifacts": 0,
            "assessments": 0,
        },
        "overruns": [],
    }


def is_paced_session(session: dict | None) -> bool:
    pacing = (session or {}).get("pacing")
    return isinstance(pacing, dict) and pacing.get("paced") is True


def _wall_and_paused(session: dict, at: datetime) -> tuple[float, float, list[dict]]:
    """Return wall seconds inside active segments, paused seconds, and live segments."""

    status = session.get("status")
    segments = list(session.get("segments") or [])
    wall = 0.0
    paused = 0.0
    previous_end = None
    live_segments: list[dict] = []
    for index, segment in enumerate(segments):
        if not isinstance(segment, dict):
            continue
        start = parse_time(segment.get("started_at"))
        end = parse_time(segment.get("ended_at"))
        if start is None:
            continue
        if previous_end is not None:
            paused += max(0.0, (start - previous_end).total_seconds())
        if end is None and index == len(segments) - 1:
            end = at
        if end is None:
            previous_end = start
            continue
        if end < start:
            end = start
        wall += max(0.0, (end - start).total_seconds())
        previous_end = end
        live_segments.append({"started_at": iso(start), "ended_at": iso(end)})
    if status == "paused" and previous_end is not None:
        paused += max(0.0, (at - previous_end).total_seconds())
    return wall, paused, live_segments


def _event_stamps(session: dict, at: datetime | None = None) -> list[dict]:
    events = []
    for event in session.get("events") or []:
        if not isinstance(event, dict):
            continue
        timestamp = parse_time(event.get("timestamp"))
        if timestamp is None:
            continue
        if at is not None and timestamp > at:
            continue
        events.append({"timestamp": event.get("timestamp")})
    return events


def engaged_seconds_at(session: dict, at: datetime, idle_gap_seconds: float | None) -> int:
    wall, _paused, live_segments = _wall_and_paused(
        {**session, "segments": session.get("segments") or []}, at
    )
    if idle_gap_seconds is None:
        return int(wall)
    if not live_segments:
        return int(wall)
    events = _event_stamps(session, at=at)
    # Clamp segment endpoints to ``at`` (open segment already clamped above).
    segments = []
    for segment in live_segments:
        start = parse_time(segment["started_at"])
        end = parse_time(segment["ended_at"])
        if start is None or end is None:
            continue
        if start > at:
            continue
        end = min(end, at)
        if end <= start:
            continue
        segments.append({"started_at": iso(start), "ended_at": iso(end)})
    if not segments:
        return 0
    try:
        return int(engaged_seconds(segments, events, idle_gap_seconds))
    except ValueError:
        return int(wall)


def _session_engaged(session: dict, at: datetime, idle_gap_seconds: float | None) -> int:
    status = session.get("status")
    if status in {"finished", "interrupted"} and isinstance(session.get("active_seconds"), (int, float)):
        return int(session.get("active_seconds") or 0)
    return engaged_seconds_at(session, at, idle_gap_seconds)


def _effective_extension_values(state: dict, cfg: dict, events: list[dict],
                                at: datetime | None = None) -> tuple[float, int]:
    """Return effective time/depth extension totals for live/finished status.

    The session budget fields are updated before logging each extension event,
    so they are authoritative for status/budget snapshots (including the new
    event's ``resulting_budget``). Fall back to event summation only for older
    or manually constructed pacing state lacking those cumulative fields.
    """

    budget = state.get("budget") if isinstance(state.get("budget"), dict) else {}
    if at is None and (
        "time_extension_minutes" in budget or "depth_extension_count" in budget
    ):
        return (
            float(budget.get("time_extension_minutes", 0) or 0),
            int(budget.get("depth_extension_count", 0) or 0),
        )
    time_minutes = 0.0
    depth_count = 0
    for event in events:
        if not isinstance(event, dict) or event.get("type") != "pacing_extension":
            continue
        timestamp = parse_time(event.get("timestamp"))
        if at is not None and timestamp is not None and timestamp > at:
            continue
        data = event.get("data") or {}
        if data.get("override_type") == "depth":
            depth_count += 1
        elif data.get("override_type") == "time":
            minutes = data.get("minutes")
            if _is_number(minutes):
                time_minutes += float(minutes)
            else:
                time_minutes += float(budget.get("extension_minutes", cfg["extension_minutes"]))
    return time_minutes, depth_count


def effective_limits(state: dict, cfg: dict, events: list[dict] | None = None,
                     at: datetime | None = None) -> dict:
    budget = state.get("budget") if isinstance(state.get("budget"), dict) else {}
    limits = state.get("limits") if isinstance(state.get("limits"), dict) else {}
    depth_cycles = int(budget.get("depth_extension_cycles", cfg["depth_extension_cycles"]))
    _time_ext, depth_count = _effective_extension_values(state, cfg, events or [], at=at)
    increment = depth_count * depth_cycles
    return {
        "max_new_core_concepts": int(limits.get("max_new_core_concepts", cfg["max_new_core_concepts"])) + increment,
        "max_new_claims": int(limits.get("max_new_claims", cfg["max_new_claims"])) + increment,
        "max_new_terms": int(limits.get("max_new_terms", cfg["max_new_terms"])) + increment,
        "max_planned_teaching_cycles": int(limits.get("max_planned_teaching_cycles", cfg["max_planned_teaching_cycles"])) + increment,
        "prerequisite_repair_budget_minutes": float(limits.get("prerequisite_repair_budget_minutes", cfg["prerequisite_repair_budget_minutes"])),
        "max_prerequisite_repair_cycles": int(limits.get("max_prerequisite_repair_cycles", cfg["max_prerequisite_repair_cycles"])) + increment,
        "overload_max_repair_cycles": int(limits.get("overload_max_repair_cycles", cfg["overload"]["max_repair_cycles"])),
    }


def build_pacing_status(study, session: dict | None = None, at: datetime | None = None) -> dict:
    """Return live budget/phase/extensions/overload status without mutating state."""

    if session is None:
        session = study.current_session()
    policy = getattr(study, "policy", {}) or {}
    cfg = pacing_policy(policy)
    now = at or now_utc()
    idle_gap = getattr(study, "idle_gap_seconds", lambda: None)()
    base = {
        "session_id": session.get("id") if session else None,
        "mode": session.get("mode") if session else None,
        "session_status": session.get("status") if session else None,
    }
    if not session:
        return {
            **base,
            "schema_version": PACING_SCHEMA_VERSION,
            "paced": False,
            "legacy": True,
            "unphased": True,
            "label": "legacy/unphased",
            "state_machine": "legacy_unphased",
            "phase": None,
            "phase_history": [],
            "budget": None,
            "extensions": [],
            "overload": None,
            "prerequisite_repair": None,
            "limits": {},
        }
    wall, paused, _live = _wall_and_paused(session, now)
    engaged = _session_engaged(session, now, idle_gap)
    idle = max(0.0, wall - float(engaged)) if session.get("status") not in {"finished", "interrupted"} else max(0.0, wall - float(engaged))
    state = session.get("pacing")
    if not isinstance(state, dict) or state.get("paced") is not True:
        return {
            **base,
            "schema_version": PACING_SCHEMA_VERSION,
            "paced": False,
            "legacy": True,
            "unphased": True,
            "label": "legacy/unphased",
            "state_machine": "legacy_unphased",
            "note": "Legacy/unphased session: pacing state machine grandfathered; readable and finishable without retroactive failures.",
            "phase": None,
            "phase_history": [],
            "budget": None,
            "extensions": [],
            "overload": None,
            "prerequisite_repair": None,
            "limits": {},
            "wall_seconds": int(round(wall)),
            "paused_seconds": int(round(paused)),
            "idle_seconds": max(0, int(round(wall - engaged))),
            "active_seconds": engaged,
            "engaged_seconds": engaged,
            "active_learning_seconds": engaged,
            "overrun_seconds": 0,
            "time_breakdown": {
                "wall_seconds": int(round(wall)),
                "paused_seconds": int(round(paused)),
                "idle_seconds": max(0, int(round(wall - engaged))),
                "engaged_seconds": engaged,
                "active_learning_seconds": engaged,
                "overrun_seconds": 0,
            },
        }
    events = session.get("events") or []
    budget_state = state.get("budget") if isinstance(state.get("budget"), dict) else {}
    time_ext, depth_count = _effective_extension_values(state, cfg, events)
    base_checkpoint = float(budget_state.get("checkpoint_minutes", cfg["checkpoint_minutes"]))
    base_hard = float(budget_state.get("hard_limit_minutes", cfg["hard_limit_minutes"]))
    effective_checkpoint = base_checkpoint + time_ext
    effective_hard = base_hard + time_ext
    eff_ckpt_seconds = int(round(effective_checkpoint * 60))
    eff_hard_seconds = int(round(effective_hard * 60))
    overrun_seconds = max(0, engaged - eff_hard_seconds)
    active_learning_seconds = min(engaged, eff_hard_seconds)
    limits = effective_limits(state, cfg, events)
    budget = {
        "budget_minutes": budget_state.get("budget_minutes", cfg["default_minutes"]),
        "checkpoint_minutes": base_checkpoint,
        "hard_limit_minutes": base_hard,
        "effective_checkpoint_minutes": effective_checkpoint,
        "effective_hard_limit_minutes": effective_hard,
        "checkpoint_seconds": int(round(base_checkpoint * 60)),
        "hard_limit_seconds": int(round(base_hard * 60)),
        "effective_checkpoint_seconds": eff_ckpt_seconds,
        "effective_hard_limit_seconds": eff_hard_seconds,
        "extension_minutes": budget_state.get("extension_minutes", cfg["extension_minutes"]),
        "max_extensions": int(budget_state.get("max_extensions", cfg["max_extensions"])),
        "extensions_count": int(budget_state.get("extensions_count", 0) or 0),
        "time_extensions_count": int(budget_state.get("time_extensions_count", 0) or 0),
        "depth_extensions_count": int(budget_state.get("depth_extensions_count", 0) or 0),
        "time_extension_minutes": time_ext,
        "depth_extension_count": depth_count,
        "depth_extension_cycles": int(budget_state.get("depth_extension_cycles", cfg["depth_extension_cycles"])),
        "engaged_seconds": engaged,
        "engaged_minutes": round(engaged / 60.0, 2),
        "active_learning_seconds": active_learning_seconds,
        "active_learning_minutes": round(active_learning_seconds / 60.0, 2),
        "overrun_seconds": overrun_seconds,
        "overrun_minutes": round(overrun_seconds / 60.0, 2),
        "remaining_seconds": max(0, eff_hard_seconds - engaged),
        "remaining_minutes": round(max(0, eff_hard_seconds - engaged) / 60.0, 2),
        "checkpoint_remaining_seconds": max(0, eff_ckpt_seconds - engaged),
        "checkpoint_remaining_minutes": round(max(0, eff_ckpt_seconds - engaged) / 60.0, 2),
        "checkpoint_reached": engaged >= eff_ckpt_seconds,
        "hard_limit_reached": engaged >= eff_hard_seconds,
        "overrun": overrun_seconds > 0,
    }
    pending_pacing = state.get("prerequisite_repair") if isinstance(state.get("prerequisite_repair"), dict) else {}
    prereq_limits = limits
    repair_budget_seconds = int(round(
        (prereq_limits["prerequisite_repair_budget_minutes"] + time_ext) * 60
    ))
    repair_used = int(round(float(pending_pacing.get("used_seconds", 0) or 0)))
    overload = copy.deepcopy(state.get("overload") or {})
    if overload:
        overload.setdefault("active", False)
        overload.setdefault("repair_cycles_used", 0)
        overload.setdefault("repair_cycle_limit", int(cfg["overload"]["max_repair_cycles"]))
    prerequisite_repair = {
        **copy.deepcopy(pending_pacing),
        "budget_minutes": prereq_limits["prerequisite_repair_budget_minutes"],
        "effective_budget_minutes": prereq_limits["prerequisite_repair_budget_minutes"] + time_ext,
        "budget_seconds": repair_budget_seconds,
        "used_seconds": repair_used,
        "used_minutes": round(repair_used / 60.0, 2),
        "remaining_seconds": max(0, repair_budget_seconds - repair_used),
        "remaining_minutes": round(max(0, repair_budget_seconds - repair_used) / 60.0, 2),
        "max_cycles": int(pending_pacing.get("max_cycles", 0) or 0),
        "effective_max_cycles": int(prereq_limits["max_prerequisite_repair_cycles"]),
        "cycles": int(pending_pacing.get("cycles", 0) or 0),
    }
    return {
        **base,
        "schema_version": PACING_SCHEMA_VERSION,
        "paced": True,
        "legacy": False,
        "unphased": False,
        "label": state.get("phase"),
        "state_machine": "paced",
        "phase": state.get("phase"),
        "phase_history": copy.deepcopy(state.get("phase_history") or []),
        "budget": budget,
        "limits": limits,
        "planned_teaching_cycles": state.get("planned_teaching_cycles"),
        "extensions": copy.deepcopy(state.get("extensions") or []),
        "overload": overload,
        "prerequisite_repair": prerequisite_repair,
        "counts": copy.deepcopy(state.get("counts") or {}),
        "wall_seconds": int(round(wall)),
        "paused_seconds": int(round(paused)),
        "idle_seconds": max(0, int(round(wall - engaged))),
        "active_seconds": engaged,
        "engaged_seconds": engaged,
        "active_learning_seconds": active_learning_seconds,
        "overrun_seconds": overrun_seconds,
        "time_breakdown": {
            "wall_seconds": int(round(wall)),
            "paused_seconds": int(round(paused)),
            "idle_seconds": max(0, int(round(wall - engaged))),
            "engaged_seconds": engaged,
            "active_learning_seconds": active_learning_seconds,
            "overrun_seconds": overrun_seconds,
        },
    }


def legal_transition(from_phase: str, to_phase: str, entry: dict | None = None,
                     *, interrupted: bool = False) -> bool:
    if to_phase == "finished":
        if interrupted or (entry or {}).get("interrupted"):
            return from_phase in ACTIVE_PHASES
        return from_phase == "assessment"
    if to_phase == from_phase:
        return False
    return to_phase in LEGAL_TRANSITIONS.get(from_phase, set())


def record_phase_history(state: dict, to_phase: str, timestamp: str, reason: str,
                         *, auto: bool = False, trigger: str | None = None,
                         extra: dict | None = None) -> dict:
    history = state.setdefault("phase_history", [])
    if history and isinstance(history[-1], dict) and history[-1].get("exited_at") is None:
        history[-1]["exited_at"] = timestamp
    entry = {
        "phase": to_phase,
        "entered_at": timestamp,
        "exited_at": None,
        "reason": reason,
        "auto": bool(auto),
        "trigger": trigger,
    }
    if extra:
        entry.update(extra)
    history.append(entry)
    state["phase"] = to_phase
    return entry


def _instruction_guard(status: dict, action: str) -> None:
    budget = status.get("budget") or {}
    engaged = int(budget.get("engaged_seconds", 0) or 0)
    hard_seconds = int(budget.get("effective_hard_limit_seconds", 0) or 0)
    checkpoint_seconds = int(budget.get("effective_checkpoint_seconds", 0) or 0)
    if engaged >= hard_seconds:
        raise ValueError(
            f"hard limit reached ({engaged}s engaged >= {hard_seconds}s effective hard limit); "
            f"new/resumed instruction action {action!r} is blocked. Already-recorded assessments "
            "and consolidation remain allowed; log an explicit learner-approved extension with "
            "'pace extend --type time --learner-approved --reason ...' or move to consolidation."
        )
    if engaged >= checkpoint_seconds:
        raise ValueError(
            f"checkpoint reached ({engaged}s engaged >= {checkpoint_seconds}s effective checkpoint); "
            f"instruction action {action!r} requires moving instruction -> consolidation with "
            "'pace phase --phase consolidation --reason ...' or a learner-approved extension with "
            "'pace extend --type time --learner-approved --reason ...'."
        )


def check_instruction_guard(status: dict, action: str = "instruction") -> None:
    """Public guard used by resume/phase validation to block over-limit instruction."""

    _instruction_guard(status, action)


def pacing_guard_action(study, session: dict, action: str, *, target: str | None = None,
                        term: str | None = None, concepts: list[str] | None = None,
                        context: str | None = None, preview: bool = False,
                        at: datetime | None = None) -> dict | None:
    """Guard material/assessment actions and return pacing metadata for the event."""

    if not is_paced_session(session):
        return None
    policy = getattr(study, "policy", {}) or {}
    cfg = pacing_policy(policy)
    state = session["pacing"]
    now = at or now_utc()
    ts = iso(now)
    status = build_pacing_status(study, session, at=now)
    budget = status["budget"]
    phase = state.get("phase")
    meta = {
        "schema_version": PACING_SCHEMA_VERSION,
        "phase": phase,
        "action": action,
        "at": ts,
        "engaged_seconds": status["engaged_seconds"],
        "effective_checkpoint_seconds": budget["effective_checkpoint_seconds"],
        "effective_hard_limit_seconds": budget["effective_hard_limit_seconds"],
    }
    diagnostic = (action == "assess" and (context == "diagnostic" or preview))
    overload = state.get("overload") if isinstance(state.get("overload"), dict) else {}

    if phase == "finished":
        raise ValueError("cannot record learning actions after the session finished")
    if phase == "orientation" and action in TEACHING_ACTIONS and not diagnostic:
        _instruction_guard(status, action)
        prior = state["phase"]
        entry = record_phase_history(
            state, "instruction", ts,
            f"automatic orientation -> instruction on first teaching action ({action})",
            auto=True, trigger=action,
            extra={"event_seq": len(session.get("events") or [])},
        )
        meta["phase"] = "instruction"
        meta["auto_transition"] = {
            "from": prior,
            "to": "instruction",
            "entered_at": entry["entered_at"],
            "reason": entry["reason"],
            "auto": True,
        }
        phase = "instruction"

    if overload.get("active"):
        if phase == "instruction":
            raise ValueError(
                "learner overload is active: resume of instruction is blocked; new material must "
                "stay in consolidation/wrap-up (only one simplified repair cycle for the overloaded concept)"
            )
        if action in GLOSSARY_MUTATION_ACTIONS:
            raise ValueError(
                "learner overload is active: introducing or changing glossary material is blocked; "
                "consolidation/wrap-up or the one allowed overload repair cycle only"
            )
        if action == "assess" and not diagnostic:
            allowed = list(overload.get("concepts") or [])
            used = concepts or []
            outside = [item for item in used if item not in allowed]
            if outside:
                raise ValueError(
                    "learner overload is active: new assessment material is blocked; only the "
                    f"overloaded concept(s) {', '.join(allowed) or 'none'} may be targeted, got {', '.join(outside)}"
                )

    limits = status.get("limits") or effective_limits(state, cfg, session.get("events") or [])
    counts = state.setdefault("counts", {})
    counts.setdefault("new_core_concepts", [])
    counts.setdefault("new_terms", [])
    counts.setdefault("new_claims", 0)
    counts.setdefault("notes", 0)
    counts.setdefault("cards", 0)
    counts.setdefault("artifacts", 0)
    counts.setdefault("assessments", 0)

    if phase == "instruction" and action in TEACHING_ACTIONS and not diagnostic:
        _instruction_guard(status, action)

    if phase in {"consolidation", "assessment"}:
        if action in GLOSSARY_MUTATION_ACTIONS:
            raise ValueError(
                "new or changed glossary material after consolidation is blocked; stay in consolidation/assessment "
                "wrap-up or return to instruction explicitly with 'pace phase --phase instruction --reason ...' "
                "(and a learner-approved extension if the checkpoint is reached)"
            )
        role = "consolidation" if phase == "consolidation" else "assessment"
        if overload.get("active"):
            role = "overload_repair" if int(overload.get("repair_cycles_used", 0) or 0) > 0 else "overload_consolidation"
    elif phase == "instruction":
        role = "instruction"
    elif phase == "orientation":
        role = "orientation_diagnostic"
    else:
        raise ValueError(f"learning action {action!r} is not allowed in phase {phase!r}")

    if action == "assess" and not diagnostic:
        resolved = list(concepts or [])
        if not resolved:
            resolved = [f"outcome:{target}:interview_ready"]
        new_concepts = [item for item in resolved if item not in counts["new_core_concepts"]]
        if new_concepts and len(counts["new_core_concepts"]) + len(new_concepts) > int(limits["max_new_core_concepts"]):
            raise ValueError(
                "planned new core material limit reached "
                f"({limits['max_new_core_concepts']} core concept(s)); log an explicit learner-approved "
                "depth override with 'pace extend --type depth --learner-approved --reason ...' or consolidate."
            )
        for item in new_concepts:
            counts["new_core_concepts"].append(item)
        counts["assessments"] = int(counts.get("assessments", 0)) + 1
    elif action == "glossary_add":
        term_key = str(term or "").strip().casefold()
        if term_key and term_key not in counts["new_terms"]:
            if len(counts["new_terms"]) >= int(limits["max_new_terms"]):
                raise ValueError(
                    "new glossary term limit reached "
                    f"({limits['max_new_terms']} term(s)); log a learner-approved depth override or consolidate."
                )
            counts["new_terms"].append(term_key)
    elif action in {"glossary_update", "glossary_archive"}:
        # Editing/archiving terminology is material activity under the same
        # phase/checkpoint/overload guards, but does not add a new term count.
        pass
    elif action in {"note", "flashcard"}:
        if int(counts.get("new_claims", 0)) >= int(limits["max_new_claims"]):
            raise ValueError(
                "new material/claim limit reached "
                f"({limits['max_new_claims']} claim(s)); log a learner-approved depth override or consolidate."
            )
        counts["new_claims"] = int(counts.get("new_claims", 0)) + 1
        if action == "note":
            counts["notes"] = int(counts.get("notes", 0)) + 1
        else:
            counts["cards"] = int(counts.get("cards", 0)) + 1
    elif action == "artifact":
        counts["artifacts"] = int(counts.get("artifacts", 0)) + 1

    if phase in {"consolidation", "assessment"} and overrun_conditions(status):
        maybe_record_overrun(
            study, session, status, threshold="hard_limit",
            source=f"action:{action}", at=now,
            key=f"hard_limit:action:{ts}:{action}",
        )
    meta.update({
        "phase": state.get("phase"),
        "role": role,
        "new_core_concepts": len(counts["new_core_concepts"]),
        "new_terms": len(counts["new_terms"]),
        "new_claims": int(counts.get("new_claims", 0)),
        "overload_active": bool(overload.get("active")),
        "explanation": (
            "consolidation/assessment wrap-up"
            if phase in {"consolidation", "assessment"} else
            ("diagnostic orientation check" if role == "orientation_diagnostic" else "instruction material")
        ),
    })
    return meta


def overrun_conditions(status: dict | None) -> bool:
    budget = (status or {}).get("budget") or {}
    return int(budget.get("overrun_seconds", 0) or 0) > 0


def maybe_record_overrun(study, session: dict, status: dict | None, *, threshold: str,
                         source: str, at: datetime | None = None,
                         key: str | None = None, explained: bool = False,
                         extra: dict | None = None) -> dict | None:
    if not is_paced_session(session):
        return None
    status = status or build_pacing_status(study, session, at=at or now_utc())
    budget = status.get("budget") or {}
    if threshold == "checkpoint":
        limit_seconds = int(budget.get("effective_checkpoint_seconds", 0) or 0)
    else:
        limit_seconds = int(budget.get("effective_hard_limit_seconds", 0) or 0)
    engaged = int(budget.get("engaged_seconds", 0) or 0)
    over_seconds = max(0, engaged - limit_seconds)
    violation_key = key or f"{threshold}:{source}"
    for event in session.get("events") or []:
        if (
            isinstance(event, dict)
            and event.get("type") == "session_overrun"
            and (event.get("data") or {}).get("violation_key") == violation_key
        ):
            return None
    timestamp = iso(at or now_utc())
    event_id = uuid.uuid4().hex[:12]
    run_targets = list(session.get("targets") or [])
    extra_fields = dict(extra or {})
    severity = extra_fields.pop("severity", "high")
    data = health_data(
        "session_overrun",
        severity=severity or "high",
        status="open",
        origin="pacing",
        dedupe_key=f"session_overrun:{session['id']}:{violation_key}",
        links={"sessions": [session["id"]], "targets": run_targets},
        threshold=threshold,
        engaged_seconds=engaged,
        limit_seconds=limit_seconds,
        over_seconds=over_seconds,
        phase=status.get("phase"),
        explained=bool(explained),
        source=source,
        violation_key=violation_key,
        timestamp=timestamp,
        **extra_fields,
    )
    event = study.log_activity(
        session, "session_overrun",
        f"Session {threshold.replace('_', ' ')} overrun: {engaged}s engaged > {limit_seconds}s limit (+{over_seconds}s)",
        run_targets, data, timestamp=timestamp, event_id=event_id,
    )
    state = session.get("pacing") if isinstance(session.get("pacing"), dict) else None
    if state is not None:
        state.setdefault("overruns", []).append({
            "threshold": threshold,
            "engaged_seconds": engaged,
            "limit_seconds": limit_seconds,
            "over_seconds": over_seconds,
            "phase": status.get("phase"),
            "explained": bool(explained),
            "source": source,
            "event_id": event.get("event_id"),
            "timestamp": timestamp,
        })
    return event


def _extension_totals_prefix(events: list[dict], end_index: int) -> tuple[float, int, int]:
    """Return extension totals from pacing_extension events before ``end_index``."""

    time_minutes = 0.0
    depth = 0
    total = 0
    for event in events[:max(0, int(end_index))]:
        if not isinstance(event, dict) or event.get("type") != "pacing_extension":
            continue
        data = event.get("data") or {}
        total += 1
        if data.get("override_type") == "depth":
            depth += 1
        elif data.get("override_type") == "time":
            minutes = data.get("minutes")
            if _is_number(minutes):
                time_minutes += float(minutes)
    return time_minutes, depth, total


def _extension_totals_at(events: list[dict], at: datetime | None) -> tuple[float, int, int]:
    """Return time extension minutes, depth count, and total extension count at ``at``."""

    time_minutes = 0.0
    depth = 0
    total = 0
    for event in events:
        if not isinstance(event, dict) or event.get("type") != "pacing_extension":
            continue
        timestamp = parse_time(event.get("timestamp"))
        if at is not None and timestamp is not None and timestamp > at:
            continue
        data = event.get("data") or {}
        total += 1
        if data.get("override_type") == "depth":
            depth += 1
        elif data.get("override_type") == "time":
            minutes = data.get("minutes")
            if _is_number(minutes):
                time_minutes += float(minutes)
    return time_minutes, depth, total


def evaluate_pacing_violations(study, session: dict, *, at: datetime | None = None) -> list[dict]:
    """Derive reviewable pacing violations (invalid histories, overruns, limits)."""

    pacing = session.get("pacing")
    if not isinstance(pacing, dict) or pacing.get("paced") is not True:
        return []
    policy = getattr(study, "policy", {}) or {}
    cfg = pacing_policy(policy)
    idle_gap = getattr(study, "idle_gap_seconds", lambda: None)()
    now = at or now_utc()
    state = pacing
    violations: list[dict] = []

    def add(kind: str, severity: str, detail: str, *, key: str | None = None,
            threshold: str | None = None, event_id: str | None = None) -> None:
        violations.append({
            "kind": kind,
            "severity": severity,
            "detail": detail,
            "key": key or f"{kind}:{len(violations)}",
            "threshold": threshold,
            "event_id": event_id,
        })

    history = state.get("phase_history")
    if not isinstance(history, list) or not history:
        add("illegal_phase_history", "high", "session pacing phase_history is missing or empty")
        history = []
    valid_history = []
    for index, entry in enumerate(history):
        if not isinstance(entry, dict):
            add("illegal_phase_history", "high", f"phase_history[{index}] must be an object")
            continue
        phase = entry.get("phase")
        if phase not in PHASES:
            add("illegal_phase_history", "high", f"phase_history[{index}] has unknown phase {phase!r}")
            continue
        stamp = parse_time(entry.get("entered_at"))
        if stamp is None:
            add("illegal_phase_history", "high", f"phase_history[{index}] ({phase}) has invalid entered_at")
            continue
        if not isinstance(entry.get("reason"), str) or not entry.get("reason").strip():
            add("illegal_phase_history", "high", f"phase_history[{index}] ({phase}) is missing a transition reason")
        if entry.get("exited_at") is not None and parse_time(entry.get("exited_at")) is None:
            add("illegal_phase_history", "high", f"phase_history[{index}] ({phase}) has invalid exited_at")
        valid_history.append((index, phase, stamp, entry))
    if valid_history and valid_history[0][1] != "preflight":
        add(
            "illegal_phase_history", "high",
            f"paced learn session phase_history must begin with preflight, got {valid_history[0][1]!r}",
        )
    for previous, current in zip(valid_history, valid_history[1:]):
        if previous[1] == "preflight" and current[1] != "orientation":
            add(
                "illegal_phase_history", "high",
                f"illegal phase transition preflight -> {current[1]} (must be orientation)",
            )
        if current[2] < previous[2]:
            add(
                "illegal_phase_history", "high",
                f"phase_history timestamps are not monotonic: {previous[1]} at {previous[3].get('entered_at')} "
                f"precedes {current[1]} at {current[3].get('entered_at')}",
            )
        from_phase, to_phase = previous[1], current[1]
        entry = current[3]
        if not legal_transition(
            from_phase, to_phase, entry, interrupted=bool(entry.get("interrupted"))
        ):
            add(
                "illegal_phase_history", "high",
                f"illegal phase transition {from_phase} -> {to_phase} recorded in phase_history",
            )
    if valid_history:
        last = valid_history[-1]
        if state.get("phase") != last[1]:
            add(
                "illegal_phase_history", "high",
                f"session pacing phase {state.get('phase')!r} disagrees with last phase_history entry {last[1]!r}",
            )
        if session.get("status") in {"finished", "interrupted"} and last[1] != "finished":
            add(
                "illegal_phase_history", "high",
                f"closed session ({session.get('status')}) does not end in phase 'finished' (last {last[1]!r})",
            )
        if session.get("status") in {"active", "paused"} and last[1] == "finished":
            add(
                "illegal_phase_history", "high",
                "active/paused session records phase 'finished'",
            )
    else:
        add("illegal_phase_history", "high", "session pacing has no valid phase_history entries")

    events = session.get("events") or []
    base_budget = state.get("budget") if isinstance(state.get("budget"), dict) else {}
    base_checkpoint = float(base_budget.get("checkpoint_minutes", cfg["checkpoint_minutes"]))
    base_hard = float(base_budget.get("hard_limit_minutes", cfg["hard_limit_minutes"]))
    max_extensions = int(base_budget.get("max_extensions", cfg["max_extensions"]))
    extension_step = float(base_budget.get("extension_minutes", cfg["extension_minutes"]))
    depth_cycles = int(base_budget.get("depth_extension_cycles", cfg["depth_extension_cycles"]))

    # Validate explicit phase_transition events against the recorded history.
    history_pairs = [
        (previous[1], current[1]) for previous, current in zip(valid_history, valid_history[1:])
    ]
    for event in events:
        if not isinstance(event, dict) or event.get("type") != "phase_transition":
            continue
        data = event.get("data") or {}
        from_phase = data.get("from_phase")
        to_phase = data.get("to_phase") or data.get("phase")
        if from_phase not in PHASES or to_phase not in PHASES:
            add(
                "illegal_phase_history", "high",
                f"phase_transition event {event.get('event_id')} has invalid phases {from_phase!r} -> {to_phase!r}",
            )
            continue
        interrupted = bool(data.get("interrupted"))
        if not legal_transition(from_phase, to_phase, data, interrupted=interrupted):
            add(
                "illegal_phase_history", "high",
                f"phase_transition event {event.get('event_id')} records illegal transition {from_phase} -> {to_phase}",
            )
        elif (from_phase, to_phase) not in history_pairs:
            add(
                "illegal_phase_history", "high",
                f"phase_transition event {event.get('event_id')} transition {from_phase} -> {to_phase} "
                "does not match recorded phase_history",
            )
        if parse_time(event.get("timestamp")) is None:
            add(
                "illegal_phase_history", "high",
                f"phase_transition event {event.get('event_id')} has invalid timestamp",
            )

    # Validate structured pacing_extension events and approval/bounds.
    extension_events = [
        event for event in events
        if isinstance(event, dict) and event.get("type") == "pacing_extension"
    ]
    if len(extension_events) > max_extensions:
        add(
            "pacing_extension_invalid", "high",
            f"{len(extension_events)} pacing_extension event(s) exceed max_extensions={max_extensions}",
        )
    for event in extension_events:
        data = event.get("data") or {}
        event_id = event.get("event_id")
        if data.get("learner_approved") is not True or not str(data.get("reason") or "").strip():
            add(
                "pacing_extension_invalid", "high",
                f"pacing_extension event {event_id} must record learner approval and a reason",
            )
        override_type = data.get("override_type") or data.get("type")
        if override_type not in {"time", "depth"}:
            add(
                "pacing_extension_invalid", "high",
                f"pacing_extension event {event_id} has invalid override_type {override_type!r}",
            )
        elif override_type == "time":
            minutes = data.get("minutes")
            if not _is_number(minutes) or float(minutes) <= 0:
                add(
                    "pacing_extension_invalid", "high",
                    f"pacing_extension event {event_id} time extension has invalid minutes {minutes!r}",
                )
            elif float(minutes) > extension_step + 1e-9:
                add(
                    "pacing_extension_invalid", "high",
                    f"pacing_extension event {event_id} exceeds bounded increment {extension_step}m",
                )
        if not isinstance(data.get("resulting_budget"), dict):
            add(
                "pacing_extension_invalid", "high",
                f"pacing_extension event {event_id} is missing resulting_budget",
            )
        if parse_time(event.get("timestamp")) is None:
            add(
                "pacing_extension_invalid", "high",
                f"pacing_extension event {event_id} has invalid timestamp",
            )

    # Validate overload behavior and one-repair-cycle limit.
    overload_events = [
        (index, event) for index, event in enumerate(events)
        if isinstance(event, dict) and event.get("type") == "learner_overload"
    ]
    overload_repair_events = [
        (index, event) for index, event in enumerate(events)
        if isinstance(event, dict)
        and event.get("type") == "prerequisite_repair"
        and (event.get("data") or {}).get("repair_type") == "overload"
    ]
    overload_limit = int(cfg["overload"]["max_repair_cycles"])
    overload_concepts: list[str] = []
    overload_count_before: dict[int, int] = {}
    overload_count = 0
    for index, event in overload_events:
        data = event.get("data") or {}
        overload_count += 1
        overload_count_before[index] = overload_count
        concept = data.get("concept")
        if isinstance(concept, str) and concept.strip() and concept not in overload_concepts:
            overload_concepts.append(concept)
        if not isinstance(concept, str) or not concept.strip():
            add("overload_invalid", "high", f"learner_overload event {event.get('event_id')} requires a concept")
        if not str(data.get("reason") or "").strip():
            add("overload_invalid", "high", f"learner_overload event {event.get('event_id')} requires a reason")
        expected_phase = "consolidation"
        if (data.get("phase") or data.get("to_phase")) != expected_phase:
            add(
                "overload_invalid", "high",
                f"learner_overload event {event.get('event_id')} must move/keep instruction in consolidation",
            )
    if len(overload_repair_events) > overload_limit:
        add(
            "overload_repair_limit", "high",
            f"{len(overload_repair_events)} overload repair cycle(s) exceed limit of {overload_limit}; "
            "a second overload or additional repair must move to consolidation/wrap-up",
        )
    for index, event in overload_repair_events:
        prior_overloads = sum(1 for oi, _ in overload_events if oi < index)
        if prior_overloads == 0:
            add(
                "overload_invalid", "high",
                f"overload repair event {event.get('event_id')} has no prior learner_overload event",
            )
        elif prior_overloads > 1:
            add(
                "overload_repair_limit", "high",
                f"overload repair event {event.get('event_id')} occurred after a second overload; wrap-up only",
            )
        data = event.get("data") or {}
        concept = data.get("concept")
        if overload_concepts and concept not in overload_concepts:
            add(
                "overload_invalid", "high",
                f"overload repair event {event.get('event_id')} targets {concept!r}, outside overloaded concept(s) "
                f"{', '.join(overload_concepts)}",
            )
        if parse_time(event.get("timestamp")) is None:
            add("overload_invalid", "high", f"overload repair event {event.get('event_id')} has invalid timestamp")

    # Validate prerequisite repair budgets and cycles.
    prereq_state = state.get("prerequisite_repair") if isinstance(state.get("prerequisite_repair"), dict) else {}
    bound_prereqs = [str(item) for item in (prereq_state.get("prerequisites") or []) if item]
    prereq_base_cycles = int(prereq_state.get("max_cycles", 0) or 0)
    prereq_base_budget = float(prereq_state.get("budget_minutes", cfg["prerequisite_repair_budget_minutes"]))
    prereq_repairs = [
        event for event in events
        if isinstance(event, dict)
        and event.get("type") == "prerequisite_repair"
        and (event.get("data") or {}).get("repair_type") != "overload"
    ]
    first_overload_index = min((index for index, _event in overload_events), default=None)
    if first_overload_index is not None:
        for event_index, event in enumerate(events):
            if (
                isinstance(event, dict)
                and event.get("type") == "prerequisite_repair"
                and (event.get("data") or {}).get("repair_type") != "overload"
                and event_index > first_overload_index
            ):
                add(
                    "overload_material", "high",
                    f"prerequisite repair event {event.get('event_id')} is not allowed after learner overload; "
                    "only the overloaded concept repair cycle is permitted",
                )
    used_seconds = 0.0
    cycles = 0
    for event in prereq_repairs:
        data = event.get("data") or {}
        event_id = event.get("event_id")
        timestamp = parse_time(event.get("timestamp"))
        try:
            event_index = events.index(event)
        except ValueError:
            event_index = len(events)
        prerequisite = data.get("prerequisite")
        minutes = data.get("minutes")
        if not isinstance(prerequisite, str) or not prerequisite.strip():
            add("prerequisite_repair_invalid", "high", f"prerequisite_repair event {event_id} requires a prerequisite")
        elif bound_prereqs and prerequisite not in bound_prereqs:
            add(
                "prerequisite_repair_invalid", "high",
                f"prerequisite_repair event {event_id} targets {prerequisite!r}, not a bound preflight primer "
                f"prerequisite ({', '.join(bound_prereqs)})",
            )
        if not bound_prereqs:
            add(
                "prerequisite_repair_invalid", "high",
                f"prerequisite_repair event {event_id} recorded without a bounded preflight primer plan",
            )
        if not _is_number(minutes) or float(minutes) <= 0:
            add(
                "prerequisite_repair_invalid", "high",
                f"prerequisite_repair event {event_id} requires positive minutes",
            )
            continue
        cycles += 1
        used_seconds += float(minutes) * 60.0
        time_ext, depth_ext, _ = _extension_totals_prefix(events, event_index)
        budget_seconds = (prereq_base_budget + time_ext) * 60.0
        cycle_limit = prereq_base_cycles + depth_ext * depth_cycles
        if cycles > cycle_limit:
            add(
                "prerequisite_repair_budget", "high",
                f"prerequisite repair cycle {cycles} exceeds bounded limit {cycle_limit} "
                f"(event {event_id}); log a learner-approved depth override or consolidate",
            )
        if used_seconds > budget_seconds + 1e-9:
            add(
                "prerequisite_repair_budget", "high",
                f"prerequisite repair used {round(used_seconds / 60.0, 2)}m exceeds bounded budget "
                f"{round(budget_seconds / 60.0, 2)}m (event {event_id}); log a learner-approved time extension or consolidate",
            )

    # Helper phase/history resolution using recorded event sequence when present.
    indexed_history = []
    for count, (index, phase, stamp, entry) in enumerate(valid_history):
        seq = entry.get("event_seq")
        indexed_history.append((count, index, phase, stamp, entry, seq))
    use_sequence = any(item[5] is not None for item in indexed_history)

    def phase_at(timestamp: datetime | None, event_index: int | None = None) -> str | None:
        if use_sequence and event_index is not None:
            resolved = None
            for _count, _index, phase, _stamp, _entry, seq in indexed_history:
                if seq is None:
                    continue
                if int(seq) <= int(event_index):
                    resolved = phase
                else:
                    break
            if resolved is not None:
                return resolved
        if timestamp is None:
            return None
        resolved = None
        for _count, _index, phase, stamp, _entry, _seq in indexed_history:
            if stamp <= timestamp:
                resolved = phase
            else:
                break
        return resolved

    for overload_index, event in overload_events:
        overload_stamp = parse_time(event.get("timestamp"))
        resolved_overload_phase = phase_at(overload_stamp, overload_index)
        if resolved_overload_phase != "consolidation":
            add(
                "illegal_phase_history", "high",
                f"learner_overload event {event.get('event_id')} resolved to phase "
                f"{resolved_overload_phase!r}, not consolidation",
            )
    consolidation_stamps = [
        stamp for _index, phase, stamp, _entry in valid_history if phase == "consolidation"
    ]
    first_consolidation = min(consolidation_stamps) if consolidation_stamps else None
    first_consolidation_seq = None
    for _count, _index, phase, _stamp, entry, seq in indexed_history:
        if phase == "consolidation" and seq is not None:
            first_consolidation_seq = int(seq)
            break
    overload_start = None
    overload_start_index = None
    for index, _event in overload_events:
        if overload_start_index is None or index < overload_start_index:
            overload_start_index = index
    for _index, event in overload_events:
        stamp = parse_time(event.get("timestamp"))
        if stamp is not None and (overload_start is None or stamp < overload_start):
            overload_start = stamp

    def after_consolidation(event_index: int, stamp: datetime) -> bool:
        if first_consolidation_seq is not None:
            return event_index >= first_consolidation_seq
        return first_consolidation is not None and stamp >= first_consolidation

    def after_overload(event_index: int, stamp: datetime) -> bool:
        if overload_start_index is not None:
            return event_index > overload_start_index
        return overload_start is not None and stamp >= overload_start

    # Evaluate material/assessment events at their timestamps.
    for event_index, event in enumerate(events):
        if not isinstance(event, dict):
            continue
        event_type = event.get("type")
        if event_type not in MATERIAL_EVENT_TYPES:
            continue
        event_id = event.get("event_id")
        stamp = parse_time(event.get("timestamp"))
        if stamp is None:
            add("illegal_phase_history", "high", f"material event {event_id} has invalid timestamp")
            continue
        data = event.get("data") or {}
        meta = data.get("pacing") if isinstance(data.get("pacing"), dict) else None
        resolved_phase = phase_at(stamp, event_index)
        diagnostic = event_type == "assessment" and (
            data.get("context") == "diagnostic" or data.get("preview") is True
        )
        if isinstance(meta, dict) and meta.get("phase") and resolved_phase and meta.get("phase") != resolved_phase:
            add(
                "illegal_phase_history", "high",
                f"material event {event_type} {event_id} records phase {meta.get('phase')!r} but phase_history is {resolved_phase!r}",
            )
        if resolved_phase == "finished":
            add(
                "material_after_consolidation", "high",
                f"material event {event_type} {event_id} was recorded after the session finished",
            )
            continue

        # Material introduced after consolidation needs an explanation/extension.
        meta_engaged = None
        if isinstance(meta, dict) and _is_number(meta.get("engaged_seconds")):
            meta_engaged = int(float(meta.get("engaged_seconds")))
        if after_consolidation(event_index, stamp) and not diagnostic:
            if resolved_phase in {"consolidation", "assessment", "finished"}:
                if event_type in GLOSSARY_MUTATION_ACTIONS:
                    add(
                        "material_after_consolidation", "high",
                        f"new or changed glossary material event {event_id} after consolidation without an instruction extension",
                    )
                else:
                    explained = bool(
                        isinstance(meta, dict)
                        and meta.get("phase") == resolved_phase
                        and (
                            meta.get("role") in {resolved_phase, "consolidation", "assessment"}
                            or meta.get("role") in OVERLOAD_REPAIR_ROLES
                        )
                    )
                    if not explained:
                        add(
                            "material_after_consolidation", "high",
                            f"material event {event_type} {event_id} after consolidation lacks a valid "
                            "consolidation/assessment explanation or learner-approved extension",
                        )
            elif resolved_phase == "instruction":
                time_ext, _depth, _count = _extension_totals_prefix(events, event_index)
                eff_checkpoint_seconds = int(round((base_checkpoint + time_ext) * 60))
                eff_hard_seconds = int(round((base_hard + time_ext) * 60))
                engaged_at_event = (
                    meta_engaged if meta_engaged is not None
                    else engaged_seconds_at(session, stamp, idle_gap)
                )
                if engaged_at_event >= eff_hard_seconds:
                    add(
                        "hard_limit_overrun", "high",
                        f"material event {event_type} {event_id} after consolidation at {engaged_at_event}s "
                        f"exceeds hard limit {eff_hard_seconds}s without learner-approved extension",
                        key=f"hard_limit:event:{event_id}",
                        threshold="hard_limit",
                        event_id=event_id,
                    )
                elif engaged_at_event >= eff_checkpoint_seconds:
                    add(
                        "checkpoint_overrun", "high",
                        f"material event {event_type} {event_id} after consolidation at {engaged_at_event}s "
                        f"exceeds checkpoint {eff_checkpoint_seconds}s without learner-approved extension",
                        key=f"checkpoint:event:{event_id}",
                        threshold="checkpoint",
                        event_id=event_id,
                    )
            elif resolved_phase in {"orientation", "preflight"}:
                add(
                    "material_after_consolidation", "high",
                    f"material event {event_type} {event_id} after consolidation resolved to phase {resolved_phase!r}",
                )

        # Instruction budget guard violations at instruction material events.
        if resolved_phase == "instruction" and not diagnostic:
            time_ext, _depth, _count = _extension_totals_prefix(events, event_index)
            eff_checkpoint_seconds = int(round((base_checkpoint + time_ext) * 60))
            eff_hard_seconds = int(round((base_hard + time_ext) * 60))
            engaged_at_event = (
                meta_engaged if meta_engaged is not None
                else engaged_seconds_at(session, stamp, idle_gap)
            )
            if engaged_at_event >= eff_hard_seconds:
                add(
                    "hard_limit_overrun", "high",
                    f"instruction material event {event_type} {event_id} at {engaged_at_event}s "
                    f"exceeded effective hard limit {eff_hard_seconds}s without learner-approved extension",
                    key=f"hard_limit:event:{event_id}",
                    threshold="hard_limit",
                    event_id=event_id,
                )
            elif engaged_at_event >= eff_checkpoint_seconds:
                add(
                    "checkpoint_overrun", "high",
                    f"instruction material event {event_type} {event_id} at {engaged_at_event}s "
                    f"exceeded checkpoint {eff_checkpoint_seconds}s without learner-approved extension",
                    key=f"checkpoint:event:{event_id}",
                    threshold="checkpoint",
                    event_id=event_id,
                )

        # Overload must stop new material and new core concepts.
        if after_overload(event_index, stamp) and not diagnostic:
            if resolved_phase == "instruction":
                add(
                    "overload_material", "high",
                    f"instruction material event {event_type} {event_id} occurred after learner overload stopped new material",
                )
            if event_type in GLOSSARY_MUTATION_ACTIONS:
                add(
                    "overload_material", "high",
                    f"new or changed glossary material event {event_id} recorded after learner overload stopped new material",
                )
            if event_type == "assessment":
                concepts = list(data.get("concepts") or [])
                if data.get("concept") and data.get("concept") not in concepts:
                    concepts.insert(0, data["concept"])
                outside = [item for item in concepts if overload_concepts and item not in overload_concepts]
                if outside:
                    add(
                        "overload_material", "high",
                        f"assessment event {event_id} after learner overload targets new concept(s) "
                        f"{', '.join(outside)}; only the overloaded concept may be repaired",
                    )

    # Final hard-limit / checkpoint overrun based on actual engaged time.
    if session.get("status") != "interrupted":
        all_time_ext, _all_depth, _all_count = _extension_totals_at(events, None)
        eff_hard_seconds = int(round((base_hard + all_time_ext) * 60))
        eff_checkpoint_seconds = int(round((base_checkpoint + all_time_ext) * 60))
        engaged_final = build_pacing_status(study, session, at=now)["engaged_seconds"]
        if engaged_final > eff_hard_seconds:
            add(
                "hard_limit_overrun", "high",
                f"session engaged time {engaged_final}s exceeds effective hard limit "
                f"{eff_hard_seconds}s without learner-approved extension or override",
                key="hard_limit:final",
                threshold="hard_limit",
            )
        if state.get("phase") == "instruction" and engaged_final >= eff_checkpoint_seconds:
            add(
                "checkpoint_overrun", "high",
                f"instruction phase remained active at {engaged_final}s, reaching/exceeding the "
                f"effective checkpoint {eff_checkpoint_seconds}s without moving to consolidation "
                "or logging a learner-approved extension",
                key="checkpoint:final",
                threshold="checkpoint",
            )

    return violations


class PacingMixin:
    """CLI/API operations for phase transitions, extensions, overload, and repair."""

    def pacing_status(self, session: dict | None = None, at: datetime | None = None) -> dict:
        return build_pacing_status(self, session, at=at)

    def pacing_current_payload(self, session: dict | None = None) -> dict:
        status = self.pacing_status(session)
        return {
            "phase": status.get("phase"),
            "phase_history": status.get("phase_history") or [],
            "budget": status.get("budget"),
            "extensions": status.get("extensions") or [],
            "overload": status.get("overload"),
            "prerequisite_repair": status.get("prerequisite_repair"),
            "pacing": status,
            "legacy_unphased": bool(status.get("legacy")),
            "pacing_label": status.get("label"),
        }

    def _require_paced_session(self, *, active_only: bool = False) -> dict:
        session = self.current_session()
        if not session:
            raise ValueError("pacing actions require an active or paused learn session")
        if active_only and session.get("status") != "active":
            raise ValueError("this pacing action requires an active session (resume it first)")
        if session.get("status") not in {"active", "paused"}:
            raise ValueError("pacing actions require an active or paused learn session")
        if not is_paced_session(session):
            raise ValueError(
                "session is legacy/unphased; the pacing state machine is grandfathered and not enforced"
            )
        return session

    def pace_phase(self, phase: str, reason: str | None = None,
                   target: str | None = None, request_id: str | None = None) -> dict:
        def operation():
            session = self._require_paced_session()
            if phase not in TARGET_PHASES:
                raise ValueError(f"phase must be one of {', '.join(TARGET_PHASES)}; use finish to close the session")
            state = session["pacing"]
            from_phase = state.get("phase")
            if from_phase == phase:
                raise ValueError(f"session is already in phase {phase!r}")
            if not legal_transition(from_phase, phase):
                allowed = sorted(LEGAL_TRANSITIONS.get(from_phase, set())) or ["finished"]
                raise ValueError(
                    f"illegal phase transition {from_phase} -> {phase}; allowed next phase(s): "
                    f"{', '.join(allowed)}"
                )
            now = now_utc()
            timestamp = iso(now)
            status = build_pacing_status(self, session, at=now)
            overload = state.get("overload") if isinstance(state.get("overload"), dict) else {}
            if phase == "instruction" and overload.get("active"):
                raise ValueError(
                    "learner overload is active: resume/entry into instruction is blocked; "
                    "stay in consolidation/wrap-up (only one simplified repair cycle may target the overloaded concept)"
                )
            if phase == "instruction":
                _instruction_guard(status, "phase transition")
            reason_text = (reason or "").strip() or f"explicit phase transition to {phase}"
            entry = record_phase_history(
                state, phase, timestamp, reason_text, auto=False, trigger="pace_phase",
                extra={"event_seq": len(session.get("events") or [])},
            )
            if target:
                entry["target"] = target
            data = {
                "schema_version": PACING_SCHEMA_VERSION,
                "from_phase": from_phase,
                "to_phase": phase,
                "phase": phase,
                "reason": reason_text,
                "auto": False,
                "trigger": "pace_phase",
                "timestamp": timestamp,
                "engaged_seconds": status.get("engaged_seconds"),
                "effective_checkpoint_seconds": (status.get("budget") or {}).get("effective_checkpoint_seconds"),
                "effective_hard_limit_seconds": (status.get("budget") or {}).get("effective_hard_limit_seconds"),
                "extensions_count": (status.get("budget") or {}).get("extensions_count"),
                "target": target,
            }
            event = self.log_activity(
                session, "phase_transition",
                f"Phase {from_phase} -> {phase}: {reason_text}",
                [target] if target and target in session.get("targets", []) else list(session.get("targets") or []),
                data, timestamp=timestamp,
            )
            pacing = build_pacing_status(self, session, at=now)
            return {
                "session_id": session["id"],
                "from_phase": from_phase,
                "to_phase": phase,
                "phase": phase,
                "reason": reason_text,
                "event_id": event.get("event_id"),
                "phase_history": pacing.get("phase_history") or [],
                "budget": pacing.get("budget"),
                "pacing": pacing,
            }

        return self._mutate("pace_phase", operation, request_id=request_id)

    def pace_extend(self, override_type: str = "time", reason: str | None = None,
                    learner_approved: bool = False, minutes: float | None = None,
                    approved_by: str | None = None,
                    request_id: str | None = None) -> dict:
        def operation():
            session = self._require_paced_session()
            reason_text = (reason or "").strip()
            if not reason_text:
                raise ValueError("a reason is required for a pacing extension/override")
            if learner_approved is not True:
                raise ValueError(
                    "explicit learner approval is required for a pacing extension/override "
                    "(--learner-approved)"
                )
            approver = (approved_by or "learner").strip() or "learner"
            override = (override_type or "").strip().lower()
            if override not in {"time", "depth"}:
                raise ValueError("override_type must be 'time' or 'depth'")
            state = session["pacing"]
            budget_state = state.setdefault("budget", {})
            max_extensions = int(budget_state.get("max_extensions", 2))
            used = int(budget_state.get("extensions_count", 0) or 0)
            if used >= max_extensions:
                raise ValueError(
                    f"maximum pacing extensions reached ({used}/{max_extensions}); consolidate/wrap-up, "
                    "finish interrupted, or use the audited maintainer finish override"
                )
            step = float(budget_state.get("extension_minutes", 20))
            depth_cycles = int(budget_state.get("depth_extension_cycles", 1))
            now = now_utc()
            timestamp = iso(now)
            new_minutes = None
            if override == "time":
                requested = step if minutes is None else float(minutes)
                if not _is_number(requested) or requested <= 0:
                    raise ValueError("--minutes must be a positive number for a time extension")
                if requested > step + 1e-9:
                    raise ValueError(
                        f"time extension increments are bounded to {step:g} minute(s); requested {requested:g}"
                    )
                budget_state["time_extension_minutes"] = float(budget_state.get("time_extension_minutes", 0) or 0) + requested
                budget_state["time_extensions_count"] = int(budget_state.get("time_extensions_count", 0) or 0) + 1
                new_minutes = requested
            else:
                if minutes is not None:
                    raise ValueError("--minutes is only valid with --type time")
                budget_state["depth_extension_count"] = int(budget_state.get("depth_extension_count", 0) or 0) + 1
                budget_state["depth_extensions_count"] = int(budget_state.get("depth_extensions_count", 0) or 0) + 1
            budget_state["extensions_count"] = used + 1
            status = build_pacing_status(self, session, at=now)
            resulting_budget = {
                **status["budget"],
                "limits": status.get("limits"),
                "planned_teaching_cycles": state.get("planned_teaching_cycles"),
            }
            event_id = uuid.uuid4().hex[:12]
            record = {
                "event_id": event_id,
                "timestamp": timestamp,
                "override_type": override,
                "learner_approved": True,
                "approved_by": approver,
                "reason": reason_text,
                "minutes": new_minutes,
                "extension_minutes_step": step if override == "time" else None,
                "depth_extension_cycles": depth_cycles if override == "depth" else None,
                "extensions_count": used + 1,
                "max_extensions": max_extensions,
            }
            state.setdefault("extensions", []).append(record)
            data = {
                "schema_version": PACING_SCHEMA_VERSION,
                **record,
                "learner_approval": "explicit CLI learner-approved flag",
                "phase": state.get("phase"),
                "resulting_budget": resulting_budget,
            }
            self.log_activity(
                session, "pacing_extension",
                f"Learner-approved {override} extension (+{new_minutes:g}m)" if override == "time"
                else "Learner-approved depth override",
                list(session.get("targets") or []), data, timestamp=timestamp, event_id=event_id,
            )
            pacing = build_pacing_status(self, session, at=now)
            return {
                "session_id": session["id"],
                "event_id": event_id,
                "override_type": override,
                "learner_approved": True,
                "approved_by": approver,
                "reason": reason_text,
                "minutes": new_minutes,
                "extensions_count": used + 1,
                "max_extensions": max_extensions,
                "resulting_budget": resulting_budget,
                "pacing": pacing,
            }

        return self._mutate("pace_extend", operation, request_id=request_id)

    def pace_overload(self, concept: str, reason: str, target: str | None = None,
                      request_id: str | None = None) -> dict:
        def operation():
            session = self._require_paced_session()
            concept_text = (concept or "").strip()
            reason_text = (reason or "").strip()
            if not concept_text:
                raise ValueError("a concept is required for learner overload reporting")
            if not reason_text:
                raise ValueError("a reason is required for learner overload reporting")
            chosen_target = target or (session.get("targets") or [None])[0]
            if chosen_target not in (session.get("targets") or []):
                raise ValueError(f"target {chosen_target!r} is outside the active session scope")
            state = session["pacing"]
            overload = state.setdefault("overload", {})
            overload.setdefault("concepts", [])
            overload.setdefault("repairs", [])
            overload.setdefault("event_count", 0)
            overload.setdefault("repair_cycles_used", 0)
            overload.setdefault(
                "repair_cycle_limit",
                int((state.get("limits") or {}).get("overload_max_repair_cycles", 1)),
            )
            now = now_utc()
            timestamp = iso(now)
            prior_phase = state.get("phase")
            transition_event = None
            if prior_phase != "consolidation":
                if not legal_transition(prior_phase, "consolidation"):
                    raise ValueError(
                        f"learner overload cannot move phase {prior_phase!r} to consolidation"
                    )
                record_phase_history(
                    state, "consolidation", timestamp,
                    f"learner_overload: {reason_text}", auto=True, trigger="learner_overload",
                    extra={"concept": concept_text, "event_seq": len(session.get("events") or [])},
                )
                status_before = build_pacing_status(self, session, at=now)
                transition_event = self.log_activity(
                    session, "phase_transition",
                    f"Phase {prior_phase} -> consolidation (learner overload): {reason_text}",
                    list(session.get("targets") or []),
                    {
                        "schema_version": PACING_SCHEMA_VERSION,
                        "from_phase": prior_phase,
                        "to_phase": "consolidation",
                        "phase": "consolidation",
                        "reason": f"learner_overload: {reason_text}",
                        "auto": True,
                        "trigger": "learner_overload",
                        "concept": concept_text,
                        "timestamp": timestamp,
                        "engaged_seconds": status_before.get("engaged_seconds"),
                    },
                    timestamp=timestamp,
                )
            count = int(overload.get("event_count", 0) or 0) + 1
            overload["event_count"] = count
            overload["active"] = True
            overload["last_concept"] = concept_text
            overload["target"] = chosen_target
            if concept_text not in overload["concepts"]:
                overload["concepts"].append(concept_text)
            if not overload.get("stopped_at"):
                overload["stopped_at"] = timestamp
            repair_available = count == 1 and int(overload.get("repair_cycles_used", 0) or 0) < int(overload.get("repair_cycle_limit", 1))
            event_id = uuid.uuid4().hex[:12]
            data = health_data(
                "learner_overload",
                severity="medium",
                status="open",
                origin="pace_overload",
                dedupe_key=f"learner_overload:{event_id}",
                links={"sessions": [session["id"]], "targets": [chosen_target]},
                concept=concept_text,
                concepts=list(overload["concepts"]),
                target=chosen_target,
                reason=reason_text,
                phase=state.get("phase"),
                prior_phase=prior_phase,
                overload_count=count,
                overload_active=True,
                second_overload=count > 1,
                stop_new_material=True,
                repair_cycles_used=int(overload.get("repair_cycles_used", 0) or 0),
                repair_cycle_limit=int(overload.get("repair_cycle_limit", 1)),
                repair_cycle_available=repair_available,
                action=(
                    "consolidation/wrap-up only (second overload or repair limit reached)"
                    if not repair_available else
                    "one simplified repair/consolidation cycle targeting the overloaded concept only"
                ),
                timestamp=timestamp,
            )
            event = self.log_activity(
                session, "learner_overload",
                f"Learner overload reported for {concept_text}: {reason_text}",
                [chosen_target], data, timestamp=timestamp, event_id=event_id,
            )
            pacing = build_pacing_status(self, session, at=now)
            return {
                "session_id": session["id"],
                "event_id": event_id,
                "transition_event_id": transition_event.get("event_id") if transition_event else None,
                "concept": concept_text,
                "target": chosen_target,
                "reason": reason_text,
                "phase": pacing.get("phase"),
                "overload": pacing.get("overload"),
                "repair_cycle_available": repair_available,
                "pacing": pacing,
            }

        return self._mutate("pace_overload", operation, request_id=request_id)

    def pace_repair(self, kind: str = "prerequisite", prerequisite: str | None = None,
                    concept: str | None = None, target: str | None = None,
                    minutes: float | None = None, reason: str = "",
                    request_id: str | None = None) -> dict:
        def operation():
            session = self._require_paced_session(active_only=True)
            repair_kind = (kind or "prerequisite").strip().lower()
            if repair_kind not in {"prerequisite", "overload"}:
                raise ValueError("repair kind must be 'prerequisite' or 'overload'")
            state = session["pacing"]
            budget_state = state.setdefault("budget", {})
            now = now_utc()
            timestamp = iso(now)
            if repair_kind == "overload":
                overload = state.get("overload") if isinstance(state.get("overload"), dict) else {}
                if not overload.get("active") or int(overload.get("event_count", 0) or 0) < 1:
                    raise ValueError("no learner overload is active; overload repair is unavailable")
                if int(overload.get("event_count", 0) or 0) > 1:
                    raise ValueError(
                        "second learner overload recorded: consolidation/wrap-up only; no additional "
                        "overload repair cycle is allowed"
                    )
                limit = int(overload.get("repair_cycle_limit", 1))
                used = int(overload.get("repair_cycles_used", 0) or 0)
                if used >= limit:
                    raise ValueError(
                        f"overload repair/consolidation cycle limit reached ({used}/{limit}); wrap-up only"
                    )
                overloaded = list(overload.get("concepts") or [])
                chosen = (concept or "").strip() or (overloaded[0] if overloaded else None)
                if not chosen or chosen not in overloaded:
                    raise ValueError(
                        f"overload repair must target the overloaded concept only ({', '.join(overloaded) or 'none'})"
                    )
                if minutes is not None:
                    if not _is_number(minutes) or float(minutes) <= 0:
                        raise ValueError("--minutes must be positive when provided")
                    minutes_val = float(minutes)
                else:
                    minutes_val = None
                chosen_target = target or overload.get("target") or (session.get("targets") or [None])[0]
                if chosen_target not in (session.get("targets") or []):
                    raise ValueError(f"target {chosen_target!r} is outside the active session scope")
                overload["repair_cycles_used"] = used + 1
                event_id = uuid.uuid4().hex[:12]
                record = {
                    "event_id": event_id,
                    "timestamp": timestamp,
                    "repair_type": "overload",
                    "concept": chosen,
                    "target": chosen_target,
                    "minutes": minutes_val,
                    "reason": (reason or "").strip() or "simplified overload repair/consolidation cycle",
                    "repair_cycles_used": used + 1,
                    "repair_cycle_limit": limit,
                }
                overload.setdefault("repairs", []).append(record)
                data = health_data(
                    "prerequisite_repair",
                    severity="medium",
                    status="recorded",
                    origin="pace_repair",
                    dedupe_key=f"prerequisite_repair:{event_id}",
                    links={"sessions": [session["id"]], "targets": [chosen_target]},
                    **record,
                    kind="overload",
                    overloaded_concepts=overloaded,
                    phase=state.get("phase"),
                    new_material_allowed=False,
                    scope="overloaded concept only; no new core concepts",
                )
                self.log_activity(
                    session, "prerequisite_repair",
                    f"Overload repair/consolidation cycle for {chosen}",
                    [chosen_target], data, timestamp=timestamp, event_id=event_id,
                )
                pacing = build_pacing_status(self, session, at=now)
                return {
                    "session_id": session["id"],
                    "event_id": event_id,
                    "repair_type": "overload",
                    "concept": chosen,
                    "target": chosen_target,
                    "minutes": minutes_val,
                    "repair_cycles_used": used + 1,
                    "repair_cycle_limit": limit,
                    "phase": pacing.get("phase"),
                    "overload": pacing.get("overload"),
                    "pacing": pacing,
                }

            overload_state = state.get("overload") if isinstance(state.get("overload"), dict) else {}
            if overload_state.get("active"):
                raise ValueError(
                    "learner overload is active: only the one simplified overload repair/consolidation "
                    "cycle targeting the overloaded concept is allowed; prerequisite repair is blocked"
                )
            prereq = (prerequisite or "").strip()
            if not prereq:
                raise ValueError("--prerequisite is required for prerequisite repair")
            if minutes is None:
                raise ValueError("--minutes is required for prerequisite repair tracking")
            if not _is_number(minutes) or float(minutes) <= 0:
                raise ValueError("--minutes must be a positive number")
            minutes_val = float(minutes)
            repair = state.setdefault("prerequisite_repair", {})
            bound = [str(item) for item in (repair.get("prerequisites") or []) if item]
            if prereq not in bound:
                raise ValueError(
                    f"prerequisite {prereq!r} is not in the preflight-bound primer plan "
                    f"({', '.join(bound) or 'none'}); repair is limited to bound prerequisites"
                )
            limits = build_pacing_status(self, session, at=now).get("limits") or {}
            max_cycles = int(limits.get("max_prerequisite_repair_cycles", 0))
            cycles_used = int(repair.get("cycles", 0) or 0)
            if cycles_used >= max_cycles:
                raise ValueError(
                    f"prerequisite repair cycle limit reached ({cycles_used}/{max_cycles}); "
                    "log a learner-approved depth override/extension or consolidate/wrap-up"
                )
            time_ext = float(budget_state.get("time_extension_minutes", 0) or 0)
            budget_minutes_base = float(repair.get("budget_minutes", limits.get("prerequisite_repair_budget_minutes", 8)))
            budget_seconds = (budget_minutes_base + time_ext) * 60.0
            used_seconds = float(repair.get("used_seconds", 0) or 0)
            new_used = used_seconds + minutes_val * 60.0
            if new_used > budget_seconds + 1e-9:
                raise ValueError(
                    f"prerequisite repair budget exceeded ({round(new_used / 60.0, 2)}m > "
                    f"{round(budget_seconds / 60.0, 2)}m); log a learner-approved time extension/override "
                    "or consolidate without more repair"
                )
            chosen_target = target or (session.get("targets") or [None])[0]
            if chosen_target not in (session.get("targets") or []):
                raise ValueError(f"target {chosen_target!r} is outside the active session scope")
            repair["cycles"] = cycles_used + 1
            repair["used_seconds"] = new_used
            repair["used_minutes"] = round(new_used / 60.0, 2)
            event_id = uuid.uuid4().hex[:12]
            record = {
                "event_id": event_id,
                "timestamp": timestamp,
                "repair_type": "prerequisite",
                "prerequisite": prereq,
                "target": chosen_target,
                "minutes": minutes_val,
                "seconds": minutes_val * 60.0,
                "reason": (reason or "").strip(),
                "cycles": repair["cycles"],
                "max_cycles": max_cycles,
                "used_seconds": new_used,
                "used_minutes": round(new_used / 60.0, 2),
                "budget_seconds": budget_seconds,
                "budget_minutes": budget_minutes_base + time_ext,
                "remaining_seconds": max(0.0, budget_seconds - new_used),
                "remaining_minutes": round(max(0.0, budget_seconds - new_used) / 60.0, 2),
            }
            repair.setdefault("items", []).append(record)
            data = health_data(
                "prerequisite_repair",
                severity="low",
                status="recorded",
                origin="pace_repair",
                dedupe_key=f"prerequisite_repair:{event_id}",
                links={"sessions": [session["id"]], "targets": [chosen_target]},
                **record,
                kind="prerequisite",
                phase=state.get("phase"),
                time_extension_minutes=time_ext,
            )
            self.log_activity(
                session, "prerequisite_repair",
                f"Prerequisite repair for {prereq}: {minutes_val:g}m",
                [chosen_target], data, timestamp=timestamp, event_id=event_id,
            )
            pacing = build_pacing_status(self, session, at=now)
            return {
                "session_id": session["id"],
                "event_id": event_id,
                "repair_type": "prerequisite",
                "prerequisite": prereq,
                "target": chosen_target,
                "minutes": minutes_val,
                "used_minutes": repair["used_minutes"],
                "used_seconds": new_used,
                "budget_minutes": budget_minutes_base + time_ext,
                "budget_seconds": budget_seconds,
                "remaining_seconds": max(0.0, budget_seconds - new_used),
                "cycles": repair["cycles"],
                "max_cycles": max_cycles,
                "phase": pacing.get("phase"),
                "prerequisite_repair": pacing.get("prerequisite_repair"),
                "pacing": pacing,
            }

        return self._mutate("pace_repair", operation, request_id=request_id)

    def _record_pacing_overrun_events(self, session: dict) -> list[dict]:
        """Persist reviewable session_overrun events for derived overrun violations."""

        if not is_paced_session(session):
            return []
        now = now_utc()
        violations = evaluate_pacing_violations(self, session, at=now)
        recorded = []
        for violation in violations:
            if violation.get("kind") not in {
                "checkpoint_overrun", "hard_limit_overrun",
            }:
                continue
            status = build_pacing_status(self, session, at=now)
            threshold = violation.get("threshold") or (
                "checkpoint" if violation["kind"] == "checkpoint_overrun" else "hard_limit"
            )
            event = maybe_record_overrun(
                self, session, status, threshold=threshold,
                source="verification", at=now,
                key=violation.get("key"),
                extra={
                    "violation_kind": violation.get("kind"),
                    "detail": violation.get("detail"),
                    "event_id_reference": violation.get("event_id"),
                    "severity": violation.get("severity", "high"),
                },
            )
            if event is not None:
                recorded.append(event)
        return recorded

    def _finish_pacing_transitions(self, session: dict, *, interrupted: bool,
                                   effective: datetime) -> list[dict]:
        """Append legal closing phase transitions and emit phase_transition events."""

        if not is_paced_session(session):
            return []
        state = session["pacing"]
        now = now_utc()
        timestamp = iso(now)
        emitted = []
        if interrupted:
            history = state.setdefault("phase_history", [])
            if history and isinstance(history[-1], dict) and history[-1].get("exited_at") is None:
                history[-1]["exited_at"] = timestamp
            from_phase = state.get("phase")
            if from_phase != "finished":
                entry = record_phase_history(
                    state, "finished", timestamp,
                    "interrupted finish (safe from any phase)", auto=True,
                    trigger="finish",
                    extra={"interrupted": True, "event_seq": len(session.get("events") or [])},
                )
                event = self.log_activity(
                    session, "phase_transition",
                    f"Phase {from_phase} -> finished (interrupted)",
                    list(session.get("targets") or []),
                    {
                        "schema_version": PACING_SCHEMA_VERSION,
                        "from_phase": from_phase,
                        "to_phase": "finished",
                        "phase": "finished",
                        "reason": "interrupted finish (safe from any phase)",
                        "auto": True,
                        "trigger": "finish",
                        "interrupted": True,
                        "timestamp": timestamp,
                    },
                    timestamp=timestamp,
                )
                emitted.append(event)
            return emitted

        phase = state.get("phase")
        closing_path = {
            "orientation": ["instruction", "consolidation", "assessment", "finished"],
            "instruction": ["consolidation", "assessment", "finished"],
            "consolidation": ["assessment", "finished"],
            "assessment": ["finished"],
            "finished": [],
        }.get(phase, [])
        for to_phase in closing_path:
            from_phase = state.get("phase")
            if from_phase == to_phase:
                continue
            reason = (
                "normal finish closure: consolidate and assess before closing"
                if to_phase in {"instruction", "consolidation", "assessment"} or from_phase != "assessment"
                else "normal finish closure"
            )
            record_phase_history(
                state, to_phase, timestamp, reason, auto=True, trigger="finish",
                extra={"event_seq": len(session.get("events") or [])},
            )
            event = self.log_activity(
                session, "phase_transition",
                f"Phase {from_phase} -> {to_phase}: normal finish closure",
                list(session.get("targets") or []),
                {
                    "schema_version": PACING_SCHEMA_VERSION,
                    "from_phase": from_phase,
                    "to_phase": to_phase,
                    "phase": to_phase,
                    "reason": reason,
                    "auto": True,
                    "trigger": "finish",
                    "timestamp": timestamp,
                },
                timestamp=timestamp,
            )
            emitted.append(event)
        return emitted
