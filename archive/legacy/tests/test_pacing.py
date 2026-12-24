import contextlib
import io
import json
import shutil
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from study import (  # noqa: E402
    Study,
    StudyStore,
    blank_progress,
    build_parser,
    iso,
    main,
    now_utc,
    write_json,
)
from study_lib.migration import parity_report  # noqa: E402
from study_lib.pacing import (  # noqa: E402
    build_preflight_pacing,
    validate_policy_pacing,
)
from study_lib.store import SCHEMA_MIGRATIONS  # noqa: E402
from tests.pack_fixtures import ensure_reviewed_pack  # noqa: E402

PROJECT = Path(__file__).resolve().parent.parent
TARGET = "db.foundations.purpose"
NEXT = "db.foundations.relational"
OTHER_TARGET = "os.foundations.role"


def quiet():
    return contextlib.redirect_stdout(io.StringIO())


def review_payload(study, decision="approve", findings=None, reviewer="test-pacing-reviewer"):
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


def finish_verified(study, summary):
    study.verify_session(reviewer_result=review_payload(study))
    return study.finish(summary)


class PacingTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self._extra_temp = []
        self.root = Path(self.temporary.name)
        self.study = self.make_study(self.root)
        with quiet():
            ensure_reviewed_pack(self.study, TARGET)

    def tearDown(self):
        self.temporary.cleanup()
        for path in self._extra_temp:
            shutil.rmtree(path, ignore_errors=True)

    def make_study(self, root: Path, policy_mutator=None):
        for name in ("curriculum.json", "policy.json", "resources.md"):
            shutil.copy(PROJECT / name, root / name)
        if policy_mutator is not None:
            data = json.loads((root / "policy.json").read_text(encoding="utf-8"))
            policy_mutator(data)
            write_json(root / "policy.json", data)
        (root / "artifacts/library").mkdir(parents=True, exist_ok=True)
        shutil.copy(
            PROJECT / "artifacts/library/manifest.json",
            root / "artifacts/library/manifest.json",
        )
        write_json(root / "state/progress.json", {"subtopics": {}, "milestones": {}})
        write_json(root / "state/current_session.json", {"active": None})
        write_json(root / "state/flashcards.json", {"cards": []})
        (root / "state/activity.jsonl").write_text("", encoding="utf-8")
        study = Study(root)
        study.sync()
        return study

    def fresh_study(self, policy_mutator=None):
        root = Path(tempfile.mkdtemp(dir=self.temporary.name))
        self._extra_temp.append(root)
        study = self.make_study(root, policy_mutator)
        with quiet():
            ensure_reviewed_pack(study, TARGET)
        return study, root

    @staticmethod
    def small_policy(policy):
        policy["session"]["idle_gap_minutes"] = 120
        policy["pacing"].update({
            "default_minutes": 5,
            "checkpoint_minutes": 2,
            "hard_limit_minutes": 6,
            "extension_minutes": 5,
            "max_extensions": 2,
        })

    def start_learn(self, study=None, target=TARGET, depth=None):
        study = study or self.study
        with quiet():
            ensure_reviewed_pack(study, target)
            study.preflight(target, depth or "safe")
        return study.start("learn", [target], depth=depth)

    def run_cli(self, study, *args):
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(list(args), study.root)
        return code, out.getvalue(), err.getvalue()

    def shift_start_back(self, study, minutes):
        session = study.current_session()
        started = now_utc() - timedelta(minutes=minutes)
        session["segments"][0]["started_at"] = iso(started)
        session["started_at"] = iso(started)
        for event in session.get("events") or []:
            if event.get("type") == "session_start":
                event["timestamp"] = iso(started)
        study.write_session(session)
        return session

    def pacing_check(self, study):
        result = study.verify_session()
        checks = {item["id"]: item for item in result["automated_checks"]}
        return checks["pacing_state"], result

    # -- normal completion and transitions ------------------------------
    def test_normal_completion_phase_history_events_and_verification(self):
        session = self.start_learn()
        self.assertEqual(session["pacing"]["phase"], "orientation")
        self.assertEqual(
            [entry["phase"] for entry in session["pacing"]["phase_history"]],
            ["preflight", "orientation"],
        )
        self.assertTrue(session["pacing"]["phase_history"][0]["preflight_ids"][TARGET])
        self.assertEqual(session["pacing"]["phase_history"][0]["exited_at"], session["started_at"])
        # Diagnostic orientation check does not move into instruction.
        self.study.assess(
            TARGET, 0, "Orientation check", "model answer", "recall", 0, None,
            context="diagnostic",
        )
        self.assertEqual(self.study.current_session()["pacing"]["phase"], "orientation")
        self.study.note(TARGET, "Paced note.", sources=["POSTGRES-TUTORIAL"])
        current = self.study.current_session()
        self.assertEqual(current["pacing"]["phase"], "instruction")
        self.assertIn("orientation", [e["phase"] for e in current["pacing"]["phase_history"]])
        self.assertIn("instruction", [e["phase"] for e in current["pacing"]["phase_history"]])
        note_event = [e for e in current["events"] if e["type"] == "note"][-1]
        self.assertEqual(note_event["data"]["pacing"]["phase"], "instruction")
        self.assertEqual(note_event["data"]["pacing"]["role"], "instruction")

        self.study.assess(TARGET, 2, "Why DBMS?", "Integrity and concurrency.", "recall", 0, None)
        moved = self.study.pace_phase("consolidation", reason="checkpoint wrap-up")
        self.assertEqual(moved["phase"], "consolidation")
        wrap_note = self.study.note(
            TARGET, "Consolidation summary.", sources=["POSTGRES-TUTORIAL"],
        )
        self.assertEqual(
            self.study.current_session()["events"][-1]["data"]["pacing"]["role"],
            "consolidation",
        )
        self.assertTrue(wrap_note["content_id"].startswith("note:"))
        self.study.pace_phase("assessment", reason="final check")
        self.study.assess(TARGET, 3, "Application?", "Correct transfer.", "recall", 0, None)
        check, pending = self.pacing_check(self.study)
        self.assertTrue(check["passed"], check)
        self.assertTrue(pending["automated_passed"])
        verified = self.study.verify_session(reviewer_result=review_payload(self.study))
        self.assertEqual(verified["status"], "verified", verified["automated_checks"])
        finished = self.study.finish("Normal paced completion")
        self.assertEqual(finished["status"], "finished")
        self.assertEqual(finished["pacing"]["phase"], "finished")
        self.assertEqual(
            [entry["phase"] for entry in finished["pacing"]["phase_history"]],
            ["preflight", "orientation", "instruction", "consolidation", "assessment", "finished"],
        )
        event_types = [event["type"] for event in self.study.activity()]
        self.assertIn("phase_transition", event_types)
        phase_events = [
            event for event in self.study.activity() if event["type"] == "phase_transition"
        ]
        self.assertTrue(any(e["data"]["to_phase"] == "finished" for e in phase_events))
        self.assertEqual(self.study.validate(), [])
        parity = parity_report(self.root)
        self.assertTrue(parity["ok"], parity["differences"][:5])
        # Pacing events never change mastery/confidence directly.
        self.assertEqual(self.study.progress["subtopics"][TARGET]["prepared_evidence"], 0)

    # -- checkpoint and early transition --------------------------------
    def test_checkpoint_guard_consolidation_early_return_and_extension(self):
        study, root = self.fresh_study(self.small_policy)
        start = self.start_learn(study)
        study.note(TARGET, "First note.", sources=["POSTGRES-TUTORIAL"])
        self.shift_start_back(study, 2.2)
        status = study.pacing_status()
        self.assertGreaterEqual(
            status["budget"]["engaged_seconds"], status["budget"]["effective_checkpoint_seconds"],
        )
        store = StudyStore(root)
        version_before = store.state_version()
        events_before = len(store.list_events())
        with self.assertRaises(ValueError) as error:
            study.note(TARGET, "Blocked at checkpoint", sources=["POSTGRES-TUTORIAL"])
        self.assertIn("checkpoint reached", str(error.exception))
        self.assertEqual(store.state_version(), version_before)
        self.assertEqual(len(store.list_events()), events_before)

        study.pace_phase("consolidation", reason="checkpoint reached")
        with self.assertRaises(ValueError) as error:
            study.glossary_add(
                "db", "LateTerm", "New material after consolidation.", "must-know",
                TARGET, ["POSTGRES-TUTORIAL"],
            )
        self.assertIn("after consolidation", str(error.exception))
        # Wrap-up note is allowed and explained by the consolidation phase.
        study.note(TARGET, "Wrap-up.", sources=["POSTGRES-TUTORIAL"])
        self.assertEqual(
            study.current_session()["events"][-1]["data"]["pacing"]["role"], "consolidation",
        )
        with self.assertRaises(ValueError) as error:
            study.pace_phase("instruction", reason="back to instruction")
        self.assertIn("checkpoint", str(error.exception))
        with self.assertRaises(ValueError) as error:
            study.pace_extend("time", reason="learner asks", learner_approved=False)
        self.assertIn("learner approval", str(error.exception).lower())
        extended = study.pace_extend(
            "time", reason="learner wants more time", learner_approved=True,
        )
        self.assertTrue(extended["learner_approved"])
        self.assertEqual(extended["minutes"], 5.0)
        self.assertIn("effective_hard_limit_seconds", extended["resulting_budget"])
        back = study.pace_phase("instruction", reason="explicit early return")
        self.assertEqual(back["phase"], "instruction")
        study.note(TARGET, "Continued after extension.", sources=["POSTGRES-TUTORIAL"])
        check, _ = self.pacing_check(study)
        self.assertTrue(check["passed"], check)
        # Illegal explicit transitions fail atomically.
        with self.assertRaises(ValueError) as error:
            study.pace_phase("assessment", reason="skip consolidation")
        self.assertIn("illegal phase transition", str(error.exception))
        self.assertEqual(study.validate(), [])

    # -- hard limit, bounded extension, CLI replay ----------------------
    def test_hard_limit_extension_bounds_and_cli_idempotent_json(self):
        study, root = self.fresh_study(self.small_policy)
        self.start_learn(study)
        study.note(TARGET, "First note.", sources=["POSTGRES-TUTORIAL"])
        self.shift_start_back(study, 6.2)
        status = study.pacing_status()
        self.assertGreater(
            status["budget"]["engaged_seconds"], status["budget"]["effective_hard_limit_seconds"],
        )
        store = StudyStore(root)
        version_before = store.state_version()
        with self.assertRaises(ValueError) as error:
            study.note(TARGET, "Blocked at hard limit.", sources=["POSTGRES-TUTORIAL"])
        self.assertIn("hard limit reached", str(error.exception))
        self.assertEqual(store.state_version(), version_before)

        code, out, err = self.run_cli(
            study, "pace", "extend", "--type", "time", "--reason", "need more",
            "--json",
        )
        self.assertEqual(code, 2)
        self.assertIn("learner approval", err.lower())
        payload = json.loads(out)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["outcome"], "error")
        self.assertEqual(store.state_version(), version_before)

        code, out, err = self.run_cli(
            study, "pace", "extend", "--type", "time", "--reason", "need more",
            "--learner-approved", "--minutes", "99", "--json",
        )
        self.assertEqual(code, 2)
        self.assertIn("bounded", err)
        self.assertEqual(store.state_version(), version_before)

        code, out, err = self.run_cli(
            study, "pace", "extend", "--type", "time", "--reason", "need more",
            "--learner-approved", "--minutes", "5", "--json", "--request-id", "ext-cli-1",
        )
        self.assertEqual(code, 0, err)
        first = json.loads(out)
        self.assertTrue(first["ok"])
        self.assertEqual(first["outcome"], "committed")
        self.assertTrue(first["postconditions"]["pacing_extension_recorded"])
        self.assertEqual(first["result"]["override_type"], "time")
        self.assertTrue(first["result"]["learner_approved"])
        self.assertEqual(first["result"]["reason"], "need more")
        self.assertIn("resulting_budget", first["result"])
        extension_event = [
            event for event in study.activity() if event["type"] == "pacing_extension"
        ][0]
        self.assertEqual(extension_event["data"]["override_type"], "time")
        self.assertTrue(extension_event["data"]["learner_approved"])
        self.assertIn("resulting_budget", extension_event["data"])
        events_after = len(store.list_events())
        code, out, err = self.run_cli(
            study, "pace", "extend", "--type", "time", "--reason", "need more",
            "--learner-approved", "--minutes", "5", "--json", "--request-id", "ext-cli-1",
        )
        self.assertEqual(code, 0, err)
        replay = json.loads(out)
        self.assertTrue(replay["replayed"])
        self.assertEqual(replay["transaction_id"], first["transaction_id"])
        self.assertEqual(len(store.list_events()), events_after)
        self.assertEqual(
            len([e for e in study.activity() if e["type"] == "pacing_extension"]), 1,
        )
        study.note(TARGET, "Now allowed.", sources=["POSTGRES-TUTORIAL"])
        # Depth override uses a bounded increment and no --minutes.
        depth = study.pace_extend(
            "depth", reason="learner asks for deeper detail", learner_approved=True,
        )
        self.assertEqual(depth["override_type"], "depth")
        self.assertIsNone(depth["minutes"])
        with self.assertRaises(ValueError) as error:
            study.pace_extend(
                "time", reason="third extension", learner_approved=True,
            )
        self.assertIn("maximum pacing extensions", str(error.exception))
        check, _ = self.pacing_check(study)
        self.assertTrue(check["passed"], check)
        self.assertEqual(study.validate(), [])

    # -- overload adaptation and one repair cycle -----------------------
    def test_overload_stops_material_allows_one_repair_second_wrapup(self):
        self.start_learn(depth="prepared")
        self.study.note(TARGET, "Initial teaching.", sources=["POSTGRES-TUTORIAL"])
        self.study.assess(
            TARGET, 2, "Core check", "answer", "recall", 0, None,
            concept=f"outcome:{TARGET}:interview_ready", context="formative",
        )
        overload = self.study.pace_overload(
            f"outcome:{TARGET}:interview_ready", "The learner feels overwhelmed",
        )
        self.assertEqual(overload["phase"], "consolidation")
        self.assertTrue(overload["overload"]["active"])
        self.assertTrue(overload["repair_cycle_available"])
        overload_event = [
            event for event in self.study.activity() if event["type"] == "learner_overload"
        ][0]
        self.assertEqual(overload_event["data"]["concept"], f"outcome:{TARGET}:interview_ready")
        self.assertTrue(overload_event["data"]["stop_new_material"])
        self.assertEqual(overload_event["data"]["phase"], "consolidation")

        with self.assertRaises(ValueError) as error:
            self.study.pace_phase("instruction", reason="try instruction")
        self.assertIn("overload", str(error.exception).lower())
        with self.assertRaises(ValueError) as error:
            self.study.glossary_add(
                "db", "OverloadTerm", "New term after overload.", "must-know",
                TARGET, ["POSTGRES-TUTORIAL"],
            )
        self.assertIn("overload", str(error.exception).lower())
        with self.assertRaises(ValueError) as error:
            self.study.assess(
                TARGET, 2, "New core concept", "answer", "recall", 0, None,
                concept=f"outcome:{TARGET}:prepared",
            )
        self.assertIn("overload", str(error.exception).lower())
        with self.assertRaises(ValueError) as error:
            self.study.pace_repair(
                "overload", concept=f"outcome:{TARGET}:prepared",
            )
        self.assertIn("overloaded concept", str(error.exception).lower())
        repair = self.study.pace_repair(
            "overload", concept=f"outcome:{TARGET}:interview_ready",
            reason="one simplified repair",
        )
        self.assertEqual(repair["repair_type"], "overload")
        self.assertEqual(repair["repair_cycles_used"], 1)
        self.assertEqual(repair["repair_cycle_limit"], 1)
        repair_event = [
            event for event in self.study.activity() if event["type"] == "prerequisite_repair"
        ][-1]
        self.assertEqual(repair_event["data"]["repair_type"], "overload")
        self.assertEqual(repair_event["data"]["concept"], f"outcome:{TARGET}:interview_ready")
        with self.assertRaises(ValueError) as error:
            self.study.pace_repair(
                "overload", concept=f"outcome:{TARGET}:interview_ready",
            )
        self.assertIn("limit reached", str(error.exception).lower())

        second = self.study.pace_overload(
            f"outcome:{TARGET}:interview_ready", "Still overwhelmed",
        )
        self.assertFalse(second["repair_cycle_available"])
        second_event = [
            event for event in self.study.activity() if event["type"] == "learner_overload"
        ][-1]
        self.assertTrue(second_event["data"]["second_overload"])
        self.assertFalse(second_event["data"]["repair_cycle_available"])
        with self.assertRaises(ValueError) as error:
            self.study.pace_repair(
                "overload", concept=f"outcome:{TARGET}:interview_ready",
            )
        self.assertIn("second learner overload", str(error.exception).lower())
        # Overloaded concept assessment remains allowed; valid history passes verification.
        self.study.assess(
            TARGET, 2, "Overloaded concept check", "answer", "recall", 0, None,
            concept=f"outcome:{TARGET}:interview_ready", context="formative",
        )
        check, _ = self.pacing_check(self.study)
        self.assertTrue(check["passed"], check)
        self.assertEqual(
            len([e for e in self.study.activity() if e["type"] == "learner_overload"]), 2,
        )
        self.assertEqual(study_mastery(self.study, TARGET) >= 0, True)
        finish_verified(self.study, "Overload handled safely")
        self.assertEqual(self.study.validate(), [])

    # -- prerequisite repair budget and cycles --------------------------
    def test_prerequisite_repair_budget_cycles_and_extensions(self):
        def policy_mutator(policy):
            self.small_policy(policy)
            policy["pacing"]["prerequisite_repair_budget_minutes"] = 4
            policy["pacing"]["max_prerequisite_repair_cycles"] = 1

        study, _ = self.fresh_study(policy_mutator)
        with quiet():
            ensure_reviewed_pack(study, NEXT)
        entry = study.progress["subtopics"][TARGET]
        entry.update({"study_sessions": 1, "assessments": 0, "mastery": 0})
        study.save_progress()
        preflight = study.preflight(NEXT)
        self.assertEqual(preflight["decision"], "primer")
        self.assertEqual(preflight["prerequisites"]["primer_plan"][0]["prerequisite"], TARGET)
        repair_plan = preflight["pacing"]["prerequisite_repair"]
        self.assertTrue(repair_plan["required"])
        self.assertEqual(repair_plan["prerequisites"], [TARGET])
        self.assertEqual(repair_plan["budget_minutes"], 4)
        self.assertEqual(repair_plan["max_cycles"], 1)
        session = study.start("learn", [NEXT])
        self.assertEqual(session["pacing"]["prerequisite_repair"]["max_cycles"], 1)
        self.assertEqual(session["pacing"]["prerequisite_repair"]["prerequisites"], [TARGET])

        with self.assertRaises(ValueError) as error:
            study.pace_repair("prerequisite", prerequisite=TARGET, minutes=5)
        self.assertIn("budget exceeded", str(error.exception))
        study.pace_extend("time", reason="extend repair budget", learner_approved=True)
        first = study.pace_repair(
            "prerequisite", prerequisite=TARGET, minutes=5, reason="primer explanation",
        )
        self.assertEqual(first["cycles"], 1)
        self.assertEqual(first["max_cycles"], 1)
        self.assertEqual(first["budget_minutes"], 9.0)
        with self.assertRaises(ValueError) as error:
            study.pace_repair("prerequisite", prerequisite=TARGET, minutes=1)
        self.assertIn("cycle limit", str(error.exception))
        study.pace_extend("depth", reason="one extra repair cycle", learner_approved=True)
        second = study.pace_repair(
            "prerequisite", prerequisite=TARGET, minutes=2, reason="bounded follow-up",
        )
        self.assertEqual(second["cycles"], 2)
        self.assertEqual(second["max_cycles"], 2)
        repair_events = [
            event for event in study.activity() if event["type"] == "prerequisite_repair"
        ]
        self.assertEqual(len(repair_events), 2)
        self.assertEqual(repair_events[0]["data"]["prerequisite"], TARGET)
        self.assertEqual(repair_events[0]["data"]["repair_type"], "prerequisite")
        check, _ = self.pacing_check(study)
        self.assertTrue(check["passed"], check)
        finish_verified(study, "Prerequisite repair bounded")
        self.assertEqual(study.validate(), [])

    # -- pause/resume, idle/paused time, interrupted, legacy ------------
    def test_pause_resume_idle_interrupted_and_legacy_compatibility(self):
        study, _ = self.fresh_study(self.small_policy)
        session = self.start_learn(study)
        study.note(TARGET, "Teaching.", sources=["POSTGRES-TUTORIAL"])
        study.pause()
        paused = study.current_session()
        self.assertEqual(paused["status"], "paused")
        self.assertEqual(paused["pacing"]["phase"], "instruction")
        # Rewrite segments to simulate a long paused gap that must not consume budget.
        now = now_utc()
        first_start = now - timedelta(minutes=80)
        first_end = now - timedelta(minutes=79)
        second_start = now - timedelta(minutes=2)
        session = study.current_session()
        session["segments"] = [
            {"started_at": iso(first_start), "ended_at": iso(first_end)},
            {"started_at": iso(second_start), "ended_at": iso(now - timedelta(minutes=1.5))},
        ]
        session["events"][0]["timestamp"] = iso(first_start)  # session_start
        study.write_session(session)
        status = study.pacing_status()
        self.assertLess(status["engaged_seconds"], 120)
        self.assertGreater(status["paused_seconds"], 70 * 60)
        # Resume is allowed before checkpoint with paused time excluded.
        resumed = study.resume()
        self.assertEqual(resumed["status"], "active")
        self.assertEqual(resumed["pacing"]["phase"], "instruction")
        # Guarded resume after hard limit: pause, push engaged time past hard limit.
        study.pause()
        session = study.current_session()
        now = now_utc()
        session["segments"] = [{
            "started_at": iso(now - timedelta(minutes=10)),
            "ended_at": iso(now),
        }]
        session["events"][0]["timestamp"] = iso(now - timedelta(minutes=10))
        study.write_session(session)
        store = StudyStore(study.root)
        version_before = store.state_version()
        with self.assertRaises(ValueError) as error:
            study.resume()
        self.assertIn("limit", str(error.exception).lower())
        self.assertEqual(store.state_version(), version_before)
        # Consolidation remains allowed while paused, after which resume succeeds.
        study.pace_phase("consolidation", reason="limit reached while paused")
        study.resume()
        self.assertEqual(study.current_session()["pacing"]["phase"], "consolidation")
        # Interrupted finish is safe from any phase with overrun and records finished.
        finished = study.finish("Interrupted safely", interrupted=True)
        self.assertEqual(finished["status"], "interrupted")
        self.assertEqual(finished["pacing"]["phase"], "finished")
        self.assertEqual(finished["pacing"]["phase_history"][-1]["phase"], "finished")
        self.assertEqual(finished["verification"]["status"], "skipped_interrupted")
        self.assertEqual(study.validate(), [])

        # Legacy/unphased learn session (e.g. pre-existing active session) is grandfathered.
        legacy = {
            "schema_version": 1,
            "id": "legacy-paced-none",
            "path": "sessions/2026/01/legacy-paced-none.json",
            "mode": "learn",
            "owner": "learn",
            "targets": [TARGET],
            "status": "active",
            "started_at": "2026-01-01T00:00:00Z",
            "ended_at": None,
            "closed_at": None,
            "active_seconds": None,
            "segments": [{"started_at": "2026-01-01T00:00:00Z", "ended_at": None}],
            "events": [],
            "knowledge_packs": {TARGET: study.current_pack_binding(TARGET)},
            "summary": None,
        }
        other, _ = self.fresh_study()
        other.write_session(legacy)
        other.set_current_session(legacy)
        other.log_activity(legacy, "session_start", "legacy learn session started", [TARGET])
        status = other.pacing_status()
        self.assertTrue(status["legacy"])
        self.assertTrue(status["unphased"])
        self.assertEqual(status["label"], "legacy/unphased")
        self.assertIsNone(status["phase"])
        payload = other.pacing_current_payload()
        self.assertTrue(payload["legacy_unphased"])
        self.assertIsNone(payload["phase"])
        code, out, err = self.run_cli(other, "current")
        self.assertEqual(code, 0, err)
        current_payload = json.loads(out)
        self.assertTrue(current_payload["legacy_unphased"])
        self.assertIsNone(current_payload["phase"])
        with self.assertRaises(ValueError) as error:
            other.pace_phase("consolidation", reason="legacy cannot pace")
        self.assertIn("legacy/unphased", str(error.exception))
        self.assertIsNone(other.current_session().get("pacing"))
        check, _ = self.pacing_check(other)
        self.assertTrue(check["passed"], check)
        other.assess(TARGET, 2, "Legacy check", "answer", "recall", 0, None)
        other.verify_session(reviewer_result=review_payload(other))
        closed = other.finish("Legacy closed comfortably")
        self.assertEqual(closed["status"], "finished")
        self.assertNotIn("pacing", closed)
        self.assertEqual(other.validate(), [])

    # -- preflight plan, policy validation, staleness -------------------
    def test_preflight_pacing_plan_policy_validation_and_staleness(self):
        preflight = self.study.preflight(TARGET)
        pacing = preflight["pacing"]
        for key in (
            "budget_minutes", "checkpoint_minutes", "hard_limit_minutes",
            "extension_minutes", "max_extensions", "planned_teaching_cycles",
            "limits", "prerequisite_repair", "overload", "checkpoints", "explanation",
        ):
            self.assertIn(key, pacing, key)
        self.assertEqual(pacing["budget_minutes"], 30)
        self.assertEqual(pacing["checkpoint_minutes"], 25)
        self.assertEqual(pacing["hard_limit_minutes"], 35)
        self.assertEqual(pacing["limits"]["max_new_core_concepts"], 1)
        self.assertEqual(pacing["planned_teaching_cycles"], 1)
        self.assertIn("checkpoint", pacing["explanation"])
        self.assertIn("overload", pacing["explanation"])
        prepared = self.study.preflight(TARGET, "prepared")
        self.assertEqual(prepared["pacing"]["planned_teaching_cycles"], 2)
        self.assertEqual(prepared["pacing"]["limits"]["max_new_core_concepts"], 2)
        self.assertLessEqual(
            prepared["pacing"]["planned_teaching_cycles"],
            prepared["pacing"]["limits"]["max_planned_teaching_cycles"],
        )

        policy_path = self.root / "policy.json"
        policy = json.loads(policy_path.read_text(encoding="utf-8"))
        policy["pacing"]["checkpoint_minutes"] = 26
        write_json(policy_path, policy)
        with quiet():
            self.study.sync()
        with self.assertRaises(ValueError) as error:
            self.study.start("learn", [TARGET])
        self.assertIn("stale", str(error.exception))
        self.assertIn("policy", str(error.exception))
        refreshed = self.study.preflight(TARGET)
        self.assertEqual(refreshed["pacing"]["checkpoint_minutes"], 26)
        self.assertEqual(self.study.validate(), [])

        base = json.loads((PROJECT / "policy.json").read_text(encoding="utf-8"))
        self.assertEqual(validate_policy_pacing(base), [])
        bad_cases = []
        for mutate in (
            lambda p: p["pacing"].__setitem__("checkpoint_minutes", "twenty"),
            lambda p: p["pacing"].__setitem__("extension_minutes", -1),
            lambda p: p["pacing"].__setitem__("hard_limit_minutes", 10),
            lambda p: p["pacing"].__setitem__("checkpoint_minutes", 40),
            lambda p: p["pacing"]["overload"].__setitem__("max_repair_cycles", 2),
            lambda p: p["pacing"]["overload"].__setitem__("block_new_instruction", False),
            lambda p: p["pacing"].__setitem__("max_new_claims", True),
            lambda p: p["pacing"].__setitem__("max_new_terms", -3),
        ):
            bad = json.loads(json.dumps(base))
            mutate(bad)
            bad_cases.append(validate_policy_pacing(bad))
        self.assertTrue(all(errors for errors in bad_cases), bad_cases)
        # Validation runs in the full validate pipeline too.
        invalid_policy = json.loads(policy_path.read_text(encoding="utf-8"))
        invalid_policy["pacing"]["hard_limit_minutes"] = 12
        write_json(policy_path, invalid_policy)
        with quiet():
            self.study.sync()
        errors = self.study.validate()
        self.assertTrue(any("policy.pacing.hard_limit_minutes" in error for error in errors), errors)

    # -- verification failures, events, finish guard --------------------
    def test_verification_flags_material_after_consolidation_and_illegal_history(self):
        study, _ = self.fresh_study(self.small_policy)
        self.start_learn(study)
        study.note(TARGET, "Instruction note.", sources=["POSTGRES-TUTORIAL"])
        study.pace_phase("consolidation", reason="wrap up")
        session = study.current_session()
        bad_event = {
            "event_id": "bad-material-1",
            "timestamp": iso(now_utc()),
            "type": "note",
            "message": "Unexplained new material after consolidation",
            "session_id": session["id"],
            "mode": "learn",
            "targets": [TARGET],
            "subjects": ["db"],
            "data": {},
        }
        session["events"].append(bad_event)
        study.write_session(session)
        check, result = self.pacing_check(study)
        self.assertFalse(check["passed"])
        self.assertTrue(any("after consolidation" in detail for detail in check["details"]), check)
        self.assertEqual(check.get("severity"), "high")
        self.assertEqual(result["status"], "automated_failed")
        with self.assertRaises(ValueError):
            study.finish("Cannot finish with unresolved pacing issue")
        rejected = study.verify_session(reviewer_result=review_payload(study))
        self.assertEqual(rejected["status"], "failed")
        self.assertFalse(rejected["verified"])
        with self.assertRaises(ValueError) as error:
            study.finish("Still blocked")
        self.assertIn("pacing", str(error.exception).lower())
        # Interrupted finish stays safe even with the violation.
        interrupted = study.finish("Interrupted safely", interrupted=True)
        self.assertEqual(interrupted["status"], "interrupted")

        # Illegal phase history is flagged and blocked from normal finish.
        study2, _ = self.fresh_study(self.small_policy)
        self.start_learn(study2)
        study2.note(TARGET, "Instruction note.", sources=["POSTGRES-TUTORIAL"])
        study2.pace_phase("consolidation", reason="wrap up")
        session = study2.current_session()
        session["pacing"]["phase_history"].append({
            "phase": "orientation",
            "entered_at": iso(now_utc()),
            "exited_at": None,
            "reason": "skipped legality",
            "auto": False,
            "trigger": "manual",
            "event_seq": len(session["events"]),
        })
        session["pacing"]["phase"] = "orientation"
        study2.write_session(session)
        check, _ = self.pacing_check(study2)
        self.assertFalse(check["passed"])
        self.assertTrue(any("illegal phase transition" in detail for detail in check["details"]), check)
        with self.assertRaises(ValueError):
            study2.finish("Blocked illegal phase")
        self.assertEqual(
            study2.finish("Interrupted safely", interrupted=True)["status"], "interrupted",
        )

    def test_verification_flags_unexplained_overrun_and_extension_resolves(self):
        study, _ = self.fresh_study(self.small_policy)
        self.start_learn(study)
        study.note(TARGET, "Instruction note.", sources=["POSTGRES-TUTORIAL"])
        # Live engaged time crosses the hard limit without a learner-approved extension.
        self.shift_start_back(study, 6.2)
        check, result = self.pacing_check(study)
        self.assertFalse(check["passed"])
        self.assertTrue(any("hard limit" in detail.lower() for detail in check["details"]), check)
        overrun_events = [
            event for event in study.activity() if event["type"] == "session_overrun"
        ]
        self.assertTrue(overrun_events)
        self.assertEqual(overrun_events[0]["data"]["threshold"], "hard_limit")
        self.assertFalse(overrun_events[0]["data"]["explained"])
        self.assertEqual(overrun_events[0]["data"]["severity"], "high")
        self.assertEqual(result["status"], "automated_failed")
        with self.assertRaises(ValueError):
            study.finish("Overrun cannot finish normally")
        # A bounded learner-approved extension raises the effective hard limit.
        study.pace_extend("time", reason="learner approves extension", learner_approved=True)
        check, _ = self.pacing_check(study)
        self.assertTrue(check["passed"], check)
        verified = study.verify_session(reviewer_result=review_payload(study))
        self.assertEqual(verified["status"], "verified", verified["automated_checks"])
        finished = study.finish("Extension explained overrun")
        self.assertEqual(finished["status"], "finished")
        self.assertEqual(study.validate(), [])

    def test_verification_flags_checkpoint_overrun_event_metadata(self):
        study, _ = self.fresh_study()
        self.start_learn(study)
        study.note(TARGET, "Instruction note.", sources=["POSTGRES-TUTORIAL"])
        session = study.current_session()
        note_event = [event for event in session["events"] if event["type"] == "note"][-1]
        tampered = json.loads(json.dumps(note_event))
        tampered["event_id"] = "tampered-checkpoint-note"
        tampered["timestamp"] = iso(now_utc())
        tampered["data"]["pacing"]["engaged_seconds"] = 2000  # >25m checkpoint, <35m hard
        tampered["data"].pop("event_id", None)
        tampered["data"].pop("content_id", None)
        session["events"].append(tampered)
        study.write_session(session)
        check, _ = self.pacing_check(study)
        self.assertFalse(check["passed"])
        self.assertTrue(
            any("checkpoint" in detail.lower() for detail in check["details"]), check,
        )
        self.assertTrue(any(event["type"] == "session_overrun" for event in study.activity()))

    # -- extension resulting_budget consistency (F1 regression) ---------
    def test_extension_resulting_budget_agrees_with_status_for_later_extensions(self):
        def policy_mutator(policy):
            self.small_policy(policy)
            policy["pacing"]["max_extensions"] = 3

        study, _ = self.fresh_study(policy_mutator)
        self.start_learn(study)
        study.note(TARGET, "Initial.", sources=["POSTGRES-TUTORIAL"])
        first = study.pace_extend("time", reason="first", learner_approved=True)
        status = study.pacing_status()
        self.assertEqual(first["resulting_budget"]["effective_hard_limit_minutes"], 11.0)
        self.assertEqual(status["budget"]["effective_hard_limit_minutes"], 11.0)
        self.assertEqual(first["resulting_budget"]["time_extension_minutes"], 5.0)
        second = study.pace_extend("time", reason="second", learner_approved=True)
        status = study.pacing_status()
        self.assertEqual(second["resulting_budget"]["extensions_count"], 2)
        self.assertEqual(second["resulting_budget"]["time_extension_minutes"], 10.0)
        self.assertEqual(second["resulting_budget"]["effective_hard_limit_minutes"], 16.0)
        self.assertEqual(second["resulting_budget"]["effective_checkpoint_minutes"], 12.0)
        self.assertEqual(status["budget"]["time_extension_minutes"], 10.0)
        self.assertEqual(status["budget"]["effective_hard_limit_minutes"], 16.0)
        events = [e for e in study.activity() if e["type"] == "pacing_extension"]
        self.assertEqual(events[1]["data"]["resulting_budget"]["extensions_count"], 2)
        self.assertEqual(events[1]["data"]["resulting_budget"]["time_extension_minutes"], 10.0)
        self.assertEqual(events[1]["data"]["resulting_budget"]["effective_hard_limit_minutes"], 16.0)
        # Depth after time extensions must report the updated effective material/repair limits.
        depth = study.pace_extend("depth", reason="deeper", learner_approved=True)
        status = study.pacing_status()
        self.assertEqual(depth["resulting_budget"]["extensions_count"], 3)
        self.assertEqual(depth["resulting_budget"]["time_extension_minutes"], 10.0)
        self.assertEqual(depth["resulting_budget"]["depth_extension_count"], 1)
        self.assertEqual(status["budget"]["time_extension_minutes"], 10.0)
        self.assertEqual(status["budget"]["depth_extension_count"], 1)
        for key in (
            "max_new_core_concepts", "max_new_claims", "max_new_terms",
            "max_planned_teaching_cycles", "max_prerequisite_repair_cycles",
        ):
            self.assertEqual(depth["resulting_budget"]["limits"][key], status["limits"][key], key)
            self.assertEqual(
                depth["resulting_budget"]["planned_teaching_cycles"],
                status["planned_teaching_cycles"],
            )
        depth_event = [e for e in study.activity() if e["type"] == "pacing_extension"][-1]
        self.assertEqual(depth_event["data"]["resulting_budget"], depth["resulting_budget"])
        self.assertEqual(status["limits"]["max_new_core_concepts"], 2)
        self.assertEqual(status["limits"]["max_prerequisite_repair_cycles"], 1)
        # Verification accepts the consistent extension events and budget.
        check, _ = self.pacing_check(study)
        self.assertTrue(check["passed"], check)
        self.assertEqual(study.validate(), [])

    # -- policy-owned preflight budget (F2 regression) ------------------
    def test_preflight_budget_uses_pacing_policy_and_stays_within_caps(self):
        def high_session_policy(policy):
            policy["pacing"].update({
                "default_minutes": 20,
                "checkpoint_minutes": 10,
                "hard_limit_minutes": 25,
            })
            policy["session"]["default_minutes"] = 30

        study, _ = self.fresh_study(high_session_policy)
        self.assertEqual(study.validate(), [])
        preflight = study.preflight(TARGET)
        pacing = preflight["pacing"]
        self.assertEqual(pacing["budget_minutes"], 20)
        self.assertEqual(pacing["checkpoint_minutes"], 10)
        self.assertEqual(pacing["hard_limit_minutes"], 25)
        self.assertLessEqual(pacing["checkpoint_minutes"], pacing["budget_minutes"])
        self.assertLessEqual(pacing["budget_minutes"], pacing["hard_limit_minutes"])
        session = study.start("learn", [TARGET])
        self.assertEqual(session["pacing"]["budget"]["budget_minutes"], 20)
        self.assertEqual(study.pacing_status()["budget"]["effective_checkpoint_minutes"], 10.0)
        study.finish("interrupted", interrupted=True)

        def low_session_policy(policy):
            policy["pacing"].update({
                "default_minutes": 30,
                "checkpoint_minutes": 25,
                "hard_limit_minutes": 35,
            })
            policy["session"]["default_minutes"] = 10

        study2, _ = self.fresh_study(low_session_policy)
        self.assertEqual(study2.validate(), [])
        preflight2 = study2.preflight(TARGET)
        self.assertEqual(preflight2["pacing"]["budget_minutes"], 30)
        self.assertEqual(preflight2["pacing"]["checkpoint_minutes"], 25)
        self.assertEqual(preflight2["pacing"]["hard_limit_minutes"], 35)
        self.assertLessEqual(preflight2["pacing"]["checkpoint_minutes"], preflight2["pacing"]["budget_minutes"])
        session2 = study2.start("learn", [TARGET])
        self.assertEqual(session2["pacing"]["budget"]["budget_minutes"], 30)
        self.assertEqual(
            study2.pacing_status()["budget"]["effective_hard_limit_minutes"], 35.0,
        )
        study2.finish("interrupted", interrupted=True)

        # Changing pacing.default_minutes itself refreshes/updates the preflight plan.
        policy_path = study.root / "policy.json"
        data = json.loads(policy_path.read_text(encoding="utf-8"))
        data["pacing"].update({
            "default_minutes": 18,
            "checkpoint_minutes": 9,
            "hard_limit_minutes": 24,
        })
        write_json(policy_path, data)
        with quiet():
            study.sync()
        with self.assertRaises(ValueError) as error:
            study.start("learn", [TARGET])
        self.assertIn("stale", str(error.exception))
        refreshed = study.preflight(TARGET)
        self.assertEqual(refreshed["pacing"]["budget_minutes"], 18)
        self.assertEqual(refreshed["pacing"]["checkpoint_minutes"], 9)
        self.assertEqual(refreshed["pacing"]["hard_limit_minutes"], 24)
        self.assertEqual(study.validate(), [])

    def test_fractional_pacing_policy_keeps_positive_bounded_preflight_plans(self):
        def fractional_policy(policy):
            policy["pacing"].update({
                "default_minutes": 20.5,
                "checkpoint_minutes": 20.5,
                "hard_limit_minutes": 25,
            })
            policy["session"]["default_minutes"] = 30

        study, _ = self.fresh_study(fractional_policy)
        self.assertEqual(study.validate(), [])
        preflight = study.preflight(TARGET)
        pacing = preflight["pacing"]
        self.assertEqual(pacing["budget_minutes"], 20.5)
        self.assertEqual(pacing["checkpoint_minutes"], 20.5)
        self.assertEqual(pacing["hard_limit_minutes"], 25)
        self.assertLessEqual(pacing["checkpoint_minutes"], pacing["budget_minutes"])
        self.assertLessEqual(pacing["budget_minutes"], pacing["hard_limit_minutes"])
        minutes = [item["at_minute"] for item in pacing["checkpoints"]]
        self.assertTrue(all(0 < value <= pacing["budget_minutes"] for value in minutes), minutes)
        self.assertEqual(len(minutes), len(set(minutes)))
        self.assertEqual(minutes, sorted(minutes))
        session = study.start("learn", [TARGET])
        self.assertEqual(session["pacing"]["budget"]["budget_minutes"], 20.5)
        budget = study.pacing_status()["budget"]
        self.assertEqual(budget["effective_checkpoint_seconds"], 1230)
        self.assertEqual(budget["effective_hard_limit_seconds"], 1500)
        study.finish("interrupted", interrupted=True)

        def tiny_fractional_policy(policy):
            policy["pacing"].update({
                "default_minutes": 0.5,
                "checkpoint_minutes": 0.25,
                "hard_limit_minutes": 1,
            })
            policy["session"]["default_minutes"] = 30

        study2, _ = self.fresh_study(tiny_fractional_policy)
        self.assertEqual(study2.validate(), [])
        preflight2 = study2.preflight(TARGET)
        pacing2 = preflight2["pacing"]
        self.assertGreater(pacing2["budget_minutes"], 0)
        self.assertEqual(pacing2["budget_minutes"], 0.5)
        self.assertEqual(pacing2["checkpoint_minutes"], 0.25)
        self.assertEqual(pacing2["hard_limit_minutes"], 1)
        minutes2 = [item["at_minute"] for item in pacing2["checkpoints"]]
        self.assertTrue(all(0 < value <= pacing2["budget_minutes"] for value in minutes2), minutes2)
        self.assertEqual(len(minutes2), len(set(minutes2)))
        self.assertEqual(minutes2, sorted(minutes2))
        session2 = study2.start("learn", [TARGET])
        self.assertEqual(session2["pacing"]["budget"]["budget_minutes"], 0.5)
        budget2 = study2.pacing_status()["budget"]
        self.assertEqual(budget2["effective_checkpoint_seconds"], 15)
        self.assertEqual(budget2["effective_hard_limit_seconds"], 60)
        study2.finish("interrupted", interrupted=True)

        # Scan valid fractional/hard-adjacent budgets across the prior failing range.
        base_policy = json.loads((PROJECT / "policy.json").read_text(encoding="utf-8"))
        for cents in range(400, 701, 1):
            budget_value = cents / 100.0
            policy = json.loads(json.dumps(base_policy))
            policy["pacing"].update({
                "default_minutes": budget_value,
                "checkpoint_minutes": budget_value,
                "hard_limit_minutes": budget_value,
            })
            self.assertEqual(validate_policy_pacing(policy), [], budget_value)
            plan = build_preflight_pacing(policy)
            values = [item["at_minute"] for item in plan["checkpoints"]]
            self.assertTrue(all(0 < value <= plan["budget_minutes"] for value in values), (budget_value, values))
            self.assertEqual(len(values), len(set(values)), (budget_value, values))
            self.assertEqual(values, sorted(values), (budget_value, values))
            self.assertLessEqual(plan["checkpoint_minutes"], plan["budget_minutes"])
            self.assertLessEqual(plan["budget_minutes"], plan["hard_limit_minutes"])

        # Non-positive / non-numeric fractional-like values remain invalid.
        for key, value in (
            ("default_minutes", 0),
            ("checkpoint_minutes", -0.25),
            ("hard_limit_minutes", "25.5"),
        ):
            bad = json.loads((PROJECT / "policy.json").read_text(encoding="utf-8"))
            bad["pacing"][key] = value
            self.assertTrue(validate_policy_pacing(bad), (key, value))

    # -- glossary backfill pacing bypass (F3 regression) ----------------
    def test_backfill_cannot_bypass_consolidation_or_overload_pacing(self):
        study, root = self.fresh_study(self.small_policy)
        self.start_learn(study)
        study.note(TARGET, "Instruction.", sources=["POSTGRES-TUTORIAL"])
        study.pace_phase("consolidation", reason="wrap up")
        store = StudyStore(root)
        version_before = store.state_version()
        events_before = len(store.list_events())
        with self.assertRaises(ValueError) as error:
            study.glossary_add(
                "db", "BackfillTerm", "Backfill term definition.", "must-know",
                TARGET, ["POSTGRES-TUTORIAL"],
                backfill=True, session_id=study.current_session()["id"],
                timestamp=iso(now_utc()),
            )
        self.assertIn("backfill", str(error.exception).lower())
        self.assertIn("active", str(error.exception).lower())
        self.assertEqual(store.state_version(), version_before)
        self.assertEqual(len(store.list_events()), events_before)
        self.assertNotIn("BackfillTerm", json.dumps(study.store.get_glossary("db") or {}))
        check, _ = self.pacing_check(study)
        self.assertTrue(check["passed"], check)

        # Also blocked after overload (no backfill bypass of stopped new material).
        study.pace_overload(
            f"outcome:{TARGET}:interview_ready", "overloaded",
        )
        version_before = store.state_version()
        with self.assertRaises(ValueError) as error:
            study.glossary_add(
                "db", "BackfillTerm2", "Backfill term definition.", "must-know",
                TARGET, ["POSTGRES-TUTORIAL"],
                backfill=True, session_id=study.current_session()["id"],
                timestamp=iso(now_utc()),
            )
        self.assertIn("backfill", str(error.exception).lower())
        self.assertEqual(store.state_version(), version_before)
        self.assertNotIn("BackfillTerm2", json.dumps(study.store.get_glossary("db") or {}))
        # CLI backfill also fails nonzero atomically while the active session exists.
        code, out, err = self.run_cli(
            study, "glossary", "add", "--subject", "db", "--term", "BackfillTerm3",
            "--definition", "Another.", "--tier", "must-know", "--target", TARGET,
            "--source", "POSTGRES-TUTORIAL", "--backfill", "--session-id", "old-session",
            "--timestamp", "2026-01-01T00:00:00Z", "--json",
        )
        self.assertEqual(code, 2)
        payload = json.loads(out)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["outcome"], "error")
        self.assertIn("backfill", payload["error"].lower())
        self.assertEqual(store.state_version(), version_before)
        self.assertNotIn("BackfillTerm3", json.dumps(study.store.get_glossary("db") or {}))
        # Once the session is closed, historical standalone backfill is allowed again.
        study.finish("interrupted", interrupted=True)
        added = study.glossary_add(
            "db", "BackfillTerm4", "Historical term definition.", "must-know",
            TARGET, ["POSTGRES-TUTORIAL"],
            backfill=True, session_id="historical-session",
            timestamp="2026-01-01T00:00:00Z",
        )
        self.assertEqual(added["term"], "BackfillTerm4")

    # -- dashboard / current / docs parity ------------------------------
    def test_dashboard_active_vs_overrun_and_current_status(self):
        study, _ = self.fresh_study(self.small_policy)
        self.start_learn(study)
        study.note(TARGET, "Teaching.", sources=["POSTGRES-TUTORIAL"])
        study.pace_phase("consolidation", reason="wrap")
        # Close interrupted after simulated overrun so daily overrun data is visible.
        self.shift_start_back(study, 10.0)
        finished = study.finish("Interrupted overrun", interrupted=True)
        self.assertEqual(finished["status"], "interrupted")
        with quiet():
            study.generate_dashboard()
        payload = study.dashboard_payload()
        self.assertIn("time_summary", payload)
        self.assertIn("active_learning_seconds", payload["time_summary"])
        self.assertIn("overrun_seconds", payload["time_summary"])
        day = payload["daily_activity"][-1]
        self.assertEqual(day["learn_seconds"], finished["active_seconds"])
        self.assertGreater(day["overrun_seconds"], 0)
        self.assertEqual(
            day["active_learning_seconds"] + day["overrun_seconds"],
            day["learn_seconds"],
        )
        self.assertIn("paused_seconds", day)
        self.assertIn("idle_seconds", day)
        # Current session pacing status is exposed in the dashboard data.
        with quiet():
            ensure_reviewed_pack(study, TARGET)
            study.preflight(TARGET)
        study.start("learn", [TARGET])
        study.note(TARGET, "Live note.", sources=["POSTGRES-TUTORIAL"])
        current_payload = study.dashboard_payload()["current_session"]
        self.assertFalse(current_payload["legacy_unphased"])
        self.assertEqual(current_payload["phase"], "instruction")
        self.assertIn("budget", current_payload)
        self.assertIn("pacing", current_payload)
        self.assertIsNotNone(current_payload["phase_history"])
        self.assertIn("phase:", study.status_text())
        js = (PROJECT / "artifacts/assets/dashboard.js").read_text(encoding="utf-8")
        for token in (
            "Active learning", "Overrun time", "overrun_seconds", "active_learning_seconds",
            "legacy/unphased", "phase", "budget",
        ):
            self.assertIn(token, js, token)
        code, out, err = self.run_cli(study, "current")
        self.assertEqual(code, 0, err)
        current_cli = json.loads(out)
        for key in (
            "phase", "phase_history", "budget", "pacing", "extensions", "overload",
            "prerequisite_repair", "legacy_unphased",
        ):
            self.assertIn(key, current_cli, key)
        code, out, err = self.run_cli(study, "pace", "status", "--json")
        self.assertEqual(code, 0, err)
        status_cli = json.loads(out)
        self.assertEqual(status_cli["phase"], "instruction")
        self.assertIn("budget", status_cli)

    def test_cli_docs_and_schema_parity(self):
        parser = build_parser()
        for argv in (
            ["pace", "status", "--json"],
            ["pace", "phase", "--phase", "consolidation", "--reason", "x", "--json"],
            ["pace", "extend", "--type", "time", "--reason", "x", "--learner-approved", "--json"],
            ["pace", "overload", "--concept", "c", "--reason", "x", "--json"],
            ["pace", "repair", "--kind", "prerequisite", "--prerequisite", "p", "--minutes", "1", "--json"],
        ):
            parsed = parser.parse_args(argv)
            self.assertEqual(parsed.command, "pace")
            self.assertEqual(parsed.pace_action, argv[1])
        extend = parser.parse_args([
            "pace", "extend", "--type", "depth", "--reason", "r",
            "--learner-approved", "--request-id", "idem-1", "--json",
        ])
        self.assertTrue(extend.learner_approved)
        self.assertEqual(extend.override_type, "depth")
        repair = parser.parse_args([
            "pace", "repair", "--kind", "overload", "--concept", "c",
            "--json", "--request-id", "idem-2",
        ])
        self.assertEqual(repair.minutes, None)
        self.assertEqual(repair.kind, "overload")

        agents = (PROJECT / "AGENTS.md").read_text(encoding="utf-8")
        for token in (
            "| `pace` |", "--learner-approved", "pacing_extension", "learner_overload",
            "session_overrun", "prerequisite_repair", "legacy/unphased",
            "pacing_state", "idle_gap_minutes", "pause`/`resume",
        ):
            self.assertIn(token, agents, token)
        rulebook = (PROJECT / "RULEBOOK.md").read_text(encoding="utf-8")
        for token in (
            "Pacing state machine and overrun handling", "checkpoint_minutes",
            "hard_limit_minutes", "overload", "prerequisite_repair", "legacy/unphased",
        ):
            self.assertIn(token, rulebook, token)
        storage = (PROJECT / "STORAGE.md").read_text(encoding="utf-8")
        for token in (
            "Pacing state (no schema change; schema v7)", "session.pacing",
            "phase_transition", "pacing_extension", "learner_overload",
            "session_overrun", "prerequisite_repair", "Schema remains **v8**",
        ):
            self.assertIn(token, storage, token)
        protocol = (PROJECT / "workflows/session-protocol.md").read_text(encoding="utf-8")
        for token in (
            "pace phase", "pace extend", "pace overload", "pace repair",
            "pacing_state", "legacy/unphased", "pause` for a deliberate break",
        ):
            self.assertIn(token, protocol, token)
        for relative, tokens in (
            (".agents/skills/learn/SKILL.md", ("pace overload", "pace extend", "pacing state machine")),
            (".agents/skills/coach/SKILL.md", ("pace status", "pacing_state", "legacy/unphased")),
            (".agents/skills/revise/SKILL.md", ("legacy/unphased",)),
            (".agents/skills/interview/SKILL.md", ("legacy/unphased",)),
            (".agents/skills/verify-session/SKILL.md", ("pacing_state", "session_overrun")),
        ):
            text = (PROJECT / relative).read_text(encoding="utf-8")
            for token in tokens:
                self.assertIn(token, text, (relative, token))
        policy = json.loads((PROJECT / "policy.json").read_text(encoding="utf-8"))
        for key in (
            "default_minutes", "checkpoint_minutes", "hard_limit_minutes",
            "extension_minutes", "max_extensions", "depth_extension_cycles",
            "max_new_core_concepts", "max_new_claims", "max_new_terms",
            "max_planned_teaching_cycles", "prerequisite_repair_budget_minutes",
            "max_prerequisite_repair_cycles", "overload",
        ):
            self.assertIn(key, policy["pacing"], key)
        self.assertEqual(max(version for version, _, _ in SCHEMA_MIGRATIONS), 9)
        self.assertEqual(len(list(self.root.glob("state/study.db"))), 1)
        # Preflight builder rejects invalid policy pacing values.
        bad_policy = json.loads(json.dumps(policy))
        bad_policy["pacing"]["hard_limit_minutes"] = 5
        with self.assertRaises(ValueError):
            build_preflight_pacing(bad_policy)


def study_mastery(study, target):
    return float(study.progress["subtopics"][target].get("mastery", 0) or 0)


if __name__ == "__main__":
    unittest.main()
