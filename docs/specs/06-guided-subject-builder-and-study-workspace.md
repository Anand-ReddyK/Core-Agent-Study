# Guided Subject Builder, Study Workspace & Agent Diagnostics

Tracking: [GitHub #42](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/42)

## Problem Statement

Learners are asked to define a Subject before they know what a useful path through it looks like. The current Builder collects a brief, searches once, and presents a large final form. It doesn't guide learners through one decision at a time, retain an editable draft across reloads, or help revise a Subject without risking existing study history. Search failures also don't reliably prevent model-only curriculum or Knowledge Pack drafts from being accepted.

Learn opens an empty chat even when the learner has explicitly started a session. Live study competes with history for space, the composer stays small, long replies interrupt the conversational pace, and a side question clutters the main explanation. Useful session outputs are difficult to find later. Timing counts idle time, and the verifier, initial prompt, and token/cache behavior are hard to inspect. Meanwhile, flat UI folders and large shared backend modules make these changes harder to isolate.

## Solution

Guide learners through sourced Subject creation in a chat with one editable proposal at a time and a synchronized, optional full-draft panel. Create the Subject only after explicit final review. Reuse the Builder for safe, reviewed edits to existing Subjects.

Give live Learn and Revise a focused workspace. Start Learn automatically once the Knowledge Pack gate passes, teach in manageable steps, and keep Side Questions in the same conversation while displaying them in a sidebar. Make completed Sessions, assessments, takeaways, and related study material easy to revisit. Expose day-to-day token and verifier status without crowding the chat, with more detail in Debug Mode. Reorganize affected code by feature while retaining shared infrastructure and test seams.

## User Stories

1. As a new learner, I want **New Subject** to open a chat immediately, so that I can describe what I want to learn without first completing a manual form.
2. As a learner, I want the Builder to probe what I know, why I am learning, and my intended depth one decision at a time, so that it can recommend a path I couldn't design alone.
3. As a learner, I want each assistant proposal to contain an editable form section, so that I can confirm, edit, decline, or discuss it directly.
4. As a learner, I want default **Base**, **Comfortable**, and **Expert** Mastery Milestones that I can rename, change, remove, or add to, so that the targets fit my Subject Goal.
5. As a learner, I want the Builder to ask about Study Cadence, including sessions per week, so that the plan fits my schedule.
6. As a learner, I want Topics and Subtopics proposed one at a time, so that I can inspect the route and its prerequisites without accepting a whole curriculum at once.
7. As a learner, I want an optional editable full-draft panel with the current proposal highlighted, so that I can see progress and revisit earlier values.
8. As a learner, I want edits in either view to appear in the other and reach the next agent turn, so that the Builder always works from my latest input.
9. As a learner, I want the Builder to explain why it recommends replacing an existing value and ask for approval, so that it can challenge a choice without overriding me.
10. As a learner, I want to resume a Subject Draft after closing or reloading and to keep edits made while a proposal is running, so that interruptions don't lose work.
11. As a learner, I want relevant web research during the discussion and sources beside the proposals they inform, so that I can judge the basis for the route.
12. As a learner, I want a clear Settings action when search fails and creation to remain blocked until sourcing succeeds, so that an incomplete model-only course isn't silently accepted.
13. As a learner, I want one final editable review and an explicit **Create Subject** action, so that per-section confirmations don't create a Subject prematurely.
14. As a learner, I want JSON Import and ordinary editing of existing Subjects to remain available, so that I can bring established material into the workbench or make direct changes.
15. As a learner, I want the edit Builder to know the decisions, reasons, and sources behind an existing Subject, so that it can make changes consistent with my original intent.
16. As a learner, I want a reviewable diff and a separate **Apply changes** action for AI edits, so that nothing moves in the live Subject before I approve it.
17. As a learner, I want the edit Builder to archive studied Subtopics instead of deleting their learning history, so that course changes don't erase prior work.
18. As a learner, I want Research to use material it actually read and retain the approval step, so that an ungrounded draft can't become an active Knowledge Pack.
19. As a learner, I want an approved Knowledge Pack to remain sufficient to start Learn if web search is temporarily unavailable, so that I can study already-grounded material.
20. As a learner, I want **Learn** to open an existing resumable session for the Subtopic or start a new one and teach immediately, so that I never need to send a placeholder message.
21. As a learner, I want a distraction-free workspace with timer, Pause/Resume, Stop reply, and End session, so that I can distinguish interrupting a reply from ending study.
22. As a learner, I want elapsed study time capped per reading and response interval, so that leaving my desk doesn't materially inflate the saved duration.
23. As a learner, I want a taller transcript and an input that grows upward to a limit, so that I can write a longer question and still see the lesson.
24. As a learner, I want Learn and Revise to teach one idea at a time with useful examples, so that the exchange feels like tutoring rather than a text dump.
25. As a learner, I want a **Continue** action when another lesson chunk is ready, so that I can move on without typing or losing the option to ask a question.
26. As a learner, I want headings to render in new and existing chat messages even when the model omitted a line break, so that explanations remain readable.
27. As a learner, I want proposed, approved, adjusted, and skipped assessments to appear in the timeline with expandable details, so that I can see what was recorded and why.
28. As a learner, I want generated Visual Artifacts and links to generated Lesson Pages to remain in the timeline after reload, so that I can revisit them in context.
29. As a learner, I want an expandable **Session Summary** with the recap, covered material, understanding, and difficulties on each completed session that has one, so that I can revisit its takeaways in history.
30. As a learner, I want a Subject-level place to browse Teaching Anchors and a separate editable Agent Notes view, so that reusable examples and working notes have clear homes.
31. As a learner, I want Lesson Pages to focus on revision material and link to relevant Teaching Anchors instead of embedding transcripts or summary sections, so that the same material isn't scattered across screens.
32. As a learner, I want to quote an entire response or selected text in a main-chat reply or a Side Question, so that I can point to the exact explanation I mean.
33. As a learner, I want Side Questions to have their own sidebar and clickable main-timeline marker, so that I can explore a point without cluttering the main explanation.
34. As a learner, I want the same tutor, model, context, provider session identity, and study tools in a Side Question, so that the explanation remains continuous and doesn't start a second provider conversation.
35. As a learner, I want the old sidebar to reopen read-only after my next successful main send, even in Sessions history, so that I can reread the detour without accidentally continuing it.
36. As a learner, I want an optional separate model for Side Question titles, with a title derived from my question if none is configured, so that naming doesn't require a large tutor call.
37. As a learner, I want to see the verifier's current stage and its result or a usable failure reason, so that I know whether a Learn reply has been checked.
38. As a learner, I want to keep talking while verification runs and see late results attached to the right reply, so that checking doesn't slow the lesson or quietly disappear.
39. As a maintainer, I want session-linked verifier diagnostics even when Debug Mode is off, so that rate limits, timeouts, and other failures can be investigated afterward.
40. As a learner, I want the exact opening Learn prompt in both raw form and readable, collapsible sections, so that I can see the rules and Topic Context that were actually sent.
41. As a learner, I want input tokens, output tokens, and cache percentage below the composer, so that I can see the reported usage for the latest tutor reply.
42. As a learner, I want detailed session usage charts split by provider, model, and agent role in Debug Mode, so that I can account for model switches and background calls.
43. As a learner, I want supported provider affinity identifiers to remain stable within my conversation, so that legitimate prompt caching has the best chance to work.
44. As a learner, I want long sessions to compact their model context while keeping the transcript and useful examples, so that I can keep studying beyond the normal prompt budget.
45. As a maintainer, I want editable response, timing, and compaction policies in one discoverable place, so that I can tune behavior without hunting for literals.
46. As a maintainer, I want feature-owned modules and small interfaces around shared runtime and provider capabilities, so that a change is local and callers don't need to know its implementation.

## Implementation Decisions

### Feature ownership and shared policy

- Use frontend route-level pages to compose feature-owned UI and loading for Subject authoring, live study, Sessions history, Coach, Artifacts/Lessons, curriculum, and Settings where touched. Keep generic UI and transport shared. Start with a behavior-preserving Subject authoring extraction; split live transcript rendering, stream/reconnect handling, and controls as that surface changes. Retain existing hash routes during moves and add an addressable live workspace as a product change.
- Give autonomous backend features ownership of their routes, graphs, and rules behind small interfaces. Keep FastAPI assembly, SQLite/migrations, checkpointer, SSE and run lifecycle, deterministic Topic Context, evidence, model resolution/adapters, and source acquisition shared. Reuse the existing factory and adapter patterns where behavior actually varies; avoid new indirection for single implementations. Existing HTTP/SSE contracts and sandboxed Visual Artifact rendering remain stable.
- Put response ranges, study-time budget, and compaction defaults in one discoverable editable application policy. Consolidate existing duplicates that represent the same rule, such as Study Cadence defaults and repeated review fallback values, as scoped behavior-preserving changes. Give search endpoint defaults one owner in acquisition/provider configuration. Keep unrelated thresholds independent even if their values match; leave protocol literals, styling, and unrelated infrastructure tuning with their owners.

### Grounded acquisition

- Reuse the existing configurable search and fetch infrastructure. Begin Builder research once the topic is clear and refresh it when scope changes materially; pass relevant fetched excerpts and provenance into the Builder. A working keyed provider and successfully read relevant source material are prerequisites to AI creation; unsuccessful background search leaves the draft usable but keeps **Create Subject** blocked and exposes retry and Search Settings. DuckDuckGo HTML fallback remains optional and cannot by itself satisfy the Builder gate.
- Research may use successfully fetched registered sources or approved local material even if live search is unavailable. A model-only draft is ineligible for pack activation; distinguish offered links from material actually read, and retain learner review and approval. Keep Learn's approved-ready-pack gate and offer Research for missing packs. Learn, Revise, and Interview do not gain general web browsing in this pack; show stale pack status explicitly in Revise. JSON Import is separate from AI creation.

### Subject Draft and Builder

- Use one persisted, revisioned **Subject Draft** separate from Subject and study-session records. Associate its conversation; restore it after reload. The optional left-hand full form and in-chat section cards bind to the same draft and proposals. Carry the latest values into each agent call. Provide one structured section per turn, or one Topic/Subtopic at a time for curriculum; the learner can still ask questions freely.
- Show pending changes in both views with accessible highlights. Existing values—including user-edited and previously confirmed values—are replaced only after explicit approval of the reasoned proposal. The learner may edit the proposed value, decline, or keep discussing. Concurrent edits take precedence over stale agent output; overlapping changes must be reviewed or regenerated. Goal/scope changes can mark dependent choices for re-review without deleting accepted work. Keep references consistent and revalidate the whole draft at submission.
- **Create Subject** is the only operation that promotes the final draft to a Subject; apply it atomically and make retries safe. Keep direct JSON Import and existing Subject settings. Store a concise creation handoff for the edit Builder: consequential choices, any reasons actually given, and source provenance for recommendations the learner accepted. Don't invent rationale or require a full decision log. A failed handoff generation must not undo successful creation.
- Reuse the Builder for existing Subjects, starting from the live configuration and handoff. Stage a diff; **Apply changes** explicitly commits it once, validates references and concurrent changes, and preserves Subject identity, learning records, and source links. Archive studied Subtopics rather than hard-deleting them. Research material factual additions before proposing them; purely organizational edits don't require new search.

### Live workspace, time, and pacing

- Live Learn/Revise uses a dedicated full-height workspace; Sessions is for history. Find an active/paused Learn session for the same Subject and target before creating a new one. Opening or reconnecting doesn't add a turn or replay the opener. For a new Learn session, load the approved pack and Topic Context and invoke the first tutor reply once, without a synthetic visible learner message. A closed session remains in history.
- Separate **Pause/Resume**, **Stop reply**, and **End session**. Pause preserves unused time allowance, Stop reply cancels generation, and End permanently closes and runs normal wrap-up. Use one authoritative clock across the main conversation and Side Questions. Credit active learner time after a tutor reply or assessment becomes visible, through the next learner action, a pause, end, or a fixed five-minute policy cap. Exclude initial model wait, preserve allowance through pause/reconnect, and don't count idle gaps or backfill after reopening. Freezing time doesn't end the session. Preserve old recorded totals.
- Keep the expanded transcript usable while the composer grows to a bounded height and then scrolls. Give Learn and Revise a compact teaching plan and a shared response budget: ordinarily 150–250 words, up to 350 for a worked example. Use meaningful breakpoints and an explicit continuation signal rather than guessing from prose. **Continue** advances a pending chunk through the normal turn path while free-form messages remain possible. Don't clip a streamed explanation mid-sentence to enforce the budget.
- Prevent malformed headings in new output and normalize the narrowly evidenced mid-line heading pattern in existing chat rendering, including the supplied GIL example. Keep stored message text intact and preserve literal code and Markdown semantics.

### Timeline, Sessions history, and study material

- Keep durable, ordered learner-visible events for assessed scores and generated Visual Artifacts/Lesson Pages. Assessments show pending, approved/adjusted or skipped status, proposed and recorded scores, calculated mastery and rationale where available; never write a scored assessment before approval. Persist artifact references and add a link only if a Lesson Page was generated. Reopening and reconnecting must not duplicate entries.
- Display the stored **Session Summary** with the originating completed session, using existing summary records and API. Show recap, covered, understood, and struggled sections; no fabricated summary if unavailable. Keep Teaching Anchors as their own reusable records, add a Subject browse view, and retain inline anchor cards. Agent Notes stay optional and editable rather than being filled automatically with session takeaways.
- Keep Lesson Pages as focused revision snapshots with subtopic explanation, Agent Notes, and sandboxed Visual Artifacts. Remove copied Recent Session Takeaways and full Teaching Anchor sections; link to relevant anchors instead. Bring previously saved pages and exports into line without deleting underlying summaries, anchors, notes, or artifacts. Browsing an absent Lesson Page must not generate one.

### Side Questions

- Keep one study session, one chronological model conversation/checkpoint, and one tutor provider session identity. Store the quote and presentation grouping durably on normal turns; do not filter those turns out of the model conversation, Session Summary when relevant, or normal study tools. Explicit model switches are still available; neither opening nor closing the sidebar selects another model.
- Support quoting a whole reply or an excerpt. A dedicated sidebar has its own composer and a clickable, short main-timeline marker. Serialize main/side sends through existing run and approval rules. On the next accepted main send, freeze the detour for new messages; a failed send doesn't freeze it. Reopen the same sidebar read-only from live chat or history with a clear explanation. The optional title helper uses its own provider/model setting and falls back to a title derived from the question without a call.

### Verification, usage, Debug Mode, and compaction

- Preserve the existing Learn verifier cadence for every eligible completed non-empty reply, including text before assessment interrupts. Persist per-turn stage/outcome and safe diagnostics even outside Debug Mode; show running, completed, and unavailable states with a useful failure reason. Keep it asynchronous and reconnectable. Late results attach to the original turn and corrections feed the first future eligible Learn turn that can use them; only consume a correction after it was supplied.
- Record provider-reported usage per model call, including tool rounds and session-associated background work. Distinguish absent/partial values from zero, normalize cached input across adapter conventions, and avoid double-counting streaming deltas. Below the composer show input, output, and cached-input percentage for the latest completed tutor reply. In Debug Mode show session totals/charts by provider, model, and role, including background work separately; only calculate cache percentage where the denominator and cached count are reported.
- Use supported, provider-scoped affinity identifiers without storing credentials or forwarding those identifiers across providers indiscriminately. Send the documented `CommandCode-Session-Id` on supported Command Code routes; use documented xAI Grok affinity if configured. Groq's cache is automatic on supported models. OpenCode documents `x-opencode-session` for Responses WebSocket; preserve compatible HTTP behavior without claiming documented HTTP affinity or replacing the transport just for this release. Keep identities stable for the main/side conversation and preserve per-call model attribution through switches. Cache reuse is measured, not assumed.
- Global Debug Mode exposes an opt-in snapshot of the exact opening Learn prompt from the model-call seam, with a raw view and readable collapsible sections, including agent rules, Subject Goal/Mastery Milestones, and supplied Topic Context. Make it accessible in the session inspector; never substitute a reconstruction from later data or capture credentials. Usage and verifier diagnostics are persisted independently of the prompt-capture toggle.
- Compact the **model input**, not the stored transcript, at safe turn boundaries. Start with an editable 150,000-input-token policy trigger, lowered for a known smaller model window with space reserved for output. Budget the next request, including system prompt, Topic Context, tools, and user input; conservatively handle missing window/usage metadata. Summarize old spans into current lesson position, progress, understanding, unresolved points, examples and commitments, and keep recent turns and paired tool exchanges intact. Don't compact in-flight work or pending assessment checkpoints. Keep session/checkpoint/provider identity, preserve full transcript and Side Question presentation, and report compaction usage separately. A compacted prefix can change provider cache reuse.

## Testing Decisions

- Use the workbench's highest existing seams: public FastAPI HTTP/SSE against temporary SQLite/checkpoint files, and the React route/workspace through its mocked HTTP/SSE client. Fake only external provider, search, and fetch boundaries in the backend. Assert user-visible outcomes, durable state and external request compatibility instead of wiring of private modules.
- Extend the existing onboarding/research flows for draft restoration, proposal conflicts and approval, latest edited values in the next request, grounding failures/retries, atomic create/apply, archived Subtopics, and approved pack availability offline.
- Extend existing readiness, session lifecycle, live run/reconnect, Learn/Revise, assessment, lesson, and transcript tests for start-once, measured time, continuation, historical Markdown, durable assessment/artifact/lesson events and summaries, and side group replay/freeze. Test idle caps and races with a controlled clock and duplicate/reordered deliveries.
- Extend verifier, provider/model, and streaming test seams for scoped affinity headers, absent/partial usage, per-call attribution across model changes, non-blocking verifier failure/recovery, exact opening prompt capture, and compacted requests that retain tool/approval invariants and leave history intact. UI tests exercise the footer, debug inspector, history, and accessible side-panel/composer behavior.
- Keep current public compatibility checks during each extraction. Run the backend suite and frontend typecheck, tests, and build in repo order; never use live workbench data in tests.

## Out of Scope

- A repo-wide rewrite, a new routing library, vector retrieval, or a replacement for the shared streaming, checkpoint, or provider infrastructure.
- General-purpose browsing inside Learn, Revise, or Interview, or allowing model-only Knowledge Pack activation.
- Creating separate model conversations, billing identities, or parallel study runs for Side Questions.
- Deleting transcript history during compaction, rewriting historical chat/notes for Markdown cleanup, or adding a study-time chart to Sessions.
- A billing engine, estimated dollar costs for providers that don't report costs, undocumented affinity guarantees, or forced provider endpoint migration.
- Automatically generating Agent Notes from every session or turning a Lesson Page into a transcript.

## Further Notes

- This pack builds on the existing workbench specs and the ADRs for deterministic Topic Context, Subject isolation, and sandboxed Visual Artifacts. Update domain docs when the Lesson Page presentation changes; the current definition still includes embedded Teaching Anchors.
- Where the interview left an exact default open, the spec uses the proposed fixed five-minute study cap, a 150k compaction trigger adjusted to model limits, and links to Teaching Anchors in Lesson Pages rather than embedded anchor sections.

## Implementation Tickets

| GitHub issue | Issue name | What it tackles | Considered done when |
|---|---|---|---|
| [#43](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/43) | Feature ownership and shared study policy | Behavior-preserving Subject authoring extraction, package/route conventions, and shared policy defaults. | The first feature has clear ownership, public contracts/tests still pass, and behavioral defaults have one owner without changing unrelated thresholds. |
| [#44](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/44) | Grounded Builder and Research acquisition | Search/fetch with provenance, strict AI creation and Knowledge Pack source gates, and honest offline/stale-pack behavior. | Unavailable search blocks AI creation with a recovery action, model-only packs cannot activate, real source material is reviewable, and approved packs remain usable offline. |
| [#45](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/45) | Conversational Subject Draft and creation | Persisted chat draft, inline proposal cards and full form, guiding conversation, final atomic creation and creation handoff. | Reload and concurrent edits preserve the same draft, existing values change only on approval, the next model call sees current edits, and Create Subject commits once. |
| [#46](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/46) | AI-assisted Subject editing | Reuse the Builder with creation context, source-backed changes, staged diffs, and history-preserving archival. | A reviewed diff applies atomically to the existing Subject and a removed studied Subtopic keeps its learning records. |
| [#47](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/47) | Focused study workspace and capped study time | Live Learn/Revise view, automatic Learn opening, session reuse, controls, and one bounded timer. | Learn opens once without a learner placeholder, lifecycle actions are distinct, and reconnect, pauses and idle time don't overcredit study time. |
| [#48](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/48) | Conversational pacing, Continue, and chat Markdown | Shared Learn/Revise chunk policy, continuation action, growing composer integration, and malformed heading rendering. | The tutor asks for continuation explicitly, sends bounded chunks without truncating display, and the supplied Markdown case renders correctly without rewriting the transcript. |
| [#49](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/49) | Durable study timeline and session takeaways | Assessment/artifact/Lesson Page events, summary history, Teaching Anchor browse view, and focused Lesson Pages. | Reopening shows the same timeline and recap, and saved Lesson Pages/exports no longer embed duplicated takeaways or full anchors. |
| [#50](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/50) | Quoting and same-conversation Side Questions | Quote selection, sidebar grouping, read-only historical replay, and optional title model. | Side turns keep identical study session/model context, normal tools and affinity; a successful main send freezes the original sidebar, which reopens from history. |
| [#51](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/51) | Live verifier status and durable diagnostics | Per-reply stages, failure details, late corrections, and durable outcomes. | Every eligible Learn reply can expose verifier progress/results without blocking chat; late and failed results remain inspectable after navigation. |
| [#52](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/52) | Provider affinity and model-call usage | Documented session headers, normalized usage persistence, and below-composer input/output/cache. | Provider contract tests verify scoped headers; the footer uses actual reported usage and retains attribution across model switches and auxiliary calls. |
| [#53](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/53) | Learn prompt inspector and session usage charts | Opt-in first-prompt capture and Debug Mode raw/rendered inspector with per-role/provider/model usage. | The inspector matches the opening request sent, and historical session charts distinguish tutor and background work, missing usage and real zeros. |
| [#54](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/54) | Long-session model context compaction | Editable threshold, model-aware budgeting, safe working-memory compaction, and reporting. | Long or smaller-model requests compact safely with examples and progress intact; prompts fit, tool approvals and full transcript survive, and compaction usage is separately attributable. |
