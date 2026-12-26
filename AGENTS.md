# Core Study Workbench

## Architecture

- The active product is only the local web workbench: FastAPI + LangGraph in `backend/`, React + TypeScript + Vite in `frontend/`.
- `backend/app/main.py` wires routers, initializes SQLite and the checkpointer, and serves `frontend/dist/` when a build exists. `frontend/src/App.tsx` owns hash routing and subject-workspace loading.
- Runtime data is git-ignored: `backend/data/workbench.db` for domain data and `backend/data/checkpoints.db` for LangGraph checkpoints. Tests must use temporary paths, never these live databases.
- `archive/legacy/` is cold storage, not a second application or runtime input. Read `archive/README.md` only for recovery/history work; archived code and migrators must not run against live workbench data.

## Commands

Run from `backend/`:

```bash
uv sync --frozen --extra dev
uv run --frozen --extra dev uvicorn app.main:app --reload
uv run --frozen --extra dev pytest -v
uv run --frozen --extra dev pytest tests/test_domain.py -v  # focused suite
```

Run from `frontend/`:

```bash
npm ci
npm run dev
npm run typecheck
npm test -- --run
npm test -- --run src/test/workbench.test.tsx  # focused suite
npm run build
```

CI uses Python 3.12 and Node 22. Frontend verification order is `typecheck -> test -> build`.

## Runtime reliability

- Keep LangGraph as the only graph scheduler and checkpoint owner; put shared authority, budget, and typed-outcome policy at existing invocation boundaries, not a second scheduler inside the graph ([ADR 0006](docs/adr/0006-keep-langgraph-with-shared-policy-boundaries.md), [building agents](docs/building-agents.md)).
- Treat a Run as distinct from a Session Turn: read the [runtime architecture](docs/architecture/runtime.md), persist its envelope, check scope/cancellation/allowance before dispatch, reserve nested calls against the parent budget, exclude learner waits from active time, verify completion, and never report planned behavior as implemented.
- Before shipping runtime, workflow, or recovery changes, apply the [reliability checklist](docs/reliability-checklist.md) and add public HTTP/SSE or React regression coverage with temporary SQLite stores.

## Runtime seams

- Vite proxies `/api` to `http://127.0.0.1:8000`; override with `VITE_API_PROXY_TARGET`. Development therefore runs both servers. For one-process serving, build the frontend before starting the backend.
- Provider/search credentials are managed in-app and persisted in SQLite. Root `.env` only seeds initial provider configuration; tests set `WORKBENCH_SEED_FROM_ENV=0`.
- Override storage/serving with `WORKBENCH_DB_PATH`, `CHECKPOINTS_DB_PATH`, and `FRONTEND_DIST_DIR`. Local document acquisition is restricted to `docs/` and `backend/data/uploads/` by default; `WORKBENCH_ALLOWED_DOC_ROOTS` accepts an OS-path-separated override.
- Add REST behavior through `backend/app/routers/` and streaming behavior through the shared SSE/LangGraph runtime. Preserve per-subject isolation and per-turn provider/model selection.

## Project conventions

- Test public HTTP/SSE and React UI seams with real temporary SQLite state. Fake only external LLM, HTTP, and search boundaries.
- Topic Context is deterministic by subtopic; do not introduce vector retrieval. Render generated Visual Artifacts only through the sandboxed iframe contract.
- Read `GLOSSARY.md` and relevant `docs/adr/` entries before domain changes. Active work is tracked as GitHub issues in `Anand-ReddyK/Core-Agent-Study` via `gh` (see `docs/agents/issue-tracker.md`).
- Commits use `feat(<scope>): <summary>` with optional bullet-point bodies and no harness/model attribution.
