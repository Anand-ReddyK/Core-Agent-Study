# Reliability Checklist

Use before shipping runtime, workflow, recovery, or agent-policy changes. Each item states whether it is available now or planned under a follow-up ticket; do not describe planned behavior as implemented. See the [runtime architecture](architecture/runtime.md) and [building agents guide](building-agents.md).

## Authority

- [ ] Resolve permissions and trusted session **Subject** before tool dispatch; unknown or forbidden tools return `TOOL_NOT_ALLOWED` with `side_effect: "none"` and zero writes. **Implemented (#119).**
- [ ] Reject another Subject's or another session's resource, including single and plural references (`subtopic_id`, `subtopic_ids`, `session_ids`, `evidence_ids`, `outcome_ids`), and closed sessions, with typed `OUT_OF_SCOPE`/`SESSION_CLOSED`; missing subject returns `SUBJECT_NOT_FOUND`. **Implemented (#119); Learn zero-write assertions in [`test_learn_denied_tool_and_cross_subject_write_make_zero_writes`](../backend/tests/test_learn_run_envelope_and_tool_outcomes.py) and [`test_learn_plural_subject_references_are_rejected_centrally_with_zero_writes`](../backend/tests/test_learn_run_envelope_and_tool_outcomes.py); closed-session and missing-subject branches are covered by session/learning-record tests.**
- [ ] Validation and tool errors return safe field-level messages to the model and SSE without leaking provider secrets into events, turns, or persisted Run Envelopes; pre-dispatch validation failures do not reserve a tool call. **Implemented (#119).**
- [ ] Apply receipt and permission checks to every mutating study tool across workflows (notes, cards, glossary, artifacts, Learning Records, onboarding). **Planned (#146).**

## Budgets

- [ ] Persist objective, subject, workflow version, provider selection, remaining allowances, and last Verified Milestone on the Run Envelope before dispatch; refresh an in-process live envelope snapshot on each budget transition (reservation, usage, verified milestone, waiting, Stop/terminal); keep legacy client fields readable. **Implemented (#119, #120); live snapshot and terminal assertions in [`test_learn_stop_delivers_cancel_envelope_and_rejects_resume`](../backend/tests/test_learn_lifecycle_recovery.py).**
- [ ] Enforce independent model-call, tool-call, token, estimated-cost, active-deadline, repair, and repeated-failure allowances; stop rather than loop forever. **Implemented for Learn (#120).**
- [ ] Check deadline, stop/cancellation state, zero token/cost caps, and allowance before dispatch and after responses; count Active Run Time across resumes while excluding Learner Waits; block pending-tool replay when the deadline is exhausted. **Implemented (#120).**
- [ ] Reserve nested calls against the same parent budget (Resource Agent model calls included) and replay a pending interrupted tool call by call ID plus argument digest without double-charging; changed arguments reserve a new call. **Implemented (#119, #120); replay assertions in [`test_learn_pending_tool_reservation_replays_once_with_digest_safety`](../backend/tests/test_learn_run_budget_and_completion.py).**
- [ ] Never treat unknown provider cost as zero under a spending cap; use an explicit estimate and record unknown-cost calls. **Implemented (#120).**
- [ ] Keep explicit graph ceilings as backstops alongside the framework limit, not the only loop bound (LangGraph 1.3.5 self-loop probe reached 10,007 steps despite a core value of 25). **Implemented for Learn (#120).**
- [ ] Share workflow defaults and ceilings with other workflows. **Planned (#144, #146).**

## Replay

- [ ] An interrupt pause/resume keeps the same Run ID and updates the same Run Envelope; partial stopped turns persist with `aborted: true`; failed/cancelled envelopes retain live reserved allowances and milestone. **Implemented (#119, #120).**
- [ ] Pending tool reservation replays safely by call ID plus argument digest; same call/arguments do not reserve twice, changed arguments reserve a new call, and stop/deadline blocks replay. **Implemented (#120); [`test_learn_pending_tool_reservation_replays_once_with_digest_safety`](../backend/tests/test_learn_run_budget_and_completion.py) and [`test_learn_pending_tool_replay_is_blocked_when_deadline_exhausted`](../backend/tests/test_learn_run_budget_and_completion.py).**
- [ ] Commit domain mutations with an atomic operation receipt in the same workbench transaction; deduplicate replay and reject changed payloads/stale revisions. **Planned (#123).**
- [ ] Hold durable run ownership with stale-worker fencing, classify completed, waiting, safe-read, uncertain-mutation, cancelled, and expired runs before dispatch, and record crash admission/outbox state for accepted-before-checkpoint work; the current live envelope snapshot is process-local only. **Planned (#124).**
- [ ] Reconnect streams by event cursor or authoritative snapshot without resending the prompt or replaying a turn. **Planned (#125).**

## Completion

- [ ] Accept completion only after the workflow completion check; a model's final text alone is never proof. **Implemented for Learn (#120).**
- [ ] Compare tool arguments plus verified results; a new response or repeated identical tool call/result is not progress; preserve the last Verified Milestone across stops and new Runs within the same session for the matching Subject/workflow (no cross-session carryover); a committed sibling success survives a concurrent stop. **Implemented (#120); same-session new-Run assertion in [`test_learn_preserves_verified_milestone_across_new_runs`](../backend/tests/test_learn_run_budget_and_completion.py), committed-sibling preservation in [`test_learn_parallel_committed_write_is_preserved_when_sibling_hits_tool_limit`](../backend/tests/test_learn_run_budget_and_completion.py).**
- [ ] Return specific defects for bounded repair; unresolved policy defects stop as `blocked` and stay recorded in unresolved defects and remaining requirements even after unrelated tool successes/failures; premature completion never reports success or writes missing records. **Implemented (#120); [`test_learn_unresolved_policy_defect_survives_unrelated_tool_success`](../backend/tests/test_learn_run_budget_and_completion.py) and [`test_learn_repairs_bounded_and_premature_completion_is_rejected`](../backend/tests/test_learn_run_budget_and_completion.py).**
- [ ] Separate waiting, partial, exhausted, blocked, failed, and cancelled; include remaining requirements (including blocked `PACK_MISSING`) and an explicit stop notice explaining saved work; stop extra validation/dispatch after a recorded stop. **Implemented in Learn policy (#119, #120); basic transcript badges and remaining requirements implemented (#120); full downstream summaries/UX are planned (#148).**

## Cancellation

- [ ] Preserve graph interrupts as `waiting` with the active clock paused; preserve cancellation and never convert a stop/exhaustion into success. **Implemented (#119, #120).**
- [ ] Stop cancels the active Learn task in-process, delivers a terminal `cancelled`/`aborted` envelope to attached SSE, records `cancelled` with safe aborted partial-turn metadata preserving reserved allowances and milestone, and rejects cancelled checkpoint/interrupt resume with `409 RUN_CANCELLED`. **Implemented (#119, #120); [`test_learn_stop_delivers_cancel_envelope_and_rejects_resume`](../backend/tests/test_learn_lifecycle_recovery.py).**
- [ ] A late or stale worker cannot commit a mutation or resume a cancelled/expired Run after Stop or restart; durable ownership, stale-worker fencing, and crash admission/outbox are future work. **Planned (#124).**
- [ ] Provider/node retries cannot duplicate already-streamed tokens or abandoned tool arguments; a failed attempt is fenced or replaced before streaming again. **Planned (#127, #128).**

## Documentation

- [ ] Run is distinguished from Session Turn; lifecycle statuses, envelope fields, budgets, and ceilings are documented with implemented/planned markers. **Implemented (#121) in [runtime architecture](architecture/runtime.md) and [GLOSSARY.md](../GLOSSARY.md).**
- [ ] The LangGraph trade-off is recorded in an ADR ([ADR 0006](adr/0006-keep-langgraph-with-shared-policy-boundaries.md)); AGENTS.md links concise mandatory rules to this checklist and the [building agents guide](building-agents.md). **Implemented (#121).**
- [ ] Recovery table and workflow examples identify implemented versus planned behavior and link the governing tests. **Implemented (#121) in [runtime architecture](architecture/runtime.md).**
- [ ] All added relative links resolve and external references are real. **Implemented (#121); verify links whenever docs change.**

## Fault tests

- [ ] Exercise public HTTP/SSE (or React where applicable) with real temporary SQLite domain and checkpoint stores; fake only external model, search, and HTTP boundaries. **Existing convention; applied in #119, #120.**
- [ ] Learn timeout, active-time wait exclusion, deadline enforcement, and deadline-blocked pending replay pass in [`test_learn_active_time_excludes_learner_wait_and_enforces_deadline`](../backend/tests/test_learn_run_budget_and_completion.py) and [`test_learn_pending_tool_replay_is_blocked_when_deadline_exhausted`](../backend/tests/test_learn_run_budget_and_completion.py). **Implemented (#120).**
- [ ] Denied tool, cross-Subject write, and plural-reference rejection pass with zero writes in [`test_learn_denied_tool_and_cross_subject_write_make_zero_writes`](../backend/tests/test_learn_run_envelope_and_tool_outcomes.py) and [`test_learn_plural_subject_references_are_rejected_centrally_with_zero_writes`](../backend/tests/test_learn_run_envelope_and_tool_outcomes.py). **Implemented (#119).**
- [ ] Live in-process envelope snapshots, Stop cancellation envelope/resume guard, and failed/stalled resume pass in [`test_learn_stop_delivers_cancel_envelope_and_rejects_resume`](../backend/tests/test_learn_lifecycle_recovery.py) and [`test_learn_stalled_checkpoint_resume_preserves_live_budget_and_milestone`](../backend/tests/test_learn_lifecycle_recovery.py). **Implemented (#120).**
- [ ] Zero-cap pre-dispatch blocks, sibling-batch stops, committed-write preservation, blocked/policy-defect retention, and digest replay pass in [`test_learn_zero_token_and_cost_caps_block_normal_model_dispatch`](../backend/tests/test_learn_run_budget_and_completion.py), [`test_learn_zero_token_and_cost_caps_block_resumed_model_dispatch`](../backend/tests/test_learn_run_budget_and_completion.py), [`test_learn_rejected_sibling_batch_stops_before_extra_validation_events_and_dispatch`](../backend/tests/test_learn_run_budget_and_completion.py), [`test_learn_parallel_committed_write_is_preserved_when_sibling_hits_tool_limit`](../backend/tests/test_learn_run_budget_and_completion.py), [`test_learn_pack_missing_preserves_blocked_remaining_requirements`](../backend/tests/test_learn_run_budget_and_completion.py), [`test_learn_unresolved_policy_defect_survives_unrelated_tool_success`](../backend/tests/test_learn_run_budget_and_completion.py), and [`test_learn_pending_tool_reservation_replays_once_with_digest_safety`](../backend/tests/test_learn_run_budget_and_completion.py). **Implemented (#120).**
- [ ] Fault injection for Learn provider errors, retries, partial streams, crash/receipt recovery, and reconnect gaps ships with deterministic regression cases. **Planned (#127, #128, #149, #150).**
- [ ] Repeated stochastic trials are separated from deterministic CI and mapped to documented scenarios. **Planned (#150).**

## Traces from guide to public tests

Run from `backend/`:

```bash
uv run --frozen --extra dev pytest -v \
  tests/test_learn_run_budget_and_completion.py::test_learn_active_time_excludes_learner_wait_and_enforces_deadline \
  tests/test_learn_run_envelope_and_tool_outcomes.py::test_learn_denied_tool_and_cross_subject_write_make_zero_writes \
  tests/test_learn_lifecycle_recovery.py::test_learn_stop_delivers_cancel_envelope_and_rejects_resume \
  tests/test_learn_lifecycle_recovery.py::test_learn_stalled_checkpoint_resume_preserves_live_budget_and_milestone
```

### Learn timeout

1. **Guide:** Budgets — enforce the active deadline across resumes, exclude learner waits, and preserve verified work.
2. **Architecture:** lifecycle pause/resume and deadline recovery row in [runtime architecture](architecture/runtime.md).
3. **Implementation:** active-time accounting in [`run_envelope.py`](../backend/app/runtime/run_envelope.py); pre-dispatch/post-response deadline, terminal status, and change notifications in [`run_budget.py`](../backend/app/runtime/run_budget.py); graph stop routing in [`learn_graph.py`](../backend/app/runtime/learn_graph.py); persisted `waiting`/terminal and live envelope snapshots via the `RunBudget` `on_change` callback in [`streaming.py`](../backend/app/runtime/streaming.py); Stop cancellation envelope and terminal resume guards in [`runs.py`](../backend/app/runtime/runs.py) and [`chat.py`](../backend/app/routers/chat.py).
4. **Public test:** [`test_learn_active_time_excludes_learner_wait_and_enforces_deadline`](../backend/tests/test_learn_run_budget_and_completion.py) starts a Learn turn that interrupts for assessment confirmation (`waiting`, `active_since` is `None`), sleeps 0.4 s, resumes the same Run, and asserts active elapsed increases by less than the learner wait while remaining deadline is within 0.05 s of `180 - active_elapsed`. It then sets a 0.05 s deadline on a waiting Run, resumes against a slow 0.15 s reply, and asserts `exhausted`/`deadline_seconds`, zero remaining deadline, a preserved Verified Milestone, and the explicit "Stopped this Learn run" notice. [`test_learn_pending_tool_replay_is_blocked_when_deadline_exhausted`](../backend/tests/test_learn_run_budget_and_completion.py) asserts an exhausted deadline blocks pending tool replay with zero evidence writes and no model dispatch.
5. **Cancellation and live reservations:** [`test_learn_stop_delivers_cancel_envelope_and_rejects_resume`](../backend/tests/test_learn_lifecycle_recovery.py) commits a verified anchor, blocks the next model call, and reads the persisted mid-run envelope (`running`, reserved model/tool allowances `6`/`14`, `model_calls_started` `2`, recorded graph steps, one completed tool call, verified milestone/actions, reduced tokens). After `POST /api/sessions/{session_id}/stop` it asserts the attached SSE `done` and persisted envelope are `cancelled`/`aborted` with the reserved allowances and milestone, the aborted turn carries the cancelled envelope with `model` stalled, releasing the blocked provider call adds no dispatch or state change, and both checkpoint and interrupt resume return `409 RUN_CANCELLED`. [`test_learn_stalled_checkpoint_resume_preserves_live_budget_and_milestone`](../backend/tests/test_learn_lifecycle_recovery.py) asserts a `failed` envelope retains live allowances and milestone, aborts the partial turn, and resumes from the stalled checkpoint with remaining budget and the same milestone.

### Tool rejection

1. **Guide:** Authority — resolve permissions and trusted Subject before dispatch; denied and cross-Subject calls make zero writes and return safe typed outcomes.
2. **Architecture:** Authority ownership and the unknown-tool / cross-subject / malformed-argument recovery rows in [runtime architecture](architecture/runtime.md).
3. **Implementation:** [`authorize_tool_dispatch` and the Learn tool wrapper](../backend/app/runtime/tool_outcomes.py) check pre-dispatch stop/deadline state, resolve the session Subject and single/plural reference ownership (`subtopic_id`, `subtopic_ids`, `session_ids`, `evidence_ids`, `outcome_ids`) before `execute`, reject denials and schema validation failures before tool-call reservation, re-raise graph interrupts, normalize error `ToolMessage`s, and redact secrets; [`learn_graph.py`](../backend/app/runtime/learn_graph.py) wires the wrapper into `ToolNode` and routes tools back to the model.
4. **Public test:** [`test_learn_denied_tool_and_cross_subject_write_make_zero_writes`](../backend/tests/test_learn_run_envelope_and_tool_outcomes.py) emits `delete_subject` and asserts ordered `tool:start`/`tool:end` events, `TOOL_NOT_ALLOWED` with `field: "tool"`, `side_effect: "none"`, `use_allowed_tool`, the model receiving an error `ToolMessage`, and unchanged table counts. It then emits `upsert_note` for another Subject's subtopic and asserts `OUT_OF_SCOPE` with `field: "subtopic_id"`, `side_effect: "none"`, `use_active_scope`, and unchanged table counts.
5. **Typed legal pre-dispatch recovery:** [`test_learn_plural_subject_references_are_rejected_centrally_with_zero_writes`](../backend/tests/test_learn_run_envelope_and_tool_outcomes.py) repeats `record_learning_record` once per cross-Subject plural field (`subtopic_ids`, `session_ids`, `evidence_ids`, `outcome_ids`) and asserts `OUT_OF_SCOPE` with the matching field, `side_effect: "none"`, and unchanged table counts. [`test_learn_safe_field_error_reaches_model_without_writes`](../backend/tests/test_learn_run_envelope_and_tool_outcomes.py) asserts safe `VALIDATION_ERROR` and `SUBTOPIC_NOT_FOUND` outcomes reach the model with zero writes; zero token/cost caps and stop guards before model/tool dispatch are linked in the Fault tests section.
