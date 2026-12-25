---
name: implement-spec
description: "Implement the result of /to-spec and /to-tickets in code."
disable-model-invocation: true
---

You have been provided a spec. This spec should have tickets associated with it, describing how to implement the spec.

The issue tracker should have been provided to you. If not, tell the user to run `/setup-matt-pocock-skills`.

The goal is the entire spec implemented on a single **integration branch**, with every ticket resolved the way the issue tracker closes work.

The tickets are not a list of steps. They are a **task graph** with blocking relationships between them. This means there is always a **frontier** of tickets which are ready to be grabbed.

Delegate all hands-on work, including debugging, to subagents, each started with a fresh context window.

Communication to and from subagents should be sparse. Communicate primarily through **context pointers**: to the spec, tickets, research notes, and previous commits. Don't duplicate information already available via pointers.

**Implementer subagents** should be run in the background where possible for maximum concurrency.

## Prove It Works

For every change, the implementer runs the affected feature through its normal entry point, inspects the actual result and diff, and reports the command, expected result, and observed result. For bug fixes, reproduce the failure before applying the fix when possible. A build, cached output, or another agent's report cannot prove behavior. If a check fails, confirm it is observing the intended revision and real output before diagnosing the feature.

Prefer deterministic, repeatable checks. Keep the output accessible to the user; commit a verification script only if the trail needs to be auditable later. The merger reruns the affected checks on the merged revision. The final verifier reruns the acceptance checks on the final integration tip; record its SHA with the evidence.

## Steps

1. Read the spec and tickets to understand the task graph.

2. (optional) Use an **exploration subagent** to conduct any exploration required by the tickets - relevant codebase files or external documentation. Ensure the exploration subagent can save files - it should save its markdown notes in a directory outside the repo, accessible by all future subagents. This lets **implementer subagents** focus on implementation rather than exploration.

3. Create the integration branch. If the issue tracker closes work through PRs, or the user asks for one, open a draft PR after the first merge in step 5 (a branch with no commits ahead of main can't open one), marked as closing the spec and tickets.

4. Use a fresh **implementer subagent** for each ready ticket, each in its own worktree and branch based on the current integration tip. Each implementer calls the Skill tool with `tdd`, then merges the current integration tip into its branch, runs **Prove It Works**, and reports the commit and evidence.

5. A **merger subagent** merges completed branches into the integration branch one at a time and reruns the affected checks. A ticket or fix is complete only after those checks pass on integration; failed checks go back to an implementer with the observed failure.

6. If this changes the **frontier** of available tickets, kick off more **implementer subagents** to work on the new tickets. This allows for maximum concurrency.

7. Once all tickets are complete, review the same integration SHA against its base. Run the three review scopes in parallel where possible: the Standards and Spec reviewers from `code-review`, and a fresh subagent using `ponytail-review` for correctness and unnecessary complexity.

8. Deduplicate review findings by root cause and turn them into fix bundles. Record each bundle's finding references, owned code and tests, observable acceptance checks, and blockers.
   - Use one fresh implementer for a small, cohesive fix. Split larger sets by behavior or code ownership into bundles each agent can implement and verify in one context. Keep coupled fixes or edits to the same code together; if they cannot fit together, order them as dependent bundles.
   - Reuse steps 4–6 for these bundles: run only independent ready bundles in parallel, each in its own worktree and branch. The merger integrates one at a time and verifies on the combined branch before unblocking dependent bundles. Resolve overlaps against the latest integration tip and rerun the affected checks before merging.

9. Start one fresh **verification subagent** that did not implement or merge the changes. Give it the final integration SHA and pointers to spec acceptance cases, review findings, and fix commits. It inspects the final diff, runs **Prove It Works** on the integrated behavior, and does a focused code review of the fixes and their interactions. Repeat an original review scope only if a fix substantially changes behavior or a shared contract covered by that scope. Send new failures back through step 8 and reverify the new integration tip. Every acceptance case and finding needs direct evidence before publishing as ready; report any verification gap as a blocker.

10. If a draft PR exists, rewrite its body (keeping the closing references), comment the `code-review` and `ponytail-review` reports with the fix outcomes, include final verification evidence, and mark it ready for review. Otherwise, resolve each ticket the way the issue tracker closes work and report the integration branch and verification evidence.

11. Clean up all **implementer subagent** worktrees.
