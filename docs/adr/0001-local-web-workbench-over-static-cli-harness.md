# Local Web Workbench over Static CLI Harness

We moved from an external coding-agent CLI harness delivering static HTML/`data.js` files (historical `PRODUCT.md` and `AGENTS.md`, now under `archive/legacy/`) to a local-first web workbench (`FastAPI` + `LangGraph` backend, `React` + `TypeScript` + `Vite` frontend, `SQLite` persistence). External IDE harnesses dragged large generic system prompts onto every session, forced brittle CLI workarounds (`preflight` gates, `verify_lesson.py` disk checks, double JSON exports), and prevented direct UI controls or in-loop checkpoints.

## Considered Options

- **Keep external coding harness + static HTML**: Rejected due to prompt bloat, high friction for menial actions, and inability to embed live interactive agent flows.
- **Server-rendered Python UI (HTMX/FastHTML)**: Rejected because rich split-pane lesson canvases, interactive state-machine visualizations, and inline model pickers are cleaner in React/TypeScript.

## Consequences

- `backend/` and `frontend/` live in the same monorepo. After core web migration, the complete legacy harness moved to cold storage under `archive/legacy/`; ADR-0005 records that boundary and the historical material not migrated into the web store.
- LLM and Web Search API keys are configured in-app and stored locally in git-ignored SQLite settings rather than relying on an IDE harness subscription.
