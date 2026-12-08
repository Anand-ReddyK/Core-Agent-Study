---
name: revise
description: Refresh earlier CS lessons through spaced retrieval, concise notes, and flashcards. Use for “revise”, “review old topics”, “quick refresher”, forgotten details, overdue flashcards, or repairing recall before a later interview.
---

# Revise

Use retrieval first and reading second. Revision is shorter and more targeted than a formal interview.

## Workflow

1. Read `resources.md`, `workflows/session-protocol.md`, relevant notes, and `state/flashcards.json` through the CLI.
2. Get due material with `python3 scripts/study.py due-cards`. If the user names a topic, prioritize its notes and weak evidence even when its cards are not due.
3. Start once with `--mode revise` and the selected subtopic IDs.
4. Ask one short retrieval prompt at a time. Mix flashcards, “explain in your own words”, comparisons, tiny traces, and one practical check. Do not begin by displaying every answer.
5. Reveal the saved note/card after the attempt, correct only the gap, and reread a longer explanation only when needed. Invoke `visualize` for an existing linked artifact or when one targeted visual would repair the misconception faster.
6. Record each retrieval with `assess`, using `kind=retention` when appropriate and `--card <card-id>` for a flashcard. Add or improve notes/cards when the old wording caused confusion.
7. Stop when due items are covered or the time budget ends. Report what returned reliably, what still needs relearning, and the next review/interview recommendation.
8. Finish with `finish --summary "..."`. Recommend `learn` for a fundamental gap or `interview` for stale formal evidence rather than repeatedly revising indefinitely.

## Completion

Due items were attempted before answers were shown, scores and next-review dates were recorded, notes/cards were repaired where needed, and the session was closed.
