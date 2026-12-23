"""Opt-in opening Learn prompt capture, diagnostics settings, and inspector API."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from contextlib import closing
import re
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, model_validator

from app.db import connect_db, dump_json, load_json, utc_now_iso
from app.domain.providers import redact_secrets
from app.errors import ApiProblem
from app.routers.common import get_db_path

router = APIRouter(tags=["diagnostics"])

PROMPT_CAPTURE_KEY = "opening_prompt_capture"
DEBUG_MODE_META_KEY = "debug_mode"
PROMPT_CAPTURE_META_KEY = "prompt_capture_enabled"
DIAGNOSTICS_META_KEYS = (DEBUG_MODE_META_KEY, PROMPT_CAPTURE_META_KEY)
_SLUG_RE = re.compile(r"[^a-z0-9]+")


class DiagnosticsSettingsUpdate(BaseModel):
    debug_mode: bool | None = None
    prompt_capture_enabled: bool | None = None

    @model_validator(mode="after")
    def _no_nulls(self) -> "DiagnosticsSettingsUpdate":
        for name in ("debug_mode", "prompt_capture_enabled"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"Field '{name}' cannot be null")
        return self


def _meta_bool(con, key: str) -> bool:
    row = con.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    if row is None:
        return False
    return str(row["value"]).strip().lower() not in {"", "0", "false", "no", "off"}


def _settings_from_connection(con) -> dict[str, Any]:
    values = {key: _meta_bool(con, key) for key in DIAGNOSTICS_META_KEYS}
    rows = con.execute(
        "SELECT updated_at FROM meta WHERE key IN (?, ?)",
        DIAGNOSTICS_META_KEYS,
    ).fetchall()
    updated = max((str(row["updated_at"]) for row in rows if row["updated_at"]), default=None)
    return {
        "debug_mode": values[DEBUG_MODE_META_KEY],
        "prompt_capture_enabled": values[PROMPT_CAPTURE_META_KEY],
        "updated_at": updated,
    }


def get_diagnostics_settings(db_path: Path) -> dict[str, Any]:
    with closing(connect_db(db_path)) as con:
        return _settings_from_connection(con)


def update_diagnostics_settings(
    db_path: Path,
    *,
    debug_mode: bool | None = None,
    prompt_capture_enabled: bool | None = None,
) -> dict[str, Any]:
    updates: list[tuple[str, bool]] = []
    if debug_mode is not None:
        updates.append((DEBUG_MODE_META_KEY, bool(debug_mode)))
    if prompt_capture_enabled is not None:
        updates.append((PROMPT_CAPTURE_META_KEY, bool(prompt_capture_enabled)))
    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            for key, value in updates:
                con.execute(
                    """
                    INSERT INTO meta (key, value, updated_at) VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        value = excluded.value,
                        updated_at = excluded.updated_at
                    """,
                    (key, "1" if value else "0", now_iso),
                )
        return _settings_from_connection(con)


def _json_safe_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Mapping):
        return {str(k): _json_safe_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe_value(v) for v in value]
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        try:
            return _json_safe_value(model_dump())
        except Exception:
            pass
    return str(value)


def _redact_value(value: Any, secrets: Iterable[str | None]) -> Any:
    if isinstance(value, str):
        return redact_secrets(value, secrets)
    if isinstance(value, list):
        return [_redact_value(v, secrets) for v in value]
    if isinstance(value, dict):
        return {str(k): _redact_value(v, secrets) for k, v in value.items()}
    return value


def serialize_prompt_messages(
    messages: Iterable[Any],
    *,
    secrets: Iterable[str | None] = (),
) -> list[dict[str, Any]]:
    role_aliases = {"human": "user", "ai": "assistant"}
    serialized: list[dict[str, Any]] = []
    for message in messages:
        if message is None:
            continue
        raw_type = (
            getattr(message, "type", None)
            or getattr(message, "role", None)
            or (message.get("role") if isinstance(message, Mapping) else None)
            or "message"
        )
        role = role_aliases.get(str(raw_type), str(raw_type))
        raw_content = (
            getattr(message, "content", None)
            if not isinstance(message, Mapping)
            else message.get("content")
        )
        if raw_content is None and not isinstance(message, Mapping):
            raw_content = message
        if isinstance(raw_content, str):
            content: Any = redact_secrets(raw_content, secrets)
        else:
            content = _redact_value(_json_safe_value(raw_content), secrets)
        entry: dict[str, Any] = {"role": role, "content": content}
        name = getattr(message, "name", None) if not isinstance(message, Mapping) else message.get("name")
        if isinstance(name, str) and name.strip():
            entry["name"] = name.strip()
        serialized.append(entry)
    return serialized


def capture_opening_learn_prompt(
    db_path: Path,
    *,
    session_id: str,
    messages: Iterable[Any],
    provider_id: str | None,
    model_id: str | None,
    secrets: Iterable[str | None] = (),
) -> bool:
    """Persist the exact first foreground Learn request when prompt capture is opted in.

    Returns True only when this call stored a new snapshot. Capture never overwrites an
    existing snapshot and never stores credentials.
    """
    if not session_id:
        return False
    secret_values = tuple(secret for secret in secrets if secret)
    serialized = serialize_prompt_messages(messages, secrets=secret_values)
    if not serialized:
        return False
    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        try:
            con.execute("BEGIN IMMEDIATE")
            session = con.execute(
                "SELECT id, mode, data_json FROM sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
            if session is None or str(session["mode"]) != "learn":
                con.rollback()
                return False
            if not _meta_bool(con, PROMPT_CAPTURE_META_KEY):
                con.rollback()
                return False
            raw_data = load_json(session["data_json"], {})
            data = raw_data if isinstance(raw_data, dict) else {}
            if isinstance(data.get(PROMPT_CAPTURE_KEY), dict):
                con.rollback()
                return False
            data[PROMPT_CAPTURE_KEY] = {
                "captured_at": now_iso,
                "provider_id": provider_id,
                "model_id": model_id,
                "messages": serialized,
            }
            con.execute(
                "UPDATE sessions SET data_json = ?, updated_at = ? WHERE id = ?",
                (dump_json(data), now_iso, session_id),
            )
            con.commit()
            return True
        except Exception:
            if con.in_transaction:
                con.rollback()
            return False


def _message_text(message: Mapping[str, Any]) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    return dump_json(_json_safe_value(content))


def _slug(value: str, fallback: str) -> str:
    slug = _SLUG_RE.sub("-", value.strip().lower()).strip("-")
    return slug[:64] or fallback


def build_prompt_sections(messages: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Split the captured opening request into readable sections without DB reconstruction."""
    sections: list[dict[str, str]] = []
    for index, message in enumerate(messages):
        role = str(message.get("role") or "message")
        content = _message_text(message)
        if role != "system":
            sections.append(
                {
                    "id": f"message-{index + 1}",
                    "title": f"{role.title()} Message",
                    "content": content,
                }
            )
            continue
        lines = content.splitlines()

        def top_level_heading(line: str) -> str | None:
            if not line.startswith("## "):
                return None
            heading = line[3:].strip()
            lowered = heading.lower()
            if lowered == "teaching rules":
                return "Agent Rules"
            if "deterministic topic context" in lowered:
                return "Topic Context"
            # The prompt template appends live verification corrections after Topic Context.
            if lowered.startswith("live verification corrections"):
                return heading or "Live Verification Corrections From Previous Turn"
            return None

        headings: list[tuple[int, str]] = []
        for idx, line in enumerate(lines):
            title = top_level_heading(line)
            if title is not None:
                headings.append((idx, title))
        first_heading = headings[0][0] if headings else len(lines)
        preamble = lines[:first_heading]
        goal_idx = next(
            (
                idx
                for idx, line in enumerate(preamble)
                if line.startswith("Subject Goal:")
                or line.startswith("Mastery Milestones:")
            ),
            None,
        )
        if goal_idx is not None:
            agent_role = "\n".join(preamble[:goal_idx]).strip()
            goal_block = "\n".join(preamble[goal_idx:]).strip()
        else:
            agent_role = ""
            goal_block = "\n".join(preamble).strip()
        if agent_role:
            sections.append(
                {
                    "id": f"agent-role-{index + 1}",
                    "title": "Agent Role",
                    "content": agent_role,
                }
            )
        if goal_block:
            sections.append(
                {
                    "id": f"subject-goal-milestones-{index + 1}",
                    "title": "Subject Goal & Mastery Milestones",
                    "content": goal_block,
                }
            )
        for pos, (start, title) in enumerate(headings):
            end = headings[pos + 1][0] if pos + 1 < len(headings) else len(lines)
            body = "\n".join(lines[start + 1 : end]).strip()
            sections.append(
                {
                    "id": _slug(title, f"section-{pos + 1}"),
                    "title": title,
                    "content": body,
                }
            )
        if not sections:
            sections.append(
                {
                    "id": f"opening-prompt-{index + 1}",
                    "title": "Opening Prompt",
                    "content": content,
                }
            )
    return sections


def build_prompt_capture_response(
    session_id: str,
    capture: Mapping[str, Any] | None,
) -> dict[str, Any]:
    if not isinstance(capture, Mapping) or not isinstance(capture.get("messages"), list):
        return {
            "session_id": session_id,
            "captured": False,
            "captured_at": None,
            "provider_id": None,
            "model_id": None,
            "messages": [],
            "raw_text": "",
            "sections": [],
        }
    messages = [
        dict(item)
        for item in capture["messages"]
        if isinstance(item, Mapping) and isinstance(item.get("role"), str)
    ]
    raw_parts = [_message_text(message) for message in messages]
    if len(raw_parts) == 1:
        raw_text = raw_parts[0]
    else:
        raw_text = "\n\n".join(
            f"{message.get('role', 'message')}:\n{part}"
            for message, part in zip(messages, raw_parts)
        )
    return {
        "session_id": session_id,
        "captured": True,
        "captured_at": capture.get("captured_at"),
        "provider_id": capture.get("provider_id"),
        "model_id": capture.get("model_id"),
        "messages": messages,
        "raw_text": raw_text,
        "sections": build_prompt_sections(messages),
    }


def get_opening_prompt_capture(db_path: Path, session_id: str) -> dict[str, Any] | None:
    with closing(connect_db(db_path)) as con:
        row = con.execute(
            "SELECT data_json FROM sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
    if row is None:
        return None
    data = load_json(row["data_json"], {})
    capture = data.get(PROMPT_CAPTURE_KEY) if isinstance(data, dict) else None
    return build_prompt_capture_response(session_id, capture)


@router.get("/api/settings/diagnostics")
def get_diagnostics(db_path: Path = Depends(get_db_path)) -> dict[str, Any]:
    return get_diagnostics_settings(db_path)


def _update_diagnostics_endpoint(
    payload: DiagnosticsSettingsUpdate,
    db_path: Path,
) -> dict[str, Any]:
    fields = payload.model_fields_set
    return update_diagnostics_settings(
        db_path,
        debug_mode=payload.debug_mode if "debug_mode" in fields else None,
        prompt_capture_enabled=(
            payload.prompt_capture_enabled if "prompt_capture_enabled" in fields else None
        ),
    )


@router.put("/api/settings/diagnostics")
def put_diagnostics(
    payload: DiagnosticsSettingsUpdate,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    return _update_diagnostics_endpoint(payload, db_path)


@router.patch("/api/settings/diagnostics")
def patch_diagnostics(
    payload: DiagnosticsSettingsUpdate,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    return _update_diagnostics_endpoint(payload, db_path)


@router.get("/api/sessions/{session_id}/opening-prompt")
def get_session_opening_prompt(
    session_id: str,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    response = get_opening_prompt_capture(db_path, session_id)
    if response is None:
        raise ApiProblem(404, "SESSION_NOT_FOUND", f"Session '{session_id}' not found.")
    return response
