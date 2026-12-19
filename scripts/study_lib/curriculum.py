"""Curriculum validation, progress synchronization, and target checks."""

from __future__ import annotations

from collections import Counter

from .common import blank_progress, iso, load_json, now_utc
from .pacing import validate_policy_pacing
from .store import data_checksum


class CurriculumMixin:
    def validate(self) -> list[str]:
        if self._active_tx is None:
            self._refresh_state_from_store()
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
        active = self.current_session_pointer().get("active")
        if active:
            session = self.store.get_session(active.get("id"))
            if session is None:
                errors.append("current session record is missing from state/study.db")
            elif session.get("path") != active.get("path"):
                errors.append("current session pointer path does not match the stored session")
        errors.extend(self.store.integrity_check())
        errors.extend(self.validate_glossaries())
        errors.extend(self.validate_preflights())
        errors.extend(self.validate_evidence())
        errors.extend(self.validate_verification())
        errors.extend(self.validate_sources())
        errors.extend(self.validate_knowledge_packs())
        errors.extend(validate_policy_pacing(self.policy))
        if hasattr(self, "validate_health"):
            errors.extend(self.validate_health())
        return errors

    def _import_changed_config(self) -> list[str]:
        changed = []
        for name, filename in (("curriculum", "curriculum.json"), ("policy", "policy.json")):
            path = self.root / filename
            if not path.exists():
                continue
            data = load_json(path)
            record = self._active_tx.get_document_record(name)
            checksum = data_checksum(data)
            if record is None or record.get("checksum") != checksum:
                self._active_tx.save_document(
                    name, data, kind="configuration", source_path=filename,
                    preserve_imported=True, checksum=checksum,
                )
                changed.append(name)
        if changed:
            self.curriculum = self._active_tx.get_document("curriculum")
            self.policy = self._active_tx.get_document("policy") or {}
            self._rebuild_index()
            self.log_activity(
                None, "config_import",
                f"Imported configuration: {', '.join(changed)}",
                [], {"documents": changed},
            )
        return changed

    def sync(self, request_id: str | None = None) -> tuple[int, int]:
        def operation():
            self._import_changed_config()
            added = 0
            for node in self.index:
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
            if hasattr(self, "_invalidate_knowledge_packs_after_sync"):
                self._invalidate_knowledge_packs_after_sync()
            return (added, archived)

        result = self._mutate("sync", operation, request_id=request_id)
        if isinstance(result, list):
            return tuple(result)
        return result

    def require_targets(self, targets: list[str]) -> None:
        if not targets:
            raise ValueError("at least one subtopic target is required")
        unknown = [target for target in targets if target not in self.index]
        if unknown:
            raise ValueError(f"unknown subtopic(s): {', '.join(unknown)}")
