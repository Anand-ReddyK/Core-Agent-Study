# Reliability Checklist

Use before shipping runtime, workflow, recovery, or agent-policy changes. Each item states whether it is available now or planned under a follow-up ticket; do not describe planned behavior as implemented. See the [runtime architecture](architecture/runtime.md) and [building agents guide](building-agents.md).

## Authority

- [ ] Resolve permissions and trusted session **Subject** before tool dispatch; unknown or forbidden tools return `TOOL_NOT_ALLOWED` with `side_effect: "none"` and zero writes. **Implemented (#119).**
- [ ] Reject another Subject's or another session's resource, and closed sessions, with typed `OUT_OF_SCOPE`/`SESSION_CLOSED`; missing subject returns `SUBJECT_NOT_FOUND`. **Implemented (#119).**
- [ ] Validation and tool errors return safe field-level messages to the model and SSE without leaking provider secrets into events, turns, or persisted Run Envelopes. **Implemented (#119).**
- [ ] Apply receipt and permission checks to every mutating study tool across workflows (notes, cards, glossary, artifacts, Learning Records, onboarding). **Planned (#146).**

## Budgets

- [ ] Persist objective, subject, workflow version, provider selection, remaining allowances, and last Verified Milestone on the Run Envelope before dispatch; keep legacy client fields readable. **Implemented (#119).**
- [ ] Enforce independent model-call, tool-call, token, estimated-cost, active-deadline, repair, and repeated-failure allowances; stop rather than loop forever. **Implemented for Learn (#120).**
- [ ] Check deadline, cancellation/stop state, and allowance before dispatch and after responses; count Active Run Time across resumes while excluding Learner Waits. **Implemented (#120).**
- [ ] Reserve nested calls against the same parent budget (Resource Agent model calls included) and replay a pending interrupted tool call by call ID plus argument digest without double-charging. **Implemented (#119, #120).**
- [ ] Never treat unknown provider cost as zero under a spending cap; use an explicit estimate and record unknown-cost calls. **Implemented (#120).**
- [ ] Keep explicit graph ceilings as backstops alongside the framework limit, not the only loop bound (LangGraph 1.3.5 self-loop probe reached 10,007 steps despite a core value of 25). **Implemented for Learn (#120).**
- [ ] Share workflow defaults and ceilings with other workflows. **Planned (#144, #146).**

## Replay

- [ ] An interrupt pause/resume keeps the same Run ID and updates the same Run Envelope; partial stopped turns persist with `aborted: true`. **Implemented (#119, #120).**
- [ ] Pending tool reservation replays safely by call ID plus argument digest; same call/arguments do not reserve twice. **Implemented (#120).**
- [ ] Commit domain mutations with an atomic operation receipt in the same workbench transaction; deduplicate replay and reject changed payloads/stale revisions. **Planned (#123).**
- [ ] Hold durable run ownership with stale-worker fencing; classify completed, waiting, safe-read, uncertain-mutation, cancelled, and expired runs before dispatch. **Planned (#124).**
- [ ] Reconnect streams by event cursor or authoritative snapshot without resending the prompt or replaying a turn. **Planned (#125).**

## Completion

- [ ] Accept completion only after the workflow completion check; a model's final text alone is never proof. **Implemented for Learn (#120).**
- [ ] Compare tool arguments plus verified results; a new response or repeated identical tool call/result is not progress; preserve the last Verified Milestone across stops and new Runs. **Implemented (#120).**
- [ ] Return specific defects for bounded repair; unresolved policy defects stop as `blocked`; premature completion never reports success or writes missing records. **Implemented (#120).**
- [ ] Separate waiting, partial, exhausted, blocked, failed, and cancelled; include remaining requirements and an explicit stop notice explaining saved work. **Implemented in Learn policy (#119, #120); full downstream summaries/UX are planned (#148).**

## Cancellation

- [ ] Preserve graph interrupts as `waiting` with the active clock paused; preserve cancellation and never convert a stop/exhaustion into success. **Implemented (#119, #120).**
- [ ] Stop cancels the active run and records `cancelled` with safe aborted partial-turn metadata. **In-process path implemented (#120); direct Learn cancellation regression and durable fencing are planned (#124).**
- [ ] A late or stale worker cannot commit a mutation or resume a cancelled/expired Run after Stop or restart. **Planned (#124).**
- [ ] Provider/node retries cannot duplicate already-streamed tokens or abandoned tool arguments; a failed attempt is fenced or replaced before streaming again. **Planned (#127, #128).**

## Documentation

- [ ] Run is distinguished from Session Turn; lifecycle statuses, envelope fields, budgets, and ceilings are documented with implemented/planned markers. **Implemented (#121) in [runtime architecture](architecture/runtime.md) and [GLOSSARY.md](../GLOSSARY.md).**
- [ ] The LangGraph trade-off is recorded in an ADR ([ADR 0006](adr/0006-keep-langgraph-with-shared-policy-boundaries.md)); AGENTS.md links concise mandatory rules to this checklist and the [building agents guide](building-agents.md). **Implemented (#121).**
- [ ] Recovery table and workflow examples identify implemented versus planned behavior and link the governing tests. **Implemented (#121) in [runtime architecture](architecture/runtime.md).**
- [ ] All added relative links resolve and external references are real. **Implemented (#121); verify links whenever docs change.**

## Fault tests

- [ ] Exercise public HTTP/SSE (or React where applicable) with real temporary SQLite domain and checkpoint stores; fake only external model, search, and HTTP boundaries. **Existing convention; applied in #119, #120.**
- [ ] Learn timeout, active-time wait exclusion, and deadline enforcement pass in [`test_learn_active_time_excludes_learner_wait_and_enforces_deadline`](../backend/tests/test_learn_run_budget_and_completion.py). **Implemented (#120).**
- [ ] Denied tool and cross-Subject write rejection pass with zero writes in [`test_learn_denied_tool_and_cross_subject_write_make_zero_writes`](../backend/tests/test_learn_run_envelope_and_tool_outcomes.py). **Implemented (#119).**
- [ ] Fault injection for provider errors, retries, partial streams, crash/receipt recovery, and reconnect gaps ships with deterministic regression cases. **Planned (#127, #128, #149, #150).**
- [ ] Repeated stochastic trials are separated from deterministic CI and mapped to documented scenarios. **Planned (#150).**

## Traces from guide to public tests

Run from `backend/`:

```bash
uv run --frozen --extra dev pytest -v \
  tests/test_learn_run_budget_and_completion.py::test_learn_active_time_excludes_learner_wait_and_enforces_deadline \
  tests/test_learn_run_envelope_and_tool_outcomes.py::test_learn_denied_tool_and_cross_subject_write_make_zero_writes
```

### Learn timeout

1. **Guide:** Budgets — enforce the active deadline across resumes, exclude learner waits, and preserve verified work.
2. **Architecture:** lifecycle pause/resume and deadline recovery row in [runtime architecture](architecture/runtime.md).
3. **Implementation:** active-time accounting in [`run_envelope.py`](../backend/app/runtime/run_envelope.py); pre-dispatch/post-response deadline and terminal status in [`run_budget.py`](../backend/app/runtime/run_budget.py); graph stop routing in [`learn_graph.py`](../backend/app/runtime/learn_graph.py); persisted `waiting`/terminal envelope in [`streaming.py`](../backend/app/runtime/streaming.py).
4. **Public test:** [`test_learn_active_time_excludes_learner_wait_and_enforces_deadline`](../backend/tests/test_learn_run_budget_and_completion.py) starts a Learn turn that interrupts for assessment confirmation (`waiting`, `active_since` is `None`), sleeps 0.4 s, resumes the same Run, and asserts active elapsed increases by less than the learner wait while remaining deadline equals `180 - active_elapsed`. It then sets a 0.05 s deadline on a waiting Run, resumes against a slow 0.15 s reply, and asserts `exhausted`/`deadline_seconds`, zero remaining deadline, a preserved Verified Milestone, and the explicit "Stopped this Learn run" notice.

### Tool rejection

1. **Guide:** Authority — resolve permissions and trusted Subject before dispatch; denied and cross-Subject calls make zero writes and return safe typed outcomes.
2. **Architecture:** Authority ownership and the unknown-tool / cross-subject recovery rows in [runtime architecture](architecture/runtime.md).
3. **Implementation:** [`authorize_tool_dispatch` and the Learn tool wrapper](../backend/app/runtime/tool_outcomes.py) resolve the session Subject, arguments, and subtopic ownership before `execute`, re-raise graph interrupts, normalize error `ToolMessage`s, and redact secrets; [`learn_graph.py`](../backend/app/runtime/learn_graph.py) wires the wrapper into `ToolNode` and routes tools back to the model.
4. **Public test:** [`test_learn_denied_tool_and_cross_subject_write_make_zero_writes`](../backend/tests/test_learn_run_envelope_and_tool_outcomes.py) emits `delete_subject` and asserts ordered `tool:start`/`tool:end` events, `TOOL_NOT_ALLOWED` with `field: "tool"`, `side_effect: "none"`, `use_allowed_tool`, the model receiving an error `ToolMessage`, and unchanged table counts. It then emits `upsert_note` for another Subject's subtopic and asserts `OUT_OF_SCOPE` with `field: "subtopic_id"`, `side_effect: "none"`, `use_active_scope`, and unchanged table counts.
