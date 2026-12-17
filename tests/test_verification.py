import contextlib
import io
import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from study import (  # noqa: E402
    CONTENT_STATUSES,
    FINDING_SEVERITIES,
    REVIEW_DECISIONS,
    Study,
    StudyStore,
    blank_progress,
    build_parser,
    iso,
    main,
    migrate_root,
    now_utc,
    parity_report,
    write_json,
)
from study_lib.migration import verify_root  # noqa: E402
from study_lib.verification import (  # noqa: E402
    normalize_test_evidence,
    validate_review_result,
)

PROJECT = Path(__file__).resolve().parent.parent
TARGET = "db.foundations.purpose"
NEXT = "db.foundations.relational"
OTHER_TARGET = "os.foundations.role"


def quiet():
    return contextlib.redirect_stdout(io.StringIO())


def review_result(session, *, decision="approve", findings=None,
                  reviewer="fresh-reader-1", started_at=None, completed_at=None):
    payload = {
        "schema_version": 1,
        "session_id": session["id"],
        "reviewer": {
            "identity": reviewer,
            "kind": "fresh_read_only_agent",
            "fresh_context": True,
            "model": "verifier-model",
        },
        "decision": decision,
        "findings": findings or [],
    }
    if started_at:
        payload["started_at"] = started_at
    if completed_at:
        payload["completed_at"] = completed_at
    return payload


def finding(finding_id, severity="high", status="open", summary="Unsupported claim",
            artifacts=None, resolution=None, resolved_at=None, created_at=None):
    item = {
        "finding_id": finding_id,
        "severity": severity,
        "status": status,
        "summary": summary,
        "detail": "Fixture finding detail.",
        "affected_artifacts": artifacts or [],
    }
    if resolution is not None:
        item["resolution"] = resolution
    if resolved_at is not None:
        item["resolved_at"] = resolved_at
    if created_at is not None:
        item["created_at"] = created_at
    return item


class VerificationTestCase(unittest.TestCase):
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

    def tearDown(self):
        self.temporary.cleanup()

    def run_cli(self, *args):
        out = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(list(args), self.root)
        return code, out.getvalue(), err.getvalue()

    def start_learn(self, target=TARGET):
        with quiet():
            self.study.preflight(target)
        return self.study.start("learn", [target])

    def verify_current(self, decision="approve", findings=None, reviewer="fresh-reader-1"):
        session = self.study.current_session()
        return self.study.verify_session(
            reviewer_result=review_result(
                session, decision=decision, findings=findings or [], reviewer=reviewer
            )
        )

    def approve_and_finish(self, summary):
        self.verify_current()
        return self.study.finish(summary)

    def make_artifact(self, relative="artifacts/lessons/db/example.html", *, evidence=None):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("<html><head><title>Example</title></head><body>ok</body></html>", encoding="utf-8")
        if evidence is None:
            evidence = {
                "schema_version": 1,
                "status": "passed",
                "command": "python3 -m unittest tests.test_verification",
                "exit_code": 0,
                "summary": "Rendered example artifact loaded without errors.",
                "tested_at": iso(now_utc()),
                "tester": "fresh-reader-1",
            }
        self.study.artifact(TARGET, relative, False, sources=["POSTGRES-TUTORIAL"], test_evidence=evidence)
        return relative

    # -- basic approval/quarantine flow ---------------------------------
    def test_pending_review_drafts_hidden_and_finish_requires_verified_result(self):
        session = self.start_learn()
        self.study.note(TARGET, "A durable DBMS note.", sources=["POSTGRES-TUTORIAL"])
        card = self.study.flashcard(TARGET, "What is ACID?", "Transaction properties.")
        self.study.glossary_add(
            "db", "ACID", "Four transaction properties.", "must-know", TARGET,
            ["POSTGRES-TUTORIAL"],
        )
        self.study.assess(TARGET, 3, "Why DBMS?", "Central integrity and concurrency.", "recall", 0, None)

        items = self.study.content_list()
        self.assertEqual({item["status"] for item in items}, {"draft"})
        self.assertEqual(len(items), 3)
        # Drafts are excluded from trusted revision/reference views.
        self.assertEqual(self.study.due_cards(True), [])
        self.assertEqual(self.study.glossary_list("db"), [])
        self.assertEqual(self.study.glossary_show("db", ["ACID"])["entries"], [])
        self.assertEqual(self.study.glossary_search("db", ["ACID"])["entries"], [])
        self.assertEqual(self.study.trusted_notes(TARGET), [])
        self.assertEqual(self.study.trusted_artifacts(), [])
        code, out, err = self.run_cli("notes", "--target", TARGET, "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out), [])
        self.assertNotIn(card["id"], (self.root / "artifacts/flashcards-data.js").read_text())
        dashboard = self.study.dashboard_payload()
        topic = next(item for item in dashboard["subtopics"] if item["id"] == TARGET)
        self.assertIsNone(topic["note_path"])
        self.assertEqual(dashboard["content_status_counts"], {"draft": 3})

        # Automated verification still needs independent reviewer approval.
        store = StudyStore(self.root)
        pending = self.study.verify_session()
        self.assertEqual(pending["status"], "pending_review")
        self.assertFalse(pending["verified"])
        self.assertTrue(pending["automated_passed"])
        self.assertEqual(len(self.study.verification_history(session["id"])), 1)

        # Normal finish with missing verified review refuses atomically.
        version_before = store.state_version()
        events_before = len(store.list_events())
        tx_before = len(store.list_transactions(1000))
        progress_before = json.dumps(store.get_progress(), sort_keys=True)
        session_before = store.get_session(session["id"])
        with self.assertRaises(ValueError) as error:
            self.study.finish("Cannot finish yet")
        self.assertIn("verification", str(error.exception).lower())
        self.assertEqual(store.state_version(), version_before)
        self.assertEqual(len(store.list_events()), events_before)
        self.assertEqual(len(store.list_transactions(1000)), tx_before)
        self.assertEqual(json.dumps(store.get_progress(), sort_keys=True), progress_before)
        after_fail = Study(self.root)
        self.assertEqual(after_fail.current_session()["id"], session["id"])
        self.assertEqual(after_fail.current_session()["status"], "active")
        self.assertEqual(after_fail.store.get_session(session["id"])["status"], "active")
        self.assertEqual(after_fail.store.get_session(session["id"])["summary"], None)

        # Invalid reviewer results are rejected atomically without changing state.
        invalid_payloads = [
            {"schema_version": 1, "session_id": session["id"], "decision": "approve", "findings": []},
            {**review_result(session), "schema_version": 2},
            {**review_result(session), "session_id": "wrong"},
            {**review_result(session), "reviewer": {"identity": "x", "fresh_context": False}},
            {**review_result(session), "decision": "rubber_stamp"},
            review_result(session, findings=[{"finding_id": "f1", "severity": "critical",
                                              "summary": "bad", "status": "open"}]),
            review_result(session, findings=[{"finding_id": "f1", "severity": "high",
                                              "summary": "bad", "status": "open",
                                              "affected_artifacts": "not-a-list"}]),
            review_result(session, findings=[{"finding_id": "f1", "severity": "high",
                                              "summary": "bad", "status": "resolved",
                                              "affected_artifacts": []}]),
        ]
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    self.study.verify_session(reviewer_result=payload)
        self.assertEqual(store.state_version(), version_before)
        self.assertEqual(len(store.list_verification_runs()), 1)
        self.assertEqual(store.list_findings(), [])

        approved = self.verify_current(reviewer="fresh-reader-2")
        self.assertEqual(approved["status"], "verified")
        self.assertTrue(approved["verified"])
        self.assertTrue(approved["automated_passed"])
        self.assertEqual(approved["reviewer_identity"], "fresh-reader-2")
        self.assertEqual({item["status"] for item in self.study.content_list()}, {"approved"})
        self.assertEqual(len(self.study.due_cards(True)), 1)
        self.assertEqual(self.study.glossary_list("db"), ["ACID"])
        self.assertEqual(self.study.glossary_show("db", ["ACID"])["entries"][0]["term"], "ACID")
        self.assertEqual(len(self.study.glossary_search("db", ["transaction"])["entries"]), 1)
        self.assertEqual(len(self.study.trusted_notes(TARGET)), 1)
        code, out, err = self.run_cli("notes", "--target", TARGET, "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(len(json.loads(out)), 1)
        self.assertIn(card["id"], (self.root / "artifacts/flashcards-data.js").read_text())
        # Approved note becomes visible through preflight context on a fresh lesson.
        refreshed = self.study.preflight(TARGET)
        self.assertTrue(refreshed["previous_context"]["notes_exists"])
        self.assertIn("durable DBMS note", refreshed["previous_context"]["notes_excerpt"])
        self.assertEqual(refreshed["glossary"]["count"], 1)

        finished = self.study.finish("Verified DBMS lesson")
        self.assertEqual(finished["status"], "finished")
        self.assertEqual(finished["verification"]["status"], "verified")
        self.assertTrue(finished["verification"]["verified"])
        self.assertEqual(finished["verification"]["reviewer_identity"], "fresh-reader-2")
        self.assertEqual(Study(self.root).validate(), [])

    def test_rejection_quarantines_and_override_is_explicit_audited_and_not_verified(self):
        session = self.start_learn()
        self.study.note(TARGET, "Bad claim in note.")
        card = self.study.flashcard(TARGET, "Wrong card?", "Wrong answer.")
        self.study.glossary_add(
            "db", "Dirty", "Incorrect definition.", "must-know", TARGET,
            ["POSTGRES-TUTORIAL"],
        )
        self.study.assess(TARGET, 2, "Check", "answer", "recall", 0, None)
        high = finding(
            "fnd-bad-1", "high", "open", "Card and note teach a wrong claim",
            ["card:" + card["id"], "note:draft"],
            created_at=iso(now_utc() - timedelta(minutes=2)),
        )
        rejected = self.verify_current(decision="reject", findings=[high])
        self.assertEqual(rejected["status"], "rejected")
        self.assertFalse(rejected["verified"])
        self.assertEqual(rejected["open_findings"]["high"], 1)
        stored = self.study.findings(session_id=session["id"])
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0]["severity"], "high")
        self.assertEqual(stored[0]["status"], "open")
        self.assertEqual(stored[0]["reviewer"], "fresh-reader-1")
        self.assertTrue(stored[0]["created_at"])
        self.assertIn("card:" + card["id"], stored[0]["affected_artifacts"])
        self.assertEqual({item["status"] for item in self.study.content_list()}, {"quarantined"})

        # Quarantined content is absent from every trusted/revision read path.
        self.assertEqual(self.study.due_cards(True), [])
        self.assertEqual(self.study.glossary_list("db"), [])
        self.assertEqual(self.study.glossary_show("db", ["Dirty"])["entries"], [])
        self.assertEqual(self.study.glossary_search("db", ["definition"])["entries"], [])
        self.assertEqual(self.study.trusted_notes(TARGET), [])
        self.assertNotIn(card["id"], (self.root / "artifacts/flashcards-data.js").read_text())
        rendered = (self.root / "artifacts/glossaries/db.html").read_text(encoding="utf-8")
        self.assertNotIn(">Dirty</h2>", rendered)
        refreshed = self.study.preflight(TARGET)
        self.assertFalse(refreshed["previous_context"]["notes_exists"])
        self.assertEqual(refreshed["glossary"]["count"], 0)
        self.assertEqual(self.study.trusted_notes(TARGET), [])

        # Quarantined cards cannot be used for trusted assessment.
        entry_before = json.dumps(self.study.progress["subtopics"][TARGET], sort_keys=True)
        store = StudyStore(self.root)
        version_before_q = store.state_version()
        with self.assertRaises(ValueError):
            self.study.assess(TARGET, 3, "Quarantined card use", "answer", "recall", 0, card["id"])
        self.assertEqual(store.state_version(), version_before_q)
        self.assertEqual(json.dumps(self.study.progress["subtopics"][TARGET], sort_keys=True), entry_before)

        # High open finding blocks normal finish and rolls back completely.
        version_before = store.state_version()
        events_before = len(store.list_events())
        tx_before = len(store.list_transactions(1000))
        with self.assertRaises(ValueError) as error:
            self.study.finish("Should not close")
        self.assertIn("high-severity", str(error.exception))
        self.assertIn("fnd-bad-1", str(error.exception))
        self.assertEqual(store.state_version(), version_before)
        self.assertEqual(len(store.list_events()), events_before)
        self.assertEqual(len(store.list_transactions(1000)), tx_before)
        self.assertEqual(Study(self.root).current_session()["status"], "active")

        # Override without explicit intent, reason, and identity fails atomically.
        for kwargs in (
            {"override_reason": "reason only"},
            {"maintainer": "maintainer-a"},
            {"override": True},
            {"override": True, "override_reason": "  "},
            {"override": True, "maintainer": "maintainer-a"},
            {"override": True, "override_reason": "incident"},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    self.study.finish("bad override", **kwargs)
        self.assertEqual(store.state_version(), version_before)
        self.assertEqual(Study(self.root).current_session()["status"], "active")
        self.assertEqual(store.list_findings(session_id=session["id"])[0]["status"], "open")

        # Valid explicit maintainer override closes distinguishably from verified.
        overridden = self.study.finish(
            "Override closure", override=True,
            override_reason="Learner needs to stop now; content quarantined pending repair.",
            maintainer="maintainer:a.anand",
        )
        self.assertEqual(overridden["status"], "finished")
        self.assertEqual(overridden["verification"]["status"], "overridden")
        self.assertFalse(overridden["verification"]["verified"])
        self.assertEqual(overridden["verification"]["override"]["maintainer"], "maintainer:a.anand")
        self.assertEqual(
            overridden["verification"]["override"]["reason"],
            "Learner needs to stop now; content quarantined pending repair.",
        )
        self.assertTrue(overridden["verification"]["override"]["at"])
        # Override never silently verifies content.
        self.assertEqual({item["status"] for item in self.study.content_list()}, {"quarantined"})
        runs = self.study.verification_history(session["id"])
        override_run = runs[-1]
        self.assertEqual(override_run["status"], "overridden")
        self.assertFalse(override_run["verified"])
        self.assertTrue(override_run["override"])
        self.assertEqual(override_run["override_maintainer"], "maintainer:a.anand")
        self.assertEqual(override_run["override_reason"], "Learner needs to stop now; content quarantined pending repair.")
        self.assertTrue(override_run["override_at"])
        override_events = [
            event for event in self.study.activity()
            if event["type"] == "verification_override"
        ]
        self.assertEqual(len(override_events), 1)
        self.assertEqual(override_events[0]["data"]["override_intent"], "maintainer_override")
        self.assertEqual(override_events[0]["data"]["maintainer"], "maintainer:a.anand")
        finish_event = self.study.activity()[-1]
        self.assertEqual(finish_event["type"], "session_finish")
        self.assertTrue(finish_event["data"]["verification_override"])
        self.assertEqual(Study(self.root).validate(), [])

    def test_finding_resolution_structured_audit_and_medium_findings_do_not_block(self):
        session = self.start_learn()
        self.study.note(TARGET, "Note with fixable issue.")
        self.study.assess(TARGET, 2, "Check", "answer", "recall", 0, None)
        created_at = iso(now_utc() - timedelta(minutes=5))
        started = iso(now_utc() - timedelta(minutes=10))
        completed = iso(now_utc() - timedelta(minutes=1))
        first = self.verify_current(
            decision="approve", reviewer="reviewer-one",
            findings=[finding(
                "fnd-open-1", "high", "open", "Note needs a source correction",
                ["note:first"], created_at=created_at,
            )],
        )
        # Approve plus open high is failed and quarantined.
        self.assertEqual(first["status"], "failed")
        self.assertFalse(first["verified"])
        self.assertEqual(first["open_findings"]["high"], 1)
        self.assertEqual({item["status"] for item in self.study.content_list()}, {"quarantined"})
        original_finding = self.study.findings(status="open")[0]
        self.assertEqual(original_finding["finding_id"], "fnd-open-1")
        self.assertEqual(original_finding["reviewer"], "reviewer-one")
        self.assertEqual(original_finding["created_at"], created_at)

        resolved_at = iso(now_utc())
        second = self.verify_current(
            decision="approve", reviewer="reviewer-two",
            findings=[finding(
                "fnd-open-1", "high", "resolved", "Note needs a source correction",
                ["note:first"], resolution="Corrected note and verified source reference.",
                resolved_at=resolved_at,
            )],
        )
        self.assertEqual(second["status"], "verified")
        self.assertTrue(second["verified"])
        self.assertEqual(second["open_findings"]["high"], 0)
        stored = self.study.findings(session_id=session["id"])
        self.assertEqual(len(stored), 1)
        finding_row = stored[0]
        self.assertEqual(finding_row["status"], "resolved")
        self.assertEqual(finding_row["resolution"], "Corrected note and verified source reference.")
        self.assertEqual(finding_row["resolved_at"], resolved_at)
        self.assertEqual(finding_row["resolved_by"], "reviewer-two")
        self.assertEqual(finding_row["reviewer"], "reviewer-one")
        self.assertEqual(finding_row["created_at"], created_at)
        self.assertEqual(finding_row["severity"], "high")
        self.assertEqual(finding_row["affected_artifacts"], ["note:first"])
        self.assertTrue(finding_row["updated_at"])
        self.assertEqual({item["status"] for item in self.study.content_list()}, {"approved"})

        # Open medium findings are stored and do not block verification/finish.
        third = self.verify_current(
            decision="approve", reviewer="reviewer-three",
            findings=[finding(
                "fnd-medium-1", "medium", "open", "Could add one more example",
                ["note:second"], created_at=iso(now_utc()),
            )],
        )
        self.assertEqual(third["status"], "verified")
        self.assertEqual(third["open_findings"]["medium"], 1)
        self.assertEqual(len(self.study.findings(status="open")), 1)
        finished = self.study.finish("Completed after resolution")
        self.assertEqual(finished["verification"]["status"], "verified")
        self.assertEqual(Study(self.root).validate(), [])

    def test_artifact_evidence_and_misconception_checks(self):
        session = self.start_learn()
        self.study.assess(TARGET, 2, "Check", "answer", "recall", 0, None)
        relative = "artifacts/lessons/db/bad.html"
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("<html><body>broken</body></html>", encoding="utf-8")
        # Artifact recorded without test evidence is draft and fails automated check.
        self.study.artifact(TARGET, relative, False, sources=["POSTGRES-TUTORIAL"])
        result = self.verify_current()
        self.assertFalse(result["automated_passed"])
        checks = {check["id"]: check for check in result["automated_checks"]}
        self.assertFalse(checks["artifact_test_evidence"]["passed"])
        self.assertTrue(any("missing" in detail for detail in checks["artifact_test_evidence"]["details"]))
        self.assertEqual(result["status"], "failed")
        self.assertEqual({item["status"] for item in self.study.content_list()}, {"draft"})

        # Failed evidence still fails; invalid schema shape is rejected.
        self.study.artifact(
            TARGET, relative, False, sources=["POSTGRES-TUTORIAL"],
            test_evidence={
                "schema_version": 1, "status": "failed", "command": "node check.js",
                "exit_code": 1, "tested_at": iso(now_utc()), "tester": "tester",
            },
        )
        failed_checks = {
            check["id"]: check for check in self.study.verify_session()["automated_checks"]
        }
        self.assertFalse(failed_checks["artifact_test_evidence"]["passed"])
        self.assertTrue(any("not 'passed'" in d or "exit_code" in d for d in failed_checks["artifact_test_evidence"]["details"]))

        # Explicit passing evidence via host-independent evidence file passes.
        evidence_file = self.root / "artifact-test-evidence.json"
        write_json(evidence_file, {
            "schema_version": 1,
            "status": "passed",
            "command": "node scripts/check-artifact.js artifacts/lessons/db/bad.html",
            "exit_code": 0,
            "summary": "Loaded in headless check; no console errors.",
            "tested_at": iso(now_utc()),
            "tester": "artifact-checker",
            "evidence_path": "artifact-test-evidence.json",
        })
        code, _out, err = self.run_cli(
            "artifact", "--target", TARGET, "--path", relative,
            "--source", "POSTGRES-TUTORIAL",
            "--test-evidence-file", str(evidence_file.name),
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(normalize_test_evidence({"status": "passed"}), [
            "artifact test evidence requires a non-empty command",
            "artifact test evidence requires an integer exit_code",
            "artifact test evidence requires a non-empty tester identity",
            "artifact test evidence tested_at must be an ISO-8601 timestamp with timezone",
        ])

        # Missing or far-future misconception plans fail the automated check.
        misconception = self.study.misconception(TARGET, "DBMS equals a file")
        self.assertIsNone(misconception["remediation"])
        res = self.verify_current()
        checks = {check["id"]: check for check in res["automated_checks"]}
        self.assertFalse(checks["misconception_remediation"]["passed"])
        self.assertTrue(checks["artifact_test_evidence"]["passed"])

        far = self.study.misconception(
            TARGET, "DBMS equals a file", review_within_days=90,
        )
        self.assertEqual(far["misconception_id"], misconception["misconception_id"])
        with self.assertRaises(ValueError):
            self.study.misconception(
                TARGET, "DBMS equals a file", review_within_days=0,
            )
        checks = {check["id"]: check for check in self.study.verify_session()["automated_checks"]}
        self.assertFalse(checks["misconception_remediation"]["passed"])
        self.assertTrue(any("near-term" in detail for detail in checks["misconception_remediation"]["details"]))
        # Remediation alone passes even if an optional far review date is present.
        self.study.misconception(
            TARGET, "DBMS equals a file", remediation="Re-teach DBMS vs file system.",
            review_within_days=90,
        )
        checks = {check["id"]: check for check in self.study.verify_session()["automated_checks"]}
        self.assertTrue(checks["misconception_remediation"]["passed"], checks["misconception_remediation"])
        # Near-term review-only plan (no remediation) passes, then verify/finish.
        self.study.misconception(TARGET, "DBMS equals a file", review_within_days=7)
        approved = self.verify_current()
        self.assertTrue(approved["verified"], approved["automated_checks"])
        self.assertEqual(approved["status"], "verified")
        # Resolve misconception and verify open list changes.
        resolved = self.study.misconception(
            resolve=misconception["misconception_id"],
            resolution="Learner correctly distinguished DBMS from files.",
        )
        self.assertEqual(resolved["status"], "resolved")
        self.assertTrue(resolved["resolved_at"])
        self.assertEqual(self.study.misconceptions(status="open"), [])
        finished = self.study.finish("Artifact and misconception checks")
        self.assertEqual(finished["status"], "finished")
        self.assertEqual(Study(self.root).validate(), [])

    def test_automated_checks_provenance_preview_reconciliation_and_consistency(self):
        session = self.start_learn()
        self.study.assess(TARGET, 2, "Check", "answer", "recall", 0, None)
        # Invalid source reference fails provenance check.
        self.study.note(TARGET, "Unsupported note", sources=["NO-SUCH-SOURCE"])
        result = self.verify_current()
        checks = {check["id"]: check for check in result["automated_checks"]}
        self.assertFalse(result["automated_passed"])
        self.assertFalse(checks["provenance_sources"]["passed"])
        self.assertTrue(any("NO-SUCH-SOURCE" in d for d in checks["provenance_sources"]["details"]))
        self.assertEqual(result["status"], "failed")

        # Content consistency: missing artifact file is detected.
        relative = "artifacts/lessons/db/missing.html"
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("<html></html>", encoding="utf-8")
        good_evidence = {
            "schema_version": 1, "status": "passed", "command": "node check.js",
            "exit_code": 0, "summary": "ok", "tested_at": iso(now_utc()), "tester": "tester",
        }
        self.study.artifact(TARGET, relative, False, sources=["POSTGRES-TUTORIAL"], test_evidence=good_evidence)
        path.unlink()
        checks = {check["id"]: check for check in self.study.verify_session()["automated_checks"]}
        self.assertFalse(checks["content_consistency"]["passed"])
        self.assertTrue(any("artifact file is missing" in d for d in checks["content_consistency"]["details"]))

        # Preview-only concept assessed (injected event) is caught by preview exclusions.
        preflight = self.study.current_preflight(TARGET)
        preview_id = preflight["scope"]["preview_only"][0]["id"]
        self.study.log_activity(
            session, "assessment", "Injected preview assessment", [TARGET],
            {
                "context": "formative", "kind": "recall", "score": 2, "hints": 0,
                "concept": preview_id, "concepts": [preview_id],
                "independence": "independent", "unseen_scenario": None,
                "follow_up": "not_assessed", "answer_summary": "injected",
                "evidence_id": "evi-injected-preview", "teaching_session_id": session["id"],
                "teaching_timestamp": iso(now_utc()), "teaching_source": "current_session",
                "delayed": False, "retention_credit": False, "prepared_eligible": False,
            },
        )
        checks = {check["id"]: check for check in self.study.verify_session()["automated_checks"]}
        self.assertFalse(checks["preview_exclusions"]["passed"])
        self.assertTrue(any("preview-only" in d for d in checks["preview_exclusions"]["details"]))
        self.assertFalse(checks["assessment_scope_evidence"]["passed"])

        # Session/event/state reconciliation detects orphan history evidence.
        with quiet():
            self.study.save_progress()  # no-op reload
        # Manipulate progress through a direct tx to append an orphan session history record.
        store = StudyStore(self.root)
        with store.transaction("tamper") as tx:
            progress = tx.get_progress()
            entry = progress["subtopics"][TARGET]
            entry["history"].append({
                "session_id": session["id"], "timestamp": iso(now_utc()),
                "score": 2.0, "kind": "recall", "hints": 0,
                "context": "formative", "concept": "outcome:db.foundations.purpose:interview_ready",
                "concepts": ["outcome:db.foundations.purpose:interview_ready"],
                "independence": "independent", "unseen_scenario": None,
                "follow_up": "not_assessed", "answer_summary": "orphan",
                "evidence_id": "evi-orphan", "teaching_session_id": session["id"],
                "teaching_timestamp": iso(now_utc()), "teaching_source": "current_session",
                "delayed": False, "retention_credit": False, "prepared_eligible": False,
            })
            tx.save_progress(progress)
        checks = {check["id"]: check for check in self.study.verify_session()["automated_checks"]}
        self.assertFalse(checks["session_event_state_reconciliation"]["passed"])
        self.assertTrue(any("evi-orphan" in d for d in checks["session_event_state_reconciliation"]["details"]))

    def test_reviewer_file_packet_cli_idempotency_and_knowledge_pack_sources(self):
        session = self.start_learn()
        self.study.note(TARGET, "Pack-sourced note", sources=["POSTGRES-TUTORIAL"])
        self.study.assess(TARGET, 2, "Check", "answer", "recall", 0, None)
        # Valid optional knowledge pack references registered sources and
        # validates claims through the capability interface.
        pack_path = self.root / "knowledge_packs" / f"{TARGET}.json"
        pack_path.parent.mkdir(parents=True, exist_ok=True)
        valid_pack = {
            "schema_version": 1,
            "target": TARGET,
            "core_concepts": [{"id": "pack:dbms", "statement": "DBMS responsibilities"}],
            "deferred_concepts": [],
            "sources": [{"id": "POSTGRES-TUTORIAL"}],
            "claims": [{
                "claim_id": "claim-dbms",
                "statement": "PostgreSQL documents relational concepts and transactions.",
                "claim_type": "technical_semantics",
                "source_ids": ["POSTGRES-TUTORIAL"],
                "scope": {"subject": "db"},
            }],
            "misconceptions": [],
            "assessment_prompts": [],
            "visuals": [],
        }
        write_json(pack_path, valid_pack)
        pack_record = self.study.preflight(TARGET)
        self.assertEqual(pack_record["knowledge_pack"]["status"], "available")
        self.assertTrue(pack_record["knowledge_pack"]["claim_validation"]["valid"])
        self.study.glossary_add(
            "db", "PackTerm", "A definition sourced from the pack.", "must-know",
            TARGET, ["POSTGRES-TUTORIAL"],
        )
        pending = self.study.verify_session()
        checks = {check["id"]: check for check in pending["automated_checks"]}
        self.assertTrue(checks["provenance_sources"]["passed"], checks["provenance_sources"])
        # Source-ID existence in an unregistered pack never approves a claim.
        write_json(pack_path, {
            "schema_version": 1, "target": TARGET,
            "core_concepts": [], "deferred_concepts": [],
            "sources": [{"id": "PACK-CUSTOM"}],
            "claims": [{
                "claim_id": "bad-pack-claim", "claim_type": "technical_semantics",
                "source_ids": ["PACK-CUSTOM"], "scope": {"subject": "db"},
            }],
            "misconceptions": [], "assessment_prompts": [], "visuals": [],
        })
        invalid_pack = self.study.preflight(TARGET)
        self.assertEqual(invalid_pack["knowledge_pack"]["status"], "invalid")
        self.assertIn("PACK-CUSTOM", invalid_pack["knowledge_pack"]["error"])
        self.assertFalse(invalid_pack["knowledge_pack"]["claim_validation"]["valid"])
        # Invalidating the pack shape falls back cleanly without approving new sources.
        write_json(pack_path, {"schema_version": 2, "target": TARGET})
        invalid_shape = self.study.preflight(TARGET)
        self.assertEqual(invalid_shape["knowledge_pack"]["status"], "invalid")
        write_json(pack_path, valid_pack)

        # CLI packet and result file workflow.
        packet_path = self.root / "review-packet.json"
        code, out, err = self.run_cli(
            "verify_session", "--json", "--packet", str(packet_path),
            "--request-id", "verify-cli-1",
        )
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertEqual(payload["status"], "pending_review")
        packet = json.loads(packet_path.read_text(encoding="utf-8"))
        self.assertEqual(packet["session"]["id"], session["id"])
        self.assertIn(TARGET, packet["curriculum_outcomes"])
        self.assertIn("POSTGRES-TUTORIAL", packet["sources"])
        self.assertEqual(packet["reviewer_contract"]["schema_version"], 1)
        self.assertEqual(len(packet["content_items"]), 2)
        # Replay same request id does not create a new verification run/event.
        runs_before = len(self.study.verification_history(session["id"]))
        events_before = len(self.study.activity())
        code, out2, err = self.run_cli(
            "verify_session", "--json", "--request-id", "verify-cli-1",
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out2)["verification_id"], payload["verification_id"])
        self.assertEqual(len(self.study.verification_history(session["id"])), runs_before)
        self.assertEqual(len(self.study.activity()), events_before)

        result_file = self.root / "review-result.json"
        write_json(result_file, review_result(
            session, reviewer="cli-reviewer", started_at=iso(now_utc() - timedelta(minutes=2)),
            completed_at=iso(now_utc()), findings=[finding(
                "fnd-cli-1", "low", "open", "Optional wording suggestion", ["note:doc"],
            )],
        ))
        code, out, err = self.run_cli(
            "verify-session", "--reviewer-file", str(result_file.name), "--json",
            "--request-id", "verify-cli-2",
        )
        self.assertEqual(code, 0, err)
        verified = json.loads(out)
        self.assertEqual(verified["status"], "verified")
        self.assertTrue(verified["verified"])
        self.assertEqual(verified["reviewer_identity"], "cli-reviewer")
        self.assertEqual(verified["review_started_at"], result_file and json.loads(result_file.read_text())["started_at"])
        # Invalid result file fails cleanly without state changes.
        bad_file = self.root / "bad-result.json"
        bad_file.write_text("{\"schema_version\": 1, \"session_id\": \"wrong\"}", encoding="utf-8")
        version_before = StudyStore(self.root).state_version()
        code, _out, err = self.run_cli("verify-session", "--reviewer-file", str(bad_file.name))
        self.assertEqual(code, 2)
        self.assertIn("session_id", err)
        self.assertEqual(StudyStore(self.root).state_version(), version_before)
        # CLI missing --reviewer file returns error.
        code, _out, err = self.run_cli("verify-session", "--reviewer-file", "missing.json")
        self.assertEqual(code, 2)
        self.assertIn("does not exist", err)

        # CLI finish succeeds now.
        code, out, err = self.run_cli("finish", "--summary", "CLI verified finish")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["verification"]["status"], "verified")
        self.assertEqual(Study(self.root).validate(), [])

    def test_finish_content_change_invalidation_failure_injection_and_interrupted_safety(self):
        session = self.start_learn()
        self.study.note(TARGET, "First note")
        self.study.assess(TARGET, 2, "Check", "answer", "recall", 0, None)
        verified = self.verify_current()
        self.assertTrue(verified["verified"])
        # Adding content after verification invalidates finish until re-verified.
        self.study.note(TARGET, "Second note added after review")
        store = StudyStore(self.root)
        version_before = store.state_version()
        events_before = len(store.list_events())
        with self.assertRaises(ValueError) as error:
            self.study.finish("Changed after verify")
        self.assertIn("changed after verification", str(error.exception))
        self.assertEqual(store.state_version(), version_before)
        self.assertEqual(len(store.list_events()), events_before)
        self.assertEqual(Study(self.root).current_session()["status"], "active")
        self.verify_current()
        # Failure injection during finish rolls back session/progress/events atomically.
        self.study.save_progress()
        session_before = store.get_session(session["id"])
        progress_before = json.dumps(store.get_progress(), sort_keys=True)
        events_before = len(store.list_events())
        tx_before = len(store.list_transactions(1000))
        version_before = store.state_version()
        conn = sqlite3.connect(self.root / "state/study.db")
        conn.execute(
            "CREATE TRIGGER fail_finish BEFORE INSERT ON events "
            "WHEN NEW.type = 'session_finish' "
            "BEGIN SELECT RAISE(ABORT, 'injected finish failure'); END"
        )
        conn.commit()
        conn.close()
        failing = Study(self.root)
        with self.assertRaises(sqlite3.IntegrityError):
            failing.finish("Should roll back")
        conn = sqlite3.connect(self.root / "state/study.db")
        conn.execute("DROP TRIGGER fail_finish")
        conn.commit()
        conn.close()
        after = Study(self.root)
        self.assertEqual(after.store.state_version(), version_before)
        self.assertEqual(len(after.store.list_events()), events_before)
        self.assertEqual(len(after.store.list_transactions(1000)), tx_before)
        self.assertEqual(json.dumps(after.store.get_progress(), sort_keys=True), progress_before)
        self.assertEqual(after.store.get_session(session["id"])["status"], "active")
        self.assertEqual(after.store.get_session(session["id"])["summary"], None)
        self.assertEqual(after.current_session()["id"], session["id"])
        finished = after.finish("Closed after rollback")
        self.assertEqual(finished["status"], "finished")
        self.assertEqual(finished["verification"]["status"], "verified")
        self.assertEqual(Study(self.root).validate(), [])

        # Interrupted finish is always safe without verification and leaves drafts quarantined.
        self.study.preflight(NEXT)
        # Satisfy prerequisite for NEXT so preflight is ready rather than blocked.
        entry = self.study.progress["subtopics"][TARGET]
        entry.update({
            "mastery": 2.0, "assessments": 1, "last_score": 2.0,
            "last_assessed_at": iso(now_utc()), "next_review_at": iso(now_utc()),
        })
        self.study.save_progress()
        self.study.preflight(NEXT)
        interrupted = self.study.start("learn", [NEXT])
        self.study.note(NEXT, "Draft note before interruption")
        card = self.study.flashcard(NEXT, "Draft card?", "Draft answer.")
        result = self.study.finish("Interrupted safely", interrupted=True)
        self.assertEqual(result["status"], "interrupted")
        self.assertEqual(result["verification"]["status"], "skipped_interrupted")
        self.assertFalse(result["verification"]["verified"])
        self.assertEqual({item["status"] for item in self.study.content_list(session_id=interrupted["id"])}, {"draft"})
        self.assertEqual(self.study.verification_history(interrupted["id"]), [])
        self.assertNotIn(card["id"], (self.root / "artifacts/flashcards-data.js").read_text())
        self.assertEqual(self.study.due_cards(True), [])
        with self.assertRaises(ValueError):
            self.study.finish("no session", interrupted=True, override=True, override_reason="x", maintainer="y")
        self.assertEqual(Study(self.root).validate(), [])

    def test_legacy_content_migration_quarantines_all_read_paths_and_explicit_approval(self):
        legacy_root = Path(tempfile.mkdtemp(dir=self.temporary.name))
        for name in ("curriculum.json", "policy.json", "resources.md"):
            shutil.copy(PROJECT / name, legacy_root / name)
        (legacy_root / "artifacts/library").mkdir(parents=True)
        shutil.copy(
            PROJECT / "artifacts/library/manifest.json",
            legacy_root / "artifacts/library/manifest.json",
        )
        (legacy_root / "state").mkdir()
        entry = blank_progress()
        entry.update({
            "mastery": 2.0, "assessments": 1, "study_sessions": 1,
            "last_studied_at": "2026-01-02T03:30:00Z",
            "last_assessed_at": "2026-01-02T03:20:00Z", "last_score": 2.0,
            "next_review_at": "2026-01-09T03:20:00Z",
            "history": [{
                "session_id": "legacy-session", "timestamp": "2026-01-02T03:20:00Z",
                "score": 2.0, "kind": "recall", "hints": 0,
            }],
        })
        write_json(legacy_root / "state/progress.json", {
            "schema_version": 1, "subtopics": {TARGET: entry}, "milestones": {},
        })
        write_json(legacy_root / "state/current_session.json", {"active": None})
        write_json(legacy_root / "state/flashcards.json", {"schema_version": 1, "cards": [{
            "id": "card-legacy-1", "target": TARGET, "front": "Legacy front?",
            "back": "Legacy back.", "created_at": "2026-01-02T03:00:00Z",
            "due_at": "2026-01-02T03:00:00Z", "interval_days": 0, "streak": 0,
        }]})
        write_json(legacy_root / "glossary/db.json", {
            "schema_version": 1, "subject": "db", "terms": [{
                "term": "LegacyTerm", "aliases": [], "definition": "A legacy definition.",
                "tier": "must-know", "avoid": [],
                "source_ids": ["POSTGRES-TUTORIAL"],
                "introduced_in": {
                    "subtopic": TARGET, "session_id": "legacy-session",
                    "timestamp": "2026-01-02T03:05:00Z",
                },
                "used_in": [TARGET], "card_id": "card-legacy-1",
            }],
        })
        notes_path = legacy_root / "notes/db/db.foundations" / f"{TARGET}.md"
        notes_path.parent.mkdir(parents=True)
        notes_path.write_text(
            "# Legacy note\n\nSources: POSTGRES-TUTORIAL\n\n## 2026-01-02T03:04:00Z\n\n"
            "Legacy durable claim.\n\n_Session: legacy-session_\n",
            encoding="utf-8",
        )
        artifact_path = legacy_root / "artifacts/lessons/db/legacy.html"
        artifact_path.parent.mkdir(parents=True)
        artifact_path.write_text("<html><body>Legacy artifact</body></html>", encoding="utf-8")
        events = [
            {
                "event_id": "evt-start-legacy", "timestamp": "2026-01-02T03:00:00Z",
                "type": "session_start", "message": "learn started", "session_id": "legacy-session",
                "mode": "learn", "targets": [TARGET], "subjects": ["db"], "data": {},
            },
            {
                "event_id": "evt-note-legacy", "timestamp": "2026-01-02T03:04:00Z",
                "type": "note", "message": "Legacy durable claim.", "session_id": "legacy-session",
                "mode": "learn", "targets": [TARGET], "subjects": ["db"],
                "data": {"note_path": f"notes/db/db.foundations/{TARGET}.md"},
            },
            {
                "event_id": "evt-card-legacy", "timestamp": "2026-01-02T03:06:00Z",
                "type": "flashcard", "message": "Legacy front?", "session_id": "legacy-session",
                "mode": "learn", "targets": [TARGET], "subjects": ["db"],
                "data": {"card_id": "card-legacy-1"},
            },
            {
                "event_id": "evt-artifact-legacy", "timestamp": "2026-01-02T03:07:00Z",
                "type": "artifact", "message": "Created legacy artifact", "session_id": "legacy-session",
                "mode": "learn", "targets": [TARGET], "subjects": ["db"],
                "data": {"path": "artifacts/lessons/db/legacy.html", "evidence": False},
            },
            {
                "event_id": "evt-assessment-legacy", "timestamp": "2026-01-02T03:20:00Z",
                "type": "assessment", "message": "Legacy question", "session_id": "legacy-session",
                "mode": "learn", "targets": [TARGET], "subjects": ["db"],
                "data": {"score": 2.0, "answer_summary": "ok", "kind": "recall", "hints": 0},
            },
        ]
        session_record = {
            "schema_version": 1, "id": "legacy-session",
            "path": "sessions/2026/01/legacy-session.json",
            "mode": "learn", "owner": "learn", "targets": [TARGET], "status": "finished",
            "started_at": "2026-01-02T03:00:00Z", "ended_at": "2026-01-02T03:30:00Z",
            "closed_at": "2026-01-02T03:30:00Z", "active_seconds": 1800,
            "wall_seconds": 1800,
            "segments": [{"started_at": "2026-01-02T03:00:00Z", "ended_at": "2026-01-02T03:30:00Z"}],
            "events": events, "summary": "Legacy lesson",
        }
        (legacy_root / "state/activity.jsonl").write_text(
            "".join(json.dumps(event) + "\n" for event in events), encoding="utf-8"
        )
        write_json(legacy_root / session_record["path"], session_record)
        history_before = json.loads(json.dumps(entry["history"]))
        report = migrate_root(legacy_root)
        self.assertEqual(report["schema_version"], 6)
        self.assertTrue(report["parity"]["ok"], report["parity"]["differences"])
        self.assertEqual(report["inserted"]["content_items"], 4)
        store = StudyStore(legacy_root)
        legacy_items = {item["content_id"]: item for item in store.list_content_items()}
        self.assertEqual({
            "card:card-legacy-1", "glossary:db:legacyterm",
            "note:evt-note-legacy", "artifact:artifacts/lessons/db/legacy.html",
        }, set(legacy_items))
        self.assertTrue(all(item["status"] == "quarantined" and item["legacy"] for item in legacy_items.values()))
        self.assertEqual(store.get_progress()["subtopics"][TARGET]["history"], history_before)
        legacy_study = Study(legacy_root)
        with quiet():
            legacy_study.generate_dashboard()
            legacy_study.generate_flashcards_data()
        self.assertEqual(legacy_study.glossary_list("db"), [])
        self.assertEqual(legacy_study.glossary_show("db", ["LegacyTerm"])["entries"], [])
        self.assertEqual(legacy_study.glossary_search("db", ["legacy"])["entries"], [])
        self.assertEqual(legacy_study.due_cards(True), [])
        self.assertEqual(legacy_study.trusted_notes(TARGET), [])
        self.assertNotIn("card-legacy-1", (legacy_root / "artifacts/flashcards-data.js").read_text())
        page = (legacy_root / "artifacts/glossaries/db.html").read_text(encoding="utf-8")
        self.assertNotIn("LegacyTerm", page)
        dashboard = legacy_study.dashboard_payload()
        self.assertIsNone(next(item for item in dashboard["subtopics"] if item["id"] == TARGET)["note_path"])
        self.assertEqual(dashboard["artifacts"], [])
        self.assertEqual(dashboard["content_status_counts"].get("quarantined"), len(legacy_items))
        self.assertEqual(legacy_study.validate(), [])
        with quiet():
            preflight_before = legacy_study.preflight(TARGET)
        self.assertFalse(preflight_before["previous_context"]["notes_exists"])
        self.assertEqual(preflight_before["glossary"]["count"], 0)
        # Explicit legacy migration is idempotent and does not create events/transactions.
        version_before = store.state_version()
        events_before = len(store.list_events())
        migrated = legacy_study.content_migrate_legacy()
        self.assertEqual(migrated["migrated"], 0)
        self.assertEqual(store.state_version(), version_before)
        self.assertEqual(len(store.list_events()), events_before)
        # CLI content commands approve legacy content explicitly with reviewer/reason.
        out_buf, err_buf = io.StringIO(), io.StringIO()
        with redirect_stdout(out_buf), redirect_stderr(err_buf):
            code = main(["content", "list", "--status", "quarantined", "--json"], legacy_root)
        self.assertEqual(code, 0, err_buf.getvalue())
        listed = json.loads(out_buf.getvalue())
        self.assertTrue(all(item["status"] == "quarantined" for item in listed))
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as err_buf:
            code = main([
                "content", "set-status", "--id", "card:card-legacy-1", "--status", "approved",
                "--reviewer", "legacy-reviewer", "--reason", "Checked legacy card",
            ], legacy_root)
        self.assertEqual(code, 0, err_buf.getvalue())
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as err_buf:
            code = main([
                "content", "set-status", "--id", "glossary:db:legacyterm", "--status", "approved",
                "--reviewer", "legacy-reviewer", "--reason", "Checked legacy term",
            ], legacy_root)
        self.assertEqual(code, 0, err_buf.getvalue())
        self.assertEqual(len(legacy_study.due_cards(True)), 1)
        self.assertEqual(legacy_study.glossary_list("db"), ["LegacyTerm"])
        self.assertIn("card-legacy-1", (legacy_root / "artifacts/flashcards-data.js").read_text())
        self.assertIn("LegacyTerm", (legacy_root / "artifacts/glossaries/db.html").read_text())
        # Quarantining an approved item hides it again.
        legacy_study.content_set_status(
            "card:card-legacy-1", "quarantined", "legacy-reviewer", "Reopened issue"
        )
        self.assertEqual(legacy_study.due_cards(True), [])
        # Approve note/artifact too, proving trusted views refresh.
        legacy_study.content_set_status(
            "note:evt-note-legacy", "approved", "legacy-reviewer", "Checked note"
        )
        legacy_study.content_set_status(
            "artifact:artifacts/lessons/db/legacy.html", "approved",
            "legacy-reviewer", "Checked artifact with passing manual test",
        )
        self.assertEqual(len(legacy_study.trusted_notes(TARGET)), 1)
        self.assertEqual(len(legacy_study.trusted_artifacts()), 1)
        self.assertEqual(legacy_study.validate(), [])
        self.assertTrue(parity_report(legacy_root)["ok"])
        check = verify_root(legacy_root)
        self.assertTrue(check["parity"]["ok"], check["parity"]["differences"])
        self.assertTrue(check["read_only"])

    def test_correction_propagation_stale_exclusion_views_and_preserved_history(self):
        session = self.start_learn()
        self.study.note(TARGET, "Correct DBMS note to invalidate.")
        card = self.study.flashcard(TARGET, "DBMS question?", "DBMS answer.")
        self.study.glossary_add(
            "db", "DBMS", "A database management system definition.", "must-know", TARGET,
            ["POSTGRES-TUTORIAL"], card_id=card["id"],
        )
        self.make_artifact()
        self.study.assess(TARGET, 3, "Formative check", "Good answer", "recall", 0, None)
        self.verify_current()
        self.study.finish("Initial approved lesson")
        # Second session records interview evidence too.
        self.study.start("interview", [TARGET])
        self.study.assess(
            TARGET, 4, "Interview check", "Strong answer", "application", 0, None,
            context="interview", unseen_scenario=True, follow_up="handled",
        )
        self.verify_current()
        self.study.finish("Approved interview")
        store = StudyStore(self.root)
        sessions_before = {
            item["id"]: json.loads(json.dumps(item)) for item in store.list_sessions()
        }
        history_before = json.loads(json.dumps(store.get_progress()["subtopics"][TARGET]["history"]))
        events_before = store.list_events()
        assessment_events_before = [
            event for event in events_before if event["type"] == "assessment"
        ]
        self.assertEqual(len(history_before), 2)
        original_pairs = [(item["score"], item["timestamp"], item["session_id"]) for item in history_before]
        before_review = store.get_progress()["subtopics"][TARGET]["next_review_at"]

        # Correction fan-out by target identifies all durable content and assessments.
        correction = self.study.correction(
            "DBMS definition corrected after later technical review",
            targets=[TARGET], actor="maintainer:a.anand", request_id="corr-req-1",
        )
        self.assertTrue(correction["correction_id"].startswith("cor-"))
        self.assertEqual(correction["actor"], "maintainer:a.anand")
        self.assertEqual(correction["affected_targets"], [TARGET])
        content_by_id = {item["content_id"]: item for item in correction["affected_content"]}
        self.assertIn(f"card:{card['id']}", content_by_id)
        self.assertIn("glossary:db:dbms", content_by_id)
        self.assertTrue(any(key.startswith("note:") for key in content_by_id))
        self.assertIn("artifact:artifacts/lessons/db/example.html", content_by_id)
        self.assertTrue(all(item["new_status"] == "stale" for item in correction["affected_content"]))
        self.assertEqual(len(correction["affected_assessments"]), 2)
        self.assertTrue(all(item["stale"] for item in correction["affected_assessments"]))
        self.assertEqual(len(correction["affected_sessions"]), 2)
        self.assertEqual(correction["summary"]["stale_content_count"], 4)
        self.assertEqual(correction["summary"]["stale_assessment_count"], 2)
        self.assertTrue(correction["summary"]["preserved_sessions"])
        self.assertTrue(correction["summary"]["preserved_original_history"])
        schedule = correction["review_schedule"][0]
        self.assertEqual(schedule["subtopic_id"], TARGET)
        self.assertTrue(schedule["after"]["flagged_for_reevaluation"])
        self.assertEqual(schedule["after"]["stale_evidence_count"], 2)
        self.assertNotEqual(schedule["after"]["next_review_at"], before_review)
        self.assertEqual(schedule["after"]["recall_streak"], 0)
        # All dependent content is stale and absent from trusted/revision views.
        self.assertEqual({item["status"] for item in self.study.content_list()}, {"stale"})
        self.assertEqual(self.study.due_cards(True), [])
        self.assertEqual(self.study.glossary_list("db"), [])
        self.assertEqual(self.study.glossary_show("db", ["DBMS"])["entries"], [])
        self.assertEqual(self.study.glossary_search("db", ["definition"])["entries"], [])
        self.assertEqual(self.study.trusted_notes(TARGET), [])
        self.assertEqual(self.study.trusted_artifacts(), [])
        self.assertNotIn(card["id"], (self.root / "artifacts/flashcards-data.js").read_text())
        self.assertNotIn("DBMS", (self.root / "artifacts/glossaries/db.html").read_text())
        dashboard_text = (self.root / "artifacts/dashboard-data.js").read_text(encoding="utf-8")
        dashboard_payload = json.loads(dashboard_text.split(" = ", 1)[1].rstrip(";\n"))
        self.assertEqual(dashboard_payload["artifacts"], [])
        refreshed = self.study.preflight(TARGET)
        self.assertFalse(refreshed["previous_context"]["notes_exists"])
        self.assertEqual(refreshed["glossary"]["count"], 0)
        # Review scheduling repaired and suggestions push immediate re-evaluation.
        entry = store.get_progress()["subtopics"][TARGET]
        self.assertTrue(entry["flagged_for_reevaluation"])
        self.assertEqual(entry["stale_evidence_count"], 2)
        self.assertEqual(entry["last_correction_id"], correction["correction_id"])
        self.assertLessEqual(
            datetime.fromisoformat(entry["next_review_at"].replace("Z", "+00:00")),
            now_utc() + timedelta(minutes=1),
        )
        suggestions = self.study.suggestions()
        target_suggestion = next(item for item in suggestions if item["target"] == TARGET)
        self.assertEqual(target_suggestion["action"], "INTERVIEW")
        self.assertIn("marked stale by a correction", target_suggestion["reason"])
        # Original session records and assessment history values are preserved.
        sessions_after = {item["id"]: json.loads(json.dumps(item)) for item in store.list_sessions()}
        self.assertEqual(sessions_after, sessions_before)
        history_after = store.get_progress()["subtopics"][TARGET]["history"]
        self.assertEqual(
            [(item["score"], item["timestamp"], item["session_id"]) for item in history_after],
            original_pairs,
        )
        for item in history_after:
            self.assertTrue(item["stale"])
            self.assertEqual(item["stale_by_correction"], correction["correction_id"])
            self.assertTrue(item["needs_reevaluation"])
            self.assertEqual(item["stale_reason"], "DBMS definition corrected after later technical review")
        assessment_events_after = [
            event for event in store.list_events() if event["type"] == "assessment"
        ]
        self.assertEqual(assessment_events_after, assessment_events_before)
        stored_correction = store.list_corrections()[-1]
        self.assertEqual(stored_correction["correction_id"], correction["correction_id"])
        self.assertIn("before", stored_correction)
        self.assertEqual(len(stored_correction["before"]["assessments"]), 2)
        correction_events = [event for event in self.study.activity() if event["type"] == "correction"]
        self.assertEqual(len(correction_events), 1)
        self.assertEqual(correction_events[0]["data"]["correction_id"], correction["correction_id"])
        self.assertEqual(self.study.validate(), [])
        # Idempotent replay returns same correction and causes no duplicate writes.
        version_after = store.state_version()
        events_after = len(store.list_events())
        replay = Study(self.root).correction(
            "DBMS definition corrected after later technical review",
            targets=[TARGET], actor="maintainer:a.anand", request_id="corr-req-1",
        )
        self.assertEqual(replay["correction_id"], correction["correction_id"])
        self.assertEqual(store.state_version(), version_after)
        self.assertEqual(len(store.list_events()), events_after)
        self.assertEqual(len(store.list_corrections()), 1)
        self.assertEqual(Study(self.root).validate(), [])

    def test_correction_selectors_validation_linked_dependencies_and_closed_review(self):
        session = self.start_learn()
        card = self.study.flashcard(TARGET, "Linked card?", "Linked answer.")
        term = self.study.glossary_add(
            "db", "Database", "Shared structured data store.", "must-know", TARGET,
            ["POSTGRES-TUTORIAL"], card_id=card["id"],
        )
        self.study.note(TARGET, "Other note.")
        self.study.assess(TARGET, 3, "Check", "answer", "recall", 0, None)
        self.approve_and_finish("Approved for closed review")
        # Later independent review invalidates technical material after closure.
        closed_session = self.study.find_session(session["id"])
        rejected = self.study.verify_session(
            reviewer_result=review_result(
                closed_session, decision="reject", reviewer="later-reviewer",
                findings=[finding(
                    "fnd-later-1", "high", "open", "Definition is technically wrong",
                    ["glossary:db:database"],
                    created_at=iso(now_utc()),
                )],
            ),
            session_id=closed_session["id"],
        )
        self.assertEqual(rejected["status"], "rejected")
        self.assertFalse(rejected["verified"])
        quarantined = self.study.content_show("glossary:db:database")
        self.assertEqual(quarantined["status"], "quarantined")
        self.assertEqual(
            self.study.find_session(session["id"]),
            {**closed_session, "events": closed_session["events"], "verification": closed_session.get("verification")},
        )  # closed session record preserved; verification stored separately in audit tables
        self.assertEqual(self.study.find_session(session["id"])["status"], "finished")

        # Validation of correction arguments is atomic.
        store = StudyStore(self.root)
        version_before = store.state_version()
        for kwargs in (
            {"reason": " "},
            {"reason": "missing selector"},
            {"reason": "unknown content", "content_ids": ["note:nope"]},
            {"reason": "unknown target", "targets": ["db.nope.missing"]},
            {"reason": "unknown path", "paths": ["notes/nope.md"]},
            {"reason": "unknown term", "terms": ["db:NoSuchTerm"]},
            {"reason": "unknown evidence", "evidence_ids": ["evi-nope"]},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    self.study.correction(**kwargs)
        self.assertEqual(store.state_version(), version_before)
        self.assertEqual(store.list_corrections(), [])

        # Correct a glossary term by subject:term; linked card is also identified.
        correction = self.study.correction(
            "Database term definition corrected", terms=["db:database"], actor="maintainer:b",
        )
        content_ids = {item["content_id"] for item in correction["affected_content"]}
        self.assertIn("glossary:db:database", content_ids)
        self.assertIn(f"card:{card['id']}", content_ids)
        self.assertEqual(self.study.content_show("glossary:db:database")["status"], "stale")
        self.assertEqual(self.study.content_show(f"card:{card['id']}")["status"], "stale")
        # Content-id correction for the note leaves unrelated targets only marked by target fan-out.
        note_id = next(
            item["content_id"] for item in self.study.content_list(content_type="note")
        )
        second = self.study.correction("Note correction", content_ids=[note_id], actor="maintainer:b")
        self.assertIn(note_id, second["stale_content_ids"])
        self.assertEqual(self.study.content_show(note_id)["status"], "stale")
        # Target correction of another target keeps previous correction records intact.
        self.assertEqual(len(store.list_corrections()), 2)
        self.assertEqual(store.get_session(session["id"])["status"], "finished")
        self.assertEqual(Study(self.root).validate(), [])

    def test_validate_detects_tampered_content_verification_findings_and_override(self):
        session = self.start_learn()
        self.study.note(TARGET, "Validation note.")
        self.study.flashcard(TARGET, "Validation card?", "Answer.")
        self.study.assess(TARGET, 2, "Check", "answer", "recall", 0, None)
        self.verify_current()
        self.study.finish("Validated session")
        self.assertEqual(Study(self.root).validate(), [])
        db_path = self.root / "state/study.db"
        conn = sqlite3.connect(db_path)
        conn.execute(
            "UPDATE content_items SET review_identity = NULL WHERE status = 'approved'"
        )
        conn.commit()
        conn.close()
        errors = "\n".join(Study(self.root).validate())
        self.assertIn("approved content requires review identity", errors)
        conn = sqlite3.connect(db_path)
        conn.execute(
            "UPDATE content_items SET review_identity = 'tampered' WHERE status = 'approved'"
        )
        conn.execute(
            "UPDATE verification_findings SET severity = 'critical' WHERE 0"
        )
        conn.commit()
        conn.close()
        # Add tampered finding and override run directly; restore others first.
        conn = sqlite3.connect(db_path)
        conn.execute(
            "INSERT INTO verification_findings(finding_id, session_id, verification_id, severity, status, "
            "summary, detail, affected_artifacts_json, reviewer_identity, created_at, updated_at, data) "
            "VALUES ('fnd-tamper', ?, NULL, 'critical', 'open', 'bad', '', '[]', 'r', "
            "'2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z', '{}')",
            (session["id"],),
        )
        conn.execute(
            "UPDATE verification_runs SET override = 1, verified = 1, override_reason = NULL, "
            "override_maintainer = NULL WHERE verification_id = ?",
            (self.study.verification_history(session["id"])[-1]["verification_id"],),
        )
        conn.commit()
        conn.close()
        errors = "\n".join(Study(self.root).validate())
        self.assertIn("invalid severity", errors)
        self.assertIn("override missing audit fields", errors)
        self.assertIn("override must not mark content verified", errors)

    def test_review_skill_docs_cli_help_and_schema_parity(self):
        parser = build_parser()
        help_text = parser.format_help()
        for command in ("verify-session", "content", "misconception", "correction", "notes", "finish"):
            self.assertIn(command, help_text)
        agents = (PROJECT / "AGENTS.md").read_text(encoding="utf-8")
        for token in (
            "| `verify-session` |", "| `content list` |", "| `content show` |",
            "| `content set-status` |", "| `content migrate-legacy` |",
            "| `notes` |", "| `misconception` |", "| `correction` |",
            "--override", "--override-reason", "--maintainer",
            "--reviewer-file", "--packet", "--test-status", "--test-evidence-file",
            "v5", "quarantine", "correction",
        ):
            self.assertIn(token, agents, token)
        storage = (PROJECT / "STORAGE.md").read_text(encoding="utf-8")
        for token in (
            "`v5`", "content_items", "verification_runs", "verification_findings",
            "corrections", "misconceptions", "quarantined", "correction",
        ):
            self.assertIn(token, storage, token)
        skill = (PROJECT / ".agents/skills/verify-session/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("name: verify-session", skill)
        self.assertIn("read-only", skill.lower())
        self.assertIn("reviewer", skill.lower())
        self.assertIn("fresh", skill.lower())
        adapter = (PROJECT / ".claude/skills/verify-session/SKILL.md").read_text(encoding="utf-8")
        self.assertIn(".agents/skills/verify-session/SKILL.md", adapter)
        for name in ("learn", "revise", "interview", "coach"):
            text = (PROJECT / f".agents/skills/{name}/SKILL.md").read_text(encoding="utf-8")
            self.assertIn("verify-session", text, name)
        protocol = (PROJECT / "workflows/session-protocol.md").read_text(encoding="utf-8")
        self.assertIn("verify-session", protocol)
        self.assertIn("--reviewer-file", protocol)
        rulebook = (PROJECT / "RULEBOOK.md").read_text(encoding="utf-8")
        self.assertIn("quarantine", rulebook.lower())
        self.assertIn("correction", rulebook.lower())
        contract = (PROJECT / "workflows/reviewer-contract.md").read_text(encoding="utf-8")
        self.assertIn("schema_version", contract)
        self.assertIn("affected_artifacts", contract)
        policy = json.loads((PROJECT / "policy.json").read_text(encoding="utf-8"))
        self.assertIn("verification", policy)
        self.assertEqual(policy["verification"]["blocking_severities"], ["high"])
        self.assertEqual(policy["verification"]["legacy_content_default_status"], "quarantined")
        self.assertIn("verify-session", (PROJECT / "README.md").read_text(encoding="utf-8"))
        self.assertIn("verify-session", (PROJECT / "GUIDE.md").read_text(encoding="utf-8"))
        self.assertIn("verify-session", (PROJECT / "COMPATIBILITY.md").read_text(encoding="utf-8"))
        # CLI help for new commands works and existing validation passes.
        with self.assertRaises(SystemExit) as exited:
            self.run_cli("verify-session", "--help")
        self.assertEqual(exited.exception.code, 0)
        self.assertEqual(self.study.validate(), [])

    def test_manual_stale_transition_rejected_without_state_change(self):
        self.start_learn()
        self.study.note(TARGET, "Status transition note.")
        content = self.study.content_list(content_type="note")[0]
        store = StudyStore(self.root)
        version_before = store.state_version()
        events_before = len(store.list_events())
        with self.assertRaises(ValueError) as error:
            self.study.content_set_status(
                content["content_id"], "stale", "reviewer", "manual stale attempt"
            )
        self.assertIn("correction", str(error.exception))
        self.assertEqual(store.state_version(), version_before)
        self.assertEqual(len(store.list_events()), events_before)
        self.assertEqual(self.study.content_show(content["content_id"])["status"], "draft")
        code, _out, err = self.run_cli(
            "content", "set-status", "--id", content["content_id"], "--status", "stale",
            "--reviewer", "reviewer", "--reason", "manual stale attempt",
        )
        self.assertEqual(code, 2)
        self.assertIn("correction", err)
        self.assertEqual(store.state_version(), version_before)
        self.assertEqual(Study(self.root).validate(), [])
        self.assertTrue(parity_report(self.root)["ok"])

    def test_request_id_idempotency_for_content_misconception_and_correction_cli(self):
        session = self.start_learn()
        self.study.note(TARGET, "Idempotent note.")
        content = [item for item in self.study.content_list(content_type="note")][0]
        first = self.study.content_set_status(
            content["content_id"], "approved", "reviewer", "Checked", request_id="content-req-1",
        )
        second = self.study.content_set_status(
            content["content_id"], "approved", "reviewer", "Checked", request_id="content-req-1",
        )
        self.assertEqual(first["content_id"], second["content_id"])
        store = StudyStore(self.root)
        status_events = [event for event in store.list_events() if event["type"] == "content_status"]
        self.assertEqual(len(status_events), 1)

        misconception = self.study.misconception(
            TARGET, "Idempotent misconception", remediation="Fix",
            request_id="mis-req-1",
        )
        again = self.study.misconception(
            TARGET, "Idempotent misconception", remediation="Fix",
            request_id="mis-req-1",
        )
        self.assertEqual(misconception["misconception_id"], again["misconception_id"])
        mis_events = [event for event in store.list_events() if event["type"] == "misconception"]
        self.assertEqual(len(mis_events), 1)

        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main([
                "correction", "--reason", "CLI correction", "--target", TARGET,
                "--actor", "maintainer:cli", "--json", "--request-id", "correction-cli-1",
            ], self.root)
        self.assertEqual(code, 0, err.getvalue())
        payload = json.loads(out.getvalue())
        version_after = store.state_version()
        events_after = len(store.list_events())
        out2, err2 = io.StringIO(), io.StringIO()
        with redirect_stdout(out2), redirect_stderr(err2):
            code2 = main([
                "correction", "--reason", "CLI correction", "--target", TARGET,
                "--actor", "maintainer:cli", "--json", "--request-id", "correction-cli-1",
            ], self.root)
        self.assertEqual((code, code2), (0, 0), (err.getvalue(), err2.getvalue()))
        self.assertEqual(json.loads(out2.getvalue())["correction_id"], payload["correction_id"])
        self.assertEqual(store.state_version(), version_after)
        self.assertEqual(len(store.list_events()), events_after)
        self.assertEqual(len(store.list_corrections()), 1)
        self.assertEqual(Study(self.root).validate(), [])


if __name__ == "__main__":
    unittest.main()
