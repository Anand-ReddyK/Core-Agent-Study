# Recovery policies

First establish whether the operation succeeded, failed without changing state, or may have changed state. Reuse confirmed results. [Reconcile uncertain writes](05-durability.md) before repeating them.

| Signal | Response |
|---|---|
| Timeout, temporary 5xx or database lock | Retry safe operations with bounded backoff. Include provider SDK attempts in the same budget. |
| 429 | Respect the service’s retry delay if time remains; otherwise defer. |
| Invalid credentials | Pause for configuration correction. Only switch providers with authorization. |
| 403, 404 or empty page | Record the reason. Select an accessible alternative or supported extraction method. |
| Redirect | Check destination safety and retain the observed URL chain. |
| Malformed output or bad tool arguments | Return field-level errors and request a targeted correction. |
| Unknown or forbidden tool | Block execution. Show permitted alternatives without exposing secrets. |
| Unsupported or contradictory claim | Gather relevant passages, qualify or remove the claim, then verify again. |
| Context limit | Rebuild context from the objective, constraints, verified results and outstanding issues. |
| Repeated failure without progress | Change strategy once within budget; otherwise stop with a specific blocker. |
| Stale approval or partially streamed response | Follow [revision and attempt rules](05-durability.md). |

Return a stable error code, operation ID, retry eligibility, side-effect status, allowed next actions and remaining budget. Keep raw exceptions out of learner-facing events.

## Initial limits to evaluate

These are trial values. Tune them using completed tasks and failure traces.

| Workflow | Model calls | Tool calls | Repairs | Consecutive actions without progress | Active time |
|---|---:|---:|---:|---:|---:|
| Learn / Revise | 8 | 15 | 2 | 3 | 180 s |
| Research | 12 | 30 | 3 | 3 | 600 s |
| Resource | 4 | 10 | 2 | 2 | 120 s |

Allow at most two transient retries per safe operation within the overall limits. Track token usage, cost and nested calls. Exclude human waiting time. Set an explicit graph ceiling: the [installed runtime probe](research/harness-langgraph.md) reached 10,007 steps.

Count new evidence, fewer unresolved defects or a confirmed milestone as progress. Rewording the same request without changing the outcome does not reset the counter.
