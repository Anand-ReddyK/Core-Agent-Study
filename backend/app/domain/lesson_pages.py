"""Deterministic Lesson Page builder, storage, and self-contained HTML export."""

from __future__ import annotations

from contextlib import closing
import logging
from pathlib import Path
import sqlite3
from typing import Any

from app.config import DEFAULT_LESSON_PAGE_THRESHOLD
from app.db import connect_db, dump_json, load_json, utc_now_iso
from app.domain.lesson_page_render import markdown_to_html, render_lesson_page_html
from app.domain.topic_context import load_topic_context, row_to_anchor
from app.domain.visual_artifacts import get_visual_artifact, list_visual_artifacts
from app.errors import ApiProblem

logger = logging.getLogger(__name__)

MAX_ARTIFACTS_PER_PAGE = 12
REASON_ON_DEMAND = "on_demand"
REASON_MANUAL_REFRESH = "manual_refresh"
REASON_LOW_SCORE_AUTO = "low_score_auto"

def lesson_page_threshold(
    con: sqlite3.Connection,
    default: float = DEFAULT_LESSON_PAGE_THRESHOLD,
) -> float:
    """Resolve the configurable low-score/mastery threshold (policy_config, then settings default)."""
    row = con.execute(
        "SELECT value_json FROM policy_config WHERE key = 'lesson_page'"
    ).fetchone()
    if row is not None:
        parsed = load_json(row["value_json"], None)
        if isinstance(parsed, dict):
            for key in ("threshold", "mastery_threshold"):
                raw = parsed.get(key)
                if isinstance(raw, (int, float)) and not isinstance(raw, bool):
                    return float(raw)
    return float(default)


def _require_subtopic_row(con: sqlite3.Connection, subtopic_id: str) -> sqlite3.Row:
    row = con.execute(
        """
        SELECT st.id, st.subject_id, st.title, st.description
        FROM subtopics st
        WHERE st.id = ?
        """,
        (subtopic_id,),
    ).fetchone()
    if row is None:
        raise ApiProblem(
            404,
            "SUBTOPIC_NOT_FOUND",
            f"Subtopic '{subtopic_id}' not found.",
        )
    return row


def _select_artifact_ids(
    con: sqlite3.Connection,
    subject_id: str,
    subtopic_id: str,
) -> list[str]:
    artifacts = list_visual_artifacts(con, subject_id, subtopic_id=subtopic_id)
    return [str(a["artifact_id"]) for a in artifacts[:MAX_ARTIFACTS_PER_PAGE]]


def _build_summary_markdown(ctx: Any) -> str:
    subtopic = ctx.subtopic
    lines: list[str] = [f"# {subtopic['title']}"]
    description = str(subtopic.get("description") or "").strip()
    if description:
        lines.extend(["", description])

    pack = ctx.knowledge_pack
    if pack is not None:
        claims = pack.get("claims") or []
        if claims:
            lines.extend(["", "## Key Points"])
            for claim in claims[:6]:
                statement = str(claim.get("statement") or "").strip()
                if statement:
                    lines.append(f"- {statement}")
        scope = str(pack.get("version_scope") or "").strip()
        if scope:
            lines.extend(["", f"_Scope: {scope}_"])

    note = ctx.note
    if note is not None and str(note.get("content_markdown") or "").strip():
        lines.extend(["", "## Notes"])
        lines.append(str(note["content_markdown"]).strip())

    if ctx.session_summaries:
        lines.extend(["", "## Recent Session Takeaways"])
        for summary in ctx.session_summaries[:3]:
            text = str(summary.get("summary_text") or "").strip()
            if not text:
                continue
            line = f"- {text}"
            struggled = [str(s) for s in (summary.get("struggled") or []) if str(s).strip()]
            if struggled:
                line += f" (revisit: {', '.join(struggled[:4])})"
            understood = [str(s) for s in (summary.get("understood") or []) if str(s).strip()]
            if understood:
                line += f" (solid: {', '.join(understood[:3])})"
            lines.append(line)

    if ctx.misconceptions:
        lines.extend(["", "## Common Misconceptions"])
        for item in ctx.misconceptions[:4]:
            text = str(item.get("text") or "").strip()
            if not text:
                continue
            remediation = str(item.get("remediation") or "").strip()
            lines.append(
                f"- {text} — {remediation}" if remediation else f"- {text}"
            )

    if ctx.glossary_terms:
        lines.extend(["", "## Key Terms"])
        for term in ctx.glossary_terms[:5]:
            name = str(term.get("term") or "").strip()
            definition = str(term.get("definition") or "").strip()
            if name and definition:
                lines.append(f"- **{name}**: {definition}")

    if len(lines) == 1:
        lines.extend(["", "_No notes, Knowledge Pack, or session history yet._"])
    return "\n".join(lines).strip() + "\n"


def _resolve_anchors(
    con: sqlite3.Connection,
    subject_id: str,
    anchor_ids: list[str],
) -> list[dict[str, Any]]:
    if not anchor_ids:
        return []
    rows = con.execute(
        "SELECT * FROM teaching_anchors WHERE subject_id = ?",
        (subject_id,),
    ).fetchall()
    by_id = {str(row["id"]): row_to_anchor(row) for row in rows}
    return [by_id[anchor_id] for anchor_id in anchor_ids if anchor_id in by_id]


def _resolve_artifacts(
    con: sqlite3.Connection,
    subject_id: str,
    artifact_ids: list[str],
) -> list[dict[str, Any]]:
    resolved: list[dict[str, Any]] = []
    for artifact_id in artifact_ids:
        artifact = get_visual_artifact(con, artifact_id, subject_id=subject_id)
        if artifact is not None:
            resolved.append(artifact)
    return resolved


def _row_to_resolved_page(
    con: sqlite3.Connection,
    row: sqlite3.Row,
    *,
    subtopic_title: str = "",
) -> dict[str, Any]:
    subject_id = str(row["subject_id"])
    artifact_ids = [
        str(item)
        for item in load_json(row["embedded_artifact_ids_json"], [])
        if isinstance(item, str)
    ]
    anchor_ids = [
        str(item)
        for item in load_json(row["anchor_ids_json"], [])
        if isinstance(item, str)
    ]
    embedded_artifacts = _resolve_artifacts(con, subject_id, artifact_ids)
    resolved_artifact_ids = [
        str(artifact["artifact_id"]) for artifact in embedded_artifacts
    ]
    return {
        "subtopic_id": str(row["subtopic_id"]),
        "subject_id": subject_id,
        "subtopic_title": subtopic_title,
        "summary_markdown": str(row["summary_markdown"] or ""),
        "embedded_artifact_ids": resolved_artifact_ids,
        "anchor_ids": anchor_ids,
        "embedded_artifacts": embedded_artifacts,
        "anchors": _resolve_anchors(con, subject_id, anchor_ids),
        "generated_reason": str(row["generated_reason"] or ""),
        "updated_at": str(row["updated_at"]),
    }


def _compose_lesson_page(
    con: sqlite3.Connection,
    subtopic_id: str,
) -> dict[str, Any]:
    subtopic_row = _require_subtopic_row(con, subtopic_id)
    subject_id = str(subtopic_row["subject_id"])
    ctx = load_topic_context(con, subject_id, subtopic_id)
    return {
        "subtopic_row": subtopic_row,
        "subject_id": subject_id,
        "summary_markdown": _build_summary_markdown(ctx),
        "anchor_ids": [str(a["id"]) for a in ctx.teaching_anchors],
        "artifact_ids": _select_artifact_ids(con, subject_id, subtopic_id),
    }


def build_lesson_page(
    con: sqlite3.Connection,
    subtopic_id: str,
    *,
    generated_reason: str = REASON_ON_DEMAND,
) -> dict[str, Any]:
    """Build a resolved Lesson Page snapshot without persisting it."""
    composed = _compose_lesson_page(con, subtopic_id)
    subtopic_row = composed["subtopic_row"]
    subject_id = str(composed["subject_id"])
    artifact_ids = composed["artifact_ids"]
    anchor_ids = composed["anchor_ids"]
    return {
        "subtopic_id": subtopic_id,
        "subject_id": subject_id,
        "subtopic_title": str(subtopic_row["title"]),
        "summary_markdown": composed["summary_markdown"],
        "embedded_artifact_ids": artifact_ids,
        "anchor_ids": anchor_ids,
        "embedded_artifacts": _resolve_artifacts(con, subject_id, artifact_ids),
        "anchors": _resolve_anchors(con, subject_id, anchor_ids),
        "generated_reason": generated_reason,
        "updated_at": utc_now_iso(),
    }


def get_lesson_page(
    con: sqlite3.Connection,
    subtopic_id: str,
) -> dict[str, Any] | None:
    subtopic_row = con.execute(
        "SELECT id, subject_id, title FROM subtopics WHERE id = ?",
        (subtopic_id,),
    ).fetchone()
    if subtopic_row is None:
        return None
    row = con.execute(
        "SELECT * FROM lesson_pages WHERE subtopic_id = ?",
        (subtopic_id,),
    ).fetchone()
    if row is None:
        return None
    return _row_to_resolved_page(
        con,
        row,
        subtopic_title=str(subtopic_row["title"]),
    )


def list_lesson_pages(
    con: sqlite3.Connection,
    subject_id: str,
) -> list[dict[str, Any]]:
    rows = con.execute(
        """
        SELECT lp.subtopic_id, lp.subject_id, st.title AS subtopic_title,
               lp.generated_reason, lp.updated_at
        FROM lesson_pages lp
        JOIN subtopics st
          ON st.id = lp.subtopic_id AND st.subject_id = lp.subject_id
        WHERE lp.subject_id = ?
        ORDER BY st.title COLLATE NOCASE ASC, lp.subtopic_id ASC
        """,
        (subject_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def generate_and_save_lesson_page(
    con: sqlite3.Connection,
    subtopic_id: str,
    *,
    generated_reason: str = REASON_ON_DEMAND,
) -> dict[str, Any]:
    composed = _compose_lesson_page(con, subtopic_id)
    subtopic_row = composed["subtopic_row"]
    subject_id = str(composed["subject_id"])
    now_iso = utc_now_iso()
    with con:
        con.execute(
            """
            INSERT INTO lesson_pages (
                subtopic_id, subject_id, summary_markdown,
                embedded_artifact_ids_json, anchor_ids_json,
                generated_reason, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(subtopic_id) DO UPDATE SET
                subject_id = excluded.subject_id,
                summary_markdown = excluded.summary_markdown,
                embedded_artifact_ids_json = excluded.embedded_artifact_ids_json,
                anchor_ids_json = excluded.anchor_ids_json,
                generated_reason = excluded.generated_reason,
                updated_at = excluded.updated_at
            """,
            (
                subtopic_id,
                subject_id,
                composed["summary_markdown"],
                dump_json(composed["artifact_ids"]),
                dump_json(composed["anchor_ids"]),
                generated_reason,
                now_iso,
            ),
        )
    row = con.execute(
        "SELECT * FROM lesson_pages WHERE subtopic_id = ?",
        (subtopic_id,),
    ).fetchone()
    assert row is not None
    return _row_to_resolved_page(
        con,
        row,
        subtopic_title=str(subtopic_row["title"]),
    )


def auto_generate_low_score_lessons(
    db_path: Path,
    session_id: str,
    *,
    default_threshold: float = DEFAULT_LESSON_PAGE_THRESHOLD,
) -> list[dict[str, Any]]:
    """Generate Lesson Pages for session targets whose score or mastery is below threshold."""
    with closing(connect_db(db_path)) as con:
        session = con.execute(
            "SELECT id, subject_id, targets_json FROM sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
        if session is None:
            return []
        subject_id = str(session["subject_id"])
        raw_targets = load_json(session["targets_json"], [])
        targets = [str(t) for t in raw_targets if isinstance(t, str) and t.strip()]
        threshold = lesson_page_threshold(con, default_threshold)

        generated: list[dict[str, Any]] = []
        seen: set[str] = set()
        for target in targets:
            if target in seen:
                continue
            seen.add(target)
            subtopic = con.execute(
                "SELECT id FROM subtopics WHERE id = ? AND subject_id = ?",
                (target, subject_id),
            ).fetchone()
            if subtopic is None:
                continue
            progress = con.execute(
                """
                SELECT mastery, last_score
                FROM progress_subtopics
                WHERE subject_id = ? AND subtopic_id = ?
                """,
                (subject_id, target),
            ).fetchone()
            mastery = float(progress["mastery"]) if progress is not None else 0.0
            last_score_raw = progress["last_score"] if progress is not None else None
            last_score = float(last_score_raw) if last_score_raw is not None else None
            below = mastery < threshold or (
                last_score is not None and last_score < threshold
            )
            if not below:
                continue
            try:
                generated.append(
                    generate_and_save_lesson_page(
                        con,
                        target,
                        generated_reason=REASON_LOW_SCORE_AUTO,
                    )
                )
            except Exception:
                logger.warning(
                    "Auto Lesson Page generation failed for subtopic %s",
                    target,
                    exc_info=True,
                )
        return generated
