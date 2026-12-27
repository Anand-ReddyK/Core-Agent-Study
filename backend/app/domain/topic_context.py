"""Deterministic Topic Context loader backed strictly by SQLite (zero vector/embeddings)."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import sqlite3
from typing import Any

from app.db import load_json, utc_now_iso
from app.domain.knowledge_packs import check_learn_readiness, get_pack_detail
from app.domain.mission import normalize_goal
from app.errors import ApiProblem
from app.runtime.session_summary import row_to_session_summary


def format_glossary_prompt_line(term: dict[str, Any]) -> str:
    """Render one glossary term with its teach-format annotations for prompt slices."""
    parts: list[str] = []
    cluster = str(term.get("cluster") or "").strip()
    if cluster:
        parts.append(f"[cluster: {cluster}]")
    aliases = [str(a).strip() for a in (term.get("aliases") or []) if str(a).strip()]
    if aliases:
        parts.append(f"[aliases: {', '.join(aliases)}]")
    avoid_items: list[str] = []
    for item in term.get("avoid") or []:
        if not isinstance(item, dict):
            continue
        avoid_term = str(item.get("term") or "").strip()
        if not avoid_term:
            continue
        why = str(item.get("why") or "").strip()
        avoid_items.append(f"{avoid_term} ({why})" if why else avoid_term)
    if avoid_items:
        parts.append(f"[avoid: {'; '.join(avoid_items)}]")
    source_ids = [str(s).strip() for s in (term.get("source_ids") or []) if str(s).strip()]
    if source_ids:
        parts.append(f"[sources: {', '.join(source_ids)}]")
    used_in = [str(s).strip() for s in (term.get("used_in") or []) if str(s).strip()]
    if used_in:
        parts.append(f"[used in: {', '.join(used_in)}]")
    ambiguity = str(term.get("ambiguity_note") or "").strip()
    if ambiguity:
        parts.append(f"[ambiguity: {ambiguity}]")
    annotation = f" {' '.join(parts)}" if parts else ""
    return f"- {term.get('term', '')}{annotation}: {term.get('definition', '')}"


def _format_outcome_statements(outcomes: Any) -> list[str]:
    """Render outcomes as readable bullet statements while preserving identifiers."""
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


@dataclass(frozen=True)
class TopicContext:
    """Immutable deterministic study context assembled for a single (subject_id, subtopic_id)."""

    subject: dict[str, Any]
    subtopic: dict[str, Any]
    prerequisites: list[dict[str, Any]]
    knowledge_pack: dict[str, Any] | None
    teaching_anchors: list[dict[str, Any]]
    session_summaries: list[dict[str, Any]]
    note: dict[str, Any] | None
    glossary_terms: list[dict[str, Any]]
    misconceptions: list[dict[str, Any]]
    due_flashcards: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        """Return a fresh JSON-serializable dictionary copy of this Topic Context."""
        return deepcopy(
            {
                "subject": self.subject,
                "subtopic": self.subtopic,
                "prerequisites": self.prerequisites,
                "knowledge_pack": self.knowledge_pack,
                "teaching_anchors": self.teaching_anchors,
                "session_summaries": self.session_summaries,
                "note": self.note,
                "glossary_terms": self.glossary_terms,
                "misconceptions": self.misconceptions,
                "due_flashcards": self.due_flashcards,
            }
        )

    def to_prompt_text(self) -> str:
        """Render a compact deterministic text block for agent system prompts."""
        lines: list[str] = []
        lines.append(f"## Subject: {self.subject['title']} ({self.subject['id']})")
        if self.subject.get("description"):
            lines.append(str(self.subject["description"]))
        if self.subject.get("cadence"):
            lines.append(f"Cadence: {self.subject['cadence']}")
        if self.subject.get("milestones"):
            lines.append(f"Milestones: {self.subject['milestones']}")

        lines.append("")
        lines.append(f"## Subtopic: {self.subtopic['title']} ({self.subtopic['id']})")
        lines.append(f"Topic: {self.subtopic['topic_title']} ({self.subtopic['topic_id']})")
        if self.subtopic.get("description"):
            lines.append(str(self.subtopic["description"]))
        outcome_statements = _format_outcome_statements(self.subtopic.get("outcomes"))
        if outcome_statements:
            lines.append("### Intended Outcomes")
            lines.extend(outcome_statements)

        if self.prerequisites:
            lines.append("")
            lines.append("### Prerequisites")
            for p in self.prerequisites:
                mastery = p.get("mastery")
                snippet = p.get("summary_snippet")
                detail = f"mastery={mastery:.2f}" if isinstance(mastery, (int, float)) else "no mastery yet"
                line = f"- {p['title']} ({p['id']}): {detail}"
                if snippet:
                    line += f" | {snippet}"
                lines.append(line)

        if self.knowledge_pack is not None:
            kp = self.knowledge_pack
            lines.append("")
            lines.append(
                f"### Knowledge Pack: {kp['pack_id']} (rev {kp['revision']}, status={kp['status']}, ready={kp['ready']})"
            )
            if kp.get("stale"):
                lines.append(
                    f"STALE KNOWLEDGE PACK: expired after {kp.get('valid_until') or 'its valid_until date'}; "
                    "treat its claims as potentially outdated and recommend Research to refresh it."
                )
            if kp.get("version_scope"):
                lines.append(f"Version scope: {kp['version_scope']}")
            pack_outcome_statements = _format_outcome_statements(kp.get("outcomes"))
            if pack_outcome_statements:
                lines.append("Pack outcomes:")
                lines.extend(pack_outcome_statements)
            if kp.get("sources"):
                lines.append(f"Sources: {', '.join(str(s) for s in kp['sources'])}")
            for claim in kp.get("claims") or []:
                lines.append(f"- [{claim.get('claim_id', '')}] {claim.get('statement', '')}")
            pack_misc = kp.get("misconceptions") or []
            if pack_misc:
                lines.append("Pack misconceptions:")
                for item in pack_misc:
                    lines.append(
                        f"- Myth: {item.get('misconception', '')} -> Correction: {item.get('correction', '')}"
                    )

        if self.teaching_anchors:
            lines.append("")
            lines.append("### Teaching Anchors (reuse these established mental models)")
            for anchor in self.teaching_anchors:
                lines.append(
                    f"- {anchor['title']} (ID {anchor['id']}, revision {anchor['revision']}): "
                    f"scenario={anchor['scenario']!r}; "
                    f"hook={anchor['explanation_hook']!r}; model={anchor['mental_model']!r}"
                )

        if self.session_summaries:
            lines.append("")
            lines.append("### Recent Session Summaries (newest first)")
            for summary in self.session_summaries:
                lines.append(
                    f"- ({summary['created_at']}) {summary['summary_text']} "
                    f"[covered={summary['covered']}, understood={summary['understood']}, struggled={summary['struggled']}]"
                )

        if self.note is not None:
            lines.append("")
            lines.append(f"### Current Note: {self.note.get('title') or '(untitled)'}")
            if self.note.get("content_markdown"):
                lines.append(str(self.note["content_markdown"]))

        if self.misconceptions:
            lines.append("")
            lines.append("### Open Misconceptions")
            for item in self.misconceptions:
                remediation = f" (remediation: {item['remediation']})" if item.get("remediation") else ""
                lines.append(f"- {item['text']}{remediation}")

        if self.glossary_terms:
            lines.append("")
            lines.append("### Subject Glossary")
            for term in self.glossary_terms:
                lines.append(format_glossary_prompt_line(term))

        if self.due_flashcards:
            lines.append("")
            lines.append("### Flashcards")
            for card in self.due_flashcards:
                lines.append(f"- Q: {card['front']} | A: {card['back']} (due={card.get('due_at')})")

        return "\n".join(lines)


def row_to_anchor(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "subject_id": str(row["subject_id"]),
        "subtopic_id": str(row["subtopic_id"]),
        "session_id": str(row["session_id"]) if row["session_id"] is not None else None,
        "title": str(row["title"]),
        "scenario": str(row["scenario"] or ""),
        "explanation_hook": str(row["explanation_hook"] or ""),
        "mental_model": str(row["mental_model"] or ""),
        "revision": row["revision"],
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
    }


def _load_glossary_terms(
    con: sqlite3.Connection,
    subject_id: str,
    *,
    limit: int,
) -> list[dict[str, Any]]:
    rows = con.execute(
        """
        SELECT id, term_key, term, definition, tier, cluster, ambiguity_note,
               introduced_subtopic_id, introduced_session_id, introduced_timestamp
        FROM glossary_terms
        WHERE subject_id = ? AND archived = 0
        ORDER BY position ASC, id ASC
        LIMIT ?
        """,
        (subject_id, max(0, int(limit))),
    ).fetchall()
    if not rows:
        return []
    term_ids = [int(r["id"]) for r in rows]
    placeholders = ",".join("?" for _ in term_ids)
    aliases_by_term: dict[int, list[str]] = {tid: [] for tid in term_ids}
    for r in con.execute(
        f"SELECT term_id, alias FROM glossary_aliases WHERE term_id IN ({placeholders}) ORDER BY position ASC",
        term_ids,
    ).fetchall():
        aliases_by_term[int(r["term_id"])].append(str(r["alias"]))

    avoid_by_term: dict[int, list[dict[str, str]]] = {tid: [] for tid in term_ids}
    for r in con.execute(
        f"SELECT term_id, term, why FROM glossary_avoid WHERE term_id IN ({placeholders}) ORDER BY position ASC",
        term_ids,
    ).fetchall():
        avoid_by_term[int(r["term_id"])].append({"term": str(r["term"]), "why": str(r["why"] or "")})

    sources_by_term: dict[int, list[str]] = {tid: [] for tid in term_ids}
    for r in con.execute(
        f"SELECT term_id, source_id FROM glossary_sources WHERE term_id IN ({placeholders}) ORDER BY position ASC",
        term_ids,
    ).fetchall():
        sources_by_term[int(r["term_id"])].append(str(r["source_id"]))

    used_in_by_term: dict[int, list[str]] = {tid: [] for tid in term_ids}
    for r in con.execute(
        f"SELECT term_id, subtopic_id FROM glossary_used_in WHERE term_id IN ({placeholders}) ORDER BY position ASC",
        term_ids,
    ).fetchall():
        used_in_by_term[int(r["term_id"])].append(str(r["subtopic_id"]))

    return [
        {
            "id": int(r["id"]),
            "term_key": str(r["term_key"]),
            "term": str(r["term"]),
            "definition": str(r["definition"]),
            "tier": str(r["tier"]),
            "cluster": str(r["cluster"]) if r["cluster"] is not None else None,
            "ambiguity_note": str(r["ambiguity_note"]) if r["ambiguity_note"] is not None else None,
            "introduced_subtopic_id": (
                str(r["introduced_subtopic_id"]) if r["introduced_subtopic_id"] is not None else None
            ),
            "introduced_session_id": (
                str(r["introduced_session_id"]) if r["introduced_session_id"] is not None else None
            ),
            "introduced_timestamp": (
                str(r["introduced_timestamp"]) if r["introduced_timestamp"] is not None else None
            ),
            "aliases": aliases_by_term[int(r["id"])],
            "avoid": avoid_by_term[int(r["id"])],
            "source_ids": sources_by_term[int(r["id"])],
            "used_in": used_in_by_term[int(r["id"])],
        }
        for r in rows
    ]


def load_subject_glossary_terms(
    con: sqlite3.Connection,
    subject_id: str,
) -> list[dict[str, Any]]:
    """Load all non-archived glossary terms for a Subject in deterministic order."""
    return _load_glossary_terms(con, subject_id, limit=1_000_000)


def load_topic_context(
    con: sqlite3.Connection,
    subject_id: str,
    subtopic_id: str,
    *,
    include_prerequisites: bool = True,
    summary_limit: int = 5,
    glossary_limit: int = 100,
) -> TopicContext:
    """Assemble an immutable, deterministic Topic Context from SQLite."""
    subject_row = con.execute(
        "SELECT id, title, description, goal_json, cadence_json, milestones_json FROM subjects WHERE id = ?",
        (subject_id,),
    ).fetchone()
    if subject_row is None:
        raise ApiProblem(404, "SUBJECT_NOT_FOUND", f"Subject '{subject_id}' not found.")

    subtopic_row = con.execute(
        """
        SELECT s.id, s.topic_id, t.title AS topic_title, s.title, s.description,
               s.tier, s.safe_practical, s.outcomes_json, s.source_ids_json, s.data_json
        FROM subtopics s
        JOIN topics t ON t.id = s.topic_id
        WHERE s.id = ? AND s.subject_id = ?
        """,
        (subtopic_id, subject_id),
    ).fetchone()
    if subtopic_row is None:
        raise ApiProblem(
            404,
            "SUBTOPIC_NOT_FOUND",
            f"Subtopic '{subtopic_id}' not found in subject '{subject_id}'.",
        )

    normalized_goal = normalize_goal(load_json(subject_row["goal_json"], {}))
    subject = {
        "id": str(subject_row["id"]),
        "title": str(subject_row["title"]),
        "description": str(subject_row["description"] or ""),
        "goal": normalized_goal,
        "cadence": load_json(subject_row["cadence_json"], {}),
        "milestones": load_json(subject_row["milestones_json"], []),
    }
    subtopic = {
        "id": str(subtopic_row["id"]),
        "topic_id": str(subtopic_row["topic_id"]),
        "topic_title": str(subtopic_row["topic_title"]),
        "title": str(subtopic_row["title"]),
        "description": str(subtopic_row["description"] or ""),
        "tier": str(subtopic_row["tier"]),
        "safe_practical": bool(subtopic_row["safe_practical"]),
        "outcomes": load_json(subtopic_row["outcomes_json"], {}),
        "source_ids": load_json(subtopic_row["source_ids_json"], []),
        "data": load_json(subtopic_row["data_json"], {}),
    }

    prerequisites: list[dict[str, Any]] = []
    if include_prerequisites:
        prereq_rows = con.execute(
            """
            SELECT s.id, s.title, s.topic_id, p.mastery, p.confidence, p.last_assessed_at
            FROM subtopic_prerequisites sp
            JOIN subtopics s ON s.id = sp.prerequisite_id AND s.subject_id = ?
            LEFT JOIN progress_subtopics p ON p.subtopic_id = s.id AND p.subject_id = ?
            WHERE sp.subtopic_id = ?
            ORDER BY sp.position ASC, s.id ASC
            """,
            (subject_id, subject_id, subtopic_id),
        ).fetchall()
        for pr in prereq_rows:
            snippet_row = con.execute(
                """
                SELECT summary_text
                FROM session_summaries
                WHERE subject_id = ? AND subtopic_id = ?
                ORDER BY created_at DESC, id DESC
                LIMIT 1
                """,
                (subject_id, str(pr["id"])),
            ).fetchone()
            prerequisites.append(
                {
                    "id": str(pr["id"]),
                    "title": str(pr["title"]),
                    "topic_id": str(pr["topic_id"]),
                    "mastery": float(pr["mastery"]) if pr["mastery"] is not None else None,
                    "confidence": float(pr["confidence"]) if pr["confidence"] is not None else None,
                    "last_assessed_at": (
                        str(pr["last_assessed_at"]) if pr["last_assessed_at"] is not None else None
                    ),
                    "summary_snippet": str(snippet_row["summary_text"]) if snippet_row is not None else None,
                }
            )

    raw_pack = get_pack_detail(con, subject_id, subtopic_id)
    readiness = check_learn_readiness(con, subject_id, [subtopic_id])
    knowledge_pack: dict[str, Any] | None = None
    if raw_pack is not None:
        pack_body = raw_pack.get("pack") if isinstance(raw_pack.get("pack"), dict) else {}
        knowledge_pack = {
            "pack_id": raw_pack["pack_id"],
            "revision": raw_pack["revision"],
            "revision_id": raw_pack["revision_id"],
            "status": raw_pack["status"],
            "stale": bool(raw_pack.get("stale")),
            "active_revision": raw_pack["active_revision"],
            "latest_revision": raw_pack["latest_revision"],
            "valid_until": raw_pack["valid_until"],
            "ready": bool(readiness.get("ready")),
            "title": str(pack_body.get("title") or subtopic["title"]),
            "version_scope": str(pack_body.get("version_scope") or ""),
            "outcomes": pack_body.get("outcomes") if isinstance(pack_body.get("outcomes"), dict) else {},
            "sources": pack_body.get("sources") if isinstance(pack_body.get("sources"), list) else [],
            "misconceptions": (
                pack_body.get("misconceptions") if isinstance(pack_body.get("misconceptions"), list) else []
            ),
            "claims": raw_pack.get("claims") or [],
            "dependencies": raw_pack.get("dependencies") or [],
        }

    anchor_rows = con.execute(
        """
        SELECT id, subject_id, subtopic_id, session_id, title, scenario,
               explanation_hook, mental_model, revision, created_at, updated_at
        FROM teaching_anchors
        WHERE subject_id = ? AND subtopic_id = ?
        ORDER BY created_at ASC, id ASC
        """,
        (subject_id, subtopic_id),
    ).fetchall()
    teaching_anchors = [row_to_anchor(r) for r in anchor_rows]

    summary_rows = con.execute(
        """
        SELECT id, session_id, subject_id, subtopic_id, covered_json,
               understood_json, struggled_json, summary_text, created_at
        FROM session_summaries
        WHERE subject_id = ? AND subtopic_id = ?
        ORDER BY created_at DESC, id DESC
        LIMIT ?
        """,
        (subject_id, subtopic_id, max(0, int(summary_limit))),
    ).fetchall()
    session_summaries = [row_to_session_summary(r) for r in summary_rows]

    note_row = con.execute(
        """
        SELECT id, subject_id, subtopic_id, title, content_markdown, source_path, created_at, updated_at
        FROM notes
        WHERE subject_id = ? AND subtopic_id = ?
        """,
        (subject_id, subtopic_id),
    ).fetchone()
    note = (
        {
            "id": str(note_row["id"]),
            "subject_id": str(note_row["subject_id"]),
            "subtopic_id": str(note_row["subtopic_id"]),
            "title": str(note_row["title"] or ""),
            "content_markdown": str(note_row["content_markdown"] or ""),
            "source_path": str(note_row["source_path"]) if note_row["source_path"] is not None else None,
            "created_at": str(note_row["created_at"]),
            "updated_at": str(note_row["updated_at"]),
        }
        if note_row is not None
        else None
    )

    glossary_terms = _load_glossary_terms(con, subject_id, limit=glossary_limit)

    misc_rows = con.execute(
        """
        SELECT id, subject_id, subtopic_id, session_id, text, status, remediation,
               review_within_days, review_due_at, created_at, updated_at
        FROM misconceptions
        WHERE subject_id = ? AND subtopic_id = ? AND status = 'open'
        ORDER BY created_at ASC, id ASC
        """,
        (subject_id, subtopic_id),
    ).fetchall()
    misconceptions = [
        {
            "id": str(r["id"]),
            "subject_id": str(r["subject_id"]),
            "subtopic_id": str(r["subtopic_id"]),
            "session_id": str(r["session_id"]) if r["session_id"] is not None else None,
            "text": str(r["text"]),
            "status": str(r["status"]),
            "remediation": str(r["remediation"]) if r["remediation"] is not None else None,
            "review_within_days": r["review_within_days"],
            "review_due_at": str(r["review_due_at"]) if r["review_due_at"] is not None else None,
            "created_at": str(r["created_at"]),
            "updated_at": str(r["updated_at"]),
        }
        for r in misc_rows
    ]

    now_iso = utc_now_iso()
    card_rows = con.execute(
        """
        SELECT id, front, back, interval_days, streak, due_at, last_score, last_reviewed_at
        FROM flashcards
        WHERE subject_id = ? AND subtopic_id = ? AND archived = 0
          AND (due_at IS NULL OR due_at <= ?)
        ORDER BY CASE WHEN due_at IS NULL THEN 1 ELSE 0 END, due_at ASC, id ASC
        """,
        (subject_id, subtopic_id, now_iso),
    ).fetchall()
    due_flashcards = [
        {
            "id": str(r["id"]),
            "front": str(r["front"]),
            "back": str(r["back"]),
            "interval_days": int(r["interval_days"]),
            "streak": int(r["streak"]),
            "due_at": str(r["due_at"]) if r["due_at"] is not None else None,
            "last_score": float(r["last_score"]) if r["last_score"] is not None else None,
            "last_reviewed_at": str(r["last_reviewed_at"]) if r["last_reviewed_at"] is not None else None,
        }
        for r in card_rows
    ]

    return TopicContext(
        subject=subject,
        subtopic=subtopic,
        prerequisites=prerequisites,
        knowledge_pack=knowledge_pack,
        teaching_anchors=teaching_anchors,
        session_summaries=session_summaries,
        note=note,
        glossary_terms=glossary_terms,
        misconceptions=misconceptions,
        due_flashcards=due_flashcards,
    )
