"""Acceptance tests for reviewed knowledge packs (issue #2)."""

from __future__ import annotations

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
sys.path.insert(0, str(Path(__file__).resolve().parent))

from study import (  # noqa: E402
    EVIDENCE_CONTEXTS,
    KNOWLEDGE_PACK_INTEGRATION_VERSION,
    PACK_STATUSES,
    Study,
    StudyStore,
    build_parser,
    build_source_record,
    iso,
    main,
    migrate_root,
    now_utc,
    pack_content_digest,
    parity_report,
    validate_pack_content,
    write_json,
)
from study_lib.knowledge_packs import backfill_knowledge_packs_conn  # noqa: E402
from study_lib.sources import evaluate_claim_support  # noqa: E402
from study_lib.store import SCHEMA_MIGRATIONS  # noqa: E402
from pack_fixtures import build_fixture_pack, ensure_reviewed_pack  # noqa: E402

PROJECT = Path(__file__).resolve().parent.parent
TARGET = "db.foundations.purpose"
NEXT = "db.foundations.relational"
OTHER_TARGET = "os.foundations.role"


def quiet():
    return redirect_stdout(io.StringIO())


def _review(study, target, revision, *, decision="approve", reviewer="fresh-pack-reviewer",
            author=None, findings=None, checks=None, reviewed_at=None, schema_version=1,
            content_digest=None):
    record = study._pack_get_revision(target, revision)
    reviewer_obj = reviewer if isinstance(reviewer, dict) else {
        "identity": reviewer,
        "kind": "fresh_read_only_agent",
        "fresh_context": True,
        "model": "test-model",
    }
    return {
        "schema_version": schema_version,
        "pack_id": target,
        "revision": revision,
        "content_digest": content_digest or record["content_digest"],
        "reviewer": reviewer_obj,
        "decision": decision,
        "reviewed_at": reviewed_at or iso(now_utc()),
        "checks": checks if checks is not None else [
            {"id": "technical_truth", "passed": True, "notes": "checked against primary sources"}
        ],
        "findings": findings or [],
        "summary": "test review",
    }


def _activate(study, target=TARGET, *, mutate=None, revision=1,
              author="fixture-pack-author"):
    record = build_fixture_pack(study, target, revision=revision)
    record["author"] = author
    if mutate is not None:
        mutate(record)
    imported = study.import_knowledge_pack(record)
    revision_record = imported["revision_record"]
    study.review_knowledge_pack(
        target, revision, _review(study, target, revision, content_digest=revision_record["content_digest"]),
    )
    study.publish_knowledge_pack(target, revision, "maintainer-test", "publish reviewed fixture pack")
    return study._pack_get_revision(target, revision)


def _session_review(study, decision="approve", findings=None):
    session = study.current_session()
    return {
        "schema_version": 1,
        "session_id": session["id"],
        "reviewer": {
            "identity": "fresh-session-reviewer",
            "kind": "fresh_read_only_agent",
            "fresh_context": True,
            "model": "test-model",
        },
        "decision": decision,
        "findings": findings or [],
    }


def make_root(files=("curriculum.json", "policy.json", "resources.md")):
    temp = tempfile.TemporaryDirectory(prefix="knowledge-pack-test-")
    root = Path(temp.name)
    for name in files:
        source = PROJECT / name
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    (root / "artifacts/library").mkdir(parents=True)
    shutil.copy2(
        PROJECT / "artifacts/library/manifest.json",
        root / "artifacts/library/manifest.json",
    )
    (root / "state").mkdir()
    write_json(root / "state/progress.json", {"subtopics": {}, "milestones": {}})
    write_json(root / "state/current_session.json", {"active": None})
    write_json(root / "state/flashcards.json", {"cards": []})
    (root / "state/activity.jsonl").write_text("", encoding="utf-8")
    return temp, root


class KnowledgePackTestCase(unittest.TestCase):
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

    def start_lesson(self, target=TARGET, depth=None):
        with quiet():
            self.study.preflight(target, depth or "safe")
        return self.study.start("learn", [target], depth=depth)

    def test_pack_schema_claims_conflicts_versions_and_immutability(self):
        # Register two scoped primary sources with a declared conflict.
        record_a = build_source_record(
            source_id="CONFLICT-DOC-A", authority_type="primary_documentation",
            urls=["https://example.org/a"], use="ExampleDB 2.1 documentation.",
            caution="Scoped to ExampleDB 2.1.", subjects=["db"],
            apis=["ExampleDB"], topics=["transactions"], implementation="ExampleDB",
            implementation_scope="ExampleDB engine", version_scope="ExampleDB 2.x and 3.x",
            versions=["2.1", "3.0"], capabilities=["technical_semantics", "implementation_behavior", "coverage"],
            licence={"name": "CC BY", "url": "https://creativecommons.org/licenses/by/4.0/", "attribution_notes": "Attribution required."},
            accessed_at="2026-12-17", reviewed_at="2026-12-17", status="active",
            review_identity="source-reviewer", review_reason="Primary docs verified.",
            conflicts=[{"source_id": "CONFLICT-DOC-B", "scope": "default isolation", "resolution": "Prefer A for ExampleDB 2.1+; B is legacy 1.x.", "preferred": "CONFLICT-DOC-A"}],
            provenance_origin="source add",
        )
        record_b = build_source_record(
            source_id="CONFLICT-DOC-B", authority_type="primary_documentation",
            urls=["https://example.org/b"], use="ExampleDB 1.x documentation.",
            caution="Legacy.", subjects=["db"], apis=["ExampleDB"],
            topics=["transactions"], implementation="ExampleDB",
            implementation_scope="ExampleDB engine", version_scope="ExampleDB 1.x",
            versions=["1.0"], capabilities=["technical_semantics", "implementation_behavior", "coverage"],
            licence={"name": "CC BY", "url": "https://creativecommons.org/licenses/by/4.0/", "attribution_notes": "Attribution required."},
            accessed_at="2026-12-17", reviewed_at="2026-12-17", status="active",
            review_identity="source-reviewer", review_reason="Primary docs verified.",
            provenance_origin="source add",
        )
        self.study.add_source(record_b)
        self.study.add_source(record_a)

        def base_pack(revision, source_ids, claim_scope=None, claim_type="implementation_behavior"):
            pack = build_fixture_pack(self.study, TARGET, revision=revision)
            pack["sources"] = list(source_ids)
            pack["claims"] = [{
                "claim_id": "C-SCOPED",
                "statement": "ExampleDB behavior claim.",
                "claim_type": claim_type,
                "scope": claim_scope or {
                    "subject": "db", "topic": "transactions", "api": "ExampleDB",
                    "api_version": "2.1", "implementation": "ExampleDB",
                    "implementation_version": "2.1",
                },
                "source_ids": [source_ids[0]],
                "outcome": "interview_ready",
                "locators": [{
                    "source_id": source_ids[0],
                    "url": self.study.get_source(source_ids[0])["urls"][0],
                    "section": "Transactions section",
                    "anchor": "#txn",
                }],
            }]
            pack["explanations"][0]["claim_ids"] = ["C-SCOPED"]
            for concept in pack["core_concepts"]:
                concept["claim_ids"] = ["C-SCOPED"]
            for prompt in pack["assessment_prompts"]:
                prompt["claim_ids"] = ["C-SCOPED"]
            return pack

        # Version-scoped implementation claim must match source versions/scope.
        bad_version = base_pack(1, ["CONFLICT-DOC-A"], {
            "subject": "db", "api": "ExampleDB", "implementation": "ExampleDB",
            "implementation_version": "9.9",
        })
        with self.assertRaises(ValueError) as error:
            self.study.import_knowledge_pack(bad_version)
        self.assertIn("version", str(error.exception))
        self.assertIsNone(self.study._pack_get_record(TARGET))

        # Missing locator / wrong URL / mismatched outcome rejected.
        missing_locator = base_pack(1, ["CONFLICT-DOC-A"])
        missing_locator["claims"][0]["locators"] = []
        with self.assertRaises(ValueError) as error:
            self.study.import_knowledge_pack(missing_locator)
        self.assertIn("locators", str(error.exception))
        wrong_url = base_pack(1, ["CONFLICT-DOC-A"])
        wrong_url["claims"][0]["locators"][0]["url"] = "https://example.org/not-registered"
        with self.assertRaises(ValueError) as error:
            self.study.import_knowledge_pack(wrong_url)
        self.assertIn("not registered", str(error.exception))
        bad_outcome = base_pack(1, ["CONFLICT-DOC-A"])
        bad_outcome["outcomes"]["interview_ready"] = "Different outcome wording."
        with self.assertRaises(ValueError) as error:
            self.study.import_knowledge_pack(bad_outcome)
        self.assertIn("outcomes must exactly match", str(error.exception))

        # Declared conflicts used in one pack require a scope-specific
        # resolution matching the registry's preferred source.
        both = base_pack(1, ["CONFLICT-DOC-A", "CONFLICT-DOC-B"], {
            "subject": "db", "api": "ExampleDB", "implementation": "ExampleDB",
            "implementation_version": "2.1",
        })
        with self.assertRaises(ValueError) as error:
            self.study.import_knowledge_pack(both)
        self.assertIn("conflicting sources", str(error.exception))
        both["conflict_resolutions"] = [{
            "conflict_id": "CR-1",
            "source_ids": ["CONFLICT-DOC-A", "CONFLICT-DOC-B"],
            "scope": "default isolation",
            "preferred_source_id": "CONFLICT-DOC-A",
            "resolution": "ExampleDB 2.1+ uses A; B covers legacy 1.x only.",
            "claim_ids": ["C-SCOPED"],
        }]
        # A single claim cannot cite both conflicting sources even with a pack resolution.
        both["claims"][0]["source_ids"] = ["CONFLICT-DOC-A", "CONFLICT-DOC-B"]
        both["claims"][0]["locators"].append({
            "source_id": "CONFLICT-DOC-B",
            "url": self.study.get_source("CONFLICT-DOC-B")["urls"][0],
            "section": "Transactions section",
        })
        with self.assertRaises(ValueError) as error:
            self.study.import_knowledge_pack(both)
        self.assertIn("conflicting sources", str(error.exception))
        # Separate scoped claims + resolution imports as a draft; preferred
        # mismatch is rejected.
        scoped = base_pack(1, ["CONFLICT-DOC-A", "CONFLICT-DOC-B"], {
            "subject": "db", "api": "ExampleDB", "implementation": "ExampleDB",
            "implementation_version": "1.0",
        })
        scoped["claims"][0]["source_ids"] = ["CONFLICT-DOC-B"]
        scoped["claims"][0]["locators"] = [{
            "source_id": "CONFLICT-DOC-B",
            "url": self.study.get_source("CONFLICT-DOC-B")["urls"][0],
            "section": "Legacy transactions",
        }]
        scoped["conflict_resolutions"] = [{
            "conflict_id": "CR-1",
            "source_ids": ["CONFLICT-DOC-B", "CONFLICT-DOC-A"],
            "scope": "default isolation",
            "preferred_source_id": "CONFLICT-DOC-B",
            "resolution": "Wrong preference.",
            "claim_ids": ["C-SCOPED"],
        }]
        with self.assertRaises(ValueError) as error:
            self.study.import_knowledge_pack(scoped)
        self.assertIn("preferred", str(error.exception))
        scoped["conflict_resolutions"][0]["preferred_source_id"] = "CONFLICT-DOC-A"
        scoped["conflict_resolutions"][0]["resolution"] = "A is preferred for ExampleDB 2.1+."
        imported = self.study.import_knowledge_pack(scoped)
        self.assertTrue(imported["created"])
        self.assertEqual(imported["revision_record"]["status"], "draft")

        # Claim-level capability support also rejects conflicting citations.
        support = evaluate_claim_support(
            self.study._source_map(),
            {"claim_type": "implementation_behavior", "subject": "db", "implementation": "ExampleDB",
             "implementation_version": "2.1"},
            ["CONFLICT-DOC-A", "CONFLICT-DOC-B"],
            policy=self.study.policy,
        )
        self.assertFalse(support["supported"])
        self.assertTrue(any("conflicting sources" in error for error in support["errors"]))

        # Duplicate identical revision import is idempotent; changed content
        # for an existing revision and skipped revision numbers are rejected.
        again = self.study.import_knowledge_pack(json.loads(json.dumps(scoped)))
        self.assertFalse(again["created"])
        self.assertEqual(again["revision_record"]["content_digest"], imported["revision_record"]["content_digest"])
        changed = json.loads(json.dumps(scoped))
        changed["explanations"][0]["text"] += " Changed."
        with self.assertRaises(ValueError) as error:
            self.study.import_knowledge_pack(changed)
        self.assertIn("already exists with different content", str(error.exception))
        skipped = json.loads(json.dumps(scoped))
        skipped["revision"] = 3
        with self.assertRaises(ValueError) as error:
            self.study.import_knowledge_pack(skipped)
        self.assertIn("next revision", str(error.exception))
        self.assertEqual(len(self.study._pack_list_revisions(TARGET)), 1)
        self.assertTrue(self.study.knowledge_pack_validate(TARGET)["ok"])

    def test_trust_lifecycle_review_independence_and_maintainer_publish(self):
        record = build_fixture_pack(self.study, TARGET, revision=1)
        imported = self.study.import_knowledge_pack(record)
        rev = imported["revision_record"]
        self.assertEqual(rev["status"], "draft")
        self.assertEqual(rev["author"], "fixture-pack-author")
        digest = rev["content_digest"]

        # Draft cannot publish without independent review.
        with self.assertRaises(ValueError) as error:
            self.study.publish_knowledge_pack(TARGET, 1, "maintainer", "publish draft")
        self.assertIn("independently reviewed", str(error.exception))

        # Author cannot self-approve; malformed contract fields reject atomically.
        for overrides, expected in (
            ({"reviewer": "fixture-pack-author"}, "independent"),
            ({"reviewer": {"identity": "same", "fresh_context": False}}, "fresh_context"),
            ({"reviewed_at": "not-a-time"}, "timestamp"),
            ({"schema_version": 2}, "schema_version"),
            ({"content_digest": "0" * 64}, "content_digest"),
            ({"decision": "ship"}, "decision"),
            ({"findings": [{"finding_id": "f1", "severity": "high", "status": "open", "summary": "wrong"}]}, "blocking findings"),
            ({"checks": [{"id": "truth", "passed": False, "notes": "failed"}]}, "checks"),
        ):
            payload = _review(self.study, TARGET, 1, **overrides)
            with self.assertRaises(ValueError) as error:
                self.study.review_knowledge_pack(TARGET, 1, payload)
            self.assertIn(expected, str(error.exception))
            self.assertEqual(self.study._pack_get_revision(TARGET, 1)["status"], "draft")

        # Low/info open findings do not block approval; high/medium must be resolved.
        medium_open = _review(
            self.study, TARGET, 1,
            findings=[{
                "finding_id": "f-medium", "severity": "medium", "status": "open",
                "summary": "Locator wording imprecise", "detail": "Tighten paragraph locator.",
            }],
        )
        with self.assertRaises(ValueError) as error:
            self.study.review_knowledge_pack(TARGET, 1, medium_open)
        self.assertIn("blocking findings", str(error.exception))
        medium_resolved = _review(
            self.study, TARGET, 1,
            findings=[{
                "finding_id": "f-medium", "severity": "medium", "status": "resolved",
                "summary": "Locator wording imprecise", "detail": "Tighten paragraph locator.",
                "resolution": "Locator fixed in r1 text before approval.",
                "resolved_at": iso(now_utc()),
            }, {
                "finding_id": "f-low", "severity": "low", "status": "open",
                "summary": "Optional future refinement", "detail": "Not blocking.",
            }],
        )
        reviewed = self.study.review_knowledge_pack(TARGET, 1, medium_resolved)
        self.assertEqual(reviewed["revision_record"]["status"], "reviewed")
        self.assertEqual(reviewed["review"]["decision"], "approve")
        self.assertEqual(reviewed["review"]["reviewer_identity"], "fresh-pack-reviewer")
        self.assertEqual(reviewed["review"]["content_digest"], digest)
        self.assertEqual(len(reviewed["review"]["findings"]), 2)

        # Maintainer boundary: identity and reason required to publish.
        with self.assertRaises(ValueError) as error:
            self.study.publish_knowledge_pack(TARGET, 1, "", "reason")
        self.assertIn("maintainer", str(error.exception))
        with self.assertRaises(ValueError) as error:
            self.study.publish_knowledge_pack(TARGET, 1, "maintainer", "  ")
        self.assertIn("reason", str(error.exception))
        published = self.study.publish_knowledge_pack(
            TARGET, 1, "maintainer-test", "Independent review approved",
            request_id="publish-r1",
        )
        self.assertEqual(published["revision_record"]["status"], "active")
        self.assertEqual(published["pack"]["active_revision"], 1)
        replay = self.study.publish_knowledge_pack(
            TARGET, 1, "maintainer-test", "Independent review approved",
            request_id="publish-r1",
        )
        self.assertEqual(replay["revision_record"]["revision"], 1)
        self.assertEqual(
            len([r for r in self.study._pack_list_revisions(TARGET) if r["status"] == "active"]), 1
        )

        # Revision 2: reject -> quarantined; changes_requested -> draft.
        record2 = build_fixture_pack(self.study, TARGET, revision=2)
        record2["explanations"][0]["text"] += " Revision 2."
        rev2 = self.study.import_knowledge_pack(record2)["revision_record"]
        rejected = self.study.review_knowledge_pack(
            TARGET, 2, _review(
                self.study, TARGET, 2, decision="reject",
                content_digest=rev2["content_digest"],
                findings=[{"finding_id": "f-reject", "severity": "high", "status": "open", "summary": "Wrong statement", "detail": "Fix."}],
            ),
        )
        self.assertEqual(rejected["revision_record"]["status"], "quarantined")
        record3 = build_fixture_pack(self.study, TARGET, revision=3)
        record3["explanations"][0]["text"] += " Revision 3."
        rev3 = self.study.import_knowledge_pack(record3)["revision_record"]
        changes = self.study.review_knowledge_pack(
            TARGET, 3, _review(
                self.study, TARGET, 3, decision="changes_requested",
                content_digest=rev3["content_digest"],
                findings=[{"finding_id": "f-change", "severity": "low", "status": "open", "summary": "Clarify", "detail": "Optional"}],
            ),
        )
        self.assertEqual(changes["revision_record"]["status"], "draft")
        # Active revision 1 stays active while later drafts/changes exist.
        self.assertEqual(self.study.current_pack_binding(TARGET)["revision"], 1)
        # Quarantined revision cannot be reviewed again; import a new revision.
        with self.assertRaises(ValueError) as error:
            self.study.review_knowledge_pack(
                TARGET, 2, _review(self.study, TARGET, 2, content_digest=rev2["content_digest"]),
            )
        self.assertIn("cannot receive a new review", str(error.exception))

        # Publishing revision 3 supersedes revision 1.
        approved3 = self.study.review_knowledge_pack(
            TARGET, 3, _review(self.study, TARGET, 3, content_digest=rev3["content_digest"]),
        )
        self.assertEqual(approved3["revision_record"]["status"], "reviewed")
        self.study.publish_knowledge_pack(TARGET, 3, "maintainer-test", "Updated reviewed content")
        self.assertEqual(self.study._pack_get_revision(TARGET, 1)["status"], "superseded")
        self.assertEqual(self.study._pack_get_revision(TARGET, 3)["status"], "active")
        self.assertEqual(self.study.current_pack_binding(TARGET)["revision"], 3)

        # Failure injection rolls back publish atomically.
        record4 = build_fixture_pack(self.study, TARGET, revision=4)
        record4["explanations"][0]["text"] += " Revision 4."
        rev4 = self.study.import_knowledge_pack(record4)["revision_record"]
        self.study.review_knowledge_pack(
            TARGET, 4, _review(self.study, TARGET, 4, content_digest=rev4["content_digest"]),
        )
        conn = sqlite3.connect(self.root / "state/study.db")
        conn.execute(
            "CREATE TRIGGER fail_publish_event BEFORE INSERT ON events "
            "BEGIN SELECT RAISE(ABORT, 'injected publish failure'); END"
        )
        conn.commit()
        conn.close()
        version_before = self.study.store.state_version()
        events_before = len(self.study.activity())
        with self.assertRaises(sqlite3.IntegrityError):
            self.study.publish_knowledge_pack(TARGET, 4, "maintainer-test", "Should roll back")
        conn = sqlite3.connect(self.root / "state/study.db")
        conn.execute("DROP TRIGGER fail_publish_event")
        conn.commit()
        conn.close()
        self.assertEqual(self.study.store.state_version(), version_before)
        self.assertEqual(len(Study(self.root).activity()), events_before)
        self.assertEqual(Study(self.root)._pack_get_revision(TARGET, 4)["status"], "reviewed")
        self.assertEqual(Study(self.root)._pack_get_revision(TARGET, 3)["status"], "active")

        # CLI research list/show/validate/check.
        code, out, err = self.run_cli("research", "list", "--status", "active", "--json")
        self.assertEqual(code, 0, err)
        listed = json.loads(out)
        self.assertEqual(listed[0]["pack_id"], TARGET)
        self.assertEqual(listed[0]["effective_status"], "active")
        code, out, err = self.run_cli("research", "show", "--target", TARGET, "--revision", "1", "--json")
        self.assertEqual(code, 0, err)
        shown = json.loads(out)
        self.assertEqual(shown["selected_revision"]["status"], "superseded")
        self.assertEqual(shown["active_revision_record"]["revision"], 3)
        code, out, err = self.run_cli("research", "validate", "--target", TARGET, "--json")
        self.assertEqual(code, 0, err)
        self.assertTrue(json.loads(out)["ok"])
        code, out, err = self.run_cli("research", "check", "--json")
        self.assertEqual(code, 0, err)
        checks = json.loads(out)
        self.assertTrue(checks["ok"])
        self.assertTrue(checks["export_fresh"])

    def test_licence_excerpt_validation_and_policy_limits(self):
        source = self.study.get_source("POSTGRES-TUTORIAL")
        self.assertEqual(source["licence"]["name"], "unspecified")

        def with_excerpt(**overrides):
            def mutate(pack):
                pack["excerpts"] = [{
                    "excerpt_id": "ex-1",
                    "source_id": "POSTGRES-TUTORIAL",
                    "text": "A bounded excerpt.",
                    "locator": {
                        "url": source["urls"][0],
                        "section": "Tutorial",
                        "anchor": "#TUTORIAL",
                    },
                    "licence_name": "PostgreSQL License",
                    "attribution": "Attribution text.",
                }]
                pack["excerpts"][0].update(overrides)
            return mutate

        # Unspecified licence cannot be excerpted.
        pack = build_fixture_pack(self.study, TARGET, revision=1)
        with_excerpt()(pack)
        with self.assertRaises(ValueError) as error:
            self.study.import_knowledge_pack(pack)
        self.assertIn("not permitted for excerpts", str(error.exception))

        # Add a source with PostgreSQL License (allowed by policy) and build a
        # clean pack with one bounded attributed excerpt.
        licensed = build_source_record(
            source_id="LICENSED-DOC", authority_type="primary_documentation",
            urls=["https://example.org/docs/wal"], use="Primary docs for ExampleDB WAL.",
            caution="Scoped.", subjects=["db"], apis=["ExampleDB"], topics=["WAL"],
            implementation="ExampleDB", implementation_scope="ExampleDB WAL",
            version_scope="ExampleDB 2.x", versions=["2.0"],
            capabilities=["technical_semantics", "implementation_behavior", "coverage"],
            licence={
                "name": "PostgreSQL License",
                "url": "https://www.postgresql.org/about/licence/",
                "attribution_notes": "Retain copyright notice for excerpts.",
            },
            accessed_at="2026-12-17", reviewed_at="2026-12-17", status="active",
            review_identity="reviewer", review_reason="Primary docs verified.",
        )
        self.study.add_source(licensed)
        valid_pack = build_fixture_pack(self.study, TARGET, revision=1)
        valid_pack["sources"] = ["LICENSED-DOC"]
        valid_pack["claims"][0].update({
            "source_ids": ["LICENSED-DOC"],
            "scope": {"subject": "db", "implementation": "ExampleDB", "implementation_version": "2.0"},
            "locators": [{
                "source_id": "LICENSED-DOC", "url": "https://example.org/docs/wal",
                "section": "28.3 Write-Ahead Logging", "anchor": "#WAL",
            }],
        })
        valid_pack["excerpts"] = [{
            "excerpt_id": "ex-1", "source_id": "LICENSED-DOC",
            "text": "x" * 120,
            "locator": {"url": "https://example.org/docs/wal", "section": "28.3 Write-Ahead Logging"},
            "licence_name": "PostgreSQL License",
            "attribution": "ExampleDB Documentation, PostgreSQL License.",
        }]
        imported = self.study.import_knowledge_pack(valid_pack)
        self.assertTrue(imported["created"])

        cases = [
            ({"text": "x" * 601}, "max_excerpt_chars"),
            ({"licence_name": "MIT"}, "does not match source licence"),
            ({"attribution": ""}, "attribution"),
            ({"locator": {"url": "https://example.org/other", "section": "x"}}, "locator.url"),
        ]
        for overrides, expected in cases:
            candidate = build_fixture_pack(self.study, TARGET, revision=2)
            candidate["sources"] = ["LICENSED-DOC"]
            candidate["claims"] = json.loads(json.dumps(valid_pack["claims"]))
            candidate["explanations"] = json.loads(json.dumps(valid_pack["explanations"]))
            candidate["core_concepts"] = json.loads(json.dumps(valid_pack["core_concepts"]))
            candidate["assessment_prompts"] = json.loads(json.dumps(valid_pack["assessment_prompts"]))
            candidate["excerpts"] = json.loads(json.dumps(valid_pack["excerpts"]))
            candidate["excerpts"][0].update(overrides)
            with self.assertRaises(ValueError) as error:
                self.study.import_knowledge_pack(candidate)
            self.assertIn(expected, str(error.exception))

        # Total pack excerpt limit is enforced across multiple excerpts.
        many = build_fixture_pack(self.study, TARGET, revision=2)
        many["sources"] = ["LICENSED-DOC"]
        many["claims"] = json.loads(json.dumps(valid_pack["claims"]))
        many["explanations"] = json.loads(json.dumps(valid_pack["explanations"]))
        many["core_concepts"] = json.loads(json.dumps(valid_pack["core_concepts"]))
        many["assessment_prompts"] = json.loads(json.dumps(valid_pack["assessment_prompts"]))
        many["excerpts"] = [
            {
                "excerpt_id": f"ex-{i}", "source_id": "LICENSED-DOC", "text": "y" * 550,
                "locator": {"url": "https://example.org/docs/wal", "section": "Section"},
                "licence_name": "PostgreSQL License", "attribution": "ExampleDB docs.",
            }
            for i in range(3)
        ]
        with self.assertRaises(ValueError) as error:
            self.study.import_knowledge_pack(many)
        self.assertIn("max_pack_excerpt_chars", str(error.exception))

        # Tightening policy excerpt limits is detected by validation of content.
        policy = json.loads((self.root / "policy.json").read_text(encoding="utf-8"))
        policy["knowledge_packs"]["max_excerpt_chars"] = 50
        write_json(self.root / "policy.json", policy)
        with quiet():
            self.study.sync()
        validation = self.study.knowledge_pack_validate(TARGET, revision=1)
        self.assertFalse(validation["ok"])
        self.assertTrue(any("max_excerpt_chars" in e for e in validation["errors"]))

    def test_source_update_and_correction_pack_invalidation_and_views(self):
        self._prepare_full_lesson_pack()
        session = self.start_lesson()
        artifact_path = "artifacts/lessons/db/pack-evidence.html"
        (self.root / artifact_path).parent.mkdir(parents=True, exist_ok=True)
        (self.root / artifact_path).write_text("<html><body>pack evidence</body></html>", encoding="utf-8")
        evidence = {
            "schema_version": 1, "status": "passed",
            "command": "python3 -m unittest tests.test_knowledge_packs",
            "exit_code": 0, "tested_at": iso(now_utc()), "tester": "tester",
            "summary": "artifact loaded",
        }
        self.study.note(TARGET, "Reviewed pack note.", sources=["POSTGRES-TUTORIAL"])
        self.study.flashcard(TARGET, "What is WAL?", "Crash recovery logging.", sources=["POSTGRES-TUTORIAL"])
        self.study.glossary_add(
            "db", "DBMS", "Software managing shared structured data centrally.",
            "must-know", TARGET, ["POSTGRES-TUTORIAL"],
        )
        self.study.artifact(TARGET, artifact_path, False, sources=["POSTGRES-TUTORIAL"], test_evidence=evidence)
        self.study.assess(
            TARGET, 2, "Why transactions?", "Atomic durable isolated", "recall", 0, None,
            concept=f"outcome:{TARGET}:interview_ready", context="formative",
        )
        approved = self.study.verify_session(reviewer_result=_session_review(self.study))
        self.assertEqual(approved["status"], "verified")
        self.assertEqual(len(approved["content_approved"]), 4)
        self.assertTrue(self.study.trusted_notes(TARGET))
        self.assertTrue(self.study.visible_glossary("db")["terms"])
        self.assertTrue(self.study.due_cards(True))
        self.assertTrue(self.study.trusted_artifacts(TARGET))
        session_before = json.loads(json.dumps(self.study.current_session()))
        history_before = json.loads(json.dumps(self.study.progress["subtopics"][TARGET]["history"]))
        correction_count = len(StudyStore(self.root).list_corrections())

        # Source registry update invalidates the active pack and propagates a
        # first-class correction to dependent content/evidence.
        source = self.study.get_source("POSTGRES-TUTORIAL")
        with quiet():
            self.study.update_source("POSTGRES-TUTORIAL", {"use": source["use"] + " Revised."})
        stale_pack = self.study._pack_get_record(TARGET)
        self.assertIsNone(stale_pack["active_revision"])
        self.assertEqual(stale_pack["status"], "stale")
        stale_rev = self.study._pack_get_revision(TARGET, 1)
        self.assertEqual(stale_rev["status"], "stale")
        self.assertIn("source_changed", stale_rev["stale_reason"])
        corrections = StudyStore(self.root).list_corrections()
        self.assertEqual(len(corrections), correction_count + 1)
        correction = corrections[-1]
        self.assertIn(TARGET, correction["pack_ids"])
        self.assertIn(TARGET, correction["affected_targets"])
        # Content/evidence marked stale without rewriting original sessions.
        items = StudyStore(self.root).list_content_items(target=TARGET)
        self.assertTrue(items)
        self.assertTrue(all(item["status"] == "stale" for item in items))
        entry = self.study.progress["subtopics"][TARGET]
        self.assertTrue(entry["history"][0]["stale"])
        self.assertTrue(entry["flagged_for_reevaluation"])
        self.assertEqual(entry["stale_evidence_count"], 1)
        self.assertEqual(self.study.current_session()["events"], session_before["events"])
        for before, after in zip(history_before, entry["history"]):
            self.assertEqual(before["score"], after["score"])
            self.assertEqual(before["timestamp"], after["timestamp"])
            self.assertEqual(before["concept"], after["concept"])
        # Trusted read paths hide stale pack-bound content.
        self.assertEqual(self.study.trusted_notes(TARGET), [])
        self.assertEqual(self.study.visible_glossary("db")["terms"], [])
        self.assertEqual(self.study.due_cards(True), [])
        self.assertEqual(self.study.trusted_artifacts(TARGET), [])
        # Preflight now falls back to provisional instruction.
        self.assertEqual(
            self.study.preflight(TARGET)["knowledge_pack"]["status"], "stale"
        )
        self.assertFalse(self.study.preflight(TARGET)["knowledge_pack"]["trusted"])
        self.assertTrue(self.study.knowledge_pack_list(status="stale"))

        # New reviewed/published revision restores trust but does not revive
        # stale content automatically.
        ensure_reviewed_pack(self.study, TARGET)
        self.study.preflight(TARGET)
        self.assertTrue(self.study.preflight(TARGET)["knowledge_pack"]["trusted"])
        self.assertEqual(self.study.trusted_notes(TARGET), [])
        self.study.finish("stale lesson", interrupted=True)

        # Explicit correction --pack marks the pack and dependents stale.
        new_session = self.start_lesson()
        self.study.note(TARGET, "Fresh approved note?", sources=["POSTGRES-TUTORIAL"])
        self.study.assess(TARGET, 2, "Check", "answer", "recall", 0, None, context="formative")
        self.study.verify_session(reviewer_result=_session_review(self.study))
        correction_before = len(StudyStore(self.root).list_corrections())
        pack_before = self.study._pack_get_record(TARGET)
        result = self.study.correction(
            "Correct reviewed pack statement", packs=[TARGET], actor="maintainer-test",
            request_id="corr-pack-1",
        )
        self.assertEqual(len(StudyStore(self.root).list_corrections()), correction_before + 1)
        self.assertEqual(result["pack_ids"], [TARGET])
        self.assertIn("pack_ids", result["scope"])
        self.assertIsNone(self.study._pack_get_record(TARGET)["active_revision"])
        self.assertEqual(self.study._pack_get_record(TARGET)["status"], "stale")
        replay = self.study.correction(
            "Correct reviewed pack statement", packs=[TARGET], actor="maintainer-test",
            request_id="corr-pack-1",
        )
        self.assertEqual(replay["correction_id"], result["correction_id"])
        self.assertEqual(len(StudyStore(self.root).list_corrections()), correction_before + 1)
        self.assertEqual(self.study.current_session()["id"], new_session["id"])
        self.study.finish("pack correction", interrupted=True)
        self.assertNotEqual(pack_before["active_revision"], None)

    def _prepare_full_lesson_pack(self):
        _activate(self.study, TARGET)

    def test_preflight_loading_staleness_and_dependency_cascade(self):
        _activate(self.study, TARGET)
        # Relational depends on purpose pack (curriculum prerequisite).
        def add_dependency(pack):
            pack["dependencies"] = [{
                "target": TARGET,
                "relation": "prerequisite",
                "pack_id": TARGET,
                "revision": 1,
                "digest": self.study._pack_get_revision(TARGET, 1)["digest"],
            }]
        _activate(self.study, NEXT, mutate=add_dependency)
        record = self.study.preflight(NEXT)
        section = record["knowledge_pack"]
        self.assertEqual(section["status"], "trusted")
        self.assertEqual(section["pack_id"], NEXT)
        self.assertEqual(section["pack"]["dependencies"][0]["target"], TARGET)
        self.assertTrue(any(item["id"] == "POSTGRES-TUTORIAL" for item in record["sources"]["all"]))
        self.assertIn("pack:fixture:0", [
            cid for item in record["assessment_blueprint"]["items"]
            for cid in item.get("knowledge_pack_concepts", [])
        ])
        # Publish purpose revision 2 -> dependency digest changes, relational pack goes stale.
        record2 = build_fixture_pack(self.study, TARGET, revision=2)
        record2["explanations"][0]["text"] += " Revision 2 text."
        imported = self.study.import_knowledge_pack(record2)
        rev2 = imported["revision_record"]
        self.study.review_knowledge_pack(
            TARGET, 2, _review(self.study, TARGET, 2, content_digest=rev2["content_digest"]),
        )
        self.study.publish_knowledge_pack(TARGET, 2, "maintainer-test", "New dependency revision")
        self.assertEqual(self.study._pack_get_revision(TARGET, 2)["status"], "active")
        relational = self.study._pack_get_record(NEXT)
        self.assertIsNone(relational["active_revision"])
        self.assertEqual(relational["status"], "stale")
        stale_reasons = self.study._pack_get_revision(NEXT, 1)["stale_reason"]
        self.assertTrue(
            "dependency_not_active" in stale_reasons or "dependency_digest_changed" in stale_reasons,
            stale_reasons,
        )
        # Preflight is stale on knowledge_pack and requires refresh.
        with self.assertRaises(ValueError) as error:
            self.study.start("learn", [NEXT])
        self.assertIn("knowledge_pack", str(error.exception))
        refreshed = self.study.preflight(NEXT)
        self.assertEqual(refreshed["knowledge_pack"]["status"], "stale")
        self.assertFalse(refreshed["knowledge_pack"]["trusted"])
        # Refresh relational revision 2 pinned to purpose revision 2.
        def add_dependency2(pack):
            pack["dependencies"] = [{
                "target": TARGET,
                "relation": "prerequisite",
                "pack_id": TARGET,
                "revision": 2,
                "digest": self.study._pack_get_revision(TARGET, 2)["digest"],
            }]
        _activate(self.study, NEXT, mutate=add_dependency2, revision=2)
        self.assertEqual(self.study.preflight(NEXT)["knowledge_pack"]["status"], "trusted")

        # Time-based freshness (valid_until / review age) is computed dynamically.
        revision = self.study._pack_get_revision(TARGET, 2)
        future = now_utc() + timedelta(days=800)
        freshness = self.study._pack_freshness(revision, as_of=future)
        self.assertTrue(freshness["stale"])
        self.assertIn("valid_until_passed", freshness["reasons"])
        future_context = self.study.knowledge_pack_context(TARGET, as_of=future)[0]
        self.assertEqual(future_context["status"], "stale")
        self.assertFalse(future_context["trusted"])
        self.assertIsNone(future_context["pack"])

        # Dependency relation validation rejects non-prerequisite targets.
        bad_dep = build_fixture_pack(self.study, TARGET, revision=3)
        bad_dep["dependencies"] = [{
            "target": "db.foundations.architecture", "relation": "prerequisite",
            "pack_id": "db.foundations.architecture", "revision": 1,
        }]
        with self.assertRaises(ValueError) as error:
            self.study.import_knowledge_pack(bad_dep)
        self.assertIn("not a curriculum prerequisite", str(error.exception))

    def test_no_pack_provisional_instruction_and_verification_gate(self):
        record = self.study.preflight(TARGET)
        self.assertEqual(record["knowledge_pack"]["status"], "not_available")
        self.assertEqual(record["knowledge_pack"]["integration_version"], KNOWLEDGE_PACK_INTEGRATION_VERSION)
        self.assertFalse(record["knowledge_pack"]["trusted"])
        self.assertIsNone(record["knowledge_pack"]["pack"])
        self.assertEqual(record["knowledge_pack"]["grounding"]["mode"], "provisional_ungrounded")
        self.assertFalse(record["knowledge_pack"]["grounding"]["provisional_instruction_allowed"])
        self.assertIn("provisional", self.study.preflight_summary(record).lower())

        # Default policy refuses ungrounded learn starts atomically with research remediation.
        version_before = self.study.store.state_version()
        events_before = len(self.study.activity())
        with self.assertRaises(ValueError) as error:
            self.study.start("learn", [TARGET])
        self.assertIn("research", str(error.exception).lower())
        self.assertIn("trusted", str(error.exception).lower())
        self.assertIsNone(self.study.current_session())
        self.assertEqual(self.study.store.state_version(), version_before)
        self.assertEqual(len(self.study.activity()), events_before)

        # Explicit policy opt-in enables the provisional fallback for testing.
        policy = json.loads((self.root / "policy.json").read_text(encoding="utf-8"))
        policy["knowledge_packs"]["allow_provisional_instruction"] = True
        write_json(self.root / "policy.json", policy)
        with quiet():
            self.study.sync()
        record = self.study.preflight(TARGET)
        self.assertTrue(record["knowledge_pack"]["grounding"]["provisional_instruction_allowed"])
        self.assertIn("provisional", self.study.preflight_summary(record).lower())

        # Instruction/start remains possible under explicit opt-in without a pack.
        session = self.study.start("learn", [TARGET])
        self.assertIsNone(session["knowledge_packs"][TARGET])
        self.study.note(TARGET, "Provisional note", sources=["POSTGRES-TUTORIAL"])
        self.study.flashcard(TARGET, "Provisional Q?", "Provisional A?", sources=["POSTGRES-TUTORIAL"])
        self.study.glossary_add(
            "db", "Provisional Term", "A provisional definition.",
            "recognise", TARGET, ["POSTGRES-TUTORIAL"],
        )
        self.study.assess(TARGET, 2, "Provisional check?", "Tentative", "recall", 0, None);
        for item in self.study.content_list(session_id=session["id"]):
            self.assertIsNone(item.get("pack_id"))
            self.assertNotIn("knowledge_pack", item.get("data") or {})

        pending = self.study.verify_session()
        checks = {check["id"]: check for check in pending["automated_checks"]}
        self.assertFalse(checks["knowledge_pack_grounding"]["passed"])
        self.assertEqual(pending["status"], "automated_failed")
        approved = self.study.verify_session(reviewer_result=_session_review(self.study))
        self.assertEqual(approved["status"], "failed")
        self.assertFalse(approved["verified"])
        # Normal finish refuses atomically; content stays draft.
        version_before = self.study.store.state_version()
        events_before = len(self.study.activity())
        with self.assertRaises(ValueError) as error:
            self.study.finish("Should not close")
        self.assertIn("verification", str(error.exception))
        self.assertEqual(self.study.store.state_version(), version_before)
        self.assertEqual(len(self.study.activity()), events_before)
        self.assertEqual(self.study.current_session()["id"], session["id"])
        self.assertTrue(all(item["status"] == "draft" for item in self.study.content_list(session_id=session["id"])))

        # Interrupted close is safe but content remains unverified drafts.
        interrupted = self.study.finish("Abandon provisional lesson", interrupted=True)
        self.assertEqual(interrupted["status"], "interrupted")
        self.assertTrue(all(item["status"] == "draft" for item in self.study.content_list(session_id=session["id"])))

        # Maintainer override closes audited overridden, never verified/approved.
        self.start_lesson()
        self.study.note(TARGET, "Override provisional note", sources=["POSTGRES-TUTORIAL"])
        overridden = self.study.finish(
            "Override close", override=True, override_reason="Maintainer explicitly accepts unverified closure",
            maintainer="maintainer-test",
        )
        self.assertEqual(overridden["status"], "finished")
        self.assertEqual(overridden["verification"]["status"], "overridden")
        self.assertFalse(overridden["verification"]["verified"])
        self.assertTrue(all(
            item["status"] == "draft"
            for item in self.study.content_list(target=TARGET)
            if item.get("session_id") == overridden["id"]
        ))

        # Interview start now runs the same trusted-pack readiness gate.
        other_version = self.study.store.state_version()
        other_events = len(self.study.activity())
        with self.assertRaises(ValueError) as error:
            self.study.start("interview", [OTHER_TARGET])
        self.assertIn("research", str(error.exception).lower())
        self.assertIn("trusted", str(error.exception).lower())
        self.assertIsNone(self.study.current_session())
        self.assertEqual(self.study.store.state_version(), other_version)
        self.assertEqual(len(self.study.activity()), other_events)
        # A pre-existing ungrounded interview session still fails verification/finish auditing.
        legacy_interview = {
            "schema_version": 1,
            "id": "legacy-interview-unpacked",
            "path": "sessions/2026/01/legacy-interview-unpacked.json",
            "mode": "interview",
            "owner": "interview",
            "targets": [OTHER_TARGET],
            "status": "active",
            "started_at": "2026-01-01T00:00:00Z",
            "ended_at": None,
            "closed_at": None,
            "active_seconds": None,
            "segments": [{"started_at": "2026-01-01T00:00:00Z", "ended_at": None}],
            "events": [],
            "knowledge_packs": {OTHER_TARGET: None},
            "summary": None,
        }
        self.study.write_session(legacy_interview)
        self.study.set_current_session(legacy_interview)
        self.study.log_activity(legacy_interview, "session_start", "legacy interview started", [OTHER_TARGET])
        self.study.assess(OTHER_TARGET, 2, "Interview answer", "answer", "recall", 0, None)
        result = self.study.verify_session(reviewer_result=_session_review(self.study))
        self.assertFalse(result["verified"])
        self.assertFalse({c["id"]: c for c in result["automated_checks"]}["knowledge_pack_grounding"]["passed"])
        self.assertEqual(self.study.finish("ungrounded interview", interrupted=True)["status"], "interrupted")

    def test_migration_export_rollback_restore_and_parity(self):
        _activate(self.study, TARGET)
        # Add a reviewed (not yet published) revision and a quarantined revision
        # to exercise full lifecycle export.
        for revision, decision in ((2, "approve"), (3, "reject")):
            record = build_fixture_pack(self.study, TARGET, revision=revision)
            record["explanations"][0]["text"] += f" Revision {revision}."
            if decision == "reject":
                rev = self.study.import_knowledge_pack(record)["revision_record"]
                self.study.review_knowledge_pack(
                    TARGET, revision, _review(
                        self.study, TARGET, revision, decision="reject",
                        content_digest=rev["content_digest"],
                        findings=[{"finding_id": "f", "severity": "high", "status": "open", "summary": "bad", "detail": "detail"}],
                    ),
                )
            else:
                rev = self.study.import_knowledge_pack(record)["revision_record"]
                self.study.review_knowledge_pack(
                    TARGET, revision, _review(self.study, TARGET, revision, content_digest=rev["content_digest"]),
                )
        expected_export = self.study.export_knowledge_packs_document()
        export_path = self.root / "knowledge_packs/export.json"
        self.assertTrue(export_path.is_file())
        self.assertEqual(json.loads(export_path.read_text(encoding="utf-8")), expected_export)
        first_text = export_path.read_text(encoding="utf-8")
        self.study.render_knowledge_packs()
        self.assertEqual(export_path.read_text(encoding="utf-8"), first_text)

        # Full rollback export includes knowledge_packs/export.json.
        output_dir = self.root / "rollback-export"
        code, out, err = self.run_cli(
            "research", "export", "--output", str(output_dir / "knowledge_packs/export.json"),
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(
            json.loads((output_dir / "knowledge_packs/export.json").read_text(encoding="utf-8")),
            expected_export,
        )
        # Simulate losing the SQLite DB (rollback to exported JSON inputs).
        shutil.copy2(export_path, self.root / "saved-packs.json")
        db_path = self.root / "state/study.db"
        db_path.unlink()
        for suffix in ("-wal", "-shm"):
            Path(str(db_path) + suffix).unlink(missing_ok=True)
        restored = Study(self.root)
        self.assertEqual(restored.schema_version() if hasattr(restored, "schema_version") else restored.store.schema_version(), 9)
        self.assertEqual(restored.validate(), [])
        self.assertEqual(restored.export_knowledge_packs_document(), expected_export)
        self.assertTrue(restored.current_pack_binding(TARGET))
        self.assertEqual(restored._pack_get_record(TARGET)["latest_revision"], 3)
        self.assertEqual(restored._pack_get_revision(TARGET, 2)["status"], "reviewed")
        self.assertEqual(restored._pack_get_revision(TARGET, 3)["status"], "quarantined")
        self.assertEqual(len(restored._pack_list_reviews(TARGET)), 3)
        report = parity_report(self.root)
        self.assertTrue(report["ok"], report["differences"])
        self.assertTrue(report["checks"]["knowledge_packs_normalized"])
        self.assertTrue(report["checks"]["knowledge_pack_export_fresh"])

        # Export tampering is detected by parity/check and restore recovers.
        tampered = json.loads(export_path.read_text(encoding="utf-8"))
        tampered["packs"][0]["revisions"][0]["title"] = "Tampered title"
        write_json(export_path, tampered)
        report = parity_report(self.root)
        self.assertFalse(report["ok"])
        self.assertIn("knowledge_pack_export", {item["area"] for item in report["differences"]})
        self.assertTrue(any("stale" in e or "differs" in e for e in restored.validate()))
        result = restored.restore_knowledge_packs(json.loads((self.root / "saved-packs.json").read_text(encoding="utf-8")), request_id="restore-1")
        self.assertEqual(len(result["document"]["packs"]), 1)
        replay = restored.restore_knowledge_packs(json.loads((self.root / "saved-packs.json").read_text(encoding="utf-8")), request_id="restore-1")
        self.assertEqual(replay["document"], expected_export)
        self.assertEqual(restored.validate(), [])
        self.assertEqual(parity_report(self.root)["difference_count"], 0)

        # Direct v7 backfill from export is idempotent and content-digest checked.
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("DELETE FROM knowledge_pack_reviews")
        conn.execute("DELETE FROM knowledge_pack_dependencies")
        conn.execute("DELETE FROM knowledge_pack_claims")
        conn.execute("DELETE FROM knowledge_pack_revisions")
        conn.execute("DELETE FROM knowledge_packs")
        conn.commit()
        self.assertEqual(backfill_knowledge_packs_conn(conn, self.root), 1)
        self.assertEqual(backfill_knowledge_packs_conn(conn, self.root), 0)
        conn.commit()
        conn.close()
        self.assertEqual(parity_report(self.root)["difference_count"], 0)
        # Tampered export content_digest is rejected at restore/import.
        bad_doc = json.loads(json.dumps(expected_export))
        bad_doc["packs"][0]["revisions"][0]["content_digest"] = "0" * 64
        with self.assertRaises(ValueError) as error:
            restored.restore_knowledge_packs(bad_doc)
        self.assertIn("content_digest", str(error.exception))
        self.assertEqual(parity_report(self.root)["difference_count"], 0)
        self.assertIn(7, [version for version, _, _ in SCHEMA_MIGRATIONS])

    def test_pilot_pack_bootstrap_technical_contract_and_review_evidence(self):
        # Build an isolated root with the checked-in pilot export and registry
        # export, proving bootstrap/migration restores the reviewed pack.
        temp = tempfile.TemporaryDirectory(prefix="pilot-pack-test-")
        root = Path(temp.name)
        try:
            for name in ("curriculum.json", "policy.json", "resources.json", "resources.md"):
                shutil.copy2(PROJECT / name, root / name)
            (root / "artifacts/library").mkdir(parents=True)
            shutil.copy2(PROJECT / "artifacts/library/manifest.json", root / "artifacts/library/manifest.json")
            (root / "knowledge_packs").mkdir(parents=True)
            shutil.copy2(PROJECT / "knowledge_packs/export.json", root / "knowledge_packs/export.json")
            (root / "state").mkdir()
            write_json(root / "state/progress.json", {"subtopics": {}, "milestones": {}})
            write_json(root / "state/current_session.json", {"active": None})
            write_json(root / "state/flashcards.json", {"cards": []})
            (root / "state/activity.jsonl").write_text("", encoding="utf-8")
            study = Study(root)
            study.sync()
            self.assertEqual(study.validate(), [])
            pack = study._pack_get_record(TARGET)
            self.assertEqual(pack["status"], "active")
            self.assertEqual(pack["active_revision"], 1)
            revision = study._pack_get_revision(TARGET, 1)
            self.assertEqual(revision["status"], "active")
            self.assertEqual(revision["sources"], [
                "POSTGRES19-TRANSACTIONS", "POSTGRES19-WAL",
                "POSTGRES19-WAL-RELIABILITY", "POSTGRES19-PRIVILEGES", "POSTGRES-LICENCE",
            ])
            self.assertIn("PostgreSQL 19", revision["version_scope"])
            self.assertEqual(revision["valid_until"], "2027-12-17")
            self.assertEqual(revision["prerequisites"], [])
            subtopic = study.index[TARGET][2]
            self.assertEqual(revision["outcomes"], subtopic["outcomes"])
            self.assertEqual(study._pack_validate(revision), [])
            # Claims are structured, scoped, source-capability validated, and have locators.
            for claim in revision["claims"]:
                self.assertEqual(claim["scope"]["subject"], "db")
                self.assertTrue(claim["locators"])
                for locator in claim["locators"]:
                    self.assertIn(locator["url"], study.get_source(locator["source_id"])["urls"])
                    self.assertTrue(locator["section"])
                for source_id in claim["source_ids"]:
                    source = study.get_source(source_id)
                    self.assertEqual(source["status"], "active")
                    self.assertIn("19", source["versions"])
            # WAL-vs-audit misconception explicitly corrected in teaching facts.
            misconceptions = {item["misconception_id"]: item for item in revision["misconceptions"]}
            wal = misconceptions["mis:wal-is-audit-log"]
            self.assertIn("WAL", wal["misconception"])
            self.assertIn("audit", wal["misconception"].lower())
            self.assertIn("does not define wal as an audit-trail facility", wal["correction"].lower())
            self.assertIn("crash-recovery", wal["correction"].lower())
            self.assertIn("C-WAL-NOT-AUDIT", wal["claim_ids"])
            self.assertTrue(any(
                concept["concept_id"] == "pack:purpose:wal-role-vs-audit"
                for concept in revision["core_concepts"]
            ))
            # Excerpts are bounded, licensed, attributed, and under policy limits.
            self.assertEqual(len(revision["excerpts"]), 2)
            self.assertLessEqual(
                sum(len(item["text"]) for item in revision["excerpts"]),
                study.policy["knowledge_packs"]["max_pack_excerpt_chars"],
            )
            for excerpt in revision["excerpts"]:
                source = study.get_source(excerpt["source_id"])
                self.assertEqual(excerpt["licence_name"], source["licence"]["name"])
                self.assertIn(excerpt["licence_name"], study.policy["knowledge_packs"]["excerpt_allowed_licences"])
                self.assertIn("PostgreSQL", excerpt["attribution"])
                self.assertIn(excerpt["locator"]["url"], source["urls"])
            # Independent review evidence is present and binds the exact digest.
            reviews = study._pack_list_reviews(TARGET, 1)
            self.assertEqual(len(reviews), 1)
            review = reviews[0]
            self.assertEqual(review["decision"], "approve")
            self.assertNotEqual(
                review["reviewer_identity"].strip().casefold(),
                revision["author"].strip().casefold(),
            )
            self.assertTrue(review["fresh_context"])
            self.assertEqual(review["content_digest"], revision["content_digest"])
            self.assertEqual(review["content_digest"], pack_content_digest(revision))
            self.assertEqual(review["findings"], [])
            self.assertTrue(all(check["passed"] for check in review["checks"]))
            checked_in_review = json.loads(
                (PROJECT / "knowledge_packs/reviews/db.foundations.purpose-r1.json").read_text(encoding="utf-8")
            )
            self.assertEqual(checked_in_review["content_digest"], revision["content_digest"])
            self.assertEqual(checked_in_review["decision"], "approve")
            self.assertEqual(checked_in_review["reviewer"]["identity"], review["reviewer_identity"])
            # Preflight loads the active reviewed pack as canonical teaching input.
            preflight = study.preflight(TARGET)
            section = preflight["knowledge_pack"]
            self.assertEqual(section["status"], "trusted")
            self.assertTrue(section["trusted"])
            self.assertEqual(section["pack_id"], TARGET)
            self.assertEqual(section["revision"], 1)
            self.assertEqual(section["pack"]["misconceptions"][0]["misconception_id"] in misconceptions, True)
            self.assertTrue(section["claim_validation"]["valid"])
            self.assertEqual(section["grounding"]["mode"], "reviewed_pack")
            self.assertTrue(any(
                item.get("knowledge_pack_claim_ids")
                for item in preflight["assessment_blueprint"]["items"]
            ))
            report = parity_report(root)
            self.assertTrue(report["ok"], report["differences"])
            self.assertEqual(study.export_knowledge_packs_document(), json.loads(
                (PROJECT / "knowledge_packs/export.json").read_text(encoding="utf-8")
            ))
        finally:
            temp.cleanup()

        # Checked-in authored pack file matches the active exported revision.
        authored = json.loads((PROJECT / "knowledge_packs/db.foundations.purpose.json").read_text(encoding="utf-8"))
        exported = json.loads((PROJECT / "knowledge_packs/export.json").read_text(encoding="utf-8"))
        purpose_pack = next(pack for pack in exported["packs"] if pack["pack_id"] == TARGET)
        active_revision = next(
            rev for rev in purpose_pack["revisions"] if rev["status"] == "active"
        )
        self.assertEqual(pack_content_digest(authored), active_revision["content_digest"])
        self.assertEqual(authored["revision"], 1)

    def test_cross_topic_prerequisites_and_related_only_dependencies(self):
        _activate(self.study, TARGET)
        _activate(self.study, NEXT)
        # Related-only dependency must be declared in related_targets.
        bad = build_fixture_pack(self.study, TARGET, revision=2)
        bad["dependencies"] = [{
            "target": "db.foundations.architecture", "relation": "related",
            "pack_id": "db.foundations.architecture", "revision": 1,
        }]
        with self.assertRaises(ValueError) as error:
            self.study.import_knowledge_pack(bad)
        self.assertIn("related_targets", str(error.exception))
        good = build_fixture_pack(self.study, TARGET, revision=2)
        good["related_targets"] = [{"target": "db.foundations.architecture", "reason": "DBMS components context."}]
        good["dependencies"] = [{
            "target": "db.foundations.architecture", "relation": "related",
            "pack_id": "db.foundations.architecture", "revision": 1,
        }]
        imported = self.study.import_knowledge_pack(good)
        rev = imported["revision_record"]
        self.study.review_knowledge_pack(
            TARGET, 2, _review(self.study, TARGET, 2, content_digest=rev["content_digest"]),
        )
        # Publishing fails while dependency pack/ revision does not exist.
        with self.assertRaises(ValueError) as error:
            self.study.publish_knowledge_pack(TARGET, 2, "maintainer", "publish")
        self.assertIn("dependency", str(error.exception))
        self.assertEqual(self.study._pack_get_revision(TARGET, 2)["status"], "reviewed")

    def test_cli_docs_parity_architecture_and_research_skill(self):
        parser = build_parser()
        for argv, expected_command, expected_action in (
            (["research", "list", "--json"], "research", "list"),
            (["research", "show", "--target", TARGET], "research", "show"),
            (["research", "validate", "--target", TARGET, "--json"], "research", "validate"),
            (["research", "import", "--file", "packs/x.json", "--request-id", "r"], "research", "import"),
            (["research", "review", "--target", TARGET, "--revision", "1", "--reviewer-file", "r.json"], "research", "review"),
            (["research", "publish", "--target", TARGET, "--revision", "1", "--maintainer", "m", "--reason", "r"], "research", "publish"),
            (["research", "quarantine", "--target", TARGET, "--reason", "r"], "research", "quarantine"),
            (["research", "check", "--json"], "research", "check"),
            (["research", "export", "--output", "out.json"], "research", "export"),
            (["research", "render"], "research", "render"),
            (["research", "restore", "--file", "export.json"], "research", "restore"),
            (["correction", "--reason", "fix", "--pack", TARGET], "correction", "correction"),
        ):
            args = parser.parse_args(argv)
            self.assertEqual(args.command, expected_command, argv)
            if expected_command == "research":
                self.assertEqual(args.research_action, expected_action)
        correction_args = parser.parse_args([
            "correction", "--reason", "fix", "--pack", TARGET, "--pack", NEXT,
        ])
        self.assertEqual(correction_args.pack, [TARGET, NEXT])
        agents = (PROJECT / "AGENTS.md").read_text(encoding="utf-8")
        for command in (
            "research list", "research show", "research validate", "research import",
            "research review", "research publish", "research quarantine",
            "research check", "research export", "research render", "research restore",
            "`correction`", "--pack",
        ):
            self.assertIn(command, agents)
        storage = (PROJECT / "STORAGE.md").read_text(encoding="utf-8")
        for phrase in (
            "schema v8", "schema v7", "glossary_reconciliations", "knowledge_packs", "knowledge_pack_revisions",
            "knowledge_pack_reviews", "knowledge_pack_claims", "knowledge_pack_dependencies",
            "knowledge_packs/export.json", "pack_id", "pack_digest",
        ):
            self.assertIn(phrase, storage)
        architecture = (PROJECT / "KNOWLEDGE_PACKS.md").read_text(encoding="utf-8")
        for phrase in (
            "Granularity and layering", "Authoritative content mix", "Trust rubric",
            "Conflicts and implementation/version behavior", "Licence limits",
            "Versioning, freshness, and invalidation", "Cross-topic prerequisites",
            "Canonical claim/revision layer", "No current pack", "Independent review",
            "Acceptance tests",
        ):
            self.assertIn(phrase, architecture)
        contract = (PROJECT / "workflows/knowledge-pack-contract.md").read_text(encoding="utf-8")
        self.assertIn("schema_version", contract)
        self.assertIn("reviewer", contract)
        skill = (PROJECT / ".agents/skills/research/SKILL.md").read_text(encoding="utf-8")
        self.assertTrue(skill.startswith("---\nname: research\n"))
        self.assertIn("research import", skill)
        self.assertIn("research review", skill)
        self.assertIn("research publish", skill)
        self.assertIn("knowledge-pack-contract.md", skill)
        adapter = (PROJECT / ".claude/skills/research/SKILL.md").read_text(encoding="utf-8")
        self.assertIn(".agents/skills/research/SKILL.md", adapter)
        policy = json.loads((PROJECT / "policy.json").read_text(encoding="utf-8"))
        self.assertIn("knowledge_packs", policy)
        for field in (
            "schema_version", "fresh_after_days", "max_excerpt_chars",
            "max_pack_excerpt_chars", "excerpt_allowed_licences",
            "blocking_severities", "review_result_schema_version",
            "allow_provisional_instruction", "export_path",
        ):
            self.assertIn(field, policy["knowledge_packs"])
        readme = (PROJECT / "README.md").read_text(encoding="utf-8")
        self.assertIn("KNOWLEDGE_PACKS.md", readme)
        self.assertIn("research", readme)


if __name__ == "__main__":
    unittest.main()
