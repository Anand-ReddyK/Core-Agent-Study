"""Shared constants, time helpers, and atomic JSON/text utilities."""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
MODES = {"learn", "revise", "interview", "external"}
ACTION_SKILL = {
    "LEARN_NEXT": "learn",
    "RELEARN": "learn",
    "REVIEW": "revise",
    "INTERVIEW": "interview",
    "MILESTONE_INTERVIEW": "interview",
}


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def parse_aware_time(value: object) -> datetime | None:
    """Parse an ISO timestamp with explicit timezone, or return None."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(timezone.utc)


def parse_utc_timestamp(value: object) -> datetime | None:
    """Parse an ISO timestamp that is explicitly UTC (Z or +00:00)."""
    parsed = parse_aware_time(value)
    if parsed is None:
        return None
    raw = value.strip()
    try:
        original = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if original.utcoffset() != timedelta(0):
        return None
    return parsed


def days_old(value: str | None, at: datetime) -> float | None:
    parsed = parse_time(value)
    return None if parsed is None else (at - parsed).total_seconds() / 86400


def load_json(path: Path, default=None):
    if not path.exists():
        return default
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def atomic_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def write_json(path: Path, data) -> None:
    atomic_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def append_jsonl(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(data, ensure_ascii=False) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def blank_progress() -> dict:
    return {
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
        "evidence_summary": {
            "contexts": {},
            "legacy_mapped": 0,
            "last_context": None,
            "confidence_basis": {},
        },
        "dimensions": {},
        "stale_evidence_count": 0,
        "flagged_for_reevaluation": False,
        "history": [],
        "archived": False,
    }


def active_seconds(segments: list[dict], events: list[dict] | None = None,
                   idle_gap_seconds: float | None = None) -> int:
    """Active time inside a session's segments.

    Without events and a cap this is plain wall-clock time. With them, every gap
    between recorded events counts as at most the cap, so idle time is not
    recorded as study time.
    """
    if events is not None and idle_gap_seconds is not None:
        return int(engaged_seconds(segments, events, idle_gap_seconds))
    total = 0.0
    for segment in segments:
        start = parse_time(segment.get("started_at"))
        end = parse_time(segment.get("ended_at"))
        if start and end:
            total += max(0.0, (end - start).total_seconds())
    return int(total)


def engaged_seconds(segments: list[dict], events: list[dict], idle_gap_seconds: float) -> float:
    """Segment time with each gap between recorded events capped."""
    if idle_gap_seconds <= 0:
        raise ValueError("idle gap cap must be positive")
    stamps = sorted({stamp for stamp in (parse_time(event.get("timestamp")) for event in events) if stamp})
    total = 0.0
    for segment in segments:
        start = parse_time(segment.get("started_at"))
        end = parse_time(segment.get("ended_at"))
        if not start or not end:
            continue
        points = [start, *[stamp for stamp in stamps if start < stamp < end], end]
        for earlier, later in zip(points, points[1:]):
            total += min(max((later - earlier).total_seconds(), 0.0), idle_gap_seconds)
    return total
