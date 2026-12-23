"""Budgets and compacts the model input of long study conversations without rewriting history."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
import json
import logging
from pathlib import Path
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables.config import var_child_runnable_config

from app import policy as application_policy
from app.db import connect_db, load_json, utc_now_iso
from app.runtime._llm_json import extract_text_content

logger = logging.getLogger(__name__)

COMPACTION_SESSION_SUFFIX = ":compaction"
COMPACTION_STATE_KEY = "context_compaction"

_CONTEXT_WINDOW_KEYS = (
    "context_window",
    "max_context_tokens",
    "max_context_window",
    "context_length",
    "context_size",
    "window",
    "token_limit",
)
_INPUT_LIMIT_KEYS = (
    "max_input_tokens",
    "input_token_limit",
    "max_prompt_tokens",
)
_OUTPUT_LIMIT_KEYS = (
    "max_output_tokens",
    "max_completion_tokens",
    "output_token_limit",
    "max_tokens",
)

_COMPACTION_SYSTEM_PROMPT = (
    "You compact older turns of a live study conversation into working memory for the tutor.\n"
    "Fold the existing working memory and the older turns below into one concise summary.\n"
    "Use these clearly labeled headings:\n"
    "## Current lesson position\n"
    "## Progress\n"
    "## Understanding\n"
    "## Unresolved points\n"
    "## Examples and commitments\n"
    "Preserve concrete examples, analogies, learner commitments, unresolved confusion, and any "
    "material insights from Side Questions. Do not invent facts. Return only the updated summary."
)


def _role(message: Any) -> str:
    if isinstance(message, Mapping):
        raw = message.get("role") or message.get("type") or ""
    else:
        raw = getattr(message, "type", None) or getattr(message, "role", None) or ""
    raw_text = str(raw).strip().lower()
    if raw_text in {"human", "user"}:
        return "user"
    if raw_text in {"ai", "assistant"}:
        return "assistant"
    return raw_text or "message"


def _is_human(message: Any) -> bool:
    return _role(message) == "user"


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Mapping):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item) for item in value]
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        try:
            return _json_safe(model_dump())
        except Exception:
            pass
    return str(value)


def _message_content_text(message: Any) -> str:
    if isinstance(message, Mapping):
        content = message.get("content")
    else:
        content = getattr(message, "content", None)
    if isinstance(content, str):
        text = content
    elif content is None:
        text = ""
    else:
        text = json.dumps(_json_safe(content), ensure_ascii=False)
    if isinstance(message, Mapping):
        tool_calls = message.get("tool_calls")
        tool_call_id = message.get("tool_call_id")
        name = message.get("name")
    else:
        tool_calls = getattr(message, "tool_calls", None)
        tool_call_id = getattr(message, "tool_call_id", None)
        name = getattr(message, "name", None)
    if tool_calls:
        text = f"{text}\nTool calls: {json.dumps(_json_safe(tool_calls), ensure_ascii=False)}"
    if tool_call_id:
        text = f"{text}\nTool call id: {tool_call_id}"
    if name:
        text = f"({name}) {text}"
    return text


def _render_transcript(messages: Sequence[Any]) -> str:
    lines: list[str] = []
    for message in messages:
        content = _message_content_text(message).strip()
        if not content:
            continue
        lines.append(f"[{_role(message)}] {content}")
    return "\n\n".join(lines)


def _fallback_summary(previous_summary: str, old_messages: Sequence[Any]) -> str:
    lines = [
        "## Current lesson position",
        "Older conversation compacted with a deterministic fallback summary.",
    ]
    if previous_summary.strip():
        lines.extend(["", "## Previous working memory", previous_summary.strip()])
    excerpts: list[str] = []
    for message in old_messages:
        content = " ".join(_message_content_text(message).split())
        if not content:
            continue
        excerpt = content[:500] + ("…" if len(content) > 500 else "")
        excerpts.append(f"- [{_role(message)}] {excerpt}")
    if excerpts:
        lines.extend(["", "## Retained older turns", *excerpts])
    return "\n".join(lines)


def estimate_text_tokens(text: str | None) -> int:
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


def estimate_message_tokens(message: Any) -> int:
    return 4 + estimate_text_tokens(_message_content_text(message))


def estimate_messages_tokens(messages: Sequence[Any]) -> int:
    return sum(estimate_message_tokens(message) for message in messages)


def _tool_schema_text(tool: Any) -> str:
    parts: list[str] = [
        str(getattr(tool, "name", "") or ""),
        str(getattr(tool, "description", "") or ""),
    ]
    schema = getattr(tool, "args_schema", None)
    if schema is not None:
        try:
            dump = schema.model_json_schema() if callable(getattr(schema, "model_json_schema", None)) else schema
            parts.append(json.dumps(_json_safe(dump), ensure_ascii=False))
        except Exception:
            parts.append(str(schema))
    else:
        args = getattr(tool, "args", None)
        if args is not None:
            try:
                parts.append(json.dumps(_json_safe(args), ensure_ascii=False))
            except Exception:
                parts.append(str(args))
    return " ".join(part for part in parts if part)


def estimate_tools_tokens(tools: Sequence[Any] | None) -> int:
    if not tools:
        return 0
    total = 0
    for tool in tools:
        total += 8 + estimate_text_tokens(_tool_schema_text(tool))
    return total


def _positive_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and value > 0:
        return int(value)
    if isinstance(value, str) and value.strip().isdigit():
        parsed = int(value.strip())
        return parsed if parsed > 0 else None
    return None


def _limit_sources(model: Any) -> list[Any]:
    sources: list[Any] = [model]
    for name in ("profile", "metadata", "_identifying_params", "model_kwargs", "limits", "capabilities"):
        try:
            value = getattr(model, name, None)
        except Exception:
            continue
        if isinstance(value, Mapping) or value is not None:
            sources.append(value)
    return sources


def _collect_limits_from_source(source: Any) -> tuple[list[int], list[int], list[int]]:
    windows: list[int] = []
    input_limits: list[int] = []
    output_limits: list[int] = []
    if isinstance(source, Mapping):
        for key in _CONTEXT_WINDOW_KEYS:
            parsed = _positive_int(source.get(key))
            if parsed is not None:
                windows.append(parsed)
        for key in _INPUT_LIMIT_KEYS:
            parsed = _positive_int(source.get(key))
            if parsed is not None:
                input_limits.append(parsed)
        for key in _OUTPUT_LIMIT_KEYS:
            parsed = _positive_int(source.get(key))
            if parsed is not None:
                output_limits.append(parsed)
        return windows, input_limits, output_limits
    for key in _CONTEXT_WINDOW_KEYS:
        try:
            parsed = _positive_int(getattr(source, key, None))
        except Exception:
            parsed = None
        if parsed is not None:
            windows.append(parsed)
    for key in _INPUT_LIMIT_KEYS:
        try:
            parsed = _positive_int(getattr(source, key, None))
        except Exception:
            parsed = None
        if parsed is not None:
            input_limits.append(parsed)
    for key in _OUTPUT_LIMIT_KEYS:
        try:
            parsed = _positive_int(getattr(source, key, None))
        except Exception:
            parsed = None
        if parsed is not None:
            output_limits.append(parsed)
    return windows, input_limits, output_limits


def _db_model_capability_limits(
    db_path: Path | None,
    provider_id: str | None,
    model_id: str | None,
) -> tuple[list[int], list[int], list[int]]:
    if db_path is None or not provider_id or not model_id:
        return [], [], []
    with closing(connect_db(db_path)) as con:
        rows = con.execute(
            """
            SELECT capabilities_json FROM provider_models
            WHERE provider_id = ? AND model_id = ?
            ORDER BY CASE source WHEN 'manual' THEN 0 ELSE 1 END, fetched_at DESC
            """,
            (provider_id, model_id),
        ).fetchall()
    windows: list[int] = []
    input_limits: list[int] = []
    output_limits: list[int] = []
    for row in rows:
        parsed = load_json(row["capabilities_json"], {})
        if not isinstance(parsed, Mapping):
            continue
        w, i, o = _collect_limits_from_source(parsed)
        windows.extend(w)
        input_limits.extend(i)
        output_limits.extend(o)
    return windows, input_limits, output_limits


def detect_model_limits(
    model: Any,
    *,
    db_path: Path | None = None,
    provider_id: str | None = None,
    model_id: str | None = None,
) -> dict[str, int | None]:
    windows: list[int] = []
    input_limits: list[int] = []
    output_limits: list[int] = []
    for source in _limit_sources(model):
        w, i, o = _collect_limits_from_source(source)
        windows.extend(w)
        input_limits.extend(i)
        output_limits.extend(o)
    db_w, db_i, db_o = _db_model_capability_limits(db_path, provider_id, model_id)
    windows.extend(db_w)
    input_limits.extend(db_i)
    output_limits.extend(db_o)
    return {
        "context_window": min(windows) if windows else None,
        "max_input_tokens": min(input_limits) if input_limits else None,
        "max_output_tokens": max(output_limits) if output_limits else None,
    }


def load_compaction_policy(db_path: Path | None = None) -> dict[str, int]:
    defaults = application_policy.DEFAULT_COMPACTION_POLICY
    cfg = {
        "trigger_input_tokens": _positive_int(defaults.get("trigger_input_tokens")) or 150_000,
        "reserved_output_tokens": _positive_int(
            defaults.get("reserved_output_tokens")
        )
        or _positive_int(defaults.get("output_reserve_tokens"))
        or 2048,
        "keep_recent_turns": _positive_int(defaults.get("keep_recent_turns")) or 3,
    }
    if db_path is None:
        return cfg
    try:
        with closing(connect_db(db_path)) as con:
            row = con.execute(
                "SELECT value_json FROM policy_config WHERE key = 'compaction'"
            ).fetchone()
    except Exception:
        return cfg
    if row is None:
        return cfg
    parsed = load_json(row["value_json"], {})
    if not isinstance(parsed, Mapping):
        return cfg
    for key in ("trigger_input_tokens", "keep_recent_turns"):
        value = _positive_int(parsed.get(key))
        if value is not None:
            cfg[key] = value
    reserve = _positive_int(parsed.get("reserved_output_tokens")) or _positive_int(
        parsed.get("output_reserve_tokens")
    )
    if reserve is not None:
        cfg["reserved_output_tokens"] = reserve
    return cfg


def effective_input_budget(policy: Mapping[str, int], limits: Mapping[str, int | None]) -> int:
    trigger = max(1, int(policy["trigger_input_tokens"]))
    budget = trigger
    max_input = limits.get("max_input_tokens")
    if isinstance(max_input, int) and max_input > 0:
        budget = min(budget, max_input)
    context_window = limits.get("context_window")
    if isinstance(context_window, int) and context_window > 0:
        reserve = int(policy["reserved_output_tokens"])
        max_output = limits.get("max_output_tokens")
        if isinstance(max_output, int) and max_output > 0:
            reserve = max_output
        reserve = min(reserve, max(0, context_window // 2))
        budget = min(budget, max(1, context_window - reserve))
    return max(1, budget)


def load_compaction_state(db_path: Path, session_id: str) -> dict[str, Any] | None:
    try:
        with closing(connect_db(db_path)) as con:
            row = con.execute(
                "SELECT data_json FROM sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
    except Exception:
        return None
    if row is None:
        return None
    data = load_json(row["data_json"], {})
    if not isinstance(data, dict):
        data = {}
    raw = data.get(COMPACTION_STATE_KEY)
    state = raw if isinstance(raw, dict) else {}
    summary = str(state.get("summary") or "").strip()
    try:
        compacted_count = max(0, int(state.get("compacted_message_count", 0) or 0))
    except (TypeError, ValueError):
        compacted_count = 0
    return {
        "summary": summary,
        "compacted_message_count": compacted_count,
    }


def save_compaction_state(
    db_path: Path,
    session_id: str,
    *,
    summary: str,
    compacted_message_count: int,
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
            data[COMPACTION_STATE_KEY] = {
                "summary": summary,
                "compacted_message_count": max(0, int(compacted_message_count)),
                "updated_at": now_iso,
            }
            con.execute(
                "UPDATE sessions SET data_json = ?, updated_at = ? WHERE id = ?",
                (json.dumps(data, ensure_ascii=False), now_iso, session_id),
            )
            con.commit()
        except Exception:
            if con.in_transaction:
                con.rollback()
            raise


def last_reported_input_tokens(
    db_path: Path,
    session_id: str,
    *,
    provider_id: str | None = None,
    model_id: str | None = None,
) -> int | None:
    clauses = ["session_id = ?", "role = 'tutor'", "kind = 'foreground'", "input_tokens IS NOT NULL"]
    params: list[Any] = [session_id]
    if provider_id:
        clauses.append("provider_id = ?")
        params.append(provider_id)
    if model_id:
        clauses.append("model_id = ?")
        params.append(model_id)
    try:
        with closing(connect_db(db_path)) as con:
            row = con.execute(
                f"""
                SELECT input_tokens FROM model_usage
                WHERE {' AND '.join(clauses)}
                ORDER BY id DESC
                LIMIT 1
                """,
                params,
            ).fetchone()
    except Exception:
        return None
    if row is None:
        return None
    parsed = _positive_int(row["input_tokens"])
    return parsed


def _split_leading_system_messages(messages: Sequence[Any]) -> tuple[list[Any], list[Any]]:
    split_at = 0
    while split_at < len(messages) and _role(messages[split_at]) == "system":
        split_at += 1
    return list(messages[:split_at]), list(messages[split_at:])


def _summary_message(summary: str) -> SystemMessage:
    return SystemMessage(
        content=(
            "## Compacted Conversation Working Memory\n"
            "Older turns were summarized to keep the model input within budget. "
            "The full transcript and Side Questions remain stored unchanged.\n\n"
            f"{summary}"
        )
    )


def _build_effective_messages(
    head_system: Sequence[Any],
    conversation: Sequence[Any],
    summary: str,
    compacted_count: int,
) -> list[Any]:
    safe_count = min(max(0, compacted_count), len(conversation))
    if summary and safe_count > 0:
        return [*head_system, _summary_message(summary), *conversation[safe_count:]]
    return [*head_system, *conversation]


def _human_turn_starts(conversation: Sequence[Any]) -> list[int]:
    return [idx for idx, message in enumerate(conversation) if _is_human(message)]


def _choose_old_end(
    conversation: Sequence[Any],
    compacted_count: int,
    *,
    keep_recent_turns: int,
    threshold: int,
    head_tokens: int,
    tool_tokens: int,
    existing_summary: str,
) -> int | None:
    human_starts = _human_turn_starts(conversation)
    if len(human_starts) < 1:
        return None
    first_index = max(0, len(human_starts) - keep_recent_turns)
    candidates = [index for index in human_starts[first_index:] if index > compacted_count]
    if not candidates:
        return None
    existing_summary_tokens = estimate_text_tokens(existing_summary)
    for position, candidate in enumerate(candidates):
        old_span = conversation[compacted_count:candidate]
        if not old_span:
            continue
        retained = conversation[candidate:]
        old_tokens = estimate_messages_tokens(old_span)
        placeholder = min(old_tokens + existing_summary_tokens, 1024)
        projected = (
            head_tokens
            + 8
            + placeholder
            + estimate_messages_tokens(retained)
            + tool_tokens
        )
        if projected < threshold or position == len(candidates) - 1:
            return candidate
    return None


async def _summarize_old_span(
    model_resolver: Callable[[str, str, str], Any],
    *,
    provider_id: str | None,
    model_id: str | None,
    session_id: str,
    old_messages: Sequence[Any],
    previous_summary: str,
) -> str:
    if not provider_id or not model_id:
        return _fallback_summary(previous_summary, old_messages)
    try:
        model = model_resolver(provider_id, model_id, f"{session_id}{COMPACTION_SESSION_SUFFIX}")
        prompt = [
            SystemMessage(content=_COMPACTION_SYSTEM_PROMPT),
            HumanMessage(
                content=(
                    "Existing working memory:\n"
                    f"{previous_summary.strip() or '(none)'}\n\n"
                    "Older turns to fold in:\n"
                    f"{_render_transcript(old_messages)}"
                )
            ),
        ]
        # Keep background compaction calls out of the graph's foreground event stream.
        token = var_child_runnable_config.set(None)
        try:
            response = await model.ainvoke(prompt)
        finally:
            var_child_runnable_config.reset(token)
        summary = extract_text_content(response).strip()
        if summary:
            return summary
    except Exception:
        logger.warning(
            "Context compaction model call failed for session %s; using fallback summary",
            session_id,
            exc_info=True,
        )
    return _fallback_summary(previous_summary, old_messages)


class CompactingModelProxy:
    """Wrap a chat model to budget and compact foreground model input before invocation."""

    def __init__(
        self,
        inner: Any,
        *,
        db_path: Path,
        session_id: str,
        provider_id: str | None,
        model_id: str | None,
        model_resolver: Callable[[str, str, str], Any],
        tool_tokens: int = 0,
    ) -> None:
        self._inner = inner
        self._db_path = db_path
        self._session_id = session_id
        self._provider_id = provider_id
        self._model_id = model_id
        self._model_resolver = model_resolver
        self._tool_tokens = tool_tokens

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def bind_tools(self, tools: Any, **kwargs: Any) -> Any:
        bind = getattr(self._inner, "bind_tools", None)
        estimated = estimate_tools_tokens(list(tools) if tools is not None else None)
        if not callable(bind):
            tool_tokens = max(self._tool_tokens, estimated)
            if tool_tokens == self._tool_tokens:
                return self
            return CompactingModelProxy(
                self._inner,
                db_path=self._db_path,
                session_id=self._session_id,
                provider_id=self._provider_id,
                model_id=self._model_id,
                model_resolver=self._model_resolver,
                tool_tokens=tool_tokens,
            )
        bound = bind(tools, **kwargs)
        if bound is self._inner:
            if estimated <= self._tool_tokens:
                return self
            bound = self._inner
        return CompactingModelProxy(
            bound,
            db_path=self._db_path,
            session_id=self._session_id,
            provider_id=self._provider_id,
            model_id=self._model_id,
            model_resolver=self._model_resolver,
            tool_tokens=max(self._tool_tokens, estimated),
        )

    async def _prepare_input(self, messages: Sequence[Any]) -> list[Any]:
        state = load_compaction_state(self._db_path, self._session_id)
        if state is None:
            return list(messages)
        head_system, conversation = _split_leading_system_messages(messages)
        if not conversation:
            return list(messages)
        summary = state["summary"]
        compacted_count = min(state["compacted_message_count"], len(conversation))
        effective = _build_effective_messages(head_system, conversation, summary, compacted_count)
        if not _is_human(conversation[-1]):
            return effective

        policy = load_compaction_policy(self._db_path)
        limits = detect_model_limits(
            self._inner,
            db_path=self._db_path,
            provider_id=self._provider_id,
            model_id=self._model_id,
        )
        threshold = effective_input_budget(policy, limits)
        effective_tokens = estimate_messages_tokens(effective) + self._tool_tokens
        previous_usage = (
            last_reported_input_tokens(
                self._db_path,
                self._session_id,
                provider_id=self._provider_id,
                model_id=self._model_id,
            )
            or 0
        )
        if max(effective_tokens, previous_usage) < threshold:
            return effective

        current_summary = summary
        current_compacted = compacted_count
        head_tokens = estimate_messages_tokens(head_system)
        while True:
            old_end = _choose_old_end(
                conversation,
                current_compacted,
                keep_recent_turns=policy["keep_recent_turns"],
                threshold=threshold,
                head_tokens=head_tokens,
                tool_tokens=self._tool_tokens,
                existing_summary=current_summary,
            )
            if old_end is None or old_end <= current_compacted:
                break
            old_span = conversation[current_compacted:old_end]
            current_summary = await _summarize_old_span(
                self._model_resolver,
                provider_id=self._provider_id,
                model_id=self._model_id,
                session_id=self._session_id,
                old_messages=old_span,
                previous_summary=current_summary,
            )
            current_compacted = old_end
            await asyncio.to_thread(
                save_compaction_state,
                self._db_path,
                self._session_id,
                summary=current_summary,
                compacted_message_count=current_compacted,
            )
            effective = _build_effective_messages(
                head_system,
                conversation,
                current_summary,
                current_compacted,
            )
            if estimate_messages_tokens(effective) + self._tool_tokens < threshold:
                break
        return effective

    async def ainvoke(self, input: Any, config: Any = None, **kwargs: Any) -> Any:
        prepared = input
        if isinstance(input, (list, tuple)) and input and not isinstance(input[0], (list, tuple)):
            prepared = await self._prepare_input(list(input))
        if config is None:
            return await self._inner.ainvoke(prepared, **kwargs)
        return await self._inner.ainvoke(prepared, config=config, **kwargs)


def wrap_model_with_compaction(
    model: Any,
    *,
    db_path: Path,
    session_id: str,
    provider_id: str | None,
    model_id: str | None,
    model_resolver: Callable[[str, str, str], Any],
) -> Any:
    """Attach foreground context compaction around an already usage-tracked chat model."""
    if model is None or not session_id:
        return model
    if not callable(getattr(model, "ainvoke", None)):
        return model
    return CompactingModelProxy(
        model,
        db_path=db_path,
        session_id=session_id,
        provider_id=provider_id,
        model_id=model_id,
        model_resolver=model_resolver,
    )
