import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from study import Study, active_seconds, blank_progress, iso, main, write_json
from tests.pack_fixtures import ensure_reviewed_pack

def _test_review_payload(study, decision="approve", findings=None, reviewer="test-fresh-reviewer"):
    session = study.current_session()
    return {
        "schema_version": 1,
        "session_id": session["id"],
        "reviewer": {
            "identity": reviewer,
            "kind": "fresh_read_only_agent",
            "fresh_context": True,
            "model": "test-fixture",
        },
        "decision": decision,
        "findings": findings or [],
    }


def finish_verified(study, summary, **kwargs):
    if kwargs.get("interrupted"):
        return study.finish(summary, **kwargs)
    current = study.current_session()
    if current and current.get("status") in {"active", "paused"}:
        study.verify_session(reviewer_result=_test_review_payload(study))
    return study.finish(summary, **kwargs)


def approve_content_for_test(study, content_id):
    return study.content_set_status(
        content_id, "approved", reviewer="test-reviewer", reason="test fixture approval"
    )


PROJECT = Path(__file__).resolve().parent.parent
TARGET = "db.foundations.purpose"
NEXT = "db.foundations.relational"


class StudyTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        for name in ("curriculum.json", "policy.json", "resources.md"):
            shutil.copy(PROJECT / name, self.root / name)
        write_json(self.root / "state/progress.json", {"subtopics": {}, "milestones": {}})
        write_json(self.root / "state/current_session.json", {"active": None})
        write_json(self.root / "state/flashcards.json", {"cards": []})
        (self.root / "state/activity.jsonl").write_text("", encoding="utf-8")
        self.study = Study(self.root)
        self.study.sync()
        with redirect_stdout(io.StringIO()):
            ensure_reviewed_pack(self.study, TARGET)
            ensure_reviewed_pack(self.study, NEXT)
            ensure_reviewed_pack(self.study, "os.foundations.role")

    def tearDown(self):
        self.temporary.cleanup()

    def start_learn(self, target):
        with redirect_stdout(io.StringIO()):
            ensure_reviewed_pack(self.study, target)
        self.study.preflight(target)
        return self.study.start("learn", [target])

    def test_curriculum_sync_and_validation(self):
        self.assertEqual(len(self.study.index), 81)
        self.assertEqual(len(self.study.progress["subtopics"]), 81)
        self.assertEqual(self.study.validate(), [])

    def test_ground_zero_suggestion_and_prerequisites(self):
        suggestions = self.study.suggestions()
        self.assertTrue(suggestions)
        self.assertTrue(all(item["action"] == "LEARN_NEXT" for item in suggestions))
        targets = {item["target"] for item in suggestions}
        self.assertIn(TARGET, targets)
        self.assertNotIn(NEXT, targets)
        for item in suggestions:
            self.assertEqual(item["subject_title"], self.study.index[item["target"]][0]["title"])
            self.assertAlmostEqual(sum(part["value"] for part in item["priority_breakdown"]), item["priority"])

    def test_topic_continuity_outweighs_untouched_subject_rotation(self):
        now = datetime.now(timezone.utc)
        entry = self.study.progress["subtopics"][TARGET]
        entry.update({
            "study_sessions": 1,
            "assessments": 1,
            "mastery": 2,
            "last_studied_at": iso(now),
            "last_assessed_at": iso(now),
            "next_review_at": iso(now + timedelta(days=7)),
        })
        self.study.save_progress()

        suggestions = self.study.suggestions()
        continuation = next(item for item in suggestions if item["target"] == NEXT)
        untouched = next(item for item in suggestions if item["target"] == "os.foundations.role")
        self.assertEqual(suggestions[0]["target"], NEXT)
        self.assertEqual(continuation["priority"], 68)
        self.assertEqual(continuation["priority_breakdown"], [
            {"label": "New learning", "value": 50},
            {"label": "Topic continuity", "value": 18},
        ])
        self.assertEqual(untouched["priority"], 62)
        self.assertEqual(untouched["priority_breakdown"], [
            {"label": "New learning", "value": 50},
            {"label": "Subject rotation", "value": 12},
        ])
        self.assertIn("continues Database Foundations", continuation["reason"])

    def test_direct_prerequisite_gets_smaller_continuity_bonus_across_topics(self):
        now = datetime.now(timezone.utc)
        for target, studied_at in ((TARGET, now - timedelta(days=1)), (NEXT, now)):
            entry = self.study.progress["subtopics"][target]
            entry.update({
                "study_sessions": 1,
                "assessments": 1,
                "mastery": 2,
                "last_studied_at": iso(studied_at),
                "last_assessed_at": iso(now),
                "next_review_at": iso(now + timedelta(days=7)),
            })
        self.study.save_progress()

        suggestions = self.study.suggestions()
        continuation = next(item for item in suggestions if item["target"] == "db.modeling.er")
        self.assertEqual(continuation["priority"], 58)
        self.assertEqual(continuation["priority_breakdown"], [
            {"label": "New learning", "value": 50},
            {"label": "Prerequisite continuity", "value": 8},
        ])
        self.assertIn("directly builds on the most recently studied subtopic", continuation["reason"])
        self.assertNotIn("continues Database Foundations", continuation["reason"])

    def test_learning_and_interview_update_different_evidence(self):
        self.start_learn(TARGET)
        self.study.note(TARGET, "DBMS manages integrity and concurrency.")
        self.study.assess(TARGET, 2, "Why a DBMS?", "Correct standard examples", "recall", 0, None)
        finished = finish_verified(self.study, "Initial DBMS lesson")
        self.assertGreaterEqual(finished["active_seconds"], 0)
        entry = self.study.progress["subtopics"][TARGET]
        self.assertEqual(entry["mastery"], 1.0)
        self.assertEqual(entry["study_sessions"], 1)
        self.assertEqual(entry["assessments"], 1)
        self.assertEqual(entry["history"][-1]["context"], "formative")
        self.assertIsNotNone(entry["last_studied_at"])
        self.assertNotIn(NEXT, {item["target"] for item in self.study.suggestions() if item["action"] == "LEARN_NEXT"})

        self.study.start("interview", [TARGET])
        self.study.assess(
            TARGET, 4, "Apply DBMS concepts", "Strong application", "application", 0, None,
            context="interview", unseen_scenario=True, follow_up="handled",
        )
        finish_verified(self.study, "DBMS interview")
        entry = self.study.progress["subtopics"][TARGET]
        self.assertAlmostEqual(entry["mastery"], 2.2)
        self.assertEqual(entry["study_sessions"], 1)
        self.assertEqual(entry["assessments"], 2)
        self.assertEqual(entry["prepared_evidence"], 1)
        self.assertEqual(entry["history"][-1]["context"], "interview")
        self.assertIn(NEXT, {item["target"] for item in self.study.suggestions() if item["action"] == "LEARN_NEXT"})

    def test_external_study_does_not_change_mastery(self):
        self.study.external([TARGET], 25, "Read a database introduction")
        entry = self.study.progress["subtopics"][TARGET]
        self.assertEqual(entry["study_sessions"], 1)
        self.assertEqual(entry["mastery"], 0)
        self.assertEqual(entry["assessments"], 0)

    def test_flashcard_scheduling(self):
        self.start_learn(TARGET)
        finish_verified(self.study, "taught ACID")
        self.study.start("revise", [TARGET])
        card = self.study.flashcard(TARGET, "What does ACID stand for?", "Atomicity, Consistency, Isolation, Durability")
        taught = iso(datetime.now(timezone.utc) - timedelta(days=2))
        self.study.assess(
            TARGET, 3, card["front"], "Correct", "retention", 0, card["id"],
            context="retention", teaching_timestamp=taught,
        )
        stored = next(item for item in self.study.cards["cards"] if item["id"] == card["id"])
        self.assertEqual(stored["streak"], 1)
        self.assertEqual(stored["interval_days"], 7)
        finish_verified(self.study, "Revision")

    def test_due_review_becomes_suggestion(self):
        entry = self.study.progress["subtopics"][TARGET]
        entry["assessments"] = 1
        entry["mastery"] = 2
        entry["next_review_at"] = iso(datetime.now(timezone.utc) - timedelta(days=2))
        self.study.save_progress()
        actions = {item["action"]: item for item in self.study.suggestions()}
        self.assertIn("REVIEW", actions)
        self.assertEqual(actions["REVIEW"]["target"], TARGET)

    def test_gate_does_not_pass_without_coverage(self):
        self.study.start("interview", [TARGET])
        result = self.study.gate("db", "interview-ready", 4, "Coverage not yet present")
        self.assertFalse(result["eligible"])
        self.assertFalse(result["milestone_passed"])
        finish_verified(self.study, "Early gate attempt")

    def test_artifact_standalone_is_not_learning_evidence(self):
        path = self.root / "artifacts/lessons/db/example.html"
        path.parent.mkdir(parents=True)
        path.write_text("<html></html>", encoding="utf-8")
        self.study.artifact(TARGET, "artifacts/lessons/db/example.html", True)
        entry = self.study.progress["subtopics"][TARGET]
        self.assertEqual(entry["mastery"], 0)
        self.assertEqual(entry["study_sessions"], 0)
        self.assertEqual(self.study.activity()[-1]["type"], "artifact")

    def test_active_duration_excludes_paused_segments(self):
        segments = [
            {"started_at": "2026-01-01T10:00:00Z", "ended_at": "2026-01-01T10:20:00Z"},
            {"started_at": "2026-01-01T12:00:00Z", "ended_at": "2026-01-01T12:05:30Z"},
        ]
        self.assertEqual(active_seconds(segments), 1530)

    def test_dashboard_is_file_url_compatible_data(self):
        path = self.study.generate_dashboard()
        text = path.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("window.STUDY_DATA = "))
        self.assertIn("db.foundations.purpose", text)
        self.assertIn("suggestions", text)

    def test_dashboard_daily_activity_uses_full_history(self):
        self.study.log_activity(None, "session_finish", "Earlier study", [TARGET], {"active_seconds": 600}, "2026-01-01T12:00:00Z")
        self.study.log_activity(None, "external_study", "Later study", [TARGET], {"minutes": 30}, "2026-01-02T12:00:00Z")
        self.study.log_activity(None, "assessment", "Scored retrieval", [TARGET], {"score": 3}, "2026-01-02T12:30:00Z")
        self.study.policy["activity"]["maximum_recent_events_in_dashboard"] = 1
        self.study.store.save_document("policy", self.study.policy)

        payload = self.study.dashboard_payload()
        self.assertEqual(len(payload["activity"]), 1)
        self.assertEqual(len(payload["daily_activity"]), 2)
        earlier, later = payload["daily_activity"]
        self.assertEqual(earlier["learn_seconds"], 600)
        self.assertEqual(later["learn_seconds"], 1800)
        self.assertEqual(later["assessments"], 1)
        self.assertLess(earlier["date"], later["date"])

    def test_flashcard_regenerates_flashcards_data(self):
        self.start_learn(TARGET)
        card = self.study.flashcard(TARGET, "Front?", "Back!")
        finish_verified(self.study, "done")
        path = self.root / "artifacts" / "flashcards-data.js"
        text = path.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("window.FLASHCARDS_DATA = "))
        self.assertIn(card["id"], text)

    def test_invalid_card_does_not_partially_update_mastery(self):
        self.study.start("interview", [TARGET])
        with self.assertRaises(ValueError):
            self.study.assess(TARGET, 4, "Question", "Answer", "recall", 0, "missing-card")
        entry = self.study.progress["subtopics"][TARGET]
        self.assertEqual(entry["mastery"], 0)
        self.assertEqual(entry["assessments"], 0)
        finish_verified(self.study, "Invalid card check")

    def test_milestone_recommendation_contains_all_required_targets(self):
        core = [subtopic for subject, _, subtopic in self.study.index.values() if subject["id"] == "db" and subtopic["tier"] == "core"]
        for subtopic in core:
            entry = self.study.progress["subtopics"][subtopic["id"]]
            entry["assessments"] = 1
            entry["mastery"] = 2
        self.study.save_progress()
        milestone = next(item for item in self.study.suggestions() if item["action"] == "MILESTONE_INTERVIEW")
        self.assertEqual(len(milestone["targets"]), len(core))
        with redirect_stdout(io.StringIO()):
            for target in milestone["targets"]:
                ensure_reviewed_pack(self.study, target)
        self.study.start("interview", milestone["targets"])
        result = self.study.gate("db", "interview-ready", 2, "Covered standard fundamentals")
        self.assertTrue(result["milestone_passed"])
        finish_verified(self.study, "Interview Ready gate")

    def test_cli_suggestion_is_added_to_learning_graph(self):
        output = io.StringIO()
        with redirect_stdout(output):
            result = main(["suggest", "--json"], self.root)
        self.assertEqual(result, 0)
        self.assertTrue(json.loads(output.getvalue()))
        event = self.study.activity()[-1]
        self.assertEqual(event["type"], "suggestion")
        self.assertEqual(event["mode"], "standalone")
        self.assertIn("actions", event["data"])

    def test_time_based_subject_overfocus_warning(self):
        for _ in range(4):
            self.study.log_activity(None, "session_start", "DB lesson", [TARGET])
            self.study.log_activity(None, "session_finish", "DB lesson complete", [TARGET], {"active_seconds": 1800})
        warnings = self.study.anomalies()
        self.assertIn("overfocus", {warning["kind"] for warning in warnings})

    def test_pause_resume_and_single_active_session(self):
        session = self.start_learn(TARGET)
        with self.assertRaises(ValueError):
            self.study.start("learn", [NEXT])
        self.study.pause()
        self.assertEqual(self.study.current_session()["status"], "paused")
        with self.assertRaises(ValueError):
            self.study.note(TARGET, "This should not be recorded while paused")
        self.study.resume()
        finished = finish_verified(self.study, "Lifecycle check")
        self.assertEqual(len(finished["segments"]), 2)
        self.assertTrue(all(segment["ended_at"] for segment in finished["segments"]))
        self.assertIsNone(self.study.current_session())

    def test_interrupted_session_ends_at_last_recorded_event(self):
        self.start_learn(TARGET)
        self.study.note(TARGET, "Last useful event")
        last_event_time = self.study.current_session()["events"][-1]["timestamp"]
        finished = finish_verified(self.study, "Recovered later", interrupted=True)
        self.assertEqual(finished["ended_at"], last_event_time)
        self.assertEqual(finished["status"], "interrupted")

    def test_assessment_must_be_inside_session_scope(self):
        self.study.start("interview", [TARGET])
        with self.assertRaises(ValueError):
            self.study.assess(NEXT, 3, "Out of scope", "Answer", "recall", 0, None)
        self.assertEqual(self.study.progress["subtopics"][NEXT]["assessments"], 0)
        finish_verified(self.study, "Scope check")

    def test_engaged_time_caps_idle_gaps_between_events(self):
        segments = [{"started_at": "2026-01-01T10:00:00Z", "ended_at": "2026-01-01T12:00:00Z"}]
        events = [
            {"timestamp": "2026-01-01T10:00:00Z"},
            {"timestamp": "2026-01-01T10:05:00Z"},
            {"timestamp": "2026-01-01T11:30:00Z"},
            {"timestamp": "2026-01-01T11:35:00Z"},
        ]
        # 5 min + 85 min capped to 10 + 5 min + 25 min capped to 10 = 30 minutes.
        self.assertEqual(active_seconds(segments, events, 600), 1800)
        self.assertEqual(active_seconds(segments), 7200)

    def test_engaged_time_handles_multiple_segments_and_rejects_bad_cap(self):
        segments = [
            {"started_at": "2026-01-01T10:00:00Z", "ended_at": "2026-01-01T10:10:00Z"},
            {"started_at": "2026-01-01T12:00:00Z", "ended_at": "2026-01-01T12:10:00Z"},
        ]
        events = [{"timestamp": "2026-01-01T10:10:00Z"}, {"timestamp": "2026-01-01T12:00:00Z"}]
        self.assertEqual(active_seconds(segments, events, 600), 1200)
        with self.assertRaises(ValueError):
            active_seconds(segments, events, 0)

    def test_finish_records_engaged_and_wall_time(self):
        self.start_learn(TARGET)
        session = self.study.current_session()
        session["segments"][-1]["ended_at"] = "2026-01-01T12:00:00Z"
        session["segments"][-1]["started_at"] = "2026-01-01T10:00:00Z"
        session["events"] = [
            {"timestamp": "2026-01-01T10:00:00Z", "type": "session_start"},
            {"timestamp": "2026-01-01T10:04:00Z", "type": "note"},
        ]
        self.study.write_session(session)
        finished = finish_verified(self.study, "Engaged time check")
        self.assertEqual(finished["wall_seconds"], 7200)
        # 4 minutes of recorded activity plus a capped 2-hour tail.
        self.assertEqual(finished["active_seconds"], 840)

    def test_manual_retime_appends_correction_and_dashboard_uses_it(self):
        self.start_learn(TARGET)
        session = self.study.current_session()
        session["segments"][-1] = {"started_at": "2026-01-01T10:00:00Z", "ended_at": "2026-01-01T12:00:00Z"}
        session["events"] = [
            {"timestamp": "2026-01-01T10:00:00Z", "type": "session_start"},
            {"timestamp": "2026-01-01T10:03:00Z", "type": "note"},
        ]
        self.study.write_session(session)
        finished = finish_verified(self.study, "Retime check")
        self.assertEqual(self.study.dashboard_payload()["daily_activity"][-1]["learn_seconds"], finished["active_seconds"])
        results = self.study.retime(finished["id"], 20, "Real study time was 20 minutes")
        self.assertTrue(results[0]["changed"])
        stored = self.study.find_session(finished["id"])
        self.assertEqual(stored["active_seconds"], 1200)
        self.assertEqual(len(stored["time_corrections"]), 1)
        self.assertEqual(self.study.activity()[-1]["type"], "time_correction")
        self.assertEqual(self.study.time_corrections()[finished["id"]], 1200)
        self.assertEqual(self.study.dashboard_payload()["daily_activity"][-1]["learn_seconds"], 1200)

    def test_retime_rejects_open_sessions_and_bad_input(self):
        session = self.start_learn(TARGET)
        with self.assertRaises(ValueError):
            self.study.retime(session["id"], 20, "Still open")
        with self.assertRaises(ValueError):
            self.study.retime("does-not-exist", 20, "Unknown session")
        finish_verified(self.study, "Closed")
        with self.assertRaises(ValueError):
            self.study.retime(session["id"], 0, "Zero minutes")
        with self.assertRaises(ValueError):
            self.study.retime(session["id"], 20, "")

    def test_retime_all_recomputes_closed_sessions_and_skips_external(self):
        legacy = {
            "schema_version": 1, "id": "20260101-100000-abc123",
            "path": "sessions/2026/01/20260101-100000-abc123.json",
            "mode": "learn", "owner": "learn", "targets": [TARGET], "status": "finished",
            "started_at": "2026-01-01T10:00:00Z", "ended_at": "2026-01-01T12:00:00Z",
            "closed_at": "2026-01-01T12:00:00Z", "active_seconds": 7200,
            "segments": [{"started_at": "2026-01-01T10:00:00Z", "ended_at": "2026-01-01T12:00:00Z"}],
            "events": [
                {"timestamp": "2026-01-01T10:00:00Z", "type": "session_start"},
                {"timestamp": "2026-01-01T10:03:00Z", "type": "note"},
            ],
            "summary": "Recorded before the idle-gap cap existed",
        }
        self.study.write_session(legacy)
        external = self.study.external([TARGET], 45, "Read a chapter")
        results = self.study.retime(None, None, "", True)
        self.assertTrue(any(item["session_id"] == legacy["id"] and item["changed"] for item in results))
        self.assertEqual(self.study.find_session(legacy["id"])["active_seconds"], 780)
        self.assertFalse(any(item["session_id"] == external["id"] for item in results))
        self.assertEqual(self.study.find_session(external["id"])["active_seconds"], 45 * 60)


if __name__ == "__main__":
    unittest.main()
