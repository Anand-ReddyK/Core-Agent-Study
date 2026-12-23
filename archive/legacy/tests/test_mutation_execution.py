import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT / "scripts"))

from study import Study, StudyStore, iso, main, now_utc, write_json  # noqa: E402
from study_lib.mutation import verify_commit_postconditions  # noqa: E402
from tests.pack_fixtures import ensure_reviewed_pack  # noqa: E402

TARGET = "db.foundations.purpose"


def quiet():
    return contextlib.redirect_stdout(io.StringIO())


class MutationExecutionTestCase(unittest.TestCase):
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

    def tearDown(self):
        self.temporary.cleanup()

    def run_cli(self, *args):
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(list(args), self.root)
        return code, out.getvalue(), err.getvalue()

    def start_learn(self):
        with quiet():
            self.study.sync()
            ensure_reviewed_pack(self.study, TARGET)
            self.study.preflight(TARGET)
            self.study.start("learn", [TARGET])

    def test_structured_results_replay_metadata_and_postconditions(self):
        self.start_learn()
        code, out, err = self.run_cli(
            "note", "--target", TARGET, "--text", "Structured note.",
            "--source", "POSTGRES-TUTORIAL", "--json", "--request-id", "note-req-1",
        )
        self.assertEqual(code, 0, err)
        first = json.loads(out)
        self.assertTrue(first["ok"])
        self.assertEqual(first["outcome"], "committed")
        self.assertFalse(first["replayed"])
        self.assertTrue(first["committed"])
        self.assertTrue(first["transaction_id"].startswith("txn-"))
        self.assertEqual(first["kind"], "note")
        self.assertEqual(len(first["event_ids"]), 1)
        self.assertIsInstance(first["state_version"], int)
        self.assertEqual(first["result"]["status"], "draft")
        self.assertTrue(first["postconditions"]["transaction_recorded"])
        self.assertTrue(first["postconditions"]["events_present"])
        self.assertTrue(first["postconditions"]["content_item_exists"])
        self.assertTrue(first["postconditions"]["note_file_exists"])
        content_id = first["result"]["content_id"]
        note_path = self.root / first["result"]["note_path"]
        self.assertTrue(note_path.is_file())
        self.assertEqual(note_path.read_text(encoding="utf-8").count("Structured note."), 1)
        store = StudyStore(self.root)
        version_after = store.state_version()
        events_after = len(store.list_events())

        code, out, err = self.run_cli(
            "note", "--target", TARGET, "--text", "Structured note.",
            "--source", "POSTGRES-TUTORIAL", "--json", "--request-id", "note-req-1",
        )
        self.assertEqual(code, 0, err)
        replay = json.loads(out)
        self.assertEqual(replay["transaction_id"], first["transaction_id"])
        self.assertEqual(replay["event_ids"], first["event_ids"])
        self.assertEqual(replay["state_version"], first["state_version"])
        self.assertEqual(replay["result"]["content_id"], content_id)
        self.assertTrue(replay["replayed"])
        self.assertFalse(replay["committed"])
        self.assertEqual(replay["outcome"], "replayed")
        self.assertEqual(replay["postconditions"]["note_file_exists"], True)
        self.assertEqual(note_path.read_text(encoding="utf-8").count("Structured note."), 1)
        self.assertEqual(store.state_version(), version_after)
        self.assertEqual(len(store.list_events()), events_after)
        self.assertEqual(len([item for item in Study(self.root).content_list() if item["content_type"] == "note"]), 1)

        # Event command exposes structured result and idempotent replay.
        code, out, err = self.run_cli(
            "event", "--type", "milestone_note", "--message", "Structured event",
            "--targets", TARGET, "--json", "--request-id", "event-req-1",
        )
        self.assertEqual(code, 0, err)
        event_payload = json.loads(out)
        self.assertEqual(event_payload["outcome"], "committed")
        self.assertTrue(event_payload["postconditions"]["event_recorded"])
        self.assertEqual(event_payload["result"]["type"], "milestone_note")
        code, out, err = self.run_cli(
            "event", "--type", "milestone_note", "--message", "Structured event",
            "--targets", TARGET, "--json", "--request-id", "event-req-1",
        )
        self.assertEqual(code, 0, err)
        event_replay = json.loads(out)
        self.assertTrue(event_replay["replayed"])
        self.assertEqual(event_replay["transaction_id"], event_payload["transaction_id"])
        self.assertEqual(event_replay["result"]["event_id"], event_payload["result"]["event_id"])
        self.assertEqual(
            len([event for event in store.list_events() if event["type"] == "milestone_note"]), 1
        )

        # Artifact command returns structured result, postconditions, and replay metadata.
        artifact_relative = "artifacts/lessons/db/structured.html"
        artifact_path = self.root / artifact_relative
        artifact_path.parent.mkdir(parents=True, exist_ok=True)
        artifact_path.write_text("<html><body>structured</body></html>", encoding="utf-8")
        evidence = {
            "schema_version": 1,
            "status": "passed",
            "command": "python3 scripts/verify_lesson.py",
            "exit_code": 0,
            "tester": "mutation-test",
            "tested_at": iso(now_utc()),
        }
        evidence_file = self.root / "evidence.json"
        write_json(evidence_file, evidence)
        code, out, err = self.run_cli(
            "artifact", "--target", TARGET, "--path", artifact_relative,
            "--source", "POSTGRES-TUTORIAL", "--test-evidence-file", evidence_file.name,
            "--json", "--request-id", "artifact-req-1",
        )
        self.assertEqual(code, 0, err)
        artifact_payload = json.loads(out)
        self.assertEqual(artifact_payload["kind"], "artifact")
        self.assertEqual(artifact_payload["result"]["content_id"], f"artifact:{artifact_relative}")
        self.assertTrue(artifact_payload["postconditions"]["artifact_file_exists"])
        self.assertTrue(artifact_payload["postconditions"]["content_item_exists"])
        code, out, err = self.run_cli(
            "artifact", "--target", TARGET, "--path", artifact_relative,
            "--source", "POSTGRES-TUTORIAL", "--test-evidence-file", evidence_file.name,
            "--json", "--request-id", "artifact-req-1",
        )
        self.assertEqual(code, 0, err)
        artifact_replay = json.loads(out)
        self.assertTrue(artifact_replay["replayed"])
        self.assertEqual(artifact_replay["transaction_id"], artifact_payload["transaction_id"])
        self.assertEqual(artifact_replay["result"]["event_id"], artifact_payload["result"]["event_id"])
        self.assertEqual(
            len([item for item in Study(self.root).content_list(content_type="artifact")]), 1
        )

        # Default text output remains backward compatible.
        code, out, err = self.run_cli("note", "--target", TARGET, "--text", "Plain text note.")
        self.assertEqual(code, 0, err)
        self.assertEqual(out.strip(), "Note recorded")
        code, out, err = self.run_cli(
            "event", "--type", "plain", "--message", "Plain event",
            "--targets", TARGET, "--standalone",
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(out.strip(), "Event recorded")

    def test_cli_failure_nonzero_structured_error_and_atomic_state(self):
        self.start_learn()
        self.study.pause()
        store = StudyStore(self.root)
        version_before = store.state_version()
        events_before = len(store.list_events())
        tx_before = len(store.list_transactions(1000))
        code, out, err = self.run_cli(
            "note", "--target", TARGET, "--text", "No active session", "--json",
        )
        self.assertEqual(code, 2)
        self.assertIn("Error:", err)
        payload = json.loads(out)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["outcome"], "error")
        self.assertFalse(payload["committed"])
        self.assertIsNone(payload["transaction_id"])
        self.assertIn("active session", payload["error"])
        self.assertEqual(store.state_version(), version_before)
        self.assertEqual(len(store.list_events()), events_before)
        self.assertEqual(len(store.list_transactions(1000)), tx_before)

        # Missing artifact precondition fails atomically too.
        code, out, err = self.run_cli(
            "artifact", "--target", TARGET, "--path", "artifacts/lessons/db/nope.html",
            "--json",
        )
        self.assertEqual(code, 2)
        payload = json.loads(out)
        self.assertFalse(payload["ok"])
        self.assertIn("artifact does not exist", payload["error"])
        self.assertEqual(store.state_version(), version_before)
        self.assertEqual(len(store.list_events()), events_before)
        self.assertEqual(len(store.list_transactions(1000)), tx_before)

        # Postcondition checker itself fails clearly when a transaction is absent.
        with self.assertRaises(ValueError) as error:
            verify_commit_postconditions(self.study, {
                "transaction_id": "txn-missing", "kind": "note",
                "state_version": 1, "idempotency_key": None, "event_ids": [],
            })
        self.assertIn("postcondition failed", str(error.exception))

    def test_sync_glossary_render_pause_resume_retime_external_structured(self):
        # Fresh root: sync --json has a real commit and replay metadata.
        fresh = tempfile.TemporaryDirectory()
        try:
            root = Path(fresh.name)
            for name in ("curriculum.json", "policy.json", "resources.md"):
                shutil.copy(PROJECT / name, root / name)
            (root / "artifacts/library").mkdir(parents=True)
            shutil.copy(PROJECT / "artifacts/library/manifest.json", root / "artifacts/library/manifest.json")
            write_json(root / "state/progress.json", {"subtopics": {}, "milestones": {}})
            write_json(root / "state/current_session.json", {"active": None})
            write_json(root / "state/flashcards.json", {"cards": []})
            (root / "state/activity.jsonl").write_text("", encoding="utf-8")
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = main(["sync", "--json", "--request-id", "sync-1"], root)
            self.assertEqual(code, 0, err.getvalue())
            synced = json.loads(out.getvalue())
            self.assertTrue(synced["ok"])
            self.assertEqual(synced["outcome"], "committed")
            self.assertEqual(synced["result"], {"added": 81, "archived": 0})
            self.assertEqual(synced["postconditions"]["curriculum_nodes_synced"], 81)
            self.assertEqual(synced["postconditions"]["transaction_recorded"], True)
            version = StudyStore(root).state_version()
            out2 = io.StringIO()
            with contextlib.redirect_stdout(out2), contextlib.redirect_stderr(io.StringIO()):
                code2 = main(["sync", "--json", "--request-id", "sync-1"], root)
            self.assertEqual(code2, 0)
            replay = json.loads(out2.getvalue())
            self.assertTrue(replay["replayed"])
            self.assertEqual(replay["transaction_id"], synced["transaction_id"])
            self.assertEqual(StudyStore(root).state_version(), version)
        finally:
            fresh.cleanup()

        self.start_learn()
        code, out, err = self.run_cli(
            "glossary", "add", "--subject", "db", "--term", "ACID",
            "--definition", "Four transaction properties.", "--tier", "must-know",
            "--target", TARGET, "--source", "POSTGRES-TUTORIAL", "--json",
            "--request-id", "gloss-add-1",
        )
        self.assertEqual(code, 0, err)
        added = json.loads(out)
        self.assertEqual(added["kind"], "glossary_add")
        self.assertTrue(added["postconditions"]["glossary_term_recorded"])
        self.assertTrue(added["postconditions"]["content_item_exists"])
        code, out, err = self.run_cli(
            "glossary", "add", "--subject", "db", "--term", "ACID",
            "--definition", "Four transaction properties.", "--tier", "must-know",
            "--target", TARGET, "--source", "POSTGRES-TUTORIAL", "--json",
            "--request-id", "gloss-add-1",
        )
        self.assertEqual(code, 0, err)
        added_replay = json.loads(out)
        self.assertTrue(added_replay["replayed"])
        self.assertEqual(added_replay["result"]["term"], "ACID")
        self.assertEqual(
            len([event for event in StudyStore(self.root).list_events() if event["type"] == "glossary_add"]), 1
        )

        content = [
            item for item in self.study.content_list(content_type="glossary_term")
            if item["content_id"] == "glossary:db:acid"
        ][0]
        code, out, err = self.run_cli(
            "content", "set-status", "--id", content["content_id"], "--status", "approved",
            "--reviewer", "tester", "--reason", "checked", "--json", "--request-id", "content-status-1",
        )
        self.assertEqual(code, 0, err)
        status_payload = json.loads(out)
        self.assertEqual(status_payload["postconditions"]["content_status"], "approved")
        code, out, err = self.run_cli(
            "content", "set-status", "--id", content["content_id"], "--status", "approved",
            "--reviewer", "tester", "--reason", "checked", "--json", "--request-id", "content-status-1",
        )
        self.assertEqual(code, 0, err)
        self.assertTrue(json.loads(out)["replayed"])

        code, out, err = self.run_cli(
            "glossary", "use", "--subject", "db", "--terms", "ACID",
            "--target", TARGET, "--json", "--request-id", "gloss-use-1",
        )
        self.assertEqual(code, 0, err)
        used = json.loads(out)
        self.assertEqual(used["kind"], "glossary_use")
        self.assertEqual(used["result"][0]["term"], "ACID")
        self.assertTrue(used["postconditions"]["target_recorded"])
        code, out, err = self.run_cli(
            "glossary", "use", "--subject", "db", "--terms", "ACID",
            "--target", TARGET, "--json", "--request-id", "gloss-use-1",
        )
        self.assertEqual(code, 0, err)
        self.assertTrue(json.loads(out)["replayed"])

        code, out, err = self.run_cli("glossary", "render", "--json")
        self.assertEqual(code, 0, err)
        rendered = json.loads(out)
        self.assertEqual(rendered["outcome"], "rendered")
        self.assertIsNone(rendered["transaction_id"])
        self.assertFalse(rendered["committed"])
        self.assertTrue(rendered["postconditions"]["files_exist"])
        self.assertTrue(all((self.root / item).is_file() for item in rendered["result"]["written"]))

        code, out, err = self.run_cli("glossary", "render", "--subject", "missing", "--json")
        self.assertEqual(code, 2)
        self.assertFalse(json.loads(out)["ok"])
        self.assertIn("unknown subject", err)

        code, out, err = self.run_cli("pause", "--json", "--request-id", "pause-1")
        self.assertEqual(code, 0, err)
        paused = json.loads(out)
        self.assertEqual(paused["status"], "paused")
        self.assertEqual(paused["result"]["status"], "paused")
        self.assertTrue(paused["postconditions"]["session_recorded"])
        code, out, err = self.run_cli("pause", "--json", "--request-id", "pause-1")
        self.assertEqual(code, 0, err)
        self.assertTrue(json.loads(out)["replayed"])

        code, out, err = self.run_cli("resume", "--json", "--request-id", "resume-1")
        self.assertEqual(code, 0, err)
        resumed = json.loads(out)
        self.assertEqual(resumed["status"], "active")
        self.assertFalse(resumed["replayed"])
        code, out, err = self.run_cli("resume", "--json", "--request-id", "resume-1")
        self.assertEqual(code, 0, err)
        self.assertTrue(json.loads(out)["replayed"])

        session = self.study.current_session()
        code, out, err = self.run_cli(
            "finish", "--summary", "Interrupted for retime test", "--interrupted",
            "--json", "--request-id", "finish-1",
        )
        self.assertEqual(code, 0, err)
        finished = json.loads(out)
        self.assertEqual(finished["result"]["status"], "interrupted")
        self.assertTrue(finished["postconditions"]["current_session_cleared"])

        code, out, err = self.run_cli(
            "retime", "--session", session["id"], "--minutes", "5", "--reason", "manual correction",
            "--json", "--request-id", "retime-1",
        )
        self.assertEqual(code, 0, err)
        retimed = json.loads(out)
        self.assertEqual(retimed["kind"], "retime")
        self.assertEqual(retimed["postconditions"]["changed_sessions"], 1)
        self.assertEqual(retimed["result"][0]["new_seconds"], 300)
        code, out, err = self.run_cli(
            "retime", "--session", session["id"], "--minutes", "5", "--reason", "manual correction",
            "--json", "--request-id", "retime-1",
        )
        self.assertEqual(code, 0, err)
        self.assertTrue(json.loads(out)["replayed"])
        self.assertEqual(StudyStore(self.root).get_session(session["id"])["active_seconds"], 300)

        code, out, err = self.run_cli(
            "external", "--targets", TARGET, "--minutes", "10", "--note", "Read chapter",
            "--json", "--request-id", "external-1",
        )
        self.assertEqual(code, 0, err)
        external = json.loads(out)
        self.assertEqual(external["result"]["mode"], "external")
        self.assertEqual(external["result"]["active_seconds"], 600)
        self.assertTrue(external["postconditions"]["session_recorded"])
        code, out, err = self.run_cli(
            "external", "--targets", TARGET, "--minutes", "10", "--note", "Read chapter",
            "--json", "--request-id", "external-1",
        )
        self.assertEqual(code, 0, err)
        self.assertTrue(json.loads(out)["replayed"])
        external_events = [
            event for event in StudyStore(self.root).list_events()
            if event["type"] == "external_study"
        ]
        self.assertEqual(len(external_events), 1)

    def test_api_results_last_commit_and_default_text_compatibility(self):
        self.start_learn()
        result = self.study.note(TARGET, "API note.", request_id="api-note-1")
        self.assertEqual(result["content_id"], f"note:{result['event_id']}")
        self.assertEqual(self.study.last_commit["kind"], "note")
        self.assertEqual(self.study.last_commit["event_ids"], [result["event_id"]])
        self.assertFalse(self.study.last_commit["replayed"])
        second_study = Study(self.root)
        replay = second_study.note(TARGET, "API note.", request_id="api-note-1")
        self.assertEqual(replay["content_id"], result["content_id"])
        self.assertTrue(second_study.last_commit["replayed"])
        self.assertEqual(second_study.last_commit["transaction_id"], self.study.last_commit["transaction_id"])


if __name__ == "__main__":
    unittest.main()
