---
name: syllabus
description: Edit the CS curriculum safely. Use to add, remove, archive, reorder, or change subjects/topics/subtopics, prerequisites, milestone outcomes, default depth, or source coverage while preserving learning history.
---

# Syllabus

Keep the curriculum editable without corrupting evidence or recommendations.

## Workflow

1. Read the source registry (`python3 scripts/study.py source list` or generated `resources.md`), `curriculum.json`, `RULEBOOK.md`, and the relevant current progress.
2. Translate the request into stable subject/topic/subtopic IDs and explicit Interview Ready/Prepared outcomes. Mark `safe_practical` only for high-value application skills required by the Safe Target.
3. Before referencing new source IDs, register the source transactionally with `python3 scripts/study.py source add ...` (it starts as `draft` with authority type, URLs, coverage, implementation/version scope, capabilities, licence, and dates). Review and activate with `source set-status --id ... --status active --reviewer ... --reason ...`, then run `source render` so `resources.json` and generated `resources.md` match SQLite. Never hand-edit generated `resources.md` or treat `resources.json` as a separate authority; validation rejects unsupported authority/capability/scope combinations, stale sources, and stale/tampered views.
4. Edit `curriculum.json` (the authoring input imported into SQLite):
   - Preserve existing IDs when renaming a title.
   - Check prerequisites form a valid, understandable sequence with no cycles.
   - Keep `prepared` and `expert` entries outside normal next-lesson selection.
   - Archive a node with history instead of deleting it. If an unstarted, newly created node is removed, confirm that no session, note, flashcard, or progress entry references it.
5. Content status/quarantine, verification findings, and corrections are owned by session workflows, not syllabus edits; `validate` checks the v5 content/verification/correction tables. Run:
   ```bash
   set -euo pipefail
   python3 scripts/study.py sync
   python3 scripts/study.py validate
   python3 -m unittest discover -s tests -v
   python3 scripts/study.py dashboard
   ```
   `sync` imports changed `curriculum.json`/`policy.json` into `state/study.db` and synchronizes progress in one transaction; `validate` checks authoritative database state. Validation also checks SQLite source registry validity/freshness/generated-view parity, source/curriculum capability-subject scope, glossary references (subjects, subtopics, active sources, cards, tiers), and preflight record integrity. Curriculum edits change target/scope/source fingerprints, so any current preflight for an affected target becomes stale; `start --mode learn` refuses it until `python3 scripts/study.py preflight --target <id>` (with the intended `--depth`) is re-run. Existing preflight history is preserved for audit. Glossary content is read-only from `syllabus`: report any glossary errors to the user or repair them through the owning `learn`/`revise` workflow rather than hand-editing terminology or compatibility JSON here. Refresh generated glossary pages if the curriculum affects them.
6. Report exactly what changed, how it affects Safe Target/milestone requirements, whether existing history was archived, and which preflights need refreshing.

## Completion

The configuration imports cleanly into SQLite, IDs and sources resolve, prerequisites are acyclic, progress is synchronized without losing history, any glossary reference errors are surfaced, tests pass, and the dashboard reflects the new curriculum. Re-run `python3 scripts/migrate_json_to_sqlite.py --export-json` only when reproducible JSON exports are explicitly needed; original authoring JSON remains the input.
