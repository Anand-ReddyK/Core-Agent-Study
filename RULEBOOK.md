# Learning Rulebook

`policy.json` stores every numeric threshold and weight as an authoring input (imported into `state/study.db` by `study.py sync`, which is authoritative after import). This file explains when and why actions occur; keep exact values there rather than duplicating them here.

## Depth lock

1. The default destination is **Safe Target**, between Interview Ready and Prepared.
2. Safe Target requires all `core` subtopics at level 2 and subtopics marked `safe_practical` at level 3.
3. `prepared` and `expert` curriculum entries extend scope but are excluded from normal next-lesson selection.
4. An explicit user request unlocks deeper material for that request and is logged. It does not silently change the global target.
5. A subject milestone is awarded only when its competency requirements and corresponding gate interview both pass.

## What `coach` recommends

`coach` calls `python3 scripts/study.py suggest`, explains the highest-ranked options, and chains to the chosen skill.

### 1. Resume or repair first

- A paused session is resumed deliberately.
- An interrupted active session is resumed or closed as interrupted before another begins.
- Abandoned wall-clock time is not counted as active study time.

### 2. Repair critical weakness

Recommend **RELEARN** when assessment evidence shows a fundamental misconception or very weak mastery. `learn` reteaches the misconception interactively; it does not simply repeat the original lesson.

### 3. Take an eligible milestone interview

Recommend **MILESTONE_INTERVIEW** when the subject's required coverage is present but its gate has not passed. Prepared requires spaced evidence, not two interviews on the same day.

### 4. Review due material

Recommend **REVIEW** when retrieval is due or overdue. `revise` starts with retrieval, uses the learner's notes/flashcards to repair gaps, and records the result. Long gaps increase priority; they do not automatically lower mastery.

### 5. Assess learned but unverified material

Recommend **INTERVIEW** when study sessions exist without assessment evidence. Otherwise a learner can appear knowledgeable merely because content was opened.

### 6. Re-evaluate stale evidence

Recommend **INTERVIEW** when previous assessment evidence is older than the re-evaluation window, especially before relying on a milestone. A short adaptive interview is preferred to reteaching strong material blindly.

### 7. Learn the next subtopic

Recommend **LEARN_NEXT** only when prerequisites are met and higher-priority work does not dominate. Give a bounded continuity bonus to candidates in the most recently studied topic and a smaller bonus to direct successors of the last studied subtopic; when both apply, use only the larger bonus. Retain subject rotation for untouched or least-recently-studied subjects and use curriculum order to break ties. This encourages coherent topic completion without displacing assessment, review, or repair. Limit new subtopics per session.

## Interview protocol

- One question at a time; begin at the expected level and adapt.
- Mix recall, concrete examples, comparisons, scenarios, numericals/query/code, and “why/what-if” follow-ups as appropriate.
- Do not reveal the rubric answer before the learner attempts the question.
- Record hints and answer summaries honestly. The 0–4 score is evidence, not a company-published hiring cutoff.
- Interview Ready means accurate familiar answers and standard application. Prepared means independent transfer and follow-up handling across spaced mixed interviews.
- Record interview items with `--context interview`; a score ≥ 3 application item is Prepared evidence only with `--independence independent` (zero hints), `--scenario unseen`, and `--follow-up handled`. Same-session learning checks, corrections, and diagnostics never count as Prepared evidence.
- Finish with strengths, misconceptions, missing evidence, updated metrics, and the next sensible action.

## Lesson preflight

Every `learn` session begins with a mandatory recorded preflight:

```bash
python3 scripts/study.py preflight --target <subtopic-id>
```

- The command writes a versioned preflight artifact and `preflight` event in `state/study.db` in one transaction without changing mastery. Use `--json` for structured agent output; human output is a compact summary.
- Preflight centralizes curriculum outcomes/tier/Safe Target constraints, prerequisite evidence with `met`/`primer`/`blocker` decisions, structured canonical source metadata (authority, capabilities, scopes, licence, freshness, conflicts) and the loaded active independently reviewed knowledge pack (integration v2: content, revision/digest, claim validation, sources, review evidence, grounding mode, or explicit provisional-ungrounded fallback), compact target glossary context, previous notes/misconceptions, explicit core/deferred/non-assessable-preview scope, an outcome-linked assessment blueprint with pack claim/concept grounding, pacing budget/checkpoints/limits/planned cycles/repair/overload plan, and visual-library guidance.
- `safe` is the default depth: core subtopics use Interview Ready, with `safe_practical` subtopics including the Prepared application outcome. Prepared/expert tiers and explicit deeper scopes require an explicit `--depth`; deeper or narrower choices are recorded as overrides. Deferred and cross-subject preview material is never assessed in the current target.
- A missing prerequisite with evidence below threshold or stale evidence produces a `primer` plan; completely unassessed prerequisites produce a `blocker`. `start --mode learn` refuses blocked preflights; primer plans open the lesson before target material.
- `start --mode learn` requires a valid current preflight for every target and a current trusted reviewed published knowledge pack by default. Changing the target definition, outcomes, tier, `safe_practical`, prerequisites, relevant sources, preflight policy values, visual manifest, or knowledge pack makes the preflight stale; refreshing creates a new version and marks the previous row non-current. Target/depth mismatches are refused. `policy.json` defaults `knowledge_packs.allow_provisional_instruction` to `false`: provisional `provisional_ungrounded` starts are refused unless that policy is explicitly opted in, and even then durable work cannot verify/finish normally.
- Learn-session assessments may reference only preflight-approved core concepts or previously verified concepts (score ≥ 2 evidence) via `--concept`; `assess` defaults to the blueprint's default concept when omitted. Deferred/preview/unapproved concepts are rejected. Legacy active learn sessions without a preflight binding keep their existing flow.
- An active same-target learn session is reused instead of starting a duplicate. Preflight records are preserved as history; see `STORAGE.md` for schema v4, evidence-context schema, and staleness details.

## Pacing state machine and overrun handling

- **Scope:** the phase state machine is enforced for **new `learn` sessions** (`glossary add --backfill` is historical standalone-only and rejected while a session is active/paused or targets an active session, so it cannot bypass consolidation/overload guards). Existing/legacy active sessions, `revise`, `interview`, and `external` sessions are grandfathered, readable, finishable, and reported as `legacy/unphased` without retroactive failures.
- **Phases and transitions:** `preflight -> orientation -> instruction -> consolidation -> assessment -> finished`. New learn sessions record preflight/orientation at start; first teaching material records `orientation -> instruction` automatically in `phase_history`; explicit `pace phase` records `phase_transition` events with timestamps/reasons. Legal flow is orientation→instruction, instruction→consolidation, consolidation→assessment, assessment→finished (finish); `consolidation -> instruction` is an allowed explicit early transition with reason (and a learner-approved extension when past the effective checkpoint), while illegal transitions fail atomically. `finish` records legal closing transitions; interrupted finish is safe from any phase.
- **Budgets and guards:** `policy.json` `pacing` holds global numeric defaults (`default_minutes`, `checkpoint_minutes`, `hard_limit_minutes`, `extension_minutes`, `max_extensions`, `depth_extension_cycles`, `max_new_core_concepts`, `max_new_claims`, `max_new_terms`, `max_planned_teaching_cycles`, `prerequisite_repair_budget_minutes`, `max_prerequisite_repair_cycles`, `overload.max_repair_cycles` in {0,1}, `overload.block_new_instruction: true`). Invalid/non-numeric/negative/contradictory values fail `validate`; policy changes stale preflights. Preflight derives the session budget/checkpoint/hard limits and planned cycles/limits from `policy.pacing` (default budget cap `pacing.default_minutes`, computed within these caps), and new learn sessions bind it. Time budget uses engaged learner time: idle gaps above `session.idle_gap_minutes` and paused time do not consume budget; use explicit `pause`/`resume` around tool/agent time. Reaching the checkpoint requires moving instruction to consolidation or logging a learner-approved extension; exceeding the hard limit blocks starting/entering/resuming instruction without an explicit extension/override. Already-recorded assessments and consolidation remain allowed, but overrun time is reported separately from active learning.
- **Extensions/overrides:** `pace extend --type time|depth --reason ... --learner-approved` records learner approval, approver, reason, bounded increment, count/max, and resulting budget in a `pacing_extension` event. Time increments are bounded by `extension_minutes` up to `max_extensions`; depth overrides extend planned cycles/material/repair caps by `depth_extension_cycles` and count toward max extensions. Extensions never change mastery/confidence/scheduling.
- **Overload:** `pace overload --concept ... --reason ...` emits `learner_overload` and moves instruction to consolidation immediately; new material/glossary terms/new core concepts/instruction resume are blocked. At most ONE simplified repair/consolidation cycle targeting the overloaded concept is allowed (`pace repair --kind overload`, logged as `prerequisite_repair` with the overload repair kind); a second overload or additional new material moves to consolidation/wrap-up only. All overload handling is visible in session history.
- **Prerequisite repair:** a preflight `primer` binds a bounded prerequisite-repair budget and cycle limit; `pace repair --kind prerequisite --prerequisite <id> --minutes <n> --reason ...` logs `prerequisite_repair` usage. Exceeding the budget or cycle limit rejects; a learner-approved time extension raises budget, and a depth override raises cycle allowance.
- **Verification and reporting:** `verify-session` includes `pacing_state` (high-severity blocking violations) for invalid/illegal phase histories, unexplained checkpoint/hard-limit overruns, material introduced after consolidation without a valid extension/consolidation/assessment explanation, over-limit repairs, and invalid extensions/overload handling; unexplained overruns also emit reviewable `session_overrun` events. Normal finish refuses pacing violations atomically; `finish --interrupted` stays safe; legacy/unphased sessions pass as grandfathered. `current`, `pace status`, `status`, and dashboard data/UI expose phase/history, budget/remaining/overrun, extensions, overload/repair state, and distinguish active learning from overrun time (including paused/idle breakdown) without changing mastery.

## Start-time readiness, quarantine separation, taught ledger, and gap handling

- **Read-only readiness gate:** `python3 scripts/study.py readiness --target <subtopic-id> [--mode learn|revise|interview] [--json]` (default mode `revise`) reports per target: knowledge-pack status/trust/binding and canonical pack content when trusted; trusted/teaching-allowed content counts by type (notes, cards, glossary, artifacts); explicit non-teaching counts (quarantined/draft/stale/legacy); scope and trusted terminology context; the taught-concept ledger; ready/blocked decision, blocked reasons, and structured remediation actions. **Quarantined/draft/stale material is NOT teaching material.** The command is read-only and never creates sessions or events.
- **Start gates and automatic research handoff:** `start --mode revise` and `start --mode interview` run the readiness gate for every target and refuse atomically (no session/pointer/events) with clear remediation when any target lacks a current trusted independently reviewed published pack. A trusted active pack is usable canonical material even before approved notes/cards exist; quarantined legacy content never makes revise ready. If readiness is blocked (missing/untrusted/draft/stale/quarantined), the agent automatically runs the `research` workflow: author/import draft, fresh independent read-only reviewer distinct from author (never self-approve), maintainer publish with explicit identity, then reload readiness/preflight and start from the canonical pack. `interview` readiness includes the trusted pack scope and terminology context used by the interviewer. `start --mode learn` additionally refuses `provisional_ungrounded` unless provisional policy is explicitly true.
- **Quarantine separation:** `content list` and `content show` include `teaching_allowed` (true only for currently trusted approved content), `trust_label`, and `teaching_note`; human output marks quarantined/draft/stale rows NON-TEACHING (NOT teaching material). `--trusted` keeps its trusted-approved-only semantics. Quarantined/draft/stale content is never a teaching/revise/interview basis; explicit `content set-status` review/approval or `correction` remains available.
- **Taught-concept ledger and revise scope:** per-target ledger entries derive from authoritative assessment events (`concept`/`concepts`), approved trusted glossary terms (canonical `term:<subject>:<lowercased-trimmed-term>` IDs), and current trusted pack concepts/outcomes; preview assessments are excluded. Revise assessments must stay within the ledger; out-of-scope concepts are rejected atomically with the allowed list. `assess --preview` (revise only) bypasses scope for an explicit unattached brief preview, is forced to `diagnostic` context, marked `preview`, never affects mastery/confidence/scheduling, and never enters the ledger.
- **Gap handling rule:** if the learner says a term/concept was not taught, stop that line, correct scope, give an unattached preview/definition without scoring it, and keep any follow-up strictly within the concept just checked and previously taught mechanisms. Do not compound into extra untaught mechanisms.

## Source registry and claim validation

Sources are authoritative structured records in `state/study.db` (`sources` + capability/scope child tables); `resources.json` is a reproducible export/migration representation and `resources.md` is generated. Do not maintain independent editable copies.

- Every source declares its authority type, covered subjects/APIs/topics, implementation/version scope, stable locator URLs, access/review/freshness dates, licence/attribution notes, suitable/unsuitable use cases, capabilities, conflicts, and lifecycle status. Legacy `resources.md` migrated without losing stable IDs, URLs, labels, uses, cautions, sections, access dates, or evidence-quality classification.
- New sources default to `draft` (unverified web sources remain unusable in quarantine); review with `source set-status --status active --reviewer ... --reason ...`. Review dates/access dates drive staleness (`policy.sources.stale_after_days`); stale/expired/review-overdue sources are flagged by query/preflight and cannot support claims or content provenance.
- Validate role/scope combinations: aggregators and anecdotes cannot prove technical semantics/implementation behavior; company guidance cannot prove implementation semantics; generic textbooks cannot prove OS/implementation-specific behavior; quantitative/default-value/exclusivity/performance statements require appropriately scoped primary evidence with the matching capability. Conflicting sources cannot jointly prove one claim; superseded/deprecated/quarantined sources cannot prove claims.
- `source check-claim` exposes the shared `evaluate_claim_support` interface used by preflight knowledge-pack claims and verification. Source-ID existence alone never proves a claim. `source check`/`validate`/parity detect stale or tampered generated views.

## Session and event logging

Every learning, revision, external-study, and interview session uses the recorder:

- `start` creates a session and active timing segment.
- `note`, `flashcard`, `assess`, `artifact`, and `event` append timestamped evidence to the session and combined activity log.
- `pause` and `resume` close/open timing segments.
- `finish` closes the session after the verification gate (or an audited maintainer override / safe interrupted close), calculates active seconds, updates study recency, and refreshes dashboard/flashcard/glossary data.

SQLite (`state/study.db`) is the authoritative store for session records, the cross-session event graph, and progress. The session JSON files and `state/activity.jsonl` are derived exports containing the same event IDs. Progress is current derived state, not a replacement for history.

- **Mutation execution contract:** mutating CLI commands emit a consistent structured `--json` result with transaction ID, event IDs, state version, replay/idempotency metadata, result, and verified postconditions; failures exit nonzero and never report success when an intermediate step failed. `--request-id` retries replay the stored result without duplicate records/events. Do not chain independent recorder mutations with `&&`/`;` or let cleanup/later commands mask failures; use separate commands or `set -euo pipefail` in multi-command shell examples. Use managed entry points (`scripts/study.py`, `scripts/verify_lesson.py`) rather than ad hoc verification scripts.

## Engaged time and corrections

Active time measures engagement, not wall-clock. Within a session, each gap between recorded events counts as at most `session.idle_gap_minutes` from `policy.json`; the head before the first event and the tail after the last event are capped the same way. `pause`/`resume` remain available for a deliberate break but are no longer required to keep idle time out of the record. `finish` stores both values: `active_seconds` (engaged) and `wall_seconds` (raw segments).

External study is a declared duration and is never recomputed.

Recorded time can be corrected without rewriting history. `retime` appends a `time_correction` event carrying the old value, the new value, and the reason, and the session record keeps a `time_corrections` list. Each correction commits with its session update in one SQLite transaction; `retime --all` commits all corrections/events together. The dashboard and anomaly totals use the newest correction for a session. `retime --all` recomputes every closed session under the current idle-gap cap and appends a correction wherever the value changes.

## Review scheduling and evidence contexts

Every assessment records an explicit **evidence context** separately from its compatibility `kind` (`recall`/`application`/`retention`):

- `diagnostic` reveals the learner's current model and has **no mastery, confidence, or scheduling effect**. Unknown/untaught material in non-learn sessions is automatically recorded as diagnostic instead of a penalizing score.
- `formative` is a normal learning check. It has a limited mastery weight with same-session decay so repeated checks cannot compound, and it never extends the retention streak, confidence, or spaced-review interval.
- `immediate_correction` verifies feedback comprehension. It has minimal/no compounding mastery effect and no spaced-retention credit.
- `interview` is an independent assessment with normal mastery and confidence effect, but does not itself extend the retention streak/interval or Prepared credit without the required independence, unseen-scenario, and follow-up fields.
- `retention` is delayed retrieval. Only genuinely delayed **and** independent retention evidence extends the consecutive retention streak and next-review interval; unqualified same-session retention records no retention credit.

Assessment records also store target concept(s), teaching timestamp/source session, independence, unseen-scenario status, follow-up handling, hints, and answer summary. `--taught-at`/`--teaching-session` can make provenance explicit; otherwise it is derived from the current or latest prior session covering the target.

Mastery, confidence, and review scheduling are separate calculations (numeric values, weights, scales, and caps live in `policy.json` under `mastery`, `review`, and `evidence`):

- Mastery updates as an evidence-weighted EWMA. Diagnostic = 0; formative/immediate use limited weights and same-session decay; interview/qualified retention carry full weight.
- Confidence uses independent sessions and independent days plus evidence quality, not raw item count. Multiple items in one session cannot raise it solely by volume.
- A scored retention review schedules the next review from its base interval; the consecutive successful retention streak expands the interval only up to the configured maximum. Same-session checks cannot compound into a maximum interval. Flashcard scheduling follows the same qualified-retention rule.
- **Prepared evidence** requires an independent (`hints=0`), unseen-scenario application with follow-up handled in an interview or retention context. Prepared coverage and gates require recorded prepared evidence as well as mastery ≥ 3.
- Historical evidence is never deleted or rewritten. Legacy records are mapped conservatively (learn and same-session revise checks → formative; delayed independent revise retention → retention; legacy interviews remain conservative without assumed unseen/follow-up credit), and `recompute-evidence` or `migrate_json_to_sqlite.py --recompute-evidence` recalculates derived metrics with an auditable `assessment_recomputations` report. Exact intervals and multipliers live in `policy.json` (imported into the SQLite policy document). A recorded `correction` annotates affected historical evidence as stale (preserving original values and session records), excludes stale evidence from derived mastery/confidence/prepared/retention metrics, and schedules immediate re-evaluation.

## Project health and operational events

Project-health events are maintainer-facing operational diagnostics; they are never learner weaknesses and never modify learner mastery, confidence, review scheduling, scores, progress, or assessment counts.

- **Canonical taxonomy:** `technical_correction`, `claim_or_content_rejected`, `prerequisite_repair`, `learner_overload`, `scope_preview`, `assessment_override`, `session_overrun`, `tool_failure`, and `verification_failure`. Each event carries schema version, severity, status, origin, dedupe key, short message, and structured links to sessions/targets/subjects/content/verification/findings/corrections/knowledge packs/sources/artifacts/events. Canonical writers are transactional in the relevant mutation (`correction`, `verify-session`, `content set-status`, pacing, `assess --preview`, finish override, failed artifact test evidence) plus validated `health record`; malformed canonical health events fail atomically. Custom/legacy event types remain compatible.
- **Views and queries:** `study.py health [status] [--json]` is read-only and reconciles frequencies, affected scope, repeated corrections, quarantined content, unresolved high-severity verification findings, agent/tool reliability, links, and recent events against SQLite. `artifacts/project-health.html` and `artifacts/project-health-data.js` are generated with `health render`/mutations and must not be hand-edited; `validate` checks taxonomy, links, and generated-view freshness. Unresolved high-severity verification findings are prominent and still block normal finish as before.
- **Retention/privacy:** operational history is retained indefinitely by default in authoritative SQLite with no automatic deletion or silent purge; only structured metadata/identifiers/short summaries are stored (no raw learner answers, transcripts, secrets, or large source excerpts). `health backfill` reconstructs missing historical canonical events idempotently with an audited `health_backfill_runs` record and preserves original history. Learner-visible guidance remains limited to non-punitive active-session pacing/overload notices from `current`/pacing UI.

## Reviewed knowledge packs

Teaching is grounded in researched, independently reviewed knowledge packs. Packs are subtopic-level (one canonical pack per curriculum target), immutable by revision, and authoritative in `state/study.db` (`knowledge_packs`, `knowledge_pack_revisions`, `knowledge_pack_reviews`, `knowledge_pack_claims`, `knowledge_pack_dependencies`; `knowledge_packs/export.json` is the reproducible export/rollback view). Each pack combines reviewed project-written explanations, structured claims with precise source locators and version/implementation scope, bounded attributed licensed excerpts, misconceptions with corrections, and outcome-linked concepts/prompts; its outcomes and prerequisites must match the curriculum. See `KNOWLEDGE_PACKS.md`.

- **Lifecycle/trust:** `draft` -> `reviewed` (independent fresh read-only reviewer per `workflows/knowledge-pack-contract.md`, reviewer differs from author, all checks pass, no open high/medium findings) -> `active` (maintainer publish with identity/reason); publish supersedes the previous active revision. Rejection quarantines a revision; `changes_requested` keeps it draft. Validation enforces schema, capability/version-scoped claims, locators, conflict resolutions, licence/excerpt limits, and exact curriculum outcomes/prerequisites. Exceptions: configuration/validation errors reject atomically.
- **Freshness/invalidation:** source updates/status changes, curriculum/policy sync, dependency revision changes, valid/review windows expiring, explicit `correction --pack`, and `research quarantine` make packs stale. Propagation appends `knowledge_pack_stale` and a first-class `correction` that marks dependent durable content and assessment evidence stale, recomputes metrics/scheduling, hides pack-bound content from trusted views, and preserves original sessions/history.
- **Preflight/teaching:** preflight loads only an active trusted pack as canonical teaching input (integration v2) and includes its claims/locators/misconceptions/prompts/visual guidance in the blueprint/context; changes stale preflight. `readiness` before learn/revise/interview checks trusted pack availability and automatically hands off to the `research` workflow when missing/untrusted/stale/draft/quarantined, with a fresh independent read-only reviewer (never self-approve) and explicit maintainer publish before starting. By default (`allow_provisional_instruction: false`) provisional instruction is refused for learn start and never allowed for revise/interview; only explicit policy opt-in permits a labelled `provisional_ungrounded` learn fallback, and all durable work from that target remains unverified.
- **No-pack verification gate:** `verify-session` requires `knowledge_pack_grounding` (current trusted pack, session binding, and matching pack provenance on every durable content item and assessment event). Ungrounded durable work cannot be `verified` through the normal path; reviewer approval does not set `verified`, normal `finish` refuses atomically, `finish --interrupted` remains safe, and explicit audited maintainer override closes as `overridden` without approving content. There is no policy bypass; use `research` to publish a reviewed pack. End-of-session verification remains the accuracy/evidence audit safety net, not the readiness check.

## Verification, quarantine, and corrections

Every normal session finish is gated by mandatory verification; interrupted closure is always safe without it.

- **Content status:** new durable notes, flashcards, glossary terms, and artifacts begin `draft` and are excluded from trusted revision/reference views (`due-cards`, `notes`, `glossary list/show/search`, generated glossary pages, preflight notes/glossary context, dashboard note/artifact links, and `flashcards-data.js`) until approved. Reviewer rejection or an open blocking finding moves affected content to `quarantined`; legacy imported content is explicitly registered `quarantined` with its history preserved until reviewed with `content set-status`. Quarantined/draft/stale content is hidden from all trusted read and recommendation paths; `content list`/`content show` expose `teaching_allowed`/`trust_label`/`teaching_note` and mark non-teaching rows NOT teaching material. Compatibility JSON exports remain full archival exports, not trusted views.
- **Automated checks:** `verify-session` checks capability- and freshness-scoped provenance/claim support against the SQLite source registry (unknown/inactive/stale/conflicting sources fail; explicit claims validate via the shared claim interface; aggregator-only sources cannot prove technical content), mutual consistency of durable content, `terminology_cards` glossary/card consistency (missing/duplicate/orphan/combined/wrong-prefix/stale-linked recognise-term cards fail while explicit exemptions and archived/audited cards pass), assessment scope/evidence context, preview/deferred assessment exclusions, explicit passing artifact test evidence (command, exit code 0, tester, timestamp; #8 interface), open misconception remediation or near-term review plans, reviewed knowledge-pack grounding/provenance (`knowledge_pack_grounding`), and session/event/state reconciliation.
- **Lesson artifact verification:** `python3 scripts/verify_lesson.py <artifact-path> --evidence-out <result.json> --json` is the shared runner (headless Chrome/Chromium via `--browser` or auto-detection, fake/unit-testable runner for tests). It validates local dependencies and JavaScript syntax, checks DOM selector/text/JS assertions and console/page errors, requires a non-empty DOM result and any requested screenshot/DOM outputs, fails nonzero with structured `status: failed` / `exit_code: 1` evidence on any failure, and emits passing schema_version 1 evidence attachable with `artifact --test-evidence-file` or `--attach-target`. Missing, failed, or malformed evidence fails verification.
- **Independent reviewer contract:** a fresh read-only reviewer inspects actual content/sources/evidence and returns a host-independent `schema_version: 1` JSON result (`workflows/reviewer-contract.md`) with reviewer identity/freshness, timestamps, decision, and structured findings (severity, summary, affected artifacts, open/resolved status, resolution). Findings are stored transactionally in `verification_findings`; resolving an earlier finding reuses its id and records resolver/timestamps. A session becomes `verified` only when automated checks pass, the reviewer approves, and no blocking (default `high`) findings remain open. Approval approves session drafts; rejection/high findings quarantine affected content.
- **Finish guard and override:** normal `finish` requires the latest verified run to match the current session content fingerprint and refuses unresolved high-severity findings atomically without changing session/progress/events. An explicit maintainer override (`--override --override-reason ... --maintainer ...`) records an audited `overridden` run/event and closes the session distinguishably; it never marks content verified or approves content. Override without explicit intent, reason, and identity fails atomically. `finish --interrupted` skips verification safely and leaves drafts unverified.
- **Correction propagation:** `correction --reason ...` with target/content/path/term/evidence selectors identifies every dependent content item and assessment, marks content and evidence stale (preserving original score/timestamp/session/concept values and original session records/events), recomputes metrics excluding stale evidence, sets `flagged_for_reevaluation`, repairs review scheduling (immediate re-review; reset retention streak), refreshes learner-facing views, writes an audit record/event, and makes suggestions prioritize stale-evidence re-evaluation. Replays with `--request-id` are idempotent.
- Evidence context, review scheduling, and numerical thresholds remain authoritative in `policy.json`; verification policy (`blocking_severities`, legacy default status, misconception review window, schema versions) lives under `verification`.

## Glossary and terminology

Each subject maintains an authoritative glossary in `state/study.db` (`db`, `oop`, `os`, `cn`), exported to `glossary/<subject>.json`. It records vocabulary exposure only: adding, using, or viewing glossary entries never changes mastery, progress, or recommendations.

- One canonical entry per term per subject (case-insensitive); the same term may appear in different subjects.
- Every entry has a 1–2 sentence subject-specific definition, a tier (`must-know`, `recognise`, `incidental`), valid `source_ids`, `introduced_in` provenance, and `used_in` subtopics. `aliases` are genuinely accepted equivalents; `avoid` lists discouraged substitutes with a `why`.
- **Terminology-card lifecycle:** every non-archived recognise-tier term automatically owns exactly one linked terminology flashcard (`front` prefix `Terminology (good to know):`, back = definition, source/provenance and knowledge-pack binding where available, stable `card_id`, created `draft`). Explicit exemption requires `card_exempt: true` plus non-empty `card_exempt_reason`; validation enforces exactly one card per non-exempt recognise term and no automatic cards for must-know/incidental terms (optional manual links to ordinary non-terminology cards may remain, but terminology-prefixed cards belong only to recognise-tier terms). `glossary update` edits definition/aliases/avoid/sources/tier/exemption in one audited `glossary_update` event: linked terminology card text updates in place preserving card ID, scheduling fields, and review history; edited approved term/card becomes `draft`, quarantine stays quarantined, and trust is never auto-upgraded. Tier changes recognise → other or exemption archive/retire the generated card and clear the active link with audit; other → recognise creates/links a replacement card. `glossary archive`/`remove` requires a reason, archives the term and generated card preserving all review/schedule/history evidence, clears active links, and excludes them from active/trusted/due views.
- **Legacy reconciliation:** schema v8 automatically runs audited reconciliation on upgrade (and `glossary reconcile` exposes dry-run/apply) for missing recognise cards, combined/shared terminology cards, duplicates, orphans, wrongly prefixed/wrong-tier cards, and stale links: correct cards keep IDs/schedules/history, bad cards are archived with reason/replacement mapping, one replacement card is created per affected recognise term with conservative non-teaching status (quarantined stays quarantined, draft stays draft, missing card for approved term starts draft), and `glossary_reconciliations` + `glossary_reconcile` persist the audit. Reconciliation never upgrades trust. Reconcile is idempotent and never writes mastery/assessment/session evidence.
- Terminology tiers still govern teaching: recognise-tier terms are one-line definitions and are not scored alone; generated terminology cards support retrieval exposure only and never change mastery, confidence, scheduling, or progress scores.
- `learn` and `revise` may add/update/archive terms during an active session covering the target, with pacing guards (add/update/archive blocked after consolidation/overload/checkpoint like other material), and may mark reuse with `glossary use`. Normal glossary mutations never bypass active-session pacing guards; reconciliation runs standalone on stored legacy data. `interview`, `coach`, and `syllabus` are read-only for glossary content.
- Canonical terms, aliases, and avoid guidance shape agent prompts and explanations. Avoided wording may be corrected gently during learning. **Interview scoring never considers glossary terms or wording** — neither credit nor penalty; only conceptual accuracy, reasoning, and application count.
- Generated pages in `artifacts/glossaries/` are derived views of the SQLite records and must not be hand-edited. Changes are validated by `validate` and tests.

## Dashboard anomalies

The dashboard computes warnings rather than storing contradictory flags:

- **Interview loop:** repeated interviews in the analysis window without learning/revision between them.
- **Subject overfocus:** one subject consumes an excessive share of recent sessions/minutes while others are being neglected.
- **Subject neglect:** a previously started subject has no recent activity beyond the neglect window.
- **Stale evidence:** assessment is old enough that re-evaluation should be considered.
- **Overdue retrieval:** due reviews are accumulating.
- **Stalled repair:** repeated weak assessments show no meaningful improvement.

Warnings guide the next suggestion; they never punish the learner or change scores automatically. Diagnostic checks appear in the activity graph but are excluded from scored assessment KPIs; the dashboard labels each subtopic's evidence contexts, independence, scenario, follow-up, retention credit, confidence basis, and Prepared evidence.

## Visual reuse

Read `artifacts/library/manifest.json` before creating an artifact. Select a pattern only if its `good_for` matches the teaching goal and its `not_good_for` does not. Reuse or copy the minimum useful code. Build custom visuals when necessary, then add a pattern to the library only after genuine repeated use.

## Curriculum edits

Use stable IDs. Check prerequisites and source IDs after every edit. Preserve existing session and progress history by archiving nodes rather than deleting them. Run validation, tests, synchronization, and dashboard generation after edits.
