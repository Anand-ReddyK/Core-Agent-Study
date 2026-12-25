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


def _clean_text_value(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def reconcile_goal_aliases(
    raw: Any,
    *,
    previous_goal: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Reconcile legacy Goal aliases (summary/purpose/why) without inventing content."""
    if isinstance(raw, str):
        return {"purpose": raw.strip()}
    if not isinstance(raw, Mapping):
        return {}

    data = dict(raw)
    if "purpose" not in data and "why" not in data and "summary" in data:
        data["purpose"] = data.pop("summary")
    else:
        data.pop("summary", None)

    if "why" in data and "purpose" in data:
        why_text = _clean_text_value(data.get("why"))
        purpose_text = _clean_text_value(data.get("purpose"))
        if why_text != purpose_text:
            if not why_text:
                data["why"] = data.get("purpose")
            else:
                prev = previous_goal if isinstance(previous_goal, Mapping) else {}
                purpose_changed = purpose_text != _clean_text_value(prev.get("purpose"))
                why_changed = why_text != _clean_text_value(prev.get("why"))
                if purpose_changed and not why_changed:
                    data["why"] = data.get("purpose")
                else:
                    data["purpose"] = data.get("why")
    return data


def normalize_goal(raw: Any) -> dict[str, Any]:
    """Normalize a legacy Subject Goal or Mission payload without inventing content.

    Legacy ``purpose`` maps into ``why`` and ``purpose`` stays mirrored as a
    compatibility alias for existing clients and source-scope signatures.
    Unknown extension keys are preserved so stored goal data is not discarded.
    """
    base = reconcile_goal_aliases(raw)
    why = _clean_text_value(base.get("why")) or _clean_text_value(base.get("purpose"))

    out = dict(base)
    out["why"] = why
    out["purpose"] = why
    for field in MISSION_LIST_FIELDS:
        out[field] = _clean_bullets(base.get(field))
    out["urgency"] = _clean_text_value(base.get("urgency")) or "medium"
    out["target_depth"] = _clean_text_value(base.get("target_depth")) or "practical"
    out["target_date"] = _clean_text_value(base.get("target_date")) or None
    out["coaching_profile"] = _clean_text_value(base.get("coaching_profile"))
    out["legacy_default_target"] = _clean_text_value(base.get("legacy_default_target")) or None
    return out


def mission_fields(raw: Any) -> dict[str, Any]:
    goal = normalize_goal(raw)
    return {field: goal[field] for field in MISSION_FIELDS}


def mission_is_defined(raw: Any) -> bool:
    fields = mission_fields(raw)
    return bool(fields["why"]) or any(bool(fields[field]) for field in MISSION_LIST_FIELDS)


def mission_changed(existing: Any, proposed: Any) -> bool:
    return mission_fields(existing) != mission_fields(proposed)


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
    "normalize_goal",
    "reconcile_goal_aliases",
    "render_mission_markdown",
]
