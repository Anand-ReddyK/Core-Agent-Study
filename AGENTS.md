# CS Core Learning System — Agent Guide

## Mission

Build durable, interview-ready CS fundamentals in **Databases, OOPS, Operating Systems, and Computer Networks**. Start from ground zero, teach sustainably, and default to each subject's **Safe Target**: every core competency at Interview Ready plus selected practical competencies at Prepared. Expert depth requires an explicit user request.

## Read first

1. **Read `resources.md` before creating, modifying, or citing learning content.** Use its source IDs in curriculum entries, notes, lessons, and artifacts. Distinguish primary technical references from anecdotal interview reports.
2. Read `RULEBOOK.md` for behaviour and `policy.json` for exact thresholds. `policy.json` is authoritative for numeric rules.
3. For a study action, inspect `state/progress.json`, `state/current_session.json`, and recent activity through `python3 scripts/study.py status` and `suggest`.
4. Use `artifacts/dashboard.html` for visual progress. Refresh it with `python3 scripts/study.py dashboard`; never hand-edit generated `artifacts/dashboard-data.js`.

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
- **Terminology tiers:** teach with standard terms, but do not turn vocabulary into a memorisation target. Classify every term before teaching it:
  - **Must-know:** terms that appear in everyday interview answers (e.g. primary key, foreign key, unique, NOT NULL, NULL, process, thread, deadlock, context switch, system call, TCP, DNS). The learner must know the definition, how it is used, and must use it correctly in their own answer. Score these on explanation and application, as normal.
  - **Recognise:** terms that appear in lists or exams but rarely drive an interview answer (e.g. super key, candidate key, degree, cardinality, domain, attribute closure). Give a one-line definition and move on. Never score a recognise-tier term on its own. Mention it only when it helps the must-know answer.
  - **Skip for now:** proof-level or exam-only terms (e.g. Armstrong axioms, minimal cover). Do not teach unless the learner asks or a target outcome requires them.
  - Record one-line definitions for recognise-tier terms as flashcards with the front prefixed `Terminology (good to know):`. Use the `Terminology` prefix only for these cards; do not use it for must-know cards.
  - Use a metaphor (referee, magician, "lie") at most as a labelled aside after the correct term is established, never as a concept's name in lessons, notes, artifacts, or explanations.
  - Examples must mix subjects (e.g. a DB table next to a process table, a TCP handshake next to an HTTP request, a Java class next to a scheduler queue). Do not default to one subject's examples, and do not generalise from a single subject's illustration.
- **Pacing:** keep learn sessions to ~25–35 minutes of active time unless the learner explicitly asks for longer. Survey-style subtopics are the learner's most overwhelming — frame them as a map, not a checklist: state up front which few items must be retained now and which details belong to later subtopics. When the learner's questions pull ahead of the current subtopic, teach the preview briefly but say explicitly that it is preview and will not be assessed as part of the current target.
- Keep normal sessions interactive. Ask one clear question at a time during interviews; mix general, specific, scenario, follow-up, and practical questions without dumping model answers.
- Reading or opening an artifact is not mastery evidence. Update mastery only from scored retrieval, explanation, application, or problem-solving evidence.
- Use the 0–4 rubric in `workflows/interview-rubric.md`.
- Record honest uncertainty and hints. Do not inflate scores for encouragement.
- Require both competency coverage and the relevant gate interview for subject milestones.
- Java is the OOPS example language; SQL is PostgreSQL-flavoured. OS and CN use language-neutral explanations, pseudocode, and diagrams.

## Session recorder — required

Use the agent-neutral CLI rather than manually inventing timestamps or editing calculated metrics:

```bash
python3 scripts/study.py start --mode learn --targets <subtopic-id>
python3 scripts/study.py note --target <subtopic-id> --text "Concise durable note"
python3 scripts/study.py assess --target <subtopic-id> --score 3 --question "..." --answer "..."
python3 scripts/study.py finish --summary "What was covered and what remains"
```

### CLI contract

Call flags exactly as listed below. Values are validated strictly: `--kind` rejects synonyms such as `general`, and `--hints` takes only an integer, so an answer like "none needed" must be passed as `--hints 0`. **If `scripts/study.py`'s CLI changes, update this table in the same change** (add it to the change checklist alongside `validate` and tests).

| Command | Flags (type) | Notes |
|---|---|---|
| `status`, `current`, `suggest`, `pause`, `resume`, `validate`, `sync`, `dashboard` | none | `suggest` accepts `--available-minutes` (int, default 30) and `--json` |
| `start` | `--mode` (`learn`\|`revise`\|`interview`\|`external`), `--targets` (comma-separated subtopic IDs) | both required |
| `note` | `--target`, `--text` | both required |
| `flashcard` | `--target`, `--front`, `--back` | all required |
| `due-cards` | `--all` (flag) | |
| `assess` | `--target`, `--score` (float, 0–4), `--question`; `--answer` (default ""); `--kind` (`recall`\|`application`\|`retention`, default `recall`); `--hints` (int, default 0); `--card` | requires an active session covering the target |
| `gate` | `--subject`, `--milestone` (`interview-ready`\|`prepared`), `--score` (float); `--notes` (default "") | |
| `finish` | `--summary`; `--interrupted` (flag) | leaves a resumable session |
| `external` | `--targets` (comma-separated), `--minutes` (int), `--note` | all required |
| `artifact` | `--target`, `--path`; `--standalone` (flag) | |
| `event` | `--type`, `--message`; `--targets` (comma-separated); `--standalone` (flag) | |
| `retime` | `--session` (id) with `--minutes` (int) and `--reason`; or `--all` (flag) | appends a `time_correction` event and updates the session; `--all` recomputes closed sessions under `session.idle_gap_minutes` |

Run `python3 scripts/study.py <command> --help` before the first use of a command not in this table, or when a call is rejected. Every learning, revision, and interview workflow must finish or deliberately leave a resumable active session. Timestamp every event through the CLI. Keep `state/activity.jsonl` as the combined chronological record; do not rewrite history to hide anomalies.

Standalone visualization and status checks may log activity but must not create learning evidence. External study can update study recency without changing verified mastery.

## Content and artifact provenance

- Put a short **Sources** section with source IDs and links in substantial lessons and HTML artifacts.
- Use primary documentation/textbooks for technical truth. Interview reports guide coverage and question style only; never present them as official company requirements or frequency statistics.
- Preserve third-party licence notices under `artifacts/vendor` and record reused visual snippets in `artifacts/library/manifest.json`.
- Choose visuals for the current lesson. Reuse useful code, but copy/adapt it when an abstraction does not fit; do not force a generic component.

## Sources of truth

| Data | Authoritative location |
|---|---|
| Curriculum hierarchy, prerequisites, outcomes, depth | `curriculum.json` |
| Numeric decision and milestone rules | `policy.json` |
| Current subtopic evidence and milestone gates | `state/progress.json` |
| Full session records | `sessions/YYYY/MM/*.json` |
| Combined chronological activity | `state/activity.jsonl` |
| Flashcards | `state/flashcards.json` |
| Durable learner notes | `notes/` |
| Sources and evidence quality | `resources.md` |
| Visual snippet guidance | `artifacts/library/manifest.json` |

Derived topic/subject scores and dashboard aggregates are calculated, not independently maintained. Archive curriculum nodes with history instead of silently deleting their evidence.

## Reliability and verification

The recorder requires only Python 3.10+ and its standard library. Launch agents from the directory containing this file so project guidance and skills are discovered. After changing curriculum, recorder logic, or policy, run:

```bash
python3 -m unittest discover -s tests -v
python3 scripts/study.py validate
python3 scripts/study.py dashboard
```

## Commit style

Format commit messages as:

```text
feat(<scope>): <summary>
- <first change>
- <second change>
```

Use a concise scope and summary. Put each body point on its own line beginning with `-`. Do not sign commits with harness or model names, and do not add attribution trailers for them.
