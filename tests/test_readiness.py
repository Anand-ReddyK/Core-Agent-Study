"""Regression tests for issue #11: readiness gate, quarantine separation, and taught ledger."""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from study import (  # noqa: E402
    READINESS_SCHEMA_VERSION,
    Study,
    StudyStore,
    iso,
    main,
    migrate_root,
    now_utc,
    write_json,
)
from study_lib.readiness import QUARANTINE_NOTE, canonical_term_id, normalize_ledger_id  # noqa: E402
from tests.pack_fixtures import build_fixture_pack, ensure_reviewed_pack  # noqa: E402

PROJECT = Path(__file__).resolve().parent.parent
TARGET = "db.foundations.purpose"
NEXT = "db.foundations.relational"
OTHER_TARGET = "os.foundations.role"


def quiet():
    return contextlib.redirect_stdout(io.StringIO())


def _session_review(study, decision="approve", findings=None):
    session = study.current_session()
    return {
        "schema_version": 1,
        "session_id": session["id"],
        "reviewer": {
            "identity": "fresh-readiness-reviewer",
            "kind": "fresh_read_only_agent",
            "fresh_context": True,
            "model": "test-fixture",
        },
        "decision": decision,
        "findings": findings or [],
    }


def make_root():
    temporary = tempfile.TemporaryDirectory(prefix="readiness-test-")
    root = Path(temporary.name)
    for name in ("curriculum.json", "policy.json", "resources.md"):
        shutil.copy(PROJECT / name, root / name)
    (root / "artifacts/library").mkdir(parents=True)
    shutil.copy(
        PROJECT / "artifacts/library/manifest.json",
        root / "artifacts/library/manifest.json",
    )
    (root / "state").mkdir()
    write_json(root / "state/progress.json", {"subtopics": {}, "milestones": {}})
    write_json(root / "state/current_session.json", {"active": None})
    write_json(root / "state/flashcards.json", {"cards": []})
    (root / "state/activity.jsonl").write_text("", encoding="utf-8")
    return temporary, root


def enable_provisional(root: Path) -> None:
    path = root / "policy.json"
    policy = json.loads(path.read_text(encoding="utf-8"))
    policy["knowledge_packs"]["allow_provisional_instruction"] = True
    write_json(path, policy)


def make_legacy_root():
    """Create a migrated root with quarantined legacy notes, cards, and glossary."""

    temporary = tempfile.TemporaryDirectory(prefix="readiness-legacy-test-")
    root = Path(temporary.name)
    for name in ("curriculum.json", "policy.json", "resources.md"):
        shutil.copy(PROJECT / name, root / name)
    (root / "artifacts/library").mkdir(parents=True)
    shutil.copy(
        PROJECT / "artifacts/library/manifest.json",
        root / "artifacts/library/manifest.json",
    )
    (root / "state").mkdir()
    write_json(root / "state/progress.json", {"subtopics": {}, "milestones": {}})
    write_json(root / "state/current_session.json", {"active": None})
    write_json(root / "state/flashcards.json", {"cards": [{
        "id": "card-legacy-frame",
        "target": TARGET,
        "front": "What is a frame?",
        "back": "Legacy generated card definition.",
        "source_ids": ["POSTGRES-TUTORIAL"],
        "created_at": "2026-01-01T00:00:00Z",
        "due_at": "2026-01-01T00:00:00Z",
        "interval_days": 0,
        "streak": 0,
    }]})
    (root / "state/activity.jsonl").write_text("", encoding="utf-8")
    notes = root / "notes/db/db.foundations"
    notes.mkdir(parents=True)
    (notes / f"{TARGET}.md").write_text(
        "# DBMS purpose\n\nSources: POSTGRES-TUTORIAL\n\nLegacy frame note text.\n",
        encoding="utf-8",
    )
    (root / "glossary").mkdir()
    write_json(root / "glossary/db.json", {
        "schema_version": 1,
        "subject": "db",
        "terms": [{
            "term": "Frame",
            "aliases": [],
            "definition": "Legacy generated frame definition.",
            "tier": "must-know",
            "avoid": [],
            "source_ids": ["POSTGRES-TUTORIAL"],
            "introduced_in": {
                "subtopic": TARGET,
                "session_id": "legacy-session",
                "timestamp": "2026-01-02T03:04:05Z",
            },
            "used_in": [TARGET],
            "card_id": None,
        }],
    })
    report = migrate_root(root)
    assert report["inserted"]["content_items"] >= 3
    return temporary, root


class ReadinessTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary, self.root = make_root()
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

    def state_snapshot(self):
        store = self.study.store
        return {
            "version": store.state_version(),
            "events": len(store.list_events()),
            "sessions": len(store.list_sessions()),
            "transactions": len(store.list_transactions(10000)),
            "current": self.study.current_session(),
            "activity": (self.root / "state/activity.jsonl").read_bytes(),
        }

    def start_ready_learn(self, target=TARGET):
        with quiet():
            ensure_reviewed_pack(self.study, target)
        self.study.preflight(target)
        return self.study.start("learn", [target])

    def test_readiness_blocked_empty_trusted_legacy_quarantine_and_atomic_revise_refusal(self):
        legacy_temp, legacy_root = make_legacy_root()
        self.addCleanup(legacy_temp.cleanup)
        study = Study(legacy_root)
        study.sync()
        state_version = study.store.state_version()
        events_before = len(study.activity())
        result = study.readiness(TARGET, mode="revise")
        self.assertEqual(result["schema_version"], READINESS_SCHEMA_VERSION)
        self.assertTrue(result["read_only"])
        self.assertFalse(result["ready"])
        self.assertEqual(result["decision"], "blocked")
        self.assertIn("no_current_trusted_knowledge_pack", result["blocked_reason_codes"])
        self.assertIn(QUARANTINE_NOTE, result["teaching_policy"]["note"])
        item = result["targets"][0]
        self.assertEqual(item["target"], TARGET)
        self.assertFalse(item["knowledge_pack"]["trusted"])
        self.assertIsNone(item["knowledge_pack"]["binding"])
        self.assertEqual(item["knowledge_pack"]["status"], "not_available")
        self.assertIsNone(item["canonical_pack"])
        self.assertEqual(item["trusted_content_counts"], {
            "notes": 0, "cards": 0, "glossary": 0, "artifacts": 0, "total": 0,
        })
        non_teaching = item["non_teaching_counts"]
        self.assertEqual(non_teaching["quarantined"], 3)
        self.assertEqual(non_teaching["legacy"], 3)
        self.assertEqual(non_teaching["total"], 3)
        self.assertEqual(non_teaching["by_type"], {
            "notes": 1, "cards": 1, "glossary": 1, "artifacts": 0,
        })
        self.assertIn("NOT teaching material", non_teaching["note"])
        self.assertEqual(item["taught_ledger"]["allowed_concepts"], [])
        self.assertIn("term:<subject>", item["taught_ledger"]["canonicalization"])
        self.assertIn("Preview assessments are excluded", item["taught_ledger"]["canonicalization"])
        actions = {action["action"]: action for action in item["remediation"]}
        self.assertIn("run_research_workflow", actions)
        self.assertIn("review_or_approve_material", actions)
        self.assertIn("relearn_via_learn", actions)
        research = actions["run_research_workflow"]
        self.assertTrue(research["blocking"])
        self.assertEqual(research["skill"], "research")
        joined_steps = " ".join(research["steps"]).lower()
        self.assertIn("fresh read-only reviewer", joined_steps)
        self.assertIn("never self-approve", joined_steps)
        self.assertIn("maintainer", joined_steps)
        self.assertEqual(study.store.state_version(), state_version)
        self.assertEqual(len(study.activity()), events_before)

        # CLI readiness is read-only and clear in both JSON and human modes.
        out_buf, err_buf = io.StringIO(), io.StringIO()
        with redirect_stdout(out_buf), redirect_stderr(err_buf):
            code = main(["readiness", "--target", TARGET, "--mode", "revise", "--json"], legacy_root)
        self.assertEqual(code, 0, err_buf.getvalue())
        cli_result = json.loads(out_buf.getvalue())
        self.assertFalse(cli_result["ready"])
        self.assertEqual(cli_result["targets"][0]["non_teaching_counts"]["total"], 3)
        out_buf, err_buf = io.StringIO(), io.StringIO()
        with redirect_stdout(out_buf), redirect_stderr(err_buf):
            code = main(["readiness", "--target", TARGET, "--mode", "revise"], legacy_root)
        self.assertEqual(code, 0, err_buf.getvalue())
        text = out_buf.getvalue()
        self.assertIn("NOT teaching material", text)
        self.assertIn("BLOCKED", text)
        self.assertIn("run_research_workflow", text)
        self.assertEqual(study.store.state_version(), state_version)
        self.assertEqual(len(study.activity()), events_before)

        # Revise start refuses atomically and never falls back to quarantined legacy content.
        snapshot = self.state_snapshot()
        with self.assertRaises(ValueError) as error:
            study.start("revise", [TARGET])
        message = str(error.exception)
        self.assertIn("research", message.lower())
        self.assertIn("trusted", message.lower())
        self.assertIn("NOT teaching material", message)
        after = self.state_snapshot()
        self.assertEqual(after["version"], snapshot["version"])
        self.assertEqual(after["events"], snapshot["events"])
        self.assertEqual(after["sessions"], snapshot["sessions"])
        self.assertEqual(after["transactions"], snapshot["transactions"])
        self.assertIsNone(after["current"])
        self.assertEqual(after["activity"], snapshot["activity"])

        # An untrusted draft pack is not canonical content either.
        with quiet():
            study.import_knowledge_pack(build_fixture_pack(study, TARGET, revision=1))
        draft = study.readiness(TARGET, mode="revise")
        self.assertFalse(draft["ready"])
        self.assertIn("knowledge_pack_draft", draft["blocked_reason_codes"])
        self.assertIsNone(draft["targets"][0]["canonical_pack"])
        self.assertFalse(draft["targets"][0]["knowledge_pack"]["trusted"])

    def test_readiness_ready_with_trusted_pack_canonical_content_scope_terminology_and_binding(self):
        ensure_reviewed_pack(self.study, TARGET)
        result = self.study.readiness(TARGET, mode="revise")
        self.assertTrue(result["ready"], result["blocked_reasons"])
        self.assertEqual(result["decision"], "ready")
        item = result["targets"][0]
        self.assertTrue(item["knowledge_pack"]["trusted"])
        self.assertEqual(item["knowledge_pack"]["binding"]["pack_id"], TARGET)
        self.assertEqual(item["knowledge_pack"]["binding"]["revision"], 1)
        self.assertIsInstance(item["canonical_pack"], dict)
        self.assertEqual(item["canonical_pack"]["pack_id"], TARGET)
        self.assertTrue(item["canonical_pack"]["core_concepts"])
        self.assertTrue(item["canonical_pack"]["explanations"])
        self.assertEqual(item["trusted_content_counts"]["total"], 0)
        self.assertEqual(item["non_teaching_counts"]["total"], 0)
        ledger = item["taught_ledger"]
        self.assertIn(f"outcome:{TARGET}:interview_ready", ledger["allowed_concepts"])
        self.assertIn(f"outcome:{TARGET}:prepared", ledger["allowed_concepts"])
        self.assertIn("pack:fixture:0", ledger["allowed_concepts"])
        self.assertEqual(item["scope"]["target"], TARGET)
        self.assertTrue(item["scope"]["pack_trusted"])
        self.assertTrue(item["scope"]["core_concepts"])
        self.assertEqual(item["terminology"]["subject"], "db")
        self.assertIn("note", item["terminology"])

        # Multi-target revise start is all-or-nothing atomically.
        self.assertFalse(self.study.readiness(NEXT, mode="revise")["ready"])
        snapshot = self.state_snapshot()
        with self.assertRaises(ValueError) as error:
            self.study.start("revise", [TARGET, NEXT])
        self.assertIn(NEXT, str(error.exception))
        self.assertIn("research", str(error.exception).lower())
        after = self.state_snapshot()
        self.assertEqual(after["version"], snapshot["version"])
        self.assertEqual(after["events"], snapshot["events"])
        self.assertEqual(after["sessions"], snapshot["sessions"])
        self.assertIsNone(after["current"])

        # Trusted-pack revise start binds the exact current pack revision/digest.
        session = self.study.start("revise", [TARGET])
        binding = self.study.current_pack_binding(TARGET)
        self.assertEqual(session["knowledge_packs"][TARGET], binding)
        self.assertEqual(session["knowledge_packs"][TARGET]["pack_id"], TARGET)
        self.assertEqual(int(session["knowledge_packs"][TARGET]["revision"]), 1)
        self.assertEqual(
            session["knowledge_packs"][TARGET]["digest"],
            self.study._pack_get_revision(TARGET, 1)["digest"],
        )
        entry_before = {
            key: self.study.progress["subtopics"][TARGET].get(key)
            for key in ("mastery", "confidence", "assessments", "recall_streak", "next_review_at")
        }
        events_before = len(self.study.activity())
        with self.assertRaises(ValueError) as error:
            self.study.assess(
                TARGET, 2, "Unauthorized concept", "answer", "recall", 0, None,
                concept="term:db:frame",
            )
        self.assertIn("allowed concepts", str(error.exception))
        self.assertIn("--preview", str(error.exception))
        self.assertEqual(len(self.study.activity()), events_before)
        self.assertEqual({
            key: self.study.progress["subtopics"][TARGET].get(key) for key in entry_before
        }, entry_before)
        self.study.assess(
            TARGET, 2, "Allowed pack concept", "answer", "recall", 0, None,
            concept=f"outcome:{TARGET}:interview_ready",
        )
        last = self.study.progress["subtopics"][TARGET]["history"][-1]
        self.assertEqual(last["knowledge_pack"]["pack_id"], TARGET)
        self.assertEqual(int(last["knowledge_pack"]["revision"]), 1)
        self.study.finish("revise interrupted", interrupted=True)

        # Quarantining the active pack makes readiness blocked again and hides canonical content.
        self.study.quarantine_knowledge_pack(TARGET, "withdrawn for readiness test", actor="maintainer-test")
        blocked = self.study.readiness(TARGET, mode="revise")
        self.assertFalse(blocked["ready"])
        self.assertIn("knowledge_pack_quarantined", blocked["blocked_reason_codes"])
        blocked_target = blocked["targets"][0]
        self.assertFalse(blocked_target["knowledge_pack"]["trusted"])
        self.assertIsNone(blocked_target["knowledge_pack"]["binding"])
        self.assertIsNone(blocked_target["canonical_pack"])
        snapshot = self.state_snapshot()
        with self.assertRaises(ValueError):
            self.study.start("revise", [TARGET])
        self.assertIsNone(self.study.current_session())
        self.assertEqual(self.study.store.state_version(), snapshot["version"])
        self.assertEqual(len(self.study.activity()), snapshot["events"])

    def test_learn_default_refuses_untrusted_pack_and_policy_opt_in_preserves_verification_gate(self):
        preflight = self.study.preflight(TARGET)
        self.assertEqual(preflight["knowledge_pack"]["grounding"]["mode"], "provisional_ungrounded")
        self.assertFalse(preflight["knowledge_pack"]["grounding"]["provisional_instruction_allowed"])
        ready = self.study.readiness(TARGET, mode="learn")
        self.assertFalse(ready["ready"])
        self.assertIn("provisional_instruction_disabled", ready["blocked_reason_codes"])
        self.assertIn("no_current_trusted_knowledge_pack", ready["blocked_reason_codes"])
        self.assertFalse(ready["provisional_instruction_allowed"])
        self.assertIn("run_research_workflow", {a["action"] for a in ready["remediation"]})

        snapshot = self.state_snapshot()
        with self.assertRaises(ValueError) as error:
            self.study.start("learn", [TARGET])
        message = str(error.exception)
        self.assertIn("research", message.lower())
        self.assertIn("trusted", message.lower())
        self.assertIn("provisional", message.lower())
        self.assertIsNone(self.study.current_session())
        self.assertEqual(self.study.store.state_version(), snapshot["version"])
        self.assertEqual(len(self.study.activity()), snapshot["events"])
        self.assertEqual(len(self.study.store.list_sessions()), snapshot["sessions"])

        # Explicit opt-in policy restores only the provisional fallback (not verification bypass).
        enable_provisional(self.root)
        with quiet():
            self.study.sync()
        opt_in = self.study.preflight(TARGET)
        self.assertTrue(opt_in["knowledge_pack"]["grounding"]["provisional_instruction_allowed"])
        opt_ready = self.study.readiness(TARGET, mode="learn")
        self.assertTrue(opt_ready["ready"])
        self.assertTrue(opt_ready["provisional_instruction_allowed"])
        self.assertTrue(opt_ready["targets"][0]["provisional"])
        self.assertTrue(opt_ready["warnings"])
        session = self.study.start("learn", [TARGET])
        self.assertIsNone(session["knowledge_packs"][TARGET])
        self.study.note(TARGET, "Provisional ungrounded note", sources=["POSTGRES-TUTORIAL"])
        self.study.assess(TARGET, 2, "Provisional check", "answer", "recall", 0, None)
        pending = self.study.verify_session()
        checks = {check["id"]: check for check in pending["automated_checks"]}
        self.assertFalse(checks["knowledge_pack_grounding"]["passed"])
        approved = self.study.verify_session(reviewer_result=_session_review(self.study))
        self.assertEqual(approved["status"], "failed")
        self.assertFalse(approved["verified"])
        with self.assertRaises(ValueError):
            self.study.finish("cannot normally finish provisional")
        self.assertEqual(self.study.finish("interrupted", interrupted=True)["status"], "interrupted")

    def test_interview_readiness_scope_terminology_gate_binding_and_research_remediation(self):
        ensure_reviewed_pack(self.study, TARGET)
        self.study.glossary_add(
            "db", "DBMS", "Software that manages shared structured data centrally.",
            "must-know", TARGET, ["POSTGRES-TUTORIAL"],
            backfill=True, session_id="seed", timestamp="2026-01-01T00:00:00Z",
        )
        self.study.content_set_status("glossary:db:dbms", "approved", "reviewer", "checked term")
        ready = self.study.readiness(TARGET, mode="interview")
        self.assertTrue(ready["ready"], ready["blocked_reasons"])
        item = ready["targets"][0]
        self.assertTrue(item["knowledge_pack"]["trusted"])
        self.assertIsNotNone(item["knowledge_pack"]["binding"])
        self.assertIsInstance(item["canonical_pack"], dict)
        self.assertEqual(item["scope"]["target"], TARGET)
        self.assertTrue(item["scope"]["core_concepts"])
        self.assertTrue(item["scope"]["outcomes"])
        self.assertIn("interview_ready", item["scope"]["outcomes"])
        terminology = item["terminology"]
        self.assertEqual(terminology["subject"], "db")
        self.assertTrue(terminology["trusted_only"])
        self.assertIn("DBMS", [term["term"] for term in terminology["terms"]])
        dbms_term = next(term for term in terminology["terms"] if term["term"] == "DBMS")
        self.assertEqual(dbms_term["term_id"], canonical_term_id("db", "DBMS"))
        self.assertIn("target", dbms_term["relations"])

        session = self.study.start("interview", [TARGET])
        self.assertEqual(session["mode"], "interview")
        self.assertEqual(session["knowledge_packs"][TARGET], self.study.current_pack_binding(TARGET))
        self.study.assess(
            TARGET, 2, "Interview check", "answer", "recall", 0, None, context="interview",
        )
        last = self.study.progress["subtopics"][TARGET]["history"][-1]
        self.assertEqual(last["knowledge_pack"]["pack_id"], TARGET)
        self.study.finish("interview interrupted", interrupted=True)

        # Missing pack blocks interview readiness with research remediation and scope/terminology context.
        blocked = self.study.readiness(NEXT, mode="interview")
        self.assertFalse(blocked["ready"])
        blocked_item = blocked["targets"][0]
        self.assertIn("no_current_trusted_knowledge_pack", blocked["blocked_reason_codes"])
        self.assertIn("research", " ".join(blocked["blocked_reasons"]).lower())
        self.assertIsNone(blocked_item["canonical_pack"])
        self.assertEqual(blocked_item["scope"]["target"], NEXT)
        self.assertIn("terminology", blocked_item)
        self.assertIn("run_research_workflow", {a["action"] for a in blocked["remediation"]})
        snapshot = self.state_snapshot()
        with self.assertRaises(ValueError) as error:
            self.study.start("interview", [NEXT])
        self.assertIn("research", str(error.exception).lower())
        self.assertIn("trusted", str(error.exception).lower())
        self.assertIsNone(self.study.current_session())
        self.assertEqual(self.study.store.state_version(), snapshot["version"])
        self.assertEqual(len(self.study.activity()), snapshot["events"])
        self.assertEqual(len(self.study.store.list_sessions()), snapshot["sessions"])

        # Multi-target interview start is atomic when one target is unpacked.
        snapshot = self.state_snapshot()
        with self.assertRaises(ValueError):
            self.study.start("interview", [TARGET, NEXT])
        self.assertIsNone(self.study.current_session())
        self.assertEqual(self.study.store.state_version(), snapshot["version"])
        self.assertEqual(len(self.study.activity()), snapshot["events"])

        code, out, err = self.run_cli("readiness", "--target", TARGET, "--mode", "interview", "--json")
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertTrue(payload["ready"])
        self.assertEqual(payload["targets"][0]["scope"]["target"], TARGET)
        self.assertTrue(payload["targets"][0]["terminology"]["terms"])
        code, out, err = self.run_cli("readiness", "--target", NEXT, "--mode", "interview", "--json")
        self.assertEqual(code, 0, err)
        self.assertFalse(json.loads(out)["ready"])

    def test_taught_ledger_scope_validation_preview_and_no_mastery_effect(self):
        self.start_ready_learn(TARGET)
        self.study.assess(TARGET, 2, "Taught check", "answer", "recall", 0, None)
        self.study.glossary_add(
            "db", "DBMS", "Software that manages shared structured data centrally.",
            "must-know", TARGET, ["POSTGRES-TUTORIAL"],
        )
        self.study.finish("lesson interrupted", interrupted=True)
        self.study.content_set_status("glossary:db:dbms", "approved", "reviewer", "checked term")
        # Quarantined glossary material must never enter taught/allowed concepts.
        self.study.glossary_add(
            "db", "Frame", "Legacy generated frame definition.",
            "must-know", TARGET, ["POSTGRES-TUTORIAL"],
            backfill=True, session_id="legacy-session", timestamp="2026-01-02T00:00:00Z",
        )
        self.study.content_set_status("glossary:db:frame", "quarantined", "reviewer", "unverified legacy")

        readiness = self.study.readiness(TARGET, mode="revise")
        ledger = readiness["targets"][0]["taught_ledger"]
        self.assertIn(f"outcome:{TARGET}:interview_ready", ledger["allowed_concepts"])
        self.assertIn("term:db:dbms", ledger["allowed_concepts"])
        self.assertIn("term:<subject>", ledger["canonicalization"])
        self.assertNotIn("term:db:frame", ledger["allowed_concepts"])
        self.assertIn("term:db:dbms", ledger["allowed_terms"])
        self.assertTrue(ledger["assessment_concepts"])
        self.assertEqual(ledger["glossary_terms"][0]["id"], "term:db:dbms")
        self.assertIn("pack:fixture:0", ledger["allowed_concepts"])
        self.assertEqual(normalize_ledger_id("term:DB:DBMS"), "term:db:dbms")

        self.study.start("revise", [TARGET])

        def stale_entry():
            return self.study.progress["subtopics"][TARGET]

        def metrics():
            entry = stale_entry()
            return {
                key: entry.get(key)
                for key in (
                    "mastery", "confidence", "assessments", "recall_streak", "lapses",
                    "retention_reviews", "prepared_evidence", "next_review_at",
                    "last_assessed_at", "last_score",
                )
            }

        before = metrics()
        events_before = len(self.study.activity())
        with self.assertRaises(ValueError) as error:
            self.study.assess(
                TARGET, 4, "Out of scope", "answer", "retention", 0, None,
                concept="term:db:frame", context="retention",
            )
        message = str(error.exception)
        self.assertIn("allowed concepts", message)
        self.assertIn("term:db:dbms", message)
        self.assertIn("--preview", message)
        self.assertEqual(metrics(), before)
        self.assertEqual(len(self.study.activity()), events_before)

        code, _out, err = self.run_cli(
            "assess", "--target", TARGET, "--score", "4", "--question", "CLI out of scope",
            "--concept", "term:db:frame", "--kind", "retention", "--context", "retention",
        )
        self.assertEqual(code, 2)
        self.assertIn("allowed concepts", err)
        self.assertEqual(metrics(), before)

        # Canonical glossary term IDs are accepted case-insensitively.
        self.study.assess(
            TARGET, 3, "Canonical term match", "answer", "application", 0, None,
            concept="term:DB:DBMS", context="formative",
        )
        current = stale_entry()
        self.assertEqual(current["history"][-1]["concepts"], ["term:db:dbms"])
        self.assertEqual(current["history"][-1]["concept"], "term:db:dbms")

        # Preview is allowed out of scope, forced diagnostic, and never changes metrics/scheduling.
        before_preview = metrics()
        history_len = len(stale_entry()["history"])
        score_before = stale_entry().get("last_score")
        events_before = len(self.study.activity())
        self.study.assess(
            TARGET, 4, "Unattached preview", "brief definition", "retention", 0, None,
            concept="term:db:frame", context="retention", preview=True,
        )
        self.assertEqual(metrics(), before_preview)
        updated_entry = stale_entry()
        self.assertEqual(len(updated_entry["history"]), history_len + 1)
        last = updated_entry["history"][-1]
        self.assertEqual(last["context"], "diagnostic")
        self.assertTrue(last["preview"])
        self.assertFalse(last["retention_credit"])
        self.assertFalse(last["prepared_eligible"])
        self.assertEqual(last["concept"], "term:db:frame")
        self.assertEqual(updated_entry.get("last_score"), score_before)
        event = self.study.activity()[-1]
        self.assertEqual(event["type"], "assessment")
        self.assertTrue(event["data"]["preview"])
        self.assertEqual(event["data"]["context"], "diagnostic")
        scope_events = [
            item for item in self.study.activity() if item["type"] == "scope_preview"
        ]
        self.assertEqual(len(scope_events), 1)
        self.assertEqual(self.study.activity()[-2]["type"], "scope_preview")
        self.assertEqual(len(self.study.activity()), events_before + 2)

        # CLI preview works and remains diagnostic without mastery/scheduling changes.
        before_cli_preview = metrics()
        code, out, err = self.run_cli(
            "assess", "--target", TARGET, "--score", "4", "--question", "CLI preview",
            "--concept", "term:db:frame", "--kind", "retention", "--context", "retention",
            "--preview",
        )
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertEqual(payload["history"][-1]["context"], "diagnostic")
        self.assertTrue(payload["history"][-1]["preview"])
        self.assertFalse(payload["history"][-1]["retention_credit"])
        self.assertEqual(metrics(), before_cli_preview)
        refreshed = self.study.readiness(TARGET, mode="revise")
        self.assertNotIn("term:db:frame", refreshed["targets"][0]["taught_ledger"]["allowed_concepts"])
        self.study.finish("revise interrupted", interrupted=True)

    def test_content_list_and_show_mark_quarantine_draft_and_trusted_teaching_fields(self):
        self.start_ready_learn(TARGET)
        self.study.note(TARGET, "Draft note text.", sources=["POSTGRES-TUTORIAL"])
        self.study.flashcard(TARGET, "Draft card?", "Draft answer.", sources=["POSTGRES-TUTORIAL"])
        self.study.finish("interrupted", interrupted=True)
        items = self.study.content_list(target=TARGET)
        self.assertTrue(items)
        for item in items:
            self.assertEqual(item["status"], "draft")
            self.assertFalse(item["trusted"])
            self.assertFalse(item["teaching_allowed"])
            self.assertEqual(item["trust_label"], "non_teaching_draft")
            self.assertIn("NOT teaching material", item["teaching_note"])
        self.assertEqual(self.study.content_list(target=TARGET, trusted_only=True), [])
        note = next(item for item in items if item["content_type"] == "note")
        shown = self.study.content_show(note["content_id"])
        self.assertFalse(shown["teaching_allowed"])
        self.assertEqual(shown["trust_label"], "non_teaching_draft")
        self.assertIn("NOT teaching material", shown["teaching_note"])

        code, out, err = self.run_cli("content", "list", "--target", TARGET, "--json")
        self.assertEqual(code, 0, err)
        listed = json.loads(out)
        self.assertTrue(all(item["teaching_allowed"] is False for item in listed))
        self.assertTrue(all("NOT teaching material" in item["teaching_note"] for item in listed))
        code, out, err = self.run_cli("content", "list", "--target", TARGET)
        self.assertEqual(code, 0, err)
        self.assertIn("NON-TEACHING", out)
        self.assertIn("NOT teaching material", out)

        # Approval of pack-bound content makes it teaching-allowed and visible to --trusted.
        self.study.content_set_status(note["content_id"], "approved", "reviewer", "checked note")
        approved = self.study.content_show(note["content_id"])
        self.assertTrue(approved["trusted"])
        self.assertTrue(approved["teaching_allowed"])
        self.assertEqual(approved["trust_label"], "trusted_teaching")
        self.assertIn("Teaching material", approved["teaching_note"])
        trusted_items = self.study.content_list(target=TARGET, trusted_only=True)
        self.assertEqual([item["content_id"] for item in trusted_items], [note["content_id"]])
        code, out, err = self.run_cli("content", "list", "--target", TARGET, "--trusted")
        self.assertEqual(code, 0, err)
        self.assertIn("TEACHING_ALLOWED", out)
        self.assertNotIn(note["content_id"].split(":")[0] + ":fake", out)

        # Quarantine removes teaching_allowed while preserving the review workflow record.
        self.study.content_set_status(note["content_id"], "quarantined", "reviewer", "reopened issue")
        quarantined = self.study.content_show(note["content_id"])
        self.assertFalse(quarantined["teaching_allowed"])
        self.assertFalse(quarantined["trusted"])
        self.assertEqual(quarantined["trust_label"], "non_teaching_quarantined")
        self.assertIn("NOT teaching material", quarantined["teaching_note"])
        code, out, err = self.run_cli("content", "show", "--id", note["content_id"])
        self.assertEqual(code, 0, err)
        show_payload = json.loads(out)
        self.assertFalse(show_payload["teaching_allowed"])
        self.assertIn("NOT teaching material", show_payload["teaching_note"])

    def test_readiness_research_handoff_gap_rules_and_docs_parity(self):
        policy = json.loads((PROJECT / "policy.json").read_text(encoding="utf-8"))
        self.assertIs(policy["knowledge_packs"]["allow_provisional_instruction"], False)
        parser_text = build_parser_help()
        self.assertIn("readiness", parser_text)
        agents = (PROJECT / "AGENTS.md").read_text(encoding="utf-8")
        for token in (
            "| `readiness` |", "--preview", "teaching_allowed", "trust_label",
            "NOT teaching material", "run the research workflow", "fresh independent read-only reviewer",
            "maintainer", "taught-concept ledger", "never self-approve",
        ):
            self.assertIn(token, agents, token)
        for relative in (
            ".agents/skills/learn/SKILL.md",
            ".agents/skills/revise/SKILL.md",
            ".agents/skills/coach/SKILL.md",
            ".agents/skills/research/SKILL.md",
            "workflows/session-protocol.md",
            "KNOWLEDGE_PACKS.md",
            "RULEBOOK.md",
            "README.md",
            "GUIDE.md",
        ):
            text = (PROJECT / relative).read_text(encoding="utf-8")
            self.assertIn("readiness", text, relative)
            self.assertIn("research", text.lower(), relative)
            self.assertIn("fresh independent", text.lower(), relative)
            self.assertIn("maintainer", text.lower(), relative)
        for relative in (".agents/skills/interview/SKILL.md", ".agents/skills/learn/SKILL.md",
                         ".agents/skills/revise/SKILL.md", "workflows/session-protocol.md"):
            text = (PROJECT / relative).read_text(encoding="utf-8").lower()
            self.assertIn("not teaching material", text, relative)
            self.assertIn("unattached preview", text, relative)
            self.assertIn("follow-up", text, relative)
        protocol = (PROJECT / "workflows/session-protocol.md").read_text(encoding="utf-8")
        self.assertIn("assess --preview", protocol)
        self.assertIn("taught", protocol.lower())
        interview_skill = (PROJECT / ".agents/skills/interview/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("readiness --target", interview_skill)
        self.assertIn("scope/terminology", interview_skill)
        self.assertIn("--preview", protocol)


def build_parser_help() -> str:
    from study import build_parser
    parser = build_parser()
    top = parser.format_help()
    sub = parser._subparsers._group_actions[0].choices
    readiness = sub["readiness"].format_help()
    return top + "\n" + readiness


if __name__ == "__main__":
    unittest.main()
