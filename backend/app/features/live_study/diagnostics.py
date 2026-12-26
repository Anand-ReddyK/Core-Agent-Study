"""Opt-in opening Learn/Revise prompt capture, diagnostics settings, and inspector API."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from contextlib import closing
import json
import re
from pathlib import Path
from typing import Any

from app.db import connect_db, dump_json, load_json, utc_now_iso
from app.domain.providers import redact_secrets
from app.features.live_study.session_policy import SessionMutation, mutate_session_row
from app.runtime.json_safe import json_safe as _json_safe_value

PROMPT_CAPTURE_KEY = "opening_prompt_capture"
# Stored key retained from the Learn-only implementation for existing snapshots.
LATEST_PROMPT_CAPTURE_KEY = "latest_learn_prompt_capture"
DEBUG_MODE_META_KEY = "debug_mode"
PROMPT_CAPTURE_META_KEY = "prompt_capture_enabled"
DIAGNOSTICS_META_KEYS = (DEBUG_MODE_META_KEY, PROMPT_CAPTURE_META_KEY)
_SLUG_RE = re.compile(r"[^a-z0-9]+")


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


def serialize_tool_schemas(tools: Iterable[Any]) -> list[dict[str, Any]]:
    """Serialize bound tool names, descriptions, and JSON schemas for prompt inspection."""
    serialized: list[dict[str, Any]] = []
    for tool in tools or []:
        name = str(getattr(tool, "name", "") or "")
        if not name:
            continue
        entry: dict[str, Any] = {
            "name": name,
            "description": str(getattr(tool, "description", "") or ""),
        }
        schema = getattr(tool, "args_schema", None)
        if schema is not None:
            try:
                if callable(getattr(schema, "model_json_schema", None)):
                    entry["parameters"] = _json_safe_value(schema.model_json_schema())
                else:
                    entry["parameters"] = _json_safe_value(schema)
            except Exception:
                entry["parameters"] = str(schema)
        else:
            args = getattr(tool, "args", None)
            if args is not None:
                entry["parameters"] = _json_safe_value(args)
        serialized.append(entry)
    return serialized


def _serialize_capture_transcript(
    messages: Iterable[Any],
    *,
    secrets: Iterable[str | None] = (),
    tail_corrections: str | None = None,
) -> list[dict[str, Any]]:
    serialized = serialize_prompt_messages(messages, secrets=secrets)
    transcript = [item for item in serialized if item.get("role") != "system"]
    if isinstance(tail_corrections, str) and tail_corrections.strip():
        tail_text = redact_secrets(tail_corrections, secrets)
        while (
            transcript
            and transcript[-1].get("role") == "user"
            and transcript[-1].get("content") == tail_text
        ):
            transcript.pop()
    return transcript


def capture_opening_prompt(
    db_path: Path,
    *,
    session_id: str,
    messages: Iterable[Any],
    provider_id: str | None,
    model_id: str | None,
    secrets: Iterable[str | None] = (),
    tool_schemas: list[dict[str, Any]] | None = None,
    frozen_prefix: str | None = None,
    tail_corrections: str | None = None,
    transcript: list[dict[str, Any]] | None = None,
    capture_opening: bool = True,
    update_latest: bool = True,
) -> bool:
    """Persist the exact foreground Learn/Revise request when prompt capture is opted in.

    The opening snapshot is never overwritten. When update_latest is true, each
    actual foreground request refreshes the latest-request snapshot. Capture
    never stores credentials.
    """
    if not session_id:
        return False
    secret_values = tuple(secret for secret in secrets if secret)
    raw_messages = list(messages)
    serialized = serialize_prompt_messages(raw_messages, secrets=secret_values)
    if not serialized:
        return False
    now_iso = utc_now_iso()
    stored = False

    def mutate(
        data: dict[str, Any],
        row: Any,
        con: Any,
    ) -> SessionMutation | None:
        nonlocal stored
        if str(row["mode"]) not in {"learn", "revise"}:
            return None
        if not _meta_bool(con, PROMPT_CAPTURE_META_KEY):
            return None
        has_opening = isinstance(data.get(PROMPT_CAPTURE_KEY), dict)
        if has_opening and not update_latest:
            return None
        if not capture_opening and not update_latest:
            return None
        snapshot: dict[str, Any] = {
            "captured_at": now_iso,
            "provider_id": provider_id,
            "model_id": model_id,
            "messages": serialized,
        }
        if frozen_prefix is not None:
            if tool_schemas is None:
                normalized_schemas: list[dict[str, Any]] = []
            elif tool_schemas and isinstance(tool_schemas[0], dict):
                normalized_schemas = list(tool_schemas)
            else:
                normalized_schemas = serialize_tool_schemas(tool_schemas)
            snapshot["frozen_prefix"] = redact_secrets(frozen_prefix, secret_values)
            snapshot["tail_corrections"] = (
                redact_secrets(tail_corrections, secret_values)
                if isinstance(tail_corrections, str)
                else ""
            )
            snapshot["tool_schemas"] = _redact_value(
                _json_safe_value(normalized_schemas),
                secret_values,
            )
            raw_transcript = (
                transcript
                if transcript is not None
                else _serialize_capture_transcript(
                    raw_messages,
                    secrets=secret_values,
                    tail_corrections=tail_corrections,
                )
            )
            snapshot["transcript"] = _redact_value(
                _json_safe_value(raw_transcript),
                secret_values,
            )
        if capture_opening and not has_opening:
            data[PROMPT_CAPTURE_KEY] = snapshot
            stored = True
        if update_latest and (has_opening or not capture_opening):
            data[LATEST_PROMPT_CAPTURE_KEY] = snapshot
            stored = True
        return SessionMutation(result=True) if stored else None

    try:
        mutate_session_row(
            db_path,
            session_id,
            mutate,
            now_iso=now_iso,
            raise_if_missing=False,
        )
    except Exception:
        return False
    return stored


# Backwards-compatible name for existing Learn-only callers.
capture_opening_learn_prompt = capture_opening_prompt


def clear_prompt_captures(data: dict[str, Any]) -> bool:
    """Drop prompt-inspector snapshots tied to a previous session identity."""
    cleared = False
    for key in (PROMPT_CAPTURE_KEY, LATEST_PROMPT_CAPTURE_KEY):
        if key in data:
            data.pop(key, None)
            cleared = True
    return cleared


def _message_text(message: Mapping[str, Any]) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    return dump_json(_json_safe_value(content))


def _slug(value: str, fallback: str) -> str:
    slug = _SLUG_RE.sub("-", value.strip().lower()).strip("-")
    return slug[:64] or fallback


def _render_tool_schemas(schemas: Any) -> str:
    if not isinstance(schemas, list) or not schemas:
        return "No tools bound."
    return json.dumps(schemas, ensure_ascii=False, indent=2, sort_keys=True)


def _render_capture_transcript(transcript: Any) -> str:
    if not isinstance(transcript, list) or not transcript:
        return "No transcript at session open."
    lines: list[str] = []
    for item in transcript:
        if not isinstance(item, Mapping):
            continue
        role = str(item.get("role") or "message")
        content = _message_text(item)
        lines.append(f"[{role}] {content}")
    return "\n\n".join(lines) if lines else "No transcript at session open."


def build_prompt_sections(
    messages: list[dict[str, Any]],
    capture: Mapping[str, Any] | None = None,
) -> list[dict[str, str]]:
    """Split the captured request into cache-inspectable sections without DB reconstruction."""
    if capture is not None and isinstance(capture.get("frozen_prefix"), str):
        return [
            {
                "id": "frozen-session-prefix",
                "title": "Frozen Session Prefix",
                "content": capture["frozen_prefix"],
            },
            {
                "id": "tail-corrections",
                "title": "Tail Corrections",
                "content": (
                    str(capture.get("tail_corrections") or "").strip()
                    or "No corrective pointers applied."
                ),
            },
            {
                "id": "tool-schemas",
                "title": "Tool Schemas",
                "content": _render_tool_schemas(capture.get("tool_schemas")),
            },
            {
                "id": "transcript",
                "title": "Transcript",
                "content": _render_capture_transcript(capture.get("transcript")),
            },
        ]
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


def _capture_payload(capture: Mapping[str, Any]) -> dict[str, Any]:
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
        "captured": True,
        "captured_at": capture.get("captured_at"),
        "provider_id": capture.get("provider_id"),
        "model_id": capture.get("model_id"),
        "messages": messages,
        "raw_text": raw_text,
        "sections": build_prompt_sections(messages, capture=capture),
    }


def build_prompt_capture_response(
    session_id: str,
    capture: Mapping[str, Any] | None,
    *,
    latest: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    if not isinstance(capture, Mapping) or not isinstance(capture.get("messages"), list):
        response: dict[str, Any] = {
            "session_id": session_id,
            "captured": False,
            "captured_at": None,
            "provider_id": None,
            "model_id": None,
            "messages": [],
            "raw_text": "",
            "sections": [],
        }
    else:
        response = {
            "session_id": session_id,
            **_capture_payload(capture),
        }
    if isinstance(latest, Mapping) and isinstance(latest.get("messages"), list):
        response["latest"] = _capture_payload(latest)
    return response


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
    latest = data.get(LATEST_PROMPT_CAPTURE_KEY) if isinstance(data, dict) else None
    return build_prompt_capture_response(
        session_id,
        capture,
        latest=latest if isinstance(latest, Mapping) else None,
    )
