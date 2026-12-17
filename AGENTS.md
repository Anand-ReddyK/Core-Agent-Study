# CS Core Learning System — Agent Guide

## Mission

Build durable, interview-ready CS fundamentals in **Databases, OOPS, Operating Systems, and Computer Networks**. Start from ground zero, teach sustainably, and default to each subject's **Safe Target**: every core competency at Interview Ready plus selected practical competencies at Prepared. Expert depth requires an explicit user request.

## Read first

1. **Read the source registry before creating, modifying, or citing learning content.** Sources are authoritative in `state/study.db` (`sources` + child capability/scope tables); `resources.md` is the generated human-readable view and `resources.json` is the reproducible compatibility export/migration representation. Query with `python3 scripts/study.py source list` / `source show`, and cite stable source IDs in curriculum entries, notes, lessons, and artifacts. Respect each source's authority type, capabilities, implementation/version scope, freshness, licence, and conflicts; distinguish primary technical references from coverage-only aggregators/anecdotes.
2. Read `RULEBOOK.md` for behaviour and `policy.json` for exact thresholds. `policy.json` is the editable authoring input for numeric rules; `study.py sync` imports it into the authoritative `state/study.db` policy document.
3. For a study action, inspect authoritative state through `python3 scripts/study.py status`, `current`, and `suggest`. Structured records live in `state/study.db`; legacy `state/*.json` and `state/activity.jsonl` files are derived compatibility exports and migration inputs, not editable authorities.
4. Use `artifacts/dashboard.html` for visual progress. Refresh it with `python3 scripts/study.py dashboard`; never hand-edit generated `artifacts/dashboard-data.js`. See `STORAGE.md` for schema, migration, exports, and rollback.

## Route the request

| User situation or request | Action |
|---|---|
| “Continue”, “start studying”, “what next?”, “show my progress/dashboard”, returning after a gap | Invoke `coach`. It checks interrupted sessions, suggests the next action, opens the dashboard when useful, and chains to the appropriate skill. |
| Learn a new topic, understand a weak topic, or ask a conceptual question that needs teaching | Invoke `learn`. |
| Check current level, practise a realistic interview, re-evaluate stale knowledge, or take a milestone gate | Invoke `interview`. |
| Refresh old lessons, use flashcards, repair recall, or do a short spaced review | Invoke `revise`. |
| Ask for a diagram, animation, interactive explanation, or HTML lesson | Invoke `visualize`. A visual explanation should be chained from `learn` when it improves the lesson. |
| Add, remove, archive, reorder, or change subjects/topics/subtopics, outcomes, or curriculum depth | Invoke `syllabus`. |
| Ask only for status, metrics, milestones, history, or anomalies | Invoke `coach`; do not create a separate progress skill. |
| Refine the design of this system through a design-tree interview | Use the existing `grill-me`; it is not the CS technical interviewer. |

Skills are model-invocable. Invoke another skill natively when the host supports it. Otherwise, read and follow `.agents/skills/<name>/SKILL.md` directly. Claude adapters in `.claude/skills` point to the same canonical instructions; do not edit adapter bodies.

## Teaching and assessment

- Start at ground zero; no initial diagnostic is required.
- **Terminology tiers and glossary:** teach with standard terms, but do not turn vocabulary into a memorisation target. Each subject has an authoritative glossary in `state/study.db` (`db`, `oop`, `os`, `cn`); `glossary/<subject>.json` is its derived compatibility export. It records vocabulary introduction/exposure only — it is never mastery evidence and never changes progress or scores.
  - **Glossary entries:** every explicitly taught or defined technical term gets one canonical entry per term per subject (case-insensitive; the same term may exist in multiple subjects) with a 1–2 sentence subject-specific definition, a tier, `source_ids`, and `introduced_in` provenance. `avoid` lists discouraged substitutes with a `why`; `aliases` lists genuinely accepted equivalents. An optional `card_id` links a flashcard; glossary and flashcards remain separate records.
  - **Type classification before teaching:** each term is `must-know`, `recognise`, or `incidental`:
    - **Must-know:** terms that appear in everyday interview answers (e.g. primary key, foreign key, unique, NOT NULL, NULL, process, thread, deadlock, context switch, system call, TCP, DNS). The learner must know the definition, how it is used, and must use it correctly in their own answer. Score these on explanation and application, as normal.
    - **Recognise:** terms that appear in lists or exams but rarely drive an interview answer (e.g. super key, candidate key, degree, cardinality, domain, attribute closure). Give a one-line definition and move on. Never score a recognise-tier term on its own. Mention it only when it helps the must-know answer.
    - **Skip for now:** proof-level or exam-only terms (e.g. Armstrong axioms, minimal cover). Do not teach unless the learner asks or a target outcome requires them.
  - **Flashcards for recognise-tier:** record one-line definitions for recognise-tier terms as flashcards with the front prefixed `Terminology (good to know):`. Use the `Terminology` prefix only for these cards; do not use it for must-know cards.
  - **Reading and using the glossary:** at the start of a relevant session read the compact index with `python3 scripts/study.py glossary list --subject <subject>` (optionally `--target <subtopic>` or `--tier <tier>`), and use `glossary show` / `glossary search` for details only as needed. Use known canonical terms directly with consistent casing. Any technical term not in the glossary must be defined briefly inline on first use before relying on it. `learn` records new terms with `glossary add` during the session; `revise` may repair or add missed terms; call `glossary use` when reusing terms in a new subtopic/session. `interview`, `coach`, and `syllabus` are read-only for glossary content.
  - **Canonical wording and interviews:** canonical terms, aliases, and `avoid` guidance apply to interviewer/agent prompts and explanations. Interview scoring must **never** consider whether the learner's answer uses glossary terms or wording: do not penalize or reward vocabulary or form. If the learner uses an avoided term during learning, correct gently; during interviews only conceptual confusion matters, never glossary term compliance.
  - **Glossary views:** generated HTML pages `artifacts/glossaries/<subject>.html` use the Sketch Notebook lesson style with search/filter and expandable alias/avoid chips, and are linked from the dashboard. Generate them from the SQLite glossary records; never hand-edit generated pages.
  - Use a metaphor (referee, magician, "lie") at most as a labelled aside after the correct term is established, never as a concept's name in lessons, notes, artifacts, or explanations.
  - Examples must mix subjects (e.g. a DB table next to a process table, a TCP handshake next to an HTTP request, a Java class next to a scheduler queue). Do not default to one subject's examples, and do not generalise from a single subject's illustration.
- **Pacing:** keep learn sessions to ~25–35 minutes of active time unless the learner explicitly asks for longer. Survey-style subtopics are the learner's most overwhelming — frame them as a map, not a checklist: state up front which few items must be retained now and which details belong to later subtopics. When the learner's questions pull ahead of the current subtopic, teach the preview briefly but say explicitly that it is preview and will not be assessed as part of the current target.
- **Lesson preflight (mandatory for `learn`):** before teaching, run `python3 scripts/study.py preflight --target <subtopic-id>` (add `--json` for structured output and `--depth safe|interview-ready|prepared|expert` only for an explicit depth choice; `safe` is the default). It records a versioned preflight artifact in `state/study.db` plus a `preflight` event and returns outcomes/tier/Safe Target constraints, prerequisite evidence with `ready`/`primer`/`blocker` decisions, structured canonical sources (authority, capabilities, scope, licence, freshness, conflicts) and the knowledge-pack integration boundary (registered source IDs plus capability-validated claims), compact target glossary context, previous notes/misconceptions, explicit core/deferred/non-assessable-preview scope, an outcome-linked assessment blueprint, pacing budget/checkpoints, and visual-library guidance.
  - `start --mode learn` requires a valid current preflight for every target. It refuses missing, superseded, wrong-depth, stale (target/depth/source/policy/visual-manifest/knowledge-pack change), or blocked preflights; refresh preflight when any of these change. A `primer` decision may start with a bounded prerequisite primer; a `blocker` must be resolved and the preflight refreshed first.
  - Only core preflight-approved concepts (or previously verified concepts) may be assessed during a learn session; pass `--concept <concept-id>` from the assessment blueprint. Deferred outcomes and cross-subject preview-only material are non-assessable. Interview, revise, and legacy active sessions keep their existing assessment flow.
  - Reuse an active same-target learn session instead of starting a second one; refresh preflight only when target, depth, scope, or canonical sources change.
- Keep normal sessions interactive. Ask one clear question at a time during interviews; mix general, specific, scenario, follow-up, and practical questions without dumping model answers.
- Reading or opening an artifact is not mastery evidence. Update mastery only from scored retrieval, explanation, application, or problem-solving evidence.
- Use the 0–4 rubric in `workflows/interview-rubric.md`.
- Record honest uncertainty and hints. Do not inflate scores for encouragement.
- **Evidence contexts (separate from `kind`):** every `assess` records one explicit context — `diagnostic` (reveals the current model; never changes mastery, confidence, or review scheduling), `formative` (normal learning check; limited same-session mastery effect, no confidence/retention-streak credit), `immediate_correction` (feedback-comprehension check; minimal/no compounding mastery effect and no spaced-retention credit), `interview` (independent assessment; normal mastery and confidence effect), and `retention` (delayed retrieval; only delayed independent retention extends the recall/retention streak and next-review interval). `kind` (`recall`/`application`/`retention`) remains a compatibility item-kind label and is never conflated with context. Record target concept(s), teaching timestamp/source session, independence, unseen-scenario status, follow-up handling, hints, and answer summary; `--taught-at`/`--teaching-session` record explicit provenance.
- **Separate calculations:** mastery is an EWMA with context weights and same-session decay for formative/immediate-correction checks; confidence is computed from independent sessions/days and evidence quality (never raw item count or multiple items in one session); review next-date/streak is extended only by delayed independent retention, capped by policy. **Prepared evidence** (score ≥ 3 `application` in `interview` or `retention` context) requires `--independence independent` (zero hints), `--scenario unseen`, and `--follow-up handled`; missing requirements fail validation atomically. Prepared coverage/milestones additionally require recorded prepared evidence.
- **Unknown/untaught material** (a target with no teaching/study evidence in interview/revise sessions) is automatically recorded as `diagnostic` rather than a penalizing scored assessment; use `--context diagnostic` explicitly for orientation checks that reveal the learner's model without mastery or scheduling effect.
- Historical evidence is preserved unmodified; `assess` records context on new entries, and conservative legacy mappings plus derived-metric recalculation are available with `python3 scripts/study.py recompute-evidence` or `python3 scripts/migrate_json_to_sqlite.py --recompute-evidence` with an auditable `assessment_recomputations` report. See `STORAGE.md`.
- **Pre-finish verification, quarantine, and corrections:** every normal finish requires a current verified `verify-session` result. Run `python3 scripts/study.py verify-session --json --packet /tmp/review-packet.json` to run automated checks (capability- and freshness-scoped provenance/claim support, mutual content consistency, assessment scope/evidence context, preview exclusions, explicit passing artifact test evidence, misconception remediation/review plans, and session/event/state reconciliation) and prepare a host-independent reviewer packet. A fresh read-only reviewer (invoke the `verify-session` skill/agent or read `.agents/skills/verify-session/SKILL.md`) must inspect the real content and write a JSON result matching `workflows/reviewer-contract.md`; submit it with `verify-session --reviewer-file <result.json>`. New durable notes/cards/glossary terms/artifacts start `draft` (or `quarantined` after rejection/high findings) and are excluded from revision, preflight context, glossary/flashcard/note/dashboard trusted views, and recommendations until approved by a verified review; legacy imported content is explicitly registered `quarantined` with its history preserved until reviewed with `content set-status`. Unresolved high-severity findings or missing/changed verification block normal finish atomically; only an explicit maintainer override (`--override --override-reason ... --maintainer ...`) closes with audited `overridden` status and never marks content verified. Interrupted finish remains safe without verification. When later review invalidates material, record `correction` to mark dependent content stale, flag affected evidence for re-evaluation, repair review scheduling, refresh learner-facing views, and preserve original session/review history. See `STORAGE.md` schema v6 and `workflows/reviewer-contract.md`.
- Require both competency coverage and the relevant gate interview for subject milestones.
- Java is the OOPS example language; SQL is PostgreSQL-flavoured. OS and CN use language-neutral explanations, pseudocode, and diagrams.

## Session recorder — required

Use the agent-neutral CLI rather than manually inventing timestamps or editing calculated metrics:

```bash
python3 scripts/study.py preflight --target <subtopic-id>
python3 scripts/study.py start --mode learn --targets <subtopic-id>
python3 scripts/study.py note --target <subtopic-id> --text "Concise durable note"
python3 scripts/study.py assess --target <subtopic-id> --concept <concept-id> --score 3 --question "..." --answer "..."
python3 scripts/study.py verify-session --json --packet /tmp/review-packet.json
python3 scripts/study.py verify-session --reviewer-file /tmp/review-result.json --json
python3 scripts/study.py finish --summary "What was covered and what remains"
```

`assess` accepts explicit `--context diagnostic|formative|immediate_correction|interview|retention`, `--concepts`, `--independence independent|hinted|assisted`, `--scenario unseen|seen|unknown`, `--follow-up handled|partial|missed|not_assessed`, `--teaching-session`, and `--taught-at`; defaults follow the session mode/kind and turn untaught non-learn material into `diagnostic`. `preflight` returns a compact human summary by default and structured JSON with `--json`; it records the preflight artifact/event without changing mastery or progress evidence. `verify-session` writes a `pending_review` run on automated checks and a `verified`/`failed`/`rejected` run when given an independent reviewer result file; normal `finish` refuses missing, stale-fingerprint, failed, rejected, or open-high-finding verification atomically. Only an explicit maintainer override with reason and maintainer identity closes with an audited `overridden` status (never verified); an interrupted finish is safe without verification and leaves new drafts unverified/quarantined.

### CLI contract

Call flags exactly as listed below. Values are validated strictly: `--kind` rejects synonyms such as `general`, and `--hints` takes only an integer, so an answer like "none needed" must be passed as `--hints 0`. **If `scripts/study.py`'s CLI changes, update this table in the same change** (add it to the change checklist alongside `validate` and tests).

| Command | Flags (type) | Notes |
|---|---|---|
| `status`, `current`, `validate`, `dashboard` | none | read/generate from `state/study.db` |
| `sync` | `--request-id` | imports changed `curriculum.json`/`policy.json` into SQLite and synchronizes progress in one transaction |
| `suggest` | `--available-minutes` (int, default 30); `--json` (flag); `--request-id` | logs a suggestion event |
| `pause`, `resume` | `--request-id` | |
| `start` | `--mode` (`learn`\|`revise`\|`interview`\|`external`), `--targets` (comma-separated subtopic IDs); `--depth` (`safe`\|`interview-ready`\|`prepared`\|`expert`, learn only, optional); `--request-id` | mode and targets required; `learn` requires a valid current preflight for every target (refuses missing/gated/stale/blocked); same-target active learn session is reused; `--depth` must match the current preflight depth |
| `preflight` | `--target`; `--depth` (`safe`\|`interview-ready`\|`prepared`\|`expert`, default `safe`); `--json` (flag); `--request-id` | gathers and records a versioned lesson preflight artifact + `preflight` event in SQLite; human summary by default, structured JSON with `--json`; never changes mastery |
| `note` | `--target`, `--text`; `--source` (comma-separated, repeatable); `--request-id` | target and text required; Markdown note file + SQL event; new note is `draft` until verified |
| `flashcard` | `--target`, `--front`, `--back`; `--source` (comma-separated, repeatable); `--request-id` | all required; new card is `draft` until verified |
| `due-cards` | `--all` (flag) | |
| `assess` | `--target`, `--score` (float, 0–4), `--question`; `--answer` (default ""); `--kind` (`recall`\|`application`\|`retention`, default `recall`); `--context` (`diagnostic`\|`formative`\|`immediate_correction`\|`interview`\|`retention`, optional); `--concept`; `--concepts` (comma-separated); `--independence` (`independent`\|`hinted`\|`assisted`, optional); `--scenario` (`unseen`\|`seen`\|`unknown`, default `unknown`); `--follow-up` (`handled`\|`partial`\|`missed`\|`not_assessed`, default `not_assessed`); `--teaching-session`; `--taught-at` (ISO timestamp with timezone); `--hints` (int, default 0); `--card`; `--request-id` | requires an active session covering the target; learn sessions validate `--concept`/`--concepts` (or blueprint default) against preflight-approved or previously verified concepts; interview/revise/legacy flows remain compatible; `diagnostic` never changes mastery/confidence/scheduling; only delayed independent `retention` extends streak/interval; Prepared `application` score ≥ 3 requires independent/unseen/handled follow-up flags; untaught non-learn material becomes diagnostic |
| `recompute-evidence` | `--force` (flag); `--json` (flag); `--request-id` | maps legacy assessment records with conservative contexts, recalculates mastery/confidence/review metrics from preserved history, and writes an audit row in `assessment_recomputations`; idempotent no-op when current |
| `gate` | `--subject`, `--milestone` (`interview-ready`\|`prepared`), `--score` (float); `--notes` (default ""); `--request-id` | |
| `finish` | `--summary`; `--interrupted` (flag); `--override` (flag); `--override-reason`; `--maintainer`; `--request-id` | normal finish requires a current verified `verify-session` run and refuses unresolved high-severity findings atomically; `--interrupted` is safe without verification; `--override` requires explicit `--override-reason` and `--maintainer` and records audited `overridden` (never verified) status without approving content |
| `verify-session` | `--session` (id, optional); `--reviewer-file` (JSON); `--packet` (path); `--json` (flag); `--request-id` | runs automated pre-finish checks (provenance/approved sources, content consistency, assessment scope/evidence context, preview exclusions, artifact test evidence, misconception plans, session/event/state reconciliation); stores verification runs/findings transactionally; reviewer result file contract in `workflows/reviewer-contract.md`; approval approves session drafts, rejection/high findings quarantine affected content; omitted `--reviewer-file` records `pending_review`; alias `verify_session` is also accepted |
| `content list` | `--type` (`note`\|`flashcard`\|`glossary_term`\|`artifact`); `--status` (`draft`\|`approved`\|`quarantined`\|`stale`); `--session`; `--target`; `--trusted` (flag); `--json` (flag) | lists durable content review/quarantine status; `--trusted` shows only approved content |
| `content show` | `--id` (content id) | prints one content item with status/provenance/review audit metadata |
| `content set-status` | `--id`, `--status` (`draft`\|`approved`\|`quarantined`; `stale` is rejected with guidance), `--reviewer`, `--reason`; `--request-id` | explicit review decision for one content item (legacy/standalone approval or quarantine); manual `stale` is refused because stale records must reference an audited `correction`; logs audit event and refreshes views |
| `content migrate-legacy` | `--json` (flag); `--request-id` | idempotently registers unregistered legacy notes/cards/glossary terms/artifacts as `quarantined` legacy content preserving history |
| `notes` | `--target`; `--json` (flag) | read-only trusted notes view; returns only approved notes for the target (draft/quarantined/stale hidden) |
| `misconception` | `--target`, `--text`; `--remediation`; `--review-within-days` (int); `--resolve` (id), `--resolution`; `--json` (flag); `--request-id` | records/updates open misconception remediation or near-term review plan during an active session, or resolves an existing misconception; unresolved unplanned misconceptions fail verification |
| `correction` | `--reason`; `--target` (repeatable/comma); `--content-id` (repeatable); `--path` (repeatable); `--term` (repeatable, `subject:term` or term); `--evidence-id` (repeatable); `--actor` (default maintainer); `--json` (flag); `--request-id` | first-class correction: marks every dependent content item stale, marks affected assessment history/evidence stale and needs re-evaluation, repairs review scheduling, refreshes learner-facing views, preserves original session/history, and writes a `corrections` audit record/event |
| `external` | `--targets` (comma-separated), `--minutes` (int), `--note`, `--request-id` | all required |
| `artifact` | `--target`, `--path`; `--standalone` (flag); `--source` (repeatable/comma); `--test-status` (`passed`\|`failed`\|`skipped`\|`not_run`); `--test-command`; `--test-exit-code` (int); `--test-summary`; `--tested-at` (aware ISO); `--tester`; `--test-evidence-file` (JSON); `--request-id` | new artifact is `draft` until verified; verification requires explicit passing structured test evidence (command, exit_code 0, tester, tested_at); #8 interface accepts host-independent evidence file |
| `event` | `--type`, `--message`; `--targets` (comma-separated); `--standalone` (flag); `--request-id` | |
| `retime` | `--session` (id) with `--minutes` (int) and `--reason`; or `--all` (flag); `--request-id` | appends a `time_correction` event and updates the session; `--all` recomputes closed sessions under `session.idle_gap_minutes` |
| `glossary list` | `--subject`; `--tier` (`must-know`\|`recognise`\|`incidental`); `--target` | prints compact canonical terms, one per line; read-only |
| `glossary show` | `--subject`, `--terms` (comma-separated) and/or repeated `--term` | prints JSON with `subject`, `entries`, and `missing`; read-only |
| `glossary search` | `--subject`, `--query` (comma-separated) and/or repeated `--query` | prints JSON `subject` and full matching `entries`; case-insensitive; read-only |
| `glossary add` | `--subject`, `--term`, `--definition`, `--tier` (`must-know`\|`recognise`\|`incidental`), `--target`, `--source` (comma-separated, repeatable); `--alias` (repeatable); `--avoid` (`"term\|why"`, repeatable); `--card-id`; `--backfill` with `--session-id` and `--timestamp` (ISO); `--request-id` | normal mode requires an active learn/revise session covering `--target`; records introduction only, never mastery |
| `glossary use` | `--subject`, `--terms` (comma-separated) and/or repeated `--term`, `--target`; `--request-id` | requires an active learn/revise session covering `--target`; appends `--target` to `used_in` once; never mastery |
| `glossary render` | `--subject` (optional) | generates `artifacts/glossaries/<subject>.html` from SQLite glossary records; linked from the dashboard |
| `source list` | `--subject`; `--topic`; `--api`; `--capability` (`technical_semantics`\|`implementation_behavior`\|`quantitative`\|`default_value`\|`exclusivity`\|`performance`\|`coverage`\|`question_style`\|`company_guidance`\|`interview_experience`\|`learning_science`\|`tooling`\|`licence`\|`curriculum_mapping`); `--authority-type`; `--status`; `--stale` (flag); `--fresh` (flag); `--json` (flag) | read-only capability/scope query with derived freshness; compact text by default |
| `source show` | `--id` | prints one authoritative structured source record plus freshness as JSON |
| `source add` | `--id`, `--authority-type`; `--url` (repeatable); `--use`; `--caution`; `--authority-label`; `--section`; `--subject`/`--api`/`--topic`/`--version`/`--capability`/`--suitable-use`/`--unsuitable-use` (repeatable/comma); `--implementation`; `--implementation-scope`; `--version-scope`; `--licence-name`; `--licence-url`; `--attribution-notes`; `--accessed-at`; `--reviewed-at`; `--review-by`; `--conflict` (`source_id\|scope\|resolution[\|preferred]`, repeatable); `--superseded-by`; `--status` (`draft`\|`active`\|`quarantined`\|`deprecated`\|`superseded`, default `draft`); `--reviewer`; `--reason`; `--request-id` | transactional create; new entries default to `draft` (unreviewed web sources stay quarantined/unusable); any non-draft status requires reviewer+reason; structured validation rejects unsupported authority/capability/scope combinations |
| `source update` | `--id`; any metadata/scope/licence/date/conflict/status/`--reviewer`/`--reason` flags from `source add`; `--request-id` | transactional partial update with full-registry validation and audit event |
| `source set-status` | `--id`, `--status` (`draft`\|`active`\|`quarantined`\|`deprecated`\|`superseded`), `--reviewer`, `--reason`; `--superseded-by` (required for superseded); `--request-id` | explicit review/lifecycle decision; records identity/reason/review date and refreshes views |
| `source check-claim` | `--source` (repeatable/comma, required); `--claim-type` (required); `--subject`; `--topic`; `--api`; `--api-version`; `--implementation`; `--implementation-version`; `--json` (flag) | validates claim support against active/fresh source capabilities and scope; unknown/inactive/stale/conflicting/out-of-scope sources fail with exit 2 |
| `source export` | `--output` (path) | emits deterministic `resources.json` document (stdout if no output); read-only |
| `source render` | none | regenerates `resources.json` and `resources.md` from SQLite |
| `source check` | `--json` (flag) | validates registry structure and generated-view freshness/parity; exits 2 on stale/tampered views |
| `source import` | `--file` (resources.json path), `--merge` (flag), `--request-id` | transactional import/round-trip; validates every record; replace mode removes sources absent from the document unless `--merge` |

`--request-id` is an optional idempotency key on mutating commands: retrying the same command with the same key returns the stored result without duplicate records/events and refreshes derived exports. Migration/export tooling lives in `python3 scripts/migrate_json_to_sqlite.py` (`--json`, `--check` read-only verification, `--recompute-evidence`, `--export-json`, `--export-output`, `--inventory`, `--backup-dir`, `--report`); see `STORAGE.md`.

Run `python3 scripts/study.py <command> --help` before the first use of a command not in this table, or when a call is rejected. Every learning, revision, and interview workflow must finish or deliberately leave a resumable active session. Timestamp every event through the CLI. SQLite events are the combined chronological record; `state/activity.jsonl` is its derived export. Do not rewrite history to hide anomalies.

Standalone visualization and status checks may log activity but must not create learning evidence. External study can update study recency without changing verified mastery.

## Content and artifact provenance

- Put a short **Sources** section with source IDs and links in substantial lessons and HTML artifacts. Source-ID existence alone is not proof of a claim: validate scoped claims against registered capabilities with `source check-claim` (the same interface used by preflight knowledge packs and verification).
- Use primary documentation/standards/textbooks for technical truth within their declared implementation/version scope. Aggregators and company guidance guide coverage; interview anecdotes guide question style only — never present them as official company requirements or frequency statistics. Quantitative, default-value, exclusivity, and performance statements require appropriately scoped primary evidence; never use a generic textbook alone for OS/implementation-specific behavior.
- Manage the source registry transactionally: `source add` creates a `draft` (unverified web sources stay unusable in quarantine until reviewed), `source set-status --status active --reviewer ... --reason ...` activates it, `source update` edits metadata, and `source render` regenerates `resources.json` and `resources.md` from SQLite. Never hand-edit generated `resources.md` or treat `resources.json` as a second independently editable authority after migration.
- Preserve third-party licence notices under `artifacts/vendor` and record reused visual snippets in `artifacts/library/manifest.json`.
- `state/study.db` is authoritative terminology data (exported to `glossary/<subject>.json`); generated pages under `artifacts/glossaries/` are derived views and must not be hand-edited. Every glossary definition cites active source IDs from the registry, and each entry records its introducing subtopic/session/timestamp.
- Choose visuals for the current lesson. Reuse useful code, but copy/adapt it when an abstraction does not fit; do not force a generic component.

## Sources of truth

| Data | Authoritative location |
|---|---|
| Structured state, configuration documents, progress/history, assessment evidence + recomputation audit, milestones, sessions/events, current session, flashcards, glossaries, versioned preflights, content status/quarantine registry, verification runs/findings, corrections, misconceptions, transactions | `state/study.db` (SQLite; `StudyStore` API in `scripts/study_lib/store.py`) |
| Curriculum and policy authoring inputs | `curriculum.json`, `policy.json` (imported by `study.py sync`/migration; database documents are authoritative after import) |
| Structured source registry | `state/study.db` `sources` + `source_subjects`/`source_apis`/`source_topics`/`source_capabilities` tables via `study.py source ...`; authoritative authority types, capabilities, scopes, licences, dates, statuses, conflicts |
| Compatibility exports / migration inputs | `state/progress.json`, `state/flashcards.json`, `state/activity.jsonl`, `state/current_session.json`, `sessions/YYYY/MM/*.json`, `glossary/<subject>.json`, `resources.json`; regenerate with `migrate_json_to_sqlite.py --export-json` |
| Optional researched knowledge packs | `knowledge_packs/<subtopic-id>.json` (read through the preflight `knowledge_pack` boundary; not required) |
| Durable learner notes | `notes/` (Markdown content) |
| Generated dashboards, flashcard data, glossary views, source registry view | `artifacts/dashboard-data.js`, `artifacts/flashcards-data.js`, `artifacts/glossaries/`, `resources.md` |
| Source evidence quality and claim support | SQLite source registry metadata/capabilities; `source check-claim` / `evaluate_claim_support`; generated `resources.md` |
| Visual snippet guidance | `artifacts/library/manifest.json` |

See `STORAGE.md` for the document inventory, schema/migrations (including v3 preflights, v4 assessment evidence, v5 verification/quarantine/corrections, and v6 structured source registry), transaction guarantees, migration/parity checks, evidence recomputation, and rollback/export procedures. Fresh independent review uses `.agents/skills/verify-session/SKILL.md` and the host-independent result contract in `workflows/reviewer-contract.md`; legacy imported durable content defaults to explicit `quarantined` status until reviewed.

Derived topic/subject scores and dashboard aggregates are calculated, not independently maintained. Archive curriculum nodes with history instead of silently deleting their evidence.

## Reliability and verification

The recorder requires only Python 3.10+ and its standard library (including `sqlite3`). Launch agents from the directory containing this file so project guidance and skills are discovered. After changing curriculum, recorder logic, or policy, run:

```bash
python3 -m unittest discover -s tests -v
python3 scripts/study.py validate
python3 scripts/study.py dashboard
```

After migration/storage changes, also run `python3 scripts/migrate_json_to_sqlite.py --check` against a migrated copy and verify `python3 scripts/migrate_json_to_sqlite.py --export-json` rollback exports; run `python3 scripts/study.py source check` to verify source registry/generated-view parity; see `STORAGE.md`.

## Commit style

Format commit messages as:

```text
feat(<scope>): <summary>
- <first change>
- <second change>
```

Use a concise scope and summary. Put each body point on its own line beginning with `-`. Do not sign commits with harness or model names, and do not add attribution trailers for them.
