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
| Optional researched knowledge packs | `knowledge_packs/<subtopic-id>.json` | Optional content input read through the preflight `knowledge_pack` integration boundary; not required and not SQL state |
| Source registry and content | `resources.md`, `notes/**`, `artifacts/lessons/**`, `workflows/**`, docs, vendor assets | Human-readable content files, not SQL records |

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

Each event is stored once in `events` with its stable `event_id`, timestamp, targets, subjects, data, and optional `transaction_id`. A session's `events` list is derived from `events` by `session_id`, so session history and exported activity share the same event IDs. Progress history and milestone attempts are also normalized into ordered child tables while preserving their original payloads.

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

### Lesson preflight records (schema v3)

- `python3 scripts/study.py preflight --target <id> [--depth safe|interview-ready|prepared|expert] [--json] [--request-id]` assembles and records a versioned preflight in one SQLite transaction together with a `preflight` event. It never mutates progress, cards, mastery, or session state.
- A preflight payload stores: schema version, preflight id/version/timestamp, target subject/topic/curriculum outcomes, tier and Safe Target constraints, requested/effective depth and override state, prerequisite evidence with met/primer/blocker decisions and plans, canonical source metadata from `resources.md` and the evidence-quality classification, the optional `knowledge_pack` integration boundary, compact target/prerequisite glossary context, bounded previous notes and weak-evidence/misconception context, explicit `scope.core` / `scope.deferred` / non-assessable `scope.preview_only`, an outcome-linked assessment blueprint (`approved_concepts`, `default_concept`, items), pacing budget/checkpoints, visual-library guidance manifest patterns, and an `active_session` context snapshot.
- Versioning keeps every historical preflight for a target (`version` increments); a new recording marks the previous row `current = 0` and inserts the new one as current in the same transaction. `--request-id` replays return the stored result with no duplicate record/event.
- Each preflight stores `fingerprint`/`context_checksums` over target definition, recursive prerequisite definitions, relevant `resources.md` source entries, preflight-relevant policy settings (including `evidence`), visual-library manifest bytes, knowledge-pack digest, depth, and preflight schema version. `start --mode learn` validates the current preflight for every target and rejects missing, superseded, wrong-depth, deactivated-target, or stale preflights (target/outcome/tier/safe_practical/prerequisite/source/policy/manifest/pack changes) and blocked prerequisite decisions. Refreshing preflight (`preflight --target ...`) creates the new current version.
- Prerequisite decisions: `met` when assessed evidence meets the required level and is not stale; `primer` for unassessed, weak, or stale evidence (bounded primer plan included); `blocker` when no study or assessment evidence exists (start is refused until the prerequisite is learned/assessed and preflight is refreshed).
- Learn sessions bind their target(s) to the accepted preflight id/version/fingerprint; assessments in those sessions validate an explicit `--concept` against `approved_concepts` plus previously verified concepts (score ≥ 2 in progress history/assessment events) and reject deferred/preview/unapproved concepts. Legacy active learn sessions without a binding, plus `interview` and `revise` sessions, retain their existing assessment behavior. Re-running `start --mode learn` for an already-active same-target session returns that session (`reused: true`) without starting a duplicate.
- The `knowledge_pack` section defines integration version 1 with a documented fallback (`curriculum outcomes + resources.md`) and optional `knowledge_packs/<subtopic-id>.json` (`schema_version: 1`, matching `target`) input. Its digest participates in staleness checks, so adding or changing a pack requires a preflight refresh.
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
- Parity checks reconcile configuration documents and normalized curriculum rows, progress subtopic payloads plus denormalized columns/history rows/evidence columns, milestone gates/attempts, flashcards plus normalized columns, activity event IDs/order/content, session records plus normalized columns and session/event membership, current-session state, glossary term fields plus normalized aliases/avoid/source IDs/used-in/provenance rows, normalized preflight rows against their versioned payloads, normalized assessment evidence rows and recomputation audit rows, normalized row totals, document checksums, and SQLite integrity.
- `--check` is strictly read-only: it verifies a private temporary copy of the database, never imports records, never writes transactions/migration runs or WAL sidecars, and exits non-zero when parity fails or source/database differences (including source-only records) exist. Clean `--check` runs leave the database and filesystem unchanged.
- `study.py sync` imports changed `curriculum.json`/`policy.json` into SQLite in the same transaction as progress synchronization and records a `config_import` event. Missing authoring JSON files are ignored after cutover; the DB documents remain authoritative.

## Rollback and recovery

### Inspect the database

```bash
sqlite3 state/study.db ".tables"
sqlite3 state/study.db "SELECT transaction_id, kind, state_version, created_at FROM transactions ORDER BY state_version;"
sqlite3 state/study.db "SELECT COUNT(*) FROM events;"
```

Or use `StudyStore(root)`: `get_progress()`, `get_cards()`, `list_sessions()`, `list_events()`, `get_glossary(subject)`, `get_preflight(id)`, `get_current_preflight(target)`, `list_preflights()`, `list_transactions()`, and `integrity_check()`.

### Recover a consistent JSON copy

Regenerate all compatibility inputs from SQLite (optionally into another directory):

```bash
python3 scripts/migrate_json_to_sqlite.py --export-json
python3 scripts/migrate_json_to_sqlite.py --export-json --export-output /path/to/export
```

This rewrites `state/progress.json`, `state/flashcards.json`, `state/activity.jsonl`, `state/current_session.json`, `sessions/**/*.json`, `glossary/*.json`, `curriculum.json`, and `policy.json` from the database.

### Roll back to JSON mode

1. Stop running recorder commands.
2. Preserve the current database and any current exports if the pre-migration baseline is not already in version control. For a pre-migration snapshot, pass `--backup-dir <dir>` to `migrate_json_to_sqlite.py` before cutover, or restore the original JSON files from the pre-migration commit (initial migration itself never edits them).
3. Restore the desired JSON inputs/exports in place.
4. Remove `state/study.db` and any `state/study.db-wal` / `state/study.db-shm` sidecars. Preflights and evidence audit/mapping tables are SQLite-authoritative and are not part of legacy JSON exports; raw history/events and derived metrics remain in the progress export, and the next migration/recompute reconstructs evidence rows and audit history.
5. The next `Study`/recorder command detects the missing database and atomically boots a fresh SQLite store from the restored JSON inputs. Verify with `python3 scripts/study.py validate`, `python3 scripts/migrate_json_to_sqlite.py --check`, and the test suite.

### Crash and failure recovery

- An uncommitted process crash leaves no committed rows; SQLite WAL recovery discards uncommitted transactions on the next connection.
- If the process crashes after a database commit but before compatibility exports/derived views are refreshed, retry the same command with its `--request-id`/`idempotency_key`: the database returns the stored result without duplicate writes and compatibility exports/derived views are refreshed from the database. Running `study.py dashboard` or `--export-json` also regenerates derived views.
- A failed multi-record mutation rolls back all SQL records/events (including preflight records/events) and leaves `state_version` and `transactions` unchanged.
- SQLite provides local-file concurrency on one machine; avoid placing the project on a network filesystem that does not provide reliable byte-range locking.
