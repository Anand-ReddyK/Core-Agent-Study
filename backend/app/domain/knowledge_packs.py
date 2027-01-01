"""Domain logic for Knowledge Packs, readiness gating, validation, and atomic batch commits."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import nullcontext
from datetime import date
import hashlib
import json
import sqlite3
from typing import Any
import uuid

from app.db import dump_json, load_json, utc_now_iso
from app.domain.providers import validate_http_url
from app.errors import ApiProblem
from app.runtime._llm_json import dedupe_strs as _dedupe


def is_pack_expired(valid_until: str | None, *, today: date | None = None) -> bool:
    """Return True when a Knowledge Pack's date-only (or ISO) valid_until is strictly before today."""
    if not valid_until or not isinstance(valid_until, str):
        return False
    raw = valid_until.strip()
    if not raw:
        return False
    try:
        expiry = date.fromisoformat(raw[:10])
    except ValueError:
        return False
    return expiry < (today or date.today())


def _canonical_digest(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def curriculum_scope(
    con: sqlite3.Connection, subject_id: str, target_id: str,
) -> str | None:
    row = con.execute(
        """SELECT s.title, s.description, s.outcomes_json, s.topic_id, t.title AS topic_title,
                  subj.goal_json, subj.milestones_json
           FROM subtopics s
           JOIN topics t ON t.id = s.topic_id
           JOIN subjects subj ON subj.id = s.subject_id
           WHERE s.subject_id = ? AND s.id = ?""",
        (subject_id, target_id),
    ).fetchone()
    return _canonical_digest(dict(row)) if row is not None else None


def pack_preconditions(
    con: sqlite3.Connection, subject_id: str, targets: Sequence[str],
) -> dict[str, dict[str, Any]]:
    result = {}
    for target in targets:
        row = con.execute(
            """SELECT kp.latest_revision, kp.active_revision, r.content_digest,
                      r.restored_from_revision, EXISTS (
                          SELECT 1 FROM knowledge_pack_reviews a
                          WHERE a.pack_id = r.pack_id AND a.revision = r.revision
                            AND a.reviewer_identity = 'user:manual-edit'
                      ) AS manually_edited
               FROM knowledge_packs kp
               LEFT JOIN knowledge_pack_revisions r ON r.pack_id = kp.pack_id
                    AND r.revision = kp.active_revision
               WHERE kp.subject_id = ? AND kp.subtopic_id = ?""",
            (subject_id, target),
        ).fetchone()
        result[target] = {
            "latest_revision": row["latest_revision"] if row else 0,
            "active_revision": row["active_revision"] if row else None,
            "digest": row["content_digest"] if row else None,
            "protected": bool(row and (row["restored_from_revision"] or row["manually_edited"])),
        }
    return result


def _legacy_approval(con: sqlite3.Connection, revision: sqlite3.Row) -> dict[str, Any] | None:
    row = con.execute(
        """SELECT reviewer_identity AS actor, reviewer_kind AS kind, reviewed_at
           FROM knowledge_pack_reviews WHERE pack_id = ? AND revision = ?
             AND content_digest = ? AND decision = 'approved' AND reviewer_identity IS NOT NULL
           ORDER BY created_at DESC, review_id LIMIT 1""",
        (revision["pack_id"], revision["approval_revision"] or revision["revision"], revision["content_digest"]),
    ).fetchone()
    return dict(row) if row else None


def _stale_reason(con: sqlite3.Connection, subject_id: str, revision: sqlite3.Row) -> str | None:
    if revision["status"] in {"stale", "quarantined", "deprecated"} or revision["stale_at"]:
        return "Revision was marked stale."
    if is_pack_expired(revision["valid_until"]):
        return "Revision has expired."
    fingerprint = revision["curriculum_fingerprint"]
    pre_v17_approval = fingerprint is None and revision["verification_json"] is None
    baseline = revision["legacy_curriculum_baseline"] if pre_v17_approval else fingerprint
    if baseline is None or baseline != curriculum_scope(con, subject_id, revision["subtopic_id"]):
        return "Curriculum scope has changed."
    checksums = load_json(revision["source_checksums_json"], {})
    pack = load_json(revision["data_json"], {})
    if not _sources_are_current(con, subject_id, pack, checksums, allow_v15_checksums=pre_v17_approval):
        return "A cited source changed or is no longer available."
    return None


def _has_verification_or_approval(con: sqlite3.Connection, revision: sqlite3.Row) -> bool:
    return revision["verification_json"] is not None or _legacy_approval(con, revision) is not None


def _active_pack_status(
    con: sqlite3.Connection,
    subject_id: str,
    pack_status: str | None,
    active_revision: int | None,
    revision: sqlite3.Row,
) -> tuple[str, str | None]:
    if pack_status != "active":
        return pack_status or "missing", None
    if not active_revision or revision["revision"] != active_revision:
        return "missing", None
    reason = _stale_reason(con, subject_id, revision)
    if reason:
        return "stale", reason
    return revision["status"], None


def _load_claims(con: sqlite3.Connection, pack_id: str, revision: int) -> list[dict[str, Any]]:
    rows = con.execute(
        """
        SELECT claim_id, position, claim_type, statement, scope_json,
               source_ids_json, locators_json, data_json
        FROM knowledge_pack_claims
        WHERE pack_id = ? AND revision = ?
        ORDER BY position ASC
        """,
        (pack_id, revision),
    ).fetchall()
    claims: list[dict[str, Any]] = []
    for row in rows:
        extra = load_json(row["data_json"], {})
        claim = dict(extra) if isinstance(extra, dict) else {}
        claim.update(
            {
                "claim_id": row["claim_id"],
                "claim_type": row["claim_type"],
                "statement": row["statement"],
                "scope": load_json(row["scope_json"], {}),
                "source_ids": load_json(row["source_ids_json"], []),
                "locators": load_json(row["locators_json"], []),
            }
        )
        claims.append(claim)
    return claims


def _load_dependencies(con: sqlite3.Connection, pack_id: str, revision: int) -> list[dict[str, Any]]:
    rows = con.execute(
        """
        SELECT position, relation, target, dep_pack_id, dep_revision, dep_digest, data_json
        FROM knowledge_pack_dependencies
        WHERE pack_id = ? AND revision = ?
        ORDER BY position ASC
        """,
        (pack_id, revision),
    ).fetchall()
    deps: list[dict[str, Any]] = []
    for row in rows:
        extra = load_json(row["data_json"], {})
        dep = dict(extra) if isinstance(extra, dict) else {}
        dep.update(
            {
                "relation": row["relation"],
                "target": row["target"],
                "dep_pack_id": row["dep_pack_id"],
                "dep_revision": row["dep_revision"],
                "dep_digest": row["dep_digest"],
            }
        )
        deps.append(dep)
    return deps


def _load_revisions(con: sqlite3.Connection, pack_id: str, subject_id: str) -> list[dict[str, Any]]:
    rows = con.execute(
        """
        SELECT *
        FROM knowledge_pack_revisions
        WHERE pack_id = ?
        ORDER BY revision DESC
        """,
        (pack_id,),
    ).fetchall()
    return [
        {
            "revision": int(row["revision"]),
            "revision_id": row["revision_id"],
            "content_digest": row["content_digest"],
            "status": row["status"],
            "author": row["author"],
            "valid_until": row["valid_until"],
            "created_at": row["created_at"],
            "reviewed_at": row["reviewed_at"],
            "published_at": row["published_at"],
            "superseded_at": row["superseded_at"],
            "restored_from_revision": row["restored_from_revision"],
            "restorable": _can_restore_revision(con, subject_id, row),
        }
        for row in rows
    ]


def _build_pack_payload(
    con: sqlite3.Connection,
    pack_row: sqlite3.Row,
    revision: int,
    *,
    include_revisions: bool = False,
) -> dict[str, Any] | None:
    rev_row = con.execute(
        """
        SELECT * FROM knowledge_pack_revisions
        WHERE pack_id = ? AND revision = ?
        """,
        (pack_row["pack_id"], revision),
    ).fetchone()
    if rev_row is None:
        return None
    pack_id = str(pack_row["pack_id"])
    pack_json = load_json(rev_row["data_json"], {})
    if not isinstance(pack_json, dict):
        pack_json = {}
    effective_status, stale_reason = _active_pack_status(
        con, pack_row["subject_id"], pack_row["status"], pack_row["active_revision"], rev_row,
    )
    if pack_row["status"] != "active":
        stale_reason = _stale_reason(con, pack_row["subject_id"], rev_row)
    verification = load_json(rev_row["verification_json"], None)
    result: dict[str, Any] = {
        "pack_id": pack_id,
        "subject_id": str(pack_row["subject_id"]),
        "subtopic_id": str(pack_row["subtopic_id"]),
        "status": effective_status,
        "stale": effective_status == "stale",
        "stale_reason": stale_reason,
        "verification": {k: verification[k] for k in ("actor", "verified_at")} if verification else None,
        "evidence_summary": verification["evidence"] if verification else None,
        "approval": _legacy_approval(con, rev_row),
        "restored_from_revision": rev_row["restored_from_revision"],
        "active_revision": int(pack_row["active_revision"]) if pack_row["active_revision"] is not None else None,
        "latest_revision": int(pack_row["latest_revision"]),
        "revision": int(rev_row["revision"]),
        "revision_id": str(rev_row["revision_id"]),
        "content_digest": str(rev_row["content_digest"]),
        "author": rev_row["author"],
        "valid_until": rev_row["valid_until"],
        "created_at": str(pack_row["created_at"]),
        "updated_at": str(pack_row["updated_at"]),
        "pack": pack_json,
        "claims": _load_claims(con, pack_id, revision),
        "dependencies": _load_dependencies(con, pack_id, revision),
    }
    if include_revisions:
        result["revisions"] = _load_revisions(con, pack_id, str(pack_row["subject_id"]))
    return result


def get_pack_detail(
    con: sqlite3.Connection,
    subject_id: str,
    subtopic_id: str,
) -> dict[str, Any] | None:
    """Return active (or latest) Knowledge Pack detail scoped strictly to subject_id."""
    row = con.execute(
        """
        SELECT * FROM knowledge_packs
        WHERE subject_id = ? AND subtopic_id = ?
        """,
        (subject_id, subtopic_id),
    ).fetchone()
    if row is None:
        return None
    target_rev = row["active_revision"] if row["active_revision"] is not None else row["latest_revision"]
    if not target_rev or int(target_rev) < 1:
        return None
    return _build_pack_payload(con, row, int(target_rev), include_revisions=True)


def list_subject_pack_statuses(con: sqlite3.Connection, subject_id: str) -> list[dict[str, Any]]:
    """Return Knowledge Pack status summary for every subtopic in a Subject."""
    rows = con.execute(
        """
        SELECT
            s.id AS subtopic_id,
            s.title AS subtopic_title,
            s.topic_id AS topic_id,
            t.title AS topic_title,
            kp.pack_id AS pack_id,
            kp.status AS kp_status,
            kp.active_revision AS active_revision,
            kp.latest_revision AS latest_revision,
            kp.updated_at AS updated_at,
            r.*,
            (
                SELECT COUNT(*)
                FROM knowledge_pack_claims c
                WHERE c.pack_id = kp.pack_id
                  AND c.revision = COALESCE(kp.active_revision, kp.latest_revision)
            ) AS claim_count
        FROM subtopics s
        JOIN topics t ON t.id = s.topic_id
        LEFT JOIN knowledge_packs kp ON kp.subtopic_id = s.id AND kp.subject_id = s.subject_id
        LEFT JOIN knowledge_pack_revisions r
            ON r.pack_id = kp.pack_id
           AND r.revision = COALESCE(kp.active_revision, kp.latest_revision)
        WHERE s.subject_id = ?
        ORDER BY t.order_index ASC, t.id ASC, s.order_index ASC, s.id ASC
        """,
        (subject_id,),
    ).fetchall()

    items: list[dict[str, Any]] = []
    for row in rows:
        pack_id = row["pack_id"]
        active_rev = int(row["active_revision"]) if row["active_revision"] is not None else None
        latest_rev = int(row["latest_revision"]) if row["latest_revision"] is not None else 0
        valid_until = str(row["valid_until"]) if row["valid_until"] is not None else None
        effective_status, _ = _active_pack_status(con, subject_id, row["kp_status"], active_rev, row)
        has_active = effective_status == "active" and _has_verification_or_approval(con, row)
        items.append(
            {
                "subtopic_id": str(row["subtopic_id"]),
                "topic_id": str(row["topic_id"]),
                "topic_title": str(row["topic_title"]),
                "subtopic_title": str(row["subtopic_title"]),
                "has_active_pack": has_active,
                "status": effective_status,
                "pack_id": str(pack_id) if pack_id is not None else None,
                "active_revision": active_rev,
                "latest_revision": latest_rev,
                "updated_at": str(row["updated_at"]) if row["updated_at"] is not None else None,
                "claim_count": int(row["claim_count"] or 0),
                "valid_until": valid_until,
            }
        )
    return items


def check_learn_readiness(
    con: sqlite3.Connection,
    subject_id: str,
    targets: Sequence[str],
) -> dict[str, Any]:
    """Check whether all target subtopics in subject_id have active Knowledge Packs."""
    unique_targets = _dedupe(targets)
    if not unique_targets:
        return {
            "ready": True,
            "code": None,
            "subject_id": subject_id,
            "missing_subtopics": [],
            "sibling_unpacked": [],
        }

    placeholders = ",".join("?" for _ in unique_targets)
    rows = con.execute(
        f"""
        SELECT
            s.id AS subtopic_id,
            s.title AS subtopic_title,
            s.topic_id AS topic_id,
            t.title AS topic_title,
            kp.status AS kp_status,
            kp.active_revision AS active_revision,
            r.*
        FROM subtopics s
        JOIN topics t ON t.id = s.topic_id
        LEFT JOIN knowledge_packs kp ON kp.subtopic_id = s.id AND kp.subject_id = s.subject_id
        LEFT JOIN knowledge_pack_revisions r
            ON r.pack_id = kp.pack_id AND r.revision = kp.active_revision
        WHERE s.subject_id = ? AND s.id IN ({placeholders})
        """,
        [subject_id, *unique_targets],
    ).fetchall()
    by_id = {str(r["subtopic_id"]): r for r in rows}

    def _row_is_ready(r: sqlite3.Row) -> bool:
        status, _ = _active_pack_status(con, subject_id, r["kp_status"], r["active_revision"], r)
        return status == "active" and _has_verification_or_approval(con, r)

    missing_subtopics: list[dict[str, str]] = []
    for target_id in unique_targets:
        row = by_id.get(target_id)
        if row is None:
            raise ApiProblem(
                400,
                "INVALID_TARGET",
                f"Subtopic '{target_id}' not found in subject '{subject_id}'.",
                field="targets",
            )
        if not _row_is_ready(row):
            missing_subtopics.append(
                {
                    "id": str(row["subtopic_id"]),
                    "title": str(row["subtopic_title"]),
                    "topic_id": str(row["topic_id"]),
                    "topic_title": str(row["topic_title"]),
                }
            )

    if not missing_subtopics:
        return {
            "ready": True,
            "code": None,
            "subject_id": subject_id,
            "missing_subtopics": [],
            "sibling_unpacked": [],
        }

    first = missing_subtopics[0]
    sibling_rows = con.execute(
        """
        SELECT
            s.id, s.title, kp.status AS kp_status, kp.active_revision AS active_revision,
            r.*
        FROM subtopics s
        LEFT JOIN knowledge_packs kp ON kp.subtopic_id = s.id AND kp.subject_id = s.subject_id
        LEFT JOIN knowledge_pack_revisions r
            ON r.pack_id = kp.pack_id AND r.revision = kp.active_revision
        WHERE s.subject_id = ? AND s.topic_id = ?
        ORDER BY s.order_index ASC, s.id ASC
        """,
        (subject_id, first["topic_id"]),
    ).fetchall()
    sibling_unpacked = [
        {"id": str(r["id"]), "title": str(r["title"])}
        for r in sibling_rows
        if not _row_is_ready(r)
    ]

    return {
        "ready": False,
        "code": "pack_missing",
        "subject_id": subject_id,
        "subtopic_id": first["id"],
        "topic_id": first["topic_id"],
        "topic_title": first["topic_title"],
        "missing_subtopics": missing_subtopics,
        "sibling_unpacked": sibling_unpacked,
    }


def _non_empty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _cited_draft_source_ids(draft: Mapping[str, Any]) -> set[str]:
    cited: set[str] = set()
    raw_pack_sources = draft.get("sources")
    if isinstance(raw_pack_sources, list):
        for src in raw_pack_sources:
            if _non_empty_str(src):
                cited.add(src.strip())
            elif isinstance(src, dict):
                sid = src.get("source_id") or src.get("id")
                if _non_empty_str(sid):
                    cited.add(str(sid).strip())
    claims = draft.get("claims")
    if isinstance(claims, list):
        for claim in claims:
            if not isinstance(claim, dict):
                continue
            for sid in claim.get("source_ids") or []:
                if _non_empty_str(sid):
                    cited.add(sid.strip())
            for loc in claim.get("locators") or []:
                if isinstance(loc, dict):
                    sid = loc.get("source_id")
                    if _non_empty_str(sid):
                        cited.add(str(sid).strip())
    raw_misconceptions = draft.get("misconceptions")
    if isinstance(raw_misconceptions, list):
        for item in raw_misconceptions:
            if not isinstance(item, dict):
                continue
            item_sources = item.get("source_ids")
            if isinstance(item_sources, list):
                for sid in item_sources:
                    if _non_empty_str(sid):
                        cited.add(sid.strip())
    return cited


def validate_pack_draft(
    draft: Any,
    *,
    valid_source_ids: set[str],
    read_source_ids: set[str] | None = None,
    wisdom_source_ids: set[str] | None = None,
) -> list[str]:
    """Validate a Knowledge Pack draft and return human-readable error strings."""
    errors: list[str] = []
    if not isinstance(draft, dict):
        return ["Pack draft must be a JSON object."]

    subtopic_id = draft.get("subtopic_id")
    if not _non_empty_str(subtopic_id):
        errors.append("Pack 'subtopic_id' must be a non-empty string.")
    label = subtopic_id.strip() if _non_empty_str(subtopic_id) else "<unknown>"

    if not _non_empty_str(draft.get("title")):
        errors.append(f"[{label}] 'title' must be a non-empty string.")

    if not _non_empty_str(draft.get("version_scope")):
        errors.append(f"[{label}] 'version_scope' must be a non-empty string.")

    outcomes = draft.get("outcomes")
    if not isinstance(outcomes, dict) or not any(
        _non_empty_str(k) and _non_empty_str(v) for k, v in outcomes.items()
    ):
        errors.append(f"[{label}] 'outcomes' must be a non-empty object mapping outcome names to descriptions.")

    claims = draft.get("claims")
    if not isinstance(claims, list) or len(claims) == 0:
        errors.append(f"[{label}] 'claims' must be a non-empty list.")
    else:
        seen_claim_ids: set[str] = set()
        for idx, claim in enumerate(claims):
            if not isinstance(claim, dict):
                errors.append(f"[{label}] claims[{idx}] must be an object.")
                continue
            cid = claim.get("claim_id")
            if not _non_empty_str(cid):
                errors.append(f"[{label}] claims[{idx}].claim_id must be a non-empty string.")
                cid_label = f"claims[{idx}]"
            else:
                cid_clean = cid.strip()
                cid_label = cid_clean
                if cid_clean in seen_claim_ids:
                    errors.append(f"[{label}] Duplicate claim_id '{cid_clean}'.")
                seen_claim_ids.add(cid_clean)

            if not _non_empty_str(claim.get("statement")):
                errors.append(f"[{label}] {cid_label}.statement must be a non-empty string.")

            src_ids = claim.get("source_ids")
            cleaned_srcs: set[str] = set()
            if not isinstance(src_ids, list) or not src_ids or not all(_non_empty_str(s) for s in src_ids):
                errors.append(f"[{label}] {cid_label}.source_ids must be a non-empty list of source IDs.")
            else:
                cleaned_srcs = {s.strip() for s in src_ids}
                unknown_srcs = sorted(cleaned_srcs - valid_source_ids)
                if unknown_srcs:
                    errors.append(
                        f"[{label}] {cid_label}.source_ids contains unknown source ID(s): {unknown_srcs}."
                    )

            locators = claim.get("locators")
            if not isinstance(locators, list) or len(locators) == 0:
                errors.append(f"[{label}] {cid_label}.locators must be a non-empty list.")
            elif not all(isinstance(loc, dict) or _non_empty_str(loc) for loc in locators):
                errors.append(f"[{label}] {cid_label}.locators entries must be objects or non-empty strings.")
            else:
                covered_srcs: set[str] = set()
                has_generic_locator = False
                for loc in locators:
                    if isinstance(loc, str):
                        if loc.strip():
                            has_generic_locator = True
                    elif isinstance(loc, dict):
                        loc_sid = loc.get("source_id")
                        if _non_empty_str(loc_sid):
                            sid_clean = loc_sid.strip()
                            if sid_clean not in valid_source_ids:
                                errors.append(
                                    f"[{label}] {cid_label}.locators references unknown source_id '{sid_clean}'."
                                )
                            covered_srcs.add(sid_clean)
                        else:
                            has_generic_locator = True
                if cleaned_srcs and not has_generic_locator:
                    missing_loc_srcs = sorted(cleaned_srcs - covered_srcs)
                    if missing_loc_srcs:
                        errors.append(
                            f"[{label}] {cid_label}.locators must cover every cited source_id; missing locator for {missing_loc_srcs}."
                        )

    if read_source_ids is not None:
        cited = _cited_draft_source_ids(draft)
        unread = sorted(cited - read_source_ids)
        if unread:
            errors.append(
                f"[{label}] Pack cites source(s) that were not actually read: {', '.join(unread)}."
            )
        if not (cited & read_source_ids):
            errors.append(
                f"[{label}] Pack must cite at least one successfully read source."
            )

    if wisdom_source_ids:
        wisdom_cited = sorted(_cited_draft_source_ids(draft) & wisdom_source_ids)
        if wisdom_cited:
            errors.append(
                f"[{label}] Wisdom resources cannot ground factual pack claims: "
                f"{', '.join(wisdom_cited)}."
            )

    misconceptions = draft.get("misconceptions")
    if misconceptions is not None:
        if not isinstance(misconceptions, list):
            errors.append(f"[{label}] 'misconceptions' must be a list when provided.")
        else:
            for idx, item in enumerate(misconceptions):
                if not isinstance(item, dict):
                    errors.append(f"[{label}] misconceptions[{idx}] must be an object.")
                    continue
                if not _non_empty_str(item.get("misconception")):
                    errors.append(f"[{label}] misconceptions[{idx}].misconception must be a non-empty string.")
                if not _non_empty_str(item.get("correction")):
                    errors.append(f"[{label}] misconceptions[{idx}].correction must be a non-empty string.")
                for list_key in ("claim_ids", "source_ids"):
                    if list_key in item and item[list_key] is not None and not isinstance(item[list_key], list):
                        errors.append(f"[{label}] misconceptions[{idx}].{list_key} must be a list.")

    return errors


def list_subject_source_ids(con: sqlite3.Connection, subject_id: str) -> set[str]:
    """Return all source IDs linked to subject_id."""
    rows = con.execute(
        "SELECT source_id FROM source_subjects WHERE subject_id = ?",
        (subject_id,),
    ).fetchall()
    return {str(r["source_id"]) for r in rows}


def list_subject_wisdom_source_ids(con: sqlite3.Connection, subject_id: str) -> set[str]:
    """Return source IDs this Subject curates as Wisdom (never factual grounding)."""
    rows = con.execute(
        """
        SELECT source_id FROM resources
        WHERE subject_id = ? AND kind = 'wisdom'
        """,
        (subject_id,),
    ).fetchall()
    return {str(r["source_id"]) for r in rows}


def list_subject_active_pack_cited_source_ids(
    con: sqlite3.Connection,
    subject_id: str,
) -> set[str]:
    """Return source IDs cited by active Knowledge Packs in subject_id."""
    rows = con.execute(
        """
        SELECT r.data_json
        FROM knowledge_packs kp
        JOIN knowledge_pack_revisions r
          ON r.pack_id = kp.pack_id AND r.revision = kp.active_revision
        WHERE kp.subject_id = ? AND kp.status = 'active'
          AND kp.active_revision IS NOT NULL
        """,
        (subject_id,),
    ).fetchall()
    cited: set[str] = set()
    for row in rows:
        draft = load_json(row["data_json"], {})
        if isinstance(draft, dict):
            cited.update(_cited_draft_source_ids(draft))
    return cited


def _normalize_candidate_source_url(raw_source: dict[str, Any]) -> tuple[str | None, str | None]:
    """Return (http_url_or_none, local_path_or_none) without rejecting local document refs."""
    local_path = raw_source.get("local_path")
    local_ref = str(local_path).strip() if _non_empty_str(local_path) else None

    raw_url = raw_source.get("url")
    if raw_url is None or not str(raw_url).strip():
        return None, local_ref
    url_str = str(raw_url).strip()
    if url_str.startswith("file://"):
        return None, local_ref or url_str
    if url_str.startswith(("http://", "https://")):
        return validate_http_url(url_str), local_ref
    # Treat bare filesystem paths as local refs, but reject URI schemes like javascript:, data:, ftp://.
    if url_str.startswith("/") or (":" not in url_str and "/" in url_str):
        return None, local_ref or url_str
    raise ValueError(f"Unsupported URL scheme in candidate source '{raw_source.get('id')}': {url_str}")


def _upsert_candidate_sources(
    con: sqlite3.Connection,
    subject_id: str,
    sources: Sequence[dict[str, Any]],
    now_iso: str,
) -> list[str]:
    committed_ids: list[str] = []
    for raw in sources:
        if not isinstance(raw, dict):
            continue
        source_id = str(raw.get("id") or "").strip()
        if not source_id:
            continue
        url, local_ref = _normalize_candidate_source_url(raw)
        existing = con.execute("SELECT id FROM sources WHERE id = ?", (source_id,)).fetchone()
        if existing is not None:
            already_linked = con.execute(
                "SELECT 1 FROM source_subjects WHERE source_id = ? AND subject_id = ?",
                (source_id, subject_id),
            ).fetchone()
            if already_linked is None:
                other_link = con.execute(
                    "SELECT subject_id FROM source_subjects WHERE source_id = ? AND subject_id <> ? LIMIT 1",
                    (source_id, subject_id),
                ).fetchone()
                if other_link is not None:
                    raise ApiProblem(
                        400,
                        "CROSS_SUBJECT_SOURCE",
                        f"Source ID '{source_id}' already belongs to subject '{other_link['subject_id']}'.",
                    )
        else:
            data_payload: dict[str, Any] = {}
            if isinstance(raw.get("data"), dict):
                data_payload.update(raw["data"])
            if local_ref:
                data_payload["local_path"] = local_ref
            if _non_empty_str(raw.get("snippet")):
                data_payload["snippet"] = str(raw["snippet"]).strip()
            con.execute(
                """
                INSERT INTO sources (
                    id, authority_type, evidence_quality, status, title, url,
                    accessed_at, reviewed_at, review_by, implementation, license_name,
                    legacy, data_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
                """,
                (
                    source_id,
                    str(raw.get("authority_type") or "reference"),
                    str(raw.get("evidence_quality") or "reference"),
                    str(raw.get("status") or "active"),
                    str(raw.get("title") or source_id),
                    url,
                    raw.get("accessed_at") or now_iso[:10],
                    raw.get("reviewed_at"),
                    raw.get("review_by"),
                    raw.get("implementation"),
                    raw.get("license_name"),
                    dump_json(data_payload),
                    now_iso,
                    now_iso,
                ),
            )
            for table, col, key in (
                ("source_apis", "api", "apis"),
                ("source_capabilities", "capability", "capabilities"),
                ("source_topics", "topic", "topics"),
            ):
                values = raw.get(key)
                if isinstance(values, list):
                    cleaned_vals = _dedupe(str(v) for v in values)
                    con.executemany(
                        f"INSERT OR IGNORE INTO {table} (source_id, position, {col}) VALUES (?, ?, ?)",
                        [(source_id, idx, val) for idx, val in enumerate(cleaned_vals)],
                    )
        already_linked = con.execute(
            "SELECT 1 FROM source_subjects WHERE source_id = ? AND subject_id = ?",
            (source_id, subject_id),
        ).fetchone()
        if already_linked is None:
            next_pos = int(
                con.execute(
                    "SELECT COALESCE(MAX(position), -1) + 1 FROM source_subjects WHERE source_id = ?",
                    (source_id,),
                ).fetchone()[0]
            )
            con.execute(
                "INSERT INTO source_subjects (source_id, subject_id, position) VALUES (?, ?, ?)",
                (source_id, subject_id, next_pos),
            )
        committed_ids.append(source_id)
    return _dedupe(committed_ids)


def _extract_dependencies(draft: dict[str, Any]) -> list[dict[str, Any]]:
    deps: list[dict[str, Any]] = []
    raw_deps = draft.get("dependencies")
    if isinstance(raw_deps, list):
        for item in raw_deps:
            if isinstance(item, dict) and _non_empty_str(item.get("target")):
                deps.append(
                    {
                        "relation": str(item.get("relation") or "depends_on"),
                        "target": str(item["target"]).strip(),
                        "dep_pack_id": item.get("dep_pack_id"),
                        "dep_revision": item.get("dep_revision"),
                        "dep_digest": item.get("dep_digest"),
                        "data": {
                            k: v
                            for k, v in item.items()
                            if k not in {"relation", "target", "dep_pack_id", "dep_revision", "dep_digest"}
                        },
                    }
                )
        if deps:
            return deps

    for key, relation in (("prerequisites", "prerequisite"), ("related_targets", "related")):
        items = draft.get(key)
        if isinstance(items, list):
            for entry in items:
                if _non_empty_str(entry):
                    deps.append(
                        {
                            "relation": relation,
                            "target": entry.strip(),
                            "dep_pack_id": None,
                            "dep_revision": None,
                            "dep_digest": None,
                            "data": {},
                        }
                    )
    return deps


def source_checksums(
    con: sqlite3.Connection,
    source_ids: Sequence[str],
    *,
    subject_id: str | None = None,
    current_only: bool = False,
    legacy: bool = False,
) -> dict[str, str]:
    if not source_ids:
        return {}
    placeholders = ",".join("?" for _ in source_ids)
    rows = con.execute(
        f"SELECT * FROM sources WHERE id IN ({placeholders})",
        list(source_ids),
    ).fetchall()
    checksums: dict[str, str] = {}
    for r in rows:
        if current_only and (
            r["status"] in {"quarantined", "deprecated", "superseded"}
            or not con.execute(
                """SELECT 1 FROM source_subjects ss WHERE ss.source_id = ? AND ss.subject_id = ?
                   AND NOT EXISTS (
                       SELECT 1 FROM resources r
                       WHERE r.source_id = ss.source_id AND r.subject_id = ss.subject_id AND r.kind = 'wisdom'
                   )""",
                (r["id"], subject_id),
            ).fetchone()
        ):
            continue
        data = load_json(r["data_json"], {})
        local_path = data.get("local_path") if isinstance(data, dict) else ""
        if legacy:
            material = f"{r['id']}|{r['url'] or ''}|{local_path or ''}|{r['status'] or ''}|{r['updated_at'] or ''}"
            checksums[str(r["id"])] = hashlib.sha256(material.encode("utf-8")).hexdigest()
            continue
        checksums[str(r["id"])] = _canonical_digest({
            "url": r["url"], "local_path": local_path, "status": r["status"],
            "authority_type": r["authority_type"], "evidence_quality": r["evidence_quality"],
            "implementation": r["implementation"],
            "version": data.get("version") if isinstance(data, dict) else None,
        })
    return checksums


def _sources_are_current(
    con: sqlite3.Connection,
    subject_id: str,
    pack: dict[str, Any],
    checksums: dict[str, str],
    *,
    allow_v15_checksums: bool,
) -> bool:
    if not isinstance(pack, dict) or not isinstance(checksums, dict):
        return False
    cited = _cited_draft_source_ids(pack)
    cited_ids = sorted(cited)
    # v16 already wrote canonical checksums even when it recorded no curriculum fingerprint.
    if checksums.keys() == cited and checksums == source_checksums(
        con, cited_ids, subject_id=subject_id, current_only=True,
    ):
        return True
    # v15 saved checksums for pack.sources, including claim sources but not locator-only citations.
    if not allow_v15_checksums or checksums.keys() != _cited_draft_source_ids({"sources": pack.get("sources")}):
        return False
    current = source_checksums(
        con, cited_ids, subject_id=subject_id, current_only=True, legacy=True,
    )
    return cited <= current.keys() and checksums == {sid: current[sid] for sid in checksums}


def commit_research_batch(
    con: sqlite3.Connection,
    subject_id: str,
    *,
    packs: Sequence[dict[str, Any]],
    sources: Sequence[dict[str, Any]] = (),
    author: str = "agent:research",
    reviewer_identity: str = "user:workbench",
    reviewer_kind: str = "human",
    review_note: str | None = None,
    evidence_by_target: dict[str, dict[str, Any]] | None = None,
    restore_revision: sqlite3.Row | None = None,
) -> dict[str, Any]:
    """Atomically validate and persist candidate sources and active Knowledge Packs."""
    if not packs:
        raise ApiProblem(400, "PACK_VALIDATION_ERROR", "At least one Knowledge Pack is required to commit.")

    now_iso = utc_now_iso()
    use_savepoint = con.in_transaction
    sp_name = f"sp_research_{uuid.uuid4().hex[:8]}"

    ctx = nullcontext() if use_savepoint else con
    with ctx:
        if use_savepoint:
            con.execute(f"SAVEPOINT {sp_name}")
        try:
            committed_sources = _upsert_candidate_sources(con, subject_id, sources, now_iso)
            valid_source_ids = list_subject_source_ids(con, subject_id)
            wisdom_source_ids = list_subject_wisdom_source_ids(con, subject_id)

            all_errors: list[str] = []
            for draft in packs:
                errs = validate_pack_draft(
                    draft,
                    valid_source_ids=valid_source_ids,
                    wisdom_source_ids=wisdom_source_ids,
                )
                all_errors.extend(errs)
                if isinstance(draft, dict) and _non_empty_str(draft.get("subtopic_id")):
                    sid = draft["subtopic_id"].strip()
                    sub_row = con.execute(
                        "SELECT id FROM subtopics WHERE id = ? AND subject_id = ?",
                        (sid, subject_id),
                    ).fetchone()
                    if sub_row is None:
                        all_errors.append(
                            f"[{sid}] Subtopic '{sid}' does not exist in subject '{subject_id}'."
                        )
            if all_errors:
                raise ApiProblem(
                    400,
                    "PACK_VALIDATION_ERROR",
                    "; ".join(all_errors),
                )

            committed_packs: list[dict[str, Any]] = []
            for draft in packs:
                subtopic_id = draft["subtopic_id"].strip()
                existing_pack = con.execute(
                    "SELECT * FROM knowledge_packs WHERE subtopic_id = ?",
                    (subtopic_id,),
                ).fetchone()
                if existing_pack is not None:
                    if str(existing_pack["subject_id"]) != subject_id:
                        raise ApiProblem(
                            400,
                            "CROSS_SUBJECT_SUBTOPIC",
                            f"Subtopic '{subtopic_id}' already belongs to another subject.",
                        )
                    pack_id = str(existing_pack["pack_id"])
                    next_rev = int(existing_pack["latest_revision"]) + 1
                else:
                    pack_id = str(draft.get("pack_id") or subtopic_id).strip()
                    colliding_pack = con.execute(
                        "SELECT subject_id, subtopic_id FROM knowledge_packs WHERE pack_id = ?",
                        (pack_id,),
                    ).fetchone()
                    if colliding_pack is not None:
                        raise ApiProblem(
                            400,
                            "PACK_VALIDATION_ERROR",
                            f"pack_id '{pack_id}' is already used by subtopic '{colliding_pack['subtopic_id']}' in subject '{colliding_pack['subject_id']}'.",
                        )
                    next_rev = 1

                pack_payload = dict(draft)
                pack_payload["schema_version"] = int(pack_payload.get("schema_version") or 1)
                pack_payload["pack_id"] = pack_id
                pack_payload["target"] = subtopic_id
                pack_payload["subtopic_id"] = subtopic_id
                pack_payload["revision"] = next_rev
                if evidence_by_target is not None:
                    pack_payload["author"] = author
                else:
                    pack_payload.setdefault("author", author)
                pack_sources = _dedupe(
                    [
                        *(str(s) for s in (pack_payload.get("sources") or []) if _non_empty_str(s)),
                        *(
                            str(s)
                            for c in (pack_payload.get("claims") or [])
                            if isinstance(c, dict)
                            for s in (c.get("source_ids") or [])
                            if _non_empty_str(s)
                        ),
                    ]
                )
                if evidence_by_target is not None:
                    pack_sources = _dedupe([*pack_sources, *sorted(_cited_draft_source_ids(pack_payload))])
                pack_payload["sources"] = pack_sources

                content_payload = {
                    k: pack_payload.get(k)
                    for k in (
                        "schema_version",
                        "target",
                        "title",
                        "version_scope",
                        "valid_until",
                        "outcomes",
                        "sources",
                        "claims",
                        "misconceptions",
                        "dependencies",
                    )
                    if k in pack_payload
                }
                content_digest = _canonical_digest(content_payload)
                digest = _canonical_digest(
                    {
                        "pack_id": pack_id,
                        "revision": next_rev,
                        "content_digest": content_digest,
                    }
                )
                cited = sorted(_cited_draft_source_ids(pack_payload))
                checksums = source_checksums(con, cited)
                revision_id = f"{pack_id}@r{next_rev}"
                valid_until = (
                    str(pack_payload["valid_until"]).strip()
                    if _non_empty_str(pack_payload.get("valid_until"))
                    else None
                )
                pack_author = str(pack_payload.get("author") or author)
                effective_reviewer = (reviewer_identity or "user:workbench").strip()
                verification = None
                curriculum_fingerprint = curriculum_scope(con, subject_id, subtopic_id)
                approval_revision = None
                restored_from = None
                create_approval = evidence_by_target is None and restore_revision is None
                if evidence_by_target is not None:
                    if is_pack_expired(valid_until):
                        raise ApiProblem(409, "PACK_EXPIRED", "A drafted Knowledge Pack has already expired.")
                    if len(checksums) != len(cited) or checksums != source_checksums(
                        con, cited, subject_id=subject_id, current_only=True,
                    ):
                        raise ApiProblem(409, "RESEARCH_SOURCE_CHANGED", "A cited source is no longer available.")
                    verification = dump_json({
                        "actor": author, "verified_at": now_iso, "evidence": evidence_by_target[subtopic_id],
                    })
                elif restore_revision is not None:
                    if content_digest != restore_revision["content_digest"]:
                        raise ApiProblem(409, "PACK_RESTORE_UNAVAILABLE", "The historical pack content no longer matches.")
                    verification = restore_revision["verification_json"]
                    restored_from = restore_revision["revision"]
                    approval_revision = (
                        restore_revision["approval_revision"] or restored_from
                        if verification is None else None
                    )
                if create_approval and effective_reviewer == pack_author:
                    pack_author = f"draft:{pack_author}"
                    pack_payload["author"] = pack_author

                if existing_pack is None:
                    con.execute(
                        """
                        INSERT INTO knowledge_packs (
                            pack_id, subject_id, subtopic_id, active_revision,
                            latest_revision, status, data_json, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, 'active', ?, ?, ?)
                        """,
                        (
                            pack_id,
                            subject_id,
                            subtopic_id,
                            next_rev,
                            next_rev,
                            dump_json(pack_payload),
                            now_iso,
                            now_iso,
                        ),
                    )
                else:
                    con.execute(
                        """
                        UPDATE knowledge_pack_revisions
                        SET status = 'superseded', superseded_at = ?
                        WHERE pack_id = ? AND status = 'active'
                        """,
                        (now_iso, pack_id),
                    )
                    con.execute(
                        """
                        UPDATE knowledge_packs
                        SET active_revision = ?, latest_revision = ?, status = 'active',
                            data_json = ?, updated_at = ?
                        WHERE pack_id = ?
                        """,
                        (next_rev, next_rev, dump_json(pack_payload), now_iso, pack_id),
                    )

                con.execute(
                    """
                    INSERT INTO knowledge_pack_revisions (
                        pack_id, revision, revision_id, schema_version, subtopic_id,
                        digest, content_digest, status, author, valid_until,
                        created_at, reviewed_at, published_at, source_checksums_json, data_json,
                        verification_json, curriculum_fingerprint, restored_from_revision, approval_revision
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        pack_id,
                        next_rev,
                        revision_id,
                        int(pack_payload["schema_version"]),
                        subtopic_id,
                        digest,
                        content_digest,
                        pack_author,
                        valid_until,
                        now_iso,
                        now_iso if create_approval else None,
                        now_iso,
                        dump_json(checksums),
                        dump_json(pack_payload),
                        verification,
                        curriculum_fingerprint,
                        restored_from,
                        approval_revision,
                    ),
                )

                if create_approval:
                    con.execute(
                        """
                        INSERT INTO knowledge_pack_reviews (
                            review_id, pack_id, revision, content_digest,
                            reviewer_identity, reviewer_kind, fresh_context,
                            decision, reviewed_at, findings_json, data_json, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, 1, 'approved', ?, '[]', ?, ?)
                        """,
                        (
                            f"rev-{uuid.uuid4().hex[:12]}", pack_id, next_rev, content_digest,
                            effective_reviewer, reviewer_kind, now_iso,
                            dump_json({"note": review_note} if review_note else {}), now_iso,
                        ),
                    )

                for pos, claim in enumerate(pack_payload.get("claims") or []):
                    claim_extra = {
                        k: v
                        for k, v in claim.items()
                        if k not in {"claim_id", "claim_type", "statement", "scope", "source_ids", "locators"}
                    }
                    con.execute(
                        """
                        INSERT INTO knowledge_pack_claims (
                            pack_id, revision, claim_id, position, claim_type,
                            statement, scope_json, source_ids_json, locators_json, data_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            pack_id,
                            next_rev,
                            str(claim["claim_id"]).strip(),
                            pos,
                            str(claim.get("claim_type") or "technical_semantics"),
                            str(claim["statement"]).strip(),
                            dump_json(claim.get("scope") if isinstance(claim.get("scope"), dict) else {}),
                            dump_json([str(s).strip() for s in claim.get("source_ids") or []]),
                            dump_json(claim.get("locators") or []),
                            dump_json(claim_extra),
                        ),
                    )

                for pos, dep in enumerate(_extract_dependencies(pack_payload)):
                    dep_pack_id = dep["dep_pack_id"]
                    if dep_pack_id is not None:
                        exists = con.execute(
                            "SELECT 1 FROM knowledge_packs WHERE pack_id = ?",
                            (dep_pack_id,),
                        ).fetchone()
                        if exists is None:
                            dep_pack_id = None
                    con.execute(
                        """
                        INSERT INTO knowledge_pack_dependencies (
                            pack_id, revision, position, relation, target,
                            dep_pack_id, dep_revision, dep_digest, data_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            pack_id,
                            next_rev,
                            pos,
                            dep["relation"],
                            dep["target"],
                            dep_pack_id,
                            dep["dep_revision"],
                            dep["dep_digest"],
                            dump_json(dep["data"]),
                        ),
                    )

                committed_packs.append(
                    {
                        "pack_id": pack_id,
                        "subtopic_id": subtopic_id,
                        "revision": next_rev,
                        "revision_id": revision_id,
                        "digest": digest,
                        "content_digest": content_digest,
                        "status": "active",
                        "title": pack_payload["title"],
                        "claim_count": len(pack_payload.get("claims") or []),
                    }
                )

            if use_savepoint:
                con.execute(f"RELEASE SAVEPOINT {sp_name}")
            return {
                "subject_id": subject_id,
                "packs": committed_packs,
                "sources": committed_sources,
            }
        except ApiProblem:
            if use_savepoint:
                con.execute(f"ROLLBACK TO SAVEPOINT {sp_name}")
                con.execute(f"RELEASE SAVEPOINT {sp_name}")
            raise
        except (ValueError, sqlite3.IntegrityError) as exc:
            if use_savepoint:
                con.execute(f"ROLLBACK TO SAVEPOINT {sp_name}")
                con.execute(f"RELEASE SAVEPOINT {sp_name}")
            raise ApiProblem(
                400,
                "PACK_VALIDATION_ERROR",
                str(exc),
            ) from exc
        except Exception:
            if use_savepoint:
                con.execute(f"ROLLBACK TO SAVEPOINT {sp_name}")
                con.execute(f"RELEASE SAVEPOINT {sp_name}")
            raise


def _can_restore_revision(con: sqlite3.Connection, subject_id: str, revision: sqlite3.Row) -> bool:
    if revision["status"] != "superseded" or _stale_reason(con, subject_id, revision):
        return False
    if not _has_verification_or_approval(con, revision):
        return False
    cites = _cited_draft_source_ids(load_json(revision["data_json"], {}))
    return cites == load_json(revision["source_checksums_json"], {}).keys()


def restore_pack_revision(
    con: sqlite3.Connection, subject_id: str, subtopic_id: str, revision: int, expected_revision: int,
) -> None:
    current = pack_preconditions(con, subject_id, [subtopic_id])[subtopic_id]
    if current["latest_revision"] != expected_revision:
        raise ApiProblem(409, "STALE_PACK_REVISION", "The Knowledge Pack changed. Reload it before restoring.")
    historical = con.execute(
        """SELECT r.* FROM knowledge_pack_revisions r JOIN knowledge_packs kp ON kp.pack_id = r.pack_id
           WHERE kp.subject_id = ? AND kp.subtopic_id = ? AND r.revision = ?""",
        (subject_id, subtopic_id, revision),
    ).fetchone()
    if historical is None:
        raise ApiProblem(404, "PACK_REVISION_NOT_FOUND", "This Knowledge Pack revision does not exist.")
    if not _can_restore_revision(con, subject_id, historical):
        raise ApiProblem(409, "PACK_RESTORE_UNAVAILABLE", "Only a current, previously published revision can be restored.")
    commit_research_batch(
        con, subject_id, packs=[load_json(historical["data_json"], {})], restore_revision=historical,
    )
