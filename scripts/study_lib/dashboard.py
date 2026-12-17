"""Dashboard payload generation, flashcard data refresh, and status text."""

from __future__ import annotations

import json
from pathlib import Path

from .common import atomic_text, blank_progress, iso, now_utc, parse_time


class DashboardMixin:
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
            is_assessment = event_type == "assessment" and (event.get("data") or {}).get("context") != "diagnostic"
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
        self._refresh_state_from_store()
        subjects = [self.subject_summary(subject) for subject in sorted(self.curriculum["subjects"], key=lambda item: item["order"])]
        topics = []
        for subject, topic, subtopic in self.index.values():
            entry = self.progress["subtopics"].get(subtopic["id"], blank_progress())
            required = 3 if subtopic.get("safe_practical") else (2 if subtopic["tier"] == "core" else 3)
            note_path = self.root / "notes" / subject["id"] / topic["id"] / f"{subtopic['id']}.md"
            trusted_notes = self.trusted_notes(subtopic["id"])
            visible_note_path = (
                trusted_notes[-1].get("path") if trusted_notes else None
            )
            topics.append({
                "subject": subject["id"], "subject_title": subject["title"],
                "topic": topic["id"], "topic_title": topic["title"], "id": subtopic["id"],
                "title": subtopic["title"], "tier": subtopic["tier"],
                "safe_practical": subtopic.get("safe_practical", False), "required_level": required,
                "outcomes": subtopic.get("outcomes", {}), "source_ids": subtopic.get("source_ids", []),
                "note_path": visible_note_path,
                **{key: value for key, value in entry.items() if key != "history"},
                "history": entry.get("history", []),
            })
        activity = self.activity()
        limit = self.policy["activity"]["maximum_recent_events_in_dashboard"]
        content_items = self.content_list(include_legacy=True)
        content_counts = {}
        for item in content_items:
            content_counts[item["status"]] = content_counts.get(item["status"], 0) + 1
        open_findings = {}
        for finding in self.findings(status="open"):
            open_findings[finding["severity"]] = open_findings.get(finding["severity"], 0) + 1
        lessons = sorted(
            item["path"] for item in self.trusted_artifacts()
            if str(item.get("path", "")).startswith("artifacts/lessons/")
        )
        return {
            "generated_at": iso(now_utc()), "target": self.policy["default_target"],
            "subjects": subjects, "subtopics": topics, "suggestions": self.suggestions(),
            "anomalies": self.anomalies(), "activity": activity[-limit:], "daily_activity": self.dashboard_daily_activity(),
            "time_corrections": self.time_corrections(),
            "policy": {"idle_gap_minutes": self.policy.get("session", {}).get("idle_gap_minutes")},
            "artifacts": lessons, "source_links": self.source_links(),
            "current_session": self.current_session_pointer().get("active"),
            "content_status_counts": content_counts,
            "open_findings": open_findings,
        }

    def generate_dashboard(self) -> Path:
        if self._active_tx is not None:
            return self.root / self.policy["artifacts"]["generated_data_path"]
        with self._export_lock():
            self._refresh_state_from_store()
            path = self.root / self.policy["artifacts"]["generated_data_path"]
            payload = self.dashboard_payload()
            atomic_text(path, "window.STUDY_DATA = " + json.dumps(payload, ensure_ascii=False) + ";\n")
            self.generate_glossary_pages()
            if hasattr(self, "render_sources"):
                self.render_sources()
            return path

    def generate_flashcards_data(self) -> Path:
        """Regenerate the flashcards practice page's data file after any state
        change (cards, mastery), mirroring generate_dashboard. Returns None on
        missing inputs; the generator only warns for absent source files."""
        import generate_flashcards_data

        if self._active_tx is not None:
            return self.root / "artifacts/flashcards-data.js"
        return generate_flashcards_data.generate(self.root)

    def status_text(self) -> str:
        self._refresh_state_from_store()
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
