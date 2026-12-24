"""Identity-safe read provenance matching shared by acquisition and grounding."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

ReadMaps = tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]


def read_provenance_maps(
    read_sources: Sequence[Mapping[str, Any]] | None,
) -> ReadMaps:
    by_id: dict[str, dict[str, Any]] = {}
    by_url: dict[str, dict[str, Any]] = {}
    for item in read_sources or []:
        if not isinstance(item, Mapping):
            continue
        entry = dict(item)
        sid = str(item.get("source_id") or item.get("id") or "").strip()
        url = str(item.get("url") or "").strip()
        if sid:
            by_id[sid] = entry
        if url:
            by_url[url] = entry
    return by_id, by_url


def locations_are_compatible(
    left: Mapping[str, Any],
    right: Mapping[str, Any],
) -> bool:
    """Check URL/local-path identity so a mutated location cannot inherit a read."""
    for key in ("url", "local_path"):
        left_value = str(left.get(key) or "").strip()
        right_value = str(right.get(key) or "").strip()
        if left_value and right_value and left_value != right_value:
            return False
    left_url = str(left.get("url") or "").strip()
    right_url = str(right.get("url") or "").strip()
    left_path = str(left.get("local_path") or "").strip()
    right_path = str(right.get("local_path") or "").strip()
    if left_url and not right_url and right_path:
        return False
    if right_url and not left_url and left_path:
        return False
    if left_path and not right_path and right_url:
        return False
    if right_path and not left_path and left_url:
        return False
    return True


def read_record_for_source(
    source: Mapping[str, Any],
    by_id: Mapping[str, Mapping[str, Any]],
    by_url: Mapping[str, Mapping[str, Any]],
) -> Mapping[str, Any] | None:
    """Resolve read provenance only when source identity (id + location) matches."""
    sid = str(source.get("id") or "").strip()
    url = str(source.get("url") or "").strip()
    if sid and sid in by_id:
        record = by_id[sid]
        return record if locations_are_compatible(source, record) else None
    if url and url in by_url:
        record = by_url[url]
        if locations_are_compatible(source, record):
            return record
    return None
