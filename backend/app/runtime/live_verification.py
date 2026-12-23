"""Phase 2 live verification sidecar for completed `learn` assistant turns."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from contextlib import closing
import json
import logging
from pathlib import Path
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

from app.db import connect_db, dump_json, load_json, utc_now_iso
from app.domain.knowledge_packs import check_learn_readiness, get_pack_detail, is_pack_expired
from app.errors import ApiProblem
from app.runtime._llm_json import dedupe_strs, extract_json_payload, extract_text_content
from app.runtime.chat_graph import ModelResolver

logger = logging.getLogger(__name__)

VERIFICATION_SESSION_SUFFIX = ":verification"
VERIFICATION_POINTERS_KEY = "verification_pointers"
VERIFICATION_TIMEOUT_SECONDS = 20.0
VALID_VERIFICATION_STATUSES = frozenset({"verified", "caution", "correction_needed"})

_VERIFIER_SYSTEM_PROMPT = (
    "You are the live verification sidecar for a `learn` interactive teaching agent.\n"
    "Compare ONLY the assistant turn against the Active Knowledge Pack claims, scope boundaries, "
    "misconceptions, locators, and registered sources provided below.\n"
    "Do not teach the learner and do not invent sources outside the pack.\n"
    "Respond with ONLY a valid JSON object containing these keys:\n"
    '- "status": one of "verified", "caution", or "correction_needed"\n'
    '  (use "verified" for grounded in-scope claims, "caution" for minor imprecision or scope risk, '
    '"correction_needed" for a claim contradicting or unsupported by the pack)\n'
    '- "note": concise 1-2 sentence learner-facing note\n'
    '- "claim_id": relevant Knowledge Pack claim_id or null\n'
    '- "source_ids": list of supporting registered source ids (empty when none)\n'
    '- "locator": supporting locator object/string or null\n'
    '- "pointer": concise corrective instruction for the teaching agent\'s next turn '
    '(only when caution or correction_needed; null when verified)\n'
)


def _normalize_string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return dedupe_strs(str(item) for item in value if isinstance(item, (str, int, float)))


def _normalize_locator(value: Any) -> Any:
    if isinstance(value, str):
        cleaned = value.strip()
        return cleaned or None
    if isinstance(value, (dict, list)):
        return json.loads(json.dumps(value, ensure_ascii=False))
    return None


def _format_source_ids(value: Any) -> list[str]:
    ids: list[str] = []
    if not isinstance(value, list):
        return ids
    for item in value:
        if isinstance(item, str) and item.strip():
            ids.append(item.strip())
        elif isinstance(item, dict):
            raw_id = item.get("id") or item.get("source_id")
            if isinstance(raw_id, str) and raw_id.strip():
                ids.append(raw_id.strip())
    return dedupe_strs(ids)


def _build_pack_grounding(
    con,
    subject_id: str,
    targets: Sequence[str],
) -> tuple[str, list[str]] | None:
    """Return (prompt_text, targets) for active ready Knowledge Packs, or None when none apply."""
    if not targets:
        return None
    try:
        readiness = check_learn_readiness(con, subject_id, targets)
    except ApiProblem:
        return None
    if not readiness.get("ready"):
        return None

    pack_details: list[dict[str, Any]] = []
    declared_source_ids: list[str] = []
    for subtopic_id in targets:
        detail = get_pack_detail(con, subject_id, subtopic_id)
        if detail is None:
            continue
        if is_pack_expired(detail.get("valid_until")):
            continue
        pack_body = detail.get("pack") if isinstance(detail.get("pack"), dict) else {}
        pack_details.append(detail)
        declared_source_ids.extend(_format_source_ids(pack_body.get("sources")))
        for claim in detail.get("claims") or []:
            if isinstance(claim, dict):
                declared_source_ids.extend(_format_source_ids(claim.get("source_ids")))
                for locator in claim.get("locators") or []:
                    if isinstance(locator, dict):
                        source_id = locator.get("source_id")
                        if isinstance(source_id, str) and source_id.strip():
                            declared_source_ids.append(source_id.strip())
    if not pack_details:
        return None

    declared_source_ids = dedupe_strs(declared_source_ids)
    sources_by_id: dict[str, dict[str, Any]] = {}
    if declared_source_ids:
        placeholders = ",".join("?" for _ in declared_source_ids)
        rows = con.execute(
            f"""
            SELECT id, title, url, authority_type, evidence_quality, status, data_json
            FROM sources
            WHERE id IN ({placeholders})
            """,
            declared_source_ids,
        ).fetchall()
        for row in rows:
            data = load_json(row["data_json"], {})
            sources_by_id[str(row["id"])] = {
                "id": str(row["id"]),
                "title": str(row["title"] or ""),
                "url": row["url"],
                "authority_type": str(row["authority_type"] or ""),
                "evidence_quality": str(row["evidence_quality"] or ""),
                "status": str(row["status"] or ""),
                "data": data if isinstance(data, dict) else {},
            }

    lines: list[str] = []
    for detail in pack_details:
        pack_body = detail.get("pack") if isinstance(detail.get("pack"), dict) else {}
        title = str(pack_body.get("title") or detail.get("subtopic_id") or "")
        lines.append(
            f"### Subtopic {detail.get('subtopic_id')} — Pack {detail.get('pack_id')} "
            f"(rev {detail.get('revision')}, status={detail.get('status')})"
        )
        lines.append(f"Title: {title}")
        version_scope = str(pack_body.get("version_scope") or "").strip()
        if version_scope:
            lines.append(f"Version/scope boundary: {version_scope}")
        if pack_body.get("outcomes"):
            lines.append(f"Outcomes: {json.dumps(pack_body.get('outcomes'), ensure_ascii=False)}")
        declared = _format_source_ids(pack_body.get("sources"))
        if declared:
            lines.append(f"Declared pack sources: {', '.join(declared)}")
        lines.append("Claims:")
        for claim in detail.get("claims") or []:
            if not isinstance(claim, dict):
                continue
            lines.append(
                f"- [{claim.get('claim_id')}] ({claim.get('claim_type')}) {claim.get('statement')}"
            )
            scope = claim.get("scope")
            if scope:
                lines.append(
                    f"  claim scope: {json.dumps(scope, ensure_ascii=False)}"
                )
            claim_sources = _format_source_ids(claim.get("source_ids"))
            if claim_sources:
                lines.append(f"  source_ids: {', '.join(claim_sources)}")
            if claim.get("locators"):
                lines.append(
                    f"  locators: {json.dumps(claim.get('locators'), ensure_ascii=False)}"
                )
        misconceptions = pack_body.get("misconceptions") or []
        if misconceptions:
            lines.append("Known misconceptions to watch for:")
            for item in misconceptions:
                if isinstance(item, dict):
                    lines.append(
                        f"- Myth: {item.get('misconception', '')} -> Correction: {item.get('correction', '')}"
                    )

    lines.append("")
    lines.append("Registered source scope:")
    if declared_source_ids:
        for source_id in declared_source_ids:
            source = sources_by_id.get(source_id)
            if source is None:
                lines.append(f"- {source_id} (unregistered pack source id)")
                continue
            parts = [f"- {source_id}: {source['title'] or '(untitled)'}"]
            if source.get("url"):
                parts.append(f"url={source['url']}")
            if source.get("authority_type"):
                parts.append(f"authority={source['authority_type']}")
            if source.get("status"):
                parts.append(f"status={source['status']}")
            data = source.get("data") if isinstance(source.get("data"), dict) else {}
            for key in ("snippet", "local_path", "excerpt"):
                value = data.get(key)
                if isinstance(value, str) and value.strip():
                    parts.append(f"{key}={value.strip()}")
            lines.append(" | ".join(parts))
    else:
        lines.append("- No source ids declared in the active Knowledge Pack.")

    return "\n".join(lines), list(targets)


def _persist_verification_pointer(
    db_path: Path,
    session_id: str,
    pointer: dict[str, Any],
) -> None:
    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        try:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute(
                "SELECT data_json FROM sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
            if row is None:
                con.rollback()
                return
            data = load_json(row["data_json"], {})
            if not isinstance(data, dict):
                data = {}
            existing = data.get(VERIFICATION_POINTERS_KEY)
            pointers = list(existing) if isinstance(existing, list) else []
            pointers.append(pointer)
            data[VERIFICATION_POINTERS_KEY] = pointers[-10:]
            con.execute(
                "UPDATE sessions SET data_json = ?, updated_at = ? WHERE id = ?",
                (dump_json(data), now_iso, session_id),
            )
            con.commit()
        except Exception:
            if con.in_transaction:
                con.rollback()
            logger.warning(
                "Failed to persist verification pointer for session %s",
                session_id,
                exc_info=True,
            )


def consume_verification_pointers(
    db_path: Path,
    session_id: str,
) -> list[dict[str, Any]]:
    """Atomically read and clear pending corrective pointers for the next learn turn."""
    if not session_id:
        return []
    with closing(connect_db(db_path)) as con:
        try:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute(
                "SELECT data_json FROM sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
            if row is None:
                con.rollback()
                return []
            data = load_json(row["data_json"], {})
            if not isinstance(data, dict):
                con.rollback()
                return []
            raw = data.pop(VERIFICATION_POINTERS_KEY, [])
            if isinstance(raw, list) and raw:
                con.execute(
                    "UPDATE sessions SET data_json = ?, updated_at = ? WHERE id = ?",
                    (dump_json(data), utc_now_iso(), session_id),
                )
            con.commit()
            if not isinstance(raw, list):
                return []
            return [item for item in raw if isinstance(item, dict)]
        except Exception:
            if con.in_transaction:
                con.rollback()
            logger.warning(
                "Failed to consume verification pointers for session %s",
                session_id,
                exc_info=True,
            )
            return []


async def verify_learn_turn(
    db_path: Path,
    session_id: str,
    *,
    assistant_text: str,
    subject_id: str | None = None,
    subtopic_ids: Sequence[str] | None = None,
    provider_id: str | None = None,
    model_id: str | None = None,
    model_resolver: ModelResolver | None = None,
    timeout: float | None = None,
) -> dict[str, Any] | None:
    """Verify one completed learn turn against the active Knowledge Pack and sources.

    Returns a normalized verification payload, or None when verification is not applicable,
    the verifier output is invalid, or the verifier call fails/times out.
    """
    text = (assistant_text or "").strip()
    if not text or not session_id:
        return None

    with closing(connect_db(db_path)) as con:
        row = con.execute(
            "SELECT id, subject_id, mode, targets_json, provider_id, model_id FROM sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
        if row is None:
            return None
        resolved_subject_id = subject_id or (str(row["subject_id"]) if row["subject_id"] else None)
        if not resolved_subject_id:
            return None
        raw_targets = load_json(row["targets_json"], [])
        resolved_targets = (
            [str(item) for item in subtopic_ids if str(item).strip()]
            if subtopic_ids is not None
            else [str(item) for item in raw_targets if str(item).strip()]
            if isinstance(raw_targets, list)
            else []
        )
        grounding = _build_pack_grounding(con, resolved_subject_id, resolved_targets)
        effective_provider_id = (provider_id or row["provider_id"] or "").strip() or None
        effective_model_id = (model_id or row["model_id"] or "").strip() or None

    if grounding is None or model_resolver is None:
        return None
    if not effective_provider_id or not effective_model_id:
        return None

    grounding_text, effective_targets = grounding
    messages = [
        SystemMessage(content=_VERIFIER_SYSTEM_PROMPT),
        HumanMessage(
            content=(
                "## Active Knowledge Pack Grounding\n"
                f"{grounding_text}\n\n"
                "## Assistant Turn to Verify\n"
                f"{text}"
            )
        ),
    ]

    try:
        model = model_resolver(
            effective_provider_id,
            effective_model_id,
            f"{session_id}{VERIFICATION_SESSION_SUFFIX}",
        )
        response = await asyncio.wait_for(
            model.ainvoke(messages),
            timeout=timeout if timeout is not None else VERIFICATION_TIMEOUT_SECONDS,
        )
    except Exception:
        logger.warning(
            "Live verification model call failed for session %s; skipping verification",
            session_id,
            exc_info=True,
        )
        return None

    parsed = extract_json_payload(extract_text_content(response), expect_dict=True)
    if not isinstance(parsed, dict):
        logger.warning(
            "Live verification output was not valid JSON for session %s; skipping verification",
            session_id,
        )
        return None

    status = str(parsed.get("status") or "").strip().lower()
    if status not in VALID_VERIFICATION_STATUSES:
        logger.warning(
            "Live verification returned invalid status %r for session %s; skipping verification",
            status,
            session_id,
        )
        return None

    note = str(parsed.get("note") or parsed.get("message") or "").strip()
    raw_pointer = str(parsed.get("pointer") or "").strip()
    pointer: str | None = None
    if status != "verified":
        pointer = raw_pointer or note or None
        if not note and pointer:
            note = pointer
    if not note and status == "verified":
        note = "Verified against the active Knowledge Pack."

    raw_claim_id = parsed.get("claim_id")
    claim_id = (
        str(raw_claim_id).strip()
        if isinstance(raw_claim_id, (str, int, float)) and str(raw_claim_id).strip()
        else None
    )
    source_ids = _normalize_string_list(parsed.get("source_ids"))
    locator = _normalize_locator(parsed.get("locator") if "locator" in parsed else parsed.get("source_locator"))

    result: dict[str, Any] = {
        "status": status,
        "note": note,
        "pointer": pointer,
        "claim_id": claim_id,
        "source_ids": source_ids,
        "locator": locator,
    }
    if pointer:
        _persist_verification_pointer(
            db_path,
            session_id,
            {
                "status": status,
                "note": note,
                "pointer": pointer,
                "claim_id": claim_id,
                "source_ids": source_ids,
                "locator": locator,
                "subtopic_ids": effective_targets,
                "created_at": utc_now_iso(),
            },
        )
    return result
