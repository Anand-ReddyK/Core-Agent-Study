# Knowledge pack independent review contract

A fresh, read-only technical reviewer checks a draft knowledge pack revision
against the cited primary sources before it can be marked `reviewed` and
published as trusted teaching input. The reviewer never edits project files,
state, or sources.

## Workflow

1. Author/agent imports a draft (`research import --file knowledge_packs/<target>.json`)
   and runs `research validate --target <target> --revision <n> --json`.
2. The reviewer reads the authored pack, the structured source records
   (`source show --id ...`), the generated `resources.md`, and fetches the
   cited primary documentation/standards. The reviewer verifies every claim,
   explanation, concept, misconception correction, assessment prompt, locator,
   scope/version, licence/excerpt, and curriculum outcome/prerequisite match.
3. The reviewer writes a host-independent JSON result file and returns it via:
   ```bash
   python3 scripts/study.py research review --target <target> --revision <n> \
     --reviewer-file /tmp/pack-review.json --json
   ```
4. Approval moves the revision to `reviewed` only when automated validation
   passes, all checks pass, and no open blocking (`high`/`medium`) findings
   remain. Rejection moves it to `quarantined`; `changes_requested` leaves it
   `draft` (the author imports a new revision after fixes).
5. A maintainer publishes the reviewed revision (`research publish --target ...
   --revision ... --maintainer ... --reason ...`). Only then does preflight
   load it as trusted teaching input. `research check` verifies export freshness
   and all active packs trusted.

## Result JSON schema (schema_version 1)

```json
{
  "schema_version": 1,
  "pack_id": "db.foundations.purpose",
  "revision": 1,
  "content_digest": "<immutable revision content digest>",
  "reviewer": {
    "identity": "fresh-reviewer-session-or-agent",
    "kind": "fresh_read_only_agent",
    "fresh_context": true,
    "model": "optional-model"
  },
  "started_at": "2026-12-17T11:27:06Z",
  "completed_at": "2026-12-17T11:29:55Z",
  "reviewed_at": "2026-12-17T11:29:55Z",
  "decision": "approve",
  "summary": "Why the pack is accurate (or what must change).",
  "checks": [
    {"id": "technical_truth", "passed": true, "notes": "checked against PG 19 docs"},
    {"id": "locators", "passed": true, "notes": "..."},
    {"id": "scope_version", "passed": true, "notes": "..."},
    {"id": "licence_excerpts", "passed": true, "notes": "..."},
    {"id": "outcomes_claims", "passed": true, "notes": "..."},
    {"id": "wal_vs_audit_misconception", "passed": true, "notes": "..."}
  ],
  "findings": []
}
```

- `pack_id`, `revision`, and `content_digest` must match the reviewed revision
  exactly.
- `reviewer.identity` must differ from the pack author; `fresh_context` must
  not be `false`; `kind` defaults to `fresh_read_only_agent`.
- `decision` is `approve`, `reject`, or `changes_requested`.
- `reviewed_at` (or `completed_at`) is an explicit aware ISO timestamp.
- `checks[].id`/`passed`/`notes` are validated; failed checks block approval.
- A finding has `finding_id`, `severity` (`high`/`medium`/`low`/`info`),
  `status` (`open`/`resolved`), `summary`, optional `detail`,
  `affected_artifacts`, and for resolved findings `resolution` plus aware
  `resolved_at`. Open findings cannot carry `resolved_at`. Open
  `high`/`medium` findings block approval; `low`/`info` findings can remain
  open as documented follow-ups.
- The recorder stores the review transactionally in `knowledge_pack_reviews`
  with the reviewer identity/kind/freshness, decision, digest, findings, and
  timestamps. Reviews are immutable audit evidence; later review rounds create
  new review records against a new revision.
- Independent review is an audited trust boundary: identity/freshness are
  declared and recorded by the local CLI, not cryptographically authenticated.

## Trust and technical rubric

- **Technical truth:** each statement matches the cited primary
  documentation/standard within the declared implementation/version scope.
  No unsupported extrapolation, deprecated behavior presented as current, or
  employer/frequency claims.
- **Precise locators:** URLs are registered for the cited source; section,
  anchor, and paragraph descriptions resolve to the claim's support. Every
  cited source has a locator.
- **Scope/version:** implementation-specific claims name a concrete
  implementation and version; conflicting sources are scoped separately and
  resolved explicitly; generic textbooks are not used alone for
  implementation-specific behavior.
- **Licence/excerpts:** excerpts are short, exact, attributed, and under the
  policy licence allow-list and character limits; explanations are original.
- **Outcomes/coverage:** pack outcomes/prerequisites exactly match the current
  curriculum; core concepts and assessment prompts cover every curriculum
  outcome; misconceptions state the wrong model and a precise correction.
- **WAL-vs-audit pilot check:** the pilot pack must explicitly correct the
  misconception that the PostgreSQL WAL is an audit trail, explaining WAL's
  crash-recovery/durability/REDO/PITR role and the separate mechanisms needed
  for business-level who/why auditing.

## Reviewer boundaries

- Reviewer: technical truth/completeness decision only; read-only; cannot
  publish or edit content.
- Author: drafts/fixes revisions; cannot approve or publish without another
  identity.
- Maintainer: publication and withdrawal lifecycle control with recorded
  identity/reason, after independent review; cannot waive failed automated
  validation or freshness by publishing.
