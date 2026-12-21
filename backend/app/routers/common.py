"""Shared router dependencies and SQLite helper utilities."""

import json
import sqlite3
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request


def get_db_path(request: Request) -> Path:
    return request.app.state.settings.workbench_db_path


def load_json(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return default


def dump_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def canonical_term_key(term: str) -> str:
    return term.strip().casefold()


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
