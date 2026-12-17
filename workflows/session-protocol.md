# Shared session protocol

Use this protocol from `coach`, `learn`, `interview`, and `revise`. Resolve all paths from the project root containing `AGENTS.md`.

## Before starting

1. Read `resources.md` when creating or modifying content.
2. Run `python3 scripts/study.py status` and inspect the active session through `python3 scripts/study.py current` (authoritative state lives in `state/study.db`; `state/current_session.json` is a derived export).
3. If a session is active or paused, offer to resume it or close it as interrupted. Do not silently start another.
4. Run `python3 scripts/study.py suggest --available-minutes <minutes>` when the next action is not explicit.
5. Start with the appropriate mode and stable subtopic IDs. Use `--help` for command syntax.

## During the session

- Record durable notes as they emerge with `note`; keep each note concise and tied to a subtopic.
- Add only genuinely useful retrieval cards with `flashcard`.
- Record each scored question with `assess`, including the question, a short answer summary, score, kind, and hints. Do not batch-invent evidence after the conversation.
- Record artifacts with `artifact` and other meaningful transitions with `event`.
- Use `pause` for a deliberate break and `resume` when work continues. All timestamps come from the CLI.

## While chaining skills

- Native-invoke the target skill when supported; otherwise read its canonical `SKILL.md`.
- Reuse the active session. For example, `learn` → `visualize` does not start a visualization study session.
- The skill that owns the active session remains responsible for closing it unless ownership is explicitly transferred in an `event`.

## Finishing

1. Record the final assessment, note, or artifact first.
2. Run `finish --summary "..."` with concrete coverage and remaining difficulty.
3. Run `suggest` for the next recommendation. The recorder refreshes dashboard data after mutations; regenerate explicitly after manual curriculum edits.
4. Report the session result briefly: what changed, evidence quality, files created, and what is next.

## Interrupted sessions

`current` reports the active session and last event. Resume only if the learner wants to continue. To close without counting the abandoned gap, use `finish --interrupted --summary "..."`; active time ends at the last recorded event rather than the recovery time.
