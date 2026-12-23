"""SQLite CRUD and validation for self-contained Visual Artifacts."""

from __future__ import annotations

import sqlite3
from typing import Any
import uuid

from app.db import utc_now_iso


def generate_artifact_id() -> str:
    return f"art-{uuid.uuid4().hex[:12]}"


def artifact_from_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "artifact_id": str(row["artifact_id"]),
        "subject_id": str(row["subject_id"]),
        "subtopic_id": row["subtopic_id"],
        "title": str(row["title"]),
        "description": str(row["description"]),
        "html_content": str(row["html_content"]),
        "css_content": str(row["css_content"]),
        "js_content": str(row["js_content"]),
        "shared_css_tokens_enabled": bool(row["shared_css_tokens_enabled"]),
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
    }


def _validate_subtopic(
    con: sqlite3.Connection,
    subject_id: str,
    subtopic_id: str | None,
) -> None:
    if subtopic_id is None:
        return
    row = con.execute(
        "SELECT 1 FROM subtopics WHERE id = ? AND subject_id = ?",
        (subtopic_id, subject_id),
    ).fetchone()
    if row is None:
        raise ValueError(
            f"Subtopic '{subtopic_id}' not found in subject '{subject_id}'"
        )


def _require_non_empty(value: str, field: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Field '{field}' cannot be empty")


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def list_visual_artifacts(
    con: sqlite3.Connection,
    subject_id: str,
    *,
    subtopic_id: str | None = None,
    query: str | None = None,
) -> list[dict[str, Any]]:
    clauses = ["subject_id = ?"]
    params: list[Any] = [subject_id]
    if subtopic_id is not None:
        clauses.append("subtopic_id = ?")
        params.append(subtopic_id)
    cleaned_query = (query or "").strip().lower()
    if cleaned_query:
        pattern = f"%{_escape_like(cleaned_query)}%"
        clauses.append(
            "(LOWER(title) LIKE ? ESCAPE '\\' OR LOWER(description) LIKE ? ESCAPE '\\')"
        )
        params.extend([pattern, pattern])
    rows = con.execute(
        f"""
        SELECT * FROM visual_artifacts
        WHERE {' AND '.join(clauses)}
        ORDER BY updated_at DESC, artifact_id ASC
        """,
        params,
    ).fetchall()
    return [artifact_from_row(row) for row in rows]


def get_visual_artifact(
    con: sqlite3.Connection,
    artifact_id: str,
    *,
    subject_id: str | None = None,
) -> dict[str, Any] | None:
    if subject_id is not None:
        row = con.execute(
            "SELECT * FROM visual_artifacts WHERE artifact_id = ? AND subject_id = ?",
            (artifact_id, subject_id),
        ).fetchone()
    else:
        row = con.execute(
            "SELECT * FROM visual_artifacts WHERE artifact_id = ?",
            (artifact_id,),
        ).fetchone()
    return artifact_from_row(row) if row is not None else None


def create_visual_artifact(
    con: sqlite3.Connection,
    subject_id: str,
    *,
    title: str,
    description: str = "",
    subtopic_id: str | None = None,
    html_content: str,
    css_content: str = "",
    js_content: str = "",
    shared_css_tokens_enabled: bool = True,
    artifact_id: str | None = None,
) -> dict[str, Any]:
    _require_non_empty(title, "title")
    _require_non_empty(html_content, "html_content")
    _validate_subtopic(con, subject_id, subtopic_id)
    now_iso = utc_now_iso()
    resolved_id = (artifact_id or "").strip() or generate_artifact_id()
    with con:
        con.execute(
            """
            INSERT INTO visual_artifacts (
                artifact_id, subject_id, subtopic_id, title, description,
                html_content, css_content, js_content,
                shared_css_tokens_enabled, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                resolved_id,
                subject_id,
                subtopic_id,
                title,
                description,
                html_content,
                css_content,
                js_content,
                1 if shared_css_tokens_enabled else 0,
                now_iso,
                now_iso,
            ),
        )
    return get_visual_artifact(con, resolved_id, subject_id=subject_id)  # type: ignore[return-value]


def update_visual_artifact(
    con: sqlite3.Connection,
    artifact_id: str,
    subject_id: str,
    updates: dict[str, Any],
) -> dict[str, Any] | None:
    existing = get_visual_artifact(con, artifact_id, subject_id=subject_id)
    if existing is None:
        return None
    allowed = {
        "title",
        "description",
        "subtopic_id",
        "html_content",
        "css_content",
        "js_content",
        "shared_css_tokens_enabled",
    }
    clean_updates = {key: value for key, value in updates.items() if key in allowed}
    if "title" in clean_updates:
        _require_non_empty(clean_updates["title"], "title")
    if "html_content" in clean_updates:
        _require_non_empty(clean_updates["html_content"], "html_content")
    if "subtopic_id" in clean_updates:
        _validate_subtopic(con, subject_id, clean_updates["subtopic_id"])
    if not clean_updates:
        return existing

    assignments: list[str] = []
    params: list[Any] = []
    for key in sorted(clean_updates):
        value = clean_updates[key]
        if key == "shared_css_tokens_enabled":
            value = 1 if value else 0
        assignments.append(f"{key} = ?")
        params.append(value)
    assignments.append("updated_at = ?")
    params.append(utc_now_iso())
    params.extend([artifact_id, subject_id])
    with con:
        con.execute(
            f"UPDATE visual_artifacts SET {', '.join(assignments)} "
            "WHERE artifact_id = ? AND subject_id = ?",
            params,
        )
    return get_visual_artifact(con, artifact_id, subject_id=subject_id)


def delete_visual_artifact(
    con: sqlite3.Connection,
    artifact_id: str,
    subject_id: str,
) -> bool:
    with con:
        cur = con.execute(
            "DELETE FROM visual_artifacts WHERE artifact_id = ? AND subject_id = ?",
            (artifact_id, subject_id),
        )
    return cur.rowcount > 0
