"""Session lifecycle recorder and non-assessment activity commands."""

from __future__ import annotations

import uuid
from datetime import timedelta
from pathlib import Path

from .common import MODES, active_seconds, atomic_text, blank_progress, iso, load_json, now_utc, parse_time, write_json


class RecorderMixin:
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
            path.parent.mkdir(parents=True, exist_ok=True)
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
