"""Identity-safe read provenance matching shared by acquisition and grounding."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import hashlib
from typing import Any

ReadMaps = tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]


def usable_read_excerpt(value: Any, limit: int) -> str:
    return value[:limit].strip() if isinstance(value, str) and limit > 0 else ""


def read_passage_id(excerpt: str) -> str:
    """Identify captured text, independently of its URL or citation ID."""
    return hashlib.sha256(excerpt.encode("utf-8")).hexdigest()


def _read_urls(record: Mapping[str, Any]) -> list[str]:
    url = str(record.get("url") or "").strip()
    observed = record.get("observed_urls")
    if (
        url and isinstance(observed, list) and observed and observed[-1] == url
        and all(isinstance(alias, str) and alias for alias in observed)
        and record.get("passage_id") == read_passage_id(str(record.get("excerpt") or ""))
    ):
        return observed
    return [url] if url else []


def read_provenance_maps(
    read_sources: Sequence[Mapping[str, Any]] | None,
) -> ReadMaps:
    by_id: dict[str, dict[str, Any]] = {}
    by_url: dict[str, dict[str, Any]] = {}
    conflicting_urls: set[str] = set()
    for item in read_sources or []:
        if not isinstance(item, Mapping):
            continue
        excerpt = item.get("excerpt")
        if not isinstance(excerpt, str) or not excerpt.strip():
            continue
        if item.get("passage_id") and item["passage_id"] != read_passage_id(excerpt):
            continue
        entry = dict(item)
        sid = str(item.get("source_id") or item.get("id") or "").strip()
        if sid:
            by_id[sid] = entry
        for url in _read_urls(item):
            if url in by_url and any(
                by_url[url].get(key) != entry.get(key) for key in ("url", "excerpt", "version")
            ):
                conflicting_urls.add(url)
            by_url[url] = entry
    for url in conflicting_urls:
        del by_url[url]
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

    def matches(record: Mapping[str, Any]) -> bool:
        if record.get("passage_id"):
            if record.get("url") and not url:
                return False
            if record.get("local_path") and record["local_path"] != source.get("local_path"):
                return False
        if url and url in _read_urls(record):
            return locations_are_compatible(source, {**record, "url": url})
        return locations_are_compatible(source, record)

    if sid and sid in by_id:
        record = by_id[sid]
        return record if matches(record) else None
    if url and url in by_url:
        record = by_url[url]
        if matches(record):
            return record
    return None
