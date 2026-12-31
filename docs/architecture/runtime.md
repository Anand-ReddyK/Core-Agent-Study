# Runtime Architecture

Status: current snapshot of implemented behavior plus planned follow-up tracked in GitHub issues. `Implemented` means the behavior is present in the code and covered by public tests where named; `Planned` names the follow-up ticket and is not available yet. See the [building agents guide](../building-agents.md) for change rules and the [reliability checklist](../reliability-checklist.md) for review rules.

This replaces the historical [shared architecture proposal](../suggestions/02-architecture.md) as the authoritative description of the runtime; the proposal remains as background.

## Ownership

| Owner | Responsibility | Status |
|---|---|---|
| LangGraph | Route nodes, own checkpoints, preserve interrupts and cancellation, and provide conditional edges for bounded repair. | Implemented in the existing graphs. Model retries and Learn safe-read retries are application-owned (#127, #128). |
| Workbench runtime | Own conversational session admission, Stop and restart classification; enforce **Subject** authority, **Run** budgets, typed outcomes, completion policy, and safe event delivery. | Durable claims and Stop apply to conversational chat; automatic recovery, budgets and typed tool outcomes apply to Learn (#119, #120, #124). Learn and Resource Agent own model recovery at the invocation boundary (#127). Further workflow policy adoption is planned (#144, #146). |
| Agent workflow | Define the objective, permitted tools, progress signals, completion check, and recovery policy for its workflow class. | Learn implemented (#119, #120); other workflows planned (#144, #146). |
| Model | Propose actions, revise content, and choose among permitted tools or actions. | Existing behavior. |
| Learner | Answer pending questions, confirm consequential actions, and explicitly Stop a Run. | Interrupt/resume, durable Stop, and conversational stream reconnect implemented (#119, #120, #124, #125). |

Decisions behind this split are recorded in [ADR 0006](../adr/0006-keep-langgraph-with-shared-policy-boundaries.md).

## Run and lifecycle

A **Run** is distinct from a **Session Turn**. A Session Turn is one persisted learner or agent message; a Run is one bounded execution toward an objective that survives graph interrupts and resumes. The Learn **Run Envelope** is persisted per Run and projected onto the session record and assistant turn metadata, while existing `final`/`done` legacy fields remain intact for older clients. The [Run Budget](../../backend/app/runtime/run_budget.py) writes a fenced snapshot on budget transitions (reservations, usage consumption, milestones, waiting and terminal transitions). An execution attempt owns the conversational session only while it is opening or running a foreground turn.

The persisted [Learn Run Envelope](../../backend/app/runtime/run_envelope.py) records version, run ID, workflow name/version, objective, subject, target subtopics, provider selection, remaining allowances and their limits, the last **Verified Milestone**, lifecycle status/detail, active elapsed time, progress, usage accounting, and remaining requirements.

| Optional fallback field | Meaning |
|---|---|
| `provider_fallback` | The current **Provider Fallback Grant**, if supplied; a corrected grant replaces it and retrying the selected model clears it. |
| `provider_fallback_outcomes` | Ordered **Provider Fallback Outcomes**. Each entry records `provider_id`, `model_id`, `reason` (the original provider error code), and `status` (`denied`, `attempted`, `succeeded`, or `failed`). A denial adds `constraint`; an alternate failure adds `error_code`. |
| `provider_fallback_used` | The **Provider Fallback Used** (`provider_id`, `model_id`, `reason`), recorded only after the alternate returns a response. It does not replace `provider_selection`. |

1. **Start or resume a Run.** `POST /api/chat/stream` creates a fresh Learn envelope before graph dispatch; a new Run receives fresh allowances and, within the same session, carries forward only the last Verified Milestone from the previous matching Learn envelope (same Subject and workflow version). Another session starts with no carried milestone; cross-session milestone carryover is not implemented. An interrupt resume uses `POST /api/chat/resume` and continues the same Run ID and envelope rather than starting a new Run. A cancelled Learn envelope rejects both stalled-checkpoint resume (`resume_checkpoint`) and interrupt resume with `409 RUN_CANCELLED` before dispatch; a new message starts a fresh Run.
2. **Dispatch checks.** Before model or tool dispatch, policy syncs active time and checks the persisted deadline, any stop reason, zero token/cost caps on model dispatch, tool permissions, and session/subject scope. Nested model calls, including Resource Agent lookups, reserve against the same active parent **Run Budget**. A replayed pending tool call with the same call ID and argument digest resumes without reserving a second tool call when dispatch checks pass; changed arguments reserve a new call, and an exhausted deadline blocks replay. Pre-dispatch denials and argument validation failures return typed outcomes and do not reserve a tool call.
3. **Record progress.** Model usage is accounted from reported tokens/cost or an explicit conservative estimate. A tool result is compared by argument digest and result digest; only a changed, verified result or confirmed storage change updates the last Verified Milestone. A committed successful result and its Verified Milestone are preserved when a later sibling is rejected at the tool limit. A new model response alone is not progress.
4. **Pause for the learner.** An interrupt moves the Run to `waiting`, clears `active_since`, and pauses **Active Run Time**. Resuming keeps the same Run ID and does not charge the **Learner Wait**; the graph interrupt and pause/resume state remain intact.
5. **Check completion.** After a model response with no tool calls, the workflow runs its completion check. Unresolved defects return specific field-level corrections and consume at most the bounded repair allowance; policy-blocking defects stop as `blocked` and remain recorded in unresolved defects and remaining requirements even after unrelated tool successes. A missing Knowledge Pack stops as `blocked` and preserves its remaining requirement. Only a passed check with no stop reason is `completed`.
6. **Report the stop.** A terminal Run records a status, detail, remaining requirements, and the last Verified Milestone. A stopped Learn turn explains what was saved and what remains instead of reporting success.

### Lifecycle statuses

| Status | Meaning | Implementation |
|---|---|---|
| `running` | Active execution or resume; `active_since` accrues against the deadline. | Implemented (#119, #120). |
| `waiting` | Paused on a graph interrupt for learner input or confirmation; active clock is stopped. | Implemented (#119, #120). |
| `completed` | Workflow completion check passed with no stop reason or unresolved blocking defect. | Implemented (#120). |
| `partial` | Repair allowance ended after at least one Verified Milestone; saved work is reported honestly. | Implemented in policy (#120); durable downstream UX is planned (#148). |
| `exhausted` | An independent allowance, active deadline, repeated-failure cap, repair cap, or graph-step ceiling stopped the Run before completion. | Implemented (#120). |
| `blocked` | Missing Knowledge Pack or a policy-blocking tool defect prevented safe progress; unresolved defects and remaining requirements are retained. | Implemented (#119, #120). |
| `failed` | Stream/provider/runtime exception mapped to a safe error code without secrets; live allowances and milestone survive the failed envelope. | Implemented (#119, #120, #127, #128); Learn and Resource Agent classify provider failures and recover transient partial streams within the original budget. |
| `cancelled` | Stop records cancellation before signalling the local worker. Attached SSE reports `cancelled`/`aborted`, saved work remains visible, and resume is rejected (`RUN_CANCELLED`). | Implemented (#119, #120, #124). |

### Budgets and ceilings (Learn)

Central Learn defaults live in [`run_envelope.py`](../../backend/app/runtime/run_envelope.py) and are enforced by [`run_budget.py`](../../backend/app/runtime/run_budget.py). Each allowance is independent: hitting one does not hide or reset another.

| Allowance | Default | Enforcement | Status |
|---|---:|---|---|
| `model_calls` | 8 | Reserved before every model call, including nested Resource Agent calls through the active budget proxy; tokens and cost are consumed after the response. | Implemented (#120). |
| `tool_calls` | 15 | Reserved before tool execution after authority and argument validation; pre-dispatch denials and validation failures do not consume a dispatch; replaying a pending call with the same ID/digest does not reserve again. | Implemented (#120). |
| `tokens` | 60,000 | Provider-reported usage, or an estimated count from input payload plus response text when unreported; a zero token cap blocks model dispatch before reservation. | Implemented (#120). |
| `estimated_cost_usd` | 2.0 | Provider-reported cost, or conservative per-token estimate; unknown costs increment `usage_accounting.unknown_cost_calls` and are never silently treated as zero under a spending cap; a zero cost cap blocks model dispatch before reservation. | Implemented (#120). |
| `deadline_seconds` | 180 s | Active elapsed time across resumes; checked before model/tool dispatch, pending-call replay, and after model responses; learner waits are excluded. | Implemented (#120). |
| `repairs` | 2 | Bounded correction attempts after completion defects or repairable tool errors. | Implemented (#120). |
| `repeated_failures` | 3 | Consecutive actions without progress; repeated identical tool arguments/results and new model responses without verified change count as no progress. | Implemented (#120). |

Explicit graph ceilings are backstops, not the primary budget: Learn sets `LEARN_GRAPH_RECURSION_LIMIT = 48` in graph config to allow separate preparation, approval, and dispatch steps, and counts actual model, tool, and completion steps against `LEARN_GRAPH_STEP_CEILING = 24` in run policy. This guards against the LangGraph 1.3.5 self-loop probe that ran 10,007 steps. Other workflows do not yet share these defaults or ceilings; that migration is planned (#144, #146).

### Model provider recovery

Implemented for Learn and Resource Agent (#127, #128). One application policy allows at most three attempts per model invocation and 15 seconds per attempt. The 30-second call window starts before preparation and includes nested compaction synthesis, attempts and backoff; the remaining active Run deadline can shorten it. The runtime checks both deadlines before scheduling a compaction write. A dispatched synchronous SQLite write is awaited and the timeout does not replay it. Every physical attempt reserves a model call from the original Learn Run when running inside it, including nested compaction and Resource Agent retries. OpenAI and Anthropic SDK retries are disabled; Google is configured for one total attempt. Only transient failures retry the selected model. `Retry-After` takes precedence over capped jitter; if it does not fit, the invocation ends without switching early to an alternate.

A partial model attempt is billed to the Run Budget using reported usage or its estimate. Before retrying a visible attempt, the runtime emits `model:replace` with the assistant turn ID, abandoned model attempt ID, safe failure reason, and the text and thinking to retain. React replaces only those fields on the matching live turn; existing tool activity and prior model output survive. The replacement participates in the normal Stream Attempt cursor sequence. Failed model chunks never reach tool dispatch. Nested Resource Agent synthesis stays inside its tool result.

#### Learn fallback authorization and resume

A new `POST /api/chat/stream` Learn request may include this object as `provider_fallback`. Other modes and `resume_checkpoint` do not accept a grant.

```json
{
  "provider_id": "alternate",
  "provider_updated_at": "<updated_at from GET /api/providers/alternate>",
  "model_id": "gpt-4.1-mini",
  "subject_id": "db",
  "data_scope": "learn_session_context",
  "capabilities": ["tool_calling", "structured_output"],
  "max_estimated_cost_usd": 2.0
}
```

The grant covers the Learn session context and transcript for one alternate attempt per Run. When eligible, the alternate can take the final attempt slot for a transient fault, or an earlier slot for a primary access or configuration fault. Generic request rejections do not authorize a switch. The grant must match the Subject and an enabled recipient's current profile revision, authorize the Run's remaining estimated-cost allowance, and name a different selection. It adds no allowance. The model's installed native profile must verify both `tool_calling` and `structured_output`, and the grant must explicitly authorize both; compatible and custom endpoints are ineligible.

Use the exact `updated_at` from `GET /api/providers/{id}` as `provider_updated_at`. Treat it as an opaque revision: new revisions use precise UTC `Z` timestamps and advance even under a frozen or backward clock, including after deleting and recreating the same ID. Existing profile timestamps remain readable; `created_at` retains its existing UTC format. A concurrent stale provider update returns `409 PROVIDER_CHANGED`.

An alternate dispatch emits a `provider_fallback` stage. Its `done` status and the envelope's `provider_fallback_used` are set only after the alternate returns a response. If it fails after reservation, the outcome is `failed`, with an error stage and no used record.

If a grant fails a pre-dispatch constraint, Learn records a `denied` outcome and a stage `error`. SSE sends a recoverable `PROVIDER_FALLBACK_UNAVAILABLE` error, then an `interrupt` with `payload.type: "provider_fallback"` and `code`, `constraint`, `message`, `primary_error_code`, and `actions`; `done` reports `interrupted: true` and the Run is `waiting`. Check provider Settings for the constraint and continue through `POST /api/chat/resume` with the same `session_id` and either:

- `value: {"action":"authorize_provider_fallback"}` and a corrected top-level `provider_fallback` for the same provider ID and Subject, using the current revision.
- `value: {"action":"retry_selected_model"}` and no grant. This withdraws the grant and makes one more attempt with the original selection, subject to the remaining budget.

This resumes the same Run and active-time allowance, preserving its original provider, model, Subject, and Learn targets. Do not send provider or model overrides. See the [fallback lifecycle HTTP/SSE tests](../../backend/tests/test_learn_provider_fallback_lifecycle.py).

#### Resource Agent selection and degradation

Resource Agent has its own purpose and payload and does not inherit the Learn grant. An unset Resource Agent model role inherits the session selection. An explicitly configured role is the synthesis recipient; if it is unusable, the agent does not send the payload to the session provider instead. When local synthesis hits a provider failure, the lookup can still return deterministic cited excerpts with `model_status: "unavailable"` and a safe `model_error` (`code`, `message`) in the tool result sent to the calling Learn model. If provider failure prevents web validation, the failed result does not commit new source material. See the [Resource Agent selection tests](../../backend/tests/test_resource_agent_selection.py) and [provider fault tests](../../backend/tests/test_provider_faults.py).

## Persistence boundaries

Run, receipt, and study rows are in `backend/data/workbench.db`; LangGraph owns `backend/data/checkpoints.db`. Both paths can be overridden independently.

| Boundary | Committed together | Recovery behavior |
|---|---|---|
| Workbench: conversational attempt | One active claim per session, with a stable Run ID, planned turn IDs, input checkpoint and admitted scope. Stop changes the claim and matching Run Envelope in one transaction. | Startup takes only abandoned claims. Local POSIX file locks detect owner death without stealing from a slow worker. A stopped claim stays exclusive until the graph drains. Local commits check the attempt and owner inside the SQLite write transaction. |
| Workbench: Run snapshot | `study_runs` envelope and latest session projection | Existing sessions load from `sessions.data_json`; the per-Run row is written on the next start/resume rather than inventing history. |
| Workbench: Research milestones | Research batch identity, revision and milestone states; approval commits the reviewed packs and their saved milestones together. | Reload the latest committed snapshot from the session. Run ownership fences writes; the milestone record does not dispatch or replay work. |
| Workbench: Teaching Anchor | Expected revision check, anchor write, and `study_operations.result_json` | An operation is recorded before dispatch. Explicit resume checks the matching receipt first and returns its original result; changed arguments conflict. With no receipt, a first write can proceed under the current Run's reservation and, for an approved edit, only at the proposed revision. Manual edits advance that revision, including for migrated anchors. |
| LangGraph: graph progress | Prepared operation identity, input/approval, next node, and graph output for that node | Learn uses synchronous checkpoints. A crash before the workbench commit leaves no receipt; a crash after it can leave the mutation pending in the checkpoint. Receipt lookup reconciles that gap on explicit resume. A pending legacy anchor tool without a recorded identity rejects resume with `OPERATION_UNAVAILABLE` before dispatch. |

See [ADR 0007](../adr/0007-commit-study-mutations-with-operation-receipts.md), the [Teaching Anchor process-death regressions](../../backend/tests/test_teaching_anchor_durability.py), and the [ownership/recovery HTTP/SSE regressions](../../backend/tests/test_run_ownership.py). Checkpointing and workbench writes remain separate transactions. An accepted turn without a matching checkpoint pauses with an explanation; the prompt is never silently resent. `GET /api/sessions/{id}/turns` exposes `run_recovery` for paused or expired attempts.

Startup keeps a committed assistant turn, restores the display text and envelope of a finished Learn checkpoint if its assistant turn was not yet saved, and leaves a compatible interrupt waiting for input. Terminal Run Envelopes prevent automatic dispatch even when their checkpoints still have pending nodes. A compatible Learn read can resume with the original provider, Subject, targets and remaining budget. The automated tool allowlist is limited to the subject-scoped `get_visual_artifact` read; a recovered model call that proposes a mutation is denied. A matching Teaching Anchor operation is reported as committed or uncommitted and follows the existing explicit receipt-aware resume route. Other uncertain operations pause before dispatch. Cancelled or expired attempts never resume. Compatible legacy interrupts remain answerable. Unclassified pre-claim checkpoints with stalled work report a recovery explanation, and a new message starts on a fresh thread, preserving the legacy checkpoint.

### Learn mixed tool batches

Learn dispatches writes serially in provider call order and checkpoints each before advancing. Adjacent allowlisted reads may run together. Assessment confirmation waits in a separate graph node and checkpoints the learner's decision before dispatching the assessment mutation. In a mixed flashcard/assessment batch, a card before the wait is already saved and is not dispatched again on resume; a card after the wait is dispatched only after the assessment returns. A successful batch uses one tool-call reservation per call across the pause and resume.

For writes without an Operation Receipt, a durable dispatch record shows intent, not whether the write committed. An uncertain write result blocks the Run with `MUTATION_COMMIT_UNKNOWN` before any later sibling dispatches. If the process dies after assessment evidence commits but before dispatch is checkpointed, recovery reports `unknown_commit` and approval replay returns `409 RUN_RECOVERY_PAUSED`; the existing evidence is preserved and later tools do not run. See the [Learn mixed-batch HTTP/SSE and process-death tests](../../backend/tests/test_learn_tool_batch_durability.py).

Malformed JSON tool arguments reject the entire proposed batch before dispatch. The model receives paired, bounded `VALIDATION_ERROR` and skipped-sibling outcomes and may propose a corrected batch within the repair allowance. The Learn retry allowlist contains only `get_visual_artifact`, a subject-scoped read. It retries once on `SQLITE_BUSY` or `SQLITE_LOCKED` using another reservation from the same tool allowance, subject to Stop and the active deadline. Non-transient errors and dispatched mutations are never automatically retried by tool policy.

### Conversational stream reconnect

The producer owns the graph and survives browser disconnects. Chat send, interrupt resume, and session tail responses expose an attempt's starting cursor in `X-Stream-Cursor`; each SSE `id` contains the Run ID, a stream attempt ID, and a strictly increasing sequence. The stream attempt changes on resume or process recovery, even when the Run ID stays the same.

`GET /api/sessions/{id}/run/stream` with `Last-Event-ID` replays only subsequent events from that attempt. The process retains up to 1,024 events per stream, including the latest settled stream for the session until it is replaced. If the attempt or cursor is unavailable, the endpoint returns `409 STREAM_CURSOR_EXPIRED`; a reader that falls behind after attaching gets `stream:reset`. React then drops transient output and reads `GET /api/sessions/{id}/turns` for the committed transcript, pending interrupt, and current execution state. It keeps refreshing that snapshot until the producer settles and never reissues the send or resume during reconnect. SSE replay is process-local; restart recovery continues to use the durable Workbench and LangGraph records above.

### Research progress projection

`event: progress` carries the full versioned snapshot as its `data` object. `GET /api/sessions/{id}/turns` returns the same shape in `progress` (latest or `null`), with any earlier snapshots in `progress_history` (newest first, one final/current revision per earlier Run). The [shared wire schema](../../backend/app/progress.py) identifies:

- `schema_version: 1`; `owner: {kind: "research", run_id, subject_id, session_id, turn_id}`; `objective`; `revision` (starts at 1 and increases per changed milestone record). `owner.turn_id` is the initiating learner turn. The owner stays the same through Research review resumes.
- `tasks`: ordered by zero-based `order`, each with stable `id` scoped to the owner, `label`, `depends_on` task IDs, `required`, `reason` (nullable), and `status`. Render `not_started`, `in_progress`, `completed`, `skipped`, and `blocked` as **Not started**, **In progress**, **Completed**, **Skipped**, and **Blocked**, respectively. A skipped required task remains visibly unsatisfied.

The Research graph records milestone transitions in `research_batch_progress`; each revision commits before it can publish. Packs, source provenance, and review errors remain in their domain/checkpoint records. The projection is read-only; there is no generic task editing endpoint and no plan in frozen prompt prefixes. This is distinct from a Teaching Plan or a Builder draft objective.

| Milestone | Mapping |
|---|---|
| `discover` | Candidate collection is running during Research acquisition. Completes with candidates in the checkpointed result, including any local source found; otherwise it is skipped. |
| `read` | A local read or URL fetch starts the step. Completes only with checkpointed, non-empty Read Source evidence; offered links and snippets alone leave it blocked. |
| `draft` | The Research model is drafting. Completes after a parseable in-scope draft is checkpointed; malformed or missing drafts block it. |
| `validate` | The existing initial draft schema and grounding checks run. Completes only when `read` and `draft` are completed and the initial checks find no defects. Later edits do not rewrite this historical result. |
| `review:<subtopic_id>` | Added at review for each resolved target. An approval through `/api/chat/resume` orders remaining review work by submitted pack order. Failed reviews block the submitted tasks; successful activation and the corresponding completed tasks commit atomically. Rejected or omitted targets are skipped with a reason. Existing Research can accept a valid subset; that does not complete omitted requirements. |

Research includes `expected_progress: {run_id, revision}` in the review interrupt payload, binding the exact Knowledge Pack draft on screen to the committed milestone revision. React echoes it in the existing chat resume body. An outdated revision or mismatched owner returns `409 STALE_PROGRESS` before dispatch; React reads the current review again and waits for a new decision. Older unversioned reviews retain their existing behavior. Completed tasks keep their IDs, order and recorded status when remaining review tasks move. No snapshot is synthesized for a legacy checkpoint.

React keeps SSE cursors and milestone revisions separate: it sends the last accepted SSE `id` in `Last-Event-ID` and uses `(owner.run_id, revision)` to ignore duplicate or stale snapshots. See the [SSE parsing and reconnect rules](https://html.spec.whatwg.org/multipage/server-sent-events.html). An expired cursor, missing event sequence or missing milestone revision triggers a read of `/turns` with no repeat submission. A restart restores the last committed milestone record even if its final frame never reached the browser. Existing attempt/checkpoint policy still determines whether a paused review can resume or an uncertain effect must remain paused; progress does not imply that a stopped or abandoned Run is active. This uses durable domain milestones for resumption, following [Effective harnesses for long-running agents](https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents).

## Recovery table

The routing decision is based on stable error code, side-effect certainty, allowed next actions, and whether verified progress occurred. Rows marked `Planned` are requirements not yet implemented.

| Signal | Current response | Evidence and status |
|---|---|---|
| Unknown or forbidden tool | Reject before execution with `TOOL_NOT_ALLOWED`, `field: "tool"`, `side_effect: "none"`, and `allowed_actions`; send the typed error to the model and make zero writes. | Implemented (#119); [`tool_outcomes.py`](../../backend/app/runtime/tool_outcomes.py), [`test_learn_denied_tool_and_cross_subject_write_make_zero_writes`](../../backend/tests/test_learn_run_envelope_and_tool_outcomes.py). |
| Cross-subject, other-session, or closed-session request | Resolve the trusted session subject before dispatch; reject single and plural cross-Subject references (`subtopic_id`, `subtopic_ids`, `session_ids`, `evidence_ids`, `outcome_ids`) with `OUT_OF_SCOPE`, closed sessions with `SESSION_CLOSED`, and missing subject with `SUBJECT_NOT_FOUND`; zero writes. | Implemented (#119) in [`tool_outcomes.py`](../../backend/app/runtime/tool_outcomes.py); Learn assertions in [`test_learn_denied_tool_and_cross_subject_write_make_zero_writes`](../../backend/tests/test_learn_run_envelope_and_tool_outcomes.py) and [`test_learn_plural_subject_references_are_rejected_centrally_with_zero_writes`](../../backend/tests/test_learn_run_envelope_and_tool_outcomes.py). Closed-session and missing-subject branches are covered by session/learning-record tests, not a separate Learn-envelope assertion. |
| Malformed or missing tool arguments | Return safe `VALIDATION_ERROR` with the field, `side_effect: "none"`, and fix/retry actions before tool-call reservation; zero writes; the model can correct within repair limits. | Implemented (#119, #120); [`test_learn_safe_field_error_reaches_model_without_writes`](../../backend/tests/test_learn_run_envelope_and_tool_outcomes.py) and [`test_learn_repairs_bounded_and_premature_completion_is_rejected`](../../backend/tests/test_learn_run_budget_and_completion.py). |
| Missing target subtopic or optional artifact reference | Tool-level validation returns `SUBTOPIC_NOT_FOUND` with the field; policy also treats optional `ARTIFACT_NOT_FOUND` as non-blocking for an otherwise complete reply. | Implemented (#119, #120); `SUBTOPIC_NOT_FOUND` asserted by [`test_learn_safe_field_error_reaches_model_without_writes`](../../backend/tests/test_learn_run_envelope_and_tool_outcomes.py); the optional-artifact branch has no separate Learn public assertion. |
| Missing or invalid Knowledge Pack | Readiness stop marks the Run `blocked` with `detail: "pack_missing"` and retains `PACK_MISSING` in remaining requirements on the turn and persisted envelope; no model dispatch. | Implemented (#120); [`test_learn_pack_missing_preserves_blocked_remaining_requirements`](../../backend/tests/test_learn_run_budget_and_completion.py). |
| Deadline reached or slow active work | Stop before the next model/tool dispatch, pending replay, or after a response consumes active time; terminal `exhausted` with `detail: "deadline_seconds"`, remaining deadline zero, preserved milestone, and an explicit stop notice. | Implemented (#120); [`test_learn_active_time_excludes_learner_wait_and_enforces_deadline`](../../backend/tests/test_learn_run_budget_and_completion.py) and [`test_learn_pending_tool_replay_is_blocked_when_deadline_exhausted`](../../backend/tests/test_learn_run_budget_and_completion.py). |
| Model/tool/token/cost/repair allowance exhausted | Reject the dispatch with `BUDGET_EXHAUSTED`, remaining allowance, and `report_partial`/`resume_with_new_budget` actions; zero token/cost caps and stop/deadline block model dispatch before any call; terminal status is `exhausted` or `partial` with remaining requirements. | Implemented (#120); [`test_learn_nested_resource_lookup_reserves_same_parent_model_budget`](../../backend/tests/test_learn_run_budget_and_completion.py), [`test_learn_tool_call_cap_is_independent_and_denies_extra_dispatches`](../../backend/tests/test_learn_run_budget_and_completion.py), [`test_learn_token_and_unknown_cost_caps_are_independent_and_explicit`](../../backend/tests/test_learn_run_budget_and_completion.py), [`test_learn_zero_token_and_cost_caps_block_normal_model_dispatch`](../../backend/tests/test_learn_run_budget_and_completion.py), and [`test_learn_zero_token_and_cost_caps_block_resumed_model_dispatch`](../../backend/tests/test_learn_run_budget_and_completion.py). |
| Learner confirmation or input | Pause via the graph interrupt, mark the same Run `waiting`, stop the active clock, and resume the same envelope when answered. | Implemented (#119, #120); [`test_learn_interrupt_stays_resumable_and_updates_same_run_envelope`](../../backend/tests/test_learn_run_envelope_and_tool_outcomes.py). |
| Repeated calls or responses without progress | Compare argument and result digests; new response text alone is not progress; stop as `exhausted`/`repeated_failures` without false success or dropping saved milestones. | Implemented (#120); [`test_learn_repeated_tool_calls_stop_at_bounded_budget_without_false_success`](../../backend/tests/test_learn_run_budget_and_completion.py). |
| Rejected sibling batch or committed sibling outcome | Once a stop or tool failure is recorded, later siblings stop before extra validation `tool:start`/`tool:end` events and dispatch; a tool write that commits before a sibling hits the tool limit is preserved with its Verified Milestone and explicit stop status. | Implemented (#120); [`test_learn_rejected_sibling_batch_stops_before_extra_validation_events_and_dispatch`](../../backend/tests/test_learn_run_budget_and_completion.py) and [`test_learn_parallel_committed_write_is_preserved_when_sibling_hits_tool_limit`](../../backend/tests/test_learn_run_budget_and_completion.py). |
| Unresolved policy defect | A policy denial stops as `blocked`, persists in `progress.unresolved_defects` and `remaining_requirements`, and is not cleared by an unrelated successful or failed tool call; committed milestones remain. | Implemented (#119, #120); [`test_learn_unresolved_policy_defect_survives_unrelated_tool_success`](../../backend/tests/test_learn_run_budget_and_completion.py). |
| Unexpected tool execution failure | Return a safe typed `TOOL_EXECUTION_FAILED` outcome with side-effect certainty instead of a raw exception; unexpected infrastructure failures are logged with redacted detail. | Implemented (#119); wrapper in [`tool_outcomes.py`](../../backend/app/runtime/tool_outcomes.py). |
| Provider failure (authentication, permissions, rate limit, timeout, outage) | Retry transient failures within the original allowance and deadline. Learn may switch under a valid grant, pause on a denied grant, or return a safe error. Resource Agent can return local excerpts without model synthesis. | Implemented (#127, #128); [provider fault HTTP/SSE tests](../../backend/tests/test_provider_faults.py) and [Learn fallback lifecycle tests](../../backend/tests/test_learn_provider_fallback_lifecycle.py). |
| Partial streamed output, lost connection, or abandoned attempt | Replace abandoned model output before a retry. Persist aborted partial turns on terminal stops and route their Run Envelope by `turn_id`. Reconnect by cursor, ignore stale or duplicate frames, and refresh committed state when replay is unavailable. | Implemented (#120, #125, #128); [HTTP/SSE reconnect tests](../../backend/tests/test_stream_reconnect.py) and [React run status tests](../../frontend/src/test/run_status.test.tsx). |
| Crash, replay, or duplicate mutation | Learn Teaching Anchors return the matching receipt, reject changed arguments, and block stale edits. Startup classifies pending effects before dispatch; unknown effects pause, and late workers cannot commit workbench writes after Stop. | Implemented (#123, #124): [process-death and replay regressions](../../backend/tests/test_teaching_anchor_durability.py) and [public ownership tests](../../backend/tests/test_run_ownership.py). |
| Contradictory claim, unsupported evidence, or context pressure | Existing verification/compaction behavior remains; shared recovery policy across Research and Builder is not yet implemented. | Compaction/frozen prefix existing; verified research repair is planned (#136, #137). |

## Workflow examples

- **Fixed — compaction summary.** Context compaction is a single-pass fixed transformation without an autonomous planner. It keeps the frozen session prefix stable and rebuilds only the working tail; it does not route through a planning loop [ADR 0006](../adr/0006-keep-langgraph-with-shared-policy-boundaries.md).
- **Corrective — Learn.** The Learn graph is `check_readiness -> model -> tools -> check_completion -> stop` with conditional edges. Its completion checker returns specific defects such as a missing note title or unresolved policy denial; a bounded correction routes back to `model`, then stops with an honest status when repairs, progress, or allowance run out. This is the maker/checker split adapted from the [Walking Labs educational graph](https://github.com/walkinglabs/learn-harness-engineering/blob/main/docs/en/lectures/lecture-14-graph-engineering/code/maker_checker_graph.py) — studied, not installed as a runtime dependency.
- **Autonomous — tool-choosing Learn turn.** The model chooses among permitted study tools within explicitly authorized scope, while every dispatch is still pre-checked, budget-reserved, typed on failure, and completion-checked. Other autonomous workflows (Revise, Coach, Interview, Research, Builder, onboarding) keep their specialized graphs and adopt the shared boundary policy only when migrated (#144, #146).

## Tests and references

- [Learn envelope and tool outcomes tests](../../backend/tests/test_learn_run_envelope_and_tool_outcomes.py) cover versioned persistence and legacy fields, denied and cross-Subject writes plus plural reference rejection with zero writes, safe field errors, resumable interrupts on the same Run Envelope, and secret redaction.
- [Learn budget and completion tests](../../backend/tests/test_learn_run_budget_and_completion.py) cover repeated loops, nested reservations, independent token/cost/deadline/tool-call ceilings, zero-cap pre-dispatch blocks, bounded repairs and premature completion rejection, sibling-batch stops and committed-write preservation, blocked/policy-defect requirement retention, active-time wait exclusion, and pending-reservation replay by call ID/digest (including deadline blocking replay). Same-session milestone reuse is asserted by [`test_learn_preserves_verified_milestone_across_new_runs`](../../backend/tests/test_learn_run_budget_and_completion.py); cross-session carryover is not claimed.
- [Learn lifecycle recovery tests](../../backend/tests/test_learn_lifecycle_recovery.py) cover live in-process envelope snapshots during a blocked model call, Stop delivering a cancelled/aborted envelope to attached SSE and aborted turn metadata while preserving reserved allowances and milestone, terminal resume rejection with `409 RUN_CANCELLED`, side-question validation leaving the prior envelope intact, failed-envelope retention and stalled-checkpoint resume preserving live budget/milestone, and Learn-scoped tool error classification/redaction.
- React [run outcome visibility tests](../../frontend/src/test/run_status.test.tsx) cover non-completed badges and remaining requirements from SSE/persisted reloads, failed/cancelled `done` envelope routing by `turn_id`, synthesized aborted turns, legacy `done` fallback, and unchanged completed/legacy turns.
- The [reliability checklist](../reliability-checklist.md) traces the required Learn timeout and tool rejection from guide to these public tests and links the cancellation/live-reservation assertions.
- Primary framework reference: [LangGraph fault tolerance](https://docs.langchain.com/oss/python/langgraph/fault-tolerance).
