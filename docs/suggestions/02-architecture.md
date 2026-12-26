# Shared execution architecture

Keep existing graphs, checkpoint storage, approval interrupts and transactional pack commits. Introduce shared policies at model, tool, validation and persistence boundaries. A single-pass summary can use the same safeguards without entering a planning loop.

| Owner | Responsibilities |
|---|---|
| LangGraph | Route nodes, checkpoint state, interrupt and resume, enforce configured timeouts and retry policies where supported. |
| Workbench runtime | Enforce subject isolation, permissions, budgets, recovery rules, operation identity and safe event delivery. |
| Agent workflow | Define required outcomes, permitted tools, progress signals, evidence rules and checks for completion. |
| Model | Propose actions, revise content and choose among allowed alternatives. |
| Learner | Resolve ambiguity and approve consequential changes when required. |

## One execution

1. Record objective, subject, selected provider/model, workflow policy and remaining budget.
2. Before each action check cancellation, time, permissions, arguments and available budget.
3. Execute and record the outcome. Compare it with the last verified milestone. Route failures through [recovery policies](03-recovery.md).
4. When the model proposes completion, run the workflow checks. Return specific defects for bounded correction.
5. If approval is required, pause on an exact revision. Revalidate before [committing](05-durability.md).
6. Report completed work, unresolved requirements and the next available action.

Distinguish waiting for approval or input from termination. Terminal outcomes include completed, partial, budget exhausted, blocked, failed and cancelled. A partial result must identify what was actually saved.

## Workflow checks

- **Learn, Revise, Coach and Interview:** verify requested actions against tool results; distinguish pending assessments from completed ones.
- **Research and Resource:** verify provenance and flag uncertain claim support. Reuse Resource grounding checks where applicable.
- **Builder and Onboarding:** validate structure, citations and revision freshness. Reuse Builder’s targeted feedback pattern.
- **Visual artifacts:** validate the artifact contract and preserve sandboxed rendering.

See [production examples](research/harness-production.md) and [LangGraph capabilities](research/harness-langgraph.md).
