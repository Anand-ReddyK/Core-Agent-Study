---
name: CS Core Learning Workspace
description: A quiet, evidence-first workspace for durable CS interview preparation.
colors:
  canvas: "#F5F5F5"
  surface: "#FFFFFF"
  well: "#F7F7F7"
  line: "#E6E6E6"
  line-strong: "#D9D9DE"
  ink: "#222222"
  ink-soft: "#484850"
  control-text: "#404047"
  muted: "#6B6B73"
  subtle: "#6E6E77"
  brand-orange: "#FD4B23"
  action: "#D6401B"
  on-action: "#FFFFFF"
  orange-dark: "#BD3213"
  avatar-ink: "#98432D"
  series-blue: "#4D98FE"
  series-pink: "#FF84B6"
  success: "#16744B"
  success-wash: "#EAF7EF"
  warning: "#946006"
  warning-wash: "#FFF6E5"
  danger: "#BB3544"
  danger-wash: "#FCEEF0"
  focus: "#0044FF"
  dark-canvas: "#101112"
  dark-surface: "#18191B"
  dark-well: "#212225"
  dark-raised: "#242529"
  dark-line: "#34353A"
  dark-ink: "#F3F3F1"
  dark-muted: "#AAAAB4"
  dark-subtle: "#94949E"
  dark-action: "#E7643F"
  dark-on-action: "#1C0D08"
  dark-orange: "#FF7956"
  dark-series-blue: "#78B4FF"
  dark-series-pink: "#FF9CC4"
  dark-success: "#6DD5A0"
  dark-warning: "#F0BE67"
  dark-danger: "#FF8E9B"
  dark-focus: "#9AB8FF"
typography:
  display:
    fontFamily: "Geist, Arial, sans-serif"
    fontSize: "25px"
    fontWeight: 600
    lineHeight: 1.3
    letterSpacing: "-0.9px"
  title:
    fontFamily: "Geist, Arial, sans-serif"
    fontSize: "16px"
    fontWeight: 550
    lineHeight: 1.35
    letterSpacing: "-0.15px"
  body:
    fontFamily: "Geist, Arial, sans-serif"
    fontSize: "14px"
    fontWeight: 400
    lineHeight: 1.45
    letterSpacing: "0em"
  data:
    fontFamily: "Geist, Arial, sans-serif"
    fontSize: "26px"
    fontWeight: 500
    lineHeight: 1.2
    letterSpacing: "-0.6px"
  label:
    fontFamily: "Geist, Arial, sans-serif"
    fontSize: "11px"
    fontWeight: 500
    lineHeight: 1.4
    letterSpacing: "0em"
  lesson-heading:
    fontFamily: "Caveat, cursive"
    fontSize: "38px"
    fontWeight: 700
    lineHeight: 1.08
    letterSpacing: "-0.008em"
  lesson-body:
    fontFamily: "Kalam, cursive"
    fontSize: "19px"
    fontWeight: 400
    lineHeight: 1.62
    letterSpacing: "0em"
  lesson-code:
    fontFamily: monospace
    fontSize: "15px"
    fontWeight: 400
    lineHeight: 1.65
    letterSpacing: "0em"
rounded:
  panel: "24px"
  metric: "14px"
  well: "10px"
  control: "7px"
spacing:
  unit: "4px"
  control: "8px"
  metric-gap: "12px"
  panel-gap: "16px"
  section-gap: "20px"
  page: "24px"
components:
  button-primary:
    backgroundColor: "{colors.action}"
    textColor: "{colors.on-action}"
    rounded: "{rounded.control}"
    padding: "8px 12px"
    height: "37px"
  button-primary-hover:
    backgroundColor: "{colors.orange-dark}"
    textColor: "{colors.on-action}"
    rounded: "{rounded.control}"
    padding: "8px 12px"
    height: "37px"
  button-secondary:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.control}"
    padding: "8px 12px"
    height: "37px"
  reporting-panel:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.panel}"
    padding: "20px"
  search-input:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.control}"
    padding: "0 10px"
    height: "36px"
  status-success:
    backgroundColor: "{colors.success-wash}"
    textColor: "{colors.success}"
    rounded: "{rounded.control}"
    padding: "3px 6px"
---

# Design System: CS Core Learning Workspace

## Overview

**Creative North Star: "The Quiet Evidence Ledger"**

The workspace feels like a precise learning ledger rather than a motivational landing page. In the light theme, opaque white reporting surfaces sit inside a pale neutral canvas; in the dark theme, charcoal surfaces and inset wells create the same hierarchy without mechanical inversion. Thin outlines, spacing, and type weight establish hierarchy before decoration does. The supplied neutral/orange reporting language is authoritative, but its content is entirely CS learning: competencies, sessions, reviews, milestones, and visual lessons.

The interface is dense because it supports repeated study decisions, not because density is a goal itself. Functional text stays readable, controls use familiar affordances, and every visualization answers a learning question. Orange marks the next action and Databases, pink marks revision/OOPS, blue marks interviews/OS, and green marks Computer Networks and positive states.

**Key Characteristics:**
- Evidence before visual excitement: no reading activity is presented as mastery.
- Quiet structure: neutral canvas, opaque surfaces, thin outlines, and restrained radii.
- Readable compactness: functional metadata remains legible at desktop and mobile sizes.
- Real controls only: navigation, downloads, filters, dialogs, and chart controls have concrete behaviour.

## Colors

The palette is predominantly neutral, with orange reserved for action and a small set of series and semantic colours for learning data.

### Primary
- **Action Orange** (`{colors.action}`): filled primary actions such as Study next. **Brand Orange** (`{colors.brand-orange}`) identifies the brand, Databases, learning series, and target progress.
- **Orange Dark** (`{colors.orange-dark}`): primary-action hover state.

### Secondary
- **Series Blue** (`{colors.series-blue}`): interviews and Operating Systems.
- **Series Pink** (`{colors.series-pink}`): revision and OOPS.

### Tertiary
- **Evidence Green** (`{colors.success}`): Computer Networks, positive comparisons, and passed gates.
- **Warning Amber** (`{colors.warning}`): due reviews and non-punitive learning signals.
- **Signal Red** (`{colors.danger}`): weak evidence or negative states; never used decoratively.

### Neutral
- **Canvas** (`{colors.canvas}`): outer workspace and integrated sidebar.
- **Surface** (`{colors.surface}`): main application surface and outlined reporting panels.
- **Well** (`{colors.well}`): quiet inset explanations and empty/secondary regions.
- **Ink / Muted / Line** (`{colors.ink}`, `{colors.muted}`, `{colors.line}`): primary content, secondary content, and structural borders.

### Dark theme
- **Dark Canvas / Surface / Well / Raised** (`{colors.dark-canvas}`, `{colors.dark-surface}`, `{colors.dark-well}`, `{colors.dark-raised}`): outer navigation, workspace and panels, inset regions, and overlays. These are composed elevation steps, not inverted light colors.
- **Dark Ink / Muted / Subtle** (`{colors.dark-ink}`, `{colors.dark-muted}`, `{colors.dark-subtle}`): primary, secondary, and metadata text with explicit contrast on charcoal surfaces.
- **Dark Action** (`{colors.dark-action}`) uses **Dark On Action** (`{colors.dark-on-action}`) for readable button lettering. Dark series and semantic colors are brighter than their light counterparts; their wash backgrounds remain dark and restrained.

The navbar's moon/sun button switches themes and stores `light` or `dark` in local storage under `cs-theme`. With no saved choice, the dashboard follows `prefers-color-scheme` and responds to system changes. An early head script applies the resolved theme before paint; native controls use the matching `color-scheme`. Charts, milestones, tables, dialogs, notifications, selection, focus, and the mobile drawer all consume the same semantic CSS variables.

**The Orange Restraint Rule.** Orange belongs to the next useful action and its directly related data, never to general decoration or a coloured page background.

**The Composed Dark Theme Rule.** Remap semantic roles and test real states; never invert the page mechanically or leave hard-coded light surfaces in generated content.

## Typography

**Display, Body, Data, and Label Font:** Geist, loaded from the confirmed Google Fonts stylesheet, with Arial and generic sans-serif fallbacks. The dashboard remains usable offline through its fallbacks.

**Character:** One compact sans-serif family carries navigation, prose, controls, and tabular data. Hierarchy comes from deliberate role size, weight, spacing, and tone—not a second display family.

### Hierarchy
- **Display:** page heading only; compact rather than marketing-scale.
- **Title:** panel headings and key dialog titles.
- **Body:** ordinary help, detail, and explanatory text, with prose kept to a comfortable measure.
- **Data:** KPI values, counts, percentages, and amounts; tabular numerals for alignment.
- **Label:** filters, axes, metadata, badges, and supporting descriptions. Functional labels do not fall below the implemented readable compact scale.

**The Functional Text Rule.** Increase legibility before adding visual emphasis. Functional labels and metadata have an implemented 11px minimum; ordinary explanatory text is larger. Metadata may be secondary, but it must remain readable without browser zoom.

## Layout

At desktop widths, a fixed integrated sidebar sits beside a large white workspace inset from the viewport edges. The workspace contains a utility bar, page heading and actions, overview controls, four KPI cards, a two-column learning chart/subject-balance row, milestone summaries, recommendations and signals, a competency table, and activity/visual-lesson panels.

- **1500px and above:** wider sidebar and channel panel, increased page padding and KPI data size.
- **901–1150px:** narrower sidebar and reduced page padding; milestone cards move to two columns.
- **1050px and below:** KPI cards move to two columns and paired panels stack.
- **900px and below:** fixed sidebar becomes a modal navigation drawer; workspace remains inset.
- **700px and below:** chart and subject balance stack, filters wrap, and paired panels become single-column.
- **550px and below:** reduced page padding, heading actions occupy their own row, KPI cards remain in two columns, and global search is hidden while table search remains.

Tables preserve their columns inside a labelled keyboard-focusable horizontal scroll region. The page itself never scrolls horizontally.

## Elevation & Depth

Depth is primarily tonal and structural: opaque surfaces, inset wells, and one-pixel outlines. Light KPI cards use a very shallow resting shadow (`0 2px 4px rgba(0,0,0,.024)`); dark KPI cards use a slightly more visible soft shadow. Tooltips, popovers, and dialogs use a contextual overlay shadow, with stronger dark-theme elevation rather than lighter artificial surfaces everywhere.

**The Outline-First Rule.** Do not add shadows around every panel. Elevation is reserved for overlays and the established KPI treatment.

## Shapes

Large reporting panels use generous rounded corners; KPI shells, inset wells, controls, badges, and dialogs use progressively smaller radii. This creates a clear container hierarchy without pill-shaped everything or decorative clipping. Chart bars and progress tracks use small rounded ends and white segment gaps.

## Components

### Buttons
- **Primary:** Action Orange with white text in the light theme and near-black text in the dark theme, used for Study next and other genuinely primary local actions. Hover deepens in light mode and brightens in dark mode.
- **Secondary:** theme-matched control surface with a thin neutral outline, used for downloads, pagination, and dialog alternatives.
- **States:** solid high-contrast keyboard focus outline, subdued disabled state, and no decorative empty action.

### Theme Toggle
A 33px square navbar icon button uses the same moon/sun outline-icon family as the rest of the workspace. Its accessible name and tooltip name the destination theme, `aria-pressed` records dark state, and the mobile header retains the control. No toast or learning event is created.

### KPI Cards
White outer shell, muted icon-and-label row, information button, and white inset well. Values, a segmented tick strip, and a comparison line share a baseline. Information buttons explain the metric and tick scale in a native dialog.

### Reporting Charts
Stacked bars use learning-orange, revision-pink, and interview-blue. A green assessment-count line uses a separate numeric Y-axis so counts are never presented as minutes. Bars support hover, touch, and keyboard focus with exact tooltips. Legend controls toggle only chart presentation and retain one visible series. Current partial periods use diagonal stripes and a NOW label; future results are never fabricated. Chart geometry adapts to narrow containers instead of shrinking axis labels.

### Study Consistency
Current streak, longest streak, and all-time active days count only local days with positive finished-session or external-study time. A current streak may extend through yesterday while today is still unfinished. The 52-week GitHub-style heatmap uses a full-history daily summary independent of the recent-activity display cap. Five neutral-to-green levels represent 1–29, 30–59, 60–89, and 90+ active minutes; tooltips provide exact learning, revision, interview, total, and assessment figures. Day cells support roving arrow-key navigation, and small screens scroll horizontally.

### Subject Balance
Four subject rows show share and active minutes over striped tracks with coloured fills and endpoint markers. The total counts each session once; multi-subject sessions divide time evenly for allocation.

### Competency Table
Compact search, subject/depth/evidence filters, mastery sorting, and five-row pagination. Rows expose detail dialogs with outcomes, evidence, notes, and sources. Empty results explain the problem and offer Clear filters.

### Navigation
Grouped text-and-outline-icon links with a neutral active fill. Mobile navigation uses a labelled drawer button. Breadcrumbs and workspace identity remain static when no switcher exists.

### Dialogs and Popovers
Native modal dialogs handle metric information, subtopic evidence, study handoff, help, and mobile navigation. Escape closes overlays, focus stays within native dialogs, and focus returns to the trigger. Notifications use a populated non-modal panel with Mark all read.

### Activity and Visual Lessons
Recent activity uses compact chronological rows, not large cards. Visual lessons are local HTML links with accessible empty states. Neither creates mastery evidence by itself.

## Do's and Don'ts

### Do:
- **Do** preserve learning content, working controls, data relationships, and source provenance when refining visuals.
- **Do** derive all period KPIs, charts, and channel totals from one activity dataset.
- **Do** keep functional labels readable and numeric data tabular.
- **Do** provide keyboard operation, visible focus, accessible names, and reduced-motion behaviour.
- **Do** keep both themes composed and verify computed contrast for text, controls, semantic washes, and generated SVG content.
- **Do** refresh generated dashboard data through `python3 scripts/study.py dashboard`.

### Don't:
- **Don't** introduce sales figures, imaginary customers, or unrelated example widgets into this learning workspace.
- **Don't** imply that HTML can start an agent session or that opening a lesson proves mastery.
- **Don't** use glass surfaces, spotlit dark feature cards inside the light theme, purple gradients, oversized marketing headings, or decorative controls.
- **Don't** mechanically invert colors, hard-code light surfaces in generated markup, hide essential text in tiny type, or make colour the only status label.
- **Don't** hand-edit generated `artifacts/dashboard-data.js`.

---

# Lesson Surface: Sketch Notebook

This is a **separate design system** for HTML lessons (`artifacts/lessons/`), the flashcard practice page (`artifacts/flashcards.html`), and generated glossary pages (`artifacts/glossaries/<subject>.html`). It never applies to the dashboard, and the dashboard's Quiet Evidence Ledger styles never apply to lessons. Shared assets live in `artifacts/assets/lesson.css` and `artifacts/assets/lesson.js`; the canonical shell is `artifacts/library/templates/lesson-shell.html`; the direction contracts are `.impeccable/surfaces/lessons.md` and `.impeccable/surfaces/flashcards.md`.

## Overview

**Creative North Star: "Sketch Notebook"**

A lesson feels like a talented designer sketched it in a warm notebook: slightly wobbly pencil borders, uneven corner radii, hard offset pencil shadows, light marker washes, and handwritten type. The imperfection is deliberate and lives on containers, borders, arrows, and annotations; lesson text itself stays legible and technically precise. Warm, conversational, and human, never childish or sloppy.

## Themes

Every lesson page and the flashcards page ship a **tri-theme switcher** in the top navigation (Warm / Kraft / Night). The choice persists per browser under `cs-lesson-theme`; a `?theme=kraft|night` query parameter deep-links a theme; each page's `<head>` sets `data-lesson-theme` on `<html>` before the stylesheet loads to prevent theme flash. All themes remap the same token roles in `lesson.css` — ink, paper, washes, code colours, shadows — so components never hard-code a theme colour. Mermaid diagrams re-render with theme-matched variables on switch. Printing always uses the Warm stock.

## Colors

Every token below exists per theme; the Warm values are canonical.

- **Paper** `#EFE7D4` (Warm): page background, layered with a deterministic first-party texture (`artifacts/assets/paper-noise.png`; texture is dropped in Night). Kraft `#C9AB80`, Night `#241F19`.
- **Paper Deep** `#E4D9BF` (Warm): code blocks and quiet recessed regions. Kraft `#B8976B`, Night `#1B1712`.
- **Paper Card** `#F7F1E1` (Warm): note and card surfaces. Kraft `#DBC19B`, Night `#2D2721`.
- **Pencil** `#2A2620` (Warm): primary ink and sketch strokes; becomes the light cream `#EDE3D0` in Night. Translucent pencil usages use `color-mix(in srgb, var(--pencil) N%, transparent)`, never a hard-coded rgba.
- **Pencil Soft / Muted** `#57504A`, `#665D50` (Warm): secondary text and captions.
- **Accent Terracotta** `#B93E0D` (Warm, dark `#8A320C`): one bold accent for highlights, links, and primary actions; `--on-accent` carries text on it. Night lightens to `#E08A5E` with dark `#EFA87E` for links on the dark ground.
- **Marker Washes**: yellow `#F3DC93`, blue `#C8DEEC`, green `#D5E4C6`, rose `#EFD2BC` (Warm) used like highlighter passes; Kraft and Night remap them to deeper/darker tints of the same hues.
- **Focus Blue** `#1D4ED8` (Night `#86B0F7`): keyboard focus only.
- **Code colours** are theme tokens (`--code-keyword`, `--code-string`, `--code-number`, `--code-title`, `--code-comment`, `--code-meta`), never literals.

No pure white or black and no saturated colours beyond the accent. Warm and Kraft declare `color-scheme: light`; Night declares `color-scheme: dark`.

## Typography

- **Heading and annotation font:** Caveat, with a cursive fallback. Used for h1–h3, margin notes, captions, flashcard prompts, and button-scale annotations.
- **Body font:** Kalam, with a cursive fallback. Used for prose, lists, inputs, and controls.
- **Code font:** monospace (the platform's monospace family; DejaVu Sans Mono on this Linux system).
- All three are local: Caveat and Kalam are vendored as woff2 under `artifacts/vendor/fonts` with their OFL licences; no network font request is needed under `file://`.

## Layout and Shapes

Loose, organic, asymmetric. The hero pairs an oversized handwritten heading with a rotated "try this first" note. Concept blocks alternate slight rotation and alignment; visual blocks drift right; sources and flashcards sit off-centre. Containers use uneven radii (for example `19px 24px 17px 26px / 24px 17px 25px 19px`), 2px pencil borders, a second offset outline, and hard shadows such as `3px 4px 0 rgba(41,37,36,.17)`. Dashed borders mark sketched sub-regions. Responsive rules flatten rotation and widths below 760px, and print removes transforms and shadows.

## Motion

Restrained and playful: hand-drawn arrows draw in with `stroke-dashoffset`, buttons wobble briefly on hover, and interactive step traces advance one state at a time with Previous/Next controls and a text equivalent. All motion is removed under `prefers-reduced-motion: reduce`.

## Components

- **Lesson shell:** dashboard back-link, subject context line, tri-theme switcher, hero, concept blocks, visual block, sources, footer.
- **Flashcard:** `<details>` recall prompt with dashed answer divider and a rose misconception note.
- **Comparison grid:** rotated marker-wash cards comparing alternatives.
- **Step sequence:** accessible staged trace with controls, live position, and a full text equivalent.
- **Flashcard practice tray** (`artifacts/flashcards.html` + `assets/flashcards.js`): smart-group buttons with live counts (due-now, due-soon, weak recall, brand-new, at-risk, mixed-20 — thresholds from `policy.json`), subject quick buttons, cascading subject/topic/subtopic selects, a single-card cycle with Show answer and practice-only Again/Good marks in localStorage, and a round summary. Data comes from generated `artifacts/flashcards-data.js`; the page never writes learning evidence.
- **Glossary pages** (`artifacts/glossaries/<subject>.html`): generated from the SQLite glossary records (exported to `glossary/<subject>.json`) in the Sketch Notebook lesson style, with search/filter, tier labels, source links, and expandable alias/avoid chips. They link back to the dashboard and never act as mastery evidence.
- **Mermaid diagrams:** sketch theme with Kalam labels and pencil strokes, re-themed on switch.
- **Code blocks:** paper-deep panels with pencil borders and theme-token Highlight.js colours.

## Do's and Don'ts

### Do:
- **Do** keep the roughness on the frame: borders, shadows, arrows, rotations, and annotations.
- **Do** keep body text highly readable and all interactive controls keyboard accessible.
- **Do** load fonts locally and open lessons directly from `file://`.
- **Do** include a Sources section with registered source IDs for substantial lessons.

### Don't:
- **Don't** apply lesson styles to the dashboard or dashboard styles to lessons.
- **Don't** hard-code theme colours, rgba pencil values, or light surfaces inside lesson markup or generated diagrams — every lesson colour follows the active theme's tokens.
- **Don't** use saturated colours, pure white/black, or clean geometric sans-serifs; Night is the lesson system's own warm dark rendition, not a mechanical inversion and not a licence for a dashboard dark mode.
- **Don't** rotate body paragraphs or long text blocks enough to hurt reading.
- **Don't** leave a temporary preview lesson behind or treat opening a lesson as mastery evidence.
