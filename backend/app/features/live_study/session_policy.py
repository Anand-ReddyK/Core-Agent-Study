
"""Live study session reuse, Learn opening, and one bounded study clock.

Study time is credited from a visible tutor reply or assessment until the next
learner action, pause, end, or the policy interval cap. Pausing keeps the
unused part of that allowance; resuming starts a fresh clock at the resume time
so idle gaps are never backfilled.
"""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
import sqlite3
from typing import Any

from app.db import (
    ACTIVE_SEGMENT_KEY,
    connect_db,
    dump_json,
    load_json,
    parse_iso_utc,
)
from app.policy import DEFAULT_STUDY_TIME_POLICY


def utc_now_iso() -> str:
    from app.db import utc_now_iso as current_now_iso

    return current_now_iso()


TUTOR_CREDIT_STARTED_KEY = "tutor_credit_started_at"
TUTOR_CREDIT_REMAINING_KEY = "tutor_credit_remaining_seconds"


def max_credited_interval_seconds() -> float:
    return max(0.0, float(DEFAULT_STUDY_TIME_POLICY.get("max_credited_interval_seconds", 300)))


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
) -> tuple[float, float] | None:
    if status != "active":
        return None
    start_dt = parse_iso_utc(data.get(TUTOR_CREDIT_STARTED_KEY))
    now_dt = parse_iso_utc(now_iso)
    if start_dt is None or now_dt is None:
        return None
    remaining_before = _preserved_remaining(data)
    if remaining_before is None:
        remaining_before = max_credited_interval_seconds()
    elapsed = max(0.0, (now_dt - start_dt).total_seconds())
    used = min(elapsed, remaining_before)
    return used, max(0.0, remaining_before - used)


def _stop_running_credit(
    data: dict[str, Any],
    *,
    status: str,
    now_iso: str,
    keep_remaining: bool,
) -> float:
    """Flush the running interval into used seconds and update data in place."""
    running = _running_credit(data, status=status, now_iso=now_iso)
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


def pause_credit(data: dict[str, Any], stored_active_seconds: float, *, now_iso: str) -> float:
    used = _stop_running_credit(
        data,
        status="active",
        now_iso=now_iso,
        keep_remaining=True,
    )
    return round(max(0.0, stored_active_seconds) + used, 1)


def close_credit(data: dict[str, Any], stored_active_seconds: float, *, status: str, now_iso: str) -> float:
    used = _stop_running_credit(
        data,
        status=status,
        now_iso=now_iso,
        keep_remaining=False,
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
    with closing(connect_db(db_path)) as con:
        with con:
            row = con.execute(
                "SELECT status, active_seconds, data_json FROM sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
            if row is None:
                return
            status = str(row["status"])
            if status == "closed":
                return
            data = _row_data(row)
            used = 0.0
            if status == "active" and data.get(TUTOR_CREDIT_STARTED_KEY):
                running = _running_credit(data, status=status, now_iso=now_iso)
                if running is not None:
                    used = running[0]
            data.pop(TUTOR_CREDIT_STARTED_KEY, None)
            data.pop(ACTIVE_SEGMENT_KEY, None)
            cap = max_credited_interval_seconds()
            if cap > 0:
                data[TUTOR_CREDIT_REMAINING_KEY] = cap
                if status == "active":
                    data[TUTOR_CREDIT_STARTED_KEY] = now_iso
            else:
                data.pop(TUTOR_CREDIT_REMAINING_KEY, None)
            stored = round(max(0.0, float(row["active_seconds"] or 0.0)) + used, 1)
            con.execute(
                "UPDATE sessions SET active_seconds = ?, data_json = ? WHERE id = ?",
                (stored, dump_json(data), session_id),
            )


def record_learner_action(
    db_path: Path,
    session_id: str,
    *,
    now_iso: str | None = None,
) -> None:
    """Stop crediting at a learner action and discard unused reading allowance."""
    resolved_now = now_iso or utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            row = con.execute(
                "SELECT status, active_seconds, data_json FROM sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
            if row is None:
                return
            data = _row_data(row)
            used = _stop_running_credit(
                data,
                status=str(row["status"]),
                now_iso=resolved_now,
                keep_remaining=False,
            )
            stored = round(max(0.0, float(row["active_seconds"] or 0.0)) + used, 1)
            con.execute(
                "UPDATE sessions SET active_seconds = ?, data_json = ? WHERE id = ?",
                (stored, dump_json(data), session_id),
            )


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
