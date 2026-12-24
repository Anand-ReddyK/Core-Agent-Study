import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from study import Study, iso, main, now_utc, write_json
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


class GlossaryTestCase(unittest.TestCase):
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
        self.os_target = next(
            subtopic["id"]
            for subject, _, subtopic in self.study.index.values()
            if subject["id"] == "os"
        )
        with redirect_stdout(io.StringIO()):
            ensure_reviewed_pack(self.study, TARGET)
            ensure_reviewed_pack(self.study, self.os_target)

    def tearDown(self):
        self.temporary.cleanup()

    def start_learn(self, target):
        changed = False
        for prerequisite in self.study.index[target][2].get("prerequisites", []):
            entry = self.study.progress["subtopics"][prerequisite]
            if not entry.get("assessments") or entry.get("mastery", 0) < 2:
                now = iso(now_utc())
                entry.update({
                    "assessments": 1,
                    "mastery": 2.0,
                    "last_score": 2,
                    "last_assessed_at": now,
                    "next_review_at": now,
                })
                changed = True
        if changed:
            self.study.save_progress()
        with redirect_stdout(io.StringIO()):
            ensure_reviewed_pack(self.study, target)
        self.study.preflight(target)
        return self.study.start("learn", [target])

    def run_cli(self, *args):
        out = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(list(args), self.root)
        return code, out.getvalue(), err.getvalue()

    def add_backfill(self, subject, term, definition="A one-line definition.",
                     tier="must-know", target=None, sources=None, aliases=None,
                     avoid=None, card_id=None, session_id="historical-session",
                     timestamp="2026-01-02T03:04:05Z"):
        target = target or (TARGET if subject == "db" else self.os_target)
        sources = sources or ["POSTGRES-TUTORIAL" if subject == "db" else "OSTEP"]
        entry = self.study.glossary_add(
            subject, term, definition, tier, target, sources,
            aliases=aliases, avoid=avoid, card_id=card_id,
            backfill=True, session_id=session_id, timestamp=timestamp,
        )
        approve_content_for_test(self.study, f"glossary:{subject}:{term.strip().casefold()}")
        return entry

    def read_glossary(self, subject):
        return json.loads((self.root / "glossary" / f"{subject}.json").read_text(encoding="utf-8"))

    def test_add_in_active_session_creates_file_and_activity_without_mastery_change(self):
        self.start_learn(TARGET)
        session = self.study.current_session()
        progress_before = (self.root / "state/progress.json").read_text(encoding="utf-8")
        self.assertFalse((self.root / "glossary").exists())

        code, out, err = self.run_cli(
            "glossary", "add", "--subject", "db", "--term", "ACID",
            "--definition", "Four transaction properties ensuring reliable updates.",
            "--tier", "must-know", "--target", TARGET,
            "--source", "POSTGRES-TUTORIAL,OSTEP",
            "--alias", "Atomicity, Consistency",
            "--alias", "Isolation,Durability",
            "--avoid", "atomic transfer|Use transaction for the whole unit; transfer alone is only one operation.",
        )
        self.assertEqual(code, 0, err)
        self.assertIn("ACID", out)
        data = self.read_glossary("db")
        self.assertEqual(data["schema_version"], 1)
        self.assertEqual(data["subject"], "db")
        self.assertEqual(len(data["terms"]), 1)
        entry = data["terms"][0]
        self.assertEqual(entry["term"], "ACID")
        self.assertEqual(entry["aliases"], ["Atomicity", "Consistency", "Isolation", "Durability"])
        self.assertEqual(entry["source_ids"], ["POSTGRES-TUTORIAL", "OSTEP"])
        self.assertEqual(entry["avoid"][0]["term"], "atomic transfer")
        self.assertEqual(entry["used_in"], [TARGET])
        self.assertIsNone(entry["card_id"])
        self.assertEqual(entry["introduced_in"]["subtopic"], TARGET)
        self.assertEqual(entry["introduced_in"]["session_id"], session["id"])
        self.assertTrue(entry["introduced_in"]["timestamp"].endswith("Z"))

        event = self.study.activity()[-1]
        self.assertEqual(event["type"], "glossary_add")
        self.assertEqual(event["session_id"], session["id"])
        self.assertEqual(event["targets"], [TARGET])
        self.assertEqual(event["subjects"], ["db"])
        self.assertFalse(event["data"].get("backfill", False))

        # No mastery or progress evidence changed.
        self.assertEqual((self.root / "state/progress.json").read_text(encoding="utf-8"), progress_before)
        self.assertEqual(self.study.progress["subtopics"][TARGET]["mastery"], 0)
        self.assertEqual(self.study.progress["subtopics"][TARGET]["assessments"], 0)
        dashboard_text = (self.root / "artifacts/dashboard-data.js").read_text(encoding="utf-8")
        self.assertIn("glossary_add", dashboard_text)
        finish_verified(self.study, "Glossary add test")

    def test_add_card_id_validation(self):
        self.start_learn(TARGET)
        card = self.study.flashcard(TARGET, "Front?", "Back!")
        # Recognise-tier terms generate their own terminology card; an explicit
        # manual card link is rejected (use a must-know/incidental term or an
        # explicit exemption for manual links).
        code, _, err = self.run_cli(
            "glossary", "add", "--subject", "db", "--term", "Base term",
            "--definition", "Definition.", "--tier", "recognise",
            "--target", TARGET, "--source", "POSTGRES-TUTORIAL",
            "--card-id", "missing-card",
        )
        self.assertEqual(code, 2)
        self.assertIn("card_id", err)
        self.assertFalse((self.root / "glossary/db.json").exists())
        code, _, err = self.run_cli(
            "glossary", "add", "--subject", "db", "--term", "Base term",
            "--definition", "Definition.", "--tier", "recognise",
            "--target", TARGET, "--source", "POSTGRES-TUTORIAL",
            "--card-id", card["id"],
        )
        self.assertEqual(code, 2)
        self.assertIn("generated automatically", err)
        self.assertFalse((self.root / "glossary/db.json").exists())

        # Missing manual card_id on a must-know term is rejected; an existing
        # ordinary card can be linked optionally.
        code, _, err = self.run_cli(
            "glossary", "add", "--subject", "db", "--term", "Base term",
            "--definition", "Definition.", "--tier", "must-know",
            "--target", TARGET, "--source", "POSTGRES-TUTORIAL",
            "--card-id", "missing-card",
        )
        self.assertEqual(code, 2)
        self.assertIn("card_id", err)
        self.assertFalse((self.root / "glossary/db.json").exists())
        code, _, err = self.run_cli(
            "glossary", "add", "--subject", "db", "--term", "Base term",
            "--definition", "Definition.", "--tier", "must-know",
            "--target", TARGET, "--source", "POSTGRES-TUTORIAL",
            "--card-id", card["id"],
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(self.read_glossary("db")["terms"][0]["card_id"], card["id"])
        finish_verified(self.study, "Card link test")

    def test_backfill_skips_active_session_and_logs_standalone_event(self):
        progress_before = (self.root / "state/progress.json").read_text(encoding="utf-8")
        code, out, err = self.run_cli(
            "glossary", "add", "--subject", "os", "--term", "TLB",
            "--definition", "Small hardware cache of recent virtual-to-physical translations.",
            "--tier", "must-know", "--target", self.os_target,
            "--source", "OSTEP", "--alias", "translation lookaside buffer",
            "--backfill", "--session-id", "20261216-051453-e34434",
            "--timestamp", "2026-12-16T05:42:57Z",
        )
        self.assertEqual(code, 0, err)
        self.assertIn("TLB", out)
        entry = self.read_glossary("os")["terms"][0]
        self.assertEqual(entry["term"], "TLB")
        self.assertEqual(entry["introduced_in"], {
            "subtopic": self.os_target,
            "session_id": "20261216-051453-e34434",
            "timestamp": "2026-12-16T05:42:57Z",
        })
        self.assertEqual(entry["used_in"], [self.os_target])
        event = self.study.activity()[-1]
        self.assertEqual(event["type"], "glossary_add")
        self.assertEqual(event["mode"], "standalone")
        self.assertIsNone(event["session_id"])
        self.assertEqual(event["targets"], [self.os_target])
        self.assertEqual(event["subjects"], ["os"])
        self.assertTrue(event["data"]["backfill"])
        self.assertEqual(event["data"]["historical_session_id"], "20261216-051453-e34434")
        self.assertEqual((self.root / "state/progress.json").read_text(encoding="utf-8"), progress_before)

    def test_backfill_requires_id_and_valid_timestamp(self):
        base = [
            "glossary", "add", "--subject", "os", "--term", "TLB",
            "--definition", "Definition.", "--tier", "must-know",
            "--target", self.os_target, "--source", "OSTEP",
        ]
        for extra in (
            ["--backfill", "--timestamp", "2026-12-16T05:42:57Z"],
            ["--backfill", "--session-id", "old-session"],
            ["--backfill", "--session-id", "old-session", "--timestamp", "not-a-time"],
            ["--backfill", "--session-id", "", "--timestamp", "2026-12-16T05:42:57Z"],
        ):
            code, _, _ = self.run_cli(*base, *extra)
            self.assertEqual(code, 2, extra)
            self.assertFalse((self.root / "glossary/os.json").exists())

    def test_add_requires_active_learn_or_revise_session_covering_target(self):
        args = [
            "glossary", "add", "--subject", "db", "--term", "ACID",
            "--definition", "Definition.", "--tier", "must-know",
            "--target", TARGET, "--source", "POSTGRES-TUTORIAL",
        ]
        # No active session.
        code, _, err = self.run_cli(*args)
        self.assertEqual(code, 2)
        self.assertIn("active", err)

        # Wrong mode.
        self.study.start("interview", [TARGET])
        code, _, err = self.run_cli(*args)
        self.assertEqual(code, 2)
        self.assertIn("learn or revise", err)
        finish_verified(self.study, "Interview")

        # Target outside active scope.
        self.start_learn(NEXT)
        code, _, err = self.run_cli(*args)
        self.assertEqual(code, 2)
        self.assertIn("outside", err)
        self.study.pause()
        # Paused sessions are not active.
        code, _, err = self.run_cli(*args)
        self.assertEqual(code, 2)
        self.study.resume()
        finish_verified(self.study, "Scope check")
        self.assertFalse((self.root / "glossary/db.json").exists())

    def test_list_filters_tier_target_and_sorts_case_insensitively(self):
        self.add_backfill("db", "Zebra", tier="must-know", target=TARGET)
        self.add_backfill("db", "alpha", tier="recognise", target=TARGET)
        self.add_backfill("db", "Beta", tier="must-know", target=NEXT)

        code, out, err = self.run_cli("glossary", "list", "--subject", "db")
        self.assertEqual(code, 0, err)
        self.assertEqual(out.splitlines(), ["alpha", "Beta", "Zebra"])

        code, out, err = self.run_cli("glossary", "list", "--subject", "db", "--tier", "must-know")
        self.assertEqual(code, 0, err)
        self.assertEqual(out.splitlines(), ["Beta", "Zebra"])

        code, out, err = self.run_cli("glossary", "list", "--subject", "db", "--target", NEXT)
        self.assertEqual(code, 0, err)
        self.assertEqual(out.splitlines(), ["Beta"])

        # used_in also participates in target filtering.
        self.start_learn(NEXT)
        self.study.glossary_use("db", ["alpha"], NEXT)
        finish_verified(self.study, "Use alpha")
        code, out, err = self.run_cli("glossary", "search", "--subject", "db", "--query", "alpha")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["entries"][0]["used_in"], [TARGET, NEXT])
        code, out, err = self.run_cli("glossary", "list", "--subject", "db", "--target", NEXT)
        self.assertEqual(code, 0, err)
        self.assertEqual(out.splitlines(), ["alpha", "Beta"])

    def test_show_is_case_insensitive_multi_term_and_reports_missing(self):
        self.add_backfill("os", "TLB", definition="Translation cache.", target=self.os_target)
        self.add_backfill("os", "Page table", definition="Per-process mapping table.", target=self.os_target)
        code, out, err = self.run_cli(
            "glossary", "show", "--subject", "os",
            "--terms", "tlb,missing-one", "--term", "PAGE TABLE", "--term", "tlb",
        )
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertEqual(payload["subject"], "os")
        self.assertEqual([entry["term"] for entry in payload["entries"]], ["TLB", "Page table"])
        self.assertEqual(payload["missing"], ["missing-one"])
        self.assertEqual(payload["entries"][0]["definition"], "Translation cache.")

    def test_search_matches_any_query_across_fields_and_dedupes(self):
        self.add_backfill(
            "os", "TLB",
            definition="Small hardware cache of translations.",
            target=self.os_target,
            aliases=["translation lookaside buffer"],
            avoid=[{"term": "cache fault", "why": "Use TLB miss; a page fault means the page is not resident in RAM."}],
        )
        self.add_backfill(
            "os", "Page table",
            definition="Per-process virtual page map.",
            target=self.os_target,
            tier="recognise",
        )
        for query, expected in (
            ("lookaside", ["TLB"]),
            ("PAGE MAP", ["Page table"]),
            ("cache fault", ["TLB"]),
            ("not resident in RAM", ["TLB"]),
            (self.os_target.upper(), ["Page table", "TLB"]),
            ("recognise", ["Page table"]),
            ("must-know", ["TLB"]),
            ("lookaside,page map,tlb", ["Page table", "TLB"]),
        ):
            code, out, err = self.run_cli("glossary", "search", "--subject", "os", "--query", query)
            self.assertEqual(code, 0, (query, err))
            payload = json.loads(out)
            self.assertEqual(payload["subject"], "os")
            self.assertEqual([entry["term"] for entry in payload["entries"]], expected, query)

        # Required nonempty query.
        code, _, _ = self.run_cli("glossary", "search", "--subject", "os")
        self.assertEqual(code, 2)
        code, _, _ = self.run_cli("glossary", "search", "--subject", "os", "--query", "")
        self.assertEqual(code, 2)

    def test_use_updates_used_in_uniquely_logs_event_and_preserves_mastery(self):
        self.add_backfill("db", "ACID")
        self.add_backfill("db", "BASE")
        self.start_learn(NEXT)
        session = self.study.current_session()
        progress_before = (self.root / "state/progress.json").read_text(encoding="utf-8")
        code, out, err = self.run_cli(
            "glossary", "use", "--subject", "db", "--terms", "acid,BASE",
            "--term", "acid", "--target", NEXT,
        )
        self.assertEqual(code, 0, err)
        self.assertIn("ACID", out)
        self.assertIn("BASE", out)
        terms = {entry["term"]: entry for entry in self.read_glossary("db")["terms"]}
        self.assertEqual(terms["ACID"]["used_in"], [TARGET, NEXT])
        self.assertEqual(terms["BASE"]["used_in"], [TARGET, NEXT])

        # Calling use again does not duplicate the target.
        code, _, err = self.run_cli(
            "glossary", "use", "--subject", "db", "--terms", "ACID", "--target", NEXT,
        )
        self.assertEqual(code, 0, err)
        terms = {entry["term"]: entry for entry in self.read_glossary("db")["terms"]}
        self.assertEqual(terms["ACID"]["used_in"], [TARGET, NEXT])

        event = self.study.activity()[-1]
        self.assertEqual(event["type"], "glossary_use")
        self.assertEqual(event["session_id"], session["id"])
        self.assertEqual(event["targets"], [NEXT])
        self.assertEqual(event["subjects"], ["db"])
        self.assertEqual(event["data"]["terms"], ["ACID"])
        self.assertEqual((self.root / "state/progress.json").read_text(encoding="utf-8"), progress_before)
        self.assertEqual(self.study.progress["subtopics"][NEXT]["mastery"], 0)
        finish_verified(self.study, "Use test")

    def test_use_missing_term_does_not_partially_modify_glossary(self):
        self.add_backfill("db", "ACID")
        self.start_learn(TARGET)
        before = self.read_glossary("db")
        code, _, err = self.run_cli(
            "glossary", "use", "--subject", "db", "--terms", "ACID,ghost",
            "--target", TARGET,
        )
        self.assertEqual(code, 2)
        self.assertIn("ghost", err)
        self.assertEqual(self.read_glossary("db"), before)
        finish_verified(self.study, "Missing use")

    def test_use_requires_active_learn_or_revise_session_covering_target(self):
        self.add_backfill("db", "ACID")
        args = ["glossary", "use", "--subject", "db", "--terms", "ACID", "--target", TARGET]
        code, _, _ = self.run_cli(*args)
        self.assertEqual(code, 2)
        self.study.start("interview", [TARGET])
        code, _, err = self.run_cli(*args)
        self.assertEqual(code, 2)
        self.assertIn("learn or revise", err)
        finish_verified(self.study, "Interview")
        self.start_learn(NEXT)
        code, _, err = self.run_cli(*args)
        self.assertEqual(code, 2)
        self.assertIn("outside", err)
        finish_verified(self.study, "Scope")
        self.assertEqual(self.read_glossary("db")["terms"][0]["used_in"], [TARGET])

    def test_uniqueness_and_validation_rejections(self):
        self.add_backfill("db", "TLB")
        path = self.root / "glossary/db.json"

        bad_calls = [
            # Duplicate canonical term, case-insensitive.
            dict(term="tlb"),
            # Alias equals own term.
            dict(term="MMU", aliases=["mmu"]),
            # Alias collides with another canonical term.
            dict(term="MMU", aliases=["TLB"]),
            # Duplicate aliases casefold.
            dict(term="MMU", aliases=["Unit", "unit"]),
            # Term in its own avoid list.
            dict(term="MMU", avoid=[{"term": "mmu", "why": "Wrong."}]),
            # Duplicate avoid terms casefold.
            dict(term="MMU", avoid=[{"term": "bad", "why": "A."}, {"term": "BAD", "why": "B."}]),
            # Empty fields.
            dict(term=" ", definition="x"),
            dict(term="MMU", definition=" "),
            dict(term="MMU", avoid=[{"term": " ", "why": "x"}]),
            dict(term="MMU", avoid=[{"term": "bad", "why": " "}]),
            # Unknown values.
            dict(term="MMU", tier="expert"),
            dict(term="MMU", sources=["NO-SUCH-SOURCE"]),
            dict(term="MMU", sources=[]),
            dict(term="MMU", target="db.nope.missing"),
            dict(term="MMU", subject="nope"),
        ]
        before = path.read_text(encoding="utf-8")
        for overrides in bad_calls:
            options = dict(
                subject="db", term="MMU", definition="Memory management unit.",
                tier="must-know", target=TARGET, sources=["POSTGRES-TUTORIAL"],
                aliases=None, avoid=None,
            )
            options.update(overrides)
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    self.study.glossary_add(
                        options["subject"], options["term"], options["definition"],
                        options["tier"], options["target"], options["sources"],
                        aliases=options["aliases"], avoid=options["avoid"],
                        backfill=True, session_id="hist", timestamp="2026-01-02T03:04:05Z",
                    )
                self.assertEqual(path.read_text(encoding="utf-8"), before)

        # Same term is allowed in another subject and display casing is preserved.
        self.add_backfill("os", "TLB", target=self.os_target)
        self.assertEqual(self.read_glossary("os")["terms"][0]["term"], "TLB")
        self.assertEqual(self.read_glossary("db")["terms"][0]["term"], "TLB")

    def test_validate_cli_reports_glossary_errors(self):
        # Missing glossary directory is valid.
        code, out, err = self.run_cli("validate")
        self.assertEqual(code, 0, err)
        self.assertIn("OK:", out)
        self.assertEqual(self.study.validate(), [])

        self.add_backfill("os", "TLB", target=self.os_target)
        self.assertEqual(self.study.validate(), [])
        code, _, err = self.run_cli("validate")
        self.assertEqual(code, 0, err)

        # Corrupt the glossary document with several independent schema errors.
        data = self.read_glossary("os")
        bad = {
            "schema_version": 1,
            "subject": "os",
            "terms": [
                data["terms"][0],
                {
                    **data["terms"][0],
                    "term": "tlb",
                    "definition": "Duplicate case-insensitive canonical term.",
                },
                {
                    "term": "Broken",
                    "aliases": ["broken", "TLB"],
                    "definition": " ",
                    "tier": "unknown",
                    "avoid": [{"term": "broken", "why": ""}],
                    "source_ids": ["NO-SOURCE"],
                    "introduced_in": {
                        "subtopic": "os.unknown.subtopic",
                        "session_id": "",
                        "timestamp": "not-a-timestamp",
                    },
                    "used_in": ["os.unknown.other"],
                    "card_id": "missing-card",
                },
            ],
        }
        self.study.store.save_glossary("os", bad)
        errors = self.study.validate()
        joined = "\n".join(errors)
        for expected in (
            "glossary/os.json",
            "duplicate canonical term",
            "own aliases",
            "collides with canonical term",
            "unknown tier",
            "unknown source",
            "unknown introduced_in subtopic",
            "missing or empty introduced_in.session_id",
            "invalid UTC ISO timestamp",
            "unknown used_in subtopic",
            "unknown card_id",
            "empty definition",
            "empty avoid why",
        ):
            self.assertIn(expected, joined)
        code, _, err = self.run_cli("validate")
        self.assertEqual(code, 2)
        self.assertIn("glossary/os.json", err)

        # Unknown subject record and subject/filename mismatch are rejected.
        self.study.store.save_glossary("foo", {"schema_version": 1, "subject": "foo", "terms": []})
        joined = "\n".join(self.study.validate())
        self.assertIn("glossary/foo.json: unknown subject foo", joined)
        self.study.store.save_glossary("foo", {"schema_version": 1, "subject": "os", "terms": []})
        joined = "\n".join(self.study.validate())
        self.assertIn("glossary/foo.json: subject 'os' does not match filename subject 'foo'", joined)

    def test_list_rejects_unknown_subject_tier_and_target(self):
        for args in (
            ["list", "--subject", "nope"],
            ["list", "--subject", "db", "--tier", "expert"],
            ["list", "--subject", "db", "--target", "db.missing"],
            ["show", "--subject", "nope", "--terms", "x"],
            ["show", "--subject", "db"],
            ["use", "--subject", "db", "--terms", "x", "--target", TARGET],
        ):
            code, _, _ = self.run_cli("glossary", *args)
            self.assertEqual(code, 2, args)

    def test_validate_rejects_used_in_invariants_and_cross_subject_subtopics(self):
        self.add_backfill("db", "ACID")
        valid = self.read_glossary("db")

        def validate_with(edit):
            data = json.loads(json.dumps(valid))
            edit(data["terms"][0])
            self.study.store.save_glossary("db", data)
            return "\n".join(self.study.validate())

        self.assertEqual(validate_with(lambda entry: None), "")

        joined = validate_with(lambda entry: entry.__setitem__("used_in", []))
        self.assertIn("introduced_in.subtopic", joined)
        self.assertIn("must be present in used_in", joined)

        joined = validate_with(lambda entry: entry.__setitem__("used_in", [TARGET, TARGET]))
        self.assertIn(f"duplicate used_in subtopic {TARGET!r}", joined)

        def cross_subject_introduced(entry):
            entry["introduced_in"]["subtopic"] = self.os_target
            entry["used_in"] = [self.os_target]

        joined = validate_with(cross_subject_introduced)
        self.assertIn("cross-subject introduced_in subtopic", joined)
        self.assertIn(f"belongs to subject 'os', not 'db'", joined)
        self.assertNotIn("must be present in used_in", joined)

        joined = validate_with(lambda entry: entry.__setitem__("used_in", [TARGET, self.os_target]))
        self.assertIn("cross-subject used_in subtopic", joined)
        self.assertIn(f"belongs to subject 'os', not 'db'", joined)

        validate_with(lambda entry: entry.__setitem__("used_in", []))
        code, _, err = self.run_cli("validate")
        self.assertEqual(code, 2)
        self.assertIn("glossary/db.json", err)
        self.assertIn("must be present in used_in", err)

    def test_cli_rejects_cross_subject_target_even_in_active_session(self):
        self.add_backfill("db", "ACID")
        self.start_learn(self.os_target)
        db_path = self.root / "glossary/db.json"
        db_before = db_path.read_text(encoding="utf-8")

        code, _, err = self.run_cli(
            "glossary", "add", "--subject", "db", "--term", "Cross",
            "--definition", "Should not be added.", "--tier", "must-know",
            "--target", self.os_target, "--source", "POSTGRES-TUTORIAL",
        )
        self.assertEqual(code, 2)
        self.assertIn("belongs to subject 'os', not 'db'", err)
        self.assertEqual(db_path.read_text(encoding="utf-8"), db_before)

        code, _, err = self.run_cli(
            "glossary", "add", "--subject", "db", "--term", "CrossBackfill",
            "--definition", "Should not be added.", "--tier", "must-know",
            "--target", self.os_target, "--source", "POSTGRES-TUTORIAL",
            "--backfill", "--session-id", "historical", "--timestamp", "2026-01-02T03:04:05Z",
        )
        self.assertEqual(code, 2)
        self.assertIn("belongs to subject 'os', not 'db'", err)
        self.assertEqual(db_path.read_text(encoding="utf-8"), db_before)

        code, _, err = self.run_cli(
            "glossary", "use", "--subject", "db", "--terms", "ACID",
            "--target", self.os_target,
        )
        self.assertEqual(code, 2)
        self.assertIn("belongs to subject 'os', not 'db'", err)
        self.assertEqual(db_path.read_text(encoding="utf-8"), db_before)

        code, _, err = self.run_cli(
            "glossary", "list", "--subject", "db", "--target", self.os_target,
        )
        self.assertEqual(code, 2)
        self.assertIn("belongs to subject 'os', not 'db'", err)
        self.assertEqual(db_path.read_text(encoding="utf-8"), db_before)
        finish_verified(self.study, "Cross-subject rejection test")


if __name__ == "__main__":
    unittest.main()
