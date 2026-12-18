# Shared session protocol

Use this protocol from `coach`, `learn`, `interview`, and `revise`. Resolve all paths from the project root containing `AGENTS.md`.

## Before starting

1. Read the source registry before creating or modifying content: use `python3 scripts/study.py source list/show` (authoritative SQLite records; `resources.md` is generated and `resources.json` is the compatibility export). Respect authority types, capabilities, scope, freshness, licence, and conflicts; validate scoped claims with `source check-claim`.
2. Run `python3 scripts/study.py status` and inspect the active session through `python3 scripts/study.py current` (authoritative state lives in `state/study.db`; `state/current_session.json` is a derived export).
3. If a session is active or paused, offer to resume it or close it as interrupted. Do not silently start another. A same-target active learn session is reused by `learn` rather than duplicated.
4. Run `python3 scripts/study.py suggest --available-minutes <minutes>` when the next action is not explicit.
5. **Start-time readiness check (mandatory before learn/revise/interview).** Run the read-only gate for every target:
   ```bash
   python3 scripts/study.py readiness --target <subtopic-id> --mode <learn|revise|interview> --json
   ```
   It reports knowledge-pack status/trust/binding, canonical pack content when trusted, trusted teaching counts, explicit non-teaching counts (quarantined/draft/stale/legacy — quarantined/draft/stale material is NOT teaching material), the taught-concept ledger, scope/terminology context, and structured remediation. If there is no current trusted independently reviewed published pack (missing/untrusted/draft/stale/quarantined), **automatically run the `research` workflow before starting**: author/import a valid draft, use a fresh independent read-only reviewer distinct from the author (never self-approve), publish with an explicit maintainer identity (`research publish --maintainer ... --reason ...`), then reload readiness/preflight and start from the canonical pack. Do not teach provisional/unverified material as if grounded and do not discover a missing pack only at finish.
6. For every `learn` session, run `python3 scripts/study.py preflight --target <subtopic-id>` (with `--depth` for an explicit depth choice) and apply its prerequisite primer/blocker decision, core/deferred/preview scope, and `knowledge_pack` grounding before `start --mode learn`. Refresh preflight when target, depth, curriculum scope, canonical source context, or pack revision changes; `start --mode learn` refuses missing/stale/blocked preflights. Provisional `provisional_ungrounded` start is refused by default (`knowledge_packs.allow_provisional_instruction: false`); only an explicit policy opt-in allows the labelled provisional fallback, and normal verification/finish still refuses ungrounded durable work.
7. Start with the appropriate mode and stable subtopic IDs. `start --mode learn` requires the preflight plus trusted pack (or explicit provisional policy opt-in); `start --mode revise` and `start --mode interview` run the trusted-pack readiness gate and refuse atomically with research remediation when blocked. Interview loads the trusted pack scope and canonical terminology context. Use `--help` for command syntax.

## During the session

- Record durable notes as they emerge with `note`; keep each note concise and tied to a subtopic.
- Add only genuinely useful retrieval cards with `flashcard`.
- Record each scored question with `assess`, including the question, a short answer summary, score, kind, evidence context (`--context`), hints, target concept(s), independence, unseen-scenario status, follow-up handling, and `--concept`/`--concepts` (preflight-approved or previously verified during learn; prior taught/assessed/trusted ledger concepts or canonical `term:<subject>:<term>` IDs during revise). Use `diagnostic` for orientation checks of the learner's current model (and untaught non-learn material automatically becomes diagnostic); `formative` for learning checks; `immediate_correction` for feedback-comprehension checks. Those contexts never extend the retention streak or review interval, and same-session checks cannot compound into a maximum interval. Do not batch-invent evidence after the conversation.
- **Taught-concept ledger and revise scope:** revision assessments stay within the ledger of prior assessment concepts, approved trusted glossary terms, and current trusted pack concepts/outcomes reported by `readiness`. Out-of-scope concepts are rejected atomically with the allowed list. Use `assess --preview` only for an explicit preview: it marks the record `preview`/`diagnostic`, bypasses revise scope, never affects mastery/confidence/scheduling, and is excluded from the taught ledger.
- **Gap handling rule:** if the learner says a term/concept was not taught, stop that line, correct scope, give an unattached preview/definition without scoring it, and keep any follow-up strictly within the concept just checked and previously taught mechanisms. Do not compound into extra untaught mechanisms. Never use quarantined/draft/stale material as a teaching or revision basis.
- Record artifacts with `artifact` and other meaningful transitions with `event`. For HTML lessons, produce structured passing evidence with `python3 scripts/verify_lesson.py <artifact-path> --evidence-out <path> --json` (headless Chrome/Chromium; validates local dependencies and JavaScript, requires DOM/assertion success and requested screenshot/DOM outputs, and fails nonzero on any failure), then attach it with `artifact --test-evidence-file <path>` or `verify_lesson.py --attach-target <id>`. Do not use one-off verification scripts; read commands/scripts with the project query commands instead of guessing internal JSON schemas.
- Use `--json` on mutating commands when machine-readable transaction IDs, event IDs, state versions, replay metadata, and postconditions are needed. Never chain independent recorder mutations with `&&`/`;` in a way that could record success after an earlier failed step; run separate commands or begin multi-command shell examples with `set -euo pipefail`. Do not let cleanup or a later successful command mask an earlier failure.
- Use `pause` for a deliberate break and `resume` when work continues. All timestamps come from the CLI.

## While chaining skills

- Native-invoke the target skill when supported; otherwise read its canonical `SKILL.md`.
- Reuse the active session. For example, `learn` → `visualize` does not start a visualization study session.
- The skill that owns the active session remains responsible for closing it unless ownership is explicitly transferred in an `event`.

## Verification, quarantine, and corrections

- New durable `note`, `flashcard`, `glossary add`, and `artifact` records are `draft` (or `quarantined` after rejection/high findings) and excluded from trusted revision/reference views (`due-cards`, `notes`, `glossary list/show/search`, generated glossary pages, preflight notes/glossary context, dashboard note/artifact links, `flashcards-data.js`) until verification approves them. `content list`/`content show` include `teaching_allowed`, `trust_label`, and `teaching_note`; quarantined/draft/stale rows are explicitly NON-TEACHING (NOT teaching material) and never a teaching/revise basis.
- Artifacts must include explicit passing structured test evidence (`--test-status passed --test-command ... --test-exit-code 0 --tester ... --tested-at ...` or `--test-evidence-file`). Prefer the shared lesson verifier for HTML artifacts: `python3 scripts/verify_lesson.py <artifact-path> --evidence-out <result.json> --json` produces schema_version 1 evidence compatible with `artifact --test-evidence-file`; `verify_lesson.py --attach-target <id>` attaches only passing evidence to the active session artifact flow. Verification fails missing/failed/malformed evidence, missing screenshot/DOM outputs, failed assertions, or browser/JavaScript/dependency errors; ad hoc verification scripts do not replace `scripts/verify_lesson.py` or `study.py`. Content provenance must reference registered active fresh sources with capabilities matching the target; aggregator/coverage-only sources cannot support technical content and quantitative/default/exclusivity/performance claims need scoped primary evidence. Record any misconception remediation or near-term review plan with `misconception` before finishing.
- Legacy imported notes/cards/glossary/artifacts are explicitly registered `quarantined` with history preserved; approve or reject them with `content set-status --id ... --status ... --reviewer ... --reason ...`.
- A later technical correction is a first-class operation: `correction --reason "..." --target <id>` (or `--content-id`, `--path`, `--term`, `--evidence-id`, `--pack <target>`) marks dependent pack revisions/content stale, flags affected evidence for re-evaluation, recomputes metrics and review scheduling, regenerates learner-facing views, and preserves original sessions/history. Source/curriculum/dependency changes propagate the same stale correction automatically.

## Finishing

1. Record the final assessment, note, artifact, or misconception plan first.
2. Run automated pre-finish verification and optionally write a read-only reviewer packet:
   ```bash
   python3 scripts/study.py verify-session --json --packet /tmp/review-packet.json
   ```
3. In a fresh read-only reviewer context (invoke the `verify-session` skill/agent or read `.agents/skills/verify-session/SKILL.md`), review the actual durable content, sources, outcomes, and evidence against `workflows/reviewer-contract.md`; return a host-independent JSON result file. Submit it:
   ```bash
   python3 scripts/study.py verify-session --reviewer-file /tmp/review-result.json --json
   ```
   Approval approves the session's draft/quarantined content; rejection or open high findings quarantine affected content. Resolve findings and repeat a fresh review round (reuse `finding_id` with `status: resolved`, `resolution`, timestamp). Never edit `state/study.db` directly or bypass verification silently.
4. Run `finish --summary "..."` with concrete coverage and remaining difficulty. Normal finish refuses missing/changed verification or unresolved high-severity findings atomically and leaves the session active. Only an explicit maintainer override (`--override --override-reason "..." --maintainer "..."`) closes with an audited `overridden` status that is never verified and does not approve content. Use it only when the maintainer explicitly authorizes closure.
5. Run `suggest` for the next recommendation. The recorder refreshes dashboard/flashcard/glossary data after mutations; regenerate explicitly after manual curriculum edits.
6. Report the session result briefly: what changed, verification outcome/findings, evidence quality, files created, and what is next.

## Interrupted sessions

`current` reports the active session and last event. Resume only if the learner wants to continue. To close without counting the abandoned gap, use `finish --interrupted --summary "..."`; active time ends at the last recorded event rather than the recovery time. Interrupted finish is safe without verification and leaves draft/quarantined content unapproved.
