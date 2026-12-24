# Spec 1: Workbench Foundation, Multi-Subject Store & Legacy Migration

- **GitHub Issue**: `#12`
- **Status**: Implemented; legacy harness retired to `archive/legacy/`

> Retirement note: the requirements below are the original migration contract. Core-data parity was verified, but full event/audit/trust/artifact parity was not; ADR-0005 therefore keeps the complete harness in cold storage. The archived migrator must not run against an evolving workbench database because it can overwrite newer edits.

## Problem Statement

The learning system currently runs through external coding-agent CLI harnesses and delivers progress, flashcards, and glossaries as static HTML files opened from disk. Those harnesses inject large unrelated system prompts onto every interaction, force brittle CLI workarounds (such as preflight locks and double-exported JSON/JS views), and require an LLM turn even for routine actions like updating notes or reviewing flashcards. At the same time, the system is tightly coupled to four hardcoded CS Core subjects (`db`, `oop`, `os`, `cn`) and a single global interview rubric, making it impossible to create isolated **Subjects** (such as Python prep or Rubik's Cube) with their own goals, progressions, and schedules.

## Solution

Build the local-first web workbench foundation (Python backend API + TypeScript React frontend backed by SQLite) that decouples the entire learning model into isolated **Subjects**, each owning its own curriculum tree, **Subject Goal**, **Mastery Milestones**, **Study Cadence**, sources, **Knowledge Packs**, **Visual Artifacts**, **Lesson Pages**, notes, flashcards, glossary, and session history. Migrate all existing CS Core progress, flashcards, notes, sources, and **Knowledge Packs** losslessly into the new workbench store while leaving legacy CLI scripts intact during transition, and expose deterministic UI workflows for all non-LLM CRUD and flashcard-review actions.

## User Stories

1. As a learner, I want a local-first web workbench running on my machine with a backend API and browser UI, so that I have full control over my study experience without external IDE harness overhead.
2. As a learner, I want a Home Hub listing all my **Subjects** alongside high-level progress and activity, so that I can jump into whichever area I want to study.
3. As a learner, I want each **Subject** to operate as a completely isolated workspace, so that studying Python or Rubik's Cube never mixes notes, flashcards, or milestones with Databases or Operating Systems.
4. As a learner, I want to create a new **Subject** manually via UI forms or JSON import with its own **Subject Goal** (why I am learning it, urgency, optional target timeline), **Study Cadence**, and **Subject Profile**, so that I can start new tracks anytime.
5. As a learner, I want each **Subject** to define its own **Mastery Milestones** (custom named levels, target numeric thresholds `1–4` per subtopic/tier, and outcome descriptions), so that progression matches my actual goal rather than a hardcoded interview rubric.
6. As a learner, I want my existing four CS Core subjects (`db`, `oop`, `os`, `cn`) migrated into separate **Subjects** with their current Safe Target **Mastery Milestones** preserved, so that I lose zero learning history.
7. As a learner, I want my existing 81 subtopics, prerequisite links, mastery/confidence/evidence records, flashcards, subject glossaries, 34 sources, approved **Knowledge Packs**, and markdown notes migrated idempotently, so that I can re-run or verify migration safely.
8. As a learner, I want legacy CLI scripts and canonical root data files left intact while the new workbench is built, so that nothing breaks before full web parity is reached.
9. As a learner, I want to browse and edit a **Subject**'s curriculum tree (Topics, Subtopics, prerequisites, target milestones) directly in the UI without invoking an LLM, so that structural edits are instant and deterministic.
10. As a learner, I want to view, create, edit, and delete notes for any subtopic directly in the UI, so that I can refine my own explanations anytime without burning tokens.
11. As a learner, I want an interactive flashcard review deck scoped to the active **Subject** (or due across subjects) where clicking a 0–4 recall rating immediately updates spaced-repetition intervals, so that daily flashcard review requires zero LLM calls.
12. As a learner, I want to browse and edit each **Subject**'s terminology glossary and source registry directly in the UI, so that canonical terms and sources stay clean and auditable.
13. As a learner, I want the schema to include first-class storage for **Session Turns**, **Session Summaries**, **Teaching Anchors**, **Visual Artifacts**, **Lesson Pages**, and the active **Recommendation Board**, so that downstream agent specs build on a single unified store.
14. As a learner, I want routine session lifecycle controls (create, pause, resume, close, switch **Subject**) handled by direct UI buttons and REST endpoints, so that the workbench stays fast and predictable.

## Implementation Decisions

- **Monorepo Layout**: Place the Python FastAPI + LangGraph backend and React + TypeScript + Vite frontend in dedicated sibling directories within the existing repository, configuring the frontend dev server to proxy API requests to the backend and allowing the backend to serve the built SPA statically when present.
- **Keep vs. Shed Legacy Rules**: Preserve core domain math (EWMA mastery, five evidence contexts, confidence calculation, spaced-repetition intervals, curriculum prerequisite DAG, source registry, **Knowledge Packs**, and subject glossaries). Drop CLI-harness workarounds in the new workbench (static `data.js`/JSON double-exports, `preflight` CLI gates, static-HTML disk verification gates, and blocking finish gates for Phase 1).
- **Isolated Multi-Subject Domain Schema**: Replace hardcoded `db`/`oop`/`os`/`cn` and `safe_practical`/`interview_ready` assumptions with a `subjects` model holding `goal` (purpose, urgency, target completion date, coaching profile), `cadence` (desired study frequency, target session duration), and configurable `milestones` definitions; scope topics, subtopics, prerequisites, sources, notes, flashcards, glossaries, **Knowledge Packs**, **Visual Artifacts**, **Lesson Pages**, and sessions by `subject_id`.
- **Upfront Memory & Artifact Tables**: Include normalized tables for `sessions`, `session_turns`, `session_summaries`, `teaching_anchors`, `visual_artifacts`, `lesson_pages`, and the single-row/per-scope active `recommendation_board` alongside the LangGraph SQLite checkpoint store.
- **Idempotent Migration Module**: Provide a deterministic migration module that reads the existing SQLite store and root data assets, maps the four CS Core subjects into isolated **Subjects** with Safe Target **Mastery Milestones**, preserves all historical evidence/cards/notes/packs/sources, and can be safely re-executed against a copy or fresh database.
- **Deterministic REST API Surface**: Expose REST endpoints under `/api/health`, `/api/subjects/*`, `/api/curriculum/*`, `/api/notes/*`, `/api/flashcards/*`, `/api/glossaries/*`, `/api/sources/*`, and `/api/sessions/*` with Pydantic request/response contracts.
- **Frontend Foundation**: Build the React UI with Tailwind CSS, `@base-ui/react` primitives, `lucide-react` icons, and `react-markdown`, organized around a Home Hub and Subject-scoped workspaces (Dashboard/Curriculum Tree, Notes, Flashcard Deck, Glossary/Sources).

## Issues

| GitHub | Issue Name | What It Tackles | Considered Done When |
|---|---|---|---|
| `#17` | Workbench Monorepo & SQLite Schema | Scaffold the Python FastAPI backend and React + TypeScript + Vite frontend with `/api` proxy, health endpoint, LangGraph SQLite checkpointer wiring, and full multi-**Subject** SQLite schema (including **Session Turns**, **Session Summaries**, **Teaching Anchors**, **Visual Artifacts**, **Lesson Pages**, and **Recommendation Board**). | Health endpoint returns `200`, frontend dev server builds and proxies `/api`, and SQLite initializes cleanly with all tables, foreign keys, and indexes. |
| `#18` | Legacy Study Data Migration | Build an idempotent migrator that imports the 4 CS Core **Subjects** (preserving Safe Target **Mastery Milestones**), 81 subtopics, mastery/evidence history, flashcards, sources, **Knowledge Packs**, subject glossaries, and markdown notes from the legacy store without altering legacy scripts. | Running migration on a copy of the existing database retains 100% of historical progress, cards, packs, sources, and notes with passing parity assertions. |
| `#19` | Subject Workspace & Deterministic CRUD APIs | Implement REST endpoints scoped by `subject_id` for **Subjects**, **Subject Goals**, **Mastery Milestones**, **Study Cadence**, curriculum topics/subtopics/prerequisites, notes, 0–4 flashcard SRS reviews, sources, and subject glossaries. | All CRUD and SRS review endpoints pass HTTP seam tests with strict **Subject** isolation and accurate spaced-repetition scheduling updates. |
| `#20` | Home Hub & Subject Workspace UI | Build the React Home Hub, Subject switcher/creator modal, curriculum prerequisite tree, note viewer/editor, glossary/source browser, and interactive flashcard review deck using direct REST calls (zero LLM calls). | User can create/switch isolated **Subjects**, edit curriculum/notes, and review due flashcards end-to-end in the browser. |

## Testing Decisions

- **Testing Philosophy**: Test observable external behavior through public seams only; assert against concrete expected domain outcomes rather than internal SQL queries or private helpers.
- **Primary Seams**:
  - *Backend HTTP Seam*: FastAPI test client exercising REST endpoints against a real temporary SQLite database (including migrated copies of existing study data).
  - *Frontend UI Seam*: React integration tests driving Home Hub, Subject creation, note editing, and flashcard review workflows against mocked or test-server HTTP boundaries.
- **Modules Tested**: SQLite store/migration module, Subject/Curriculum/SRS REST APIs, and React Home Hub / Workspace views.
- **Prior Art**: Follows the existing repository's integration-style SQLite/evidence test patterns and the reference project's FastAPI `TestClient` suite.

## Out of Scope

- LLM provider configuration, streaming chat runtime, and Model Picker UI (covered in Spec 2).
- `research` agent, web search tools, strict **Knowledge Pack** gate, and AI Curriculum Builder (covered in Spec 3).
- `coach`, `learn`, `revise`, and `interview` agent graphs (covered in Spec 4).
- `visualize`, **Visual Artifacts**, **Lesson Pages**, and Phase 2 live verification (covered in Spec 5).
- Deleting or refactoring legacy CLI scripts before web parity is verified.

## Further Notes

- Respects `GLOSSARY.md` and ADRs `0001-local-web-workbench-over-static-cli-harness` and `0004-isolated-subjects-and-goal-driven-milestones`.
