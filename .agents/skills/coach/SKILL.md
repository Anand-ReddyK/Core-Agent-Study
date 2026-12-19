---
name: coach
description: Decide the next CS study action and coordinate sessions. Use for “continue”, “start studying”, “what should I do next?”, progress/dashboard requests, returning after a gap, subject balancing, or resuming interrupted work.
---

# Coach

Coordinate the next useful action; do not manufacture learning evidence by coaching alone.

## Workflow

1. Read the source registry (`python3 scripts/study.py source list` or generated `resources.md`), `RULEBOOK.md`, and `workflows/session-protocol.md`. Paths are relative to the project root containing `AGENTS.md`.
2. Run:
   ```bash
   set -euo pipefail
   python3 scripts/study.py current
   python3 scripts/study.py status
   ```
3. If a session is active or paused, summarize its topic and last event, pacing phase/budget status (`current` exposes phase history, engaged/active-learning/overrun/remaining budget, extensions, overload/repair, and legacy/unphased state; `pace status --json` gives full detail), and its verification status. Offer **resume** or **close as interrupted**. Resume with the owning skill recorded in the session; if instruction would resume past the checkpoint/hard limit without a learner-approved extension, explain that `resume` is guarded and consolidate/extend first (or close interrupted). Use `finish --interrupted` when closing so abandoned time is excluded (interrupted finish is safe from any phase without verification and leaves new drafts unverified). Normal closure requires `verify-session` with an independent reviewer result and passes the `pacing_state` check; only an explicit maintainer override (`--override --override-reason ... --maintainer ...`) is audited as overridden and never marks content verified. New draft/quarantined/stale/archived content is hidden from trusted notes, due cards, glossary views, and recommendations; legacy content is quarantined until reviewed with `content set-status`. Recognise-tier terminology cards are auto-owned by the glossary lifecycle (`glossary add`/`update`/`archive`/`reconcile`), never created manually; direct lifecycle changes remain owned by `learn`/`revise`, while `coach` reports only approved non-archived terminology as reference context. Corrections are recorded with `correction --reason ... --target/...` so dependent content goes stale, affected evidence is flagged for re-evaluation, review scheduling is repaired, and views refresh while session history is preserved. Legacy/unphased sessions (including prior active sessions) are grandfathered and finishable without pacing failures; legacy learn sessions do not accept new pacing state-machine mutations.
4. If the user requested progress, history, milestones, anomalies, or a dashboard:
   - Run `python3 scripts/study.py dashboard`.
   - **Project health (maintainer-facing):** read-only `python3 scripts/study.py health [--json]` or generated `artifacts/project-health.html` summarizes operational/project-health events, quarantined content, repeated corrections, prominent unresolved high-severity verification findings, and agent/tool reliability. These diagnostics never modify learner mastery, confidence, scheduling, or scores and are never learner weaknesses; only non-punitive active-session pacing/overload notices are learner-visible. Health history is retained indefinitely with structured metadata/short summaries only; never hand-edit generated `artifacts/project-health.html`/`project-health-data.js` (use `health render`) and keep health events out of learner progress explanations.
- Give the `artifacts/dashboard.html` path and summarize subject balance, milestone gates, weak/stale evidence, overdue reviews, anomalies, and session pacing: dashboard separates active learning time from overrun time (plus paused/idle breakdown) and shows current session phase/budget/overload/repair status. Explain evidence display correctly: mastery uses evidence contexts (diagnostic = no effect; formative/immediate = limited learning checks; interview = independent mastery/confidence; retention = delayed retrieval extending the streak/interval); confidence counts independent sessions/days and evidence quality, not item volume; Prepared evidence requires independent unseen-scenario application with handled follow-up.
   - Generated per-subject glossary pages under `artifacts/glossaries/` are reference views linked from the dashboard; glossary exposure is not mastery evidence and never affects recommendations. Authoritative glossaries live in `state/study.db`; treat glossary CLI operations and compatibility `glossary/` exports as read-only from `coach`. Report only approved content in trusted views; quarantined/draft/stale material and unresolved high verification findings belong in the status summary, and dashboard `content_status_counts`/`open_findings` expose them.
   - Stop here unless the user also asked to study.
5. Otherwise run `python3 scripts/study.py suggest --available-minutes <minutes>` using 30 when unspecified. Explain the top recommendation and its evidence-based reasons. Include one alternative when useful.
6. For “what next?” or “suggest something”, stop after the recommendation. For “start”, “continue”, or “study now”, proceed with the top eligible recommendation after one short sentence; the user may override it.
7. **Check readiness before promising or starting study.** Run `python3 scripts/study.py readiness --target <subtopic-id> --mode <learn|revise|interview> --json` for the proposed target(s). If no current trusted independently reviewed published pack exists (missing/untrusted/draft/stale/quarantined), automatically route through the `research` workflow before study: author/import a draft, fresh independent read-only reviewer distinct from the author (never self-approve), maintainer publish with explicit identity, then reload readiness. Quarantined/draft/stale material is NOT teaching material. Do not promise verified learning content without a trusted pack; `readiness --mode interview` also loads the trusted pack scope/terminology context.
8. Chain automatically:
   - `LEARN_NEXT` or `RELEARN` → invoke `learn`. `learn` owns readiness, the mandatory `preflight --target <id>`, and the `start --mode learn` guard; if the preflight reports a `blocker`, route to the prerequisite target first and do not bypass the guard.
   - `REVIEW` → invoke `revise`. `revise` requires readiness with a current trusted pack and taught-concept ledger; if blocked, run `research` first.
   - `INTERVIEW` or `MILESTONE_INTERVIEW` → invoke `interview`. `interview` requires readiness with a current trusted pack and its scope/terminology context; if blocked, run `research` first.
9. Invoke natively when supported. Otherwise read `.agents/skills/<name>/SKILL.md` and follow it. The invoked skill owns session start/finish. If a learn session is already active for the same target, `learn` reuses it instead of starting a duplicate; refresh preflight only when target, depth, or scope/source context changed.

## Decision boundaries

- Respect the Safe Target and Expert lock. Deeper study needs an explicit request.
- Do not choose new learning merely to avoid an overdue review or unassessed topic.
- Do not recommend repeated interviews with no learning/revision between them; surface the anomaly instead.
- A time gap changes review/reassessment priority, never mastery automatically.
- If the user explicitly chooses an action, route to that skill instead of forcing the suggestion.
- Never recommend Prepared verification from formative checks; Prepared requires independent unseen application with follow-up handling. Use `recompute-evidence` only when migrating/repairing legacy evidence or after policy changes; it is idempotent and audited in `assessment_recomputations`.

## Completion

The user receives either a clear dashboard/status result or a justified recommendation that has been handed to the correct skill. Any interrupted session has been deliberately handled.
