"""Dashboard payload generation, flashcard data refresh, and status text."""

from __future__ import annotations

import json
from pathlib import Path

from .common import atomic_text, blank_progress, iso, now_utc, parse_time
from .health import HEALTH_EVENT_TYPES


class DashboardMixin:
    def dashboard_daily_activity(self) -> list[dict]:
        daily = {}
        corrections = self.time_corrections()
        for event in self.activity():
            timestamp = parse_time(event.get("timestamp"))
            if timestamp is None:
                continue
            event_type = event.get("type")
            data = event.get("data") or {}
            seconds = 0
            overrun = 0
            paused = 0
            idle = 0
            if event_type == "session_finish":
                raw_seconds = int(data.get("active_seconds") or 0)
                seconds = int(corrections.get(event.get("session_id"), raw_seconds))
                effective_hard = data.get("effective_hard_limit_seconds")
                if isinstance(effective_hard, (int, float)):
                    overrun = max(0, seconds - int(effective_hard))
                else:
                    overrun = int(data.get("overrun_seconds") or 0)
                paused = int(data.get("paused_seconds") or 0)
                idle = int(data.get("idle_seconds") or 0)
            elif event_type == "external_study":
                seconds = int(data.get("minutes") or 0) * 60
                seconds = int(corrections.get(event.get("session_id"), seconds))
            active_learning = max(0, seconds - overrun)
            is_assessment = event_type == "assessment" and data.get("context") != "diagnostic"
            if seconds <= 0 and not is_assessment:
                continue
            day = timestamp.astimezone().date().isoformat()
            entry = daily.setdefault(day, {
                "date": day, "learn_seconds": 0, "revise_seconds": 0,
                "interview_seconds": 0, "assessments": 0,
                "active_learning_seconds": 0, "overrun_seconds": 0,
                "paused_seconds": 0, "idle_seconds": 0,
            })
            if seconds > 0:
                mode = event.get("mode") if event.get("mode") in {"learn", "revise", "interview"} else "learn"
                entry[f"{mode}_seconds"] += seconds
                entry["active_learning_seconds"] += active_learning
                entry["overrun_seconds"] += overrun
                entry["paused_seconds"] += paused
                entry["idle_seconds"] += idle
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
        maintainer_only_activity_types = set(HEALTH_EVENT_TYPES) | {
            "session_verification", "verification_override",
        }
        activity = [
            event for event in self.activity()
            if event.get("type") not in maintainer_only_activity_types
        ]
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
        daily = self.dashboard_daily_activity()
        time_summary = {
            "active_learning_seconds": sum(int(item.get("active_learning_seconds", 0) or 0) for item in daily),
            "overrun_seconds": sum(int(item.get("overrun_seconds", 0) or 0) for item in daily),
            "paused_seconds": sum(int(item.get("paused_seconds", 0) or 0) for item in daily),
            "idle_seconds": sum(int(item.get("idle_seconds", 0) or 0) for item in daily),
            "active_seconds": sum(
                int(item.get("learn_seconds", 0) or 0)
                + int(item.get("revise_seconds", 0) or 0)
                + int(item.get("interview_seconds", 0) or 0)
                for item in daily
            ),
        }
        current_payload = self.current_session_pointer().get("active")
        if current_payload:
            session = self.current_session()
            if session:
                pacing_status = self.pacing_status(session)
                current_payload = {
                    **current_payload,
                    "mode": session.get("mode"),
                    "status": session.get("status"),
                    "targets": session.get("targets") or [],
                    "started_at": session.get("started_at"),
                    "phase": pacing_status.get("phase"),
                    "phase_history": pacing_status.get("phase_history") or [],
                    "budget": pacing_status.get("budget"),
                    "extensions": pacing_status.get("extensions") or [],
                    "overload": pacing_status.get("overload"),
                    "prerequisite_repair": pacing_status.get("prerequisite_repair"),
                    "legacy_unphased": bool(pacing_status.get("legacy")),
                    "pacing_label": pacing_status.get("label"),
                    "pacing": pacing_status,
                }
        return {
            "generated_at": iso(now_utc()), "target": self.policy["default_target"],
            "subjects": subjects, "subtopics": topics, "suggestions": self.suggestions(),
            "anomalies": self.anomalies(), "activity": activity[-limit:], "daily_activity": daily,
            "time_summary": time_summary,
            "time_corrections": self.time_corrections(),
            "policy": {
                "idle_gap_minutes": self.policy.get("session", {}).get("idle_gap_minutes"),
                "pacing": self.policy.get("pacing", {}),
            },
            "artifacts": lessons, "source_links": self.source_links(),
            "current_session": current_payload,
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
            if hasattr(self, "generate_project_health"):
                self.generate_project_health()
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
        if current:
            session_line = f"Active session: {current['id']} ({current['status']})"
            pacing = self.pacing_status(current)
            if pacing.get("legacy"):
                session_line += " · pacing: legacy/unphased"
            else:
                budget = pacing.get("budget") or {}
                session_line += (
                    f" · phase: {pacing.get('phase')} · engaged {budget.get('engaged_seconds', 0)}s"
                    f"/{budget.get('effective_hard_limit_seconds', 0)}s"
                    f" · overrun {budget.get('overrun_seconds', 0)}s"
                    f" · extensions {budget.get('extensions_count', 0)}/{budget.get('max_extensions', 0)}"
                )
                overload = pacing.get("overload") or {}
                if overload.get("active"):
                    session_line += " · overload: consolidation"
            lines.append(session_line)
        else:
            lines.append("Active session: none")
        return "\n".join(lines)
