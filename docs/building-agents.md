# Building Agents

Guide for adding or changing agent runtime behavior. Read the [runtime architecture](architecture/runtime.md), [ADR 0006](adr/0006-keep-langgraph-with-shared-policy-boundaries.md), and [reliability checklist](reliability-checklist.md) before touching runtime or workflow code. Learn enforces shared Run and tool policy (#119, #120, #128); Learn and Resource Agent model calls share provider retry policy (#127, #128). Broader workflow migration is planned (#144, #146).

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
6. **Pause and stop honestly.** Pause Active Run Time during a Learner Wait while keeping the same Run ID on resume. Record Stop before signalling the conversational worker; the durable Execution Attempt claim stays exclusive until the worker drains, and stale workers cannot commit. Learn publishes a `cancelled`/`aborted` envelope on attached SSE with aborted turn metadata and rejects cancelled resume. Mark failed Runs with safe detail and inspect partial persistence. On restart, classify abandoned claims before dispatch and auto-resume only compatible, authorized Learn reads; pause when the accepted turn has no matching checkpoint or when a mutation is uncertain. Reservation replay for an interrupted tool call is keyed by call ID plus argument digest (#120); changed arguments reserve a new call, and deadline/Stop blocks replay. Learn Teaching Anchor writes commit an Operation Receipt atomically and recover the original result on explicit replay. Reconnect to the same Stream Attempt by cursor or reload the authoritative session snapshot if replay is unavailable; do not resend the turn. See [persistence boundaries](architecture/runtime.md#persistence-boundaries) and [conversational stream reconnect](architecture/runtime.md#conversational-stream-reconnect).

## Implemented versus planned surface

| Capability | Current status |
|---|---|
| Versioned Learn Run Envelope, authority pre-check (including plural references), typed tool outcomes, redaction, resumable interrupts | Implemented (#119). |
| Learn budgets, nested reservations, active-time deadline, zero-cap and stop/deadline pre-dispatch guards, unknown-cost estimate, progress/completion checks, graph ceiling backstop, live in-process envelope snapshots | Implemented (#120). |
| In-process Stop cancellation envelope and terminal `RUN_CANCELLED` resume guard; committed sibling outcome preservation; blocked/policy-defect requirement retention | Implemented (#119, #120). |
| Run/time documentation, guides, glossary terms, LangGraph ADR, review checklist | Implemented (#121). |
| Pending tool reservation replay by call ID plus argument digest (in-process, deadline-guarded) | Implemented (#120). |
| Atomic Operation Receipts for replay-safe mutations | Implemented for Learn Teaching Anchors ([#123](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/123)); broader study-tool coverage is planned (#146). |
| Durable Run ownership, stale-worker fencing, Stop, and recorded admission before checkpointing; startup classification and safe read recovery | Implemented for conversational chat claims and Learn read-only recovery ([#124](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/124)). |
| Conversational stream reconnect by cursor or authoritative snapshot without replaying a turn | Implemented ([#125](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/125)). |
| One model retry owner and partial-output fencing; typed malformed-tool recovery and one transient artifact-read retry | Implemented ([#127](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/127), [#128](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/128)). See [model provider recovery](architecture/runtime.md#model-provider-recovery) for Learn and Resource Agent scope, and [Learn tool recovery](architecture/runtime.md#learn-mixed-tool-batches) for the retry allowlist. |
| Shared progress snapshot and Research milestones | Implemented (#130); see [Research progress projection](architecture/runtime.md#research-progress-projection). Shared read-only progress rendering and the Research adapter are implemented (#131), covering live and historical snapshots; other workflow adapters are planned (#102, #140). Structured question and decision interactions are planned separately (#133, #134). |
| Migrating existing workflows (Revise, Coach, Interview, Research, Builder, onboarding) to shared policy | Planned (#144, #146). |

## Test at public seams

Keep the existing test strategy: drive public HTTP/SSE (or React where applicable) against real temporary SQLite domain and checkpoint stores through `temp_db_paths`, and fake only external model, search, and HTTP boundaries. Assert persisted envelopes/turns, event order, milestones, remaining requirements, forbidden writes, and redacted secrets rather than node internals. Add focused regression cases for new branches and run the [reliability checklist](reliability-checklist.md) before shipping.

Key public suites:

- [`test_learn_run_envelope_and_tool_outcomes.py`](../backend/tests/test_learn_run_envelope_and_tool_outcomes.py) — authority, plural references, zero writes, typed errors, interrupts, persistence, secrets.
- [`test_learn_run_budget_and_completion.py`](../backend/tests/test_learn_run_budget_and_completion.py) — budgets, nested calls, zero-cap/stop/deadline dispatch guards, sibling outcomes, deadline/active time, progress, repairs, completion, ceilings, blocked/policy-defect retention, replay digest safety, same-session milestone reuse.
- [`test_learn_lifecycle_recovery.py`](../backend/tests/test_learn_lifecycle_recovery.py) — live snapshots, Stop cancellation/resume guard, side-question envelope safety, stalled-checkpoint recovery, Learn-scoped tool error classification.
- [`test_teaching_anchor_durability.py`](../backend/tests/test_teaching_anchor_durability.py) — Teaching Anchor process-death and receipt replay.
- [`test_run_ownership.py`](../backend/tests/test_run_ownership.py) — durable admission, stale-worker fencing, Stop, and restart classification.
- [`test_stream_reconnect.py`](../backend/tests/test_stream_reconnect.py) — HTTP/SSE disconnect, Stop, and cursor expiry.
- [`test_provider_faults.py`](../backend/tests/test_provider_faults.py) and [`test_learn_provider_fallback_lifecycle.py`](../backend/tests/test_learn_provider_fallback_lifecycle.py) — physical provider attempts, deadlines, partial-output replacement, and authorized fallback pause/resume.
- [`run_status.test.tsx`](../frontend/src/test/run_status.test.tsx) — React run-status badges, remaining requirements, failed/cancelled envelope routing, stale frames, and reconnect snapshots.
