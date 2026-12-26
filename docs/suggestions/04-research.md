# Research evidence and approval

**Approval should become available only when the current batch passes all blocking checks.** Enforce this on the server and display the same decision in the review card.

## Before review

1. List the required topics and evidence gaps per target. Search results are candidates only.
2. Record each fetch outcome, requested URL, validated redirect chain, final URL and retained passages. Reconcile aliases using observed evidence. Never assume adding or removing a slash preserves identity.
3. Replace unavailable candidates within budget. If coverage is inadequate, search for the missing topic before generating a full batch.
4. Give the model only eligible read IDs and their passages for citations. Explicitly require read citations. Preserve valid work when parsing or validation fails.
5. Check structure, citation identity and passage availability deterministically. Separately assess whether each passage supports the claim. Flag partial, contradictory or uncertain support for further review.
6. Group defects by target, claim and reason. Fetch missing evidence or revise only affected claims. Recheck the entire batch, including required coverage, after each repair.

## At review

| Current state | Available action |
|---|---|
| Missing evidence | Research missing evidence; retry transient failures only. |
| Invalid draft | Repair draft, edit or reject. Show the affected claims and reasons. |
| Budget exhausted | Preserve valid sections and list unresolved gaps. Require authorization for additional spending. |
| Valid batch | Approve and save the reviewed revision, edit or reject. |
| Content or evidence changed | Invalidate prior approval and present the revised batch. |

Show read sources, failed reads, coverage and recovery attempts. Final approval must recheck the revision and evidence inside the commit boundary.

## Incident acceptance case

With the [observed failure pattern](01-incident.md), a 404 should trigger candidate replacement if budget permits. S2 becomes eligible only with verified identity and a recorded read. Unread S3–S11 stay ineligible. The workflow must either present a newly verified batch or explain the remaining gaps without asking for another unchanged approval.

[Detailed grounding research](research/harness-grounding.md)
