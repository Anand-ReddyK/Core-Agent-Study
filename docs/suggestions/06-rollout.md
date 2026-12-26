# Rollout and evaluation

Start with a repeatable test of the [failed approval](01-incident.md). Use temporary SQLite databases, synthetic documents and simulated provider, search and HTTP boundaries. Exercise public HTTP, SSE and React behavior. Leave the live session untouched.

| Priority | Work | Acceptance test |
|---|---|---|
| P0 | [Execution contracts](02-architecture.md) and [recovery policies](03-recovery.md) | An unproductive loop stops within budget and reports remaining work. |
| P0 | [Research recovery](04-research.md) | Unread citations block approval. Missing evidence leads to targeted repair or an actionable stop. |
| P0 | [Mutation safety](05-durability.md) | Duplicate approval, interrupt replay and restart after commit produce one domain change. |
| P1 | Provider and tool reliability | A 401 stops, a 429 respects the shared retry budget, and a partial stream never duplicates text. |
| P1 | Workflow adoption | Test assessment interruptions, concurrent Builder edits, Resource grounding, onboarding rollback and artifact isolation. |
| P1 | Continuous evaluation | Run failure scenarios across supported providers and compare repeated trials before changing defaults. |

The Research approval stall was observed. Other risks found during code inspection need reproduction before being classified as confirmed defects.

## What to measure from the first test

- Record run, subject, workflow, step, operation, attempt, elapsed time, budget, outcome code and recovery decision. Redact credentials and avoid raw document or prompt logging by default.
- Track verified completions, unresolved approvals, recovery success, no-progress stops, latency and token cost per completed task.
- Treat duplicate writes, stale approvals accepted, cross-subject access and unread citations committed as release blockers.
- Check persisted state as well as the final message. For semantic support, compare automated judgments with human-reviewed examples.

The [evaluation notes](research/harness-evals.md) contain 42 candidate scenarios. They are a test backlog, not completed coverage.
