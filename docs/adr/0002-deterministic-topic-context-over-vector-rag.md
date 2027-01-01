# Deterministic Topic Context over Vector RAG

Instead of indexing notes, transcripts, or external docs into a vector database with embeddings, study agents assemble a deterministic **Topic Context** directly from SQLite by `subtopic_id` (plus prerequisite links): **Knowledge Pack**, **Teaching Anchors**, **Session Summaries**, notes, and subject glossary terms. Relearning and revision require exact continuity of prior examples and curated facts rather than fuzzy semantic chunk retrieval.

## Considered Options

- **Vector RAG (Qdrant + embeddings)**: Rejected because subtopic boundaries, exact example continuity, and curated claims are already structured; semantic chunking risks missing or drifting away from the learner's established mental model.

## Consequences

- `learn` strictly requires a current **Knowledge Pack** for the target subtopic before starting; missing packs prompt a Topic-batch `research` run rather than falling back to ungrounded generation. [ADR 0008](0008-activate-verified-knowledge-pack-revisions.md) amends what qualifies a revision for Learn.
- Full **Session Turns** and compact **Session Summaries** are stored alongside **Teaching Anchors** in SQLite so `revise` deterministically reuses prior examples.
