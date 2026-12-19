---
name: revise
description: Refresh earlier CS lessons through spaced retrieval, concise notes, and flashcards. Use for “revise”, “review old topics”, “quick refresher”, forgotten details, overdue flashcards, or repairing recall before a later interview.
---

# Revise

Use retrieval first and reading second. Revision is shorter and more targeted than a formal interview.

## Workflow

1. Read the source registry (`python3 scripts/study.py source list/show` or generated `resources.md`) and `workflows/session-protocol.md`, relevant notes, and flashcards through the CLI (`due-cards`); structured state lives in `state/study.db` and JSON files are derived exports.
2. **Run the read-only start-time readiness gate for every target before revision starts:**
   ```bash
   python3 scripts/study.py readiness --target <subtopic-id> --mode revise --json
   ```
   It reports knowledge-pack status/trust/binding, canonical pack content when trusted, trusted teaching counts, explicit non-teaching quarantine/draft/stale/legacy counts, the taught-concept ledger, and remediation. **Quarantined/draft/stale content is NOT teaching material** and never makes revision ready. If there is no current trusted independently reviewed published pack (missing/untrusted/draft/stale/quarantined), **automatically run the `research` workflow before starting**: author/import a draft, have a fresh independent read-only reviewer distinct from the author review it (never self-approve), publish with an explicit maintainer identity, then reload readiness and revise from the canonical pack. `start --mode revise` refuses atomically with clear remediation when blocked; do not fall back to quarantined legacy items or wing it from memory.
3. Get due material with `python3 scripts/study.py due-cards` and trusted notes with `python3 scripts/study.py notes --target <id>`. Draft, quarantined, and stale cards/notes/glossary entries are intentionally hidden from trusted revision views until approved; `content list`/`content show` mark them `teaching_allowed: false` / NON-TEACHING (NOT teaching material). Never read or use quarantined/draft/stale rows as a teaching or revision basis; if review is needed, route through explicit `content set-status` review/approval or `correction`. If the user names a topic, prioritize its approved notes, canonical trusted pack content, and weak evidence even when its cards are not due.
4. Read the compact glossary index for the subject(s) in scope before retrieving:
   ```bash
   python3 scripts/study.py glossary list --subject <subject>
   ```
   Use `glossary show` or `glossary search` only for full details, aliases, avoid guidance, or provenance. Reuse canonical terms in prompts and feedback; any unlisted technical term must be defined briefly inline on first use. The glossary never changes mastery by itself.
5. Start once with `--mode revise` and the selected subtopic IDs. The recorder validates every target through readiness and binds the current trusted pack revision/digest to the session. Revise sessions remain locally paced and are reported as legacy/unphased by the pacing state machine (which is enforced for new learn sessions only); `current` still exposes any legacy/unphased pacing status, and finish/verification remain compatible.
6. Ask one short retrieval prompt at a time, strictly within the ready taught-concept ledger and trusted pack scope/terminology. Mix flashcards, “explain in your own words”, definitions/canonical-term contrasts, comparisons, tiny traces, and one practical check. Do not begin by displaying every answer. If the learner uses an avoided term, correct it gently; this is learning, not interview scoring.
   - **Gap handling rule:** if the learner says a term/concept was not taught, stop that line, correct scope, give an unattached preview/definition without scoring it, and keep any follow-up strictly within the concept just checked and previously taught mechanisms. Do not compound into extra untaught mechanisms. Use `assess --preview` only for an explicit unattached preview: it is forced to `preview`/`diagnostic`, never affects mastery/confidence/scheduling, and is excluded from the taught ledger.
7. Reveal the saved note/card after the attempt, correct only the gap, and reread a longer explanation only when needed. Invoke `visualize` for an existing linked artifact or when one targeted visual would repair the misconception faster.
8. Record each retrieval with `assess`. Use `--context retention --kind retention` **only** for genuinely delayed independent retrieval; otherwise use `--context formative` (or `immediate_correction` for feedback comprehension). Only delayed independent retention extends the retention streak and next-review interval; same-session or hinted checks never do. Pass `--teaching-session`/`--taught-at` when the delay provenance needs to be explicit, record honest `--independence` (hints imply hinted), `--scenario`, `--follow-up`, answer summary, and `--card <card-id>` for a flashcard. Pass `--concept`/`--concepts` from the readiness taught-concept ledger (assessment/pack/outcome concepts or canonical `term:<subject>:<term>` IDs); out-of-scope concepts are rejected with the allowed list unless explicitly marked `--preview` (diagnostic, unscored, excluded from the ledger). Flashcards only extend their interval on qualified retention credit. During an active revise session, repair or add glossary terms that were missed or defined imprecisely:
   ```bash
   python3 scripts/study.py glossary add --subject <subject> --term "<Term>" --definition "<1-2 sentence subject-specific definition>" --tier <must-know|recognise|incidental> --target <subtopic-id> --source <source-id>
   ```
   Add aliases (`--alias`), discouraged substitutes (`--avoid "term|why"`), or a linked card (`--card-id`) when needed. Mark reused glossary terms with `glossary use --subject <subject> --terms <terms> --target <subtopic-id>`. One canonical entry per term per subject; glossary exposure is not mastery evidence.
9. Stop when due items are covered or the time budget ends. Report what returned reliably, what still needs relearning, and the next review/interview recommendation.
10. Before closing, run `python3 scripts/study.py verify-session --json --packet /tmp/review-packet.json`, have a fresh read-only reviewer return a result file via the `verify-session` skill (`workflows/reviewer-contract.md`), and submit `verify-session --reviewer-file /tmp/review-result.json --json`. Resolve findings or use an explicit audited maintainer override only when authorized; new cards/glossary terms stay hidden until approved. Finish with `finish --summary "..."` (or `finish --interrupted` if abandoning). Recommend `learn` for a fundamental gap or `interview` for stale formal evidence rather than repeatedly revising indefinitely.

## Completion

Readiness confirmed trusted pack/material (auto-running the research workflow with a fresh independent reviewer and maintainer publish if missing), due items were attempted before answers were shown without quarantined/draft/stale material, scores stayed within the taught ledger (or explicit `assess --preview` diagnostics), notes/cards were repaired where needed, glossary terms introduced or missed were recorded or repaired, verification ran with an independent reviewer result, and the session was closed.
