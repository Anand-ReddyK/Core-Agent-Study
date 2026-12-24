import html
import io
import json
import re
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


class GlossaryRenderTestCase(unittest.TestCase):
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
                     avoid=None, session_id="historical-session",
                     timestamp="2026-01-02T03:04:05Z"):
        target = target or (TARGET if subject == "db" else "os.foundations.role")
        sources = sources or ["POSTGRES-TUTORIAL" if subject == "db" else "OSTEP"]
        entry = self.study.glossary_add(
            subject, term, definition, tier, target, sources,
            aliases=aliases, avoid=avoid, backfill=True,
            session_id=session_id, timestamp=timestamp,
        )
        approve_content_for_test(self.study, f"glossary:{subject}:{term.strip().casefold()}")
        return entry

    def page(self, subject):
        return (self.root / "artifacts/glossaries" / f"{subject}.html").read_text(encoding="utf-8")

    def test_render_all_creates_pages_for_every_curriculum_subject(self):
        shutil.rmtree(self.root / "artifacts/glossaries", ignore_errors=True)
        self.assertFalse((self.root / "artifacts/glossaries").exists())
        code, out, err = self.run_cli("glossary", "render")
        self.assertEqual(code, 0, err)
        rendered = out.splitlines()
        self.assertEqual(
            rendered,
            [f"artifacts/glossaries/{subject}.html" for subject in ("db", "oop", "os", "cn")],
        )
        expected_titles = {
            "db": "Databases glossary",
            "oop": "Object-Oriented Programming glossary",
            "os": "Operating Systems glossary",
            "cn": "Computer Networks glossary",
        }
        for subject, title in expected_titles.items():
            path = self.root / "artifacts/glossaries" / f"{subject}.html"
            self.assertTrue(path.is_file(), subject)
            text = path.read_text(encoding="utf-8")
            self.assertIn(f"<title>{title}</title>", text)
            self.assertIn(f"<h1>{title}</h1>", text)
            self.assertIn('href="../dashboard.html"', text)
            self.assertIn('href="../assets/lesson.css"', text)
            self.assertIn('src="../assets/lesson.js"', text)
            self.assertIn("cs-lesson-theme", text)
            for theme in ('data-theme-option="warm"', 'data-theme-option="kraft"', 'data-theme-option="night"'):
                self.assertIn(theme, text)
            self.assertIn("No glossary terms yet", text)
            self.assertIn("<h2 id=\"sources-title\">Sources</h2>", text)
            self.assertNotIn("fonts.googleapis", text)
            self.assertNotIn("<script src=\"http", text)

    def test_subject_render_and_unknown_subject(self):
        self.add_backfill("db", "ACID")
        self.add_backfill("os", "TLB")
        shutil.rmtree(self.root / "artifacts/glossaries")
        code, out, err = self.run_cli("glossary", "render", "--subject", "db")
        self.assertEqual(code, 0, err)
        self.assertEqual(out.strip(), "artifacts/glossaries/db.html")
        self.assertTrue((self.root / "artifacts/glossaries/db.html").exists())
        self.assertFalse((self.root / "artifacts/glossaries/os.html").exists())

        code, _, err = self.run_cli("glossary", "render", "--subject", "missing")
        self.assertEqual(code, 2)
        self.assertIn("unknown subject", err)

    def test_entry_cards_filter_data_chips_escaping_and_order(self):
        self.add_backfill(
            "db", "Zebra",
            definition='Uses <script>alert("x")</script> & <b>bold</b>.',
            tier="must-know",
            target=TARGET,
            aliases=["Zed & <alias>"],
            avoid=[{"term": "bad <term>", "why": 'Never say "this" & <that>.'}],
        )
        self.add_backfill(
            "db", "alpha",
            definition="First alphabetically even though it is lowercase.",
            tier="recognise", target=NEXT,
        )
        text = self.page("db")

        # Sorting is canonical-term alphabetical, case-insensitive; display casing is preserved.
        alpha_index = text.index(">alpha</h2>")
        zebra_index = text.index(">Zebra</h2>")
        self.assertLess(alpha_index, zebra_index)

        # All dynamic content is escaped; no injected markup survives.
        self.assertNotIn('<script>alert("x")</script>', text)
        self.assertNotIn("<b>bold</b>", text)
        self.assertIn("&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt; &amp; &lt;b&gt;bold&lt;/b&gt;.", text)
        self.assertIn("Zed &amp; &lt;alias&gt;", text)
        self.assertIn("bad &lt;term&gt;", text)
        self.assertIn('Never say &quot;this&quot; &amp; &lt;that&gt;.', text)

        # Cards carry tier, subtopic provenance, and chip controls.
        self.assertIn('data-tier="must-know"', text)
        self.assertIn('data-tier="recognise"', text)
        self.assertIn('class="tier-badge tier-recognise">Recognise</span>', text)
        self.assertIn('class="chip chip-alias" data-chip aria-expanded="false"', text)
        self.assertIn('class="chip chip-avoid" data-chip aria-expanded="false"', text)
        self.assertIn("Accepted equivalent for <strong>Zebra</strong>.", text)
        self.assertIn("<strong>Avoid for Zebra:</strong> Never say", text)
        self.assertIn('aria-controls="term-', text)
        self.assertIn('value="must-know"', text)
        self.assertIn('value="recognise"', text)
        self.assertIn('value="incidental"', text)
        self.assertIn('<option value="db.foundations.purpose">db.foundations.purpose</option>', text)
        self.assertIn('<option value="db.foundations.relational">db.foundations.relational</option>', text)
        self.assertIn("Showing 2 of 2 terms", text)
        self.assertIn('id="glossary-empty-results"', text)

        # Search data covers every required field in lowercase.
        searches = [
            html.unescape(match)
            for match in re.findall(r'data-search="([^"]*)"', text)
        ]
        zebra_search = next(item for item in searches if "zebra" in item and "bad <term>" in item)
        for expected in (
            "zebra",
            'uses <script>alert("x")</script> & <b>bold</b>.',
            "zed & <alias>",
            "bad <term>",
            'never say "this" & <that>.',
            "db.foundations.purpose",
            "must-know",
        ):
            self.assertIn(expected, zebra_search)

        # Sources list referenced source IDs with URLs from resources.md.
        self.assertIn("[POSTGRES-TUTORIAL]", text)
        self.assertIn('href="https://www.postgresql.org/docs/current/tutorial.html"', text)

    def test_empty_glossary_file_renders_empty_state(self):
        write_json(self.root / "glossary/db.json", {
            "schema_version": 1, "subject": "db", "terms": [],
        })
        self.study.generate_glossary_pages("db")
        text = self.page("db")
        self.assertIn("No glossary terms yet", text)
        self.assertIn("No sources are recorded for this glossary yet.", text)
        self.assertNotIn('id="glossary-list"', text)

    def test_dashboard_command_and_mutations_refresh_pages(self):
        self.add_backfill("db", "BaseTerm")
        text = self.page("db")
        self.assertIn(">BaseTerm</h2>", text)

        self.start_learn(NEXT)
        self.study.glossary_use("db", ["BaseTerm"], NEXT)
        finish_verified(self.study, "Use refresh")
        text = self.page("db")
        self.assertIn('value="db.foundations.relational"', text)
        self.assertIn("db.foundations.relational", text)

        shutil.rmtree(self.root / "artifacts/glossaries")
        code, out, err = self.run_cli("dashboard")
        self.assertEqual(code, 0, err)
        self.assertEqual(out.strip(), "artifacts/dashboard-data.js")
        for subject in ("db", "oop", "os", "cn"):
            self.assertTrue((self.root / "artifacts/glossaries" / f"{subject}.html").is_file(), subject)
        self.assertIn(">BaseTerm</h2>", self.page("db"))

    def test_dashboard_html_links_to_each_subject_glossary(self):
        dashboard = (PROJECT / "artifacts/dashboard.html").read_text(encoding="utf-8")
        self.assertIn('id="glossaries"', dashboard)
        self.assertIn(">Glossaries</h2>", dashboard)
        for subject, label in (
            ("db", "Databases glossary"),
            ("oop", "Object-Oriented Programming glossary"),
            ("os", "Operating Systems glossary"),
            ("cn", "Computer Networks glossary"),
        ):
            self.assertIn(f'href="glossaries/{subject}.html"', dashboard)
            self.assertIn(label, dashboard)


if __name__ == "__main__":
    unittest.main()
