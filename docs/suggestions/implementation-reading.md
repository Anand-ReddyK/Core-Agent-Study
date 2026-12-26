# Implementation reading guide

The decimal specs define acceptance criteria. These examples explain design choices. Read the relevant entry before touching the shared runtime. Check framework APIs against the locked dependency versions.

## 10.1 — Who decides when to stop?

Read [Walking Labs’ maker/checker graph](https://github.com/walkinglabs/learn-harness-engineering/blob/main/docs/en/lectures/lecture-14-graph-engineering/code/maker_checker_graph.py). Follow its state, conditional routing and explicit attempt count. The model calls are stubs and the saver is in memory. Keep existing graph factories, subject-scoped state and durable checkpoints. A validator returns specific defects; the router checks the budget before another attempt. A learner wait consumes neither a retry nor active execution time.

## 10.2–10.3 — What can run twice?

Read [LangGraph interrupt rules](https://docs.langchain.com/oss/python/langgraph/interrupts), [fault tolerance](https://docs.langchain.com/oss/python/langgraph/fault-tolerance) and [SQLite atomic commit](https://www.sqlite.org/atomiccommit.html). Trace this failure before enabling retries:

1. The run durably identifies the intended action.
2. The workbench transaction commits the write and its receipt.
3. The process exits before the graph checkpoint advances.
4. The next execution sees the same logical action and returns the committed result. A different payload conflicts. An external effect with no reliable receipt requires reconciliation.

Replay the same sequence with a worker losing ownership during Stop. The old worker must not commit a late mutation. A model retry also has an observable effect once a token reaches the browser. Either replace an explicitly abandoned attempt or stop with a recoverable partial response.

## 10.4–10.5 — What survives reconnect?

Compare [Anthropic’s progress and handoff approach](https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents) with [SSE event IDs](https://html.spec.whatwg.org/multipage/server-sent-events.html). Keep the run cursor, domain revision and unresolved question ID distinct. A cursor tells the client which events it received; a revision protects a write; an interaction ID identifies the learner’s decision. On gaps, read authoritative state. Never resend the original prompt to rebuild a panel.

## 10.6–10.7 — What can the critic change?

Inspect Reliable Deep Research’s [evidence model](https://github.com/hilzlzl/reliable-deep-research/blob/4264a1e/src/open_deep_research/evidence.py), [audit](https://github.com/hilzlzl/reliable-deep-research/blob/4264a1e/src/open_deep_research/report_audit.py) and [review loop](https://github.com/hilzlzl/reliable-deep-research/blob/4264a1e/src/open_deep_research/report_review.py). Its useful pattern is a constrained choice: keep, modify, delete or search. Re-audit changed claims, detect oscillation and restore the last better draft if a repair regresses. Deleting all unsupported claims can still fail required coverage. In Builder, apply these checks to active recommendations only.

Compare [ALCE’s citation evaluation](https://github.com/princeton-nlp/ALCE/blob/246c476/eval.py) with the actual captured passage. Passing ID checks cannot resolve a contradiction. Keep semantic review selective and upstream. Learn and Revise use supplied context, acknowledge uncertainty and can request Resource Agent help.

## 10.8–10.9 — What proves recovery worked?

Borrow intermediate milestones from [ToolSandbox](https://aclanthology.org/2025.findings-naacl.65/) and final-state grading from [τ-bench](https://arxiv.org/abs/2406.12045). For an assessment replay, verify the actual sequence: diagnostic response leaves mastery unchanged, eligible answer records once, reconnect restores the visible receipt, challenge supersedes the evaluation without a second counted score. For a blocked operation inspect both the error and the absence of forbidden effects.
