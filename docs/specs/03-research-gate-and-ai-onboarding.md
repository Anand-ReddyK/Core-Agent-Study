# Spec 3: Research Agent, Knowledge Pack Gate & AI Subject Onboarding

- **GitHub Issue**: `#14`
- **Blocked By**: `#12`, `#13`
- **Status Label**: `ready-for-agent`

## Problem Statement

Today only 2 of 81 existing subtopics have curated **Knowledge Packs**, and adding any new **Subject** (such as Python prep or Rubik's Cube) requires manually authoring topics, prerequisites, **Mastery Milestones**, and source-backed packs. Previously, external coding harnesses handled web search and page fetching during `research`; in a standalone web workbench, the system needs its own source-acquisition tools, a Topic-batch `research` agent with human review, a strict gate preventing `learn` from teaching without a **Knowledge Pack**, and an AI Curriculum Builder to bootstrap new **Subjects**.

## Solution

Implement source-acquisition tools (HTTP URL-to-Markdown fetcher, local PDF/text reader, and configurable Web Search tool with clear UI error surfacing), a Topic/section-batched `research` LangGraph agent gated by `interrupt()` approval, a strict **Knowledge Pack** readiness gate that blocks `learn` on unpacked subtopics and prompts to run `research`, and an **AI Curriculum Builder** graph that interviews the user on **Subject Goal**, **Mastery Milestones**, and **Study Cadence** before drafting a **Subject** tree behind `interrupt()` approval.

## User Stories

1. As a learner, I want `learn` to refuse starting on any subtopic that does not yet have an approved **Knowledge Pack**, so that teaching is always grounded in curated, source-backed material.
2. As a learner, when I try to study or jump ahead to an unpacked subtopic, I want the UI to immediately prompt me to launch the `research` agent for that Topic/section, so that I am never stuck at a dead end.
3. As a learner, I want the `research` agent to research a whole Topic or batch of related upcoming subtopics in one run rather than strictly one subtopic at a time, so that I can unlock a coherent learning block efficiently.
4. As a learner, I want the `research` agent to fetch and read primary web documentation URLs from the **Subject**'s source registry as clean markdown, so that claims come from real technical references.
5. As a learner, I want the `research` agent to read local PDF or text reference files I attach or register, so that textbooks, notes, or offline docs can seed **Knowledge Packs**.
6. As a learner, I want the `research` agent to use a capable Web Search tool powered by a free-tier-capable premier search API key configured in Settings (with an optional zero-key fallback), so that discovering authoritative sources works out of the box.
7. As a learner, when my Web Search API key fails, expires, or hits quota limits, I want the exact error surfaced clearly in the UI with a direct prompt to update the API key in Settings, so that failures are transparent and recoverable.
8. As a learner, I want the `research` agent to pause via LangGraph `interrupt()` and present its drafted **Knowledge Packs** (claims, locators, scope, misconceptions, candidate sources) for my review/editing before saving them as active, so that I stay in the loop on what becomes canonical knowledge.
9. As a learner, I want to launch an **AI Curriculum Builder** when creating a new **Subject** that asks why I am learning it (**Subject Goal**), how deeply (**Mastery Milestones**), and how often/by when (**Study Cadence**), so that new **Subjects** match my exact purpose.
10. As a learner, I want the **AI Curriculum Builder** to propose Topics, Subtopics, prerequisite links, **Mastery Milestones**, and candidate sources and pause via `interrupt()` so I can edit or approve them before persisting, so that I control the curriculum structure.
11. As a learner, I want to inspect, edit, or regenerate existing **Knowledge Packs** directly in the **Subject** workspace UI, so that fixing a stale or incomplete pack is straightforward.

## Implementation Decisions

- **Source Acquisition Toolset**: Provide Python tools for (1) HTTP URL fetch + HTML-to-Markdown extraction (`httpx` + HTML cleaner), (2) local PDF/text extraction, and (3) Web Search via a configured premier search provider API key (e.g., Tavily) with structured error codes (`auth_error`, `quota_exceeded`, `network_error`) plus an optional zero-key fallback (DuckDuckGo) when enabled.
- **Strict Knowledge Pack Readiness Gate**: Enforce at the session-creation boundary that `learn` cannot start without an active **Knowledge Pack** for the target `subtopic_id`. Return a structured `pack_missing` readiness payload naming the parent Topic and unresearched sibling subtopics so the UI can offer a 1-click Topic-batch `research` run.
- **Research Batch Graph**: Build a dedicated `research` LangGraph agent accepting either a `topic_id` (batch of unpacked subtopics) or a list of `subtopic_ids`, gathering sources via the acquisition tools, validating claim/source provenance structure, and calling `interrupt()` with the drafted **Knowledge Packs** and discovered sources; resuming with `approve` or user edits commits them atomically to SQLite.
- **AI Curriculum Builder Graph**: Build an onboarding LangGraph workflow for new **Subjects** that collects **Subject Goal**, **Mastery Milestones**, and **Study Cadence**, optionally uses Web Search to gather canonical source candidates, drafts the Topic/Subtopic prerequisite DAG, and pauses with `interrupt()` for user edits/approval before writing the **Subject** atomically.
- **Approval & Error-Recovery UI**: Build React review drawers/cards for `interrupt()` payloads (rendering drafted **Knowledge Packs** per subtopic and interactive Topic/Subtopic/Milestone trees for onboarding) and inline search-error banners linking directly to the Settings key editor.

## Issues

| GitHub | Issue Name | What It Tackles | Considered Done When |
|---|---|---|---|
| `#25` | Source Acquisition & Web Search Tools | Implement HTTP URL-to-Markdown fetcher, local PDF/text reader, and configurable Web Search tool (user API key + structured error payloads + optional zero-key fallback). | Tools extract clean markdown from HTML/PDF fixtures and propagate structured auth/quota errors when search fails. |
| `#26` | Research Batch Graph & Knowledge Pack Gate | Implement the Topic/section-batched `research` LangGraph agent with `interrupt()` approval and enforce the strict **Knowledge Pack** readiness gate blocking `learn` on unpacked subtopics. | Attempting `learn` on an unpacked subtopic returns `pack_missing`; completing and approving a `research` batch persists active **Knowledge Packs** and unblocks `learn`. |
| `#27` | AI Curriculum Builder Graph | Build the onboarding LangGraph agent that gathers **Subject Goal**, **Mastery Milestones**, and **Study Cadence** and drafts Topics, Subtopics, prerequisites, and sources behind `interrupt()`. | Resuming the onboarding `interrupt()` with approval/edits persists a complete isolated **Subject** ready for research and study. |
| `#28` | Research & Onboarding Review UI | Build React drawers/cards for inspecting/editing drafted **Knowledge Packs**, approving AI-generated **Subject** curricula, launching Topic-batch research from blocked subtopics, and fixing search API key errors inline. | User can trigger `research` from a blocked subtopic, edit/approve batch packs or a new **Subject** curriculum in the UI, and recover from a search key error without leaving the flow. |

## Testing Decisions

- **Testing Philosophy**: Test external behavior across the HTTP/SSE + `interrupt()` resume seam and React approval UI; stub only external HTTP/search network transport and LLM chat model responses at the boundary.
- **Primary Seams**:
  - *Backend HTTP / SSE + Resume Seam*: Exercise readiness checks, `research` stream + `interrupt()` + `Command(resume=...)`, and onboarding graph creation against temp SQLite with fake LLM + fake HTTP/search adapters.
  - *Frontend UI Seam*: Exercise the `pack_missing` prompt → `research` approval flow, search-key error banner, and **Subject** onboarding wizard against mocked SSE/REST responses.
- **Modules Tested**: Source-acquisition tools, readiness gate, `research` graph, Curriculum Builder graph, and React review/onboarding components.
- **Prior Art**: Extends the Spec 2 SSE/interrupt seam and mirrors the repository's existing `test_readiness.py` and `test_knowledge_packs.py` behavioral assertions.

## Out of Scope

- Live verification sidecar checking `learn` output turn-by-turn (deferred to Phase 2 in Spec 5).
- Vector databases or embedding pipelines (explicitly excluded by ADR 0002).
- `coach`, `learn`, `revise`, `interview`, and `visualize` sessions (covered in Specs 4–5).

## Further Notes

- Respects `GLOSSARY.md` and ADRs `0002-deterministic-topic-context-over-vector-rag` and `0004-isolated-subjects-and-goal-driven-milestones`.
