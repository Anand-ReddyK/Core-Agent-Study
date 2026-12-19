import contextlib
import hashlib
import io
import json
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from study import (  # noqa: E402
    PREFLIGHT_DEPTHS,
    PREFLIGHT_SCHEMA_VERSION,
    Study,
    StudyStore,
    build_parser,
    main,
    parity_report,
    write_json,
)
from study_lib.store import StoreError  # noqa: E402
from tests.pack_fixtures import build_fixture_pack, ensure_reviewed_pack  # noqa: E402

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
PREPARED_TARGET = "db.foundations.architecture"
SAFE_PRACTICAL_TARGET = "db.modeling.er"
OTHER_TARGET = "os.foundations.role"


def quiet():
    return contextlib.redirect_stdout(io.StringIO())


class PreflightTestCase(unittest.TestCase):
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
            for target in (TARGET, NEXT, PREPARED_TARGET, SAFE_PRACTICAL_TARGET, OTHER_TARGET):
                ensure_reviewed_pack(self.study, target)

    def tearDown(self):
        self.temporary.cleanup()

    def run_cli(self, *args):
        out = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(list(args), self.root)
        return code, out.getvalue(), err.getvalue()

    def satisfy_prerequisites(self, target, mastery=2.0):
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        changed = False
        for prerequisite in self.study.index[target][2].get("prerequisites", []):
            entry = self.study.progress["subtopics"][prerequisite]
            if not entry.get("assessments") or entry.get("mastery", 0) < 2:
                entry.update({
                    "assessments": 1,
                    "mastery": mastery,
                    "last_score": mastery,
                    "last_assessed_at": now,
                })
                changed = True
        if changed:
            self.study.save_progress()

    def start_ready(self, target, depth=None):
        self.satisfy_prerequisites(target)
        record = self.study.preflight(target, depth or "safe")
        session = self.study.start("learn", [target], depth=depth)
        return record, session

    def test_preflight_output_contract_versioned_record_event_and_human_json(self):
        self.study.glossary_add(
            "db", "DBMS", "Software that manages shared structured data centrally.",
            "must-know", TARGET, ["POSTGRES-TUTORIAL"],
            aliases=["Database Management System"],
            avoid=[{"term": "database", "why": "Use DBMS for the managing system."}],
            backfill=True, session_id="seed", timestamp="2026-01-01T00:00:00Z",
        )
        approve_content_for_test(self.study, "glossary:db:dbms")
        notes_dir = self.root / "notes/db/db.foundations"
        notes_dir.mkdir(parents=True)
        (notes_dir / f"{TARGET}.md").write_text(
            "# DBMS purpose and advantages\n\n## 2026-01-02T00:00:00Z\n\n"
            "A DBMS centralizes integrity, concurrency, and recovery.\n",
            encoding="utf-8",
        )
        self.study.content_migrate_legacy()
        approve_content_for_test(
            self.study, f"note-file:notes/db/db.foundations/{TARGET}.md"
        )
        self.study.log_activity(
            None, "assessment", "Why is a DBMS better than files?",
            [TARGET], {"score": 1, "answer_summary": "Only mentioned speed.",
                       "kind": "recall", "hints": 1, "concept": "outcome:db.foundations.purpose:interview_ready"},
            timestamp="2026-01-02T00:00:00Z",
        )
        entry = self.study.progress["subtopics"][TARGET]
        entry["lapses"] = 1
        entry["history"] = [{
            "session_id": "old", "timestamp": "2026-01-02T00:00:00Z",
            "score": 1, "kind": "recall", "hints": 1,
        }]
        self.study.save_progress()
        progress_before = self.study.store.get_progress()

        code, out, err = self.run_cli("preflight", "--target", TARGET)
        self.assertEqual(code, 0, err)
        for expected in (
            "Preflight", TARGET, "Safe Target", "Prerequisites", "Sources:",
            "Knowledge pack", "Glossary", "Previous context", "Scope:",
            "Assessment blueprint", "Pacing:", "Visuals:",
            "outcome:db.foundations.purpose:interview_ready",
            "outcome:db.foundations.purpose:prepared",
            "preview:os.sync.races",
        ):
            self.assertIn(expected, out, expected)

        store = StudyStore(self.root)
        history = store.list_preflights(TARGET)
        self.assertEqual(len(history), 1)
        record = history[0]
        self.assertEqual(record["schema_version"], PREFLIGHT_SCHEMA_VERSION)
        self.assertEqual(record["version"], 1)
        self.assertEqual(record["depth"], "safe")
        self.assertTrue(record["preflight_id"].startswith("pf-"))
        for section in (
            "curriculum", "safe_target", "prerequisites", "sources", "knowledge_pack",
            "glossary", "previous_context", "scope", "assessment_blueprint",
            "pacing", "visuals", "fingerprint", "context_checksums", "decision",
        ):
            self.assertIn(section, record)
        curriculum = record["curriculum"]
        self.assertEqual(curriculum["tier"], "core")
        self.assertFalse(curriculum["safe_practical"])
        self.assertEqual(curriculum["depth"]["effective"], "interview-ready")
        self.assertTrue(curriculum["safe_target"]["within_safe_target"])
        self.assertFalse(curriculum["safe_target"]["exceeds_safe_target"])
        self.assertIn("interview_ready", curriculum["outcomes"])
        self.assertIn("prepared", curriculum["outcomes"])
        self.assertEqual(record["decision"], "ready")
        self.assertEqual(record["prerequisites"]["decision"], "ready")

        sources = {item["id"]: item for item in record["sources"]["all"]}
        self.assertEqual(sources["POSTGRES-TUTORIAL"]["evidence_quality"], "primary")
        self.assertIn("postgresql.org", sources["POSTGRES-TUTORIAL"]["url"])
        self.assertEqual(sources["GFG-DBMS-QUESTIONS"]["evidence_quality"], "aggregator")

        knowledge = record["knowledge_pack"]
        self.assertEqual(knowledge["status"], "trusted")
        self.assertEqual(knowledge["integration_version"], 2)
        self.assertTrue(knowledge["trusted"])
        self.assertEqual(knowledge["pack_id"], TARGET)
        self.assertEqual(knowledge["revision"], 1)
        self.assertEqual(knowledge["pack"]["pack_id"], TARGET)
        self.assertEqual(knowledge["boundary"]["schema_version"], 1)
        self.assertEqual(knowledge["boundary"]["integration_version"], 2)
        self.assertEqual(knowledge["grounding"]["mode"], "reviewed_pack")
        self.assertIsNone(knowledge["fallback"])

        glossary = record["glossary"]
        self.assertEqual(glossary["count"], 1)
        self.assertEqual(glossary["terms"][0]["term"], "DBMS")
        self.assertEqual(glossary["terms"][0]["relations"], ["target"])
        self.assertEqual(glossary["terms"][0]["avoid"][0]["term"], "database")

        previous = record["previous_context"]
        self.assertTrue(previous["notes_exists"])
        self.assertIn("centralizes integrity", previous["notes_excerpt"])
        self.assertEqual(len(previous["misconceptions"]), 1)
        self.assertEqual(previous["misconceptions"][0]["question"], "Why is a DBMS better than files?")
        self.assertIn("lapses:1", previous["evidence"]["flags"])

        scope = record["scope"]
        core_ids = [item["id"] for item in scope["core"]]
        deferred_ids = [item["id"] for item in scope["deferred"]]
        preview_ids = [item["id"] for item in scope["preview_only"]]
        self.assertIn(f"outcome:{TARGET}:interview_ready", core_ids)
        self.assertIn(f"outcome:{TARGET}:prepared", deferred_ids)
        self.assertTrue(all(item["assessable"] for item in scope["core"]))
        self.assertTrue(all(not item["assessable"] for item in scope["deferred"]))
        self.assertTrue(all(not item["assessable"] for item in scope["preview_only"]))
        self.assertIn("preview:os.sync.races", preview_ids)

        blueprint = record["assessment_blueprint"]
        self.assertEqual(blueprint["approved_concepts"], [f"outcome:{TARGET}:interview_ready"])
        self.assertEqual(blueprint["default_concept"], f"outcome:{TARGET}:interview_ready")
        self.assertEqual(len(blueprint["items"]), 1)
        self.assertEqual(blueprint["items"][0]["outcome"], "interview_ready")
        self.assertEqual(blueprint["items"][0]["target_level"], 2)
        self.assertEqual(blueprint["items"][0]["kind"], "recall")
        self.assertEqual(blueprint["items"][0]["knowledge_pack_grounding"], "reviewed_pack")
        self.assertEqual(blueprint["items"][0]["knowledge_pack_claim_ids"], ["C-TEST-1"])
        self.assertEqual(blueprint["knowledge_pack"]["pack_id"], TARGET)

        pacing = record["pacing"]
        self.assertEqual(pacing["budget_minutes"], 30)
        minutes = [item["at_minute"] for item in pacing["checkpoints"]]
        self.assertEqual(minutes, sorted(minutes))
        self.assertEqual(len(set(minutes)), len(minutes))
        self.assertGreaterEqual(len(minutes), 3)

        visuals = record["visuals"]
        self.assertTrue(visuals["available"])
        self.assertIn("retrieval-card", visuals["suggested_patterns"])
        for pattern in visuals["patterns"]:
            self.assertTrue(pattern["good_for"])
            self.assertTrue(pattern["not_good_for"])

        event = self.study.activity()[-1]
        self.assertEqual(event["type"], "preflight")
        self.assertEqual(event["mode"], "standalone")
        self.assertEqual(event["targets"], [TARGET])
        self.assertEqual(event["subjects"], ["db"])
        self.assertEqual(event["data"]["preflight_id"], record["preflight_id"])
        self.assertEqual(event["data"]["version"], 1)
        self.assertEqual(event["data"]["schema_version"], PREFLIGHT_SCHEMA_VERSION)
        self.assertEqual(event["data"]["decision"], "ready")
        self.assertEqual(event["data"]["scope"]["core"], core_ids)

        # Recording preflight is not learning evidence.
        after_progress = self.study.store.get_progress()
        self.assertEqual(after_progress["subtopics"][TARGET]["mastery"], progress_before["subtopics"][TARGET]["mastery"])
        self.assertEqual(after_progress["subtopics"][TARGET]["assessments"], 0)

        # Machine-readable JSON with idempotent retry.
        code, out1, err = self.run_cli(
            "preflight", "--target", TARGET, "--json", "--request-id", "pf-json-1"
        )
        self.assertEqual(code, 0, err)
        payload1 = json.loads(out1)
        version_two = payload1["version"]
        self.assertEqual(version_two, 2)
        events_after = len(self.study.activity())
        code, out2, err = self.run_cli(
            "preflight", "--target", TARGET, "--json", "--request-id", "pf-json-1"
        )
        self.assertEqual(code, 0, err)
        payload2 = json.loads(out2)
        self.assertEqual(payload2["preflight_id"], payload1["preflight_id"])
        self.assertEqual(payload2["version"], version_two)
        self.assertEqual(len(self.study.activity()), events_after)
        history = store.list_preflights(TARGET)
        self.assertEqual([item["version"] for item in history], [1, 2])
        self.assertEqual(store.get_current_preflight(TARGET)["version"], 2)
        with store._read_connection() as repo:
            current_flags = [
                row["current"] for row in repo.conn.execute(
                    "SELECT current FROM preflights WHERE target = ? ORDER BY version", (TARGET,)
                ).fetchall()
            ]
        self.assertEqual(current_flags, [0, 1])
        self.assertEqual(self.study.validate(), [])

    def test_unknown_target_invalid_depth_and_safe_target_tier_constraints(self):
        code, _, err = self.run_cli("preflight", "--target", "db.nope.missing")
        self.assertEqual(code, 2)
        self.assertIn("unknown subtopic", err)
        self.assertEqual(self.study.preflight_history(), [])
        self.assertFalse(any(event["type"] == "preflight" for event in self.study.activity()))
        with self.assertRaises(ValueError):
            self.study.preflight(TARGET, "invalid-depth")
        with self.assertRaises(ValueError):
            self.study.preflight(PREPARED_TARGET, "safe")
        self.assertEqual(self.study.preflight_history(), [])

        record = self.study.preflight(PREPARED_TARGET, "prepared")
        self.assertEqual(record["curriculum"]["tier"], "prepared")
        self.assertEqual(record["curriculum"]["depth"]["requested"], "prepared")
        self.assertEqual(record["curriculum"]["depth"]["effective"], "prepared")
        self.assertTrue(record["curriculum"]["depth"]["explicit_override"])
        self.assertTrue(record["curriculum"]["safe_target"]["exceeds_safe_target"])
        self.assertFalse(record["curriculum"]["safe_target"]["within_safe_target"])
        self.assertEqual(
            set(record["assessment_blueprint"]["approved_concepts"]),
            {
                f"outcome:{PREPARED_TARGET}:interview_ready",
                f"outcome:{PREPARED_TARGET}:prepared",
            },
        )
        self.assertEqual(record["decision"], "blocker")  # prerequisite purpose is unassessed

    def test_start_learn_requires_valid_preflight_for_every_target_and_depth(self):
        with self.assertRaises(ValueError) as error:
            self.study.start("learn", [TARGET])
        self.assertIn("no recorded lesson preflight", str(error.exception))
        self.assertIsNone(self.study.current_session())

        self.study.preflight(TARGET)
        with self.assertRaises(ValueError) as error:
            self.study.start("learn", [TARGET, OTHER_TARGET])
        self.assertIn(OTHER_TARGET, str(error.exception))
        self.assertIsNone(self.study.current_session())

        self.study.preflight(OTHER_TARGET)
        session = self.study.start("learn", [TARGET, OTHER_TARGET])
        self.assertEqual(set(session["preflight_ids"]), {TARGET, OTHER_TARGET})
        self.assertEqual(len(session["preflights"]), 2)
        self.assertEqual(session["depth"], "safe")
        finish_verified(self.study, "multi-target lesson")

        # Wrong depth is refused and requires a matching preflight refresh.
        with self.assertRaises(ValueError) as error:
            self.study.start("learn", [TARGET], depth="prepared")
        self.assertIn("depth 'safe'", str(error.exception))
        self.assertIsNone(self.study.current_session())
        self.study.preflight(TARGET, "prepared")
        with self.assertRaises(ValueError) as error:
            self.study.start("learn", [TARGET], depth="interview-ready")
        self.assertIn("depth 'prepared'", str(error.exception))
        session = self.study.start("learn", [TARGET], depth="prepared")
        self.assertEqual(session["depth"], "prepared")
        self.assertEqual(session["preflights"][0]["depth"], "prepared")
        finish_verified(self.study, "prepared-depth lesson")

        # Non-learn modes do not require lesson preflight.
        interview = self.study.start("interview", [NEXT])
        self.assertEqual(interview["mode"], "interview")
        finish_verified(self.study, "interview")
        revise = self.study.start("revise", [TARGET])
        self.assertEqual(revise["mode"], "revise")
        finish_verified(self.study, "revise")

    def test_stale_preflight_on_target_source_policy_manifest_and_scope_changes(self):
        self.study.preflight(TARGET)
        session = self.study.start("learn", [TARGET])
        finish_verified(self.study, "initial lesson")

        def rewrite_json(name, mutate):
            path = self.root / name
            data = json.loads(path.read_text(encoding="utf-8"))
            mutate(data)
            write_json(path, data)

        def target_subtopic(curriculum):
            return curriculum["subjects"][0]["topics"][0]["subtopics"][0]

        # Target outcome definition change (curriculum sync).
        rewrite_json("curriculum.json", lambda data: target_subtopic(data)["outcomes"].__setitem__(
            "interview_ready", "Explain DBMS purpose with integrity and concurrency examples."
        ))
        with quiet():
            self.study.sync()
        with self.assertRaises(ValueError) as error:
            self.study.start("learn", [TARGET])
        self.assertIn("stale", str(error.exception))
        self.assertIn("target_definition", str(error.exception))
        self.assertEqual(self.study.validate(), [])  # stale preflight is structurally valid
        refreshed = self.study.preflight(TARGET)
        self.assertEqual(refreshed["version"], 2)
        self.assertIn("integrity and concurrency", refreshed["curriculum"]["outcomes"]["interview_ready"])
        with quiet():
            ensure_reviewed_pack(self.study, TARGET)
        self.study.preflight(TARGET)
        self.study.start("learn", [TARGET])
        finish_verified(self.study, "refreshed outcome lesson")

        # Structured source record change (authoritative SQLite registry).
        original_source = self.study.get_source("POSTGRES-TUTORIAL")
        self.study.update_source(
            "POSTGRES-TUTORIAL",
            {"use": original_source["use"] + " Durability notes."},
        )
        with self.assertRaises(ValueError) as error:
            self.study.start("learn", [TARGET])
        self.assertIn("stale", str(error.exception))
        self.assertIn("sources", str(error.exception))
        with quiet():
            ensure_reviewed_pack(self.study, TARGET)
        self.study.preflight(TARGET)
        self.study.start("learn", [TARGET])
        finish_verified(self.study, "refreshed source lesson")
        self.study.update_source("POSTGRES-TUTORIAL", {"use": original_source["use"]})

        # Curriculum source_ids change.
        rewrite_json("curriculum.json", lambda data: target_subtopic(data)["source_ids"].append("OSTEP"))
        with quiet():
            self.study.sync()
        with self.assertRaises(ValueError) as error:
            self.study.start("learn", [TARGET])
        self.assertIn("sources", str(error.exception))
        with quiet():
            ensure_reviewed_pack(self.study, TARGET)
        self.study.preflight(TARGET)
        self.study.start("learn", [TARGET])
        finish_verified(self.study, "refreshed source ids lesson")

        # Policy pacing change (pacing thresholds are owned by policy.pacing).
        rewrite_json(
            "policy.json",
            lambda data: data["pacing"].update({
                "default_minutes": 40,
                "checkpoint_minutes": 30,
                "hard_limit_minutes": 45,
            }),
        )
        with quiet():
            self.study.sync()
        with self.assertRaises(ValueError) as error:
            self.study.start("learn", [TARGET])
        self.assertIn("policy", str(error.exception))
        refreshed = self.study.preflight(TARGET)
        self.assertEqual(refreshed["pacing"]["budget_minutes"], 40)
        self.assertEqual(refreshed["pacing"]["checkpoint_minutes"], 30)
        self.assertEqual(refreshed["pacing"]["hard_limit_minutes"], 45)
        self.study.start("learn", [TARGET])
        finish_verified(self.study, "refreshed policy lesson")

        # Visual library manifest change.
        manifest_path = self.root / "artifacts/library/manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["philosophy"] = manifest["philosophy"] + " Updated guidance."
        write_json(manifest_path, manifest)
        with self.assertRaises(ValueError) as error:
            self.study.start("learn", [TARGET])
        self.assertIn("visual_library", str(error.exception))
        self.study.preflight(TARGET)
        self.study.start("learn", [TARGET])
        finish_verified(self.study, "refreshed manifest lesson")

        # Scope change (safe_practical toggled) invalidates and changes scope shape.
        rewrite_json("curriculum.json", lambda data: target_subtopic(data).__setitem__("safe_practical", True))
        with quiet():
            self.study.sync()
        with self.assertRaises(ValueError) as error:
            self.study.start("learn", [TARGET])
        self.assertIn("target_definition", str(error.exception))
        with quiet():
            ensure_reviewed_pack(self.study, TARGET)
        refreshed = self.study.preflight(TARGET)
        self.assertTrue(refreshed["curriculum"]["safe_practical"])
        self.assertEqual(refreshed["curriculum"]["depth"]["effective"], "prepared")
        self.assertEqual(
            set(refreshed["assessment_blueprint"]["approved_concepts"]),
            {f"outcome:{TARGET}:interview_ready", f"outcome:{TARGET}:prepared"},
        )
        self.study.start("learn", [TARGET])
        finish_verified(self.study, "safe practical lesson")

        # A separate long-lived Study detects curriculum staleness from the database.
        other = Study(self.root)
        other.preflight(TARGET)
        rewrite_json("curriculum.json", lambda data: target_subtopic(data)["outcomes"].__setitem__(
            "interview_ready", "Updated outcome read by another writer."
        ))
        with quiet():
            other.sync()
        with self.assertRaises(ValueError) as error:
            self.study.start("learn", [TARGET])
        self.assertIn("stale", str(error.exception))

    def test_changed_depth_scope_expert_extension_and_safe_practical(self):
        first = self.study.preflight(TARGET, "interview-ready")
        self.assertEqual(first["scope"]["core"][0]["outcome"], "interview_ready")
        self.assertIn(f"outcome:{TARGET}:prepared", [item["id"] for item in first["scope"]["deferred"]])
        self.assertIn(f"outcome:{TARGET}:expert_extension", [item["id"] for item in first["scope"]["deferred"]])
        self.study.start("learn", [TARGET], depth="interview-ready")
        self.study.assess(TARGET, 2, "Explain DBMS purpose", "answer", "recall", 0, None)
        finish_verified(self.study, "interview-ready lesson")

        prepared = self.study.preflight(TARGET, "prepared")
        self.assertEqual(prepared["version"], 2)
        self.assertEqual(
            {item["outcome"] for item in prepared["scope"]["core"]},
            {"interview_ready", "prepared"},
        )
        self.assertNotIn(f"outcome:{TARGET}:prepared", [item["id"] for item in prepared["scope"]["deferred"]])
        self.assertEqual(
            {item["kind"] for item in prepared["assessment_blueprint"]["items"]},
            {"recall", "application"},
        )
        self.assertEqual(prepared["assessment_blueprint"]["items"][1]["target_level"], 3)
        with self.assertRaises(ValueError):
            self.study.start("learn", [TARGET], depth="interview-ready")
        self.study.start("learn", [TARGET])  # current preflight depth is prepared
        self.study.assess(
            TARGET, 3, "Apply DBMS choice to a scenario", "reasoning", "application", 0, None,
            concept=f"outcome:{TARGET}:prepared",
        )
        finish_verified(self.study, "prepared lesson")
        self.assertEqual(self.study.preflight_history(TARGET)[0]["version"], 1)
        self.assertEqual(self.study.get_preflight(first["preflight_id"])["depth"], "interview-ready")

        expert = self.study.preflight(TARGET, "expert")
        self.assertEqual(
            {item["outcome"] for item in expert["scope"]["core"]},
            {"interview_ready", "prepared", "expert_extension"},
        )
        self.assertEqual(expert["scope"]["deferred"], [])
        self.assertIn(
            f"outcome:{TARGET}:expert_extension",
            expert["assessment_blueprint"]["approved_concepts"],
        )
        self.study.start("learn", [TARGET], depth="expert")
        finish_verified(self.study, "expert lesson")

        # Safe Target default for safe_practical includes prepared at level 3.
        self.satisfy_prerequisites(SAFE_PRACTICAL_TARGET)
        safe_practical = self.study.preflight(SAFE_PRACTICAL_TARGET, "safe")
        self.assertTrue(safe_practical["curriculum"]["safe_practical"])
        self.assertEqual(safe_practical["curriculum"]["depth"]["effective"], "prepared")
        self.assertIn(
            f"outcome:{SAFE_PRACTICAL_TARGET}:prepared",
            safe_practical["assessment_blueprint"]["approved_concepts"],
        )
        self.assertTrue(any("prepared practical" in item for item in safe_practical["curriculum"]["safe_target"]["constraints"]))

        shallow = self.study.preflight(SAFE_PRACTICAL_TARGET, "interview-ready")
        self.assertTrue(shallow["curriculum"]["safe_target"]["below_safe_target"])
        self.assertTrue(shallow["curriculum"]["depth"]["explicit_override"])
        self.assertEqual(
            shallow["assessment_blueprint"]["approved_concepts"],
            [f"outcome:{SAFE_PRACTICAL_TARGET}:interview_ready"],
        )
        self.assertIn(
            f"outcome:{SAFE_PRACTICAL_TARGET}:prepared",
            [item["id"] for item in shallow["scope"]["deferred"]],
        )

    def test_missing_prerequisite_blocker_primer_and_evidence_decisions(self):
        blocked = self.study.preflight(NEXT)
        self.assertEqual(blocked["decision"], "blocker")
        self.assertEqual(blocked["prerequisites"]["decision"], "blocker")
        item = blocked["prerequisites"]["items"][0]
        self.assertEqual(item["id"], TARGET)
        self.assertEqual(item["evidence"]["status"], "missing")
        self.assertEqual(item["decision"], "blocker")
        self.assertEqual(len(blocked["prerequisites"]["blocker_plan"]), 1)
        self.assertEqual(blocked["prerequisites"]["primer_plan"], [])
        self.assertEqual(self.study.validate(), [])
        with self.assertRaises(ValueError) as error:
            self.study.start("learn", [NEXT])
        self.assertIn("blocked by missing prerequisite", str(error.exception))
        self.assertIn(TARGET, str(error.exception))
        self.assertIsNone(self.study.current_session())

        # Studied but unassessed prerequisite -> primer, not blocker; start allowed.
        entry = self.study.progress["subtopics"][TARGET]
        entry.update({"study_sessions": 1, "assessments": 0, "mastery": 0})
        self.study.save_progress()
        primer = self.study.preflight(NEXT)
        self.assertEqual(primer["version"], 2)
        self.assertEqual(primer["decision"], "primer")
        self.assertEqual(primer["prerequisites"]["items"][0]["evidence"]["status"], "unassessed")
        self.assertEqual(primer["prerequisites"]["items"][0]["decision"], "primer")
        self.assertEqual(len(primer["prerequisites"]["primer_plan"]), 1)
        self.assertEqual(primer["scope"]["primer_prerequisites"], [TARGET])
        session = self.study.start("learn", [NEXT])
        self.assertEqual(session["preflights"][0]["decision"], "primer")
        finish_verified(self.study, "primer lesson")

        # Weak and stale evidence also choose primer.
        from datetime import datetime, timedelta, timezone
        now = datetime.now(timezone.utc)
        entry = self.study.progress["subtopics"][TARGET]
        entry.update({
            "study_sessions": 1,
            "assessments": 1,
            "mastery": 1.0,
            "last_score": 1.0,
            "last_assessed_at": now.isoformat(timespec="seconds").replace("+00:00", "Z"),
        })
        self.study.save_progress()
        weak = self.study.preflight(NEXT)
        self.assertEqual(weak["decision"], "primer")
        self.assertEqual(weak["prerequisites"]["items"][0]["evidence"]["status"], "weak")

        entry = self.study.progress["subtopics"][TARGET]
        entry.update({
            "mastery": 2.0,
            "last_score": 2.0,
            "last_assessed_at": (now - timedelta(days=60)).isoformat(timespec="seconds").replace("+00:00", "Z"),
        })
        self.study.save_progress()
        stale = self.study.preflight(NEXT)
        self.assertEqual(stale["decision"], "primer")
        self.assertEqual(stale["prerequisites"]["items"][0]["evidence"]["status"], "stale")
        self.assertTrue(stale["prerequisites"]["items"][0]["evidence"]["stale"])

        # Fresh sufficient evidence -> ready.
        entry = self.study.progress["subtopics"][TARGET]
        entry.update({
            "mastery": 2.0,
            "last_score": 2.0,
            "last_assessed_at": now.isoformat(timespec="seconds").replace("+00:00", "Z"),
        })
        self.study.save_progress()
        ready = self.study.preflight(NEXT)
        self.assertEqual(ready["decision"], "ready")
        self.assertEqual(ready["prerequisites"]["missing"], [])
        self.assertEqual(ready["scope"]["primer_prerequisites"], [])
        self.study.start("learn", [NEXT])
        finish_verified(self.study, "ready lesson")

    def test_assessment_concept_validation_previously_verified_and_legacy_flows(self):
        self.study.preflight(TARGET)
        self.study.start("learn", [TARGET])
        study = self.study
        entry = study.assess(TARGET, 2, "Default concept", "answer", "recall", 0, None)
        self.assertEqual(
            entry["history"][-1]["concept"], f"outcome:{TARGET}:interview_ready"
        )
        self.assertEqual(study.activity()[-1]["data"]["concept"], f"outcome:{TARGET}:interview_ready")
        study.assess(
            TARGET, 2, "Explicit core", "answer", "recall", 0, None,
            concept=f"outcome:{TARGET}:interview_ready",
        )
        before = (
            study.progress["subtopics"][TARGET]["mastery"],
            study.progress["subtopics"][TARGET]["assessments"],
            len(study.activity()),
        )
        for concept, expected in (
            (f"outcome:{TARGET}:prepared", "deferred"),
            ("preview:os.sync.races", "preview-only"),
            (f"outcome:{TARGET}:made-up", "not approved"),
            ("   ", "non-empty"),
        ):
            with self.subTest(concept=concept):
                with self.assertRaises(ValueError) as error:
                    study.assess(TARGET, 4, "Bad concept", "answer", "recall", 0, None, concept=concept)
                self.assertIn(expected, str(error.exception))
                after = (
                    study.progress["subtopics"][TARGET]["mastery"],
                    study.progress["subtopics"][TARGET]["assessments"],
                    len(study.activity()),
                )
                self.assertEqual(after, before)
        code, _, err = self.run_cli(
            "assess", "--target", TARGET, "--score", "4", "--question", "Bad CLI concept",
            "--concept", f"outcome:{TARGET}:prepared",
        )
        self.assertEqual(code, 2)
        self.assertIn("deferred", err)
        code, _, err = self.run_cli(
            "assess", "--target", TARGET, "--score", "2", "--question", "Good CLI concept",
            "--concept", f"outcome:{TARGET}:interview_ready",
        )
        self.assertEqual(code, 0, err)
        finish_verified(study, "concept checks")

        # Previously verified concept survives a shallower refreshed preflight.
        study.preflight(TARGET, "prepared")
        study.start("learn", [TARGET], depth="prepared")
        study.assess(
            TARGET, 3, "Prepared application", "answer", "application", 0, None,
            concept=f"outcome:{TARGET}:prepared",
        )
        finish_verified(study, "prepared assessment")
        study.preflight(TARGET, "interview-ready")
        session = study.start("learn", [TARGET], depth="interview-ready")
        self.assertEqual(session["depth"], "interview-ready")
        study.assess(
            TARGET, 2, "Previously verified prepared", "answer", "recall", 0, None,
            concept=f"outcome:{TARGET}:prepared",
        )
        finish_verified(study, "previously verified check")

        # Legacy active learn session without preflight binding remains usable.
        legacy = {
            "schema_version": 1,
            "id": "legacy-manual",
            "path": "sessions/2026/01/legacy-manual.json",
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
            "knowledge_packs": {TARGET: self.study.current_pack_binding(TARGET)},
            "summary": None,
        }
        study.write_session(legacy)
        study.set_current_session(legacy)
        study.log_activity(legacy, "session_start", "legacy learn session started", [TARGET])
        study.assess(TARGET, 2, "Legacy default", "answer", "recall", 0, None)
        study.assess(TARGET, 2, "Legacy explicit", "answer", "recall", 0, None, concept="legacy:custom")
        finish_verified(study, "legacy session")
        self.assertEqual(study.validate(), [])

        # Interview stays compatible; revise validates concepts against the taught/trusted ledger.
        study.start("interview", [TARGET])
        study.assess(
            TARGET, 3, "Interview concept", "answer", "application", 0, None,
            concept="interview:open", unseen_scenario=True, follow_up="handled",
        )
        finish_verified(study, "interview flow")
        study.start("revise", [TARGET])
        before_revise = (
            study.progress["subtopics"][TARGET]["mastery"],
            study.progress["subtopics"][TARGET]["assessments"],
            len(study.activity()),
        )
        with self.assertRaises(ValueError) as error:
            study.assess(TARGET, 3, "Revise out-of-scope", "answer", "retention", 0, None, concept="revise:card")
        self.assertIn("allowed concepts", str(error.exception))
        after_refused = (
            study.progress["subtopics"][TARGET]["mastery"],
            study.progress["subtopics"][TARGET]["assessments"],
            len(study.activity()),
        )
        self.assertEqual(after_refused, before_revise)
        study.assess(
            TARGET, 3, "Revise concept", "answer", "retention", 0, None,
            concept=f"outcome:{TARGET}:interview_ready",
        )
        study.assess(
            TARGET, 2, "Preview concept", "Unscored preview", "recall", 0, None,
            concept="preview:brand-new", preview=True,
        )
        finish_verified(study, "revise flow")

    def test_active_session_reuse_and_refresh_compatibility(self):
        self.study.preflight(TARGET)
        session = self.study.start("learn", [TARGET])
        version_before = self.study.store.state_version()
        events_before = len(self.study.activity())
        sessions_before = len(self.study.store.list_sessions())
        transactions_before = len(self.study.store.list_transactions(1000))

        reused = self.study.start("learn", [TARGET])
        self.assertEqual(reused["id"], session["id"])
        self.assertTrue(reused["reused"])
        self.assertEqual(self.study.current_session()["id"], session["id"])
        self.assertEqual(self.study.store.state_version(), version_before)
        self.assertEqual(len(self.study.activity()), events_before)
        self.assertEqual(len(self.study.store.list_sessions()), sessions_before)
        self.assertEqual(len(self.study.store.list_transactions(1000)), transactions_before)

        with self.assertRaises(ValueError):
            self.study.start("learn", [NEXT])
        with self.assertRaises(ValueError):
            self.study.start("interview", [TARGET])

        # A requested subset of an active multi-target learn session is reused too.
        finish_verified(self.study, "subset setup")
        self.study.preflight(OTHER_TARGET)
        multi = self.study.start("learn", [TARGET, OTHER_TARGET])
        subset = self.study.start("learn", [TARGET])
        self.assertEqual(subset["id"], multi["id"])
        self.assertTrue(subset["reused"])
        subset_finish = finish_verified(self.study, "subset reuse")
        self.assertEqual(subset_finish["id"], multi["id"])

        first_session = self.study.start("learn", [TARGET])
        session = first_session
        version_before = self.study.store.state_version()
        events_before = len(self.study.activity())
        sessions_before = len(self.study.store.list_sessions())
        transactions_before = len(self.study.store.list_transactions(1000))

        # Refreshing preflight while active keeps the session bound to its original snapshot.
        refreshed = self.study.preflight(TARGET, "prepared")
        self.assertEqual(refreshed["active_session"]["id"], session["id"])
        self.assertTrue(refreshed["active_session"]["covers_target"])
        self.assertTrue(refreshed["active_session"]["preflight_bound"])
        self.assertEqual(self.study.current_preflight(TARGET)["preflight_id"], refreshed["preflight_id"])
        active = self.study.current_session()
        self.assertEqual(active["preflight_ids"][TARGET], session["preflight_ids"][TARGET])
        self.assertEqual(
            active["preflight_ids"][TARGET],
            self.study.preflight_history(TARGET)[0]["preflight_id"],
        )
        self.study.assess(TARGET, 2, "Still bound to start preflight", "answer", "recall", 0, None)
        finish_verified(self.study, "active refresh compatibility")

        # CLI start returns reused flag for same-target active session.
        current = self.study.start("learn", [TARGET], depth="prepared")
        code, out, err = self.run_cli("start", "--mode", "learn", "--targets", TARGET)
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertEqual(payload["id"], current["id"])
        self.assertTrue(payload["reused"])
        self.study.pause()
        with self.assertRaises(ValueError):
            self.study.start("learn", [TARGET])
        self.study.resume()
        finish_verified(self.study, "paused reuse check")

    def test_preflight_transaction_rollback_idempotency_validation_and_parity(self):
        store = StudyStore(self.root)
        version_before = store.state_version()
        events_before = len(store.list_events())
        transactions_before = len(store.list_transactions(1000))
        activity_before = (self.root / "state/activity.jsonl").read_bytes()

        conn = sqlite3.connect(self.root / "state/study.db")
        conn.execute(
            "CREATE TRIGGER inject_preflight_failure BEFORE INSERT ON events "
            "BEGIN SELECT RAISE(ABORT, 'injected preflight event failure'); END"
        )
        conn.commit()
        conn.close()
        with self.assertRaises(sqlite3.IntegrityError):
            with quiet():
                self.study.preflight(TARGET)
        conn = sqlite3.connect(self.root / "state/study.db")
        conn.execute("DROP TRIGGER inject_preflight_failure")
        conn.commit()
        conn.close()
        self.assertEqual(store.list_preflights(), [])
        self.assertEqual(store.state_version(), version_before)
        self.assertEqual(len(store.list_events()), events_before)
        self.assertEqual(len(store.list_transactions(1000)), transactions_before)
        self.assertEqual((self.root / "state/activity.jsonl").read_bytes(), activity_before)
        self.assertEqual(self.study.validate(), [])

        first = self.study.preflight(TARGET, request_id="pf-idem")
        version_after_first = store.state_version()
        events_after_first = len(store.list_events())
        second_study = Study(self.root)
        second = second_study.preflight(TARGET, request_id="pf-idem")
        self.assertEqual(second["preflight_id"], first["preflight_id"])
        self.assertEqual(second["version"], first["version"])
        self.assertTrue(second_study.last_commit["replayed"])
        self.assertEqual(store.state_version(), version_after_first)
        self.assertEqual(len(store.list_events()), events_after_first)
        self.assertEqual(len(store.list_preflights(TARGET)), 1)
        with self.assertRaises(StoreError):
            second_study.start("interview", [TARGET], request_id="pf-idem")

        code1, out1, err1 = self.run_cli(
            "preflight", "--target", TARGET, "--json", "--request-id", "pf-cli-idem"
        )
        code2, out2, err2 = self.run_cli(
            "preflight", "--target", TARGET, "--json", "--request-id", "pf-cli-idem"
        )
        self.assertEqual((code1, code2), (0, 0), (err1, err2))
        self.assertEqual(json.loads(out1)["preflight_id"], json.loads(out2)["preflight_id"])
        self.assertEqual(len(store.list_preflights(TARGET)), 2)

        # Reusing a request id for the same kind replays; a different kind conflicts.
        replay = self.study.preflight(TARGET, request_id="pf-cli-idem")
        self.assertEqual(replay["preflight_id"], json.loads(out1)["preflight_id"])
        with self.assertRaises(StoreError):
            self.study.pause(request_id="pf-cli-idem")

        # Validation catches row/payload tampering.
        current = store.get_current_preflight(TARGET)
        db_path = self.root / "state/study.db"
        conn = sqlite3.connect(db_path)
        conn.execute(
            "UPDATE preflights SET depth = 'expert' WHERE preflight_id = ?",
            (current["preflight_id"],),
        )
        conn.commit()
        conn.close()
        errors = "\n".join(self.study.validate())
        self.assertIn(current["preflight_id"], errors)
        self.assertIn("row depth does not match payload", errors)
        code, _, err = self.run_cli("validate")
        self.assertEqual(code, 2)
        self.assertIn(current["preflight_id"], err)

        # Restore row, then prove parity checks normalized preflight rows.
        conn = sqlite3.connect(db_path)
        conn.execute(
            "UPDATE preflights SET depth = ? WHERE preflight_id = ?",
            (current["depth"], current["preflight_id"]),
        )
        conn.commit()
        conn.close()
        report = parity_report(self.root)
        self.assertTrue(report["ok"], report["differences"])
        self.assertTrue(report["checks"]["preflights_normalized"])
        self.assertEqual(report["counts"]["preflights"], 2)
        tampered = current["preflight_id"]
        conn = sqlite3.connect(db_path)
        row = conn.execute("SELECT data FROM preflights WHERE preflight_id = ?", (tampered,)).fetchone()
        payload = json.loads(row[0])
        payload["decision"] = "tampered"
        conn.execute(
            "UPDATE preflights SET data = ? WHERE preflight_id = ?",
            (json.dumps(payload), tampered),
        )
        conn.commit()
        conn.close()
        digest_before = hashlib.sha256(db_path.read_bytes()).hexdigest()
        report = parity_report(self.root)
        self.assertFalse(report["ok"])
        self.assertFalse(report["checks"]["preflights_normalized"])
        self.assertIn("preflight", {item["area"] for item in report["differences"]})
        import subprocess
        checked = subprocess.run(
            [sys.executable, str(PROJECT / "scripts/migrate_json_to_sqlite.py"),
             "--root", str(self.root), "--check", "--json"],
            capture_output=True, text=True,
        )
        self.assertEqual(checked.returncode, 1)
        self.assertEqual(hashlib.sha256(db_path.read_bytes()).hexdigest(), digest_before)

    def test_knowledge_pack_integration_boundary_and_staleness(self):
        initial = self.study.preflight(TARGET)
        section = initial["knowledge_pack"]
        self.assertEqual(section["status"], "trusted")
        self.assertEqual(section["integration_version"], 2)
        self.assertEqual(section["provider"], "sqlite-knowledge-pack")
        self.assertEqual(section["pack_id"], TARGET)
        self.assertEqual(section["revision"], 1)
        self.assertTrue(section["trusted"])
        self.assertEqual(section["grounding"]["mode"], "reviewed_pack")
        self.assertEqual(section["pack"]["target"], TARGET)
        self.assertTrue(section["claim_validation"]["valid"])
        self.assertEqual(section["claim_validation"]["claims"][0]["supported"], True)
        # A new draft revision is stored but does not replace the active pack
        # until independently reviewed and published by a maintainer.
        record = build_fixture_pack(self.study, TARGET, revision=2)
        record["explanations"][0]["text"] += " Revised explanation."
        imported = self.study.import_knowledge_pack(record)
        self.assertEqual(imported["revision_record"]["status"], "draft")
        still = self.study.preflight(TARGET)
        self.assertEqual(still["knowledge_pack"]["revision"], 1)
        self.assertTrue(still["knowledge_pack"]["trusted"])
        # Invalid content cannot be imported (atomic validation).
        bad = build_fixture_pack(self.study, TARGET, revision=3)
        bad["claims"][0]["source_ids"] = ["UNKNOWN-SOURCE"]
        with self.assertRaises(ValueError) as error:
            self.study.import_knowledge_pack(bad)
        self.assertIn("UNKNOWN-SOURCE", str(error.exception))
        self.assertIsNone(self.study._pack_get_revision(TARGET, 3))

        # Publish revision 2 -> existing preflight is stale on knowledge_pack.
        review = {
            "schema_version": 1, "pack_id": TARGET, "revision": 2,
            "content_digest": imported["revision_record"]["content_digest"],
            "reviewer": {"identity": "fresh-pack-reviewer-2", "kind": "fresh_read_only_agent", "fresh_context": True},
            "decision": "approve", "reviewed_at": "2026-12-17T12:00:00Z",
            "checks": [{"id": "technical_truth", "passed": True, "notes": "ok"}], "findings": [],
        }
        self.study.review_knowledge_pack(TARGET, 2, review)
        self.study.publish_knowledge_pack(TARGET, 2, "maintainer-test", "publish revised fixture")
        with self.assertRaises(ValueError) as error:
            self.study.start("learn", [TARGET])
        self.assertIn("knowledge_pack", str(error.exception))
        refreshed = self.study.preflight(TARGET)
        self.assertEqual(refreshed["knowledge_pack"]["revision"], 2)
        self.assertEqual(refreshed["knowledge_pack"]["status"], "trusted")
        session = self.study.start("learn", [TARGET])
        self.assertEqual(session["targets"], [TARGET])
        self.assertEqual(session["knowledge_packs"][TARGET]["revision"], 2)
        finish_verified(self.study, "pack lesson")

        # Quarantining the active revision makes the pack untrusted: preflight
        # falls back to provisional instruction and normal verification refuses.
        self.study.quarantine_knowledge_pack(TARGET, "withdrawn for fixture test", actor="maintainer-test")
        fallback = self.study.preflight(TARGET)
        self.assertEqual(fallback["knowledge_pack"]["status"], "quarantined")
        self.assertFalse(fallback["knowledge_pack"]["trusted"])
        self.assertIsNone(fallback["knowledge_pack"]["pack"])
        self.assertEqual(fallback["knowledge_pack"]["grounding"]["mode"], "provisional_ungrounded")
        with self.assertRaises(ValueError) as error:
            self.study.start("learn", [TARGET])
        self.assertIn("research", str(error.exception).lower())
        policy = json.loads((self.root / "policy.json").read_text(encoding="utf-8"))
        policy["knowledge_packs"]["allow_provisional_instruction"] = True
        write_json(self.root / "policy.json", policy)
        with quiet():
            self.study.sync()
        fallback = self.study.preflight(TARGET)
        self.assertTrue(fallback["knowledge_pack"]["grounding"]["provisional_instruction_allowed"])
        provisional = self.study.start("learn", [TARGET])
        self.assertIsNone(provisional["knowledge_packs"][TARGET])
        self.study.note(TARGET, "Provisionally taught fact.", sources=["POSTGRES-TUTORIAL"])
        self.study.assess(TARGET, 2, "Purpose?", "Tentative", "recall", 0, None)
        checked = self.study.verify_session()
        checks = {item["id"]: item for item in checked["automated_checks"]}
        self.assertFalse(checks["knowledge_pack_grounding"]["passed"])
        self.assertIn("no current trusted reviewed knowledge pack", " ".join(checks["knowledge_pack_grounding"]["details"]))
        self.assertEqual(self.study.finish("interrupted", interrupted=True)["status"], "interrupted")

        # A fresh reviewed/published revision restores trust.
        ensured = ensure_reviewed_pack(self.study, TARGET)
        self.assertTrue(ensured)
        restored = self.study.preflight(TARGET)
        self.assertEqual(restored["knowledge_pack"]["status"], "trusted")
        self.assertTrue(restored["knowledge_pack"]["trusted"])

    def test_cli_documentation_parity(self):
        agents = (PROJECT / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("| `preflight` |", agents)
        self.assertIn("| `preflight` | `--target`; `--depth`", agents)
        self.assertIn("`--json` (flag); `--request-id`", agents)
        self.assertIn("`--depth` (`safe`\\|`interview-ready`\\|`prepared`\\|`expert`, learn only, optional)", agents)
        self.assertIn("learn` requires a valid current preflight for every target", agents)
        self.assertIn("`--concept`", agents)
        self.assertIn("preflight-approved or previously verified concepts", agents)
        self.assertIn("`--context` (`diagnostic`\\|`formative`\\|`immediate_correction`\\|`interview`\\|`retention`, optional)", agents)
        self.assertIn("`--independence` (`independent`\\|`hinted`\\|`assisted`, optional)", agents)
        self.assertIn("`--scenario` (`unseen`\\|`seen`\\|`unknown`, default `unknown`)", agents)
        self.assertIn("`--follow-up` (`handled`\\|`partial`\\|`missed`\\|`not_assessed`, default `not_assessed`)", agents)
        self.assertIn("`--taught-at`", agents)
        self.assertIn("| `recompute-evidence` |", agents)
        self.assertIn("Evidence contexts", agents)
        self.assertIn("Prepared evidence", agents)

        learn_skill = (PROJECT / ".agents/skills/learn/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("preflight --target <subtopic-id>", learn_skill)
        self.assertIn("before any teaching or session start", learn_skill)
        self.assertIn("Re-run preflight whenever the target, depth, curriculum outcomes/scope", learn_skill)
        self.assertIn("blocker", learn_skill)
        self.assertIn("primer", learn_skill)
        self.assertIn("scope.core", learn_skill)
        self.assertIn("scope.deferred", learn_skill)
        self.assertIn("preview_only", learn_skill)
        self.assertIn("--concept", learn_skill)
        self.assertIn("--context diagnostic", learn_skill)
        self.assertIn("--context immediate_correction", learn_skill)
        self.assertIn("Prepared evidence", learn_skill)
        interview_skill = (PROJECT / ".agents/skills/interview/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("--context interview", interview_skill)
        self.assertIn("--scenario", interview_skill)
        self.assertIn("--follow-up", interview_skill)
        self.assertIn("Prepared evidence", interview_skill)
        revise_skill = (PROJECT / ".agents/skills/revise/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("--context retention", revise_skill)
        self.assertIn("delayed", revise_skill)
        rubric = (PROJECT / "workflows/interview-rubric.md").read_text(encoding="utf-8")
        self.assertIn("evidence context", rubric)
        self.assertIn("Prepared evidence", rubric)
        rulebook = (PROJECT / "RULEBOOK.md").read_text(encoding="utf-8")
        self.assertIn("## Review scheduling and evidence contexts", rulebook)
        self.assertIn("Prepared evidence", rulebook)
        policy = json.loads((PROJECT / "policy.json").read_text(encoding="utf-8"))
        self.assertIn("evidence", policy)
        self.assertEqual(
            set(policy["evidence"]["contexts"]),
            {"diagnostic", "formative", "immediate_correction", "interview", "retention"},
        )
        self.assertIn("minimum_delay_hours", policy["evidence"]["retention"])
        self.assertTrue(policy["evidence"]["prepared"]["require_independence"])
        self.assertTrue(policy["evidence"]["prepared"]["require_unseen_scenario"])

        for skill_name in ("coach", "syllabus"):
            text = (PROJECT / f".agents/skills/{skill_name}/SKILL.md").read_text(encoding="utf-8")
            self.assertIn("preflight", text)
        protocol = (PROJECT / "workflows/session-protocol.md").read_text(encoding="utf-8")
        self.assertIn("preflight --target <subtopic-id>", protocol)
        self.assertIn("--concept", protocol)
        self.assertIn("--context", protocol)
        storage = (PROJECT / "STORAGE.md").read_text(encoding="utf-8")
        self.assertIn("`v3` — versioned lesson preflight records", storage)
        self.assertIn("`v4` — ", storage)
        self.assertIn("assessment_evidence", storage)
        self.assertIn("assessment_recomputations", storage)
        self.assertIn("recompute-evidence", storage)
        self.assertIn("knowledge_pack", storage)
        readme = (PROJECT / "README.md").read_text(encoding="utf-8")
        self.assertLess(
            readme.index("preflight --target"),
            readme.index("start --mode learn"),
        )

        parser = build_parser()
        preflight_args = parser.parse_args([
            "preflight", "--target", TARGET, "--depth", "prepared",
            "--json", "--request-id", "doc-check",
        ])
        self.assertEqual(preflight_args.command, "preflight")
        self.assertEqual(preflight_args.depth, "prepared")
        self.assertTrue(preflight_args.json)
        start_args = parser.parse_args([
            "start", "--mode", "learn", "--targets", TARGET, "--depth", "safe",
        ])
        self.assertEqual(start_args.depth, "safe")
        assess_args = parser.parse_args([
            "assess", "--target", TARGET, "--score", "2", "--question", "q",
            "--concept", "c1", "--concepts", "c1,c2", "--context", "formative",
            "--independence", "hinted", "--scenario", "seen",
            "--follow-up", "partial", "--teaching-session", "s1",
            "--taught-at", "2026-01-01T00:00:00Z", "--hints", "2",
        ])
        self.assertEqual(assess_args.concept, "c1")
        self.assertEqual(assess_args.concepts, ["c1", "c2"])
        self.assertEqual(assess_args.context, "formative")
        self.assertEqual(assess_args.independence, "hinted")
        self.assertEqual(assess_args.scenario, "seen")
        self.assertEqual(assess_args.follow_up, "partial")
        self.assertEqual(assess_args.teaching_session, "s1")
        self.assertEqual(assess_args.taught_at, "2026-01-01T00:00:00Z")
        recompute_args = parser.parse_args(["recompute-evidence", "--force", "--json"])
        self.assertEqual(recompute_args.command, "recompute-evidence")
        self.assertTrue(recompute_args.force)
        self.assertTrue(recompute_args.json)
        self.assertIn("recompute-evidence", parser.format_help())
        self.assertEqual(list(PREFLIGHT_DEPTHS), ["safe", "interview-ready", "prepared", "expert"])
        self.assertIn("preflight", parser.format_help())


if __name__ == "__main__":
    unittest.main()
