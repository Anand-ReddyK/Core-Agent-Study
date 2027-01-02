# Edit AI Builder

Operate-mode, full-page workspace for discussing and applying AI-proposed changes to an existing Subject. It replaces the compact edit modal. The live Subject does not change until the learner explicitly confirms Apply.

## Visual language and shell

- Use the incumbent Study Session visual language: existing `--wb-*` semantic theme tokens in light and dark themes, default primary accent for actions/selection/state only, neutral canvas/surface panels, chat surface for the transcript, one system sans family, mono only for IDs and technical identifiers, existing radii, borders, shadows, and Lucide icon style. Do not introduce a new visual world, palette, display font, or decoration.
- Use semantic state tokens with text labels, never color alone: warning for a pending proposal or staged change, danger for conflicts and destructive actions, success for applied state and successful validation, info for sources and debug details.
- Follow the full-height Study Session pattern: a page header with Subject title/ID, the `Edit AI Builder` title, revision/status chip, **Leave**, and the primary **Apply changes** action; beneath it a viewport-filling, two-pane workspace with no page-level scrolling on desktop. It is a page/workspace, not a dimmed modal dialog.
- Keep standard product affordances and complete interaction states: hover, focus-visible, active, disabled, loading, and error for every control; skeletons for loading content; 150–250 ms state-only transitions; no decorative motion or orchestrated entrance.

## Layout, hierarchy, and responsive behavior

- **Desktop:** the left pane is the wider primary work surface for the roomy draft form and its **Changes** view; the right pane is the chat with a readable minimum width. Separate the panes with the existing subtle border/gap rhythm rather than nested cards.
- **Left pane:** has a compact local switch between **Draft** and **Changes**; **Changes** carries a staged-change count and a pending indicator when relevant. Default to **Draft** for ongoing discussion and make **Changes** prominent whenever a proposal is accepted or review is requested.
- **Right pane:** chronological chat with a bounded, growing composer pinned at the bottom and the transcript scrolling above it. Reuse the Study Session composer behavior: grows upward for multiline input to a bounded height, then scrolls internally; proposal cards are never clipped by the composer.
- **Independent scroll:** each pane owns its scroll region (`min-h-0` with internal overflow). Pane headers and the chat composer stay pinned within their panes; long forms, message lists, and diff lists do not move the page or the other pane.
- **Narrow viewports:** replace the side-by-side panes with top-level **Chat** and **Draft** tabs (standard tablist with keyboard support). **Draft** contains the same form and **Draft**/**Changes** switch. Show pending/changed badges on the tabs so an unresolved proposal is not hidden; keep **Leave** and **Apply changes** reachable in the header. Only the active tab scrolls; preserve form edits, composer text, scroll position, and open proposal state across switches. DOM and focus order must match visual order.
- **Long multiline content:** prose fields, Intended Outcomes, rationale, source excerpts, chat messages, and diffs wrap naturally (`overflow-wrap:anywhere` for unbroken IDs/URLs) and expand vertically rather than truncating or causing horizontal scroll. Text fields that hold prose use growing textareas, not single-line inputs. Preserve readable line length in chat and cards.

## Draft form and Changes view

- The Draft form groups values by meaning in a stable order: Subject metadata, Subject Goal, Intended Outcomes, Mastery Milestones, Study Cadence, Topics & Subtopics, Sources. Use standard labeled controls: textareas for prose and outcomes, selects/numbers/dates where appropriate, mono for IDs, and explicit add/remove/reorder controls. Keep Subject ID read-only while editing an existing Subject. Do not expose raw JSON editor boxes in the learner path.
- The form binds to the same current draft and proposals as chat. Edits update the shared draft, reach the next Builder turn, and show pending proposals inline next to affected fields using the warning tokens with a clear "Pending change" label.
- **Changes view:** a semantic, grouped, field-level before/after diff. Group by entity (Subject, Goal, Intended Outcomes, Mastery Milestones, Study Cadence, Topic/Subtopic, Source) and show labeled fields with **Before** and **After** values (or **New**/**Removed**), action badges, and optional rationale/sources. Use readable stacked prose cards that wrap, not a terminal/green-line diff and not stringified JSON. Show archive notices beside subtopic removals, stating that studied Subtopics are archived with learning history preserved rather than deleted.
- Reuse the exact same grouped field-level diff component and data in the Changes view, the Apply-and-end confirmation, and applied read-only history; do not maintain a second simplified summary format. Empty state teaches how an edit will appear once a proposal is accepted.
- Pending proposal values are editable in place using the same field controls and validation as the form; a learner's accepted edit is staged, not live, and its field-level representation updates consistently in both panes.

## Chat and proposal lifecycle

- The right chat chronologically shows learner/assistant messages, Builder work stages, sourced proposal cards, and resolved decisions in the existing Study Session chat styling. Assistant prose wraps, streaming text stays readable, and source rows distinguish material actually **Read** from **Offered link** material.
- **One pending proposal at a time.** A pending card shows the proposed grouped field changes, rationale, sources, editable fields, and the available decisions (edit value, **Accept**, **Decline**, **Regenerate**, and **Request changes** for revision-bound server proposals). Legacy proposals without a proposal revision keep the **Regenerate** fallback without **Request changes**. Do not advance to another change while it is unresolved.
- **Discussion remains open while pending.** The learner can ask questions, challenge a value, or add context; the Builder answers without creating a new proposal, superseding the pending one, or staging/applying changes. If the learner asks for a different edit, the reply explains that the current proposal must be resolved first. **Apply changes** is disabled with an accessible reason while a pending/stale proposal exists.
- Once accepted, declined, changes requested, regenerated, or otherwise resolved, the card stays permanently in its chat position as a read-only resolved card in its resolved state. It shows the final wording exactly as accepted (not a truncated preview), the rationale and sources that informed it, and the decision taken, with no edit or decision controls. Resolved cards persist after reload, Apply, and when reopened from history; only the one current pending card is interactive.

## Intended Outcomes and Mastery Milestones

- There is no separate **Done When** field or term. Each subtopic records **Intended Outcomes**: concrete, observable performances the learner should be able to demonstrate for that subtopic (for example, trace, implement, compare, or explain a specific behavior), not vague aims.
- Intended Outcomes are required on every new subtopic. Creating or adding a Subtopic without at least one valid concrete outcome is blocked with a field-level message and a learner-friendly next step. They appear in the Subtopic form and as grouped field-level diffs in Changes.
- When a scope edit changes what a subtopic must teach, the AI reviews and updates the affected Intended Outcomes together with that scope edit, presenting them for explicit review like any other change. Renaming, reordering, or metadata repair does not force outcome changes or backfill historical Subtopics; untouched outcomes remain exactly as they are.
- **Mastery Milestones** remain a separate, measurable progression model (named bars with target levels/thresholds across Subtopics). Edit and display them in their own form group and diff group; never merge milestone thresholds into Intended Outcomes or treat an outcome as a mastery score.

## Validation, learner errors, and Debug Mode

- Validate field values and references on both draft changes and Apply. Block only the affected action, keep all edits intact, and show the error inline at the relevant field/group plus a concise summary with a recovery action.
- The learner-facing path never shows raw JSON, stack traces, terminal output, or unprocessed validation dumps. A friendly fallback explains what could not be validated, what was left unchanged, and how to fix it (edit the field, re-review, retry, or open provider/search Settings when configuration or grounding is the cause).
- **Debug Mode only:** expose a read-only structured validation log as a collapsible panel/details view. Each entry is a structured row with timestamp, stage, severity, validation code, field path, and message/outcome; entries wrap and can be filtered by severity. The log mirrors client and server validation, including passed checks and blocked actions, omits secrets/credentials/prompts, and is never rendered in the normal learner view.

## Apply confirmation, revision re-review, and applied history

- **Apply changes** is enabled only when staged changes exist, no proposal is pending/stale, validation passes, and the reviewed revision is current. Its disabled state explains which condition is missing.
- Activating it opens an explicit **Apply and end** confirmation step. Applying commits the staged changes to the live Subject atomically once and ends active editing. The confirmation states that the live Subject will update, studied Subtopics will be archived rather than deleted, and this edit session will become read-only. **Cancel** returns to editing with everything intact.
- The confirmation reuses the same grouped field-level diff component and data as the Changes view, so the learner confirms exactly the changes they reviewed rather than a second summary.
- **Revision re-review:** on opening confirmation and again on confirm, re-fetch and compare the Subject fingerprint and draft revision. If either changed, do not apply: show that the review was based on an older revision, refresh the current diff, and require the learner to review and explicitly confirm again; old approval does not carry over. Apply only the exact reviewed revision; reference/concurrent-edit conflicts block with a re-review path. Retries are safe and never double-apply.
- After a successful apply, the same workspace transitions in place to **applied read-only history**: success confirmation, the final grouped applied diff, all resolved proposal cards with final wording, and the form read-only. Remove the composer and all edit/apply/regenerate controls; provide a link to the updated Subject and edit history. The applied edit remains reopenable read-only after reload.

## Leave, resume, and discard

- **Leave** (back navigation) exits to the Subject without ending or discarding the edit. Flush pending field edits first; the persisted edit session, revision, staged changes, proposal decisions, and chat resume unchanged when reopened or reloaded, including an unresolved pending proposal.
- **Discard** is a separate destructive action available only before Apply. It requires explicit confirmation (default focus on Cancel) stating that the live Subject is untouched and the edit conversation, staged changes, and proposals will be removed. It is never triggered by Leave, browser back, Escape, or backdrop click. After discard the edit cannot be resumed; opening Edit AI Builder again starts from the live Subject.

## States and accessibility

- Provide clear loading, empty, error, pending, blocked, applied, and read-only states. Errors use the shared feedback banner with retry/Settings actions; empty Changes teaches the next action rather than saying only "nothing here".
- All controls are keyboard operable with visible focus and standard tab/tablist semantics. Announce pending proposals, validation blocks, apply success, and revision re-review politely without interrupting streaming text. Disabled Apply changes exposes its reason to assistive technology and sighted learners.
- Verify with long titles/outcomes/rationales, non-Latin text, zoomed layouts, dark theme tokens, and narrow viewports; content must wrap, scroll within its own pane, and keep primary actions reachable.

## Evidence used

- [GitHub Docs — Reviewing proposed changes in a pull request](https://docs.github.com/en/pull-requests/how-tos/review-pull-requests/reviewing-proposed-changes-in-a-pull-request): grouped semantic review of proposed changes before approval, rather than reading a raw patch stream.
- [VS Code — Review code edits](https://code.visualstudio.com/docs/agents/run/review-code-edits): keep one pending change under review, allow accept/reject decisions, and retain resolved edit context and review history.
- [NN/g — Serial task switching](https://www.nngroup.com/articles/serial-task-switching/): keep one review decision active at a time to avoid switching costs between parallel pending changes; discussion can continue without starting a second decision.
