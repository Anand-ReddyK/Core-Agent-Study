# Project Change Report

Date: 2026-12-17
Repository: `Anand-ReddyK/Core-Agent-Study`
Scope: all eleven architecture issues, from transactional storage through project-health observability (later completed issues summarized below).

## Executive summary

This work converted the learning system from independently mutated JSON snapshots and model-generated, self-certified lessons into a transactional, evidence-aware, source-grounded learning platform.

All eleven issues are complete and closed:

| Issue | Commit | Main outcome |
|---|---|---|
| [#1 — Transactional SQL store](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/1) | [`2b6d2b6`](https://github.com/Anand-ReddyK/Core-Agent-Study/commit/2b6d2b6) | Authoritative SQLite state, transactions, idempotency, migration, parity, exports, rollback |
| [#3 — Mandatory lesson preflight](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/3) | [`7d8fcc3`](https://github.com/Anand-ReddyK/Core-Agent-Study/commit/7d8fcc3) | Versioned lesson plans, prerequisite/scope/source checks, assessment blueprints |
| [#4 — Separate evidence contexts](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/4) | [`71a1d8d`](https://github.com/Anand-ReddyK/Core-Agent-Study/commit/71a1d8d) | Formative checks no longer masquerade as durable retention or independent confidence |
| [#5 — Verification and quarantine](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/5) | [`288dec2`](https://github.com/Anand-ReddyK/Core-Agent-Study/commit/288dec2) | Independent pre-finish review, trusted-content statuses, finish guard, correction propagation |
| [#7 — Capability-based sources](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/7) | [`4cda36b`](https://github.com/Anand-ReddyK/Core-Agent-Study/commit/4cda36b) | Structured source authority/scope/version/licence/freshness and claim validation |
| [#2 — Trusted knowledge packs](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/2) | [`40dd89a`](https://github.com/Anand-ReddyK/Core-Agent-Study/commit/40dd89a) | Research/review/publish lifecycle, canonical teaching packs, downstream provenance and invalidation |
| [#11 — Readiness gate on trusted knowledge](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/11) | [`c22d7ba`](https://github.com/Anand-ReddyK/Core-Agent-Study/commit/c22d7ba) | Read-only readiness gate for learn/revise/interview, quarantine separation, taught-concept ledger |
| [#8 — Mutation contract and artifact verification](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/8) | [`1b51618`](https://github.com/Anand-ReddyK/Core-Agent-Study/commit/1b51618) | Structured mutation envelopes/postconditions and shared headless-Chrome `verify_lesson.py` evidence runner |
| [#6 — Pacing state machine](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/6) | [`f355f95`](https://github.com/Anand-ReddyK/Core-Agent-Study/commit/f355f95) | Enforceable learn-session phases, budgets, extensions, overload/repair handling, pacing verification |
| [#9 — Glossary terminology cards](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/9) | [`98a0811`](https://github.com/Anand-ReddyK/Core-Agent-Study/commit/98a0811) | Canonical glossary owns terminology cards, lifecycle/update/archive, schema-v8 reconciliation migration |
| [#10 — Project-health observability](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/10) | [`30458b6`](https://github.com/Anand-ReddyK/Core-Agent-Study/commit/30458b6) | Schema-v9 health event taxonomy/backfill, separate maintainer project-health dashboard, retention/privacy |

No implementation issues remain open. Handoff details are in `HANDOFF.md`.

## Why the program was necessary

A retrospective of 11 full learning sessions found:

- **8/11** contained at least one minor or significant teaching error.
- A significant DBMS lesson incorrectly presented PostgreSQL WAL as a built-in business audit trail.
- At least **5/11** left technical errors in durable notes, cards, glossary entries, or HTML.
- Same-session formative checks influenced mastery, confidence, and review scheduling in **11/11** sessions.
- No lesson had independent technical pre-finish review.
- Two sessions showed actual recorder divergence, including lost glossary records/events despite successful command output.
- Source IDs were sometimes present without evidence that the cited source supported the claim.

The completed issues address those failures as connected system boundaries rather than isolated prompt instructions.

## Issue #1 — Transactional storage and safe migration

**Issue:** [#1](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/1)  
**Commit:** [`2b6d2b6`](https://github.com/Anand-ReddyK/Core-Agent-Study/commit/2b6d2b6)

### What changed

- Added `state/study.db` as the authoritative structured store using Python's standard `sqlite3`.
- Added a versioned schema and `StudyStore` repository/transaction API in `scripts/study_lib/store.py`.
- Routed logical mutations through SQLite transactions with WAL, busy handling, rollback, and structured commit results.
- Added optional `--request-id` idempotency to mutating commands.
- Added `scripts/migrate_json_to_sqlite.py` for inventory, initial backfill, idempotent rerun, read-only parity checks, exports, backups, and rollback.
- Converted legacy JSON/JSONL/session/glossary files to compatibility exports instead of independent authorities.
- Made derived-view generation use fresh consistent snapshots under concurrent writers.
- Added `STORAGE.md` and updated CLI/source-of-truth guidance.

### Why

Parallel glossary writes had lost records and left session/activity history inconsistent while commands reported success. Atomic replacement of individual JSON files could not protect a logical mutation spanning several files.

### Verification

- **69 tests passed** after repair.
- Initial independent review found four problems: mutating `--check`, stale-dashboard concurrency, incomplete normalized parity, and stale documentation.
- All four were fixed with regressions; fresh GLM re-verification returned **PASS with zero required findings**.
- Independent proofs covered concurrent writers, failure injection, crash recovery, idempotent retry, DB-only operation, export/rollback, normalized tamper detection, and read-only checks.

## Issue #3 — Mandatory lesson preflight

**Issue:** [#3](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/3)  
**Commit:** [`7d8fcc3`](https://github.com/Anand-ReddyK/Core-Agent-Study/commit/7d8fcc3)

### What changed

- Added `study.py preflight --target <id>` with compact human output and structured `--json`.
- Added versioned SQLite preflight records and events in schema v3.
- Preflight now gathers curriculum outcomes/tier/Safe Target constraints, prerequisite evidence, sources, glossary context, prior notes/misconceptions, scope, assessment blueprint, pacing, and visual guidance.
- Prerequisites produce explicit ready/primer/blocker decisions.
- Scope distinguishes core, deferred, and non-assessable preview material.
- Fingerprints detect target, depth, source, policy, visual-library, and pack changes.
- `start --mode learn` requires a valid current preflight for every target and supports safe active-session reuse.
- Learn assessments validate concept IDs against the bound blueprint or previously verified concepts.
- Updated `AGENTS.md`, learn/coach/syllabus skills, session protocol, and storage documentation.

### Why

Every audited lesson assembled context manually. This contributed to missing prerequisite preparation, undefined terminology, untaught-material assessment, scope overload, and repeated expensive raw-JSON exploration.

### Verification

- **80 tests passed**, including 11 preflight-specific tests.
- GLM verification returned **PASS with zero required findings**.
- Proofs covered missing/stale/blocked preflights, depth changes, multi-target guards, concept rejection atomicity, session reuse, schema upgrade, migration parity, request-ID replay, and rollback.

## Issue #4 — Evidence quality, confidence, and retention

**Issue:** [#4](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/4)  
**Commit:** [`71a1d8d`](https://github.com/Anand-ReddyK/Core-Agent-Study/commit/71a1d8d)

### What changed

- Added explicit evidence contexts: `diagnostic`, `formative`, `immediate_correction`, `interview`, and `retention`.
- Kept `kind` (`recall`/`application`/`retention`) as a separate compatibility label.
- Added assessment concept/provenance fields, teaching session/timestamp, independence, scenario novelty, follow-up handling, hints, and answer summaries.
- Separated mastery, confidence, and review-scheduling calculations.
- Diagnostics no longer change mastery, confidence, or scheduling.
- Same-session formative/correction checks no longer extend retention streaks or long intervals.
- Only delayed independent retention earns retention credit.
- Confidence now uses independent sessions/days and evidence quality.
- Prepared evidence requires independent, unseen, follow-up-handled application performance.
- Added conservative legacy mappings and auditable `recompute-evidence` migration while preserving original history.
- Added evidence-context displays to the dashboard and updated learning/revision/interview guidance.

### Why

Repeated checks within one lesson could previously create high confidence, long recall streaks, and review intervals up to 60 days. That measured the number of questions asked, not durable independent knowledge.

### Verification

- **97 tests passed** after round-1 timestamp validation was fixed.
- Final GLM round 2 returned **PASS with zero required findings**.
- Real legacy data was migrated in isolation: all 50 history records/events preserved, 50 evidence rows mapped, 12 subtopics recomputed, and audit metadata recorded.
- Tests covered all contexts, repeated same-session checks, delayed/hinted/failed retention, Prepared validation, untaught auto-diagnostic behavior, review caps, migration idempotency, timezone handling, and rollback.

## Issue #5 — Independent review, quarantine, and corrections

**Issue:** [#5](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/5)  
**Commit:** [`288dec2`](https://github.com/Anand-ReddyK/Core-Agent-Study/commit/288dec2)

### What changed

- Added `verify-session`/`verify_session` automated checks and a host-independent reviewer packet/result contract.
- Added a fresh read-only `verify-session` skill and `workflows/reviewer-contract.md`.
- Stored verification runs/findings, reviewer identity, severity, resolution, and timestamps transactionally.
- Added a durable-content registry for notes, cards, glossary terms, and artifacts with `draft`, `approved`, `quarantined`, and audited `stale` states.
- New content begins unverified; trusted read/revision/recommendation paths expose approved content only.
- Existing durable content was registered as explicitly quarantined legacy material with history preserved.
- Normal finish now requires current verified review and refuses unresolved high findings atomically.
- Maintainer overrides require explicit identity and reason, are audited as overridden, and never approve content.
- Added first-class `correction` propagation to dependent content, evidence, schedules, trusted views, and re-evaluation recommendations.
- Added structured artifact-test evidence and misconception remediation/review-plan requirements.

### Why

Teaching agents previously created content, scored the learner, and certified their own sessions. Technical errors and inconsistent assessments could enter trusted revision material without independent review, and later corrections had no reliable propagation path.

### Verification

- **111 tests passed** and **92 independent adversarial checks passed**.
- Round 1 found an invalid manual stale transition; it was rejected with an audited-correction alternative and regression coverage.
- Final GLM round 2 returned **PASS with zero required findings**.
- Proofs covered finish bypass attempts, missing/changed verification, unauthorized overrides, quarantine filtering, legacy migration, correction fan-out, history preservation, scheduling repair, and atomic rollback.

### Important user-facing effect

The migration quarantined **272 legacy durable items** rather than treating them as verified. They are preserved but hidden from trusted views until reviewed. This is intentional quarantine, not data loss.

## Issue #7 — Structured, capability-aware source registry

**Issue:** [#7](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/7)  
**Commit:** [`4cda36b`](https://github.com/Anand-ReddyK/Core-Agent-Study/commit/4cda36b)

### What changed

- Added authoritative source records and normalized capability/scope tables in SQLite schema v6.
- Added authority type, subject/API/topic/version scope, implementation scope, stable locators, access/review dates, licence/attribution, suitable/unsuitable uses, conflicts, and lifecycle status.
- Added `study.py source` commands for query, show, add/update, status, claim checks, import, export, render, and freshness checks.
- Made `resources.json` a deterministic compatibility export and `resources.md` a generated human-readable view; SQLite is the sole authority.
- Integrated source capabilities/freshness into preflight and session verification.
- Added claim validation for technical semantics, implementation behavior, quantitative/default/exclusivity/performance statements, coverage, question style, and other declared roles.
- Prevented aggregators/anecdotes/generic textbooks from proving claims outside their scope.

### Why

A valid source ID did not prove that a source supported the associated statement. Linux/POSIX behavior, WAL auditing, performance claims, and other scoped assertions need evidence with matching authority and version/implementation coverage.

### Verification

- **125 tests passed**.
- GLM verification returned **PASS with zero required findings**.
- All **29 original sources** were independently compared against the original `resources.md`: IDs, order, URLs, labels, uses, cautions, sections, dates, provenance, and evidence-quality classifications were preserved.
- Independent tests covered JSON/Markdown round-trips, 31 claim/source cases, stale/versioned/conflicting sources, licence metadata, lifecycle authorization, preflight staleness, pack boundaries, generated-view tampering, migration, and rollback.

## Issue #2 — Research-built trusted knowledge packs

**Issue:** [#2](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/2)  
**Commit:** [`40dd89a`](https://github.com/Anand-ReddyK/Core-Agent-Study/commit/40dd89a)

### What changed

- Resolved the knowledge-pack architecture in `KNOWLEDGE_PACKS.md` and `workflows/knowledge-pack-contract.md`.
- Added immutable pack revisions, normalized claims, reviews, dependencies, trust states, source checksums, freshness, export/restore, and correction propagation in SQLite schema v7.
- Added a `research` skill and transactional `study.py research` commands for list/show/validate/import/review/publish/quarantine/check/export/render/restore.
- Defined a draft → independently reviewed → maintainer-published/active lifecycle, with superseded/stale/quarantined states.
- Integrated active packs into preflight as canonical teaching content and outcome/claim grounding.
- Added pack provenance to notes, cards, glossary entries, artifacts, and assessments.
- Source/pack/dependency changes now stale packs and invalidate dependent content/evidence without rewriting history.
- Targets without packs may receive provisional instruction, but ungrounded durable material cannot pass normal verification/finish.
- Added bounded attributed excerpts, licence validation, conflict/version rules, and dependency freshness cascades.

### Why

The source registry describes evidence but does not itself provide reviewed teaching content. Agents still need a canonical body of technically reviewed material rather than reconstructing durable lessons from model memory.

### Working pilot

Published `db.foundations.purpose` revision 1 with:

- Five scoped PostgreSQL 19 primary/licence sources.
- Nine structured claims with precise locators.
- Reviewed explanations, outcomes, prerequisites, misconceptions, prompts, and visual guidance.
- Explicit correction of the earlier **WAL-is-an-audit-trail** misconception: WAL supports durability/recovery/REDO/PITR; business auditing needs separate mechanisms.
- Independent GLM technical review evidence in `knowledge_packs/reviews/db.foundations.purpose-r1.json`.
- Deterministic `knowledge_packs/export.json` for rollback/restore.

### Verification

- **135 tests passed**.
- Fresh GLM verification returned **PASS with zero required findings**.
- The verifier independently fetched and checked every pilot claim against the five PostgreSQL sources.
- Additional proofs covered lifecycle/review authorization, licences/excerpt bounds, preflight loading, no-pack behavior, provenance, source/dependency invalidation, correction closure, migration, export/restore, and v6→v7 upgrade.

## Architecture before and after

| Area | Before | After |
|---|---|---|
| State | Independent JSON snapshot mutations | Transactional SQLite with idempotency, parity, exports, rollback |
| Lesson setup | Ad hoc reads and agent judgment | Versioned mandatory preflight with scope and prerequisites |
| Assessment evidence | Same-session checks inflated confidence/streaks | Context-aware mastery, independent confidence, delayed retention |
| Content trust | Agent self-certification | Independent review, draft/quarantine/approved/stale lifecycle |
| Corrections | Manual transcript discovery | Audited propagation to content, evidence, schedules, and views |
| Sources | Markdown IDs and links | SQLite capabilities, scope, versions, freshness, licences, conflicts |
| Teaching content | Model memory plus citations | Independently reviewed knowledge packs with downstream provenance |

## Current verification baseline

At the final stopping point:

- **190 unit tests pass** in the verified isolated tree.
- `study.py validate` passes for 81 subtopics.
- `source check` passes for 34 sources.
- `research check` passes for two trusted active packs (current working state) and fresh export.
- `migrate_json_to_sqlite.py --check` reports schema v9, zero differences, and clean read-only parity.
- Every closed issue's final independent review reported **zero required findings** (#11/#8 GLM; #6/#9/#10 fresh DeepSeek V4.1 Flash `#high`).

Standard commands:

```bash
python3 -m unittest discover -s tests -v
python3 scripts/study.py validate
python3 scripts/study.py dashboard
python3 scripts/migrate_json_to_sqlite.py --check
python3 scripts/study.py source check
python3 scripts/study.py research check
```

## Remaining work

| Order | Issue | Purpose |
|---:|---|---|
| 1 | [#8 — Mutation and artifact verification](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/8) | Structured failure contracts and a shared interactive-lesson verifier |
| 2 | [#6 — Pacing state machine](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/6) | Enforceable phases, checkpoints, overload handling, and consolidation |
| 3 | [#9 — Glossary-derived material](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/9) | Canonical terminology-card lifecycle and auditable migration |
| 4 | [#10 — Project-health observability](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/10) | Structured operational/technical findings and a reconciled health dashboard |

See `HANDOFF.md` for the implementation/verification delegation contract and integration notes.
