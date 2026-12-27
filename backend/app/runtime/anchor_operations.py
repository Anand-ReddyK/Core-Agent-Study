"""Durable operation identity and atomic receipts for Learn Teaching Anchors."""

from collections.abc import Callable, Mapping
from contextlib import closing
from pathlib import Path
import sqlite3
from typing import Any, TypedDict

from app.db import connect_db, load_json
from app.errors import ApiProblem
from app.runtime.run_budget import digest_value

ANCHOR_TOOL = "save_teaching_anchor"


class AnchorOperation(TypedDict):
    run_id: str
    session_id: str
    subject_id: str
    slot: str
    call_id: str
    action: str
    payload_digest: str


def anchor_budget_key(slot: str) -> str:
    return f"anchor:{slot}"


def prepare_anchor_operations(
    db_path: Path,
    *,
    run_id: str,
    session_id: str,
    subject_id: str,
    message_position: int,
    calls: list,
) -> dict[str, AnchorOperation]:
    """Bind each call to a checkpoint position before any anchor can dispatch."""
    operations: dict[str, AnchorOperation] = {}
    with closing(connect_db(db_path)) as con, con:
        for index, call in enumerate(calls):
            if call["name"] != ANCHOR_TOOL:
                continue
            slot = f"{message_position}:{index}"
            operation = AnchorOperation(
                run_id=run_id,
                session_id=session_id,
                subject_id=subject_id,
                slot=slot,
                call_id=str(call["id"] or ""),
                action="edit_anchor" if call["args"].get("anchor_id") is not None else "create_anchor",
                payload_digest=digest_value(call["args"]),
            )
            con.execute(
                """
                INSERT INTO study_operations (run_id, slot, subject_id, action, tool_call_id, payload_digest)
                VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING
                """,
                (run_id, slot, subject_id, operation["action"], operation["call_id"], operation["payload_digest"]),
            )
            operations[str(index)] = operation
    return operations


def check_anchor_payload(operation: AnchorOperation, args: Mapping[str, Any]) -> None:
    if digest_value(dict(args)) != operation["payload_digest"]:
        raise _operation_conflict()


def _operation_conflict() -> ApiProblem:
    return ApiProblem(
        409, "OPERATION_CONFLICT", "This anchor operation already has different arguments.",
        field="operation",
    )


def _load_operation(con: sqlite3.Connection, operation: AnchorOperation) -> sqlite3.Row:
    rows = con.execute(
        """
        SELECT op.slot, op.action, op.payload_digest, op.result_json, run.envelope_json
        FROM study_operations op
        JOIN study_runs run ON run.id = op.run_id AND run.subject_id = op.subject_id
        JOIN sessions session ON session.id = run.session_id AND session.subject_id = run.subject_id
        WHERE op.run_id = ? AND op.subject_id = ? AND run.session_id = ?
          AND session.status <> 'closed'
          AND json_extract(session.data_json, '$.run_envelope.run_id') = run.id
          AND json_extract(run.envelope_json, '$.status') = 'running'
          AND (op.slot = ? OR op.tool_call_id = ?)
        """,
        (
            operation["run_id"], operation["subject_id"], operation["session_id"],
            operation["slot"], operation["call_id"],
        ),
    ).fetchall()
    if not rows:
        raise ApiProblem(
            409, "OPERATION_UNAVAILABLE",
            "Cannot establish a durable operation for this anchor. Check saved anchors before retrying.",
            field="operation",
        )
    if (
        len(rows) != 1
        or rows[0]["action"] != operation["action"]
        or rows[0]["payload_digest"] != operation["payload_digest"]
    ):
        raise _operation_conflict()
    return rows[0]


def load_anchor_operation(db_path: Path, operation: AnchorOperation) -> tuple[str, str | None]:
    with closing(connect_db(db_path)) as con:
        row = _load_operation(con, operation)
        return row["slot"], row["result_json"]


def commit_anchor_operation(
    con: sqlite3.Connection,
    operation: AnchorOperation,
    write_anchor: Callable[[], str],
) -> str:
    """The version check, mutation, and result share a workbench transaction."""
    con.execute("BEGIN IMMEDIATE")
    row = _load_operation(con, operation)
    if row["result_json"] is not None:
        return row["result_json"]
    pending = load_json(row["envelope_json"], {})["progress"]["pending_tool_calls"]
    reservation = pending.get(anchor_budget_key(row["slot"]))
    if reservation != {"name": ANCHOR_TOOL, "args_digest": operation["payload_digest"]}:
        raise RuntimeError("Teaching Anchor dispatch was not reserved durably.")
    result = write_anchor()
    con.execute(
        "UPDATE study_operations SET result_json = ? WHERE run_id = ? AND slot = ?",
        (result, operation["run_id"], row["slot"]),
    )
    return result
