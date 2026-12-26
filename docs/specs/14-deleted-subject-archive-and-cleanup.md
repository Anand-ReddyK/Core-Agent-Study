# Maintenance: Deleted-Subject Archive and Orphan Cleanup

Tracking: [GitHub #86](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/86) · Status: Ready for implementation · Child tickets: #109–#110

## Problem Statement

Deleting a Subject currently deletes only live database rows. Checkpoint threads in the separate checkpointer database, edit-builder drafts, Builder runs/events, and usage rows remain orphaned or unlinked, so deleted subjects still leave data and disk state.

## Solution

Archive deleted Subjects into a separate read-only archive database before removing them from the live workbench database, including checkpoint threads, drafts/edit drafts, Builder runs/events, and associated usage rows. Provide an idempotent explicit cleanup script that archives existing leftovers without running automatically on startup.

## User Stories

1. As a learner, I want to delete a Subject cleanly, so that no live drafts or sessions remain.
2. As a maintainer, I want deleted Subject data copied to a separate archive database before deletion, so that I can debug or inspect how the application worked without losing history.
3. As a maintainer, I want archive copy failure to abort live deletion with no partial mutation, so that data is never lost.
4. As a maintainer, I want archived snapshots include the Subject curriculum, progress/evidence, notes, glossary, packs/resources, sessions/turns/summaries, checkpoints, drafts/edit drafts, Builder runs/events, and usage rows, so that the snapshot is referentially useful.
5. As a maintainer, I want shared source rows handled safely so deleting one Subject does not corrupt another Subject that shares a Source, so that isolation holds.
6. As a maintainer, I want archive data read-only and inspectable locally, so that debugging does not risk corrupting active state.
7. As a maintainer, I want an idempotent cleanup command with dry-run and explicit archive-and-remove modes for existing Python checkpoint threads/edit draft/orphan usage, so that I can clean live data only when I approve it.
8. As a maintainer, I want HTTP and CLI tests on temporary stores, so that archive verification cannot affect live data.

## Implementation Decisions

### Deleted-subject archive

- Add a separate archive SQLite database configured by environment path (default runtime archive path under data directory, separate from `workbench.db` and `checkpoints.db`). Archive schema is read-only from app perspective after creation and omnidirectional; it is directly inspectable with SQLite/CLI. No workbench UI is required in this spec.
- Deleting a Subject through the API first writes a self-contained archive snapshot, then removes live data. Snapshot includes all Subject-owned rows across curriculum, prerequisites, progress/mastery, assessment evidence, milestones, misconceptions, notes, flashcards, glossary and child tables, Knowledge Packs/revisions/claims/reviews/dependencies, Resource entries/gaps, Teaching Anchors, Lesson Pages, Visual Artifacts, sessions/turns/events/summaries, session goals/state, and referenced shared Source records copied into archive namespace, plus subject links. IDs are preserved inside the archive snapshot; archive namespace prevents collisions if a shared source remains live for another Subject. Only shared sources still used by other live Subjects remain in live DB; unreferenced orphan sources follow existing cleanup.
- Snapshot also copies checkpoint data for every thread belonging to the Subject's sessions (including session-associated verification/compaction/research threads if recorded) into archive checkpoint tables keyed by archived Subject namespace, then live checkpoint threads are deleted through the checkpointer deletion path. Copy includes raw checkpoint/write metadata needed to inspect messages/history offline.
- Snapshot includes Subject-related drafts/edit drafts (including drafts whose embedded subject references the deleted Subject), their messages/proposals/handoff, related Builder runs/events, and `model_usage` rows linked to the Subject's sessions or related Builder runs/records. Live rows are then removed; live usage retains no dangling deleted-subject rows. (Usage attribution from PR #78 remains for live data.)
- Archive write must succeed before live deletion commits; on archive failure return structured error and leave live rows/checkpoint threads/drafts/usage intact. Deletion remains idempotent at API behavior level (missing subject returns existing not-found behavior).
- Existing leftovers: provide an idempotent command/script with dry-run default showing subjects/sessions/checkpoint threads/drafts/usage to archive; explicit apply mode archives them and removes from live DB, including deleted `python-interview-prep` threads and `edit-7abae05304f8`-style rows. Do not run automatically at startup and never run against live data during tests.

## Testing Decisions

- Test via public HTTP/API with temporary workbench/checkpoint/archive DB paths; fake only external provider/search/fetch boundaries. Test cleanup command through its CLI/script seam with temp paths. Never use live DBs or delete live Subjects in tests.
- Archive tests: delete Subject archives complete referentially consistent snapshot (curriculum/progress/evidence/notes/glossary/packs/resources/artifacts/sessions/turns/checkpoints/drafts/builder runs/events/usage), removes live rows and checkpoint threads, preserves shared Source used by another Subject, aborts on archive failure with zero live mutation, archive read-only inspection works, missing subject behavior unchanged. Cleanup command dry-run no mutation; apply mode idempotent archives/removes temp leftovers.
- Prior art: schema migrations, Subject deletion tests and temporary-path fixtures.

## Out of Scope

- No live data deletion or migration run during implementation; cleanup command execution against the real workbench requires explicit user approval later.
- No workbench UI for browsing archives.
- No subject restore/undelete flow in this spec.
- No archival of unrelated global settings/providers/policy/recommendation board rows not belonging to the deleted Subject.
- No changes to active Subject deletion UI beyond existing action behavior.

## Further Notes

- This spec preserves deleted-subject history for debugging and learning instead of purging. Git history keeps historical spec documents; completed specs 01–06 do not need restoration.
- PR #78 added `builder_runs`/`builder_run_events` and extra `model_usage` attribution columns; archive/cleanup must include them. PR #61 source-grounding rules remain unchanged.

## Reliability integration

Archive and cleanup must cover the added state and respect recovery windows. Treat cross-store purge as recoverable phases; never claim a single SQLite commit spans independent connections.

- **#109:** Quiesce subject-owned writers. Snapshot receipts, execution state, interactions, plan revisions, challenges and evidence. Use durable phase markers across stores; reconcile interrupted purge before allowing access. Crash tests before archive verification leave live state intact; after the commit decision, restart completes purge idempotently without resurrecting work or deleting shared data. Additional blockers: #149.
- **#110:** Use the same guarded retention and purge checks as archive. Exclude active runs, unexpired recovery references and committed evidence. Dry-run reports protected exclusions; interrupted apply resumes without duplicated snapshots or lost evidence.

Before implementation, inspect [primary reference](https://docs.langchain.com/oss/python/langgraph/interrupts) and [worked example or guidance](https://www.sqlite.org/atomiccommit.html). Compare SQLite commit boundaries with interrupt replay. Test the gap between separate stores instead of assuming a shared transaction.

## Implementation Tickets

| GitHub issue | Issue name | What it tackles | Considered done when |
|---|---|---|---|
| #109 | Deleted-subject archive database and atomic deletion snapshot | Adds archive SQLite schema/config, snapshot copy of all Subject-related rows/checkpoints/drafts/builder runs/usage, atomic failure behavior, live deletion/checkpoint purge, shared-source safety | Temp-DB HTTP tests verify complete archive snapshot, live deletion, shared Source preservation, failure leaves zero mutation, checkpoint/draft/builder/usage copied and removed, re-delete behavior; blocked by spec 13 completion. Crash tests before archive verification leave live state intact; after the commit decision, restart completes purge idempotently without resurrecting work or deleting shared data. |
| #110 | Existing orphan cleanup command with dry-run/apply | Adds idempotent explicit CLI/script to archive existing orphan checkpoint threads/edit drafts/usage leftovers, with dry-run default | Temp-path CLI tests show dry-run no mutation and apply archives/removes leftovers idempotently; live data untouched unless explicitly invoked; blocked by #109. Dry-run reports protected exclusions; interrupted apply resumes without duplicated snapshots or lost evidence. |
