# Interview rubric and protocol

These levels are this project's evidence rubric, not employer-published cutoffs.

| Score | Evidence |
|---|---|
| 0 | Blank, incorrect, or a fundamental misconception remains |
| 1 | Fragments or partial reasoning; substantial hints required |
| 2 — Interview Ready | Accurate familiar answer with an example or standard solution; handles a basic follow-up with at most minor help |
| 3 — Prepared | Independently applies the concept to an unseen scenario, explains why, compares alternatives, and handles follow-ups |
| 4 — Expert evidence | Deep synthesis, internals, debugging, trade-offs, and transfer to an unfamiliar problem |

## Conduct

1. Establish scope and approximate available time. For a milestone gate, verify eligibility with `status` first.
2. Ask one question at a time. Do not dump a question list or model answer.
3. Mix broad prompts (“Walk me through…”), specific checks (“What happens to the sequence number…?”), comparisons, scenarios, and practical work appropriate to the subject.
4. Probe with “why”, “what changes if”, edge cases, and alternatives. Reduce follow-up depth when the learner is overloaded; this is assessment, not humiliation.
5. Let the learner attempt before giving a hint. Record every hint and use it to calibrate the score.
6. After each answer, give concise corrective feedback when useful, then continue. Do not turn every answer into a long lecture.
7. Record the item immediately with `assess`. Use `kind=retention` when the evidence comes after a meaningful delay.
8. Finish with strengths, misconceptions, missing practical evidence, metric changes, and next action. Do not claim a milestone until both coverage and gate requirements pass.

## Subject balance

- **Databases:** combine oral theory with actual SQL/schema/normalization/transaction problems; inspect `NULL`, ties, constraints, isolation, and trade-offs.
- **OOPS:** require Java examples, code tracing, design choices, invariants, and a small design or requirement-change follow-up at higher levels.
- **OS:** combine explanations with scheduling/page-replacement calculations, synchronization traces, deadlock scenarios, and address-translation reasoning.
- **CN:** use packet/path walkthroughs, subnetting, sequence/acknowledgement traces, protocol comparisons, and troubleshooting scenarios.

A gate interview records its result using `gate` after individual subtopic evidence has been recorded. Two Prepared gate attempts must respect the spacing rule in `policy.json`.
