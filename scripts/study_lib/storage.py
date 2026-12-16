"""State files, session lookup, activity log, and source metadata."""

from __future__ import annotations

import json
import re
import uuid
from pathlib import Path

from .common import append_jsonl, iso, load_json, now_utc, parse_time, write_json


class StorageMixin:
    @property
    def activity_path(self) -> Path:
        return self.root / "state/activity.jsonl"

    @property
    def current_path(self) -> Path:
        return self.root / "state/current_session.json"

    def save_progress(self) -> None:
        self.progress["updated_at"] = iso(now_utc())
        write_json(self.root / "state/progress.json", self.progress)

    def save_cards(self) -> None:
        write_json(self.root / "state/flashcards.json", self.cards)

    def source_ids(self) -> set[str]:
        path = self.root / "resources.md"
        if not path.exists():
            return set()
        return set(re.findall(r"^### \[([A-Z0-9-]+)\]", path.read_text(encoding="utf-8"), re.M))

    def source_links(self) -> dict[str, str]:
        path = self.root / "resources.md"
        if not path.exists():
            return {}
        text = path.read_text(encoding="utf-8")
        matches = re.findall(r"^### \[([A-Z0-9-]+)\]\n- \*\*URL:\*\* ([^\n]+)", text, re.M)
        return {source: urls.split(" and ")[0].strip() for source, urls in matches}

    def session_path(self, session: dict) -> Path:
        return self.root / session["path"]

    def idle_gap_seconds(self) -> float | None:
        minutes = self.policy.get("session", {}).get("idle_gap_minutes")
        return None if minutes is None else float(minutes) * 60

    def find_session(self, session_id: str) -> dict:
        for path in sorted((self.root / "sessions").glob("**/*.json")):
            session = load_json(path)
            if session and session.get("id") == session_id:
                return session
        raise ValueError(f"unknown session {session_id}")

    def time_corrections(self) -> dict[str, int]:
        """Latest corrected active seconds per session id."""
        corrections: dict[str, int] = {}
        for event in self.activity():
            if event.get("type") != "time_correction":
                continue
            session_id = event.get("session_id")
            seconds = event.get("data", {}).get("new_seconds")
            if session_id and isinstance(seconds, (int, float)):
                corrections[session_id] = int(seconds)
        return corrections

    def current_session(self) -> dict | None:
        pointer = load_json(self.current_path, {"active": None}).get("active")
        if not pointer:
            return None
        path = self.root / pointer["path"]
        if not path.exists():
            raise ValueError("active session file is missing; repair state/current_session.json")
        return load_json(path)

    def write_session(self, session: dict) -> None:
        write_json(self.session_path(session), session)

    def log_activity(self, session: dict | None, event_type: str, message: str,
                     targets: list[str], data: dict | None = None, timestamp: str | None = None) -> dict:
        event = {
            "event_id": uuid.uuid4().hex[:12],
            "timestamp": timestamp or iso(now_utc()),
            "type": event_type,
            "message": message,
            "session_id": session["id"] if session else None,
            "mode": session["mode"] if session else "standalone",
            "targets": targets,
            "subjects": sorted({self.index[target][0]["id"] for target in targets if target in self.index}),
            "data": data or {},
        }
        append_jsonl(self.activity_path, event)
        if session is not None:
            session.setdefault("events", []).append(event)
            self.write_session(session)
        return event

    def activity(self) -> list[dict]:
        if not self.activity_path.exists():
            return []
        events = []
        with self.activity_path.open(encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    events.append(json.loads(line))
        return events
