# Commit Study Mutations with Operation Receipts

Keep LangGraph checkpoints separate from the workbench SQLite database. LangGraph restarts an interrupted node from its beginning; synchronous checkpointing makes the operation identity and approval durable before dispatch, but cannot atomically advance a checkpoint with a domain write on another connection. The workbench transaction is the authority for whether a local mutation committed and what result it returned.

## Considered Options

- **Treat a checkpoint as evidence of the write:** A crash between the two commits can leave the graph at a scheduled mutation after the write has already committed.
- **Coordinate both stores in one transaction:** SQLite's attached-database atomic commit has specific connection and journal-mode requirements. It does not apply to the workbench and LangGraph saver writing through independent connections. Sharing a transaction would couple the saver to domain writes and its recovery lifecycle.

## Consequences

- Prepare a logical operation before dispatch. In Learn, its checkpointed tool-batch position and Run ID establish identity, with the provider call ID as an alias within the Run. Bind the Subject, action, and argument digest. A different invocation or worker ID does not grant new intent.
- Under one workbench write transaction, look up the operation's stored result first, then check the current revision if the action has not committed. Commit the mutation and result together. Replaying a committed edit returns its original result even if the learner has since changed the anchor.
- Keep learner approval in a separate graph node, and dispatch Teaching Anchor batches one call per checkpoint in their existing order. An old checkpoint without a trusted operation identity cannot replay an anchor write. An external effect without a reliable receipt must be reconciled or paused before retry; this ticket covers local Teaching Anchors.

References: [LangGraph interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts), [SQLite atomic commit](https://www.sqlite.org/atomiccommit.html), [runtime persistence boundaries](../architecture/runtime.md#persistence-boundaries).
