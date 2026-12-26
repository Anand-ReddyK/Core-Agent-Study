# Keep LangGraph as the Only Graph Scheduler with Shared Policy Boundaries

Core Study keeps its existing LangGraph state graphs, checkpoint store, interrupts, and conditional edges instead of introducing a second scheduler or replacing LangGraph with a custom agent loop. Scope authorization, budget reservation, typed tool outcomes, progress rules, and completion checks live as shared policy functions at existing model, tool, and streaming invocation boundaries so every workflow can enforce the same contracts without adding a planner or scheduler inside the graph.

## Considered Options

- **Replace LangGraph with a custom scheduler or run loop**: Rejected because existing workflows depend on checkpointed graph state, interrupt/resume, streaming callbacks, and conditional routing. Rebuilding those features would risk replay and streaming behavior while adding a second lifecycle to maintain.
- **Move all policy into LangGraph retries, timeouts, and node handlers**: Rejected as the only control. A LangGraph retry re-runs a whole node with at-least-once semantics, and an isolated 1.3.5 self-loop ran 10,007 steps even though a core configuration value was 25. The workbench needs independent model/tool/token/cost/deadline/repair ceilings, persisted allowance accounting, progress checks, and model-visible typed outcomes before dispatch. LangGraph interrupts and conditional edges remain the control-flow mechanism; framework backstops stay subordinate to application policy.

## Consequences

- LangGraph routes nodes, owns checkpoints, preserves interrupts and cancellation, and provides conditional edges for bounded repairs. Workbench runtime code checks scope, cancellation, deadlines, and allowances before dispatch, reserves nested lookups against the parent budget, and writes typed outcomes into graph state.
- Fixed workflows such as compaction use deterministic checks without a planner; corrective workflows such as Learn return specific defects and route through bounded conditional edges; autonomous workflows choose among permitted tools under the same policy.
- Workflow logic stays in existing graph factories and shared runtime modules (`backend/app/runtime/`). Future durability, provider retry, and interaction work extends those boundaries instead of adding a second scheduler inside or beside a graph. See the [runtime architecture](../architecture/runtime.md), [building agents guide](../building-agents.md), and [reliability checklist](../reliability-checklist.md).
