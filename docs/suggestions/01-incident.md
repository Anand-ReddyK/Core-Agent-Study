# Why Research approval stalled

**Session `sess-08cc377e4485` remained paused.** Neither approval wrote a Knowledge Pack, revision or approval for any of the three targets. The validator correctly blocked unsupported citations. The workflow offered no way to resolve them.

| Stage | Observed result |
|---|---|
| Discovery | Tavily returned five candidates. |
| Acquisition | Three attempts yielded two unique 4,000-character reads and one DesignGurus 404. No replacement was fetched. |
| Source identity | The fetched TechInterview URL had a trailing slash absent from registered S2. Exact matching left S2 unread. S3–S11 were never fetched. |
| Generation | One DeepSeek V4.1 Flash invocation used 3,535 input and 15,356 output tokens. It produced three drafts with 19 claims. |
| Validation | 18 claims lacked recognized read citations. Overlapping validators reported 11 errors. Error count and claim count measure different things. |
| Approval | Two submissions took 26 ms and 27 ms. Both revalidated unchanged drafts without another fetch or model invocation. |

## Why clicking again could not help

1. [Acquisition](../../backend/app/runtime/acquisition.py) limited reads and did not replace the failed candidate. A similar-looking URL alone cannot establish document identity.
2. [Research generation](../../backend/app/runtime/research_graph.py) expressed read citations as a preference. [Commit validation](../../backend/app/domain/knowledge_packs.py) required them. No corrective generation followed validation.
3. The [review card](../../frontend/src/components/ResearchPackReviewCard.tsx) allowed approval when some evidence had been read, even with blocking errors. The graph returned to review with the same defects.

Preserve the paused session. Recreate its failure pattern with synthetic data in temporary databases. [Proposed recovery](04-research.md) must never assign an unrelated read ID to make a draft pass.
