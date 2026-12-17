import contextlib
import hashlib
import io
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from study import (  # noqa: E402
    EVIDENCE_CONTEXTS,
    Study,
    StudyStore,
    blank_progress,
    evidence_policy,
    iso,
    main,
    migrate_root,
    now_utc,
    write_json,
)
from study_lib.evidence import (  # noqa: E402
    recompute_entry_metrics,
    review_interval,
    validate_policy_evidence,
)
from study_lib.migration import verify_root  # noqa: E402
from tests.pack_fixtures import ensure_reviewed_pack  # noqa: E402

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
OTHER_TARGET = "db.foundations.architecture"


def quiet():
    return contextlib.redirect_stdout(io.StringIO())


class EvidenceTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        for name in ("curriculum.json", "policy.json", "resources.md"):
            shutil.copy(PROJECT / name, self.root / name)
        (self.root / "artifacts/library").mkdir(parents=True)
        shutil.copy(
            PROJECT / "artifacts/library/manifest.json",
            self.root / "artifacts/library/manifest.json",
        )
        write_json(self.root / "state/progress.json", {"subtopics": {}, "milestones": {}})
        write_json(self.root / "state/current_session.json", {"active": None})
        write_json(self.root / "state/flashcards.json", {"cards": []})
        (self.root / "state/activity.jsonl").write_text("", encoding="utf-8")
        self.study = Study(self.root)
        self.study.sync()
        with quiet():
            ensure_reviewed_pack(self.study, TARGET)
            ensure_reviewed_pack(self.study, OTHER_TARGET)

    def tearDown(self):
        self.temporary.cleanup()

    def start_learn(self, target=TARGET):
        with quiet():
            ensure_reviewed_pack(self.study, target)
            self.study.preflight(target)
        return self.study.start("learn", [target])

    def entry(self, target=TARGET):
        return self.study.progress["subtopics"][target]

    def run_cli(self, *args):
        out = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(list(args), self.root)
        return code, out.getvalue(), err.getvalue()

    def test_context_semantics_all_five_contexts_and_record_fields(self):
        self.start_learn()
        study = self.study
        baseline = {
            key: self.entry().get(key)
            for key in (
                "mastery", "confidence", "assessments", "recall_streak", "lapses",
                "total_hints", "next_review_at", "last_assessed_at", "last_score",
            )
        }
        study.assess(
            TARGET, 0, "Orientation check", "Model revealed", "recall", 2, None,
            context="diagnostic",
        )
        after_diag = self.entry()
        for key, value in baseline.items():
            self.assertEqual(after_diag.get(key), value, key)
        diag = after_diag["history"][-1]
        self.assertEqual(diag["context"], "diagnostic")
        self.assertEqual(diag["hints"], 2)
        self.assertEqual(diag["independence"], "hinted")
        self.assertEqual(study.activity()[-1]["data"]["context"], "diagnostic")
        self.assertEqual(study.activity()[-1]["data"]["kind"], "recall")

        study.assess(
            TARGET, 4, "Feedback check", "Explains correction", "application", 0, None,
            context="immediate_correction", independence="independent",
        )
        immediate = self.entry()
        self.assertEqual(immediate["mastery"], 1.0)  # score * 0.25 initial weight
        self.assertEqual(immediate["assessments"], 1)
        self.assertEqual(immediate["recall_streak"], 0)
        self.assertEqual(immediate["confidence"], 0.0)
        self.assertIsNone(immediate["next_review_at"])
        self.assertEqual(immediate["history"][-1]["context"], "immediate_correction")
        self.assertEqual(immediate["history"][-1]["kind"], "application")

        for _ in range(3):
            study.assess(
                TARGET, 3, "Learning check", "Correct example", "recall", 0, None,
                context="formative",
            )
        formative = self.entry()
        self.assertLess(formative["mastery"], 2.0)
        self.assertEqual(formative["assessments"], 4)
        self.assertEqual(formative["recall_streak"], 0)
        self.assertEqual(formative["confidence"], 0.0)
        self.assertIsNone(formative["next_review_at"])
        self.assertEqual(formative["history"][-1]["context"], "formative")
        finish_verified(study, "learned target")
        baseline_review = self.entry()["next_review_at"]
        self.assertIsNotNone(baseline_review)

        study.start("interview", [TARGET])
        study.assess(
            TARGET, 2, "Interview recall", "Accurate familiar answer", "recall", 0, None,
            context="interview",
        )
        interview = self.entry()
        self.assertGreater(interview["mastery"], formative["mastery"])
        self.assertGreater(interview["confidence"], 0.0)
        self.assertEqual(interview["recall_streak"], 0)
        self.assertEqual(interview["next_review_at"], baseline_review)
        self.assertEqual(interview["history"][-1]["context"], "interview")
        self.assertEqual(interview["history"][-1]["kind"], "recall")
        finish_verified(study, "interview")

        study.start("revise", [TARGET])
        taught = iso(now_utc() - timedelta(hours=30))
        study.assess(
            TARGET, 3, "Delayed recall", "Strong delayed answer", "retention", 0, None,
            context="retention", teaching_timestamp=taught,
            teaching_session_id=study.current_session()["id"],
        )
        retained = self.entry()
        self.assertEqual(retained["recall_streak"], 1)
        self.assertEqual(retained["retention_reviews"], 1)
        self.assertNotEqual(retained["next_review_at"], baseline_review)
        last = retained["history"][-1]
        self.assertEqual(last["context"], "retention")
        self.assertEqual(last["kind"], "retention")
        self.assertTrue(last["delayed"])
        self.assertTrue(last["retention_credit"])
        self.assertEqual(last["teaching_session_id"], study.current_session()["id"])
        self.assertEqual(last["teaching_timestamp"], taught)
        for field in (
            "evidence_id", "concept", "concepts", "teaching_session_id",
            "teaching_timestamp", "independence", "unseen_scenario", "follow_up",
            "hints", "answer_summary", "delayed", "retention_credit",
            "prepared_eligible",
        ):
            self.assertIn(field, last)
        event_data = study.activity()[-1]["data"]
        for field in (
            "context", "kind", "concept", "concepts", "independence",
            "unseen_scenario", "follow_up", "hints", "answer_summary",
            "teaching_session_id", "teaching_timestamp", "delayed",
            "retention_credit", "prepared_eligible", "evidence_id",
        ):
            self.assertIn(field, event_data)
        evidence_rows = study.store.get_assessment_evidence(TARGET)
        self.assertEqual(len(evidence_rows), len(retained["history"]))
        self.assertEqual(evidence_rows[-1]["context"], "retention")
        self.assertTrue(evidence_rows[-1]["retention_credit"])
        finish_verified(study, "revise")
        self.assertEqual(study.validate(), [])

    def test_repeated_same_session_formative_checks_cannot_compound_or_extend(self):
        self.start_learn()
        study = self.study
        for index in range(20):
            study.assess(
                TARGET, 4 if index % 2 else 3, f"Check {index}", "answer", "application",
                0, None, context="formative",
            )
            entry = self.entry()
            self.assertIsNone(entry["next_review_at"])
            self.assertEqual(entry["recall_streak"], 0)
        entry = self.entry()
        self.assertEqual(len(entry["history"]), 20)
        self.assertEqual(entry["assessments"], 20)
        self.assertLess(entry["mastery"], 1.8)
        self.assertEqual(entry["confidence"], 0.0)
        self.assertEqual(entry["retention_reviews"], 0)
        self.assertEqual(entry["recall_streak"], 0)
        finish_verified(study, "many checks")
        after_finish = self.entry()
        parsed_finish = datetime.fromisoformat(after_finish["next_review_at"].replace("Z", "+00:00"))
        parsed_studied = datetime.fromisoformat(after_finish["last_studied_at"].replace("Z", "+00:00"))
        self.assertLessEqual((parsed_finish - parsed_studied).total_seconds(), 86400 + 5)
        self.assertLess((parsed_finish - parsed_studied).total_seconds(), 3 * 86400)

    def test_hints_independence_and_immediate_correction_ordering(self):
        self.start_learn()
        study = self.study
        before_version = study.store.state_version()
        before_events = len(study.activity())
        with self.assertRaises(ValueError):
            study.assess(
                TARGET, 2, "Bad hints", "answer", "recall", 1, None,
                context="formative", independence="independent",
            )
        self.assertEqual(study.store.state_version(), before_version)
        self.assertEqual(len(study.activity()), before_events)
        self.assertEqual(self.entry()["assessments"], 0)

        study.assess(
            TARGET, 4, "Hinted check", "answer", "recall", 2, None,
            context="formative",
        )
        entry = self.entry()
        self.assertEqual(entry["history"][-1]["independence"], "hinted")
        self.assertEqual(entry["total_hints"], 2)
        self.assertEqual(entry["mastery"], 2.0)  # 4 * 0.5 initial formative weight
        # Hinted/diagnostic checks never gain confidence or retention credit.
        study.assess(
            TARGET, 4, "Hinted retention", "answer", "retention", 1, None,
            context="retention", teaching_timestamp=iso(now_utc() - timedelta(hours=48)),
        )
        entry = self.entry()
        self.assertEqual(entry["recall_streak"], 0)
        self.assertEqual(entry["retention_reviews"], 0)
        self.assertFalse(entry["history"][-1]["retention_credit"])
        self.assertEqual(entry["confidence"], 0.0)
        finish_verified(study, "hints check")
        self.assertEqual(study.validate(), [])

    def test_prepared_evidence_validation_and_coverage(self):
        self.start_learn()
        self.study.assess(TARGET, 2, "Baseline", "answer", "recall", 0, None)
        finish_verified(self.study, "taught")
        self.study.start("interview", [TARGET])
        study = self.study
        version = study.store.state_version()
        events = len(study.activity())
        rows = len(study.store.get_assessment_evidence(TARGET))
        invalid_cases = [
            ({}, "Prepared evidence"),
            ({"unseen_scenario": True, "follow_up": "handled", "independence": "hinted"}, "independent"),
            ({"unseen_scenario": True, "follow_up": "handled", "hints": 1}, "hints"),
            ({"follow_up": "handled"}, "unseen scenario"),
            ({"unseen_scenario": False, "follow_up": "handled"}, "unseen scenario"),
            ({"unseen_scenario": True}, "follow_up"),
            ({"unseen_scenario": True, "follow_up": "partial"}, "follow_up"),
            ({"unseen_scenario": True, "follow_up": "missed"}, "follow_up"),
            ({"unseen_scenario": True, "follow_up": "handled", "independence": "assisted"}, "independent"),
            ({"unseen_scenario": True, "follow_up": "handled", "kind": "recall"}, None),
        ]
        for extra, expected in invalid_cases:
            kwargs = {
                "context": "interview", "unseen_scenario": extra.get("unseen_scenario"),
                "follow_up": extra.get("follow_up"), "independence": extra.get("independence"),
                "hints": extra.get("hints", 0),
            }
            kind = extra.get("kind", "application")
            with self.subTest(extra=extra):
                if expected is None:
                    # Non-application high scores are recorded but not Prepared evidence.
                    before = self.entry()["assessments"]
                    study.assess(TARGET, 3, "Recall high", "answer", kind, 0, None,
                                 context="interview", unseen_scenario=True, follow_up="handled")
                    self.assertEqual(self.entry()["assessments"], before + 1)
                    self.assertEqual(self.entry()["prepared_evidence"], 0)
                    continue
                with self.assertRaises(ValueError) as error:
                    study.assess(TARGET, 3, "Bad prepared", "answer", kind, kwargs["hints"], None,
                                 context=kwargs["context"],
                                 unseen_scenario=kwargs["unseen_scenario"],
                                 follow_up=kwargs["follow_up"],
                                 independence=kwargs["independence"])
                self.assertIn(expected, str(error.exception))
        self.assertEqual(self.entry()["prepared_evidence"], 0)
        study.assess(
            TARGET, 3, "Prepared application", "Applied to unseen scenario and handled follow-up",
            "application", 0, None, context="interview", independence="independent",
            unseen_scenario=True, follow_up="handled",
        )
        entry = self.entry()
        self.assertEqual(entry["prepared_evidence"], 1)
        self.assertTrue(entry["history"][-1]["prepared_eligible"])
        self.assertEqual(study.validate(), [])
        finish_verified(study, "prepared valid")

        # Validation catches a tampered Prepared claim missing follow-up handling.
        conn = sqlite3.connect(self.root / "state/study.db")
        row = conn.execute(
            "SELECT data FROM progress_history WHERE subtopic_id = ? AND position = ?",
            (TARGET, len(entry["history"]) - 1),
        ).fetchone()
        tampered = json.loads(row[0])
        tampered["follow_up"] = "missed"
        tampered["prepared_eligible"] = True
        conn.execute(
            "UPDATE progress_history SET data = ?, follow_up = 'missed' WHERE subtopic_id = ? AND position = ?",
            (json.dumps(tampered), TARGET, len(entry["history"]) - 1),
        )
        conn.commit()
        conn.close()
        errors = Study(self.root).validate()
        self.assertTrue(any("Prepared evidence" in error for error in errors), errors)

    def test_prepared_coverage_requires_prepared_evidence(self):
        study = self.study
        study.sync()
        required = [
            subtopic["id"]
            for subject in study.curriculum["subjects"] if subject["id"] == "db"
            for topic in subject["topics"] for subtopic in topic["subtopics"]
            if subtopic["tier"] in {"core", "prepared"}
        ]
        for subtopic_id in required:
            entry = study.progress["subtopics"].setdefault(subtopic_id, blank_progress())
            entry.update({"assessments": 1, "mastery": 3.0, "prepared_evidence": 0})
        study.save_progress()
        eligible, missing = study.coverage("db", "prepared")
        self.assertFalse(eligible)
        self.assertEqual(set(missing), set(required))
        for subtopic_id in required:
            study.progress["subtopics"][subtopic_id]["prepared_evidence"] = 1
        study.save_progress()
        eligible, missing = study.coverage("db", "prepared")
        self.assertTrue(eligible, missing)
        self.assertEqual(missing, [])

    def test_confidence_uses_independent_sessions_days_and_quality_not_volume(self):
        self.start_learn()
        for _ in range(5):
            self.study.assess(TARGET, 4, "Formative", "answer", "application", 0, None)
        self.assertEqual(self.entry()["confidence"], 0.0)
        finish_verified(self.study, "lesson")

        self.study.start("interview", [TARGET])
        self.study.assess(
            TARGET, 4, "Independent one", "answer", "application", 0, None,
            context="interview", unseen_scenario=True, follow_up="handled",
        )
        first = self.entry()["confidence"]
        basis = self.entry()["evidence_summary"]["confidence_basis"]
        self.assertEqual(basis["sessions"], 1)
        self.assertEqual(basis["days"], 1)
        self.assertGreater(first, 0.0)
        self.assertLess(first, 1.0)
        for _ in range(6):
            self.study.assess(
                TARGET, 4, "Same session repeat", "answer", "application", 0, None,
                context="interview", unseen_scenario=True, follow_up="handled",
            )
        after_repeats = self.entry()["confidence"]
        self.assertEqual(after_repeats, first)
        self.assertEqual(self.entry()["independent_sessions"], 1)
        self.assertEqual(self.entry()["independent_days"], 1)
        finish_verified(self.study, "interview")

        self.study.start("interview", [TARGET])
        self.study.assess(
            TARGET, 3, "Second session same day", "answer", "recall", 0, None,
            context="interview",
        )
        second = self.entry()
        self.assertGreater(second["confidence"], first)
        self.assertEqual(second["independent_sessions"], 2)
        self.assertEqual(second["independent_days"], 1)
        # Quality score 3/4 lowers/anchors the second session's representative.
        self.assertEqual(second["evidence_summary"]["confidence_basis"]["sessions"], 2)
        finish_verified(self.study, "interview two")
        self.assertEqual(self.study.validate(), [])

    def test_confidence_recompute_depends_on_days_and_quality(self):
        policy = self.study.policy
        entry = {"study_sessions": 0, "last_studied_at": None}

        def record(session_id, timestamp, score):
            return {
                "session_id": session_id, "timestamp": timestamp, "score": score,
                "kind": "recall", "hints": 0, "concept": "c", "concepts": ["c"],
                "context": "interview", "independence": "independent",
                "unseen_scenario": None, "follow_up": "not_assessed",
                "teaching_session_id": session_id, "teaching_timestamp": timestamp,
                "teaching_source": "current_session", "session_mode": "interview",
                "delayed": False, "retention_credit": False, "prepared_eligible": False,
            }

        single = recompute_entry_metrics(entry, [record("s1", "2026-01-01T10:00:00Z", 4)], policy)
        repeated = recompute_entry_metrics(entry, [
            record("s1", "2026-01-01T10:00:00Z", 4),
            record("s1", "2026-01-01T10:05:00Z", 4),
        ], policy)
        self.assertEqual(repeated["confidence"], single["confidence"])
        self.assertEqual(repeated["independent_sessions"], 1)
        self.assertEqual(repeated["independent_days"], 1)
        same_day = recompute_entry_metrics(entry, [
            record("s1", "2026-01-01T10:00:00Z", 4),
            record("s2", "2026-01-01T11:00:00Z", 4),
        ], policy)
        different_day = recompute_entry_metrics(entry, [
            record("s1", "2026-01-01T10:00:00Z", 4),
            record("s2", "2026-01-02T11:00:00Z", 4),
        ], policy)
        self.assertEqual(same_day["independent_sessions"], 2)
        self.assertEqual(same_day["independent_days"], 1)
        self.assertEqual(different_day["independent_sessions"], 2)
        self.assertEqual(different_day["independent_days"], 2)
        self.assertGreater(different_day["confidence"], same_day["confidence"])
        quality_low = recompute_entry_metrics(entry, [
            record("s1", "2026-01-01T10:00:00Z", 1),
            record("s2", "2026-01-02T11:00:00Z", 1),
        ], policy)
        self.assertLess(quality_low["confidence"], different_day["confidence"])
        self.assertLessEqual(different_day["confidence"], 1.0)

    def test_untaught_material_becomes_diagnostic(self):
        self.study.start("interview", [OTHER_TARGET])
        self.study.assess(OTHER_TARGET, 0, "Unknown?", "No idea", "recall", 0, None)
        entry = self.entry(OTHER_TARGET)
        self.assertEqual(entry["history"][-1]["context"], "diagnostic")
        self.assertEqual(entry["assessments"], 0)
        self.assertEqual(entry["mastery"], 0.0)
        self.assertEqual(entry["lapses"], 0)
        self.assertEqual(entry["confidence"], 0.0)
        self.assertIsNone(entry["next_review_at"])
        finish_verified(self.study, "untaught")
        self.study.start("revise", [OTHER_TARGET])
        self.study.assess(
            OTHER_TARGET, 4, "Explicit interview on untaught", "guess", "application", 0, None,
            context="interview", unseen_scenario=True, follow_up="handled",
        )
        entry = self.entry(OTHER_TARGET)
        self.assertEqual(entry["history"][-1]["context"], "diagnostic")
        self.assertEqual(entry["assessments"], 0)
        self.assertEqual(entry["mastery"], 0.0)
        finish_verified(self.study, "untaught revise")
        self.assertEqual(self.study.validate(), [])

    def test_delayed_retention_streak_interval_caps_reset_and_flashcards(self):
        self.start_learn()
        self.study.assess(TARGET, 2, "Baseline", "answer", "recall", 0, None)
        finish_verified(self.study, "lesson")
        card = None
        expected_intervals = []
        for streak in range(1, 7):
            self.study.start("revise", [TARGET])
            if card is None:
                card = self.study.flashcard(TARGET, "What is ACID?", "Atomicity, Consistency, Isolation, Durability")
            taught = iso(now_utc() - timedelta(hours=48))
            self.study.assess(
                TARGET, 3, f"Delayed review {streak}", "Good delayed recall", "retention",
                0, card["id"], context="retention", teaching_timestamp=taught,
            )
            entry = self.entry()
            self.assertEqual(entry["recall_streak"], streak)
            self.assertEqual(entry["retention_reviews"], streak)
            interval_days = review_interval(self.study.policy, 3, streak)
            expected_intervals.append(interval_days)
            last_ts = datetime.fromisoformat(entry["history"][-1]["timestamp"].replace("Z", "+00:00"))
            next_ts = datetime.fromisoformat(entry["next_review_at"].replace("Z", "+00:00"))
            self.assertAlmostEqual((next_ts - last_ts).total_seconds() / 86400, interval_days, places=3)
            self.assertLessEqual(interval_days, self.study.policy["review"]["maximum_interval_days"])
            stored_card = next(item for item in self.study.cards["cards"] if item["id"] == card["id"])
            self.assertEqual(stored_card["streak"], streak)
            self.assertEqual(stored_card["interval_days"], interval_days)
            finish_verified(self.study, "delayed revise")
        self.assertEqual(expected_intervals[0], 7)
        self.assertEqual(expected_intervals[-1], self.study.policy["review"]["maximum_interval_days"])
        self.assertEqual(expected_intervals, sorted(expected_intervals))

        # Same-session and hinted retention never extend streak/interval or cards.
        before = self.entry()
        self.study.start("revise", [TARGET])
        same_card = self.study.flashcard(TARGET, "Same?", "Session")
        self.study.assess(
            TARGET, 4, "Same-session retention", "answer", "retention", 0, same_card["id"],
            context="retention",
        )
        after_same = self.entry()
        self.assertEqual(after_same["recall_streak"], before["recall_streak"])
        self.assertEqual(after_same["retention_reviews"], before["retention_reviews"])
        self.assertEqual(after_same["next_review_at"], before["next_review_at"])
        stored_same = next(item for item in self.study.cards["cards"] if item["id"] == same_card["id"])
        self.assertEqual(stored_same["streak"], 0)
        self.assertEqual(stored_same["interval_days"], 0)
        self.study.assess(
            TARGET, 3, "Hinted delayed retention", "answer", "retention", 2, None,
            context="retention", teaching_timestamp=iso(now_utc() - timedelta(hours=48)),
        )
        after_hinted = self.entry()
        self.assertEqual(after_hinted["recall_streak"], before["recall_streak"])
        self.assertEqual(after_hinted["next_review_at"], before["next_review_at"])
        self.assertEqual(after_hinted["confidence"], before["confidence"])
        # A failed delayed retention resets the streak and shortens the interval.
        self.study.assess(
            TARGET, 1, "Failed delayed retention", "answer", "application", 0, None,
            context="retention", teaching_timestamp=iso(now_utc() - timedelta(hours=48)),
        )
        failed = self.entry()
        self.assertEqual(failed["recall_streak"], 0)
        self.assertEqual(failed["next_review_at"] == after_hinted["next_review_at"], False)
        finish_verified(self.study, "failed retention")
        self.assertEqual(self.study.validate(), [])

        # Huge streaks stay capped.
        self.assertLessEqual(review_interval(self.study.policy, 4, 10_000),
                             self.study.policy["review"]["maximum_interval_days"])

    def test_dashboard_payload_and_js_show_evidence_contexts(self):
        self.start_learn()
        self.study.assess(TARGET, 2, "Formative check", "answer", "recall", 0, None, context="formative")
        finish_verified(self.study, "lesson")
        self.study.start("interview", [TARGET])
        self.study.assess(
            TARGET, 3, "Prepared application", "answer", "application", 0, None,
            context="interview", unseen_scenario=True, follow_up="handled",
        )
        finish_verified(self.study, "interview")
        with quiet():
            self.study.generate_dashboard()
        payload = self.study.dashboard_payload()
        topic = next(item for item in payload["subtopics"] if item["id"] == TARGET)
        self.assertEqual(topic["evidence_summary"]["contexts"], {"formative": 1, "interview": 1})
        self.assertEqual(topic["prepared_evidence"], 1)
        self.assertEqual(topic["history"][-1]["context"], "interview")
        data_text = (self.root / "artifacts/dashboard-data.js").read_text(encoding="utf-8")
        self.assertIn("formative", data_text)
        self.assertIn("interview", data_text)
        js = (PROJECT / "artifacts/assets/dashboard.js").read_text(encoding="utf-8")
        for token in ("evidenceCell", "evidenceHistoryLine", "entry.context", "retention_credit", "evidence_summary"):
            self.assertIn(token, js)

    def test_cli_assess_flags_and_recompute_command(self):
        self.start_learn()
        code, out, err = self.run_cli(
            "assess", "--target", TARGET, "--score", "4", "--question", "CLI check",
            "--answer", "CLI answer", "--kind", "application", "--context", "formative",
            "--independence", "assisted", "--scenario", "seen", "--follow-up", "partial",
            "--hints", "1", "--concepts", "outcome:db.foundations.purpose:interview_ready",
        )
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        last = payload["history"][-1]
        self.assertEqual(last["context"], "formative")
        self.assertEqual(last["independence"], "assisted")
        self.assertIs(last["unseen_scenario"], False)
        self.assertEqual(last["follow_up"], "partial")
        self.assertEqual(last["hints"], 1)
        self.assertEqual(last["concepts"], ["outcome:db.foundations.purpose:interview_ready"])

        code, out, err = self.run_cli(
            "assess", "--target", TARGET, "--score", "2", "--question", "Bad combo",
            "--context", "formative", "--hints", "1", "--independence", "independent",
        )
        self.assertEqual(code, 2)
        self.assertIn("cannot be recorded as independent", err)
        with self.assertRaises(SystemExit) as exited:
            self.run_cli("assess", "--help")
        self.assertEqual(exited.exception.code, 0)
        help_out = io.StringIO()
        with redirect_stdout(help_out):
            try:
                main(["assess", "--help"], self.root)
            except SystemExit:
                pass
        help_text = help_out.getvalue()
        for flag in (
            "--context", "--independence", "--scenario", "--follow-up",
            "--teaching-session", "--taught-at", "--concepts",
        ):
            self.assertIn(flag, help_text)
        code, out, err = self.run_cli("recompute-evidence", "--json")
        self.assertEqual(code, 0, err)
        report = json.loads(out)
        self.assertFalse(report["applied"])
        self.assertEqual(report["evidence_count"], 1)
        finish_verified(self.study, "cli")
        self.assertEqual(self.study.validate(), [])

    def test_assess_idempotent_retry_and_validation_failure_is_atomic(self):
        self.start_learn()
        study = self.study
        before_version = study.store.state_version()
        first = study.assess(
            TARGET, 3, "Idempotent check", "answer", "recall", 0, None,
            request_id="evidence-req-1", context="formative",
        )
        after_first = study.store.state_version()
        self.assertEqual(after_first, before_version + 1)
        events_after_first = len(study.activity())
        rows_after_first = len(study.store.get_assessment_evidence(TARGET))
        second = Study(self.root).assess(
            TARGET, 3, "Idempotent check", "answer", "recall", 0, None,
            request_id="evidence-req-1", context="formative",
        )
        self.assertEqual(len(first["history"]), len(second["history"]))
        self.assertEqual(study.store.state_version(), after_first)
        self.assertEqual(len(study.activity()), events_after_first)
        self.assertEqual(len(study.store.get_assessment_evidence(TARGET)), rows_after_first)
        self.assertEqual(len(study.progress["subtopics"][TARGET]["history"]), 1)

        version_before_bad = study.store.state_version()
        events_before_bad = len(study.activity())
        with self.assertRaises(ValueError):
            study.assess(
                TARGET, 2, "Bad scenario", "answer", "recall", 0, None,
                context="formative", unseen_scenario="not-a-bool", # type: ignore[arg-type]
            )
        with self.assertRaises(ValueError):
            study.assess(
                TARGET, 2, "Unknown teaching session", "answer", "recall", 0, None,
                context="formative", teaching_session_id="missing-session",
            )
        with self.assertRaises(ValueError):
            study.assess(
                TARGET, 2, "Future teaching", "answer", "recall", 0, None,
                context="formative", teaching_timestamp=iso(now_utc() + timedelta(hours=1)),
            )
        self.assertEqual(study.store.state_version(), version_before_bad)
        self.assertEqual(len(study.activity()), events_before_bad)
        self.assertEqual(len(study.store.get_assessment_evidence(TARGET)), rows_after_first)
        finish_verified(self.study, "atomic")
        self.assertEqual(self.study.validate(), [])

    def test_taught_at_requires_timezone_and_accepts_offsets(self):
        self.start_learn()
        self.study.assess(TARGET, 2, "Baseline", "answer", "recall", 0, None)
        finish_verified(self.study, "lesson")
        self.study.start("revise", [TARGET])
        naive = (now_utc() - timedelta(hours=30)).strftime("%Y-%m-%dT%H:%M:%S")
        version = self.study.store.state_version()
        events = len(self.study.activity())
        rows = len(self.study.store.get_assessment_evidence(TARGET))
        with self.assertRaises(ValueError) as error:
            self.study.assess(
                TARGET, 3, "Naive teaching timestamp", "answer", "retention", 0, None,
                context="retention", teaching_timestamp=naive,
            )
        self.assertIn("timezone", str(error.exception))
        code, _out, err = self.run_cli(
            "assess", "--target", TARGET, "--score", "3", "--question", "Naive CLI",
            "--kind", "retention", "--context", "retention", "--taught-at", naive,
        )
        self.assertEqual(code, 2)
        self.assertIn("timezone", err)
        self.assertEqual(self.study.store.state_version(), version)
        self.assertEqual(len(self.study.activity()), events)
        self.assertEqual(len(self.study.store.get_assessment_evidence(TARGET)), rows)
        self.assertEqual(self.entry()["recall_streak"], 0)
        offset_zone = timezone(timedelta(hours=5, minutes=30))
        aware_offset = (now_utc() - timedelta(hours=30)).astimezone(offset_zone).isoformat(timespec="seconds")
        self.assertIn("+05:30", aware_offset)
        self.study.assess(
            TARGET, 3, "Offset aware timestamp", "answer", "retention", 0, None,
            context="retention", teaching_timestamp=aware_offset,
        )
        last = self.entry()["history"][-1]
        self.assertTrue(last["teaching_timestamp"].endswith("Z"))
        self.assertTrue(last["delayed"])
        self.assertTrue(last["retention_credit"])
        finish_verified(self.study, "aware offset")
        self.assertEqual(self.study.validate(), [])

    def test_policy_validation_errors_are_reported(self):
        policy = evidence_policy(self.study.policy)
        self.assertEqual(validate_policy_evidence(self.study.policy), [])
        broken = json.loads(json.dumps(self.study.policy))
        broken["evidence"]["contexts"]["diagnostic"]["mastery_weight"] = 0.5
        broken["evidence"]["retention"]["minimum_delay_hours"] = 0
        broken["evidence"]["prepared"]["required_kind"] = "essay"
        errors = validate_policy_evidence(broken)
        self.assertTrue(any("diagnostic.mastery_weight" in item for item in errors))
        self.assertTrue(any("minimum_delay_hours" in item for item in errors))
        self.assertTrue(any("required_kind" in item for item in errors))
        self.assertIn("contexts", policy)


class EvidenceMigrationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        for name in ("curriculum.json", "policy.json", "resources.md"):
            shutil.copy(PROJECT / name, self.root / name)
        (self.root / "artifacts/library").mkdir(parents=True)
        shutil.copy(
            PROJECT / "artifacts/library/manifest.json",
            self.root / "artifacts/library/manifest.json",
        )
        self._make_legacy_fixture()

    def tearDown(self):
        self.temporary.cleanup()

    def _make_legacy_fixture(self):
        root = self.root
        (root / "state").mkdir(exist_ok=True)
        history = [
            {
                "session_id": "legacy-learn", "timestamp": "2026-01-01T10:05:00Z",
                "score": 3.0, "kind": "recall", "hints": 0,
            },
            {
                "session_id": "legacy-learn", "timestamp": "2026-01-01T10:20:00Z",
                "score": 4.0, "kind": "application", "hints": 0,
            },
            {
                "session_id": "legacy-revise", "timestamp": "2026-01-05T10:05:00Z",
                "score": 3.0, "kind": "retention", "hints": 0,
            },
            {
                "session_id": "legacy-revise", "timestamp": "2026-01-05T10:15:00Z",
                "score": 4.0, "kind": "retention", "hints": 1,
            },
            {
                "session_id": "legacy-revise", "timestamp": "2026-01-05T10:25:00Z",
                "score": 4.0, "kind": "recall", "hints": 0,
            },
        ]
        entry = blank_progress()
        entry.update({
            "mastery": 2.5, "confidence": 0.5, "study_sessions": 2, "assessments": 5,
            "last_studied_at": "2026-01-05T10:30:00Z",
            "last_assessed_at": "2026-01-05T10:25:00Z", "last_score": 4.0,
            "next_review_at": "2026-02-01T10:25:00Z", "recall_streak": 3,
            "lapses": 0, "total_hints": 1,
            "dimensions": {"recall": {"count": 3, "score": 3.5}, "application": {"count": 2, "score": 4.0}},
            "history": history,
        })
        progress = {
            "schema_version": 1,
            "subtopics": {TARGET: entry},
            "milestones": {},
            "updated_at": "2026-01-05T11:00:00Z",
        }
        write_json(root / "state/progress.json", progress)
        write_json(root / "state/current_session.json", {"active": None})
        write_json(root / "state/flashcards.json", {"cards": []})
        learn_session = {
            "schema_version": 1, "id": "legacy-learn",
            "path": "sessions/2026/01/legacy-learn.json",
            "mode": "learn", "owner": "learn", "targets": [TARGET], "status": "finished",
            "started_at": "2026-01-01T10:00:00Z", "ended_at": "2026-01-01T10:30:00Z",
            "closed_at": "2026-01-01T10:30:00Z", "active_seconds": 1500, "wall_seconds": 1800,
            "segments": [{"started_at": "2026-01-01T10:00:00Z", "ended_at": "2026-01-01T10:30:00Z"}],
            "events": [], "summary": "Legacy learn",
        }
        revise_session = {
            "schema_version": 1, "id": "legacy-revise",
            "path": "sessions/2026/01/legacy-revise.json",
            "mode": "revise", "owner": "revise", "targets": [TARGET], "status": "finished",
            "started_at": "2026-01-05T10:00:00Z", "ended_at": "2026-01-05T10:30:00Z",
            "closed_at": "2026-01-05T10:30:00Z", "active_seconds": 1200, "wall_seconds": 1800,
            "segments": [{"started_at": "2026-01-05T10:00:00Z", "ended_at": "2026-01-05T10:30:00Z"}],
            "events": [], "summary": "Legacy revise",
        }
        events = [
            {
                "event_id": "evt-l-start", "timestamp": "2026-01-01T10:00:00Z",
                "type": "session_start", "message": "learn started", "session_id": "legacy-learn",
                "mode": "learn", "targets": [TARGET], "subjects": ["db"], "data": {},
            },
            {
                "event_id": "evt-l-1", "timestamp": "2026-01-01T10:05:00Z",
                "type": "assessment", "message": "Legacy recall", "session_id": "legacy-learn",
                "mode": "learn", "targets": [TARGET], "subjects": ["db"],
                "data": {"score": 3.0, "answer_summary": "good", "kind": "recall", "hints": 0},
            },
            {
                "event_id": "evt-l-2", "timestamp": "2026-01-01T10:20:00Z",
                "type": "assessment", "message": "Legacy apply", "session_id": "legacy-learn",
                "mode": "learn", "targets": [TARGET], "subjects": ["db"],
                "data": {"score": 4.0, "answer_summary": "strong", "kind": "application", "hints": 0},
            },
            {
                "event_id": "evt-r-start", "timestamp": "2026-01-05T10:00:00Z",
                "type": "session_start", "message": "revise started", "session_id": "legacy-revise",
                "mode": "revise", "targets": [TARGET], "subjects": ["db"], "data": {},
            },
            {
                "event_id": "evt-r-1", "timestamp": "2026-01-05T10:05:00Z",
                "type": "assessment", "message": "Delayed retention", "session_id": "legacy-revise",
                "mode": "revise", "targets": [TARGET], "subjects": ["db"],
                "data": {"score": 3.0, "answer_summary": "retained", "kind": "retention", "hints": 0},
            },
            {
                "event_id": "evt-r-2", "timestamp": "2026-01-05T10:15:00Z",
                "type": "assessment", "message": "Hinted retention", "session_id": "legacy-revise",
                "mode": "revise", "targets": [TARGET], "subjects": ["db"],
                "data": {"score": 4.0, "answer_summary": "hinted", "kind": "retention", "hints": 1},
            },
            {
                "event_id": "evt-r-3", "timestamp": "2026-01-05T10:25:00Z",
                "type": "assessment", "message": "Revise recall", "session_id": "legacy-revise",
                "mode": "revise", "targets": [TARGET], "subjects": ["db"],
                "data": {"score": 4.0, "answer_summary": "recalled", "kind": "recall", "hints": 0},
            },
        ]
        learn_session["events"] = [events[0], events[1], events[2]]
        revise_session["events"] = [events[3], events[4], events[5], events[6]]
        write_json(root / "state/activity.jsonl", {})  # replaced below
        (root / "state/activity.jsonl").write_text(
            "".join(json.dumps(event, ensure_ascii=False) + "\n" for event in events),
            encoding="utf-8",
        )
        write_json(root / learn_session["path"], learn_session)
        write_json(root / revise_session["path"], revise_session)
        self.history_before = json.loads(json.dumps(history))
        self.events_before = json.loads(json.dumps(events))

    def test_legacy_mapping_initial_migration_preserves_records(self):
        source_progress_bytes = (self.root / "state/progress.json").read_bytes()
        report = migrate_root(self.root)
        self.assertTrue(report["initialized"])
        self.assertTrue(report["parity"]["ok"], report["parity"]["differences"][:3])
        self.assertEqual(report["schema_version"], 7)
        self.assertEqual(report["state_version"], 1)
        self.assertEqual((self.root / "state/progress.json").read_bytes(), source_progress_bytes)
        self.assertTrue(report["evidence_mapping"]["applied"])
        self.assertEqual(report["evidence_mapping"]["legacy_mapped_count"], 5)
        self.assertEqual(report["evidence_mapping"]["changed_count"], 0)
        store = StudyStore(self.root)
        progress = store.get_progress()
        self.assertEqual(progress["subtopics"][TARGET]["history"], self.history_before)
        self.assertEqual(progress["subtopics"][TARGET]["mastery"], 2.5)
        rows = store.get_assessment_evidence(TARGET)
        self.assertEqual(len(rows), 5)
        self.assertEqual(
            [row["context"] for row in rows],
            ["formative", "formative", "retention", "formative", "formative"],
        )
        self.assertTrue(all(row["legacy_mapped"] for row in rows))
        self.assertTrue(rows[2]["delayed"])
        self.assertTrue(rows[2]["retention_credit"])
        self.assertEqual(rows[2]["independence"], "independent")
        self.assertEqual(rows[3]["independence"], "hinted")
        self.assertFalse(rows[3]["retention_credit"])
        audit = store.list_assessment_recomputations()
        self.assertEqual(len(audit), 1)
        self.assertEqual(audit[0]["trigger"], "initial_mapping")
        self.assertEqual(audit[0]["changed_count"], 0)
        self.assertEqual(audit[0]["contexts"], {"formative": 4, "retention": 1})
        # Events and sessions are untouched by initial mapping.
        self.assertEqual(
            [event for event in store.list_events() if event["type"] == "assessment"],
            [event for event in self.events_before if event["type"] == "assessment"],
        )
        self.assertEqual(Study(self.root).validate(), [])
        check = verify_root(self.root)
        self.assertTrue(check["parity"]["ok"], check["parity"]["differences"][:3])

    def test_recompute_reports_before_after_preserves_history_and_is_idempotent(self):
        initial = migrate_root(self.root)
        self.assertTrue(initial["parity"]["ok"])
        history_before = StudyStore(self.root).get_progress()["subtopics"][TARGET]["history"]
        events_before = StudyStore(self.root).list_events()
        report = migrate_root(self.root, recompute_evidence=True, export_json=True)
        self.assertTrue(report["parity"]["ok"], report["parity"]["differences"][:3])
        self.assertEqual(report["difference_count"], 0)
        recompute = report["evidence_recompute"]
        self.assertTrue(recompute["applied"])
        self.assertEqual(recompute["legacy_mapped_count"], 5)
        self.assertEqual(recompute["evidence_count"], 5)
        self.assertEqual(recompute["contexts"], {"formative": 4, "retention": 1})
        self.assertEqual(recompute["changed_count"], 1)
        change = recompute["changes"][0]
        self.assertEqual(change["subtopic_id"], TARGET)
        self.assertEqual(change["before"]["mastery"], 2.5)
        self.assertEqual(change["before"]["confidence"], 0.5)
        self.assertLess(change["after"]["mastery"], 2.5)
        self.assertGreater(change["after"]["confidence"], 0.0)
        self.assertLess(change["after"]["confidence"], 0.5)
        self.assertEqual(change["after"]["recall_streak"], 1)
        self.assertEqual(change["after"]["retention_reviews"], 1)
        self.assertIn("mastery", change["changed_fields"])
        self.assertIn("next_review_at", change["changed_fields"])

        store = StudyStore(self.root)
        progress = store.get_progress()
        self.assertEqual(progress["subtopics"][TARGET]["history"], history_before)
        exported = json.loads((self.root / "state/progress.json").read_text(encoding="utf-8"))
        self.assertEqual(exported["subtopics"][TARGET]["history"], history_before)
        self.assertEqual(store.list_events(), events_before)
        self.assertEqual(
            [event for event in store.list_events() if event["type"] == "assessment"],
            [event for event in self.events_before if event["type"] == "assessment"],
        )
        audit = store.list_assessment_recomputations()
        self.assertEqual(len(audit), 2)
        self.assertEqual(audit[-1]["trigger"], "migration")
        self.assertEqual(audit[-1]["changed_count"], 1)
        self.assertEqual(audit[-1]["summary"]["changed_subtopics"], 1)
        self.assertEqual(len(store.get_assessment_evidence(TARGET)), 5)
        # Exported derived metrics reflect the recompute and remain valid.
        self.assertEqual(
            exported["subtopics"][TARGET]["mastery"],
            progress["subtopics"][TARGET]["mastery"],
        )
        self.assertEqual(Study(self.root).validate(), [])
        check = verify_root(self.root)
        self.assertTrue(check["parity"]["ok"], check["parity"]["differences"][:3])
        self.assertEqual(check["difference_count"], 0)

        # Rerun is an idempotent no-op with no new audit row or state version bump.
        version_before = store.state_version()
        transactions_before = len(store.list_transactions(1000))
        again = migrate_root(self.root, recompute_evidence=True)
        self.assertFalse(again["evidence_recompute"]["applied"])
        self.assertEqual(again["evidence_recompute"]["skipped_reason"], "already_current")
        self.assertEqual(StudyStore(self.root).state_version(), version_before)
        self.assertEqual(len(StudyStore(self.root).list_transactions(1000)), transactions_before)
        self.assertEqual(len(StudyStore(self.root).list_assessment_recomputations()), 2)
        # Explicit --request-id retry replay returns stored result and no duplicates.
        study = Study(self.root)
        changed_policy = json.loads(json.dumps(study.policy))
        changed_policy["evidence"]["same_session_decay"] = 0.5
        study.store.save_document("policy", changed_policy)
        first_study = Study(self.root)
        first = first_study.recompute_evidence(request_id="recompute-1", force=True)
        self.assertTrue(first["applied"])
        self.assertEqual(len(StudyStore(self.root).list_assessment_recomputations()), 3)
        second_study = Study(self.root)
        second = second_study.recompute_evidence(request_id="recompute-1", force=True)
        self.assertEqual(first, second)
        self.assertTrue(second_study.last_commit["replayed"])
        self.assertEqual(len(StudyStore(self.root).list_assessment_recomputations()), 3)

    def test_recompute_rolls_back_atomically_and_check_is_read_only(self):
        migrate_root(self.root)
        store = StudyStore(self.root)
        # Clear existing mapping rows/audit to force a recompute transaction.
        conn = sqlite3.connect(self.root / "state/study.db")
        conn.execute("DELETE FROM assessment_evidence")
        conn.execute("DELETE FROM assessment_recomputations")
        conn.commit()
        conn.close()
        study = Study(self.root)
        version_before = study.store.state_version()
        progress_before = study.store.get_progress()
        events_before = study.store.list_events()
        transactions_before = len(study.store.list_transactions(1000))
        conn = sqlite3.connect(self.root / "state/study.db")
        conn.execute(
            "CREATE TRIGGER inject_evidence_failure BEFORE INSERT ON assessment_evidence "
            "BEGIN SELECT RAISE(ABORT, 'injected evidence failure'); END"
        )
        conn.commit()
        conn.close()
        failing = Study(self.root)
        with self.assertRaises(sqlite3.IntegrityError):
            failing.recompute_evidence(force=True)
        after = Study(self.root)
        self.assertEqual(after.store.state_version(), version_before)
        self.assertEqual(after.store.get_progress(), progress_before)
        self.assertEqual(after.store.list_events(), events_before)
        self.assertEqual(len(after.store.list_transactions(1000)), transactions_before)
        self.assertEqual(after.store.get_assessment_evidence(), [])
        self.assertEqual(after.store.list_assessment_recomputations(), [])
        # Drop trigger, migrate/export, and verify --check is strictly read-only.
        conn = sqlite3.connect(self.root / "state/study.db")
        conn.execute("DROP TRIGGER inject_evidence_failure")
        conn.commit()
        conn.close()
        migrated = migrate_root(self.root, recompute_evidence=True, export_json=True)
        self.assertTrue(migrated["parity"]["ok"], migrated["parity"]["differences"][:3])
        db_path = self.root / "state/study.db"
        before_hash = hashlib.sha256(db_path.read_bytes()).hexdigest()
        before_files = sorted(
            str(path.relative_to(self.root)) for path in self.root.rglob("*") if path.is_file()
        )
        check = verify_root(self.root)
        self.assertTrue(check["read_only"])
        self.assertTrue(check["parity"]["ok"], check["parity"]["differences"][:3])
        self.assertEqual(check["difference_count"], 0)
        self.assertEqual(hashlib.sha256(db_path.read_bytes()).hexdigest(), before_hash)
        self.assertEqual(
            sorted(str(path.relative_to(self.root)) for path in self.root.rglob("*") if path.is_file()),
            before_files,
        )
        # Tampering with evidence rows is detected without modifying the database.
        conn = sqlite3.connect(db_path)
        conn.execute(
            "UPDATE assessment_evidence SET context = 'diagnostic' WHERE subtopic_id = ? AND position = 0",
            (TARGET,),
        )
        conn.commit()
        conn.close()
        tampered_hash = hashlib.sha256(db_path.read_bytes()).hexdigest()
        tampered = verify_root(self.root)
        self.assertFalse(tampered["parity"]["ok"])
        self.assertIn("assessment_evidence", {item["area"] for item in tampered["parity"]["differences"]})
        self.assertEqual(hashlib.sha256(db_path.read_bytes()).hexdigest(), tampered_hash)


if __name__ == "__main__":
    unittest.main()
