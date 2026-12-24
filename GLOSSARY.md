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

**Mastery Milestone**:
A named progression bar tailored to a **Subject** and its **Subject Goal**, defining target levels across subtopics rather than assuming one fixed global standard.
_Avoid_: Safe Target, interview level

**Study Cadence**:
The intended study frequency and pace for a **Subject**, used to surface neglected **Subjects** without forcing unrelated goals into one pool.
_Avoid_: global schedule

**Recommendation Board**:
The single active set of next-step suggestions maintained by the coach—split into urgent goal-driven priorities and gentle neglected-subject nudges—and updated in place when the learner chats with the coach.
_Avoid_: suggestion history, static queue
