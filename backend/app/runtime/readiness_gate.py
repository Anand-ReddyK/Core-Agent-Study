"""Session-open/resume Learn readiness gate caching and neutral wording (#96).

The hard readiness check runs once when a Learn session is opened or resumed,
persists its result in session metadata, and is reused for every turn and tool
loop in that open cycle. Blocked failures keep internal diagnostics while the
learner-facing stage label and reply use plain source-material wording.
"""

from __future__ import annotations

from contextlib import closing
import sqlite3
from pathlib import Path
from typing import Any, Sequence

from app.db import connect_db, utc_now_iso
from app.domain import knowledge_packs
from app.errors import ApiProblem
from app.features.live_study.session_policy import (
    SessionMutation,
    load_session_data,
    mutate_session_row,
    update_session_record,
)

READINESS_GATE_KEY = "readiness_gate"
READINESS_GATE_VERSION = 1
PACK_GATE_STAGE = "pack_gate"
PACK_GATE_LABEL = "Checking source material"


def normalize_target_ids(targets: Sequence[Any] | None) -> list[str]:
    seen: set[str] = set()
    normalized: list[str] = []
    for item in targets or ():
        value = str(item).strip()
        if value and value not in seen:
            seen.add(value)
            normalized.append(value)
    return normalized


def evaluate_learn_gate(
    con: sqlite3.Connection,
    subject_id: str,
    target_ids: Sequence[Any] | None,
) -> dict[str, Any]:
    """Run the one hard readiness check through the public readiness domain seam."""
    targets = normalize_target_ids(target_ids)
    if not targets:
        return {
            "ready": False,
            "code": "pack_missing",
            "reason": "no_target_subtopic",
            "subject_id": subject_id,
            "subtopic_id": None,
            "topic_id": None,
            "topic_title": None,
            "missing_subtopics": [],
            "sibling_unpacked": [],
        }
    try:
        return knowledge_packs.check_learn_readiness(con, subject_id, targets)
    except ApiProblem as exc:
        if exc.code == "INVALID_TARGET":
            raise
        return {
            "ready": False,
            "code": "pack_missing",
            "reason": exc.code,
            "subject_id": subject_id,
            "subtopic_id": targets[0],
            "topic_id": None,
            "topic_title": None,
            "missing_subtopics": [{"id": targets[0], "title": targets[0]}],
            "sibling_unpacked": [],
        }


def build_gate_record(
    *,
    readiness: dict[str, Any],
    mode: str,
    subject_id: str,
    target_ids: Sequence[Any] | None,
    success_emitted: bool = False,
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "version": READINESS_GATE_VERSION,
        "mode": mode,
        "subject_id": subject_id,
        "target_subtopic_ids": normalize_target_ids(target_ids),
        "ready": bool(readiness.get("ready")),
        "readiness": dict(readiness),
        "checked_at": utc_now_iso(),
        "success_emitted": bool(success_emitted),
    }
    if success_emitted:
        record["success_emitted_at"] = record["checked_at"]
    return record


def gate_record_from_data(data: Any) -> dict[str, Any] | None:
    if not isinstance(data, dict):
        return None
    record = data.get(READINESS_GATE_KEY)
    if not isinstance(record, dict):
        return None
    readiness = record.get("readiness")
    if not isinstance(readiness, dict):
        return None
    return record


def gate_matches(
    record: dict[str, Any] | None,
    *,
    mode: str,
    subject_id: str,
    target_ids: Sequence[Any] | None,
) -> bool:
    if not isinstance(record, dict):
        return False
    if str(record.get("mode") or "") != mode:
        return False
    if str(record.get("subject_id") or "") != subject_id:
        return False
    return normalize_target_ids(record.get("target_subtopic_ids")) == normalize_target_ids(
        target_ids
    )


def _load_gate_record(db_path: Path, session_id: str) -> dict[str, Any] | None:
    data = load_session_data(db_path, session_id)
    if data is None:
        return None
    return gate_record_from_data(data)


def persist_gate_record(db_path: Path, session_id: str, record: dict[str, Any]) -> None:
    update_session_record(
        db_path,
        session_id,
        READINESS_GATE_KEY,
        lambda _existing: record,
    )


def _evaluate_gate_record(
    db_path: Path,
    *,
    mode: str,
    subject_id: str,
    target_ids: Sequence[Any] | None,
) -> dict[str, Any]:
    with closing(connect_db(db_path)) as con:
        readiness = evaluate_learn_gate(con, subject_id, target_ids)
    return build_gate_record(
        readiness=readiness,
        mode=mode,
        subject_id=subject_id,
        target_ids=target_ids,
        success_emitted=False,
    )


def build_gate_data_for_new_session(
    *,
    readiness: dict[str, Any],
    mode: str,
    subject_id: str,
    target_ids: Sequence[Any] | None,
) -> dict[str, Any]:
    return {
        READINESS_GATE_KEY: build_gate_record(
            readiness=readiness,
            mode=mode,
            subject_id=subject_id,
            target_ids=target_ids,
            success_emitted=False,
        )
    }


def load_or_evaluate_gate(
    db_path: Path,
    session_id: str,
    *,
    mode: str,
    subject_id: str,
    target_ids: Sequence[Any] | None,
) -> dict[str, Any]:
    """Return the cached gate result, evaluating and persisting once if absent/stale."""
    cached = _load_gate_record(db_path, session_id)
    if gate_matches(
        cached,
        mode=mode,
        subject_id=subject_id,
        target_ids=target_ids,
    ):
        assert cached is not None
        return cached

    record = _evaluate_gate_record(
        db_path,
        mode=mode,
        subject_id=subject_id,
        target_ids=target_ids,
    )
    # Only persist a genuinely missing open-cycle record. A mismatched cached
    # record (for example a transient per-turn target override) must not
    # overwrite the session-open gate result.
    if session_id and cached is None:
        persist_gate_record(db_path, session_id, record)
    return record


def recheck_gate_for_open_cycle(
    db_path: Path,
    session_id: str,
    *,
    mode: str,
    subject_id: str,
    target_ids: Sequence[Any] | None,
) -> dict[str, Any]:
    """Force one fresh check for a new open/resume cycle and persist it."""
    record = _evaluate_gate_record(
        db_path,
        mode=mode,
        subject_id=subject_id,
        target_ids=target_ids,
    )
    persist_gate_record(db_path, session_id, record)
    return record


def claim_gate_success_emission(
    db_path: Path,
    session_id: str,
    *,
    mode: str,
    subject_id: str,
    target_ids: Sequence[Any] | None,
) -> bool:
    """Atomically mark the cached ready gate as visibly announced for this open cycle."""
    if not session_id:
        return False

    def mutate(data: dict[str, Any], _row: Any, _con: Any) -> SessionMutation | None:
        record = gate_record_from_data(data)
        if not gate_matches(
            record,
            mode=mode,
            subject_id=subject_id,
            target_ids=target_ids,
        ):
            return None
        assert record is not None
        if not record.get("ready") or record.get("success_emitted") is True:
            return None
        now_iso = utc_now_iso()
        data[READINESS_GATE_KEY] = {
            **record,
            "success_emitted": True,
            "success_emitted_at": now_iso,
        }
        return SessionMutation(result=True)

    result = mutate_session_row(
        db_path,
        session_id,
        mutate,
        raise_if_missing=False,
    )
    return bool(result)


def format_gate_blocked_message(readiness: dict[str, Any]) -> str:
    """Plain learner-facing wording with source-material framing and named topic research."""
    missing = readiness.get("missing_subtopics") or []
    if not missing:
        return (
            "I can't start teaching yet because no topic is selected to check source material for. "
            "Select a topic and run research for it first, then try again."
        )
    topic_title = str(
        readiness.get("topic_title") or missing[0].get("topic_title") or "this topic"
    )
    labels = ", ".join(
        str(item.get("title") or item.get("id"))
        for item in missing
        if isinstance(item, dict)
    )
    return (
        f"I can't start teaching yet because the source material for {labels} is missing "
        f"or out of date. Run research for topic **{topic_title}** first, then try again."
    )
