# Maintenance: Deleted-Subject Archive, Builder Context Slimming, and Context Diagnostics

Tracking: [GitHub #86](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/86) · Status: Ready for implementation · Child tickets: #109–#112

## Problem Statement

Deleting a Subject currently deletes only live database rows. Checkpoint threads in the separate checkpointer database, edit-builder drafts, Builder runs/events, and usage rows remain orphaned or unlinked, so deleted subjects still leave data and disk state. The handoff also found that Subject Builder calls resend the full draft JSON and research JSON on every message, producing huge input-token rows; PR #78 fixed attribution but not prompt size. Prompt/session diagnostics do not provide a per-turn section token breakdown, making context growth and cache regressions hard to inspect.

## Solution

Archive deleted Subjects into a separate read-only archive database before removing them from the live workbench database, including checkpoint threads, drafts/edit drafts, Builder runs/events, and associated usage rows. Provide an idempotent explicit cleanup script that archives existing leftovers without running automatically on startup. Slim Builder context by sending compact relevant state/slices instead of full draft/research JSON every call while keeping proposal fidelity. Add per-turn prompt/context token breakdown diagnostics through the existing inspector/debug surfaces with credentials redaction.

## User Stories

1. As a learner, I want deleting a Subject removes it cleanly from the active workbench so, so that deleted Python subjects do not leave UI/draft remnants.
2. As a maintainer, I want deleted Subject data copied to a separate archive database before deletion, so that I can debug or inspect how the application worked without losing history.
3. As a maintainer, I want archive copy failure to abort live deletion with no partial mutation, so that data is never lost.
4. As a maintainer, I want archived snapshots include the Subject curriculum, progress/evidence, notes, glossary, packs/resources, sessions/turns/summaries, checkpoints, drafts/edit drafts, Builder runs/events, and usage rows, so that the snapshot is referentially useful.
5. As a maintainer, I want shared source rows handled safely so deleting one Subject does not corrupt another Subject that shares a Source, so that isolation holds.
6. As a maintainer, I want archive data read-only and inspectable locally, so that debugging does not risk corrupting active state.
7. As a maintainer, I want an idempotent cleanup command with dry-run and explicit archive-and-remove modes for existing Python checkpoint threads/edit draft/orphan usage, so that I can clean live data only when I approve it.
8. As a maintainer, I want Builder calls to stop resending full draft and research JSON on every message, so that Builder input tokens drop and latency/cost improve.
9. As a maintainer, I want Builder proposal validation, edit fidelity, shared UI, and debug action chains to remain unchanged while context is slimmed, so that no authoring behavior regresses.
10. As a maintainer, I want Builder prompts to keep a stable leading prefix where possible, so that Builder caching improves alongside size.
11. As a maintainer, I want per-turn token breakdown by section (frozen prefix, static rules, core slices, tail corrections, tool schemas, transcript, compaction summary, plan snapshot, Resource Agent result), so that I can see what consumes context.
12. As a maintainer, I want diagnostics redacted for credentials and integrated into existing prompt/usage inspector surfaces, so that no secrets leak and UI stays consistent.
13. As a maintainer, I want archive and diagnostics behavior tested at public HTTP/CLI and React mocked-client seams with temporary DBs, so that tests never touch live workbench data.

## Implementation Decisions

### Deleted-subject archive

- Add a separate archive SQLite database configured by environment path (default runtime archive path under data directory, separate from `workbench.db` and `checkpoints.db`). Archive schema is read-only from app perspective after creation and omnidirectional; it is directly inspectable with SQLite/CLI. No workbench UI is required in this spec.
- Deleting a Subject through the API first writes a self-contained archive snapshot, then removes live data. Snapshot includes all Subject-owned rows across curriculum, prerequisites, progress/mastery, assessment evidence, milestones, misconceptions, notes, flashcards, glossary and child tables, Knowledge Packs/revisions/claims/reviews/dependencies, Resource entries/gaps, Teaching Anchors, Lesson Pages, Visual Artifacts, sessions/turns/events/summaries, session goals/state, and referenced shared Source records copied into archive namespace, plus subject links. IDs are preserved inside the archive snapshot; archive namespace prevents collisions if a shared source remains live for another Subject. Only shared sources still used by other live Subjects remain in live DB; unreferenced orphan sources follow existing cleanup.
- Snapshot also copies checkpoint data for every thread belonging to the Subject's sessions (including session-associated verification/compaction/research threads if recorded) into archive checkpoint tables keyed by archived Subject namespace, then live checkpoint threads are deleted through the checkpointer deletion path. Copy includes raw checkpoint/write metadata needed to inspect messages/history offline.
- Snapshot includes Subject-related drafts/edit drafts (including drafts whose embedded subject references the deleted Subject), their messages/proposals/handoff, related Builder runs/events, and `model_usage` rows linked to the Subject's sessions or related Builder runs/records. Live rows are then removed; live usage retains no dangling deleted-subject rows. (Usage attribution from PR #78 remains for live data.)
- Archive write must succeed before live deletion commits; on archive failure return structured error and leave live rows/checkpoint threads/drafts/usage intact. Deletion remains idempotent at API behavior level (missing subject returns existing not-found behavior).
- Existing leftovers: provide an idempotent command/script with dry-run default showing subjects/sessions/checkpoint threads/drafts/usage to archive; explicit apply mode archives them and removes from live DB, including deleted `python-interview-prep` threads and `edit-7abae05304f8`-style rows. Do not run automatically at startup and never run against live data during tests.

### Builder context slimming

- Replace per-message full draft JSON + full research JSON + full proposal history dumps with a compact context builder: stable static Builder instruction prefix where possible; compact canonical draft summaries/section slices and research summary relevant to current proposal/revision; only the proposal history needed for stale/review decisions; full draft/research values retrievable on demand through an explicit read/retrieval seam rather than resent every turn. Preserve all proposal validation, stale detection, source grounding/active-citation repair, shared Builder UI/debug action-chain semantics, and edit draft behavior from PR #61/#78.
- Record/trace builder context size via existing debug/usage capture; tests capture model inputs at Builder HTTP/SSE seam and assert raw full JSON is not embedded every message where compact slices suffice, token counts drop, and existing Builder proposal/source-grounding/shared-UI tests remain green.

### Context/token diagnostics

- Extend session and Builder prompt capture/inspector data with a per-turn token breakdown by section: frozen prefix/static rules/Mission/core slices/dynamic tail corrections/tool schemas/conversation transcript/compaction working memory/Teaching Plan snapshot/Resource Agent response, plus totals and estimated vs reported usage where available. Section breakdown calculates from the same assembled model input used for invocation, not a parallel approximation.
- Show breakdown inside existing inspector/usage surfaces (reuse PR #78 `InspectorPrompt`/`InspectorUsage`/`UsageFooter` patterns) in collapsible read-only form; redact credentials/bearer tokens and avoid exposing hidden provider secrets. No new live DB external dependencies; diagnostics storage follows existing prompt-capture/debug persistence.

## Testing Decisions

- Test via public HTTP/API with temporary workbench/checkpoint/archive DB paths; fake only external provider/search/fetch boundaries. Test React inspector changes through mocked HTTP client; test cleanup command through its CLI/script seam with temp paths. Never use live DBs or delete live Subjects in tests.
- Archive tests: delete Subject archives complete referentially consistent snapshot (curriculum/progress/evidence/notes/glossary/packs/resources/artifacts/sessions/turns/checkpoints/drafts/builder runs/events/usage), removes live rows and checkpoint threads, preserves shared Source used by another Subject, aborts on archive failure with zero live mutation, archive read-only inspection works, missing subject behavior unchanged. Cleanup command dry-run no mutation; apply mode idempotent archives/removes temp leftovers.
- Builder tests: capture actual model inputs through Builder chat HTTP/SSE seam and debug trace; assert size reduction/no full raw JSON repeat, stable prefix where applicable, proposal apply/reject/stale/source-grounding fidelity, shared UI/debug tests green, usage attribution unchanged.
- Diagnostics tests: captured prompt sections reconcile to model input/token counts across Learn/Revise and Builder turns, compaction summary/plan snapshot/Resource Agent sections counted, redaction removes secrets, inspector renders collapsible breakdown, existing usage footer tests preserved.
- Prior art: schema/migration tests, subject deletion/subject-drafts/builder chat trace/debug API tests, Source grounding tests, prompt-inspector/usage-footer tests, temporary-path fixtures.

## Out of Scope

- No live data deletion or migration run during implementation; cleanup command execution against the real workbench requires explicit user approval later.
- No workbench UI for browsing archives.
- No subject restore/undelete flow in this spec.
- No archival of unrelated global settings/providers/policy/recommendation board rows not belonging to the deleted Subject.
- No new Builder authoring features or proposal semantics beyond context compaction/retrieval.
- No redesign of diagnostics beyond per-turn section token breakdown and redaction.
- No changes to active Subject deletion UI beyond existing action behavior.

## Further Notes

- This spec preserves deleted-subject history for debugging and learning instead of purging. Git history keeps historical spec documents; completed specs 01–06 do not need restoration.
- PR #78 added `builder_runs`/`builder_run_events` and extra `model_usage` attribution columns; archive/cleanup must include them. PR #61 source-grounding rules remain unchanged.
- Diagnostics should make future KV-cache and context regressions visible without inspecting raw DBs.

## Implementation Tickets

| GitHub issue | Issue name | What it tackles | Considered done when |
|---|---|---|---|
| #109 | Deleted-subject archive database and atomic deletion snapshot | Adds archive SQLite schema/config, snapshot copy of all Subject-related rows/checkpoints/drafts/builder runs/usage, atomic failure behavior, live deletion/checkpoint purge, shared-source safety | Temp-DB HTTP tests verify complete archive snapshot, live deletion, shared Source preservation, failure leaves zero mutation, checkpoint/draft/builder/usage copied and removed, re-delete behavior; blocked by spec 13 completion |
| #110 | Existing orphan cleanup command with dry-run/apply | Adds idempotent explicit CLI/script to archive existing orphan checkpoint threads/edit drafts/usage leftovers, with dry-run default | Temp-path CLI tests show dry-run no mutation and apply archives/removes leftovers idempotently; live data untouched unless explicitly invoked; blocked by #109 |
| #111 | Subject Builder compact context and retrieval | Replaces per-message full draft/research/proposal JSON dumps with compact relevant slices/summary and on-demand retrieval while preserving proposal/source-grounding behavior | Builder HTTP/SSE capture tests show reduced context/no full JSON repeat; proposal/stale/source-grounding/debug/shared-UI regression tests pass; independent of archive tickets |
| #112 | Per-turn context token breakdown diagnostics | Adds section token breakdown to actual model-input capture and inspector/usage UI with redaction | Learn/Revise and Builder tests reconcile breakdown to actual input across prefix/tail/tools/transcript/compaction/plan/Resource Agent; secrets redacted; React inspector tests pass; independent of archive tickets |
