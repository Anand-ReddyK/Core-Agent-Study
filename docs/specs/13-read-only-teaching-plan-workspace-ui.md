# Read-Only Teaching Plan Workspace UI and History

Tracking: [GitHub #85](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/85) · Status: Ready for implementation · Child tickets: #107–#108

## Problem Statement

The backend Teaching Plan is invisible to the learner. The learner cannot see the session checklist, current chunk, completed progress, or supporting Intended Outcome while studying, and cannot revisit the latest plan in session history. The UI must stay read-only so the agent remains the single owner of plan structure/progress, and must fit the post-PR-#78 session workspace layout without pushing the composer off-screen.

## Solution

Show the latest normalized Teaching Plan as a read-only to-do list in the live Learn/Revise session workspace and read-only in session history when a plan exists. Rows show chunk title, supporting Intended Outcome text, and all five shared progress states; completed chunks keep checks across plan replacements. Update live from SSE `teaching_plan` events and reload from session/turns responses on reconnect/resume. Show nothing for legacy sessions without a plan.

## User Stories

1. As a learner, I want to see the latest Teaching Plan in my Learn/Revise workspace, so that I know the lesson route.
2. As a learner, I want rows to show each chunk title and supporting Intended Outcome text, so that I connect steps to what I should be able to do.
3. As a learner, I want done rows checked and styled complete, the current row highlighted and labelled current in text/accessibility, and pending rows visible in order, so that I can see where I am.
4. As a learner, I want plan updates to appear live after the agent changes it, without reloading the page, so that progress stays current.
5. As a learner, I want completed ticks preserved when pending chunks are added, removed, or reordered, so that progress is never lost.
6. As a learner, I want a complete state when all chunks are done, so that session completion is clear.
7. As a learner, I want reload/reconnect/resume to restore the same plan position, so that I can return safely.
8. As a learner, I want the plan read-only with no checkboxes, drag handles, reorder buttons, or edit actions, so that the agent remains plan owner; I can ask in chat to change pending chunks.
9. As a learner, I want the plan panel to stay inside the workspace layout and scroll area so that the composer remains reachable and the page does not gain page-level scrolling.
10. As a learner, I want plain accessible list semantics, keyboard-safe read-only content, status conveyed by text and styling, so that the plan works with assistive technology.
11. As a learner, I want session history to show the latest read-only plan when one exists, so that I can review the route taken later.
12. As a learner, I want legacy/planless sessions to show nothing rather than a fabricated plan, so that old sessions stay clean.
13. As a maintainer, I want the panel to integrate with the post-PR-#78 shared session/inspector components without regressing usage/debug UI, so that maintenance stays clean.
14. As a maintainer, I want typecript-typed plan data from the session/SSE contract and mocked-client React tests, so that UI behavior is verifiable without live backend.

## Implementation Decisions

- Extend frontend session/turns types with normalized plan payload from the runtime spec: revision, current chunk ID, ordered chunks with ID/title/flow/outcome IDs/derived status, and outcome text/display mapping from session data. The UI renders chunk title and supporting Intended Outcome text per row; outcome text must come from the same target subtopic data, not hardcoded labels.
- Render a read-only to-do panel in the live Learn/Revise workspace, placed within existing layout/scroll container (integrated with current session chat/workspace structure after PR #78, not the earlier inline layout). It must not create page-level scrolling or hide the composer for long plans.
- Rows are semantic list items (`list`/`list-item` semantics or equivalent accessible structure). Status is conveyed by visible text/accessible label plus styling: Completed with a check, In progress highlighted, Not started in order, Skipped and Blocked with reasons. Complete plan shows a complete status label when all chunks done.
- No checkboxes, input controls, drag handles, reorder controls, or mutation endpoints/buttons. Learner requests plan changes in chat.
- On SSE `teaching_plan` event, replace visible plan with latest normalized payload; stable chunk IDs preserve done ticks. On reconnect/resume and initial load, read plan from session/turns response. Ignore malformed/stale events safely; event ordering handled by existing stream client.
- History/session view renders the latest stored plan read-only when present; legacy/empty sessions show no panel. No fabricated fallback plan.
- Keep existing usage/debug inspector components extracted by PR #78 working; tests cover no regressions in shared session workspace.

## Testing Decisions

- Test React session workspace and history views at mocked HTTP/SSE client seam (fake session/turns responses and SSE event streams). Do not require live backend; use temporary backend state only if an integration check is added.
- Assert initial plan rendering from session/turns reads; title/outcome/status text; five-state styling/accessibility labels; complete state; replacement preserves done ticks; SSE live updates without reload; reconnect/resume restores; history read-only; legacy no-plan renders nothing; no checkboxes/buttons/drag controls; long plan composer visible/no page-level scroll; keyboard/accessibility semantics.
- Prior art: existing live-study workspace tests, session chat/workspace mocked-client tests, PR #78 shared session/inspector and usage-footer tests, timeline/history tests.

## Out of Scope

- No plan editing, checkboxes, drag/drop, reordering controls, or REST plan mutation endpoints.
- No learner-facing plan creation or direct check-off.
- No redesign of session history beyond showing the latest plan read-only.
- No backend plan persistence/SSE emission (runtime spec).
- Other workflows use their own adapters to the shared list; this ticket covers only Learn/Revise.

## Further Notes

- Depends on runtime spec session/turns/SSE plan contract and PR #78 component refactor. The panel is read-only; learner asks the agent in chat to skip/reorder/add pending chunks.

## Reliability integration

Reuse the shared five-state progress list and typed interactions. Preserve the Teaching Plan as the teaching-specific adapter. A history view cannot send a response.

- **#107:** Reuse the shared progress list, mapping Intended Outcomes and status reasons. Keep interactive question controls outside the read-only plan. All five states are accessible; a pending question suppresses Continue, the composer stays reachable and assessment receipts are visible.
- **#108:** Restore plans and interaction history from authoritative reads, distinguishing live pending questions from past decisions. Reconnect resolves gaps without duplicating responses. History never offers actionable old controls; planless history stays empty.

Before implementation, inspect [primary reference](https://docs.langchain.com/oss/python/langgraph/interrupts) and [worked example or guidance](https://www.w3.org/WAI/tutorials/forms/notifications/). Study accessible feedback and focus. Persist interaction state separately from ephemeral notifications.

## Implementation Tickets

| GitHub issue | Issue name | What it tackles | Considered done when |
|---|---|---|---|
| #107 | Live Teaching Plan to-do panel and SSE updates | Adds typed plan data, read-only live panel, row statuses/outcome text, SSE replacement with stable-id ticks, complete state, layout/composer/accessibility behavior | Mocked-client React tests cover initial load, SSE live update, replacement tick preservation, statuses/accessibility, complete state, no mutation controls, long-plan layout/composer; blocked by spec 12 completion. All five states are accessible; a pending question suppresses Continue, the composer stays reachable and assessment receipts are visible. |
| #108 | Read-only history plan view and reconnect/legacy states | Adds latest plan display in session history, reload/resume restoration, legacy no-plan empty state, and shared component regression checks | React history/reconnect tests cover read-only history plan, restore, empty legacy, and shared inspector/usage regressions; blocked by #107. Reconnect resolves gaps without duplicating responses. History never offers actionable old controls; planless history stays empty. |
