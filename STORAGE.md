# Storage architecture, migration, and rollback

`state/study.db` is the authoritative transactional store for all structured project state. It uses Python's standard-library `sqlite3` with WAL journaling and `BEGIN IMMEDIATE` transactions. No external database server or package is required.

## Storage boundaries

| Boundary | Location | Authority |
|---|---|---|
| Structured state, configuration, history, transactions | `state/study.db` | Authoritative SQLite store |
| Curriculum and policy authoring files | `curriculum.json`, `policy.json` | Editable configuration inputs; imported into SQLite by `study.py sync` (or migration). The database version is authoritative after import. |
| Compatibility exports and migration inputs | `state/progress.json`, `state/flashcards.json`, `state/activity.jsonl`, `state/current_session.json`, `sessions/YYYY/MM/*.json`, `glossary/<subject>.json` | Derived JSON/JSONL views regenerated from SQLite after commits. Never hand-edit them as state. Initial migration leaves them untouched. |
| Generated views | `artifacts/dashboard-data.js`, `artifacts/flashcards-data.js`, `artifacts/glossaries/*.html` | Derived from SQLite; safe to regenerate or delete |
| Lesson preflights | `state/study.db` (`preflights` table + `preflight` events) | Authoritative SQLite records; versioned per target, no legacy JSON export |
| Structured source registry | `state/study.db` `sources` + `source_subjects`/`source_apis`/`source_topics`/`source_capabilities` | Authoritative source identity, authority type, capabilities, scope, licence, lifecycle/review, dates, conflicts |
| Source registry compatibility export | `resources.json` | Reproducible structured export/migration input; never an independently edited authority |
| Generated source registry view | `resources.md` | Generated from SQLite by `source render`/dashboard/mutations; never hand-edit |
| Optional researched knowledge packs | `knowledge_packs/<subtopic-id>.json` | Optional content input read through the preflight `knowledge_pack` integration boundary; references registered sources and validates claims; not required and not SQL state |
| Content files | `notes/**`, `artifacts/lessons/**`, `workflows/**`, docs, vendor assets | Human-readable content files, not SQL records |

Notes remain Markdown files written by `study.py note`; the associated note event and session update commit in SQLite, while the Markdown append is a content-file write outside the SQL transaction. Lesson artifacts and source metadata remain files by design.

## Versioned schema

Schema migrations are applied in order and recorded in `schema_migrations`:

1. `v1` — core transactional schema:
   - metadata/audit: `meta`, `transactions`, `migration_runs`
   - configuration: `documents`, normalized `curriculum_subjects`, `curriculum_topics`, `curriculum_subtopics`
   - progress: `progress_state`, `progress_subtopics`, `progress_history`, `milestones`, `milestone_attempts`
   - review: `flashcards`
   - sessions/activity: `sessions`, `events`, `current_session`
   - terminology: `glossaries`, `glossary_terms`, `glossary_aliases`, `glossary_avoid`, `glossary_sources`, `glossary_used_in`
2. `v2` — query indexes for transactions, curriculum, due reviews, session/event lookups, and glossary provenance.
3. `v3` — versioned lesson preflight records.
4. `v4` — assessment evidence contexts, normalized `assessment_evidence` rows, normalized evidence columns on `progress_history`, and `assessment_recomputations` audit runs.
5. `v5` — verification/quarantine/correction schema: `content_items` (durable notes, flashcards, glossary terms, artifacts with status/provenance/review/stale metadata), `verification_runs` (automated checks + review/override audit), `verification_findings` (severity, affected artifacts, open/resolved status, reviewer identity, timestamps), `corrections` (dependency fan-out and before/after audit), and `misconceptions` (remediation/review plans and resolution).
6. `v6` — structured source registry: `sources` (stable ID, position, authority/evidence/lifecycle columns, access/review/review-by dates, implementation/licence columns, legacy flag, canonical record JSON) plus normalized `source_subjects`, `source_apis`, `source_topics`, and `source_capabilities` child tables.

Each event is stored once in `events` with its stable `event_id`, timestamp, targets, subjects, data, and optional `transaction_id`. A session's `events` list is derived from `events` by `session_id`, so session history and exported activity share the same event IDs. Progress history and milestone attempts are also normalized into ordered child tables while preserving their original payloads.

### Structured source registry (schema v6)

- **Authority decision:** structured source records in `state/study.db` are authoritative. `resources.json` is a reproducible structured export and migration/compatibility representation; `resources.md` is a human-readable generated view. They are not independently editable authorities after initial migration. On initial DB creation the registry imports from `resources.json` if present, otherwise from the legacy original `resources.md`; existing v5 DBs upgrade transactionally and backfill 29 legacy sources with stable IDs, exact URLs/labels/uses/cautions, sections, access dates, migrated metadata, and preserved evidence-quality classification.
- **Record fields:** schema_version, stable uppercase `id`, section/title, `authority_type` (`primary_documentation`, `primary_standard`, `authoritative_textbook`, `peer_reviewed`, `company_guidance`, `anecdote`, `aggregator`, `curriculum_reference`, `licence_documentation`, `reference`), preserved `authority_label`, derived `evidence_quality` (`primary`/`company-guidance`/`anecdote`/`aggregator`/`reference`), `urls`, `use`, `caution`, `subjects`, `apis`, `topics`, `implementation`, `implementation_scope`, `version_scope`, `versions`, `capabilities`, `suitable_uses`, `unsuitable_uses`, structured `licence` (`name`, `url`, `attribution_notes`), `accessed_at`, `reviewed_at`, `review_by`, `status`, `legacy`, `review_identity`/`review_reason`, `conflicts` (`source_id`, `scope`, `resolution`, optional `preferred`), `superseded_by`, and `provenance`.
- **Lifecycle and review:** statuses are `draft`, `active`, `quarantined`, `deprecated`, `superseded`. New `source add` entries default to `draft`; unverified web sources stay unusable in the quarantined registry until an explicit `source set-status --status active --reviewer ... --reason ...` (or reviewed add) records reviewer/reason/date. Non-legacy active sources require review metadata; superseded sources require a known non-self `superseded_by`. Migrated legacy sources are active with `legacy=1`. Status changes mutate transactionally with an audit event and `--request-id` replay.
- **Capabilities and claim interface:** validation rejects unsupported roles. Aggregators may declare only coverage/question-style, anecdotes only coverage/question-style/interview-experience, company guidance only coverage/company-guidance/question-style, curriculum references only coverage/curriculum-mapping, and licence docs only licence/tooling. `implementation_behavior` requires a concrete implementation scope (generic textbooks rejected); `quantitative`, `default_value`, `exclusivity`, and `performance` require primary evidence and matching declared capability/scope (`performance` also requires concrete implementation+versions; `default_value`/`exclusivity` require implementation/version scope). `evaluate_claim_support` (also `study.py source check-claim`) validates claim_type + optional subject/topic/api/api_version/implementation/implementation_version against each cited source: all cited IDs must exist, be active and fresh, support the capability/scope, and not be mutually conflicting. Source-ID existence alone never proves a claim. This same interface validates optional `claims` in #2 knowledge packs and explicit `claims` metadata in durable content.
- **Freshness:** `source_freshness` marks inactive/expired-review (`review_by` past) or access/review older than `policy.sources.stale_after_days` (default 365, synced from `policy.json`) as stale. Stale sources remain queryable with `source list --stale` and flagged in preflight, but cannot support claims or content provenance; `validate` reports active stale sources. Refreshing dates/status restores validity.
- **Commands/views:** `source list/show` read/query; `source add/update/set-status/import` are transactional with idempotency and rollback; `source check-claim` validates capabilities/scope; `source export` emits deterministic `resources.json`; `source render` regenerates `resources.json` and `resources.md`; `source check` verifies registry validity and generated-view freshness/parity; `study.py validate`, `parity_report`, and `migrate_json_to_sqlite.py --check` also detect stale/tampered views and normalized source row mismatches. Mutations, `sync`, and `dashboard` refresh the generated views; `migrate_json_to_sqlite.py --export-json` includes `resources.json`/`resources.md`. `resources.md` preserves stable headings/URLs/type/use/caution text while adding capability/scope/licence/date/conflict metadata.
- **Knowledge pack #2 boundary:** pack `sources` must reference registered active fresh source IDs; optional `claims` are evaluated through `evaluate_claim_support` and recorded in preflight `knowledge_pack.claim_validation`; unregistered sources or unsupported claims mark the pack `invalid` and fall back to curriculum + registry views.
- **Preflight and verification integration:** preflight source entries include structured authority/evidence/capability/scope/licence/freshness metadata and participate in the source checksum (so source updates make preflights stale). `verify-session` `provenance_sources` rejects unknown/inactive/stale/conflicting sources, validates explicit content claims, and requires at least one scoped technical (or artifact-appropriate tooling/learning) capability; reviewer packets include both URL links and full `source_metadata`.

### Assessment evidence contexts (schema v4)

- Every new `assess` records an explicit **evidence context** separate from compatibility `kind` (`recall`/`application`/`retention`):
  - `diagnostic` — reveals current model; zero mastery weight; never changes mastery, confidence, assessments count, lapses, hints totals, streak, or review schedule. Unknown/untaught material in interview/revise sessions becomes diagnostic automatically rather than a penalizing score.
  - `formative` — normal learning check; limited mastery weight with same-session decay; never changes confidence, retention streak, or review interval.
  - `immediate_correction` — feedback-comprehension check; minimal/no compounding mastery weight; no confidence/retention credit.
  - `interview` — independent assessment; normal mastery/confidence effect; does not extend retention streak/interval.
  - `retention` — delayed retrieval; only **delayed and independent** retention (`delayed=true`, `retention_credit=true`) extends the consecutive retention streak and next-review interval. Same-session or hinted retention records no retention credit and uses a limited mastery weight.
- Each assessment record/event stores context, target concept(s), teaching session/timestamp, independence, unseen-scenario status (`true`/`false`/`null`), follow-up handling, hints, answer summary, and flags (`delayed`, `retention_credit`, `prepared_eligible`, `evidence_id`). Hints > 0 cannot be `independent`. Semantic rules and numeric weights/scales/caps live under `policy.json` `evidence` (and `review.maximum_interval_days`/`maximum_streak_for_interval`/`initial_interval_days`).
- **Separate metrics:** mastery is a context-weighted EWMA with same-session decay for formative/immediate checks; confidence is `(1-exp(-sessions/session_scale)) * (1-exp(-days/day_scale)) * mean_quality` over independent sessions/days using the earliest qualifying evidence per session (quality = score/4 with hint penalty; scales in policy), so repeated items in one session cannot raise confidence; next-review date/streak comes only from qualified retention, with interval caps from policy. Flashcards follow the same qualified-retention rule.
- **Prepared evidence:** an independent (`hints=0`, `independence=independent`), unseen-scenario `application` score ≥ 3 in `interview` or `retention` context with `follow_up=handled`. Missing independence/unseen/follow-up requirements fail `assess` atomically and fail `validate`; Prepared milestone coverage requires recorded `prepared_evidence` as well as mastery ≥ 3.
- **Legacy mapping and recomputation:** original history entries and assessment events are never rewritten or deleted. Legacy records without a context are mapped conservatively (`learn` → `formative`; `revise` with kind `retention` only → `retention` when delayed from a prior session and independent, otherwise `formative`; `interview` → `interview` without assumed unseen/follow-up credit; fallback → `formative`). Initial JSON migration records mapping rows and an `initial_mapping` audit row without changing derived metrics or legacy parity. `study.py recompute-evidence` or `migrate_json_to_sqlite.py --recompute-evidence [--export-json]` recalculates mastery/confidence/review/derived fields from preserved history, updates `assessment_evidence`, and writes an `assessment_recomputations` audit row containing before/after metrics and changed-field counts. Re-running is idempotent/no-op when mapping, policy, and records fingerprints are current; `--request-id` replays safely. Existing DB upgrades automatically recompute when legacy history lacks evidence rows.

### Verification, quarantine, and corrections (schema v5)

- **Content status registry (`content_items`):** every durable item — `note`, `flashcard`, `glossary_term`, and `artifact` — has a stable content id (`note:<event_id>`, `card:<card_id>`, `glossary:<subject>:<term_key>`, `artifact:<relative/path>`), target, session, path, sources, and one status:
  - `draft` — newly created by `note`, `flashcard`, `glossary add`, or `artifact`; excluded from revision and trusted views until approved.
  - `approved` — reviewed/accepted; visible in trusted read paths.
  - `quarantined` — rejected by review, blocked by an open high finding, or legacy content imported before v5; hidden from all trusted read/revision/recommendation paths.
  - `stale` — invalidated by a `correction`; hidden from trusted views and flagged for regeneration.
  - Legacy durable content is preserved byte-for-value in its original tables/exports but explicitly registered as `quarantined` with `legacy = 1` and reason `legacy content has no verification approval` by schema-v5 backfill and initial migration. `content migrate-legacy` idempotently registers any unregistered legacy cards/glossary terms/note files/artifact files; no legacy rows are deleted. Approve or reject explicitly with `content set-status --id ... --status approved|quarantined|draft --reviewer ... --reason ...`; manual `stale` is rejected—use `correction` so stale records always reference an audited correction.
- **Trusted vs archival read paths:** approved-only filters apply to `due-cards`, `notes`, `glossary list/show/search`, generated glossary pages, preflight `previous_context` notes and `glossary` context, dashboard `note_path`/artifact links, and `flashcards-data.js`. A same-session `draft` card may be referenced by an assessment in the session that created it; cross-session draft/quarantined/stale cards are refused, and review rejection does not rewrite already-recorded assessments (use `correction` for target-level stale evidence propagation). Compatibility JSON exports (`state/*.json`, `sessions/**`, `glossary/*.json`) remain full regenerated archival/migration exports including draft/quarantined history; they are not trusted learner-facing views. Use `content list --trusted` / `content show` to inspect status.
- **Pre-finish verification (`verify-session` / API `verify_session`):** runs automated checks over the target session:
  1. `provenance_sources` — durable content has non-empty registered source references that are active, fresh, non-conflicting, and support the target's required capability/scope; explicit content claims are validated through the same claim interface. Unknown IDs, inactive/quarantined/draft sources, stale sources, aggregator-only technical content, and conflicting sources fail.
  2. `content_consistency` — backing events exist, note/artifact files exist, cards exist with matching target/non-empty text, glossary terms exist in their subject with matching introduced target and linked cards, and event `content_id` references reconcile.
  3. `assessment_scope_evidence` — `validate_evidence_state` policy/context/score/Prepared checks pass, assessment targets are in session scope, and evidence ids match progress history.
  4. `preview_exclusions` — deferred and preview-only preflight concepts were not assessed in this learn session (except previously verified concepts from earlier sessions).
  5. `artifact_test_evidence` — every session artifact carries explicit passing structured test evidence: `schema_version` 1, `status: passed`, non-empty `command`, integer `exit_code` 0, non-empty `tester`, aware ISO `tested_at`, optional `summary`, and optional existing `evidence_path` (#8 interface).
  6. `misconception_remediation` — open misconceptions in session/target scope have remediation text or a review plan inside the near-term window (default 14 days, `policy.verification.misconception_review_days`).
  7. `session_event_state_reconciliation` — session record/pointer, session event membership, content session binding, and assessment event/history evidence reconcile.
- **Independent reviewer runs (`verification_runs`, `verification_findings`):** `verify-session` without `--reviewer-file` records `pending_review` (or `automated_failed`) and optionally writes a read-only reviewer packet (`--packet`). `verify-session --reviewer-file <result.json>` validates the schema_version 1 contract in `workflows/reviewer-contract.md` (session id, fresh read-only reviewer identity, decision, structured findings with severity/affected artifacts/status/timestamps, resolution required when resolved), stores the run/findings transactionally, approves draft/quarantined content on a clean `approve` with passing checks and zero open blocking findings, and quarantines affected content on reject or open blocking findings. Findings are updated by `finding_id` to preserve original reviewer/timestamp and record resolver/resolution/resolved_at; unresolved open findings persist across re-verification rounds. Review results can also be submitted for a closed session (`--session <id>`), which records/updates findings and quarantines affected content without rewriting the closed session.
- **Finish guard and override:** normal `finish` requires the latest verification run to be `verified` and its `subject_fingerprint` (session events/content data/file hashes/history) to match current session content; missing/stale/pending/failed/rejected verification or any open blocking (default `high`) finding raises before any session/progress/event write, so the transaction rolls back atomically and the session stays active/paused. `finish --interrupted` is always safe and skips verification (new drafts remain draft). `--override --override-reason <text> --maintainer <identity>` records an audited `overridden` verification run with `verified = 0`, an override event, and session verification status `overridden`; it never approves content or marks it verified and does not satisfy the normal verification gate. Missing override intent/reason/identity rejects atomically.
- **Correction propagation (`corrections`):** `correction --reason ...` with selectors `--target`, `--content-id`, `--path`, `--term`, or `--evidence-id` resolves the dependency closure (all content for selected targets, linked glossary↔card edges, glossary terms used in selected targets), marks included content `stale`, marks affected progress history/normalized evidence rows stale with `stale_by_correction`/`stale_reason`/`stale_at`/`needs_reevaluation` while preserving original score/timestamp/session/concept values, recomputes metrics excluding stale evidence, sets `flagged_for_reevaluation`, resets retention streak and schedules immediate re-review (`next_review_at`), writes the audit record/event with before snapshots and affected session ids (original sessions and assessment events remain unchanged), refreshes dashboard/flashcard/glossary views, and supports `--request-id` replay. Suggestions prioritize stale evidence with an `INTERVIEW` re-evaluation action and stale/draft/quarantined content is excluded from trusted views.
- **Misconceptions (`misconceptions`):** `misconception --target --text [--remediation] [--review-within-days N]` records/updates an open misconception in the active session; `--resolve <id> --resolution ...` resolves it; events are timestamped and `--request-id` replays safely.
- Rollback to JSON mode drops v5 tables (content statuses, verification runs/findings, corrections, misconceptions) because they are SQLite-authoritative and not exported to legacy JSON; legacy JSON still carries the underlying cards/glossary/notes/events/history. Re-migration re-registers legacy content as quarantined; any approvals/verification/correction audits must be re-recorded after rollback.
- Parity checks `content_items_normalized` and verification rows validate content statuses/sources/review/stale invariants, verification run payload agreement, override audit fields, and finding severity/status/resolver/timestamps; counts include v5 tables. `migrate_json_to_sqlite.py --check` stays strictly read-only and validates these normalized DB-authoritative tables without requiring legacy JSON inputs.

### Lesson preflight records (schema v3)

- `python3 scripts/study.py preflight --target <id> [--depth safe|interview-ready|prepared|expert] [--json] [--request-id]` assembles and records a versioned preflight in one SQLite transaction together with a `preflight` event. It never mutates progress, cards, mastery, or session state.
- A preflight payload stores: schema version, preflight id/version/timestamp, target subject/topic/curriculum outcomes, tier and Safe Target constraints, requested/effective depth and override state, prerequisite evidence with met/primer/blocker decisions and plans, structured canonical source metadata from the SQLite source registry (authority/evidence/capabilities/scope/licence/freshness/conflicts), the optional `knowledge_pack` integration boundary with source-ID registration and claim validation, compact target/prerequisite glossary context, bounded previous notes and weak-evidence/misconception context, explicit `scope.core` / `scope.deferred` / non-assessable `scope.preview_only`, an outcome-linked assessment blueprint (`approved_concepts`, `default_concept`, items), pacing budget/checkpoints, visual-library guidance manifest patterns, and an `active_session` context snapshot.
- Versioning keeps every historical preflight for a target (`version` increments); a new recording marks the previous row `current = 0` and inserts the new one as current in the same transaction. `--request-id` replays return the stored result with no duplicate record/event.
- Each preflight stores `fingerprint`/`context_checksums` over target definition, recursive prerequisite definitions, relevant structured source registry entries, preflight-relevant policy settings (including `evidence`), visual-library manifest bytes, knowledge-pack digest, depth, and preflight schema version. `start --mode learn` validates the current preflight for every target and rejects missing, superseded, wrong-depth, deactivated-target, or stale preflights (target/outcome/tier/safe_practical/prerequisite/source/policy/manifest/pack changes) and blocked prerequisite decisions. Refreshing preflight (`preflight --target ...`) creates the new current version.
- Prerequisite decisions: `met` when assessed evidence meets the required level and is not stale; `primer` for unassessed, weak, or stale evidence (bounded primer plan included); `blocker` when no study or assessment evidence exists (start is refused until the prerequisite is learned/assessed and preflight is refreshed).
- Learn sessions bind their target(s) to the accepted preflight id/version/fingerprint; assessments in those sessions validate an explicit `--concept` against `approved_concepts` plus previously verified concepts (score ≥ 2 in progress history/assessment events) and reject deferred/preview/unapproved concepts. Legacy active learn sessions without a binding, plus `interview` and `revise` sessions, retain their existing assessment behavior. Re-running `start --mode learn` for an already-active same-target session returns that session (`reused: true`) without starting a duplicate.
- The `knowledge_pack` section defines integration version 1 with a documented fallback (`curriculum outcomes + source registry views`) and optional `knowledge_packs/<subtopic-id>.json` (`schema_version: 1`, matching `target`) input. `sources` must reference registered active fresh source IDs and optional `claims` validate through `evaluate_claim_support` (`claim_validation`). Its digest and validation participate in staleness checks, so adding or changing a pack requires a preflight refresh. Pack source IDs never auto-approve unknown/inactive sources.
- `validate` checks preflight row/payload agreement, schema/depth/decision values, version ordering, current-record uniqueness, fingerprint/checksum agreement, scope assessability, and blueprint/default concept consistency. It also checks evidence contexts/fields, independence/hints consistency, retention-credit rules, Prepared independence/unseen/follow-up requirements (including assessment events and normalized rows), and recomputation audit payloads. `migrate_json_to_sqlite.py --check` also verifies normalized `preflights` rows against their payloads, normalized `assessment_evidence` rows against conservative history mapping, normalized progress-history evidence columns, and `assessment_recomputations` audit rows; legacy JSON has no preflight inputs, so DB-only preflights are not parity differences.
- Preflights are SQLite-authoritative and intentionally not exported to legacy JSON. Rolling back to JSON mode deletes the database and therefore drops preflight records and evidence audit/mapping rows; raw history and events remain in JSON exports, so re-migration/`recompute-evidence` reconstructs mappings and derived metrics. Re-record preflights after rollback if needed.

## StudyStore API and transactions

`StudyStore` in `scripts/study_lib/store.py` is the repository and transaction gateway. Domain mixins use it through transaction-aware storage helpers; they do not read or mutate JSON snapshots as state.

```python
from study_lib.store import StudyStore

store = StudyStore(root)
with store.transaction("manual") as tx:
    progress = tx.get_progress()
    tx.save_progress(progress)
    event = tx.append_event({...})
# tx.commit_result contains transaction_id, event_ids, state_version, committed_at
```

- `store.transaction(kind)` commits once on normal exit, increments `meta.state_version`, records a row in `transactions`, and rolls back every write on any exception.
- `store.execute_transaction(kind, callback, idempotency_key=...)` runs `callback(tx)` and returns a structured result:
  `{"transaction_id", "event_ids", "state_version", "committed_at", "kind", "idempotency_key", "result", "replayed"}`.
- Reusing an `idempotency_key` returns the stored result with `replayed=True` and performs no new writes. Reusing a key for a different operation kind raises `StoreError`.
- CLI mutating commands accept `--request-id <key>` for retry-safe execution. `Study.last_commit` exposes the last commit result programmatically.
- Every logical recorder mutation is one transaction: for example `preflight` writes the versioned preflight record/current pointer and `preflight` event together; `assess` writes progress/history, optional flashcard schedule, event, and session together; `finish` writes progress, session, current-session pointer, and event together; `retime --all` commits all corrections and events together; `glossary add/use` writes terms/provenance, event, and session together.
- Writers use `BEGIN IMMEDIATE` with a busy timeout, so concurrent commands serialize read-modify-write sections instead of losing updates. WAL permits readers during writes. Export/derived view regeneration uses a local export lock and atomically replaces files from the latest database state.

## Migration and parity

Run the explicit migration script:

```bash
python3 scripts/migrate_json_to_sqlite.py --json
python3 scripts/migrate_json_to_sqlite.py --check
python3 scripts/migrate_json_to_sqlite.py --recompute-evidence --export-json
python3 scripts/migrate_json_to_sqlite.py --inventory
python3 scripts/migrate_json_to_sqlite.py --export-json
```

- On first run, legacy JSON records are imported into a temporary SQLite file in one transaction. The temporary file replaces `state/study.db` only after import and parity checks complete, so a failed or corrupt input leaves no partial database. Original JSON inputs are never modified. Legacy history is mapped into `assessment_evidence` with an `initial_mapping` audit row without changing original history entries, assessment events, or derived metrics; parity stays exact.
- Stable session IDs, card IDs, event IDs, timestamps, targets, summary/time corrections, archived progress and history, milestone attempts, glossary order and provenance, current-session pointer, and chronological event order are preserved. Events present in `activity.jsonl` but missing from an older session file are reconciled into that session's derived history and reported.
- `--recompute-evidence` (or `study.py recompute-evidence`) applies conservative legacy context mappings, recalculates derived metrics, updates normalized evidence rows, and writes an auditable `assessment_recomputations` row with per-subtopic before/after metrics and changed fields. It is transactional and idempotent (no state-version bump or duplicate audit row when current); an existing DB migration auto-applies it when legacy history lacks evidence rows. If derived metrics change, use `--export-json` to refresh compatibility progress exports before `--check` parity; original history entries and event payloads remain untouched.
- Re-running migration is idempotent: existing records are skipped, missing stable IDs are inserted, and changed/database-only records are reported as differences rather than duplicated or overwritten. No transaction/state-version bump occurs when nothing is inserted.
- Parity checks reconcile configuration documents and normalized curriculum rows, normalized source rows/children/payloads plus `resources.json` and generated `resources.md` freshness, progress subtopic payloads plus denormalized columns/history rows/evidence columns, milestone gates/attempts, flashcards plus normalized columns, activity event IDs/order/content, session records plus normalized columns and session/event membership, current-session state, glossary term fields plus normalized aliases/avoid/source IDs/used-in/provenance rows, normalized preflight rows against their versioned payloads, normalized assessment evidence rows and recomputation audit rows, normalized row totals, document checksums, and SQLite integrity.
- `--check` is strictly read-only: it verifies a private temporary copy of the database, never imports records, never writes transactions/migration runs or WAL sidecars, and exits non-zero when parity fails or source/database differences (including source-only records) exist. Clean `--check` runs leave the database and filesystem unchanged.
- `study.py sync` imports changed `curriculum.json`/`policy.json` into SQLite in the same transaction as progress synchronization and records a `config_import` event. Missing authoring JSON files are ignored after cutover; the DB documents remain authoritative.

## Rollback and recovery

### Inspect the database

```bash
sqlite3 state/study.db ".tables"
sqlite3 state/study.db "SELECT transaction_id, kind, state_version, created_at FROM transactions ORDER BY state_version;"
sqlite3 state/study.db "SELECT COUNT(*) FROM events;"
```

Or use `StudyStore(root)`: `get_progress()`, `get_cards()`, `list_sessions()`, `list_events()`, `get_glossary(subject)`, `get_preflight(id)`, `get_current_preflight(target)`, `list_preflights()`, `get_content_item(id)`, `list_content_items(...)`, `list_verification_runs(session_id)`, `latest_verification_run(session_id)`, `list_findings(...)`, `list_corrections()`, `list_misconceptions(...)`, `list_transactions()`, and `integrity_check()`.

### Recover a consistent JSON copy

Regenerate all compatibility inputs from SQLite (optionally into another directory):

```bash
python3 scripts/migrate_json_to_sqlite.py --export-json
python3 scripts/migrate_json_to_sqlite.py --export-json --export-output /path/to/export
```

This rewrites `state/progress.json`, `state/flashcards.json`, `state/activity.jsonl`, `state/current_session.json`, `sessions/**/*.json`, `glossary/*.json`, `resources.json`, `resources.md`, `curriculum.json`, and `policy.json` from the database.

### Roll back to JSON mode

1. Stop running recorder commands.
2. Preserve the current database and any current exports if the pre-migration baseline is not already in version control. For a pre-migration snapshot, pass `--backup-dir <dir>` to `migrate_json_to_sqlite.py` before cutover, or restore the original JSON files from the pre-migration commit (initial migration itself never edits them).
3. Restore the desired JSON inputs/exports in place.
4. Remove `state/study.db` and any `state/study.db-wal` / `state/study.db-shm` sidecars. Preflights, evidence audit/mapping tables, content status/quarantine records, verification runs/findings, corrections, and misconceptions are SQLite-authoritative and are not part of legacy JSON exports; raw history/events/cards/glossary and derived metrics remain in the exports, and the source registry is preserved in `resources.json` (+ generated `resources.md`). The next migration prefers `resources.json` when rebuilding the v6 source registry and re-registers legacy content as quarantined.
5. The next `Study`/recorder command detects the missing database and atomically boots a fresh SQLite store from the restored JSON inputs. Verify with `python3 scripts/study.py validate`, `python3 scripts/migrate_json_to_sqlite.py --check`, and the test suite.

### Crash and failure recovery

- An uncommitted process crash leaves no committed rows; SQLite WAL recovery discards uncommitted transactions on the next connection.
- If the process crashes after a database commit but before compatibility exports/derived views are refreshed, retry the same command with its `--request-id`/`idempotency_key`: the database returns the stored result without duplicate writes and compatibility exports/derived views are refreshed from the database. Running `study.py dashboard` or `--export-json` also regenerates derived views.
- A failed multi-record mutation rolls back all SQL records/events (including preflight records/events, verification runs/findings/content status changes, and correction propagation) and leaves `state_version` and `transactions` unchanged. A failed normal finish gate leaves the session/progress/events/exports unchanged.
- SQLite provides local-file concurrency on one machine; avoid placing the project on a network filesystem that does not provide reliable byte-range locking.
