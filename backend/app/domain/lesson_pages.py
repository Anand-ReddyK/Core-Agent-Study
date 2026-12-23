"""Deterministic Lesson Page builder, storage, and self-contained HTML export."""

from __future__ import annotations

from contextlib import closing
from html import escape
import logging
from pathlib import Path
import re
import sqlite3
from typing import Any

from app.db import connect_db, dump_json, load_json, utc_now_iso
from app.domain.topic_context import load_topic_context
from app.domain.visual_artifacts import get_visual_artifact, list_visual_artifacts
from app.errors import ApiProblem

logger = logging.getLogger(__name__)

DEFAULT_LESSON_PAGE_THRESHOLD = 2.0
MAX_ARTIFACTS_PER_PAGE = 12
REASON_ON_DEMAND = "on_demand"
REASON_MANUAL_REFRESH = "manual_refresh"
REASON_LOW_SCORE_AUTO = "low_score_auto"

_LESSON_SHARED_CSS_TOKENS = """:root {
  --wb-bg: #f8fafc;
  --wb-surface: #ffffff;
  --wb-text: #0f172a;
  --wb-muted: #475569;
  --wb-border: #e2e8f0;
  --wb-accent: #4f46e5;
  --wb-accent-soft: #eef2ff;
  --wb-success: #059669;
  --wb-warning: #d97706;
  --wb-danger: #e11d48;
  --wb-radius: 8px;
  --wb-font-sans: ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  --wb-font-mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}
body {
  margin: 0;
  font-family: var(--wb-font-sans);
  background: var(--wb-bg);
  color: var(--wb-text);
}
* { box-sizing: border-box; }
"""

_LESSON_EXPORT_CSS = """
body { background: #f1f5f9; padding: 24px 16px; }
.lesson-page { max-width: 920px; margin: 0 auto; display: flex; flex-direction: column; gap: 18px; }
.lesson-card { background: #ffffff; border: 1px solid var(--wb-border); border-radius: 14px; padding: 20px; }
.lesson-header h1 { margin: 4px 0 8px; font-size: 1.55rem; letter-spacing: -0.02em; }
.lesson-eyebrow { margin: 0; font-size: 0.75rem; text-transform: uppercase; letter-spacing: 0.08em; color: var(--wb-accent); font-weight: 700; }
.lesson-reason { display: inline-block; border-radius: 999px; background: var(--wb-accent-soft); color: var(--wb-accent); padding: 3px 9px; font-size: 0.72rem; font-weight: 600; }
.lesson-summary h1 { font-size: 1.3rem; }
.lesson-summary h2, .lesson-section-title { font-size: 1rem; margin: 18px 0 8px; }
.markdown-body p, .markdown-body li { line-height: 1.55; font-size: 0.92rem; }
.anchor-grid, .artifact-list { display: grid; gap: 12px; }
.anchor-card, .artifact-card { border: 1px solid var(--wb-border); border-radius: 12px; padding: 14px; background: #ffffff; }
.anchor-card h3, .artifact-card h3 { margin: 0 0 6px; font-size: 0.98rem; }
.muted { color: var(--wb-muted); font-size: 0.85rem; }
.mono { font-family: var(--wb-font-mono); font-size: 0.78rem; }
.artifact-card iframe { width: 100%; min-height: 180px; border: 1px solid var(--wb-border); border-radius: 8px; background: #ffffff; }
"""

_MARKDOWN_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")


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
    by_id = {
        str(row["id"]): {
            "id": str(row["id"]),
            "subject_id": str(row["subject_id"]),
            "subtopic_id": str(row["subtopic_id"]),
            "session_id": str(row["session_id"]) if row["session_id"] is not None else None,
            "title": str(row["title"]),
            "scenario": str(row["scenario"] or ""),
            "explanation_hook": str(row["explanation_hook"] or ""),
            "mental_model": str(row["mental_model"] or ""),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }
        for row in rows
    }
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
    return {
        "subtopic_id": str(row["subtopic_id"]),
        "subject_id": subject_id,
        "subtopic_title": subtopic_title,
        "summary_markdown": str(row["summary_markdown"] or ""),
        "embedded_artifact_ids": artifact_ids,
        "anchor_ids": anchor_ids,
        "embedded_artifacts": _resolve_artifacts(con, subject_id, artifact_ids),
        "anchors": _resolve_anchors(con, subject_id, anchor_ids),
        "generated_reason": str(row["generated_reason"] or ""),
        "updated_at": str(row["updated_at"]),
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


def generate_and_save_lesson_page(
    con: sqlite3.Connection,
    subtopic_id: str,
    *,
    generated_reason: str = REASON_ON_DEMAND,
) -> dict[str, Any]:
    subtopic_row = _require_subtopic_row(con, subtopic_id)
    subject_id = str(subtopic_row["subject_id"])
    ctx = load_topic_context(con, subject_id, subtopic_id)
    summary_markdown = _build_summary_markdown(ctx)
    anchor_ids = [str(a["id"]) for a in ctx.teaching_anchors]
    artifact_ids = _select_artifact_ids(con, subject_id, subtopic_id)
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
                summary_markdown,
                dump_json(artifact_ids),
                dump_json(anchor_ids),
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


def ensure_lesson_page(
    con: sqlite3.Connection,
    subtopic_id: str,
    *,
    generated_reason: str = REASON_ON_DEMAND,
) -> dict[str, Any]:
    _require_subtopic_row(con, subtopic_id)
    existing = get_lesson_page(con, subtopic_id)
    if existing is not None:
        return existing
    return generate_and_save_lesson_page(
        con,
        subtopic_id,
        generated_reason=generated_reason,
    )


def refresh_lesson_page(
    con: sqlite3.Connection,
    subtopic_id: str,
    *,
    generated_reason: str = REASON_MANUAL_REFRESH,
) -> dict[str, Any]:
    return generate_and_save_lesson_page(
        con,
        subtopic_id,
        generated_reason=generated_reason,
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


def _render_inline_markdown(text: str) -> str:
    escaped = escape(text)
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped)
    escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)
    return escaped


def markdown_to_html(markdown: str) -> str:
    """Small deterministic, XSS-safe markdown subset renderer for static exports."""
    lines = (markdown or "").splitlines()
    blocks: list[str] = []
    list_items: list[str] = []
    paragraph: list[str] = []

    def flush_list() -> None:
        if list_items:
            blocks.append(
                "<ul>" + "".join(f"<li>{item}</li>" for item in list_items) + "</ul>"
            )
            list_items.clear()

    def flush_paragraph() -> None:
        if paragraph:
            blocks.append(f"<p>{' '.join(paragraph)}</p>")
            paragraph.clear()

    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            flush_list()
            flush_paragraph()
            continue
        heading = _MARKDOWN_HEADING_RE.match(line)
        if heading:
            flush_list()
            flush_paragraph()
            level = len(heading.group(1))
            blocks.append(
                f"<h{level}>{_render_inline_markdown(heading.group(2).strip())}</h{level}>"
            )
            continue
        if line.startswith("- "):
            flush_paragraph()
            list_items.append(_render_inline_markdown(line[2:].strip()))
            continue
        if line.startswith("_") and line.endswith("_") and len(line) > 2:
            flush_list()
            flush_paragraph()
            blocks.append(f"<p><em>{_render_inline_markdown(line[1:-1].strip())}</em></p>")
            continue
        flush_list()
        paragraph.append(_render_inline_markdown(line))

    flush_list()
    flush_paragraph()
    return "\n".join(blocks)


def _build_artifact_srcdoc(artifact: dict[str, Any]) -> str:
    tokens = (
        ""
        if artifact.get("shared_css_tokens_enabled") is False
        else _LESSON_SHARED_CSS_TOKENS
    )
    css = str(artifact.get("css_content") or "").replace("</style", "<\\/style")
    js = str(artifact.get("js_content") or "").replace("</script", "<\\/script")
    artifact_id = str(artifact.get("artifact_id") or "")
    id_literal = repr(artifact_id).replace("<", "\\u003c")
    resize_bridge = f"""(function () {{
  var artifactId = {id_literal};
  var lastHeight = 0;
  function measureHeight() {{
    var body = document.body;
    var root = document.documentElement;
    return Math.max(
      body ? body.scrollHeight : 0,
      body ? body.offsetHeight : 0,
      root ? root.scrollHeight : 0,
      root ? root.offsetHeight : 0
    );
  }}
  function notifyParent(force) {{
    var height = Math.ceil(measureHeight());
    if (height <= 0) return;
    if (!force && height === lastHeight) return;
    lastHeight = height;
    window.parent.postMessage(
      {{ type: 'visual-artifact-resize', artifact_id: artifactId, height: height }},
      '*'
    );
  }}
  window.addEventListener('load', function () {{ notifyParent(true); }});
  document.addEventListener('DOMContentLoaded', function () {{ notifyParent(true); }});
  if (typeof ResizeObserver !== 'undefined') {{
    var observer = new ResizeObserver(function () {{ notifyParent(false); }});
    if (document.body) observer.observe(document.body);
    if (document.documentElement) observer.observe(document.documentElement);
  }}
  setTimeout(function () {{ notifyParent(true); }}, 0);
}})();"""
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<style>
{tokens}{css}
</style>
</head>
<body>
{str(artifact.get("html_content") or "")}
<script>
{resize_bridge}
</script>
<script>
{js}
</script>
</body>
</html>"""


def render_lesson_page_html(page: dict[str, Any]) -> str:
    """Render a Lesson Page and its resolved artifacts as one self-contained HTML document."""
    title = str(page.get("subtopic_title") or page.get("subtopic_id") or "Lesson Page")
    reason = str(page.get("generated_reason") or "")
    summary_html = markdown_to_html(str(page.get("summary_markdown") or ""))
    anchors_html_parts: list[str] = []
    for anchor in page.get("anchors") or []:
        anchor_title = escape(str(anchor.get("title") or "Teaching Anchor"))
        parts = [f"<h3>{anchor_title}</h3>"]
        for field, label in (
            ("scenario", "Scenario"),
            ("explanation_hook", "Hook"),
            ("mental_model", "Mental model"),
        ):
            value = str(anchor.get(field) or "").strip()
            if value:
                parts.append(
                    f'<p class="muted"><strong>{label}:</strong> {escape(value)}</p>'
                )
        anchors_html_parts.append(
            f'<article class="anchor-card" data-anchor-id="{escape(str(anchor.get("id") or ""))}">'
            + "".join(parts)
            + "</article>"
        )

    artifacts_html_parts: list[str] = []
    for artifact in page.get("embedded_artifacts") or []:
        artifact_title = str(artifact.get("title") or "Visual Artifact")
        description = str(artifact.get("description") or "").strip()
        artifact_id = str(artifact.get("artifact_id") or "")
        srcdoc = _build_artifact_srcdoc(artifact)
        description_html = (
            f'<p class="muted">{escape(description)}</p>' if description else ""
        )
        artifacts_html_parts.append(
            f'<article class="artifact-card" data-artifact-id="{escape(artifact_id)}">'
            f"<h3>{escape(artifact_title)}</h3>"
            f'<p class="muted mono">{escape(artifact_id)}</p>'
            f"{description_html}"
            f'<iframe title="Visual artifact: {escape(artifact_title)}" '
            'sandbox="allow-scripts" referrerpolicy="no-referrer" scrolling="no" '
            f'srcdoc="{escape(srcdoc, quote=True)}"></iframe>'
            "</article>"
        )

    anchors_section = (
        '<section class="lesson-card"><h2 class="lesson-section-title">Teaching Anchors</h2>'
        f'<div class="anchor-grid">{"".join(anchors_html_parts)}</div></section>'
        if anchors_html_parts
        else ""
    )
    artifacts_section = (
        '<section class="lesson-card"><h2 class="lesson-section-title">Visual Artifacts</h2>'
        f'<div class="artifact-list">{"".join(artifacts_html_parts)}</div></section>'
        if artifacts_html_parts
        else ""
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{escape(title)} — Lesson Page</title>
<style>
{_LESSON_SHARED_CSS_TOKENS}{_LESSON_EXPORT_CSS}
</style>
</head>
<body>
<main class="lesson-page">
<header class="lesson-card lesson-header">
<p class="lesson-eyebrow">Lesson Page</p>
<h1>{escape(title)}</h1>
<span class="lesson-reason">{escape(reason)}</span>
</header>
<section class="lesson-card lesson-summary markdown-body">
{summary_html}
</section>
{anchors_section}
{artifacts_section}
</main>
</body>
</html>
"""
