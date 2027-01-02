"""Persistence and reads for the durable study session timeline."""

from __future__ import annotations

from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Any
import uuid

from app.db import connect_db, dump_json, load_json, utc_now_iso
from app.domain.evidence import record_assessment_evidence, revise_assessment_score
from app.errors import ApiProblem

VISUALIZE_SUFFIX = ":visualize"


def _resolve_session(
    con: sqlite3.Connection,
    raw_session_id: str | None,
    subject_id: str | None = None,
) -> sqlite3.Row | None:
    session_id = str(raw_session_id or "").strip()
    if not session_id:
        return None
    candidates = [session_id]
    if session_id.endswith(VISUALIZE_SUFFIX):
        candidates.append(session_id[: -len(VISUALIZE_SUFFIX)])
    for candidate in candidates:
        row = con.execute(
            "SELECT id, subject_id FROM sessions WHERE id = ?",
            (candidate,),
        ).fetchone()
        if row is None:
            continue
        if subject_id and str(row["subject_id"]) != subject_id:
            continue
        return row
    return None


def _valid_subtopic_id(
    con: sqlite3.Connection,
    subject_id: str,
    subtopic_id: str | None,
) -> str | None:
    clean = str(subtopic_id or "").strip()
    if not clean:
        return None
    row = con.execute(
        "SELECT id FROM subtopics WHERE id = ? AND subject_id = ?",
        (clean, subject_id),
    ).fetchone()
    return str(row["id"]) if row is not None else None


def _event_digest(session_id: str, kind: str, payload: Any) -> str:
    raw = json.dumps(
        {"session_id": session_id, "kind": kind, "payload": payload},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _next_position(con: sqlite3.Connection, session_id: str) -> int:
    row = con.execute(
        "SELECT COALESCE(MAX(position), -1) + 1 AS next_pos FROM session_events WHERE session_id = ?",
        (session_id,),
    ).fetchone()
    return int(row["next_pos"]) if row is not None else 0


def _row_to_event(row: sqlite3.Row) -> dict[str, Any]:
    payload = load_json(row["payload_json"], {})
    if not isinstance(payload, dict):
        payload = {}
    return {
        "id": str(row["id"]),
        "session_id": str(row["session_id"]),
        "subject_id": str(row["subject_id"]),
        "position": int(row["position"]),
        "kind": str(row["kind"]),
        "status": str(row["status"] or ""),
        "subtopic_id": str(row["subtopic_id"]) if row["subtopic_id"] is not None else None,
        "subtopic_title": str(row["subtopic_title"] or ""),
        "artifact_id": str(row["artifact_id"]) if row["artifact_id"] is not None else None,
        "title": str(row["title"] or ""),
        "proposed_score": (
            float(row["proposed_score"]) if row["proposed_score"] is not None else None
        ),
        "recorded_score": (
            float(row["recorded_score"]) if row["recorded_score"] is not None else None
        ),
        "mastery": float(row["mastery"]) if row["mastery"] is not None else None,
        "rationale": str(row["rationale"] or ""),
        "payload": payload,
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
    }


def list_session_timeline(db_path: Path, session_id: str) -> list[dict[str, Any]] | None:
    """Return ordered timeline events for a session, or None when the session does not exist."""
    with closing(connect_db(db_path)) as con:
        session = _resolve_session(con, session_id)
        if session is None:
            return None
        rows = con.execute(
            """
            SELECT * FROM session_events
            WHERE session_id = ?
            ORDER BY position ASC, created_at ASC, id ASC
            """,
            (str(session["id"]),),
        ).fetchall()
        return [_row_to_event(row) for row in rows]


def save_formal_assessment(
    db_path: Path, *, session_id: str, subject_id: str, subtopic_id: str,
    task: dict[str, Any], rationale: str, evaluation: dict[str, Any],
) -> dict[str, Any]:
    """The formal answer ID identifies both the timeline entry and operation receipt."""
    event_id = formal_assessment_event_id(session_id, task["id"])
    with closing(connect_db(db_path)) as con, con:
        con.execute("BEGIN IMMEDIATE")
        existing = con.execute("SELECT * FROM session_events WHERE id = ?", (event_id,)).fetchone()
        if existing is not None:
            event = _row_to_event(existing)
            if event["payload"]["evaluation"] != {**evaluation, "rationale": rationale}:
                raise ApiProblem(409, "ASSESSMENT_ALREADY_RECORDED", "This answer already has an assessment.")
            return event["payload"].get("receipt", event)
        session = con.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        subtopic = con.execute(
            "SELECT title FROM subtopics WHERE id = ? AND subject_id = ?",
            (subtopic_id, subject_id),
        ).fetchone()
        if session is None or session["subject_id"] != subject_id or subtopic is None:
            raise ApiProblem(409, "OUT_OF_SCOPE", "The assessment must use the active Subject and task target.")
        if session["status"] == "closed":
            raise ApiProblem(409, "SESSION_CLOSED", "The study session is closed.")
        selection = load_json(session["data_json"], {})
        if selection.get("assessment_contract") != 2 or subtopic_id not in load_json(session["targets_json"], []):
            raise ApiProblem(409, "OUT_OF_SCOPE", "The assessment must use the active session and target.")
        result = record_assessment_evidence(
            con, subject_id=subject_id, subtopic_id=subtopic_id, session_id=session_id,
            in_transaction=True, **evaluation,
        )
        now = utc_now_iso()
        payload = {
            "revision": 1, "task": task, "recorded": result["evidence"],
            "original": {**result["evidence"], "rationale": rationale}, "progress": result["progress"],
            "evaluation": {**evaluation, "rationale": rationale}, "challenges": [],
        }
        row = con.execute(
            """INSERT INTO session_events (
                id, session_id, subject_id, position, kind, status, subtopic_id, subtopic_title,
                recorded_score, mastery, rationale, payload_json, dedupe_key, created_at, updated_at
            ) VALUES (?, ?, ?, ?, 'assessment', 'recorded', ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING *""",
            (event_id, session_id, subject_id, _next_position(con, session_id), subtopic_id, subtopic["title"],
             evaluation["score"], result["progress"]["mastery"], rationale, dump_json(payload), event_id, now, now),
        ).fetchone()
        return _row_to_event(row)


def formal_assessment_event_id(session_id: str, task_id: str) -> str:
    return f"assessment-{_event_digest(session_id, 'formal', task_id)}"


def list_formal_assessments(con: sqlite3.Connection, session_id: str) -> list[dict[str, Any]]:
    return [_row_to_event(row) for row in con.execute(
        """SELECT * FROM session_events WHERE session_id = ? AND kind = 'assessment'
           AND status IN ('recorded', 'adjudicated') ORDER BY position""",
        (session_id,),
    )]


def get_formal_assessment(con: sqlite3.Connection, session_id: str, event_id: str) -> dict[str, Any]:
    row = con.execute(
        "SELECT * FROM session_events WHERE session_id = ? AND id = ? AND status IN ('recorded', 'adjudicated') AND kind = 'assessment'",
        (session_id, event_id),
    ).fetchone()
    if row is None:
        raise ApiProblem(404, "ASSESSMENT_NOT_FOUND", "This recorded assessment was not found.")
    return _row_to_event(row)


def check_assessment_revision(event: dict[str, Any], revision: int, reason: str) -> bool:
    """Return True for an already completed request, or require the displayed revision."""
    payload = event["payload"]
    if any(item["revision"] == revision and item["reason"] == reason for item in payload["challenges"]):
        return True
    if payload["revision"] != revision:
        raise ApiProblem(409, "STALE_ASSESSMENT", "Reload this assessment before challenging it again.")
    return False


def adjudicate_formal_assessment(
    db_path: Path, *, session_id: str, event_id: str, revision: int, reason: str, score: float, rationale: str,
) -> dict[str, Any]:
    with closing(connect_db(db_path)) as con, con:
        con.execute("BEGIN IMMEDIATE")
        event = get_formal_assessment(con, session_id, event_id)
        if check_assessment_revision(event, revision, reason):
            return event
        if event["subtopic_id"] is None:
            raise ApiProblem(409, "ASSESSMENT_TARGET_REMOVED", "The assessment target is no longer available.")
        payload = event["payload"]
        result = revise_assessment_score(con, evidence=payload["original"], score=score)
        # Keep the original receipt intact if its graph node replays after this correction.
        payload.setdefault("receipt", {**event, "payload": {**payload, "challenges": []}})
        payload["challenges"].append({
            "revision": revision, "reason": reason, "score": score, "rationale": rationale,
            "adjudicated_at": utc_now_iso(),
        })
        payload.update(revision=revision + 1, recorded=result["evidence"], progress=result["progress"])
        row = con.execute(
            """UPDATE session_events SET status = 'adjudicated', recorded_score = ?, mastery = ?,
                rationale = ?, payload_json = ?, updated_at = ? WHERE id = ? RETURNING *""",
            (score, result["progress"]["mastery"], rationale, dump_json(payload), utc_now_iso(), event_id),
        ).fetchone()
        return _row_to_event(row)


def propose_assessment_event(
    db_path: Path,
    *,
    session_id: str | None,
    subject_id: str,
    subtopic_id: str,
    subtopic_title: str,
    proposed: dict[str, Any],
) -> str | None:
    """Persist a pending assessment event; idempotent across interrupt resume replay."""
    with closing(connect_db(db_path)) as con:
        session = _resolve_session(con, session_id, subject_id=subject_id)
        if session is None:
            return None
        resolved_session_id = str(session["id"])
        resolved_subject_id = str(session["subject_id"])
        digest = _event_digest(
            resolved_session_id,
            "assessment",
            {
                "subtopic_id": subtopic_id,
                "proposed": proposed,
            },
        )
        prefix = f"assessment:{digest}:"
        now = utc_now_iso()
        clean_subtopic = _valid_subtopic_id(con, resolved_subject_id, subtopic_id)
        clean_proposed = {
            key: proposed.get(key)
            for key in (
                "score",
                "context",
                "kind",
                "independence",
                "unseen_scenario",
                "follow_up",
                "hints",
                "concept",
                "answer_summary",
                "rationale",
            )
        }
        clean_proposed["score"] = float(proposed.get("score", 0) or 0)
        clean_proposed["hints"] = int(proposed.get("hints", 0) or 0)
        clean_proposed["unseen_scenario"] = bool(proposed.get("unseen_scenario", True))
        payload = {
            "subtopic_id": clean_subtopic,
            "subtopic_title": subtopic_title,
            "proposed": clean_proposed,
            "recorded": None,
            "decision": None,
        }
        try:
            con.execute("BEGIN IMMEDIATE")
            rows = con.execute(
                """
                SELECT * FROM session_events
                WHERE session_id = ? AND dedupe_key LIKE ?
                ORDER BY position ASC
                """,
                (resolved_session_id, f"{prefix}%"),
            ).fetchall()
            pending = next((r for r in rows if str(r["status"]) == "pending"), None)
            if pending is not None:
                con.execute(
                    """
                    UPDATE session_events
                    SET subtopic_id = ?, subtopic_title = ?, proposed_score = ?,
                        rationale = ?, payload_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        clean_subtopic,
                        subtopic_title,
                        clean_proposed["score"],
                        str(clean_proposed.get("rationale") or ""),
                        dump_json(payload),
                        now,
                        str(pending["id"]),
                    ),
                )
                event_id = str(pending["id"])
            else:
                next_n = len(rows) + 1
                dedupe_key = f"{prefix}{next_n}"
                while con.execute(
                    "SELECT 1 FROM session_events WHERE session_id = ? AND dedupe_key = ?",
                    (resolved_session_id, dedupe_key),
                ).fetchone() is not None:
                    next_n += 1
                    dedupe_key = f"{prefix}{next_n}"
                event_id = f"evt-{uuid.uuid4().hex[:12]}"
                con.execute(
                    """
                    INSERT INTO session_events (
                        id, session_id, subject_id, position, kind, status,
                        subtopic_id, subtopic_title, artifact_id, title,
                        proposed_score, recorded_score, mastery, rationale,
                        payload_json, dedupe_key, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, 'assessment', 'pending', ?, ?, NULL, ?, ?, NULL, NULL, ?, ?, ?, ?, ?)
                    """,
                    (
                        event_id,
                        resolved_session_id,
                        resolved_subject_id,
                        _next_position(con, resolved_session_id),
                        clean_subtopic,
                        subtopic_title,
                        f"Assessment: {subtopic_title or subtopic_id}",
                        clean_proposed["score"],
                        str(clean_proposed.get("rationale") or ""),
                        dump_json(payload),
                        dedupe_key,
                        now,
                        now,
                    ),
                )
            con.commit()
        except Exception:
            if con.in_transaction:
                con.rollback()
            raise
        return event_id


_ASSESSMENT_COMPARE_KEYS = (
    "score",
    "context",
    "kind",
    "independence",
    "unseen_scenario",
    "follow_up",
    "hints",
    "concept",
    "answer_summary",
)


def _normalize_assessment_value(key: str, value: Any) -> Any:
    if key == "score":
        return round(float(value or 0), 6)
    if key == "hints":
        return int(value or 0)
    if key == "unseen_scenario":
        return bool(value) if value is not None else None
    return str(value or "").strip()


def _assessment_matches(proposed: dict[str, Any], recorded: dict[str, Any]) -> bool:
    for key in _ASSESSMENT_COMPARE_KEYS:
        if _normalize_assessment_value(key, proposed.get(key)) != _normalize_assessment_value(
            key, recorded.get(key)
        ):
            return False
    return True


def resolve_assessment_event(
    db_path: Path,
    event_id: str | None,
    *,
    decision: Any,
    recorded: dict[str, Any] | None = None,
    mastery: float | None = None,
    progress: dict[str, Any] | None = None,
) -> None:
    """Resolve a pending assessment event to approved, adjusted, or skipped."""
    if not event_id:
        return
    with closing(connect_db(db_path)) as con:
        row = con.execute("SELECT * FROM session_events WHERE id = ?", (event_id,)).fetchone()
        if row is None:
            return
        payload = load_json(row["payload_json"], {})
        if not isinstance(payload, dict):
            payload = {}
        proposed = payload.get("proposed") if isinstance(payload.get("proposed"), dict) else {}
        now = utc_now_iso()
        if recorded is None:
            status = "skipped"
            recorded_score = None
            payload["recorded"] = None
            payload["decision"] = decision if isinstance(decision, dict) else {"action": "skip"}
        else:
            status = "approved" if _assessment_matches(proposed, recorded) else "adjusted"
            recorded_score = float(recorded.get("score", 0) or 0)
            payload["recorded"] = recorded
            payload["decision"] = decision if isinstance(decision, dict) else {"action": "confirm"}
            if mastery is not None:
                payload["mastery"] = float(mastery)
            if progress is not None:
                payload["progress"] = progress
        with con:
            con.execute(
                """
                UPDATE session_events
                SET status = ?, recorded_score = ?, mastery = ?, payload_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    status,
                    recorded_score,
                    float(mastery) if mastery is not None else None,
                    dump_json(payload),
                    now,
                    event_id,
                ),
            )


def record_visual_artifact_event(
    db_path: Path,
    *,
    session_id: str | None,
    subject_id: str | None,
    artifact: dict[str, Any],
    action: str,
) -> str | None:
    """Persist or refresh the timeline reference to a generated/referenced Visual Artifact."""
    with closing(connect_db(db_path)) as con:
        try:
            con.execute("BEGIN IMMEDIATE")
            session = _resolve_session(con, session_id, subject_id=subject_id or None)
            if session is None:
                con.rollback()
                return None
            resolved_session_id = str(session["id"])
            resolved_subject_id = str(session["subject_id"])
            artifact_id = str(artifact.get("artifact_id") or "").strip()
            if not artifact_id or str(artifact.get("subject_id") or resolved_subject_id) != resolved_subject_id:
                con.rollback()
                return None
            subtopic_id = _valid_subtopic_id(
                con,
                resolved_subject_id,
                artifact.get("subtopic_id"),
            )
            title = str(artifact.get("title") or "Visual Artifact")
            payload = {
                "artifact_id": artifact_id,
                "title": title,
                "description": str(artifact.get("description") or ""),
                "subtopic_id": subtopic_id,
                "action": action,
                "updated_at": str(artifact.get("updated_at") or ""),
            }
            dedupe_key = f"visual_artifact:{artifact_id}"
            now = utc_now_iso()
            existing = con.execute(
                "SELECT * FROM session_events WHERE session_id = ? AND dedupe_key = ?",
                (resolved_session_id, dedupe_key),
            ).fetchone()
            if existing is not None:
                con.execute(
                    """
                    UPDATE session_events
                    SET status = ?, subtopic_id = ?, artifact_id = ?, title = ?,
                        payload_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        action,
                        subtopic_id,
                        artifact_id,
                        title,
                        dump_json(payload),
                        now,
                        str(existing["id"]),
                    ),
                )
                con.commit()
                return str(existing["id"])
            event_id = f"evt-{uuid.uuid4().hex[:12]}"
            con.execute(
                """
                INSERT INTO session_events (
                    id, session_id, subject_id, position, kind, status,
                    subtopic_id, subtopic_title, artifact_id, title,
                    proposed_score, recorded_score, mastery, rationale,
                    payload_json, dedupe_key, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 'visual_artifact', ?, ?, '', ?, ?, NULL, NULL, NULL, '', ?, ?, ?, ?)
                """,
                (
                    event_id,
                    resolved_session_id,
                    resolved_subject_id,
                    _next_position(con, resolved_session_id),
                    action,
                    subtopic_id,
                    artifact_id,
                    title,
                    dump_json(payload),
                    dedupe_key,
                    now,
                    now,
                ),
            )
            con.commit()
            return event_id
        except Exception:
            if con.in_transaction:
                con.rollback()
            raise


def record_lesson_page_event(
    db_path: Path,
    *,
    session_id: str | None,
    subject_id: str | None,
    page: dict[str, Any],
) -> str | None:
    """Persist a Lesson Page link event only for an actually generated saved page."""
    with closing(connect_db(db_path)) as con:
        try:
            con.execute("BEGIN IMMEDIATE")
            session = _resolve_session(con, session_id, subject_id=subject_id or None)
            if session is None:
                con.rollback()
                return None
            resolved_session_id = str(session["id"])
            resolved_subject_id = str(session["subject_id"])
            subtopic_id = _valid_subtopic_id(con, resolved_subject_id, page.get("subtopic_id"))
            if subtopic_id is None:
                con.rollback()
                return None
            existing_page = con.execute(
                "SELECT 1 FROM lesson_pages WHERE subtopic_id = ? AND subject_id = ?",
                (subtopic_id, resolved_subject_id),
            ).fetchone()
            if existing_page is None:
                con.rollback()
                return None
            subtopic_title = str(page.get("subtopic_title") or subtopic_id)
            artifact_ids = [
                str(item)
                for item in (page.get("embedded_artifact_ids") or [])
                if isinstance(item, str)
            ]
            anchor_ids = [
                str(item) for item in (page.get("anchor_ids") or []) if isinstance(item, str)
            ]
            payload = {
                "has_lesson_page": True,
                "lesson_page_subtopic_id": subtopic_id,
                "subtopic_id": subtopic_id,
                "subtopic_title": subtopic_title,
                "generated_reason": str(page.get("generated_reason") or ""),
                "embedded_artifact_ids": artifact_ids,
                "anchor_ids": anchor_ids,
                "page_updated_at": str(page.get("updated_at") or ""),
            }
            dedupe_key = f"lesson_page:{subtopic_id}"
            now = utc_now_iso()
            existing = con.execute(
                "SELECT * FROM session_events WHERE session_id = ? AND dedupe_key = ?",
                (resolved_session_id, dedupe_key),
            ).fetchone()
            if existing is not None:
                con.execute(
                    """
                    UPDATE session_events
                    SET status = 'generated', subtopic_id = ?, subtopic_title = ?,
                        title = ?, payload_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        subtopic_id,
                        subtopic_title,
                        subtopic_title,
                        dump_json(payload),
                        now,
                        str(existing["id"]),
                    ),
                )
                con.commit()
                return str(existing["id"])
            event_id = f"evt-{uuid.uuid4().hex[:12]}"
            con.execute(
                """
                INSERT INTO session_events (
                    id, session_id, subject_id, position, kind, status,
                    subtopic_id, subtopic_title, artifact_id, title,
                    proposed_score, recorded_score, mastery, rationale,
                    payload_json, dedupe_key, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 'lesson_page', 'generated', ?, ?, NULL, ?, NULL, NULL, NULL, '', ?, ?, ?, ?)
                """,
                (
                    event_id,
                    resolved_session_id,
                    resolved_subject_id,
                    _next_position(con, resolved_session_id),
                    subtopic_id,
                    subtopic_title,
                    subtopic_title,
                    dump_json(payload),
                    dedupe_key,
                    now,
                    now,
                ),
            )
            con.commit()
            return event_id
        except Exception:
            if con.in_transaction:
                con.rollback()
            raise
