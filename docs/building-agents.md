# Building Agents

Guide for adding or changing agent runtime behavior. Read the [runtime architecture](architecture/runtime.md), [ADR 0006](adr/0006-keep-langgraph-with-shared-policy-boundaries.md), and [reliability checklist](reliability-checklist.md) before touching runtime or workflow code. Shared policy is currently implemented only for Learn (#119, #120); do not assume another workflow enforces it until that workflow is migrated (#144, #146).

## Choose the workflow class

| Class | Shape | Examples | Status |
|---|---|---|---|
| Fixed | Deterministic single pass or checks; no planner. | Compaction/summary, deterministic validation, persistence helpers. | Existing workflows; shared boundary policy applies where a Run budget exists. |
| Corrective | Maker produces work; checker returns specific defects; bounded conditional edges route repair. | Learn completion check and repair loop. | Learn implemented (#120); other corrective checks planned (#144, #146). |
| Autonomous | Model chooses among permitted actions/tools under explicit authority, budget, progress, and completion rules. | Learn tool selection; Revise/Coach/Interview/Research/Builder after migration. | Learn implemented (#119, #120); existing specialized graphs migrate later (#144, #146). |

## Boundary rules

1. **Persist the Run before dispatch.** Give each Run an objective, trusted subject and targets, workflow name/version, provider selection, independent remaining allowances, and last Verified Milestone. Start fresh allowances for a new Run; resume the same Run ID/envelope on interrupt. Carry a milestone forward only within the same session and only for the matching Subject/workflow; new sessions do not inherit one, and cross-session carryover is not implemented. A cancelled Learn envelope rejects both checkpoint and interrupt resume with `409 RUN_CANCELLED` before dispatch; a fresh message starts a new Run.
2. **Resolve authority before side effects.** Check session status, trusted session subject, requested subject/session, and referenced single/plural subtopic, session, evidence, and outcome ownership before any tool executes. Reject with a typed outcome and `side_effect: "none"` so denied or cross-subject calls make zero writes. Re-raise `GraphBubbleUp` and keep interrupts outside error handling.
3. **Reserve budget before work.** Use the shared `RunBudget` at model and tool boundaries rather than per-node timers or counters. Check deadline/stop/cancellation/allowance (including zero token/cost caps) before dispatch, count nested model calls against the active parent budget, account tokens/cost after responses, and persist live in-process envelope snapshots on each transition. If provider cost is unknown, record an explicit estimate and `unknown_cost_calls`; never assume zero under a spending cap. Keep explicit graph ceilings as backstops only.
4. **Return typed outcomes to the model.** Normalize tool failures to stable `code`, `field`, `side_effect`, and `allowed_actions`; redact provider secrets; send safe errors as error `ToolMessage`s and matching SSE `tool:end` status. Pre-dispatch denials and validation failures return typed outcomes before tool-call reservation, and once a stop or defect is recorded later siblings stop before extra validation events or dispatch. Do not hide unexpected infrastructure bugs or leak raw exceptions/secrets into events or turns.
5. **Count only verified progress.** Compare tool argument and result digests and confirmed persisted changes; a new model response or repeated same call is not progress. A committed successful result and milestone survive a concurrent sibling stop. Accept completion only after the workflow completion check; return specific defects and consume bounded repairs, and stop policy-blocking defects as `blocked` while retaining unresolved requirements. Separate `waiting`, `completed`, `partial`, `exhausted`, `blocked`, `failed`, and `cancelled`, and explain saved work plus remaining requirements on a stop.
6. **Pause and stop honestly.** Pause Active Run Time during a Learner Wait while keeping the same Run ID on resume. Stop cancels the active Learn task in-process, publishes a `cancelled`/`aborted` envelope on attached SSE with aborted turn metadata, and rejects terminal resume; durable ownership, stale-worker fencing, and crash admission/outbox remain planned (#124). Mark failed Runs with safe detail and inspect partial persistence. Reservation replay for an interrupted tool call keyed by call ID plus argument digest is implemented (#120); changed arguments reserve a new call, deadline/stop blocks replay, and atomic mutation receipts are planned (#123).

## Implemented versus planned surface

| Capability | Current status |
|---|---|
| Versioned Learn Run Envelope, authority pre-check (including plural references), typed tool outcomes, redaction, resumable interrupts | Implemented (#119). |
| Learn budgets, nested reservations, active-time deadline, zero-cap and stop/deadline pre-dispatch guards, unknown-cost estimate, progress/completion checks, graph ceiling backstop, live in-process envelope snapshots | Implemented (#120). |
| In-process Stop cancellation envelope and terminal `RUN_CANCELLED` resume guard; committed sibling outcome preservation; blocked/policy-defect requirement retention | Implemented (#119, #120). |
| Run/time documentation, guides, glossary terms, LangGraph ADR, review checklist | Implemented (#121). |
| Pending tool reservation replay by call ID plus argument digest (in-process, deadline-guarded) | Implemented (#120). |
| Atomic operation receipts and restart recovery | Planned (#123). |
| Durable run ownership, stale-worker fencing, and crash admission/outbox | Planned (#124). |
| Stream reconnect without replaying a turn | Planned (#125). |
| One provider/tool retry owner, partial-output fencing, tool recovery | Planned (#127, #128). |
| Shared progress plans and typed interactions | Planned (#130, #131, #133, #134). |
| Migrating existing workflows (Revise, Coach, Interview, Research, Builder, onboarding) to shared policy | Planned (#144, #146). |

## Test at public seams

Keep the existing test strategy: drive public HTTP/SSE (or React where applicable) against real temporary SQLite domain and checkpoint stores through `temp_db_paths`, and fake only external model, search, and HTTP boundaries. Assert persisted envelopes/turns, event order, milestones, remaining requirements, forbidden writes, and redacted secrets rather than node internals. Add focused regression cases for new branches and run the [reliability checklist](reliability-checklist.md) before shipping.

Key public suites:

- [`test_learn_run_envelope_and_tool_outcomes.py`](../backend/tests/test_learn_run_envelope_and_tool_outcomes.py) — authority, plural references, zero writes, typed errors, interrupts, persistence, secrets.
- [`test_learn_run_budget_and_completion.py`](../backend/tests/test_learn_run_budget_and_completion.py) — budgets, nested calls, zero-cap/stop/deadline dispatch guards, sibling outcomes, deadline/active time, progress, repairs, completion, ceilings, blocked/policy-defect retention, replay digest safety, same-session milestone reuse.
- [`test_learn_lifecycle_recovery.py`](../backend/tests/test_learn_lifecycle_recovery.py) — live snapshots, Stop cancellation/resume guard, side-question envelope safety, stalled-checkpoint recovery, Learn-scoped tool error classification.
- [`run_status.test.tsx`](../frontend/src/test/run_status.test.tsx) — React run-status badges, remaining requirements, and failed/cancelled envelope routing.
