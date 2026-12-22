"""Shared router dependencies and SQLite helper utilities."""

import sqlite3
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request

from app.db import dump_json, load_json
from app.domain.providers import ProviderRecord, get_provider_record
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


def build_request_graph(
    request: Request,
    *,
    model_resolver: ModelResolver | None = None,
    require_checkpointer: bool = True,
    mode: str | None = None,
    db_path: Path | None = None,
) -> Any | None:
    checkpointer = getattr(request.app.state, "checkpointer", None)
    if checkpointer is None:
        if require_checkpointer:
            raise ApiProblem(500, "STREAM_ERROR", "Checkpointer is not initialized.")
        return None
    override_builder = getattr(request.app.state, "chat_graph_builder", None)
    if override_builder is not None:
        tools = getattr(request.app.state, "chat_tools", None) or []
        return override_builder(checkpointer, model_resolver=model_resolver, tools=tools)
    if mode == "research":
        from app.runtime.research_graph import build_research_graph

        resolved_db = db_path or get_db_path(request)
        http_transport = getattr(request.app.state, "http_transport", None)
        return build_research_graph(
            checkpointer,
            db_path=resolved_db,
            model_resolver=model_resolver,
            http_transport=http_transport,
        )
    tools = getattr(request.app.state, "chat_tools", None) or []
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
    "get_db_path",
    "load_json",
    "replace_list_rows",
    "require_provider",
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


def cleanup_orphan_sources(con: sqlite3.Connection) -> None:
    con.execute(
        """
        DELETE FROM sources
        WHERE id NOT IN (SELECT DISTINCT source_id FROM source_subjects)
        """
    )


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
