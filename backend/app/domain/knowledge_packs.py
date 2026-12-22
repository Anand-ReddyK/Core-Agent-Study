"""Domain logic for Knowledge Packs, readiness gating, validation, and atomic batch commits."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from contextlib import nullcontext
import hashlib
import json
import sqlite3
from typing import Any
import uuid

from app.db import dump_json, load_json, utc_now_iso
from app.domain.providers import validate_http_url
from app.errors import ApiProblem


def _dedupe(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for raw in items:
        item = str(raw).strip()
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    return result


def _canonical_digest(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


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


def _load_revisions(con: sqlite3.Connection, pack_id: str) -> list[dict[str, Any]]:
    rows = con.execute(
        """
        SELECT revision, revision_id, content_digest, status, author, valid_until,
               created_at, reviewed_at, published_at, superseded_at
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
    result: dict[str, Any] = {
        "pack_id": pack_id,
        "subject_id": str(pack_row["subject_id"]),
        "subtopic_id": str(pack_row["subtopic_id"]),
        "status": str(pack_row["status"]),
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
        result["revisions"] = _load_revisions(con, pack_id)
    return result


def get_active_pack(con: sqlite3.Connection, subtopic_id: str) -> dict[str, Any] | None:
    """Return active Knowledge Pack metadata, revision JSON, claims, and dependencies."""
    row = con.execute(
        """
        SELECT * FROM knowledge_packs
        WHERE subtopic_id = ? AND status = 'active' AND active_revision IS NOT NULL AND active_revision >= 1
        """,
        (subtopic_id,),
    ).fetchone()
    if row is None:
        return None
    return _build_pack_payload(con, row, int(row["active_revision"]))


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
            r.valid_until AS valid_until,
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
        kp_status = str(row["kp_status"]) if row["kp_status"] is not None else "missing"
        has_active = bool(pack_id and kp_status == "active" and active_rev is not None and active_rev >= 1)
        items.append(
            {
                "subtopic_id": str(row["subtopic_id"]),
                "topic_id": str(row["topic_id"]),
                "topic_title": str(row["topic_title"]),
                "subtopic_title": str(row["subtopic_title"]),
                "has_active_pack": has_active,
                "status": kp_status,
                "pack_id": str(pack_id) if pack_id is not None else None,
                "active_revision": active_rev,
                "latest_revision": latest_rev,
                "updated_at": str(row["updated_at"]) if row["updated_at"] is not None else None,
                "claim_count": int(row["claim_count"] or 0),
                "valid_until": str(row["valid_until"]) if row["valid_until"] is not None else None,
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
            kp.active_revision AS active_revision
        FROM subtopics s
        JOIN topics t ON t.id = s.topic_id
        LEFT JOIN knowledge_packs kp ON kp.subtopic_id = s.id AND kp.subject_id = s.subject_id
        WHERE s.subject_id = ? AND s.id IN ({placeholders})
        """,
        [subject_id, *unique_targets],
    ).fetchall()
    by_id = {str(r["subtopic_id"]): r for r in rows}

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
        has_active = (
            row["kp_status"] == "active"
            and row["active_revision"] is not None
            and int(row["active_revision"]) >= 1
        )
        if not has_active:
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
        SELECT s.id, s.title, kp.status AS kp_status, kp.active_revision AS active_revision
        FROM subtopics s
        LEFT JOIN knowledge_packs kp ON kp.subtopic_id = s.id AND kp.subject_id = s.subject_id
        WHERE s.subject_id = ? AND s.topic_id = ?
        ORDER BY s.order_index ASC, s.id ASC
        """,
        (subject_id, first["topic_id"]),
    ).fetchall()
    sibling_unpacked = [
        {"id": str(r["id"]), "title": str(r["title"])}
        for r in sibling_rows
        if not (
            r["kp_status"] == "active"
            and r["active_revision"] is not None
            and int(r["active_revision"]) >= 1
        )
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


def validate_pack_draft(
    draft: Any,
    *,
    valid_source_ids: set[str],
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
            if not isinstance(src_ids, list) or not src_ids or not all(_non_empty_str(s) for s in src_ids):
                errors.append(f"[{label}] {cid_label}.source_ids must be a non-empty list of source IDs.")
            else:
                cleaned_srcs = {s.strip() for s in src_ids}
                if not cleaned_srcs.intersection(valid_source_ids):
                    errors.append(
                        f"[{label}] {cid_label}.source_ids {sorted(cleaned_srcs)} must include at least one valid registered/candidate source ID."
                    )

            locators = claim.get("locators")
            if not isinstance(locators, list) or len(locators) == 0:
                errors.append(f"[{label}] {cid_label}.locators must be a non-empty list.")
            elif not all(isinstance(loc, dict) or _non_empty_str(loc) for loc in locators):
                errors.append(f"[{label}] {cid_label}.locators entries must be objects or non-empty strings.")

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
    # Treat bare filesystem paths as local refs when no http scheme is present.
    if url_str.startswith("/") or "://" not in url_str:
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
        if existing is None:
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


def commit_research_batch(
    con: sqlite3.Connection,
    subject_id: str,
    *,
    packs: Sequence[dict[str, Any]],
    sources: Sequence[dict[str, Any]] = (),
    author: str = "agent:research",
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

            all_errors: list[str] = []
            for draft in packs:
                errs = validate_pack_draft(draft, valid_source_ids=valid_source_ids)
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
                    next_rev = 1

                pack_payload = dict(draft)
                pack_payload["schema_version"] = int(pack_payload.get("schema_version") or 1)
                pack_payload["pack_id"] = pack_id
                pack_payload["target"] = subtopic_id
                pack_payload["subtopic_id"] = subtopic_id
                pack_payload["revision"] = next_rev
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
                pack_payload["sources"] = pack_sources

                digest = _canonical_digest(pack_payload)
                revision_id = f"{pack_id}@r{next_rev}"
                valid_until = (
                    str(pack_payload["valid_until"]).strip()
                    if _non_empty_str(pack_payload.get("valid_until"))
                    else None
                )
                pack_author = str(pack_payload.get("author") or author)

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
                        created_at, reviewed_at, published_at, source_checksums_json, data_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?, '{}', ?)
                    """,
                    (
                        pack_id,
                        next_rev,
                        revision_id,
                        int(pack_payload["schema_version"]),
                        subtopic_id,
                        digest,
                        digest,
                        pack_author,
                        valid_until,
                        now_iso,
                        now_iso,
                        now_iso,
                        dump_json(pack_payload),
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
                        "content_digest": digest,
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
        except Exception:
            if use_savepoint:
                con.execute(f"ROLLBACK TO SAVEPOINT {sp_name}")
                con.execute(f"RELEASE SAVEPOINT {sp_name}")
            raise
