"""Static HTML export rendering for Lesson Pages and embedded Visual Artifacts."""

from __future__ import annotations

from html import escape
import re
from typing import Any
from urllib.parse import quote

from app.domain.artifact_sandbox import SHARED_CSS_TOKENS, build_artifact_srcdoc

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
.anchor-links { margin: 0; padding-left: 18px; display: grid; gap: 6px; }
.anchor-link { color: var(--wb-accent); font-weight: 600; }
.muted { color: var(--wb-muted); font-size: 0.85rem; }
.mono { font-family: var(--wb-font-mono); font-size: 0.78rem; }
.artifact-card iframe { width: 100%; min-height: 80px; border: 1px solid var(--wb-border); border-radius: 8px; background: #ffffff; }
"""

_EXPORT_RESIZE_LISTENER = """<script>
(function () {
  var MIN_HEIGHT = 80;
  var MAX_HEIGHT = 4000;
  window.addEventListener('message', function (event) {
    var data = event.data;
    if (!data || typeof data !== 'object') return;
    if (data.type !== 'visual-artifact-resize') return;
    var frames = document.querySelectorAll('iframe[data-artifact-id]');
    for (var i = 0; i < frames.length; i++) {
      var frame = frames[i];
      if (frame.contentWindow !== event.source) continue;
      if (frame.getAttribute('data-artifact-id') !== data.artifact_id) return;
      var nextHeight = typeof data.height === 'number' ? data.height : Number.NaN;
      if (!isFinite(nextHeight) || nextHeight <= 0) return;
      var clamped = Math.min(MAX_HEIGHT, Math.max(MIN_HEIGHT, Math.ceil(nextHeight)));
      frame.style.height = clamped + 'px';
    }
  });
})();
</script>"""

_MARKDOWN_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_LEGACY_LESSON_SECTION_TITLES = frozenset(
    {"recent session takeaways", "teaching anchors"}
)


def strip_legacy_lesson_sections(markdown: str) -> str:
    """Remove copied takeaways and full anchor sections from saved/generated Lesson Pages."""
    lines = (markdown or "").splitlines()
    kept: list[str] = []
    skip_level: int | None = None
    for line in lines:
        heading = _MARKDOWN_HEADING_RE.match(line.strip())
        if skip_level is not None:
            if heading is not None and len(heading.group(1)) <= skip_level:
                skip_level = None
            else:
                continue
        if heading is not None:
            title = heading.group(2).strip().rstrip(":").strip().lower()
            if title in _LEGACY_LESSON_SECTION_TITLES:
                skip_level = len(heading.group(1))
                continue
        kept.append(line)
    cleaned = re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()
    return f"{cleaned}\n" if cleaned else ""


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


def render_lesson_page_html(page: dict[str, Any]) -> str:
    """Render a Lesson Page and its resolved artifacts as one self-contained HTML document."""
    title = str(page.get("subtopic_title") or page.get("subtopic_id") or "Lesson Page")
    reason = str(page.get("generated_reason") or "")
    summary_html = markdown_to_html(
        strip_legacy_lesson_sections(str(page.get("summary_markdown") or ""))
    )
    subject_id = str(page.get("subject_id") or "")
    subtopic_id = str(page.get("subtopic_id") or "")
    anchor_links: list[str] = []
    for anchor in page.get("anchors") or []:
        anchor_title = escape(str(anchor.get("title") or "Teaching Anchor"))
        anchor_id = str(anchor.get("id") or "")
        href = (
            f"#/subjects/{quote(subject_id, safe='')}/anchors"
            f"?subtopic={quote(subtopic_id, safe='')}"
        )
        anchor_links.append(
            f'<li><a class="anchor-link" href="{escape(href, quote=True)}" '
            f'data-anchor-id="{escape(anchor_id)}">{anchor_title}</a></li>'
        )

    artifacts_html_parts: list[str] = []
    for artifact in page.get("embedded_artifacts") or []:
        artifact_title = str(artifact.get("title") or "Visual Artifact")
        description = str(artifact.get("description") or "").strip()
        artifact_id = str(artifact.get("artifact_id") or "")
        srcdoc = build_artifact_srcdoc(artifact)
        description_html = (
            f'<p class="muted">{escape(description)}</p>' if description else ""
        )
        artifacts_html_parts.append(
            f'<article class="artifact-card" data-artifact-id="{escape(artifact_id)}">'
            f"<h3>{escape(artifact_title)}</h3>"
            f'<p class="muted mono">{escape(artifact_id)}</p>'
            f"{description_html}"
            f'<iframe title="Visual artifact: {escape(artifact_title)}" '
            f'data-artifact-id="{escape(artifact_id)}" '
            'sandbox="allow-scripts" referrerpolicy="no-referrer" '
            'style="height: 180px;" '
            f'srcdoc="{escape(srcdoc, quote=True)}"></iframe>'
            "</article>"
        )

    anchors_section = (
        '<section class="lesson-card"><h2 class="lesson-section-title">Related Anchors</h2>'
        f'<ul class="anchor-links">{"".join(anchor_links)}</ul></section>'
        if anchor_links
        else ""
    )
    artifacts_section = (
        '<section class="lesson-card"><h2 class="lesson-section-title">Visual Artifacts</h2>'
        f'<div class="artifact-list">{"".join(artifacts_html_parts)}</div></section>'
        if artifacts_html_parts
        else ""
    )
    resize_listener = _EXPORT_RESIZE_LISTENER if artifacts_html_parts else ""
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{escape(title)} — Lesson Page</title>
<style>
{SHARED_CSS_TOKENS}{_LESSON_EXPORT_CSS}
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
{resize_listener}
</body>
</html>
"""
