import contextlib
import hashlib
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
    Study,
    StudyStore,
    build_parser,
    iso,
    main,
    migrate_root,
    now_utc,
    parity_report,
    write_json,
)
from study_lib.migration import verify_root  # noqa: E402
from study_lib.sources import (  # noqa: E402
    build_source_record,
    evaluate_claim_support,
    export_sources_document,
    load_legacy_source_records,
    parse_resource_markdown,
    parse_resources_markdown_records,
    render_resources_markdown,
    source_freshness,
    validate_source_record,
)
from study_lib.store import SCHEMA_MIGRATIONS  # noqa: E402
from tests.pack_fixtures import build_fixture_pack, ensure_reviewed_pack  # noqa: E402

PROJECT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"
LEGACY_RESOURCES = FIXTURES / "resources-legacy.md"
TARGET = "db.foundations.purpose"


def quiet():
    return contextlib.redirect_stdout(io.StringIO())


def _review_payload(study, decision="approve"):
    session = study.current_session()
    return {
        "schema_version": 1,
        "session_id": session["id"],
        "reviewer": {
            "identity": "test-source-reviewer",
            "kind": "fresh_read_only_agent",
            "fresh_context": True,
            "model": "test",
        },
        "decision": decision,
        "findings": [],
    }


def _make_root(prefix="study-sources-"):
    temp = tempfile.TemporaryDirectory(prefix=prefix)
    root = Path(temp.name)
    for name in ("curriculum.json", "policy.json"):
        shutil.copy2(PROJECT / name, root / name)
    shutil.copy2(LEGACY_RESOURCES, root / "resources.md")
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


def _active_record(**overrides):
    fields = dict(
        source_id="CUSTOM-DOC",
        authority_type="primary_documentation",
        urls=["https://example.org/docs"],
        use="Example primary documentation for a scoped API.",
        caution="Applies only to the declared implementation and version.",
        subjects=["db"],
        apis=["ExampleDB"],
        topics=["indexes", "queries"],
        implementation="ExampleDB",
        implementation_scope="ExampleDB engine documentation",
        version_scope="ExampleDB 2.x documentation",
        versions=["2.0", "2.1"],
        capabilities=[
            "technical_semantics", "implementation_behavior", "default_value",
            "exclusivity", "coverage",
        ],
        status="active",
        review_identity="maintainer-1",
        review_reason="Checked primary documentation and scope.",
        reviewed_at="2026-12-17",
        accessed_at="2026-12-17",
        provenance_origin="source add",
    )
    fields.update(overrides)
    return build_source_record(**fields)


class SourceMigrationTests(unittest.TestCase):
    def test_full_legacy_resources_migration_and_roundtrip(self):
        temp, root = _make_root()
        try:
            text = (root / "resources.md").read_text(encoding="utf-8")
            original_entries = parse_resource_markdown(text)
            study = Study(root)
            records = study._source_records()
            self.assertEqual(len(records), 29)
            self.assertEqual(len(original_entries), 29)
            by_id = {record["id"]: record for record in records}
            from study_lib.preflight import evidence_quality

            for entry in original_entries:
                fields = entry["fields"]
                record = by_id[entry["id"]]
                self.assertEqual(" and ".join(record["urls"]), fields.get("URL", ""))
                self.assertEqual(record["authority_label"], fields.get("Type", ""))
                self.assertEqual(record["use"], fields.get("Use", ""))
                self.assertEqual(record["caution"], fields.get("Caution", ""))
                self.assertEqual(record["section"], entry["section"])
                self.assertEqual(record["accessed_at"], "2026-12-08")
                self.assertEqual(record["status"], "active")
                self.assertTrue(record["legacy"])
                self.assertEqual(record["evidence_quality"], evidence_quality(fields.get("Type", "")))
                for field in (
                    "authority_type", "evidence_quality", "subjects", "apis", "topics",
                    "implementation", "implementation_scope", "version_scope", "versions",
                    "capabilities", "suitable_uses", "unsuitable_uses", "licence",
                    "accessed_at", "reviewed_at", "review_by", "provenance",
                ):
                    self.assertIn(field, record, (entry["id"], field))
                self.assertIsInstance(record["licence"], dict)
                self.assertTrue(record["licence"]["attribution_notes"])
                self.assertTrue(record["suitable_uses"])
                self.assertTrue(record["unsuitable_uses"])
                self.assertIsInstance(record["conflicts"], list)

            self.assertEqual(by_id["CNP3"]["authority_type"], "authoritative_textbook")
            self.assertEqual(by_id["CNP3"]["licence"]["name"], "CC BY")
            self.assertEqual(by_id["CNP3"]["evidence_quality"], "reference")
            self.assertEqual(by_id["MERMAID-DOCS"]["licence"]["name"], "MIT")
            self.assertEqual(by_id["HIGHLIGHTJS-DOCS"]["licence"]["name"], "BSD-3-Clause")
            self.assertEqual(by_id["LUCIDE-LICENSE"]["licence"]["name"], "ISC")
            self.assertEqual(by_id["GFG-DBMS-QUESTIONS"]["authority_type"], "aggregator")
            self.assertIn("question_style", by_id["GFG-DBMS-QUESTIONS"]["capabilities"])
            self.assertNotIn("technical_semantics", by_id["GFG-DBMS-QUESTIONS"]["capabilities"])
            self.assertEqual(by_id["TCS-PRIME-2024"]["authority_type"], "anecdote")
            self.assertNotIn("implementation_behavior", by_id["TCS-PRIME-2024"]["capabilities"])
            self.assertEqual(by_id["OSTEP"]["implementation"], "general")
            self.assertNotIn("implementation_behavior", by_id["OSTEP"]["capabilities"])
            self.assertEqual(by_id["POSTGRES-TUTORIAL"]["subjects"], ["db"])

            # Deterministic generated JSON and Markdown views.
            study.render_sources()
            json_text = (root / "resources.json").read_text(encoding="utf-8")
            document = json.loads(json_text)
            self.assertEqual(document, export_sources_document(records))
            markdown = (root / "resources.md").read_text(encoding="utf-8")
            self.assertEqual(markdown, render_resources_markdown(records))
            for entry in original_entries:
                self.assertIn(f"### [{entry['id']}]", markdown)
                self.assertIn(entry["fields"]["URL"], markdown)
                self.assertIn(entry["fields"]["Use"], markdown)
                if entry["fields"].get("Caution"):
                    self.assertIn(entry["fields"]["Caution"], markdown)
            self.assertTrue(study.check_source_views()["ok"])
            self.assertEqual(study.validate(), [])
            self.assertEqual(parity_report(root)["difference_count"], 0)

            # Re-migrate from resources.json in a fresh root: identical records/views.
            temp2, root2 = _make_root()
            try:
                shutil.copy2(root / "resources.json", root2 / "resources.json")
                shutil.copy2(root / "resources.md", root2 / "resources.md")
                study2 = Study(root2)
                self.assertEqual(study2._source_records(), records)
                study2.render_sources()
                self.assertEqual(
                    (root2 / "resources.json").read_text(encoding="utf-8"), json_text
                )
                self.assertEqual(
                    (root2 / "resources.md").read_text(encoding="utf-8"), markdown
                )
                self.assertTrue(study2.check_source_views()["ok"])
                self.assertEqual(parity_report(root2)["difference_count"], 0)
            finally:
                temp2.cleanup()

            # Re-migrate from generated Markdown only (no resources.json): lossless.
            temp3, root3 = _make_root()
            try:
                shutil.copy2(root / "resources.md", root3 / "resources.md")
                (root3 / "resources.json").unlink(missing_ok=True)
                study3 = Study(root3)
                self.assertEqual(study3._source_records(), records)
                study3.render_sources()
                self.assertTrue(study3.check_source_views()["ok"])
            finally:
                temp3.cleanup()

            # Verify read-only check on the migrated copy.
            check = verify_root(root)
            self.assertTrue(check["parity"]["ok"], check["parity"]["differences"])
            self.assertTrue(check["read_only"])
        finally:
            temp.cleanup()

    def test_v5_database_upgrade_backfills_sources_transactionally(self):
        temp, root = _make_root()
        try:
            db_path = root / "state/study.db"
            conn = sqlite3.connect(db_path)
            conn.execute(
                "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, name TEXT NOT NULL, "
                "checksum TEXT NOT NULL, applied_at TEXT NOT NULL)"
            )
            for version, name, sql in SCHEMA_MIGRATIONS[:5]:
                for statement in (part.strip() for part in sql.split(";")):
                    if statement and version == 1 or (statement and "progress_history ADD COLUMN" not in statement):
                        conn.execute(statement)
                conn.execute(
                    "INSERT INTO schema_migrations(version, name, checksum, applied_at) VALUES (?, ?, ?, ?)",
                    (version, name, hashlib.sha256(sql.encode()).hexdigest(), "2026-01-01T00:00:00Z"),
                )
            write_json(root / "curriculum.json", json.loads((root / "curriculum.json").read_text()))
            conn.execute(
                "INSERT INTO documents(name, kind, schema_version, data, checksum, source_path, imported_at, updated_at) "
                "VALUES ('curriculum', 'configuration', 1, ?, 'x', 'curriculum.json', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')",
                (json.dumps(json.loads((root / "curriculum.json").read_text())),),
            )
            conn.commit()
            conn.close()
            store = StudyStore(root)
            self.assertEqual(store.schema_version(), 7)
            records = store.list_sources()
            self.assertEqual(len(records), 29)
            self.assertEqual(records[0]["id"], "AMAZON-SDE-TOPICS")
            self.assertEqual(records[-1]["id"], "LUCIDE-LICENSE")
            self.assertEqual(store.list_sources()[0]["status"], "active")
        finally:
            temp.cleanup()

    def test_generated_view_tampering_detected_and_restored(self):
        temp, root = _make_root()
        try:
            study = Study(root)
            study.sync()
            self.assertTrue((root / "resources.json").is_file())
            self.assertTrue((root / "resources.md").is_file())
            self.assertEqual(study.validate(), [])
            # Tamper JSON and markdown.
            json_doc = json.loads((root / "resources.json").read_text(encoding="utf-8"))
            json_doc["sources"][0]["use"] = "tampered"
            write_json(root / "resources.json", json_doc)
            md_path = root / "resources.md"
            md_path.write_text(md_path.read_text(encoding="utf-8") + "\nTAMPER\n", encoding="utf-8")
            errors = study.validate()
            self.assertTrue(any("resources.json is stale" in error for error in errors), errors)
            self.assertTrue(any("resources.md is stale" in error for error in errors), errors)
            check = study.check_source_views()
            self.assertFalse(check["ok"])
            self.assertFalse(check["resources_json"]["fresh"])
            self.assertFalse(check["resources_md"]["fresh"])
            parity = parity_report(root)
            self.assertFalse(parity["ok"])
            self.assertTrue(any(item.get("area") == "source_view" for item in parity["differences"]))
            # Render restores both deterministically.
            study.render_sources()
            self.assertTrue(study.check_source_views()["ok"])
            self.assertEqual(study.validate(), [])
            self.assertTrue(parity_report(root)["ok"])
            # Missing generated Markdown is also detected.
            md_path.unlink()
            self.assertTrue(any("resources.md is missing" in e for e in study.validate()))
            self.assertFalse(study.check_source_views()["ok"])
            self.assertFalse(parity_report(root)["ok"])
            study.render_sources()
            self.assertTrue(study.check_source_views()["ok"])
        finally:
            temp.cleanup()


class SourceRegistryTests(unittest.TestCase):
    def setUp(self):
        self.temporary, self.root = _make_root()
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

    def state_summary(self):
        store = StudyStore(self.root)
        return (store.state_version(), len(store.list_events()), len(store.list_sources()))

    def add_active(self, record=None, **overrides):
        record = record or _active_record(**overrides)
        saved = self.study.add_source(record)
        self.study.render_sources()
        return saved

    def test_unknown_ids_and_atomic_validation_failures(self):
        self.assertIsNone(self.study.get_source("NO-SUCH-SOURCE"))
        with self.assertRaises(ValueError):
            self.study.show_source("NO-SUCH-SOURCE")
        before = self.state_summary()
        with self.assertRaises(ValueError):
            self.study.add_source(_active_record(source_id="bad-id"))
        with self.assertRaises(ValueError):
            self.study.add_source(_active_record(urls=["ftp://invalid"]))
        with self.assertRaises(ValueError):
            self.study.add_source(_active_record(accessed_at="not-a-date"))
        with self.assertRaises(ValueError):
            self.study.add_source(_active_record(licence={"name": "MIT", "url": None, "attribution_notes": ""}))
        with self.assertRaises(ValueError):
            self.study.add_source(_active_record(authority_type="made_up"))
        bad_quality = _active_record(authority_type="aggregator", topics=["coverage"])
        bad_quality["evidence_quality"] = "primary"
        with self.assertRaises(ValueError):
            self.study.add_source(bad_quality)
        with self.assertRaises(ValueError):
            self.study.add_source(_active_record(conflicts=[{"source_id": "NO-SUCH", "scope": "topic", "resolution": "x"}]))
        with self.assertRaises(ValueError):
            self.study.add_source(_active_record(superseded_by="CUSTOM-DOC", status="superseded"))
        self.assertEqual(self.state_summary(), before)
        # Duplicate add fails atomically.
        self.add_active()
        before = self.state_summary()
        with self.assertRaises(ValueError):
            self.study.add_source(_active_record())
        self.assertEqual(self.state_summary(), before)
        # Unknown update/status fails atomically.
        before = self.state_summary()
        with self.assertRaises(ValueError):
            self.study.update_source("NO-SUCH-SOURCE", {"use": "x"})
        with self.assertRaises(ValueError):
            self.study.set_source_status("NO-SUCH-SOURCE", "active", "r", "reason")
        self.assertEqual(self.state_summary(), before)
        code, _out, err = self.run_cli("source", "show", "--id", "NO-SUCH-SOURCE")
        self.assertEqual(code, 2)
        self.assertIn("unknown source", err)
        # Claim check on unknown ID returns unsupported detail.
        result = self.study.check_claim({"claim_type": "technical_semantics", "subject": "db"}, ["UNKNOWN"])
        self.assertFalse(result["supported"])
        self.assertIn("UNKNOWN", result["missing_sources"])

    def test_authority_roles_reject_unsupported_capabilities(self):
        def base(**overrides):
            fields = dict(
                source_id="ROLE-TEST",
                authority_type="aggregator",
                urls=["https://example.org/list"],
                use="Editorial question list.",
                caution="Coverage only.",
                subjects=["db"],
                topics=["coverage"],
            )
            fields.update(overrides)
            return build_source_record(**fields)

        for bad_type, caps in (
            ("aggregator", ["technical_semantics"]),
            ("aggregator", ["implementation_behavior"]),
            ("anecdote", ["quantitative"]),
            ("anecdote", ["default_value"]),
            ("anecdote", ["exclusivity"]),
            ("anecdote", ["performance"]),
            ("company_guidance", ["technical_semantics"]),
            ("company_guidance", ["implementation_behavior"]),
            ("curriculum_reference", ["technical_semantics"]),
            ("licence_documentation", ["implementation_behavior"]),
        ):
            record = base(authority_type=bad_type, capabilities=caps)
            errors = validate_source_record(record)
            self.assertTrue(errors, (bad_type, caps))
            before = self.state_summary()
            with self.assertRaises(ValueError):
                self.study.add_source(record)
            self.assertEqual(self.state_summary(), before)
        # Generic textbook / generic implementations cannot prove implementation behavior.
        textbook = build_source_record(
            source_id="GENERIC-TEXT", authority_type="authoritative_textbook",
            urls=["https://example.org/book"], use="General textbook.",
            caution="General principles only.", subjects=["os"], topics=["schedules"],
            implementation="general", versions=[],
            capabilities=["implementation_behavior"],
        )
        self.assertTrue(any("implementation_behavior" in err for err in validate_source_record(textbook)))
        # Quantitative/default/exclusivity/performance require primary and scope.
        agg_extra = base(capabilities=["coverage", "question_style"])
        self.assertEqual(validate_source_record(agg_extra), [])
        primary_no_version = build_source_record(
            source_id="NO-VERSION", authority_type="primary_documentation",
            urls=["https://example.org/doc"], use="Primary docs.", caution="Scope.",
            subjects=["db"], topics=["x"], implementation="general", versions=[],
            capabilities=["performance", "default_value", "exclusivity"],
        )
        errors = validate_source_record(primary_no_version)
        self.assertTrue(any("implementation_behavior" in e or "performance" in e or "default_value" in e for e in errors), errors)
        # Legacy sources remain valid roles after migration.
        self.assertEqual(self.study.validate(), [])

    def test_lifecycle_review_stale_and_rejected_status_changes(self):
        record = build_source_record(
            source_id="DRAFT-DOC", authority_type="primary_documentation",
            urls=["https://example.org/draft"], use="Draft docs.",
            caution="Unreviewed.", subjects=["db"], apis=["ExampleDB"],
            topics=["queries"], implementation="ExampleDB", versions=["1.0"],
            status="draft",
        )
        saved = self.study.add_source(record)
        self.assertEqual(saved["status"], "draft")
        result = self.study.check_claim(
            {"claim_type": "technical_semantics", "subject": "db"}, ["DRAFT-DOC"]
        )
        self.assertFalse(result["supported"])
        self.assertTrue(any("not active" in error for error in result["errors"]))
        # Activation requires reviewer and reason; explicit CLI validation.
        before = self.state_summary()
        code, _out, err = self.run_cli(
            "source", "set-status", "--id", "DRAFT-DOC", "--status", "active",
            "--reviewer", "", "--reason", "",
        )
        self.assertEqual(code, 2)
        with self.assertRaises(ValueError):
            self.study.set_source_status("DRAFT-DOC", "active", "", "reason")
        with self.assertRaises(ValueError):
            self.study.set_source_status("DRAFT-DOC", "active", "reviewer", "")
        self.assertEqual(self.state_summary(), before)
        active = self.study.set_source_status("DRAFT-DOC", "active", "maintainer-1", "Reviewed primary docs")
        self.assertEqual(active["status"], "active")
        self.assertEqual(active["review_identity"], "maintainer-1")
        self.assertEqual(active["reviewed_at"], now_utc().date().isoformat())
        result = self.study.check_claim(
            {"claim_type": "technical_semantics", "subject": "db"}, ["DRAFT-DOC"]
        )
        self.assertTrue(result["supported"], result["errors"])
        # Quarantine/deprecate/supersede remove it from claim support.
        self.study.set_source_status("DRAFT-DOC", "quarantined", "reviewer", "Invalid link")
        self.assertFalse(self.study.check_claim(
            {"claim_type": "technical_semantics", "subject": "db"}, ["DRAFT-DOC"]
        )["supported"])
        self.study.set_source_status("DRAFT-DOC", "deprecated", "reviewer", "Superseded material")
        self.assertFalse(self.study.check_claim(
            {"claim_type": "technical_semantics", "subject": "db"}, ["DRAFT-DOC"]
        )["supported"])
        self.study.set_source_status("POSTGRES-TUTORIAL", "superseded", "reviewer", "Replaced", superseded_by="POSTGRES-INDEXES")
        superseded = self.study.get_source("POSTGRES-TUTORIAL")
        self.assertEqual(superseded["status"], "superseded")
        self.assertEqual(superseded["superseded_by"], "POSTGRES-INDEXES")
        self.assertFalse(self.study.check_claim(
            {"claim_type": "technical_semantics", "subject": "db"}, ["POSTGRES-TUTORIAL"]
        )["supported"])
        with self.assertRaises(ValueError):
            self.study.set_source_status("DRAFT-DOC", "superseded", "reviewer", "x")
        # Restore active status for view validation.
        self.study.set_source_status("POSTGRES-TUTORIAL", "active", "reviewer", "Restored for test")

        # Stale source (old access date / review_by in past).
        old_date = (now_utc() - timedelta(days=800)).date().isoformat()
        stale = self.add_active(
            source_id="STALE-DOC", accessed_at=old_date, reviewed_at=old_date,
        )
        freshness = source_freshness(stale, policy=self.study.policy)
        self.assertTrue(freshness["stale"])
        query_stale = self.study.list_sources(stale=True)
        self.assertIn("STALE-DOC", {item["id"] for item in query_stale})
        self.assertTrue(any("stale" in error for error in self.study.validate()))
        result = self.study.check_claim(
            {"claim_type": "technical_semantics", "subject": "db"}, ["STALE-DOC"]
        )
        self.assertFalse(result["supported"])
        self.assertTrue(any("stale" in error for error in result["errors"]))
        self.study.update_source(
            "STALE-DOC",
            {"accessed_at": now_utc().date().isoformat(), "reviewed_at": now_utc().date().isoformat()},
        )
        self.assertEqual(self.study.validate(), [])
        # Expired review_by marks active source stale.
        future_then_past = (now_utc() - timedelta(days=2)).date().isoformat()
        self.add_active(
            source_id="REVIEW-OVERDUE", accessed_at=(now_utc() - timedelta(days=10)).date().isoformat(),
            reviewed_at=(now_utc() - timedelta(days=10)).date().isoformat(), review_by=future_then_past,
        )
        overdue = self.study.get_source("REVIEW-OVERDUE")
        self.assertTrue(source_freshness(overdue, policy=self.study.policy)["stale"])
        self.study.update_source(
            "REVIEW-OVERDUE",
            {"review_by": (now_utc() + timedelta(days=30)).date().isoformat()},
        )
        self.assertEqual(self.study.validate(), [])

    def test_claim_scope_versions_quantitative_default_exclusivity_performance(self):
        self.add_active()
        base = {"claim_type": "technical_semantics", "subject": "db", "api": "ExampleDB"}
        good = self.study.check_claim(
            {**base, "api_version": "2.0", "implementation": "ExampleDB", "implementation_version": "2.0"},
            ["CUSTOM-DOC"],
        )
        self.assertTrue(good["supported"], good["errors"])
        for req in (
            {**base, "api_version": "3.0"},
            {**base, "implementation_version": "9.9"},
            {**base, "subject": "os"},
            {**base, "implementation": "OtherDB"},
            {**base, "topic": "networking"},
            {**base, "api": "OtherAPI"},
        ):
            result = self.study.check_claim(req, ["CUSTOM-DOC"])
            self.assertFalse(result["supported"], req)
            self.assertTrue(result["errors"])
        # Migrated aggregator cannot prove technical or implementation semantics.
        for req in (
            {"claim_type": "technical_semantics", "subject": "db"},
            {"claim_type": "implementation_behavior", "subject": "db", "implementation": "PostgreSQL", "implementation_version": "current"},
            {"claim_type": "quantitative", "subject": "db"},
            {"claim_type": "performance", "subject": "db", "api": "PostgreSQL", "api_version": "current"},
        ):
            result = self.study.check_claim(req, ["GFG-DBMS-QUESTIONS"])
            self.assertFalse(result["supported"], req)
        # Generic textbook proves general semantics but not OS-specific behavior.
        os_general = self.study.check_claim(
            {"claim_type": "technical_semantics", "subject": "os"}, ["OSTEP"]
        )
        self.assertTrue(os_general["supported"], os_general["errors"])
        os_specific = self.study.check_claim(
            {
                "claim_type": "implementation_behavior",
                "subject": "os",
                "implementation": "Linux",
                "implementation_version": "6.x",
            },
            ["OSTEP"],
        )
        self.assertFalse(os_specific["supported"])
        self.assertTrue(any("generic" in error or "capability" in error for error in os_specific["errors"]))
        # Primary sources support scoped quantitative/default/exclusivity/performance.
        standard = self.study.check_claim(
            {
                "claim_type": "performance",
                "subject": "cn",
                "api": "TCP",
                "api_version": "RFC 9293",
                "implementation": "TCP",
                "implementation_version": "RFC 9293",
            },
            ["RFC-TCP"],
        )
        self.assertTrue(standard["supported"], standard["errors"])
        quantitative = self.study.check_claim(
            {"claim_type": "quantitative", "subject": "db"}, ["POSTGRES-TUTORIAL"]
        )
        self.assertFalse(quantitative["supported"])
        learning_quant = self.study.check_claim(
            {"claim_type": "quantitative", "topic": "learning science"}, ["DUNLOSKY-2013"]
        )
        self.assertTrue(learning_quant["supported"], learning_quant["errors"])
        # Performance claim requires explicit scope requirement.
        perf_no_scope = self.study.check_claim(
            {"claim_type": "performance"}, ["POSTGRES-INDEXES"]
        )
        self.assertFalse(perf_no_scope["supported"])
        self.assertTrue(any("explicit" in error for error in perf_no_scope["errors"]))
        perf_scoped = self.study.check_claim(
            {"claim_type": "performance", "subject": "db", "implementation": "PostgreSQL"},
            ["POSTGRES-INDEXES"],
        )
        self.assertTrue(perf_scoped["supported"], perf_scoped["errors"])
        default_scoped = self.study.check_claim(
            {
                "claim_type": "default_value", "subject": "cn",
                "api": "HTTP", "api_version": "HTTP/1.1",
            },
            ["MDN-HTTP"],
        )
        self.assertTrue(default_scoped["supported"], default_scoped["errors"])
        default_wrong_version = self.study.check_claim(
            {
                "claim_type": "default_value", "subject": "cn",
                "api": "HTTP", "api_version": "HTTP/9",
            },
            ["MDN-HTTP"],
        )
        self.assertFalse(default_wrong_version["supported"])
        # Versioned API source: adding another version source updates matching.
        versioned = _active_record(
            source_id="HTTP-V2-DOC", authority_type="primary_standard",
            apis=["HTTP"], versions=["HTTP/2"], implementation="HTTP",
            implementation_scope="HTTP/2 standard", version_scope="RFC 9113",
            capabilities=["technical_semantics", "implementation_behavior", "default_value", "exclusivity"],
        )
        self.study.add_source(versioned)
        self.assertTrue(self.study.check_claim(
            {"claim_type": "default_value", "api": "HTTP", "api_version": "HTTP/2"},
            ["HTTP-V2-DOC"],
        )["supported"])
        self.assertFalse(self.study.check_claim(
            {"claim_type": "default_value", "api": "HTTP", "api_version": "HTTP/1.1"},
            ["HTTP-V2-DOC"],
        )["supported"])

    def test_conflicting_sources_and_conflict_metadata(self):
        self.add_active()
        other = _active_record(
            source_id="CUSTOM-DOC-ALT",
            urls=["https://example.org/alt"],
            conflicts=[{
                "source_id": "CUSTOM-DOC",
                "scope": "default_value for ExampleDB 2.0",
                "resolution": "Prefer CUSTOM-DOC over the older alternative.",
                "preferred": "CUSTOM-DOC",
            }],
        )
        self.study.add_source(other)
        self.study.render_sources()
        # Reverse conflict was recorded and validation stays clean.
        stored = self.study.get_source("CUSTOM-DOC")
        self.assertTrue(any(
            isinstance(item, dict) and item.get("source_id") == "CUSTOM-DOC-ALT"
            for item in stored["conflicts"]
        ), stored["conflicts"])
        self.assertEqual(self.study.validate(), [])
        rendered = render_resources_markdown(self.study._source_records())
        self.assertEqual(
            {record["id"]: record for record in parse_resources_markdown_records(rendered)},
            {record["id"]: record for record in self.study._source_records()},
        )
        mixed = self.study.check_claim(
            {"claim_type": "default_value", "subject": "db", "api": "ExampleDB", "api_version": "2.0"},
            ["CUSTOM-DOC", "CUSTOM-DOC-ALT"],
        )
        self.assertFalse(mixed["supported"])
        self.assertTrue(any("conflicting sources" in error for error in mixed["errors"]))
        single = self.study.check_claim(
            {"claim_type": "default_value", "subject": "db", "api": "ExampleDB", "api_version": "2.0"},
            ["CUSTOM-DOC"],
        )
        self.assertTrue(single["supported"], single["errors"])
        # Conflict missing resolution / self conflict rejected atomically.
        before = self.state_summary()
        with self.assertRaises(ValueError):
            self.study.add_source(_active_record(
                source_id="BAD-CONFLICT",
                conflicts=[{"source_id": "CUSTOM-DOC", "scope": "x", "resolution": ""}],
            ))
        with self.assertRaises(ValueError):
            self.study.update_source("CUSTOM-DOC", {
                "conflicts": [{"source_id": "CUSTOM-DOC", "scope": "x", "resolution": "y"}],
            })
        self.assertEqual(self.state_summary(), before)
        # Removing a conflict cleans the reverse declaration too.
        self.study.update_source("CUSTOM-DOC-ALT", {"conflicts": []})
        self.assertFalse(self.study.get_source("CUSTOM-DOC").get("conflicts"))
        self.assertTrue(self.study.check_claim(
            {"claim_type": "default_value", "subject": "db", "api": "ExampleDB", "api_version": "2.0"},
            ["CUSTOM-DOC", "CUSTOM-DOC-ALT"],
        )["supported"])

    def test_cli_commands_transactional_idempotency_views_and_import(self):
        # Add draft via CLI with flags and query/list/show/check-claim.
        args = [
            "source", "add", "--id", "CLI-DOC", "--authority-type", "primary_documentation",
            "--url", "https://example.org/cli", "--use", "CLI test docs.",
            "--caution", "Scoped to 1.0.", "--subject", "db", "--api", "CliDB",
            "--topic", "queries", "--implementation", "CliDB",
            "--implementation-scope", "CliDB engine", "--version-scope", "CliDB 1.x",
            "--version", "1.0", "--capability", "technical_semantics",
            "--capability", "implementation_behavior", "--licence-name", "MIT",
            "--licence-url", "https://example.org/licence",
            "--attribution-notes", "Retain MIT notice.",
            "--suitable-use", "technical semantics", "--unsuitable-use", "performance claims",
            "--accessed-at", "2026-12-17", "--status", "active",
            "--reviewer", "maintainer-1", "--reason", "Reviewed", "--request-id", "src-add-1",
        ]
        out = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(main(list(args), self.root), 0)
        saved = json.loads(out.getvalue())
        self.assertEqual(saved["id"], "CLI-DOC")
        self.assertEqual(saved["status"], "active")
        state = self.state_summary()
        # Request-id replay returns same source with no duplicate state/event writes.
        out2 = io.StringIO()
        with redirect_stdout(out2), redirect_stderr(io.StringIO()):
            self.assertEqual(main(list(args), self.root), 0)
        self.assertEqual(json.loads(out2.getvalue())["id"], "CLI-DOC")
        self.assertEqual(self.state_summary(), state)
        # Invalid CLI add (aggregator technical capability) exits 2 atomically.
        bad = [
            "source", "add", "--id", "CLI-BAD", "--authority-type", "aggregator",
            "--url", "https://example.org/bad", "--use", "List only.", "--subject", "db",
            "--topic", "coverage", "--capability", "technical_semantics",
        ]
        code, _out, err = self.run_cli(*bad)
        self.assertEqual(code, 2)
        self.assertIn("cannot declare capability", err)
        self.assertEqual(self.state_summary(), state)
        # List filters and JSON output.
        code, out, err = self.run_cli("source", "list", "--subject", "db", "--api", "CliDB", "--json")
        self.assertEqual(code, 0, err)
        items = json.loads(out)
        self.assertEqual([item["id"] for item in items], ["CLI-DOC"])
        self.assertFalse(items[0]["stale"])
        self.assertTrue(items[0]["freshness"]["fresh"])
        code, out, err = self.run_cli("source", "show", "--id", "CLI-DOC")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["licence"]["name"], "MIT")
        # CLI update and check-claim.
        code, out, err = self.run_cli(
            "source", "update", "--id", "CLI-DOC", "--version", "1.1",
            "--caution", "Scoped to 1.1.", "--request-id", "src-upd-1",
        )
        self.assertEqual(code, 0, err)
        self.assertIn("1.1", json.loads(out)["versions"])
        code, out, err = self.run_cli(
            "source", "check-claim", "--source", "CLI-DOC", "--claim-type",
            "technical_semantics", "--subject", "db", "--api", "CliDB",
            "--api-version", "1.1", "--implementation", "CliDB", "--json",
        )
        self.assertEqual(code, 0, err)
        self.assertTrue(json.loads(out)["supported"])
        code, _out, err = self.run_cli(
            "source", "check-claim", "--source", "CLI-DOC", "--claim-type",
            "technical_semantics", "--subject", "db", "--api-version", "9.9",
        )
        self.assertEqual(code, 2)
        self.assertIn("does not include", err)
        # Export/render/check and list --stale.
        out_path = self.root / "exported-resources.json"
        code, _out, err = self.run_cli("source", "export", "--output", str(out_path))
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out_path.read_text())["schema_version"], 1)
        self.assertEqual(len(json.loads(out_path.read_text())["sources"]), 30)
        code, out, err = self.run_cli("source", "render")
        self.assertEqual(code, 0, err)
        self.assertIn("resources.json", out)
        self.assertIn("resources.md", out)
        code, out, err = self.run_cli("source", "check", "--json")
        self.assertEqual(code, 0, err)
        self.assertTrue(json.loads(out)["ok"])
        # Generated Markdown round-trips all structured metadata losslessly.
        rendered = (self.root / "resources.md").read_text(encoding="utf-8")
        parsed = parse_resources_markdown_records(rendered)
        self.assertEqual(
            {record["id"]: record for record in parsed},
            {record["id"]: record for record in self.study._source_records()},
        )
        # Check fails on generated-view tampering.
        md = self.root / "resources.md"
        original_md = md.read_text(encoding="utf-8")
        md.write_text(original_md + "\nstale view\n", encoding="utf-8")
        code, _out, err = self.run_cli("source", "check")
        self.assertEqual(code, 2)
        self.assertIn("resources.md is stale", err)
        md.write_text(original_md, encoding="utf-8")
        self.assertEqual(self.run_cli("source", "check")[0], 0)
        # source import replace + merge roundtrip in isolated copy.
        document = json.loads((self.root / "resources.json").read_text(encoding="utf-8"))
        minimal = {
            "schema_version": 1,
            "sources": [item for item in document["sources"] if item["id"] == "POSTGRES-TUTORIAL"],
        }
        imported = self.study.import_sources(minimal)
        self.assertEqual([item["id"] for item in self.study._source_records()], ["POSTGRES-TUTORIAL"])
        self.assertEqual(len(imported["sources"]), 1)
        self.study.import_sources(document)
        self.assertEqual(len(self.study._source_records()), 30)
        self.assertEqual(self.study.validate(), [])

    def test_transaction_rollback_on_storage_failure(self):
        before = self.state_summary()
        conn = sqlite3.connect(self.root / "state/study.db")
        conn.execute(
            "CREATE TRIGGER fail_source_event BEFORE INSERT ON events "
            "WHEN NEW.type = 'source_add' BEGIN SELECT RAISE(ABORT, 'injected source failure'); END"
        )
        conn.commit()
        conn.close()
        with self.assertRaises(sqlite3.IntegrityError):
            self.study.add_source(_active_record(source_id="ROLLBACK-DOC"))
        conn = sqlite3.connect(self.root / "state/study.db")
        conn.execute("DROP TRIGGER fail_source_event")
        conn.commit()
        conn.close()
        self.assertEqual(self.state_summary(), before)
        self.assertIsNone(self.study.get_source("ROLLBACK-DOC"))
        self.assertEqual(self.study.validate(), [])


class SourceWorkflowIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temporary, self.root = _make_root()
        self.study = Study(self.root)
        self.study.sync()
        with quiet():
            ensure_reviewed_pack(self.study, TARGET)

    def tearDown(self):
        self.temporary.cleanup()

    def start_learn(self):
        with quiet():
            ensure_reviewed_pack(self.study, TARGET)
            self.study.preflight(TARGET)
        return self.study.start("learn", [TARGET])

    def verify_current(self):
        return self.study.verify_session(reviewer_result=_review_payload(self.study))

    def test_preflight_sources_credit_capabilities_and_staleness(self):
        with quiet():
            record = self.study.preflight(TARGET)
        sources = {item["id"]: item for item in record["sources"]["all"]}
        source = sources["POSTGRES-TUTORIAL"]
        self.assertEqual(source["authority_type"], "primary_documentation")
        self.assertEqual(source["urls"], ["https://www.postgresql.org/docs/current/tutorial.html"])
        self.assertIn("technical_semantics", source["capabilities"])
        self.assertEqual(source["licence"]["name"], "unspecified")
        self.assertFalse(source["stale"])
        self.assertTrue(source["exists"])
        self.assertIn("implementation_scope", source)
        self.assertIn("version_scope", source)
        # Updating source metadata invalidates preflight until refresh.
        self.study.update_source(
            "POSTGRES-TUTORIAL",
            {"capabilities": [
                "technical_semantics", "implementation_behavior", "default_value",
                "exclusivity", "performance", "coverage",
            ]},
        )
        with self.assertRaises(ValueError) as error:
            self.study.start("learn", [TARGET])
        self.assertIn("sources", str(error.exception))
        refreshed = self.study.preflight(TARGET)
        self.assertEqual(refreshed["version"], 2)
        # Stale source appears flagged in preflight context.
        old = (now_utc() - timedelta(days=500)).date().isoformat()
        self.study.add_source(build_source_record(
            source_id="OLD-DOC", authority_type="primary_documentation",
            urls=["https://example.org/old"], use="Old docs.", caution="Old.",
            subjects=["db"], topics=["x"], implementation="OldDB", versions=["1"],
            status="active", review_identity="r", review_reason="legacy",
            reviewed_at=old, accessed_at=old,
        ))
        self.study.render_sources()
        stale = self.study.show_source("OLD-DOC")
        self.assertTrue(stale["freshness"]["stale"])
        self.assertTrue(any("stale" in e for e in self.study.validate()))

    def test_knowledge_pack_claim_interface_rejects_unsupported_claims(self):
        # Valid structured pack imports as a draft only (never active until
        # independently reviewed and maintainer published).
        valid = build_fixture_pack(self.study, TARGET, revision=2)
        imported = self.study.import_knowledge_pack(valid)
        self.assertEqual(imported["revision_record"]["status"], "draft")
        self.assertEqual(imported["revision_record"]["revision"], 2)
        schema = self.study.preflight(TARGET)["knowledge_pack"]
        self.assertEqual(schema["integration_version"], 2)
        self.assertEqual(schema["revision"], 1)  # active revision unchanged
        self.assertTrue(schema["claim_validation"]["valid"])

        def with_claim(**changes):
            pack = build_fixture_pack(self.study, TARGET, revision=3)
            pack["claims"][0].update(changes)
            return pack

        # Aggregator cannot prove implementation semantics even if listed.
        bad = with_claim(
            claim_type="implementation_behavior",
            source_ids=["GFG-DBMS-QUESTIONS"],
            scope={
                "subject": "db", "topic": "relational concepts",
                "api": "PostgreSQL", "api_version": "current",
                "implementation": "PostgreSQL", "implementation_version": "current",
            },
        )
        bad["sources"] = ["GFG-DBMS-QUESTIONS"]
        bad["claims"][0]["locators"] = [{
            "source_id": "GFG-DBMS-QUESTIONS",
            "url": self.study.get_source("GFG-DBMS-QUESTIONS")["urls"][0],
            "section": "Coverage page",
        }]
        with self.assertRaises(ValueError) as error:
            self.study.import_knowledge_pack(bad)
        message = str(error.exception)
        self.assertTrue(
            "capability" in message or "implementation_behavior" in message, message
        )
        self.assertIsNone(self.study._pack_get_revision(TARGET, 3))

        # Generic textbook cannot prove OS/implementation-specific behavior.
        generic = build_fixture_pack(self.study, TARGET, revision=3)
        generic["sources"] = ["OSTEP"]
        generic["claims"][0].update({
            "claim_type": "implementation_behavior",
            "source_ids": ["OSTEP"],
            "scope": {
                "subject": "db", "implementation": "Linux",
                "implementation_version": "6.x",
            },
            "locators": [{
                "source_id": "OSTEP", "url": self.study.get_source("OSTEP")["urls"][0],
                "section": "Virtualization",
            }],
        })
        with self.assertRaises(ValueError) as error:
            self.study.import_knowledge_pack(generic)
        message = str(error.exception)
        self.assertTrue(
            "subject" in message or "implementation" in message or "capability" in message,
            message,
        )
        self.assertIsNone(self.study._pack_get_revision(TARGET, 3))

        # Unregistered source ID is rejected (source-ID existence never auto-approves).
        unregistered = build_fixture_pack(self.study, TARGET, revision=3)
        unregistered["sources"] = ["UNREGISTERED-SOURCE"]
        unregistered["claims"][0]["source_ids"] = ["UNREGISTERED-SOURCE"]
        unregistered["claims"][0]["locators"][0]["source_id"] = "UNREGISTERED-SOURCE"
        with self.assertRaises(ValueError) as error:
            self.study.import_knowledge_pack(unregistered)
        self.assertIn("UNREGISTERED-SOURCE", str(error.exception))
        self.assertIsNone(self.study._pack_get_revision(TARGET, 3))

    def test_verification_provenance_capabilities_claims_lifecycle_and_conflicts(self):
        session = self.start_learn()
        self.study.note(TARGET, "PostgreSQL note", sources=["POSTGRES-TUTORIAL"])
        self.study.assess(TARGET, 2, "Check", "answer", "recall", 0, None)
        result = self.verify_current()
        checks = {check["id"]: check for check in result["automated_checks"]}
        self.assertTrue(checks["provenance_sources"]["passed"], checks["provenance_sources"])
        packet = self.study.build_review_packet(session["id"])
        self.assertIn("POSTGRES-TUTORIAL", packet["sources"])
        self.assertEqual(packet["source_metadata"]["POSTGRES-TUTORIAL"]["authority_type"], "primary_documentation")
        self.assertIn("capabilities", packet["source_metadata"]["POSTGRES-TUTORIAL"])

        # Aggregator-only note fails provenance: coverage-only cannot prove technical content.
        self.study.note(TARGET, "Aggregator note", sources=["GFG-DBMS-QUESTIONS"])
        checks = {c["id"]: c for c in self.study.verify_session()["automated_checks"]}
        self.assertFalse(checks["provenance_sources"]["passed"])
        self.assertTrue(any("lack a scoped capability" in d for d in checks["provenance_sources"]["details"]))
        # Remove that note from this session's verification scope by closing and using new session.
        self.study.finish("close first", interrupted=True)
        self.study.preflight(TARGET)
        session2 = self.study.start("learn", [TARGET])
        self.study.note(TARGET, "Aggregator note", sources=["GFG-DBMS-QUESTIONS"])
        # Explicit claim metadata with aggregator fails even when primary is also cited.
        self.study.note(TARGET, "Mixed note", sources=["POSTGRES-TUTORIAL", "GFG-DBMS-QUESTIONS"])
        items = self.study.content_list(session_id=session2["id"])
        mixed = next(item for item in items if "Mixed note" in (item.get("data") or {}).get("text", ""))
        store = StudyStore(self.root)
        with store.transaction("set-claims") as tx:
            item = tx.get_content_item(mixed["content_id"])
            item["data"]["claims"] = [{
                "claim_id": "claim-impl", "claim_type": "implementation_behavior",
                "scope": {"subject": "db", "implementation": "PostgreSQL", "implementation_version": "current"},
            }]
            tx.save_content_item(item)
        checks = {c["id"]: c for c in self.study.verify_session()["automated_checks"]}
        self.assertFalse(checks["provenance_sources"]["passed"])
        self.assertTrue(any("GFG-DBMS-QUESTIONS" in d for d in checks["provenance_sources"]["details"]))

        # Unknown/draft/stale/conflicting source references fail provenance.
        self.study.note(TARGET, "Unknown source note", sources=["NO-SUCH-SOURCE"])
        checks = {c["id"]: c for c in self.study.verify_session()["automated_checks"]}
        self.assertTrue(any("NO-SUCH-SOURCE" in d for d in checks["provenance_sources"]["details"]))
        draft = build_source_record(
            source_id="DRAFT-FOR-VERIFY", authority_type="primary_documentation",
            urls=["https://example.org/d"], use="Draft.", caution="Unreviewed.",
            subjects=["db"], topics=["queries"], implementation="DraftDB", versions=["1"],
            status="draft",
        )
        self.study.add_source(draft)
        self.study.note(TARGET, "Draft source note", sources=["DRAFT-FOR-VERIFY"])
        checks = {c["id"]: c for c in self.study.verify_session()["automated_checks"]}
        self.assertTrue(any("DRAFT-FOR-VERIFY status is 'draft'" in d for d in checks["provenance_sources"]["details"]))
        old = (now_utc() - timedelta(days=500)).date().isoformat()
        stale = build_source_record(
            source_id="STALE-FOR-VERIFY", authority_type="primary_documentation",
            urls=["https://example.org/s"], use="Old.", caution="Stale.",
            subjects=["db"], topics=["queries"], implementation="OldDB", versions=["1"],
            status="active", review_identity="r", review_reason="legacy",
            reviewed_at=old, accessed_at=old,
        )
        self.study.add_source(stale)
        self.study.note(TARGET, "Stale source note", sources=["STALE-FOR-VERIFY"])
        checks = {c["id"]: c for c in self.study.verify_session()["automated_checks"]}
        self.assertTrue(any("STALE-FOR-VERIFY is stale" in d for d in checks["provenance_sources"]["details"]))
        # Conflicts cited together fail provenance.
        self.study.add_source(build_source_record(
            source_id="CONFLICT-A", authority_type="primary_documentation",
            urls=["https://example.org/a"], use="A.", caution="A.",
            subjects=["db"], topics=["queries"], implementation="ConflictDB", versions=["1"],
            status="active", review_identity="r", review_reason="reviewed", reviewed_at="2026-12-17",
            conflicts=[],
        ))
        self.study.add_source(build_source_record(
            source_id="CONFLICT-B", authority_type="primary_documentation",
            urls=["https://example.org/b"], use="B.", caution="B.",
            subjects=["db"], topics=["queries"], implementation="ConflictDB", versions=["1"],
            status="active", review_identity="r", review_reason="reviewed", reviewed_at="2026-12-17",
            conflicts=[{"source_id": "CONFLICT-A", "scope": "query behavior", "resolution": "Prefer A."}],
        ))
        self.study.note(TARGET, "Conflict note", sources=["CONFLICT-A", "CONFLICT-B"])
        checks = {c["id"]: c for c in self.study.verify_session()["automated_checks"]}
        self.assertTrue(any("conflicting sources CONFLICT-A and CONFLICT-B" in d for d in checks["provenance_sources"]["details"]))


class SourceCliDocsParityTests(unittest.TestCase):
    def test_parser_and_agents_cli_contract(self):
        parser = build_parser()
        args = parser.parse_args([
            "source", "list", "--subject", "db", "--capability", "technical_semantics", "--json",
        ])
        self.assertEqual(args.command, "source")
        self.assertEqual(args.source_action, "list")
        args = parser.parse_args([
            "source", "check-claim", "--source", "POSTGRES-TUTORIAL",
            "--claim-type", "technical_semantics", "--subject", "db",
        ])
        self.assertEqual(args.claim_type, "technical_semantics")
        text = (PROJECT / "AGENTS.md").read_text(encoding="utf-8")
        for command in (
            "source list", "source show", "source add", "source update",
            "source set-status", "source check-claim", "source export",
            "source render", "source check", "source import",
        ):
            self.assertIn(command, text)
        storage = (PROJECT / "STORAGE.md").read_text(encoding="utf-8")
        for phrase in ("sources", "resources.json", "resources.md", "schema v6"):
            self.assertIn(phrase, storage)


if __name__ == "__main__":
    unittest.main()
