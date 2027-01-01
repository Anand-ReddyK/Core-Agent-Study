"""Transactional activation of an audited Research batch."""

from __future__ import annotations

import sqlite3
from typing import Any

from app.db import load_json
from app.domain.knowledge_packs import (
    _cited_draft_source_ids,
    commit_research_batch,
    curriculum_scope,
    pack_preconditions,
    source_checksums,
)
from app.domain.research_progress import mark_activation, record_activation, update_research_milestones
from app.domain.resource_reads import source_location_from_row
from app.errors import ApiProblem
from app.runtime.source_identity import read_provenance_maps, read_record_for_source


def capture_scope(
    con: sqlite3.Connection, subject_id: str, session_id: str, targets: list[str], requested: list[str],
) -> dict[str, Any]:
    session = con.execute(
        "SELECT targets_json FROM sessions WHERE id = ? AND subject_id = ?",
        (session_id, subject_id),
    ).fetchone()
    session_targets = load_json(session["targets_json"], []) if session else None
    topics: dict[str, list[str]] = {}
    for entry in requested or session_targets or []:
        if con.execute("SELECT 1 FROM topics WHERE id = ? AND subject_id = ?", (entry, subject_id)).fetchone():
            topics[entry] = [
                row["id"] for row in con.execute(
                    "SELECT id FROM subtopics WHERE topic_id = ? AND subject_id = ? ORDER BY order_index, id",
                    (entry, subject_id),
                )
            ]
    return {
        "session_targets": session_targets,
        "topic_members": topics,
        "targets": {target: curriculum_scope(con, subject_id, target) for target in targets},
    }


def activation_conflicts(
    con: sqlite3.Connection,
    *,
    subject_id: str,
    session_id: str,
    targets: list[str],
    requested: list[str],
    expected_scope: dict[str, Any],
    baseline: dict[str, Any],
    confirmed: dict[str, Any] | None,
) -> tuple[bool, dict[str, Any]]:
    changed_scope = capture_scope(con, subject_id, session_id, targets, requested) != expected_scope
    current = pack_preconditions(con, subject_id, targets)
    if confirmed == current:
        return changed_scope, {}
    conflicts = {
        target: {
            "subtopic_id": target,
            "revision": current[target]["active_revision"],
            "reason": "protected_edit" if current[target]["protected"] else "revision_changed",
        }
        for target in targets
        if current[target] != (confirmed if confirmed is not None else baseline)[target]
        or current[target]["protected"]
    }
    return changed_scope, {"targets": list(conflicts.values()), "preconditions": current} if conflicts else {}


def publish_verified_batch(
    con: sqlite3.Connection,
    *,
    subject_id: str,
    session_id: str,
    run_id: str,
    packs: list[dict[str, Any]],
    sources: list[dict[str, Any]],
    reads: list[dict[str, Any]],
    registered_checksums: dict[str, str],
    verified_claim_ids: dict[str, list[str]],
    repair_attempts: int,
    decision: str,
):
    """Caller owns the write transaction and has checked revision and scope preconditions."""
    referenced = {pack["subtopic_id"]: _cited_draft_source_ids(pack) for pack in packs}
    cited = set().union(*referenced.values())
    by_id, by_url = read_provenance_maps(reads)
    admitted = [source for source in sources if source["id"] in cited and source.get("read")]
    if cited - by_id.keys() or cited != {source["id"] for source in admitted}:
        raise ApiProblem(409, "RESEARCH_SOURCE_CHANGED", "A citation no longer has a matching Read Source.")
    existing_citations = cited & registered_checksums.keys()
    if source_checksums(con, sorted(existing_citations), subject_id=subject_id, current_only=True) != {
        sid: registered_checksums[sid] for sid in existing_citations
    }:
        raise ApiProblem(409, "RESEARCH_SOURCE_CHANGED", "A registered source changed during Research.")
    for row in con.execute(
        f"SELECT * FROM sources WHERE id IN ({','.join('?' for _ in cited)})",
        sorted(cited),
    ):
        if row["id"] in cited and (
            row["id"] not in existing_citations
            or read_record_for_source({"id": row["id"], **source_location_from_row(row)}, by_id, by_url) is None
        ):
            raise ApiProblem(409, "RESEARCH_SOURCE_CHANGED", "A cited source identity changed during Research.")
    evidence = {
        target: {
            "claim_ids": verified_claim_ids[target],
            "repair_attempts": repair_attempts,
            "sources": [by_id[sid] for sid in sorted(ids)],
        }
        for target, ids in referenced.items()
    }
    committed = commit_research_batch(con, subject_id, packs=packs, sources=admitted, evidence_by_target=evidence)
    progress = update_research_milestones(
        con, session_id, run_id, lambda tasks: mark_activation(tasks, "completed"),
    )
    result = {**committed, "decision": decision}
    record_activation(con, session_id, run_id, result)
    return result, progress
