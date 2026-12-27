"""Revision-checked Teaching Anchor edits shared by REST and Learn."""

from collections.abc import Mapping
import sqlite3
from typing import Any

from app.db import utc_now_iso
from app.domain.topic_context import row_to_anchor
from app.errors import ApiProblem


def edit_teaching_anchor(
    con: sqlite3.Connection,
    subject_id: str,
    anchor_id: str,
    changes: Mapping[str, Any],
    *,
    expected_revision: int | None,
    subtopic_id: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Compare and write inside the caller's immediate transaction."""
    row = con.execute(
        "SELECT * FROM teaching_anchors WHERE id = ? AND subject_id = ?",
        (anchor_id, subject_id),
    ).fetchone()
    if row is None or (subtopic_id is not None and subtopic_id != row["subtopic_id"]):
        raise ApiProblem(
            404, "TEACHING_ANCHOR_NOT_FOUND",
            "The Teaching Anchor was not found in the requested scope.",
            field="anchor_id",
        )
    if expected_revision is not None and row["revision"] != expected_revision:
        raise ApiProblem(
            409, "STALE_ANCHOR_REVISION",
            "The Teaching Anchor changed since this edit was proposed. Reload it before editing.",
            field="expected_revision",
        )
    previous = row_to_anchor(row)
    content = {
        key: changes[key] if changes.get(key) is not None else previous[key]
        for key in ("title", "scenario", "explanation_hook", "mental_model")
    }
    content["title"] = content["title"].strip()
    if not content["title"]:
        raise ApiProblem(422, "VALIDATION_ERROR", "Teaching anchor title cannot be empty.", field="title")
    updated = con.execute(
        """
        UPDATE teaching_anchors
        SET title = ?, scenario = ?, explanation_hook = ?, mental_model = ?,
            updated_at = ?, revision = revision + 1
        WHERE id = ? AND subject_id = ?
        RETURNING *
        """,
        (
            content["title"], content["scenario"], content["explanation_hook"],
            content["mental_model"], utc_now_iso(), anchor_id, subject_id,
        ),
    ).fetchone()
    return previous, row_to_anchor(updated)
