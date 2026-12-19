import contextlib
import hashlib
import io
import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from study import Study, StudyStore, iso, main, migrate_root, now_utc, write_json
from study_lib.glossary import (
    TERMINOLOGY_PREFIX,
    validate_glossary_card_consistency,
    validate_glossary_document,
)
from study_lib.migration import parity_report
from tests.pack_fixtures import ensure_reviewed_pack

PROJECT = Path(__file__).resolve().parent.parent
TARGET = "db.foundations.purpose"
NEXT = "db.foundations.relational"
SOURCES = ["POSTGRES-TUTORIAL"]


def _review_payload(study, decision="approve", findings=None, reviewer="card-reviewer"):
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


def quiet():
    return contextlib.redirect_stdout(io.StringIO())


def seed_content(tx, content_id, content_type, target, status="quarantined", *,
                 data=None, sources=None, legacy=True, session_id=None,
                 review_identity=None, review_reason=None, reviewed_at=None,
                 quarantined_reason=None, stale_reason=None):
    item = {
        "content_id": content_id,
        "content_type": content_type,
        "target": target,
        "session_id": session_id,
        "path": None,
        "status": status,
        "legacy": legacy,
        "sources": list(sources if sources is not None else SOURCES),
        "data": data or {},
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-01T00:00:00Z",
    }
    if status == "approved":
        item.update({
            "review_identity": review_identity or "seed-reviewer",
            "review_reason": review_reason or "seed approval",
            "reviewed_at": reviewed_at or "2026-01-02T00:00:00Z",
        })
    if status == "quarantined":
        item["quarantined_reason"] = quarantined_reason or "seeded quarantine"
    if status == "stale":
        item.update({
            "stale_reason": stale_reason or "seeded stale",
            "stale_at": "2026-01-02T00:00:00Z",
            "stale_by_correction": "cor-seed",
        })
    tx.save_content_item(item)
    return item


def make_term(name, *, tier="recognise", card_id=None, definition=None, **extra):
    term = {
        "term": name,
        "aliases": [],
        "definition": definition or f"{name} one-line definition.",
        "tier": tier,
        "avoid": [],
        "source_ids": list(SOURCES),
        "introduced_in": {
            "subtopic": TARGET,
            "session_id": "legacy-session",
            "timestamp": "2026-01-01T00:00:00Z",
        },
        "used_in": [TARGET],
    }
    if card_id is not None:
        term["card_id"] = card_id
    term.update(extra)
    return term


def make_card(card_id, front, back="Seed definition.", *,
              due_at="2026-01-10T00:00:00Z", interval_days=7, streak=2,
              last_score=3.0, last_reviewed_at="2026-01-03T00:00:00Z",
              **extra):
    card = {
        "id": card_id,
        "target": TARGET,
        "front": front,
        "back": back,
        "source_ids": list(SOURCES),
        "created_at": "2026-01-01T00:00:00Z",
        "due_at": due_at,
        "interval_days": interval_days,
        "streak": streak,
        "last_score": last_score,
        "last_reviewed_at": last_reviewed_at,
    }
    card.update(extra)
    return card


class GlossaryCardsTestCase(unittest.TestCase):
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

    def tearDown(self):
        self.temporary.cleanup()

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(list(args), self.root)
        return code, out.getvalue(), err.getvalue()

    def ensure_pack(self, target=TARGET):
        with quiet():
            ensure_reviewed_pack(self.study, target)

    def start_learn(self, target=TARGET):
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
        self.ensure_pack(target)
        with quiet():
            self.study.preflight(target)
            session = self.study.start("learn", [target])
        return session

    def approve_content(self, content_id, reviewer="reviewer"):
        return self.study.content_set_status(
            content_id, "approved", reviewer, "reviewed for test"
        )

    def add_recognise_cli(self, term, *, request_id=None, extra=()):
        args = [
            "glossary", "add", "--subject", "db", "--term", term,
            "--definition", f"{term} definition.", "--tier", "recognise",
            "--target", TARGET, "--source", "POSTGRES-TUTORIAL", "--json",
        ]
        args.extend(extra)
        if request_id:
            args += ["--request-id", request_id]
        return self.run_cli(*args)

    def seed_glossary(self, terms, cards, *, content_statuses=None):
        content_statuses = content_statuses or {}
        store = StudyStore(self.root)
        with store.transaction("seed-glossary") as tx:
            tx.save_glossary("db", {"schema_version": 1, "subject": "db", "terms": terms})
            tx.save_cards({"schema_version": 1, "cards": cards})
            for entry in terms:
                key = entry["term"].strip().casefold()
                status = content_statuses.get(entry["term"], "quarantined")
                data = {
                    "subject": "db",
                    "term": entry["term"],
                    "term_key": key,
                    "tier": entry.get("tier"),
                    "definition": entry.get("definition"),
                    "aliases": list(entry.get("aliases") or []),
                    "avoid": list(entry.get("avoid") or []),
                    "source_ids": list(entry.get("source_ids") or []),
                    "card_id": entry.get("card_id"),
                    "card_exempt": entry.get("card_exempt") is True,
                    "card_exempt_reason": entry.get("card_exempt_reason"),
                    "used_in": list(entry.get("used_in") or []),
                    "introduced_in": entry.get("introduced_in"),
                }
                seed_content(
                    tx, f"glossary:db:{key}", "glossary_term", TARGET, status,
                    data=data, sources=entry.get("source_ids"), session_id=None,
                )
            for card in cards:
                status = content_statuses.get(card["id"], "quarantined")
                cid = f"card:{card['id']}"
                data = {
                    "card_id": card["id"],
                    "front": card.get("front"),
                    "back": card.get("back"),
                    "sources": list(card.get("source_ids") or []),
                    "created_at": card.get("created_at"),
                    "event_id": "legacy-event",
                    "terminology": bool(card.get("terminology")),
                    "glossary_term": card.get("glossary_term"),
                }
                if card.get("archived"):
                    data.update({
                        "archived": True,
                        "archived_at": card.get("archived_at"),
                        "archived_reason": card.get("archived_reason"),
                    })
                seed_content(
                    tx, cid, "flashcard", card.get("target", TARGET), status,
                    data=data, sources=card.get("source_ids"), session_id=None,
                )

    # -- 1. automatic generation and review/trust views -----------------
    def test_recognise_add_generates_linked_card_replay_review_and_trusted_views(self):
        session = self.start_learn()
        progress_before = (self.root / "state/progress.json").read_bytes()
        code, out, err = self.add_recognise_cli("Alpha", request_id="add-alpha-1")
        self.assertEqual(code, 0, err)
        first = json.loads(out)
        self.assertTrue(first["ok"])
        self.assertEqual(first["outcome"], "committed")
        self.assertEqual(first["command"], "glossary add")
        self.assertTrue(first["postconditions"]["terminology_card_generated"])
        self.assertEqual(first["postconditions"]["terminology_card_prefix"], TERMINOLOGY_PREFIX)
        self.assertEqual(first["postconditions"]["content_status"], "draft")
        entry = first["result"]
        card_id = entry["card_id"]
        self.assertTrue(card_id)
        cards = self.study.store.get_cards()["cards"]
        self.assertEqual(len(cards), 1)
        card = cards[0]
        self.assertEqual(card["id"], card_id)
        self.assertEqual(card["front"], f"{TERMINOLOGY_PREFIX} Alpha")
        self.assertEqual(card["back"], "Alpha definition.")
        self.assertEqual(card["target"], TARGET)
        self.assertEqual(card["source_ids"], SOURCES)
        self.assertIs(card.get("terminology"), True)
        self.assertEqual(card["glossary_term"]["term_key"], "alpha")
        self.assertEqual(card["interval_days"], 0)
        self.assertEqual(card["streak"], 0)
        self.assertEqual(card["created_at"], card["due_at"])

        items = {item["content_id"]: item for item in self.study.content_list()}
        self.assertEqual(items["glossary:db:alpha"]["status"], "draft")
        self.assertEqual(items[f"card:{card_id}"]["status"], "draft")
        self.assertEqual(items["glossary:db:alpha"]["session_id"], session["id"])
        self.assertEqual(items[f"card:{card_id}"]["session_id"], session["id"])
        self.assertTrue(items[f"card:{card_id}"]["data"]["terminology"])
        event = self.study.activity()[-1]
        self.assertEqual(event["type"], "glossary_add")
        self.assertEqual(event["data"]["card_id"], card_id)
        self.assertEqual(event["data"]["card_content_id"], f"card:{card_id}")
        self.assertTrue(event["data"]["terminology_card"])
        self.assertEqual(items[f"card:{card_id}"]["data"]["event_id"], event["event_id"])
        # Pack provenance is carried on both generated term and card content.
        self.assertIsNotNone(items["glossary:db:alpha"]["pack_id"])
        self.assertEqual(items[f"card:{card_id}"]["pack_id"], items["glossary:db:alpha"]["pack_id"])
        self.assertEqual(
            items[f"card:{card_id}"]["data"]["knowledge_pack"],
            items["glossary:db:alpha"]["data"]["knowledge_pack"],
        )
        self.assertEqual((self.root / "state/progress.json").read_bytes(), progress_before)
        self.assertEqual(self.study.progress["subtopics"][TARGET]["mastery"], 0)

        # Idempotent retry: same request id returns stored commit without duplication.
        code, out, err = self.add_recognise_cli("Alpha", request_id="add-alpha-1")
        self.assertEqual(code, 0, err)
        replay = json.loads(out)
        self.assertTrue(replay["replayed"])
        self.assertEqual(replay["outcome"], "replayed")
        self.assertEqual(replay["transaction_id"], first["transaction_id"])
        self.assertEqual(replay["event_ids"], first["event_ids"])
        self.assertEqual(len(self.study.store.get_cards()["cards"]), 1)
        self.assertEqual(
            len([e for e in self.study.activity() if e["type"] == "glossary_add"]), 1
        )
        self.assertEqual(len(self.study.store.get_glossary("db")["terms"]), 1)

        pending = self.study.verify_session()
        checks = {check["id"]: check for check in pending["automated_checks"]}
        self.assertTrue(pending["automated_passed"], pending["automated_checks"])
        self.assertTrue(checks["content_consistency"]["passed"], checks["content_consistency"])
        self.assertTrue(checks["terminology_cards"]["passed"], checks["terminology_cards"])
        approved = self.study.verify_session(reviewer_result=_review_payload(self.study))
        self.assertEqual(approved["status"], "verified")
        self.assertIn("glossary:db:alpha", approved["content_approved"])
        self.assertIn(f"card:{card_id}", approved["content_approved"])
        self.assertEqual(self.study.glossary_list("db"), ["Alpha"])
        self.assertIn(card_id, [c["id"] for c in self.study.due_cards(True)])
        flash_data = (self.root / "artifacts/flashcards-data.js").read_text(encoding="utf-8")
        self.assertIn(card_id, flash_data)
        page = (self.root / "artifacts/glossaries/db.html").read_text(encoding="utf-8")
        self.assertIn("Alpha", page)

        # Quarantining the generated card hides it from trusted due/flashcard views.
        self.study.content_set_status(
            f"card:{card_id}", "quarantined", "reviewer", "card claim issue"
        )
        self.assertEqual(self.study.due_cards(True), [])
        self.assertNotIn(card_id, (self.root / "artifacts/flashcards-data.js").read_text(encoding="utf-8"))
        # Quarantining the term hides it from trusted glossary views and HTML.
        self.study.content_set_status(
            "glossary:db:alpha", "quarantined", "reviewer", "term claim issue"
        )
        self.assertEqual(self.study.glossary_list("db"), [])
        self.assertEqual(self.study.glossary_show("db", ["Alpha"])["entries"], [])
        self.assertEqual(self.study.glossary_search("db", ["definition"])["entries"], [])
        self.assertNotIn("Alpha", (self.root / "artifacts/glossaries/db.html").read_text(encoding="utf-8"))

    def test_must_know_incidental_never_auto_card_and_exemptions_work(self):
        self.start_learn()
        manual = self.study.flashcard(TARGET, "Concept question?", "Concept answer.", sources=SOURCES)
        code, out, err = self.run_cli(
            "glossary", "add", "--subject", "db", "--term", "MustTerm",
            "--definition", "A must-know definition.", "--tier", "must-know",
            "--target", TARGET, "--source", "POSTGRES-TUTORIAL",
            "--card-id", manual["id"], "--json",
        )
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertEqual(payload["result"]["card_id"], manual["id"])
        self.assertFalse(payload["postconditions"]["terminology_card_exempt"])
        code, out, err = self.run_cli(
            "glossary", "add", "--subject", "db", "--term", "IncidentalTerm",
            "--definition", "An incidental definition.", "--tier", "incidental",
            "--target", TARGET, "--source", "POSTGRES-TUTORIAL", "--json",
        )
        self.assertEqual(code, 0, err)
        entries = {e["term"]: e for e in self.study.store.get_glossary("db")["terms"]}
        self.assertIsNone(entries["IncidentalTerm"].get("card_id"))
        ids = [c["id"] for c in self.study.store.get_cards()["cards"]]
        self.assertEqual(ids, [manual["id"]])
        self.assertEqual(self.study.validate(), [])

        # Exempt recognise term requires a recorded reason and generates no card.
        code, _, err = self.run_cli(
            "glossary", "add", "--subject", "db", "--term", "ExemptNoReason",
            "--definition", "Definition.", "--tier", "recognise",
            "--target", TARGET, "--source", "POSTGRES-TUTORIAL",
            "--card-exempt", "--json",
        )
        self.assertEqual(code, 2)
        self.assertIn("card_exempt_reason", err)
        code, out, err = self.run_cli(
            "glossary", "add", "--subject", "db", "--term", "ExemptTerm",
            "--definition", "Exempt definition.", "--tier", "recognise",
            "--target", TARGET, "--source", "POSTGRES-TUTORIAL",
            "--card-exempt", "--card-exempt-reason", "Acronym-only recognition",
            "--json",
        )
        self.assertEqual(code, 0, err)
        exempt = json.loads(out)["result"]
        self.assertIsNone(exempt.get("card_id"))
        self.assertTrue(exempt["card_exempt"])
        self.assertEqual(exempt["card_exempt_reason"], "Acronym-only recognition")
        self.assertEqual(len(self.study.store.get_cards()["cards"]), 1)
        self.assertEqual(self.study.validate(), [])
        # Non-recognise exemption and recognise manual --card-id are rejected.
        for extra, needle in (
            (["--tier", "must-know", "--card-exempt", "--card-exempt-reason", "x"], "only allowed"),
        ):
            code, _, err = self.run_cli(
                "glossary", "add", "--subject", "db", "--term", "BadExempt",
                "--definition", "Definition.", "--target", TARGET,
                "--source", "POSTGRES-TUTORIAL", *extra, "--json",
            )
            self.assertEqual(code, 2)
            self.assertIn(needle, err)
        code, _, err = self.add_recognise_cli("ManualBad", extra=["--card-id", manual["id"]])
        self.assertEqual(code, 2)
        self.assertIn("generated automatically", err)
        # Re-enabling automatic cards for the exempt term creates and links one.
        updated = self.study.glossary_update("db", "ExemptTerm", card_exempt=False, aliases=["ET"])
        self.assertTrue(updated["card_id"])
        check = next(
            c for c in self.study.store.get_cards()["cards"] if c["id"] == updated["card_id"]
        )
        self.assertTrue(check["front"].startswith(TERMINOLOGY_PREFIX))
        self.assertFalse(updated.get("card_exempt", False))
        self.assertEqual(self.study.validate(), [])

    # -- 2. update identity/schedule/history and trust downgrade --------
    def test_definition_update_preserves_card_identity_schedule_history_and_downgrades_trust(self):
        self.start_learn()
        entry = self.study.glossary_add(
            "db", "Mutable", "Original definition.", "recognise",
            TARGET, SOURCES, aliases=["OldAlias"],
        )
        card_id = entry["card_id"]
        self.approve_content("glossary:db:mutable")
        self.approve_content(f"card:{card_id}")
        # Seed review schedule/history fields on the card record.
        store = StudyStore(self.root)
        with store.transaction("seed-schedule") as tx:
            cards_doc = tx.get_cards()
            target_card = next(c for c in cards_doc["cards"] if c["id"] == card_id)
            target_card.update({
                "due_at": "2026-02-01T00:00:00Z",
                "interval_days": 14,
                "streak": 4,
                "last_score": 3.5,
                "last_reviewed_at": "2026-01-20T00:00:00Z",
                "created_at": "2026-01-01T00:00:00Z",
            })
            tx.save_cards(cards_doc)
        progress_before = (self.root / "state/progress.json").read_bytes()
        code, out, err = self.run_cli(
            "glossary", "update", "--subject", "db", "--term", "Mutable",
            "--definition", "Updated definition.", "--tier", "recognise",
            "--alias", "NewAlias", "--source", "POSTGRES-TUTORIAL",
            "--json", "--request-id", "update-1",
        )
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        result = payload["result"]
        self.assertEqual(result["card_id"], card_id)
        self.assertIn("definition", result["changed_fields"])
        self.assertIn("aliases", result["changed_fields"])
        card = next(c for c in self.study.store.get_cards()["cards"] if c["id"] == card_id)
        self.assertEqual(card["front"], f"{TERMINOLOGY_PREFIX} Mutable")
        self.assertEqual(card["back"], "Updated definition.")
        self.assertEqual(card["created_at"], "2026-01-01T00:00:00Z")
        self.assertEqual(card["due_at"], "2026-02-01T00:00:00Z")
        self.assertEqual(card["interval_days"], 14)
        self.assertEqual(card["streak"], 4)
        self.assertEqual(card["last_score"], 3.5)
        self.assertEqual(card["last_reviewed_at"], "2026-01-20T00:00:00Z")
        term_item = self.study.content_show("glossary:db:mutable")
        card_item = self.study.content_show(f"card:{card_id}")
        self.assertEqual(term_item["status"], "draft")
        self.assertEqual(card_item["status"], "draft")
        self.assertEqual(term_item["data"]["definition"], "Updated definition.")
        self.assertEqual(card_item["data"]["back"], "Updated definition.")
        self.assertEqual(card_item["data"]["front"], f"{TERMINOLOGY_PREFIX} Mutable")
        self.assertEqual(card_item["review_identity"], "reviewer")
        self.assertTrue(card_item["data"]["review_history"])
        event = self.study.activity()[-1]
        self.assertEqual(event["type"], "glossary_update")
        self.assertEqual(event["data"]["card_id"], card_id)
        self.assertEqual(event["data"]["previous_card_id"], card_id)
        self.assertFalse(event["data"]["archived_card_ids"])
        self.assertEqual(event["data"]["changes"]["definition"]["before"], "Original definition.")
        self.assertEqual((self.root / "state/progress.json").read_bytes(), progress_before)
        self.assertEqual(self.study.validate(), [])

        # Quarantine stays quarantined through edits; content updates but trust never upgrades.
        self.study.content_set_status("glossary:db:mutable", "quarantined", "reviewer", "term issue")
        self.study.content_set_status(f"card:{card_id}", "quarantined", "reviewer", "card issue")
        updated = self.study.glossary_update("db", "Mutable", definition="Third definition.")
        self.assertEqual(updated["card_id"], card_id)
        self.assertEqual(self.study.content_show("glossary:db:mutable")["status"], "quarantined")
        self.assertEqual(self.study.content_show(f"card:{card_id}")["status"], "quarantined")
        self.assertEqual(
            self.study.content_show(f"card:{card_id}")["data"]["back"], "Third definition."
        )
        self.assertEqual(self.study.validate(), [])
        code, out, err = self.run_cli(
            "glossary", "update", "--subject", "db", "--term", "Mutable",
            "--alias", "Another", "--json", "--request-id", "update-1",
        )
        self.assertEqual(code, 0, err)
        self.assertTrue(json.loads(out)["replayed"])
        self.assertEqual(len(self.study.store.get_cards()["cards"]), 1)

    # -- 3. tier transitions, exemptions, archive visibility ------------
    def test_tier_transitions_exemption_and_archive_lifecycle(self):
        session = self.start_learn()
        ordinary = self.study.flashcard(TARGET, "Ordinary concept?", "Ordinary answer.", sources=SOURCES)
        term = self.study.glossary_add(
            "db", "Tiered", "Tiered definition.", "must-know", TARGET, SOURCES,
            card_id=ordinary["id"],
        )
        self.assertEqual(term["card_id"], ordinary["id"])
        self.assertEqual(len(self.study.store.get_cards()["cards"]), 1)
        self.assertEqual(self.study.validate(), [])

        # must-know -> recognise creates and links a generated terminology card;
        # the old ordinary card is preserved unarchived/unlinked.
        promoted = self.study.glossary_update("db", "Tiered", tier="recognise")
        generated_id = promoted["card_id"]
        self.assertTrue(generated_id and generated_id != ordinary["id"])
        cards = {c["id"]: c for c in self.study.store.get_cards()["cards"]}
        self.assertNotIn("archived", cards[ordinary["id"]])
        self.assertEqual(cards[generated_id]["front"], f"{TERMINOLOGY_PREFIX} Tiered")
        self.assertEqual(self.study.validate(), [])

        # recognise -> must-know archives generated card, clears active link,
        # preserves card record/schedule and audit history.
        before_archive = dict(cards[generated_id])
        demoted = self.study.glossary_update("db", "Tiered", tier="must-know")
        self.assertIsNone(demoted.get("card_id"))
        self.assertEqual(demoted["archived_card_ids"], [generated_id])
        archived = next(c for c in self.study.store.get_cards()["cards"] if c["id"] == generated_id)
        self.assertTrue(archived["archived"])
        self.assertEqual(archived["due_at"], before_archive["due_at"])
        self.assertEqual(archived["interval_days"], before_archive["interval_days"])
        self.assertEqual(archived["streak"], before_archive["streak"])
        self.assertIn("tier changed", archived["archived_reason"])
        card_item = self.study.content_show(f"card:{generated_id}")
        self.assertTrue(card_item["data"]["archived"])
        self.assertTrue(any(
            h["action"] == "terminology_card_archived" for h in demoted["card_history"]
        ))
        self.assertEqual(self.study.validate(), [])

        # Returning to recognise creates a fresh card; archived card remains audited.
        again = self.study.glossary_update("db", "Tiered", tier="recognise")
        self.assertTrue(again["card_id"] and again["card_id"] != generated_id)
        self.assertTrue(next(
            c for c in self.study.store.get_cards()["cards"] if c["id"] == generated_id
        )["archived"])
        self.assertEqual(self.study.validate(), [])

        # Explicit exemption archives generated card; re-enabling creates a new one.
        exempt = self.study.glossary_update(
            "db", "Tiered", card_exempt=True, card_exempt_reason="No term card needed"
        )
        self.assertIsNone(exempt.get("card_id"))
        self.assertTrue(exempt["card_exempt"])
        self.assertEqual(exempt["archived_card_ids"], [again["card_id"]])
        self.assertEqual(self.study.validate(), [])
        reenabled = self.study.glossary_update("db", "Tiered", card_exempt=False)
        self.assertTrue(reenabled["card_id"])
        self.assertFalse(reenabled.get("card_exempt"))
        self.assertEqual(self.study.validate(), [])

        # Approve term/card to prove archive removes trusted/due/HTML/flashcard views.
        self.approve_content("glossary:db:tiered")
        self.approve_content(f"card:{reenabled['card_id']}")
        self.assertEqual(self.study.glossary_list("db"), ["Tiered"])
        self.assertIn(reenabled["card_id"], [c["id"] for c in self.study.due_cards(True)])
        self.assertIn("Tiered", (self.root / "artifacts/glossaries/db.html").read_text())
        self.assertIn(reenabled["card_id"], (self.root / "artifacts/flashcards-data.js").read_text())
        progress_before = (self.root / "state/progress.json").read_bytes()
        version_before = self.study.store.state_version()
        code, _, err = self.run_cli(
            "glossary", "archive", "--subject", "db", "--term", "Tiered", "--reason", " "
        )
        self.assertEqual(code, 2)
        self.assertEqual(self.study.store.state_version(), version_before)
        code, out, err = self.run_cli(
            "glossary", "archive", "--subject", "db", "--term", "Tiered",
            "--reason", "Retired from active teaching", "--json",
            "--request-id", "archive-1",
        )
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertTrue(payload["ok"])
        archived_term = payload["result"]
        self.assertTrue(archived_term["archived"])
        self.assertIsNone(archived_term.get("card_id"))
        self.assertEqual(archived_term["archived_card_ids"], [reenabled["card_id"]])
        self.assertEqual(archived_term["archived_reason"], "Retired from active teaching")
        self.assertEqual(
            self.study.content_show("glossary:db:tiered")["data"]["archived"], True
        )
        self.assertEqual(self.study.glossary_list("db"), [])
        self.assertEqual(self.study.glossary_show("db", ["Tiered"])["entries"], [])
        self.assertEqual(self.study.due_cards(True), [])
        self.assertNotIn("Tiered", (self.root / "artifacts/glossaries/db.html").read_text())
        self.assertNotIn(
            reenabled["card_id"], (self.root / "artifacts/flashcards-data.js").read_text()
        )
        self.assertEqual((self.root / "state/progress.json").read_bytes(), progress_before)
        self.assertEqual(self.study.validate(), [])
        with self.assertRaises(ValueError):
            self.study.glossary_archive("db", "Tiered", "again")
        code, out, err = self.run_cli(
            "glossary", "archive", "--subject", "db", "--term", "Tiered",
            "--reason", "Retired from active teaching", "--json",
            "--request-id", "archive-1",
        )
        self.assertEqual(code, 0, err)
        self.assertTrue(json.loads(out)["replayed"])
        # remove is a safe archive alias.
        other = self.study.glossary_add(
            "db", "ToRemove", "Removal definition.", "must-know", TARGET, SOURCES
        )
        removed = self.study.glossary_remove("db", "ToRemove", "cleanup")
        self.assertTrue(removed["archived"])
        self.assertEqual(self.study.validate(), [])

    # -- 4. validation of terminology card faults -----------------------
    def test_validation_detects_missing_duplicate_orphan_combined_prefix_stale_tier_and_allows_exempt_archived(self):
        base_terms = [
            make_term("Good", card_id="card-good"),
            make_term("CombA", card_id="card-comb"),
            make_term("CombB", card_id="card-comb"),
            make_term("Missing", card_id=None),
            make_term("Exempt", card_exempt=True, card_exempt_reason="Explicit exemption"),
            make_term("Archived", card_id="card-arch", archived=True,
                      archived_at="2026-01-02T00:00:00Z", archived_reason="retired"),
            make_term("TierOwner", tier="must-know", card_id="card-tier"),
            make_term("Manual", tier="must-know", card_id="card-ordinary"),
            make_term("Manual2", tier="must-know", card_id="card-ordinary"),
        ]
        base_cards = [
            make_card("card-good", f"{TERMINOLOGY_PREFIX} Good", "Good definition.",
                      terminology=True, glossary_term={"subject": "db", "term": "Good", "term_key": "good"}),
            make_card("card-comb", f"{TERMINOLOGY_PREFIX} CombA vs CombB", "Combined",
                      terminology=True, glossary_term={"subject": "db", "term": "CombA", "term_key": "comba"}),
            make_card("card-arch", f"{TERMINOLOGY_PREFIX} Archived", "Archived",
                      archived=True, archived_at="2026-01-02T00:00:00Z", archived_reason="retired"),
            make_card("card-tier", f"{TERMINOLOGY_PREFIX} TierOwner", "Wrong tier"),
            make_card("card-ordinary", "Ordinary concept?", "Shared ordinary card."),
        ]
        self.seed_glossary(base_terms, base_cards, content_statuses={"Good": "approved", "card-good": "approved"})
        # seed_glossary content status key for card is its id; adjust above uses "card-good"
        joined = "\n".join(self.study.validate())
        for expected in (
            "missing linked terminology card",
            "combined/shared terminology card card-comb",
            "terminology-prefixed or wrongly prefixed card 'card-tier' belongs only to "
            "non-exempt recognise-tier terms",
            "belongs only to non-exempt recognise-tier terms",
        ):
            self.assertIn(expected, joined)
        self.assertNotIn("Exempt", joined)
        self.assertNotIn("Archived (archive", joined)
        # Manual shared ordinary card is valid.
        self.assertNotIn("card-ordinary", joined)

        # Inject each remaining fault independently and assert detection.
        self.seed_glossary(
            [dict(t, card_id=("card-good" if t["term"] == "Good" else t.get("card_id")))
             for t in base_terms],
            base_cards,
        )
        store = StudyStore(self.root)
        with store.transaction("fault-wrong-prefix") as tx:
            cards = tx.get_cards()
            next(c for c in cards["cards"] if c["id"] == "card-good")["front"] = "Terminology wrong: Good"
            tx.save_cards(cards)
        joined = "\n".join(self.study.validate())
        self.assertIn("wrongly prefixed terminology card", joined)

        with store.transaction("fault-orphan") as tx:
            cards = tx.get_cards()
            cards["cards"].append(make_card("card-orphan", f"{TERMINOLOGY_PREFIX} Orphan", "orphan"))
            tx.save_cards(cards)
        joined = "\n".join(self.study.validate())
        self.assertIn("orphan terminology card card-orphan", joined)

        with store.transaction("fault-wrong-prefix-orphan") as tx:
            cards = tx.get_cards()
            cards["cards"].append(make_card(
                "card-orphan-wrong", "Terminology: unlinked wrong prefix", "wrong",
            ))
            tx.save_cards(cards)
        joined = "\n".join(self.study.validate())
        self.assertIn("orphan terminology card card-orphan-wrong", joined)
        self.assertIn("wrongly prefixed", joined)
        with store.transaction("remove-wrong-prefix-orphan") as tx:
            cards = tx.get_cards()
            cards["cards"] = [c for c in cards["cards"] if c["id"] != "card-orphan-wrong"]
            tx.save_cards(cards)

        with store.transaction("fault-duplicate") as tx:
            cards = tx.get_cards()
            next(c for c in cards["cards"] if c["id"] == "card-good")["front"] = f"{TERMINOLOGY_PREFIX} Good"
            cards["cards"].append(make_card(
                "card-dup", f"{TERMINOLOGY_PREFIX} Good", "duplicate",
                terminology=True, glossary_term={"subject": "db", "term": "Good", "term_key": "good"},
            ))
            tx.save_cards(cards)
        joined = "\n".join(self.study.validate())
        self.assertIn("duplicate terminology cards", joined)
        self.assertIn("duplicate terminology cards share front", joined)

        with store.transaction("fault-stale") as tx:
            glossary = tx.get_glossary("db")
            for entry in glossary["terms"]:
                if entry["term"] == "Missing":
                    entry["card_id"] = "card-missing"
            tx.save_glossary("db", glossary)
        joined = "\n".join(self.study.validate())
        self.assertIn("unknown card_id card-missing", joined)
        self.assertIn("stale link to missing card", joined)

        with store.transaction("fault-stale-archived") as tx:
            glossary = tx.get_glossary("db")
            for entry in glossary["terms"]:
                if entry["term"] == "Missing":
                    entry["card_id"] = "card-arch"
            tx.save_glossary("db", glossary)
        joined = "\n".join(self.study.validate())
        self.assertIn("stale link to archived card", joined)

        # Direct document validation reports exemption/archive field contracts.
        doc = {
            "schema_version": 1,
            "subject": "db",
            "terms": [
                make_term("ExemptNoReason", card_exempt=True, card_exempt_reason=""),
            ],
        }
        errors = validate_glossary_document(
            doc, label="glossary/db.json", expected_subject="db",
            subject_ids={"db", "oop", "os", "cn"}, subtopic_ids={TARGET},
            sources={"POSTGRES-TUTORIAL"}, card_ids=set(), cards_by_id={},
        )
        self.assertTrue(any("card_exempt_reason" in e for e in errors), errors)
        doc_bad_tier = {
            "schema_version": 1,
            "subject": "db",
            "terms": [make_term("Bad", tier="must-know", card_exempt=True, card_exempt_reason="x")],
        }
        errors = validate_glossary_document(
            doc_bad_tier, label="glossary/db.json", expected_subject="db",
            subject_ids={"db", "oop", "os", "cn"}, subtopic_ids={TARGET},
            sources={"POSTGRES-TUTORIAL"}, card_ids=set(), cards_by_id={},
        )
        self.assertTrue(any("only allowed for recognise-tier" in e for e in errors), errors)

    # -- 5. verify-session terminology check -----------------------------
    def test_verify_session_terminology_check_fails_on_broken_cards_and_passes_after_repair(self):
        self.start_learn()
        entry = self.study.glossary_add(
            "db", "Checked", "Checked definition.", "recognise", TARGET, SOURCES
        )
        good = self.study.verify_session()
        checks = {c["id"]: c for c in good["automated_checks"]}
        self.assertTrue(checks["terminology_cards"]["passed"], checks["terminology_cards"])
        # Break the link/card combination directly: missing card_id for term.
        store = StudyStore(self.root)
        with store.transaction("break-glossary") as tx:
            glossary = tx.get_glossary("db")
            glossary["terms"][0]["card_id"] = None
            tx.save_glossary("db", glossary)
        bad = self.study.verify_session()
        checks = {c["id"]: c for c in bad["automated_checks"]}
        self.assertFalse(checks["terminology_cards"]["passed"])
        self.assertFalse(checks["content_consistency"]["passed"])
        self.assertTrue(any(
            "missing" in detail for detail in checks["terminology_cards"]["details"]
        ))
        # A reviewer approval cannot verify while automated checks fail.
        failed = self.study.verify_session(reviewer_result=_review_payload(self.study))
        self.assertEqual(failed["status"], "failed")
        self.assertFalse(failed["verified"])
        # Reconcile creates a replacement terminology card; verification passes.
        repaired = self.study.glossary_reconcile(reason="repair missing card")
        self.assertTrue(repaired["applied"])
        self.assertEqual(repaired["created_cards"], 1)
        after = self.study.verify_session()
        checks = {c["id"]: c for c in after["automated_checks"]}
        self.assertTrue(checks["terminology_cards"]["passed"], checks["terminology_cards"])
        self.assertTrue(checks["content_consistency"]["passed"], checks["content_consistency"])
        self.assertEqual(self.study.validate(), [])
        # Original auto-created card was orphaned and archived by reconciliation.
        cards = {c["id"]: c for c in self.study.store.get_cards()["cards"]}
        old_card = cards[entry["card_id"]]
        self.assertTrue(old_card["archived"])
        self.assertEqual(old_card["archived_reason"].split(":")[0], "glossary reconciliation")

    # -- 6. legacy 17 missing / 7 linked / 2 combined / 1 orphan fixture -
    def _build_real_like_scenario(self):
        terms = []
        cards = []
        # 3 correct linked recognise terms with retained cards and schedule/history.
        for index in range(3):
            name = f"Retained {index}"
            cid = f"card-retained-{index}"
            terms.append(make_term(name, card_id=cid))
            cards.append(make_card(
                cid, f"{TERMINOLOGY_PREFIX} {name}", f"{name} definition.",
                terminology=True, glossary_term={"subject": "db", "term": name, "term_key": name.casefold()},
                due_at=f"2026-01-{10 + index:02d}T00:00:00Z", interval_days=7 + index,
                streak=index + 1, last_score=3.0 + index / 2,
                last_reviewed_at=f"2026-01-{3 + index:02d}T00:00:00Z",
            ))
        # 2 combined cards shared by 4 recognise terms (7 linked total).
        for comb_index, names in enumerate([
            ("Degree", "Cardinality"),
            ("Super key", "Candidate key"),
        ]):
            cid = f"card-combined-{comb_index}"
            for name in names:
                terms.append(make_term(name, card_id=cid))
            cards.append(make_card(
                cid, f"{TERMINOLOGY_PREFIX} " + " vs ".join(names), "Combined definition.",
                terminology=True,
                glossary_term={"subject": "db", "term": names[0], "term_key": names[0].casefold()},
                due_at=f"2026-01-1{comb_index + 5}T00:00:00Z", interval_days=10,
                streak=3, last_score=3.0, last_reviewed_at="2026-01-06T00:00:00Z",
            ))
        # 17 missing recognise cards.
        for index in range(17):
            terms.append(make_term(f"Missing {index}", card_id=None))
        # 1 orphan terminology card.
        cards.append(make_card(
            "card-orphan-legacy", f"{TERMINOLOGY_PREFIX} anonymous pipe vs named pipe (FIFO)",
            "Orphan definition.", terminology=True,
            due_at="2026-01-16T00:00:00Z", interval_days=5, streak=2,
            last_score=2.5, last_reviewed_at="2026-01-07T00:00:00Z",
        ))
        # Shared ordinary non-terminology cards for must-know terms remain valid.
        terms.append(make_term("MustA", tier="must-know", card_id="card-concept"))
        terms.append(make_term("MustB", tier="must-know", card_id="card-concept"))
        cards.append(make_card("card-concept", "Ordinary concept question?", "Ordinary answer."))
        # One approved retained term/card, others quarantined/legacy + one draft term.
        statuses = {"Retained 0": "approved", "card-retained-0": "approved",
                    "Retained 1": "draft", "card-retained-1": "draft"}
        self.seed_glossary(terms, cards, content_statuses=statuses)

    def test_reconcile_legacy_scenario_audit_history_views_idempotency_and_parity(self):
        self._build_real_like_scenario()
        # Pre-reconcile validation has the expected terminology faults.
        errors = self.study.validate()
        self.assertTrue(any("combined/shared" in e for e in errors), errors)
        self.assertTrue(any("missing linked terminology card" in e for e in errors), errors)
        self.assertTrue(any("orphan terminology card" in e for e in errors), errors)
        version_before = self.study.store.state_version()
        events_before = len(self.study.store.list_events())
        cards_before = {
            c["id"]: json.loads(json.dumps(c)) for c in self.study.store.get_cards()["cards"]
        }
        # Dry-run is read-only.
        code, out, err = self.run_cli("glossary", "reconcile", "--dry-run", "--json")
        self.assertEqual(code, 0, err)
        dry = json.loads(out)
        self.assertTrue(dry["dry_run"])
        self.assertFalse(dry["persisted"])
        self.assertTrue(dry["applied"])
        self.assertEqual(dry["archived_cards"], 3)
        self.assertEqual(dry["created_cards"], 21)
        self.assertEqual(dry["updated_terms"], 21)
        self.assertEqual(dry["validation_errors"], [])
        self.assertEqual(self.study.store.state_version(), version_before)
        self.assertEqual(len(self.study.store.list_events()), events_before)
        self.assertEqual(self.study.store.list_glossary_reconciliations(), [])

        code, out, err = self.run_cli(
            "glossary", "reconcile", "--reason", "issue #9 legacy repair",
            "--actor", "verifier", "--json", "--request-id", "reconcile-1",
        )
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["outcome"], "committed")
        self.assertTrue(payload["postconditions"]["reconciliation_recorded"])
        self.assertEqual(payload["postconditions"]["archived_cards"], 3)
        self.assertEqual(payload["postconditions"]["created_cards"], 21)
        report = payload["result"]
        self.assertTrue(report["applied"])
        self.assertEqual(report["validation_errors"], [])
        self.assertEqual(report["trigger"], "cli")
        self.assertEqual(report["actor"], "verifier")
        self.assertIn("issue #9", report["reason"])
        audit = self.study.store.get_glossary_reconciliation(report["reconciliation_id"])
        self.assertEqual(audit["reconciliation_id"], report["reconciliation_id"])
        self.assertEqual(audit["archived_cards"], 3)
        self.assertEqual(audit["created_cards"], 21)
        reconcile_events = [
            e for e in self.study.activity() if e["type"] == "glossary_reconcile"
        ]
        self.assertEqual(len(reconcile_events), 1)
        self.assertIsNone(reconcile_events[0]["session_id"])
        self.assertEqual(reconcile_events[0]["mode"], "standalone")
        self.assertEqual(
            reconcile_events[0]["data"]["reconciliation_id"], report["reconciliation_id"]
        )

        cards = {c["id"]: c for c in self.study.store.get_cards()["cards"]}
        # Combined and orphan cards archived, preserving schedules/review fields.
        for old_id in ("card-combined-0", "card-combined-1", "card-orphan-legacy"):
            archived = cards[old_id]
            self.assertTrue(archived["archived"])
            self.assertTrue(archived["archived_at"])
            self.assertTrue(archived["archived_reason"])
            before = cards_before[old_id]
            for key in ("due_at", "interval_days", "streak", "last_score", "last_reviewed_at", "created_at", "front", "back"):
                self.assertEqual(archived[key], before[key], (old_id, key))
            self.assertTrue(self.study.content_show(f"card:{old_id}")["data"]["archived"])
            self.assertFalse(self.study.is_content_trusted(self.study.content_show(f"card:{old_id}")))
        # Audit maps combined old cards -> archived + two replacements each.
        for old_id in ("card-combined-0", "card-combined-1"):
            mapped = report["card_replacements"][old_id]
            self.assertTrue(mapped["archived"])
            self.assertEqual(len(mapped["replaced_by"]), 2)
            for replacement_id in mapped["replaced_by"]:
                self.assertIn(replacement_id, cards)
                self.assertFalse(cards[replacement_id].get("archived"))
        self.assertEqual(report["card_replacements"]["card-orphan-legacy"]["replaced_by"], [])
        # Retained correct cards preserve ID, schedule, history, and content status.
        for index in range(3):
            cid = f"card-retained-{index}"
            self.assertFalse(cards[cid].get("archived"))
            self.assertEqual(cards[cid], cards_before[cid])
        self.assertEqual(self.study.content_show("card:card-retained-0")["status"], "approved")
        self.assertEqual(self.study.content_show("card:card-retained-1")["status"], "draft")
        # Shared ordinary must-know card untouched.
        self.assertFalse(cards["card-concept"].get("archived"))
        # Every non-exempt recognise term now links exactly one prefix-correct card.
        terms = self.study.store.get_glossary("db")["terms"]
        recognise = [e for e in terms if e["tier"] == "recognise"]
        self.assertEqual(len(recognise), 24)
        for entry in recognise:
            cid = entry.get("card_id")
            self.assertTrue(cid, entry["term"])
            card = cards[cid]
            self.assertFalse(card.get("archived"))
            self.assertTrue(card["front"].startswith(TERMINOLOGY_PREFIX), card["front"])
            self.assertEqual(card["glossary_term"]["term_key"], entry["term"].casefold())
            if entry["term"].startswith("Missing") or entry["term"] in {
                "Degree", "Cardinality", "Super key", "Candidate key",
            }:
                # New replacement/created cards inherit conservative quarantine status.
                self.assertEqual(
                    self.study.content_show(f"card:{cid}")["status"], "quarantined"
                )
        self.assertEqual(self.study.validate(), [])

        # Derived exports/views were refreshed and migration parity is clean.
        parity = parity_report(self.root)
        self.assertTrue(parity["ok"], parity["differences"][:5])
        self.assertEqual(parity["difference_count"], 0)
        self.assertTrue(parity["checks"]["glossary_reconciliations_normalized"])
        # Archived/quarantined/draft cards stay out of trusted/due views; the
        # retained approved card remains trusted and due.
        self.assertEqual(
            [card["id"] for card in self.study.due_cards(True)], ["card-retained-0"]
        )
        html = (self.root / "artifacts/glossaries/db.html").read_text(encoding="utf-8")
        self.assertNotIn("Degree", html)
        self.assertNotIn("orphan", html)
        flash = (self.root / "artifacts/flashcards-data.js").read_text(encoding="utf-8")
        self.assertNotIn("card-combined-0", flash)
        self.assertNotIn("card-orphan-legacy", flash)
        exported_cards = json.loads((self.root / "state/flashcards.json").read_text(encoding="utf-8"))
        self.assertEqual(len(exported_cards["cards"]), len(cards))

        # Replay is idempotent and returns the same transaction/result.
        version_after = self.study.store.state_version()
        code, out, err = self.run_cli(
            "glossary", "reconcile", "--reason", "issue #9 legacy repair",
            "--actor", "verifier", "--json", "--request-id", "reconcile-1",
        )
        self.assertEqual(code, 0, err)
        replay = json.loads(out)
        self.assertTrue(replay["replayed"])
        self.assertEqual(replay["transaction_id"], payload["transaction_id"])
        self.assertEqual(replay["event_ids"], payload["event_ids"])
        self.assertEqual(replay["result"]["reconciliation_id"], report["reconciliation_id"])
        self.assertEqual(self.study.store.state_version(), version_after)
        # A fresh reconcile is a no-op with no new audit/event/state version.
        audit_count = len(self.study.store.list_glossary_reconciliations())
        event_count = len(self.study.store.list_events())
        no_change = self.study.glossary_reconcile(reason="nothing left")
        self.assertFalse(no_change["applied"])
        self.assertIsNone(self.study.last_commit)
        self.assertEqual(len(self.study.store.list_glossary_reconciliations()), audit_count)
        self.assertEqual(len(self.study.store.list_events()), event_count)
        self.assertEqual(self.study.store.state_version(), version_after)
        code, out, err = self.run_cli("glossary", "reconcile", "--json")
        self.assertEqual(code, 0, err)
        envelope = json.loads(out)
        self.assertTrue(envelope["ok"])
        self.assertEqual(envelope["outcome"], "no_change")
        self.assertFalse(envelope["postconditions"]["reconciliation_recorded"])
        self.assertEqual(self.study.store.state_version(), version_after)

    # -- 7. schema v8 auto migration + fresh bootstrap -------------------
    def test_schema_v8_migration_hook_and_fresh_bootstrap_reconcile_legacy_data(self):
        # (a) Existing v7 database upgrade via StudyStore/Study open.
        self.seed_glossary(
            [make_term("AutoTerm")],
            [],
        )
        # Refresh compatibility exports to mirror current authoritative state.
        from study_lib.exports import export_store
        export_store(StudyStore(self.root), root=self.root,
                     scopes=("cards", "glossaries", "activity"))
        db_path = self.root / "state/study.db"
        conn = sqlite3.connect(db_path)
        conn.execute("DROP TABLE glossary_reconciliations")
        conn.execute("DELETE FROM schema_migrations WHERE version = 8")
        conn.commit()
        conn.close()
        migrated_study = Study(self.root)
        self.assertEqual(migrated_study.store.schema_version(), 9)
        self.assertEqual(migrated_study.store.applied_migrations, [8])
        self.assertTrue(migrated_study.store.glossary_reconcile_applied)
        report = migrated_study.store.glossary_reconcile_report
        self.assertEqual(report["trigger"], "schema_migration")
        self.assertEqual(report["created_cards"], 1)
        self.assertEqual(report["validation_errors"], [])
        self.assertEqual(migrated_study.validate(), [])
        terms = migrated_study.store.get_glossary("db")["terms"]
        self.assertTrue(terms[0]["card_id"])
        audit_rows = migrated_study.store.list_glossary_reconciliations()
        self.assertEqual(len(audit_rows), 1)
        self.assertEqual(audit_rows[0]["trigger"], "schema_migration")
        events = [e for e in migrated_study.activity() if e["type"] == "glossary_reconcile"]
        self.assertEqual(len(events), 1)
        self.assertIsNone(events[0]["session_id"])
        parity = parity_report(self.root)
        self.assertTrue(parity["ok"], parity["differences"][:5])
        self.assertIsNone(migrated_study.current_session())
        self.assertEqual(migrated_study.store.list_sessions(), [])
        self.assertTrue(all(
            entry.get("assessments", 0) == 0
            for entry in migrated_study.store.get_progress()["subtopics"].values()
        ))

        # (b) Fresh bootstrap from legacy JSON with recognise legacy terms.
        fresh = Path(tempfile.mkdtemp(dir=self.temporary.name))
        for name in ("curriculum.json", "policy.json", "resources.md"):
            shutil.copy(PROJECT / name, fresh / name)
        write_json(fresh / "state/progress.json", {"schema_version": 1, "subtopics": {}, "milestones": {}})
        write_json(fresh / "state/current_session.json", {"active": None})
        write_json(fresh / "state/flashcards.json", {
            "schema_version": 1,
            "cards": [make_card("card-legacy-comb", f"{TERMINOLOGY_PREFIX} LegacyA vs LegacyB", "combo", terminology=True)],
        })
        (fresh / "state/activity.jsonl").write_text("", encoding="utf-8")
        legacy_session = {
            "schema_version": 1,
            "id": "legacy-session",
            "path": "sessions/2026/01/legacy-session.json",
            "mode": "learn",
            "owner": "learn",
            "targets": [TARGET],
            "status": "finished",
            "started_at": "2026-01-01T00:00:00Z",
            "ended_at": "2026-01-01T00:30:00Z",
            "closed_at": "2026-01-01T00:30:00Z",
            "active_seconds": 1800,
            "wall_seconds": 1800,
            "segments": [{"started_at": "2026-01-01T00:00:00Z", "ended_at": "2026-01-01T00:30:00Z"}],
            "events": [],
            "summary": "Legacy fixture lesson",
        }
        write_json(fresh / legacy_session["path"], legacy_session)
        (fresh / "glossary").mkdir()
        write_json(fresh / "glossary/db.json", {
            "schema_version": 1,
            "subject": "db",
            "terms": [
                make_term("LegacyA", card_id="card-legacy-comb"),
                make_term("LegacyB", card_id="card-legacy-comb"),
                make_term("LegacyMissing"),
            ],
        })
        report = migrate_root(fresh)
        self.assertTrue(report["initialized"])
        self.assertEqual(report["schema_version"], 9)
        self.assertTrue(report["parity"]["ok"], report["parity"]["differences"][:5])
        self.assertIn("glossary_reconciliation", report)
        self.assertEqual(report["glossary_reconciliation"]["created_cards"], 3)
        self.assertEqual(report["glossary_reconciliation"]["archived_cards"], 1)
        boot = Study(fresh)
        self.assertEqual(boot.validate(), [])
        self.assertEqual(len(boot.store.list_glossary_reconciliations()), 1)
        exported = json.loads((fresh / "state/flashcards.json").read_text(encoding="utf-8"))
        self.assertEqual(len(exported["cards"]), 4)
        self.assertTrue(parity_report(fresh)["ok"])

    # -- 8. pacing guards and standalone reconciliation safety -----------
    def test_pacing_guards_block_update_archive_and_reconcile_never_touches_session_evidence(self):
        session = self.start_learn()
        self.study.note(TARGET, "Initial instruction.", sources=SOURCES)
        entry = self.study.glossary_add(
            "db", "PacedTerm", "Paced definition.", "recognise", TARGET, SOURCES
        )
        card_id = entry["card_id"]
        self.study.pace_phase("consolidation", reason="wrap-up")
        version_before = self.study.store.state_version()
        events_before = len(self.study.store.list_events())
        with self.assertRaises(ValueError) as error:
            self.study.glossary_update("db", "PacedTerm", definition="Late edit.")
        self.assertIn("after consolidation", str(error.exception))
        with self.assertRaises(ValueError) as error:
            self.study.glossary_archive("db", "PacedTerm", "late archive")
        self.assertIn("after consolidation", str(error.exception))
        with self.assertRaises(ValueError) as error:
            self.study.glossary_add(
                "db", "LateBackfill", "Late.", "must-know", TARGET, SOURCES,
                backfill=True, session_id="old", timestamp="2026-01-01T00:00:00Z",
            )
        self.assertIn("backfill", str(error.exception).lower())
        self.assertEqual(self.study.store.state_version(), version_before)
        self.assertEqual(len(self.study.store.list_events()), events_before)
        self.assertEqual(
            next(c for c in self.study.store.get_glossary("db")["terms"] if c["term"] == "PacedTerm")["definition"],
            "Paced definition.",
        )
        # Reconciliation is standalone maintenance: allowed while a session is
        # in consolidation only if it has real legacy work; no-change is a safe no-op.
        session_before = json.loads(json.dumps(self.study.current_session()))
        noop = self.study.glossary_reconcile(reason="idle check")
        self.assertFalse(noop["applied"])
        self.assertEqual(self.study.current_session(), session_before)
        # CLI update/archive failure is atomic and emits structured JSON error with --json.
        code, out, err = self.run_cli(
            "glossary", "update", "--subject", "db", "--term", "PacedTerm",
            "--definition", "Blocked", "--json",
        )
        self.assertEqual(code, 2)
        payload = json.loads(out)
        self.assertFalse(payload["ok"])
        self.assertIn("consolidation", payload["error"])
        self.assertEqual(self.study.store.state_version(), version_before)
        self.assertEqual(len(self.study.store.list_events()), events_before)
        # Overload also blocks update/archive.
        with quiet():
            finished = self.study.finish("paced consolidation check", interrupted=True)
        self.assertEqual(finished["status"], "interrupted")
        self.start_learn()
        self.study.note(TARGET, "New instruction.", sources=SOURCES)
        term2 = self.study.glossary_add(
            "db", "OverloadTerm", "Overload definition.", "recognise", TARGET, SOURCES
        )
        self.study.pace_overload(
            f"outcome:{TARGET}:interview_ready", "learner overwhelmed"
        )
        version_overload = self.study.store.state_version()
        with self.assertRaises(ValueError) as error:
            self.study.glossary_update("db", "OverloadTerm", definition="Changed during overload.")
        self.assertIn("overload", str(error.exception).lower())
        with self.assertRaises(ValueError) as error:
            self.study.glossary_archive("db", "OverloadTerm", "Archive during overload")
        self.assertIn("overload", str(error.exception).lower())
        self.assertEqual(self.study.store.state_version(), version_overload)
        self.assertTrue(term2["card_id"])

    # -- 8b. stale/quarantined conservative audit fields (R1) -----------
    def test_stale_and_quarantined_missing_term_replacements_keep_top_level_audit(self):
        self.start_learn()
        self.study.finish("setup", interrupted=True)
        self.seed_glossary(
            [
                make_term("StaleMissing", card_id=None),
                make_term("QuarMissing", card_id=None),
                make_term("StaleMust", tier="must-know", card_id=None),
            ],
            [],
            content_statuses={"StaleMissing": "stale", "QuarMissing": "quarantined", "StaleMust": "stale"},
        )
        # Store explicit stale provenance on the must-know term too.
        store = StudyStore(self.root)
        with store.transaction("stale-audit-seed") as tx:
            item = tx.get_content_item("glossary:db:stalemust")
            item["stale_reason"] = "stale legacy must-know term"
            item["stale_at"] = "2026-01-02T00:00:00Z"
            item["stale_by_correction"] = "cor-stale-must"
            tx.save_content_item(item)
            stale_missing = tx.get_content_item("glossary:db:stalemissing")
            self.assertEqual(stale_missing["status"], "stale")
            self.assertEqual(stale_missing["stale_by_correction"], "cor-seed")

        report = self.study.glossary_reconcile(reason="repair stale/quarantined terms")
        self.assertTrue(report["applied"])
        self.assertEqual(report["created_cards"], 2)
        terms = {e["term"]: e for e in self.study.store.get_glossary("db")["terms"]}
        stale_card_item = self.study.content_show(f"card:{terms['StaleMissing']['card_id']}")
        self.assertEqual(stale_card_item["status"], "stale")
        self.assertEqual(stale_card_item["stale_by_correction"], "cor-seed")
        self.assertEqual(stale_card_item["stale_reason"], "seeded stale")
        self.assertEqual(stale_card_item["stale_at"], "2026-01-02T00:00:00Z")
        self.assertTrue(stale_card_item["trust_label"], "non_teaching_stale")
        quar_card_item = self.study.content_show(f"card:{terms['QuarMissing']['card_id']}")
        self.assertEqual(quar_card_item["status"], "quarantined")
        self.assertEqual(
            quar_card_item["quarantined_reason"], "seeded quarantine"
        )
        self.assertEqual(quar_card_item["data"]["quarantined_reason"], "seeded quarantine")
        self.assertEqual(self.study.validate(), [])
        parity = parity_report(self.root)
        self.assertTrue(parity["ok"], parity["differences"][:5])

        # Tier transition must-know (stale) -> recognise also creates a card
        # with normalized top-level stale audit fields.
        self.start_learn()
        updated = self.study.glossary_update("db", "StaleMust", tier="recognise")
        card = next(
            c for c in self.study.store.get_cards()["cards"] if c["id"] == updated["card_id"]
        )
        self.assertTrue(card["front"].startswith(TERMINOLOGY_PREFIX))
        card_item = self.study.content_show(f"card:{updated['card_id']}")
        self.assertEqual(card_item["status"], "stale")
        self.assertEqual(card_item["stale_by_correction"], "cor-stale-must")
        self.assertEqual(card_item["stale_reason"], "stale legacy must-know term")
        self.assertEqual(card_item["stale_at"], "2026-01-02T00:00:00Z")
        self.assertEqual(self.study.validate(), [])
        parity = parity_report(self.root)
        self.assertTrue(parity["ok"], parity["differences"][:5])

    def test_schema_v8_auto_migration_preserves_stale_and_quarantined_top_level_audit(self):
        self.seed_glossary(
            [
                make_term("AutoStaleMissing", card_id=None),
                make_term("AutoQuarMissing", card_id=None),
            ],
            [],
            content_statuses={"AutoStaleMissing": "stale", "AutoQuarMissing": "quarantined"},
        )
        from study_lib.exports import export_store
        export_store(StudyStore(self.root), root=self.root, scopes=("cards", "glossaries", "activity"))
        db_path = self.root / "state/study.db"
        conn = sqlite3.connect(db_path)
        conn.execute("DROP TABLE glossary_reconciliations")
        conn.execute("DELETE FROM schema_migrations WHERE version = 8")
        conn.commit()
        conn.close()
        migrated = Study(self.root)
        self.assertEqual(migrated.store.applied_migrations, [8])
        terms = {e["term"]: e for e in migrated.store.get_glossary("db")["terms"]}
        stale_item = migrated.content_show(f"card:{terms['AutoStaleMissing']['card_id']}")
        self.assertEqual(stale_item["status"], "stale")
        self.assertEqual(stale_item["stale_by_correction"], "cor-seed")
        self.assertEqual(stale_item["stale_reason"], "seeded stale")
        self.assertEqual(stale_item["stale_at"], "2026-01-02T00:00:00Z")
        quar_item = migrated.content_show(f"card:{terms['AutoQuarMissing']['card_id']}")
        self.assertEqual(quar_item["status"], "quarantined")
        self.assertEqual(quar_item["quarantined_reason"], "seeded quarantine")
        self.assertEqual(migrated.validate(), [])
        parity = parity_report(self.root)
        self.assertTrue(parity["ok"], parity["differences"][:5])

    # -- 8c. rollback/re-migration lifecycle preservation (R2) -----------
    def test_rollback_remigration_preserves_lifecycle_metadata_and_archived_terms_stay_non_teaching(self):
        self.start_learn()
        keep = self.study.glossary_add(
            "db", "KeepTerm", "Keep definition.", "recognise", TARGET, SOURCES
        )
        archived_entry = self.study.glossary_add(
            "db", "ArchivedTerm", "Archived definition.", "recognise", TARGET, SOURCES
        )
        exempt_entry = self.study.glossary_add(
            "db", "ExemptTerm", "Exempt definition.", "recognise", TARGET, SOURCES,
            card_exempt=True, card_exempt_reason="Exemption survives rollback",
        )
        archived = self.study.glossary_archive("db", "ArchivedTerm", "archive for rollback proof")
        archived_card_id = archived["archived_card_ids"][0]
        self.study.finish("prepared rollback fixture", interrupted=True)

        # Roll back to JSON exports then re-migrate fresh (schema v8 bootstrap).
        from study_lib.exports import export_store
        export_store(StudyStore(self.root), root=self.root)
        for suffix in ("", "-wal", "-shm"):
            Path(str(self.root / "state/study.db") + suffix).unlink(missing_ok=True)
        report = migrate_root(self.root)
        self.assertTrue(report["initialized"])
        self.assertEqual(report["schema_version"], 9)
        self.assertTrue(report["parity"]["ok"], report["parity"]["differences"][:5])
        fresh = Study(self.root)
        self.assertEqual(fresh.validate(), [])

        # Restored archived card/term content items retain lifecycle metadata.
        archived_card_item = fresh.content_show(f"card:{archived_card_id}")
        self.assertTrue(archived_card_item["data"].get("archived"))
        self.assertIs(archived_card_item["data"].get("terminology"), True)
        self.assertEqual(
            archived_card_item["data"].get("glossary_term", {}).get("term_key"), "archivedterm"
        )
        archived_term_item = fresh.content_show("glossary:db:archivedterm")
        self.assertTrue(archived_term_item["data"].get("archived"))
        self.assertTrue(archived_term_item["data"].get("archived_reason"))
        exempt_item = fresh.content_show("glossary:db:exemptterm")
        self.assertIs(exempt_item["data"].get("card_exempt"), True)
        self.assertEqual(exempt_item["data"].get("card_exempt_reason"), "Exemption survives rollback")
        keep_card_item = fresh.content_show(f"card:{keep['card_id']}")
        self.assertIs(keep_card_item["data"].get("terminology"), True)
        self.assertEqual(keep_card_item["data"].get("glossary_term", {}).get("term_key"), "keepterm")

        # Even if a reviewer approves an archived legacy/restored item, it must
        # remain non-teaching/archived and excluded from trusted views.
        fresh.content_set_status(
            f"card:{archived_card_id}", "approved", "rollback-reviewer", "mistaken approval"
        )
        approved_card = fresh.content_show(f"card:{archived_card_id}")
        self.assertEqual(approved_card["status"], "approved")
        self.assertTrue(approved_card["data"].get("archived"))
        self.assertFalse(approved_card["teaching_allowed"])
        self.assertEqual(approved_card["trust_label"], "non_teaching_archived")
        self.assertFalse(fresh.is_content_trusted(approved_card))
        self.assertNotIn(
            f"card:{archived_card_id}",
            [item["content_id"] for item in fresh.content_list(trusted_only=True)],
        )
        self.assertEqual(fresh.due_cards(True), [])
        fresh.content_set_status(
            "glossary:db:archivedterm", "approved", "rollback-reviewer", "mistaken approval"
        )
        approved_term = fresh.content_show("glossary:db:archivedterm")
        self.assertEqual(approved_term["status"], "approved")
        self.assertFalse(approved_term["teaching_allowed"])
        self.assertEqual(approved_term["trust_label"], "non_teaching_archived")
        self.assertFalse(fresh.is_content_trusted(approved_term))
        self.assertEqual(fresh.glossary_list("db"), [])
        self.assertEqual(fresh.validate(), [])

    # -- 8d. linked wrong-prefix guards (R3) ----------------------------
    def test_wrong_prefix_linked_cards_guard_add_validation_verify_and_reconcile(self):
        self.start_learn()
        for term, tier, exempt in (
            ("MustLinked", "must-know", False),
            ("ExemptLinked", "recognise", True),
            ("ShareA", "must-know", False),
            ("ShareB", "must-know", False),
        ):
            if exempt:
                self.study.glossary_add(
                    "db", term, f"{term} definition.", tier, TARGET, SOURCES,
                    card_exempt=True, card_exempt_reason="explicit exemption",
                )
            else:
                self.study.glossary_add(
                    "db", term, f"{term} definition.", tier, TARGET, SOURCES
                )
        wrong1 = self.study.flashcard(TARGET, "Terminology: wrong prefix", "Wrong one.", sources=SOURCES)
        wrong2 = self.study.flashcard(TARGET, "Good to know: wrong prefix", "Wrong two.", sources=SOURCES)
        wrong3 = self.study.flashcard(TARGET, "Terminology: shared wrong", "Wrong three.", sources=SOURCES)

        # Normal CLI cannot link a wrong-prefix terminology-like card to a
        # must-know/incidental/exempt term.
        code, out, err = self.run_cli(
            "glossary", "add", "--subject", "db", "--term", "GuardTerm",
            "--definition", "Guard definition.", "--tier", "must-know",
            "--target", TARGET, "--source", "POSTGRES-TUTORIAL",
            "--card-id", wrong1["id"], "--json",
        )
        self.assertEqual(code, 2)
        payload = json.loads(out)
        self.assertFalse(payload["ok"])
        self.assertIn("wrongly prefixed", payload["error"])
        self.assertNotIn(
            "GuardTerm",
            [entry["term"] for entry in self.study.store.get_glossary("db")["terms"]],
        )

        # Seed the invalid linked state directly to prove validation, verification and reconciliation.
        mapping = {
            "MustLinked": wrong1["id"],
            "ExemptLinked": wrong2["id"],
            "ShareA": wrong3["id"],
            "ShareB": wrong3["id"],
        }
        store = StudyStore(self.root)
        with store.transaction("seed-wrong-linked") as tx:
            glossary = tx.get_glossary("db")
            for entry in glossary["terms"]:
                if entry["term"] in mapping:
                    entry["card_id"] = mapping[entry["term"]]
            tx.save_glossary("db", glossary)
            for term, card_id in mapping.items():
                item = tx.get_content_item(f"glossary:db:{term.casefold()}")
                item["data"]["card_id"] = card_id
                tx.save_content_item(item)

        errors = self.study.validate()
        joined = "\n".join(errors)
        self.assertIn("belongs only to non-exempt recognise-tier terms", joined)
        self.assertIn("combined/shared terminology card", joined)
        pending = self.study.verify_session()
        checks = {check["id"]: check for check in pending["automated_checks"]}
        self.assertFalse(checks["terminology_cards"]["passed"])
        self.assertFalse(checks["content_consistency"]["passed"])
        self.assertTrue(any(
            "belongs only to non-exempt recognise-tier terms" in detail
            for detail in checks["terminology_cards"]["details"]
        ))
        self.assertTrue(any(
            "belongs only to non-exempt recognise-tier terms" in detail
            for detail in checks["content_consistency"]["details"]
        ))
        self.assertFalse(pending["automated_passed"])

        report = self.study.glossary_reconcile(reason="repair wrong-prefix links")
        self.assertTrue(report["applied"])
        self.assertGreaterEqual(report["archived_cards"], 3)
        cards = {c["id"]: c for c in self.study.store.get_cards()["cards"]}
        for card_id in (wrong1["id"], wrong2["id"], wrong3["id"]):
            self.assertTrue(cards[card_id].get("archived"), card_id)
        terms = {e["term"]: e for e in self.study.store.get_glossary("db")["terms"]}
        for term in mapping:
            self.assertIsNone(terms[term].get("card_id"), term)
        self.assertEqual(self.study.validate(), [])
        after = self.study.verify_session()
        checks = {check["id"]: check for check in after["automated_checks"]}
        self.assertTrue(checks["terminology_cards"]["passed"], checks["terminology_cards"])
        self.assertTrue(checks["content_consistency"]["passed"], checks["content_consistency"])

    # -- 9. CLI contract/docs parity -------------------------------------
    def test_cli_contract_docs_and_schema_tokens(self):
        from study_lib.cli import build_parser
        from study_lib.store import SCHEMA_MIGRATIONS

        parser = build_parser()
        parsed = parser.parse_args([
            "glossary", "add", "--subject", "db", "--term", "T", "--definition", "D",
            "--tier", "recognise", "--target", TARGET, "--source", "POSTGRES-TUTORIAL",
            "--card-exempt", "--card-exempt-reason", "why not", "--json",
        ])
        self.assertTrue(parsed.card_exempt)
        self.assertEqual(parsed.card_exempt_reason, "why not")
        parsed = parser.parse_args([
            "glossary", "update", "--subject", "db", "--term", "T",
            "--definition", "D", "--tier", "must-know", "--card-exempt",
            "--no-card-exempt", "--card-exempt-reason", "reason",
            "--alias", "A,B", "--clear-aliases", "--avoid", "bad|why",
            "--clear-avoid", "--source", "POSTGRES-TUTORIAL", "--request-id", "r1",
        ])
        self.assertEqual(parsed.glossary_action, "update")
        self.assertFalse(parsed.card_exempt)
        parsed = parser.parse_args([
            "glossary", "archive", "--subject", "db", "--term", "T", "--reason", "old", "--json",
        ])
        self.assertEqual(parsed.glossary_action, "archive")
        self.assertEqual(parser.parse_args([
            "glossary", "remove", "--subject", "db", "--term", "T", "--reason", "old",
        ]).glossary_action, "remove")
        parsed = parser.parse_args([
            "glossary", "reconcile", "--reason", "r", "--actor", "a", "--dry-run", "--json",
        ])
        self.assertEqual(parsed.glossary_action, "reconcile")
        self.assertTrue(parsed.dry_run)
        self.assertEqual(max(v for v, _, _ in SCHEMA_MIGRATIONS), 9)

        agents = (PROJECT / "AGENTS.md").read_text(encoding="utf-8")
        for token in (
            "`glossary update`", "`glossary archive`", "`glossary reconcile`",
            "--card-exempt", "`terminology_cards`", "Terminology (good to know):",
            "glossary_reconciliations", "schema v8",
        ):
            self.assertIn(token, agents, token)
        rulebook = (PROJECT / "RULEBOOK.md").read_text(encoding="utf-8")
        for token in (
            "Terminology-card lifecycle", "glossary reconcile", "card_exempt",
            "terminology_cards", "never upgrades trust", "never changes mastery",
        ):
            self.assertIn(token, rulebook, token)
        storage = (PROJECT / "STORAGE.md").read_text(encoding="utf-8")
        for token in (
            "glossary_reconciliations", "schema v8", "Glossary terminology-card lifecycle",
            "terminology_cards", "glossary_reconcile", "card_exempt", "glossary_reconciliations_normalized",
        ):
            self.assertIn(token, storage, token)
        protocol = (PROJECT / "workflows/session-protocol.md").read_text(encoding="utf-8")
        for token in (
            "glossary update", "glossary archive", "glossary reconcile",
            "terminology_cards", "Terminology (good to know):",
        ):
            self.assertIn(token, protocol, token)
        for relative, tokens in (
            (".agents/skills/learn/SKILL.md", ("glossary update", "glossary archive", "automatically")),
            (".agents/skills/revise/SKILL.md", ("glossary update", "glossary archive", "reconcile")),
            (".agents/skills/verify-session/SKILL.md", ("terminology_cards", "terminology_card", "archived")),
        ):
            text = (PROJECT / relative).read_text(encoding="utf-8")
            for token in tokens:
                self.assertIn(token, text, (relative, token))
        readme = (PROJECT / "README.md").read_text(encoding="utf-8")
        self.assertIn("glossary update", readme)
        self.assertIn("schema v8", readme)
        guide = (PROJECT / "GUIDE.md").read_text(encoding="utf-8")
        self.assertIn("glossary update", guide)
        self.assertIn("schema v8", guide)


if __name__ == "__main__":
    unittest.main()
