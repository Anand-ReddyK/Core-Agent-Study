# CS Core Interview Learning System

A long-term, ground-zero learning project for **Databases, OOPS, Operating Systems, and Computer Networks**. It combines interactive teaching, realistic interviews, spaced revision, evidence-based progress, visual HTML lessons, and an editable curriculum.

## Start here

Ask your agent:

- **“Continue.”** → `coach` inspects your state, recommends the next action, and chains to it.
- **“Teach me database foundations.”** → `learn`, with `visualize` automatically when useful.
- **“Interview me on what I’ve studied.”** → `interview`.
- **“Give me a quick revision session.”** → `revise`.
- **“Show my dashboard.”** → `coach` refreshes `artifacts/dashboard.html`.
- **“Add a subtopic.”** → `syllabus` edits and validates the curriculum.

Skills are model-invocable; you do not need to name them during ordinary use. See **`GUIDE.md`** for skill-by-skill examples and illustrated study-flow roadmaps, `AGENTS.md` for routing, and `COMPATIBILITY.md` for OpenCode/Codex/Claude/Antigravity behaviour.

## Verify the installation

```bash
python3 scripts/study.py validate
python3 scripts/study.py sync
python3 -m unittest discover -s tests -v
python3 scripts/study.py suggest
python3 scripts/study.py dashboard
```

Open **`artifacts/dashboard.html`** directly in a browser. No local server is required.

## Milestones

The 0–4 score measures performance in this project, not an employer-published cutoff:

- **Level 2 — Interview Ready:** accurate familiar answer/example or standard solution with a basic follow-up.
- **Level 3 — Prepared:** independent unseen application, reasoning, alternatives, and follow-ups.
- **Level 4 — Expert evidence:** deep synthesis, internals, debugging, trade-offs, and unfamiliar transfer.
- **Safe Target (default):** every core subtopic at level 2 and selected practical subtopics at level 3.
- **Subject milestones:** competency coverage plus gate interviews. Prepared requires spaced gates.
- **Expert:** only after an explicit request.

The research rationale and citations are in the structured source registry (`state/study.db`; `resources.json` is its reproducible compatibility export and `resources.md` is the generated human-readable view).

## Files you can edit

| File | Purpose |
|---|---|
| `curriculum.json` | Subjects → topics → subtopics, prerequisites, outcomes, source IDs, and depth |
| `policy.json` | Session lengths, mastery updates, review intervals, suggestion weights, and anomaly thresholds |
| `RULEBOOK.md` | Human-readable behaviour; numeric values stay in `policy.json` |
| `resources.md` / `resources.json` | Generated human-readable source registry view / reproducible structured compatibility export; authoritative sources and capability metadata live in `state/study.db` |
| `state/study.db` | Authoritative SQLite store for structured state, config documents, progress, sessions/events, flashcards, glossaries, and transactions |
| `curriculum.json`, `policy.json` | Editable authoring inputs; imported into SQLite by `study.py sync` (database documents are authoritative after import) |
| `state/progress.json`, `state/flashcards.json`, `state/activity.jsonl`, `state/current_session.json`, `sessions/YYYY/MM/*.json`, `glossary/<subject>.json` | Derived compatibility exports and migration inputs; regenerate from SQLite with `python3 scripts/migrate_json_to_sqlite.py --export-json` |
| `artifacts/glossaries/<subject>.html` | Generated glossary views linked from the dashboard |
| `artifacts/library/manifest.json` | Reusable visual patterns and fit boundaries |

Do not hand-edit generated `artifacts/dashboard-data.js` or compatibility state exports. Prefer recorder commands over manually changing scores or timestamps. See `STORAGE.md` for schema, transactions, migration, parity checks, and rollback.

```bash
python3 scripts/migrate_json_to_sqlite.py --check
python3 scripts/study.py validate
python3 scripts/study.py dashboard
```

## Glossary

Each subject has an authoritative glossary in `state/study.db` (exported to `glossary/<subject>.json`) holding canonical technical terms, 1–2 sentence definitions, tiers (`must-know`, `recognise`, `incidental`), aliases, discouraged substitutes (`avoid`), source IDs, and introduction/use provenance. It records vocabulary exposure only and never changes mastery or scores.

Agents read the compact index (`glossary list --subject <subject>`), fetch details only when needed (`glossary show` / `glossary search`), record newly taught terms during `learn`/`revise` sessions (`glossary add`), and mark reuse (`glossary use`). `interview`, `coach`, and `syllabus` are read-only for glossary content. Interview scoring never rewards or penalises terminology or wording; only conceptual accuracy matters.

Generated HTML glossary pages live at `artifacts/glossaries/<subject>.html`, use the Sketch Notebook lesson style with search/filter and expandable alias/avoid chips, and are linked from the dashboard. Regenerate them from the SQLite glossary records with `python3 scripts/study.py glossary render [--subject <subject>]`; never hand-edit generated pages.

## Session recorder

```bash
# Gather and record the mandatory lesson preflight
python3 scripts/study.py preflight --target db.foundations.purpose

# Start the lesson (also available with --json structured preflight output)
python3 scripts/study.py start --mode learn --targets db.foundations.purpose

# Save durable material
python3 scripts/study.py note --target db.foundations.purpose --text "A DBMS centralizes integrity, concurrency, recovery, and controlled access."
python3 scripts/study.py flashcard --target db.foundations.purpose --front "Name two guarantees a DBMS adds beyond plain files." --back "Examples: integrity constraints and atomic transactions."

# Record evidence after the learner answers (concept from the preflight blueprint)
python3 scripts/study.py assess --target db.foundations.purpose --concept outcome:db.foundations.purpose:interview_ready --score 2 --kind recall --context formative --question "Why use a DBMS instead of ad-hoc files?" --answer "Correct integrity and concurrency examples; needed a prompt for recovery."

# Close and regenerate state/dashboard
python3 scripts/study.py finish --summary "Covered DBMS purpose; recovery needs reinforcement."
```

Before normal `finish`, run `python3 scripts/study.py verify-session --json --packet /tmp/review-packet.json`, have a fresh read-only reviewer return a JSON result per `workflows/reviewer-contract.md` (`.agents/skills/verify-session/SKILL.md`), and submit `verify-session --reviewer-file /tmp/review-result.json`. New notes/cards/glossary/artifacts begin `draft` and are hidden from trusted views until approved; rejected/high-finding or legacy content is `quarantined`; `finish` refuses missing/changed verification or unresolved high findings atomically (explicit audited `--override --override-reason ... --maintainer ...` closes as `overridden`, never verified; `--interrupted` is safe). Use `correction --reason ... --target ...` after later technical review to mark dependent content stale, flag affected evidence, repair review scheduling, refresh views, and preserve original session/history. See `STORAGE.md` schema v6.

Evidence contexts are explicit and separate from `kind`: `diagnostic` (no mastery/scheduling), `formative`/`immediate_correction` (limited learning effects, no confidence/retention credit), `interview` (independent mastery/confidence), and `retention` (only delayed independent retrieval extends the streak/interval). Prepared evidence requires independent application to an unseen scenario with follow-ups handled. See `RULEBOOK.md` and `STORAGE.md`; audit/recompute legacy evidence with `python3 scripts/study.py recompute-evidence` or `python3 scripts/migrate_json_to_sqlite.py --recompute-evidence`.

`preflight` returns a compact human summary by default and structured JSON with `--json`. `start --mode learn` refuses missing, stale, wrong-depth, or blocked preflights and requires one valid current preflight per target; use `--depth safe|interview-ready|prepared|expert` to make an explicit depth choice and refresh preflight when target/depth/sources change.

Every command has `--help`. Other commands support interviews, milestone gates, revision, pause/resume, interrupted sessions, external study, artifacts, and generic activity.

## Learning graph and anomalies

`state/study.db` stores the canonical timestamped event graph and full session history; `state/activity.jsonl` and `sessions/YYYY/MM/*.json` are derived exports containing the same event IDs. The dashboard visualizes activity and detects:

- repeated interviews without learning/revision;
- subject overfocus or neglect;
- overdue retrieval and stale assessment evidence;
- repeated weak repair attempts.

These signals inform recommendations; they never reduce mastery automatically.

## Visual artifacts

`visualize` uses `artifacts/library/manifest.json` to reuse only fitting code. Mermaid and Highlight.js are vendored locally with licences. Custom visuals are encouraged when a generic pattern does not fit. Each substantial artifact includes source IDs, links, and accessible text equivalents.

## Documentation map

- `GUIDE.md` — skill usage, example requests, and study-flow roadmaps
- `AGENTS.md` — mission, mandatory agent behaviour, and scenario routing
- `RULEBOOK.md` — action and assessment rules
- `resources.json` / `resources.md` — structured source registry compatibility export / generated research and provenance view (authoritative sources in SQLite; manage with `source` commands)
- `COMPATIBILITY.md` — cross-agent design and limitations
- `STORAGE.md` — SQLite schema (v5 verification/quarantine/corrections), transactions, JSON migration/parity, exports, and rollback
- `workflows/reviewer-contract.md` — host-independent independent reviewer result contract and #2/#8 interfaces
- `workflows/` — shared session and interview protocols
- `scripts/study.py` — deterministic recorder, glossary, suggestions, and dashboard data
- `scripts/migrate_json_to_sqlite.py` — idempotent JSON backfill, parity check, and reproducible export
- `tests/` — isolated automated verification
