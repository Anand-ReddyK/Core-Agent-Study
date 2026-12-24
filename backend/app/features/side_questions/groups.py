"""Durable Side Question grouping, quote metadata, freeze rules, and title helper."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import closing
import json
import logging
from pathlib import Path
import re
import sqlite3
from typing import Any
import uuid

from langchain_core.messages import HumanMessage, SystemMessage

from app.db import connect_db, dump_json, load_json, utc_now_iso
from app.errors import ApiProblem
from app.features.live_study.session_policy import SessionMutation, mutate_session_row
from app.runtime._llm_json import extract_text_content

logger = logging.getLogger(__name__)

SIDE_QUESTION_GROUPS_KEY = "side_question_groups"
SIDE_QUESTION_TITLE_SETTING_KEY = "side_question_title_model"
_SIDE_QUESTION_GROUP_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_QUOTE_MAX_CHARS = 16_000
_TITLE_MAX_CHARS = 90
SIDE_QUESTION_TITLE_TIMEOUT_SECONDS = 10.0

_TITLE_SYSTEM_PROMPT = (
    "You name a learner's side question for a study chat sidebar. "
    "Return only a concise title of at most 8 words, without quotes, markdown, or punctuation at the ends."
)


def _row_data(raw_json: str | None) -> dict[str, Any]:
    raw = load_json(raw_json, {})
    return raw if isinstance(raw, dict) else {}


def derive_side_question_title(question: str, quote_text: str | None = None) -> str:
    """Deterministic fallback title derived from the learner's question, no model call."""
    source = " ".join((question or "").split()).strip()
    if not source and quote_text:
        source = " ".join((quote_text or "").split()).strip()
    if not source:
        return "Side question"
    source = source.strip("\"'` ")
    words = source.split(" ")
    title = " ".join(words[:8]).strip()
    if len(title) > 60:
        title = title[:57].rstrip() + "…"
    return title or "Side question"


def build_side_question_model_content(question: str, quote: dict[str, Any] | None) -> str:
    """Model-facing learner turn for a side detour while storage keeps the raw question."""
    lines = [
        "[Side question — a detour inside the same study conversation. "
        "Keep the same tutor context and tools, answer this question, and stay ready to return to the main lesson.]"
    ]
    quote_text = ""
    if isinstance(quote, dict):
        quote_text = str(quote.get("text") or "").strip()
    if quote_text:
        quoted = "\n".join(f"> {line}" for line in quote_text.splitlines() or [quote_text])
        lines.extend(["Quoted from the conversation:", quoted, ""])
    lines.append(f"Learner's side question: {question.strip()}")
    return "\n".join(lines)


def requested_side_question(body: Any) -> dict[str, Any] | None:
    """Normalize supported side-question request shapes; None means main turn.

    A top-level ``quote`` alone is main-chat quoting metadata, not a side question.
    """
    nested = getattr(body, "side_question", None)
    top_quote = getattr(body, "quote", None)
    top_group_id = getattr(body, "side_question_group_id", None)
    if nested is None and top_group_id is None:
        return None
    if nested is not None:
        group_id = getattr(nested, "group_id", None)
        quote = getattr(nested, "quote", None)
    else:
        group_id = top_group_id
        quote = top_quote
    return {
        "group_id": str(group_id).strip() if group_id is not None and str(group_id).strip() else None,
        "quote": quote,
    }


def _quote_text(raw_quote: Any) -> str:
    if isinstance(raw_quote, str):
        return raw_quote.strip()
    if isinstance(raw_quote, dict) or hasattr(raw_quote, "model_dump"):
        payload = raw_quote.model_dump() if hasattr(raw_quote, "model_dump") else raw_quote
        if isinstance(payload, dict):
            raw_text = payload.get("text")
            return raw_text.strip() if isinstance(raw_text, str) else ""
    return ""


def build_quoted_main_content(message: str, quote: dict[str, Any] | None) -> str:
    """Model-facing learner turn for a main-chat reply quoting prior conversation text."""
    quote_text = str((quote or {}).get("text") or "").strip()
    if not quote_text:
        return message
    quoted = "\n".join(f"> {line}" for line in quote_text.splitlines() or [quote_text])
    return f"Quoted from the conversation:\n{quoted}\n\n{message}"


def normalize_side_question_quote(
    db_path: Path,
    session_id: str,
    raw_quote: Any,
) -> dict[str, Any] | None:
    """Validate and persist-shape a quote (whole reply text or selection) for a side turn."""
    if raw_quote is None:
        return None
    turn_id: str | None = None
    if isinstance(raw_quote, str):
        text = raw_quote.strip()
    elif isinstance(raw_quote, dict) or hasattr(raw_quote, "model_dump"):
        payload = raw_quote.model_dump() if hasattr(raw_quote, "model_dump") else raw_quote
        if not isinstance(payload, dict):
            raise ApiProblem(400, "SIDE_QUESTION_VALIDATION_ERROR", "Quote must be text or an object with text.")
        raw_text = payload.get("text")
        text = raw_text.strip() if isinstance(raw_text, str) else ""
        raw_turn_id = payload.get("turn_id")
        turn_id = str(raw_turn_id).strip() if raw_turn_id is not None and str(raw_turn_id).strip() else None
    else:
        raise ApiProblem(400, "SIDE_QUESTION_VALIDATION_ERROR", "Quote must be text or an object with text.")
    if not text:
        raise ApiProblem(400, "SIDE_QUESTION_VALIDATION_ERROR", "Quote text must not be empty.", field="quote")
    if len(text) > _QUOTE_MAX_CHARS:
        raise ApiProblem(400, "SIDE_QUESTION_VALIDATION_ERROR", "Quote text is too long.", field="quote")
    if turn_id is not None:
        with closing(connect_db(db_path)) as con:
            row = con.execute(
                "SELECT 1 FROM session_turns WHERE id = ? AND session_id = ?",
                (turn_id, session_id),
            ).fetchone()
        if row is None:
            raise ApiProblem(
                404,
                "SIDE_QUESTION_QUOTE_TURN_NOT_FOUND",
                f"Quoted turn '{turn_id}' was not found in session '{session_id}'.",
                field="quote",
            )
    return {"text": text, "turn_id": turn_id}


def _mutate_groups(
    db_path: Path,
    session_id: str,
    mutator: Callable[[dict[str, Any]], Any],
) -> Any:
    def mutate(
        data: dict[str, Any],
        _row: sqlite3.Row,
        _con: sqlite3.Connection,
    ) -> SessionMutation:
        raw_groups = data.get(SIDE_QUESTION_GROUPS_KEY)
        groups = raw_groups if isinstance(raw_groups, dict) else {}
        result = mutator(groups)
        data[SIDE_QUESTION_GROUPS_KEY] = groups
        return SessionMutation(result=result)

    return mutate_session_row(
        db_path,
        session_id,
        mutate,
        raise_if_missing=True,
    )


def _public_group(group_id: str, record: dict[str, Any], *, session_status: str | None = None) -> dict[str, Any]:
    frozen_at = record.get("frozen_at")
    quote = record.get("quote") if isinstance(record.get("quote"), dict) else None
    return {
        "id": group_id,
        "title": str(record.get("title") or "Side question"),
        "title_source": str(record.get("title_source") or "derived"),
        "quote": quote,
        "anchor_turn_id": record.get("anchor_turn_id"),
        "created_at": str(record.get("created_at") or ""),
        "frozen_at": str(frozen_at) if frozen_at else None,
        "frozen": bool(frozen_at),
        "frozen_by_turn_id": record.get("frozen_by_turn_id"),
        "status": "frozen" if frozen_at else "open",
    }


def list_side_question_groups(data_json: str | dict[str, Any] | None, *, session_status: str | None = None) -> list[dict[str, Any]]:
    data = _row_data(data_json) if isinstance(data_json, str) or data_json is None else data_json
    raw_groups = data.get(SIDE_QUESTION_GROUPS_KEY)
    if not isinstance(raw_groups, dict):
        return []
    groups = [
        _public_group(str(group_id), record, session_status=session_status)
        for group_id, record in raw_groups.items()
        if isinstance(record, dict)
    ]
    groups.sort(key=lambda item: (item["created_at"], item["id"]))
    return groups


def prepare_side_question_group(
    db_path: Path,
    session_id: str,
    *,
    group_id: str | None,
    quote: dict[str, Any] | None,
    question: str,
) -> tuple[dict[str, Any], bool]:
    """Register a new open side-question group or validate continuation of an open one."""
    requested_id = (group_id or "").strip() or None
    if requested_id is not None and not _SIDE_QUESTION_GROUP_ID_RE.match(requested_id):
        raise ApiProblem(
            400,
            "SIDE_QUESTION_VALIDATION_ERROR",
            "Side question group id must match ^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$.",
            field="group_id",
        )

    def mutate(groups: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        resolved_id = requested_id or f"sq-{uuid.uuid4().hex[:12]}"
        existing = groups.get(resolved_id)
        if isinstance(existing, dict):
            if existing.get("frozen_at"):
                raise ApiProblem(
                    409,
                    "SIDE_QUESTION_FROZEN",
                    "This side question is read-only because the main conversation moved on.",
                )
            if quote is not None and not isinstance(existing.get("quote"), dict):
                existing["quote"] = quote
                existing["anchor_turn_id"] = quote.get("turn_id")
            return _public_group(resolved_id, existing), False
        now = utc_now_iso()
        record: dict[str, Any] = {
            "id": resolved_id,
            "title": derive_side_question_title(question, (quote or {}).get("text")),
            "title_source": "derived",
            "quote": quote,
            "anchor_turn_id": (quote or {}).get("turn_id"),
            "created_at": now,
            "frozen_at": None,
            "frozen_by_turn_id": None,
        }
        groups[resolved_id] = record
        return _public_group(resolved_id, record), True

    return _mutate_groups(db_path, session_id, mutate)


def update_side_question_group_title(
    db_path: Path,
    session_id: str,
    group_id: str,
    title: str,
    *,
    source: str = "model",
) -> dict[str, Any] | None:
    cleaned = " ".join((title or "").split()).strip("\"'`#* ")
    if not cleaned:
        return None
    if len(cleaned) > _TITLE_MAX_CHARS:
        cleaned = cleaned[: _TITLE_MAX_CHARS - 1].rstrip() + "…"

    def mutate(groups: dict[str, Any]) -> dict[str, Any] | None:
        record = groups.get(group_id)
        if not isinstance(record, dict):
            return None
        if record.get("frozen_at"):
            return None
        record["title"] = cleaned
        record["title_source"] = source
        return _public_group(group_id, record)

    return _mutate_groups(db_path, session_id, mutate)


def freeze_side_question_groups(
    db_path: Path,
    session_id: str,
    *,
    frozen_by_turn_id: str | None = None,
) -> list[str]:
    now = utc_now_iso()

    def mutate(groups: dict[str, Any]) -> list[str]:
        frozen: list[str] = []
        for group_id, record in groups.items():
            if not isinstance(record, dict) or record.get("frozen_at"):
                continue
            record["frozen_at"] = now
            record["frozen_by_turn_id"] = frozen_by_turn_id
            frozen.append(str(group_id))
        return frozen

    return _mutate_groups(db_path, session_id, mutate)


def side_turn_metadata(group_id: str, quote: dict[str, Any] | None) -> dict[str, Any]:
    metadata: dict[str, Any] = {"side_question_group_id": group_id}
    if quote is not None:
        metadata["quote"] = quote
    return metadata


def resume_side_question_metadata(db_path: Path, session_id: str) -> dict[str, Any]:
    """Carry side grouping across an interrupt resume so the resumed reply stays grouped."""
    with closing(connect_db(db_path)) as con:
        row = con.execute(
            "SELECT metadata_json FROM session_turns WHERE session_id = ? ORDER BY position DESC LIMIT 1",
            (session_id,),
        ).fetchone()
    if row is None:
        return {}
    meta = _row_data(row["metadata_json"])
    group_id = meta.get("side_question_group_id")
    if not isinstance(group_id, str) or not group_id.strip():
        return {}
    result: dict[str, Any] = {"side_question_group_id": group_id.strip()}
    if isinstance(meta.get("quote"), dict):
        result["quote"] = meta["quote"]
    return result


def _parse_sse_frame(frame: str) -> tuple[str, dict[str, Any] | None]:
    event_name = ""
    data_lines: list[str] = []
    for line in frame.splitlines():
        if line.startswith("event:"):
            event_name = line[len("event:") :].strip()
        elif line.startswith("data:"):
            data_lines.append(line[len("data:") :].strip())
    if not event_name or not data_lines:
        return event_name, None
    try:
        parsed = json.loads("\n".join(data_lines))
    except json.JSONDecodeError:
        return event_name, None
    return event_name, parsed if isinstance(parsed, dict) else None


async def freeze_after_successful_main_stream(
    frames: AsyncIterator[str],
    *,
    db_path: Path,
    session_id: str,
    frozen_by_turn_id: str | None = None,
) -> AsyncIterator[str]:
    """Freeze open side detours only when a main send completes without error/abort."""
    saw_error = False
    async for frame in frames:
        event_name, payload = _parse_sse_frame(frame)
        if event_name == "error":
            saw_error = True
        elif event_name == "done":
            aborted = bool((payload or {}).get("aborted"))
            if not saw_error and not aborted:
                await asyncio.to_thread(
                    freeze_side_question_groups,
                    db_path,
                    session_id,
                    frozen_by_turn_id=frozen_by_turn_id,
                )
        yield frame


def get_side_question_title_settings(db_path: Path) -> dict[str, Any]:
    with closing(connect_db(db_path)) as con:
        row = con.execute(
            "SELECT value FROM meta WHERE key = ?",
            (SIDE_QUESTION_TITLE_SETTING_KEY,),
        ).fetchone()
    if row is None:
        return {"provider_id": None, "model_id": None, "configured": False}
    parsed = load_json(row["value"], {})
    if not isinstance(parsed, dict):
        parsed = {}
    provider_id = parsed.get("provider_id") if isinstance(parsed.get("provider_id"), str) else None
    model_id = parsed.get("model_id") if isinstance(parsed.get("model_id"), str) else None
    provider_id = provider_id.strip() if provider_id and provider_id.strip() else None
    model_id = model_id.strip() if model_id and model_id.strip() else None
    return {
        "provider_id": provider_id,
        "model_id": model_id,
        "configured": bool(provider_id and model_id),
    }


def set_side_question_title_settings(
    db_path: Path,
    *,
    provider_id: str | None,
    model_id: str | None,
) -> dict[str, Any]:
    now = utc_now_iso()
    payload = {"provider_id": provider_id, "model_id": model_id}
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute(
                """
                INSERT INTO meta (key, value, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (SIDE_QUESTION_TITLE_SETTING_KEY, dump_json(payload), now),
            )
    return get_side_question_title_settings(db_path)


async def generate_side_question_title(
    model_resolver: Callable[[str, str, str], Any],
    *,
    provider_id: str,
    model_id: str,
    session_id: str,
    question: str,
    quote_text: str | None = None,
    timeout: float = SIDE_QUESTION_TITLE_TIMEOUT_SECONDS,
) -> str | None:
    """Use the configured title model; never fail or stall the side turn when it is unavailable."""
    prompt_lines = [f"Question: {question.strip()}"]
    if quote_text:
        prompt_lines.append(f"Quoted context: {quote_text.strip()}")
    try:
        model = model_resolver(provider_id, model_id, f"{session_id}:title")
        response = await asyncio.wait_for(
            model.ainvoke(
                [
                    SystemMessage(content=_TITLE_SYSTEM_PROMPT),
                    HumanMessage(content="\n".join(prompt_lines)),
                ]
            ),
            timeout=timeout,
        )
        raw = " ".join(extract_text_content(response).split()).strip()
    except Exception:
        logger.warning(
            "Side-question title helper failed for session %s; using derived title",
            session_id,
            exc_info=True,
        )
        return None
    if not raw:
        return None
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    candidate = lines[0] if lines else raw
    for prefix in ("Title:", "title:"):
        if candidate.startswith(prefix):
            candidate = candidate[len(prefix) :].strip()
    candidate = candidate.strip("\"'`#* ")
    if not candidate:
        return None
    if len(candidate) > _TITLE_MAX_CHARS:
        candidate = candidate[: _TITLE_MAX_CHARS - 1].rstrip() + "…"
    return candidate
