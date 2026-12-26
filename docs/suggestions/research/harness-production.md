# Production Agent Harness Engineering — Primary-Source Notes

Scope: inspected official Anthropic/OpenAI docs, OpenAI Agents SDK and LangGraph source, and Core Study's local harness. Sources are linked inline and listed at the end. No repo edits.

## 0. Executive takeaways

- **The loop is dumb on purpose:** call model → if it emits tool calls, execute and append results → call model again. The harness owns termination, budgets, execution policy, persistence, and context curation; the model owns next-action choice.
- **Every loop needs explicit exit paths:** final text (no tool calls), handoff/final-output tool, guardrail tripwire, approval/interrupt pause, turn/step limit, token/cost/time budget, refusal, or error. Do not rely on "model will stop".
- **Recoverable tool errors belong in the tool result; fatal errors abort.** Detailed, actionable error text improves self-correction; raw exceptions/tracebacks leak internals and can poison traces. Anthropic explicitly recommends steering error text; OpenAI's default function-tool error is deliberately generic.
- **Guardrails are boundary-specific:** input, output, pre-tool, post-tool, and human approval are different controls. Parallel "optimistic" guardrails reduce latency but allow side effects/token spend before a tripwire; blocking guardrails prevent that at latency cost.
- **Budgets are multi-dimensional:** turns, graph super-steps, context tokens, per-request output tokens, loop token budgets, USD, wall-clock/tool timeout, and human wait time. Soft budgets guide behavior; hard caps enforce ceilings. Most systems overshoot slightly because enforcement happens after a response or step.
- **Human handoff is pause/resume, not a new turn.** Persist pending state (thread/checkpoint or serialized RunState); authenticate/authorize the reviewer; assume at-least-once effects and use idempotency keys/reconciliation for consequential actions.
- **Context is a finite attention budget.** Prefer smallest high-signal token set; use just-in-time retrieval, compaction, tool-result clearing, structured notes, and isolated subagents. Compaction vs reset is a continuity-vs-clean-slate trade.
- **Core Study already matches several production patterns** (LangGraph checkpointing, interrupts for assessment confirmation, structured JSON tool errors, SSE secret redaction, compaction budget, frozen prefix, per-subject isolation, sandboxed artifacts). **Biggest gaps:** no explicit per-run loop/recursion cap; default `ToolNode` does not catch runtime tool exceptions; interrupt replay can duplicate non-idempotent writes in the same tool batch; in-process run registry is not durable across restarts.

---

## 1. Control loop invariants

### Anthropic / Claude Agent SDK

Canonical loop (`Agent SDK` docs):
1. Receive prompt + system prompt + tool definitions + history.
2. Model emits text, tool calls, or both.
3. SDK executes tools; results feed back to model.
4. Repeat until model emits a response with no tool calls.
5. Return final `AssistantMessage` + `ResultMessage` (cost, usage, session, stop state).

For raw client-executed tools, loop on `stop_reason == "tool_use"`; exit on `end_turn`, `max_tokens`, `stop_sequence`, or `refusal`.

Invariants and details:
- A **turn** is one pass: model output + any tool calls/results. Complex tasks can chain dozens of tool calls across many turns.
- `max_turns` counts tool-bearing turns **plus one final text-only turn**. Example: with `max_turns=2`, a 3-tool-then-answer run stops before the edit step with subtype `error_max_turns` and no final response.
- Defaults: `max_turns` no limit, `max_budget_usd` no limit. Setting a budget is recommended for production open-ended tasks.
- **Budget headroom:** spend is compared to `maxBudgetUsd` after model responses arrive (cost comes from token usage). The response that reaches the cap still completes and counts; subagents still running can spend before stopping. Leave headroom.
- **Parallel execution:** read-only tools can run concurrently; mutating tools (Edit, Write, Bash) run sequentially by default; custom tools are sequential unless marked `readOnlyHint`.
- Final `ResultMessage` subtypes: `success`, `error_max_turns`, `error_max_budget_usd`, `error_during_execution`, `error_max_structured_output_retries`. `success` can still have `is_error: true` for a failed API request. Check subtype, `is_error`, and final `stop_reason`.

Tradeoff: SDK-managed loop hides orchestration and gives hooks/permissions/compaction; raw API loop is simpler to reason about but you reimplement budget, retries, persistence, and tool error handling.

Sources:
- https://code.claude.com/docs/en/agent-sdk/agent-loop
- https://www.anthropic.com/engineering/building-effective-agents
- https://www.anthropic.com/engineering/building-agents-with-the-claude-agent-sdk

### OpenAI Agents SDK (`Runner`)

Runner rule table:
- **Final answer** (text output of desired type, no tool calls) → output guardrails → return.
- **Handoff** → switch to receiving agent and run next model turn.
- **Tool calls** → execute (or pause for approval), append results, call model again.
- **Progress update with `end_turn=False`** → call model again (supports persistent reasoning).
- **Checkpoint** (e.g. reasoning deadline) → pause and return resumable state.
- **If another turn would exceed `max_turns`** → raise `MaxTurnsExceeded` unless handled.

Concrete defaults/code:
- `DEFAULT_MAX_TURNS = 10` in `run_config.py`; `max_turns=None` disables the limit. A turn is one AI invocation, including its tool calls (`run.py` docstring).
- Max-turn check happens before starting a turn; raises `MaxTurnsExceeded` with `run_data` containing `input`, `new_items` (tool calls/results included), raw responses. Docs warn: a tool may already have sent an email even if the agent never confirmed it. Inspect completed work before retrying.
- `error_handlers` keys: `max_turns`, `model_refusal`, `invalid_final_output`. They can return a controlled fallback instead of raising; `include_in_history=False` keeps fallback out of history.
- A single model turn can request several tools; those tools may finish even if the turn limit is hit.
- Streaming: consume stream to completion before treating a run as settled; `cancel(mode="after_turn")` can stop after current turn and resume from state.

Tradeoff: default 10-turn cap prevents runaway loops but can truncate legitimate long tool chains; raising/removing it shifts protection to custom budgets/timeouts.

Sources:
- https://openai.github.io/openai-agents-python/running_agents/
- https://github.com/openai/openai-agents-python/blob/main/src/agents/run_config.py#L48
- https://github.com/openai/openai-agents-python/blob/main/src/agents/run.py#L1816-L1840

### LangGraph (Core Study's runtime)

Loop shape: `StateGraph` nodes + conditional edges. Core Study pattern: `model → tools_condition → tools → model`, ending when model returns no tool calls. State messages accumulated with `add_messages`.

Invariants and details:
- Checkpoints are saved at **super-step boundaries**, not mid-node. After `interrupt()` or retry, the affected node runs again from the start of its function. Side effects before the pause run again.
- To avoid redo: isolate side effects in a `Task` (result stored, completed tasks replayed from stored result), a stateful subgraph (own checkpoints), or a separate graph node checkpoint boundary.
- `recursion_limit` caps super-steps per run and raises `GraphRecursionError`. Default is **10,007** in LangGraph 1.1.4+ (10,000 in 1.0.6–1.1.3). Override at top-level config (`recursion_limit`), not under `configurable`.
- `interrupt()` requires a checkpointer; resume with `Command(resume=...)`. If multiple interrupts exist in one node, resume values are matched by order.
- `ToolNode` executes tool calls from the last AI message via `asyncio.gather`; an interrupt in one tool raises `GraphBubbleUp` and causes node replay on resume. This is the replay/idempotency hazard.

Tradeoff: checkpoint-per-super-step gives durable pause/resume and time-travel, but nodes must be replay-safe; fine-grained checkpointing adds state overhead.

Sources:
- https://docs.langchain.com/oss/python/langgraph/graph-api
- https://docs.langchain.com/oss/python/langgraph/interrupts
- https://docs.langchain.com/oss/python/langgraph/checkpointers
- https://github.com/langchain-ai/langgraph/blob/main/libs/prebuilt/langgraph/prebuilt/tool_node.py

### Cross-harness invariant

The model should never see a dangling tool call without a result. If execution aborts, the harness must persist a coherent aborted state (e.g., Core Study stores partial tool statuses as `aborted`) or resume safely; otherwise subsequent model calls receive malformed history. OpenAI docs warn a cancelled run can leave a session missing a tool call/result pair.

---

## 2. Tool error feedback

| Harness | Default behavior | Model-recoverable pattern | Main risk |
|---|---|---|---|
| Claude Agent SDK / tools | Permission denial returns rejection text as tool result; model usually tries another approach or reports inability. Hook deny reason reaches model. | Actionable validation errors, pagination/truncation guidance, `additionalContext`, `updatedToolOutput`. | Hook fail-open default (unless `onFailure: "block"`); raw error/hook output may leak secrets if not curated. |
| OpenAI Agents SDK | `default_tool_error_function` returns fixed `"An error occurred while running the tool."`; exception not exposed. | `failure_error_function=...`, `tool_error_formatter` (`approval_rejected`, `tool_not_found`, `tool_exception`), timeout default `error_as_result`, per-call rejection message, tool guardrail `reject_content`. | Formatter output may enter model input/history/traces; custom errors must be application-approved. `None` handler re-raises. |
| LangGraph `ToolNode` | Default callable converts **tool invocation/validation errors** into a `ToolMessage(status="error")` with tool name, args, filtered validation details, and "Please fix the error and try again." Runtime execution exceptions re-raise. | `handle_tool_errors=True` (all exceptions), `str`, exception type/tuple, or callable returning safe text. | `True` uses `repr(e)` and can leak internals; `False` propagates. Default is fail-fast for backend bugs but recoverable for model bad args. |

Concrete examples:
- Anthropic tool-writing guidance: don't return opaque error codes/tracebacks; "prompt-engineer your error responses to clearly communicate specific and actionable improvements". Also steer truncation with instructions (e.g., use filters/pagination, smaller searches). Claude Code caps tool responses at **25,000 tokens** by default. `response_format: concise` vs `detailed` example cut a Slack tool response from 206 to 72 tokens (~⅓) while detailed returns IDs needed for follow-up calls.
- Claude Agent SDK hooks: `PreToolUse` deny with `permissionDecisionReason` surfaces to model (`"Writing to /etc is not allowed"`), while `systemMessage` is shown to user. `PostToolUse`/`PostToolUseFailure` can log; `PostToolUse` can replace output (`updatedToolOutput`) or add `additionalContext`. Hook crash on most events defaults to continue + warning; `onFailure="block"` blocks action. `PreToolUse` timeout blocks the tool call.
- OpenAI Agents SDK: `@function_tool(failure_error_function=None)` re-raises (e.g., `ModelBehaviorError` for bad JSON, `UserError` for code crash). Timeout on async function tool defaults to `timeout_behavior="error_as_result"` returning e.g. `"Tool 'slow_lookup' timed out after 2 seconds."`; `"raise_exception"` raises `ToolTimeoutError`. `tool_not_found_behavior` defaults `raise_error`; can set `return_error_to_model`. Approval rejection default text can be overridden per call with `rejection_message` or run-wide `tool_error_formatter`.
- DeepSeek/Core Study: `_tool_error()` emits JSON `{"status":"error","error":...,"code":...,"field":...}` to model without tracebacks. `LearningRecordError` rolls back DB transaction before returning the error, preserving atomicity.

Tradeoffs:
- **Generic errors** protect privacy and reduce prompt injection, but the model cannot fix bad parameters.
- **Detailed errors** fix recoverability, but leak schema/internal IDs and consume context; filter injected/system args (LangGraph does this for validation errors) and redact secrets.
- **Fail-fast runtime errors** surface bugs to operators; converting all exceptions to model feedback can let the model loop forever on a broken dependency. Use typed recoverable exceptions plus budgets.

Sources:
- https://www.anthropic.com/engineering/writing-tools-for-agents
- https://code.claude.com/docs/en/agent-sdk/permissions
- https://code.claude.com/docs/en/agent-sdk/hooks
- https://openai.github.io/openai-agents-python/tools/
- https://openai.github.io/openai-agents-python/guardrails/
- https://github.com/openai/openai-agents-python/blob/main/src/agents/tool.py#L2186-L2222
- https://github.com/openai/openai-agents-python/blob/main/src/agents/tool.py#L2536-L2553
- https://github.com/langchain-ai/langgraph/blob/main/libs/prebuilt/langgraph/prebuilt/tool_node.py#L405-L476

---

## 3. Guardrails and permissions

### Anthropic Claude Agent SDK

Permission evaluation order (each step can decide or pass on):
1. **Hooks** (`PreToolUse`) — can deny/pass; an `allow` does not skip deny/ask rules below.
2. **Deny rules** (`disallowed_tools`, settings) — always deny, even in `bypassPermissions` and even if hook allowed; `canUseTool` not called.
3. **Ask rules** — route to `canUseTool` even in `bypassPermissions`; interaction-requiring tools (e.g. `AskUserQuestion`) fall through.
4. **Permission mode** — `default`, `acceptEdits`, `plan`, `dontAsk`, `auto`, `bypassPermissions`.
5. **Allow rules** (`allowed_tools`, settings) — auto-approve; exceptions include network-path reads and recognized critical-path removals.
6. **`canUseTool` callback** — final runtime approval; in `dontAsk` skipped and denied.

Important subtleties/tradeoffs:
- Auto-approved tools never reach `canUseTool`; use a `PreToolUse` hook if you must inspect every call.
- `allowed_tools` does **not** constrain `bypassPermissions`; use `disallowed_tools` to block specific tools even in that mode.
- Plan mode holds for subagents: `acceptEdits` on a subagent does not bypass plan review of source edits.
- `bypassPermissions` is dangerous; docs reserve it for isolated CI/containers and recommend non-root.
- Multiple `PreToolUse` decisions: `deny` > `defer` > `ask` > `allow`. `defer` ends turn with `stop_reason: "tool_deferred"` for later resume.
- Hooks run in app process, not model context; use `PreCompact` to archive transcript before compaction.

### OpenAI Agents SDK + practical guide

- **Input guardrails**: on starting agent's initial input; can check new input before resume and destination input after handoff (opt-in `run_handoff_input_guardrails=True`).
- **Output guardrails**: run on candidate final output of each agent that produces an answer; tripwire rejects before delivery. They can run more than once with live input.
- **Tool guardrails**: wrap `FunctionTool` calls, input before execution/output after; can reject content, replace output, or tripwire. Hosted/built-in tools and handoffs don't use this pipeline.
- **Tripwire** raises typed exception and halts; session persistence differs: output tripwire persists completed tools while excluding rejected candidate output; terminal tool output rejected by output guardrail is replaced with `"Output withheld by an output guardrail."`.
- **Execution mode tradeoff:** input guardrails default `run_in_parallel=True` (fast, but model may spend tokens/execute tools before tripwire cancels); `run_in_parallel=False` blocks model start, preventing cost/side effects at latency cost. Streaming makes a parallel rejection arrive after some output may already have been shown.
- **Session warning:** if using sessions, initial user input may be saved even when an input guardrail rejects it; pre-check outside runner if rejected input must never enter history.
- Practical guide: layered guardrails (relevance/safety classifiers, PII filter, moderation, rules-based filters, output validation, tool risk ratings). Rate tools **low/medium/high** by read-only vs write, reversibility, permissions, financial impact; high-risk actions pause for checks or human.
- Human intervention triggers: **failure thresholds** (retry/action cap exceeded) and **high-risk actions** (irreversible/expensive); hand control back to user/human.

### Guardrail tradeoff summary

- **Parallel/optimistic** = lower latency, but cost/side effects may occur before stop. Use for cheap read-only or low-risk checks.
- **Blocking** = safe before side effect, but adds latency and can become availability bottleneck if classifier fails.
- **Deterministic allow/deny** = auditable, but brittle and bypassable by shell/indirect paths (Anthropic notes path deny for Edit doesn't stop a script writing there unless sandboxing is configured).
- **LLM classifier** = handles nuance, but is non-deterministic; keep deterministic hard denies for critical paths and use fail-closed where guard failure is unacceptable.

Sources:
- https://code.claude.com/docs/en/agent-sdk/permissions
- https://code.claude.com/docs/en/agent-sdk/hooks
- https://openai.github.io/openai-agents-python/guardrails/
- https://openai.github.io/openai-agents-python/human_in_the_loop/
- https://cdn.openai.com/business-guides-and-resources/a-practical-guide-to-building-agents.pdf

---

## 4. Budgets and stop conditions

| Budget/stop | Anthropic | OpenAI Agents SDK | LangGraph |
|---|---|---|---|
| Turns | `max_turns`; includes final text-only turn; default none; `error_max_turns` | `max_turns` default **10**; `MaxTurnsExceeded` + optional error handler; `None` disables | Node/super-step `recursion_limit` default **10,007** (1.1.4+); `GraphRecursionError` |
| Loop tokens | API `task_budget` advisory (beta): total tokens across agentic loop incl. thinking/tool calls/results/output; min **20,000**; server countdown visible only to model; optional `remaining` carried across client compaction; not a hard cap | `ModelSettings.timeout` per model call; no built-in total SDK token/loop budget documented; `Usage` aggregates requests/input/output/total and per-request entries | Implement via node counters/state or config |
| Per-request output | `max_tokens` hard cap on each request; `stop_reason: "max_tokens"`; does not bound whole loop; effort is soft reasoning-depth guidance | Model settings max output tokens; incomplete/malformed response errors | Model-level settings |
| Money | `max_budget_usd`; checked after response; may overshoot by one response + running subagents; subagent spend counts | Application-level via usage/hooks; server-side session `spend_control` (if used) is best-effort and can exceed | Application-level |
| Tool time | Tool timeout/hook timeout; `PreToolUse` timeout blocks call | Per-tool `timeout` (async function tools); default `error_as_result`; `"raise_exception"` aborts; model-call timeout separate from full run | Tool wrappers/timeouts in tool code |
| Wall clock/human | Hooks defaults (600s most events; 30s prompt/model switch; 10s display; 1.5s SessionEnd); `AskUserQuestion` blocks loop | Approval can wait indefinitely; docs show timer/scheduled-wait pattern; input queue capped 64 messages / 64 KiB | Interrupt can wait indefinitely with checkpointer; external job owns timeout |
| Guardrails/refusal | Permission denial as tool result; stop reasons `refusal`, `max_tokens` | Tripwire exceptions; model refusal; error handlers | Custom node routing; HITL reject |

Concrete notes/tradeoffs:
- **Anthropic task budgets are advisory.** Claude may exceed if in the middle of a disruptive action. Too-small budget can cause refusal-like behavior or aggressive scope-down (example in docs: 20k budget for multihour coding task). Size at 99th percentile measured spend; combine soft `task_budget` with hard per-request `max_tokens`. Changing budget invalidates prompt-cache prefix if countdown is part of prompt.
- **Anthropic `max_budget_usd` is post-hoc.** Not a pre-call reservation, so cost can exceed cap slightly. Good for stopping runaway spend, not exact billing.
- **OpenAI `max_turns` is a turn cap, not a dollar cap.** `Usage` tracks tokens (including retries/failed incomplete responses in recent versions) and per-request entries; enforce cost ceilings via hooks or a gateway if budget is strict. `ModelSettings.timeout` bounds each attempt, not the full run.
- **OpenAI input queue limits:** live steering queue holds up to 64 pending messages and 64 KiB UTF-8; `RunState` does not persist queued messages—save them separately in your app.
- **LangGraph `recursion_limit` is a safety net, not a product budget.** 10k super-steps is far above normal chat UX; set explicit lower limits per graph/task. Steps differ from model turns (one turn with tool loop can use multiple super-steps).

Sources:
- https://platform.claude.com/docs/en/build-with-claude/task-budgets
- https://code.claude.com/docs/en/agent-sdk/agent-loop
- https://openai.github.io/openai-agents-python/running_agents/
- https://openai.github.io/openai-agents-python/tools/
- https://openai.github.io/openai-agents-python/usage/
- https://docs.langchain.com/oss/python/langgraph/graph-api

---

## 5. Human handoff and durable resumption

### Anthropic
- `AskUserQuestion` is a model-callable tool; SDK displays question and blocks loop until user answers. `canUseTool` handles runtime approval; denied calls return rejection message to model.
- Hooks support human approval for sensitive actions, `PreToolUse` `ask`/`defer`, and `PermissionRequest`.
- Sessions persist conversation and can continue/resume/fork; resume recovers from `error_max_turns` / `error_max_budget_usd` with higher limits. Fork branches history, not filesystem.
- Streaming sessions can change permission mode mid-session (e.g., restrictive → `acceptEdits` as trust builds); dynamic controls update future calls only.

### OpenAI Agents SDK
- Tool declares `needs_approval=True` or async callable receiving context, parsed params, call ID. Callable fails closed when args are missing/empty/whitespace/malformed/non-object/NaN/Infinity → manual approval required.
- Approval flow: runner checks rule → stored decision per call ID or sticky `always_approve/reject` → if no decision, pause at end of turn and return `result.interruptions` with `agent.name`, `tool_name`, `arguments` → `result.to_state()`, `state.approve/reject(...)`, resume original top-level agent with `Runner.run(agent, state)` (including nested `Agent.as_tool()` and handoff approvals).
- Sticky approval scope warning: shell/apply_patch sticky decisions match tool type/name, not agent/executor; `always_approve` can apply after handoff to another agent's tool with different permissions. Use per-call decisions unless safe.
- `RunState` is durable but **untrusted input on deserialization**. Keep full snapshot on server; authenticate reviewer, authorize action on stored run, validate pending IDs against server snapshot, atomically claim/consume each request; don't accept client-supplied calls/args/state. Tool names/args are untrusted display content—escape.
- Crash/retry: approval permits execution, not exactly-once. Use stable idempotency keys passed to destination with atomic dedupe; otherwise reconcile authoritatively before retry. If outcome unknown, record unknown and avoid automatic replay.
- Long waits: version pending tasks by agent/SDK version; schema changes can break old workers; rolling upgrades must update readers before writers.
- Practical guide: escalate on repeated failure thresholds or high-risk/irreversible/high-stakes actions; human review for early deployment discovery.

### LangGraph
- `interrupt(payload)` saves state via checkpointer and raises `GraphInterrupt`; client resumes with `Command(resume=value)`. Graph resumes from start of interrupted node, re-executing logic. Use `Task`/subgraph/graph node to avoid redoing side effects.
- LangChain `HumanInTheLoopMiddleware`/Deep Agents `interrupt_on`: batched default (one pause per model turn covering all calls) or per-call; decisions `approve`, `edit`, `reject` with feedback, `respond`. `reject` feedback can go back to model to replan.
- Checkpointer required for HITL; enables inspect/interrupt/resume across processes if backing store shared (SQLite/Postgres/Redis etc.).

### Core Study relation
- Uses `AsyncSqliteSaver` checkpointer on a dedicated checkpoints DB, thread-scoped config `{"configurable": {"thread_id": ...}}`.
- Scored assessment goes through `record_assessment` tool → creates pending `session_events` row → `interrupt(payload)` → `/api/chat/resume` sends `Command(resume=body.value)`.
- Concurrency guard: new message while pending interrupt returns `409 PENDING_INTERRUPT`; resume without pending returns `409 NO_PENDING_INTERRUPT`.
- Replay safety example: `propose_assessment_event` computes digest + `dedupe_key` and reuses pending row ("idempotent across interrupt resume replay"); `resolve_assessment_event` marks approved/adjusted/skipped.
- Gap: a model turn can call multiple tools in one `ToolNode` batch. If one is interrupt-gated (`record_assessment`) and another already wrote (e.g., `add_glossary_term`, `upsert_note`, `create_flashcard`, `record_learning_record`), resume re-executes the whole tool node and earlier writes can duplicate. Mitigation: separate graph node for interrupt-gated tools, execute read/write tools in isolated super-steps, or add `tool_call_id`/dedupe-key idempotency to every mutating tool.

Sources:
- https://code.claude.com/docs/en/agent-sdk/sessions
- https://code.claude.com/docs/en/agent-sdk/user-input
- https://openai.github.io/openai-agents-python/human_in_the_loop/
- https://docs.langchain.com/oss/python/langgraph/interrupts
- https://docs.langchain.com/oss/python/langgraph/graph-api
- https://docs.langchain.com/oss/python/concepts/human-in-the-loop
- Local: `backend/app/checkpointer.py`, `backend/app/runtime/study_tools.py`, `backend/app/features/study_history/timeline.py`, `backend/app/routers/chat.py`

---

## 6. Context practices

### Anthropic engineering
- **Attention budget / context rot:** recall degrades as tokens increase; aim for smallest high-signal token set. System prompt at "right altitude": concrete enough to guide, flexible enough not to be brittle; XML/Markdown sections for background/instructions/tool guidance/output.
- **Tools as context contract:** minimal, non-overlapping, namespaced tools; return meaningful context not low-level IDs unless needed; use `response_format` concise/detailed; paginate/filter/truncate with sensible defaults and instructions.
- **Just-in-time retrieval:** keep lightweight identifiers (paths, queries, links) and load via tools; hybrid strategy (e.g., CLAUDE.md upfront + glob/grep on demand). Tradeoff: runtime exploration slower than precomputed retrieval, requires good tool heuristics.
- **Long-horizon techniques:**
  - *Compaction:* summarize near limit, preserve architectural decisions/unresolved bugs/implementation details, discard redundant tool outputs; Claude Code keeps 5 most recently accessed files. Tune prompt on complex traces: maximize recall first, then precision. Risk: losing subtle context whose value appears later.
  - *Tool-result clearing:* clear oldest tool results in place with placeholder; keep tool calls; Claude API context editing default trigger 100k input tokens, keep 3 tool uses, optional `clear_at_least`, `exclude_tools`, `clear_tool_inputs`. Cheapest edit (no inference); invalidates prompt cache when content cleared.
  - *Structured notes:* agent writes `NOTES.md`/to-do list; survives context resets; demonstrated in Pokémon play across steps and multi-hour runs.
  - *Subagents:* clean separate context windows; return condensed summaries (~1,000–2,000 tokens) rather than full exploration. Multi-agent research reported 90.2% improvement on internal research eval for breadth-first queries, but multi-agent uses ~15× chat tokens vs ~4× for single agents.
  - *Context reset:* clear context entirely + structured handoff artifact; addresses "context anxiety" where model wraps up prematurely as it nears perceived limit. Compaction preserves continuity but not clean slate; reset gives clean slate at cost of handoff/orchestration overhead. Anthropic later dropped resets when Opus 4.5 no longer showed that anxiety and relied on auto-compaction.
- **Multi-agent effort budgeting:** explicit prompt heuristics—simple fact-finding 1 agent, 3–10 tool calls; comparisons 2–4 subagents, 10–15 calls each; complex >10 subagents. Parallel 3–5 subagents and 3+ tools can cut research time up to 90%.
- **Production reliability:** agents stateful; errors compound; resume from checkpoint rather than restart; let model know tool is failing so it can adapt; combine with deterministic retries/checkpoints; full tracing; rainbow deployments for stateful runs.

### OpenAI Agents SDK
- Conversation history options: manual `to_input_list()`, local `Session` (`SQLiteSession`, Redis, SQLAlchemy, etc.), server-managed `conversation_id` or `previous_response_id` (mutually exclusive with local session). Sessions auto-retrieve history, auto-save new items, isolate by session ID.
- `session_input_callback` merges history + new input; `SessionSettings(limit=N)` retrieves last N items. Warning: an item limit can split a turn and orphan a function call from its reasoning/output; provide `keep_complete_turns` or other boundary-preserving trimming.
- `call_model_input_filter` runs right before model call on a copy; useful for redaction/trimming/injecting guidance. Warning: slicing can keep tool output while dropping tool call; preserve call/output pairs and required reasoning items. With server-managed history, filter sees only the next-turn delta and only returned items are marked sent.
- `OpenAIResponsesCompactionSession`: auto-compaction after each turn based on threshold; waits for compaction before run returns/stream closes (can block streaming); serializes `add_items`/`pop_item`/`clear_session`; restores old history on failure if possible; skips stale compaction if another run changed history; can disable auto (`should_trigger_compaction=lambda _: False`) and run compaction during idle/between turns for latency.
- Tracing/sensitive data: input/output guardrail/tool error messages can enter model input, history, traces. Usage aggregated per run with per-request breakdown for cost/context management.
- Context management docs separate local application context (`RunContextWrapper.context`, not sent to model) from LLM context (instructions, input items, tool calls, retrieval). Don't put secrets in serialized RunState context.

### Core Study relation
- `context_compaction.py`: model-input compaction only; never rewrites stored transcript. Defaults: trigger 150k input tokens, reserve 2048 output tokens, keep recent 3 turns, summary max 1024 tokens; effective budget clamps to provider `max_input_tokens` and `context_window - reserve`; estimates tokens as `(chars+3)//4`; uses `max(estimated_tokens, last_reported_input_tokens)`; keeps leading system messages, summary, recent conversation, transient verification tail; fallback deterministic summary retained older turns; failed compaction model call falls back rather than abort.
- Frozen session prefix: builds Learn/Revise leading system prompt once and reuses exact bytes on every call; dynamic corrections/tool calls/progress/compacted summaries stay after it, preserving cache prefix.
- Side Questions: same tutor context/tools, marked as detour; raw question stored, model-facing wrapped content; group title fallback deterministic.
- Deterministic Topic Context by `subtopic_id` + prerequisites, no vector retrieval; bounded Resource Agent request (not session transcript), response budget default 5000 chars, max 16000, depth budgets 2000/5000/10000, 30s timeout, max 24 excerpts / 3 per type / 700 chars each, allowed local roots only, sandboxed iframe Visual Artifacts.
- Potential gaps: char/4 estimate can undercount JSON/LaTeX/non-ASCII; verify with provider usage/token counting after compaction. No tool-result clearing strategy yet; compaction summarizes old messages in model input while full transcript remains stored—good for history/audit, but summary fidelity matters. Stale frozen prefix identity is checked; make sure dynamic edits/mission changes invalidate when intended.

Sources:
- https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents
- https://www.anthropic.com/engineering/writing-tools-for-agents
- https://www.anthropic.com/engineering/multi-agent-research-system
- https://www.anthropic.com/engineering/harness-design-long-running-apps
- https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents
- https://platform.claude.com/docs/en/build-with-claude/context-editing
- https://platform.claude.com/docs/en/build-with-claude/task-budgets
- https://openai.github.io/openai-agents-python/sessions/
- https://openai.github.io/openai-agents-python/context/
- https://openai.github.io/openai-agents-python/usage/
- Local: `backend/app/runtime/context_compaction.py`, `backend/app/policy.py`, `backend/app/runtime/session_prefix.py`, `backend/app/runtime/resource_agent.py`, `docs/adr/0002-deterministic-topic-context-over-vector-rag.md`, `docs/adr/0003-sandboxed-self-contained-visual-artifacts.md`

---

## 7. Core Study harness assessment

| Area | Core Study today | Alignment | Recommended change |
|---|---|---|---|
| Loop invariant | `StateGraph` model↔tools with `tools_condition`; tool/chain events normalized to SSE; final/interrupt/error/done events | Matches standard loop; explicit `done` frame on all paths | Add explicit per-graph step budget; never let model loop unbounded |
| Step/turn cap | No `recursion_limit`/`max_turns` found in backend graph invocations | **Gap:** relies on LangGraph default 10,007 super-steps | Set `recursion_limit` in `config` passed to `astream_events` (e.g. mode-specific), map `GraphRecursionError` to controlled `error` frame + persisted aborted turn; test with fake looping model |
| Tool errors | Default `ToolNode` (recovers invalid args, re-raises runtime exceptions); study tools return structured JSON errors; SSE maps `on_tool_end`/`on_tool_error` and redacts secrets; `map_stream_error` maps auth/rate-limit/network to actionable codes | Good model-facing validation; raw runtime failures abort turn | Add typed safe error handler for expected tool failures; keep fatal DB/contract errors fatal; consider custom `handle_tool_errors` callable to avoid exception repr leakage |
| Guardrails | Knowledge Pack readiness gate before Learn; per-subject SQL filters/scoping; local resource roots; model-facing write policy; assessment confirm interrupt; sandboxed artifacts | Strong domain guardrails + subject isolation; lacks generic per-tool risk tier/permission callback | Keep hard gates deterministic; add risk tiers/approval for irreversible subject-wide mutations if introduced; test cross-subject access attempts |
| HITL / resume | `interrupt()` for assessment; pending event digest dedupe; `/resume` with `Command(resume=...)`; 409 on pending/new message; checkpointer separate DB | Strong; matches LangGraph HITL | Isolate interrupt-gated tools into own super-step or make all mutating tools idempotent per `tool_call_id`; add process-restart integration test |
| Stop/cancel | `SessionRunRegistry` in-process; 409 `RUN_ALREADY_ACTIVE`; stop cancels task with timeout; `asyncio.shield` persists aborted partial turn; session moved to paused on cancel/error/interrupt; `aborted` suppresses study-time credit | Good client-disconnect independence + accounting | In-process registry not durable across workers/restarts; persist run metadata/event tail if multi-worker or restart-resume needed; verify external side-effect idempotency |
| Context budget | Multi-threshold compaction with summary persistence, transcript unchanged, fallback summary, model limits detection, frozen prefix, side-question handling | Production-minded; better than many SDK defaults | Reconcile estimated vs provider-reported tokens after compaction; add tests for tool-schema-heavy contexts and non-ASCII/LaTeX; consider tool-result clearing for long tool-heavy turns |
| Budgets | Compaction budget; study-time `max_credited_interval_seconds=300`; Resource Agent char/time/excerpt caps; response word policy | Strong non-LLM budget coverage | Add per-turn token/cost telemetry threshold warnings (already aggregate usage) and optional hard per-turn budget cap if provider allows |
| Context discipline | Deterministic Topic Context; frozen prefix; no vector retrieval; side questions not separate agents | Coherent with Anthropic "just-in-time + curated context"; domain continuity exact | Keep deterministic; document why no embeddings; watch prefix drift on mission/pack edits |

Highest-value follow-ups (in order):
1. **Bound the loop.** Add explicit `recursion_limit`/tool-loop cap and handle `GraphRecursionError` as a first-class SSE error, not generic stream failure.
2. **Make tool-node replay safe.** Separate interrupt-gated tool calls from mutating tool calls, or add idempotency keys/dedupe to every write path.
3. **Standardize recoverable tool errors.** Custom `ToolNode` handler + structured error schema with actionable remediation, secret redaction, and tests for invalid args vs backend failure.
4. **Harden run durability.** Decide whether in-process `SessionRunRegistry` is acceptable; if not, persist run status/events and checkpoint ownership.

---

## 8. Source index

Anthropic:
- Building effective agents — https://www.anthropic.com/engineering/building-effective-agents
- Effective context engineering for AI agents — https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents
- Writing effective tools for agents — https://www.anthropic.com/engineering/writing-tools-for-agents
- Building agents with the Claude Agent SDK — https://www.anthropic.com/engineering/building-agents-with-the-claude-agent-sdk
- Agent loop (Claude Agent SDK) — https://code.claude.com/docs/en/agent-sdk/agent-loop
- Permissions — https://code.claude.com/docs/en/agent-sdk/permissions
- Hooks — https://code.claude.com/docs/en/agent-sdk/hooks
- Sessions — https://code.claude.com/docs/en/agent-sdk/sessions
- Multi-agent research system — https://www.anthropic.com/engineering/multi-agent-research-system
- Effective harnesses for long-running agents — https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents
- Harness design for long-running application development — https://www.anthropic.com/engineering/harness-design-long-running-apps
- Task budgets — https://platform.claude.com/docs/en/build-with-claude/task-budgets
- Context editing — https://platform.claude.com/docs/en/build-with-claude/context-editing

OpenAI:
- Agents SDK: Running agents — https://openai.github.io/openai-agents-python/running_agents/
- Agents SDK: Guardrails — https://openai.github.io/openai-agents-python/guardrails/
- Agents SDK: Human-in-the-loop — https://openai.github.io/openai-agents-python/human_in_the_loop/
- Agents SDK: Tools — https://openai.github.io/openai-agents-python/tools/
- Agents SDK: Sessions — https://openai.github.io/openai-agents-python/sessions/
- Agents SDK: Context management — https://openai.github.io/openai-agents-python/context/
- Agents SDK: Usage — https://openai.github.io/openai-agents-python/usage/
- Practical guide to building agents (PDF) — https://cdn.openai.com/business-guides-and-resources/a-practical-guide-to-building-agents.pdf
- SDK source: `run_config.py` — https://github.com/openai/openai-agents-python/blob/main/src/agents/run_config.py
- SDK source: `run.py` — https://github.com/openai/openai-agents-python/blob/main/src/agents/run.py
- SDK source: `tool.py` — https://github.com/openai/openai-agents-python/blob/main/src/agents/tool.py
- SDK source: `guardrail.py` — https://github.com/openai/openai-agents-python/blob/main/src/agents/guardrail.py

LangGraph:
- Graph API (recursion limit, durability, re-execution) — https://docs.langchain.com/oss/python/langgraph/graph-api
- Interrupts — https://docs.langchain.com/oss/python/langgraph/interrupts
- Checkpointers — https://docs.langchain.com/oss/python/langgraph/checkpointers
- Human-in-the-loop overview — https://docs.langchain.com/oss/python/concepts/human-in-the-loop
- ToolNode source — https://github.com/langchain-ai/langgraph/blob/main/libs/prebuilt/langgraph/prebuilt/tool_node.py

Core Study (local, read-only inspection):
- `backend/app/runtime/chat_graph.py`, `backend/app/runtime/learn_graph.py`
- `backend/app/runtime/streaming.py`, `backend/app/runtime/runs.py`
- `backend/app/runtime/context_compaction.py`, `backend/app/policy.py`, `backend/app/runtime/session_prefix.py`
- `backend/app/runtime/study_tools.py`, `backend/app/features/study_history/timeline.py`
- `backend/app/routers/chat.py`, `backend/app/checkpointer.py`
- `backend/app/runtime/resource_agent.py`, `backend/app/domain/artifact_sandbox.py`
- `docs/adr/0001`–`0005`
