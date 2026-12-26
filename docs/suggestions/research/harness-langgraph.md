# LangGraph harness research: retries, visible failures, ToolNode, timeouts, checkpoints, interrupts, replay/recovery

**Baseline:** Core Study repo `8ce391d0` (backend lockfile last changed `ad67c19`), inspected read-only; no live DB or runtime data read; no repo edits.
**Runtime correction:** The isolated graph test below supersedes the original configuration-based estimate.

## 1. Version and compatibility verdict

Installed `.venv` matches `backend/uv.lock` exactly for the relevant stack:

| Package | Lockfile / installed | Relevance |
|---|---:|---|
| `langgraph` | `1.3.5` | Graph runtime, retries, timeouts, interrupts, checkpoints, streaming |
| `langgraph-prebuilt` | `1.2.0` | `ToolNode`, `tools_condition`, `InjectedState` |
| `langgraph-checkpoint` | `4.4.1` | Checkpoint interfaces / serialization |
| `langgraph-checkpoint-sqlite` | `3.2.0` | `AsyncSqliteSaver` in `backend/app/checkpointer.py` |
| `langchain-core` | `1.9.6` | Model/tool interfaces, callbacks |
| `openai` / `anthropic` | `3.74.1` / `2.24.0` | Provider SDK default retries/timeouts |
| `openai`/`anthropic` LangChain integration | `1.8.11` / `1.9.2` | Chat model wrappers |

Feature compatibility with official docs against `langgraph 1.3.5`:

- Per-node `timeout=`, `error_handler=`, `set_node_defaults()`, `RunControl` require `>=1.2`; **1.3.5 satisfies all**. Verified signatures/source locally.
- `interrupt(..., response_schema=...)` requires `>=1.2.12`; **1.3.5 supports it**.
- `version="v2"` stream output requires `>=1.1`; **supported**. Note the app mainly uses `graph.astream_events(..., version="v2")` (callback-event API), not `graph.stream(..., version="v2")`.
- `DeltaChannel` (checkpoint size optimization) is beta in current docs and not used here; no need to adopt.
- `AsyncSqliteSaver` supports async graph methods and `setup()`. Official docs position SQLite checkpointing as suitable for local workflows/experimentation, not a production-grade multi-process store.
- **No dependency upgrade is required** to use the recommendations below. Docs sometimes show newer “latest” pages, but the cited GitHub source is pinned to tag `1.3.5` (`prebuilt==1.2.0` shares that commit).

Primary sources:
- [Fault tolerance](https://docs.langchain.com/oss/python/langgraph/fault-tolerance)
- [Interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts)
- [Checkpointers](https://docs.langchain.com/oss/python/langgraph/checkpointers)
- [Persistence](https://docs.langchain.com/oss/python/langgraph/persistence)
- [Thinking in the Graph API](https://docs.langchain.com/oss/python/langgraph/thinking-in-graph-api)
- [Control flow and recursion limits](https://docs.langchain.com/oss/python/langgraph/graph-api-control-flow)
- [Streaming](https://docs.langchain.com/oss/python/langgraph/streaming)

---

## 2. Executive findings

1. **Study runtime does not configure LangGraph retries, timeouts, error handlers, durability, or recursion limits.** Search across `backend/app` found zero `RetryPolicy`, `TimeoutPolicy`, `error_handler`, `set_node_defaults`, `durability=`, `recursion_limit=`, or `RunControl` usage. Graph behavior relies on provider SDK defaults and LangGraph defaults.
2. **The existing “retry vs model-visible failure” boundary is implicit and incomplete.** Malformed tool arguments become model-visible `ToolMessage(status="error")`; most domain errors are JSON strings the model sees; unexpected tool exceptions bubble up and terminate the run; streaming/provider errors surface as SSE `error` and a stalled checkpoint.
3. **LangGraph `default_retry_on` is unsafe for the installed provider SDK exception classes** if used unmodified: OpenAI/Anthropic `AuthenticationError`, `BadRequestError`, `RateLimitError`, etc. do not inherit `httpx.HTTPStatusError` or excluded built-ins, so `default_retry_on` returns `True` for them. A custom `retry_on` is mandatory.
4. **Provider SDKs already retry by default** (`max_retries=2`, 600s default timeout for OpenAI/Anthropic in the installed SDKs) because `backend/app/runtime/model_factory.py` passes neither. Adding LangGraph node retries blindly can multiply attempts.
5. **Node-level retries on streaming model nodes can duplicate already-streamed tokens** in both SSE and persisted turn text because `streaming.py` accumulates every `on_chat_model_stream` delta across attempts with no attempt reset.
6. **`ToolNode` runs all tool calls in one node concurrently** (`asyncio.gather`) and checkpoints only at superstep boundaries. An interrupt in one tool aborts/replays the whole Tools node, so mutating sibling tools can duplicate side effects on resume.
7. **Several Study mutations are not replay-idempotent**: `record_assessment_evidence` generates a random `ev-...` ID, `create_flashcard` generates a random `card-...` ID, `commit_research_batch` increments revision on every replay, and onboarding’s atomic import errors if replayed after subject creation. Replay after a crash/cancel can duplicate or wedge.
8. **Recovery UI/API is partially strong but leaks edge cases:** detached in-process SSE replay, stalled-checkpoint banner, and `resume_checkpoint=True` sending `graph_input=None` all work. But normal sends are not blocked while a checkpoint is stalled (only pending interrupts are), resume lacks idempotency/interrupt-ID validation in chat, and `NodeTimeoutError` / `GraphRecursionError` are not mapped to useful error codes.

---

## 3. Failure taxonomy: retries vs model-visible failures

Official guidance maps failure types to mechanisms:

| Failure class | Owner | LangGraph mechanism | Should model see it? |
|---|---|---|---|
| Transient transport/5xx/timeout/rate limit | System | Bounded retry with backoff/jitter, or provider SDK retry | No; recover silently, then surface a clear terminal error |
| Invalid tool args / recoverable domain validation | LLM | Error `ToolMessage` or state field routed back to model | Yes; model can correct next step |
| Missing user decision/approval | Human | `interrupt()` + `Command(resume=...)` | No; pause graph |
| Exhausted recovery / compensation | Developer | `error_handler` after retries, or structured failure path | Usually no; terminal/recovery UX |
| Unexpected bug | Developer | Let exception bubble | No; fail loudly |

### 3.1 `RetryPolicy` facts relevant to 1.3.5

- `RetryPolicy` defaults: `max_attempts=3` (including first), `initial_interval=0.5s`, `backoff_factor=2.0`, `max_interval=128s`, `jitter=True`.
- Retries re-run the **entire node** from the start. Writes from a failed attempt are discarded; side effects inside the node/process are not rolled back — at-least-once semantics.
- `interrupt()` raises `GraphBubbleUp`, which bypasses both retry policies and error handlers.
- `NodeTimeoutError` intentionally does **not** inherit built-in `TimeoutError`, so it is retryable by default.
- `Runtime.execution_info.node_attempt` exposes the 1-indexed attempt if a fallback strategy is desired.
- `error_handler` runs only after retries are exhausted; one per node; handler failures bubble up.

Source: [Fault tolerance](https://docs.langchain.com/oss/python/langgraph/fault-tolerance), [`types.py` RetryPolicy/TimeoutPolicy](https://github.com/langchain-ai/langgraph/blob/1.3.5/libs/langgraph/langgraph/types.py#L497-L575), [`errors.py` NodeTimeoutError](https://github.com/langchain-ai/langgraph/blob/1.3.5/libs/langgraph/langgraph/errors.py#L232-L279).

### 3.2 Critical installed-version caveat: `default_retry_on`

Source: [`_retry.py`](https://github.com/langchain-ai/langgraph/blob/1.3.5/libs/langgraph/langgraph/_internal/_retry.py#L1-L33).

`default_retry_on` retries only 5xx for `httpx.HTTPStatusError` / `requests.HTTPError`, retries `ConnectionError`, and returns `False` for `ValueError`, `RuntimeError`, `OSError`, etc. Everything else falls through to `True`.

Verified in the installed environment:
- `openai.APIStatusError`, `AuthenticationError`, `BadRequestError`, `RateLimitError`, `APIConnectionError`, `APITimeoutError` are **not** subclasses of `httpx.HTTPStatusError` or the excluded built-ins.
- Same for the installed Anthropic SDK exceptions.
- Therefore `default_retry_on` returns **`True`** for provider 400/401/429 errors too if used as-is.

**Recommendation:** define an explicit `retry_on` that:
- retries: connection/timeout errors, HTTP 408/409/425/429, HTTP 5xx, and optionally provider-specific overloaded/transient codes;
- never retries: 400/401/403/404/422, invalid API key, context-length/validation errors, `GraphBubbleUp`, user cancellation;
- avoids retrying a node that performs non-idempotent side effects.

Example shape (not applied):

```python
def retryable(exc: BaseException) -> bool:
    if isinstance(exc, (GraphBubbleUp, asyncio.CancelledError, ValueError, TypeError)):
        return False
    status = getattr(exc, "status_code", None)
    if status in {408, 409, 425, 429} or (isinstance(status, int) and 500 <= status < 600):
        return True
    return isinstance(exc, (ConnectionError, TimeoutError)) or exc.__class__.__name__ in {
        "APIConnectionError", "APITimeoutError"
    }
```

### 3.3 Existing retry layers and timeout defaults

`backend/app/runtime/model_factory.py` passes no `timeout`, `request_timeout`, `stream_chunk_timeout`, or `max_retries` to `ChatOpenAI`, `ChatAnthropic`, or `ChatGoogleGenerativeAI`.

Installed behavior:
- OpenAI SDK: `DEFAULT_MAX_RETRIES=2`, `DEFAULT_TIMEOUT=600s` (connect 5s).
- Anthropic SDK: `DEFAULT_MAX_RETRIES=2`, `DEFAULT_TIMEOUT=600s` (connect 5s).
- LangChain OpenAI wrapper defaults `max_retries=2`; `ChatOpenAI` also exposes `stream_chunk_timeout` in the installed version, but Study does not set it.
- Result: one model call can already consume up to ~30 minutes of retries/timeouts, then the graph reports failure with no LangGraph retry. If a LangGraph `RetryPolicy(max_attempts=3)` is added on top, that can become 3 × 3 = 9 upstream attempts.

**Recommendation:** choose one retry owner per operation. For model calls, prefer explicit provider SDK settings (`timeout`, `max_retries`, optionally `stream_chunk_timeout`) for pre-stream/transient failures, or a LangGraph node retry with SDK retries reduced/disabled — not both uncoordinated.

### 3.4 Streaming + node retry duplication hazard

`backend/app/runtime/streaming.py` (`stream_graph_event_frames`, lines ~720+) listens to `on_chat_model_stream`, appends deltas into `content_parts` and yields `token` frames immediately. `_persist_aborted_turn` and normal final persistence both use those accumulated parts. If LangGraph retries a `model` node after partial tokens were emitted, the second attempt streams from the beginning and appends onto the first attempt’s text:
- client sees duplicated/stale partial text;
- persisted assistant turn contains duplicated text;
- tool calls from a failed attempt may already appear in `tool_calls_by_id`/tool activity.

**Recommendation:** do not add node-level `RetryPolicy` to streaming model nodes until the stream layer tracks attempts (`on_chat_model_start`/run_id) and can emit a reset/discard event and remove partial attempt content from SSE/persistence. Prefer SDK pre-stream retries, or a node-internal fallback before any streamed output. If using retries later, add a test where the first attempt errors mid-stream and assert output is not duplicated.

---

## 4. `ToolNode` error behavior and study tool mapping

Official/installed source behavior ([`tool_node.py`](https://github.com/langchain-ai/langgraph/blob/1.3.5/libs/prebuilt/langgraph/prebuilt/tool_node.py)):

- Default `handle_tool_errors=_default_handle_tool_errors`: catches **only** `ToolInvocationError` (bad/missing tool arguments, including unknown tool validation) and returns a `ToolMessage(status="error")` with the invocation error text. The model then runs again and can correct.
- Other exceptions from tool execution are re-raised (unless configured via `handle_tool_errors=True`, a type/tuple, string, or callable).
- `GraphBubbleUp` (from `interrupt()` in a tool) is **always re-raised** before error handling; invalid interrupt resume schema is also re-raised.
- All tool calls in one model message are executed concurrently with `asyncio.gather` and combined only after all finish; there is no checkpoint between tool calls in the same Tools node.
- `handle_tool_errors=False` disables handling so exceptions propagate.

Study runtime current state:
- `backend/app/runtime/study_tools.py`, `coach_graph.py`, and standard graphs use bare `ToolNode(tools)`, so only argument-validation errors are converted to error `ToolMessage`s.
- Most Study domain failures return JSON strings such as `{"status":"error","code":...,"field":...}` or `{"error":...}` instead of raising. The model sees the content, but `ToolNode` wraps it as a normal successful `ToolMessage`. `streaming.py` marks `tool:end` as `status="ok"` unless `ToolMessage.status == "error"` and only redacts tool output when status is error. Result: domain errors can appear as successful tool activity in UI/turn metadata and bypass that redaction path.
- Unexpected infra exceptions inside a tool (SQLite errors not caught, provider failures in sub-agent tools, etc.) bubble out, abort the node, produce SSE `error`/`done`, and leave a stalled checkpoint. No automatic retry and no model-visible `ToolMessage`.

**Recommendations:**
1. Define a deliberate tool error contract:
   - deterministic validation/domain errors → model-visible `ToolMessage(status="error")` with sanitized structured content;
   - transient infra errors that should be retried → retry inside a read-only tool or wrapper (per-call), not by replaying a whole mutating Tools node;
   - unexpected bugs → re-raise so they are visible in diagnostics.
2. Implement with `awrap_tool_call`/`wrap_tool_call` to normalize structured error JSON to error `ToolMessage` (and redact secrets), or typed domain exceptions + `handle_tool_errors=(...)`. Do not use `handle_tool_errors=True` globally unless hiding all bugs is intended.
3. Keep `interrupt()` unwrapped and uncaught; `GraphBubbleUp` must escape.
4. Avoid multiple mutating tool calls in one model message when any tool can interrupt or fail. Prefer one mutating call per Tools node, or move each mutating action into its own graph node.

---

## 5. Timeouts, recursion, and other limits

### 5.1 Node timeouts

Installed 1.3.5 supports `add_node(..., timeout=TimeoutPolicy(run_timeout=..., idle_timeout=...))` and `set_node_defaults(...)`.

Official facts ([Fault tolerance](https://docs.langchain.com/oss/python/langgraph/fault-tolerance)):
- `run_timeout` is a hard wall-clock cap per attempt.
- `idle_timeout` resets on observable progress (`refresh_on="auto"`: callback events, stream chunks, state writes, stream writer, child tasks, explicit `runtime.heartbeat()`); `refresh_on="heartbeat"` narrows to manual heartbeats.
- Async nodes only; sync nodes with timeout are rejected at compile time.
- Timeout cancels the attempt, clears writes from that attempt, raises `NodeTimeoutError`; retry policy sees it as retryable by default.
- Cancellation is cooperative via asyncio. Blocking sync work or executor threads may continue after cancellation.

Study gaps:
- No node timeout / idle timeout configured.
- `NodeTimeoutError` is not a subclass of built-in `TimeoutError` (intentional); `map_stream_error` only checks `TimeoutError`, generic timeout wording (“timed out”), provider class names, and httpx errors. Its message (“exceeded its idle/run timeout...”) will map to `STREAM_ERROR`, not a timeout-specific code.
- Study tools are synchronous SQLite functions invoked via ToolNode. A node timeout can stop awaiting a tool but cannot roll back or kill an already-running sync DB write in an executor thread.

### 5.2 Recursion / tool-loop limit

- With installed LangGraph 1.3.5, an isolated in-memory self-loop without an explicit limit ran **10,007** times before reporting `Recursion limit of 10007 reached without hitting a stop condition.` Both `DEFAULT_RECURSION_LIMIT` and `ensure_config()["recursion_limit"]` returned `25`; those values did not predict the observed graph behavior.
- The workbench does not set an explicit limit. `map_stream_error` maps `GraphRecursionError` to `STREAM_ERROR`, hiding the reason for termination.
- Official guidance: catch `GraphRecursionError`, or use `RemainingSteps`/conditional routing to finish gracefully, or cap tool rounds explicitly.

### 5.3 Checkpoint storage growth

- Every superstep writes a checkpoint; message lists accumulate full state in default LangGraph checkpoints. Docs warn checkpoints grow unboundedly and recommend pruning/retention. Study has no checkpoint pruning or retention job.
- `DeltaChannel` is available in 1.3.5 but beta; not necessary for local scale, but SQLite file growth should be monitored.

**Recommendations:**
- Configure explicit provider timeouts and lower SDK retries to coordinate with graph policy; set `stream_chunk_timeout` for OpenAI streaming if adopted.
- Add async `TimeoutPolicy(run_timeout=..., idle_timeout=...)` to `model` nodes and read-only tools nodes, with `idle_timeout` sized to token/tool progress. Be cautious adding timeout to mutating Tools nodes because sync SQLite writes are not cancellable.
- Update `map_stream_error` for `NodeTimeoutError` (distinct `TIMEOUT` or existing endpoint timeout code), `GraphRecursionError` (`GRAPH_LIMIT`/actionable message), and optionally `GraphDrained`.
- Cap tool rounds explicitly and use `RemainingSteps` to route to a graceful final response before the graph ceiling.
- Add checkpoint retention/compaction or monitor `checkpoints.db`.

---

## 6. Checkpoints, durability, interrupts, and replay/idempotency

### 6.1 How LangGraph 1.3.5 behaves

Official facts ([Checkpointers](https://docs.langchain.com/oss/python/langgraph/checkpointers), [Interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts), [Persistence](https://docs.langchain.com/oss/python/langgraph/persistence)):
- Checkpoints are written at **superstep boundaries**, not inside nodes or between tool calls in one ToolNode.
- A superstep is transactional for graph state: if any parallel branch fails, that superstep’s graph-state writes are discarded; successful writes from parallel nodes in a completed prior superstep are kept as pending writes and not rerun.
- `interrupt()` saves graph state and pauses; resume restarts the **entire interrupted node from the beginning**. Code before `interrupt()` runs again.
- `Command(resume=...)` supplies resume value(s); for multiple parallel interrupts, map `interrupt_id -> value`. Interrupt call order is index-based; don’t conditionally skip/reorder interrupts or wrap in bare try/except.
- Don’t put non-idempotent side effects before `interrupt()`; put them after or in a separate node, and re-read external state after a long pause.
- Default graph `durability` is `"async"` (persist asynchronously while next step executes). `"sync"` persists before continuing; `"exit"` only at end/error/interrupt. Verify default in [`pregel/main.py` L2751-L2752](https://github.com/langchain-ai/langgraph/blob/1.3.5/libs/langgraph/langgraph/pregel/main.py#L2751-L2752).
- Crash before first durable checkpoint is indistinguishable from never-accepted thread; docs recommend an external admission/outbox row if that distinction matters.
- `RunControl`/`GraphDrained` provide cooperative stop at superstep boundaries; current Study stop cancels the asyncio task immediately instead.

### 6.2 Study runtime checkpoint setup

- `backend/app/checkpointer.py`: one `AsyncSqliteSaver` on `backend/data/checkpoints.db`, separate from domain `backend/data/workbench.db`.
- Graphs compile with that shared saver (`backend/app/routers/common.py`); session/onboarding threads use stable `thread_id`. Draft/Edit builder turns use ephemeral `MemorySaver` and don’t persist like study sessions.
- No `durability=` is passed; graph runs use default `"async"`.
- Cross-database transaction between domain SQLite writes and checkpoint SQLite writes is impossible; crash between them creates replay ambiguity.

### 6.3 Concrete replay hazards in Study code

| Area | Code behavior | Replay/crash consequence |
|---|---|---|
| ToolNode batch with interrupt | `record_assessment` calls `interrupt()` inside a tool; ToolNode runs all calls in batch concurrently; resume replays entire Tools node | If model emitted another mutating call in same message (`create_flashcard`, `save_teaching_anchor`, `upsert_note`, `add_glossary_term`, etc.), it can execute twice. Even without interrupt, retry/cancel at node boundary replays completed-but-uncheckpointed side effects |
| Assessment approval | `propose_and_record_assessment` pre-inserts pending event idempotently via digest, then after interrupt calls `record_assessment_evidence` which creates random `ev-...` and commits (`evidence.py` ~980-1026), then resolves event | Normal append → resume is safe for pending event, but crash/replay after evidence commit before checkpoint can create duplicate evidence with a new random ID |
| Flashcards / anchors / notes | Tools generate random `card-...`, `anc-...`, `note-...`, etc. and plain `INSERT` | Replay of a Tools node or duplicate tool call creates duplicate entities; concurrent tools in one batch are especially exposed |
| Research review/commit | `research_graph.py` `review_and_commit_node` contains `interrupt()` then in same node calls `commit_research_batch`; that function increments `latest_revision` whenever an existing pack is found (`knowledge_packs.py` ~824-849) | Crash/retry after commit replays node and can bump revision again; node mixes interrupt and durable write |
| Onboarding review | `onboarding_graph.py` splits `review_draft` (interrupt only) from `process_review` (validate/import) — structurally better. `process_review` imports Subject atomically; replay after successful import but lost checkpoint sees “already exists” and returns to review with validation error | Avoids duplicate, but can wedge recovery with false “already exists” error unless replay detects this is the same completed operation |
| Coach board update | `update_recommendation_board` interrupts inside tool, then saves singleton board after resume | Saving same singleton values is likely replay-safe/upsert-like, but still at-least-once; crash after save replays tool |
| Learn/Revise pointer consumption | `call_model` calls `consume_verification_pointers(...)` after model response but before node returns/checkpoint (`learn_graph.py` ~231-248, `revise_graph.py` similar) | Crash after consumption + before checkpoint loses correction pointers when node reruns; model may re-answer without verification correction |
| Stage/custom events | Research/onboarding emit stage events before/after interrupts | Mostly UI duplication on replay; not data corruption, but run trace can show duplicate stage transitions |

**Core design rule:** durable state writes and checkpoints live in different SQLite DBs, so no transaction spans both. Make every domain mutation idempotent under replay using a key derived from durable graph state that survives crash/retry.

**Strongest available durable keys:**
- LangGraph checkpointed AI message tool call `id`, passed to tools via `InjectedToolCallId`/ToolRuntime (installed prebuilt supports tool call context; current Study tools do not inject it), or stable `(session_id, turn_id, tool_name, args digest)` keyed before external write.
- For node-level commits (research/onboarding/coach), a stable operation/run key from stream/turn ID or deterministic subject/review hash stored in checkpointed state before side effect.
- Add unique constraints/idempotent upserts keyed by that ID; return existing result on duplicate.

**Structural recommendations:**
1. Move every `interrupt()` into a node/tool with no durable side effect; commit in a separate node after resume, or use a pending/commit state machine.
2. Enforce at most one mutating tool per model message / Tools node (validate or prompt; split mutating tools into separate nodes).
3. Use deterministic IDs/upserts for all Study writes; assessment evidence keyed by pending event ID/call ID; research commit deduplicated by review ID/revision; onboarding replay recognizes already-created subject from same operation ID.
4. For commit/interrupt transitions, consider `durability="sync"` on graph execution (local SQLite cost acceptable) so a completed node’s checkpoint is committed before next step. It closes a window, not the cross-DB atomicity gap — idempotency still required.
5. Use `interrupt(..., response_schema=...)` for onboarding/research/coach/assessment payloads where schema is known; validate invalid resume input with clear errors/loop rather than ad hoc parsing.

---

## 7. Current interrupt/API implementation map

- **Learn / Revise / Interview / Visualize / Coach / standard chat graphs**: `StateGraph` with `model` -> conditional `tools` (`ToolNode`) -> `model`; interrupts in `record_assessment` tool (`study_tools.py` ~1113-1145 and helper ~122-280) and `update_recommendation_board` tool (`coach_graph.py` ~80-135). Checkpointer shared.
- **Research graph**: explicit interrupt node `review_and_commit` (`research_graph.py` ~630-790) which also commits after resume.
- **Onboarding graph**: `collect_brief` interrupt for missing brief fields and `review_draft` interrupt; `process_review` separate node handles validation/import (`onboarding_graph.py` ~246-760).
- **`/api/chat/resume`** (`routers/chat.py` ~445-516): checks pending interrupt exists, sends scalar `Command(resume=body.value)`; optional provider/model update via `Command(update=...)`; does **not** validate `interrupt_id` or `response_schema`.
- **`extract_pending_interrupt`** (`streaming.py` ~305-336): returns only first interrupt (`interrupt_id`, payload, thread_id). Multiple parallel interrupts would be truncated; scalar resume cannot map multiple IDs.
- **Onboarding resume** does check `interrupt_id` against pending (`routers/onboarding.py` ~183-189), a stronger pattern than chat.
- **Pause/resume gating**: `/api/chat/stream` blocks only when pending interrupt exists (`PENDING_INTERRUPT`), allowing no normal send during interrupt; status transitions active/paused handled by run registry; pending interrupt shown in `/turns`.

**Recommendations:**
- Enforce/verify one pending interrupt per Study thread, or accept `resume` map keyed by interrupt ID and validate IDs.
- Add `interrupt_id` to `ChatResumeRequest` and reject stale/id-mismatched resumes.
- Add schemas/validators for resume payloads (at least structured onboarding/research/coach decisions).
- Ensure future code never catches `GraphBubbleUp` around `interrupt()`; validate via tests.

---

## 8. Recovery, SSE streaming, and idempotency gaps

What works today:
- `SessionRunRegistry` (`backend/app/runtime/runs.py`) runs streams as detached asyncio tasks; SSE clients can disconnect and reconnect via `/api/sessions/{id}/run/stream`, replaying buffered in-memory events. Stop cancels the task; finally persists an aborted assistant turn.
- On LangGraph exception, `stream_graph_event_frames` catches it, maps error, persists aborted/partial assistant turn, emits `error` + `done`; graph checkpoint remains at last completed superstep with unfinished `next` nodes.
- `/api/sessions/{id}/turns` computes `stalled_at` when no active run, no pending interrupt, and `next` nonempty. Frontend shows recovery banner and calls `POST /api/chat/stream` with `resume_checkpoint: true` and a placeholder message; backend sets `graph_input=None` and does not persist placeholder user turn, letting LangGraph resume unfinished node(s).

Gaps/risks and recommendations:
1. **Normal send allowed while stalled checkpoint exists.** `/api/chat/stream` only checks `PENDING_INTERRUPT`, not `stalled_at`/unfinished `next`. A new message can start from saved thread state while unfinished work exists, potentially abandoning/reordering the stalled node and confusing recovery. Block normal sends when stalled (require explicit resume/discard), or auto-resume first.
2. **Failed turn + resumed turn duplication in history.** Error path persists an aborted assistant turn with error metadata; later resume streams and appends another assistant turn. History/UI may show both the failed placeholder and completed reply. Mark the aborted turn superseded/recovered or coalesce when resuming from checkpoint.
3. **Resume/send requests lack idempotency keys.** Duplicate resume after completion returns `409 NO_PENDING_INTERRUPT` (good that it doesn’t rerun), but a lost response/reconnect isn’t idempotently replayable; duplicate `resume_checkpoint` while no next returns 409. Add client request/idempotency key or documented reconcile-via-`/turns` behavior.
4. **In-memory SSE buffer only.** Detached run replay is lost on process restart; turns and checkpoints survive, but stage/tool partial stream history does not. If cross-restart stream replay matters, persist run events or explicitly rely on turn/checkpoint recovery.
5. **Immediate cancellation can leave unfinished side effects.** Stop cancels asyncio task mid-node; synchronous SQLite tool work may already have committed while node checkpoint is not written, guaranteeing replay on resume. Idempotency keys (above) are essential. `RunControl.request_drain()` is available in 1.3.5 for cooperative superstep-boundary stopping if changing stop semantics is acceptable.
6. **Error mapping gaps for new policies.** If adding timeout/retry/recursion handling, map `NodeTimeoutError`, `GraphRecursionError`, `GraphDrained` explicitly; avoid exposing raw provider/SQLite messages; always redact secrets.
7. **Process-crash before first checkpoint.** With async durability and/or crash before initial checkpoint, `invoke(None, config)` cannot recover; docs recommend external admission/outbox if “accepted but lost” must be distinguishable. Local workbench may accept this, but document/record run start in workbench DB if needed.

---

## 9. Prioritized recommendation plan

| Priority | Action | Scope | Why |
|---|---|---|---|
| **P0** | Make all mutating tools replay-idempotent using durable tool-call/operation IDs + DB uniqueness/upserts | `study_tools.py`, `coach_graph.py`, `evidence.py`, `knowledge_packs.py`, onboarding import path | Prevents duplicate evidence, flashcards, notes, anchors, revision bumps after resume/crash/cancel |
| **P0** | Separate interrupts from durable commits; at most one mutating tool call per Tools node/model message | `record_assessment`/ToolNode prompts, `research_graph.py` review/commit split | Stops ToolNode batch replay from rerunning sibling writes and enables clean recovery |
| **P1** | Replace implicit ToolNode error behavior with typed contract: model-visible sanitized error for domain/validation; bubble unexpected bugs; mark SSE error status correctly | ToolNode `handle_tool_errors`/`awrap_tool_call`; study tools; `streaming.py` status/redaction | Correct retry/model-recovery boundary and accurate UI/trace |
| **P1** | Configure timeouts + coordinated retry policy; custom `retry_on`; explicit provider SDK timeout/max_retries; never stack blindly; account for stream reset before model node retries | `model_factory.py`, graph builders, `streaming.py`, `errors.py` | Avoid silent 30-min hangs and 400/401 retry storms; prevent duplicated streamed text |
| **P1** | Harden recovery/API: block normal send while stalled; resume idempotency key + `interrupt_id`; reconcile failed/resumed turn; map timeout/recursion errors; cap tool rounds | `routers/chat.py`, `schemas.py`, `streaming.py`, graphs | Makes existing recovery banner reliable under retries/crashes/duplicate clicks |
| **P1** | Choose durability/retention policy: evaluate `durability="sync"` for commit paths, add checkpoint pruning/monitoring, document local SQLite limits | graph invocation config, `checkpointer.py`, maintenance | Reduces lost-checkpoint window and unbounded DB growth; still requires idempotency |
| **P2** | Add `response_schema` + validated resume payloads; support/map multiple parallel interrupts if ever introduced; evaluate `RunControl` graceful stop; persist run events if restart-safe SSE desired | interrupts, orchestration | Better UX/diagnostics; not required for current single-interrupt flows |

## 10. Verification tests to add (temporary SQLite + fake external model/HTTP/search only)

1. **ToolNode interrupt + sibling mutation replay:** model returns two tool calls (one `interrupt()` tool + one mutating tool); resume; assert mutation count is exactly one and no duplicate rows.
2. **Crash-after-commit replay:** simulate process failure/lost checkpoint after domain write before graph checkpoint; resume/replay node; assert assessment/research/onboarding writes idempotent.
3. **Mid-stream retry:** first model attempt emits partial tokens then raises a retryable error; after retry assert SSE/persisted content contains one copy (or attempt-reset behavior), not duplicates.
4. **Retry classification:** 401/400/context-length not retried; timeout/429/5xx retried with bound; `GraphBubbleUp`/cancellation bypasses retry; SDK attempt count does not multiply unexpectedly.
5. **Timeout/recursion error mapping:** `NodeTimeoutError` and `GraphRecursionError` yield actionable codes and leave recoverable state; no raw secret leak.
6. **Tool error contract:** invalid args and domain validation produce error `ToolMessage` visible to model with `status=error`; unexpected bug bubbles; redaction applies.
7. **Recovery API:** normal send while stalled is rejected (or auto-handled); duplicate/stale interrupt resume rejected via ID; duplicate resume_checkpoint doesn’t duplicate user/assistant turns; failed turn reconciled on resume; stop mid-tool + resume remains idempotent.

## 11. Source links (official docs + pinned 1.3.5 source)

Docs:
- https://docs.langchain.com/oss/python/langgraph/fault-tolerance
- https://docs.langchain.com/oss/python/langgraph/interrupts
- https://docs.langchain.com/oss/python/langgraph/checkpointers
- https://docs.langchain.com/oss/python/langgraph/persistence
- https://docs.langchain.com/oss/python/langgraph/thinking-in-graph-api
- https://docs.langchain.com/oss/python/langgraph/graph-api-control-flow
- https://docs.langchain.com/oss/python/langgraph/streaming

Pinned source (`langgraph 1.3.5` / `prebuilt==1.2.0` tag):
- ToolNode defaults/errors/parallel gather: https://github.com/langchain-ai/langgraph/blob/1.3.5/libs/prebuilt/langgraph/prebuilt/tool_node.py#L405-L415 , #L870-L903 , #L1030-L1064
- RetryPolicy / TimeoutPolicy / interrupt schema: https://github.com/langchain-ai/langgraph/blob/1.3.5/libs/langgraph/langgraph/types.py#L497-L575 , #L976-L1120
- default_retry_on: https://github.com/langchain-ai/langgraph/blob/1.3.5/libs/langgraph/langgraph/_internal/_retry.py#L1-L33
- NodeTimeoutError / GraphRecursionError: https://github.com/langchain-ai/langgraph/blob/1.3.5/libs/langgraph/langgraph/errors.py#L69-L80 , #L232-L279
- Default durability/recursion error: https://github.com/langchain-ai/langgraph/blob/1.3.5/libs/langgraph/langgraph/pregel/main.py#L2751-L2752 , #L3160-L3170
- AsyncSqliteSaver: https://github.com/langchain-ai/langgraph/blob/1.3.5/libs/checkpoint-sqlite/langgraph/checkpoint/sqlite/aio.py

Local grounding:
- Backend lock/venv: `backend/uv.lock` lines 617-680; installed `.venv` metadata.
- Streaming/error mapping: `backend/app/runtime/streaming.py` (`map_stream_error` ~348, `astream_events` ~720, pending interrupt ~1071, error handler ~1180).
- Chat API: `backend/app/routers/chat.py` (~193-233, ~450-472), `backend/app/routers/sessions.py` (~612-643).
- Runs/SSE replay: `backend/app/runtime/runs.py` (~100-470).
- Graphs/tools: `backend/app/runtime/{learn_graph,revise_graph,chat_graph,coach_graph,research_graph}.py`, `backend/app/features/subject_authoring/onboarding_graph.py`, `backend/app/runtime/study_tools.py`.
- Persistence writes: `backend/app/features/study_history/timeline.py`, `backend/app/domain/evidence.py`, `backend/app/domain/knowledge_packs.py`.
