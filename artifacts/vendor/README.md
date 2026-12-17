# Vendored visual dependencies

Pinned local assets let lessons work offline and avoid regenerating library code.

| Library | Version | Files | Licence |
|---|---|---|---|
| Mermaid | 12.4.1 | `mermaid/mermaid.min.js`, upstream `package.json` | MIT; see `mermaid/LICENSE` |
| Highlight.js | 11.11.1 | Browser core plus Java/SQL grammars and Atom One Dark CSS | BSD-3-Clause; see `highlightjs/LICENSE` |
| Caveat | OFL variable release | `fonts/caveat-latin.woff2` | SIL OFL 1.1; see `fonts/Caveat-OFL.txt` |
| Kalam | OFL release (400/700) | `fonts/kalam-400-latin.woff2`, `fonts/kalam-700-latin.woff2` | SIL OFL 1.1; see `fonts/Kalam-OFL.txt` |

Mermaid browser bundle: jsDelivr `mermaid/dist/mermaid.min.js`. Highlight.js browser files: `highlightjs/cdn-release` build assets. Fonts are the Google Fonts latin woff2 files used only by the Sketch Notebook lesson surface (`artifacts/assets/lesson.css`); the dashboard uses Geist and never loads them. Source IDs, licence metadata, and documentation links are registered in the authoritative SQLite source registry (`resources.json` is the compatibility export and `resources.md` is generated).

When adding D3, GSAP, KaTeX, Lucide, or another dependency, pin its version, keep only required assets, add its complete licence/notice, and document the addition here and in the visual manifest when relevant.
