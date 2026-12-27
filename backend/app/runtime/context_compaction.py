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
from langgraph.errors import GraphBubbleUp

from app.domain.application_policy import load_section_policy
from app.db import RunOwnershipLost, connect_db, load_json, utc_now_iso
from app.features.live_study.session_policy import SessionMutation, mutate_session_row
from app.runtime._llm_json import extract_text_content
from app.runtime.json_safe import json_safe as _json_safe
from app.runtime.live_verification import VERIFICATION_TAIL_HEADING
from app.runtime.provider_policy import check_compaction_write_deadline, invoke_provider_model
from app.runtime.run_budget import RunBudgetExceeded, get_active_run_budget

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


def _flatten_prior_summary(previous_summary: str) -> str:
    parts: list[str] = []
    for raw_line in str(previous_summary or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("Deterministic fallback recap:"):
            continue
        if line.startswith("Older conversation compacted with a deterministic fallback summary."):
            continue
        parts.append(line)
    return " ".join(parts)


def _fallback_summary(previous_summary: str, old_messages: Sequence[Any]) -> str:
    lines = [
        "## Current lesson position",
        "Older conversation compacted with a deterministic fallback summary. "
        "Deterministic fallback recap: older completed turns compacted; transcript stored unchanged.",
    ]
    prior = _flatten_prior_summary(previous_summary)
    if prior:
        lines.extend(["", "## Progress", prior])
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


def enforce_summary_limit(summary: str, max_tokens: int) -> str:
    """Bound a working-memory summary to the configured token budget."""
    text = str(summary or "").strip()
    if not text:
        return ""
    limit = max(1, int(max_tokens))
    if estimate_text_tokens(text) <= limit:
        return text
    max_chars = max(1, limit * 4)
    if max_chars == 1:
        return "…"
    truncated = text[: max_chars - 1].rstrip() + "…"
    while truncated and estimate_text_tokens(truncated) > limit:
        truncated = truncated[:-1]
    return truncated


def _clamp_summary_limit(
    configured: int,
    effective_budget: int,
    retained_input_tokens: int,
) -> int:
    budget = max(1, int(effective_budget))
    remaining = budget - max(0, int(retained_input_tokens))
    if remaining <= 0:
        # Retained input alone already overruns the budget; keep working memory
        # instead of erasing it to chase an impossible fit.
        return max(1, int(configured))
    return max(1, min(int(configured), remaining))


def effective_summary_limit(
    policy: Mapping[str, int],
    effective_budget: int,
    retained_input_tokens: int = 0,
) -> int:
    """Clamp the configured summary cap to the actual remaining input budget."""
    configured = _positive_int(policy.get("summary_max_tokens")) or 1024
    return _clamp_summary_limit(configured, effective_budget, retained_input_tokens)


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
    persisted = load_section_policy(db_path, "compaction")
    cfg = {
        "trigger_input_tokens": _positive_int(persisted.get("trigger_input_tokens")) or 150_000,
        "reserved_output_tokens": _positive_int(
            persisted.get("reserved_output_tokens")
        )
        or _positive_int(persisted.get("output_reserve_tokens"))
        or 2048,
        "keep_recent_turns": _positive_int(persisted.get("keep_recent_turns")) or 3,
        "summary_max_tokens": _positive_int(persisted.get("summary_max_tokens")) or 1024,
    }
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

    def mutate(data: dict[str, Any], _row: Any, _con: Any) -> SessionMutation:
        data[COMPACTION_STATE_KEY] = {
            "summary": summary,
            "compacted_message_count": max(0, int(compacted_message_count)),
            "updated_at": now_iso,
        }
        return SessionMutation()

    mutate_session_row(
        db_path,
        session_id,
        mutate,
        now_iso=now_iso,
        raise_if_missing=False,
    )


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
    tail_messages: Sequence[Any] = (),
) -> list[Any]:
    safe_count = min(max(0, compacted_count), len(conversation))
    if summary and safe_count > 0:
        return [
            *head_system,
            _summary_message(summary),
            *conversation[safe_count:],
            *tail_messages,
        ]
    return [*head_system, *conversation, *tail_messages]


def _split_transient_tail_messages(
    conversation: Sequence[Any],
) -> tuple[list[Any], list[Any]]:
    split_at = len(conversation)
    while split_at > 0:
        message = conversation[split_at - 1]
        if _role(message) != "user":
            break
        content = str(getattr(message, "content", "") or "")
        if not content.lstrip().startswith(VERIFICATION_TAIL_HEADING):
            break
        split_at -= 1
    return list(conversation[:split_at]), list(conversation[split_at:])


def _human_turn_starts(conversation: Sequence[Any]) -> list[int]:
    return [idx for idx, message in enumerate(conversation) if _is_human(message)]


def _choose_old_end(
    conversation: Sequence[Any],
    compacted_count: int,
    *,
    keep_recent_turns: int,
    threshold: int,
    head_tokens: int,
    tail_tokens: int,
    tool_tokens: int,
    existing_summary: str,
    summary_max_tokens: int,
) -> int | None:
    human_starts = _human_turn_starts(conversation)
    if len(human_starts) < 1:
        return None
    first_index = max(0, len(human_starts) - keep_recent_turns)
    candidates = [index for index in human_starts[first_index:] if index > compacted_count]
    if not candidates:
        return None
    existing_summary_tokens = estimate_text_tokens(existing_summary)
    wrapper_tokens = estimate_message_tokens(_summary_message(""))
    for position, candidate in enumerate(candidates):
        old_span = conversation[compacted_count:candidate]
        if not old_span:
            continue
        retained = conversation[candidate:]
        old_tokens = estimate_messages_tokens(old_span)
        retained_tokens = estimate_messages_tokens(retained)
        fixed_tokens = (
            head_tokens
            + wrapper_tokens
            + retained_tokens
            + tail_tokens
            + tool_tokens
        )
        summary_limit = _clamp_summary_limit(
            summary_max_tokens,
            threshold,
            fixed_tokens,
        )
        estimated_summary = min(
            summary_limit,
            existing_summary_tokens + max(16, old_tokens // 4),
        )
        projected = fixed_tokens + estimated_summary
        if projected <= threshold or position == len(candidates) - 1:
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
    max_summary_tokens: int,
) -> str:
    if not provider_id or not model_id:
        return enforce_summary_limit(
            _fallback_summary(previous_summary, old_messages),
            max_summary_tokens,
        )
    try:
        compaction_session_id = f"{session_id}{COMPACTION_SESSION_SUFFIX}"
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
            if get_active_run_budget() is not None:
                response = await invoke_provider_model(
                    lambda pid, mid: model_resolver(pid, mid, compaction_session_id),
                    (provider_id, model_id),
                    prompt,
                )
            else:
                model = model_resolver(provider_id, model_id, compaction_session_id)
                response = await model.ainvoke(prompt)
        finally:
            var_child_runnable_config.reset(token)
        summary = extract_text_content(response).strip()
        if summary:
            return enforce_summary_limit(summary, max_summary_tokens)
    except (RunOwnershipLost, RunBudgetExceeded, GraphBubbleUp):
        raise
    except Exception:
        logger.warning(
            "Context compaction model call failed for session %s; using fallback summary",
            session_id,
            exc_info=True,
        )
    return enforce_summary_limit(
        _fallback_summary(previous_summary, old_messages),
        max_summary_tokens,
    )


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
        head_system, conversation_with_tail = _split_leading_system_messages(messages)
        conversation, tail_messages = _split_transient_tail_messages(conversation_with_tail)
        if not conversation:
            return list(messages)
        policy = load_compaction_policy(self._db_path)
        limits = detect_model_limits(
            self._inner,
            db_path=self._db_path,
            provider_id=self._provider_id,
            model_id=self._model_id,
        )
        threshold = effective_input_budget(policy, limits)
        head_tokens = estimate_messages_tokens(head_system)
        tail_tokens = estimate_messages_tokens(tail_messages)
        wrapper_tokens = estimate_message_tokens(_summary_message(""))
        compacted_count = min(state["compacted_message_count"], len(conversation))
        retained_before = conversation[compacted_count:]
        summary_limit = effective_summary_limit(
            policy,
            threshold,
            head_tokens
            + wrapper_tokens
            + estimate_messages_tokens(retained_before)
            + tail_tokens
            + self._tool_tokens,
        )
        summary = enforce_summary_limit(
            state["summary"],
            summary_limit,
        )
        effective = _build_effective_messages(
            head_system,
            conversation,
            summary,
            compacted_count,
            tail_messages,
        )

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
        if max(effective_tokens, previous_usage) <= threshold:
            return effective

        current_summary = summary
        current_compacted = compacted_count
        while True:
            old_end = _choose_old_end(
                conversation,
                current_compacted,
                keep_recent_turns=policy["keep_recent_turns"],
                threshold=threshold,
                head_tokens=head_tokens,
                tail_tokens=tail_tokens,
                tool_tokens=self._tool_tokens,
                existing_summary=current_summary,
                summary_max_tokens=policy["summary_max_tokens"],
            )
            if old_end is None or old_end <= current_compacted:
                break
            old_span = conversation[current_compacted:old_end]
            retained_after = conversation[old_end:]
            summary_limit = effective_summary_limit(
                policy,
                threshold,
                head_tokens
                + wrapper_tokens
                + estimate_messages_tokens(retained_after)
                + tail_tokens
                + self._tool_tokens,
            )
            current_summary = await _summarize_old_span(
                self._model_resolver,
                provider_id=self._provider_id,
                model_id=self._model_id,
                session_id=self._session_id,
                old_messages=old_span,
                previous_summary=current_summary,
                max_summary_tokens=summary_limit,
            )
            check_compaction_write_deadline()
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
                tail_messages,
            )
            if estimate_messages_tokens(effective) + self._tool_tokens <= threshold:
                break
        return effective

    async def prepare_invocation(self, input: Any) -> tuple[Any, Any]:
        if isinstance(input, (list, tuple)) and input and not isinstance(input[0], (list, tuple)):
            input = await self._prepare_input(list(input))
        return self._inner, input

    async def ainvoke(self, input: Any, config: Any = None, **kwargs: Any) -> Any:
        inner, prepared = await self.prepare_invocation(input)
        if config is None:
            return await inner.ainvoke(prepared, **kwargs)
        return await inner.ainvoke(prepared, config=config, **kwargs)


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
