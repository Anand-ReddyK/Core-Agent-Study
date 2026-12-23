# Cross-agent compatibility

The learning state and recorder are independent of any AI vendor. They use Python 3.10+ (including the standard-library `sqlite3` module), SQLite, JSON/JSONL exports, Markdown, CSS, and browser JavaScript. No MCP server, host-specific hook, API key, or proprietary tool is required.

## Skill discovery

| Agent | Canonical or adapter location | Invocation |
|---|---|---|
| OpenCode | `.agents/skills/<name>/SKILL.md` | Automatic from descriptions or explicit skill invocation |
| Codex | `.agents/skills/<name>/SKILL.md` | Implicit matching or explicit `$`/`/skills` selection |
| Antigravity | `.agents/skills/<name>/SKILL.md` | Autonomous or `/<name>` |
| Claude Code | `.claude/skills/<name>/SKILL.md` thin adapter | Automatic from descriptions or `/<name>` |

Sources: `OPENCODE-SKILLS`, `CODEX-SKILLS`, `ANTIGRAVITY-SKILLS`, and `CLAUDE-SKILLS` in the SQLite source registry (exported to `resources.json`, generated to `resources.md`).

Launch the agent from this project root. Some hosts stop discovery at a Git root or only inspect the current workspace when no Git repository exists. This project intentionally works from its root without requiring Git.

## Portable skill chaining

Canonical skills contain instructions such as “invoke `visualize`”.

1. If the host has native skill invocation, invoke the named skill.
2. Otherwise, read `.agents/skills/<name>/SKILL.md` and follow it in the same conversation.
3. Keep the same session ID while chaining; do not start a duplicate session.
4. Claude adapters only point to canonical instructions, so behaviour has one source of truth.

No host can be guaranteed to choose a skill autonomously in every conversation: model selection and permissions are host-controlled. The routing table in `AGENTS.md`, clear descriptions, and direct-file fallback make the behaviour recoverable regardless.

## Recorder guarantees

- Real UTC timestamps from Python's `datetime`, never model-authored times.
- Active-duration segments exclude pauses.
- `state/study.db` is the authoritative SQLite store; each logical mutation commits progress, cards, glossaries, session/current-session records, and events in one immediate transaction with rollback on failure.
- Concurrent recorder writers serialize read-modify-write transactions instead of overwriting stale snapshots.
- Structured commit results include transaction ID, event IDs, and state version; mutating CLI commands emit a consistent `--json` result envelope with replay metadata and verified postconditions, failures exit nonzero, and `--request-id` retries are idempotent. Do not chain independent recorder mutations with `&&`/`;` or let cleanup mask an intermediate failure; use separate commands or `set -euo pipefail`.
- Lesson HTML artifacts are verified through the shared `scripts/verify_lesson.py` runner (configurable headless Chrome/Chromium; clear error if unavailable; injectable browser runner for unit tests) which validates local dependencies/JS, assertions, console/page errors, screenshot/DOM outputs, and emits schema_version 1 test evidence compatible with `verify-session` / `artifact --test-evidence-file`. Ad hoc verification scripts do not replace `scripts/verify_lesson.py` or `scripts/study.py`.
- JSON/JSONL compatibility exports (including `resources.json` and generated `resources.md`) are regenerated atomically from SQLite; migration backfills legacy records once and parity-checks counts, history, provenance, source capability metadata, generated views, and event IDs. See `STORAGE.md`.
- One active session per project prevents duplicate metric updates; a same-target active learn session is reused by `start`.
- Every learn session requires a valid current versioned preflight per target; stale/missing/blocked preflights are refused, preflight records/events commit transactionally with `--request-id` idempotency, and learn assessments validate preflight-approved or previously verified concepts while legacy active learn sessions remain compatible. Start-time `readiness` (read-only) gates learn/revise/interview on a current trusted reviewed published pack; missing/untrusted packs produce atomic start refusal with research remediation (fresh independent reviewer + maintainer publish, automatic handoff documented in skills/protocol). Provisional learn requires explicit `knowledge_packs.allow_provisional_instruction: true`. Quarantined/draft/stale content is marked NON-TEACHING; revise assessments validate against the taught-concept ledger and explicit `assess --preview` diagnostics never affect metrics or ledger.
- Assessment records store explicit evidence contexts (`diagnostic`/`formative`/`immediate_correction`/`interview`/`retention` separate from `kind`), provenance, independence, unseen-scenario status, follow-up handling, hints, and answer summaries; mastery, confidence, and review scheduling are separate derived calculations with conservative legacy migration/recompute audit.
- Normal `finish` requires mandatory `verify-session` automated checks plus a host-independent independent reviewer result file (`workflows/reviewer-contract.md`, fresh read-only `verify-session` skill/agent); unresolved high findings or missing/changed verification fail atomically, explicit maintainer override is audited and never verified, and interrupted finish stays safe.
- New durable notes/cards/glossary/artifacts (including auto-generated terminology cards) start `draft` (rejected/high-finding/legacy content `quarantined`) and are excluded from trusted revision/glossary/note/dashboard/recommendation views until approved; `correction` propagates stale status to dependent content/evidence, repairs review scheduling, refreshes views, and preserves original session/review history. See `STORAGE.md` schema v8.
- Standard-library unit tests cover timing, scoring, evidence contexts/confidence/retention caps, Prepared validation, legacy evidence migration/recompute, prerequisites, suggestions, migration, rollback, retries, crash recovery, concurrency, preflight lifecycle/staleness/scope/assessment guards, verification approval/rejection/override/correction/quarantine/legacy migration, reviewed knowledge packs (schema/lifecycle/review/conflicts/licences/preflight/invalidation/no-pack gate/pilot/export rollback), and persistence.
- Project health uses a separate maintainer-facing generated view (`artifacts/project-health.html` + `artifacts/project-health-data.js`, static `artifacts/assets/project-health.js`) and read-only `study.py health [--json]`, linked from the learner dashboard without mixing operational diagnostics into learner mastery. Health events (`technical_correction`, `claim_or_content_rejected`, `prerequisite_repair`, `learner_overload`, `scope_preview`, `assessment_override`, `session_overrun`, `tool_failure`, `verification_failure`) are validated/transactional, retained indefinitely in SQLite (structured metadata/short summaries only), and never modify learner progress/confidence/scheduling/scores. See `STORAGE.md` schema v9.
- Dashboard data is generated JavaScript, so `artifacts/dashboard.html` works over `file://` without CORS or a local server.

## Host limitations

- Manually opening an HTML file cannot reliably update project state. Report external/manual study to an agent so it can record honest unverified study time.
- File permissions and simultaneous agents are environment concerns. SQLite local-file locking handles concurrent commands on a local filesystem; avoid unreliable network filesystems and keep one active session.
- Skill auto-discovery may require a host reload/restart after adding files. The canonical files can always be read manually.
