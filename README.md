# Core Study Workbench

A local-first, single-learner study workbench with isolated subjects, source-backed Knowledge Packs, streaming study agents, evidence-based progress, revision material, and interactive Visual Artifacts.

## Requirements

- Python 3.12 and [`uv`](https://docs.astral.sh/uv/)
- Node.js 22 and npm

## Development

Start the API from `backend/`:

```bash
uv sync --frozen --extra dev
uv run --frozen --extra dev uvicorn app.main:app --reload
```

In another terminal, start the UI from `frontend/`:

```bash
npm ci
npm run dev
```

Open the Vite URL (normally `http://127.0.0.1:5173`). Its `/api` proxy targets `http://127.0.0.1:8000`; set `VITE_API_PROXY_TARGET` to override it.

Configure LLM providers and web search in the app's Settings UI. Credentials are stored in the local, git-ignored workbench database. A root `.env` can seed initial provider settings but is not required for ongoing configuration.

## Single-process serving

Build the frontend, then start the backend:

```bash
cd frontend && npm ci && npm run build
cd ../backend && uv run --frozen --extra dev uvicorn app.main:app --host 127.0.0.1 --port 8000
```

FastAPI serves `frontend/dist/` when its `index.html` exists. Open `http://127.0.0.1:8000`.

## Data and architecture

- `backend/data/workbench.db`: authoritative domain, settings, content, progress, and session data.
- `backend/data/checkpoints.db`: LangGraph checkpoint state.
- Both databases are local runtime files and are git-ignored. Back them up together while the app is stopped.
- `backend/app/main.py`: FastAPI composition root and SPA hosting.
- `frontend/src/App.tsx`: frontend route and workspace composition.
- `GLOSSARY.md` and `docs/adr/`: domain vocabulary and binding architectural decisions.
- `docs/specs/`: implemented workbench specifications, not the active backlog. Current work is tracked in GitHub issues.

Local document acquisition accepts only `docs/` and `backend/data/uploads/` by default. Set `WORKBENCH_DB_PATH`, `CHECKPOINTS_DB_PATH`, `FRONTEND_DIST_DIR`, or `WORKBENCH_ALLOWED_DOC_ROOTS` when an environment needs different locations.

## Verification

```bash
cd backend && uv run --frozen --extra dev pytest -v
cd ../frontend && npm run typecheck && npm test -- --run && npm run build
```

See `AGENTS.md` for focused commands and agent-specific boundaries.

## Legacy archive

The retired CLI/static-HTML harness is preserved under `archive/legacy/` and is not part of the running application. The core current study model was migrated, but some historical event/audit/trust records and authored static lessons exist only in that archive. Read `archive/README.md` before recovery work; never run the archived migrator against the evolving live database.
