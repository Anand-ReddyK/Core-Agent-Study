import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class ProjectStructureTests(unittest.TestCase):
    def test_model_invocable_skills_and_claude_adapters(self):
        expected = {"coach", "learn", "interview", "revise", "visualize", "syllabus"}
        for name in expected:
            canonical = ROOT / ".agents/skills" / name / "SKILL.md"
            text = canonical.read_text(encoding="utf-8")
            self.assertRegex(text, rf"\A---\n.*name: {re.escape(name)}\n", re.S)
            self.assertIn("description:", text.split("---", 2)[1])
            self.assertNotIn("disable-model-invocation: true", text.split("---", 2)[1])
            adapter = ROOT / ".claude/skills" / name / "SKILL.md"
            self.assertTrue(adapter.exists())
            self.assertIn(f".agents/skills/{name}/SKILL.md", adapter.read_text(encoding="utf-8"))

    def test_visual_manifest_references_and_fit_boundaries(self):
        manifest = json.loads((ROOT / "artifacts/library/manifest.json").read_text(encoding="utf-8"))
        for pattern in manifest["patterns"]:
            self.assertTrue((ROOT / pattern["path"]).exists(), pattern["id"])
            self.assertTrue(pattern["good_for"], pattern["id"])
            self.assertTrue(pattern["not_good_for"], pattern["id"])

    def test_dashboard_and_vendored_assets_exist(self):
        for relative in (
            "artifacts/dashboard.html", "artifacts/assets/dashboard.css",
            "artifacts/assets/dashboard.js", "artifacts/dashboard-data.js",
            "artifacts/project-health.html", "artifacts/project-health-data.js",
            "artifacts/assets/project-health.js",
            "artifacts/vendor/mermaid/mermaid.min.js", "artifacts/vendor/mermaid/LICENSE",
            "artifacts/vendor/highlightjs/highlight.min.js", "artifacts/vendor/highlightjs/LICENSE",
        ):
            self.assertTrue((ROOT / relative).is_file(), relative)


if __name__ == "__main__":
    unittest.main()
