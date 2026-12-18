---
name: visualize
description: Create a lesson-specific HTML diagram, animation, simulation, or interactive explanation for CS concepts. Use for visual learning requests and automatically from learn/revise when a visual would improve understanding; reuses adaptable snippets without forcing generic components.
---

# Visualize

Design the smallest visual that teaches the current concept well.

## Workflow

1. Read the source registry (`python3 scripts/study.py source list` or generated `resources.md`), the relevant curriculum outcomes, and `artifacts/library/manifest.json`. Check visual-library tooling/licence metadata and validate any technical claim against scoped primary sources.
2. Decide the teaching job: distinguish states, expose movement/order, compare alternatives, manipulate a model, inspect a trace, or practise a problem. Choose a visual only when it serves that job.
3. Select a library pattern only when its `good_for` matches and its `not_good_for` does not. Reuse/import the useful code or copy and adapt it. Build lesson-specific code when necessary. Add a generic pattern only after genuine repeated use.
4. Prefer the right tool, not the largest library:
   - Mermaid for ordinary ER, UML, sequence, state, and flow diagrams.
   - SVG/Canvas/D3/GSAP for custom simulations when their added behaviour justifies them.
   - Highlight.js for meaningful Java/SQL code, KaTeX for meaningful notation, and selectively copied Lucide SVGs for helpful icons.
   Use pinned local assets under `artifacts/vendor` and retain licence notices. Avoid hidden network dependencies.
5. Create the artifact under `artifacts/lessons/<subject>/<subtopic-id>.html` using the shared shell/styles only where they fit. Lessons use the **Sketch Notebook** surface (`artifacts/assets/lesson.css`, `artifacts/assets/lesson.js`, `artifacts/library/templates/lesson-shell.html`); never reuse the dashboard's design system. Include concise controls, labels, accessible text equivalents, reduced-motion handling for animation, and a **Sources** section with source IDs and links.
6. Verify the page with the shared runner, not an ad hoc script or shell pipeline:
   ```bash
   set -euo pipefail
   python3 scripts/verify_lesson.py artifacts/lessons/<subject>/<file>.html \
     --expect-selector "h1" \
     --expect-text "<expected visible text>" \
     --expect-js "document.querySelectorAll('[data-step]').length > 0" \
     --screenshot "artifacts/lessons/<subject>/<file>.png" \
     --dom-output "artifacts/lessons/<subject>/<file>.dom.html" \
     --evidence-out "artifacts/lessons/<subject>/<file>.test-evidence.json"
   ```
   The runner validates local dependencies and JavaScript syntax, uses a detected or `--browser`-configured headless Chrome/Chromium browser, fails nonzero if assertions, console/page errors, DOM result, or requested screenshot/DOM output are missing or empty, and writes schema_version 1 test evidence compatible with `verify-session`. Open the page visually when a browser is available; do not claim an unrun interactive page was visually verified. Never hand-build `file://` URLs for paths containing spaces or replace `verify_lesson.py` with one-off verification scripts.
7. Register any genuinely reusable new snippet in the manifest with purpose, inputs, `good_for`, `not_good_for`, dependencies, and licence/source.
8. If a session is active, link it with the verifier evidence (use separate commands or `set -euo pipefail` so a failed verification never chains into a recorded success):
   ```bash
   set -euo pipefail
   python3 scripts/study.py artifact --target <id> --path artifacts/lessons/<subject>/<file>.html \
     --source <source-id> --test-evidence-file "artifacts/lessons/<subject>/<file>.test-evidence.json" --json
   ```
   Use `--standalone` for a standalone request. Alternatively pass `--attach-target <id> --project-root . --source <source-id>` to `verify_lesson.py` to attach only after verification passes. This logs creation, not learning evidence.
9. Return the artifact path and one short instruction for using it. Resume the invoking `learn` or `revise` workflow; that skill owns session completion.

## Completion

The artifact communicates the intended idea, includes provenance and accessible fallbacks, has no broken local dependencies, and is recorded without inflating mastery.
