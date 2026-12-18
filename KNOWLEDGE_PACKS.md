# Reviewed knowledge packs — architecture and trust design

Knowledge packs are the canonical, research-built teaching source of truth for
this project. An active reviewed pack is loaded into lesson preflight as the
authoritative teaching input; notes, flashcards, glossary entries, artifacts,
and assessment records are downstream consumers carrying pack provenance.
`state/study.db` is authoritative for packs, immutable revisions, independent
reviews, and lifecycle status. `knowledge_packs/export.json` is the
reproducible export/rollback representation, and
`knowledge_packs/<subtopic-id>.json` files are authored import inputs.

This document resolves every open design decision from issue #2 and is paired
with a working end-to-end pilot pack for `db.foundations.purpose` (PostgreSQL
19 primary references, independently reviewed and published) and automated
acceptance tests in `tests/test_knowledge_packs.py`.

## Granularity and layering

- **Canonical unit:** one subtopic-level pack per curriculum target; `pack_id`
  equals the target ID (`db.foundations.purpose`) and at most one active
  revision exists for a target. Topic and curriculum views aggregate packs;
  a separate topic-level pack type is not included.
- **Layers inside each pack:** `core_concepts` (outcome-linked teaching facts,
  mapped to `interview_ready` and/or `prepared`), `deferred_concepts`
  (non-assessable depth/expert extensions with reasons), `explanations`
  (`core`, `supporting`, or `deferred` reviewed project-written explanations
  tied to claim IDs), `misconceptions` (explicit misconception → correction),
  `assessment_prompts` (outcome-linked prompts and expected points), and
  `visuals` (pattern and fit guidance). `outcomes` and `prerequisites` must
  exactly match the current curriculum subtopic, so curriculum and pack cannot
  drift silently.
- **Revision unit:** every edit creates a new immutable revision; revisions are
  reviewed and lifecycle-tracked independently.

## Authoritative content mix

Packs combine four explicitly grounded content forms:

1. **Reviewed project-written explanations** — original prose in `explanations`
   and concept statements; the primary teaching form, never unexamined model
   memory.
2. **Structured claims** — `claims[]` with stable `claim_id`, `statement`,
   `claim_type`, `scope` (`subject`, `topic`, `api`, `api_version`,
   `implementation`, `implementation_version`), `source_ids`, `locators`, and
   `outcome`. Every claim is validated through `evaluate_claim_support`
   against the SQLite source registry's capabilities, authority, scope,
   implementation/version, freshness, and conflicts.
3. **Precise source locators** — every claim cites at least one locator per
   cited source with the registered URL, section title, and optional anchor and
   paragraph description, so a reviewer can resolve the exact documentation.
4. **Limited licensed excerpts** — optional `excerpts[]` with exact `text`,
   source ID, registered-URL locator, licence name, and attribution. Excerpts
   are bounded per item and per pack, require a policy-allowed licence matching
   the source registry record, and require attribution notes. Original
   explanations are the default; the pilot stores only two short attributed
   PostgreSQL License excerpts (354 characters total).

## Trust rubric and maintainer/reviewer boundaries

- **Statuses (`PACK_STATUSES`):** `draft` → `reviewed` → `active` →
  `superseded`; `stale` when invalidated; `quarantined` on rejection or
  withdrawal.
- **Author/agent:** creates and fixes draft revisions by importing authored
  pack JSON (`research import`). Authors cannot approve their own content.
- **Independent reviewer (fresh read-only):** validates technical truth and
  locators against primary sources using
  `workflows/knowledge-pack-contract.md`, and submits a
  `schema_version: 1` review result with `reviewer.identity`,
  `fresh_context: true`, `content_digest`, `decision`
  (`approve`/`reject`/`changes_requested`), checks, and structured findings
  (`high`/`medium`/`low`/`info`, open/resolved with resolution and timestamp).
  Reviewer identity must differ from the pack author. Approval requires all
  automated validation to pass, all reviewer checks to pass, and zero open
  blocking (`high`/`medium`) findings; otherwise the revision is quarantined
  (reject) or stays draft (changes requested).
- **Maintainer:** controls publication/withdrawal (`research publish` requires
  `--maintainer` and `--reason`; `research quarantine` requires reason/actor).
  A revision can be published only after independent approval, with current
  validation/freshness passing. Publishing supersedes the previous active
  revision; withdrawal/quarantine clears the active pointer.
- **Trust = all of:** revision status `active`, current validation passes
  (schema, outcomes/prerequisites, claims, locators, conflicts,
  licences/excerpts), computed freshness passes, latest review approves the
  exact `content_digest`, reviewer is independent with fresh context, and no
  open blocking findings exist.

## Conflicts and implementation/version behavior

- Every claim declares its scope. Implementation-specific claim types
  (`implementation_behavior`, `default_value`, `exclusivity`, `performance`)
  require a concrete `implementation` and an explicit version
  (`implementation_version` or `api_version`) matching the cited source's
  registered implementation/version scope. Generic textbooks cannot prove
  implementation behavior.
- Conflicting registered sources cannot jointly support one claim
  (`evaluate_claim_support` rejects the pair). If a pack cites two sources with
  a declared conflict anywhere, it must include a scope-specific
  `conflict_resolutions[]` entry naming both sources, the scope, the selected
  `preferred_source_id`, resolution text, and affected claim IDs; the preferred
  source must agree with the registry's declared preference. Version/product
  differences are represented as separate scoped claims (for example
  ExampleDB 1.0 vs 2.1) rather than merged prose.

## Licence limits

- Policy lives under `policy.json` `knowledge_packs`: `max_excerpt_chars`
  (600), `max_pack_excerpt_chars` (1200), and
  `excerpt_allowed_licences` (CC BY, CC BY-SA, CC0, Public domain, PostgreSQL
  License, MIT, BSD-3-Clause). Default content is original explanation with no
  excerpt.
- An excerpt is rejected unless its source licence name is policy-allowed,
  `licence_name` matches the registry record, attribution notes exist,
  attribution is present, the locator URL is registered for that source, and
  both per-item/total limits pass. Tightening policy makes existing packs fail
  validation. No third-party text is stored without attribution/licence
  metadata.

## Versioning, freshness, and invalidation

- Each revision stores immutable `content_digest` (canonical content) and
  `digest` (identity + revision + content digest), `curriculum_fingerprint`,
  and a `source_checksums` snapshot. DB tables:
  `knowledge_packs`, `knowledge_pack_revisions`, `knowledge_pack_reviews`,
  `knowledge_pack_claims`, and `knowledge_pack_dependencies`.
- Freshness checks valid-time (`valid_until`), review age
  (`fresh_after_days`), curriculum fingerprint changes, source active/fresh
  status and record checksums, and dependency pack revision/status/freshness.
  Time-based expiry is computed dynamically (preflight reports stale and
  refuses trusted content).
- Source updates/status changes/imports, curriculum/policy sync, dependency
  publication, explicit `correction --pack`, and `research quarantine`
  propagate staleness inside the same transaction: active/reviewed pack
  revisions become `stale`, active pointers clear, `knowledge_pack_stale`
  events are written, and a first-class `correction` marks dependent durable
  content and assessment evidence stale, recomputes metrics, repairs scheduling,
  and hides pack-bound content from trusted read paths. Original sessions,
  assessment events, and history values are preserved (append-only stale
  metadata). Restoring a reviewed/published revision restores trust; stale
  content stays stale until regenerated/reviewed.

## Cross-topic prerequisites

- `prerequisites` must equal the curriculum prerequisite list. A pack may
  declare `dependencies[]` with `relation: prerequisite` only for curriculum
  prerequisites, or `relation: related` only for targets listed in
  `related_targets` (with reasons). Each dependency may pin
  `pack_id`/`revision`/`digest`.
- A dependent pack's freshness fails when the prerequisite/related pack is
  missing, superseded, non-active, unstale, or has a changed digest; this
  cascades to dependents and their downstream content/evidence. Prerequisite
  instruction itself remains governed by the lesson preflight evidence rules.

## Canonical claim/revision layer

- Pack revisions are the canonical revision layer (immutable snapshots with
  independent reviews and lifecycle). Structured claims are first-class records
  within each revision, normalized in `knowledge_pack_claims` for query/provenance
  and referenced by stable `claim_id` from explanations, concepts,
  misconceptions, prompts, and conflict resolutions.
- A separate global cross-pack claim registry is deliberately deferred: one
  claim belongs to its pack revision and is copied forward by new revisions.
  This avoids a second unversioned authority while preserving claim-level
  provenance and downstream invalidation.

## Start-time readiness and automatic research handoff

- `study.py readiness --target <subtopic-id> [--mode learn|revise|interview] [--json]`
  is a read-only gate run before any learn/revise/interview start. It reports
  knowledge-pack status/trust/binding and canonical pack content when trusted,
  trusted teaching content counts by type, explicit non-teaching counts
  (quarantined/draft/stale/legacy), scope and trusted terminology context, the
  taught-concept ledger, ready/blocked decision, blocked reasons, and
  structured remediation. **Quarantined/draft/stale material is NOT teaching
  material.** Session start does not rely on discovering a missing pack only at
  finish; verification remains the end-of-session accuracy/evidence audit net.
- `start --mode revise` and `start --mode interview` run the readiness gate for
  every target and refuse atomically (no session/pointer/events) with clear
  remediation when a target lacks a current trusted independently reviewed
  published pack. A trusted pack is usable canonical material even if no
  approved notes/cards exist; quarantined legacy content never makes revise
  ready. `start --mode learn` refuses `provisional_ungrounded` unless policy
  `knowledge_packs.allow_provisional_instruction` is explicitly `true`.
  Interview sessions bind the current pack and use its canonical scope and
  trusted terminology context.
- When readiness is blocked because the pack is missing/untrusted/draft/stale/
  quarantined, the agent **automatically runs the `research` workflow** (fresh independent
  read-only reviewer required): author
  or refresh the draft pack grounded in registered primary sources, use a fresh independent
  read-only reviewer distinct from the author (never self-approve),
  publish with an explicit maintainer identity (`research publish --maintainer
  ... --reason ...`), then reload readiness/preflight and start from the
  canonical pack. No independent review or maintainer bypass is permitted.
- `content list` and `content show` add `teaching_allowed`/`trust_label`/
  `teaching_note`; quarantined/draft/stale rows are marked NON-TEACHING (NOT
  teaching material) and are never a teaching/revise/interview basis. The
  per-target taught-concept ledger constrains revise assessments; out-of-scope
  concepts are rejected with the allowed list, and `assess --preview` is an
  explicit diagnostic/unscored preview excluded from the ledger.

## No current pack

- `preflight` still records a versioned preflight: `knowledge_pack.status =
  "not_available"` (or `draft`/`stale`/`quarantined`/`invalid`),
  `grounding.mode = "provisional_ungrounded"` with
  `provisional_instruction_allowed: false` by default,
  `durable_content_verifiable = false`, and fallback descriptions pointing to
  the research workflow. `policy.json` defaults
  `knowledge_packs.allow_provisional_instruction` to `false`; provisional
  preflight/instruction remains available only as an explicit policy opt-in
  fallback, and `start --mode learn` refuses `provisional_ungrounded` unless
  that policy is explicitly `true`. Even under explicit opt-in, provisional
  durable work remains unverified and cannot pass normal verification/finish.
- Normal-path trust is closed: `verify-session`'s `knowledge_pack_grounding`
  automated check requires a current trusted pack, a session bound to that
  pack, and matching pack provenance on every durable content item and
  assessment event. Without a pack, provisional notes/cards/glossary/artifacts
  and assessments remain unverified drafts; a reviewer approval cannot make
  the run `verified`; normal `finish` refuses atomically. `finish --interrupted`
  remains safe, and only an explicit audited maintainer override closes as
  `overridden` (never verified/approved). There is no policy bypass for the
  normal verification gate.

## Independent review

- Knowledge pack review uses `workflows/knowledge-pack-contract.md` and the
  `research` skill. The reviewer is a fresh read-only agent that fetches the
  cited primary sources and returns a host-independent JSON result file; the
  recorder validates and stores it transactionally (`research review`). The
  pilot review is stored in `knowledge_packs/reviews/db.foundations.purpose-r1.json`
  and in `state/study.db`, and binds the exact revision `content_digest`.

## Storage, migration, export, and rollback

- Schema v7 adds the pack tables and `pack_id`/`pack_revision`/`pack_digest`
  columns on `content_items`; see `STORAGE.md`.
- `migrate_json_to_sqlite.py --export-json` writes
  `knowledge_packs/export.json`; initial bootstrap and v6→v7 upgrade backfill
  import it transactionally. `research export/render/restore` provide
  deterministic export, regeneration, and transactional restore; parity checks
  normalized pack rows, claims, dependencies, reviews, digests, and export
  freshness. Rollback to JSON mode deletes `state/study.db`; the next bootstrap
  restores sources from `resources.json` and packs/reviews/statuses from
  `knowledge_packs/export.json`.

## Acceptance tests

Measured in `tests/test_knowledge_packs.py` (isolated temporary roots; no real
state mutation):

- Pack schema/layers/outcomes/prerequisites, claims/locators/versions,
  conflicts/resolutions, immutability, idempotent import.
- Draft → reviewed → active → superseded, reject → quarantined,
  changes_requested → draft; reviewer independence, malformed contract,
  blocking findings/checks, maintainer publish requirements, publish failure
  rollback.
- Bounded licensed excerpts, licence mismatch, attribution, per-item and
  per-pack limits, policy tightening.
- Source update / correction --pack / quarantine invalidation with correction
  audit, stale content/evidence, preserved sessions/history, hidden trusted
  read paths, and refreshed preflight fallback.
- Preflight pack loading, blueprint claim/concept mapping, revision staleness,
  dependency cascade, dynamic time-based freshness, dependency validation.
- Start-time readiness gate (read-only), trusted vs quarantined/non-teaching
  counts, canonical pack/scope/terminology output, atomic revise/interview
  refusal with research remediation, taught-concept ledger and preview scope,
  content quarantine marking, automatic research handoff docs/skills.
- No-pack default learn refusal with explicit policy opt-in provisional
  start/instruction, failed verification approval, atomic normal-finish refusal,
  safe interrupted finish, audited override never verified, and revise/interview
  gating including legacy ungrounded verification refusal.
- Deterministic export, bootstrap/rollback restore, restore idempotency,
  normalized/digest backfill, tamper detection and recovery, failure rollback.
- Pilot pack technical contract: exact curriculum outcomes, PostgreSQL 19
  scoped sources/locators, excerpts/licence, explicit WAL-vs-audit
  misconception correction, independent review evidence and digest binding,
  preflight loading, parity.
- CLI/docs/schema/skill/architecture parity and policy configuration.
