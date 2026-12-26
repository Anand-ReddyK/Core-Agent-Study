# Runtime Architecture

Status: current snapshot of implemented behavior plus planned follow-up tracked in GitHub issues. `Implemented` means the behavior is present in the code and covered by public tests where named; `Planned` names the follow-up ticket and is not available yet. See the [building agents guide](../building-agents.md) for change rules and the [reliability checklist](../reliability-checklist.md) for review rules.

This replaces the historical [shared architecture proposal](../suggestions/02-architecture.md) as the authoritative description of the runtime; the proposal remains as background.

## Ownership

| Owner | Responsibility | Status |
|---|---|---|
| LangGraph | Route nodes, own checkpoints, preserve interrupts and cancellation, and provide conditional edges for bounded repair. | Implemented in the existing graphs. Framework-level retry, timeout, and error-handler policies are not activated; provider/tool retry ownership is planned (#127, #128). |
| Workbench runtime | Enforce **Subject** and session authority, **Run** budgets and active time, typed tool outcomes, progress/completion policy, secret redaction, and safe event delivery. | Implemented for Learn (#119, #120). Migration of Revise, Coach, Interview, Research, Builder, and onboarding workflows is planned (#144, #146). |
| Agent workflow | Define the objective, permitted tools, progress signals, completion check, and recovery policy for its workflow class. | Learn implemented (#119, #120); other workflows planned (#144, #146). |
| Model | Propose actions, revise content, and choose among permitted tools or actions. | Existing behavior; provider fault handling planned (#127, #128). |
| Learner | Answer pending questions, confirm consequential actions, and choose whether to resume after a stop. | Existing interrupt/resume behavior; durable cancellation and reconnect are planned (#124, #125). |

Decisions behind this split are recorded in [ADR 0006](../adr/0006-keep-langgraph-with-shared-policy-boundaries.md).

## Run and lifecycle

A **Run** is distinct from a **Session Turn**. A Session Turn is one persisted learner or agent message; a Run is one bounded execution toward an objective that survives graph interrupts and resumes. A Run is represented by its **Run Envelope** and persisted on the session record and in assistant turn metadata, while existing `final`/`done` legacy fields remain intact for older clients.

The persisted [Learn Run Envelope](../../backend/app/runtime/run_envelope.py) records version, run ID, workflow name/version, objective, subject, target subtopics, provider selection, remaining allowances and their limits, the last **Verified Milestone**, lifecycle status/detail, active elapsed time, progress, usage accounting, and remaining requirements.

1. **Start or resume a Run.** `POST /api/chat/stream` creates a fresh Learn envelope before graph dispatch; a new Run receives fresh allowances and carries forward only the last Verified Milestone for the same subject and workflow version. An interrupt resume uses `POST /api/chat/resume` and continues the same Run ID and envelope rather than starting a new Run.
2. **Dispatch checks.** Before model or tool dispatch, policy checks the persisted deadline, any stop reason, tool permissions, and session/subject scope. Nested model calls, including Resource Agent lookups, reserve against the same active parent **Run Budget**. A replayed pending tool call with the same call ID and argument digest resumes without reserving a second tool call.
3. **Record progress.** Model usage is accounted from reported tokens/cost or an explicit conservative estimate. A tool result is compared by argument digest and result digest; only a changed, verified result or confirmed storage change updates the last Verified Milestone. A new model response alone is not progress.
4. **Pause for the learner.** An interrupt moves the Run to `waiting`, clears `active_since`, and pauses **Active Run Time**. Resuming keeps the same Run ID and does not charge the **Learner Wait**; the graph interrupt and pause/resume state remain intact.
5. **Check completion.** After a model response with no tool calls, the workflow runs its completion check. Unresolved defects return specific field-level corrections and consume at most the bounded repair allowance; policy-blocking defects stop as `blocked`. Only a passed check with no stop reason is `completed`.
6. **Report the stop.** A terminal Run records a status, detail, remaining requirements, and the last Verified Milestone. A stopped Learn turn explains what was saved and what remains instead of reporting success.

### Lifecycle statuses

| Status | Meaning | Implementation |
|---|---|---|
| `running` | Active execution or resume; `active_since` accrues against the deadline. | Implemented (#119, #120). |
| `waiting` | Paused on a graph interrupt for learner input or confirmation; active clock is stopped. | Implemented (#119, #120). |
| `completed` | Workflow completion check passed with no stop reason or unresolved blocking defect. | Implemented (#120). |
| `partial` | Repair allowance ended after at least one Verified Milestone; saved work is reported honestly. | Implemented in policy (#120); durable downstream UX is planned (#148). |
| `exhausted` | An independent allowance, active deadline, repeated-failure cap, repair cap, or graph-step ceiling stopped the Run before completion. | Implemented (#120). |
| `blocked` | Missing Knowledge Pack or a policy-blocking tool defect prevented safe progress. | Implemented (#119, #120). |
| `failed` | Stream/provider/runtime exception mapped to a safe error code without secrets. | Implemented (#119, #120); retry/fallback classification is planned (#127, #128). |
| `cancelled` | Stop or task cancellation aborted the Run and persisted any partial turn as aborted. | In-process path implemented (#120); durable ownership and late-worker fencing are planned (#124). |

### Budgets and ceilings (Learn)

Central Learn defaults live in [`run_envelope.py`](../../backend/app/runtime/run_envelope.py) and are enforced by [`run_budget.py`](../../backend/app/runtime/run_budget.py). Each allowance is independent: hitting one does not hide or reset another.

| Allowance | Default | Enforcement | Status |
|---|---:|---|---|
| `model_calls` | 8 | Reserved before every model call, including nested Resource Agent calls through the active budget proxy; tokens and cost are consumed after the response. | Implemented (#120). |
| `tool_calls` | 15 | Reserved before tool execution after authority and argument validation; pre-dispatch denials do not consume a dispatch. | Implemented (#120). |
| `tokens` | 60,000 | Provider-reported usage, or an estimated count from input payload plus response text when unreported. | Implemented (#120). |
| `estimated_cost_usd` | 2.0 | Provider-reported cost, or conservative per-token estimate; unknown costs increment `usage_accounting.unknown_cost_calls` and are never silently treated as zero under a spending cap. | Implemented (#120). |
| `deadline_seconds` | 180 s | Active elapsed time across resumes; checked before model/tool dispatch and after model responses; learner waits are excluded. | Implemented (#120). |
| `repairs` | 2 | Bounded correction attempts after completion defects or repairable tool errors. | Implemented (#120). |
| `repeated_failures` | 3 | Consecutive actions without progress; repeated identical tool arguments/results and new model responses without verified change count as no progress. | Implemented (#120). |

Explicit graph ceilings are backstops, not the primary budget: Learn sets `LEARN_GRAPH_RECURSION_LIMIT = 30` in graph config and counts actual model, tool, and completion steps against `LEARN_GRAPH_STEP_CEILING = 24` in run policy. This guards against the LangGraph 1.3.5 self-loop probe that ran 10,007 steps. Other workflows do not yet share these defaults or ceilings; that migration is planned (#144, #146).

## Recovery table

The routing decision is based on stable error code, side-effect certainty, allowed next actions, and whether verified progress occurred. Rows marked `Planned` are requirements not yet implemented.

| Signal | Current response | Evidence and status |
|---|---|---|
| Unknown or forbidden tool | Reject before execution with `TOOL_NOT_ALLOWED`, `field: "tool"`, `side_effect: "none"`, and `allowed_actions`; send the typed error to the model and make zero writes. | Implemented (#119); [`tool_outcomes.py`](../../backend/app/runtime/tool_outcomes.py), [`test_learn_denied_tool_and_cross_subject_write_make_zero_writes`](../../backend/tests/test_learn_run_envelope_and_tool_outcomes.py). |
| Cross-subject, other-session, or closed-session request | Resolve the trusted session subject before dispatch; reject mismatches with `OUT_OF_SCOPE` or `SESSION_CLOSED` and zero writes; missing subject is `SUBJECT_NOT_FOUND`. | Implemented (#119); same test as above. |
| Malformed or missing tool arguments | Return safe `VALIDATION_ERROR` with the field, `side_effect: "none"`, and fix/retry actions; zero writes; the model can correct within repair limits. | Implemented (#119, #120); [`test_learn_safe_field_error_reaches_model_without_writes`](../../backend/tests/test_learn_run_envelope_and_tool_outcomes.py) and [`test_learn_repairs_bounded_and_premature_completion_is_rejected`](../../backend/tests/test_learn_run_budget_and_completion.py). |
| Missing target subtopic or optional artifact reference | Tool-level validation returns `SUBTOPIC_NOT_FOUND` with the field; optional `ARTIFACT_NOT_FOUND` does not block an otherwise complete reply. | Implemented (#119); [`test_learn_safe_field_error_reaches_model_without_writes`](../../backend/tests/test_learn_run_envelope_and_tool_outcomes.py). |
| Deadline reached or slow active work | Stop before the next dispatch or after a response consumes active time; terminal `exhausted` with `detail: "deadline_seconds"`, remaining deadline zero, preserved milestone, and an explicit stop notice. | Implemented (#120); [`test_learn_active_time_excludes_learner_wait_and_enforces_deadline`](../../backend/tests/test_learn_run_budget_and_completion.py). |
| Model/tool/token/cost/repair allowance exhausted | Reject the dispatch with `BUDGET_EXHAUSTED`, remaining allowance, and `report_partial`/`resume_with_new_budget` actions; terminal status is `exhausted` or `partial` with remaining requirements. | Implemented (#120); [`test_learn_nested_resource_lookup_reserves_same_parent_model_budget`](../../backend/tests/test_learn_run_budget_and_completion.py), [`test_learn_tool_call_cap_is_independent_and_denies_extra_dispatches`](../../backend/tests/test_learn_run_budget_and_completion.py), and [`test_learn_token_and_unknown_cost_caps_are_independent_and_explicit`](../../backend/tests/test_learn_run_budget_and_completion.py). |
| Learner confirmation or input | Pause via the graph interrupt, mark the same Run `waiting`, stop the active clock, and resume the same envelope when answered. | Implemented (#119, #120); [`test_learn_interrupt_stays_resumable_and_updates_same_run_envelope`](../../backend/tests/test_learn_run_envelope_and_tool_outcomes.py). |
| Repeated calls or responses without progress | Compare argument and result digests; new response text alone is not progress; stop as `exhausted`/`repeated_failures` without false success or dropping saved milestones. | Implemented (#120); [`test_learn_repeated_tool_calls_stop_at_bounded_budget_without_false_success`](../../backend/tests/test_learn_run_budget_and_completion.py). |
| Unexpected tool execution failure | Return a safe typed `TOOL_EXECUTION_FAILED` outcome with side-effect certainty instead of a raw exception; unexpected infrastructure failures remain visible. | Implemented (#119); wrapper in [`tool_outcomes.py`](../../backend/app/runtime/tool_outcomes.py). |
| Provider failure (401/403, 429, unreachable endpoint) | Map to safe stream error codes (`INVALID_API_KEY`, `RATE_LIMITED`, `ENDPOINT_UNREACHABLE`) and mark the Run `failed`; secrets stay redacted. | Implemented safe mapping (#119); one retry owner, backoff, and authorized fallback are planned (#127, #128). |
| Partial streamed output or abandoned attempt | Persist an aborted partial turn with `aborted: true` and do not report completion for a stopped/exhausted Run. | Partial persistence implemented; replacing an abandoned attempt and resumable stream cursor are planned (#125, #128). |
| Crash, replay, or duplicate mutation | Interrupted pending tool reservations replay by call ID plus argument digest without double-charging budget. Atomic mutation receipts and crash recovery are not implemented yet. | Reservation replay implemented (#120); atomic receipts and ownership recovery are planned (#123, #124). |
| Contradictory claim, unsupported evidence, or context pressure | Existing verification/compaction behavior remains; shared recovery policy across Research and Builder is not yet implemented. | Compaction/frozen prefix existing; verified research repair is planned (#136, #137). |

## Workflow examples

- **Fixed — compaction summary.** Context compaction is a single-pass fixed transformation without an autonomous planner. It keeps the frozen session prefix stable and rebuilds only the working tail; it does not route through a planning loop [ADR 0006](../adr/0006-keep-langgraph-with-shared-policy-boundaries.md).
- **Corrective — Learn.** The Learn graph is `check_readiness -> model -> tools -> check_completion -> stop` with conditional edges. Its completion checker returns specific defects such as a missing note title or unresolved policy denial; a bounded correction routes back to `model`, then stops with an honest status when repairs, progress, or allowance run out. This is the maker/checker split adapted from the [Walking Labs educational graph](https://github.com/walkinglabs/learn-harness-engineering/blob/main/docs/en/lectures/lecture-14-graph-engineering/code/maker_checker_graph.py) — studied, not installed as a runtime dependency.
- **Autonomous — tool-choosing Learn turn.** The model chooses among permitted study tools within explicitly authorized scope, while every dispatch is still pre-checked, budget-reserved, typed on failure, and completion-checked. Other autonomous workflows (Revise, Coach, Interview, Research, Builder, onboarding) keep their specialized graphs and adopt the shared boundary policy only when migrated (#144, #146).

## Tests and references

- [Learn envelope and tool outcomes tests](../../backend/tests/test_learn_run_envelope_and_tool_outcomes.py) cover versioned persistence, authorization, zero writes, safe field errors, interrupt resume, and secret redaction.
- [Learn budget and completion tests](../../backend/tests/test_learn_run_budget_and_completion.py) cover repeated loops, nested reservations, independent tokens/cost/deadline caps, bounded repairs, premature completion rejection, milestone preservation, and tool-call ceilings.
- The [reliability checklist](../reliability-checklist.md) traces the required Learn timeout and tool rejection from guide to these public tests.
- Primary framework reference: [LangGraph fault tolerance](https://docs.langchain.com/oss/python/langgraph/fault-tolerance).
