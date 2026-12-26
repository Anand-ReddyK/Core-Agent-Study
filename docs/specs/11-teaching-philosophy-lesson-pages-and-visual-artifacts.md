# Teaching Philosophy, Lesson Pages, and Proactive Visual Artifacts

Tracking: [GitHub #83](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/83) · Status: Ready for implementation · Child tickets: #99–#101

## Problem Statement

Learn and Revise sessions follow a chat checklist, but the teaching philosophy is not consistently expressed in the way outcomes and Plan Chunks cover knowledge and skills, how Lesson Pages are produced and used, or when Visual Artifacts are created. Lesson Pages currently auto-generate only when a target's mastery or last score is below threshold, overwrite prior content, and are not clearly treated as both learner refresher pages and compact agent reference material. Visual Artifacts remain mostly reactive even though proactive visual explanation and reuse would make lessons clearer.

## Solution

Adopt the teach-skill teaching stance in workbench terms: mission-tied, tightly scoped learning; knowledge acquired with minimal difficulty; skills built through retrieval, spacing, and tight feedback; short lessons that end in a tangible win and cite trusted sources. Make Intended Outcomes cover both observable skill performance and supporting knowledge, and add a `practice_feedback` Plan Chunk flow. Treat the existing **Lesson Page** as the learner-facing refresher/reference page for a subtopic and an on-demand compact reference the Resource Agent can read; refresh it after every completed Learn/Revise session, make the former threshold a remediation recommendation, and keep deeper agent grounding in Knowledge Packs, resource excerpts, Glossary, Agent Notes, Teaching Anchors, and Learning Records. Make Visual Artifact use proactive and reuse-first under the sandboxed contract.

## User Stories

1. As a learner, I want each lesson tied to my Mission and just challenging enough, so that I stay motivated and do not waste working memory on irrelevant detail.
2. As a learner, I want knowledge explained clearly first and then applied through retrieval or practice with immediate feedback, so that I build durable storage strength instead of only fluency.
3. As a learner, I want Intended Outcomes that describe observable performance and its supporting knowledge, so that I can tell what I should be able to do after a subtopic.
4. As a learner, I want Plan Chunks to include a skill-practice-with-feedback step when an outcome requires practice, so that explanation and application are both taught.
5. As a learner, I want quizzes/checks with neutral answer formatting and immediate feedback where applicable, so that formatting does not reveal answers and practice is effective.
6. As a learner, I want a Lesson Page available after every completed Learn/Revise session as a concise refresher of the subtopic explanation, notes/claims, misconceptions, glossary, artifact links, and anchor links, so that I can revisit what I learned without restarting a session.
7. As a learner, I want the old low-mastery threshold to recommend generating/refreshing a Lesson Page rather than being the only trigger, so that well-performing sessions still leave a refresher.
8. As a learner, I want Lesson Pages to show a primary source and citation links where available, so that I can trust and revisit the material.
9. As an agent, I want the Resource Agent to be able to read the Lesson Page as a compact recap when useful, while relying on Knowledge Packs and verified resources for deeper teaching, so that curated learner content and detailed grounding each serve their role.
10. As a learner, I want the agent to proactively use Visual Artifacts for multi-step mechanisms, comparisons, state changes, or after a re-teach fails when a visual would help, so that hard ideas become easier to understand.
11. As a learner, I want the agent to check for and reuse or update existing Visual Artifacts before creating a new one, so that lessons stay consistent and avoid duplicates.
12. As a learner, I want Visual Artifacts to remain sandboxed, reusable interactive components with shared styling, so that visuals stay safe and consistent.
13. As a learner, I want Lesson Pages and session history to link the Visual Artifacts and Teaching Anchors they reference, so that refreshers and live lessons connect.
14. As a learner, I want community/Wisdom resources offered only when relevant and respecting any opt-out, so that practical advice is available without pressure.
15. As a maintainer, I want Lesson Page generation on session close to be deterministic and able to refresh without duplicating timeline events, so that history stays clean.
16. As a maintainer, I want the teaching philosophy expressed in prompt/tool policy and tested through captured prompts and tool calls, not backend prose enforcement, so that behavior remains flexible.
17. As a maintainer, I want lesson/artifact changes to stay inside SQLite and sandboxed Visual Artifacts, so that ADR constraints are preserved.
18. As a maintainer, I want existing Lesson Pages, Visual Artifacts, and thresholds migrated/compatible, so that no learner work is lost.

## Implementation Decisions

- **Teaching stance:** Define shared static teaching rules for Learn/Revise covering: mission grounding; one tightly scoped win per chunk; explain knowledge with difficulty minimized then practice skill with retrieval/spacing and immediate feedback; fluency vs storage strength; use evidence from current chunk before moving on; cite source material and recommend one primary source when available; invite follow-up questions; respect subject Wisdom/Community opt-out; no backend prose enforcement. The prompt rebuild spec integrates these into the shared prompt and tool policy.
- **Outcomes covering knowledge and skills:** Keep Intended Outcomes as concise observable-performance statements, clarified to include both what the learner must explain/recognize (supporting knowledge) and what they must do (skill). Update Subject Builder outcome guidance and any validation/rendering so outcomes are not purely recall statements. No new per-outcome kind field or schema is required in this spec; agent plans may map each outcome to one or more chunks.
- **Plan Chunk flow extension:** Add `practice_feedback` as a Learn/Revise teaching chunk flow alongside `explain_then_check`, `ask_then_explain`, and `synthesis`. `practice_feedback` teaches or recalls minimal required knowledge, poses a concrete skill task/retrieval prompt, evaluates the learner response, gives immediate corrective feedback, and resolves only when the learner demonstrates the outcome; synthesis remains the mandatory final outcome-covering chunk. Validation/persistence lives in the session-runtime spec; this spec defines the flow contract.
- **Quiz/check fairness:** Where a check uses objective options, vary correct position and keep option length/format neutral with no formatting/order clues. Free-form checks remain allowed.
- **Lesson Page role:** Keep the existing `lesson_pages` table and learner-facing **Lesson Page** name. It is both the learner's refresher/reference page and a compact reference the Resource Agent may read on demand. Do not create a second heavier agent reference artifact; deeper agent material remains active Knowledge Pack claims, Resource excerpts, Glossary, Agent Notes, Teaching Anchors, Learning Records, and prerequisites.
- **Lesson Page refresh policy:** Refresh/generate the Lesson Page automatically after every completed Learn/Revise session for its target subtopics (not only below threshold), plus manual/agent refresh when requested. The previous mastery/last-score threshold becomes a remediation recommendation signal (for example to surface review/focus) rather than the sole generation gate. Overwrite remains one snapshot per subtopic, updated timestamp/reason; deterministic content includes description, active pack claims/outcomes, Agent Notes, open misconceptions, relevant glossary, up to existing artifact links, anchor links, primary source/citations when available, and refresh reason. Changing policy must not duplicate timeline Lesson Page events; dedupe/upsert existing event.
- **Lesson Page citation/source links:** Where active pack/Resource data provides source URLs/titles, render primary source and citation links in the refresher content. Keep safe URL handling and avoid exposing internal prompt/tool names.
- **Visual Artifacts proactive policy:** Keep `visualize` and `reference_visual_artifact` tools and the sandboxed iframe contract. Update tool descriptions/static prompt rules: proactively consider/create/reference a Visual Artifact for multi-step mechanisms, state transitions, comparisons, or after a wrong-answer re-teach when a visual clarifies; always look for/reuse an existing relevant artifact first; update existing artifact by ID when improving; provide concise concept prompt and explicit `subtopic_id` for multi-target sessions; keep artifacts reusable and shared CSS tokens enabled. No backend forced generation; tests assert prompt/tool policy and captured scripted tool behavior, plus reuse/reference behavior.
- **References and reusable assets:** Lesson Page artifact links and existing shared CSS tokens serve as reusable visual components; no filesystem assets/reference/lesson directory. Visual Artifact content remains in SQLite and sandboxed iframe.
- **Compatibility:** Existing Lesson Pages remain readable; threshold policy reads remain compatible/default changed as described; existing Visual Artifacts remain; timeline events dedupe on refresh; no data loss.

## Testing Decisions

- Test HTTP/API and session-close seams with temporary SQLite and fake chat/resource boundaries; test React Lesson Page/history views through mocked clients. No live databases.
- Lesson Page tests: completed Learn/Revise session refresh above and below threshold, manual refresh, content includes refreshed claims/notes/glossary/artifacts/anchors/citations, overwrite updates timestamp/reason, timeline event dedupes, legacy pages readable, Resource Agent can lookup/read Page.
- Plan flow/outcome tests: Subject Builder outcome guidance captures knowledge+skill language; flow validation accepts `practice_feedback` and rejects wrong mode/synthesis placement in the runtime seam; prompt capture includes objective check fairness and teaching stance rules.
- Visual Artifact tests: captured Learn/Revise prompt/tool descriptions require proactive/reuse-first behavior; scripted tool calls reference/update existing vs create new; sandboxed iframe contract and shared style flag preserved; Resource Agent lookup can retrieve artifact references.
- Prior art: existing lesson-page generation tests, live-study/prompt tests, Subject Builder curriculum/outcome tests, Visual Artifact/visualize tests, timeline tests.

## Out of Scope

- No filesystem HTML lesson/reference/asset file model or CLI opening.
- No separate heavier agent reference document.
- No mandatory backend trigger that forces Visual Artifact generation.
- No Lesson Page history/version archive beyond current overwrite snapshot in this spec.
- No change to Teaching Plan storage/tools/SSE/UI (later session/UI specs) beyond defining the new flow.
- No whole prompt rewrite/writing rules in this spec; that belongs to the runtime prompt spec.

## Further Notes

- This spec maps teach concepts to workbench artifacts: a live session/chunk is the lesson; a Lesson Page is the learner refresher and compact reference; a Visual Artifact is a reusable component; deeper grounding stays in Knowledge Packs, Resource excerpts, Glossary, Notes, Anchors, and Learning Records.
- Lesson Page refresh policy supersedes the earlier conditional generation behavior; keep threshold as a recommendation only.

## Reliability integration

Run teaching policy independently. Refresh and artifact mutations use the shared replay safeguards. Keep strict criticism upstream; #117 remains deferred.

- **#99:** Keep teaching flexible. Use grounded context, ask Resource Agent for missing facts and mark uncertainty. Keep practice diagnostic; avoid mandatory per-claim scoring (#117). Captured teaching and Builder policies distinguish practice from formal scoring and avoid invented facts.
- **#100:** Use a revision-bound operation per session close and subtopic. Separate primary close from secondary refresh. Replay emits one timeline result; failed refresh preserves the closed session and previous valid Lesson Page with visible staleness. Unread sources never become citations. Additional blockers: #138.
- **#101:** Use operation receipts on create/update, current revisions on edits and the existing sandbox on every render. Interrupted create resumes once, stale update preserves newer work and cross-subject reference is rejected. Additional blockers: #123.

Before implementation, inspect [primary reference](https://docs.langchain.com/oss/python/langgraph/interrupts) and [worked example or guidance](https://www.sqlite.org/atomiccommit.html). Compare SQLite commit boundaries with interrupt replay. Test the gap between separate stores instead of assuming a shared transaction.

## Implementation Tickets

| GitHub issue | Issue name | What it tackles | Considered done when |
|---|---|---|---|
| #99 | Teaching stance, knowledge-plus-skill outcome guidance, and `practice_feedback` flow contract | Adds shared teaching-policy definitions, Subject Builder outcome guidance, quiz fairness rule, and `practice_feedback` flow contract/validation hook | Outcome guidance/status tests cover knowledge+skill statements; flow contract tests accept `practice_feedback` and mode rules; captured prompt/tool policy tests show stance and fairness rules; blocked by spec 10 completion. Captured teaching and Builder policies distinguish practice from formal scoring and avoid invented facts. |
| #100 | Lesson Page refresher refresh policy and citations | Refreshes Lesson Page after every completed Learn/Revise session, turns threshold into remediation recommendation, adds source/citation/primary-source rendering, dedupes timeline events, preserves legacy pages | Temporary-SQLite and session-close tests cover refresh above/below threshold, manual refresh, artifact/anchor/citation content, timeline dedupe, Resource Agent retrieval; React refresher view tests pass; blocked by #99. Replay emits one timeline result; failed refresh preserves the closed session and previous valid Lesson Page with visible staleness. Unread sources never become citations. |
| #101 | Proactive, reuse-first Visual Artifact policy | Updates tool descriptions/static prompt rules for proactive visual use and reuse/update-first while keeping sandbox/shared styles | Captured prompt/tool-policy tests and scripted create/update/reference scenarios pass; sandbox contract and existing visual tests remain green; blocked by #99. Interrupted create resumes once, stale update preserves newer work and cross-subject reference is rejected. |
