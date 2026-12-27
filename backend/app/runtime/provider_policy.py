"""Bounded recovery for model invocations, outside LangGraph scheduling."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import AsyncExitStack
from contextvars import ContextVar
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import math
import random
from typing import Any
import uuid

import anthropic
from google.genai.errors import APIError as GoogleAPIError
import httpx
import httpx2
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.exceptions import IncompleteStreamError
from langchain_core.language_models.chat_models import merge_chat_generation_chunks
from langchain_core.messages import AIMessage
from langchain_core.messages.tool import invalid_tool_call
from langchain_core.outputs import ChatGenerationChunk
from langchain_core.runnables.config import ensure_config, merge_configs
from langgraph.errors import GraphBubbleUp
import openai

from app.db import RunOwnershipLost, check_run_ownership
from app.errors import ApiProblem
from app.runtime.run_budget import RunBudgetExceeded, get_active_run_budget
from app.runtime.streaming import emit_model_replacement, emit_stage

MODEL_ATTEMPT_TIMEOUT = 15.0
MODEL_CALL_TIMEOUT = 30.0
MODEL_MAX_ATTEMPTS = 3
single_provider_attempt = ContextVar("single_provider_attempt", default=False)
fallback_provider_revision: ContextVar[str | None] = ContextVar("fallback_provider_revision", default=None)


class ProviderFailure(ApiProblem):
    def __init__(self, code: str, message: str, *, transient: bool = False) -> None:
        super().__init__(502, code, message)
        self.transient = transient


def fallback_unavailable() -> ProviderFailure:
    return ProviderFailure(
        "PROVIDER_FALLBACK_UNAVAILABLE",
        "The authorized fallback no longer meets the recipient, scope, capability, or cost requirements. "
        "Check the model and authorize a fallback on a new Learn run.",
    )


def _google_cause(exc: Exception) -> Exception:
    cause = exc.__cause__
    return cause if isinstance(cause, GoogleAPIError) else exc


def _provider_failure(exc: Exception) -> ProviderFailure:
    if isinstance(exc, ProviderFailure):
        return exc
    if isinstance(exc, ApiProblem) and exc.code in {
        "PROVIDER_NOT_FOUND", "PROVIDER_DISABLED", "MISSING_API_KEY", "MODEL_NOT_SPECIFIED",
    }:
        return ProviderFailure(exc.code, "The selected provider or model is not configured. Check Settings.")
    # Google's LangChain adapter chains the original HTTP error for classified 4xx responses.
    source = _google_cause(exc)
    response = getattr(source, "response", None)
    status = source.code if isinstance(source, GoogleAPIError) else getattr(source, "status_code", None)
    status = status or getattr(response, "status_code", None)
    if status == 401:
        return ProviderFailure("INVALID_API_KEY", "Provider authentication failed. Check the API key in Settings.")
    if status == 403:
        return ProviderFailure("PROVIDER_PERMISSION_DENIED", "Check provider permissions and model access in Settings.")
    if status == 429:
        return ProviderFailure("RATE_LIMITED", "Provider rate limit reached. Wait before trying again.", transient=True)
    if status in {408, 504} or isinstance(
        exc, (TimeoutError, httpx.TimeoutException, httpx2.TimeoutException, openai.APITimeoutError, anthropic.APITimeoutError),
    ):
        return ProviderFailure("PROVIDER_TIMEOUT", "The provider took too long to respond. Try again.", transient=True)
    if status in {500, 502, 503, 529}:
        return ProviderFailure("PROVIDER_UNAVAILABLE", "The provider is temporarily unavailable. Try again.", transient=True)
    if isinstance(exc, IncompleteStreamError):
        return ProviderFailure("PROVIDER_STREAM_INCOMPLETE", "The provider ended the reply early. Try again.", transient=True)
    if isinstance(
        exc,
        (
            ConnectionError, httpx.NetworkError, httpx2.NetworkError, httpx.RemoteProtocolError,
            httpx2.RemoteProtocolError, openai.APIConnectionError, anthropic.APIConnectionError,
        ),
    ):
        return ProviderFailure(
            "ENDPOINT_UNREACHABLE", "Could not reach the provider. Check its endpoint and network access.", transient=True,
        )
    if status == 404:
        return ProviderFailure("MODEL_UNAVAILABLE", "The selected model is unavailable. Check model access in Settings.")
    if status in {400, 422}:
        return ProviderFailure("PROVIDER_REQUEST_REJECTED", "The provider rejected the request. Check model capabilities in Settings.")
    return ProviderFailure("STREAM_ERROR", "The model call failed. Check the provider settings or try again.")


def _retry_delay(exc: Exception, attempt: int) -> float:
    source = _google_cause(exc)
    response = getattr(source, "response", None)
    headers = httpx.Headers(getattr(response, "headers", None) or {})
    for header, divisor in (("retry-after-ms", 1000), ("retry-after", 1)):
        value = headers.get(header)
        if value is None:
            continue
        try:
            delay = float(value) / divisor
        except ValueError:
            if header != "retry-after":
                continue
            try:
                retry_at = parsedate_to_datetime(value)
                if retry_at.tzinfo is None:
                    retry_at = retry_at.replace(tzinfo=timezone.utc)
                delay = (retry_at - datetime.now(timezone.utc)).total_seconds()
            except (ValueError, TypeError, OverflowError):
                continue
        if not math.isnan(delay):
            return max(0.0, delay)
    return random.uniform(0.0, min(2.0, 0.25 * 2 ** (attempt - 1)))


class _AttemptOutput(BaseCallbackHandler):
    run_inline = True

    def __init__(self) -> None:
        self.chunks: list[ChatGenerationChunk] = []
        self.completed = False

    def on_llm_new_token(self, token: str, **kwargs: Any) -> None:
        chunk = kwargs.get("chunk")
        if isinstance(chunk, ChatGenerationChunk):
            self.chunks.append(chunk)

    def on_llm_end(self, response: Any, **kwargs: Any) -> None:
        self.completed = True


def _validate_tool_proposal(response: AIMessage, output: _AttemptOutput) -> AIMessage:
    if not response.tool_calls:
        return response
    metadata = response.response_metadata
    stop_reason = str(metadata.get("finish_reason") or metadata.get("stop_reason") or "").lower()
    invalid_ids = set()
    if stop_reason in {"length", "max_tokens", "model_context_window_exceeded"}:
        invalid_ids = {call["id"] for call in response.tool_calls}
    elif output.chunks:
        # LangChain's incremental parser may auto-close JSON even in its final AIMessage.
        merged = merge_chat_generation_chunks(output.chunks)
        for call in getattr(merged.message, "tool_call_chunks", ()) if merged else ():
            try:
                arguments = json.loads(call["args"] or "")
            except ValueError:
                arguments = None
            if not isinstance(arguments, dict):
                invalid_ids.add(call["id"])
    if not invalid_ids:
        return response
    return response.model_copy(update={
        "tool_calls": [call for call in response.tool_calls if call["id"] not in invalid_ids],
        "invalid_tool_calls": [
            *response.invalid_tool_calls,
            *(invalid_tool_call(name=call["name"], id=call["id"])
              for call in response.tool_calls if call["id"] in invalid_ids),
        ],
    })


async def invoke_provider_model(
    resolve: Callable[[str, str], Any],
    selection: tuple[str, str],
    messages: Any,
    *,
    tools: list[Any] | None = None,
    learn_fallback_subject: str | None = None,
) -> Any:
    """Retry transient model failures before graph dispatch, fencing streamed output."""
    budget = get_active_run_budget()
    grant = (
        budget.envelope.get("provider_fallback")
        if learn_fallback_subject and budget is not None and "provider_fallback_used" not in budget.envelope
        else None
    )

    def bind(model: Any) -> Any:
        if tools is not None and hasattr(model, "bind_tools"):
            return model.bind_tools(tools)
        return model

    async def prepare_fallback(stack: AsyncExitStack, failure: ProviderFailure) -> Any:
        assert budget is not None and grant is not None
        alternate = (grant["provider_id"], grant["model_id"])
        capabilities = set(grant["capabilities"])
        if (
            alternate == selection
            or grant["subject_id"] != learn_fallback_subject
            or grant["subject_id"] != budget.envelope["subject_id"]
            or grant["data_scope"] != "learn_session_context"
            or "tool_calling" not in capabilities
            or float(budget.allowances["estimated_cost_usd"]) > grant["max_estimated_cost_usd"]
        ):
            raise fallback_unavailable()
        revision = fallback_provider_revision.set(grant["provider_updated_at"])
        try:
            model = resolve(*alternate)
            client = getattr(model, "http_async_client", None)
            if client is not None:
                stack.push_async_callback(client.aclose)
            profile = getattr(model, "profile", None) or {}
            if any(profile.get(capability) is not True for capability in capabilities):
                raise fallback_unavailable()
            runnable = model.bind_tools(tools)
        except (RunOwnershipLost, RunBudgetExceeded, GraphBubbleUp):
            raise
        except Exception:
            raise fallback_unavailable() from None
        finally:
            fallback_provider_revision.reset(revision)
        budget.record_provider_fallback(provider_id=alternate[0], model_id=alternate[1], reason=failure.code)
        await emit_stage(
            "provider_fallback", "Using authorized fallback model", "done", f"{alternate[0]}/{alternate[1]}",
        )
        return runnable

    check_run_ownership()
    if budget is not None:
        budget.require_model_call_available()
    flag = single_provider_attempt.set(True)
    try:
        runnable = bind(resolve(*selection))
    except (RunOwnershipLost, RunBudgetExceeded, GraphBubbleUp):
        raise
    except Exception as exc:
        raise _provider_failure(exc) from None
    finally:
        single_provider_attempt.reset(flag)

    # Local compaction can persist state. Reuse its result rather than timing out or replaying those writes.
    prepare = getattr(runnable, "prepare_invocation", None)
    if prepare is not None:
        runnable, messages = await prepare(messages)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + MODEL_CALL_TIMEOUT

    def remaining_time() -> float:
        check_run_ownership()
        remaining = deadline - loop.time()
        if budget is None:
            return remaining
        budget.require_model_call_available()
        return min(remaining, float(budget.allowances["deadline_seconds"]))

    failure: ProviderFailure | None = None
    async with AsyncExitStack() as stack:
        for attempt in range(1, MODEL_MAX_ATTEMPTS + 1):
            time_left = remaining_time()
            if attempt == MODEL_MAX_ATTEMPTS and grant is not None and failure is not None and time_left > 0:
                runnable = await prepare_fallback(stack, failure)
                time_left = remaining_time()
            if time_left <= 0:
                raise ProviderFailure("PROVIDER_TIMEOUT", "The model call reached its deadline. Try again.")
            attempt_id = uuid.uuid4().hex
            output = _AttemptOutput()
            config = merge_configs(ensure_config(), {
                "callbacks": [output],
                "metadata": {"provider_model_attempt": attempt_id, "provider_internal": tools is None},
            })
            try:
                async with asyncio.timeout(min(time_left, MODEL_ATTEMPT_TIMEOUT)):
                    response = await runnable.ainvoke(messages, config=config)
            except (RunOwnershipLost, RunBudgetExceeded, GraphBubbleUp):
                raise
            except Exception as exc:
                failure = _provider_failure(exc)
                partial = merge_chat_generation_chunks(output.chunks) if output.chunks and not output.completed else None
                if partial is not None and budget is not None:
                    budget.consume_model_response(partial.message, messages)
                if output.completed or not failure.transient or attempt == MODEL_MAX_ATTEMPTS:
                    raise failure from None
                delay = _retry_delay(exc, attempt)
                if delay >= remaining_time():
                    raise failure from None
                if partial is not None and tools is not None:
                    await emit_model_replacement(attempt_id, failure.code)
            else:
                if tools is not None and isinstance(response, AIMessage):
                    return _validate_tool_proposal(response, output)
                return response
            await asyncio.sleep(delay)
