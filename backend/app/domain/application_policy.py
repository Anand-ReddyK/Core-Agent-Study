"""Application policy overrides loaded from SQLite ``policy_config``."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import closing
from pathlib import Path
from typing import Any

from app.db import connect_db, dump_json, load_json, utc_now_iso
from app.policy import (
    DEFAULT_APPLICATION_POLICY,
    DEFAULT_COMPACTION_POLICY,
    DEFAULT_RESPONSE_POLICY,
    DEFAULT_STUDY_TIME_POLICY,
)

POLICY_SECTIONS = ("response", "study_time", "compaction")


def _deep_merge(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    merged: dict[str, Any] = dict(base)
    for key, value in override.items():
        current = merged.get(key)
        if isinstance(current, Mapping) and isinstance(value, Mapping):
            merged[key] = _deep_merge(current, value)
        else:
            merged[key] = value
    return merged


def _section_defaults(section: str) -> dict[str, Any]:
    if section == "response":
        return dict(DEFAULT_RESPONSE_POLICY)
    if section == "study_time":
        return dict(DEFAULT_STUDY_TIME_POLICY)
    if section == "compaction":
        return dict(DEFAULT_COMPACTION_POLICY)
    return dict(DEFAULT_APPLICATION_POLICY.get(section) or {})


def load_policy_overrides(db_path: Path | None) -> dict[str, dict[str, Any]]:
    overrides: dict[str, dict[str, Any]] = {section: {} for section in POLICY_SECTIONS}
    if db_path is None:
        return overrides
    try:
        with closing(connect_db(db_path)) as con:
            rows = con.execute(
                "SELECT key, value_json FROM policy_config WHERE key IN (?, ?, ?)",
                POLICY_SECTIONS,
            ).fetchall()
    except Exception:
        return overrides
    for row in rows:
        key = str(row["key"])
        parsed = load_json(row["value_json"], {})
        if key in overrides and isinstance(parsed, Mapping):
            overrides[key] = dict(parsed)
    return overrides


def load_application_policy(db_path: Path | None = None) -> dict[str, Any]:
    overrides = load_policy_overrides(db_path)
    return {
        section: _deep_merge(_section_defaults(section), overrides.get(section) or {})
        for section in POLICY_SECTIONS
    }


def load_section_policy(db_path: Path | None, section: str) -> dict[str, Any]:
    overrides = load_policy_overrides(db_path)
    return _deep_merge(_section_defaults(section), overrides.get(section) or {})


def update_application_policy(
    db_path: Path,
    updates: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    now = utc_now_iso()
    current_overrides = load_policy_overrides(db_path)
    persisted: list[tuple[str, dict[str, Any]]] = []
    for section in POLICY_SECTIONS:
        patch = updates.get(section)
        if not isinstance(patch, Mapping):
            continue
        merged = _deep_merge(current_overrides.get(section) or {}, patch)
        # Persist only known override values so defaults stay editable centrally.
        defaults = _section_defaults(section)
        clean = {key: value for key, value in merged.items() if key in defaults}
        for key, value in list(clean.items()):
            if isinstance(defaults.get(key), Mapping) and isinstance(value, Mapping):
                allowed = defaults[key]
                clean[key] = {k: v for k, v in value.items() if k in allowed}
        persisted.append((section, clean))
    with closing(connect_db(db_path)) as con:
        with con:
            for section, clean in persisted:
                con.execute(
                    """
                    INSERT INTO policy_config (key, value_json, updated_at) VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        value_json = excluded.value_json,
                        updated_at = excluded.updated_at
                    """,
                    (section, dump_json(clean), now),
                )
    return load_application_policy(db_path)
