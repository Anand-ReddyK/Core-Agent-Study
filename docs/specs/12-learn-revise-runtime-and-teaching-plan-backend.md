# Learn/Revise Session Runtime, Teaching Plan Backend, and Shared Prompt Rebuild

Tracking: [GitHub #84](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/84) · Status: Ready for implementation · Child tickets: #102–#106

## Problem Statement

Learn and Revise lack an explicit, agent-owned session flow tied to Intended Outcomes. The prompt asks for a loose compact plan, but plan state is unstated, unowned, invisible, and not tied to subtopic outcomes. Agents improvise when to check, probe, re-teach, answer a blank, handle a detour, or finish. Internal vocabulary such as Knowledge Pack and Topic Context can leak into learner replies. Revise opens empty and lacks the readiness gate Learn has, so it can start against stale material. Continue can appear alongside a question. The backend has no plan tool, no SSE teaching-plan event, and compaction can lose plan position. Missing-fact source work must now use the Resource Agent from the context spec rather than a separate one-off research tool.

## Solution

Give every Learn and Revise session one agent-owned **Teaching Plan** built from target Intended Outcomes, stored in the session, bounded to at most eight Plan Chunks with one mandatory final synthesis chunk, and updated only through appended study tools. Expose the normalized plan on session reads and SSE after persistence. Keep plan data at conversation tail, never in the frozen prefix. Rebuild the shared Learn/Revise teaching prompt around fixed flows, endings, tool policy, neutral learner language, and writing rules. Add `practice_feedback` and keep probe/re-teach/blank/detour/synthesis rules prompt-only. Preserve plan state through deterministic compaction snapshots. Give Revise the shared readiness gate and an opener for fresh sessions, with plain blocked wording. Replace missing-fact research with Resource Agent tool use. The read-only plan UI is a separate spec.

## User Stories

1. As a learner, I want Learn and Revise to build one visible Teaching Plan from target Intended Outcomes, so that I see what the session will cover.
2. As a learner, I want at most eight Plan Chunks with a final synthesis chunk covering all outcomes, so that a session stays bounded and connected.
3. As a learner, I want completed chunks to remain done and unchanged when pending chunks are added, removed, or reordered, so that progress is never lost.
4. As a learner, I want plan updates appended as tool calls at the conversation tail, so that prompt caching stays intact and the plan is not injected into the frozen prefix.
5. As a learner, I want Learn to teach a chunk then ask a check, and Revise to ask retrieval first then explain, with a practice-feedback flow for skill outcomes, so that each chunk has a clear teaching and evidence loop.
6. As a learner, I want a shallow answer to receive one targeted probe, a wrong answer to get re-teach through the stored Teaching Anchor plus one simpler check, a missed simpler check answered directly, and “I don’t know” answered directly, so that confusion does not trap the lesson.
7. As a learner, I want an off-plan question answered and the same breakpoint restored without changing the plan, so that detours do not derail the route.
8. As a learner, I want Continue to appear only when a long explanation is split within one chunk, never with a question or at a chunk boundary, so that Continue never competes with a check.
9. As a learner, I want every session to end with one synthesis check covering the whole session, and a miss to point to the weak chunk without reopening all chunks, so that revision stays useful.
10. As a learner, I want chunk checks, probes, and synthesis to remain diagnostic and non-scoring, with one eligible formal assessment recorded automatically after a clean synthesis and an actual answer, so that practice does not silently change mastery.
11. As a learner, I want both Learn and Revise to open immediately without a placeholder learner message, with Learn starting the first chunk and Revise starting a retrieval question, so that starting is fast.
12. As a learner, I want both Learn and Revise blocked when the target subtopic lacks active non-expired source material, with plain wording telling me to run research for the named topic, so that I never start from stale or missing ground truth.
13. As a learner, I want reopening an already-open fresh Revise session to not duplicate its opener, so that reconnect and reload are safe.
14. As a learner, I want learner-facing replies never to mention Knowledge Pack, Topic Context, prompts, system rules, tools, source search, or internal context, so that the lesson reads like a tutor.
15. As a learner, I want all learner-facing replies to follow the writing rules for direct, clean prose, so that explanations are easy to read.
16. As a learner, I want the agent to use Resource Agent for missing related facts and to use existing study tools at meaningful moments, so that material, anchors, notes, glossary, cards, visuals, and assessments accumulate appropriately.
17. As a learner, I want glossary terms promoted only after understanding and Visual Artifacts used proactively, so that session behavior follows the teaching model.
18. As a learner, I want Teaching Plan state and completion to survive session summary generation and context compaction, so that long sessions keep their position.
19. As a learner, I want my plan tools to reject invalid chunks, unknown outcomes, over-cap plans, wrong flows, missing/misplaced synthesis, duplicate IDs, edits/drops of completed chunks, and stale completion without corrupting state, so that the plan stays trustworthy.
20. As a learner, I want compact tool acknowledgements instead of full plan echoes, so that repeated updates do not bloat context.
21. As a maintainer, I want one shared Learn/Revise teaching prompt contract and flow validation, so that rules do not drift.
22. As a maintainer, I want the Teaching Plan stored in session records, normalized statuses derived rather than persisted, exposed on session/turns reads and SSE after persistence, so that reload/resume/history work consistently.
23. As a maintainer, I want deterministic compaction snapshot sourced from stored plan data rather than the summarizer model, refreshed only when compaction rewrites working memory and counted in budget, so that plan state cannot disappear.
24. As a maintainer, I want `opener: true` accepted only for fresh active/resumable Learn/Revise sessions with empty message and rejected otherwise, so that API behavior is safe.
25. As a maintainer, I want external behavior tested at HTTP/SSE and React workspace seams with temporary state and fake models, so that runtime contracts are verified.

## Implementation Decisions

### Teaching Plan domain and tools

- Store one Teaching Plan per Learn/Revise session in the session record: revision number, ordered chunks with stable ID/title/flow/outcome IDs, and completion set plus skipped and blocked reasons. Derive shared normalized status (Completed, Skipped, Blocked, In progress for the current eligible chunk, otherwise Not started), current chunk ID, and revision; never persist a separate current status.
- Allowed flows: `explain_then_check`, `practice_feedback`, and `synthesis` for Learn; `ask_then_explain`, `practice_feedback`, and `synthesis` for Revise. Validation requires at least one teaching/retrieval chunk, exactly one synthesis chunk last, unique chunk IDs, valid active target-subtopic Intended Outcome IDs, at most eight chunks total including completed, and synthesis outcomes covering every outcome used elsewhere. Default one chunk per outcome; at most two only for two distinct mechanisms.
- Add study tools `save_teaching_plan` (create/replace whole plan without statuses; compact acknowledgement with revision/current chunk ID) and `update_plan_chunk` (resolve the current chunk, record a skip or blocker with reason, or clear a resolved blocker; replay by operation ID; reject stale/non-current). Validation errors are structured tool errors and leave previous plan/state intact.
- Replacement may add/remove/reorder pending chunks but must preserve completed chunks unchanged with stable IDs and cannot edit/drop completed chunks. Only tools mutate plans; no REST plan edit endpoint. Side Questions share tools/rules without special plan tool.
- Plan changes append tool calls/results at conversation tail; do not inject live plan into frozen system prompt. Static prompt/tool descriptions carry plan rules.
- Expose normalized latest plan on session and turns reads. After successful plan persistence emit SSE `teaching_plan` carrying normalized latest plan; add to frontend SSE known-event whitelist and typed stream contract from PR #78.

### Compaction snapshot

- Add deterministic `## Teaching Plan` snapshot to compacted working memory sourced directly from stored session plan: revision, ordered chunk IDs/titles/outcome IDs/flows/derived statuses, current chunk ID. Deterministic fallback includes same snapshot. Refresh only when compaction rewrites working memory; routine plan updates between compactions stay at tail and never rewrite compacted summary/frozen prefix. Old snapshots must not accumulate; snapshot tokens count in compaction budget. Do not rely on summarizer model.

### Flows, endings, and Continue

- Learn uses `explain_then_check`/`practice_feedback`/`synthesis`: teach one chunk within editable response budget, ask one check/practice prompt at chunk end, evaluate and resolve/re-teach. Revise uses `ask_then_explain`/`practice_feedback`/`synthesis`: retrieval/practice prompt first, then evaluate/resolve/probe/re-teach. Every chunk ends in check/retrieval resolution, not Continue.
- Continue marker `[[continue]]` appears only inside one chunk when an explanation exceeds budget and is split across multiple explanation-only replies. Never emit with a question, while a question is open, on final part, or at chunk boundary. Keep prompt-only; no backend prose classification or stripping; preserve existing frontend marker hiding/Continue action.
- Rules: shallow answer gets one targeted probe then resolves or re-teaches; wrong answer re-teaches via stored Teaching Anchor or concrete example and asks one simpler check; missed simpler check gets direct answer and resolves; “I don’t know” gets direct answer and resolves; off-plan question answered and same breakpoint restored without plan change. Resolve marks current chunk done via tool and moves to next.
- Synthesis final chunk: Learn asks question connecting at least two chunks; Revise asks one overall retrieval question. Miss states correct connection, points to weak chunk, no reopening. Mark synthesis done after handling.
- Chunk checks/probes/synthesis diagnostic non-scoring. After synthesis resolved, offer exactly one separate scored question; record the resulting eligible answer automatically, visibly and once without confirmation only when every chunk resolved without a re-teach after wrong/blank; one clean shallow probe allowed. Otherwise no scored assessment.
- Keep response budget driven by editable response policy; keep session summaries, anchors, notes, glossary, cards, visual artifacts, assessment tools working. Tool policy updated for spec 08 glossary promotion, spec 10 Resource Agent missing-fact calls, spec 11 proactive visuals/Lesson pages. Scored assessment only after clean synthesis; diagnostic checks record nothing. Flashcards at most one per chunk after answer seen; anchors as ideas arise; notes after resolve/correction; glossary promotion after understanding.

### Shared prompt rebuild and writing rules

- Build one shared Learn/Revise teaching prompt contract (role/opening; private plan rules/tool contract; fixed flows/endings; grounding/missing-fact Resource Agent rules; tool policy; pacing/format; writing rules; neutral language). Learn opener creates plan and teaches first chunk; Revise opener creates plan and asks first retrieval question; neither waits for learner message.
- Add writing rules to shared prompt for every learner-facing reply: Rule 3 no trailing “-ing” phrases adding no fact; Rule 5 no vague attributions; Rule 7 ban list additionally/crucial/delve/enhance/foster/landscape/pivotal/showcase/testament/underscore/vibrant; Rule 8 say is/has not serves as/stands as/boasts/features; Rule 9 no “not just X, but Y”; Rule 10 no forced threes; Rule 11 one name per thing; Rule 12 no “from X to Y” without real scale; Rule 13 no em/en dashes or hyphen-as-dash and no parentheses in place; Rule 14 colon only before list/example; Rule 15 don't bold all proper nouns/acronyms; Rule 16 no bold label colon restating line; Rule 17 sentence-case headings; Rule 18 no decorative emojis; Rule 19 straight quotes; Rule 20 no chatbot phrases; Rule 22 no praise/agreement openers; Rule 23 cut filler; Rule 24 one hedge max “may”; Rule 25 no generic conclusions; Rule 26 no abstract metaphor nouns (substrate/wedge/vector/nexus/primitive/harness/surface/scaffolding/paradigm/ratchet/north star/flywheel); Rule 27 say what it does not how it feels; Rule 28 one idea per sentence; Rule 29 active voice; Rule 30 cut adverbs/use stronger verb/give number; Rule 31 plain word “use” not utilize/leverage; Rule 32 no metaphor/aphorism/personified code/figurative verb; Rule 33 whole sentences/articles/verbs, spell arrows/abbreviations. Keep Markdown clean: own-line headings with blank line, literal code fenced/inline, straight quotes, no internal labels.
- Hard rule: learner-facing text never mentions Knowledge Pack, Topic Context, prompt, system rules, tools, source search, or internal context. Neutralize source labels/wording/verification pointers to “provided/source material”; remove Revise stale-pack status instruction because session gate blocks stale packs. No internal labels in replies.
- Keep prompt capture/prompt inspector compatible with collapsible sections/redaction; plan dynamic data stays tail.

### Revise opener and shared readiness gate

- Extend Learn's readiness gate behavior (from spec 10) to Revise before any model call; missing/expired pack or empty targets blocks with no LLM call. Keep internal `pack_missing` code/stage names; shared plain blocked reply says the subtopic needs current source material and to run research for the named topic then start again; no internal jargon.
- `opener: true` allowed for fresh Learn/Revise sessions: open active/resumable sessions, modes Learn/Revise, empty message; reject closed sessions, sessions with turns, other modes. Reopening/reconnecting an already-opened session adds no turn/no duplicate opener. Update validation wording to be mode-neutral.
- Frontend live workspace auto-opens fresh active Learn/Revise under current Learn guard: no loaded turns, no pending interrupt, no active run, provider/model ready; never auto-opens histories/with turns. Gated opener streams/persists plain blocked reply once; repeat opener rejected. Revise stale status no longer reaches agent; history remains readable.

### Missing-fact and tool integration

- Remove separate missing-fact `research_topic_source` from this runtime spec; Learn/Revise use `consult_resource_agent` from spec 10 for missing facts and local detail. Prompt policy states tool only for active subtopic learning needs; off-topic no material changes; failure plain cannot verify.

## Testing Decisions

- Test external behavior at public HTTP/SSE seams against temporary SQLite/checkpoint files with fake chat models capturing prompts and scripted tool calls; fake external search/fetch/provider only. Test React workspace/SSE through mocked client. Never use live databases.
- Plan tests: scripted tool calls create/replace/update via real graphs; assert persisted normalized plan/current derivation/completion, stable IDs across replacement, rejected invalid flows/outcomes/synthesis/cap/duplicates/completed edits/stale updates leave state intact, compact acknowledgements, session/turns reads, SSE event after persistence, reload/resume, frontend SSE whitelist/type.
- Prompt tests: captured Learn/Revise prompts contain all plan/flow/ending/probe/re-teach/blank/detour/synthesis/Continue-only/tool-policy/writing/neutral rules; plan not injected into frozen prefix while tool calls tail; no internal vocabulary; response policy override still works; Topic Context/verification wording neutral; prompt inspector sections.
- Compaction tests: scripted plan tool call + compacted turn shows deterministic snapshot in working memory with statuses/current; fallback includes it; no duplicate across repeated compaction; budget includes snapshot; frozen prefix unchanged; later plan updates append tail without mutating summary.
- Opener/gate tests: fresh Learn/Revise opener starts once with retrieval/first chunk; replay/reconnect no duplicate; blocked opener missing/expired no LLM, plain wording shared, streams/persists once, repeat rejected; non-opener sessions work; React auto-open guard tests; stale Revise test replaced.
- Tool policy/flow tests: scripted practice_feedback, glossary promotion, Resource Agent missing fact, visual proactive, assessment only after clean synthesis; no backend Continue guard.
- Prior art: existing Learn/Revise HTTP/SSE tests, compaction/policy tests, prompt-inspector/live study workspace tests, scripted fake-model harnesses.

## Out of Scope

- Read-only Teaching Plan to-do UI/history (separate UI spec).
- No backend Continue/question prose guard/classification.
- No learner-editable plan UI or REST plan mutation.
- No Teaching Plan tools for coach/interview/study/visualize; their own progress projections remain separate.
- No separate missing-fact research tool; Resource Agent owns it.
- No new provider/search adapters; reuse existing search/fetch/source identity/read provenance.
- No archived subject cleanup, Builder bloat, or broader diagnostics.
- No reopening completed chunks or probes beyond single-probe rule.

## Further Notes

- This spec is the successor of the retired Learning/Teaching Plan backend portion of old spec 07; old issues #72–#77 are superseded across specs 08–14.
- Frozen prefix work from spec 10 must precede implementation; plan data never enters the prefix. Compaction snapshot refresh remains tied only to compaction rewrites.
- Resource Agent result is the grounding path for new missing facts; verifier accepts newly committed active revision next turn via spec 10 behavior.

## Reliability integration

Build on shared execution, progress, interaction and assessment contracts. A skipped required outcome blocks a clean synthesis until covered by a replacement. Blocked chunks resume only after their prerequisite is met. Use typed signals for learner interactions; flow selection remains prompt-driven.

- **#102:** Adapt the shared progress projection to Teaching Plans. Reuse run receipts and revision checks; keep teaching constraints domain-owned. Test five derived states including blocked and skipped reasons; duplicate delivery is inert, skipped work cannot satisfy synthesis and stale updates emit no success. Additional blockers: #146, #131.
- **#103:** Project one persisted revision through reads and teaching_plan SSE, using shared sequence and gap recovery. Duplicated and reordered frames converge to the stored revision on reconnect without resending a turn.
- **#104:** Use typed check, probe and assessment interactions. Avoid strict teaching claim gates. Use the Resource Agent for missing support. Only eligible answered formal assessments record once without approval, visibly in the session panel. Detours restore pending questions; diagnostic responses never score.
- **#105:** Share readiness for active current agent-verified or valid legacy approved revisions. Fence concurrent opener attempts. Concurrent reload and resume show one opener. Missing, stale or unverified evidence causes zero model calls.
- **#106:** Include revision, skipped and blocked reasons and outstanding interaction identity in deterministic snapshots. Keep later changes at tail. Normal and fallback compaction preserve the detour position, avoid duplication and leave frozen bytes unchanged. Additional blockers: #104.

Before implementation, inspect [primary reference](https://html.spec.whatwg.org/multipage/server-sent-events.html) and [worked example or guidance](https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents). Borrow durable milestones and resumption, using domain records instead of progress files. Apply SSE cursor semantics explicitly for streamed HTTP clients.

## Implementation Tickets

| GitHub issue | Issue name | What it tackles | Considered done when |
|---|---|---|---|
| #102 | Teaching Plan persistence, validation, and plan tools | Adds session plan storage, normalization/status derivation, save/replace/update tools, immutable completed chunks, caps/outcome/flow/synthesis validation, compact acknowledgements | HTTP/SSE scripted graph tests cover create/replace/update/rejections/state intact/status derivation/compact ack; schema migration and session persistence updated; blocked by spec 11 completion. Test five derived states including blocked and skipped reasons; duplicate delivery is inert, skipped work cannot satisfy synthesis and stale updates emit no success. |
| #103 | Plan session/turns read contract and SSE event | Exposes normalized plan on session/turns reads and emits SSE `teaching_plan` after persistence; updates frontend known-event/typed stream handling | HTTP/SSE tests assert read payloads, event timing/order/no event on rejection, reload/resume; frontend event contract tests pass; blocked by #102. Duplicated and reordered frames converge to the stored revision on reconnect without resending a turn. |
| #104 | Shared Learn/Revise prompt rebuild, flows, writing rules, and tool policy | Rewrites shared prompt contract for plan/flows/endings/writing/neutral/tool policy; integrates Resource Agent, glossary promotion, visuals, assessment rule | Captured prompts for Learn/Revise contain every required rule and neutral wording; plan not in prefix; response budget override works; prompt inspector compatible; blocked by #103. Only eligible answered formal assessments record once without approval, visibly in the session panel. Detours restore pending questions; diagnostic responses never score. |
| #105 | Revise opener and shared readiness gate | Extends readiness gate/opener to fresh Learn/Revise sessions, shared plain blocked reply, replay safety, frontend auto-open guard | HTTP/SSE opener/gate tests and React guard tests pass with no LLM on blocked open, opener once, replay no duplicate, stale Revise test replaced; blocked by #104. Concurrent reload and resume show one opener. Missing, stale or unverified evidence causes zero model calls. |
| #106 | Deterministic Teaching Plan compaction snapshot | Adds stored-plan `## Teaching Plan` snapshot to generated/fallback compaction working memory with refresh/no-duplication/budget/frozen-prefix invariants | Compaction HTTP/SSE tests assert snapshot statuses/current, fallback, repeated compaction no duplication, budget count, prefix immutability, tail updates after compaction; blocked by #103. Normal and fallback compaction preserve the detour position, avoid duplication and leave frozen bytes unchanged. |
