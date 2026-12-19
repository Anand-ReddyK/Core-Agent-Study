---
name: learn
description: Teach a CS subtopic interactively and save durable learning material. Use for “teach me”, “learn”, “explain”, a new prerequisite-ready topic, or relearning a misconception; automatically chains to visualize for useful diagrams or simulations.
---

# Learn

Teach toward the curriculum outcome, not toward a long information dump.

## Workflow

1. Read the source registry (`python3 scripts/study.py source list --json` or generated `resources.md`; `resources.json` is the compatibility export), the relevant entry in `curriculum.json`, and `workflows/session-protocol.md`. Respect source authority types, capabilities, implementation/version scope, freshness, licence notes, and conflicts; validate scoped claims with `source check-claim` rather than assuming a source ID proves a claim.
2. Resolve the target subject and subtopic from the user's request or the `coach` recommendation. **Run the read-only start-time readiness gate before preflight or any teaching/session start:**
   ```bash
   python3 scripts/study.py readiness --target <subtopic-id> --mode learn --json
   ```
   It reports knowledge-pack status/trust/binding, canonical pack content when trusted, trusted teaching counts, explicit non-teaching quarantine/draft/stale/legacy counts (**quarantined/draft/stale content is NOT teaching material**), the taught-concept ledger, scope/terminology context, and remediation. If no current trusted independently reviewed published pack exists (missing/untrusted/draft/stale/quarantined), **automatically run the `research` workflow before starting**: author/import a draft, have a fresh independent read-only reviewer distinct from the author review it (never self-approve), publish with an explicit maintainer identity (`research publish --maintainer ... --reason ...`), then reload readiness/preflight and teach from the canonical pack. Do not start a provisional/ungrounded lesson as if grounded; `policy.json` defaults `knowledge_packs.allow_provisional_instruction` to `false`, so `start --mode learn` refuses `provisional_ungrounded` unless that policy is explicitly opted in, and even then normal verification/finish still refuses ungrounded durable work.
   **Then run the mandatory lesson preflight before any teaching or session start:**
   ```bash
   python3 scripts/study.py preflight --target <subtopic-id>
   ```
   Add `--json` for structured data and `--depth interview-ready|prepared|expert` only when the learner explicitly chooses a deeper or narrower depth (default `safe`). Re-run preflight whenever the target, depth, curriculum outcomes/scope, canonical sources, policy pacing, or visual manifest changes. If the preflight is for a different target or depth, refresh it instead of teaching from the old plan.
3. Apply the preflight decisions and scope:
   - `prerequisites.decision == "blocker"`: do not start or teach the target; explain the missing prerequisite evidence and route to learning/verifying those prerequisites first, then refresh preflight.
   - `prerequisites.decision == "primer"`: open the lesson with the bounded prerequisite primer(s) from `prerequisites.primer_plan` and record any evidence under the prerequisite target.
   - Respect `curriculum.safe_target` and `curriculum.depth` constraints. Teach `scope.core` only; never assess `scope.deferred` or cross-subject `scope.preview_only` material. Explicit depth overrides are recorded in the preflight.
   - If the learner's question pulls ahead into preview/deferred material, teach it only as labelled preview and do not assess it in this session.
   - **Gap handling rule:** if the learner says a term/concept was not taught, stop that line, correct scope, give an unattached preview/definition without scoring it, and keep any follow-up strictly within the concept just checked and previously taught mechanisms. Do not compound into extra untaught mechanisms. Never use quarantined/draft/stale content as a teaching basis.
4. If no learn session is active, start once with the validated target(s):
   ```bash
   python3 scripts/study.py start --mode learn --targets <subtopic-id>
   ```
   Pass `--depth <depth>` when an explicit depth was chosen; it must match the current preflight. If `coach` already opened the correct active learn session, reuse it—`start` returns the existing session and never creates a second active session. `start --mode learn` itself refuses missing, stale, wrong-depth, or blocked preflights for any target. The session binds the preflight pacing budget, limits, planned teaching cycles, overload rules, and prerequisite-repair plan; `current`/`pace status --json` shows phase/history, engaged/remaining/overrun budget, extensions, overload/repair status, and legacy/unphased state. New learn sessions start in `orientation`; first teaching material auto-records `orientation -> instruction`.
5. **Follow and enforce the pacing state machine during the lesson:**
   - At or before the checkpoint, move `instruction -> consolidation` (`python3 scripts/study.py pace phase --phase consolidation --reason "checkpoint reached"`), or log an explicit learner-approved bounded extension (`pace extend --type time --learner-approved --reason "..."`, max bounded increments). Continuing instruction/assessing material past the checkpoint or hard limit without an extension is rejected atomically; past the hard limit starting/entering/resuming instruction is blocked unless a learner-approved extension exists. Already-recorded assessments and consolidation stay allowed; save wrap-up notes/flashcards during consolidation/assessment, but do not introduce new glossary terms after consolidation unless you return to instruction explicitly (`pace phase --phase instruction --reason "..."`, with an extension when needed). `finish` records legal closing transitions automatically when you have completed consolidation/assessment.
   - If the learner reports overload, immediately run `pace overload --concept <overloaded-concept> --reason "..."`: new material stops, instruction moves to consolidation, and at most ONE simplified repair/consolidation cycle targeting that concept is allowed (`pace repair --kind overload --concept <id> --json`); no new core concepts/new glossary material, and a second overload or additional material moves to wrap-up only. Record all overload/repair handling in history.
   - For preflight `primer` prerequisites, track bounded repair with `pace repair --kind prerequisite --prerequisite <id> --minutes <n> --reason "..."`; exceeding its budget/cycles requires a learner-approved time/depth extension or blocks further repair cycles.
   - Paused time and idle gaps above `session.idle_gap_minutes` do not consume the pacing budget; use explicit `pause`/`resume` around tool/agent time (agent work should not consume learner budget). Resume is guarded if instruction would continue past the checkpoint/hard limit. Legacy/unphased active sessions are grandfathered and reported as `legacy/unphased`, not failed.
   - Overruns emit reviewable `session_overrun` findings/events; `verify-session` fails unexplained overruns, illegal phase histories, and material after consolidation without a valid explanation/extension.
6. Use the preflight compact glossary context (`glossary` section) and, when you need more detail, the CLI glossary:
   ```bash
   python3 scripts/study.py glossary list --subject <subject> --target <subtopic-id>
   ```
   Use the compact list to conserve context; call `glossary show --subject <subject> --terms <terms>` or `glossary search --subject <subject> --query <query>` only when you need full definitions, aliases, avoid guidance, or provenance. Reuse known canonical terms and casing. Any technical term not in the glossary must be defined briefly inline on first use before relying on it. The glossary records vocabulary exposure, never mastery evidence.
7. Use the readiness/preflight context instead of ad-hoc file inspection: trusted teaching material and explicit quarantine separation (`readiness`), prior notes and misconception signals (`previous_context`), relevant structured canonical sources and their capabilities/cautions/freshness (`sources`), pacing budget/checkpoints (`pacing`), visual-library fit boundaries (`visuals`), and the active reviewed knowledge pack (`knowledge_pack`: when trusted, use it as canonical teaching input; when provisional/untrusted under explicit policy opt-in only, label instruction provisional and expect normal verification/finish to refuse). `content list`/`content show` mark quarantined/draft/stale rows `teaching_allowed: false` / NON-TEACHING (NOT teaching material); never use them as a teaching basis. Begin with the preflight orientation check or a concrete problem to reveal the learner's current model; record that orientation check with `--context diagnostic` so it never changes mastery, confidence, or scheduling. This is not a diagnostic for the whole curriculum.
8. Teach in short cycles:
   - Introduce one idea with a concrete example, following the preflight `scope.core` and assessment blueprint.
   - Ask a specific check or let the learner predict an outcome, using the preflight pacing checkpoints as a guide.
   - Correct the misconception precisely and adapt the next chunk; record a quick feedback-comprehension check with `--context immediate_correction`.
   - Connect the idea to the subtopic's Interview Ready outcome before adding Prepared detail allowed by the chosen depth.
   - When a new technical term is explicitly taught, record it during the active session:
     ```bash
     python3 scripts/study.py glossary add --subject <subject> --term "<Term>" --definition "<1-2 sentence subject-specific definition>" --tier <must-know|recognise|incidental> --target <subtopic-id> --source <source-id>
     ```
     Add `--alias` for genuinely accepted equivalents and `--avoid "term|why"` for discouraged substitutes. One canonical entry per term per subject. Non-exempt recognise-tier terms automatically get exactly one linked `Terminology (good to know):` draft card (stable `card_id`, definition back, source/pack provenance) in the same transaction; do not create terminology cards manually or pass `--card-id` for recognise terms (optional manual ordinary concept-card links are only for must-know/incidental/explicitly exempt terms; exemption uses `--card-exempt --card-exempt-reason "..."`). If correcting an existing entry is needed, use `glossary update --subject <subject> --term <Term> ...` (definition/aliases/avoid/sources/tier/exemption) rather than duplicating it: linked terminology card text updates in place preserving card ID and review schedule/history, approved term/card reverts to `draft`, quarantine stays quarantined; tier transitions create/archive cards with audit. Archive a term/card safely with `glossary archive --subject <subject> --term <Term> --reason "..."` (history preserved, removed from active/trusted/due views). Legacy terminology repair is audited/idempotent via `glossary reconcile` and runs automatically on schema-v8 migration. When reusing existing glossary terms in a new subtopic or session, mark them with `glossary use --subject <subject> --terms <terms> --target <subtopic-id>`. Keep canonical terms/aliases/avoid guidance in your explanations; correct avoided wording gently.
8. **Operational failures are not learner weaknesses:** if a tool/artifact check or verification attempt fails, record/allow the canonical `tool_failure`/`verification_failure` health event (or use `health record`) and fix the tooling/content; never frame agent/tool failures as learner weakness and never alter mastery/scores/scheduling for them. Maintainer project health (`study.py health [--json]`, generated `artifacts/project-health.html`) is maintainer-facing; health event history is retained indefinitely with structured metadata only. Only non-punitive pacing/overload guidance from `current` is learner-visible. Never hand-edit generated project-health files (`health render` regenerates them).
9. **Automatically invoke `visualize`** when a preflight `visuals` pattern matches the teaching goal or a process, state transition, hierarchy, packet path, memory layout, relation, timing, or simulation would make the idea clearer. Invoke it natively or read `.agents/skills/visualize/SKILL.md`. Reuse the active session and record the artifact with `artifact` using structured verifier evidence from `python3 scripts/verify_lesson.py <artifact-path> --evidence-out <json> ...` (attach with `artifact --test-evidence-file <json>`; never substitute ad hoc verification scripts or chain a failed verification into artifact recording). Respect each pattern's `good_for`/`not_good_for`; do not generate decoration when a concise text example teaches better.
10. **Use the readiness/preflight `knowledge_pack` section as canonical teaching input.** When `trusted: true`, teach from its reviewed explanations/concepts/claims/misconceptions/assessment prompts and cite its precise source locators; respect its version/implementation scope and licence notes. Each durable note/card/glossary/artifact and assessment automatically carries the active pack revision/digest provenance (do not strip it). If readiness/preflight reports `not_available`, `stale`, `draft`, `quarantined`, or `invalid`, stop and automatically run the `research` workflow (fresh independent read-only reviewer distinct from the author, maintainer publish with explicit identity), then reload readiness/preflight before teaching. Only if policy explicitly sets `allow_provisional_instruction: true` may a labelled `provisional_ungrounded` fallback start; normal verification will still fail `knowledge_pack_grounding`, finish will refuse, and durable work stays unverified until `research` publishes a current reviewed pack. Refresh preflight after a pack/source update makes it stale.
11. Save concise durable material as you go:
   ```bash
   set -euo pipefail
   python3 scripts/study.py note --target <id> --text "..."
   python3 scripts/study.py flashcard --target <id> --front "..." --back "..."
   ```
   Flashcards must test one useful recall unit, not whole paragraphs. Recognise-tier terms automatically get one-line definition flashcards prefixed `Terminology (good to know):` from `glossary add` (never duplicate them manually); glossary entries own their linked `card_id`. Use `glossary update`/`glossary archive` for lifecycle changes rather than hand-creating or splitting terminology cards.
12. End with the preflight outcome-linked interval check containing an explanation and an application/question follow-up. Record each item honestly with `assess`, the preflight blueprint concept, and an explicit **learning evidence context**:
    ```bash
    python3 scripts/study.py assess --target <subtopic-id> --concept <blueprint-concept-id> --score <0-4> --kind <recall|application> --context formative --question "..." --answer "..."
    ```
    - Orientation/model-revealing checks: `--context diagnostic` (never changes mastery, confidence, or review scheduling).
    - Normal learning checks: `--context formative` (limited same-session mastery effect, no retention streak/interval or confidence credit). Repeated same-session checks decay and cannot compound into a long review interval.
    - Feedback-comprehension checks after a correction: `--context immediate_correction` (minimal/no compounding mastery effect, no spaced-retention credit).
    - Do not use `interview` or `retention` contexts for same-session learning checks; `retention` is reserved for genuinely delayed independent retrieval in `revise`, and Prepared evidence requires independent unseen-scenario application with handled follow-up. Learning checks never count as Prepared evidence. Record `--independence`, `--scenario`, `--follow-up`, and answer summary honestly; hints > 0 is hinted evidence.
    During learn sessions, only preflight-approved core concepts or previously verified concepts are accepted; deferred/preview concepts are rejected by the recorder. If preflight must be refreshed mid-session because depth/scope changed, finish the current session first and start from the refreshed preflight rather than assessing out-of-scope material. The readiness/preflight taught-concept ledger records assessed/pack concepts and approved glossary terms for later revision scope.
13. Summarize what the learner can now do, remaining misconceptions, and the next evidence needed. Record any unresolved misconception with a remediation or near-term review plan:
    ```bash
    python3 scripts/study.py misconception --target <id> --text "..." --remediation "..." --review-within-days 7
    ```
14. **Verify before finish.** Run automated checks and write a reviewer packet:
    ```bash
    python3 scripts/study.py verify-session --json --packet /tmp/review-packet.json
    ```
    A fresh read-only reviewer (invoke the `verify-session` skill/agent or read `.agents/skills/verify-session/SKILL.md`; result contract in `workflows/reviewer-contract.md`) inspects the durable notes/cards/glossary/artifacts, sources, assessments, and artifact test evidence, then returns a host-independent JSON result file. Submit it and resolve every finding (resubmit resolved findings with their `finding_id` through a fresh review round):
    ```bash
    python3 scripts/study.py verify-session --reviewer-file /tmp/review-result.json --json
    ```
    New notes/cards/glossary terms/artifacts are `draft` and hidden from trusted views until verification approves them. Normal `finish` refuses missing/changed verification or unresolved high-severity findings atomically; only an explicit maintainer override (`--override --override-reason ... --maintainer ...`, audited and never marking content verified) bypasses it. Interrupted finish with `finish --interrupted` remains safe without verification. Then close normally:
    ```bash
    python3 scripts/study.py finish --summary "..."
    ```
15. Run `suggest` and offer the next action without automatically starting another session unless the user asked for a longer continuous session.

## Completion

The preflight and bound pacing plan were recorded and respected (including primer/blocker decisions, core/deferred/preview boundaries, phase transitions, checkpoint/extensions, overload/repair limits, and bound prerequisite repair), the learner has attempted the target outcome, misconceptions and useful notes are saved, visual artifacts are linked with explicit passing test evidence, new/reused glossary terms are recorded, assessments reference approved or previously verified concepts, verification was run with an independent reviewer result (or override/interrupt was explicitly audited), and the session is closed or deliberately left resumable.
