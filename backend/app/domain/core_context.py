"""Deterministic minimal core context slices for the Frozen Session Prefix (#93).

Only explicit IDs, relationships, and lexical keys are used; no embeddings or vector retrieval.
Bulky on-demand material (session summaries, anchors, cards, excerpts, Lesson Pages, artifacts)
is intentionally loaded by the Resource Agent later instead of this module.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import re
import sqlite3
from typing import Any

from app.db import load_json
from app.domain.knowledge_packs import get_pack_detail
from app.domain.learning_records import list_learning_records
from app.domain.mission import normalize_goal
from app.domain.topic_context import format_glossary_prompt_line, load_subject_glossary_terms


def _format_outcome_statements(outcomes: Any) -> list[str]:
    if isinstance(outcomes, dict):
        statements: list[str] = []
        for key, value in outcomes.items():
            identifier = str(key).strip()
            statement = str(value).strip() if value is not None else ""
            if identifier and statement:
                statements.append(f"- {identifier}: {statement}")
            elif statement:
                statements.append(f"- {statement}")
            elif identifier:
                statements.append(f"- {identifier}")
        return statements
    if isinstance(outcomes, list):
        return [f"- {str(item).strip()}" for item in outcomes if str(item).strip()]
    if isinstance(outcomes, str) and outcomes.strip():
        return [f"- {outcomes.strip()}"]
    return []


def _collapse_line(value: Any, *, limit: int = 240) -> str:
    text = " ".join(str(value or "").split())
    if len(text) > limit:
        return text[: limit - 1].rstrip() + "…"
    return text


def _compact_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


@dataclass(frozen=True)
class TargetCoreSlice:
    subtopic: dict[str, Any]
    prerequisites: list[dict[str, Any]]
    knowledge_pack: dict[str, Any] | None
    note: dict[str, Any] | None

    def outcome_keys(self) -> list[str]:
        outcomes = self.subtopic.get("outcomes")
        if isinstance(outcomes, dict):
            return [
                str(key).strip()
                for key, value in outcomes.items()
                if isinstance(key, str) and key.strip() and value is not None
            ]
        return []


@dataclass(frozen=True)
class CoreContextSlices:
    subject: dict[str, Any]
    targets: list[TargetCoreSlice]
    glossary_terms: list[dict[str, Any]]
    resources: list[dict[str, Any]]
    resource_gaps: list[dict[str, Any]]
    learning_records: list[dict[str, Any]]

    def target_ids(self) -> list[str]:
        return [str(target.subtopic["id"]) for target in self.targets]

    def outcome_keys(self) -> list[str]:
        keys: list[str] = []
        for target in self.targets:
            for key in target.outcome_keys():
                if key not in keys:
                    keys.append(key)
        return keys

    def to_prompt_text(self) -> str:
        lines: list[str] = []
        subject = self.subject
        lines.append(f"### Subject: {subject['title']} ({subject['id']})")
        if subject.get("description"):
            lines.append(str(subject["description"]))
        if subject.get("cadence"):
            lines.append(f"Cadence: {_compact_json(subject['cadence'])}")
        if subject.get("milestones"):
            lines.append(f"Milestones: {_compact_json(subject['milestones'])}")

        for target in self.targets:
            subtopic = target.subtopic
            lines.append("")
            lines.append(f"### Target Subtopic: {subtopic['title']} ({subtopic['id']})")
            lines.append(f"Topic: {subtopic['topic_title']} ({subtopic['topic_id']})")
            if subtopic.get("description"):
                lines.append(str(subtopic["description"]))
            outcome_lines = _format_outcome_statements(subtopic.get("outcomes"))
            if outcome_lines:
                lines.append("#### Intended Outcomes")
                lines.extend(outcome_lines)
            if target.prerequisites:
                lines.append("#### Prerequisites")
                for prereq in target.prerequisites:
                    mastery = prereq.get("mastery")
                    mastery_text = (
                        f"mastery={mastery:.2f}"
                        if isinstance(mastery, (int, float))
                        else "mastery=unassessed"
                    )
                    lines.append(
                        f"- {prereq['title']} ({prereq['id']}): {mastery_text}"
                    )
            pack = target.knowledge_pack
            if pack is not None:
                lines.append(
                    f"#### Active Knowledge Pack: {pack['pack_id']} "
                    f"(rev {pack['revision']}, status={pack['status']}, ready={pack['ready']})"
                )
                if pack.get("title"):
                    lines.append(f"Pack title: {pack['title']}")
                if pack.get("stale"):
                    lines.append(
                        f"STALE KNOWLEDGE PACK: expired after {pack.get('valid_until') or 'its valid_until date'}; "
                        "treat its claims as potentially outdated and recommend Research to refresh it."
                    )
                if pack.get("version_scope"):
                    lines.append(f"Version scope: {pack['version_scope']}")
                if pack.get("valid_until"):
                    lines.append(f"Valid until: {pack['valid_until']}")
                pack_outcomes = _format_outcome_statements(pack.get("outcomes"))
                if pack_outcomes:
                    lines.append("Pack outcomes:")
                    lines.extend(pack_outcomes)
                if pack.get("sources"):
                    lines.append(
                        "Sources: " + ", ".join(str(source) for source in pack["sources"])
                    )
                claims = pack.get("claims") or []
                if claims:
                    lines.append("Claims:")
                    for claim in claims:
                        if not isinstance(claim, dict):
                            continue
                        header = (
                            f"- [{claim.get('claim_id', '')}] "
                            f"({claim.get('claim_type') or 'claim'}) "
                            f"{claim.get('statement', '')}"
                        )
                        lines.append(header)
                        claim_sources = claim.get("source_ids") or []
                        if claim_sources:
                            lines.append(
                                "  source_ids: "
                                + ", ".join(str(item) for item in claim_sources)
                            )
                        if claim.get("scope"):
                            lines.append(f"  scope: {_compact_json(claim['scope'])}")
                        locators = claim.get("locators") or []
                        if locators:
                            lines.append(f"  locators: {_compact_json(locators)}")
                pack_misconceptions = pack.get("misconceptions") or []
                if pack_misconceptions:
                    lines.append("Pack misconceptions:")
                    for item in pack_misconceptions:
                        if not isinstance(item, dict):
                            continue
                        source_ids = item.get("source_ids") or []
                        source_suffix = (
                            f" [sources: {', '.join(str(s) for s in source_ids)}]"
                            if source_ids
                            else ""
                        )
                        lines.append(
                            f"- Myth: {item.get('misconception', '')} -> "
                            f"Correction: {item.get('correction', '')}{source_suffix}"
                        )
            if target.note is not None:
                lines.append("#### Current Agent Notes")
                lines.append(f"Title: {target.note.get('title') or '(untitled)'}")
                if target.note.get("content_markdown"):
                    lines.append(str(target.note["content_markdown"]))

        if self.glossary_terms:
            lines.append("")
            lines.append("### Relevant Glossary")
            for term in self.glossary_terms:
                lines.append(format_glossary_prompt_line(term))

        if self.resources:
            lines.append("")
            lines.append("### Resource Index")
            for resource in self.resources:
                annotation = _collapse_line(resource.get("annotation"))
                lines.append(
                    f"- {resource.get('source_title') or resource.get('source_id')} "
                    f"[{resource.get('kind', 'knowledge')}] — {annotation} "
                    f"(resource={resource['id']}; source={resource['source_id']})"
                )

        if self.resource_gaps:
            lines.append("")
            lines.append("### Resource Gap Markers")
            for gap in self.resource_gaps:
                status = str(gap.get("status") or "open")
                suffix = (
                    f" (resolved by {gap['resolving_resource_id']})"
                    if status == "covered" and gap.get("resolving_resource_id")
                    else ""
                )
                lines.append(f"- [{status}] {gap.get('title', '')}{suffix}")

        if self.learning_records:
            lines.append("")
            lines.append("### Relevant Learning Records")
            for record in self.learning_records:
                lines.append(
                    f"- [{record.get('display_id') or record.get('id')}] "
                    f"{record.get('title', '')} "
                    f"({record.get('record_type', 'understanding')}; {record.get('source', 'agent')}): "
                    f"What learned: {record.get('what_learned', '')} | "
                    f"Teaching implication: {record.get('teaching_implication', '')}"
                )

        return "\n".join(lines)


def _load_prerequisite_ids(con: sqlite3.Connection, subject_id: str) -> dict[str, list[str]]:
    rows = con.execute(
        """
        SELECT sp.subtopic_id, sp.prerequisite_id
        FROM subtopic_prerequisites sp
        JOIN subtopics st ON st.id = sp.subtopic_id AND st.subject_id = ?
        JOIN subtopics pt ON pt.id = sp.prerequisite_id AND pt.subject_id = ?
        ORDER BY sp.subtopic_id ASC, sp.position ASC, sp.prerequisite_id ASC
        """,
        (subject_id, subject_id),
    ).fetchall()
    mapping: dict[str, list[str]] = {}
    for row in rows:
        mapping.setdefault(str(row["subtopic_id"]), []).append(str(row["prerequisite_id"]))
    return mapping


def _prerequisite_closure(target_ids: list[str], edges: dict[str, list[str]]) -> set[str]:
    closure: set[str] = set()
    stack = list(target_ids)
    while stack:
        current = stack.pop()
        for prereq in edges.get(current, []):
            if prereq in closure:
                continue
            closure.add(prereq)
            stack.append(prereq)
    return closure


def _load_target(
    con: sqlite3.Connection,
    subject_id: str,
    subtopic_id: str,
    *,
    prereq_ids: list[str],
) -> TargetCoreSlice | None:
    row = con.execute(
        """
        SELECT s.id, s.topic_id, t.title AS topic_title, s.title, s.description,
               s.tier, s.outcomes_json
        FROM subtopics s
        JOIN topics t ON t.id = s.topic_id
        WHERE s.id = ? AND s.subject_id = ?
        """,
        (subtopic_id, subject_id),
    ).fetchone()
    if row is None:
        return None
    subtopic = {
        "id": str(row["id"]),
        "topic_id": str(row["topic_id"]),
        "topic_title": str(row["topic_title"]),
        "title": str(row["title"]),
        "description": str(row["description"] or ""),
        "tier": str(row["tier"]),
        "outcomes": load_json(row["outcomes_json"], {}),
    }
    prerequisites: list[dict[str, Any]] = []
    lookup_ids = prereq_ids
    if lookup_ids:
        placeholders = ",".join("?" for _ in lookup_ids)
        prereq_rows = {
            str(pr["id"]): pr
            for pr in con.execute(
                f"""
                SELECT s.id, s.title, p.mastery
                FROM subtopics s
                LEFT JOIN progress_subtopics p ON p.subtopic_id = s.id AND p.subject_id = ?
                WHERE s.subject_id = ? AND s.id IN ({placeholders})
                """,
                (subject_id, subject_id, *lookup_ids),
            ).fetchall()
        }
        for prereq_id in lookup_ids:
            pr = prereq_rows.get(prereq_id)
            if pr is None:
                continue
            prerequisites.append(
                {
                    "id": str(pr["id"]),
                    "title": str(pr["title"]),
                    "mastery": float(pr["mastery"]) if pr["mastery"] is not None else None,
                }
            )
    raw_pack = get_pack_detail(con, subject_id, subtopic_id)
    knowledge_pack: dict[str, Any] | None = None
    if raw_pack is not None:
        pack_body = raw_pack.get("pack") if isinstance(raw_pack.get("pack"), dict) else {}
        status = str(raw_pack.get("status") or "draft")
        knowledge_pack = {
            "pack_id": raw_pack["pack_id"],
            "revision": raw_pack["revision"],
            "revision_id": raw_pack["revision_id"],
            "status": status,
            "stale": bool(raw_pack.get("stale")) or status == "stale",
            "valid_until": raw_pack["valid_until"],
            "ready": status == "active" and raw_pack.get("active_revision") is not None,
            "title": str(pack_body.get("title") or subtopic["title"]),
            "version_scope": str(pack_body.get("version_scope") or ""),
            "outcomes": pack_body.get("outcomes") if isinstance(pack_body.get("outcomes"), dict) else {},
            "sources": pack_body.get("sources") if isinstance(pack_body.get("sources"), list) else [],
            "misconceptions": (
                pack_body.get("misconceptions")
                if isinstance(pack_body.get("misconceptions"), list)
                else []
            ),
            "claims": raw_pack.get("claims") or [],
        }
    note_row = con.execute(
        """
        SELECT id, subject_id, subtopic_id, title, content_markdown, source_path,
               created_at, updated_at
        FROM notes
        WHERE subject_id = ? AND subtopic_id = ?
        """,
        (subject_id, subtopic_id),
    ).fetchone()
    note = (
        {
            "id": str(note_row["id"]),
            "title": str(note_row["title"] or ""),
            "content_markdown": str(note_row["content_markdown"] or ""),
        }
        if note_row is not None
        else None
    )
    return TargetCoreSlice(
        subtopic=subtopic,
        prerequisites=prerequisites,
        knowledge_pack=knowledge_pack,
        note=note,
    )


def _contains_phrase(corpus: str, phrase: str) -> bool:
    normalized = " ".join(str(phrase or "").casefold().split())
    if len(normalized) < 3:
        return False
    pattern = rf"(?<![a-z0-9]){re.escape(normalized)}(?![a-z0-9])"
    return re.search(pattern, corpus) is not None


def _filter_relevant_glossary(
    terms: list[dict[str, Any]],
    *,
    relevant_subtopic_ids: set[str],
    lexical_corpus: str,
    relevant_source_ids: set[str],
) -> list[dict[str, Any]]:
    relevant: list[dict[str, Any]] = []
    for term in terms:
        explicit = bool(
            set(str(item) for item in (term.get("used_in") or [])) & relevant_subtopic_ids
            or (
                term.get("introduced_subtopic_id") is not None
                and str(term.get("introduced_subtopic_id")) in relevant_subtopic_ids
            )
            or (
                set(str(item) for item in (term.get("source_ids") or []))
                & relevant_source_ids
            )
        )
        if explicit:
            relevant.append(term)
            continue
        lexical_keys = [str(term.get("term") or "")]
        lexical_keys.extend(str(alias) for alias in (term.get("aliases") or []))
        if any(_contains_phrase(lexical_corpus, key) for key in lexical_keys):
            relevant.append(term)
    return relevant


def load_core_context_slices(
    con: sqlite3.Connection,
    subject_id: str,
    target_ids: list[str],
) -> CoreContextSlices:
    subject_row = con.execute(
        "SELECT id, title, description, goal_json, cadence_json, milestones_json FROM subjects WHERE id = ?",
        (subject_id,),
    ).fetchone()
    if subject_row is None:
        from app.errors import ApiProblem

        raise ApiProblem(404, "SUBJECT_NOT_FOUND", f"Subject '{subject_id}' not found.")
    subject = {
        "id": str(subject_row["id"]),
        "title": str(subject_row["title"]),
        "description": str(subject_row["description"] or ""),
        "goal": normalize_goal(load_json(subject_row["goal_json"], {})),
        "cadence": load_json(subject_row["cadence_json"], {}),
        "milestones": load_json(subject_row["milestones_json"], []),
    }

    unique_targets: list[str] = []
    for target_id in target_ids:
        cleaned = str(target_id).strip()
        if cleaned and cleaned not in unique_targets:
            unique_targets.append(cleaned)
    edges = _load_prerequisite_ids(con, subject_id)
    prerequisite_closure = _prerequisite_closure(unique_targets, edges)
    targets: list[TargetCoreSlice] = []
    for target_id in unique_targets:
        target = _load_target(
            con,
            subject_id,
            target_id,
            prereq_ids=edges.get(target_id, []),
        )
        if target is not None:
            targets.append(target)
    effective_target_ids = [str(target.subtopic["id"]) for target in targets]

    relevant_subtopic_ids = set(effective_target_ids) | prerequisite_closure
    relevant_source_ids: set[str] = set()
    corpus_parts: list[str] = []
    for target in targets:
        subtopic = target.subtopic
        corpus_parts.extend(
            [
                str(subtopic.get("id") or ""),
                str(subtopic.get("title") or ""),
                str(subtopic.get("description") or ""),
            ]
        )
        for prereq in target.prerequisites:
            corpus_parts.extend([str(prereq.get("id") or ""), str(prereq.get("title") or "")])
        outcomes = subtopic.get("outcomes")
        if isinstance(outcomes, dict):
            corpus_parts.extend(str(value) for value in outcomes.values() if value is not None)
        pack = target.knowledge_pack
        if pack is not None:
            relevant_source_ids.update(str(item) for item in (pack.get("sources") or []))
            for claim in pack.get("claims") or []:
                if isinstance(claim, dict):
                    relevant_source_ids.update(
                        str(item) for item in (claim.get("source_ids") or [])
                    )
                    corpus_parts.append(str(claim.get("statement") or ""))
            for item in pack.get("misconceptions") or []:
                if isinstance(item, dict):
                    relevant_source_ids.update(
                        str(source) for source in (item.get("source_ids") or [])
                    )
                    corpus_parts.extend(
                        [
                            str(item.get("misconception") or ""),
                            str(item.get("correction") or ""),
                        ]
                    )
        if target.note is not None:
            corpus_parts.extend(
                [str(target.note.get("title") or ""), str(target.note.get("content_markdown") or "")]
            )
    lexical_corpus = " ".join(part for part in corpus_parts if part).casefold()
    all_terms = load_subject_glossary_terms(con, subject_id)
    glossary_terms = _filter_relevant_glossary(
        all_terms,
        relevant_subtopic_ids=relevant_subtopic_ids,
        lexical_corpus=lexical_corpus,
        relevant_source_ids=relevant_source_ids,
    )

    resource_rows = con.execute(
        """
        SELECT r.id, r.source_id, r.kind, r.annotation, s.title AS source_title
        FROM resources r
        LEFT JOIN sources s ON s.id = r.source_id
        WHERE r.subject_id = ? AND r.archived = 0
        ORDER BY r.order_index ASC, r.created_at ASC, r.id ASC
        """,
        (subject_id,),
    ).fetchall()
    resources = [
        {
            "id": str(row["id"]),
            "source_id": str(row["source_id"]),
            "kind": str(row["kind"]),
            "annotation": str(row["annotation"] or ""),
            "source_title": str(row["source_title"] or ""),
        }
        for row in resource_rows
    ]
    gap_rows = con.execute(
        """
        SELECT id, title, status, resolving_resource_id
        FROM resource_gaps
        WHERE subject_id = ?
        ORDER BY order_index ASC, created_at ASC, id ASC
        """,
        (subject_id,),
    ).fetchall()
    resource_gaps = [
        {
            "id": str(row["id"]),
            "title": str(row["title"]),
            "status": str(row["status"]),
            "resolving_resource_id": (
                str(row["resolving_resource_id"])
                if row["resolving_resource_id"] is not None
                else None
            ),
        }
        for row in gap_rows
    ]

    target_outcomes = set()
    for target in targets:
        target_outcomes.update(target.outcome_keys())
    all_records = list_learning_records(con, subject_id)
    learning_records: list[dict[str, Any]] = []
    for record in all_records:
        if str(record.get("status") or "active") != "active":
            continue
        record_subtopics = set(str(item) for item in (record.get("subtopic_ids") or []))
        record_outcomes = set(str(item) for item in (record.get("outcome_ids") or []))
        matches_target = bool(record_subtopics & set(effective_target_ids))
        matches_outcome = bool(record_outcomes & target_outcomes)
        is_general = not record_subtopics and not record_outcomes
        if matches_target or matches_outcome or is_general:
            learning_records.append(record)

    return CoreContextSlices(
        subject=subject,
        targets=targets,
        glossary_terms=glossary_terms,
        resources=resources,
        resource_gaps=resource_gaps,
        learning_records=learning_records,
    )
