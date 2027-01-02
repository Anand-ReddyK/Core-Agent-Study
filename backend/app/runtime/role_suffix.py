"""Shared model-call role suffix conventions for usage attribution and affinity headers."""

from __future__ import annotations

USAGE_ROLE_SUFFIXES: tuple[tuple[str, str, str], ...] = (
    (":verification", "verifier", "background"),
    (":resource", "resource", "background"),
    (":summary", "summary", "background"),
    (":visualize", "visualize", "background"),
    (":title", "title", "background"),
    (":compaction", "compaction", "background"),
    (":assessment", "tutor", "background"),
)


def strip_role_suffix(session_id: str | None) -> str | None:
    raw = (session_id or "").strip()
    if not raw:
        return None
    for suffix, _role, _kind in USAGE_ROLE_SUFFIXES:
        if raw.endswith(suffix):
            base = raw[: -len(suffix)].strip()
            return base or None
    return raw
