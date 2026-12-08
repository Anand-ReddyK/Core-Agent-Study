# Visual snippet library

Read `manifest.json` before selecting a pattern. This is a workshop of adaptable code, not a design-system prison.

Lessons use the **Sketch Notebook** surface: warm paper, dark pencil, terracotta accents, light marker washes, uneven borders, offset pencil shadows, Caveat headings, and Kalam body copy. The dashboard has a separate design system and must not inherit these styles. Handwriting fonts are vendored under `artifacts/vendor/fonts` with their licences; `lesson.css` loads them locally for `file://` use.

## Reuse rules

1. Name the teaching job before choosing a pattern.
2. Check both `good_for` and `not_good_for`.
3. Import shared CSS/JS when useful; copy only the useful snippet when import/modularization adds friction.
4. Modify structure, styling, and behaviour to fit the lesson. Do not preserve a generic abstraction at the cost of clarity.
5. Prefer native HTML and accessible fallbacks. Every animated trace needs a readable text equivalent and reduced-motion handling.
6. Vendor third-party dependencies with version and licence notices. Avoid runtime CDN dependence.
7. Add a new manifest entry only after a pattern has genuine repeated use. Record inputs, fit boundaries, dependencies, and sources.

`templates/lesson-shell.html` and the snippets intentionally live at the same directory depth as `artifacts/lessons/<subject>/`, so their `../..` asset paths can be adapted directly after copying.
