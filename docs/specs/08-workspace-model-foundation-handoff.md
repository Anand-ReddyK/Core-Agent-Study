# Teach-Aligned Workspace Foundation Handoff (#87)

Issue #87 delivers schema V9 (`teach_aligned_workspace_model_foundation`) and the
Mission model. #88 and #89 build on this foundation without changing its
migration history.

## Mission contract (#87)

- Mission fields live inside each Subject's existing `goal_json`:
  `why`, `success_looks_like`, `constraints`, `out_of_scope`.
  Legacy scheduling fields (`urgency`, `target_depth`, `target_date`,
  `coaching_profile`, `legacy_default_target`) and unknown extension keys are
  preserved.
- `purpose` remains a mirrored compatibility alias of `why` for existing
  clients, prompts, and Subject Builder keyed-search scope signatures
  (`title`, `description`, `purpose`, `target_depth`). Mission-only fields never
  widen source scope or invalidate a same-scope keyed-search proof.
- API surface (`backend/app/routers/subjects.py`):
  - `GET /api/subjects/{id}/mission` returns `SubjectMissionResponse`
    (`mission`, `goal`, `markdown`, `mission_markdown`, `updated_at`), with
    `?format=markdown` returning the canonical Markdown block as `text/markdown`.
  - `PATCH`/`PUT /api/subjects/{id}/mission` accepts flat or nested `mission`
    updates plus legacy scheduling fields. Mission `why` must be non-empty and
    `success_looks_like` must contain at least one non-empty observable bullet.
  - `PATCH /api/subjects/{id}` remains backward compatible for legacy-only
    updates. Changing Mission fields on a Subject that already has a Mission
    requires `confirm_mission_change: true` (aliases: `confirm`, `confirmed`).
    Otherwise the API returns HTTP `409` with code
    `MISSION_CONFIRMATION_REQUIRED`, `confirmation_required: true`,
    `existing_mission`, `proposed_mission`, and `preview_markdown`.
- Canonical Markdown shape (`backend/app/domain/mission.py`):
  `# Mission` with `## Why`, `## Success looks like`, `## Constraints`, and
  `## Out of scope` sections.
- Subject response/export includes `mission_markdown`; agent prompt builders
  receive the same block when a Mission is defined.

## Resource foundation (#88)

V9 creates the contract; #88 owns CRUD/API/UI and read-excerpt population.

- `resources` (Subject-scoped curated entries):
  - `id`, `subject_id`, `source_id` (references canonical `sources`; unique per
    Subject/Source pair), `kind` (`knowledge` | `wisdom`), required `annotation`,
    optional `when_to_use`, optional `community_opt_out_note`, `order_index`,
    `archived`, `data_json`, timestamps.
  - Bounded verified-read excerpt fields: `read_excerpt`,
    `read_excerpt_fetched_at`, `read_excerpt_checksum`. Populate only from
    successful read provenance using the existing acquisition excerpt limit
    (`_EXCERPT_CHAR_LIMIT = 4_000` in `app/runtime/acquisition.py`); unread,
    candidate, failed, or offered links never receive excerpts. Keep the
    existing Source registry as canonical URL/local-path/authority/provenance.
  - Knowledge resources may back Knowledge Pack claims; Wisdom resources never
    ground factual pack claims. Link/unlink must preserve shared Sources and use
    existing source-identity and orphan-source cleanup rules.
  - Indexes: `idx_resources_subject_kind`, `idx_resources_source`.
- `resource_gaps` (Subject-scoped explicit missing areas):
  - `id`, `subject_id`, `title`, `description`, `status` (`open` | `covered`),
    optional `resolving_resource_id` (set on `covered` gaps when a Resource
    resolves them; cleared if the resolving resource is removed),
    `order_index`, `data_json`, timestamps.
  - Index: `idx_resource_gaps_subject_status`.
- Suggested #88 API/UI seam: Subject-scoped `/api/subjects/{id}/resources` and
  `/api/subjects/{id}/resource-gaps`, grouped workspace Resources panel with
  Knowledge, Wisdom (Communities), and Gaps sections. Do not create filesystem
  workspace files or vector retrieval.

## Glossary foundation (#89)

V9 adds `cluster TEXT` and `ambiguity_note TEXT` to `glossary_terms` while
preserving existing canonical term, definition, aliases, avoid rows (with
reasons), tier, source links, used-in subtopic links, introduced
subtopic/session/time, card link, and archive state. #89 owns API/UI fields,
cluster/ambiguity rendering, and the agent promotion rule (plain consistent
wording first; promote only after demonstrated understanding; record active
Session/subtopic introduction provenance). Existing manual REST edits remain
learner-owned.
