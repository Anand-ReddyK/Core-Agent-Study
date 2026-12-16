---
name: learn
description: Teach a CS subtopic interactively and save durable learning material. Use for “teach me”, “learn”, “explain”, a new prerequisite-ready topic, or relearning a misconception; automatically chains to visualize for useful diagrams or simulations.
---

# Learn

Teach toward the curriculum outcome, not toward a long information dump.

## Workflow

1. Read `resources.md`, the relevant entry in `curriculum.json`, and `workflows/session-protocol.md`.
2. Resolve the target subject and subtopic from the user's request or the `coach` recommendation. Confirm its prerequisites and whether the requested depth exceeds the Safe Target. Log any explicit depth override with `event`.
3. If no learn session is active, run:
   ```bash
   python3 scripts/study.py start --mode learn --targets <subtopic-id>
   ```
   If `coach` already opened the correct session, reuse it. Never create a second active session.
4. Read the compact glossary index before teaching:
   ```bash
   python3 scripts/study.py glossary list --subject <subject> --target <subtopic-id>
   ```
   Use the compact list to conserve context; call `glossary show --subject <subject> --terms <terms>` or `glossary search --subject <subject> --query <query>` only when you need full definitions, aliases, avoid guidance, or provenance. Reuse known canonical terms and casing. Any technical term not in the glossary must be defined briefly inline on first use before relying on it. The glossary records vocabulary exposure, never mastery evidence.
5. Begin with a small orientation question or concrete problem to reveal the learner's current model. This is not a diagnostic for the whole curriculum.
6. Teach in short cycles:
   - Introduce one idea with a concrete example.
   - Ask a specific check or let the learner predict an outcome.
   - Correct the misconception precisely and adapt the next chunk.
   - Connect the idea to the subtopic's Interview Ready outcome before adding Prepared detail.
   - When a new technical term is explicitly taught, record it during the active session:
     ```bash
     python3 scripts/study.py glossary add --subject <subject> --term "<Term>" --definition "<1-2 sentence subject-specific definition>" --tier <must-know|recognise|incidental> --target <subtopic-id> --source <source-id>
     ```
     Add `--alias` for genuinely accepted equivalents, `--avoid "term|why"` for discouraged substitutes, and `--card-id <id>` when linked to a flashcard. One canonical entry per term per subject. If correcting an existing entry is needed, report/handle through revision rather than duplicating it. When reusing existing glossary terms in a new subtopic or session, mark them with `glossary use --subject <subject> --terms <terms> --target <subtopic-id>`. Keep canonical terms/aliases/avoid guidance in your explanations; correct avoided wording gently.
7. **Automatically invoke `visualize`** when a process, state transition, hierarchy, packet path, memory layout, relation, timing, or simulation would make the idea clearer. Invoke it natively or read `.agents/skills/visualize/SKILL.md`. Reuse the active session and record the artifact with `artifact`. Do not generate decoration when a concise text example teaches better.
8. Save concise durable material as you go:
   ```bash
   python3 scripts/study.py note --target <id> --text "..."
   python3 scripts/study.py flashcard --target <id> --front "..." --back "..."
   ```
   Flashcards must test one useful recall unit, not whole paragraphs. Recognise-tier terms still get one-line definition flashcards prefixed `Terminology (good to know):`; glossary entries are separate and may link a card with `card_id`.
9. End with a short interview-style check containing an explanation and an application/question follow-up. Record each item honestly with `assess`; learning checks use lower mastery weight than formal interviews automatically.
10. Summarize what the learner can now do, remaining misconceptions, and the next evidence needed. Finish:
    ```bash
    python3 scripts/study.py finish --summary "..."
    ```
11. Run `suggest` and offer the next action without automatically starting another session unless the user asked for a longer continuous session.

## Completion

The learner has attempted the target outcome, misconceptions and useful notes are saved, visual artifacts are linked when used, new/reused glossary terms are recorded, assessments are recorded, and the session is closed or deliberately left resumable.
