# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

One learner: the repository owner, working from ground zero on core computer science. No other users are planned; the repository is public but the product is personal, not multi-user.

Situation and job: study in short blocks most days or every few days, and reach interview readiness in Databases, OOPS, Operating Systems, and Computer Networks. They open the HTML pages directly in the browser inside VS Code, with no server and no setup step.

## Product Purpose

A long-term, ground-zero learning system that teaches, assesses, and retains core CS fundamentals through agent skills, and records honest evidence of what the learner can actually do.

Success means two things together: the learner keeps showing up on a sustainable cadence, and the evidence shows interview-ready competence across the four subjects. There is no fixed deadline and no target company. "Sooner than later" is the stated hope, not a commitment the product may assume.

## Positioning

The mechanism a neighbouring product could not truthfully copy: teaching, assessment, and spaced review are all bound to one deterministic recorder and one evidence rubric. Mastery moves only on scored retrieval, explanation, application, or problem-solving; opening a lesson or dashboard is never evidence. The next action is computed from that evidence through explicit weights in `policy.json`, not from a generic roadmap or a chat transcript.

## Operating Context

- The agent is launched from the project root so project instructions, curriculum, and skills are discovered.
- The learner asks naturally ("continue", "teach me X", "interview me", "revise") and the skills route themselves.
- Every learning, revision, and interview session is timestamped and scored through `python3 scripts/study.py`.
- Artifacts are static HTML opened from disk in the browser inside VS Code. No local server, no dev server, no build step, no install.
- Durable records live in the repository: `sessions/`, `notes/`, `state/`, `curriculum.json`, `glossary/<subject>.json`, and the generated `artifacts/*-data.js` files.

## Capabilities and Constraints

Capabilities: `coach`, `learn`, `interview`, `revise`, `visualize`, and `syllabus` skills; the recorder CLI for sessions, notes, flashcards, assessments, milestone gates, artifacts, activity, and per-subject glossaries; a generated dashboard, flashcard page, and glossary pages; local HTML lessons with vendored assets; an editable curriculum with validation and tests.

Constraints:

- **Zero setup is a product requirement.** No server, no framework, no build, no install. Extra setup is friction and is out of scope.
- **Static delivery only.** Pages are HTML plus generated `data.js` files, opened from disk.
- **No runtime network dependencies.** Third-party assets are vendored locally with licence notices.
- **Must look good on a phone-sized viewport**, and must work inside a narrow embedded browser.
- **Numbers live in `policy.json`**; it is authoritative for thresholds, weights, and intervals.
- **Claims need provenance.** Learning content cites source IDs from `resources.md`, with primary references for technical truth and interview reports for coverage and question style only.
- **Depth is locked by default.** The destination is Safe Target: every `core` subtopic at level 2 plus subtopics marked `safe_practical` at level 3. Deeper material requires an explicit request for that request and is logged.
- **Generated files are not hand-edited**, and history is archived rather than rewritten.

Open, deliberately undecided: the target interview context. No company, role, or date is set; candidate reports in `resources.md` inform coverage only and must not be presented as requirements.

## Brand Commitments

- Names in use: **CS Core Interview Learning System** (README) and **CS Core Learning System** (agent guide).
- Voice: plain, exact, and honest. Standard field terminology is the primary vocabulary; metaphors are labelled asides.
- Evidence is reported as it is, including weak answers, hints, and uncertainty. Scores are the project's own rubric, never an employer-published cutoff.
- No invented customers, statistics, testimonials, or company requirements.
- Commits follow the documented style and carry no harness or model attribution.

## Evidence on Hand

- `resources.md`: the annotated source registry with stable IDs, types, intended uses, cautions, and access dates.
- Learner evidence: `state/progress.json`, `state/flashcards.json`, `state/activity.jsonl`, `sessions/YYYY/MM/`, `notes/`, and linked lesson artifacts. Glossaries (`glossary/<subject>.json`) record terminology exposure with sources, not mastery evidence.
- Absences future work must not fabricate: no testimonials, customers, benchmarks, pricing, press, or usage analytics.

## Product Principles

1. **Evidence over exposure.** Mastery changes only on scored performance; reading, opening, or generating an artifact proves nothing.
2. **Zero setup.** Anything that adds a server, build, or install is friction the learner has explicitly rejected.
3. **Depth is a decision, not a drift.** Safe Target is the default; going deeper is an explicit, logged request.
4. **One place for numbers, one place for sources.** `policy.json` owns thresholds and weights; `resources.md` owns what may be claimed.
5. **One learner, one honest record.** The history is preserved rather than rewritten — archive instead of delete, and never inflate a score for encouragement.

## Accessibility & Inclusion

Lessons must carry accessible text equivalents for visuals, keyboard-operable controls, reduced-motion handling, and readable body copy. Status must never be conveyed by colour alone. Pages must remain usable on a phone-sized viewport and inside an embedded browser, since that is how the learner actually reads them.
