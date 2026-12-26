# "Learning Harness" for agent harness engineering — sourced research notes

Research date: 2026-12-26. All star/fork/commit counts are GitHub API point-in-time values. Primary sources were read from `main` branches (or live GitHub pages) unless noted. No repository code was modified.

## Bottom line

- There is **no canonical, exact-name GitHub repo "Learning Harness" that teaches agent harness engineering**.
- Closest name match for a **course**: [`walkinglabs/learn-harness-engineering`](https://github.com/walkinglabs/learn-harness-engineering) (27.6k stars; 14 lectures, 8 projects; MIT). It is a project-based course for using coding agents on real repos, not a standalone agent runtime.
- Strongest **implementation-first course**: [`shareAI-lab/learn-claude-code`](https://github.com/shareAI-lab/learn-claude-code) (82.1k stars; 17 runnable Python lessons; MIT). It is the one most likely to be remembered as "the harness-engineering tutorial" even though the name differs.
- Newer, code-rich course worth distinguishing: [`AbhishekAshtekarDev/harness-engineering`](https://github.com/AbhishekAshtekarDev/harness-engineering) (18 lessons, 11 tested projects, `harnesslab` ~1k LOC; only 2 stars, created Nov 2026).
- Exact-name collisions that are **learning products / self-improving harnesses, not harness-engineering courses**:
  - [`iamsamyiok/learning-harness`](https://github.com/iamsamyiok/learning-harness) — "learning is a proposal, not an event", alpha, 0 stars.
  - [`learningharness/learningharness`](https://github.com/learningharness/learningharness) — LearningHarness alongside Codex/Claude Code, early access, 0 stars.
  - [`amosblomqvist/learnharness`](https://github.com/amosblomqvist/learnharness) — 19.3k stars, desktop tutor for learning difficult things, AGPL-3.0.
  - [`Wang-auspicious/Learning-harness`](https://github.com/Wang-auspicious/Learning-harness) — 152 stars, desktop learning workspace/Obsidian/HTML lessons.

## Candidate 1 — closest name match: walkinglabs/learn-harness-engineering

**Primary links**
- Repo: https://github.com/walkinglabs/learn-harness-engineering
- Loop lecture: https://github.com/walkinglabs/learn-harness-engineering/blob/main/docs/en/lectures/lecture-13-loop-engineering/index.md
- Graph lecture: https://github.com/walkinglabs/learn-harness-engineering/blob/main/docs/en/lectures/lecture-14-graph-engineering/index.md
- Graph code skeleton: https://github.com/walkinglabs/learn-harness-engineering/blob/main/docs/en/lectures/lecture-14-graph-engineering/code/maker_checker_graph.py
- Project 7 instructions: https://github.com/walkinglabs/learn-harness-engineering/blob/main/docs/en/projects/project-07-loop-engineering-first-loop/index.md
- Project 8 instructions: https://github.com/walkinglabs/learn-harness-engineering/blob/main/docs/en/projects/project-08-graph-engineering-first-graph/index.md
- Audit script: https://github.com/walkinglabs/learn-harness-engineering/blob/main/tools/audit-harness.sh
- Projects tree: https://github.com/walkinglabs/learn-harness-engineering/tree/main/projects
- API metadata: https://api.github.com/repos/walkinglabs/learn-harness-engineering

**Identity / evidence**
- 27,576 stars, 3,179 forks, MIT, created 2026-03-29, last push 2026-11-24 (GitHub API).
- README advertises 14 lectures, 8 projects, 16 languages, and a capstone Electron knowledge-base app. It cites OpenAI, Anthropic, LangChain, Martin Fowler/Birgitta Böckeler, Cursor, etc. as primary references.
- It explicitly draws from `learn-claude-code` in its acknowledgments.

**Concrete loop mechanics**
- Five harness subsystems: instructions, state, verification, scope, lifecycle. It assumes an external coding agent (Claude Code, Codex, or another agent CLI/IDE) working in a real repo. V1 loop is repo-local files: `AGENTS.md` (map/router, not encyclopedia), `init.sh`, `feature_list.json`, progress log, one feature at a time, verify before claiming done, leave clean state.
- Lecture 13 loop types:
  - Goal loop = goal + verification method + stop condition; independent evaluator decides done.
  - Timer loop = scheduled trigger; stop manually or after work completes.
  - Maker-checker loop = maker implements, independent checker verifies with tests/review, `loop-state.md` records round/actions/verification/next, stop after N passes or max rounds.
- Lecture 14 graph model: explicit nodes, edges, shared state, routing rules. Graph code skeleton uses a LangGraph `StateGraph`:
  - `START -> research -> implement -> verify -> (verify fail -> implement; verify pass -> merge -> END)`
  - `GraphState` fields: `requirements`, `code`, `review`, `attempts`.
  - `MemorySaver` checkpointer keyed by `thread_id`.
  - Structural rationale: a single loop hides failure inside one context; independent verify node prevents maker and checker sharing the same context. Explicit graph surfaces Goodhart, blindness-to-goal, and loop-conflict risks.
- Harness helper repo pieces: `tools/audit-harness.sh` statically checks five subsystems (critical + recommended checks); `skills/harness-creator` scaffolds AGENTS.md/feature list/init.sh/progress/handoff and benchmark/validate scripts.

**Limitations / caveats**
- Not a runtime/SDK and not self-contained: course requires a coding agent with file edit + command execution, a real repo, terminal/git, and time as a learner.
- The graph example is a **skeleton**: `call_model()` raises `NotImplementedError`; `tests_pass()` is a placeholder (`"def test" in code`), and agent nodes must be wired to a provider. It is not runnable autonomous code out of the box.
- As of the inspected `main` tree, `projects/project-07/` and `projects/project-08/` **do not exist** under `projects/` (only project-01 through project-06 plus shared are present), although README and project docs link them. The project-07/08 instructions are manual experiments, templates, and docs; do not assume tested starter/solution code exists there.
- The repo reports outcomes (completion rates, cost) by citing external sources and asks learners to measure baseline-vs-harness themselves; it is a curriculum, not an independent controlled study.
- 25 open issues (API count includes PRs; README shows 16 PRs).

**Core Study relevance**
- Best conceptual vocabulary match for Core Study harness seams: `AGENTS.md` as router, deterministic state/continuity, scope control, verification before completion, clean restart path.
- Independent maker-checker and explicit routing are directly relevant to Core Study's assessment gates, Lesson Page refresh, Study Timeline, and per-subject isolation; confirms never letting the producer judge its own output when evidence matters.
- Not a dependency or runtime candidate; use as a design checklist.

## Candidate 2 — implementation-first: shareAI-lab/learn-claude-code

**Primary links**
- Repo: https://github.com/shareAI-lab/learn-claude-code
- Loop: https://github.com/shareAI-lab/learn-claude-code/blob/main/s01_agent_loop/code.py
- Permissions: https://github.com/shareAI-lab/learn-claude-code/blob/main/s03_permission/code.py
- Compaction: https://github.com/shareAI-lab/learn-claude-code/blob/main/s08_context_compact/code.py
- Goal loop: https://github.com/shareAI-lab/learn-claude-code/blob/main/s17_goal_loop/code.py
- Goal tests: https://github.com/shareAI-lab/learn-claude-code/blob/main/tests/test_goal_loop.py
- API metadata: https://api.github.com/repos/shareAI-lab/learn-claude-code

**Identity / evidence**
- 82,059 stars, 13,009 forks, MIT, created 2025-06-29, last push 2026-11-15 (GitHub API).
- Canonical track is `s01`–`s17`; legacy 12-lesson track remains in `docs/` and `agents/` with a documented mapping. Each chapter has `README.md` + `README.zh.md` + `README.ja.md`, `code.py`, and diagrams. README warns not to mix old/new chapter numbers.
- Thesis: "Agent = Model + Harness" / agency is trained, harness is engineered.

**Concrete loop mechanics**
- `s01`: `while True` → Anthropic `messages.create(..., tools=TOOLS)` → append assistant response → if no `tool_use`, return → run Bash → append `tool_result` user message → repeat. Bash guard is only substring deny list (`rm -rf /`, `sudo`, `shutdown`, `reboot`, `> /dev/`), 120s timeout, 50k char truncation. No turn cap, no compaction in s01.
- `s02` adds handler dispatch map; `s03` adds three-gate permission pipeline (hard deny list, context rules e.g. path outside workspace/destructive command, user y/N approval); `s04` hooks around untouched loop.
- `s08`: staged compaction before each model call: `tool_result_budget` (persist oversized results) → `snip_compact` (archive old middle to `.transcripts/`, keep recent) → if still over char limit, `micro_compact` old results and trim tool results → `compact_history` summary; reactive compaction retries once after prompt-too-long. Explicit order puts cheap reversible steps before expensive summary.
- `s17` (goal loop): worker + separate tool-free `PromptGoalEvaluator` (JSON `{ok, reason, impossible}` over transcript). Worker proposing no tool call triggers Stop evaluation: if unmet → append evaluator reason as user message and continue same loop; if impossible → failed; if achieved → stop; if background work running → defer; default consecutive block cap = 8, optional global max_turns. Evaluator is independent context but still an LLM transcript judge, not deterministic test execution.
- Tests import and exercise `GoalController`/`AgentSession` with fake model/evaluator (unmet goal continues automatically, tool results reach evaluator, background defer/reentry, block cap, etc.).

**Limitations / caveats**
- Educational scripts, not a packaged production CLI; README says "not copy the source code", understand and rebuild. Each chapter is standalone with duplicated harness code; not a library import path.
- Live path requires Anthropic Python SDK plus `MODEL_ID` env (and `ANTHROPIC_API_KEY` / optional base URL); tests use doubles but live requires provider credentials. Dependencies: `anthropic`, `python-dotenv`, `pyyaml`.
- Safety is pedagogical: s01 substring deny list; s03/s17 approvals are prompt/input based, Bash runs with shell as user; not OS sandbox.
- `s17` is a focused mechanism example using a smaller tool pool, not the cumulative runtime; evaluator can be wrong or be gamed by transcript wording; block cap can return while leaving goal active; optional `max_turns` default is unlimited (`MAX_TURNS=0`).
- 133 open issues+PRs, 60 PRs at API inspection; high popularity does not imply production readiness.

**Core Study relevance**
- Strong source for loop-control and context-compaction patterns without adopting code: constant loop, hooks around loop, permission gate, staged compaction, independent stop gate.
- Particularly relevant: s17's distinction between "model says done" and "independent evaluator says done" mirrors Core Study's evidence-gated assessment/Learning Record and Lesson Page discipline.
- Contrast with Core Study: s17 judge is an LLM transcript judge; Core Study should prefer deterministic checks / accepted evidence where possible, with LLM judgment bounded and labeled.

## Candidate 3 — new course + real mini-harness: AbhishekAshtekarDev/harness-engineering

**Primary links**
- Repo: https://github.com/AbhishekAshtekarDev/harness-engineering
- Agent loop: https://github.com/AbhishekAshtekarDev/harness-engineering/blob/main/harnesslab/harnesslab/loop.py
- Verification: https://github.com/AbhishekAshtekarDev/harness-engineering/blob/main/harnesslab/harnesslab/checks.py
- Model adapters/scripted model: https://github.com/AbhishekAshtekarDev/harness-engineering/blob/main/harnesslab/harnesslab/models.py
- Harness README/limits: https://github.com/AbhishekAshtekarDev/harness-engineering/blob/main/harnesslab/README.md
- Loop controls project: https://github.com/AbhishekAshtekarDev/harness-engineering/blob/main/projects/05-loop-controls/solution/controls.py
- API metadata: https://api.github.com/repos/AbhishekAshtekarDev/harness-engineering

**Identity / evidence**
- 2 stars, 1 fork, created 2026-11-07, last push 2026-12-06 (GitHub API). MIT code + CC BY 4.0 lessons. 18 lessons, 11 projects, 12 short videos, no API key needed for offline `harnesslab demo`.
- Eight harness parts: guidance, capability, boundaries, continuity, checking, visibility, correction, control flow.
- Includes a runnable ~1,000-line, dependency-free teaching harness (`harnesslab`) with plain-Python scripted model, Anthropic and OpenAI-compatible adapters; `harnesslab/README.md` says 14 tests pass.

**Concrete loop mechanics**
- `AgentLoop.run` (`loop.py`):
  - Budgets: `max_iterations=40`, `max_tokens=500_000`, `max_seconds=2700`, `max_verification_failures=3`, optional `no_progress_window`.
  - Each iteration calls model with neutral message/tool transcript; if tool calls, each goes through unknown-tool check → repeated-failed-call refusal (same name+args) → permission policy deny/ask/allow → approver → pre-hook veto → execute with schema validation → post-hook extra text → append tool results.
  - If model emits no tool calls: without verifier/workspace it returns "succeeded" trusting the model; with verifier, runs verifier on workspace. PASS → succeeded. FAIL → appends harness verification failure summary as user message and continues. Counts rejected claims; escalates after `max_verification_failures`; optional no-progress window stops if score does not improve across verifications.
  - All model/tool/verify steps are traced with OpenTelemetry-style spans; `RunResult` reports status/reason/iterations/tokens/seconds.
- `checks.py`: `PytestCheck` can copy held-out/acceptance tests into workspace only for the check and removes them afterward; `ChangedFilesCheck` fails changes outside allowed globs or in protected files; `AllOf` composes checks cheap-first and returns on first fail. `score` (e.g., passing test count) feeds no-progress detection.
- Project 05 adds stop reasons: iterations/tokens/time/cost budgets, no-progress, repeated actions, A-B-A-B oscillation; failure classification transient vs substantive; backoff; circuit breaker; event-self-trigger filtering.

**Limitations / caveats**
- Very low adoption (2 stars, 15 commits) and new; no independent evaluation; includes promotion for author's book on Amazon (treat claims as author's course material, not third-party validated). Related `CITATION.cff`/license split code vs lessons.
- Harness README states limits: workspace is a copied folder and commands run as the user, so it **organizes but does not isolate**; command rules are text-match and bypassable on purpose; run inside container/OS sandbox for real isolation; demo token counts are estimates (4 chars/token). Teaching harness, not production.
- Verifier score-based progress detection can miss improvements not reflected in score; no verifier trusts model completion; permissions default `PolicyEngine` may be permissive if caller omits policy (in `AgentLoop` default is allow, but `presets.py` supplies deny-first rules).

**Core Study relevance**
- Most code-grounded reference for Core Study's verification-first exits, held-out acceptance checks, changed-file scope constraints, failed-claim feedback, escalation, and trace observability.
- Its held-out test copying and protected/allowed file checks align with Core Study's scope boundaries and evidence gates.
- Best candidate if user wants a compact, readable Python harness to study alongside docs; do not treat tiny-adoption project as proven production design.

## Candidate 4 — exact slug but wrong purpose: iamsamyiok/learning-harness

**Primary links**
- Repo: https://github.com/iamsamyiok/learning-harness
- Architecture: https://github.com/iamsamyiok/learning-harness/blob/main/docs/architecture.md
- Implementation status: https://github.com/iamsamyiok/learning-harness/blob/main/docs/implementation-status.md
- Report card: https://github.com/iamsamyiok/learning-harness/blob/main/docs/learning-report-card.md
- Orchestrator: https://github.com/iamsamyiok/learning-harness/blob/main/src/learning_harness/harness/orchestrator.py
- Action parser: https://github.com/iamsamyiok/learning-harness/blob/main/src/learning_harness/harness/action_parser.py
- API metadata: https://api.github.com/repos/iamsamyiok/learning-harness

**Identity / evidence**
- 0 stars, 0 forks, created 2026-12-12, last push 2026-12-23 (GitHub API), alpha. 131 commits. Python 3.11+, SQLite, local-first, any OpenAI-compatible chat endpoint (plain chat completions, one JSON action per turn).
- It is a **self-improving task-execution harness** whose "learning" is governed memory from verified runs—not a course that teaches harness engineering.

**Concrete loop mechanics**
- `Orchestrator._loop`: while true → budgets (turns/tool calls/wall-clock/tokens) and cancel check → trim old tool results if context estimate > limit (system+goal never trimmed) → call model with retry/backoff for transient provider errors → parse exactly one JSON action (`tool_call` | `final` | `ask_user`) with format correction up to 2 then parse_degraded/fail; `final` returns done; `ask_user` can pause to `waiting_user` and resume from snapshot.
- Tool call gate: registered? → policy deny/allow/approval_required (non-interactive cannot ask = refusal) → uncertain-replay guard → web per-run caps → hooks pre/post → execute; emits intended/started and success/failed/uncertain events; side-effecting timeout becomes `uncertain` and identical call is never auto-replayed. Observations wrapped in `<untrusted_data>`.
- Stall detection: 5 identical tool call+result streaks → stalled; 4 identical model replies → stalled; repeated/embedded JSON call executes only first and warns. Tool calls refused still consume proposal budget.
- Deterministic acceptance criteria: all must pass for `verified_success`; no criteria → `unverified`; then reflection (only for failed/unverified or ≥2 executed tool calls) proposes memory candidates with evidence refs validated against trajectory; automatic contract may admit a trial memory E1 with injection cap/TTL, auto-promote on repeated verified success, roll back on regression. Default `learning_mode=contract` has no human approval queue; `review` restores legacy queue.
- Memory injected as `<untrusted_memory>` with graded authority; retrieval uses relevance/BM25/embedding/recency/evidence/utility/support/risk with scope checks, skip reasons, and namespace isolation.
- Acceptance/reflection/contract pipeline and tests are described in `docs/architecture.md` and `docs/implementation-status.md`.

**Limitations / caveats**
- **0 stars, alpha, days old** at inspection; many claims are self-reported in README/docs; no independent replication.
- Metadata inconsistency: GitHub description and older README headline say "human-approved evidence-graded memory", while current README and `implementation-status.md` say default automatic contract with **no human approval queue** (human approval is legacy `review` mode / manual override). Treat description as stale.
- `docs/implementation-status.md`/README "not implemented yet": OS keychain, full multi-page workbench UI, graphical desktop app (Windows build is console executable + local web page), full English long-form docs, general-task learning effect beyond convention transfer; harder 24-task variant and longitudinal retention curve not yet run.
- Report card: only convention transfer preliminarily effective on two models with n=60 per condition (e.g., 0/60→56/60), no claim of general reasoning improvement; earlier experiments hit ceiling; hash embedding misses paraphrases (miss@5 0.611); one retest interrupted/no verdict. Memory causes token overhead and retrieval misses; default CLI language zh.
- Codebase is large/surprisingly broad relative to age; many M2-M6, dreaming, graph, tuning, curriculum features; more than a tutorial and cannot be fully audited here.

**Core Study relevance**
- Useful as a pattern library for **evidence-gated learning records**: verified outcome first, claims capped at E1 until repeated support, trial TTL/injection caps, auto-rollback, explicit supersession/validity windows, untrusted memory wrappers, no replay on uncertain side effects.
- Its pitfalls are as instructive as its patterns: automatic memory admission, embedding/hybrid retrieval, and "learned" claims demand careful scope/evidence reporting; Core Study's deterministic Topic Context and Learning Record evidence gates are stricter by design.
- Not the target "learning harness engineering" course; low maturity means borrow ideas, not code.

## Candidate 5 — exact display name but wrong purpose: learningharness/learningharness

**Primary links**
- Repo: https://github.com/learningharness/learningharness
- Architecture: https://github.com/learningharness/learningharness/blob/main/docs/ARCHITECTURE.md
- Status/evidence: https://github.com/learningharness/learningharness/blob/main/docs/STATUS.md
- Tool loop: https://github.com/learningharness/learningharness/blob/main/packages/runtime/src/tool-loop.js
- Agent cycle: https://github.com/learningharness/learningharness/blob/main/packages/runtime/src/agent-cycle.js
- Learning engine: https://github.com/learningharness/learningharness/blob/main/packages/runtime/src/learning-engine.js
- API metadata: https://api.github.com/repos/learningharness/learningharness

**Identity / evidence**
- 0 stars, 0 forks, 5 commits, MIT, created 2026-11-18, last push 2026-11-22 (GitHub API). Node 22.19+; Codex desktop early access (macOS), Claude Desktop Code tab experimental.
- Positions itself as "a learning agent alongside your coding agent": reads selected work context via host integration, prepares explanations/questions/practice in an embedded SolidJS panel; explicitly **does not supervise the coding agent**, and coding continues independently.
- Not a harness-engineering tutorial; a local learning product.

**Concrete loop mechanics**
- `tool-loop.js`: single execution path for teaching capabilities; one model reply = one JSON tool call `{"tool":name,"input":{},"reason":"short"}`; registered tools only; prior results included as untrusted data. `maxRequests` budget (default 4) shared across orchestrator, builders, and repairs, decremented before each request; throws on exhaustion. Tool execution returns `{terminal, value}`; terminal tool publishes result and ends loop. Decode/validation/tool errors are pushed as `{error}` entries and retried up to `maxValidationErrors`; `invalidReplies` counter. Output >24k per call, result >48k, accumulated context >64k throw; state checkpoint callback on each step; interruption status saved. No bare prose or hidden reasoning allowed in this loop.
- `agent-cycle.js`: same registry/execution loop for every teaching intent; `execute` injects either `runToolLoop` or explicit executor; schema/intent-specific validation; fast path for explicit interactive request.
- `learning-engine.js`: auto selects opportunity based on goals/history; validates experience kinds (explain, predict, multiple choice, explain-back, what-if, demonstrate, mind map, recap, trace, diagnose, flashcards, etc.); tracks exposure/self-report/assessment/review as distinct local records; token usage is counter-only, missing usage stays unknown; learner panel only, never writes main work session.
- `docs/ARCHITECTURE.md`: "Local records distinguish exposure, self-report, assessment and review. None alone proves mastery." Work/concept graph records partial evidence and hypotheses; must not turn encountered concept into assessed skill.

**Limitations / caveats**
- Early project, not proven learning intervention; "beta63" package checks and live eval passed at one point, but later source snapshot failed an unchanged first-offer latency gate (18.099s and 16.538s vs 15s gate); full native acceptance pending; two fresh users completing setup/restart/hook approval/first useful lesson had not been observed in repo cleanup.
- Source snapshot and published beta can differ; host setup requires full Codex restart and local hook review; Claude requires Claude Code CLI subscription sign-in. Only Codex desktop macOS early access + Claude Desktop Code tab experimental; no OpenCode distribution. Anonymous usage metadata on by default when configured (opt-out in settings). Landing/website in private repo, outside plugin contribution scope. 1 open issue at inspection.
- Requires external model connection/allowance and host-specific adapters; not a self-contained cross-host runtime.

**Core Study relevance**
- Closest product analog to Core Study's "learning workbench beside real work" ambition, but not the target engineering curriculum.
- Strong boundary/evidence lessons: separate learning agent from coding task, learner opens the panel, keep exposure/self-report/assessment/review distinct, never call exposure mastery, keep token usage unknown if unknown, local learner history, hooks are observation not permission to mutate project.
- Its latency-gate failure reinforces Core Study's rule that automated tests do not establish fresh-user setup or learning outcomes.

## Other plausible alternatives / name collisions worth knowing

| Repo | Stars at inspection | What it is | Why not primary |
| --- | ---: | --- | --- |
| [`amosblomqvist/learnharness`](https://github.com/amosblomqvist/learnharness) | 19,279 | "An agent harness for learning" desktop app (Next.js + Electron); measure → plan → teach → practice; persistent knowledge graph of propositions/reasoning chains; Pi Agent rebuilt fresh per application turn; compaction/caching/usage accounting; AGPL-3.0 | Big learning product, not harness-engineering course. Docs say teaching method is owner's theory, not measured learning evidence. |
| [`Wang-auspicious/Learning-harness`](https://github.com/Wang-auspicious/Learning-harness) | 152 | Windows-first desktop learning workspace; Obsidian vault notes, quote-anchored follow-up, interactive HTML lessons; runtime has session resume, context compaction, tool permissions, MCP | Exact-name display collision; learning product, not harness engineering curriculum. |
| [`hardness1020/learn-agent-architecture`](https://github.com/hardness1020/learn-agent-architecture) | 1,307 | Docs-focused harness architecture course (loop, tools, memory, permissions, context, tasks, interfaces) with runnable per-section `src/loop.py` demos; studies Claude Code, Hermes, mini-swe-agent, deepseek-harness | Docs-first (not heavy implementation course); runnable `run_turn` uses shared messages and `max_steps=10`. Good comparison alternative. |
| [`SunChJ/learn-agent-harness`](https://github.com/SunChJ/learn-agent-harness) | 4 | Rust learning path: build mini coding-agent harness by studying pi, Codex CLI, learn-claude-code, Hermes; milestones M0-M9; "learning path, not framework" | Very low adoption; Rust-specific and early; reference submodules harder to audit; useful if Rust is desired. |
| [`itsdecodingai/building-a-coding-agent-from-scratch-course`](https://github.com/itsdecodingai/building-a-coding-agent-from-scratch-course) | 1,427 | 8 articles/6 videos/1 codebase "learn harness engineering by building Claude Code from scratch"; Apache-2.0 | Adjacent course; not inspected in implementation detail here. |
| [`jackjin1997/harness-learning`](https://github.com/jackjin1997/harness-learning) | 4 | Chinese 16-chapter static HTML source-reading tutorial comparing claude-code/pi/hermes/openclaw | Very low adoption and static; exact-name collision. |

## Cross-cutting evidence limits

- All star/fork counts come from unauthenticated GitHub REST API at 2026-12-26; they move and are not quality evidence.
- READMEs are author claims. For this note, loop mechanics were verified in source (`orchestrator.py`, `tool-loop.js`, `loop.py`, `s01/s03/s08/s17 code.py`, `maker_checker_graph.py`) and limitations verified in repo docs/status/issue tree where available.
- No independent benchmark or external replication was found or verified for any candidate. `iamsamyiok/learning-harness` has the most quantitative self-reporting, but it is alpha/0-star and claims only narrow convention transfer. `learningharness/learningharness` openly reports a failed latency gate and unproven learning outcomes.
- For `walkinglabs`, course assets have a docs-vs-tree gap (project-07/08 directories absent at inspection) and graph code is stubbed. For `shareAI-lab`, educational scripts require Anthropic credentials and are not production-hardened. For `AbhishekAshtekarDev`, adoption/independent validation is negligible and workspace is not isolated.

## Core Study applicability summary

| Pattern from research | Evidence source | Core Study fit / caution |
| --- | --- | --- |
| Harness = everything around model: instructions, tools, state, verification, scope, lifecycle, observability | walkinglabs lectures; Abhishek 8 parts; shareAI README | Fits Core Study seams (Topic Context, Frozen Session Prefix, provider settings, artifacts, Learning Records). Use as vocabulary/checklist, not an external dependency. |
| Verifier decides done, not model's claim | `harnesslab/loop.py`; learn-claude-code s17; walkinglabs maker-checker | Core Study already gates Learning Records/assessments on evidence; strengthen deterministic checks and independent verification where possible. |
| Held-out acceptance tests + allowed/protected changed-file checks | `harnesslab/checks.py` | Useful model for Lesson Page/Visual Artifact validation and scope boundaries; keep test/check definitions outside agent-editable surface. |
| Independent goal/checker with bounded blocks and escalation | learn-claude-code s17 (`block_cap`, impossible/background handling); harnesslab escalates after verification failures; walkinglabs maker-checker | Mirror in Core Study loop/assessment: bounded retries, explicit impossible/escalate exits, never infinite looping; prefer deterministic criteria over LLM judge where feasible. |
| Untrusted tool output/memory wrappers and authority grading | iamsamyiok/learning-harness orchestrator; learningharness tool-loop | Already aligns with Core Study's provenance rules; keep Read Sources vs candidates, Learning Records vs notes, and arbitrary tool results distinct. |
| Exposure ≠ assessment ≠ mastery; learning outcomes need evidence | learningharness docs/status; learning-harness report card | Directly relevant to Study Timeline, Session Summaries, Learning Records; do not treat exposure or self-report as mastery; surface evidence grade and limitations. |
| Deterministic Topic Context over vector RAG | Core Study ADR-0002 vs iamsamyiok/learning-harness hybrid retrieval | Research supports caution: embedding retrieval introduced misses/cost in that alpha repo; Core Study's deterministic subtopic-scoped Topic Context should stay unless strong local evidence justifies otherwise. |
| No replay of uncertain side effects; budgets/stall detection | iamsamyiok orchestrator; harnesslab loop; learn-claude-code s08/s17 | Good backend/SSE runtime hardening patterns; preserve per-subject isolation and per-turn provider/model selection. |
| Evidence about learning must survive latency/setup checks | learningharness status (failed 15s offer gate; no fresh-user proof) | Automated unit tests and demos do not prove real user setup or learning gains; report validation honestly. |
