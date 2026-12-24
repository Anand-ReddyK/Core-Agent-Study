# Legacy archive

`legacy/` is the complete retired CLI/static-HTML harness, preserving its original relative paths. It includes scripts and tests, the legacy SQLite store and exports, notes, Knowledge Packs, sessions, glossaries, static lessons/assets, study skills and workflows, historical documents, and the retired web-migration module/tests.

## Preservation boundary

The web migration preserved the core current model: subjects, curriculum, current progress and assessments, flashcards/SRS state, current notes, glossaries, sources, original Knowledge Packs, sessions, and misconceptions. It did **not** migrate the complete event/audit history, content quarantine/trust records, preflights, verification and transaction records, continuity structures, or eight static lessons and their assets. Those records remain available only here.

This is cold storage for recovery and historical inspection. Active backend, frontend, CI, and agent workflows do not read or execute it.

## Recovery warning

- Inspect SQLite files read-only and work on copies.
- The archived `backend/app/migration.py` was verified for a fresh or unchanged target only. Its upserts can overwrite newer web edits and reopen closed sessions; do not run it against `backend/data/workbench.db` or any evolving workbench database.
- Restoring omitted history requires a purpose-built merge/export, not copying an old database over the live one.
- Archived tests and skills describe the retired harness and are not part of current CI.
