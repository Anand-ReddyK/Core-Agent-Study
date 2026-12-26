# Agent reliability

**Historical proposal.** For implementation use the [spec index](../specs/README.md) and linked tickets. Later decisions replace mandatory Research approval with verified automatic saves, allow automatic Coach updates and record eligible assessments without confirmation. The incident remains a regression scenario. See the [implementation reading guide](implementation-reading.md) for patterns to adapt.

**Proposal:** Keep LangGraph. Share execution safeguards across agents and let each workflow define what counts as success. Start with the failed Research approval and replay-safe writes.

## Reading guide

| Question | Short document |
|---|---|
| Why did approval keep failing? | [Incident findings](01-incident.md) |
| What should every agent share? | [Execution architecture](02-architecture.md) |
| When should an agent retry, change course or stop? | [Recovery policies](03-recovery.md) |
| How should Research recover missing evidence? | [Research and approval](04-research.md) |
| What happens after interruption or restart? | [Durable writes and streaming](05-durability.md) |
| What should we build and test first? | [Rollout and evaluation](06-rollout.md) |

The incident records observed behavior. The remaining documents are recommendations pending review. No session repair or runtime changes are included.

## Detailed research notes

- [Open-source projects](research/harness-projects.md) — possible matches for “Learning Harness,” educational examples and limitations.
- [Production practices](research/harness-production.md) — Anthropic and OpenAI engineering guidance.
- [LangGraph](research/harness-langgraph.md) — installed capabilities, replay semantics and runtime limit verification.
- [Grounding](research/harness-grounding.md) — evidence identity, claim support and repair.
- [Evaluation](research/harness-evals.md) — benchmarks and 42 candidate failure scenarios.
