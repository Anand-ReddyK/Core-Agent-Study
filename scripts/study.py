#!/usr/bin/env python3
"""Agent-neutral recorder and recommendation engine for the CS learning project."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import tempfile
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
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
        "dimensions": {},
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


class Study:
    def __init__(self, root: Path = ROOT):
        self.root = Path(root)
        self.curriculum = load_json(self.root / "curriculum.json")
        self.policy = load_json(self.root / "policy.json")
        self.progress = load_json(self.root / "state/progress.json", {"subtopics": {}, "milestones": {}})
        self.progress.setdefault("subtopics", {})
        self.progress.setdefault("milestones", {})
        self.cards = load_json(self.root / "state/flashcards.json", {"cards": []})
        self.cards.setdefault("cards", [])
        self.index = {}
        self.order = {}
        position = 0
        for subject in sorted(self.curriculum["subjects"], key=lambda item: item["order"]):
            for topic in sorted(subject["topics"], key=lambda item: item["order"]):
                for subtopic in topic["subtopics"]:
                    self.index[subtopic["id"]] = (subject, topic, subtopic)
                    self.order[subtopic["id"]] = position
                    position += 1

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

    def validate(self) -> list[str]:
        errors = []
        sources = self.source_ids()
        ids = []
        for subject in self.curriculum.get("subjects", []):
            ids.append(subject["id"])
            for topic in subject.get("topics", []):
                ids.append(topic["id"])
                for subtopic in topic.get("subtopics", []):
                    ids.append(subtopic["id"])
                    if subtopic.get("tier") not in {"core", "prepared", "expert"}:
                        errors.append(f"{subtopic['id']}: invalid tier")
                    if subtopic.get("safe_practical") and subtopic.get("tier") != "core":
                        errors.append(f"{subtopic['id']}: safe_practical must be core")
                    for source in subtopic.get("source_ids", []):
                        if source not in sources:
                            errors.append(f"{subtopic['id']}: unknown source {source}")
                    for prerequisite in subtopic.get("prerequisites", []):
                        if prerequisite not in self.index:
                            errors.append(f"{subtopic['id']}: unknown prerequisite {prerequisite}")
                        if prerequisite == subtopic["id"]:
                            errors.append(f"{subtopic['id']}: self prerequisite")
        duplicates = [item for item, count in Counter(ids).items() if count > 1]
        errors.extend(f"duplicate ID: {item}" for item in duplicates)

        visiting, visited = set(), set()

        def visit(node: str) -> None:
            if node in visiting:
                errors.append(f"prerequisite cycle includes {node}")
                return
            if node in visited or node not in self.index:
                return
            visiting.add(node)
            for prerequisite in self.index[node][2].get("prerequisites", []):
                visit(prerequisite)
            visiting.remove(node)
            visited.add(node)

        for node in self.index:
            visit(node)
        for node, entry in self.progress["subtopics"].items():
            if node not in self.index and not entry.get("archived"):
                errors.append(f"progress references missing curriculum node {node}; archive it first")
            score = entry.get("mastery", 0)
            if not 0 <= score <= 4:
                errors.append(f"{node}: mastery outside 0–4")
        active = load_json(self.current_path, {"active": None}).get("active")
        if active and not (self.root / active["path"]).exists():
            errors.append("current session file is missing")
        return errors

    def sync(self) -> tuple[int, int]:
        added = 0
        for node, (_, _, subtopic) in self.index.items():
            if node not in self.progress["subtopics"]:
                self.progress["subtopics"][node] = blank_progress()
                added += 1
            self.progress["subtopics"][node]["archived"] = False
        archived = 0
        for node, entry in self.progress["subtopics"].items():
            if node not in self.index and not entry.get("archived"):
                entry["archived"] = True
                archived += 1
        for subject in self.curriculum["subjects"]:
            gates = self.progress["milestones"].setdefault(subject["id"], {})
            for milestone in ("interview-ready", "prepared"):
                gates.setdefault(milestone, {"passed": False, "attempts": []})
        self.save_progress()
        self.generate_dashboard()
        self.generate_flashcards_data()
        return added, archived

    def require_targets(self, targets: list[str]) -> None:
        if not targets:
            raise ValueError("at least one subtopic target is required")
        unknown = [target for target in targets if target not in self.index]
        if unknown:
            raise ValueError(f"unknown subtopic(s): {', '.join(unknown)}")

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

    def start(self, mode: str, targets: list[str]) -> dict:
        if mode not in MODES:
            raise ValueError(f"mode must be one of {sorted(MODES)}")
        self.require_targets(targets)
        targets = list(dict.fromkeys(targets))
        if self.current_session():
            raise ValueError("a session is already active or paused; resume or finish it first")
        timestamp = iso(now_utc())
        session_id = f"{now_utc():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
        relative = Path("sessions") / f"{now_utc():%Y}" / f"{now_utc():%m}" / f"{session_id}.json"
        session = {
            "schema_version": 1,
            "id": session_id,
            "path": str(relative),
            "mode": mode,
            "owner": mode,
            "targets": targets,
            "status": "active",
            "started_at": timestamp,
            "ended_at": None,
            "closed_at": None,
            "active_seconds": None,
            "segments": [{"started_at": timestamp, "ended_at": None}],
            "events": [],
            "summary": None,
        }
        self.write_session(session)
        write_json(self.current_path, {"active": {"id": session_id, "path": str(relative)}})
        self.log_activity(session, "session_start", f"{mode} session started", targets)
        self.generate_dashboard()
        self.generate_flashcards_data()
        return session

    def pause(self) -> dict:
        session = self.current_session()
        if not session or session["status"] != "active":
            raise ValueError("no active session to pause")
        timestamp = iso(now_utc())
        session["segments"][-1]["ended_at"] = timestamp
        session["status"] = "paused"
        self.log_activity(session, "pause", "Session paused", session["targets"])
        self.write_session(session)
        self.generate_dashboard()
        self.generate_flashcards_data()
        return session

    def resume(self) -> dict:
        session = self.current_session()
        if not session or session["status"] != "paused":
            raise ValueError("no paused session to resume")
        session["segments"].append({"started_at": iso(now_utc()), "ended_at": None})
        session["status"] = "active"
        self.log_activity(session, "resume", "Session resumed", session["targets"])
        self.generate_dashboard()
        self.generate_flashcards_data()
        return session

    def note(self, target: str, text: str) -> None:
        self.require_targets([target])
        session = self.current_session()
        if not session or session["status"] != "active":
            raise ValueError("notes require an active session")
        subject, topic, subtopic = self.index[target]
        path = self.root / "notes" / subject["id"] / topic["id"] / f"{target}.md"
        if not path.exists():
            source_text = ", ".join(subtopic.get("source_ids", []))
            atomic_text(path, f"# {subtopic['title']}\n\nSources: {source_text}\n")
        with path.open("a", encoding="utf-8") as handle:
            handle.write(f"\n## {iso(now_utc())}\n\n{text.strip()}\n\n_Session: {session['id']}_\n")
        self.log_activity(session, "note", text.strip(), [target], {"note_path": str(path.relative_to(self.root))})
        self.generate_dashboard()
        self.generate_flashcards_data()

    def flashcard(self, target: str, front: str, back: str) -> dict:
        self.require_targets([target])
        session = self.current_session()
        if not session or session["status"] != "active":
            raise ValueError("flashcards require an active session")
        card = {
            "id": f"card-{uuid.uuid4().hex[:10]}",
            "target": target,
            "front": front.strip(),
            "back": back.strip(),
            "created_at": iso(now_utc()),
            "due_at": iso(now_utc()),
            "interval_days": 0,
            "streak": 0,
        }
        self.cards["cards"].append(card)
        self.save_cards()
        self.log_activity(session, "flashcard", front.strip(), [target], {"card_id": card["id"]})
        self.generate_dashboard()
        self.generate_flashcards_data()
        return card

    def review_interval(self, score: float, streak: int) -> int:
        review = self.policy["review"]
        bucket = str(max(0, min(4, int(round(score)))))
        base = review["base_interval_days_by_score"][bucket]
        if score >= 2 and streak > 1:
            base *= review["streak_multiplier"] ** (streak - 1)
        return min(review["maximum_interval_days"], max(1, int(round(base))))

    def assess(self, target: str, score: float, question: str, answer: str,
               kind: str, hints: int, card_id: str | None) -> dict:
        self.require_targets([target])
        if not 0 <= score <= 4:
            raise ValueError("score must be between 0 and 4")
        if hints < 0:
            raise ValueError("hints cannot be negative")
        session = self.current_session()
        if not session or session["status"] != "active":
            raise ValueError("assessments require an active session")
        if session["mode"] == "external":
            raise ValueError("external study is unverified and cannot update mastery")
        if target not in session["targets"]:
            raise ValueError("assessment target is outside the active session scope")
        card = None
        if card_id:
            matches = [item for item in self.cards["cards"] if item["id"] == card_id]
            if not matches:
                raise ValueError(f"unknown flashcard {card_id}")
            card = matches[0]
            if card["target"] != target:
                raise ValueError("flashcard target does not match assessment target")
        timestamp = now_utc()
        entry = self.progress["subtopics"].setdefault(target, blank_progress())
        previous_count = entry.get("assessments", 0)
        previous = float(entry.get("mastery", 0))
        alpha = self.policy["mastery"]["mode_alpha"].get(session["mode"], 0.35)
        updated = score if previous_count == 0 else previous + alpha * (score - previous)
        previous_assessed = entry.get("last_assessed_at")
        if score >= 2:
            entry["recall_streak"] = entry.get("recall_streak", 0) + 1
        else:
            entry["recall_streak"] = 0
            entry["lapses"] = entry.get("lapses", 0) + 1
        entry.update({
            "mastery": round(updated, 4),
            "assessments": previous_count + 1,
            "last_assessed_at": iso(timestamp),
            "last_score": score,
            "confidence": round(1 - math.exp(-(previous_count + 1) / self.policy["mastery"]["confidence_evidence_scale"]), 4),
            "total_hints": entry.get("total_hints", 0) + hints,
        })
        interval = self.review_interval(score, entry["recall_streak"])
        entry["next_review_at"] = iso(timestamp + timedelta(days=interval))
        dimension = entry["dimensions"].setdefault(kind, {"count": 0, "score": 0.0})
        dimension["score"] = score if dimension["count"] == 0 else dimension["score"] + alpha * (score - dimension["score"])
        dimension["count"] += 1
        entry["history"].append({"session_id": session["id"], "timestamp": iso(timestamp), "score": score, "kind": kind, "hints": hints})
        entry["history"] = entry["history"][-12:]
        self.save_progress()

        if card:
            card["streak"] = card.get("streak", 0) + 1 if score >= 2 else 0
            card["interval_days"] = self.review_interval(score, card["streak"])
            card["due_at"] = iso(timestamp + timedelta(days=card["interval_days"]))
            card["last_score"] = score
            card["last_reviewed_at"] = iso(timestamp)
            self.save_cards()
        self.log_activity(session, "assessment", question.strip(), [target], {
            "score": score, "answer_summary": answer.strip(), "kind": kind,
            "hints": hints, "card_id": card_id, "previous_assessed_at": previous_assessed,
        })
        self.generate_dashboard()
        self.generate_flashcards_data()
        return entry

    def coverage(self, subject_id: str, milestone: str) -> tuple[bool, list[str]]:
        required_level = 2 if milestone == "interview-ready" else 3
        missing = []
        for subject, _, subtopic in self.index.values():
            if subject["id"] != subject_id:
                continue
            if milestone == "interview-ready" and subtopic["tier"] != "core":
                continue
            if milestone == "prepared" and subtopic["tier"] == "expert":
                continue
            entry = self.progress["subtopics"].get(subtopic["id"], blank_progress())
            if entry.get("assessments", 0) == 0 or entry.get("mastery", 0) < required_level:
                missing.append(subtopic["id"])
        return not missing, missing

    def gate(self, subject_id: str, milestone: str, score: float, notes: str) -> dict:
        if not 0 <= score <= 4:
            raise ValueError("score must be between 0 and 4")
        session = self.current_session()
        if not session or session["mode"] != "interview" or session["status"] != "active":
            raise ValueError("a gate requires an active interview session")
        if not any(self.index[target][0]["id"] == subject_id for target in session["targets"]):
            raise ValueError("gate subject is outside the active interview scope")
        if subject_id not in {subject["id"] for subject in self.curriculum["subjects"]}:
            raise ValueError("unknown subject")
        if milestone not in {"interview-ready", "prepared"}:
            raise ValueError("milestone must be interview-ready or prepared")
        eligible, missing = self.coverage(subject_id, milestone)
        gates = self.progress["milestones"].setdefault(subject_id, {})
        gate = gates.setdefault(milestone, {"passed": False, "attempts": []})
        threshold = self.policy["milestones"]["gate_pass_scores"][milestone]
        gate_satisfied = eligible and score >= threshold
        timestamp = now_utc()
        qualifying = False
        if milestone == "interview-ready":
            qualifying = gate_satisfied
        elif gate_satisfied:
            spacing = self.policy["milestones"]["prepared_gate_minimum_spacing_days"]
            prior_passes = [parse_time(item["timestamp"]) for item in gate["attempts"] if item.get("gate_satisfied")]
            qualifying = any((timestamp - prior).days >= spacing for prior in prior_passes)
        attempt = {
            "timestamp": iso(timestamp), "session_id": session["id"], "score": score,
            "eligible": eligible, "missing": missing, "gate_satisfied": gate_satisfied,
            "notes": notes.strip(),
        }
        gate["attempts"].append(attempt)
        gate["passed"] = bool(gate.get("passed") or qualifying)
        gate["last_result"] = "passed" if qualifying else "recorded"
        self.save_progress()
        self.log_activity(session, "gate", f"{subject_id} {milestone} gate", [target for target in session["targets"] if self.index[target][0]["id"] == subject_id], attempt)
        self.generate_dashboard()
        self.generate_flashcards_data()
        return attempt | {"milestone_passed": gate["passed"]}

    def finish(self, summary: str, interrupted: bool = False) -> dict:
        session = self.current_session()
        if not session:
            raise ValueError("no active or paused session to finish")
        effective = now_utc()
        if interrupted and session.get("events"):
            effective = parse_time(session["events"][-1]["timestamp"])
        effective_iso = iso(effective)
        if session["segments"] and session["segments"][-1]["ended_at"] is None:
            session["segments"][-1]["ended_at"] = effective_iso
        session["wall_seconds"] = active_seconds(session["segments"])
        session["active_seconds"] = active_seconds(
            session["segments"], session.get("events", []), self.idle_gap_seconds()
        )
        session["ended_at"] = effective_iso
        session["closed_at"] = iso(now_utc())
        session["status"] = "interrupted" if interrupted else "finished"
        session["summary"] = summary.strip()
        if session["mode"] in {"learn", "revise", "external"}:
            for target in session["targets"]:
                entry = self.progress["subtopics"].setdefault(target, blank_progress())
                entry["study_sessions"] = entry.get("study_sessions", 0) + 1
                entry["last_studied_at"] = effective_iso
                if not entry.get("next_review_at"):
                    entry["next_review_at"] = iso(effective + timedelta(days=1))
        self.save_progress()
        self.log_activity(session, "session_finish", summary.strip(), session["targets"], {
            "interrupted": interrupted, "active_seconds": session["active_seconds"],
            "wall_seconds": session["wall_seconds"],
        }, timestamp=iso(now_utc()))
        self.write_session(session)
        write_json(self.current_path, {"active": None})
        self.generate_dashboard()
        self.generate_flashcards_data()
        return session

    def apply_time_correction(self, session: dict, new_seconds: int, reason: str, source: str) -> dict:
        """Append a time correction; the original value stays in the record."""
        old_seconds = int(session.get("active_seconds") or 0)
        if new_seconds == old_seconds:
            return {"session_id": session["id"], "old_seconds": old_seconds, "new_seconds": new_seconds, "changed": False}
        session.setdefault("time_corrections", []).append({
            "timestamp": iso(now_utc()), "old_seconds": old_seconds,
            "new_seconds": new_seconds, "reason": reason, "source": source,
        })
        session["active_seconds"] = new_seconds
        self.log_activity(
            session, "time_correction",
            f"Active time corrected {old_seconds}s -> {new_seconds}s ({reason})",
            session.get("targets", []),
            {"old_seconds": old_seconds, "new_seconds": new_seconds, "reason": reason, "source": source},
        )
        return {"session_id": session["id"], "old_seconds": old_seconds, "new_seconds": new_seconds, "changed": True}

    def retime(self, session_id: str | None, minutes: int | None, reason: str, apply_all: bool = False) -> list[dict]:
        """Correct recorded active time. Corrections are appended, never rewritten."""
        results = []
        if apply_all:
            cap = self.idle_gap_seconds()
            if cap is None:
                raise ValueError("policy session.idle_gap_minutes is not set; there is nothing to recompute")
            for path in sorted((self.root / "sessions").glob("**/*.json")):
                session = load_json(path)
                if not session or session.get("status") not in {"finished", "interrupted"}:
                    continue
                if session.get("mode") == "external":
                    continue  # declared minutes, not measured segments
                new_seconds = active_seconds(session["segments"], session.get("events", []), cap)
                results.append(self.apply_time_correction(
                    session, new_seconds, reason.strip() or "idle-gap cap applied", "backfill"
                ))
        else:
            if not session_id:
                raise ValueError("--session is required unless --all is used")
            if minutes is None or minutes <= 0:
                raise ValueError("minutes must be a positive integer")
            if not reason.strip():
                raise ValueError("a reason is required for a manual retime")
            session = self.find_session(session_id)
            if session.get("status") not in {"finished", "interrupted"}:
                raise ValueError("only closed sessions can be retimed; finish the session first")
            results.append(self.apply_time_correction(session, minutes * 60, reason.strip(), "manual"))
        self.generate_dashboard()
        self.generate_flashcards_data()
        return results

    def external(self, targets: list[str], minutes: int, text: str) -> dict:
        self.require_targets(targets)
        targets = list(dict.fromkeys(targets))
        if minutes <= 0:
            raise ValueError("external minutes must be positive")
        if self.current_session():
            raise ValueError("finish the current session before recording external study")
        end = now_utc()
        start = end - timedelta(minutes=minutes)
        session_id = f"external-{end:%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
        relative = Path("sessions") / f"{end:%Y}" / f"{end:%m}" / f"{session_id}.json"
        session = {
            "schema_version": 1, "id": session_id, "path": str(relative), "mode": "external",
            "owner": "external", "targets": targets, "status": "finished",
            "started_at": iso(start), "ended_at": iso(end), "closed_at": iso(end),
            "active_seconds": minutes * 60,
            "segments": [{"started_at": iso(start), "ended_at": iso(end)}],
            "events": [], "summary": text.strip(), "verified": False,
        }
        for target in targets:
            entry = self.progress["subtopics"].setdefault(target, blank_progress())
            entry["study_sessions"] = entry.get("study_sessions", 0) + 1
            entry["last_studied_at"] = iso(end)
            if not entry.get("next_review_at"):
                entry["next_review_at"] = iso(end + timedelta(days=1))
        self.save_progress()
        self.log_activity(session, "external_study", text.strip(), targets, {"minutes": minutes, "verified": False})
        self.write_session(session)
        self.generate_dashboard()
        self.generate_flashcards_data()
        return session

    def artifact(self, target: str, path: str, standalone: bool) -> None:
        self.require_targets([target])
        artifact_path = self.root / path
        if not artifact_path.exists():
            raise ValueError(f"artifact does not exist: {path}")
        session = self.current_session()
        if session and session["status"] != "active":
            raise ValueError("artifacts require an active session")
        if not session and not standalone:
            raise ValueError("no active session; use --standalone for artifact-only activity")
        self.log_activity(session, "artifact", f"Created {path}", [target], {"path": path, "evidence": False})
        self.generate_dashboard()
        self.generate_flashcards_data()

    def event(self, event_type: str, message: str, targets: list[str], standalone: bool) -> None:
        if targets:
            self.require_targets(targets)
        session = self.current_session()
        if session and session["status"] != "active":
            raise ValueError("events require an active session")
        if not session and not standalone:
            raise ValueError("no active session; use --standalone for activity-only events")
        self.log_activity(session, event_type, message, targets)
        self.generate_dashboard()
        self.generate_flashcards_data()

    def due_cards(self, include_future: bool = False) -> list[dict]:
        threshold = now_utc() + timedelta(days=self.policy["review"]["due_soon_days"])
        return sorted((card for card in self.cards["cards"] if include_future or parse_time(card["due_at"]) <= threshold), key=lambda card: card["due_at"])

    def subject_summary(self, subject: dict) -> dict:
        subtopics = [item for item in self.index.values() if item[0]["id"] == subject["id"]]
        core = [item for item in subtopics if item[2]["tier"] == "core"]
        safe_practical = [item for item in core if item[2].get("safe_practical")]
        prepared = [item for item in subtopics if item[2]["tier"] in {"core", "prepared"}]

        def meets(items, level):
            count = 0
            for _, _, subtopic in items:
                entry = self.progress["subtopics"].get(subtopic["id"], blank_progress())
                if entry.get("assessments", 0) and entry.get("mastery", 0) >= level:
                    count += 1
            return count

        entries = [self.progress["subtopics"].get(item[2]["id"], blank_progress()) for item in subtopics]
        studied = [entry["last_studied_at"] for entry in entries if entry.get("last_studied_at")]
        assessed = [entry["last_assessed_at"] for entry in entries if entry.get("last_assessed_at")]
        safe_missing = []
        for _, _, subtopic in core:
            required = 3 if subtopic.get("safe_practical") else 2
            entry = self.progress["subtopics"].get(subtopic["id"], blank_progress())
            if not entry.get("assessments") or entry.get("mastery", 0) < required:
                safe_missing.append(subtopic["id"])
        gates = self.progress["milestones"].get(subject["id"], {})
        return {
            "id": subject["id"], "title": subject["title"],
            "core_ready": meets(core, 2), "core_total": len(core),
            "safe_practical_ready": meets(safe_practical, 3), "safe_practical_total": len(safe_practical),
            "prepared_ready": meets(prepared, 3), "prepared_total": len(prepared),
            "safe_complete": not safe_missing, "safe_missing": safe_missing,
            "average_mastery": round(sum(entry.get("mastery", 0) for entry in entries) / max(1, len(entries)), 2),
            "last_studied_at": max(studied) if studied else None,
            "last_assessed_at": max(assessed) if assessed else None,
            "last_activity_at": max(studied + assessed) if studied or assessed else None,
            "interview_ready_passed": gates.get("interview-ready", {}).get("passed", False),
            "prepared_passed": gates.get("prepared", {}).get("passed", False),
            "gate_attempts": {name: len(gates.get(name, {}).get("attempts", [])) for name in ("interview-ready", "prepared")},
        }

    def suggestions(self, available_minutes: int = 30) -> list[dict]:
        if available_minutes <= 0:
            raise ValueError("available minutes must be positive")
        at = now_utc()
        weights = self.policy["suggestions"]["weights"]
        estimates = self.policy["session"]["action_estimates_minutes"]
        recency = {}
        for subject in self.curriculum["subjects"]:
            summary = self.subject_summary(subject)
            dates = [value for value in (summary["last_studied_at"], summary["last_assessed_at"]) if value]
            recency[subject["id"]] = max(dates) if dates else None
        known_recency = [value for value in recency.values() if value]
        oldest = min(known_recency) if known_recency and len(known_recency) == len(recency) else None
        candidates = []
        study_history = []
        for target, entry in self.progress["subtopics"].items():
            if target not in self.index:
                continue
            studied_at = parse_time(entry.get("last_studied_at"))
            if studied_at is not None:
                study_history.append((studied_at, self.order[target], target))
        last_study = max(study_history, default=None)
        last_studied_target = last_study[2] if last_study else None
        last_topic = self.index[last_studied_target][1] if last_studied_target else None
        last_subtopic = self.index[last_studied_target][2] if last_studied_target else None

        def add(action, target, priority, reason, breakdown):
            subject, topic, subtopic = self.index[target]
            breakdown = list(breakdown)
            if recency[subject["id"]] is None or recency[subject["id"]] == oldest:
                rotation_bonus = weights["subject_rotation_bonus"]
                priority += rotation_bonus
                breakdown.append(("Subject rotation", rotation_bonus))
            candidates.append({
                "action": action, "skill": ACTION_SKILL[action], "target": target, "targets": [target],
                "subject": subject["id"], "subject_title": subject["title"], "topic": topic["id"], "title": subtopic["title"],
                "priority": round(priority, 2),
                "priority_breakdown": [{"label": label, "value": round(value, 2)} for label, value in breakdown],
                "reason": reason, "estimated_minutes": estimates[action], "curriculum_order": self.order[target],
            })

        for target, (subject, topic, subtopic) in self.index.items():
            entry = self.progress["subtopics"].get(target, blank_progress())
            mastery = entry.get("mastery", 0)
            assessments = entry.get("assessments", 0)
            studied = entry.get("study_sessions", 0)
            if assessments and mastery < self.policy["mastery"]["weak_level"]:
                weakness_bonus = (2 - mastery) * weights["weakness_bonus"]
                add("RELEARN", target, weights["critical_repair"] + weakness_bonus,
                    f"Last evidence is weak ({mastery:.2f}/4); repair the misconception before adding scope.",
                    [("Critical repair", weights["critical_repair"]), ("Weakness bonus", weakness_bonus)])
            elif entry.get("next_review_at") and assessments:
                overdue = days_old(entry["next_review_at"], at)
                if overdue is not None and overdue >= -self.policy["review"]["due_soon_days"]:
                    overdue_bonus = max(0, overdue) * weights["overdue_per_day"]
                    breakdown = [("Due review", weights["overdue_review"])]
                    if overdue_bonus:
                        breakdown.append(("Overdue time", overdue_bonus))
                    add("REVIEW", target, weights["overdue_review"] + overdue_bonus,
                        f"Retrieval is due (mastery {mastery:.2f}/4); test recall before rereading.", breakdown)
            if studied and not assessments:
                study_count_bonus = studied * weights["study_count_bonus"]
                add("INTERVIEW", target, weights["unassessed_study"] + study_count_bonus,
                    f"Studied in {studied} session(s) but has no assessment evidence.",
                    [("Unassessed study", weights["unassessed_study"]), ("Study sessions", study_count_bonus)])
            elif assessments and days_old(entry.get("last_assessed_at"), at) is not None and days_old(entry["last_assessed_at"], at) >= self.policy["mastery"]["reevaluation_days"]:
                age = days_old(entry["last_assessed_at"], at)
                age_bonus = min(age, 60)
                add("INTERVIEW", target, weights["stale_evidence"] + age_bonus,
                    f"Assessment evidence is {int(age)} days old; re-evaluate rather than assuming retention.",
                    [("Stale evidence", weights["stale_evidence"]), ("Evidence age", age_bonus)])
            prerequisites = subtopic.get("prerequisites", [])
            prerequisites_met = all(self.progress["subtopics"].get(req, blank_progress()).get("mastery", 0) >= 2 for req in prerequisites)
            if subtopic["tier"] == "core" and not studied and not assessments and prerequisites_met:
                same_topic = last_topic is not None and topic["id"] == last_topic["id"]
                builds_on_last = last_studied_target in prerequisites
                continuity_options = []
                if same_topic:
                    continuity_options.append(("Topic continuity", weights["topic_continuity_bonus"]))
                if builds_on_last:
                    continuity_options.append(("Prerequisite continuity", weights["prerequisite_continuity_bonus"]))
                continuity = max(continuity_options, key=lambda option: option[1], default=None)
                continuity_bonus = continuity[1] if continuity else 0
                reason = "Prerequisites are met and this is the next unstudied core subtopic."
                if same_topic:
                    reason += f" It continues {topic['title']} after {last_subtopic['title']}, reinforcing that lesson in a related context."
                if builds_on_last:
                    reason += f" It directly builds on the most recently studied subtopic, {last_subtopic['title']}."
                breakdown = [("New learning", weights["new_learning"])]
                if continuity:
                    breakdown.append(continuity)
                add("LEARN_NEXT", target, weights["new_learning"] + continuity_bonus, reason, breakdown)

        for subject in self.curriculum["subjects"]:
            for milestone in ("interview-ready", "prepared"):
                gate = self.progress["milestones"].get(subject["id"], {}).get(milestone, {})
                eligible, missing = self.coverage(subject["id"], milestone)
                if eligible and not gate.get("passed"):
                    required_targets = [item[2]["id"] for item in self.index.values() if item[0]["id"] == subject["id"] and (milestone == "prepared" or item[2]["tier"] == "core") and (milestone == "interview-ready" or item[2]["tier"] != "expert")]
                    target = required_targets[0]
                    candidate = {
                        "action": "MILESTONE_INTERVIEW", "skill": "interview", "target": target, "targets": required_targets,
                        "subject": subject["id"], "subject_title": subject["title"], "topic": "mixed", "title": f"{subject['title']} {milestone} gate",
                        "priority": weights["milestone"],
                        "priority_breakdown": [{"label": "Milestone gate", "value": weights["milestone"]}],
                        "reason": f"All {milestone} competency coverage is present; only the gate remains.",
                        "estimated_minutes": estimates["MILESTONE_INTERVIEW"], "curriculum_order": -1,
                    }
                    candidates.append(candidate)

        fits = [item for item in candidates if item["estimated_minutes"] <= available_minutes]
        if fits:
            candidates = fits
        for item in candidates:
            item["fits_time"] = item["estimated_minutes"] <= available_minutes
        candidates.sort(key=lambda item: (-item["priority"], item["curriculum_order"]))
        return candidates[:self.policy["suggestions"]["maximum_results"]]

    def activity(self) -> list[dict]:
        if not self.activity_path.exists():
            return []
        events = []
        with self.activity_path.open(encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    events.append(json.loads(line))
        return events

    def anomalies(self, at: datetime | None = None) -> list[dict]:
        at = at or now_utc()
        settings = self.policy["activity"]
        start = at - timedelta(days=settings["analysis_window_days"])
        events = self.activity()
        recent = [event for event in events if parse_time(event["timestamp"]) >= start]
        warnings = []
        starts = [event for event in recent if event["type"] == "session_start"]
        interview_count = sum(event["mode"] == "interview" for event in starts)
        learning_count = sum(event["mode"] in {"learn", "revise"} for event in starts)
        if interview_count >= settings["interview_loop_minimum_interviews"] and learning_count == 0:
            warnings.append({"kind": "interview-loop", "title": "Interview loop", "detail": f"{interview_count} interviews in {settings['analysis_window_days']} days with no learn/revise session."})
        subject_sessions = Counter()
        subject_seconds = Counter()
        corrections = self.time_corrections()
        for event in starts:
            for subject in event.get("subjects", []):
                subject_sessions[subject] += 1
        for event in recent:
            if event["type"] not in {"session_finish", "external_study"}:
                continue
            seconds = event.get("data", {}).get("active_seconds", event.get("data", {}).get("minutes", 0) * 60)
            seconds = corrections.get(event.get("session_id"), seconds)
            for subject in event.get("subjects", []):
                subject_seconds[subject] += seconds
        total = sum(subject_sessions.values())
        total_seconds = sum(subject_seconds.values())
        if total >= settings["overfocus_minimum_sessions"] and subject_sessions:
            if total_seconds:
                subject, seconds = subject_seconds.most_common(1)[0]
                share = seconds / total_seconds
                detail = f"{subject} accounts for {share:.0%} of recent active time ({round(seconds / 60)} minutes)."
            else:
                subject, count = subject_sessions.most_common(1)[0]
                share = count / total
                detail = f"{subject} accounts for {count}/{total} recent sessions."
            if share >= settings["overfocus_share"]:
                warnings.append({"kind": "overfocus", "title": "Subject overfocus", "detail": detail})
        for subject in self.curriculum["subjects"]:
            summary = self.subject_summary(subject)
            last = summary["last_activity_at"]
            age = days_old(last, at)
            if last and age >= settings["neglect_days"] and total:
                warnings.append({"kind": "neglect", "title": f"{subject['title']} neglected", "detail": f"No recorded activity for {int(age)} days."})
        overdue = sum(1 for entry in self.progress["subtopics"].values() if entry.get("next_review_at") and parse_time(entry["next_review_at"]) <= at)
        if overdue:
            warnings.append({"kind": "overdue", "title": "Overdue retrieval", "detail": f"{overdue} subtopic(s) have due reviews."})
        stale = sum(1 for entry in self.progress["subtopics"].values() if (days_old(entry.get("last_assessed_at"), at) or 0) >= self.policy["mastery"]["stale_assessment_days"])
        if stale:
            warnings.append({"kind": "stale", "title": "Stale evidence", "detail": f"{stale} assessed subtopic(s) need re-evaluation consideration."})
        stalled = [node for node, entry in self.progress["subtopics"].items() if len(entry.get("history", [])) >= 2 and all(item["score"] < 1.5 for item in entry["history"][-2:])]
        if stalled:
            warnings.append({"kind": "stalled", "title": "Repair is stalling", "detail": f"Repeated weak evidence in {len(stalled)} subtopic(s); change the teaching approach."})
        return warnings

    def dashboard_daily_activity(self) -> list[dict]:
        daily = {}
        corrections = self.time_corrections()
        for event in self.activity():
            timestamp = parse_time(event.get("timestamp"))
            if timestamp is None:
                continue
            event_type = event.get("type")
            seconds = 0
            if event_type == "session_finish":
                seconds = int(event.get("data", {}).get("active_seconds") or 0)
                seconds = corrections.get(event.get("session_id"), seconds)
            elif event_type == "external_study":
                seconds = int(event.get("data", {}).get("minutes") or 0) * 60
                seconds = corrections.get(event.get("session_id"), seconds)
            is_assessment = event_type == "assessment"
            if seconds <= 0 and not is_assessment:
                continue
            day = timestamp.astimezone().date().isoformat()
            entry = daily.setdefault(day, {
                "date": day, "learn_seconds": 0, "revise_seconds": 0,
                "interview_seconds": 0, "assessments": 0,
            })
            if seconds > 0:
                mode = event.get("mode") if event.get("mode") in {"learn", "revise", "interview"} else "learn"
                entry[f"{mode}_seconds"] += seconds
            if is_assessment:
                entry["assessments"] += 1
        return [daily[day] for day in sorted(daily)]

    def dashboard_payload(self) -> dict:
        subjects = [self.subject_summary(subject) for subject in sorted(self.curriculum["subjects"], key=lambda item: item["order"])]
        topics = []
        for subject, topic, subtopic in self.index.values():
            entry = self.progress["subtopics"].get(subtopic["id"], blank_progress())
            required = 3 if subtopic.get("safe_practical") else (2 if subtopic["tier"] == "core" else 3)
            note_path = self.root / "notes" / subject["id"] / topic["id"] / f"{subtopic['id']}.md"
            topics.append({
                "subject": subject["id"], "subject_title": subject["title"],
                "topic": topic["id"], "topic_title": topic["title"], "id": subtopic["id"],
                "title": subtopic["title"], "tier": subtopic["tier"],
                "safe_practical": subtopic.get("safe_practical", False), "required_level": required,
                "outcomes": subtopic.get("outcomes", {}), "source_ids": subtopic.get("source_ids", []),
                "note_path": str(note_path.relative_to(self.root)) if note_path.exists() else None,
                **{key: value for key, value in entry.items() if key != "history"},
                "history": entry.get("history", []),
            })
        activity = self.activity()
        limit = self.policy["activity"]["maximum_recent_events_in_dashboard"]
        lessons = sorted(str(path.relative_to(self.root)) for path in (self.root / "artifacts/lessons").glob("**/*.html")) if (self.root / "artifacts/lessons").exists() else []
        return {
            "generated_at": iso(now_utc()), "target": self.policy["default_target"],
            "subjects": subjects, "subtopics": topics, "suggestions": self.suggestions(),
            "anomalies": self.anomalies(), "activity": activity[-limit:], "daily_activity": self.dashboard_daily_activity(),
            "time_corrections": self.time_corrections(),
            "policy": {"idle_gap_minutes": self.policy.get("session", {}).get("idle_gap_minutes")},
            "artifacts": lessons, "source_links": self.source_links(),
            "current_session": load_json(self.current_path, {"active": None})["active"],
        }

    def generate_dashboard(self) -> Path:
        path = self.root / self.policy["artifacts"]["generated_data_path"]
        payload = self.dashboard_payload()
        atomic_text(path, "window.STUDY_DATA = " + json.dumps(payload, ensure_ascii=False) + ";\n")
        return path

    def generate_flashcards_data(self) -> Path:
        """Regenerate the flashcards practice page's data file after any state
        change (cards, mastery), mirroring generate_dashboard. Returns None on
        missing inputs; the generator only warns for absent source files."""
        import generate_flashcards_data

        return generate_flashcards_data.generate(self.root)

    def status_text(self) -> str:
        lines = []
        for subject in sorted(self.curriculum["subjects"], key=lambda item: item["order"]):
            summary = self.subject_summary(subject)
            lines.append(
                f"{summary['title']}: core {summary['core_ready']}/{summary['core_total']} at L2; "
                f"practical {summary['safe_practical_ready']}/{summary['safe_practical_total']} at L3; "
                f"Safe Target {'complete' if summary['safe_complete'] else 'in progress'}; "
                f"gates IR={'pass' if summary['interview_ready_passed'] else 'not passed'}, "
                f"Prepared={'pass' if summary['prepared_passed'] else 'not passed'}"
            )
        current = self.current_session()
        lines.append(f"Active session: {current['id']} ({current['status']})" if current else "Active session: none")
        return "\n".join(lines)


def comma_targets(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def print_json(data) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("validate")
    sub.add_parser("sync")
    sub.add_parser("status")
    sub.add_parser("current")
    suggest = sub.add_parser("suggest")
    suggest.add_argument("--available-minutes", type=int, default=30)
    suggest.add_argument("--json", action="store_true")
    start = sub.add_parser("start")
    start.add_argument("--mode", required=True, choices=sorted(MODES))
    start.add_argument("--targets", required=True, type=comma_targets)
    sub.add_parser("pause")
    sub.add_parser("resume")
    note = sub.add_parser("note")
    note.add_argument("--target", required=True)
    note.add_argument("--text", required=True)
    card = sub.add_parser("flashcard")
    card.add_argument("--target", required=True)
    card.add_argument("--front", required=True)
    card.add_argument("--back", required=True)
    due = sub.add_parser("due-cards")
    due.add_argument("--all", action="store_true")
    assess = sub.add_parser("assess")
    assess.add_argument("--target", required=True)
    assess.add_argument("--score", required=True, type=float)
    assess.add_argument("--question", required=True)
    assess.add_argument("--answer", default="")
    assess.add_argument("--kind", default="recall", choices=["recall", "application", "retention"])
    assess.add_argument("--hints", type=int, default=0)
    assess.add_argument("--card")
    gate = sub.add_parser("gate")
    gate.add_argument("--subject", required=True)
    gate.add_argument("--milestone", required=True, choices=["interview-ready", "prepared"])
    gate.add_argument("--score", required=True, type=float)
    gate.add_argument("--notes", default="")
    finish = sub.add_parser("finish")
    finish.add_argument("--summary", required=True)
    finish.add_argument("--interrupted", action="store_true")
    external = sub.add_parser("external")
    external.add_argument("--targets", required=True, type=comma_targets)
    external.add_argument("--minutes", type=int, required=True)
    external.add_argument("--note", required=True)
    artifact = sub.add_parser("artifact")
    artifact.add_argument("--target", required=True)
    artifact.add_argument("--path", required=True)
    artifact.add_argument("--standalone", action="store_true")
    event = sub.add_parser("event")
    event.add_argument("--type", required=True)
    event.add_argument("--message", required=True)
    event.add_argument("--targets", type=comma_targets, default=[])
    event.add_argument("--standalone", action="store_true")
    retime = sub.add_parser("retime")
    retime.add_argument("--session")
    retime.add_argument("--minutes", type=int)
    retime.add_argument("--reason", default="")
    retime.add_argument("--all", action="store_true")
    sub.add_parser("dashboard")
    return parser


def main(argv=None, root: Path = ROOT) -> int:
    args = build_parser().parse_args(argv)
    study = Study(root)
    try:
        if args.command == "validate":
            errors = study.validate()
            if errors:
                raise ValueError("\n".join(errors))
            print(f"OK: {len(study.index)} subtopics, prerequisites, sources, and state validated")
        elif args.command == "sync":
            added, archived = study.sync()
            print(f"Synchronized: {added} added, {archived} archived")
        elif args.command == "status":
            print(study.status_text())
        elif args.command == "current":
            session = study.current_session()
            if not session:
                print("No active session")
            else:
                print_json({key: session[key] for key in ("id", "mode", "status", "targets", "started_at")} | {"last_event": session["events"][-1] if session["events"] else None})
        elif args.command == "suggest":
            suggestions = study.suggestions(args.available_minutes)
            logged_actions = [{"action": item["action"], "target": item["target"], "priority": item["priority"], "reason": item["reason"]} for item in suggestions]
            study.log_activity(None, "suggestion", f"{len(suggestions)} study action(s) suggested", suggestions[0]["targets"] if suggestions else [], {"available_minutes": args.available_minutes, "actions": logged_actions})
            study.generate_dashboard()
            if args.json:
                print_json(suggestions)
            elif not suggestions:
                print("No eligible default actions. Review the curriculum or request Prepared/Expert work explicitly.")
            else:
                for index, item in enumerate(suggestions, 1):
                    print(f"{index}. {item['action']} [{item['skill']}] {item['title']} ({item['target']}) — {item['reason']} ~{item['estimated_minutes']}m")
        elif args.command == "start":
            print_json(study.start(args.mode, args.targets))
        elif args.command == "pause":
            print_json(study.pause())
        elif args.command == "resume":
            print_json(study.resume())
        elif args.command == "note":
            study.note(args.target, args.text)
            print("Note recorded")
        elif args.command == "flashcard":
            print_json(study.flashcard(args.target, args.front, args.back))
        elif args.command == "due-cards":
            print_json(study.due_cards(args.all))
        elif args.command == "assess":
            print_json(study.assess(args.target, args.score, args.question, args.answer, args.kind, args.hints, args.card))
        elif args.command == "gate":
            print_json(study.gate(args.subject, args.milestone, args.score, args.notes))
        elif args.command == "finish":
            print_json(study.finish(args.summary, args.interrupted))
        elif args.command == "external":
            print_json(study.external(args.targets, args.minutes, args.note))
        elif args.command == "artifact":
            study.artifact(args.target, args.path, args.standalone)
            print("Artifact recorded")
        elif args.command == "event":
            study.event(args.type, args.message, args.targets, args.standalone)
            print("Event recorded")
        elif args.command == "retime":
            print_json(study.retime(args.session, args.minutes, args.reason, args.all))
        elif args.command == "dashboard":
            print(study.generate_dashboard().relative_to(study.root))
    except (ValueError, KeyError, json.JSONDecodeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
