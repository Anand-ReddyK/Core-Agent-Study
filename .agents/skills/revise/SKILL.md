---
name: revise
description: Refresh earlier CS lessons through spaced retrieval, concise notes, and flashcards. Use for “revise”, “review old topics”, “quick refresher”, forgotten details, overdue flashcards, or repairing recall before a later interview.
---

# Revise

Use retrieval first and reading second. Revision is shorter and more targeted than a formal interview.

## Workflow

1. Read the source registry (`python3 scripts/study.py source list/show` or generated `resources.md`) and `workflows/session-protocol.md`, relevant notes, and flashcards through the CLI (`due-cards`); structured state lives in `state/study.db` and JSON files are derived exports.
2. Get due material with `python3 scripts/study.py due-cards` and trusted notes with `python3 scripts/study.py notes --target <id>`. Draft, quarantined, and stale cards/notes/glossary entries are intentionally hidden from trusted revision views until approved. If the user names a topic, prioritize its approved notes and weak evidence even when its cards are not due.
3. Read the compact glossary index for the subject(s) in scope before retrieving:
   ```bash
   python3 scripts/study.py glossary list --subject <subject>
   ```
   Use `glossary show` or `glossary search` only for full details, aliases, avoid guidance, or provenance. Reuse canonical terms in prompts and feedback; any unlisted technical term must be defined briefly inline on first use. The glossary never changes mastery by itself.
4. Start once with `--mode revise` and the selected subtopic IDs.
5. Ask one short retrieval prompt at a time. Mix flashcards, “explain in your own words”, definitions/canonical-term contrasts, comparisons, tiny traces, and one practical check. Do not begin by displaying every answer. If the learner uses an avoided term, correct it gently; this is learning, not interview scoring.
6. Reveal the saved note/card after the attempt, correct only the gap, and reread a longer explanation only when needed. Invoke `visualize` for an existing linked artifact or when one targeted visual would repair the misconception faster.
7. Record each retrieval with `assess`. Use `--context retention --kind retention` **only** for genuinely delayed independent retrieval; otherwise use `--context formative` (or `immediate_correction` for feedback comprehension). Only delayed independent retention extends the retention streak and next-review interval; same-session or hinted checks never do. Pass `--teaching-session`/`--taught-at` when the delay provenance needs to be explicit, record honest `--independence` (hints imply hinted), `--scenario`, `--follow-up`, answer summary, and `--card <card-id>` for a flashcard. Flashcards only extend their interval on qualified retention credit. During an active revise session, repair or add glossary terms that were missed or defined imprecisely:
   ```bash
   python3 scripts/study.py glossary add --subject <subject> --term "<Term>" --definition "<1-2 sentence subject-specific definition>" --tier <must-know|recognise|incidental> --target <subtopic-id> --source <source-id>
   ```
   Add aliases (`--alias`), discouraged substitutes (`--avoid "term|why"`), or a linked card (`--card-id`) when needed. Mark reused glossary terms with `glossary use --subject <subject> --terms <terms> --target <subtopic-id>`. One canonical entry per term per subject; glossary exposure is not mastery evidence.
8. Stop when due items are covered or the time budget ends. Report what returned reliably, what still needs relearning, and the next review/interview recommendation.
9. Before closing, run `python3 scripts/study.py verify-session --json --packet /tmp/review-packet.json`, have a fresh read-only reviewer return a result file via the `verify-session` skill (`workflows/reviewer-contract.md`), and submit `verify-session --reviewer-file /tmp/review-result.json --json`. Resolve findings or use an explicit audited maintainer override only when authorized; new cards/glossary terms stay hidden until approved. Finish with `finish --summary "..."` (or `finish --interrupted` if abandoning). Recommend `learn` for a fundamental gap or `interview` for stale formal evidence rather than repeatedly revising indefinitely.

## Completion

Due items were attempted before answers were shown, scores and next-review dates were recorded, notes/cards were repaired where needed, glossary terms introduced or missed were recorded or repaired, verification ran with an independent reviewer result, and the session was closed.
