# CS Core Study Workbench

A personal learning workbench where dedicated study agents teach, revise, interview, and visualize core computer science topics from curated knowledge rather than ad-hoc prompts.

## Language

**Knowledge Pack**:
A curated, source-backed teaching packet for a single subtopic containing verified facts, explanations, scope boundaries, and common misconceptions.
_Avoid_: RAG index, vector store

**Topic Context**:
The deterministic bundle of a **Knowledge Pack**, **Session Summaries**, **Teaching Anchors**, **Agent Notes**, and subject glossary terms assembled for a subtopic before an agent teaches or revises.
_Avoid_: RAG, embeddings

**Session Turn**:
A single persisted learner or agent message within a study session, stored so past conversations can be revisited.
_Avoid_: raw event, transcript blob

**Session Summary**:
A compact, end-of-session recap of what was covered, understood, and struggled with, used to brief later revision or relearning sessions.
_Avoid_: compressed chat, memory dump

**Side Question**:
A focused detour anchored in a study conversation, kept within the same study session; it becomes read-only when the main conversation moves on.
_Avoid_: tangent thread, mini-session

**Teaching Anchor**:
A concrete example, analogy, or mental-model scenario used to explain a subtopic, preserved so future sessions reuse the same intuitive framing.
_Avoid_: example snippet, prompt memory

**Agent Notes**:
Learner-editable Markdown notes for a subtopic that learn and revise agents can also write and update. They are working study notes, separate from read-only **Lesson Pages** and session history.
_Avoid_: Session Notes, Lesson Pages

**Visual Artifact**:
A self-contained interactive diagram or simulation with a unique ID and description, embedded directly inside a session and reusable across **Lesson Pages**.
_Avoid_: static lesson file, HTML dump

**Lesson Page**:
A focused revision snapshot for a subtopic combining its **Agent Notes**, a concise subtopic explanation, sandboxed **Visual Artifacts**, and links to relevant **Teaching Anchors** without duplicated session takeaways or embedded anchor details, so the learner can review without starting a full relearning session.
_Avoid_: dashboard page, transcript, copied takeaways, anchor dump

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
The learner's concrete reason (Why), observable success criteria (Success looks like), constraints, and out-of-scope (Out of scope) for studying a **Subject**; extends the **Subject Goal** while preserving its urgency, target depth, target date, coaching profile, **Study Cadence**, and **Mastery Milestones**.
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
The concrete, observable performance a learner should be able to demonstrate for a subtopic, required for each new subtopic and distinct from the separately measurable levels of a **Mastery Milestone**.
_Avoid_: learning objective, learning goal

**Recommendation Board**:
The single active set of next-step suggestions maintained by the coach—split into urgent goal-driven priorities and gentle neglected-subject nudges—and updated in place when the learner chats with the coach.
_Avoid_: suggestion history, static queue
