# CS Core Study Workbench

A personal learning workbench where dedicated study agents teach, revise, interview, and visualize core computer science topics from curated knowledge rather than ad-hoc prompts.

## Language

**Knowledge Pack**:
A curated, source-backed teaching packet for a single subtopic containing verified facts, explanations, scope boundaries, and common misconceptions.
_Avoid_: RAG index, vector store

**Knowledge Pack Revision**:
A saved version of a **Knowledge Pack** with its own evidence and verification or approval. One revision is active at a time; restoring a past revision produces a new one.

**Topic Context**:
The deterministic bundle of a **Knowledge Pack**, **Session Summaries**, **Teaching Anchors**, **Agent Notes**, and subject glossary terms assembled for a subtopic before an agent teaches or revises.
_Avoid_: RAG, embeddings

**Session Turn**:
A single persisted learner or agent message within a study session, stored so past conversations can be revisited.
_Avoid_: raw event, transcript blob

**Run**:
A bounded execution toward a learner-visible objective under a versioned **Workflow**, persisted independently of **Session Turns** across interrupts and resumes.
_Avoid_: Session Turn, request

**Execution Attempt**:
The durable claim to open or execute one foreground turn of a conversational **Run**. A **Run** can have multiple **Execution Attempts** across resumes, and recovery can take over an abandoned claim.

**Stream Attempt**:
One sequence of conversational events from a **Run** that a learner can reconnect to by cursor. A resume or automatic recovery starts a new **Stream Attempt** even if the **Run** is unchanged; reconnect alone does not.

**Workflow**:
A named, versioned agent process—fixed, corrective, or autonomous—that defines its objective, permitted tools, **Completion Check**, and **Recovery Policy**.
_Avoid_: agent mode, planner

**Run Envelope**:
The durable record of a **Run**'s objective, **Subject**, workflow version, provider selection, remaining **Run Budget** allowances, last **Verified Milestone**, lifecycle status, and any **Provider Fallback Grant** and **Provider Fallback Outcomes**.
_Avoid_: checkpoint, session state

**Provider Fallback Grant**:
Explicit permission for one alternate model attempt in a Learn **Run**, bound to a recipient's provider profile revision and model, the **Subject** and allowed data, required model capabilities, and a cost limit.
_Avoid_: default backup provider, permission for other agents

**Provider Fallback Outcome**:
A recorded decision or result for a **Provider Fallback Grant**: denied before dispatch, attempted, succeeded, or failed. A denial records which constraint prevented the alternate attempt and can be addressed within the same **Run**.
_Avoid_: authorization alone, change to the session model

**Provider Fallback Used**:
The alternate that returned a model response in a Learn **Run**. An alternate that was denied, only attempted, or failed was not used; the session's selected model remains the same.

**Run Budget**:
The finite independent allowances for model calls, tool calls, tokens, estimated cost, active time, repairs, and repeated failures that a **Run** can consume before stopping.
_Avoid_: turn limit, timer

**Active Run Time**:
Elapsed execution time of a **Run** across resumes, excluding **Learner Waits**, measured against the **Run Budget** deadline.
_Avoid_: wall time, session duration

**Learner Wait**:
A paused **Run** waiting for learner input or confirmation, which consumes neither **Active Run Time** nor a repair attempt.
_Avoid_: timeout, retry wait

**Typed Tool Outcome**:
A tool result carrying a stable error code, affected field, side-effect certainty, and allowed next actions so a model can correct or stop without exposing secrets.
_Avoid_: raw error, stack trace

**Verified Milestone**:
A persisted study change confirmed by tool output during a **Run**, recorded as the last verified milestone on that **Run**'s **Run Envelope** and reused by later **Runs** only within the same session and **Subject**; another session does not inherit it.
_Avoid_: Mastery Milestone, checkpoint

**Progress Snapshot**:
The versioned, read-only record of a workflow's objective and ordered tasks for one owner, preserved across reloads and shown live and in history. It is distinct from a **Teaching Plan** and a **Verified Milestone**.
_Avoid_: Teaching Plan, plan file, chat progress log

**Research Milestone**:
One ordered task in a Research **Progress Snapshot**, such as discovering sources, reading, drafting **Knowledge Packs**, validating, or activating a verified batch, with its dependencies, optional reason, and Not started, In progress, Completed, Skipped, or Blocked status. It tracks workflow progress and is neither a **Verified Milestone** nor a **Mastery Milestone**.
_Avoid_: Verified Milestone, Mastery Milestone, editable checklist

**Completion Check**:
A workflow-owned verification before accepting completion that returns specific defects for bounded repair instead of trusting a new model response as progress.
_Avoid_: self-report, done message

**Recovery Policy**:
The rule that routes a **Run** failure or defect by stable error code, side-effect certainty, allowed next actions, and progress to retry, repair, wait, or terminate.
_Avoid_: retry loop, generic error handling

**Session Summary**:
A compact, end-of-session recap of what was covered, understood, and struggled with, used to brief later revision or relearning sessions.
_Avoid_: compressed chat, memory dump

**Interaction**:
A versioned, learner-facing question or decision rendered distinctly from ordinary chat, carrying a stable ID and revision, a kind, allowed answers, optional feedback, and one idempotent resolution. Kinds are clarification, question, proposal, confirmation, review, and escalation.
_Avoid_: prompt, plain message

**Study Question**:
A typed teaching question a Learn agent issues—an understanding check, diagnostic probe, or formal assessment—that waits on a durable interrupt for an explicit text, code, choice, hint, or "I don't know" before its **Run** continues. It is one kind of **Interaction**.
_Avoid_: rhetorical question, prose question

**Side Question**:
A focused aside anchored in a study conversation, kept within the same study session; it becomes read-only when the main conversation moves on.
_Avoid_: tangent thread, mini-session

**Detour**:
An ordinary chat message sent while a **Study Question** is open, answered read-only on its own checkpoint so the open question, its thread, and the **Run Budget** stay intact. It is distinct from a **Side Question**, which is anchored to a quoted fragment and becomes read-only when the main conversation moves on.
_Avoid_: side question

**Teaching Anchor**:
A concrete example, analogy, or mental-model scenario used to explain a subtopic, preserved so future sessions reuse the same intuitive framing.
_Avoid_: example snippet, prompt memory

**Operation Receipt**:
The durable result of one committed study change, used to recover that same result on replay. Its identity is independent of any **Execution Attempt** or **Stream Attempt**.
_Avoid_: checkpoint

**Agent Notes**:
Learner-editable Markdown notes for a subtopic that learn and revise agents can also write and update. They are working study notes, separate from read-only **Lesson Pages** and session history.
_Avoid_: Session Notes, Lesson Pages

**Visual Artifact**:
A self-contained interactive diagram or simulation with a unique ID and description, embedded directly inside a session and reusable across **Lesson Pages**.
_Avoid_: static lesson file, HTML dump

**Lesson Page**:
A focused refresher and quick-reference page for a subtopic combining its **Agent Notes**, a concise subtopic explanation, sandboxed **Visual Artifacts**, source/citation links, and links to relevant **Teaching Anchors** without duplicated session takeaways or embedded anchor details, so that the learner can review without starting a full relearning session and agents can read a compact recap; refreshed after every completed Learn/Revise session.
_Avoid_: dashboard page, transcript, copied takeaways, anchor dump, static lesson file

**Study Timeline**:
The durable chronological record of a study session's assessment proposals and decisions, generated **Visual Artifacts**, and generated **Lesson Pages**, shown alongside the **Session Summary** when revisiting history.
_Avoid_: chat log, audit dump

**Subject**:
An isolated area of study with its own curriculum tree, **Subject Goal**, **Mastery Milestones**, sources, **Agent Notes**, **Knowledge Packs**, **Visual Artifacts**, **Lesson Pages**, and session history.
_Avoid_: category, CS track

**Subject Goal**:
The learner's reason, urgency, target depth, and optional timeline for studying a **Subject**, shaping both **Mastery Milestones** and **Recommendation Board** priority.
_Avoid_: target theme, interview goal

**Mission**:
The learner's concrete reason (Why), observable success criteria (Success looks like), constraints, and out-of-scope (Out of scope) for studying a **Subject**; extends the **Subject Goal**, grounds every teaching decision, and preserves its urgency, target depth, target date, coaching profile, **Study Cadence**, and **Mastery Milestones**.
_Avoid_: mission statement boilerplate, learning objective

**Resource**:
A curated, high-trust entry for a **Subject** linked to an existing **Source** record, annotated with what it covers and when to use it, and categorized as Knowledge or Wisdom/Community. Not every **Source** must be a **Resource**, and unread candidates or bare links are never **Read Sources**.
_Avoid_: source candidate, bare link, RAG document

**Knowledge Resource**:
A **Resource** that provides factual grounding and may back **Knowledge Pack** claims.

**Wisdom Resource**:
A **Resource** offering practitioner or community guidance, with an optional Community opt-out note, that never grounds factual **Knowledge Pack** claims.

**Resource Gap**:
An explicit gap recorded for a **Subject** when no trustworthy source covers a needed area, tracked as open or covered with an optional resolving **Resource**.

**Read Excerpt**:
A bounded excerpt persisted from a successful read of a **Read Source** so that later lookups can reuse local evidence and citations without storing a full-page mirror.
_Avoid_: cached page, full source dump

**Read State**:
Whether a **Resource** has a **Verified Read**: No verified read when it has none, and Read verified when it has one. A **Resource** without one and an unread candidate are never **Read Sources**.

**Verified Read**:
A successful read of a **Read Source** that gives its **Resource** the Read verified **Read State** and eligibility to retain a **Read Excerpt**. A **Resource** that lacks one shows No verified read; unread candidates, failed reads, and offered links never receive a **Read Excerpt** and unread candidates are never **Read Sources**.

**Resource Agent**:
A stateless on-demand information-lookup agent invoked with a structured teaching intent; it searches local **Subject** materials deterministically and lexically first, then seeks and reads web resources under provenance rules, returning a bounded cited packet and committing verified new material only within active target-subtopic scope.
_Avoid_: general search chatbot, transcript reader

**Learning Record**:
A durable, subject-scoped, evidence-gated record of non-trivial demonstrated understanding, disclosed prior knowledge, corrected misconception, or **Mission** shift that changes future teaching; numbered and superseded rather than deleted.
_Avoid_: session log, coverage summary, Agent Notes

**Frozen Session Prefix**:
The minimal leading teaching rules and session context built once on Learn or Revise open or resume, reused unchanged on every model call for cache stability while dynamic corrections, tool calls, and compacted summaries stay at or after the conversation tail.
_Avoid_: Topic Context dump, per-turn prompt rebuild

**Mastery Milestone**:
A named progression bar tailored to a **Subject** and its **Subject Goal**, defining target levels across subtopics rather than assuming one fixed global standard.
_Avoid_: Safe Target, interview level

**Study Cadence**:
The intended study frequency and pace for a **Subject**, used to surface neglected **Subjects** without forcing unrelated goals into one pool.
_Avoid_: global schedule

**Subject Draft**:
The working version of a new **Subject**'s **Subject Goal**, **Mastery Milestones**, **Study Cadence**, and curriculum, shaped with the AI Builder and revisable until the learner creates the **Subject**.
_Avoid_: Subject template, draft subject

**Source**:
The canonical registry record for a piece of learning material, holding its URL or local path, authority, evidence quality, and provenance. A **Resource** is a Subject-scoped curated entry linked to a **Source**, but not every **Source** must be a **Resource**; a **Read Source** is a **Source** with a successful read provenance.

**Read Source**:
Relevant, usable material with a successful read provenance. Research candidates are never interchangeable with Read Sources.
_Avoid_: offered link, research candidate, unread source

**Active Citation**:
A citation that still supports the current draft, including citations in active accepted recommendations; superseded or otherwise historical proposal and link metadata is not active for validation or creation gates, while remaining stored and visible as audit history.
_Avoid_: historical citation, vendored citation

**Builder Handoff**:
The concise creation summary and bounded history of applied edit summaries and lasting learner specifications for a **Subject**, so future Builder work starts from the learner's prior intent and the sources behind accepted recommendations.
_Avoid_: full decision log, audit history

**Intended Outcome**:
The concrete, observable performance a learner should be able to demonstrate for a subtopic, including both the skill to demonstrate and the supporting knowledge to explain, required for each new subtopic and distinct from the separately measurable levels of a **Mastery Milestone**.
_Avoid_: learning objective, learning goal

**Teaching Plan**:
A session-scoped to-do list of ordered **Plan Chunks**, built from the target subtopic's **Intended Outcomes**, shown to the learner as the current session plan, and revised only when the teaching route changes.
_Avoid_: lesson outline, agenda, knowledge pack plan

**Plan Chunk**:
One teachable step in a **Teaching Plan**, mapped to a single **Intended Outcome**, with one flow and one resolved status when its check is answered.
_Avoid_: plan stage, section, slide

**Recommendation Board**:
The single active set of next-step suggestions maintained by the coach—split into urgent goal-driven priorities and gentle neglected-subject nudges—and updated in place when the learner chats with the coach.
_Avoid_: suggestion history, static queue
