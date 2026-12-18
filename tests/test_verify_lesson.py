import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT / "scripts"))

import verify_lesson as vl  # noqa: E402
from study import Study, StudyStore, iso, main, now_utc, write_json  # noqa: E402
from study_lib.common import parse_aware_time  # noqa: E402
from study_lib.verification import normalize_test_evidence  # noqa: E402
from tests.pack_fixtures import ensure_reviewed_pack  # noqa: E402

TARGET = "db.foundations.purpose"


def quiet():
    return contextlib.redirect_stdout(io.StringIO())


def fake_browser(*, dom="<html><body><h1>Hello Lesson</h1></body></html>",
                 screenshot=b"\x89PNG\r\n\x1a\nfake-png-bytes",
                 console_errors=None, page_errors=None, evaluations=None,
                 record=None, error=None):
    def runner(request):
        if record is not None:
            record.append(request)
        if error is not None:
            raise error
        if evaluations is None:
            values = {
                item["id"]: {"value": True, "exception": None}
                for item in request.get("assertions", [])
            }
        elif callable(evaluations):
            values = evaluations(request)
        else:
            values = evaluations
        return {
            "dom": dom,
            "screenshot": screenshot,
            "console_errors": list(console_errors or []),
            "page_errors": list(page_errors or []),
            "evaluations": values,
        }
    return runner


def review_result(session, decision="approve", findings=None):
    return {
        "schema_version": 1,
        "session_id": session["id"],
        "reviewer": {
            "identity": "fresh-verify-lesson-reviewer",
            "kind": "fresh_read_only_agent",
            "fresh_context": True,
        },
        "decision": decision,
        "findings": findings or [],
    }


class VerifyLessonTestCase(unittest.TestCase):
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

    def write_simple_lesson(self, relative="artifacts/lessons/db/lesson.html", body=None):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            body or "<!doctype html><html><body><h1>Hello Lesson</h1><p>Ready.</p></body></html>",
            encoding="utf-8",
        )
        return path

    def test_paths_with_spaces_uri_encoding_assets_and_fake_browser_success(self):
        lesson_dir = self.root / "lesson files with spaces"
        lesson_dir.mkdir(parents=True)
        (lesson_dir / "paper noise.png").write_bytes(b"\x89PNG\r\n\x1a\nasset")
        (lesson_dir / "lesson styles.css").write_text(
            'body { background: url("paper noise.png"); }', encoding="utf-8",
        )
        (lesson_dir / "lesson script.js").write_text(
            "window.lessonLoaded = true;", encoding="utf-8",
        )
        artifact = lesson_dir / "my lesson.html"
        artifact.write_text(
            "<!doctype html><html><head>"
            '<link rel="stylesheet" href="lesson%20styles.css">'
            '<script src="lesson script.js"></script>'
            "</head><body><h1>Hello Lesson</h1><script>const ready = true;</script></body></html>",
            encoding="utf-8",
        )
        output_dir = self.root / "output dir with spaces"
        screenshot = output_dir / "shot one.png"
        dom_output = output_dir / "dom one.html"
        evidence_out = output_dir / "evidence one.json"
        record = []
        result = vl.verify_lesson(
            artifact,
            expect_selectors=["h1"],
            expect_texts=["Hello Lesson"],
            expect_selector_texts=["h1=Hello Lesson"],
            expect_js=["document.querySelectorAll('h1').length === 1"],
            screenshot_path=screenshot,
            dom_output_path=dom_output,
            evidence_out=evidence_out,
            tester="fake-browser-tester",
            project_root=self.root,
            browser_runner=fake_browser(record=record),
            timeout=5,
        )
        self.assertEqual(result["status"], "passed", result.get("errors"))
        self.assertEqual(result["exit_code"], 0)
        self.assertEqual(normalize_test_evidence(result), [])
        self.assertEqual(result["tester"], "fake-browser-tester")
        self.assertIsNotNone(parse_aware_time(result["tested_at"]))
        self.assertTrue(result["command"].strip())
        self.assertEqual(result["errors"], [])
        self.assertEqual(len(record), 1)
        request = record[0]
        self.assertEqual(request["file_url"], artifact.resolve().as_uri())
        self.assertIn("%20", request["file_url"])
        self.assertNotIn(" ", request["file_url"])
        self.assertTrue(request["capture_screenshot"])
        self.assertEqual(
            [item["kind"] for item in request["assertions"]],
            ["selector", "text", "selector_text", "js"],
        )
        self.assertEqual(result["evidence_path"], evidence_out.resolve().relative_to(self.root.resolve()).as_posix())
        self.assertTrue(evidence_out.is_file())
        self.assertEqual(json.loads(evidence_out.read_text(encoding="utf-8"))["status"], "passed")
        self.assertTrue(screenshot.is_file() and screenshot.stat().st_size > 0)
        self.assertTrue(dom_output.is_file())
        self.assertIn("<h1>Hello Lesson</h1>", dom_output.read_text(encoding="utf-8"))
        self.assertEqual(result["outputs"]["screenshot"], str(screenshot))
        self.assertEqual(result["outputs"]["dom"], str(dom_output))
        self.assertTrue(all(check["passed"] for check in result["checks"]), result["checks"])

    def test_missing_dependency_bad_js_cli_failure_browser_detection_and_timeout(self):
        missing = self.root / "missing-dep.html"
        missing.write_text(
            "<!doctype html><html><body><h1>Missing</h1><script src='missing.js'></script></body></html>",
            encoding="utf-8",
        )
        record = []
        result = vl.verify_lesson(missing, browser_runner=fake_browser(record=record))
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["exit_code"], 1)
        self.assertEqual(record, [], "browser must not run after static dependency failure")
        checks = {item["id"]: item for item in result["checks"]}
        self.assertFalse(checks["local_dependencies"]["passed"])
        self.assertTrue(any("missing local dependency" in item for item in result["errors"]))
        self.assertTrue(normalize_test_evidence(result))

        bad_js = self.root / "bad-js.html"
        bad_js.write_text(
            "<!doctype html><html><body><script>function broken( {</script></body></html>",
            encoding="utf-8",
        )
        bad_result = vl.verify_lesson(bad_js, browser_runner=fake_browser())
        self.assertEqual(bad_result["status"], "failed")
        self.assertEqual(bad_result["exit_code"], 1)
        bad_checks = {item["id"]: item for item in bad_result["checks"]}
        self.assertFalse(bad_checks["javascript_syntax"]["passed"])
        self.assertTrue(any("JavaScript syntax error" in item for item in bad_result["errors"]))

        # CLI failure is nonzero, structured JSON on stdout, and writes the failed evidence file.
        evidence_file = self.root / "failed evidence.json"
        completed = subprocess.run(
            [
                sys.executable, str(PROJECT / "scripts/verify_lesson.py"), str(missing),
                "--evidence-out", str(evidence_file), "--json",
            ],
            capture_output=True, text=True, cwd=self.root, timeout=30,
        )
        self.assertNotEqual(completed.returncode, 0)
        payload = json.loads(completed.stdout)  # entire stdout is pure JSON
        self.assertEqual(payload["status"], "failed")
        self.assertNotEqual(payload["exit_code"], 0)
        self.assertNotIn("Traceback", completed.stdout)
        self.assertEqual(json.loads(evidence_file.read_text(encoding="utf-8"))["status"], "failed")

        # Missing browser binary gives a clear structured failure without a GUI.
        good = self.write_simple_lesson()
        no_browser = vl.verify_lesson(good, browser_path="/definitely/no/such/chrome")
        self.assertEqual(no_browser["status"], "failed")
        self.assertEqual(no_browser["exit_code"], 1)
        self.assertTrue(any("browser binary not found" in item for item in no_browser["errors"]))
        checks = {item["id"]: item for item in no_browser["checks"]}
        self.assertFalse(checks["browser"]["passed"])

        timeout_result = vl.verify_lesson(
            good, browser_runner=fake_browser(error=vl.BrowserTimeoutError("simulated timeout")),
        )
        self.assertEqual(timeout_result["status"], "failed")
        self.assertEqual(timeout_result["exit_code"], 1)
        self.assertTrue(any("simulated timeout" in item for item in timeout_result["errors"]))
        timeout_checks = {item["id"]: item for item in timeout_result["checks"]}
        self.assertTrue(timeout_checks["browser"]["timed_out"])

        absent = vl.verify_lesson(self.root / "not-there.html", browser_runner=fake_browser())
        self.assertEqual(absent["status"], "failed")
        self.assertTrue(any("artifact does not exist" in item for item in absent["errors"]))

    def test_required_screenshot_dom_outputs_and_assertion_failures(self):
        good = self.write_simple_lesson(relative="artifacts/lessons/db/good.html")

        screenshot_path = self.root / "out/shot.png"
        missing_screenshot = vl.verify_lesson(
            good,
            screenshot_path=screenshot_path,
            browser_runner=fake_browser(screenshot=b""),
        )
        self.assertEqual(missing_screenshot["status"], "failed")
        self.assertEqual(missing_screenshot["exit_code"], 1)
        self.assertTrue(any(
            "required screenshot output is missing/empty" in item
            for item in missing_screenshot["errors"]
        ))
        self.assertFalse(screenshot_path.exists())
        self.assertFalse(
            {item["id"]: item for item in missing_screenshot["checks"]}["screenshot_output"]["passed"]
        )

        dom_path = self.root / "out/dom.html"
        missing_dom = vl.verify_lesson(
            good,
            dom_output_path=dom_path,
            browser_runner=fake_browser(dom="   "),
        )
        self.assertEqual(missing_dom["status"], "failed")
        self.assertEqual(missing_dom["exit_code"], 1)
        self.assertTrue(any("browser DOM result is missing/empty" in item for item in missing_dom["errors"]))
        self.assertTrue(any("required DOM output is empty/missing" in item for item in missing_dom["errors"]))
        self.assertFalse(dom_path.exists())
        dom_checks = {item["id"]: item for item in missing_dom["checks"]}
        self.assertFalse(dom_checks["dom_output"]["passed"])
        self.assertFalse(dom_checks["dom_file_output"]["passed"])

        failed_assertion = vl.verify_lesson(
            good,
            expect_selectors=[".does-not-exist"],
            expect_js=["false"],
            browser_runner=fake_browser(evaluations={
                "selector-1": {"value": False, "exception": None},
                "js-1": {"value": None, "exception": "ReferenceError: missing is not defined"},
            }),
        )
        self.assertEqual(failed_assertion["status"], "failed")
        self.assertEqual(failed_assertion["exit_code"], 1)
        self.assertEqual(len(failed_assertion["assertions"]), 2)
        self.assertTrue(all(not item["passed"] for item in failed_assertion["assertions"]))
        self.assertTrue(any(
            "assertion failed" in item and "ReferenceError" in item
            for item in failed_assertion["errors"]
        ))
        self.assertFalse(
            {item["id"]: item for item in failed_assertion["checks"]}["assertions"]["passed"]
        )

        runtime_errors = vl.verify_lesson(
            good,
            browser_runner=fake_browser(
                console_errors=["console boom"], page_errors=["page boom"],
            ),
        )
        self.assertEqual(runtime_errors["status"], "failed")
        self.assertTrue(any("console error: console boom" in item for item in runtime_errors["errors"]))
        self.assertTrue(any("page error: page boom" in item for item in runtime_errors["errors"]))
        self.assertFalse(
            {item["id"]: item for item in runtime_errors["checks"]}["console_page_errors"]["passed"]
        )

        # Without requested outputs, a clean fake browser probe still passes.
        clean = vl.verify_lesson(good, browser_runner=fake_browser())
        self.assertEqual(clean["status"], "passed", clean["errors"])
        self.assertEqual(clean["exit_code"], 0)
        self.assertEqual(normalize_test_evidence(clean), [])

    def test_real_headless_chrome_cli_success_failure_and_stdout_purity(self):
        try:
            browser = vl.detect_browser(None)
        except vl.BrowserError:
            self.skipTest("No headless Chrome/Chromium browser available")
        self.assertTrue(Path(browser).is_file())
        lesson_dir = self.root / "real chrome lesson with spaces"
        lesson_dir.mkdir(parents=True)
        artifact = lesson_dir / "real lesson.html"
        artifact.write_text(
            "<!doctype html><html><head><title>Real Lesson</title></head>"
            "<body><h1>Hello Real Chrome</h1><p>Rendered.</p>"
            "<script>document.body.dataset.ready = 'yes';</script></body></html>",
            encoding="utf-8",
        )
        screenshot = lesson_dir / "shot output.png"
        dom_output = lesson_dir / "dom output.html"
        evidence_out = lesson_dir / "evidence output.json"
        completed = subprocess.run(
            [
                sys.executable, str(PROJECT / "scripts/verify_lesson.py"), str(artifact),
                "--expect-selector", "h1",
                "--expect-text", "Hello Real Chrome",
                "--expect-js", "document.body.dataset.ready === 'yes'",
                "--screenshot", str(screenshot),
                "--dom-output", str(dom_output),
                "--evidence-out", str(evidence_out),
                "--tester", "chrome-test",
                "--browser", browser,
                "--timeout", "25",
                "--json",
            ],
            capture_output=True, text=True, cwd=self.root, timeout=45,
        )
        self.assertEqual(completed.returncode, 0, (completed.stdout, completed.stderr))
        payload = json.loads(completed.stdout)
        self.assertEqual(payload["status"], "passed", payload.get("errors"))
        self.assertEqual(payload["exit_code"], 0)
        self.assertEqual(normalize_test_evidence(payload), [])
        self.assertIn("%20", payload["file_url"])
        self.assertEqual(len(payload["assertions"]), 3)
        self.assertTrue(all(item["passed"] for item in payload["assertions"]))
        self.assertTrue(screenshot.is_file())
        self.assertTrue(screenshot.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertIn("<h1>Hello Real Chrome</h1>", dom_output.read_text(encoding="utf-8"))
        self.assertEqual(json.loads(evidence_out.read_text(encoding="utf-8"))["status"], "passed")

        failed = subprocess.run(
            [
                sys.executable, str(PROJECT / "scripts/verify_lesson.py"), str(artifact),
                "--expect-text", "This text is absent from the page",
                "--browser", browser, "--timeout", "25", "--json",
            ],
            capture_output=True, text=True, cwd=self.root, timeout=45,
        )
        self.assertNotEqual(failed.returncode, 0)
        failed_payload = json.loads(failed.stdout)
        self.assertEqual(failed_payload["status"], "failed")
        self.assertNotEqual(failed_payload["exit_code"], 0)
        self.assertTrue(any("assertion failed" in item for item in failed_payload["errors"]))
        self.assertNotIn("Traceback", failed.stdout)

    def test_verifier_evidence_attaches_via_cli_and_direct_helper_and_passes_verify_session(self):
        self.start_learn()
        artifact_one = self.write_simple_lesson(
            relative="artifacts/lessons/db/verified one.html",
            body="<!doctype html><html><body><h1>Verified One</h1></body></html>",
        )
        evidence_one = self.root / "artifacts/lessons/db/verified one.evidence.json"
        result_one = vl.verify_lesson(
            artifact_one,
            expect_selectors=["h1"],
            expect_texts=["Verified One"],
            evidence_out=evidence_one,
            tester="fake-tester",
            project_root=self.root,
            browser_runner=fake_browser(),
        )
        self.assertEqual(result_one["status"], "passed", result_one["errors"])
        code, out, err = self.run_cli(
            "artifact", "--target", TARGET,
            "--path", "artifacts/lessons/db/verified one.html",
            "--source", "POSTGRES-TUTORIAL",
            "--test-evidence-file", result_one["evidence_path"],
            "--json", "--request-id", "attach-cli-one",
        )
        self.assertEqual(code, 0, err)
        attached = json.loads(out)
        self.assertTrue(attached["ok"])
        self.assertEqual(attached["kind"], "artifact")
        self.assertEqual(
            attached["result"]["content_id"],
            "artifact:artifacts/lessons/db/verified one.html",
        )
        self.assertTrue(attached["postconditions"]["artifact_file_exists"])
        stored = StudyStore(self.root).get_content_item("artifact:artifacts/lessons/db/verified one.html")
        self.assertEqual(stored["data"]["test_evidence"]["status"], "passed")
        self.assertEqual(stored["data"]["test_evidence"]["evidence_path"], result_one["evidence_path"])

        artifact_two = self.write_simple_lesson(
            relative="artifacts/lessons/db/verified two.html",
            body="<!doctype html><html><body><h1>Verified Two</h1></body></html>",
        )
        evidence_two = self.root / "artifacts/lessons/db/verified two.evidence.json"
        result_two = vl.verify_lesson(
            artifact_two,
            expect_selectors=["h1"],
            expect_texts=["Verified Two"],
            evidence_out=evidence_two,
            tester="fake-tester",
            project_root=self.root,
            attach_target=TARGET,
            attach_sources=["POSTGRES-TUTORIAL"],
            attach_request_id="attach-direct-two",
            browser_runner=fake_browser(),
        )
        self.assertEqual(result_two["status"], "passed", result_two["errors"])
        self.assertTrue(result_two["attach"]["ok"])
        self.assertEqual(
            result_two["attach"]["content_id"],
            "artifact:artifacts/lessons/db/verified two.html",
        )
        self.assertTrue(result_two["attach"]["transaction_id"].startswith("txn-"))
        self.assertTrue(result_two["attach"]["postconditions"]["content_item_exists"])
        replay = vl.verify_lesson(
            artifact_two,
            expect_selectors=["h1"],
            expect_texts=["Verified Two"],
            evidence_out=evidence_two,
            tester="fake-tester",
            project_root=self.root,
            attach_target=TARGET,
            attach_sources=["POSTGRES-TUTORIAL"],
            attach_request_id="attach-direct-two",
            browser_runner=fake_browser(),
        )
        self.assertEqual(replay["status"], "passed", replay["errors"])
        self.assertTrue(replay["attach"]["ok"])
        self.assertTrue(replay["attach"]["replayed"])
        self.assertEqual(
            replay["attach"]["transaction_id"], result_two["attach"]["transaction_id"]
        )

        study = Study(self.root)
        pending = study.verify_session()
        checks = {item["id"]: item for item in pending["automated_checks"]}
        self.assertTrue(checks["artifact_test_evidence"]["passed"], checks["artifact_test_evidence"])
        self.assertTrue(pending["automated_passed"], pending["automated_checks"])
        session = study.current_session()
        verified = study.verify_session(reviewer_result=review_result(session))
        self.assertTrue(verified["verified"])
        self.assertEqual(verified["status"], "verified")
        self.assertEqual(
            {item["status"] for item in study.content_list(content_type="artifact")},
            {"approved"},
        )
        finished = study.finish("Verified lesson artifacts")
        self.assertEqual(finished["status"], "finished")

    def test_failed_verifier_evidence_and_skipped_attach_fail_verify_session(self):
        self.start_learn()
        bad = self.root / "artifacts/lessons/db/bad lesson.html"
        bad.parent.mkdir(parents=True, exist_ok=True)
        bad.write_text(
            "<!doctype html><html><body><h1>Bad</h1><script src='missing.js'></script></body></html>",
            encoding="utf-8",
        )
        evidence = self.root / "artifacts/lessons/db/bad.evidence.json"
        failed = vl.verify_lesson(
            bad,
            evidence_out=evidence,
            tester="fake-tester",
            project_root=self.root,
            attach_target=TARGET,
            attach_sources=["POSTGRES-TUTORIAL"],
            browser_runner=fake_browser(),
        )
        self.assertEqual(failed["status"], "failed")
        self.assertNotEqual(failed["exit_code"], 0)
        self.assertTrue(failed["attach"]["skipped"])
        self.assertFalse(failed["attach"]["ok"])
        self.assertIsNone(
            StudyStore(self.root).get_content_item("artifact:artifacts/lessons/db/bad lesson.html")
        )

        code, out, err = self.run_cli(
            "artifact", "--target", TARGET,
            "--path", "artifacts/lessons/db/bad lesson.html",
            "--source", "POSTGRES-TUTORIAL",
            "--test-evidence-file", failed["evidence_path"],
            "--json",
        )
        self.assertEqual(code, 0, err)
        attached = json.loads(out)
        self.assertEqual(
            attached["result"]["content_id"],
            "artifact:artifacts/lessons/db/bad lesson.html",
        )
        # A missing-evidence artifact also fails the automated check.
        no_evidence = self.write_simple_lesson(relative="artifacts/lessons/db/no evidence.html")
        no_evidence_content = self.study.artifact(
            TARGET, "artifacts/lessons/db/no evidence.html", False,
            sources=["POSTGRES-TUTORIAL"],
        )
        self.assertIsNone(no_evidence_content["test_evidence"])
        pending = Study(self.root).verify_session()
        self.assertFalse(pending["automated_passed"])
        checks = {item["id"]: item for item in pending["automated_checks"]}
        self.assertFalse(checks["artifact_test_evidence"]["passed"])
        details = "\n".join(checks["artifact_test_evidence"]["details"])
        self.assertIn("artifact:artifacts/lessons/db/bad lesson.html", details)
        self.assertIn("not 'passed'", details)
        self.assertIn("artifact:artifacts/lessons/db/no evidence.html", details)
        self.assertIn("missing", details)

    def test_docs_and_skills_use_verify_lesson_and_shell_failure_propagation(self):
        for relative in (
            "AGENTS.md", "README.md", "STORAGE.md", "COMPATIBILITY.md",
            "GUIDE.md", "RULEBOOK.md", "workflows/session-protocol.md",
            "workflows/reviewer-contract.md",
            ".agents/skills/visualize/SKILL.md", ".agents/skills/learn/SKILL.md",
        ):
            text = (PROJECT / relative).read_text(encoding="utf-8")
            self.assertIn("verify_lesson.py", text, relative)
        for relative in (
            "AGENTS.md", "README.md", "STORAGE.md", "COMPATIBILITY.md",
            "RULEBOOK.md", "workflows/session-protocol.md",
            ".agents/skills/visualize/SKILL.md",
        ):
            text = (PROJECT / relative).read_text(encoding="utf-8")
            self.assertIn("set -euo pipefail", text, relative)
        visualize = (PROJECT / ".agents/skills/visualize/SKILL.md").read_text(encoding="utf-8")
        for token in ("--evidence-out", "--test-evidence-file", "--attach-target", "--json"):
            self.assertIn(token, visualize)
        contract = (PROJECT / "workflows/reviewer-contract.md").read_text(encoding="utf-8")
        for token in ("schema_version", "exit_code", "tested_at", "evidence_path", "verify_lesson.py"):
            self.assertIn(token, contract)
        script = PROJECT / "scripts/verify_lesson.py"
        self.assertTrue(script.is_file())
        completed = subprocess.run(
            [sys.executable, str(script), "--help"],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(completed.returncode, 0)
        for flag in (
            "--expect-selector", "--expect-text", "--expect-js", "--screenshot",
            "--dom-output", "--evidence-out", "--browser", "--attach-target", "--json",
        ):
            self.assertIn(flag, completed.stdout)


if __name__ == "__main__":
    unittest.main()
