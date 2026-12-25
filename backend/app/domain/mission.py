"""Mission normalization, confirmation diffing, and canonical Markdown rendering.

Spec 08 (#87) extends the existing Subject Goal JSON with the teach MISSION
shape: Why, Success looks like, Constraints, and Out of scope. Legacy goal
fields remain authoritative for scheduling and milestones. The same Mission
block is used by agent prompts and Markdown export; SQLite stays the runtime
source of truth (no filesystem MISSION.md input/output).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

MISSION_LIST_FIELDS: tuple[str, ...] = (
    "success_looks_like",
    "constraints",
    "out_of_scope",
)
MISSION_FIELDS: tuple[str, ...] = ("why", *MISSION_LIST_FIELDS)
LEGACY_GOAL_FIELDS: tuple[str, ...] = (
    "urgency",
    "target_depth",
    "target_date",
    "coaching_profile",
    "legacy_default_target",
)


def _clean_bullets(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [item.strip() for item in value.splitlines() if item.strip()]
    if isinstance(value, (list, tuple)):
        cleaned: list[str] = []
        for item in value:
            if isinstance(item, str) and item.strip():
                cleaned.append(item.strip())
        return cleaned
    return []


def normalize_goal(raw: Any) -> dict[str, Any]:
    """Normalize a legacy Subject Goal or Mission payload without inventing content.

    Legacy ``purpose`` maps into ``why`` and ``purpose`` stays mirrored as a
    compatibility alias for existing clients and source-scope signatures.
    Unknown extension keys are preserved so stored goal data is not discarded.
    """
    if isinstance(raw, str):
        base: dict[str, Any] = {"purpose": raw}
    elif isinstance(raw, Mapping):
        base = dict(raw)
    else:
        base = {}

    if "summary" in base and "purpose" not in base and "why" not in base:
        base["purpose"] = base.pop("summary")
    else:
        base.pop("summary", None)

    why_source = base.get("why")
    purpose_source = base.get("purpose")
    why = str(why_source if why_source not in (None, "") else purpose_source or "").strip()
    purpose = why

    out = dict(base)
    out["why"] = why
    out["purpose"] = purpose
    for field in MISSION_LIST_FIELDS:
        out[field] = _clean_bullets(base.get(field))
    out["urgency"] = str(base.get("urgency") or "medium").strip() or "medium"
    out["target_depth"] = str(base.get("target_depth") or "practical").strip() or "practical"
    target_date = base.get("target_date")
    out["target_date"] = str(target_date).strip() if target_date not in (None, "") else None
    out["coaching_profile"] = str(base.get("coaching_profile") or "").strip()
    if "legacy_default_target" in base:
        legacy_target = base.get("legacy_default_target")
        out["legacy_default_target"] = (
            str(legacy_target).strip() if legacy_target not in (None, "") else None
        )
    return out


def mission_fields(raw: Any) -> dict[str, Any]:
    goal = normalize_goal(raw)
    return {field: goal[field] for field in MISSION_FIELDS}


def mission_is_defined(raw: Any) -> bool:
    fields = mission_fields(raw)
    return bool(fields["why"]) or any(bool(fields[field]) for field in MISSION_LIST_FIELDS)


def mission_changed(existing: Any, proposed: Any) -> bool:
    return mission_fields(existing) != mission_fields(proposed)


def mission_prompt_block(raw: Any) -> str:
    """Return the canonical Mission Markdown block when the Subject has a Mission."""
    if not mission_is_defined(raw):
        return ""
    return render_mission_markdown(raw)


def render_mission_markdown(raw: Any) -> str:
    """Render the canonical Mission Markdown block for agents and export."""
    fields = mission_fields(raw)
    lines = ["# Mission", ""]
    lines.append("## Why")
    lines.append(str(fields["why"] or "Not yet recorded."))
    lines.append("")
    lines.append("## Success looks like")
    if fields["success_looks_like"]:
        lines.extend(f"- {item}" for item in fields["success_looks_like"])
    else:
        lines.append("- Not yet recorded.")
    lines.append("")
    lines.append("## Constraints")
    if fields["constraints"]:
        lines.extend(f"- {item}" for item in fields["constraints"])
    else:
        lines.append("- None recorded.")
    lines.append("")
    lines.append("## Out of scope")
    if fields["out_of_scope"]:
        lines.extend(f"- {item}" for item in fields["out_of_scope"])
    else:
        lines.append("- None recorded.")
    return "\n".join(lines)


__all__ = [
    "LEGACY_GOAL_FIELDS",
    "MISSION_FIELDS",
    "MISSION_LIST_FIELDS",
    "mission_changed",
    "mission_fields",
    "mission_is_defined",
    "mission_prompt_block",
    "normalize_goal",
    "render_mission_markdown",
]
