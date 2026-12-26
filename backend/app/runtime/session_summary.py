"""Post-session compact Session Summary generation and persistence."""

from __future__ import annotations

from collections.abc import Sequence
from contextlib import closing
import logging
from pathlib import Path
import sqlite3
from typing import Any
import uuid

from langchain_core.messages import HumanMessage, SystemMessage

from app.db import connect_db, dump_json, load_json, utc_now_iso
from app.errors import ApiProblem
from app.runtime._llm_json import dedupe_strs, extract_json_payload, extract_text_content
from app.runtime.chat_graph import ModelResolver

logger = logging.getLogger(__name__)

SUMMARIZABLE_MODES = frozenset({"learn", "revise", "interview", "study"})
SUMMARY_SESSION_SUFFIX = ":summary"
_MAX_PROMPT_TURNS = 24
_MAX_TURN_CHARS = 600

_SUMMARY_SYSTEM_PROMPT = (
    "You summarize a completed study session into a compact JSON object for future revision sessions.\n"
    "Respond with ONLY a valid JSON object containing exactly these keys:\n"
    '- "covered": list of short phrases naming concepts covered\n'
    '- "understood": list of short phrases naming what clicked or the learner answered well\n'
    '- "struggled": list of short phrases naming confusions, errors, or gaps to revisit\n'
    '- "summary_text": a concise 1-3 sentence recap referencing concrete examples or analogies used\n'
    "Do not invent facts absent from the transcript. Keep every list short (0-6 items). "
    "Do not create or suggest Learning Records; Session Summaries and session close never auto-create Learning Records."
)


def row_to_session_summary(row: sqlite3.Row) -> dict[str, Any]:
    """Convert a session_summaries SQLite row into its public dict shape."""
    return {
        "id": str(row["id"]),
        "session_id": str(row["session_id"]),
        "subject_id": str(row["subject_id"]),
        "subtopic_id": str(row["subtopic_id"]) if row["subtopic_id"] is not None else None,
        "covered": load_json(row["covered_json"], []),
        "understood": load_json(row["understood_json"], []),
        "struggled": load_json(row["struggled_json"], []),
        "summary_text": str(row["summary_text"] or ""),
        "created_at": str(row["created_at"]),
    }


def _truncate(text: str, limit: int) -> str:
    cleaned = " ".join((text or "").split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: max(0, limit - 1)].rstrip() + "…"


def _normalize_str_list(value: Any, *, max_items: int = 8) -> list[str]:
    if not isinstance(value, list):
        return []
    return dedupe_strs(str(item) for item in value if isinstance(item, (str, int, float)))[:max_items]


def _build_deterministic_summary(
    *,
    mode: str,
    targets: Sequence[str],
    turns: Sequence[sqlite3.Row],
) -> dict[str, Any]:
    covered = dedupe_strs(targets)
    if not covered:
        first_user = next(
            (str(t["content"]) for t in turns if str(t["role"]) == "user" and str(t["content"]).strip()),
            "",
        )
        if first_user:
            covered = [_truncate(first_user, 80)]

    first_user_excerpt = next(
        (_truncate(str(t["content"]), 140) for t in turns if str(t["role"]) == "user" and str(t["content"]).strip()),
        "",
    )
    last_assistant_excerpt = next(
        (
            _truncate(str(t["content"]), 180)
            for t in reversed(turns)
            if str(t["role"]) == "assistant" and str(t["content"]).strip()
        ),
        "",
    )

    parts = [f"Completed {mode} session ({len(turns)} turns)"]
    if targets:
        parts[0] += f" covering {', '.join(targets)}"
    parts[0] += "."
    if first_user_excerpt:
        parts.append(f"Started with: {first_user_excerpt}")
    if last_assistant_excerpt:
        parts.append(f"Last takeaway: {last_assistant_excerpt}")

    return {
        "covered": covered,
        "understood": [],
        "struggled": [],
        "summary_text": " ".join(parts),
    }


def _build_transcript_prompt(
    *,
    mode: str,
    targets: Sequence[str],
    turns: Sequence[sqlite3.Row],
) -> str:
    recent = turns[-_MAX_PROMPT_TURNS:]
    lines = [
        f"Mode: {mode}",
        f"Targets: {', '.join(targets) if targets else '(none)'}",
        "Transcript:",
    ]
    for turn in recent:
        role = str(turn["role"])
        content = _truncate(str(turn["content"] or ""), _MAX_TURN_CHARS)
        lines.append(f"[{role}] {content}")
    return "\n".join(lines)


async def _try_llm_summary(
    *,
    model_resolver: ModelResolver,
    provider_id: str,
    model_id: str,
    session_id: str,
    mode: str,
    targets: Sequence[str],
    turns: Sequence[sqlite3.Row],
) -> dict[str, Any] | None:
    try:
        model = model_resolver(
            provider_id,
            model_id,
            f"{session_id}{SUMMARY_SESSION_SUFFIX}",
        )
        response = await model.ainvoke(
            [
                SystemMessage(content=_SUMMARY_SYSTEM_PROMPT),
                HumanMessage(
                    content=_build_transcript_prompt(mode=mode, targets=targets, turns=turns)
                ),
            ]
        )
        raw_text = extract_text_content(response)
        parsed = extract_json_payload(raw_text, expect_dict=True)
        if not isinstance(parsed, dict):
            logger.warning("Session summary LLM output was not valid JSON for session %s", session_id)
            return None
        summary_text = str(parsed.get("summary_text") or "").strip()
        if not summary_text:
            logger.warning("Session summary LLM output omitted summary_text for session %s", session_id)
            return None
        return {
            "covered": _normalize_str_list(parsed.get("covered")),
            "understood": _normalize_str_list(parsed.get("understood")),
            "struggled": _normalize_str_list(parsed.get("struggled")),
            "summary_text": summary_text,
        }
    except Exception:
        logger.warning(
            "Session summary LLM generation failed for session %s; using deterministic fallback",
            session_id,
            exc_info=True,
        )
        return None


async def generate_and_save_session_summary(
    db_path: Path,
    session_id: str,
    *,
    model_resolver: ModelResolver | None = None,
    provider_id: str | None = None,
    model_id: str | None = None,
    force: bool = False,
) -> dict[str, Any] | None:
    """Generate (via LLM with deterministic fallback) and persist a compact Session Summary.

    Returns None when the session mode is not summarizable or has no turns.
    When force=False and a summary already exists for session_id, returns the existing row.
    """
    with closing(connect_db(db_path)) as con:
        session = con.execute(
            "SELECT id, subject_id, mode, targets_json, provider_id, model_id FROM sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
        if session is None:
            raise ApiProblem(404, "SESSION_NOT_FOUND", f"Session '{session_id}' not found")

        mode = str(session["mode"])
        if mode not in SUMMARIZABLE_MODES:
            return None

        if not force:
            existing = con.execute(
                """
                SELECT * FROM session_summaries
                WHERE session_id = ?
                ORDER BY created_at DESC, rowid ASC
                LIMIT 1
                """,
                (session_id,),
            ).fetchone()
            if existing is not None:
                return row_to_session_summary(existing)

        turns = con.execute(
            "SELECT role, content, position FROM session_turns WHERE session_id = ? ORDER BY position ASC",
            (session_id,),
        ).fetchall()
        if not turns:
            return None

        subject_id = str(session["subject_id"])
        raw_targets = load_json(session["targets_json"], [])
        targets = [str(t) for t in raw_targets if isinstance(t, str) and t.strip()]

        valid_subtopic_ids: list[str] = []
        seen_subs: set[str] = set()
        for target in targets:
            exists = con.execute(
                "SELECT id FROM subtopics WHERE id = ? AND subject_id = ?",
                (target, subject_id),
            ).fetchone()
            if exists is not None:
                sid = str(exists["id"])
                if sid not in seen_subs:
                    seen_subs.add(sid)
                    valid_subtopic_ids.append(sid)

        effective_provider = (provider_id or session["provider_id"] or "").strip() or None
        effective_model = (model_id or session["model_id"] or "").strip() or None

    summary_payload: dict[str, Any] | None = None
    if model_resolver is not None and effective_provider and effective_model:
        summary_payload = await _try_llm_summary(
            model_resolver=model_resolver,
            provider_id=effective_provider,
            model_id=effective_model,
            session_id=session_id,
            mode=mode,
            targets=targets,
            turns=turns,
        )

    if summary_payload is None:
        summary_payload = _build_deterministic_summary(mode=mode, targets=targets, turns=turns)

    target_rows: list[str | None] = list(valid_subtopic_ids) if valid_subtopic_ids else [None]
    primary_summary_id = ""
    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            if force:
                con.execute("DELETE FROM session_summaries WHERE session_id = ?", (session_id,))
            for idx, subtopic_id in enumerate(target_rows):
                summary_id = f"sum-{uuid.uuid4().hex[:12]}"
                if idx == 0:
                    primary_summary_id = summary_id
                con.execute(
                    """
                    INSERT INTO session_summaries (
                        id, session_id, subject_id, subtopic_id,
                        covered_json, understood_json, struggled_json,
                        summary_text, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        summary_id,
                        session_id,
                        subject_id,
                        subtopic_id,
                        dump_json(summary_payload["covered"]),
                        dump_json(summary_payload["understood"]),
                        dump_json(summary_payload["struggled"]),
                        summary_payload["summary_text"],
                        now_iso,
                    ),
                )
            con.execute(
                "UPDATE sessions SET summary = ?, updated_at = ? WHERE id = ?",
                (summary_payload["summary_text"], now_iso, session_id),
            )
            saved = con.execute(
                "SELECT * FROM session_summaries WHERE id = ?",
                (primary_summary_id,),
            ).fetchone()
            return row_to_session_summary(saved)
