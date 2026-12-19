"""Project-health event taxonomy, writers, backfill, views, privacy, and immutability."""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from study import (  # noqa: E402
    HEALTH_EVENT_TYPES,
    HEALTH_SCHEMA_VERSION,
    Study,
    StudyStore,
    build_parser,
    iso,
    main,
    now_utc,
    write_json,
)
from study_lib.health import (  # noqa: E402
    HEALTH_EVENT_TYPE_ORDER,
    health_data,
    validate_health_event_schema,
    validate_policy_health,
)
from tests.pack_fixtures import ensure_reviewed_pack  # noqa: E402

PROJECT = Path(__file__).resolve().parent.parent
TARGET = "db.foundations.purpose"
NEXT = "db.foundations.relational"
SOURCE = "POSTGRES-TUTORIAL"


def quiet():
    return contextlib.redirect_stdout(io.StringIO())


def review_payload(study, *, decision="approve", findings=None, reviewer="health-reviewer"):
    session = study.current_session()
    return {
        "schema_version": 1,
        "session_id": session["id"],
        "reviewer": {
            "identity": reviewer,
            "kind": "fresh_read_only_agent",
            "fresh_context": True,
            "model": "health-test-fixture",
        },
        "decision": decision,
        "findings": findings or [],
    }


def high_finding(finding_id="fnd-health-high"):
    return {
        "finding_id": finding_id,
        "severity": "high",
        "summary": "Unsupported claim in artifact",
        "detail": "Replace or quarantine the claim before normal finish.",
        "affected_artifacts": [],
        "status": "open",
    }


def valid_health_payload(event_type):
    links = {}
    event = {
        "event_id": "evt-health-valid",
        "timestamp": iso(now_utc()),
        "type": event_type,
        "message": f"Valid {event_type} health event",
        "session_id": None,
        "mode": "standalone",
        "targets": [TARGET],
        "subjects": ["db"],
        "data": {},
    }
    if event_type == "technical_correction":
        links = {"correction_ids": ["cor-1"], "targets": [TARGET], "content_ids": ["note:1"]}
        extra = {"correction_id": "cor-1", "reason": "Fix scope", "actor": "maintainer"}
    elif event_type == "claim_or_content_rejected":
        links = {"content_ids": ["note:1"], "verification_ids": ["ver-1"]}
        extra = {"reason": "Rejected by reviewer"}
    elif event_type == "prerequisite_repair":
        links = {"sessions": ["ses-1"], "targets": [TARGET]}
        extra = {
            "repair_type": "prerequisite", "prerequisite": NEXT, "target": TARGET,
            "minutes": 2.0, "reason": "primer",
        }
    elif event_type == "learner_overload":
        links = {"sessions": ["ses-1"], "targets": [TARGET]}
        extra = {"concept": "outcome:db", "target": TARGET, "reason": "Too much at once"}
    elif event_type == "scope_preview":
        links = {"sessions": ["ses-1"], "targets": [TARGET], "event_ids": ["evt-assess-1"]}
        extra = {
            "concept": "unattached:preview", "target": TARGET, "preview": True,
            "assessment_event_id": "evt-assess-1",
        }
    elif event_type == "assessment_override":
        links = {"sessions": ["ses-1"], "targets": [TARGET], "verification_ids": ["ver-1"]}
        extra = {
            "maintainer": "maintainer:test", "reason": "Explicit maintainer override",
            "override_intent": "maintainer_override",
        }
    elif event_type == "session_overrun":
        links = {"sessions": ["ses-1"], "targets": [TARGET]}
        extra = {
            "threshold": "hard_limit", "engaged_seconds": 2000, "limit_seconds": 1800,
            "over_seconds": 200, "source": "finish", "violation_key": "hard_limit:final",
        }
    elif event_type == "tool_failure":
        links = {"artifacts": ["artifacts/lessons/db/x.html"], "content_ids": ["artifact:artifacts/lessons/db/x.html"]}
        extra = {"tool": "verify_lesson", "reason": "Browser check failed"}
    elif event_type == "verification_failure":
        links = {"sessions": ["ses-1"], "verification_ids": ["ver-1"]}
        extra = {"verification_id": "ver-1", "verification_status": "failed"}
    status = {
        "technical_correction": "recorded",
        "claim_or_content_rejected": "quarantined",
        "prerequisite_repair": "recorded",
        "learner_overload": "open",
        "scope_preview": "recorded",
        "assessment_override": "recorded",
        "session_overrun": "open",
        "tool_failure": "failed",
        "verification_failure": "failed",
    }[event_type]
    event["data"] = health_data(
        event_type,
        severity="high" if event_type in {"assessment_override", "tool_failure", "verification_failure"} else "medium",
        status=status,
        origin="test",
        dedupe_key=f"{event_type}:test",
        links=links,
        **extra,
    )
    return event


class ProjectHealthTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.study = self.make_study(self.root)
        with quiet():
            ensure_reviewed_pack(self.study, TARGET)
            ensure_reviewed_pack(self.study, NEXT)

    def tearDown(self):
        self.temporary.cleanup()

    def make_study(self, root: Path, policy_mutator=None):
        for name in ("curriculum.json", "policy.json", "resources.md"):
            shutil.copy(PROJECT / name, root / name)
        if policy_mutator is not None:
            policy = json.loads((root / "policy.json").read_text(encoding="utf-8"))
            policy_mutator(policy)
            write_json(root / "policy.json", policy)
        (root / "artifacts/library").mkdir(parents=True, exist_ok=True)
        shutil.copy(PROJECT / "artifacts/library/manifest.json", root / "artifacts/library/manifest.json")
        if (root / "state/study.db").exists():
            return Study(root)
        write_json(root / "state/progress.json", {"subtopics": {}, "milestones": {}})
        write_json(root / "state/current_session.json", {"active": None})
        write_json(root / "state/flashcards.json", {"cards": []})
        (root / "state/activity.jsonl").write_text("", encoding="utf-8")
        study = Study(root)
        with quiet():
            study.sync()
            ensure_reviewed_pack(study, TARGET)
            ensure_reviewed_pack(study, NEXT)
        return study

    def run_cli(self, *args, root=None):
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(list(args), root or self.root)
        return code, out.getvalue(), err.getvalue()

    def start_learn(self, study=None, target=TARGET):
        study = study or self.study
        with quiet():
            study.preflight(target)
            return study.start("learn", [target])

    def payload_from_file(self, root=None):
        root = root or self.root
        text = (root / "artifacts/project-health-data.js").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("window.PROJECT_HEALTH_DATA = "))
        return json.loads(text.split(" = ", 1)[1].rstrip(";\n"))

    def table_dump(self, root=None):
        root = root or self.root
        conn = sqlite3.connect(root / "state/study.db")
        try:
            tables = (
                "progress_state", "progress_subtopics", "progress_history",
                "milestones", "milestone_attempts", "assessment_evidence",
                "flashcards", "glossaries", "glossary_terms",
            )
            return {table: conn.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall() for table in tables}
        finally:
            conn.close()

    # -- 1. taxonomy/schema/validation/legacy compatibility -------------
    def test_event_taxonomy_schema_validation_and_custom_legacy_compatibility(self):
        self.assertEqual(set(HEALTH_EVENT_TYPE_ORDER), HEALTH_EVENT_TYPES)
        for event_type in HEALTH_EVENT_TYPE_ORDER:
            event = valid_health_payload(event_type)
            self.assertEqual(validate_health_event_schema(event), [], event_type)

        # Missing/invalid required fields are rejected for every canonical type.
        mutations = {
            "technical_correction": ["correction_id", "reason", "actor"],
            "claim_or_content_rejected": ["reason"],
            "prerequisite_repair": ["repair_type", "prerequisite", "target", "minutes"],
            "learner_overload": ["concept", "reason", "target"],
            "scope_preview": ["concept", "target", "preview", "assessment_event_id"],
            "assessment_override": ["maintainer", "reason", "override_intent"],
            "session_overrun": ["threshold", "engaged_seconds", "limit_seconds", "source", "violation_key"],
            "tool_failure": ["tool", "reason"],
            "verification_failure": ["verification_id", "verification_status"],
        }
        for event_type, fields in mutations.items():
            for field in fields:
                malformed = valid_health_payload(event_type)
                malformed["data"].pop(field)
                self.assertTrue(validate_health_event_schema(malformed), (event_type, field))
        # Common envelope validation.
        for modify in (
            lambda e: e["data"].update({"severity": "critical"}),
            lambda e: e["data"].update({"status": "bogus"}),
            lambda e: e["data"].pop("dedupe_key"),
            lambda e: e["data"].update({"links": {"unknown": []}}),
            lambda e: e["data"].update({"links": {"sessions": "not-a-list"}}),
            lambda e: e["data"].update({"raw_answer": "secret"}),
            lambda e: e["data"].update({"reason": "x" * 5000}),
            lambda e: e.update({"message": ""}),
        ):
            event = valid_health_payload("tool_failure")
            modify(event)
            self.assertTrue(validate_health_event_schema(event))

        # Malformed canonical events fail atomically on write (API and CLI), including
        # centralized insert validation in a transaction.
        store = StudyStore(self.root)
        events_before = store.list_events()
        version_before = store.state_version()
        with self.assertRaises(Exception):
            self.study.log_activity(None, "tool_failure", "Bad health event", [TARGET], {"schema_version": 1})
        self.assertEqual(store.state_version(), version_before)
        self.assertEqual(store.list_events(), events_before)

        code, out, err = self.run_cli(
            "event", "--type", "tool_failure", "--message", "Bad health event",
            "--standalone", "--json",
        )
        self.assertNotEqual(code, 0)
        payload = json.loads(out)
        self.assertFalse(payload["ok"])
        self.assertIn("health event", payload["error"])
        self.assertEqual(store.list_events(), events_before)

        code, out, err = self.run_cli(
            "health", "record", "--type", "verification_failure",
            "--message", "Missing links", "--standalone", "--data-json", json.dumps({
                "schema_version": 1, "health_event": True, "severity": "high",
                "status": "failed", "origin": "test", "dedupe_key": "bad-1", "links": {},
            }), "--json",
        )
        self.assertNotEqual(code, 0)
        self.assertFalse(json.loads(out)["ok"])
        self.assertEqual(store.list_events(), events_before)

        # Custom event types and historical pacing events without the health envelope remain valid.
        custom = self.study.event("milestone_note", "Custom note", [TARGET], True)
        self.assertEqual(custom["type"], "milestone_note")
        plain = self.study.event("plain", "Plain event", [], True)
        self.assertEqual(plain["type"], "plain")
        legacy_event = {
            "event_id": "evt-legacy-overload",
            "timestamp": iso(now_utc()),
            "type": "learner_overload",
            "message": "Legacy overload event",
            "session_id": None,
            "mode": "standalone",
            "targets": [TARGET],
            "subjects": ["db"],
            "data": {
                "schema_version": 1, "concept": "legacy-concept", "target": TARGET,
                "reason": "legacy overload", "phase": "consolidation",
            },
        }
        self.assertEqual(validate_health_event_schema(legacy_event), [])
        with self.study.store.transaction("legacy-health-test") as tx:
            tx.append_event(legacy_event)
        self.study.health_render()
        self.assertEqual(self.study.validate(), [])
        for event in self.study.activity():
            if event["type"] in HEALTH_EVENT_TYPES:
                self.assertEqual(validate_health_event_schema(event), [], event.get("type"))

        # Link validation catches unknown references on non-backfilled AND
        # backfilled canonical events (sessions/targets/content/etc must exist).
        for event_id, backfilled in (
            ("evt-health-bad-link", False), ("evt-health-bad-backfilled-link", True)
        ):
            bad_link = valid_health_payload("tool_failure")
            bad_link["event_id"] = event_id
            bad_link["data"]["backfilled"] = backfilled
            bad_link["data"]["links"]["sessions"] = ["missing-session"]
            with self.study.store.transaction("bad-link-health-test") as tx:
                tx.append_event(bad_link)
            self.study.health_render()
            errors = self.study.validate()
            self.assertTrue(any("unknown session" in error for error in errors), errors)
            conn = sqlite3.connect(self.root / "state/study.db")
            conn.execute("DELETE FROM events WHERE event_id = ?", (event_id,))
            conn.commit()
            conn.close()
            self.study.health_render()
            self.assertEqual(self.study.validate(), [])
        # Backfilled events tolerate only rollback-absent DB-only audit refs.
        session_id = self.start_learn()["id"]
        self.study.finish("interrupted", interrupted=True)
        backfilled = valid_health_payload("verification_failure")
        backfilled["event_id"] = "evt-health-backfilled-rollback-ref"
        backfilled["session_id"] = None
        backfilled["targets"] = [TARGET]
        backfilled["subjects"] = ["db"]
        backfilled["data"]["backfilled"] = True
        backfilled["data"]["verification_id"] = "ver-rolled-back"
        backfilled["data"]["links"] = {
            "sessions": [session_id],
            "targets": [TARGET],
            "verification_ids": ["ver-rolled-back"],
            "finding_ids": ["fnd-rolled-back"],
            "correction_ids": ["cor-rolled-back"],
        }
        with self.study.store.transaction("backfilled-rollback-link-test") as tx:
            tx.append_event(backfilled)
        self.study.health_render()
        self.assertEqual(self.study.validate(), [])
        conn = sqlite3.connect(self.root / "state/study.db")
        conn.execute("DELETE FROM events WHERE event_id = ?", (backfilled["event_id"],))
        conn.commit()
        conn.close()
        self.study.health_render()
        self.assertEqual(self.study.validate(), [])

        # Validation reports malformed known events already stored (e.g., tampered DB).
        conn = sqlite3.connect(self.root / "state/study.db")
        conn.execute(
            "UPDATE events SET data = ? WHERE event_id = ?",
            (json.dumps({"schema_version": 1, "health_event": True}), legacy_event["event_id"]),
        )
        conn.commit()
        conn.close()
        errors = self.study.validate()
        self.assertTrue(any("health event" in error for error in errors), errors)

    # -- 2. writers, reconciliation, prominent high findings ------------
    def test_correction_verification_override_writers_and_prominent_high_findings(self):
        session = self.start_learn()
        self.study.note(TARGET, "Draft note for correction.", sources=[SOURCE])
        self.study.assess(TARGET, 2, "Check", "answer", "recall", 0, None)
        # Correction writer (twice on same target -> repeated correction).
        first = self.study.correction("First correction of DBMS scope", targets=[TARGET])
        second = self.study.correction("Second correction of DBMS scope", targets=[TARGET])
        correction_events = [
            event for event in self.study.activity() if event["type"] == "technical_correction"
        ]
        self.assertEqual(len(correction_events), 2)
        for event, record in zip(correction_events, (first, second)):
            self.assertEqual(event["data"]["correction_id"], record["correction_id"])
            self.assertIn(record["correction_id"], event["data"]["links"]["correction_ids"])
            self.assertIn(TARGET, event["data"]["links"]["targets"])
            self.assertIn(session["id"], event["data"]["links"]["sessions"])
            self.assertEqual(event["data"]["origin"], "correction")
            self.assertEqual(event["data"]["status"], "recorded")
        self.assertEqual(
            len([event for event in self.study.activity() if event["type"] == "correction"]), 2
        )

        # Rejection/high findings writer: verification_failure + claim_or_content_rejected.
        self.study.note(TARGET, "Rejected draft note.", sources=[SOURCE])
        rejected = self.study.verify_session(reviewer_result=review_payload(
            self.study, decision="reject", findings=[high_finding()],
        ))
        self.assertEqual(rejected["status"], "rejected")
        rejected_note = next(
            item for item in self.study.content_list(content_type="note")
            if item["status"] == "quarantined"
        )
        self.assertIn(rejected_note["content_id"], rejected["content_quarantined"])
        vf = [event for event in self.study.activity() if event["type"] == "verification_failure"]
        self.assertEqual(len(vf), 1)
        self.assertEqual(vf[0]["data"]["verification_status"], "rejected")
        self.assertEqual(vf[0]["data"]["links"]["verification_ids"], [rejected["verification_id"]])
        self.assertIn(session["id"], vf[0]["data"]["links"]["sessions"])
        self.assertIn("fnd-health-high", vf[0]["data"]["links"]["finding_ids"])
        claim_events = [
            event for event in self.study.activity() if event["type"] == "claim_or_content_rejected"
        ]
        self.assertEqual(len(claim_events), 1)
        self.assertIn(rejected["verification_id"], claim_events[0]["data"]["links"]["verification_ids"])
        self.assertTrue(claim_events[0]["data"]["links"]["content_ids"])

        # content_set_status quarantine writer.
        note_id = next(
            item["content_id"] for item in self.study.content_list(content_type="note")
            if item["status"] == "quarantined"
        )
        quarantined = self.study.content_set_status(note_id, "quarantined", "maintainer", "Manual quarantine")
        self.assertEqual(quarantined["status"], "quarantined")
        claims = [
            event for event in self.study.activity() if event["type"] == "claim_or_content_rejected"
        ]
        self.assertEqual(len(claims), 2)
        self.assertIn(note_id, claims[-1]["data"]["links"]["content_ids"])
        self.assertEqual(claims[-1]["data"]["origin"], "content_set_status")

        # Override writer on finish (assessment_override), preserving verification_override.
        overridden = self.study.finish(
            "Closure with explicit override", override=True,
            override_reason="Maintainer closes for repair", maintainer="maintainer:health",
        )
        self.assertEqual(overridden["verification"]["status"], "overridden")
        overrides = [
            event for event in self.study.activity() if event["type"] == "assessment_override"
        ]
        self.assertEqual(len(overrides), 1)
        self.assertEqual(overrides[0]["data"]["maintainer"], "maintainer:health")
        self.assertIn(session["id"], overrides[0]["data"]["links"]["sessions"])
        self.assertEqual(overrides[0]["data"]["override_intent"], "maintainer_override")

        payload = self.study.health_payload()
        self.assertEqual(payload["frequency"]["by_type"]["technical_correction"], 2)
        self.assertEqual(payload["frequency"]["by_type"]["verification_failure"], 1)
        self.assertEqual(payload["frequency"]["by_type"]["claim_or_content_rejected"], 2)
        self.assertEqual(payload["frequency"]["by_type"]["assessment_override"], 1)
        repeated = payload["repeated_corrections"]
        self.assertTrue(repeated["detected"])
        target_rep = next(item for item in repeated["repeated"] if item["kind"] == "target" and item["id"] == TARGET)
        self.assertEqual(target_rep["count"], 2)
        self.assertEqual(set(target_rep["correction_ids"]), {first["correction_id"], second["correction_id"]})
        expected_target_count = len([
            event for event in self.study.activity()
            if event["type"] in HEALTH_EVENT_TYPES
            and (
                TARGET in (event.get("targets") or [])
                or TARGET in ((event.get("data") or {}).get("links") or {}).get("targets", [])
            )
        ])
        self.assertEqual(payload["affected"]["targets"].get(TARGET), expected_target_count)

        # Unresolved high findings are prominent in payload, page, data, and CLI.
        unresolved = payload["unresolved_high_findings"]
        self.assertEqual(unresolved["count"], 1)
        self.assertTrue(unresolved["prominent"])
        self.assertEqual(unresolved["finding_ids"], ["fnd-health-high"])
        self.assertEqual(unresolved["session_ids"], [session["id"]])
        self.assertEqual(payload["verification"]["open_findings_by_severity"]["high"], 1)
        store = StudyStore(self.root)
        open_high = [f for f in store.list_findings(status="open") if f["severity"] == "high"]
        self.assertEqual(unresolved["count"], len(open_high))

        # Quarantined content count reconciles with authoritative content_items.
        stored_content = store.list_content_items()
        stored_quarantined = [item for item in stored_content if item["status"] == "quarantined"]
        self.assertEqual(payload["quarantined_content"]["total"], len(stored_quarantined))
        self.assertEqual(
            payload["quarantined_content"]["by_type"],
            {kind: len([i for i in stored_quarantined if i["content_type"] == kind])
             for kind in sorted({i["content_type"] for i in stored_quarantined})},
        )

        # Links resolve to authoritative sessions/corrections/verification runs.
        self.assertTrue(any(item["id"] == session["id"] for item in payload["links"]["sessions"]))
        self.assertEqual(
            {item["correction_id"] for item in payload["links"]["corrections"]},
            {first["correction_id"], second["correction_id"]},
        )
        self.assertTrue(any(
            item["verification_id"] == rejected["verification_id"]
            for item in payload["links"]["verification_runs"]
        ))

        # CLI human output shows unresolved high findings first; JSON matches payload.
        code, out, err = self.run_cli("health", "--json")
        self.assertEqual(code, 0, err)
        cli_payload = json.loads(out)
        self.assertEqual(cli_payload["unresolved_high_findings"]["count"], 1)
        code, out, err = self.run_cli("health")
        self.assertEqual(code, 0, err)
        first_line = out.splitlines()[0]
        self.assertIn("UNRESOLVED HIGH-SEVERITY VERIFICATION FINDINGS: 1", first_line)
        self.assertIn("fnd-health-high", out)

        html = (self.root / "artifacts/project-health.html").read_text(encoding="utf-8")
        self.assertIn("Unresolved high-severity verification findings: 1", html)
        self.assertIn("fnd-health-high", html)
        data_text = (self.root / "artifacts/project-health-data.js").read_text(encoding="utf-8")
        self.assertIn("fnd-health-high", data_text)
        self.study.health_render()
        self.assertEqual(self.study.validate(), [])

    # -- 3. pacing/preview/tool_failure writers + reliability ------------
    def test_pacing_preview_tool_failure_writers_and_reliability_metrics(self):
        def policy_mutator(policy):
            policy["session"]["idle_gap_minutes"] = 120
            policy["pacing"].update({
                "default_minutes": 5, "checkpoint_minutes": 2,
                "hard_limit_minutes": 6, "extension_minutes": 5,
            })

        root = Path(tempfile.mkdtemp(dir=self.temporary.name))
        study = self.make_study(root, policy_mutator)
        with quiet():
            ensure_reviewed_pack(study, TARGET)
        self.start_learn(study, TARGET)
        study.note(TARGET, "Instruction note.", sources=[SOURCE])
        # Shift start back to trigger session_overrun writer.
        session = study.current_session()
        started = now_utc() - timedelta(minutes=6.2)
        session["started_at"] = iso(started)
        session["segments"][0]["started_at"] = iso(started)
        for event in session.get("events") or []:
            if event.get("type") == "session_start":
                event["timestamp"] = iso(started)
                event["data"]["pacing"]["budget"]["started_at"] = iso(started)
        study.write_session(session)
        # Overload + overload repair writers.
        overload = study.pace_overload(f"outcome:{TARGET}:interview_ready", "Learner overwhelmed")
        repair = study.pace_repair(
            "overload", concept=f"outcome:{TARGET}:interview_ready",
            reason="one simplified repair",
        )
        self.assertTrue(overload["repair_cycle_available"])
        self.assertEqual(repair["repair_cycles_used"], 1)
        # Verification check records session_overrun event.
        result = study.verify_session()
        self.assertFalse(result["automated_passed"])
        events = study.activity()
        for event_type in ("learner_overload", "prerequisite_repair", "session_overrun", "verification_failure"):
            matching = [event for event in events if event["type"] == event_type]
            self.assertTrue(matching, event_type)
            data = matching[-1]["data"]
            self.assertTrue(data.get("health_event"), event_type)
            self.assertIn(data.get("severity"), {"info", "low", "medium", "high"})
            self.assertIn("links", data)
            self.assertEqual(validate_health_event_schema(matching[-1]), [], event_type)
        overrun_event = [event for event in events if event["type"] == "session_overrun"][0]
        self.assertEqual(overrun_event["data"]["threshold"], "hard_limit")
        self.assertIn(session["id"], overrun_event["data"]["links"]["sessions"])

        # Scope preview writer requires a revise session; close current interrupted and start revise.
        study.pace_extend("time", reason="extend", learner_approved=True)
        study.verify_session(reviewer_result=review_payload(study))
        study.finish("Finish paced lesson")
        study.start("revise", [TARGET])
        study.assess(
            TARGET, 4, "Out-of-scope preview", "short definition", "retention", 0, None,
            concept="term:db:unseen-preview", preview=True,
        )
        scope_events = [event for event in study.activity() if event["type"] == "scope_preview"]
        self.assertEqual(len(scope_events), 1)
        self.assertEqual(scope_events[0]["data"]["concept"], "term:db:unseen-preview")
        self.assertTrue(scope_events[0]["data"]["preview"])
        self.assertIn(study.current_session()["id"], scope_events[0]["data"]["links"]["sessions"])
        self.assertEqual(study.activity()[-1]["type"], "assessment")

        # Tool failure writer from failed artifact test evidence (and a passing artifact for denominator).
        artifact_rel = "artifacts/lessons/db/health-check.html"
        artifact_path = root / artifact_rel
        artifact_path.parent.mkdir(parents=True, exist_ok=True)
        artifact_path.write_text("<html><body>health</body></html>", encoding="utf-8")
        failed_evidence = {
            "schema_version": 1, "status": "failed", "command": "node verify.js",
            "exit_code": 1, "summary": "Selector not found", "tested_at": iso(now_utc()),
            "tester": "tool-runner",
        }
        study.artifact(TARGET, artifact_rel, False, sources=[SOURCE], test_evidence=failed_evidence)
        tool_events = [event for event in study.activity() if event["type"] == "tool_failure"]
        self.assertEqual(len(tool_events), 1)
        self.assertEqual(tool_events[0]["data"]["tool"], "node verify.js")
        self.assertIn(artifact_rel, tool_events[0]["data"]["links"]["artifacts"])
        self.assertIn(f"artifact:{artifact_rel}", tool_events[0]["data"]["links"]["content_ids"])
        passed_rel = "artifacts/lessons/db/health-pass.html"
        (root / passed_rel).parent.mkdir(parents=True, exist_ok=True)
        (root / passed_rel).write_text("<html><body>ok</body></html>", encoding="utf-8")
        study.artifact(TARGET, passed_rel, False, sources=[SOURCE], test_evidence={
            "schema_version": 1, "status": "passed", "command": "node verify.js",
            "exit_code": 0, "summary": "ok", "tested_at": iso(now_utc()), "tester": "tool-runner",
        })
        study.finish("Revise interrupted", interrupted=True)
        payload = study.health_payload()
        reliability = payload["agent_tool_reliability"]
        self.assertEqual(reliability["tool_failure_events"], 1)
        self.assertEqual(reliability["verification_failure_events"], payload["frequency"]["by_type"]["verification_failure"])
        self.assertEqual(reliability["artifact_tests"]["total"], 2)
        self.assertEqual(reliability["artifact_tests"]["failed"], 1)
        self.assertEqual(reliability["artifact_tests"]["passed"], 1)
        self.assertEqual(reliability["artifact_test_failure_rate"]["numerator"], 1)
        self.assertEqual(reliability["artifact_test_failure_rate"]["denominator"], 2)
        self.assertAlmostEqual(reliability["artifact_test_failure_rate"]["value"], 0.5)
        runs = StudyStore(root).list_verification_runs()
        self.assertEqual(payload["verification"]["total_runs"], len(runs))
        self.assertEqual(reliability["verification_runs"]["total"], len(runs))
        self.assertEqual(payload["frequency"]["by_type"]["scope_preview"], 1)
        self.assertEqual(payload["frequency"]["by_type"]["learner_overload"], 1)
        self.assertEqual(payload["frequency"]["by_type"]["prerequisite_repair"], 1)
        self.assertEqual(payload["frequency"]["by_type"]["session_overrun"], 1)
        self.assertEqual(payload["frequency"]["by_type"]["tool_failure"], 1)
        study.health_render()
        self.assertEqual(study.validate(), [])

    # -- 4. backfill idempotent, audited, preserves history --------------
    def test_backfill_idempotent_audited_and_reconciles_historical_history(self):
        session = self.start_learn()
        self.study.note(TARGET, "Backfill note.", sources=[SOURCE])
        self.study.assess(TARGET, 2, "Backfill check", "answer", "recall", 0, None)
        self.study.correction("Historical correction", targets=[TARGET])
        self.study.verify_session(reviewer_result=review_payload(
            self.study, decision="reject", findings=[high_finding("fnd-backfill-high")],
        ))
        # Remove canonical health events to simulate a pre-v9 historical database.
        store = StudyStore(self.root)
        conn = sqlite3.connect(self.root / "state/study.db")
        before_events = len(orm_events(conn))
        placeholders = ",".join("?" for _ in HEALTH_EVENT_TYPES)
        conn.execute(f"DELETE FROM events WHERE type IN ({placeholders})", tuple(HEALTH_EVENT_TYPES))
        conn.execute("DELETE FROM health_backfill_runs")
        conn.commit()
        conn.close()
        self.assertEqual(len(self.study.activity()), before_events - 3)
        self.assertFalse(self.study.health_payload()["frequency"]["total"])
        # Historical authoritative records remain intact.
        self.assertEqual(len(store.list_corrections()), 1)
        self.assertEqual(len(store.list_verification_runs()), 1)
        self.assertEqual(len(store.list_findings()), 1)
        progress_before = json.dumps(store.get_progress(), sort_keys=True)

        code, out, err = self.run_cli(
            "health", "backfill", "--reason", "reconstruct historical project health",
            "--actor", "maintainer:health", "--json",
        )
        self.assertEqual(code, 0, err)
        report = json.loads(out)
        self.assertTrue(report["ok"])
        self.assertEqual(report["outcome"], "committed")
        self.assertTrue(report["result"]["applied"])
        self.assertTrue(report["result"]["run_id"].startswith("hbf-"))
        self.assertEqual(report["result"]["trigger"], "cli")
        self.assertEqual(report["result"]["actor"], "maintainer:health")
        self.assertGreaterEqual(report["result"]["events_created"], 3)
        self.assertEqual(report["result"]["events_existing"], 0)
        self.assertIn("technical_correction", report["result"]["by_type"])
        self.assertGreaterEqual(report["result"]["by_type"]["technical_correction"], 1)
        self.assertGreaterEqual(report["result"]["by_type"]["verification_failure"], 1)
        self.assertGreaterEqual(report["result"]["by_type"]["claim_or_content_rejected"], 1)
        self.assertTrue(report["postconditions"]["health_backfill_audit_recorded"])
        audit = StudyStore(self.root).list_health_backfills()
        self.assertEqual(len(audit), 1)
        self.assertEqual(audit[0]["reason"], "reconstruct historical project health")
        self.assertEqual(audit[0]["trigger"], "cli")
        self.assertEqual(audit[0]["events_existing"], 0)
        backfilled_events = [
            event for event in StudyStore(self.root).list_events()
            if event["type"] in HEALTH_EVENT_TYPES and event["data"].get("backfilled")
        ]
        self.assertTrue(backfilled_events)
        for event in backfilled_events:
            self.assertEqual(validate_health_event_schema(event), [], event["type"])
            self.assertEqual(event["session_id"], None)

        # History preserved; progress unchanged; reconciliation matches tables.
        store = StudyStore(self.root)
        self.assertEqual(json.dumps(store.get_progress(), sort_keys=True), progress_before)
        payload = self.study.health_payload()
        self.assertEqual(payload["frequency"]["by_type"]["technical_correction"], 1)
        self.assertEqual(payload["frequency"]["by_type"]["verification_failure"], 1)
        self.assertEqual(payload["unresolved_high_findings"]["count"], 1)
        self.assertEqual(payload["quarantined_content"]["total"], len([
            item for item in store.list_content_items() if item["status"] == "quarantined"
        ]))
        self.assertEqual(payload["frequency"]["by_type"]["scope_preview"], 0)

        # Repeat backfill is an audited no-op with no duplicates or state bump.
        version_before = store.state_version()
        events_after_first = len(store.list_events())
        code, out, err = self.run_cli(
            "health", "backfill", "--reason", "repeat", "--actor", "maintainer:health", "--json",
        )
        self.assertEqual(code, 0, err)
        repeat = json.loads(out)
        self.assertEqual(repeat["outcome"], "no_change")
        self.assertFalse(repeat["result"]["applied"])
        self.assertEqual(store.state_version(), version_before)
        self.assertEqual(len(store.list_events()), events_after_first)
        self.assertEqual(len(store.list_health_backfills()), 1)
        self.assertEqual(self.study.validate(), [])

        # Historical failed artifact and preview events also backfill.
        root2 = Path(tempfile.mkdtemp(dir=self.temporary.name))
        study2 = self.make_study(root2)
        self.start_learn(study2)
        artifact_rel = "artifacts/lessons/db/old-fail.html"
        (root2 / artifact_rel).parent.mkdir(parents=True, exist_ok=True)
        (root2 / artifact_rel).write_text("<html></html>", encoding="utf-8")
        study2.artifact(TARGET, artifact_rel, False, sources=[SOURCE], test_evidence={
            "schema_version": 1, "status": "failed", "command": "old-tool",
            "exit_code": 1, "summary": "old failure", "tested_at": iso(now_utc()),
            "tester": "tester",
        })
        study2.finish("close", interrupted=True)
        study2.start("revise", [TARGET])
        study2.assess(
            TARGET, 4, "Old preview", "def", "retention", 0, None,
            concept="term:db:old-preview", preview=True,
        )
        study2.finish("close2", interrupted=True)
        conn = sqlite3.connect(root2 / "state/study.db")
        conn.execute(f"DELETE FROM events WHERE type IN ({placeholders})", tuple(HEALTH_EVENT_TYPES))
        conn.execute("DELETE FROM health_backfill_runs")
        conn.commit()
        conn.close()
        backfill2 = study2.health_backfill(reason="historical", actor="maintainer:health")
        self.assertTrue(backfill2["applied"])
        self.assertEqual(backfill2["by_type"]["tool_failure"], 1)
        self.assertEqual(backfill2["by_type"]["scope_preview"], 1)
        study2.health_render()
        self.assertEqual(study2.validate(), [])
        payload2 = study2.health_payload()
        self.assertEqual(payload2["frequency"]["by_type"]["tool_failure"], 1)
        self.assertEqual(payload2["frequency"]["by_type"]["scope_preview"], 1)
        self.assertEqual(study2.health_backfill(reason="again")["applied"], False)

    # -- 5. progress immutability, privacy, retention -------------------
    def test_progress_immutability_privacy_and_retention(self):
        session = self.start_learn()
        self.study.assess(
            TARGET, 3, "Private check", "SECRET_RAW_LEARNER_ANSWER_TEXT", "recall", 0, None,
        )
        # Establish historical operational records first (correction legitimately marks
        # evidence stale as part of the correction workflow, not the health event).
        self.study.correction("Historical correction", targets=[TARGET])
        self.study.note(TARGET, "Privacy note.", sources=[SOURCE])
        self.study.verify_session(reviewer_result=review_payload(
            self.study, decision="reject", findings=[high_finding("fnd-privacy")],
        ))
        # Remove canonical health events/audits to test backfill immutability.
        conn = sqlite3.connect(self.root / "state/study.db")
        placeholders = ",".join("?" for _ in HEALTH_EVENT_TYPES)
        conn.execute(f"DELETE FROM events WHERE type IN ({placeholders})", tuple(HEALTH_EVENT_TYPES))
        conn.execute("DELETE FROM health_backfill_runs")
        conn.commit()
        conn.close()
        self.study.health_render()

        progress_path = self.root / "state/progress.json"
        progress_json_before = progress_path.read_bytes()
        tables_before = self.table_dump()
        dashboard_before = self.study.dashboard_payload()
        learner_before = {
            "subjects": dashboard_before["subjects"],
            "subtopics": [
                {key: value for key, value in item.items() if key != "history"}
                for item in dashboard_before["subtopics"]
            ],
            "time_summary": dashboard_before["time_summary"],
            "content_status_counts": dashboard_before["content_status_counts"],
            "open_findings": dashboard_before["open_findings"],
        }

        # Backfill writes canonical events + audit only; progress stays identical.
        backfill = self.study.health_backfill(reason="immutability backfill", actor="maintainer:privacy")
        self.assertTrue(backfill["applied"])
        self.assertEqual(self.table_dump(), tables_before)
        self.assertEqual(progress_path.read_bytes(), progress_json_before)
        store = StudyStore(self.root)
        verification_id = store.list_verification_runs()[0]["verification_id"]
        event_id = store.list_events()[0]["event_id"]
        # Direct validated health writes for every canonical type (linked to existing records).
        for event_type in HEALTH_EVENT_TYPE_ORDER:
            event = valid_health_payload(event_type)
            data = event["data"]
            data["links"]["sessions"] = [session["id"]] if data["links"].get("sessions") or event_type in {
                "learner_overload", "prerequisite_repair", "session_overrun",
                "scope_preview", "assessment_override", "verification_failure",
            } else data["links"].get("sessions", [])
            if event_type in {"scope_preview"}:
                data["links"]["event_ids"] = [event_id]
                data["assessment_event_id"] = event_id
            if event_type in {"assessment_override", "verification_failure"}:
                data["links"]["verification_ids"] = [verification_id]
                if event_type == "verification_failure":
                    data["verification_id"] = verification_id
                    data["links"]["finding_ids"] = []
            if event_type == "claim_or_content_rejected":
                data["links"].update({
                    "content_ids": [], "verification_ids": [verification_id],
                    "finding_ids": [],
                })
            if event_type == "technical_correction":
                correction_id = store.list_corrections()[0]["correction_id"]
                data["links"]["correction_ids"] = [correction_id]
                data["correction_id"] = correction_id
                data["links"]["content_ids"] = []
                data["links"]["sessions"] = []
            if event_type == "tool_failure":
                data["links"].update({
                    "artifacts": ["artifacts/lessons/db/privacy.html"],
                    "content_ids": [], "event_ids": [], "sessions": [],
                    "targets": [TARGET],
                })
            self.study.health_record(
                event_type, event["message"], [TARGET], data, standalone=True,
            )
        self.study.generate_dashboard()
        self.study.health_render()
        self.assertEqual(self.table_dump(), tables_before)
        self.assertEqual(progress_path.read_bytes(), progress_json_before)
        dashboard_after = self.study.dashboard_payload()
        learner_after = {
            "subjects": dashboard_after["subjects"],
            "subtopics": [
                {key: value for key, value in item.items() if key != "history"}
                for item in dashboard_after["subtopics"]
            ],
            "time_summary": dashboard_after["time_summary"],
            "content_status_counts": dashboard_after["content_status_counts"],
            "open_findings": dashboard_after["open_findings"],
        }
        self.assertEqual(learner_after, learner_before)
        # Learner dashboard payload is unchanged across health writes,
        # backfill, and dashboard generation apart from wall-clock generated_at
        # and live current-session timing fields.
        volatile = {"generated_at", "current_session"}
        compare_before = {k: v for k, v in dashboard_before.items() if k not in volatile}
        compare_after = {k: v for k, v in dashboard_after.items() if k not in volatile}
        self.assertEqual(compare_after, compare_before)
        if dashboard_before.get("current_session") and dashboard_after.get("current_session"):
            for key in ("id", "mode", "status", "targets", "phase", "legacy_unphased"):
                self.assertEqual(
                    dashboard_after["current_session"].get(key),
                    dashboard_before["current_session"].get(key),
                    key,
                )
        activity_types = {item.get("type") for item in dashboard_after["activity"]}
        self.assertFalse(activity_types & set(HEALTH_EVENT_TYPES))
        dashboard_text = (self.root / "artifacts/dashboard-data.js").read_text(encoding="utf-8")
        for hidden_type in HEALTH_EVENT_TYPES:
            self.assertNotIn(f'"type": "{hidden_type}"', dashboard_text)

        payload = self.study.health_payload()
        data_text = (self.root / "artifacts/project-health-data.js").read_text(encoding="utf-8")
        html_text = (self.root / "artifacts/project-health.html").read_text(encoding="utf-8")
        self.assertNotIn("SECRET_RAW_LEARNER_ANSWER_TEXT", data_text)
        self.assertNotIn("SECRET_RAW_LEARNER_ANSWER_TEXT", json.dumps(payload))
        self.assertNotIn("SECRET_RAW_LEARNER_ANSWER_TEXT", html_text)
        self.assertEqual(payload["retention"]["mode"], "indefinite")
        self.assertFalse(payload["retention"]["auto_delete"])
        self.assertIn("indefinitely", payload["notes"]["retention"])
        self.assertIn("no raw learner answers", payload["notes"]["retention"])
        self.assertFalse(payload["learner_facing"])
        self.assertEqual(payload["audience"], "maintainer")
        self.assertEqual(self.study.validate(), [])

        # Policy validation enforces indefinite/no-delete retention and privacy defaults.
        policy = json.loads((PROJECT / "policy.json").read_text(encoding="utf-8"))
        self.assertEqual(validate_policy_health(policy), [])
        bad = json.loads(json.dumps(policy))
        bad["health"]["retention"] = "30d"
        bad["health"]["auto_delete"] = True
        errors = validate_policy_health(bad)
        self.assertTrue(any("indefinite" in error for error in errors))
        self.assertTrue(any("auto_delete" in error for error in errors))
        bad_path = json.loads(json.dumps(policy))
        bad_path["health"]["project_health_path"] = "../outside.html"
        self.assertTrue(validate_policy_health(bad_path))

        # Health event validation rejects raw answer/secret-like keys and oversized strings.
        event = valid_health_payload("tool_failure")
        event["data"]["answer_summary"] = "raw learner answer"
        self.assertTrue(any("raw/large" in error for error in validate_health_event_schema(event)))
        event = valid_health_payload("tool_failure")
        event["data"]["reason"] = "x" * 5000
        self.assertTrue(any("raw/large" in error for error in validate_health_event_schema(event)))

    # -- 6. generated view freshness, no hand edit, CLI/docs parity ------
    def test_generated_view_freshness_no_hand_edit_and_cli_docs_parity(self):
        self.start_learn()
        self.study.correction("View freshness correction", targets=[TARGET])
        self.study.health_render()
        self.assertEqual(self.study.validate(), [])

        data_path = self.root / "artifacts/project-health-data.js"
        html_path = self.root / "artifacts/project-health.html"
        first_data = data_path.read_text(encoding="utf-8")
        first_html = html_path.read_text(encoding="utf-8")
        # Deterministic render.
        self.study.health_render()
        self.assertEqual(data_path.read_text(encoding="utf-8"), first_data)
        self.assertEqual(html_path.read_text(encoding="utf-8"), first_html)

        # Deleting both generated files is detected by validate; render repairs it.
        with contextlib.suppress(FileNotFoundError):
            data_path.unlink()
        with contextlib.suppress(FileNotFoundError):
            html_path.unlink()
        errors = self.study.validate()
        self.assertTrue(any("project-health data view" in e and "missing" in e for e in errors), errors)
        self.assertTrue(any("project-health page" in e and "missing" in e for e in errors), errors)
        self.study.health_render()
        self.assertEqual(self.study.validate(), [])

        # Hand editing is detected by validate and documented render repairs it.
        data_path.write_text(first_data.replace('"view": "project-health"', '"view": "tampered"'), encoding="utf-8")
        errors = self.study.validate()
        self.assertTrue(any("project-health data view" in error and "hand-edited" in error for error in errors), errors)
        html_path.write_text(first_html + "<!-- hand edit -->", encoding="utf-8")
        errors = self.study.validate()
        self.assertTrue(any("project-health page" in error for error in errors), errors)

        code, out, err = self.run_cli("health", "render", "--json")
        self.assertEqual(code, 0, err)
        render_payload = json.loads(out)
        self.assertTrue(render_payload["ok"])
        self.assertEqual(render_payload["outcome"], "rendered")
        self.assertTrue(render_payload["postconditions"]["files_exist"])
        self.assertEqual(data_path.read_text(encoding="utf-8"), first_data)
        self.assertEqual(self.study.validate(), [])

        # Data figures reconcile with SQLite events and verification/content tables.
        payload = self.payload_from_file()
        self.assertEqual(payload, self.study.health_payload())
        store = StudyStore(self.root)
        events = store.list_events()
        by_type = {event_type: 0 for event_type in HEALTH_EVENT_TYPE_ORDER}
        for event in events:
            if event["type"] in by_type:
                by_type[event["type"]] += 1
        self.assertEqual(payload["frequency"]["by_type"], by_type)
        self.assertEqual(payload["frequency"]["total"], sum(by_type.values()))
        self.assertEqual(payload["frequency"]["by_type"]["technical_correction"], 1)
        self.assertEqual(
            payload["quarantined_content"]["total"],
            len([item for item in store.list_content_items() if item["status"] == "quarantined"]),
        )
        self.assertEqual(
            payload["unresolved_high_findings"]["count"],
            len([f for f in store.list_findings(status="open") if f["severity"] == "high"]),
        )
        self.assertEqual(payload, self.study.health_payload())
        # Read-only health queries do not mutate authoritative state.
        version_before = store.state_version()
        events_before = len(store.list_events())
        tx_before = len(store.list_transactions(1000))
        self.study.health_payload()
        code, out, err = self.run_cli("health", "--json")
        self.assertEqual(code, 0, err)
        self.run_cli("health", "status", "--json")
        self.assertEqual(store.state_version(), version_before)
        self.assertEqual(len(store.list_events()), events_before)
        self.assertEqual(len(store.list_transactions(1000)), tx_before)

        # Docs, skills, workflow, policy, dashboard link, and CLI help parity.
        parser = build_parser()
        help_text = parser.format_help()
        for token in ("health", "event"):
            self.assertIn(token, help_text)
        for argv in (
            ["health", "--json"], ["health", "status", "--json"], ["health", "backfill", "--json"],
            ["health", "record", "--type", "tool_failure", "--message", "m", "--data-json", "{}", "--json"],
            ["health", "render", "--json"],
        ):
            parsed = parser.parse_args(argv)
            self.assertEqual(parsed.command, "health")
        agents = (PROJECT / "AGENTS.md").read_text(encoding="utf-8")
        for token in (
            "| `health` |", "health backfill", "health render", "health record",
            "project-health", "maintainer-facing", "never modify",
            "technical_correction", "claim_or_content_rejected", "prerequisite_repair",
            "learner_overload", "scope_preview", "assessment_override", "session_overrun",
            "tool_failure", "verification_failure", "--data-json",
        ):
            self.assertIn(token, agents, token)
        storage = (PROJECT / "STORAGE.md").read_text(encoding="utf-8")
        for token in (
            "`v9`", "health_backfill_runs", "project-health.html", "project-health-data.js",
            "indefinite", "no raw learner answers", "backfill", "retention", "privacy",
        ):
            self.assertIn(token, storage, token)
        rulebook = (PROJECT / "RULEBOOK.md").read_text(encoding="utf-8")
        for token in (
            "Project health", "technical_correction", "verification_failure",
            "never modify learner mastery", "indefinite", "maintainer-facing",
        ):
            self.assertIn(token, rulebook, token)
        for relative in ("README.md", "GUIDE.md", "COMPATIBILITY.md"):
            text = (PROJECT / relative).read_text(encoding="utf-8")
            self.assertIn("project-health", text, relative)
            self.assertIn("health", text, relative)
        protocol = (PROJECT / "workflows/session-protocol.md").read_text(encoding="utf-8")
        self.assertIn("health", protocol)
        self.assertIn("project-health", protocol)
        contract = (PROJECT / "workflows/reviewer-contract.md").read_text(encoding="utf-8")
        self.assertIn("project health", contract.lower())
        self.assertIn("project-health", contract)
        for name in ("coach", "verify-session", "learn", "revise", "interview"):
            text = (PROJECT / f".agents/skills/{name}/SKILL.md").read_text(encoding="utf-8")
            self.assertIn("health", text.lower(), name)
        dashboard = (PROJECT / "artifacts/dashboard.html").read_text(encoding="utf-8")
        self.assertIn('href="project-health.html"', dashboard)
        for relative in (
            "artifacts/project-health.html", "artifacts/project-health-data.js",
            "artifacts/assets/project-health.js", "artifacts/project-health.html",
        ):
            self.assertTrue((PROJECT / relative).is_file(), relative)

    # -- 7. empty/legacy histories work cleanly --------------------------
    def test_empty_and_legacy_state_payload_and_validation(self):
        root = Path(tempfile.mkdtemp(dir=self.temporary.name))
        study = self.make_study(root)
        payload = study.health_payload()
        self.assertEqual(payload["frequency"]["total"], 0)
        self.assertEqual(payload["unresolved_high_findings"]["count"], 0)
        self.assertEqual(payload["quarantined_content"]["total"], 0)
        self.assertFalse(payload["repeated_corrections"]["detected"])
        self.assertEqual(payload["recent_events"], [])
        self.assertIsNone(payload["agent_tool_reliability"]["artifact_test_failure_rate"]["value"])
        self.assertIsNone(payload["agent_tool_reliability"]["verification_failure_rate"]["value"])
        study.health_render()
        self.assertEqual(study.validate(), [])
        # Human summary handles empty history.
        code, out, err = self.run_cli("health", root=root)
        self.assertEqual(code, 0, err)
        self.assertIn("Unresolved high-severity verification findings: 0", out)
        self.assertIn("Project-health events: 0", out)
        # Legacy/custom events only produce a valid empty health view.
        study.event("milestone_note", "Legacy custom note", [TARGET], True)
        study.event("plain", "Legacy plain event", [], True)
        study.health_render()
        self.assertEqual(study.validate(), [])
        self.assertEqual(study.health_payload()["frequency"]["total"], 0)


def orm_events(conn):
    return conn.execute("SELECT * FROM events").fetchall()


def remaining_events_count(payload, target):
    return payload["affected"]["targets"].get(target, 0)


if __name__ == "__main__":
    unittest.main()
