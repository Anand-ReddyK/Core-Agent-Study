"""Phase 2 live verification sidecar for completed `learn` assistant turns."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import dataclass
import json
import logging
from pathlib import Path
import re
from typing import Any
import uuid

import httpx
from langchain_core.messages import HumanMessage, SystemMessage

from app.db import connect_db, load_json, utc_now_iso
from app.domain.knowledge_packs import check_learn_readiness, get_pack_detail, is_pack_expired
from app.errors import ApiProblem
from app.features.live_study.session_policy import SessionMutation, mutate_session_row
from app.runtime._llm_json import dedupe_strs, extract_json_payload, extract_text_content
from app.runtime.chat_graph import ModelResolver

logger = logging.getLogger(__name__)

VERIFICATION_SESSION_SUFFIX = ":verification"
VERIFICATION_TAIL_HEADING = "## Source-Material Corrections From Previous Reply"
VERIFICATION_POINTERS_KEY = "verification_pointers"
VERIFICATION_TIMEOUT_SECONDS = 20.0
VALID_VERIFICATION_STATUSES = frozenset({"verified", "caution", "correction_needed"})
DEFAULT_CAUTION_NOTE = (
    "This turn may drift from the current source material; review the flagged claim."
)
DEFAULT_CAUTION_POINTER = (
    "Recheck the flagged claim against the current source material and restate it accurately."
)
DEFAULT_CORRECTION_NOTE = (
    "A claim in this turn appears unsupported by or contradicts the current source material."
)
DEFAULT_CORRECTION_POINTER = (
    "Correct the flagged claim in your next turn using the current source material and cited sources."
)
DEFAULT_VERIFIED_NOTE = "Verified against the current source material."
VERIFICATION_FAILURE_NOTES = {
    "RATE_LIMITED": "Live verification was rate limited by the provider; this reply was not checked.",
    "TIMEOUT": "Live verification timed out before checking this reply; this reply was not checked.",
    "INVALID_API_KEY": "Live verification could not authenticate with the provider; this reply was not checked.",
    "ENDPOINT_UNREACHABLE": "Live verification could not reach the provider endpoint; this reply was not checked.",
    "INVALID_OUTPUT": "Live verification returned an unusable response; this reply was not checked.",
    "VERIFIER_ERROR": "Live verification failed before checking this reply; this reply was not checked.",
}


_INTERNAL_WORDING_PATTERNS = (
    (re.compile(r"\bactive\s+knowledge[-\s]+packs?\b", re.IGNORECASE), "current source material"),
    (re.compile(r"\bknowledge[-\s]+packs?\b", re.IGNORECASE), "source material"),
    (re.compile(r"\btopic[-\s]+context\b", re.IGNORECASE), "source material"),
    (
        re.compile(r"\bfrozen[-\s]+(?:session[-\s]+)?prefix\b", re.IGNORECASE),
        "established lesson material",
    ),
    (re.compile(r"\bactive[-\s]+packs?\b", re.IGNORECASE), "current source material"),
    (re.compile(r"\bpacks?\b", re.IGNORECASE), "source material"),
)


def _preserve_leading_case(match: str, replacement: str) -> str:
    if match[:1].isupper() and replacement[:1].islower():
        return replacement[:1].upper() + replacement[1:]
    return replacement


def neutralize_source_material_wording(text: str) -> str:
    """Replace internal pack/context names with plain source-material wording."""
    neutral = str(text or "")
    for pattern, replacement in _INTERNAL_WORDING_PATTERNS:
        neutral = pattern.sub(
            lambda match, repl=replacement: _preserve_leading_case(match.group(0), repl),
            neutral,
        )
    return neutral


def format_verification_corrections(pointers: Sequence[dict[str, Any]] | None) -> str:
    """Render pending corrective pointers with neutral source-material wording."""
    if not pointers:
        return ""
    lines: list[str] = []
    for pointer in pointers:
        if not isinstance(pointer, dict):
            continue
        instruction = neutralize_source_material_wording(
            str(pointer.get("pointer") or pointer.get("note") or "").strip()
        )
        if not instruction:
            continue
        status = str(pointer.get("status") or "caution").strip()
        details: list[str] = []
        note = neutralize_source_material_wording(str(pointer.get("note") or "").strip())
        if note and note != instruction:
            details.append(f"note: {note}")
        claim_id = pointer.get("claim_id")
        if isinstance(claim_id, str) and claim_id.strip():
            details.append(f"claim_id: {claim_id.strip()}")
        source_ids = pointer.get("source_ids")
        if isinstance(source_ids, list) and source_ids:
            details.append(
                f"sources: {', '.join(str(s) for s in source_ids if str(s).strip())}"
            )
        locator = pointer.get("locator")
        if locator not in (None, "", [], {}):
            details.append(f"locator: {locator}")
        suffix = f" ({'; '.join(details)})" if details else ""
        lines.append(f"- [{status}] {instruction}{suffix}")
    if not lines:
        return ""
    return (
        f"{VERIFICATION_TAIL_HEADING}\n"
        "Your previous reply was checked against the current source material. "
        "Address these points transparently in this turn before continuing:\n"
        + "\n".join(lines)
    )


def build_verification_tail_messages(
    pointers: Sequence[dict[str, Any]] | None,
) -> list[HumanMessage]:
    """Build transient trailing model input for pending corrective pointers."""
    text = format_verification_corrections(pointers)
    if not text:
        return []
    return [HumanMessage(content=text)]


@dataclass(frozen=True)
class PackGrounding:
    """Active Knowledge Pack grounding text plus locator validation allowlists."""

    prompt_text: str
    targets: list[str]
    source_ids: frozenset[str]
    claim_ids: frozenset[str]
    locator_tokens: frozenset[str]

_VERIFIER_SYSTEM_PROMPT = (
    "You are the live verification sidecar for a `learn` interactive teaching agent.\n"
    "Compare ONLY the assistant turn against the source material claims, scope boundaries, "
    "misconceptions, locators, and registered sources provided below.\n"
    "Do not teach the learner and do not invent sources outside the provided material.\n"
    "Use plain source material wording in every learner-facing field. "
    "Never mention internal pack, context, prompt, or tool names in your output.\n"
    "Respond with ONLY a valid JSON object containing these keys:\n"
    '- "status": one of "verified", "caution", or "correction_needed"\n'
    '  (use "verified" for grounded in-scope claims, "caution" for minor imprecision or scope risk, '
    '"correction_needed" for a claim contradicting or unsupported by the source material)\n'
    '- "note": concise 1-2 sentence learner-facing note in neutral source material wording\n'
    '- "claim_id": relevant claim id from the provided source material or null\n'
    '- "source_ids": list of supporting registered source ids (empty when none)\n'
    '- "locator": supporting locator object/string or null\n'
    '- "pointer": concise corrective instruction for the teaching agent\'s next turn '
    'in neutral source material wording (only when caution or correction_needed; null when verified)\n'
)


def _unavailable_result(error_code: str) -> dict[str, Any]:
    return {
        "status": "unavailable",
        "note": VERIFICATION_FAILURE_NOTES.get(
            error_code, VERIFICATION_FAILURE_NOTES["VERIFIER_ERROR"]
        ),
        "pointer": None,
        "claim_id": None,
        "source_ids": [],
        "locator": None,
        "error_code": error_code,
    }


def _classify_verification_failure(exc: BaseException) -> str:
    status_code = getattr(exc, "status_code", None)
    if status_code is None:
        response = getattr(exc, "response", None)
        status_code = getattr(response, "status_code", None)
    lowered = str(exc).lower()

    if (
        isinstance(exc, TimeoutError)
        or exc.__class__.__name__ in {"APITimeoutError", "ReadTimeout", "ConnectTimeout"}
        or "timed out" in lowered
        or "timeout" in lowered
    ):
        return "TIMEOUT"
    if status_code == 429 or any(
        hint in lowered for hint in ("rate limit", "rate_limit", "too many requests")
    ):
        return "RATE_LIMITED"
    if status_code in {401, 403} or any(
        hint in lowered
        for hint in ("invalid api key", "invalid_api_key", "unauthorized", "authentication failed")
    ):
        return "INVALID_API_KEY"
    if (
        isinstance(exc, (httpx.RequestError, ConnectionError))
        or exc.__class__.__name__ in {"APIConnectionError"}
        or any(
            hint in lowered
            for hint in (
                "connection error",
                "connection refused",
                "unreachable",
                "connecterror",
                "name or service not known",
            )
        )
    ):
        return "ENDPOINT_UNREACHABLE"
    return "VERIFIER_ERROR"


def _normalize_string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return dedupe_strs(str(item) for item in value if isinstance(item, (str, int, float)))


def _locator_tokens(value: Any) -> list[str]:
    if isinstance(value, str):
        cleaned = value.strip().lower()
        return [cleaned] if cleaned else []
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return [str(value)]
    if isinstance(value, dict):
        tokens: list[str] = []
        for item in value.values():
            tokens.extend(_locator_tokens(item))
        return tokens
    if isinstance(value, list):
        tokens: list[str] = []
        for item in value:
            tokens.extend(_locator_tokens(item))
        return tokens
    return []


def _normalize_locator(
    value: Any,
    allowed_source_ids: frozenset[str],
    locator_tokens: frozenset[str],
) -> Any:
    if isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            return None
        lowered = cleaned.lower()
        if not any(
            source_id.lower() in lowered for source_id in allowed_source_ids
        ) and not any(token in lowered for token in locator_tokens if len(token) >= 2):
            return None
        return cleaned
    if isinstance(value, dict):
        source_id = value.get("source_id")
        if isinstance(source_id, str) and source_id.strip():
            if source_id.strip() not in allowed_source_ids:
                return None
        if not value:
            return None
        return json.loads(json.dumps(value, ensure_ascii=False))
    if isinstance(value, list):
        kept: list[Any] = []
        for item in value:
            normalized = _normalize_locator(item, allowed_source_ids, locator_tokens)
            if normalized is not None:
                kept.append(normalized)
        return kept or None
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
) -> PackGrounding | None:
    """Return active ready Knowledge Pack grounding and locator allowlists, or None."""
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
    declared_claim_ids: list[str] = []
    locator_tokens: list[str] = []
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
                claim_id = claim.get("claim_id")
                if isinstance(claim_id, str) and claim_id.strip():
                    declared_claim_ids.append(claim_id.strip())
                declared_source_ids.extend(_format_source_ids(claim.get("source_ids")))
                for locator in claim.get("locators") or []:
                    locator_tokens.extend(_locator_tokens(locator))
                    if isinstance(locator, dict):
                        source_id = locator.get("source_id")
                        if isinstance(source_id, str) and source_id.strip():
                            declared_source_ids.append(source_id.strip())
    if not pack_details:
        return None

    declared_source_ids = dedupe_strs(declared_source_ids)
    declared_claim_ids = dedupe_strs(declared_claim_ids)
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
        lines.append("- No source ids declared in the source material.")

    return PackGrounding(
        prompt_text="\n".join(lines),
        targets=list(targets),
        source_ids=frozenset(declared_source_ids),
        claim_ids=frozenset(declared_claim_ids),
        locator_tokens=frozenset(locator_tokens),
    )


def _mutate_session_data(
    db_path: Path,
    session_id: str,
    mutator: Callable[[dict[str, Any]], Any],
) -> None:
    """Run an atomic JSON data_json read-modify-write on a session row."""

    def mutate(data: dict[str, Any], _row: Any, _con: Any) -> SessionMutation:
        return SessionMutation(result=mutator(data))

    try:
        mutate_session_row(db_path, session_id, mutate, raise_if_missing=False)
    except Exception:
        logger.warning(
            "Failed to update session data for session %s",
            session_id,
            exc_info=True,
        )


def _persist_verification_pointer(
    db_path: Path,
    session_id: str,
    pointer: dict[str, Any],
) -> None:
    pointer_id = uuid.uuid4().hex

    def append_pointer(data: dict[str, Any]) -> None:
        existing = data.get(VERIFICATION_POINTERS_KEY)
        pointers = list(existing) if isinstance(existing, list) else []
        pointers.append({**pointer, "id": pointer_id})
        data[VERIFICATION_POINTERS_KEY] = pointers[-10:]

    _mutate_session_data(db_path, session_id, append_pointer)


def peek_verification_pointers(
    db_path: Path,
    session_id: str,
) -> list[dict[str, Any]]:
    """Read pending corrective pointers without consuming them."""
    if not session_id:
        return []
    with closing(connect_db(db_path)) as con:
        row = con.execute(
            "SELECT data_json FROM sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
    if row is None:
        return []
    data = load_json(row["data_json"], {})
    if not isinstance(data, dict):
        return []
    raw = data.get(VERIFICATION_POINTERS_KEY)
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, dict)]


def consume_verification_pointers(
    db_path: Path,
    session_id: str,
    pointer_ids: Sequence[str],
) -> None:
    """Consume only corrective pointers that were supplied to the tutor."""
    if not session_id:
        return
    consumed = {str(pointer_id) for pointer_id in pointer_ids if str(pointer_id).strip()}
    if not consumed:
        return

    def pop_pointers(data: dict[str, Any]) -> None:
        raw = data.get(VERIFICATION_POINTERS_KEY)
        if not isinstance(raw, list):
            return
        remaining = [
            item
            for item in raw
            if not (isinstance(item, dict) and str(item.get("id") or "") in consumed)
        ]
        if remaining:
            data[VERIFICATION_POINTERS_KEY] = remaining
        else:
            data.pop(VERIFICATION_POINTERS_KEY, None)

    _mutate_session_data(db_path, session_id, pop_pointers)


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

    Returns a normalized verification payload, an unavailable payload with safe
    diagnostics when the verifier fails, or None when verification is not applicable.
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

    grounding_text = grounding.prompt_text
    effective_targets = grounding.targets
    messages = [
        SystemMessage(content=_VERIFIER_SYSTEM_PROMPT),
        HumanMessage(
            content=(
                "## Source Material Grounding (internal)\n"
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
    except Exception as exc:
        error_code = _classify_verification_failure(exc)
        logger.warning(
            "Live verification failed for session %s with %s",
            session_id,
            error_code,
        )
        return _unavailable_result(error_code)

    parsed = extract_json_payload(extract_text_content(response), expect_dict=True)
    if not isinstance(parsed, dict):
        logger.warning(
            "Live verification output was not valid JSON for session %s",
            session_id,
        )
        return _unavailable_result("INVALID_OUTPUT")

    status = str(parsed.get("status") or "").strip().lower()
    if status not in VALID_VERIFICATION_STATUSES:
        logger.warning(
            "Live verification returned invalid status for session %s",
            session_id,
        )
        return _unavailable_result("INVALID_OUTPUT")

    note = neutralize_source_material_wording(
        str(parsed.get("note") or parsed.get("message") or "").strip()
    )
    raw_pointer = neutralize_source_material_wording(
        str(parsed.get("pointer") or "").strip()
    )
    pointer: str | None = None
    if status != "verified":
        pointer = raw_pointer or note or None
        if not note and not pointer:
            default_note = (
                DEFAULT_CORRECTION_NOTE
                if status == "correction_needed"
                else DEFAULT_CAUTION_NOTE
            )
            default_pointer = (
                DEFAULT_CORRECTION_POINTER
                if status == "correction_needed"
                else DEFAULT_CAUTION_POINTER
            )
            note = default_note
            pointer = default_pointer
        elif not note and pointer:
            note = pointer
    if not note and status == "verified":
        note = DEFAULT_VERIFIED_NOTE

    raw_claim_id = parsed.get("claim_id")
    claim_id = (
        str(raw_claim_id).strip()
        if isinstance(raw_claim_id, (str, int, float))
        and str(raw_claim_id).strip() in grounding.claim_ids
        else None
    )
    source_ids = [
        source_id
        for source_id in _normalize_string_list(parsed.get("source_ids"))
        if source_id in grounding.source_ids
    ]
    locator = _normalize_locator(
        parsed.get("locator") if "locator" in parsed else parsed.get("source_locator"),
        grounding.source_ids,
        grounding.locator_tokens,
    )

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
