# Minimal Frozen Context, Cache-Safe Session Runtime, and Resource Agent

Tracking: [GitHub #82](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/82) · Status: Ready for implementation · Child tickets: #93–#98

## Problem Statement

Learn and Revise rebuild a large system prompt from SQLite on every model call, including every tool-loop step. The prompt embeds Topic Context and live-verification corrections inside the leading prefix, so notes, glossary, anchors, cards, or corrections mutate the prefix and break KV/prompt caching. The `get_topic_context` tool also dumps a full JSON copy of context into transcript history. Glossary is subject-wide and can dominate tokens. Compaction only checks when the last message is human, so long tool loops can exceed budget, and summaries are uncapped. The visible Knowledge Pack Gate runs on every turn even though packs rarely change mid-session. When a learner asks something slightly outside the loaded material, the learner agent has no single on-demand lookup/research path besides a missing-fact tool that is not implemented.

## Solution

Freeze each session's core prompt and minimal grounding context once on open/resume, reuse the exact prefix on every model invocation, and move dynamic verification corrections to transient input-tail content. Load bulky or situational material on demand through a stateless, tool-invoked **Resource Agent** that receives a structured intent request, searches local deterministic material first, then searches/reads the web when needed, and returns a compact but sufficient cited result. Harden compaction and gate behavior: budget checks on every model invocation, bounded summaries, and one readiness check per session open/resume with neutral visible status.

## User Stories

1. As a learner, I want Learn and Revise conversations to keep a stable prompt prefix so that repeated requests reuse cache and respond faster.
2. As a learner, I want my Mission, target subtopic, Intended Outcomes, active Knowledge Pack claims, relevant glossary, current notes, resource index, and relevant Learning Records available from the start without dumping the whole subject, so that normal teaching has grounded core context.
3. As a learner, I want bulky material such as excerpts, full resource details, Lesson Pages, anchors, due cards, prerequisite packs, and visual artifacts looked up only when needed, so that every turn does not carry irrelevant context.
4. As a learner, I want corrections from the previous turn's live verification placed at the tail of the current model input instead of changing the leading prompt, so that cache stability is preserved without losing corrections.
5. As a learner, I want the agent to ask a Resource Agent with a clear statement of what it is teaching, why it needs the information, and what depth it needs, so that the returned material is sufficient to continue teaching.
6. As a learner, I want the Resource Agent to search local resources, glossary, Lesson Pages, notes, packs, Learning Records, anchors, and prerequisite material deterministically first, so that existing knowledge is reused without web calls.
7. As a learner, I want a missing related fact to trigger web search and read-provenance checks before it is taught, so that the lesson does not stall or guess.
8. As a learner, I want a verified new source to add a Resource entry and a new active Knowledge Pack revision for the active target subtopic, with bounded excerpt, citations, and history preserved, so that later turns and sessions benefit.
9. As a learner, I want failed search/read or validation to change nothing and produce a plain “could not verify” outcome, so that unsupported claims never look settled.
10. As a learner, I want an off-topic request not to add material to my subtopic, and a related detour or prerequisite detour answered from grounded material or a cited active-target addition, so that study material stays relevant.
11. As a learner, I want the Resource Agent to return enough explanation, excerpts, citations, source IDs, locators, and change status for the calling agent to continue, with the response bounded so it does not bloat context.
12. As a learner, I want the first visible readiness check on session open or resume, not a repeated “Knowledge Pack Gate” on every message, and neutral source-material wording, so that the workspace does not look like it reloads packs every turn.
13. As a learner, I want a stale or missing pack to block session start/resume plainly and tell me to run research for the named topic, so that I never start from stale ground truth.
14. As a learner, I want compaction to keep sessions within budget even during a long tool loop, with bounded working memory, so that long lessons remain usable.
15. As a maintainer, I want the frozen prefix built once and stored so that prompt rebuilding does not repeat per call and the static prompt head never mutates during a session.
16. As a maintainer, I want the Resource Agent stateless with no transcript/checkpoint thread and a configurable model role, so that lookup work is isolated and can use a cheaper model.
17. As a maintainer, I want Resource Agent usage/tool activity recorded separately and responses validated/bounded, so that costs and traces remain explainable.
18. As a maintainer, I want local search to stay lexical/deterministic with no vectors and web acquisition to reuse existing source identity, URL safety, and read-provenance rules, so that grounding invariants hold.
19. As a maintainer, I want compaction budget and gate behavior configurable/testable through public HTTP/SSE seams with temporary storage, so that runtime changes stay verifiable.
20. As a maintainer, I want `get_topic_context` full-JSON duplication removed from Learn/Revise tools, so that the same context is not resent in history.

## Implementation Decisions

### Frozen prefix and context slices

- Build a **Frozen Session Prefix** once when a Learn or Revise session is opened or resumed and store it with the session/graph state so every model call sends identical leading system bytes. Do not rebuild from SQLite per model call/tool loop. On first open after migration or if absent, build once and persist. Session close discards active runtime state but keeps stored session metadata. Plan/tool calls append at the conversation tail and never mutate the prefix.
- The frozen core contains: static shared teaching mandate (filled by the prompt-rebuild spec), canonical Mission block, target subtopic(s) with Intended Outcomes, active Knowledge Pack metadata/scope/claims/misconceptions with source IDs/locators, deterministic slice of subject Glossary terms relevant to target/prerequisites/used-in/provenir, current Agent Notes for target subtopics, compact Resource index (titles, kind, one-line annotations, gap markers; no excerpts), and relevant subject Learning Records filtered deterministically by target subtopics/outcomes plus relevant general records. Include compact prerequisite titles/mastery summary if needed for teaching; omit full session summaries, all teaching anchors, due flashcards, full resource details/excerpts, Lesson Pages, visual artifact content, and full subject glossary; those are on-demand Resource Agent material.
- Deterministic slicing uses explicit IDs/relationships/lexical keys only; no embeddings. If a session targets multiple subtopics, render once per target with shared subject blocks de-duplicated where safe.
- Retire the full-JSON `get_topic_context` tool from Learn/Revise tool sets; replace context retrieval with Resource Agent (`consult_resource_agent`). Keep read-only debug/prompt-inspector capture of the frozen prefix. Other agents may be migrated later; they must not gain duplicate full context tools in this spec.
- Prompt inspector must show the frozen prefix, tail triples/corrections, tool schemas, and transcript sections separately so cache behavior is inspectable.

### Cache-safe dynamic corrections

- Live-verification corrective pointers are no longer inserted into the leading system prompt. On the turn they apply, send them as transient trailing model-input content after the conversation (implementation chooses the provider-safe transient placement, not persisted in transcript and not part of the frozen prefix), then consume pointers after the model call as today.
- Verification pointers must not invalidate the cached prefix. If no pointers exist, do not emit an empty trailing block. Multiple pointers are formatted deterministically with neutral source-material wording (no internal pack/context names).

### Compaction hardening

- Check the compaction budget before every model invocation, including tool-loop invocations where the last message is not human. Compact only completed old spans delimited by human turn starts; keep recent full turns and never split the active in-progress turn. Recompute effective input with frozen prefix, summary, retained transcript, and tool-schema tokens.
- Add a bounded summary limit to the editable compaction policy (generated and deterministic fallback summaries both respect it). Deterministic fallback includes a deterministic recap; the Teaching Plan snapshot is added by the session-runtime spec and must count toward the budget.
- Repeated compactions fold summaries without accumulating duplicate blocks or mutating the frozen prefix. Existing transcript/history remain stored unchanged. Compaction state stays in session storage and works with frozen prefix persistence.

### Readiness gate on open/resume

- Run the hard readiness check once on session open or resume, store its result in session metadata/state, and reuse it for the session; do not re-run the SQLite readiness query on every turn or tool-loop step. A later new open/resume after close re-checks. Resource Agent pack commits still validate the active pack revision at write time.
- Emit visible `pack_gate` success once on the first turn/session open; emit failure whenever it blocks. Rename learner-facing stage label to neutral wording (for example “Checking source material”) while keeping internal stage key `pack_gate` and error code `pack_missing`. Blocked reply uses plain source-material wording and names running research for the topic; internal diagnostics retain technical detail.
- This reusable gate behavior applies to Learn now and is used by Revise in the session-runtime spec; no model call occurs on failed gate.

### Resource Agent

- Add a stateless **Resource Agent** invoked by a study tool (`consult_resource_agent`) from Learn/Revise. Each invocation receives a structured request from the caller: subject ID, target subtopic ID(s), intent/purpose, teaching stage or current plan chunk context, concept/question/claim needed, desired material types (claims, glossary, resource excerpt, Lesson Page, anchor, card, notes, record, artifact reference), and desired depth/response budget. Never send the session transcript or checkpoint thread.
- Resource Agent has its own configurable model role (cheaper model allowed, falls back to session provider/model) and no LangGraph session thread/checkpoint. Record model usage with a dedicated resource role/kind and emit existing tool-activity/stage events for lookup/search/fetch/read steps. Each call is isolated and reproducible from request + DB state.
- Local lookup is deterministic/lexical (for example SQLite FTS5/lexical matching plus exact IDs/term keys/citation links; no vectors). Scope: current Subject, active target subtopic(s), and prerequisite subtopics for prerequisite detours. Search local Resources annotations/excerpts, Glossary, Lesson Pages, Agent Notes, Learning Records, Knowledge Pack claims/misconceptions/outcomes, Teaching Anchors, due Flashcards, and Visual Artifact metadata/references. Rank deterministically with stable tie-breaks and return only relevant bounded excerpts.
- Response contract: enough compact material for the caller to continue teaching, including synthesized answer/excerpts bounded by budget, citations with source title/URL or local path/source IDs/locators, match type (local, web, mixed, none), whether material was added/changed and new active revision/resource IDs if any, and suggested next step when missing. Responses are returned to the calling agent as tool output; learner-facing text must not mention internal tool/pack/context names. Reject oversized/empty malformed responses safely.
- Web fallback reuses existing search/fetch/URL-safety/read-provenance and source-identity machinery, including PR #61 rules and clear 401/403 handling. Search, fetch, and read at least one reliable page with successful read provenance; offered links are never read material by themselves. Reuse registered Subject sources when useful. Missing credentials or failed read produce a structured failure and no mutation.
- On verified missing fact supporting the active target subtopic and current teaching need, persist the bounded durable Read Excerpt on the Resource entry (spec 08) and auto-add/link the Resource/Source and commit a new active Knowledge Pack revision for the active target subtopic. Preserve existing active pack title, version scope, validity/outcomes/sources/claims/misconceptions/dependencies, prior revision history, automated agent provenance, validation, claim citations with non-empty locators, and automated review provenance. No learner confirmation card. Do not create new Knowledge Packs or subtopics, and do not update unrelated subtopic packs.
- Prerequisite detours may be answered from local prerequisite packs/resources/records. If web research is needed for a fact belonging to another subtopic rather than the active target, return verified material only as a cited suggestion/answer without changing the active pack, or say it needs research for that subtopic. Truly unrelated/off-topic requests must not trigger material changes. Unverifiable related facts produce a plain cannot-verify result and no guessed claim. The caller then answers transparently and restores the lesson breakpoint.

## Testing Decisions

- Use public HTTP/SSE seams with temporary SQLite/checkpoint files and a fake chat model capturing prompts/tool calls; fake only external search/fetch/provider boundaries. Never use live workbench databases. Test React workspace/SSE event handling through mocked clients where visible gate/labels or tool trace rendering changes.
- Frozen prefix tests: capture model inputs across turns and tool loops, assert prefix bytes identical, persisted/reused across reload/resume, no SQLite prompt rebuild per call, deterministic slices include/exclude correct material, `get_topic_context` absent from Learn/Revise tools, prompt inspector exposes sections, and multi-target rendering is stable.
- Tail correction tests: verification pointers appear in transient tail input only when present, consume correctly, never mutate stored prefix or transcript, use neutral wording, and preserve cached prefix assertions.
- Compaction tests: budget triggers before non-human tool-loop calls, old spans only, recent turns retained, summary cap enforced for generated/fallback, repeated compactions no duplication, frozen prefix untouched, transcript preserved, policy overrides work.
- Gate tests: readiness checked once per open/resume, cached across turns/tool loops, rechecked on new/resume, blocked start makes no LLM call, visible success once/failure always, neutral label, internal codes unchanged, frontend workspace updates.
- Resource Agent tests: fake search/fetch only; local lexical hit across each material type and prerequisite scope; no vector path; request without transcript; response completeness/budget/malformed handling; model role/usage/tool activity; web success adds Resource/excerpt and new active pack revision preserving history that verifier accepts next turn; auth/fetch/validation failures and off-topic/scope rejection make zero changes; no new pack/subtopic creation; multi-target subtopic validation; caller prompt policy uses tool only for related learning needs.
- Prior art: existing Learn/Revise HTTP/SSE tests, compaction and policy tests, research/acquisition/source-grounding tests, knowledge-pack revision tests, prompt-inspector tests, live-study workspace tests.

## Out of Scope

- Teaching Plan storage/tools/SSE/UI, prompt flow/writing-rule rebuild, Revise opener, and plan compaction snapshot are in later specs.
- No vector embeddings, semantic/vector search, general browsing tool on every turn, full-page source mirrors, or new provider/search adapters.
- No new Knowledge Pack or subtopic creation by Resource Agent.
- No archived deleted-subject database, Builder token reduction, or diagnostics breakdown beyond section-separated prompt capture.
- No change to other agents' context beyond preventing new duplicate `get_topic_context` usage; migration can follow later.
- No backend Continue/question prose guard.

## Further Notes

- This spec resolves the handoff findings: per-call prompt rebuild, verification pointers in prefix, `get_topic_context` duplication, glossary/context bloat, compaction human-only trigger/uncapped summary, pack-gate per-turn UI, and missing-fact source research.
- PR #78 typed SSE/debug foundations and PR #61 source identity/acquisition rules are prerequisites; reuse them rather than duplicating.
- Frozen prefix is the KV-cache boundary; all dynamic material (tool calls, progress, research result, verification corrections, compaction summary) stays after it.

## Implementation Tickets

| GitHub issue | Issue name | What it tackles | Considered done when |
|---|---|---|---|
| #93 | Frozen Session Prefix and deterministic core slices | Builds/stores immutable session prefix, deterministic core context slices, persisted reuse on reload/resume, prompt-inspector sections, and removes `get_topic_context` from Learn/Revise | Captured model inputs show constant prefix across turns/tool loops and reload; slice include/exclude tests pass; inspector shows sections; full context tool absent; blocked by spec 09 completion |
| #94 | Cache-safe verification corrections at input tail | Moves live-verification corrections from system prefix to transient trailing model input with consumption and neutral wording | Pointer tests verify tail placement, no prefix/transcript mutation, consumer behavior, and constant cached prefix; blocked by #93 |
| #95 | Compaction every-call budgeting and bounded summaries | Adds budget checks on all model invocations including tool loops, bounded summary policy for generated/fallback, duplicate-free repeated compaction with frozen prefix | Temporary-SQLite HTTP/SSE tests cover mid-tool-loop trigger, recent-turn retention, summary cap, policy overrides, transcript preservation, and prefix immutability; blocked by #93 |
| #96 | Session-open readiness gate caching and neutral stage UI | Caches readiness gate result per open/resume, checks once, emits visible success once/failure always with neutral label while preserving internal codes | HTTP/SSE tests show no per-turn gate query and no LLM on blocked open; frontend tests show label/visibility; blocked by #93 |
| #97 | Stateless Resource Agent local lookup and tool contract | Adds Resource Agent runtime/tool, structured request/response, configurable model role/usage/events, deterministic lexical local search across scoped material | Tool calls through real graph return sufficient bounded cited results from local resources/glossary/pages/notes/records/pack/anchors/cards/artifacts; request excludes transcript; usage and activity recorded; blocked by #93 |
| #98 | Resource Agent web research and active-pack auto-commit | Adds search/fetch/read fallback with source identity/provenance, bounded excerpt persistence, Resource and active pack revision auto-commit, scope/failure rules | Success adds Resource/excerpt/cited claim/new revision preserving history and accepted by verifier; failure/auth/validation/off-topic make zero changes; multi-target/prerequisite boundaries and no new packs/subtopics verified; blocked by #97 |
