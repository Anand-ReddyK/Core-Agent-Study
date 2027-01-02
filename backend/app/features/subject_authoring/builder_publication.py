"""Transaction helpers shared by Builder Create and Apply."""

import sqlite3
from collections.abc import Mapping
from typing import Any

from app.db import dump_json
from app.errors import ApiProblem


def save_handoff_tx(con: sqlite3.Connection, draft_id: str, handoff: Mapping[str, Any]) -> None:
    con.execute(
        "UPDATE subject_drafts SET handoff_json = ? WHERE id = ?",
        (dump_json(dict(handoff)), draft_id),
    )


def require_reviewed_draft_revision(
    con: sqlite3.Connection, row: sqlite3.Row, expected_revision: int | None, *, editing: bool = False,
) -> None:
    revision = int(row["revision"])
    if expected_revision is not None and expected_revision != revision:
        raise ApiProblem(
            409, "EDIT_REVISION_CONFLICT" if editing else "DRAFT_REVISION_CONFLICT",
            f"The Subject Draft is at revision {revision}. Reload and review it before publishing.",
        )
    if expected_revision is None and con.execute(
        "SELECT 1 FROM subject_builder_continuations WHERE draft_id = ? LIMIT 1", (row["id"],),
    ).fetchone():
        raise ApiProblem(409, "DRAFT_REVISION_REQUIRED", "Review the latest draft before publishing.")
