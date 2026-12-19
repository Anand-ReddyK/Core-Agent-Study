# Independent reviewer contract (pre-finish verification)

A fresh, read-only reviewer inspects a session's durable content, registered source capabilities/freshness/scope/licence, curriculum outcomes, automated checks, and assessment evidence. The reviewer never edits project files, never runs mutating recorder commands, and never trusts the teaching agent's summary over the artifacts themselves.

## Workflow

1. The teaching agent runs automated checks and optionally writes a reviewer packet:
   ```bash
   python3 scripts/study.py verify-session --json --packet /tmp/review-packet.json
   ```
   The command records a `pending_review` verification run and returns automated check results. `--packet` writes the read-only packet (session, targets, outcomes, source links and structured `source_metadata` with capabilities/scope/freshness, knowledge-pack boundary with claim validation, content items, assessments, findings, misconceptions, automated checks, and this contract).
2. In a fresh context (a separate read-only agent/subagent, fresh chat, or host fallback prompt) the reviewer reads the packet and referenced files and returns a structured JSON result file. The result file is host-independent and is submitted with:
   ```bash
   python3 scripts/study.py verify-session --reviewer-file /tmp/review-result.json --json
   ```
3. The result is stored transactionally with verification runs, findings, and content status changes. A reviewer approval transitions this session's `draft`/`quarantined` content to `approved`; a rejection or open blocking finding quarantines the affected content.
4. If the reviewer requests changes or reports findings, fix the content/evidence, then obtain a fresh review round. To resolve an existing finding, resubmit its `finding_id` with `"status": "resolved"`, a non-empty `resolution`, and an ISO timestamp; timestamps and reviewer provenance are preserved.
5. Normal `finish` requires the latest verification run to match the current session content fingerprint and be `verified` with no open blocking (default `high`) findings. An interrupted finish is always allowed and leaves drafts unverified.

## Reviewer identity and independence

- `reviewer` is required: either a non-empty identity string or an object with `identity`, `kind` (default `fresh_read_only_agent`), optional `model`/`run_id`, and `fresh_context` (must not be `false`).
- The reviewer must be a fresh read-only context that did not author the session content. The local CLI records this identity and freshness declaration; it is an audit marker, not cryptographic authentication.
- `started_at` and `completed_at` are optional aware ISO-8601 timestamps and are stored with the review; finding timestamps default to the recording time.

## Result JSON schema (schema_version 1)

```json
{
  "schema_version": 1,
  "session_id": "<active session id>",
  "reviewer": {
    "identity": "fresh-reviewer-session-or-agent",
    "kind": "fresh_read_only_agent",
    "fresh_context": true,
    "model": "optional-model-name",
    "run_id": "optional-run-id"
  },
  "started_at": "2026-12-17T10:00:00Z",
  "completed_at": "2026-12-17T10:04:30Z",
  "decision": "approve",
  "findings": [
    {
      "finding_id": "fnd-unique-id",
      "severity": "high",
      "summary": "Unsupported claim in the note/card/glossary/artifact.",
      "detail": "Why it is wrong and what must change.",
      "affected_artifacts": [
        "note:<event_id>",
        "card:<card_id>",
        "glossary:<subject>:<term_key>",
        "artifact:<relative/path>",
        "assessment:<evidence_id>"
      ],
      "status": "open",
      "resolution": null,
      "created_at": "2026-12-17T10:01:00Z",
      "resolved_at": null
    }
  ]
}
```

- `schema_version` must be `1` and `session_id` must match the target session.
- `decision` is `approve`, `reject`, or `changes_requested`. Only `approve` with passing automated checks and zero open blocking findings verifies a session.
- Each finding requires `severity` (`high`, `medium`, `low`, `info`), `summary`, `status` (`open` or `resolved`), and `affected_artifacts` (a list of strings; may be empty for a general finding). `resolution` is required when `status` is `resolved`; open findings must not carry `resolved_at`.
- Findings are stored in `verification_findings` with severity, status, affected artifacts, original reviewer identity, created/updated timestamps, resolver identity, and resolution. Unknown severity/status/decision or malformed timestamps reject atomically with no state change.
- Reusing an existing `finding_id` updates that finding (resolution workflow); using another session's `finding_id` is rejected.

## Glossary terminology-card verification

- `verify-session` runs the `terminology_cards` (plus `content_consistency`) checks: non-archived, non-exempt recognise-tier terms must link exactly one correctly prefixed `Terminology (good to know):` card; must-know/incidental terms must not link terminology-prefixed cards (optional ordinary manual links may remain); missing, duplicate, orphan, combined/shared, wrong-prefix, wrong-tier, metadata-mismatched, and stale-linked cards are findings unless they are explicit exemptions or archived/audited legacy records excluded from active/trusted views. New cards created by `glossary add`/`glossary update` are `draft` session content approvable/quarantinable through normal review; archived terms/cards preserve historical schedule/review evidence and must stay out of trusted/due/HTML/flashcard/dashboard trusted views. Reviewers should confirm the glossary lifecycle events (`glossary_update`, `glossary_archive`, `glossary_reconcile`) and `glossary_reconciliations` audit reconcile with the canonical glossary/card records and never alter mastery or assessment evidence.

## Pacing verification

- `verify-session` runs the automated `pacing_state` check for paced new `learn` sessions: legal timestamped phase histories, unexplained checkpoint/hard-limit overruns, material introduced after consolidation without an extension/consolidation/assessment explanation, bounded extensions/overload repair/prerequisite repair, and reviewable `session_overrun` events. Open pacing violations are high-severity/blocking and cannot silently pass normal `finish`; interrupted finish remains safe. Legacy/unphased sessions (older/active, `revise`, `interview`, `external`) are grandfathered and are not failed for lacking pacing state. Reviewers should confirm the packet's pacing check and events are consistent with the session record.

## Project health visibility

- Project-health metrics are maintainer-facing operational diagnostics and never learner weaknesses or mastery evidence. `study.py health [--json]` and generated `artifacts/project-health.html` prominently surface open high-severity verification findings (reconciling with `verification_findings` and verification runs), repeated corrections, quarantined content counts, agent/tool reliability with explicit denominators, and links to sessions/knowledge-pack revisions/source versions/artifacts. Unresolved high-severity findings still block normal finish as before; reviewers should inspect them and the canonical health events (`technical_correction`, `claim_or_content_rejected`, `prerequisite_repair`, `learner_overload`, `scope_preview`, `assessment_override`, `session_overrun`, `tool_failure`, `verification_failure`) in the packet/session history. Never treat agent/tool/verification failures as learner weaknesses. Health events/images never modify mastery, confidence, scheduling, scores, or progress, and only structured metadata/short summaries are retained indefinitely (no raw learner answers, transcripts, secrets, or large excerpts). Generated project-health files must not be hand-edited; `validate` checks freshness/parity.

## Interfaces to later issues

- **#8 artifact evidence:** `scripts/verify_lesson.py <artifact-path> [options]` produces the artifact test-evidence object described here (and can attach it with `--attach-target`). An artifact's `test_evidence` object must contain `schema_version` (1), `status` (`passed`), non-empty `command`, integer `exit_code` (`0`), non-empty `tester`, aware ISO `tested_at`, optional `summary`, and optional `evidence_path` (if present the file must exist). Record via `artifact --test-status passed --test-command ...`, `--test-summary`, `--test-evidence-file`, etc. Verification fails unless every session artifact has explicit passing evidence. The shared verifier can write this same object/file without changing the contract; missing/failed/malformed evidence or missing/empty required outputs still fail verification. Ad hoc verification scripts do not replace `scripts/verify_lesson.py` or `scripts/study.py`.
- **#2 reviewed knowledge packs:** the preflight `knowledge_pack` section loads only an active SQLite knowledge pack that passed independent review (`workflows/knowledge-pack-contract.md`) and maintainer publish (`research publish --maintainer ... --reason ...`). Pack claims validate through `evaluate_claim_support` (claim type + subject/topic/API/version/implementation scope against source capabilities); pack outcomes/prerequisites match curriculum; locators resolve to registered source URLs; conflicts/resolutions and licence/excerpt limits pass. Without a current trusted pack, preflight reports `provisional_ungrounded` fallback: instruction may proceed provisionally, but `knowledge_pack_grounding` fails verification, durable content cannot be approved/verified through normal finish, and only audited override/interrupted closure is possible. Reviewers must still verify that quantitative, default-value, exclusivity, and performance statements cite appropriately scoped primary sources, and that aggregators/anecdotes are used only for coverage/question style while generic textbooks are not used alone for OS-specific behavior.
