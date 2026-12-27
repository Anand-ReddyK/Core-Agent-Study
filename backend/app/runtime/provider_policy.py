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
from app.runtime.provider_fallback import (
    FALLBACK_INTERRUPT,
    FallbackChoice,
    FallbackDenied,
    active_fallback_grant,
    check_fallback_capabilities,
    load_fallback_grant,
)
from app.runtime.run_budget import RunBudgetExceeded, get_active_run_budget
from app.runtime.streaming import emit_model_replacement, emit_stage

MODEL_ATTEMPT_TIMEOUT = 15.0
MODEL_CALL_TIMEOUT = 30.0
MODEL_MAX_ATTEMPTS = 3
single_provider_attempt = ContextVar("single_provider_attempt", default=False)
_call_deadline: ContextVar[float] = ContextVar("provider_call_deadline", default=math.inf)
_PRIMARY_ACCESS_FAILURES = {
    "INVALID_API_KEY", "PROVIDER_PERMISSION_DENIED", "MODEL_UNAVAILABLE",
    "PROVIDER_NOT_FOUND", "PROVIDER_DISABLED", "MISSING_API_KEY", "MODEL_NOT_SPECIFIED",
}
_CONTROL_FLOW = (RunOwnershipLost, RunBudgetExceeded, GraphBubbleUp)


class ProviderFailure(ApiProblem):
    def __init__(self, code: str, message: str, *, transient: bool = False) -> None:
        super().__init__(502, code, message)
        self.transient = transient


def _deadline_error() -> ProviderFailure:
    return ProviderFailure("PROVIDER_TIMEOUT", "The model call reached its deadline. Try again.")


def _provider_response(exc: Exception) -> tuple[Exception, Any]:
    # Google's LangChain adapter chains the original HTTP error for classified 4xx responses.
    cause = exc.__cause__
    source = cause if isinstance(cause, GoogleAPIError) else exc
    return source, getattr(source, "response", None)


def _provider_failure(exc: Exception) -> ProviderFailure:
    if isinstance(exc, ProviderFailure):
        return exc
    if isinstance(exc, ApiProblem) and exc.code in {
        "PROVIDER_NOT_FOUND", "PROVIDER_DISABLED", "MISSING_API_KEY", "MODEL_NOT_SPECIFIED",
    }:
        return ProviderFailure(exc.code, "The selected provider or model is not configured. Check Settings.")
    source, response = _provider_response(exc)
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


def _retry_after(exc: Exception) -> float | None:
    _, response = _provider_response(exc)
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
    return None


def check_compaction_write_deadline() -> None:
    """Stop before starting a compaction write; once started, do not retry it."""
    deadline = _call_deadline.get()
    if asyncio.get_running_loop().time() >= deadline:
        raise _deadline_error()
    budget = get_active_run_budget()
    if budget is not None:
        if stop := budget.check_active_dispatch():
            raise RunBudgetExceeded(stop, budget.envelope)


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
    fallback_resume_reason: str | None = None,
) -> Any:
    """Retry transient model failures before graph dispatch, fencing streamed output."""
    budget = get_active_run_budget()
    loop = asyncio.get_running_loop()
    deadline = min(_call_deadline.get(), loop.time() + MODEL_CALL_TIMEOUT)
    grant = (
        load_fallback_grant(budget.envelope)
        if learn_fallback_subject and tools is not None and budget is not None
        and "provider_fallback_used" not in budget.envelope
        and not any(item["status"] == "attempted" for item in budget.envelope.get("provider_fallback_outcomes", ()))
        else None
    )

    def remaining_time() -> float:
        check_run_ownership()
        remaining = deadline - loop.time()
        if budget is None:
            return remaining
        budget.require_model_call_available()
        return min(remaining, float(budget.allowances["deadline_seconds"]))

    def resolve_primary() -> Any:
        attempt_token = single_provider_attempt.set(True)
        try:
            model = resolve(*selection)
            return model.bind_tools(tools) if tools is not None and hasattr(model, "bind_tools") else model
        except _CONTROL_FLOW:
            raise
        except Exception as exc:
            raise _provider_failure(exc) from None
        finally:
            single_provider_attempt.reset(attempt_token)

    async def attempt_model(
        runnable: Any, result: _AttemptOutput, attempt_id: str, fallback_choice: FallbackChoice | None = None,
    ) -> Any:
        time_left = remaining_time()
        if time_left <= 0:
            raise _deadline_error()
        config = merge_configs(ensure_config(), {
            "callbacks": [result],
            "metadata": {"provider_model_attempt": attempt_id, "provider_internal": tools is None},
        })
        kwargs = {"fallback_choice": fallback_choice} if fallback_choice is not None else {}
        async with asyncio.timeout(min(time_left, MODEL_ATTEMPT_TIMEOUT)):
            response = await runnable.ainvoke(messages, config=config, **kwargs)
        return _validate_tool_proposal(response, result) if tools is not None and isinstance(response, AIMessage) else response

    def consume_partial(output: _AttemptOutput) -> bool:
        if not output.chunks or output.completed:
            return False
        partial = merge_chat_generation_chunks(output.chunks)
        if partial is not None and budget is not None:
            budget.consume_model_response(partial.message, messages)
        return partial is not None

    async def try_fallback(primary_code: str) -> Any:
        assert budget is not None and grant is not None
        choice = FallbackChoice(provider_id=grant.provider_id, model_id=grant.model_id, reason=primary_code)
        label = "Authorized fallback model"
        target = f"{grant.provider_id}/{grant.model_id}"
        if remaining_time() <= 0:
            raise _deadline_error()
        async with AsyncExitStack() as stack:
            try:
                if (grant.provider_id, grant.model_id.strip()) == selection:
                    raise FallbackDenied("same_selection", "The fallback matches the selected model.")
                if grant.subject_id != learn_fallback_subject or grant.subject_id != budget.envelope["subject_id"]:
                    raise FallbackDenied("subject_scope", "The fallback is not authorized for this Subject.")
                if float(budget.allowances["estimated_cost_usd"]) > grant.max_estimated_cost_usd:
                    raise FallbackDenied("cost", "The fallback cost authorization does not cover the remaining Run allowance.")
                grant_token = active_fallback_grant.set(grant)
                try:
                    model = resolve(grant.provider_id, grant.model_id)
                finally:
                    active_fallback_grant.reset(grant_token)
                client = getattr(model, "http_async_client", None)
                if client is not None:
                    stack.push_async_callback(client.aclose)
                check_fallback_capabilities(model, grant)
                alternate = model.bind_tools(tools)
            except _CONTROL_FLOW:
                raise
            except Exception as exc:
                denied = exc if isinstance(exc, FallbackDenied) else FallbackDenied(
                    "model_configuration", "The fallback model could not be configured.",
                )
                denied.primary_code = primary_code
                budget.record_provider_fallback(choice, "denied", constraint=denied.constraint)
                await emit_stage(FALLBACK_INTERRUPT, label, "error", f"{target}: {denied.message}")
                raise denied from None
            await emit_stage(FALLBACK_INTERRUPT, label, "running", target)
            attempt_id, output = uuid.uuid4().hex, _AttemptOutput()
            started = budget.accounting["model_calls_started"]
            try:
                response = await attempt_model(alternate, output, attempt_id, choice)
            except _CONTROL_FLOW:
                raise
            except Exception as exc:
                failure = _provider_failure(exc)
                if consume_partial(output):
                    await emit_model_replacement(attempt_id, failure.code)
                if budget.accounting["model_calls_started"] > started:
                    budget.record_provider_fallback(choice, "failed", error_code=failure.code)
                await emit_stage(FALLBACK_INTERRUPT, label, "error", f"{target}: {failure.message}")
                raise failure from None
            budget.record_provider_fallback(choice, "succeeded")
            await emit_stage(FALLBACK_INTERRUPT, label, "done", target)
            return response

    if remaining_time() <= 0:
        raise _deadline_error()
    if grant is not None and fallback_resume_reason is not None:
        return await try_fallback(fallback_resume_reason)
    try:
        runnable = resolve_primary()
    except ProviderFailure as failure:
        if grant is not None and failure.code in _PRIMARY_ACCESS_FAILURES:
            return await try_fallback(failure.code)
        raise

    # Charge preparation to the same deadline. Await the compaction write once started.
    prepare = getattr(runnable, "prepare_invocation", None)
    if prepare is not None:
        deadline_token = _call_deadline.set(deadline)
        try:
            runnable, messages = await prepare(messages)
        finally:
            _call_deadline.reset(deadline_token)

    max_attempts = 1 if fallback_resume_reason is not None else MODEL_MAX_ATTEMPTS
    for attempt in range(1, max_attempts + 1):
        attempt_id, output = uuid.uuid4().hex, _AttemptOutput()
        try:
            return await attempt_model(runnable, output, attempt_id)
        except _CONTROL_FLOW:
            raise
        except Exception as exc:
            failure = _provider_failure(exc)
            partial = consume_partial(output)
            switch = grant is not None and attempt < max_attempts and (
                failure.code in _PRIMARY_ACCESS_FAILURES
                or (failure.transient and attempt == max_attempts - 1)
            )
            if output.completed or not (switch or (failure.transient and attempt < max_attempts)):
                raise failure from None
            delay = _retry_after(exc)
            if delay is None:
                delay = random.uniform(0.0, min(2.0, 0.25 * 2 ** (attempt - 1))) if failure.transient else 0.0
            if delay >= remaining_time():
                raise failure from None
            if partial and tools is not None:
                await emit_model_replacement(attempt_id, failure.code)
            await asyncio.sleep(delay)
            if switch:
                return await try_fallback(failure.code)
