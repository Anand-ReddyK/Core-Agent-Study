"""Transaction helpers shared by Builder Create and Apply."""

import sqlite3
from collections.abc import Callable, Mapping
from typing import Any

from app.db import dump_json
from app.errors import ApiProblem


def save_handoff_best_effort(
    con: sqlite3.Connection,
    draft_id: str,
    build: Callable[[], Mapping[str, Any]],
) -> str | None:
    try:
        con.execute(
            "UPDATE subject_drafts SET handoff_json = ? WHERE id = ?",
            (dump_json(dict(build())), draft_id),
        )
    except Exception as exc:
        # A failed handoff is recoverable only while the publication transaction survives.
        if not con.in_transaction:
            raise
        return str(exc) or "Handoff generation failed."
    return None


def require_reviewed_draft_revision(
    row: sqlite3.Row, expected_revision: int | None, *, editing: bool = False,
) -> None:
    revision = int(row["revision"])
    if expected_revision is None:
        raise ApiProblem(409, "DRAFT_REVISION_REQUIRED", "Review the latest draft before publishing.")
    if expected_revision != revision:
        raise ApiProblem(
            409, "EDIT_REVISION_CONFLICT" if editing else "DRAFT_REVISION_CONFLICT",
            f"The Subject Draft is at revision {revision}. Reload and review it before publishing.",
        )
