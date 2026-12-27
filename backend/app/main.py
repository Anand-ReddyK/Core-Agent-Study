"""FastAPI application entrypoint for the Core Study Workbench."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

from app.checkpointer import open_checkpointer
from app.config import Settings, get_settings
from app.db import db_health, init_db
from app.domain.providers import seed_providers_from_env
from app.errors import ApiProblem, api_error_response
from app.routers import (
    chat,
    coach,
    continuity,
    curriculum,
    diagnostics,
    evidence,
    flashcards,
    glossaries,
    knowledge_packs,
    learning_records,
    lessons,
    models,
    notes,
    onboarding,
    policy,
    providers,
    resource_agent,
    resources,
    sessions,
    side_questions,
    sources,
    study_history,
    subject_drafts,
    subject_edits,
    subjects,
    visual_artifacts,
)
from app.routers.common import build_session_graph, make_app_model_resolver
from app.runtime.runs import SessionRunRegistry
from app.runtime.run_recovery import recover_session_runs


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        init_db(cfg.workbench_db_path)
        seed_providers_from_env(
            cfg.workbench_db_path,
            env_file=cfg.env_file,
            seed_from_env=cfg.seed_from_env,
        )
        app.state.settings = cfg
        async with open_checkpointer(cfg.checkpoints_db_path) as checkpointer:
            app.state.checkpointer = checkpointer
            registry = app.state.run_registry = SessionRunRegistry(cfg.workbench_db_path)
            db_path = registry.claims.db_path
            recovery_model_resolver = make_app_model_resolver(app.state, db_path)

            def build_recovery_graph(mode: str):
                return build_session_graph(
                    app.state,
                    db_path=db_path,
                    model_resolver=recovery_model_resolver,
                    mode=mode,
                )

            try:
                await recover_session_runs(registry, build_graph=build_recovery_graph)
                yield
            finally:
                await registry.shutdown()

    app = FastAPI(title="Core Study Workbench API", version="0.1.0", lifespan=lifespan)
    app.state.model_factory = None
    app.state.http_transport = None
    app.state.allowed_doc_roots = None
    app.state.chat_tools = None
    app.state.chat_graph_builder = None
    app.state.onboarding_graph_builder = None

    @app.exception_handler(ApiProblem)
    async def handle_api_problem(_request: Request, exc: ApiProblem) -> JSONResponse:
        return api_error_response(
            exc.status_code,
            exc.code,
            exc.message,
            provider_id=exc.provider_id,
            field=exc.field,
            extra=exc.extra,
        )

    @app.get("/api/health")
    async def health() -> dict[str, object]:
        db_status = db_health(cfg.workbench_db_path)
        checkpointer_ready = getattr(app.state, "checkpointer", None) is not None
        status = "ok" if db_status["ready"] and checkpointer_ready else "degraded"
        return {
            "status": status,
            "db": db_status,
            "checkpointer": {"ready": checkpointer_ready},
        }

    app.include_router(subjects.router)
    app.include_router(curriculum.router)
    app.include_router(notes.router)
    app.include_router(learning_records.router)
    app.include_router(flashcards.router)
    app.include_router(glossaries.router)
    app.include_router(sources.router)
    app.include_router(resources.router)
    app.include_router(resources.gaps_router)
    app.include_router(knowledge_packs.router)
    app.include_router(evidence.router)
    app.include_router(sessions.router)
    app.include_router(policy.router)
    app.include_router(diagnostics.router)
    app.include_router(study_history.router)
    app.include_router(continuity.router)
    app.include_router(providers.router)
    app.include_router(resource_agent.router)
    app.include_router(models.router)
    app.include_router(chat.router)
    app.include_router(lessons.router)
    app.include_router(lessons.subject_router)
    app.include_router(coach.router)
    app.include_router(onboarding.router)
    app.include_router(side_questions.router)
    app.include_router(subject_drafts.subject_drafts_router)
    app.include_router(subject_edits.subject_edits_router)
    app.include_router(visual_artifacts.subject_router)
    app.include_router(visual_artifacts.global_router)
    _mount_spa_if_present(app, cfg.frontend_dist_dir)
    return app


def _mount_spa_if_present(app: FastAPI, dist_dir: Path) -> None:
    index_file = dist_dir / "index.html"
    if not index_file.is_file():
        return

    resolved_dist = dist_dir.resolve()

    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_spa(full_path: str) -> FileResponse:
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not found")

        if full_path:
            candidate = (resolved_dist / full_path).resolve()
            if candidate.is_relative_to(resolved_dist) and candidate.is_file():
                return FileResponse(candidate)

        return FileResponse(index_file)


app = create_app()
