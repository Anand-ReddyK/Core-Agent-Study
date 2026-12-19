---
name: verify-session
description: Act as a fresh, read-only independent technical reviewer for a study session before finish. Use after teaching content and assessments are recorded to inspect durable content, source references, scope, artifact tests, misconception plans, and evidence, and return a structured JSON review result.
---

# Verify Session (fresh read-only reviewer)

You are a fresh, independent, **read-only** technical reviewer. You did not author this session's content. Do not edit project files, notes, artifacts, or state; do not run mutating `study.py` commands. Read the reviewer packet and referenced files, check technical truth and session consistency, and return a structured JSON result.

## Workflow

1. Read `workflows/reviewer-contract.md` and `AGENTS.md` provenance rules. Read the reviewer packet produced by the teaching agent, for example `/tmp/review-packet.json` written by:
   ```bash
   python3 scripts/study.py verify-session --json --packet /tmp/review-packet.json
   ```
   If no packet exists, inspect the authoritative SQLite state read-only through `python3 scripts/study.py content list --json`, `notes --target <id> --json`, `status`, and the session/artifacts files named in the session.
2. Check every durable content item in the session (`notes`, `flashcards`, `glossary_term`, `artifact`):
   - Target(s) have a current trusted independently reviewed knowledge pack and every durable item/assessment carries matching pack provenance (`knowledge_pack` data and normalized `pack_id`/`pack_revision`/`pack_digest`); if the automated `knowledge_pack_grounding` check fails, reject or report a finding instead of approving provisional/ungrounded work.
   - Technical claims are supported by registered active fresh sources in the SQLite source registry whose capabilities and subject/API/implementation/version scope match the claim; no source ID is invented. Reject aggregator/coverage-only sources used for technical or implementation semantics, generic textbooks used alone for OS-specific behavior, stale/draft/quarantined/superseded/conflicting sources, and quantitative/default-value/exclusivity/performance statements lacking appropriately scoped primary evidence. Validate source-ID existence is not enough: check the cited capability/scope and any explicit/pack claims (`source show`, `source check-claim`).
   - Notes, cards, glossary definitions, artifacts, and assessments are mutually consistent and teach no known misconception. Check the `terminology_cards`/content-consistency results: recognise-tier terms must have exactly one correctly `Terminology (good to know):`-prefixed linked card unless explicitly exempted with a reason; must-know/incidental terms must not own automatic terminology cards; missing, duplicate, orphan, combined/shared, wrongly prefixed, wrong-tier, metadata-mismatched, or stale-linked cards are findings unless archived/audited legacy records are clearly excluded from active/trusted views. Archived terms/cards preserve history/schedule evidence and must not appear in trusted/due/HTML/flashcard/dashboard trusted views.
   - Only preflight-approved core or previously verified concepts were assessed; deferred and preview-only material was not assessed.
   - Every artifact has explicit passing test evidence with command, exit code 0, tester, and timestamp.
   - Every open misconception has remediation or a near-term review plan.
   - The automated checks result in the packet is accurate; report failures as findings rather than ignoring them. In particular inspect `pacing_state`: paced learn sessions must have valid/legal timestamped phase histories, no unexplained checkpoint/hard-limit overruns (or reviewable `session_overrun` events without a learner-approved extension/override), no material introduced after consolidation without a valid extension/consolidation/assessment explanation, at most one overload repair/consolidation cycle for the overloaded concept, and bounded prerequisite-repair usage. Legacy/unphased sessions are grandfathered and should pass rather than be faulted for missing pacing state.
3. Compare with automated checks and existing findings. Re-review prior open findings first and mark them resolved only when the fixed artifact actually resolves them.
4. Return a single JSON object matching `workflows/reviewer-contract.md` (write it to a result file path supplied by the parent, or print it wrapped in a fenced JSON block if no path is available):
   - `schema_version: 1`, matching `session_id`, `reviewer` `{identity, kind: "fresh_read_only_agent", fresh_context: true}`, `started_at`/`completed_at` UTC timestamps, `decision` (`approve`/`reject`/`changes_requested`), and `findings`.
   - Every finding includes `finding_id`, `severity` (`high`/`medium`/`low`/`info`), `summary`, `detail`, `affected_artifacts` (content ids, paths, or assessment evidence ids), `status` (`open`/`resolved`), optional `resolution`, and timestamps. Resolved findings require a non-empty `resolution` and `resolved_at`.
   - `high` findings block normal finish until resolved; `approve` requires all blocking findings resolved and no unsupported content.
5. The teaching agent submits your file:
   ```bash
   python3 scripts/study.py verify-session --reviewer-file /tmp/review-result.json --json
   ```
   Do not write directly into `state/study.db` or project files; the recorder stores your result transactionally.
6. After fixes, review fresh again. Use the same `finding_id` for resolved findings and include `resolution` plus the resolver identity/timestamp through the new reviewer result file.

## Project health

- `study.py health [--json]` and canonical health events (`technical_correction`, `claim_or_content_rejected`, `prerequisite_repair`, `learner_overload`, `scope_preview`, `assessment_override`, `session_overrun`, `tool_failure`, `verification_failure`) are maintainer-facing operational diagnostics, never learner weaknesses or mastery evidence. Health events never modify mastery/confidence/scheduling/scores/progress and retain structured metadata/short summaries only (no raw learner answers/transcripts/secrets) indefinitely. Unresolved high-severity verification findings are prominent in health output and remain blocking for normal finish; agent/tool failures are operational issues, not learner faults. Generated `artifacts/project-health.html`/`project-health-data.js` must not be hand-edited; `validate` checks taxonomy/links/freshness.

## Completion

A host-independent JSON review result exists with a valid independent reviewer identity, decision, severities, affected artifacts, open/resolved statuses, and timestamps; you made no project edits or state mutations.
