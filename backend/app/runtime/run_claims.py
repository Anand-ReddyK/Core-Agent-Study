"""SQLite conversation admission and local-process liveness for recovery."""

from contextlib import closing
import fcntl
from pathlib import Path
import sqlite3
import uuid

from app.db import RunFence, connect_db, dump_json, load_json
from app.errors import ApiProblem
from app.features.live_study.session_policy import SessionMutation, mutate_session_row
from app.runtime.run_envelope import (
    RUN_ENVELOPE_DATA_KEY,
    mark_run_envelope_status,
    sync_envelope_active_time,
    write_run_envelope,
)


class RunClaims:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path.resolve()
        self.owner_id = uuid.uuid4().hex
        self.lock_dir = self.db_path.with_name(f"{self.db_path.name}.run-owners")
        self.lock_dir.mkdir(exist_ok=True)
        self.lock_path = self.lock_dir / self.owner_id
        self.lock = self.lock_path.open("xb")
        fcntl.flock(self.lock, fcntl.LOCK_EX)

    def close(self) -> None:
        self.lock.close()
        self.lock_path.unlink(missing_ok=True)

    def _owner_alive(self, owner_id: str) -> bool:
        try:
            lock = (self.lock_dir / owner_id).open("rb")
        except FileNotFoundError:
            return False
        with lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            return False

    def reserve(self, session_id: str, run_id: str, thread_id: str, turn_id: str) -> RunFence:
        fence = RunFence(self.db_path, uuid.uuid4().hex, self.owner_id)
        with closing(connect_db(self.db_path)) as con, con:
            con.execute("BEGIN IMMEDIATE")
            session = con.execute("SELECT status FROM sessions WHERE id = ?", (session_id,)).fetchone()
            if session is None or session["status"] == "closed":
                raise ApiProblem(409, "SESSION_CLOSED", "This session can no longer accept messages.")
            reserved = con.execute(
                """INSERT INTO session_run_attempts
                   (id, session_id, owner_id, run_id, thread_id, turn_id, status)
                   VALUES (?, ?, ?, ?, ?, ?, 'reserved') ON CONFLICT DO NOTHING""",
                (fence.attempt_id, session_id, self.owner_id, run_id, thread_id, turn_id),
            )
            if not reserved.rowcount:
                raise ApiProblem(409, "RUN_ALREADY_ACTIVE", f"Session '{session_id}' already has an active run in progress.")
        return fence

    def admit(self, fence: RunFence, *, run_id: str, thread_id: str, admission: dict) -> None:
        with closing(connect_db(self.db_path)) as con, con:
            changed = con.execute(
                """UPDATE session_run_attempts
                   SET status = 'active', run_id = ?, thread_id = ?, admission_json = ?
                   WHERE id = ? AND owner_id = ? AND status = 'reserved'""",
                (run_id, thread_id, dump_json(admission), fence.attempt_id, self.owner_id),
            )
            if not changed.rowcount:
                raise ApiProblem(409, "RUN_CANCELLED", "This run was stopped before dispatch.")

    def latest(self, session_id: str) -> sqlite3.Row | None:
        with closing(connect_db(self.db_path)) as con:
            return con.execute(
                """SELECT * FROM session_run_attempts WHERE session_id = ? AND status <> 'reserved'
                   ORDER BY sequence DESC LIMIT 1""",
                (session_id,),
            ).fetchone()

    def status(self, fence: RunFence) -> str | None:
        with closing(connect_db(self.db_path)) as con:
            row = con.execute(
                "SELECT status FROM session_run_attempts WHERE id = ? AND owner_id = ?",
                (fence.attempt_id, fence.owner_id),
            ).fetchone()
        return row["status"] if row else None

    def finish(self, fence: RunFence, status: str, *, detail: str | None = None) -> str | None:
        with closing(connect_db(self.db_path)) as con, con:
            finished = con.execute(
                """UPDATE session_run_attempts
                   SET status = CASE WHEN status = 'stopping' THEN 'cancelled' ELSE ? END, detail = ?
                   WHERE id = ? AND owner_id = ? AND status IN ('reserved', 'active', 'stopping')
                   RETURNING status""",
                (status, detail, fence.attempt_id, self.owner_id),
            ).fetchone()
            return finished["status"] if finished else None

    def release(self, fence: RunFence) -> None:
        with closing(connect_db(self.db_path)) as con, con:
            removed = con.execute(
                "DELETE FROM session_run_attempts WHERE id = ? AND owner_id = ? AND status = 'reserved'",
                (fence.attempt_id, self.owner_id),
            )
        if not removed.rowcount:
            self.finish(fence, "paused", detail="admission_interrupted")

    def adopt_abandoned(self) -> list[sqlite3.Row]:
        """Take ownership before reading a checkpoint or starting recovery."""
        adopted = []
        with closing(connect_db(self.db_path)) as con, con:
            con.execute("BEGIN IMMEDIATE")
            rows = con.execute(
                """SELECT * FROM session_run_attempts
                   WHERE status IN ('reserved', 'active', 'stopping')"""
            ).fetchall()
            for row in rows:
                owner = row["owner_id"]
                if self._owner_alive(owner):
                    continue
                if row["status"] == "reserved":
                    con.execute("DELETE FROM session_run_attempts WHERE id = ?", (row["id"],))
                else:
                    con.execute(
                        "UPDATE session_run_attempts SET owner_id = ? WHERE id = ?",
                        (self.owner_id, row["id"]),
                    )
                    adopted.append(row)
                (self.lock_dir / owner).unlink(missing_ok=True)
        return adopted

    def request_stop(self, session_id: str) -> str | None:
        """Persist the stop and freeze its envelope in the same writer transaction."""
        def mutate(data, session, con):
            row = con.execute(
                "SELECT * FROM session_run_attempts WHERE session_id = ? ORDER BY sequence DESC LIMIT 1",
                (session_id,),
            ).fetchone()
            if row is None or row["status"] not in {"reserved", "active", "stopping", "waiting", "paused", "failed"}:
                return None
            if row["status"] == "active":
                turn = con.execute("SELECT metadata_json FROM session_turns WHERE id = ?", (row["turn_id"],)).fetchone()
                if turn is not None and not (
                    load_json(turn["metadata_json"], {}).get("interrupted")
                    or load_json(turn["metadata_json"], {}).get("aborted")
                ):
                    return None
            # A live producer keeps the claim while its graph/checkpointer drains.
            status = "stopping" if row["status"] in {"reserved", "active", "stopping"} else "cancelled"
            con.execute("UPDATE session_run_attempts SET status = ? WHERE id = ?", (status, row["id"]))
            envelope = data.get(RUN_ENVELOPE_DATA_KEY)
            if isinstance(envelope, dict) and envelope.get("run_id") == row["run_id"]:
                write_run_envelope(con, session, data, mark_run_envelope_status(
                    sync_envelope_active_time(envelope), "cancelled", detail="aborted",
                ))
            return SessionMutation(result=row["id"])

        return mutate_session_row(self.db_path, session_id, mutate)

    def classify(self, row: sqlite3.Row, status: str, detail: str, envelope: dict | None) -> None:
        def mutate(data, session, con):
            resolved = con.execute(
                """UPDATE session_run_attempts SET status = ?, detail = ?
                   WHERE id = ? AND owner_id = ? AND status = 'active'""",
                (status, detail, row["id"], self.owner_id),
            )
            if not resolved.rowcount:
                return None
            if envelope is not None:
                write_run_envelope(con, session, data, envelope)
            return SessionMutation()

        mutate_session_row(self.db_path, row["session_id"], mutate)
