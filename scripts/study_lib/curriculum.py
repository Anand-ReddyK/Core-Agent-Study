"""Curriculum validation, progress synchronization, and target checks."""

from __future__ import annotations

from collections import Counter

from .common import blank_progress, load_json


class CurriculumMixin:
    def validate(self) -> list[str]:
        errors = []
        sources = self.source_ids()
        ids = []
        for subject in self.curriculum.get("subjects", []):
            ids.append(subject["id"])
            for topic in subject.get("topics", []):
                ids.append(topic["id"])
                for subtopic in topic.get("subtopics", []):
                    ids.append(subtopic["id"])
                    if subtopic.get("tier") not in {"core", "prepared", "expert"}:
                        errors.append(f"{subtopic['id']}: invalid tier")
                    if subtopic.get("safe_practical") and subtopic.get("tier") != "core":
                        errors.append(f"{subtopic['id']}: safe_practical must be core")
                    for source in subtopic.get("source_ids", []):
                        if source not in sources:
                            errors.append(f"{subtopic['id']}: unknown source {source}")
                    for prerequisite in subtopic.get("prerequisites", []):
                        if prerequisite not in self.index:
                            errors.append(f"{subtopic['id']}: unknown prerequisite {prerequisite}")
                        if prerequisite == subtopic["id"]:
                            errors.append(f"{subtopic['id']}: self prerequisite")
        duplicates = [item for item, count in Counter(ids).items() if count > 1]
        errors.extend(f"duplicate ID: {item}" for item in duplicates)

        visiting, visited = set(), set()

        def visit(node: str) -> None:
            if node in visiting:
                errors.append(f"prerequisite cycle includes {node}")
                return
            if node in visited or node not in self.index:
                return
            visiting.add(node)
            for prerequisite in self.index[node][2].get("prerequisites", []):
                visit(prerequisite)
            visiting.remove(node)
            visited.add(node)

        for node in self.index:
            visit(node)
        for node, entry in self.progress["subtopics"].items():
            if node not in self.index and not entry.get("archived"):
                errors.append(f"progress references missing curriculum node {node}; archive it first")
            score = entry.get("mastery", 0)
            if not 0 <= score <= 4:
                errors.append(f"{node}: mastery outside 0–4")
        active = load_json(self.current_path, {"active": None}).get("active")
        if active and not (self.root / active["path"]).exists():
            errors.append("current session file is missing")
        errors.extend(self.validate_glossaries())
        return errors

    def sync(self) -> tuple[int, int]:
        added = 0
        for node, (_, _, subtopic) in self.index.items():
            if node not in self.progress["subtopics"]:
                self.progress["subtopics"][node] = blank_progress()
                added += 1
            self.progress["subtopics"][node]["archived"] = False
        archived = 0
        for node, entry in self.progress["subtopics"].items():
            if node not in self.index and not entry.get("archived"):
                entry["archived"] = True
                archived += 1
        for subject in self.curriculum["subjects"]:
            gates = self.progress["milestones"].setdefault(subject["id"], {})
            for milestone in ("interview-ready", "prepared"):
                gates.setdefault(milestone, {"passed": False, "attempts": []})
        self.save_progress()
        self.generate_dashboard()
        self.generate_flashcards_data()
        return added, archived

    def require_targets(self, targets: list[str]) -> None:
        if not targets:
            raise ValueError("at least one subtopic target is required")
        unknown = [target for target in targets if target not in self.index]
        if unknown:
            raise ValueError(f"unknown subtopic(s): {', '.join(unknown)}")
