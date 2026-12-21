# Spec 4: Core Study Agents (`coach`, `learn`, `revise`, `interview`) & Memory Continuity

- **GitHub Issue**: `#15`
- **Blocked By**: `#12`, `#13`, `#14`
- **Status Label**: `ready-for-agent`

## Problem Statement

Even with curated **Knowledge Packs**, learners lose continuity when a revision or relearning session forgets the exact examples and mental models used to teach them earlier—and a rigid deterministic `suggest` command cannot rebalance priorities when the learner's real-life deadlines shift or keep hobby **Subjects** separate from urgent goals. Each skill in the workbench (`coach`, `learn`, `revise`, `interview`) needs its own focused LangGraph agent with clean project-only prompts, shared deterministic **Topic Context** retrieval, hybrid human-in-the-loop controls, and a conversational two-lane **Recommendation Board**.

## Solution

Implement the deterministic **Topic Context** assembler (loading **Knowledge Pack**, **Teaching Anchors**, **Session Summaries**, notes, and subject glossary—with zero vector DB), post-session **Session Summary** compression, a two-lane conversational **`coach`** agent managing the single active **Recommendation Board**, and dedicated **`learn`**, **`revise`**, and **`interview`** LangGraph agents parameterized by each **Subject**'s **Subject Goal** and **Mastery Milestones**.

## User Stories

1. As a learner, I want `coach` to separate its **Recommendation Board** into two clear categories—*Priority / Must-Do* (driven by urgent **Subject Goals**, deadlines, overdue reviews, and weak blocking subtopics) and *Been a While / Gentle Nudge* (neglected lower-urgency or hobby **Subjects**)—so that a hobby track never crowds out impending deadlines.
2. As a learner, I want to chat directly with `coach` to adjust priorities for my immediate situation (e.g., an upcoming interview or wanting a lighter session today) and have it update the single active **Recommendation Board** in place without keeping cluttered historical suggestion snapshots, so that recommendations stay actionable and editable.
3. As a learner, I want each study agent (`coach`, `learn`, `revise`, `interview`) to run with its own small, focused project-specific prompt and direct Python tools, so that I avoid harness prompt bloat and fragile CLI wrappers.
4. As a learner, I want `learn` to load the deterministic **Topic Context** (`Knowledge Pack`, notes, glossary, prior **Teaching Anchors**, and **Session Summaries**) for my subtopic before teaching, so that lessons stay accurate and connected to prior context.
5. As a learner, when `learn` teaches a concept using a concrete example or analogy, I want it to persist a structured **Teaching Anchor** (scenario, explanation hook, mental model) tied to that `subtopic_id`, so that future sessions remember how I learned it.
6. As a learner, when a `learn` or `revise` session finishes, I want the workbench to generate and store a compact **Session Summary** capturing what was covered, what clicked, and where I struggled, so that future **revise** sessions start briefed without re-reading raw transcripts.
7. As a learner, I want `revise` to retrieve my prior **Teaching Anchors** and **Session Summaries** for the subtopic and reuse those same examples and mental models by default, so that relearning strengthens one consistent mental model.
8. As a learner, when `learn` or `revise` creates or updates notes, flashcards, or **Teaching Anchors** mid-session, I want them applied immediately and surfaced as inline editable/undoable cards in the UI, so that teaching flows smoothly while I keep full control.
9. As a learner, I want the assessment agent to keep the simple name `interview` across all **Subjects**, adapting its questioning style and 0–4 rubric descriptors to the active **Subject**'s **Subject Goal** and **Mastery Milestones**, so that both technical interviews and hands-on skills feel natural.
10. As a learner, when `learn`, `revise`, or `interview` proposes recording a scored assessment (updating EWMA mastery, confidence, or delayed retention intervals), I want a LangGraph `interrupt()` confirmation card so I can verify or adjust the score and evidence context before it commits.
11. As a learner, I want diagnostic/preview checks explicitly marked as non-scoring so exploring ahead or revealing my starting mental model never penalizes mastery or review schedules.

## Implementation Decisions

- **Deterministic Topic Context Loader**: Assemble an immutable context payload per `subtopic_id` (plus prerequisite links) containing the approved **Knowledge Pack**, existing **Teaching Anchors**, recent **Session Summaries**, current subtopic notes, and subject glossary terms. Never use vector embeddings for study memory retrieval.
- **Session Summary & Teaching Anchor Tools**: Provide dedicated LangGraph tools (`save_teaching_anchor`, `upsert_note`, `create_flashcard`, `add_glossary_term`) with immediate persistence + undo/revision metadata, and run a compact post-session summarizer at session finish to persist the **Session Summary**.
- **Two-Lane Coach & Single Active Recommendation Board**: Combine a deterministic signal tool (computing per-**Subject** goal urgency, cadence gap, overdue flashcards, weak subtopics vs. active **Mastery Milestones**, and unlocked prerequisites) with a conversational `coach` LangGraph agent that writes/updates the single active `recommendation_board` record (`priority_items`, `nudge_items`, `coach_note`, `updated_at`) in place—with no historical snapshot archive.
- **Dedicated Agent Graphs (`learn`, `revise`, `interview`)**:
  - `learn`: Enforces the Spec 3 **Knowledge Pack** gate, injects **Subject Goal** + **Topic Context**, teaches interactively, logs **Teaching Anchors**/notes/cards, and routes `record_assessment` through `interrupt()`.
  - `revise`: Loads **Teaching Anchors**, **Session Summaries**, due cards, and notes for the target `subtopic_id`, explicitly prompting reuse of prior anchors and focusing repairs on weak/forgotten mechanisms.
  - `interview`: Parameterizes system prompt and 0–4 rubric framing from the **Subject**'s goal/profile and **Mastery Milestones**, supporting mixed `diagnostic` / `interview` / `retention` evidence contexts and `interrupt()` score confirmation before updating EWMA mastery/confidence/SRS schedules.
- **Hybrid HITL Controls in React**: Render inline editable/undoable cards for mid-session notes, flashcards, and **Teaching Anchors**, and interactive `interrupt()` approval/override cards for scored assessments and **Recommendation Board** edits.

## Issues

| GitHub | Issue Name | What It Tackles | Considered Done When |
|---|---|---|---|
| `#29` | Topic Context Loader & Session Summaries | Implement deterministic **Topic Context** assembly by `subtopic_id` (pack, **Teaching Anchors**, **Session Summaries**, notes, glossary) and end-of-session **Session Summary** generation. | Loading **Topic Context** returns exact prior anchors/summaries/pack with zero vector dependencies, and closing a session persists a **Session Summary**. |
| `#30` | Two-Lane Coach & Recommendation Board | Build the deterministic urgency/cadence signal scorer + conversational `coach` LangGraph agent maintaining the single active two-lane **Recommendation Board** (*Priority* vs. *Been a While / Gentle Nudge*) and UI board/chat view. | `coach` separates urgent goal work from idle hobby nudges and updates the single active board in place when the learner chats new constraints. |
| `#31` | Learn & Revise Agent Graphs | Implement `learn` (gated on **Knowledge Pack**, persisting **Teaching Anchors**/notes/cards with undo cards) and `revise` (loading and reusing prior **Teaching Anchors** & **Session Summaries**). | `learn` creates **Teaching Anchors**/notes/cards with 1-click UI undo/edit; `revise` retrieves and incorporates the exact stored anchors/summaries into its prompt/context. |
| `#32` | Interview Agent & Evidence Scoring | Implement the `interview` agent parameterized by **Subject Goal** and **Mastery Milestones**, confirming 0–4 assessments via `interrupt()` and updating EWMA mastery, confidence, and SRS intervals. | Completing an `interview` assessment pauses for score confirmation, commits evidence on resume, and updates **Subject** mastery and milestone progress accurately. |

## Testing Decisions

- **Testing Philosophy**: Test observable behavior across HTTP/SSE/Resume seams and React UI flows; fake only the LLM chat model boundary.
- **Primary Seams**:
  - *Backend HTTP / SSE + Resume Seam*: Test `coach` board generation & conversational updates, `learn` **Topic Context** loading & anchor/note/card undo, `revise` anchor continuity, and `interview` `interrupt()` score confirmation against real SQLite.
  - *Frontend UI Seam*: Test the two-lane **Recommendation Board** + coach chat, inline undo/edit on mid-session note/card/anchor creations, and assessment confirmation cards.
- **Modules Tested**: **Topic Context** assembler, `coach` signal scorer & graph, `learn`/`revise`/`interview` graphs, evidence/EWMA calculator, and React workspace chat/board views.
- **Prior Art**: Follows the existing repository's `test_evidence.py` math assertions and Spec 2's SSE/interrupt integration test harness.

## Out of Scope

- `visualize` agent, **Visual Artifacts**, and **Lesson Pages** (covered in Spec 5).
- Live Verification Agent watching `learn` turns (Phase 2 in Spec 5).
- Vector databases or embedding-based retrieval (excluded by ADR 0002).

## Further Notes

- Respects `GLOSSARY.md` and ADRs `0001`, `0002`, and `0004`.
