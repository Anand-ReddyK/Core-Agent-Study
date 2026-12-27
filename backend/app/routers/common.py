"""Shared router dependencies and SQLite helper utilities."""

import sqlite3
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request
from starlette.datastructures import State

from app.db import dump_json, load_json
from app.domain.providers import (
    COMPATIBLE_KINDS,
    ProviderRecord,
    get_provider_record,
    list_provider_records,
    provider_secrets,
    validate_usable_provider,
)
from app.domain.sources import cleanup_orphan_sources
from app.errors import ApiProblem
from app.runtime.chat_graph import ModelResolver, build_chat_graph


def get_db_path(request: Request) -> Path:
    return request.app.state.settings.workbench_db_path


def require_provider(db_path: Path, provider_id: str) -> ProviderRecord:
    provider = get_provider_record(db_path, provider_id)
    if provider is None:
        raise ApiProblem(
            404,
            "PROVIDER_NOT_FOUND",
            f"Provider '{provider_id}' not found.",
            provider_id=provider_id,
        )
    return provider


def resolve_provider_and_model(
    db_path: Path,
    *,
    requested_provider_id: str | None,
    requested_model_id: str | None,
    fallback_provider_id: str | None = None,
    fallback_model_id: str | None = None,
    allow_first_enabled: bool = False,
) -> tuple[ProviderRecord, str]:
    req_prov = (requested_provider_id or "").strip() or None
    fb_prov = (fallback_provider_id or "").strip() or None
    provider_id = req_prov if req_prov is not None else fb_prov

    if provider_id:
        provider = validate_usable_provider(
            get_provider_record(db_path, provider_id),
            provider_id=provider_id,
        )
    elif allow_first_enabled:
        enabled = [rec for rec in list_provider_records(db_path) if rec.is_enabled]
        if not enabled:
            raise ApiProblem(
                400,
                "PROVIDER_NOT_FOUND",
                "No enabled provider is configured. Add a provider in Settings.",
                field="provider_id",
            )
        provider = validate_usable_provider(enabled[0], provider_id=enabled[0].id)
    else:
        raise ApiProblem(
            400,
            "PROVIDER_NOT_FOUND",
            "No provider is selected for this session. Choose a provider in the Model Picker.",
            field="provider_id",
        )

    req_model = (requested_model_id or "").strip() or None
    if req_model is not None:
        model_id = req_model
    elif (req_prov is None or req_prov == fb_prov) and (fallback_model_id or "").strip():
        model_id = (fallback_model_id or "").strip()
    else:
        model_id = (provider.default_model or "").strip()

    if not model_id:
        raise ApiProblem(
            400,
            "MODEL_NOT_SPECIFIED",
            f"No model specified for provider '{provider.id}'. Select a model in the Model Picker.",
            provider_id=provider.id,
            field="model_id",
        )

    return provider, model_id


def make_model_resolver(request: Request, db_path: Path) -> ModelResolver:
    return make_app_model_resolver(request.app.state, db_path)


def make_app_model_resolver(app_state: State, db_path: Path) -> ModelResolver:
    def resolve(provider_id: str, model_id: str, session_id: str) -> Any:
        from app.runtime.provider_policy import (
            fallback_provider_revision,
            fallback_unavailable,
            single_provider_attempt,
        )
        from app.runtime.run_budget import get_active_run_budget

        revision = fallback_provider_revision.get()
        record = get_provider_record(db_path, provider_id)
        if revision is not None and (
            record is None or record.updated_at != revision or record.kind in COMPATIBLE_KINDS or record.base_url
        ):
            # Native model profiles do not establish capabilities on arbitrary endpoints.
            raise fallback_unavailable()
        provider = validate_usable_provider(
            record,
            provider_id=provider_id,
        )
        factory = getattr(app_state, "model_factory", None)
        if factory is not None:
            model = factory(provider, model_id, session_id=session_id)
        else:
            from app.runtime.model_factory import build_chat_model

            model = build_chat_model(
                provider, model_id, session_id=session_id,
                single_attempt=revision is not None or single_provider_attempt.get() or get_active_run_budget() is not None,
                native_fallback=revision is not None,
            )
        from app.runtime.context_compaction import wrap_model_with_compaction
        from app.runtime.model_usage import USAGE_ROLE_SUFFIXES, wrap_model_with_usage
        from app.runtime.run_budget import wrap_model_with_run_budget

        tracked = wrap_model_with_usage(
            model,
            db_path=db_path,
            provider_id=provider_id,
            model_id=model_id,
            session_id=session_id,
            secrets=provider_secrets(provider),
        )
        budgeted = wrap_model_with_run_budget(tracked)
        has_role_suffix = any(session_id.endswith(suffix) for suffix, _, _ in USAGE_ROLE_SUFFIXES)
        if revision is not None or has_role_suffix or session_id.startswith(("onboarding-", "coach-", "coach-board")):
            return budgeted
        return wrap_model_with_compaction(
            budgeted,
            db_path=db_path,
            session_id=session_id,
            provider_id=provider_id,
            model_id=model_id,
            model_resolver=resolve,
        )

    return resolve


def get_allowed_doc_roots(request: Request) -> tuple[Path, ...]:
    return _allowed_doc_roots(request.app.state)


def _allowed_doc_roots(app_state: State) -> tuple[Path, ...]:
    override = getattr(app_state, "allowed_doc_roots", None)
    if override is not None:
        return tuple(Path(p).expanduser().resolve() for p in override)
    settings = getattr(app_state, "settings", None)
    if settings is not None and getattr(settings, "allowed_doc_roots", None):
        return tuple(settings.allowed_doc_roots)
    return ()


def build_request_graph(
    request: Request,
    *,
    model_resolver: ModelResolver | None = None,
    require_checkpointer: bool = True,
    mode: str | None = None,
    db_path: Path | None = None,
) -> Any | None:
    return build_session_graph(
        request.app.state,
        db_path=db_path or get_db_path(request),
        model_resolver=model_resolver,
        require_checkpointer=require_checkpointer,
        mode=mode,
    )


def build_session_graph(
    app_state: State,
    *,
    db_path: Path,
    model_resolver: ModelResolver | None = None,
    require_checkpointer: bool = True,
    mode: str | None = None,
) -> Any | None:
    checkpointer = getattr(app_state, "checkpointer", None)
    if checkpointer is None:
        if require_checkpointer:
            raise ApiProblem(500, "STREAM_ERROR", "Checkpointer is not initialized.")
        return None
    tools = getattr(app_state, "chat_tools", None) or []
    override_builder = getattr(app_state, "chat_graph_builder", None)
    if override_builder is not None:
        return override_builder(checkpointer, model_resolver=model_resolver, tools=tools)
    if mode == "research":
        from app.runtime.research_graph import build_research_graph

        return build_research_graph(
            checkpointer,
            db_path=db_path,
            model_resolver=model_resolver,
            http_transport=getattr(app_state, "http_transport", None),
            allowed_roots=_allowed_doc_roots(app_state),
        )
    if mode == "learn":
        from app.runtime.learn_graph import build_learn_graph

        return build_learn_graph(
            checkpointer,
            db_path=db_path,
            model_resolver=model_resolver,
            http_transport=getattr(app_state, "http_transport", None),
            allowed_roots=_allowed_doc_roots(app_state),
        )
    if mode == "revise":
        from app.runtime.revise_graph import build_revise_graph

        return build_revise_graph(
            checkpointer,
            db_path=db_path,
            model_resolver=model_resolver,
            http_transport=getattr(app_state, "http_transport", None),
            allowed_roots=_allowed_doc_roots(app_state),
        )
    if mode == "interview":
        from app.runtime.interview_graph import build_interview_graph

        return build_interview_graph(
            checkpointer,
            db_path=db_path,
            model_resolver=model_resolver,
        )
    if mode == "visualize":
        from app.runtime.visualize_graph import build_visualize_graph

        return build_visualize_graph(
            checkpointer,
            db_path=db_path,
            model_resolver=model_resolver,
        )
    return build_chat_graph(checkpointer, model_resolver=model_resolver, tools=tools)


def canonical_term_key(term: str) -> str:
    return term.strip().casefold()


__all__ = [
    "build_request_graph",
    "canonical_term_key",
    "cleanup_orphan_sources",
    "dedupe_preserve_order",
    "dump_json",
    "ensure_subject_exists",
    "ensure_subtopic_in_subject",
    "get_allowed_doc_roots",
    "get_db_path",
    "load_json",
    "make_model_resolver",
    "replace_list_rows",
    "require_provider",
    "resolve_provider_and_model",
    "validate_subject_sources",
]


def ensure_subject_exists(con: sqlite3.Connection, subject_id: str) -> sqlite3.Row:
    row = con.execute("SELECT * FROM subjects WHERE id = ?", (subject_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Subject '{subject_id}' not found")
    return row


def ensure_subtopic_in_subject(
    con: sqlite3.Connection,
    subject_id: str,
    subtopic_id: str,
    *,
    status_code: int = 400,
) -> sqlite3.Row:
    row = con.execute(
        "SELECT * FROM subtopics WHERE id = ? AND subject_id = ?",
        (subtopic_id, subject_id),
    ).fetchone()
    if row is None:
        raise HTTPException(
            status_code=status_code,
            detail=f"Subtopic '{subtopic_id}' not found in subject '{subject_id}'",
        )
    return row


def validate_subject_sources(
    con: sqlite3.Connection,
    subject_id: str,
    source_ids: list[str] | None,
) -> None:
    if not source_ids:
        return
    unique_ids = dedupe_preserve_order(source_ids)
    placeholders = ",".join("?" for _ in unique_ids)
    linked = {
        r["source_id"]
        for r in con.execute(
            f"SELECT source_id FROM source_subjects WHERE subject_id = ? AND source_id IN ({placeholders})",
            [subject_id, *unique_ids],
        ).fetchall()
    }
    for src_id in unique_ids:
        if src_id not in linked:
            raise HTTPException(
                status_code=400,
                detail=f"Source '{src_id}' is not linked to subject '{subject_id}'",
            )


def dedupe_preserve_order(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


def replace_list_rows(
    con: sqlite3.Connection,
    table: str,
    fk_col: str,
    fk_val: str | int,
    val_col: str,
    items: list[str],
) -> None:
    con.execute(f"DELETE FROM {table} WHERE {fk_col} = ?", (fk_val,))
    con.executemany(
        f"INSERT INTO {table} ({fk_col}, position, {val_col}) VALUES (?, ?, ?)",
        [(fk_val, idx, value) for idx, value in enumerate(items)],
    )
