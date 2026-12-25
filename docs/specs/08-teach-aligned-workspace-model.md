# Teach-Aligned Workspace Model: Mission, Resources, and Glossary

Tracking: [GitHub #80](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/80) · Status: Ready for implementation · Child tickets: #87–#89

## Problem Statement

The workbench stores a Subject Goal, a global source registry, and a subject glossary, but they do not match the teaching-workspace model the learner wants to use. Subject goals are loose scheduling fields rather than a concrete Mission. Sources are metadata rows with no per-Subject annotation, no separation between knowledge sources and practitioner communities, no explicit gaps, and no durable bounded read excerpt available to later agent lookups. Glossary terms are loaded subject-wide, lack the teach-style cluster/ambiguity presentation, and agents add terms on first mention instead of after demonstrated understanding.

The existing Builder source-grounding work and Subject Builder UI are already on main. This spec updates the underlying workspace model without discarding that work.

## Solution

Make the Subject the teach-aligned workspace. Give each Subject a Mission in the teach `MISSION` shape while preserving scheduling and milestone metadata. Give each Subject curated Resources annotated as Knowledge or Wisdom communities, linked to existing Source/read-provenance records, with explicit gaps and a bounded durable read excerpt for verified resources. Adopt the teach glossary format and change agent behavior to promote terms only after the learner demonstrates understanding. Store everything in SQLite and render Markdown formats for prompts/export; do not replace the workbench with filesystem files.

## User Stories

1. As a learner, I want my Subject Goal expressed as a concrete Mission with a reason, observable success, constraints, and out of scope, so that teaching decisions trace back to why I am learning this.
2. As a learner, I want Mission changes saved in place while preserving urgency, target depth, target date, coaching profile, cadence, and Mastery Milestones, so that scheduling and planning continue to work.
3. As a learner, I want Mission edits confirmed before overwriting the existing Mission, so that my intent is not silently changed.
4. As a learner, I want each Subject to have curated Knowledge resources with an annotation of what each covers and when to reach for it, so that agents ground teaching in context rather than bare links.
5. As a learner, I want Wisdom/Community resources separated from Knowledge sources with a note on what to use each for, so that practical advice is distinguishable from factual grounding.
6. As a learner, I want explicit Resource Gaps recorded when no trustworthy source covers a needed area, so that future research knows what is missing.
7. As a learner, I want verified resources to retain a bounded read excerpt and read provenance, so that later lookups can reuse local material without refetching every page or storing full-page mirrors.
8. As a learner, I want Resources linked to existing Source records and the existing subject-builder acquisition rules, so that Read Source provenance and citation identity remain consistent.
9. As a learner, I want the Subject glossary to show canonical terms, short definitions, words to avoid with reasons, optional clusters, and linked sources/used-in subtopics, so that terminology stays consistent across lessons.
10. As a learner, I want agents to use plain consistent wording first and promote a term to the glossary only after I demonstrate understanding, so that glossary entries reflect real learning rather than conversational noise.
11. As a learner, I want glossary terms I have understood to record which Session introduced them, so that provenance is visible and later sessions reuse the term.
12. As a learner, I want Subject resources and glossary entries visible and editable in the workspace without file access, so that I can curate my workspace in the local web app.
13. As a learner, I want existing Subjects, glossaries, and source links migrated without data loss, so that the new model works on my current workbench.
14. As a maintainer, I want the new model to respect isolation between Subjects, deterministic SQLite storage, and existing Read Source rules, so that no vector store or filesystem runtime is introduced.
15. As a maintainer, I want Subject Builder source-grounding scope proofs updated for Mission fields, so that grounding behavior remains reliable after the goal format changes.
16. As a maintainer, I want schema changes delivered as an explicit migration with tests from the current schema version, so that upgrades are safe.

## Implementation Decisions

- **Mission:** Extend the Subject goal data with Mission fields: Why, Success looks like (observable bullets), Constraints, and Out of scope. Preserve existing goal fields (`urgency`, `target_depth`, `target_date`, `coaching_profile`) and map legacy `purpose` into Why. Render a canonical Mission Markdown block for agents and export. Subject Builder edits Mission structure; edits require confirmation and later link to the Learner Memory spec for mission-change records.
- **Builder compatibility:** Keep the keyed-search scope inputs for subject-builder grounding intact. If labels change from goal fields to Mission fields, update the grounding scope proof and its tests together; existing subjects must retain the same scope semantics.
- **Resources:** Add first-class subject-scoped Resource entries linked to existing Source records. Each entry records kind `knowledge` or `wisdom`, an annotation of what it covers and when to use it, ordering/archive state, and optional Community opt-out note for wisdom resources. Add explicit subject-scoped Resource Gap entries with open/covered state and optional resolving resource.
- **Read excerpts:** A verified Resource may persist one bounded read excerpt using the acquisition excerpt limit, plus fetched timestamp/checksum metadata. Excerpts come only from successful read provenance; candidate, unread, failed, or offered links never receive excerpts. The existing Source registry remains the canonical URL/local-path, authority, evidence, and provenance record. Knowledge resources may back Knowledge Pack claims; Wisdom resources never ground factual pack claims.
- **Resource API and UI:** Expose Subject resource CRUD/read surfaces and a grouped Resources panel with Knowledge, Wisdom (Communities), and Gaps sections. Show annotation, source link/local path, read state, and archive/remove controls. Use the existing source-identity and orphan-source cleanup rules when linking or unlinking resources.
- **Glossary format:** Extend glossary terms with optional cluster/group and ambiguity-resolution note fields. Keep canonical term, short definition, aliases, avoid terms with why, tier, sources, used-in subtopics, linked card, introduced subtopic/session/time, archive state. Render avoid reason, sources, used-in, cluster, and ambiguity notes where relevant in UI and prompt slices.
- **Promotion rule:** Keep the subject glossary canonical. Change the agent tool policy and tool description so agents explain with plain consistent wording first and add/update a term only after the learner demonstrates understanding (resolved check/synthesis or evidenced assessment). Agent writes record the active Session/subtopic introduction provenance. Existing manual REST edits remain learner-owned. Glossary loading scope changes belong to the minimal context spec.
- **Storage constraints:** SQLite only, no filesystem workspace files as runtime source of truth, no vector retrieval. Markdown shapes may be rendered/exported.
- **Migration:** Add an explicit schema migration from the post-PR-#78 V8 baseline, preserving existing subjects, sources, glossary terms, aliases, avoid rows, source links, used-in links, and subject links. Backfill legacy goal purpose/fields into Mission-compatible fields without inventing content.
- **Issue ownership:** This spec creates the workspace model and curation surfaces. Learning records, context loading, Resource Agent lookup, Lesson Pages, and session prompts live in later specs.

## Testing Decisions

- Test external behavior at public HTTP/API seams with temporary SQLite state and at React workspace seams through mocked HTTP clients. Fake only external search/fetch boundaries where resource reading is involved. Never use live workbench databases.
- Migration tests: start from a V8 temporary database containing a Subject with goal fields, subjects/sources/glossary rows, and confirm migration preserves behavior and renders Mission-compatible data.
- Mission tests: mission validation, confirmation flow, legacy field preservation, Builder edit path, and subject-builder source-scope regression tests through HTTP and UI seams.
- Resource tests: create/link knowledge and wisdom resources, annotations required, gaps open/covered, source identity dedupe, successful-read excerpt persistence vs unread/failed no excerpt, shared Source preservation, and UI grouping/read state.
- Glossary tests: format fields, cluster rendering, avoid reasons, sources/used-in, promotion-after-understanding tool policy through real graph tool calls/captured prompts in the session spec seams or direct tool HTTP seam where existing, introduced session provenance, and manual edits.
- Prior art: existing subject/source/glossary REST and React tests, subject-builder source-grounding tests, migration/schema health tests, and temporary-SQLite fixtures.

## Out of Scope

- No filesystem `MISSION.md`, `RESOURCES.md`, or `GLOSSARY.md` files as runtime inputs or outputs.
- No vector embeddings, semantic search, or full-page source mirrors.
- No Resource Agent lookup, prompt cache/frozen-prefix work, or session-context loading slices.
- No Learning Record entity or learner-memory rewrite.
- No Lesson Page, Visual Artifact, or Teaching Plan behavior changes.
- No Subject Builder UI redesign beyond Mission editing and compatibility updates.
- No deletion-archive database; deleted-subject handling is a maintenance spec.

## Further Notes

- Teach skill formats are semantic references; the workbench stays a SQLite/FastAPI/LangGraph/React app per the workbench ADRs.
- Existing Reader/Read Source definitions remain authoritative. A Resource is a Subject-scoped curated entry linked to a Source; not every Source must be a Resource, and unread candidates are never Read Sources.
- Keep existing PR #61 source-grounding proof semantics when Mission fields are added; tests must prove scope matching does not silently widen.

## Implementation Tickets

| GitHub issue | Issue name | What it tackles | Considered done when |
|---|---|---|---|
| #87 | Schema migration, Mission format, and Subject Builder compatibility | Adds the spec's schema migration, Mission-shaped fields/render/editor/confirmation, and updates source-grounding scope compatibility | Migration preserves V8 data; Mission CRUD/edit/confirm works via HTTP and UI; legacy fields survive; subject-builder grounding regression tests pass; schema health tests updated |
| #88 | Subject-scoped Resource catalog, gaps, and read excerpts | Adds Resource entries, Gap rows, Source linking, bounded verified-read excerpts, APIs, and grouped workspace UI | Knowledge/Wisdom/Gap CRUD works; verified reads persist bounded excerpts while unread/failed candidates do not; Source identity/dedupe preserved; UI grouping and source/read status verified; blocked by #87 |
| #89 | Glossary format and promotion workflow | Adds cluster/ambiguity fields, full glossary rendering fields, workspace UI, and promote-after-understanding tool policy/provenance | Glossary API/UI show cluster, avoid reasons, sources, used-in, ambiguity; agent tool records introduced session and follows promotion policy in captured graph tests; existing glossary data migrates intact; blocked by #87 |
