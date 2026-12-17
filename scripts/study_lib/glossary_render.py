"""Generated per-subject glossary HTML pages in the Sketch Notebook style."""

from __future__ import annotations

import html
import re
from pathlib import Path

from .common import atomic_text

TIER_LABELS = {
    "must-know": "Must-know",
    "recognise": "Recognise",
    "incidental": "Incidental",
}
TIER_ORDER = ("must-know", "recognise", "incidental")

THEME_INIT_SCRIPT = """    (() => {
      let theme = "warm";
      try {
        const param = new URLSearchParams(window.location.search).get("theme");
        const saved = localStorage.getItem("cs-lesson-theme");
        if (param === "kraft" || param === "night") theme = param;
        else if (saved === "kraft" || saved === "night") theme = saved;
      } catch { /* Storage may be restricted for local files. */ }
      document.documentElement.dataset.lessonTheme = theme;
    })();"""

PAGE_STYLE = """
    .glossary-shell h1 { max-width:16ch; }
    .glossary-hero { margin-bottom:34px; }
    .glossary-toolbar { margin:0 0 30px; padding:20px 22px; }
    .glossary-search-row { display:flex; flex-wrap:wrap; align-items:flex-end; gap:14px 16px; }
    .glossary-field { display:grid; gap:5px; min-width:0; }
    .glossary-search-field { flex:1 1 260px; }
    .glossary-field .field-label { color:var(--accent-dark); font:700 20px/1.1 "Caveat",cursive; }
    .glossary-field input { font-size:18px; }
    .glossary-field select { width:auto; min-width:170px; max-width:100%; font-size:17px; }
    .glossary-reset { flex:none; }
    .glossary-count { margin:14px 0 0; color:var(--muted); font:400 20px/1.3 "Caveat",cursive; }
    .glossary-list { display:grid; grid-template-columns:repeat(auto-fill,minmax(320px,1fr)); gap:22px; margin:0 0 34px; align-items:start; }
    .glossary-card {
      position:relative; isolation:isolate; display:flex; flex-direction:column; gap:12px;
      padding:21px 22px; border:2px solid var(--pencil);
      border-radius:19px 24px 17px 26px / 24px 17px 25px 19px;
      background:var(--paper-card); box-shadow:var(--pencil-shadow);
    }
    .glossary-card::before {
      content:""; position:absolute; inset:5px -5px -5px 5px; z-index:-1;
      border:1px solid color-mix(in srgb, var(--pencil) 38%, transparent);
      border-radius:24px 17px 21px 15px / 16px 23px 17px 25px; pointer-events:none;
    }
    .glossary-card-head { display:flex; align-items:flex-start; justify-content:space-between; gap:10px; }
    .glossary-term { margin:0; font:700 34px/1.05 "Caveat",cursive; letter-spacing:-.01em; overflow-wrap:anywhere; }
    .tier-badge {
      flex:none; display:inline-block; padding:3px 10px; border:1.5px solid var(--pencil);
      border-radius:9px 12px 8px 11px; font:700 15px/1.25 "Kalam",cursive; white-space:nowrap;
    }
    .tier-must-know { background:var(--yellow-wash); color:var(--accent-dark); }
    .tier-recognise { background:var(--blue-wash); color:var(--pencil); }
    .tier-incidental { background:var(--rose-wash); color:var(--pencil); }
    .glossary-definition { margin:0; font-size:18px; line-height:1.55; color:var(--pencil); overflow-wrap:anywhere; }
    .glossary-provenance { display:grid; gap:4px; padding-top:10px; border-top:1.5px dashed color-mix(in srgb, var(--pencil) 35%, transparent); font-size:15px; line-height:1.45; }
    .glossary-provenance p { margin:0; max-width:none; color:var(--pencil-soft); }
    .provenance-label { color:var(--accent-dark); font-weight:700; }
    .glossary-provenance code { background:var(--paper-deep); color:var(--pencil); }
    .glossary-chips { display:grid; gap:10px; margin-top:2px; }
    .chip-group { display:flex; flex-wrap:wrap; align-items:center; gap:8px; }
    .chip-group-label { flex:none; color:var(--muted); font:700 17px/1.2 "Caveat",cursive; }
    .chip-item { display:inline-flex; flex-wrap:wrap; align-items:center; gap:6px; max-width:100%; }
    .chip {
      min-height:31px; padding:3px 11px; border-width:1.5px; border-radius:11px 14px 10px 13px / 13px 10px 14px 11px;
      box-shadow:1px 2px 0 color-mix(in srgb, var(--pencil) 20%, transparent);
      font:700 15px/1.25 "Kalam",cursive; transform:none;
    }
    .chip:hover:not(:disabled) { animation:none; }
    .chip-alias { background:var(--green-wash); color:var(--pencil); }
    .chip-avoid { background:var(--rose-wash); color:var(--accent-dark); }
    .chip[aria-expanded="true"] { border-style:solid; box-shadow:0 0 0 2px color-mix(in srgb, var(--pencil) 18%, transparent); }
    .chip-detail {
      display:inline-block; padding:2px 8px; border-radius:8px;
      background:color-mix(in srgb, var(--paper-card) 75%, var(--paper-deep));
      color:var(--pencil-soft); font-size:14px; line-height:1.4; overflow-wrap:anywhere;
    }
    .glossary-empty-state, .glossary-empty-results { margin:0 0 32px; text-align:center; }
    .glossary-empty-state h2, .glossary-empty-results h2 { margin-bottom:8px; }
    .glossary-empty-state p, .glossary-empty-results p { margin:0 auto 14px; color:var(--pencil-soft); }
    .glossary-empty-results strong { display:block; margin-bottom:6px; font:700 29px/1.15 "Caveat",cursive; }
    .glossary-noscript { margin:0 0 28px; color:var(--muted); font-size:16px; }
    .glossary-sources li { overflow-wrap:anywhere; }
    @media (max-width:760px) {
      .glossary-list { grid-template-columns:1fr; }
      .glossary-search-row { align-items:stretch; flex-direction:column; }
      .glossary-field select { width:100%; }
      .glossary-reset { align-self:flex-start; }
      .glossary-term { font-size:31px; }
    }
    @media (prefers-reduced-motion:reduce) {
      .chip, .glossary-card, .glossary-toolbar { transition:none!important; animation:none!important; }
    }
"""

PAGE_SCRIPT = """
  <script>
    (() => {
      const list = document.getElementById("glossary-list");
      if (!list) return;
      const cards = [...list.querySelectorAll(".glossary-card")];
      const total = cards.length;
      const search = document.getElementById("glossary-search");
      const tier = document.getElementById("glossary-tier");
      const subtopic = document.getElementById("glossary-subtopic");
      const count = document.getElementById("glossary-count");
      const empty = document.getElementById("glossary-empty-results");
      const resets = [...document.querySelectorAll("[data-glossary-reset]")];

      function applyFilters() {
        const tokens = search.value.trim().toLowerCase().split(/\\s+/).filter(Boolean);
        const chosenTier = tier.value;
        const chosenSubtopic = subtopic.value;
        let visible = 0;
        cards.forEach((card) => {
          const haystack = (card.dataset.search || "").toLowerCase();
          const subtopics = (card.dataset.subtopics || "").split(/\\s+/).filter(Boolean);
          const matches =
            (chosenTier === "all" || card.dataset.tier === chosenTier) &&
            (chosenSubtopic === "all" || subtopics.includes(chosenSubtopic)) &&
            tokens.every((token) => haystack.includes(token));
          card.hidden = !matches;
          if (matches) visible += 1;
        });
        count.textContent = `Showing ${visible} of ${total} term${total === 1 ? "" : "s"}`;
        empty.hidden = visible !== 0;
        const active = Boolean(search.value) || chosenTier !== "all" || chosenSubtopic !== "all";
        resets.forEach((button) => { button.disabled = !active; });
      }

      function resetFilters() {
        search.value = "";
        tier.value = "all";
        subtopic.value = "all";
        applyFilters();
        search.focus();
      }

      search.addEventListener("input", applyFilters);
      tier.addEventListener("change", applyFilters);
      subtopic.addEventListener("change", applyFilters);
      resets.forEach((button) => button.addEventListener("click", resetFilters));

      list.addEventListener("click", (event) => {
        const chip = event.target.closest(".chip[data-chip]");
        if (!chip || !list.contains(chip)) return;
        const detail = document.getElementById(chip.getAttribute("aria-controls") || "");
        if (!detail) return;
        const expanded = chip.getAttribute("aria-expanded") === "true";
        chip.setAttribute("aria-expanded", String(!expanded));
        detail.hidden = expanded;
      });

      applyFilters();
    })();
  </script>"""


def esc(value) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def _source_registry(root: Path) -> dict[str, list[str]]:
    path = root / "resources.md"
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8")
    registry: dict[str, list[str]] = {}
    blocks = re.finditer(r"^### \[([A-Z0-9-]+)\]\n(.*?)(?=^### |\Z)", text, re.M | re.S)
    for match in blocks:
        source_id = match.group(1)
        block = match.group(2)
        url_match = re.search(r"^- \*\*URL:\*\*\s*(.+)$", block, re.M)
        if not url_match:
            continue
        urls = [
            part.strip()
            for part in re.split(r"\s+and\s+", url_match.group(1).strip())
            if part.strip()
        ]
        if urls:
            registry[source_id] = urls
    return registry


def _safe_text_list(value) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item) for item in value if isinstance(item, str) and item.strip()]


def _safe_avoid(value) -> list[dict]:
    if not isinstance(value, list):
        return []
    items = []
    for item in value:
        if isinstance(item, dict):
            term = item.get("term")
            why = item.get("why")
            if isinstance(term, str) and term.strip():
                items.append({"term": term, "why": why if isinstance(why, str) else ""})
    return items


def _slug(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-")
    return slug or "unknown"


def _subject_meta(study, subject_id: str) -> tuple[str, str]:
    for subject in study.curriculum.get("subjects", []):
        if subject.get("id") == subject_id:
            return subject.get("title") or subject_id, subject.get("title") or subject_id
    return subject_id, subject_id


def _normalize_entries(data: dict) -> list[dict]:
    entries = []
    for index, entry in enumerate(data.get("terms", []) if isinstance(data, dict) else []):
        if not isinstance(entry, dict):
            continue
        term = entry.get("term")
        definition = entry.get("definition")
        if not isinstance(term, str) or not term.strip():
            continue
        if not isinstance(definition, str):
            definition = ""
        tier = entry.get("tier") if isinstance(entry.get("tier"), str) else ""
        introduced = entry.get("introduced_in")
        introduced_subtopic = ""
        if isinstance(introduced, dict) and isinstance(introduced.get("subtopic"), str):
            introduced_subtopic = introduced.get("subtopic").strip()
        used_in = _safe_text_list(entry.get("used_in"))
        aliases = _safe_text_list(entry.get("aliases"))
        avoid = _safe_avoid(entry.get("avoid"))
        source_ids = _safe_text_list(entry.get("source_ids"))
        entries.append({
            "index": index,
            "term": term,
            "definition": definition,
            "tier": tier,
            "aliases": aliases,
            "avoid": avoid,
            "source_ids": source_ids,
            "introduced_subtopic": introduced_subtopic,
            "used_in": used_in,
        })
    entries.sort(key=lambda item: (item["term"].casefold(), item["term"]))
    return entries


def _search_text(entry: dict) -> str:
    pieces = [entry["term"], entry["definition"], entry["tier"]]
    pieces.extend(entry["aliases"])
    for item in entry["avoid"]:
        pieces.extend([item["term"], item["why"]])
    pieces.append(entry["introduced_subtopic"])
    pieces.extend(entry["used_in"])
    return " ".join(" ".join(piece.split()) for piece in pieces if piece).lower()


def _render_chip(*, entry_index: int, kind: str, position: int, term: str,
                 label: str, description_html: str) -> str:
    detail_id = f"term-{entry_index}-{kind}-{position}-desc"
    chip_class = "chip-alias" if kind == "alias" else "chip-avoid"
    return (
        f'<span class="chip-item">'
        f'<button type="button" class="chip {chip_class}" data-chip '
        f'aria-expanded="false" aria-controls="{detail_id}">{esc(label)}</button>'
        f'<span class="chip-detail" id="{detail_id}" hidden>{description_html}</span>'
        f'</span>'
    )


def _render_entry_card(entry: dict) -> str:
    index = entry["index"]
    term = entry["term"]
    tier = entry["tier"]
    tier_label = TIER_LABELS.get(tier, tier or "Unclassified")
    tier_slug = _slug(tier or "unclassified")
    subtopics = []
    if entry["introduced_subtopic"]:
        subtopics.append(entry["introduced_subtopic"])
    for subtopic in entry["used_in"]:
        if subtopic not in subtopics:
            subtopics.append(subtopic)
    used_html = " ".join(f"<code>{esc(item)}</code>" for item in entry["used_in"])
    if not used_html:
        used_html = '<span class="empty-provenance">Not reused yet</span>'
    introduced_html = (
        f'<code>{esc(entry["introduced_subtopic"])}</code>'
        if entry["introduced_subtopic"]
        else '<span class="empty-provenance">Not recorded</span>'
    )

    chips_parts = []
    if entry["aliases"]:
        chips = "".join(
            _render_chip(
                entry_index=index, kind="alias", position=position, term=term,
                label=alias,
                description_html=(
                    f"Accepted equivalent for <strong>{esc(term)}</strong>."
                ),
            )
            for position, alias in enumerate(entry["aliases"])
        )
        chips_parts.append(
            f'<div class="chip-group" role="group" '
            f'aria-label="Accepted aliases for {esc(term)}">'
            f'<span class="chip-group-label">Aliases</span>{chips}</div>'
        )
    if entry["avoid"]:
        chips = "".join(
            _render_chip(
                entry_index=index, kind="avoid", position=position, term=term,
                label=item["term"],
                description_html=(
                    f"<strong>Avoid for {esc(term)}:</strong> {esc(item['why'])}"
                ),
            )
            for position, item in enumerate(entry["avoid"])
        )
        chips_parts.append(
            f'<div class="chip-group" role="group" '
            f'aria-label="Avoided substitutes for {esc(term)}">'
            f'<span class="chip-group-label">Avoid</span>{chips}</div>'
        )
    chips_html = f'<div class="glossary-chips">{"".join(chips_parts)}</div>' if chips_parts else ""
    subtopic_attr = " ".join(subtopics)
    return (
        f'<article class="glossary-card" data-term="{esc(term)}" '
        f'data-tier="{esc(tier)}" data-subtopics="{esc(subtopic_attr)}" '
        f'data-search="{esc(_search_text(entry))}">'
        f'<div class="glossary-card-head">'
        f'<h2 class="glossary-term">{esc(term)}</h2>'
        f'<span class="tier-badge tier-{esc(tier_slug)}">{esc(tier_label)}</span>'
        f'</div>'
        f'<p class="glossary-definition">{esc(entry["definition"])}</p>'
        f'<div class="glossary-provenance">'
        f'<p><span class="provenance-label">Introduced in</span> {introduced_html}</p>'
        f'<p><span class="provenance-label">Used in</span> {used_html}</p>'
        f'</div>'
        f'{chips_html}'
        f'</article>'
    )


def _render_sources(source_ids: set[str], registry: dict[str, list[str]]) -> str:
    if not source_ids:
        body = "<p>No sources are recorded for this glossary yet.</p>"
    else:
        items = []
        for source_id in sorted(source_ids, key=lambda item: (item.casefold(), item)):
            urls = registry.get(source_id, [])
            links = []
            for url in urls:
                if url.startswith(("http://", "https://")):
                    links.append(f'<a href="{esc(url)}" rel="noopener">{esc(url)}</a>')
                else:
                    links.append(esc(url))
            suffix = " · ".join(links) if links else "No URL registered in the source registry"
            items.append(f"<li>[{esc(source_id)}] — {suffix}</li>")
        body = f"<ul>{''.join(items)}</ul>"
    return (
        '<section class="sources glossary-sources" aria-labelledby="sources-title">'
        '<h2 id="sources-title">Sources</h2>'
        f'{body}'
        '</section>'
    )


def render_glossary_html(study, subject_id: str) -> str:
    """Render one subject's glossary page as a complete offline HTML document."""
    study.require_glossary_subject(subject_id)
    title, _ = _subject_meta(study, subject_id)
    data = study.visible_glossary(subject_id)
    entries = _normalize_entries(data)
    if hasattr(study, "_source_records"):
        registry = {
            record["id"]: list(record.get("urls") or [])
            for record in study._source_records()
            if isinstance(record, dict) and record.get("id")
        }
    else:
        registry = _source_registry(study.root)
    source_ids = {source for entry in entries for source in entry["source_ids"]}

    subtopics = set()
    for entry in entries:
        if entry["introduced_subtopic"]:
            subtopics.add(entry["introduced_subtopic"])
        subtopics.update(entry["used_in"])
    ordered_subtopics = sorted(
        subtopics,
        key=lambda item: (study.order.get(item, 10**9), item.casefold(), item),
    )

    if entries:
        subtopic_options = "".join(
            f'<option value="{esc(item)}">{esc(item)}</option>'
            for item in ordered_subtopics
        )
        cards = "".join(_render_entry_card(entry) for entry in entries)
        total = len(entries)
        main_content = (
            '<section class="glossary-toolbar paper-card" '
            'aria-label="Search and filter glossary terms">'
            '<div class="glossary-search-row">'
            '<label class="glossary-field glossary-search-field" for="glossary-search">'
            '<span class="field-label">Search terms</span>'
            '<input id="glossary-search" type="search" '
            'placeholder="Search term, definition, alias, or subtopic…" '
            'autocomplete="off" spellcheck="false">'
            '</label>'
            '<label class="glossary-field" for="glossary-tier">'
            '<span class="field-label">Tier</span>'
            '<select id="glossary-tier">'
            '<option value="all">All tiers</option>'
            f'<option value="must-know">{TIER_LABELS["must-know"]}</option>'
            f'<option value="recognise">{TIER_LABELS["recognise"]}</option>'
            f'<option value="incidental">{TIER_LABELS["incidental"]}</option>'
            '</select>'
            '</label>'
            '<label class="glossary-field" for="glossary-subtopic">'
            '<span class="field-label">Subtopic</span>'
            '<select id="glossary-subtopic">'
            '<option value="all">All subtopics</option>'
            f'{subtopic_options}'
            '</select>'
            '</label>'
            '<button type="button" class="glossary-reset" data-glossary-reset>Reset</button>'
            '</div>'
            f'<p class="glossary-count" id="glossary-count" aria-live="polite">'
            f'Showing {total} of {total} term{"" if total == 1 else "s"}</p>'
            '</section>'
            f'<section class="glossary-list" id="glossary-list" '
            f'aria-label="{esc(title)} glossary terms">{cards}</section>'
            '<div class="glossary-empty-results paper-card" id="glossary-empty-results" hidden>'
            '<strong>No terms match</strong>'
            '<p>Try a different search, clear a filter, or reset the view.</p>'
            '<button type="button" data-glossary-reset>Clear search and filters</button>'
            '</div>'
            '<noscript><p class="glossary-noscript">Search and filters need JavaScript. '
            'All terms are listed above and remain readable without it.</p></noscript>'
        )
        script = PAGE_SCRIPT
    else:
        main_content = (
            '<section class="glossary-empty-state paper-card" aria-label="Empty glossary">'
            '<h2>No glossary terms yet</h2>'
            f'<p>No terms have been recorded for {esc(title)} yet. '
            'As terms are taught and defined, they will appear here with their '
            'definition, tier, provenance, aliases, and avoided substitutes.</p>'
            '</section>'
        )
        script = ""

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light dark">
  <script>
{THEME_INIT_SCRIPT}
  </script>
  <title>{esc(title)} glossary</title>
  <link rel="stylesheet" href="../assets/lesson.css">
  <style>{PAGE_STYLE}  </style>
</head>
<body>
  <main class="lesson-shell glossary-shell">
    <nav class="lesson-nav" aria-label="Glossary navigation">
      <a href="../dashboard.html"><svg class="sketch-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M19 12.2 4.5 11.8M10.2 5.7 4.4 11.8l5.9 6.1"/></svg>Learning dashboard</a>
      <span class="lesson-context">{esc(title)} · glossary</span>
      <div class="lesson-themes" role="group" aria-label="Lesson colour theme">
        <p>Theme:</p>
        <button type="button" data-theme-option="warm" aria-pressed="true">Warm</button>
        <button type="button" data-theme-option="kraft" aria-pressed="false">Kraft</button>
        <button type="button" data-theme-option="night" aria-pressed="false">Night</button>
      </div>
    </nav>

    <header class="lesson-hero glossary-hero">
      <div class="lesson-intro">
        <h1>{esc(title)} glossary</h1>
        <p class="outcome">Use the <mark>canonical terms</mark> and accepted aliases for {esc(title)} when explaining ideas in your own words.</p>
      </div>
      <aside class="try-note" aria-label="How to use this glossary">
        <span class="note-label"><svg class="sketch-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="m4.2 16.8 1.1-4.4L15.8 2.9c1.1-.9 3.9 1.1 3.3 2.4L8.6 15.8l-4.4 1ZM5.3 12.4l3.3 3.4M14.3 4.5l3.3 3.4M3.1 21.1c4.8-1.3 10.5-.7 17.9.1"/></svg>How to use</span>
        <strong>Say the term, then explain it.</strong>
        <p>Search or filter the list, then open an alias or avoid chip to see why that wording is accepted or discouraged.</p>
        <svg class="sketch-arrow" viewBox="0 0 90 55" aria-hidden="true"><path pathLength="1" d="M82 5C60 2 26 12 16 41m0 0 2-14m-2 14 15-3" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"/></svg>
      </aside>
    </header>

    {main_content}

    {_render_sources(source_ids, registry)}

    <footer class="lesson-footer">Say the canonical term; explain the idea in your own words.</footer>
  </main>
  <script src="../assets/lesson.js"></script>{script}
</body>
</html>
"""


class GlossaryRenderMixin:
    @property
    def glossary_output_dir(self) -> Path:
        return self.root / "artifacts/glossaries"

    def glossary_output_path(self, subject_id: str) -> Path:
        return self.glossary_output_dir / f"{subject_id}.html"

    def render_glossary(self, subject_id: str) -> Path:
        self.require_glossary_subject(subject_id)
        path = self.glossary_output_path(subject_id)
        atomic_text(path, render_glossary_html(self, subject_id))
        return path

    def generate_glossary_pages(self, subject_id: str | None = None) -> list[Path]:
        if subject_id is not None:
            self.require_glossary_subject(subject_id)
            subjects = [subject_id]
        else:
            subjects = [
                subject["id"]
                for subject in sorted(
                    self.curriculum.get("subjects", []),
                    key=lambda item: item.get("order", 0),
                )
            ]
        return [self.render_glossary(subject) for subject in subjects]
