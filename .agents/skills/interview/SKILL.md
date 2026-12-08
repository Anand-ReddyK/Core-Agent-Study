---
name: interview
description: Conduct a realistic adaptive CS technical interview and update mastery. Use for “interview me”, checking where the learner stands, mixed-topic mocks, stale-knowledge re-evaluation, SQL/design/problem practice, or milestone gate interviews.
---

# Interview

Measure recall, explanation, application, independence, and retention through a realistic conversation.

## Workflow

1. Read `resources.md`, `workflows/interview-rubric.md`, `workflows/session-protocol.md`, and relevant curriculum outcomes.
2. Establish scope from the request or `coach` suggestion, using its `targets` list when provided. For a mixed interview choose a coherent set of studied subtopics; for a milestone gate verify eligibility with `status` and include all required targets from the recommendation.
3. Start once:
   ```bash
   python3 scripts/study.py start --mode interview --targets <id1,id2>
   ```
4. Ask **one question at a time**. Adapt to each answer and include an appropriate mixture of:
   - broad walkthroughs and specific conceptual checks;
   - examples, comparisons, edge cases, and “why/what-if” follow-ups;
   - SQL/schema problems, Java code/design, OS numericals/traces, or network walkthroughs.
5. Do not reveal a model answer before the attempt. Offer at most the hint needed to continue and record it. Keep corrective feedback concise; save extended reteaching for a later `learn` action.
6. Immediately record every scored item:
   ```bash
   python3 scripts/study.py assess --target <id> --score <0-4> --kind <recall|application|retention> --hints <n> --question "..." --answer "Short evidence summary"
   ```
7. Vary difficulty based on evidence. Cover the requested scope without asking so many questions that later answers measure fatigue rather than knowledge.
8. For an eligible subject gate, record the overall gate result after the items:
   ```bash
   python3 scripts/study.py gate --subject <subject-id> --milestone <interview-ready|prepared> --score <0-4> --notes "..."
   ```
   The recorder enforces competency coverage and Prepared spacing before awarding a milestone.
9. Finish with strengths, specific misconceptions, missing practical evidence, and recommended repair/review. Close using `finish --summary "..."`, then run `suggest`.

## Completion

Every asked item is accounted for, scores include hints/evidence summaries, progress and review dates are updated, any gate is validated, and the learner receives a concise performance report rather than an answer dump.
