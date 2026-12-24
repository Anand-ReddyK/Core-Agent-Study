"""Study class assembling storage, curriculum, recorder, assessment, dashboard, and glossary logic."""

from __future__ import annotations

from pathlib import Path

from .assessment import AssessmentMixin
from .common import ROOT, load_json
from .curriculum import CurriculumMixin
from .dashboard import DashboardMixin
from .glossary import GlossaryMixin
from .glossary_render import GlossaryRenderMixin
from .health import HealthMixin
from .knowledge_packs import KnowledgePackMixin
from .pacing import PacingMixin
from .preflight import PreflightMixin
from .readiness import ReadinessMixin
from .recorder import RecorderMixin
from .sources import SourceMixin
from .storage import StorageMixin
from .verification import VerificationMixin


class Study(
    ReadinessMixin,
    KnowledgePackMixin,
    PacingMixin,
    SourceMixin,
    StorageMixin,
    VerificationMixin,
    CurriculumMixin,
    PreflightMixin,
    RecorderMixin,
    AssessmentMixin,
    DashboardMixin,
    GlossaryMixin,
    GlossaryRenderMixin,
    HealthMixin,
):
    def __init__(self, root: Path = ROOT):
        self.root = Path(root)
        self._init_storage()
        self._load_config()
        if getattr(self.store, "glossary_reconcile_applied", False) or 9 in (
            getattr(self.store, "applied_migrations", []) or []
        ):
            # Schema-v8 glossary reconciliation and/or schema-v9 project-health
            # backfill ran during migration; refresh derived views from the
            # reconciled canonical DB.
            self._refresh_derived()

    def _load_config(self) -> None:
        curriculum = self.store.get_document("curriculum")
        policy = self.store.get_document("policy")
        if curriculum is None and (self.root / "curriculum.json").exists():
            curriculum = load_json(self.root / "curriculum.json")
            self.store.save_document("curriculum", curriculum, source_path="curriculum.json")
        if policy is None and (self.root / "policy.json").exists():
            policy = load_json(self.root / "policy.json")
            self.store.save_document("policy", policy, source_path="policy.json")
        if curriculum is None:
            raise ValueError("curriculum is missing from state/study.db and curriculum.json")
        self.curriculum = curriculum
        self.policy = policy or {}
        self._rebuild_index()

    def _rebuild_index(self) -> None:
        self.index = {}
        self.order = {}
        position = 0
        for subject in sorted(self.curriculum["subjects"], key=lambda item: item["order"]):
            for topic in sorted(subject["topics"], key=lambda item: item["order"]):
                for subtopic in topic["subtopics"]:
                    self.index[subtopic["id"]] = (subject, topic, subtopic)
                    self.order[subtopic["id"]] = position
                    position += 1
