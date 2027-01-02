"""Deterministic per-Subject coach signals and singleton Recommendation Board store."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import sqlite3
from typing import Any
import uuid

from app.db import dump_json, load_json, parse_iso_utc, session_is_non_empty_sql, utc_now_iso
from app.domain.evidence import DEFAULT_TARGET_THRESHOLD, threshold_for_subtopic
from app.domain.knowledge_packs import is_pack_expired
from app.domain.mission import normalize_goal
from app.errors import ApiProblem
from app.policy import DEFAULT_STUDY_CADENCE

PRIORITY_URGENCIES = frozenset({"critical", "urgent", "high"})
LOW_URGENCIES = frozenset({"low", "relaxed", "hobby"})
VALID_ACTIONS = frozenset({"learn", "revise", "interview", "flashcards", "research"})
DEFAULT_CADENCE_DAYS = DEFAULT_STUDY_CADENCE["days_between_nudges"]
UPCOMING_DEADLINE_DAYS = 21
HOBBY_DEADLINE_OVERRIDE_DAYS = 14
MAX_PRIORITY_ITEMS = 6
MAX_NUDGE_ITEMS = 4


_parse_iso = parse_iso_utc


def _resolve_active_milestone(milestones: list[Any]) -> dict[str, Any] | None:
    valid = [m for m in milestones if isinstance(m, dict) and m.get("id")]
    if not valid:
        return None
    for milestone in valid:
        if milestone.get("is_default") is True:
            return milestone
    for milestone in valid:
        if not milestone.get("opt_in"):
            return milestone
    return valid[0]


_threshold_for_subtopic = threshold_for_subtopic


def _is_pack_active(
    row: sqlite3.Row | None,
    now_dt: datetime,
) -> bool:
    if row is None:
        return False
    if row["kp_status"] != "active" or row["rev_status"] != "active":
        return False
    active_rev = row["active_revision"]
    if active_rev is None or int(active_rev) < 1:
        return False
    return not is_pack_expired(row["valid_until"], today=now_dt.date())


def _days_between(later: datetime, earlier: datetime) -> int:
    delta = (later - earlier).total_seconds()
    return int(delta // 86400)


def _latest_activity_by_subject(con: sqlite3.Connection) -> dict[str, str]:
    latest: dict[str, str] = {}
    non_empty_session = session_is_non_empty_sql("sessions")
    for table, col in (
        ("sessions", "updated_at"),
        ("assessment_evidence", "timestamp"),
        ("flashcards", "last_reviewed_at"),
        ("notes", "updated_at"),
    ):
        where_clause = f"WHERE {non_empty_session}" if table == "sessions" else ""
        for row in con.execute(
            f"SELECT subject_id, MAX({col}) AS max_ts FROM {table} {where_clause} GROUP BY subject_id"
        ).fetchall():
            ts = row["max_ts"]
            if not ts:
                continue
            sid = str(row["subject_id"])
            prev = latest.get(sid)
            if prev is None:
                latest[sid] = str(ts)
            else:
                prev_dt = _parse_iso(prev)
                ts_dt = _parse_iso(str(ts))
                if (ts_dt > prev_dt) if (ts_dt and prev_dt) else (str(ts) > prev):
                    latest[sid] = str(ts)
    return latest


def compute_coach_signals(
    con: sqlite3.Connection,
    *,
    now_iso: str | None = None,
) -> dict[str, Any]:
    """Compute deterministic per-Subject urgency, cadence, review, and readiness signals."""
    resolved_now_iso = now_iso or utc_now_iso()
    now_dt = _parse_iso(resolved_now_iso) or datetime.now(timezone.utc)

    subjects = con.execute(
        "SELECT * FROM subjects ORDER BY order_index ASC, title ASC"
    ).fetchall()

    latest_activity = _latest_activity_by_subject(con)

    overdue_counts = {
        str(r["subject_id"]): int(r["cnt"])
        for r in con.execute(
            """
            SELECT subject_id, COUNT(*) AS cnt FROM flashcards
            WHERE archived = 0 AND (due_at IS NULL OR due_at <= ?)
            GROUP BY subject_id
            """,
            (resolved_now_iso,),
        ).fetchall()
    }

    subtopic_rows = con.execute(
        """
        SELECT
            s.id AS subtopic_id,
            s.subject_id,
            s.topic_id,
            s.title,
            s.tier,
            s.order_index,
            COALESCE(p.mastery, 0.0) AS mastery,
            COALESCE(p.assessments, 0) AS assessments,
            COALESCE(p.archived, 0) AS archived,
            kp.status AS kp_status,
            kp.active_revision AS active_revision,
            r.status AS rev_status,
            r.valid_until AS valid_until
        FROM subtopics s
        LEFT JOIN progress_subtopics p ON p.subtopic_id = s.id
        LEFT JOIN knowledge_packs kp ON kp.subtopic_id = s.id AND kp.subject_id = s.subject_id
        LEFT JOIN knowledge_pack_revisions r
            ON r.pack_id = kp.pack_id AND r.revision = kp.active_revision
        ORDER BY s.order_index ASC, s.title ASC
        """
    ).fetchall()

    subtopics_by_subject: dict[str, list[sqlite3.Row]] = defaultdict(list)
    active_subtopic_ids: set[str] = set()
    for row in subtopic_rows:
        if int(row["archived"]):
            continue
        sid = str(row["subject_id"])
        subtopics_by_subject[sid].append(row)
        active_subtopic_ids.add(str(row["subtopic_id"]))

    prereqs_by_subtopic: dict[str, list[str]] = defaultdict(list)
    dependents_by_prereq: dict[str, set[str]] = defaultdict(set)
    for row in con.execute(
        "SELECT subtopic_id, prerequisite_id FROM subtopic_prerequisites ORDER BY position ASC"
    ).fetchall():
        sub_id = str(row["subtopic_id"])
        pre_id = str(row["prerequisite_id"])
        prereqs_by_subtopic[sub_id].append(pre_id)
        if sub_id in active_subtopic_ids:
            dependents_by_prereq[pre_id].add(sub_id)

    subject_signals: list[dict[str, Any]] = []
    priority_candidates: list[dict[str, Any]] = []
    nudge_candidates: list[dict[str, Any]] = []

    for subj in subjects:
        sid = str(subj["id"])
        goal_raw = normalize_goal(load_json(subj["goal_json"], {}))
        cadence_raw = load_json(subj["cadence_json"], {})
        milestones_raw = load_json(subj["milestones_json"], [])

        goal = {
            "purpose": str(goal_raw.get("purpose") or goal_raw.get("why") or ""),
            "urgency": str(goal_raw.get("urgency") or "medium").strip().lower(),
            "target_depth": str(goal_raw.get("target_depth") or "practical"),
            "target_date": goal_raw.get("target_date") or None,
            "coaching_profile": str(goal_raw.get("coaching_profile") or ""),
        }
        cadence_days = max(1, int(cadence_raw.get("days_between_nudges") or DEFAULT_CADENCE_DAYS))
        cadence = {
            "frequency": str(cadence_raw.get("frequency") or DEFAULT_STUDY_CADENCE["frequency"]),
            "target_session_minutes": int(
                cadence_raw.get("target_session_minutes")
                or DEFAULT_STUDY_CADENCE["target_session_minutes"]
            ),
            "days_between_nudges": cadence_days,
            "preferred_days": list(
                cadence_raw.get("preferred_days") or DEFAULT_STUDY_CADENCE["preferred_days"]
            ),
        }

        deadline_dt = _parse_iso(goal["target_date"])
        days_to_deadline = _days_between(deadline_dt, now_dt) if deadline_dt is not None else None
        # Date-only deadlines like "2026-12-27" parse at 00:00Z; round to calendar day difference
        if goal["target_date"] and isinstance(goal["target_date"], str) and "T" not in goal["target_date"]:
            if deadline_dt is not None:
                days_to_deadline = (deadline_dt.date() - now_dt.date()).days

        last_activity_at = latest_activity.get(sid)
        last_activity_dt = _parse_iso(last_activity_at)
        days_since_last = (
            max(0, _days_between(now_dt, last_activity_dt))
            if last_activity_dt is not None
            else None
        )
        cadence_gap_days = (
            days_since_last - cadence_days if days_since_last is not None else cadence_days
        )

        active_milestone = _resolve_active_milestone(milestones_raw if isinstance(milestones_raw, list) else [])
        sub_rows = subtopics_by_subject.get(sid, [])
        thresholds: dict[str, float] = {}
        masteries: dict[str, float] = {}
        for srow in sub_rows:
            sub_id = str(srow["subtopic_id"])
            thresholds[sub_id] = _threshold_for_subtopic(active_milestone, sub_id, str(srow["tier"]))
            masteries[sub_id] = float(srow["mastery"])

        weak_subtopics: list[dict[str, Any]] = []
        unlocked_ready: list[dict[str, Any]] = []
        for srow in sub_rows:
            sub_id = str(srow["subtopic_id"])
            mastery = masteries[sub_id]
            threshold = thresholds[sub_id]
            assessments = int(srow["assessments"])
            has_active_pack = _is_pack_active(srow, now_dt)
            is_blocking = bool(dependents_by_prereq.get(sub_id))
            gap = round(threshold - mastery, 2)

            if mastery < threshold and (assessments > 0 or mastery > 0):
                weak_subtopics.append(
                    {
                        "subtopic_id": sub_id,
                        "topic_id": str(srow["topic_id"]),
                        "title": str(srow["title"]),
                        "tier": str(srow["tier"]),
                        "mastery": round(mastery, 2),
                        "threshold": round(threshold, 2),
                        "gap": gap,
                        "has_active_pack": has_active_pack,
                        "is_blocking": is_blocking,
                    }
                )

            if mastery < threshold:
                prereqs = prereqs_by_subtopic.get(sub_id, [])
                prereqs_met = all(
                    masteries.get(pid, 0.0) >= thresholds.get(pid, DEFAULT_TARGET_THRESHOLD)
                    for pid in prereqs
                    if pid in masteries
                )
                if prereqs_met:
                    unlocked_ready.append(
                        {
                            "subtopic_id": sub_id,
                            "topic_id": str(srow["topic_id"]),
                            "title": str(srow["title"]),
                            "tier": str(srow["tier"]),
                            "mastery": round(mastery, 2),
                            "threshold": round(threshold, 2),
                            "has_active_pack": has_active_pack,
                        }
                    )

        weak_subtopics.sort(key=lambda item: (not item["is_blocking"], -item["gap"], item["title"]))
        unlocked_ready.sort(key=lambda item: (not item["has_active_pack"], item["title"]))

        overdue = overdue_counts.get(sid, 0)
        has_blocking_weak = any(w["is_blocking"] for w in weak_subtopics)
        is_hobby_or_low = (
            goal["urgency"] in LOW_URGENCIES
            or goal["target_depth"].strip().lower() == "hobby"
        )

        if is_hobby_or_low:
            is_priority = days_to_deadline is not None and days_to_deadline <= HOBBY_DEADLINE_OVERRIDE_DAYS
        else:
            is_priority = (
                goal["urgency"] in PRIORITY_URGENCIES
                or (days_to_deadline is not None and days_to_deadline <= UPCOMING_DEADLINE_DAYS)
                or overdue > 0
                or has_blocking_weak
            )

        lane_hint = "priority" if is_priority else "nudge"

        urgency_weight = {"critical": 100, "urgent": 90, "high": 70, "medium": 30}.get(
            goal["urgency"], 10
        )
        deadline_weight = 0
        if days_to_deadline is not None:
            deadline_weight = max(0, 45 - max(0, days_to_deadline)) if days_to_deadline >= 0 else 50
        priority_score = (
            urgency_weight
            + deadline_weight
            + min(30, overdue * 4)
            + (20 if has_blocking_weak else 0)
            + min(15, len(weak_subtopics) * 5)
        )
        nudge_score = max(0, cadence_gap_days) * 10 + (5 if last_activity_at is None else 0) + min(10, overdue)

        entry: dict[str, Any] = {
            "subject_id": sid,
            "title": str(subj["title"]),
            "description": str(subj["description"] or ""),
            "goal": goal,
            "days_to_deadline": days_to_deadline,
            "cadence": cadence,
            "active_milestone": (
                {"id": str(active_milestone["id"]), "label": str(active_milestone.get("label") or active_milestone["id"])}
                if active_milestone
                else None
            ),
            "last_activity_at": last_activity_at,
            "days_since_last_activity": days_since_last,
            "cadence_gap_days": cadence_gap_days,
            "overdue_flashcards": overdue,
            "weak_subtopics": weak_subtopics,
            "unlocked_ready_subtopics": unlocked_ready,
            "lane_hint": lane_hint,
            "priority_score": priority_score,
            "nudge_score": nudge_score,
        }
        subject_signals.append(entry)
        if lane_hint == "priority":
            priority_candidates.append(entry)
        else:
            nudge_candidates.append(entry)

    priority_candidates.sort(key=lambda s: (-s["priority_score"], s["title"]))
    nudge_candidates.sort(key=lambda s: (-s["nudge_score"], s["title"]))

    return {
        "generated_at": resolved_now_iso,
        "subjects": subject_signals,
        "priority_candidates": priority_candidates,
        "nudge_candidates": nudge_candidates,
        "totals": {
            "subject_count": len(subject_signals),
            "priority_subject_count": len(priority_candidates),
            "nudge_subject_count": len(nudge_candidates),
            "total_overdue_flashcards": sum(s["overdue_flashcards"] for s in subject_signals),
        },
    }


def normalize_board_item(
    raw: dict[str, Any],
    *,
    subject_titles: dict[str, str] | None = None,
    fallback_urgency: str = "medium",
) -> dict[str, Any]:
    subject_id = str(raw.get("subject_id") or "").strip()
    if not subject_id:
        raise ValueError("Board item requires a non-empty 'subject_id'.")
    title = str(raw.get("title") or "").strip()
    if not title:
        raise ValueError("Board item requires a non-empty 'title'.")
    action = str(raw.get("action") or "learn").strip().lower()
    if action not in VALID_ACTIONS:
        action = "learn"
    subject_title = str(
        raw.get("subject_title")
        or (subject_titles or {}).get(subject_id)
        or subject_id
    ).strip()
    item: dict[str, Any] = {
        "id": str(raw.get("id") or f"rec-{uuid.uuid4().hex[:8]}").strip(),
        "subject_id": subject_id,
        "subject_title": subject_title,
        "action": action,
        "title": title,
        "reason": str(raw.get("reason") or "").strip(),
        "urgency": str(raw.get("urgency") or fallback_urgency).strip().lower(),
    }
    subtopic_id = raw.get("subtopic_id")
    if subtopic_id:
        item["subtopic_id"] = str(subtopic_id).strip()
    subtopic_title = raw.get("subtopic_title")
    if subtopic_title:
        item["subtopic_title"] = str(subtopic_title).strip()
    est = raw.get("estimated_minutes")
    if est is not None:
        item["estimated_minutes"] = max(5, min(240, int(est)))
    return item


def get_recommendation_board(con: sqlite3.Connection) -> dict[str, Any]:
    """Read the singleton active Recommendation Board (id = 1)."""
    row = con.execute(
        "SELECT id, priority_items_json, nudge_items_json, coach_note, updated_at, revision "
        "FROM recommendation_board WHERE id = 1"
    ).fetchone()
    if row is None:
        return {
            "id": 1,
            "revision": 0,
            "priority_items": [],
            "nudge_items": [],
            "coach_note": "",
            "updated_at": None,
        }
    return {
        "id": 1,
        "revision": int(row["revision"]),
        "priority_items": load_json(row["priority_items_json"], []),
        "nudge_items": load_json(row["nudge_items_json"], []),
        "coach_note": str(row["coach_note"] or ""),
        "updated_at": str(row["updated_at"]),
    }


def save_recommendation_board(
    con: sqlite3.Connection,
    *,
    priority_items: list[dict[str, Any]],
    nudge_items: list[dict[str, Any]],
    coach_note: str = "",
    updated_at: str | None = None,
    expected_revision: int | None = None,
    operation: tuple[str, str] | None = None,
    legacy_board: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Upsert the singleton in place. Receipted calls also return their committed revision."""
    with con:
        con.execute("BEGIN IMMEDIATE")
        current = get_recommendation_board(con)
        if operation is not None:
            receipt = con.execute(
                "SELECT request_digest, committed_revision FROM coach_board_receipts WHERE operation_id = ?",
                (operation[0],),
            ).fetchone()
            if receipt is not None:
                if receipt["request_digest"] != operation[1]:
                    raise ApiProblem(409, "BOARD_OPERATION_CONFLICT", "This board operation already saved different recommendations.")
                return {**current, "committed_revision": receipt["committed_revision"]}
        if expected_revision is not None and current["revision"] != expected_revision:
            raise ApiProblem(409, "STALE_BOARD", "The Recommendation Board changed; the newer board was kept.")
        if legacy_board is not None and (
            current["revision"] > 1
            or set(legacy_board) != set(current) - {"revision"}
            or any(current[key] != value for key, value in legacy_board.items())
        ):
            raise ApiProblem(409, "STALE_BOARD", "The legacy update cannot replace the current Recommendation Board.")
        saved = _write_recommendation_board(
            con, priority_items, nudge_items, coach_note, updated_at, current["revision"] + 1,
        )
        if operation is not None:
            con.execute(
                "INSERT INTO coach_board_receipts (operation_id, request_digest, committed_revision) VALUES (?, ?, ?)",
                (*operation, saved["revision"]),
            )
            saved["committed_revision"] = saved["revision"]
        return saved


def _write_recommendation_board(
    con: sqlite3.Connection,
    priority_items: list[dict[str, Any]],
    nudge_items: list[dict[str, Any]],
    coach_note: str,
    updated_at: str | None,
    revision: int,
) -> dict[str, Any]:
    subject_titles = {
        str(r["id"]): str(r["title"])
        for r in con.execute("SELECT id, title FROM subjects").fetchall()
    }
    norm_priority = [
        normalize_board_item(item, subject_titles=subject_titles, fallback_urgency="high")
        for item in priority_items
    ]
    norm_nudge = [
        normalize_board_item(item, subject_titles=subject_titles, fallback_urgency="low")
        for item in nudge_items
    ]
    ts = updated_at or utc_now_iso()
    note = str(coach_note or "").strip()

    con.execute(
        """
        INSERT INTO recommendation_board (id, priority_items_json, nudge_items_json, coach_note, updated_at, revision)
        VALUES (1, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            priority_items_json = excluded.priority_items_json,
            nudge_items_json = excluded.nudge_items_json,
            coach_note = excluded.coach_note,
            updated_at = excluded.updated_at,
            revision = excluded.revision
        """,
        (dump_json(norm_priority), dump_json(norm_nudge), note, ts, revision),
    )
    return {
        "id": 1,
        "revision": revision,
        "priority_items": norm_priority,
        "nudge_items": norm_nudge,
        "coach_note": note,
        "updated_at": ts,
    }


def _deadline_phrase(days: int | None) -> str:
    if days is None:
        return ""
    if days < 0:
        return f"deadline passed {abs(days)}d ago"
    if days == 0:
        return "deadline is today"
    return f"deadline in {days}d"


def build_fallback_board(
    signals: dict[str, Any],
    *,
    constraint_note: str = "",
) -> dict[str, Any]:
    """Deterministically build a two-lane Recommendation Board from computed signals."""
    priority_items: list[dict[str, Any]] = []
    nudge_items: list[dict[str, Any]] = []

    for sig in signals.get("priority_candidates", []):
        if len(priority_items) >= MAX_PRIORITY_ITEMS:
            break
        sid = sig["subject_id"]
        title = sig["title"]
        urgency = sig["goal"]["urgency"]
        dl_phrase = _deadline_phrase(sig["days_to_deadline"])
        est_mins = int(sig["cadence"]["target_session_minutes"])
        added_for_subject = 0

        weak = sig.get("weak_subtopics") or []
        if weak and len(priority_items) < MAX_PRIORITY_ITEMS:
            top = weak[0]
            action = "revise" if top["has_active_pack"] else "interview"
            reason_parts = [f"Mastery {top['mastery']:.1f}/{top['threshold']:.1f}"]
            if top["is_blocking"]:
                reason_parts.append("blocks downstream subtopics")
            if dl_phrase:
                reason_parts.append(dl_phrase)
            priority_items.append(
                {
                    "id": f"pri-{sid}-{top['subtopic_id']}",
                    "subject_id": sid,
                    "subject_title": title,
                    "subtopic_id": top["subtopic_id"],
                    "subtopic_title": top["title"],
                    "action": action,
                    "title": f"Strengthen {top['title']}",
                    "reason": " · ".join(reason_parts),
                    "urgency": urgency,
                    "estimated_minutes": est_mins,
                }
            )
            added_for_subject += 1

        overdue = int(sig.get("overdue_flashcards") or 0)
        if overdue > 0 and len(priority_items) < MAX_PRIORITY_ITEMS and added_for_subject < 2:
            reason_parts = [f"{overdue} overdue review card{'s' if overdue != 1 else ''}"]
            if dl_phrase:
                reason_parts.append(dl_phrase)
            priority_items.append(
                {
                    "id": f"pri-{sid}-cards",
                    "subject_id": sid,
                    "subject_title": title,
                    "action": "flashcards",
                    "title": f"Clear {overdue} due {title} card{'s' if overdue != 1 else ''}",
                    "reason": " · ".join(reason_parts),
                    "urgency": urgency,
                    "estimated_minutes": max(10, min(25, overdue * 3)),
                }
            )
            added_for_subject += 1

        if added_for_subject == 0 and len(priority_items) < MAX_PRIORITY_ITEMS:
            unlocked = sig.get("unlocked_ready_subtopics") or []
            if unlocked:
                nxt = unlocked[0]
                action = "learn" if nxt["has_active_pack"] else "research"
                verb = "Learn" if action == "learn" else "Prepare pack for"
                reason_parts = ["Prerequisites met"]
                if dl_phrase:
                    reason_parts.append(dl_phrase)
                priority_items.append(
                    {
                        "id": f"pri-{sid}-{nxt['subtopic_id']}",
                        "subject_id": sid,
                        "subject_title": title,
                        "subtopic_id": nxt["subtopic_id"],
                        "subtopic_title": nxt["title"],
                        "action": action,
                        "title": f"{verb} {nxt['title']}",
                        "reason": " · ".join(reason_parts),
                        "urgency": urgency,
                        "estimated_minutes": est_mins,
                    }
                )

    for sig in signals.get("nudge_candidates", []):
        if len(nudge_items) >= MAX_NUDGE_ITEMS:
            break
        days_since = sig["days_since_last_activity"]
        gap = int(sig["cadence_gap_days"])
        overdue = int(sig.get("overdue_flashcards") or 0)
        if days_since is not None and gap < 0 and overdue == 0:
            continue
        sid = sig["subject_id"]
        title = sig["title"]
        est_mins = min(20, int(sig["cadence"]["target_session_minutes"]))
        if days_since is None:
            reason = "Not started yet — no pressure, pick it up when you have a calm window."
        else:
            reason = f"Been {days_since}d since your last session (cadence: every {sig['cadence']['days_between_nudges']}d)."
        if overdue > 0:
            reason += f" {overdue} card{'s' if overdue != 1 else ''} waiting whenever you want a light session."
        unlocked = sig.get("unlocked_ready_subtopics") or []
        weak = sig.get("weak_subtopics") or []
        target = weak[0] if weak else (unlocked[0] if unlocked else None)
        item: dict[str, Any] = {
            "id": f"nud-{sid}",
            "subject_id": sid,
            "subject_title": title,
            "action": "revise" if weak else ("flashcards" if overdue > 0 and not target else ("learn" if target and target["has_active_pack"] else "research")),
            "title": f"Light check-in: {title}" if not target else f"Gentle revisit: {target['title']}",
            "reason": reason,
            "urgency": sig["goal"]["urgency"],
            "estimated_minutes": est_mins,
        }
        if target:
            item["subtopic_id"] = target["subtopic_id"]
            item["subtopic_title"] = target["title"]
        nudge_items.append(item)

    if constraint_note.strip():
        coach_note = constraint_note.strip()
    elif priority_items and nudge_items:
        coach_note = "Focus on Priority / Must-Do items first. Gentle nudges are parked separately so hobbies never crowd out deadlines."
    elif priority_items:
        coach_note = "Urgent goals are lined up in Priority / Must-Do."
    elif nudge_items:
        coach_note = "No urgent deadlines right now — feel free to pick up a gentle nudge."
    else:
        coach_note = "Everything looks caught up! Add a Subject or ask the coach to plan your next block."

    return {
        "priority_items": priority_items,
        "nudge_items": nudge_items,
        "coach_note": coach_note,
    }
