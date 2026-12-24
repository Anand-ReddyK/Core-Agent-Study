---
name: research
description: Research primary sources and build, validate, independently review, publish, and export trusted knowledge packs. Use when preparing canonical teaching material, refreshing a stale pack, or auditing pack provenance/freshness.
---

# Research

Build reviewed knowledge packs that become the canonical teaching source of
truth. Teach, review, and publish truth — never copy long source passages or
trust model memory alone.

## Workflow

1. **Resolve the target and scope.** Read `curriculum.json`, `policy.json`,
   `KNOWLEDGE_PACKS.md`, `workflows/knowledge-pack-contract.md`, and
   `STORAGE.md`. Resolve the exact subtopic ID, outcomes, prerequisites,
   related targets, and any existing pack:
   ```bash
   set -euo pipefail
   python3 scripts/study.py research list --json
   python3 scripts/study.py research show --target <subtopic-id>
   ```
   Use `syllabus` to fix curriculum outcomes/prerequisites first; pack outcomes
   must match the curriculum exactly.
2. **Curate primary sources in the SQLite registry.** Search the registry and
   add scoped primary documentation/standards/textbooks with exact URLs,
   authority type, subjects/APIs/topics, implementation/version scope,
   capabilities, access/review dates, licence/attribution notes, and conflicts:
   ```bash
   set -euo pipefail
   python3 scripts/study.py source list --subject <subject> --fresh
   python3 scripts/study.py source add --id <SOURCE-ID> --authority-type primary_documentation \
     --url <primary-url> --use "..." --caution "..." --subject <subject> \
     --implementation <Implementation> --implementation-scope "..." \
     --version-scope "..." --version <major> --capability technical_semantics \
     --capability implementation_behavior --capability coverage \
     --licence-name "<licence>" --licence-url <licence-url> \
     --attribution-notes "..." --accessed-at <YYYY-MM-DD> \
     --status active --reviewer <reviewer> --reason "<why verified>"
   python3 scripts/study.py source check-claim --source <SOURCE-ID> \
     --claim-type <claim-type> --subject <subject> --api <API> \
     --api-version <version> --implementation <Implementation> \
     --implementation-version <version>
   ```
   Never cite an unregistered or stale source; source-ID existence alone never
   proves a claim. Keep implementation/version behavior scoped to matching
   primary sources; record conflicts explicitly and prefer primary evidence.
3. **Draft the pack** at `knowledge_packs/<subtopic-id>.json` with
   `schema_version: 1`, `pack_id`/`target` = subtopic ID, `revision`, `title`,
   `author`, `version_scope`, `valid_until`, `licence_notes`, `sources`,
   `outcomes`/`prerequisites` (exact curriculum), `related_targets`,
   `dependencies`, structured `claims` (scoped, capability-validated, precise
   locators with registered URL + section/anchor/paragraph), reviewed
   `explanations`, `core_concepts`/`deferred_concepts`, `misconceptions`
   (wrong model + precise correction), outcome-linked `assessment_prompts`,
   `visuals`, bounded attributed `excerpts` only when allowed, and
   `conflict_resolutions`. Follow the architecture in `KNOWLEDGE_PACKS.md`.
4. **Validate and import as a draft** (new revisions are immutable; fix content
   by importing the next revision):
   ```bash
   set -euo pipefail
   python3 scripts/study.py research validate --file knowledge_packs/<subtopic-id>.json --json
   python3 scripts/study.py research import --file knowledge_packs/<subtopic-id>.json
   python3 scripts/study.py research validate --target <subtopic-id> --revision <n> --json
   ```
   Only reviewed/published revisions become trusted; a draft does not replace
   the active pack.
5. **Independent technical review.** In a fresh read-only reviewer context
   (separate agent/session; not the author), follow
   `workflows/knowledge-pack-contract.md`, fetch the cited primary sources,
   verify every technical statement/locator/scope/version/licence/outcome and
   explicitly check misconception corrections. Write the schema_version 1 JSON
   result file and submit:
   ```bash
   python3 scripts/study.py research review --target <subtopic-id> \
     --revision <n> --reviewer-file /tmp/pack-review.json --json
   ```
   Approve requires all checks passed, no open high/medium findings, and
   passing automated validation/freshness. Resolve findings and review a new
   revision when required; do not self-approve or approve with open blocking
   findings.
6. **Maintainer publish.** After independent review approval, a maintainer
   publishes with explicit identity and reason:
   ```bash
   python3 scripts/study.py research publish --target <subtopic-id> \
     --revision <n> --maintainer <maintainer> --reason "<decision rationale>"
   ```
   Publishing supersedes the previous active revision. Withdraw invalid packs
   with `research quarantine --target <id> --reason "..." --actor <maintainer>`,
   which propagates corrections to dependent content/evidence.
7. **Refresh, check, and export.**
   ```bash
   set -euo pipefail
   python3 scripts/study.py research check --json
   python3 scripts/study.py research render
   python3 scripts/study.py research export --output /tmp/knowledge-packs.json
   ```
   A source update, curriculum/policy change, dependency change, time expiry,
   or correction marks packs stale and invalidates dependent content/evidence;
   create a new revision, review, and publish. Exported
   `knowledge_packs/export.json` is the reproducible rollback view
   (`research restore --file ...`).
8. **Automatic handoff from learn/revise/coach/interview and readiness.** Before
   any learn/revise/interview start, run
   `python3 scripts/study.py readiness --target <subtopic-id> --mode <learn|revise|interview> --json`.
   When readiness is blocked because the pack is missing/untrusted/draft/stale/
   quarantined, automatically execute this research workflow without waiting for
   a separate user request: author/import a valid draft grounded in registered
   primary sources; have a **fresh independent read-only reviewer distinct from
   the author** review the revision (never self-approve); publish with an explicit
   maintainer identity (`research publish --maintainer ... --reason ...`); then
   reload readiness (and preflight for learn) and hand back to the study skill so
   teaching/revision/interview loads the canonical pack, scope, and terminology
   context. Publication still requires independent review and maintainer identity
   — no bypass. Quarantined/draft/stale content is NOT teaching material.
   `policy.json` defaults `knowledge_packs.allow_provisional_instruction` to
   `false`: `start --mode learn` refuses `provisional_ungrounded` unless
   explicitly opted in, and `start --mode revise`/`interview` always require a
   current trusted published pack. Even with an explicit provisional opt-in,
   `verify-session`'s `knowledge_pack_grounding` check fails, durable content
   stays unverified, and normal `finish` refuses (safe `--interrupted` or audited
   maintainer override only, never verified). Do not bypass the gate; research
   and publish the pack first.

## Completion

The SQLite source registry contains reviewed primary sources with scope and
capability metadata; the pack revision validates and is independently reviewed
without open blocking findings; a maintainer published it as active; `research
check` reports export freshness and trusted active packs; downstream notes,
cards, glossary entries, artifacts, and assessments carry matching pack
provenance and are verified/closed normally.
