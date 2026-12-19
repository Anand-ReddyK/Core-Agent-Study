# CS Core usage guide

A practical guide to the study and research skills and how they fit together. You can ask naturally; naming a skill is optional. Launch your agent from the project root so it discovers the curriculum, recorder, and project instructions.

## Fastest start

1. Say **“Continue. I have 30 minutes.”**
2. Let `coach` inspect active sessions, due reviews, weak evidence, prerequisites, and subject balance.
3. Follow the selected `learn`, `revise`, or `interview` workflow. Answer in your own words before requesting a model answer.
4. Finish or deliberately pause the session. Scored evidence and the dashboard update through `scripts/study.py`; merely reading a lesson does not increase mastery.

Open `artifacts/dashboard.html` for current evidence, recommendations, activity, visual lessons, and the condensed version of this guide.

## Skill directory

### `research` — build trusted teaching packs

- **What it does:** curates primary sources and builds validated, independently reviewed knowledge packs for curriculum targets; publishes reviewed revisions and propagates stale/correction invalidation.
- **Use when:** creating or refreshing canonical teaching content, auditing provenance/freshness, or when a target has no current trusted pack.
- **Example:** “Research and publish a reviewed pack for db.foundations.purpose using PostgreSQL 19 primary docs.”
- **Good to know:** packs are subtopic-level and authoritative in `state/study.db`; review requires a fresh independent reviewer (`workflows/knowledge-pack-contract.md`) and maintainer publish with explicit identity. Before learn/revise/interview, `readiness --target <id> --mode <m>` checks the trusted pack, trusted teaching counts, non-teaching quarantine counts, taught ledger, and scope/terminology context; when missing/untrusted/stale/draft/quarantined, the agent automatically runs the research workflow (including a fresh independent read-only reviewer, never self-approving, and maintainer publish), then reloads readiness. Quarantined/draft/stale material is NOT teaching material. Provisional learn is disabled by default; durable work cannot verify/finish normally without a trusted pack. See `KNOWLEDGE_PACKS.md`.

### `coach` — decide and coordinate

- **What it does:** inspects current progress and session state, explains the best next action, then hands off to the right study skill.
- **Use when:** starting studying, saying “continue”, returning after a gap, requesting progress/dashboards, balancing subjects, or recovering an interrupted session.
- **Example:** “Continue. I have 25 minutes and want to make progress on databases.”
- **Good to know:** a recommendation or dashboard refresh is not learning evidence. Ask “what next?” for a recommendation only, or “start studying” to continue into it.

### `learn` — understand and apply

- **What it does:** records a mandatory lesson preflight (outcomes, prerequisites, canonical sources, glossary/notes context, scope, assessment blueprint, pacing, and visual guidance), then teaches one subtopic interactively with examples, checks, corrections, durable notes, flashcards, a per-subject terminology glossary, and an end-of-lesson application check.
- **Use when:** beginning a prerequisite-ready topic, asking for an explanation, or repairing a fundamental misconception.
- **Example:** “Teach me database normalization from the basics, with a small example.”
- **Pacing:** new learn sessions enforce the recorded phase/budget state machine; use `pace` commands (`status`, `phase`, `extend --learner-approved`, `overload`, `repair`) and check `current` for phase/engaged/overrun/remaining/extensions/overload/repair status. At the checkpoint move to consolidation or extend; hard-limit instruction is blocked without a learner-approved bounded extension; overload allows at most one simplified repair/consolidation cycle for the overloaded concept. `verify-session` `pacing_state` flags unexplained overruns/material-after-consolidation; legacy/unphased sessions are grandfathered; dashboard separates active learning from overrun time.
- **Good to know:** `readiness --target <id> --mode learn` runs first and must report a current trusted reviewed pack (auto-running the `research` workflow with a fresh independent reviewer and maintainer publish if missing); `preflight --target <id>` then records a versioned plan in `state/study.db`; `start --mode learn` refuses a missing/stale/blocked preflight or policy-disabled provisional start. Quarantined/draft/stale content is NOT teaching material. The taught-concept ledger records assessed/pack concepts and approved glossary terms for later revision. A blocker routes to prerequisite learning first; a primer starts the lesson with bounded prerequisite repair. Deferred and cross-subject preview material is not assessed. Refresh preflight when target, depth, or curriculum/source scope changes. Orientation checks use `--context diagnostic` (no mastery effect), learning checks use `formative` or `immediate_correction` (limited mastery, no confidence/retention credit), and same-session checks never reach Prepared evidence. Before `finish`, run `verify-session --packet ...`, obtain a fresh read-only reviewer result (`workflows/reviewer-contract.md`), and submit `verify-session --reviewer-file ...`; draft/quarantined content stays hidden from trusted views and unresolved high findings block finish atomically. Later corrections use `correction --reason ... --target ...` to make dependent content/evidence stale and re-schedule review.
- **Typical chain:** `learn` → `visualize` when a diagram or simulation would help → scored learning check → later `revise` or `interview`.

### `revise` — retrieve and retain

- **What it does:** starts with recall through flashcards, explanations, comparisons, tiny traces, and practical checks; reveals notes only after an attempt and schedules the next review. It can repair or add missed glossary terms.
- **Use when:** reviews are due, details feel forgotten, you want a short refresher, or you need recall repair before an interview.
- **Example:** “Give me a 15-minute revision session on indexing and ask before showing the answers.”
- **Good to know:** before revision starts, `readiness --target <id> --mode revise` (and `start --mode revise`) requires a current trusted reviewed pack and reports the taught-concept ledger; if missing/untrusted, the agent automatically runs the `research` workflow with a fresh independent reviewer and maintainer publish first. Never use quarantined/draft/stale content as a revision basis. Revision assessments stay within the ledger (out-of-scope rejected); `assess --preview` is an explicit unscored diagnostic preview excluded from the ledger. If the learner says a concept was not taught, use the gap handling rule: stop that line, correct scope, give an unattached preview/definition without scoring, and keep any follow-up within the checked concept and taught mechanisms. Only genuinely delayed independent retrieval recorded with `--context retention` extends the retention streak and next-review interval; same-session checks use `formative`/`immediate_correction` and do not.

### `interview` — measure interview readiness

- **What it does:** asks one adaptive question at a time, follows up, scores evidence honestly, updates mastery, and conducts eligible subject milestone gates. Interviewer prompts use canonical glossary terms, but answers are never scored on vocabulary or wording.
- **Use when:** checking your level, practising a mixed mock, testing SQL/Java/design/problem skills, re-evaluating stale evidence, or attempting a milestone.
- **Example:** “Interview me on transactions. Include one scenario and one follow-up, and don’t reveal answers first.”
- **Good to know:** `readiness --target <id> --mode interview` loads the trusted pack status, canonical scope/terminology context, and non-teaching counts; `start --mode interview` runs the same gate and refuses atomically when no current trusted reviewed pack exists, with automatic `research` workflow handoff (fresh independent reviewer, maintainer publish, never self-approve). Quarantined/draft/stale content is NOT teaching material. If the learner says a concept was not taught, stop, correct scope, and use an unattached preview/definition without scoring; keep follow-ups within the concept just checked. Scores use the project’s 0–4 rubric, not an employer cutoff. Prepared milestones require spaced independent unseen-scenario application with follow-up handling; missing independence or follow-up requirements fail validation. Confidence grows from independent sessions/days and evidence quality, not item volume.

### `visualize` — make a concept inspectable

- **What it does:** creates a lesson-specific local HTML diagram, animation, trace, or simulation with accessible text and cited sources.
- **Use when:** a process, state transition, hierarchy, packet path, memory layout, relationship, or timing would be clearer visually.
- **Example:** “Show the TCP connection handshake as an interactive sequence diagram.”
- **Good to know:** `learn` and `revise` invoke this automatically when useful. Verify HTML lessons with `python3 scripts/verify_lesson.py <artifact-path> --evidence-out <json> --json` (headless Chrome/Chromium; validates local deps/JS, assertions, console/page errors, required screenshot/DOM outputs) and attach the structured evidence via `artifact --test-evidence-file` or `--attach-target`. Use separate commands or `set -euo pipefail`; ad hoc verification scripts do not replace managed entry points. Opening or creating a visual does not prove mastery.

### `syllabus` — change the learning roadmap safely

- **What it does:** adds, archives, reorders, or revises curriculum nodes, prerequisites, outcomes, depth, and sources while preserving learning history.
- **Use when:** a topic is missing, prerequisites need changing, Safe Target scope should change, or source coverage needs improvement.
- **Example:** “Add database transactions isolation anomalies as a core subtopic after ACID, then validate the curriculum.”
- **Good to know:** studied nodes with history are archived rather than silently deleted. Validation, synchronization, tests, and dashboard generation follow curriculum edits.

## Per-subject glossary

Each subject has an authoritative glossary in `state/study.db` (`db`, `oop`, `os`, `cn`), exported as `glossary/<subject>.json`. It defines canonical terms, 1–2 sentence definitions, tiers (`must-know`, `recognise`, `incidental`), aliases, discouraged substitutes with reasons, source IDs, and where each term was introduced/used. Non-exempt recognise-tier terms automatically own one linked `Terminology (good to know):` flashcard (stable `card_id`; `glossary update` edits in place preserving schedule/history and reverts approved content to draft; `glossary archive`/`remove` archives term/card with audit; `glossary reconcile` repairs legacy cards idempotently). Must-know/incidental terms never receive automatic terminology cards. It records vocabulary exposure only — never mastery or progress.

Agents read the compact glossaries at the start of a relevant session, reuse canonical terms, and define any unlisted technical term briefly inline on first use. `learn` records newly taught terms with `study.py glossary add`; `revise` may repair or add missed terms; both can record reuse with `glossary use`. `interview`, `coach`, and `syllabus` only read the glossary. During interviews, wording is never scored: only conceptual accuracy matters.

- **Project health (maintainer-facing):** `python3 scripts/study.py health [--json]` reports operational/project-health diagnostics; `health render` regenerates `artifacts/project-health.html` + `artifacts/project-health-data.js` (linked from the dashboard). `health backfill` is audited/idempotent, `health record` strictly validates canonical health events, and `event --data-json` supports validated health or custom events. Health events/tool failures are never learner weaknesses and never change mastery, scores, scheduling, or progress; unresolved high-severity verification findings are prominent and still block normal finish. History is retained indefinitely with structured metadata only (no raw answers/transcripts/secrets). See `STORAGE.md` schema v9.
Generated HTML views live at `artifacts/glossaries/<subject>.html` and are linked from the dashboard. They use the Sketch Notebook lesson style with search/filter and expandable alias/avoid chips. Only approved glossary terms are rendered; draft/quarantined/stale terms remain hidden until explicitly reviewed. Regenerate them from the SQLite glossary records; do not hand-edit generated pages or compatibility exports. See `STORAGE.md` for storage boundaries, verification/quarantine/corrections, sources, reviewed knowledge packs, glossary terminology-card lifecycle/reconciliation (schema v8), and rollback.

## Example study-flow roadmaps

These are illustrative sequences, not mandatory scripts. `coach` can skip, reorder, or repeat stages according to prerequisites, due retrieval, current evidence, and your time.

### Flow 1 — learn a new topic, then retain it

**Scenario:** you are starting indexing and have one study block now.

| When | Skill | What happens | Example request |
|---|---|---|---|
| Start | `coach` | Checks prerequisites and higher-priority work, then selects an eligible target. | “Start studying; I have 35 minutes.” |
| Same lesson | `learn` | Builds the concept through small examples and checks; saves notes/cards. | “Teach me how a B-tree index supports a lookup.” |
| When useful | `visualize` | Adds a targeted tree/search visual inside the lesson. | “Visualize where the search goes next.” |
| After learning | `interview` | Measures independent explanation and application; this can be a later session. | “Interview me on indexing without teaching the answers first.” |
| Spaced later | `revise` | Retrieves the idea after an interval and schedules the next review. | “Revise my due indexing cards.” |

**Roadmap:** choose → understand → inspect visually if useful → verify independently → retrieve later.

### Flow 2 — return after a gap

**Scenario:** you have not studied for two weeks and are unsure what survived.

| When | Skill | What happens | Example request |
|---|---|---|---|
| Start | `coach` | Resolves any paused/interrupted session and ranks due, stale, or weak evidence. | “I’m back after two weeks. What should I do?” |
| First repair | `revise` | Attempts due recall before revealing notes; reliable material needs less work. | “Run a short retrieval review of the due topics.” |
| Only if needed | `learn` | Reteaches a revealed misconception rather than repeating every old lesson. | “Relearn deadlock conditions; my model was wrong.” |
| Re-verify | `interview` | Checks stale or formal evidence once you can answer independently again. | “Give me a short adaptive interview on the repaired topics.” |

**Roadmap:** inspect state → retrieve → repair only real gaps → re-verify.

### Flow 3 — prepare for a subject milestone

**Scenario:** most Operating Systems core subtopics are assessed and you want the Interview Ready gate.

| When | Skill | What happens | Example request |
|---|---|---|---|
| Readiness check | `coach` | Checks both competency coverage and gate eligibility. | “Show whether I’m eligible for the OS Interview Ready gate.” |
| Gate attempt | `interview` | Runs a mixed, scoped gate and records the result only if requirements pass. | “Conduct the OS Interview Ready milestone interview.” |
| Between attempts | `revise` or `learn` | Repairs forgotten details or misconceptions; avoids an interview-only loop. | “Repair the two weak areas from the gate report.” |
| Later evidence | `interview` | Reassesses when useful; Prepared requires evidence across spaced sessions. | “Recheck my OS milestone readiness next session.” |

**Roadmap:** verify eligibility → attempt gate → repair misses → reassess at the right interval.

## Choosing the right request

| Your situation | Say this | Expected skill |
|---|---|---|
| “Just decide for me.” | “Continue; I have 20 minutes.” | `coach` → recommended skill |
| “I do not understand this yet.” | “Teach me virtual memory from the ground up.” | `learn` |
| “I learned it but keep forgetting it.” | “Revise paging with retrieval first.” | `revise` |
| “Test whether I can actually answer.” | “Interview me on OS scheduling.” | `interview` |
| “I need to see the moving parts.” | “Visualize process state transitions.” | `visualize` |
| “The roadmap itself needs changing.” | “Add a prerequisite between these two subtopics.” | `syllabus` |
| “Only show my current position.” | “Show progress and refresh the dashboard.” | `coach`, without starting study |

## What the system records

- `learn`, `revise`, and `interview` own timestamped sessions through `python3 scripts/study.py`.
- Scored retrieval, explanation, application, and problem-solving update evidence; hints and weak answers remain visible.
- Notes, flashcards, artifacts, sessions, and activity are separate records with different purposes.
- `state/study.db` holds structured state and glossaries; `glossary/<subject>.json` is a compatibility export recording terminology introduction/exposure (with sources and provenance), not mastery evidence or scores.
- `visualize` can log artifact creation but never mastery by itself.
- `coach` can refresh the dashboard and study recency context without manufacturing learning evidence.
- `syllabus` changes curriculum structure, not historical scores.

For numeric rules, see `policy.json`; for decision rules, see `RULEBOOK.md`; for agent routing, see `AGENTS.md`; for source provenance and capabilities, query the SQLite source registry (`study.py source list/show`) or the generated `resources.md`/`resources.json` views.
