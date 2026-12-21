# Spec 2: Multi-Provider Settings, Model Picker & Streaming LangGraph Runtime

- **GitHub Issue**: `#13`
- **Blocked By**: `#12`
- **Status Label**: `ready-for-agent`

## Problem Statement

Running study agents through external coding-agent harnesses locks the learner to the harness's built-in model routing, environment files, and bloated prompt wrapper. In a dedicated web workbench, the learner needs to configure multiple LLM providers and web-search API keys directly inside the app—without editing code or `.env` files—and switch providers or models per session (or mid-session) through a clean ChatGPT/harness-style picker.

## Solution

Build an in-app Provider & Search Configuration store (persisted locally in git-ignored SQLite with masked secret reads), a multi-provider LangChain chat model factory with `/models` discovery and manual fallback, a shared LangGraph SSE streaming and checkpoint runtime (`AsyncSqliteSaver` + **Session Turns** persistence), and a React Settings modal plus Chat Input **Model Picker** popover.

## User Stories

1. As a learner, I want to add, edit, test, and remove LLM provider configurations inside the web Settings UI without modifying `.env` files or source code, so that managing keys is effortless.
2. As a learner, I want built-in support for Google (Gemini), OpenAI, Anthropic, OpenAI-compatible endpoints (such as OpenCode Zen, Groq, OpenRouter, Ollama, or custom `base_url`), and Anthropic-compatible custom endpoints, so that I can use any subscription or local model I own.
3. As a learner, I want to store a Web Search API key (for a premier free-tier search provider) inside the Settings UI as well, so that research tools are configurable from the same place.
4. As a learner, I want `.env` keys to optionally seed provider configs on first launch without requiring `.env` edits afterward, so that initial setup is smooth while runtime config stays in-app.
5. As a learner, I want API keys persisted in a git-ignored local SQLite store and always masked (e.g. showing only trailing characters) in API responses and UI fields, so that secrets never leak to Git or screen shares.
6. As a learner, I want a Model Picker toggle in the chat input bar that opens a popover with a scrollable provider sidebar on the left and a model-name search input at the top, so that picking any model takes seconds.
7. As a learner, I want the workbench to auto-discover available models from each provider's `/models` endpoint (cached locally) while letting me type or save custom model IDs manually when a provider omits `/models`, so that every provider works reliably.
8. As a learner, I want to select a provider and model per session—and switch models mid-session on any turn—with that choice persisted on the session record, so that resuming a chat restores my last-used model.
9. As a learner, I want clear, actionable inline errors in the UI when a provider key is missing, expired, rate-limited, or points to an unreachable endpoint, so that I can fix or switch providers immediately.
10. As a learner, I want agent responses streamed live over SSE with distinct normalized events for streamed text tokens, model thinking/reasoning blocks, tool calls (`tool:start` / `tool:end`), inline artifacts, LangGraph `interrupt()` prompts, and final reconciled messages, so that the workbench feels responsive and transparent.
11. As a learner, I want every user and assistant **Session Turn** (along with thinking, tool-call summaries, and selected provider/model metadata) persisted in SQLite and linked to the LangGraph checkpoint thread, so that I can reopen and read past conversations anytime.
12. As a learner, I want an abort/stop button during active streaming that cancels the SSE request cleanly without corrupting stored **Session Turns**, so that I stay in control of runaway generations.

## Implementation Decisions

- **Provider & Secret Store**: Persist provider profiles (`id`, `name`, `kind` in `google | openai | anthropic | openai_compatible | anthropic_compatible`, `base_url`, `api_key`, `extra_headers`, `default_model`, `is_enabled`) and search provider credentials in git-ignored local SQLite settings. Never return raw `api_key` values over REST; return masked previews and boolean `has_key` flags.
- **Multi-Provider Model Factory**: Build a factory mapping each configured provider profile + requested `model_id` to the corresponding LangChain chat model (`ChatGoogleGenerativeAI`, `ChatOpenAI`, `ChatAnthropic`, plus custom `base_url` / session headers such as `x-opencode-session` for OpenCode Zen), normalizing thinking/reasoning options per provider family.
- **Model Discovery & Caching**: Implement a `/models` discovery service that queries provider model-listing endpoints via `httpx`, caches results in SQLite with a refresh trigger, merges manually added custom model IDs, and falls back gracefully when an endpoint does not expose `/models`.
- **Shared SSE Streaming & Checkpoint Runtime**: Reuse and generalize the `astream_events(..., version="v2")` SSE pipeline (`token`, `thinking`, `tool:start`, `tool:end`, `artifact`, `interrupt`, `final`, `done`, `error`) paired with `AsyncSqliteSaver` (`checkpoints.db`) and `SessionTurn` persistence. Normalize Gemini/Anthropic content-block chunks and OpenAI/Groq/OpenCode reasoning chunks uniformly.
- **Per-Turn Model Switching**: Accept optional `provider_id` and `model_id` on chat stream requests, update the session's active model metadata in SQLite, and resolve the chat model dynamically at node invocation time so mid-session switches preserve the full conversation thread and LangGraph checkpoint history.
- **Frontend Settings & Model Picker**: Add an in-app Provider/Search Settings modal and a chat-composer **Model Picker** popover (`@base-ui/react` popover with left provider rail, top model search filter, refresh discovery button, and custom model ID entry) plus the streaming message renderer with collapsible thinking and tool-call cards.

## Issues

| GitHub | Issue Name | What It Tackles | Considered Done When |
|---|---|---|---|
| `#21` | Provider & Search Key Store | Implement local SQLite persistence for LLM provider profiles (5 provider kinds) and Web Search API keys, optional first-run `.env` seeding, secret masking in all API responses, and endpoint validation. | CRUD endpoints manage provider and search configs, responses mask all secrets, and invalid/missing credentials return structured error payloads. |
| `#22` | Multi-Provider Factory & `/models` Discovery | Build the LangChain model factory supporting Google, OpenAI, Anthropic, OpenAI-compatible, and Anthropic-compatible endpoints plus cached `/models` discovery with manual model-ID fallback. | Factory instantiates clients for all 5 provider kinds and `/models` endpoint returns discovered + manually registered models with graceful fallback on unsupported endpoints. |
| `#23` | SSE Chat Stream & Checkpoint Runtime | Implement `/api/chat/stream` and `/api/chat/resume` over `AsyncSqliteSaver`, normalizing thinking/text chunks and tool events, persisting **Session Turns**, supporting abort, and allowing mid-session provider/model switching. | Streaming against a fake `BaseChatModel` emits ordered SSE frames, persists turns and model switches across restarts, and resumes `interrupt()` cleanly. |
| `#24` | Settings Modal & Model Picker UI | Build the React Provider/Search Settings modal, chat-bar **Model Picker** popover (left provider list + top model search), and streaming chat view with collapsible thinking and tool-call cards. | User can configure a custom provider in Settings, search and switch models via the popover mid-session, stop streams, and view persisted turns on reload. |

## Testing Decisions

- **Testing Philosophy**: Test through the HTTP/SSE seam and React UI seam; mock only true external boundaries (injected fake `BaseChatModel` for LLM calls and fake HTTP transport for provider `/models` discovery).
- **Primary Seams**:
  - *Backend HTTP / SSE Seam*: FastAPI test client calling `/api/providers*`, `/api/chat/stream`, and `/api/chat/resume` against real SQLite + `AsyncSqliteSaver` with an injected fake `BaseChatModel` and fake `/models` HTTP transport.
  - *Frontend UI Seam*: React tests driving Settings form submission, Model Picker provider/search filtering, mid-session model switching, and SSE stream rendering.
- **Modules Tested**: Provider/Secret store, Model factory & discovery service, SSE streaming runtime, and React Settings / Model Picker / Chat stream components.
- **Prior Art**: Reuses the streaming chunk-extraction and SSE-contract testing style from the reference project (`test_api_server.py`, `test_streaming_sanitizer.py`).

## Out of Scope

- Domain-specific `research`, `coach`, `learn`, `revise`, `interview`, and `visualize` agent graphs (covered in Specs 3–5).
- Multi-user authentication, OAuth login, or cloud secret vaults (local-first single-learner app per ADR 0001).
- Automatic silent model routing (explicitly replaced by user-driven per-session/per-turn selection).

## Further Notes

- Respects `GLOSSARY.md` and ADR `0001-local-web-workbench-over-static-cli-harness`.
