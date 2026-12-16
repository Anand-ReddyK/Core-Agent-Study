"""Study class assembling storage, curriculum, recorder, assessment, dashboard, and glossary logic."""

from __future__ import annotations

from pathlib import Path

from .assessment import AssessmentMixin
from .common import ROOT, load_json
from .curriculum import CurriculumMixin
from .dashboard import DashboardMixin
from .glossary import GlossaryMixin
from .glossary_render import GlossaryRenderMixin
from .recorder import RecorderMixin
from .storage import StorageMixin


class Study(
    StorageMixin,
    CurriculumMixin,
    RecorderMixin,
    AssessmentMixin,
    DashboardMixin,
    GlossaryMixin,
    GlossaryRenderMixin,
):
    def __init__(self, root: Path = ROOT):
        self.root = Path(root)
        self.curriculum = load_json(self.root / "curriculum.json")
        self.policy = load_json(self.root / "policy.json")
        self.progress = load_json(self.root / "state/progress.json", {"subtopics": {}, "milestones": {}})
        self.progress.setdefault("subtopics", {})
        self.progress.setdefault("milestones", {})
        self.cards = load_json(self.root / "state/flashcards.json", {"cards": []})
        self.cards.setdefault("cards", [])
        self.index = {}
        self.order = {}
        position = 0
        for subject in sorted(self.curriculum["subjects"], key=lambda item: item["order"]):
            for topic in sorted(subject["topics"], key=lambda item: item["order"]):
                for subtopic in topic["subtopics"]:
                    self.index[subtopic["id"]] = (subject, topic, subtopic)
                    self.order[subtopic["id"]] = position
                    position += 1
