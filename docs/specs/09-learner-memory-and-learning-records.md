# Learner Memory and Learning Records

Tracking: [GitHub #81](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/81) · Status: Ready for implementation · Child tickets: #90–#92

## Problem Statement

The workbench stores assessment evidence, derived mastery, automatic Session Summaries, misconceptions, and one mutable Agent Notes row per subtopic, but it has no durable, evidence-gated record of non-trivial learning decisions or insights. Session Summaries are routine coverage recaps; Agent Notes are mutable working notes. Neither captures why future teaching should change after a learner demonstrates understanding, discloses prior knowledge, corrects a misconception, or changes the Mission.

## Solution

Add a subject-scoped **Learning Record** entity in the teach-style decision-record format. Records are numbered per Subject, evidence-gated, written by study agents only at meaningful moments, and superseded rather than deleted. Keep assessment evidence and derived progress unchanged, keep Agent Notes as mutable working notes, and keep Session Summaries as automatic per-session continuity. Render records read-only in the UI initially; corrections happen through the agent or supersession.

## User Stories

1. As a learner, I want durable Learning Records when I demonstrate a non-trivial understanding, so that future sessions build on what I actually learned rather than just session coverage.
2. As a learner, I want each record concise: a short title plus one to three sentences on what was learned and why it changes future teaching, so that records are useful and not transcript dumps.
3. As a learner, I want records numbered and named per Subject, so that I can reference them and see how my learning evolved.
4. As a learner, I want a record to link to supporting evidence, sessions, subtopics, and Intended Outcomes when applicable, so that records are grounded in real observations.
5. As a learner, I want a record for a disclosed prior knowledge or claimed depth, so that teaching skips material I already know and records the claim as learner-reported.
6. As a learner, I want a corrected misconception to link to a Learning Record, so that the correction is remembered without turning every session into a record.
7. As a learner, I want a Mission change captured as a Learning Record with a link to the Mission, so that changes in my direction are visible in one place.
8. As a learner, I want superseded records retained with a status and link to the superseding record, so that knowledge history is not erased.
9. As a learner, I want routine coverage, glossary duplicates, and every Session Summary not copied into Learning Records, so that records stay high-signal.
10. As a learner, I want session summaries to remain available as automatic recaps, so that resuming a session or revising does not lose ordinary continuity.
11. As a learner, I want my Agent Notes to remain editable subtopic working notes separate from Learning Records, so that I can keep scratch knowledge without rewriting evidence-gated history.
12. As a learner, I want a subject-wide read-only record list filtered optionally by subtopic/outcome, so that I can review my learning history without cross-subject leakage.
13. As an agent, I want a study tool to create or supersede Learning Records during Learn, Revise, and Interview when evidence exists, so that records are written at the right moments instead of auto-generated at close.
14. As an agent, I want the tool to validate Subject scope and referenced session/evidence/subtopic/outcome identifiers, so that invalid records are rejected without changing stored state.
15. As a maintainer, I want raw assessment evidence and derived mastery untouched by Learning Records, so that scoring, progress, and mastery remain deterministic and auditable.
16. As a maintainer, I want records isolated by Subject, so that unrelated subjects never share or leak learning history.
17. As a maintainer, I want record writes at the public HTTP/tool seam with temporary SQLite tests, so that persistence, validation, supersession, and UI are verifiable.

## Implementation Decisions

- **Entity and fields:** Learning Record belongs to one Subject and has a stable ID, per-Subject monotonically increasing number (zero-padded display), slug/title, short what-was-learned and teaching-implication text, optional evidence list (evidence IDs and/or session IDs), optional subtopic IDs and Intended Outcome IDs, record type/source (agent, learner-requested through agent, mission change), status active or superseded with superseded-by record ID, created/updated timestamps, author/provenance, and JSON data for extensions. Numbering is unique per Subject and increments from the highest existing record number, including superseded records.
- **Scope:** Records are Subject-scoped, not global and not strictly subtopic-scoped. A record may reference multiple subtopics/outcomes when the insight spans them, while filtering by subject/subtopic/outcome remains deterministic. Raw evidence and mastery stay subtopic-based.
- **Qualifying events:** Write only for genuine non-trivial understanding, disclosed prior knowledge/depth, corrected misconception, or confirmed Mission shift. Do not write for routine covered/understood/struggled coverage lists, glossary entries, or automatic session close. One record may summarize a meaningful synthesis outcome if it changes future teaching.
- **Supersession:** Supersede rather than delete. Superseding creates the new record and marks the old record superseded with a forward link; already-superseded records cannot be superseded again. No hard-delete API in scope. Agent correction requests route through the same write tool.
- **Evidence validation:** Tool call validates Subject exists; referenced sessions/evidence belong to that Subject (and evidence belongs to referenced subtopic when given); subtopic and outcome IDs are valid for the Subject; evidence IDs are existing records. Validation failure returns a structured tool error and leaves all records intact. Mission-shift records validate against the Subject edit/Mission flow from spec 08.
- **Agent tool policy:** Add a study tool for Learn, Revise, and Interview to create a record and optionally supersede an existing record. The agent supplies concise content, links, and evidence; tool enforces schema and scope, assigns number/author/provenance, and returns a compact acknowledgement. No automatic records in session summary generation or session close. Prompt/tool descriptions tell agents to record only qualifying events after evidence is observed.
- **Misconceptions integration:** Keep existing misconception rows as subtopic remediation state. Add a validated agent path or extend the learning-record flow so a corrected misconception can be resolved with a resolution note and linked Learning Record ID; do not silently delete misconceptions. Legacy misconception rows remain readable.
- **Notes and Summaries unchanged:** Agent Notes stay one mutable Markdown row per subject+subtopic. Session Summaries remain automatic per-session recaps and retain their existing storage/display relationship. Neither is converted or renamed to Learning Records.
- **Raw evidence/progress unchanged:** `assessment_evidence`, derived progress/mastery, milestones, and their scoring rules are unchanged. A Learning Record may reference evidence but never mutates scores.
- **UI/API:** Expose read-only Subject Learning Record list/detail APIs and UI (number, title/content, status, links, evidence/session links, superseded chain). No direct learner create/edit/delete controls initially; learner correction requests go through the agent. Filtering by subtopic/outcome is optional. Keep records visible in Subject workspace/history views without cross-subject leakage.
- **Migration/legacy:** Existing subjects require no backfill records and show an empty state. Do not auto-convert Session Summaries or Agent Notes. Schema migration extends the current post-spec-08 schema.
- **Format constraints:** Records may be rendered as Markdown `NNNN-slug` style for display/export, but stored in SQLite. No filesystem `learning-records/` runtime source of truth.

## Testing Decisions

- Test HTTP/API persistence and validation with temporary SQLite; test agent tool calls through the real Learn/Revise/Interview graph seam with a fake chat model executing scripted tool calls and capturing prompts; test React workspace through mocked HTTP client. Never use live databases.
- Assert record creation fields/numbering, multiple subtopics/outcomes, evidence/session link validation, invalid subject/evidence rejection with unchanged state, supersession chain and immutable superseded records, qualifying-moment prompt policy, no auto records at session close, and read-only UI list/detail/filter/legacy-empty states.
- Assert mission-change flow links a record after confirmation, corrected misconception resolution links a record without deleting history, and Agent Notes/Session Summary behavior remains unchanged via existing regression suites.
- Prior art: session summary tests, assessment/evidence tests, notes API/UI tests, graph tool tests with scripted fake models, and workspace React tests.

## Out of Scope

- No automatic record generation during session close, session summary, or generic transcript logging.
- No replacement or removal of Session Summaries or Agent Notes.
- No change to assessment scoring, mastery, milestones, or evidence lifecycle.
- No direct learner editing UI or manual record CRUD beyond read/query and agent-mediated supersession.
- No cross-subject or global learning records.
- No frozen session context, Resource Agent, prompt rebuild, or Lesson Page changes.

## Further Notes

- A Learning Record captures a decision or insight that changes future teaching; a Session Summary captures what a session covered. Keeping both avoids losing continuity while separating high-signal memory.
- Subject scope follows ADR 0004 isolation. Optional subtopic/outcome links provide filtering without losing cross-subtopic insights.
- Learning Records are expected to consume Mission changes from spec 08 and later provide deterministic on-demand material for the context/Resource Agent spec.

## Implementation Tickets

| GitHub issue | Issue name | What it tackles | Considered done when |
|---|---|---|---|
| #90 | Learning Record persistence, read API, and read-only UI | Adds schema migration, record numbering/supersession storage, read/list/filter APIs, and read-only Subject UI | Temporary-SQLite HTTP tests cover create/validation through internal seam, numbering, links, supersession, isolation, and read-only React list/detail/filter/legacy-empty views; blocked by spec 08 completion |
| #91 | Learning Record study tool and evidence validation | Adds agent tool for Learn/Revise/Interview create/supersede, Subject/session/evidence/subtopic/outcome validation, compact acknowledgements, and prompt/tool policy text | Scripted model tool calls create/supersede records through real graphs; invalid references reject with unchanged state; prompts show qualifying-event/no-session-close policy; blocked by #90 |
| #92 | Misconception and Mission-change record integration | Links corrected misconceptions and confirmed Mission shifts to Learning Records; resolves misconceptions without deletion and preserves legacy rows | Tests cover misconception resolution/link, mission confirmation/record link, failed validation unchanged state, and regression of Notes/Summaries; blocked by #91 |
