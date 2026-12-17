---
name: interview
description: Conduct a realistic adaptive CS technical interview and update mastery. Use for “interview me”, checking where the learner stands, mixed-topic mocks, stale-knowledge re-evaluation, SQL/design/problem practice, or milestone gate interviews.
---

# Interview

Measure recall, explanation, application, independence, and retention through a realistic conversation.

## Workflow

1. Read the source registry (`python3 scripts/study.py source list/show` or generated `resources.md`), `workflows/interview-rubric.md`, `workflows/session-protocol.md`, and relevant curriculum outcomes. Use aggregators/anecdotes only for coverage/question style and scoped primary sources for technical, quantitative, default-value, exclusivity, and performance claims.
2. Read the compact glossary index for each subject in scope (optionally filtered by target) to keep interviewer prompts and explanations canonical:
   ```bash
   python3 scripts/study.py glossary list --subject <subject>
   ```
   Use `glossary show` or `glossary search` for full entries when needed. Glossary access is **read-only**: do not add or modify glossary entries. Do not penalise or reward whether the learner's answers use glossary terms, aliases, or avoided wording; score only conceptual accuracy, reasoning, and application. Note any terminology gap in the final report for a later `learn`/`revise` action rather than writing it.
3. Establish scope from the request or `coach` suggestion, using its `targets` list when provided. For a mixed interview choose a coherent set of studied subtopics; for a milestone gate verify eligibility with `status` and include all required targets from the recommendation.
4. Start once:
   ```bash
   python3 scripts/study.py start --mode interview --targets <id1,id2>
   ```
5. Ask **one question at a time**. Adapt to each answer and include an appropriate mixture of:
   - broad walkthroughs and specific conceptual checks;
   - examples, comparisons, edge cases, and “why/what-if” follow-ups;
   - SQL/schema problems, Java code/design, OS numericals/traces, or network walkthroughs.
6. Do not reveal a model answer before the attempt. Offer at most the hint needed to continue and record it. Keep corrective feedback concise; save extended reteaching for a later `learn` action. Use canonical terms in your own prompts, but never require specific vocabulary from the learner.
7. Immediately record every scored item with `--context interview` and honest provenance:
   ```bash
   python3 scripts/study.py assess --target <id> --score <0-4> --kind <recall|application> --context interview --hints <n> --independence <independent|hinted|assisted> --scenario <unseen|seen|unknown> --follow-up <handled|partial|missed|not_assessed> --question "..." --answer "Short evidence summary"
   ```
   - Interview assessments get normal mastery and confidence effect, but do not extend the retention streak/interval (that belongs to delayed `retention` in `revise`).
   - A score ≥ 3 `application` item is **Prepared evidence** only when independent (`--hints 0 --independence independent`), `--scenario unseen`, and `--follow-up handled`; the recorder rejects missing Prepared fields atomically. Otherwise use a lower score or record a diagnostic/formative check appropriately.
8. Vary difficulty based on evidence. Cover the requested scope without asking so many questions that later answers measure fatigue rather than knowledge. Multiple items in one session establish one confidence session/day, not volume-based confidence.
9. For an eligible subject gate, record the overall gate result after the items:
   ```bash
   python3 scripts/study.py gate --subject <subject-id> --milestone <interview-ready|prepared> --score <0-4> --notes "..."
   ```
   The recorder enforces competency coverage and Prepared spacing before awarding a milestone.
10. Finish with strengths, specific misconceptions, missing practical evidence, terminology gaps for later `learn`/`revise`, and recommended repair/review. Record open misconceptions with remediation or near-term review plans (`misconception --target ... --text ... --remediation ...`). Run `python3 scripts/study.py verify-session --json --packet /tmp/review-packet.json`, obtain a fresh read-only reviewer result through the `verify-session` skill (`workflows/reviewer-contract.md`), and submit `verify-session --reviewer-file /tmp/review-result.json --json`; resolve high findings before normal finish. Close using `finish --summary "..."` (or `finish --interrupted` deliberately), then run `suggest`.

## Completion

Every asked item is accounted for, scores include hints/evidence summaries, progress and review dates are updated, any gate is validated, verification ran with an independent reviewer result, and the learner receives a concise performance report rather than an answer dump.
