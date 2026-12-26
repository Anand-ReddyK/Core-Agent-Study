
"""Live study session reuse, Learn opening, and one bounded study clock.

Study time is credited from a visible tutor reply or assessment until the next
learner action, pause, end, or the policy interval cap. Pausing keeps the
unused part of that allowance; resuming starts a fresh clock at the resume time
so idle gaps are never backfilled.
"""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
import sqlite3
from typing import Any, Callable

from app.db import (
    ACTIVE_SEGMENT_KEY,
    connect_db,
    dump_json,
    load_json,
    parse_iso_utc,
    utc_now_iso,
)
from app.domain.application_policy import load_section_policy
from app.errors import ApiProblem
from app.policy import DEFAULT_STUDY_TIME_POLICY


TUTOR_CREDIT_STARTED_KEY = "tutor_credit_started_at"
TUTOR_CREDIT_REMAINING_KEY = "tutor_credit_remaining_seconds"


@dataclass
class SessionMutation:
    """Result and optional extra session columns returned by a row mutator."""

    result: Any = None
    columns: dict[str, Any] = field(default_factory=dict)


def mutate_session_row(
    db_path: Path,
    session_id: str,
    mutator: Callable[[dict[str, Any], sqlite3.Row, sqlite3.Connection], SessionMutation | None],
    *,
    now_iso: str | None = None,
    raise_if_missing: bool = False,
    error_code: str = "SESSION_NOT_FOUND",
) -> Any:
    """Run one atomic, serialized read-modify-write on a session row.

    Always updates ``data_json`` and ``updated_at`` unless the mutator returns
    None. Any extra columns returned in ``SessionMutation.columns`` are applied
    in the same UPDATE. Returns the mutator result, or None when the session is
    missing and ``raise_if_missing`` is False.
    """
    resolved_now = now_iso or utc_now_iso()
    with closing(connect_db(db_path)) as con:
        try:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute(
                "SELECT * FROM sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
            if row is None:
                con.rollback()
                if raise_if_missing:
                    raise ApiProblem(404, error_code, f"Session '{session_id}' not found.")
                return None
            raw = load_json(row["data_json"], {})
            data = raw if isinstance(raw, dict) else {}
            outcome = mutator(data, row, con)
            if outcome is None:
                con.rollback()
                return None
            columns = dict(outcome.columns)
            columns["data_json"] = dump_json(data)
            columns["updated_at"] = resolved_now
            assignments = ", ".join(f"{name} = ?" for name in columns)
            con.execute(
                f"UPDATE sessions SET {assignments} WHERE id = ?",
                (*columns.values(), session_id),
            )
            con.commit()
            return outcome.result
        except ApiProblem:
            if con.in_transaction:
                con.rollback()
            raise
        except Exception:
            if con.in_transaction:
                con.rollback()
            raise


def load_session_data(db_path: Path, session_id: str) -> dict[str, Any] | None:
    """Load one session's ``data_json`` object; None only when the session is missing."""
    if not session_id:
        return None
    with closing(connect_db(db_path)) as con:
        row = con.execute(
            "SELECT data_json FROM sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
    if row is None:
        return None
    raw = load_json(row["data_json"], {})
    return raw if isinstance(raw, dict) else {}


def update_session_record(
    db_path: Path,
    session_id: str,
    key: str,
    updater: Callable[[dict[str, Any] | None], dict[str, Any] | None],
) -> Any:
    """Atomically replace one dict record under ``key`` in session ``data_json``."""
    if not session_id:
        return None

    def mutate(data: dict[str, Any], _row: Any, _con: Any) -> SessionMutation | None:
        existing = data.get(key)
        next_record = updater(existing if isinstance(existing, dict) else None)
        if next_record is None:
            return None
        data[key] = dict(next_record)
        return SessionMutation(result=dict(next_record))

    return mutate_session_row(
        db_path,
        session_id,
        mutate,
        raise_if_missing=False,
    )


@dataclass(frozen=True)
class SessionTransition:
    outcome: str  # "ok", "not_found", or "conflict"
    current_status: str | None = None


def transition_session_status(
    db_path: Path,
    session_id: str,
    *,
    target_status: str,
    allowed_from: set[str] | None = None,
    close: bool = False,
    now_iso: str | None = None,
) -> SessionTransition:
    """Shared session status transition and study credit update."""
    resolved_now = now_iso or utc_now_iso()

    def mutate(data: dict[str, Any], row: sqlite3.Row, _con: sqlite3.Connection) -> SessionMutation | None:
        current = str(row["status"])
        if allowed_from is not None and current not in allowed_from:
            return None
        next_active_seconds = float(row["active_seconds"] or 0.0)
        next_wall_seconds = float(row["wall_seconds"] or 0.0)
        started_dt = parse_iso_utc(row["started_at"])
        now_dt = parse_iso_utc(resolved_now)
        if started_dt is not None and now_dt is not None:
            has_content = bool(
                row["summary"]
                or float(row["active_seconds"] or 0.0) > 0
            )
            if not has_content:
                turn_count = _session_turn_count(_con, session_id)
                has_content = turn_count > 0
            if has_content:
                next_wall_seconds = max(next_wall_seconds, (now_dt - started_dt).total_seconds())

        cap = max_credited_interval_seconds(db_path)
        if target_status == "paused" and current == "active":
            next_active_seconds = pause_credit(
                data, next_active_seconds, now_iso=resolved_now, cap_seconds=cap
            )
        elif target_status == "active" and current == "paused":
            resume_credit(data, now_iso=resolved_now)
        elif close:
            next_active_seconds = close_credit(
                data,
                next_active_seconds,
                status=current,
                now_iso=resolved_now,
                cap_seconds=cap,
            )

        columns: dict[str, Any] = {
            "status": target_status,
            "active_seconds": round(next_active_seconds, 1),
            "wall_seconds": round(next_wall_seconds, 1),
        }
        if close:
            columns["ended_at"] = (
                row["ended_at"] if row["ended_at"] is not None else resolved_now
            )
            columns["closed_at"] = resolved_now
        return SessionMutation(result=target_status, columns=columns)

    # Check missing/conflict with distinct outcomes without leaking ApiProblem.
    with closing(connect_db(db_path)) as con:
        row = con.execute("SELECT status FROM sessions WHERE id = ?", (session_id,)).fetchone()
    if row is None:
        return SessionTransition(outcome="not_found")
    current = str(row["status"])
    if allowed_from is not None and current not in allowed_from:
        return SessionTransition(outcome="conflict", current_status=current)
    result = mutate_session_row(
        db_path,
        session_id,
        mutate,
        now_iso=resolved_now,
    )
    if result is None:
        return SessionTransition(outcome="conflict", current_status=current)
    return SessionTransition(outcome="ok", current_status=current)


def _session_turn_count(con: sqlite3.Connection, session_id: str) -> int:
    row = con.execute(
        "SELECT COUNT(*) AS count FROM session_turns WHERE session_id = ?",
        (session_id,),
    ).fetchone()
    return int(row["count"]) if row is not None else 0


def max_credited_interval_seconds(db_path: Path | None = None) -> float:
    policy = (
        load_section_policy(db_path, "study_time")
        if db_path is not None
        else DEFAULT_STUDY_TIME_POLICY
    )
    return max(0.0, float(policy.get("max_credited_interval_seconds", 300)))


def _row_data(row: sqlite3.Row) -> dict[str, Any]:
    raw = load_json(row["data_json"], {})
    return raw if isinstance(raw, dict) else {}


def _normalized_targets(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    return sorted({str(item).strip() for item in raw if str(item).strip()})


def _preserved_remaining(data: dict[str, Any]) -> float | None:
    value = data.get(TUTOR_CREDIT_REMAINING_KEY)
    if value is None:
        return None
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return None


def _running_credit(
    data: dict[str, Any],
    *,
    status: str,
    now_iso: str,
    cap_seconds: float | None = None,
) -> tuple[float, float] | None:
    if status != "active":
        return None
    start_dt = parse_iso_utc(data.get(TUTOR_CREDIT_STARTED_KEY))
    now_dt = parse_iso_utc(now_iso)
    if start_dt is None or now_dt is None:
        return None
    remaining_before = _preserved_remaining(data)
    if remaining_before is None:
        remaining_before = (
            cap_seconds
            if cap_seconds is not None
            else max_credited_interval_seconds()
        )
    elapsed = max(0.0, (now_dt - start_dt).total_seconds())
    used = min(elapsed, remaining_before)
    return used, max(0.0, remaining_before - used)


def _stop_running_credit(
    data: dict[str, Any],
    *,
    status: str,
    now_iso: str,
    keep_remaining: bool,
    cap_seconds: float | None = None,
) -> float:
    """Flush the running interval into used seconds and update data in place."""
    running = _running_credit(
        data,
        status=status,
        now_iso=now_iso,
        cap_seconds=cap_seconds,
    )
    used = 0.0
    if running is not None:
        used, remaining_after = running
        data.pop(TUTOR_CREDIT_STARTED_KEY, None)
        if keep_remaining and remaining_after > 0:
            data[TUTOR_CREDIT_REMAINING_KEY] = round(remaining_after, 6)
        else:
            data.pop(TUTOR_CREDIT_REMAINING_KEY, None)
    elif not keep_remaining:
        data.pop(TUTOR_CREDIT_REMAINING_KEY, None)
        data.pop(TUTOR_CREDIT_STARTED_KEY, None)
    data.pop(ACTIVE_SEGMENT_KEY, None)
    return used


def compute_active_seconds(
    stored_active_seconds: float,
    *,
    status: str,
    data: dict[str, Any],
    now_iso: str,
) -> float:
    stored = max(0.0, float(stored_active_seconds or 0.0))
    running = _running_credit(data, status=status, now_iso=now_iso)
    used = running[0] if running is not None else 0.0
    return round(stored + used, 1)


def interval_view(
    data: dict[str, Any],
    *,
    status: str,
    now_iso: str,
) -> tuple[str | None, float | None]:
    """Public timer fields: running start (if ticking) and remaining allowance."""
    if status != "active":
        return None, _preserved_remaining(data)
    running = _running_credit(data, status=status, now_iso=now_iso)
    if running is None:
        return None, _preserved_remaining(data)
    _, remaining_after = running
    if remaining_after <= 0:
        return None, 0.0
    start = data.get(TUTOR_CREDIT_STARTED_KEY)
    return (str(start) if start else None), round(remaining_after, 3)


def pause_credit(
    data: dict[str, Any],
    stored_active_seconds: float,
    *,
    now_iso: str,
    cap_seconds: float | None = None,
) -> float:
    used = _stop_running_credit(
        data,
        status="active",
        now_iso=now_iso,
        keep_remaining=True,
        cap_seconds=cap_seconds,
    )
    return round(max(0.0, stored_active_seconds) + used, 1)


def close_credit(
    data: dict[str, Any],
    stored_active_seconds: float,
    *,
    status: str,
    now_iso: str,
    cap_seconds: float | None = None,
) -> float:
    used = _stop_running_credit(
        data,
        status=status,
        now_iso=now_iso,
        keep_remaining=False,
        cap_seconds=cap_seconds,
    )
    return round(max(0.0, stored_active_seconds) + used, 1)


def resume_credit(data: dict[str, Any], *, now_iso: str) -> None:
    remaining = _preserved_remaining(data)
    data.pop(ACTIVE_SEGMENT_KEY, None)
    if remaining is not None and remaining > 0:
        data[TUTOR_CREDIT_REMAINING_KEY] = round(remaining, 6)
        data[TUTOR_CREDIT_STARTED_KEY] = now_iso
    else:
        data.pop(TUTOR_CREDIT_REMAINING_KEY, None)
        data.pop(TUTOR_CREDIT_STARTED_KEY, None)


def record_tutor_reply_visible(
    db_path: Path,
    session_id: str,
    *,
    at_iso: str | None = None,
) -> None:
    """Arm a bounded reading/response interval for a newly visible tutor turn."""
    now_iso = at_iso or utc_now_iso()

    def mutate(data: dict[str, Any], row: sqlite3.Row, _con: sqlite3.Connection) -> SessionMutation | None:
        status = str(row["status"])
        if status == "closed":
            return None
        cap = max_credited_interval_seconds(db_path)
        used = 0.0
        if status == "active" and data.get(TUTOR_CREDIT_STARTED_KEY):
            running = _running_credit(
                data, status=status, now_iso=now_iso, cap_seconds=cap
            )
            if running is not None:
                used = running[0]
        data.pop(TUTOR_CREDIT_STARTED_KEY, None)
        data.pop(ACTIVE_SEGMENT_KEY, None)
        if status == "paused":
            # Pausing preserves the unused allowance; never re-arm it at the full cap.
            if cap <= 0:
                data.pop(TUTOR_CREDIT_REMAINING_KEY, None)
        elif cap > 0:
            data[TUTOR_CREDIT_REMAINING_KEY] = cap
            data[TUTOR_CREDIT_STARTED_KEY] = now_iso
        else:
            data.pop(TUTOR_CREDIT_REMAINING_KEY, None)
        stored = round(max(0.0, float(row["active_seconds"] or 0.0)) + used, 1)
        return SessionMutation(columns={"active_seconds": stored})

    mutate_session_row(db_path, session_id, mutate, now_iso=now_iso)


def record_learner_action(
    db_path: Path,
    session_id: str,
    *,
    now_iso: str | None = None,
) -> None:
    """Stop crediting at a learner action and discard unused reading allowance."""
    resolved_now = now_iso or utc_now_iso()

    def mutate(data: dict[str, Any], row: sqlite3.Row, _con: sqlite3.Connection) -> SessionMutation:
        used = _stop_running_credit(
            data,
            status=str(row["status"]),
            now_iso=resolved_now,
            keep_remaining=False,
            cap_seconds=max_credited_interval_seconds(db_path),
        )
        stored = round(max(0.0, float(row["active_seconds"] or 0.0)) + used, 1)
        return SessionMutation(columns={"active_seconds": stored})

    mutate_session_row(db_path, session_id, mutate, now_iso=resolved_now)


def find_resumable_learn_session(
    con: sqlite3.Connection,
    subject_id: str,
    targets: list[str],
) -> sqlite3.Row | None:
    """Find an active/paused Learn session for the same Subject and targets."""
    wanted = _normalized_targets(targets)
    if not wanted:
        return None
    rows = con.execute(
        """
        SELECT * FROM sessions
        WHERE subject_id = ? AND mode = 'learn' AND status IN ('active', 'paused')
        ORDER BY updated_at DESC, started_at DESC, id DESC
        """,
        (subject_id,),
    ).fetchall()
    for row in rows:
        if _normalized_targets(load_json(row["targets_json"], [])) == wanted:
            return row
    return None


def session_has_turns(con: sqlite3.Connection, session_id: str) -> bool:
    row = con.execute(
        "SELECT 1 FROM session_turns WHERE session_id = ? LIMIT 1",
        (session_id,),
    ).fetchone()
    return row is not None
