# Durable writes, interrupts and streaming

**Make mutations safe to replay before enabling broad retries.** LangGraph restarts an interrupted node from its beginning. A checkpoint alone cannot establish whether a separate database write committed.

For example, a tool batch might save a teaching anchor, create a flashcard and then pause for an assessment. Resuming could repeat both writes. This is an inspection risk to test; the [Research incident](01-incident.md) did not demonstrate duplicate writes.

## Write protocol

1. Persist a stable operation ID before execution. Bind it to subject, run, logical action and intended payload. Preserve it across retries and restarts.
2. Separate approval from mutation. Keep interrupting actions out of concurrent write batches.
3. Check authorization, reviewed revision and operation identity. Reject reuse with changed input. Return the recorded result for an identical completed operation.
4. For SQLite writes, commit the domain change and operation result together. Include dependent records such as onboarding provenance.
5. If the outcome is unknown, inspect durable state before retrying. If an external effect cannot be reconciled, pause for review.

## Recovery boundaries

| Event | Required behavior |
|---|---|
| Restart | Reconstruct pending work from checkpoints and stored operation results. Reconcile the last action before scheduling more work. |
| Concurrent edit | Reject stale writes, reload current state and request fresh approval for changed content. |
| Partial model stream | Identify attempts and sequence events. Mark incomplete output explicitly. Replace or separate an abandoned attempt before displaying a retry. |
| Client disconnect | Allow reconnection to the persisted run without resubmitting the action. |
| Explicit cancellation | Stop new work, reconcile in-flight writes and report anything already committed. |

Test crash points immediately before and after commit using temporary domain and checkpoint databases. See [LangGraph replay notes](research/harness-langgraph.md).
