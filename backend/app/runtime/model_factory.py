"""Multi-provider LangChain chat model factory."""

from typing import Any
from urllib.parse import urlparse

import httpx2
from langchain_anthropic import ChatAnthropic
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openai import ChatOpenAI

from app.domain.providers import (
    COMPATIBLE_KINDS,
    ProviderRecord,
    normalize_api_key,
    provider_secrets,
    redact_secrets,
    validate_base_url,
    validate_usable_provider,
)
from app.errors import ApiProblem
from app.runtime.role_suffix import strip_role_suffix

_DEFAULT_ANTHROPIC_THINKING_BUDGET = 1024
_DEFAULT_OPENAI_REASONING_EFFORT = "medium"
_KEYLESS_PLACEHOLDER = "not-needed"
_NATIVE_ENDPOINTS = {
    "google": "https://generativelanguage.googleapis.com",
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com",
}


def _is_opencode_provider(provider: ProviderRecord, base_url: str | None) -> bool:
    return "opencode" in provider.id.lower() or "opencode" in (base_url or "").lower()


def _url_matches(base_url: str | None, *, hosts: tuple[str, ...], path_prefix: str | None = None) -> bool:
    if not base_url:
        return False
    parsed = urlparse(base_url)
    host = (parsed.hostname or "").lower()
    if not any(host == candidate or host.endswith(f".{candidate}") for candidate in hosts):
        return False
    return path_prefix is None or parsed.path.lower().startswith(path_prefix)


def _commandcode_route(base_url: str | None) -> bool:
    return _url_matches(base_url, hosts=("commandcode.ai",), path_prefix="/provider")


def _xai_route(base_url: str | None) -> bool:
    return _url_matches(base_url, hosts=("x.ai",))


def _with_header(headers: dict[str, str], name: str, value: str) -> dict[str, str]:
    cleaned = {k: v for k, v in headers.items() if k.lower() != name.lower()}
    cleaned[name] = value
    return cleaned


def _google_thinking_kwargs(thinking: bool | dict[str, Any] | None) -> dict[str, Any]:
    if thinking is None:
        return {}
    if thinking is True:
        return {"include_thoughts": True}
    if thinking is False:
        return {"include_thoughts": False, "thinking_budget": 0}

    kwargs: dict[str, Any] = {}
    if thinking.get("enabled") is False:
        kwargs["include_thoughts"] = False
        kwargs["thinking_budget"] = 0
    elif thinking.get("enabled") is True:
        kwargs["include_thoughts"] = True

    budget = (
        thinking["thinking_budget"]
        if thinking.get("thinking_budget") is not None
        else thinking.get("budget_tokens")
    )
    if budget is not None:
        kwargs["thinking_budget"] = int(budget)

    level = thinking.get("thinking_level") or thinking.get("effort")
    if level is not None:
        kwargs["reasoning_effort"] = str(level)
    return kwargs


def _openai_thinking_kwargs(
    thinking: bool | dict[str, Any] | None,
    *,
    compatible: bool = False,
) -> dict[str, Any]:
    if not thinking:
        return {}
    if thinking is True:
        return (
            {"reasoning_effort": _DEFAULT_OPENAI_REASONING_EFFORT}
            if compatible
            else {"reasoning": {"effort": _DEFAULT_OPENAI_REASONING_EFFORT}}
        )
    if thinking.get("enabled") is False:
        return {}

    effort = thinking.get("effort") or thinking.get("reasoning_effort")
    if compatible:
        # ChatOpenAI flips use_responses_api=True when passed reasoning={...};
        # OpenAI-compatible /chat/completions endpoints require reasoning_effort.
        if effort is not None:
            return {"reasoning_effort": str(effort)}
        if thinking.get("enabled") is True:
            return {"reasoning_effort": _DEFAULT_OPENAI_REASONING_EFFORT}
        return {}

    reasoning: dict[str, Any] = {}
    if effort is not None:
        reasoning["effort"] = str(effort)
    if thinking.get("summary") is not None:
        reasoning["summary"] = str(thinking["summary"])
    if reasoning:
        return {"reasoning": reasoning}
    if thinking.get("enabled") is True:
        return {"reasoning": {"effort": _DEFAULT_OPENAI_REASONING_EFFORT}}
    return {}


def _anthropic_thinking_kwargs(thinking: bool | dict[str, Any] | None) -> dict[str, Any]:
    if thinking is None:
        return {}
    if thinking is True:
        return {
            "thinking": {
                "type": "enabled",
                "budget_tokens": _DEFAULT_ANTHROPIC_THINKING_BUDGET,
            }
        }
    if thinking is False or thinking.get("enabled") is False:
        return {"thinking": {"type": "disabled"}}

    budget = thinking.get("budget_tokens")
    if budget is not None:
        return {"thinking": {"type": "enabled", "budget_tokens": int(budget)}}
    if thinking.get("enabled") is True:
        return {
            "thinking": {
                "type": "enabled",
                "budget_tokens": _DEFAULT_ANTHROPIC_THINKING_BUDGET,
            }
        }
    return {}


def _build_headers(
    provider: ProviderRecord,
    base_url: str | None,
    *,
    session_id: str | None,
) -> dict[str, str]:
    headers = dict(provider.extra_headers)
    session_id = strip_role_suffix(session_id)
    if not session_id:
        return headers
    if session_id and _is_opencode_provider(provider, base_url) and provider.kind == "openai_compatible":
        # Documents x-opencode-session for Responses WebSocket; keep the existing
        # compatible HTTP header behavior without changing transport here.
        headers = _with_header(headers, "x-opencode-session", session_id)
    if _commandcode_route(base_url):
        headers = _with_header(headers, "CommandCode-Session-Id", session_id)
    if _xai_route(base_url):
        headers = _with_header(headers, "x-grok-conv-id", session_id)
    return headers


def build_chat_model(
    provider: ProviderRecord,
    model_id: str,
    *,
    session_id: str | None = None,
    temperature: float | None = None,
    thinking: bool | dict[str, Any] | None = None,
    streaming: bool = True,
    single_attempt: bool = False,
    native_fallback: bool = False,
) -> BaseChatModel:
    """Instantiate a LangChain chat model for the given provider profile and model ID."""
    validate_usable_provider(provider)

    cleaned_model = (model_id or "").strip()
    if not cleaned_model:
        raise ApiProblem(
            400,
            "MODEL_NOT_SPECIFIED",
            "A non-empty model_id is required.",
            provider_id=provider.id,
            field="model_id",
        )

    api_key = normalize_api_key(provider.api_key)
    base_url = validate_base_url(
        provider.base_url,
        required=(provider.kind in COMPATIBLE_KINDS),
        provider_id=provider.id,
    )
    if native_fallback:
        base_url = _NATIVE_ENDPOINTS[provider.kind]

    try:
        if provider.kind == "google":
            kwargs: dict[str, Any] = {
                "model": cleaned_model,
                "google_api_key": api_key,
                "streaming": streaming,
                **_google_thinking_kwargs(thinking),
            }
            if single_attempt:
                # Google counts total attempts; OpenAI and Anthropic count retries.
                kwargs["max_retries"] = 1
            if native_fallback:
                kwargs["vertexai"] = False
                kwargs["client_args"] = {"follow_redirects": False}
            if base_url is not None:
                kwargs["base_url"] = base_url
            if temperature is not None:
                kwargs["temperature"] = temperature
            headers = _build_headers(provider, base_url, session_id=session_id)
            if headers:
                kwargs["additional_headers"] = headers
            return ChatGoogleGenerativeAI(**kwargs)

        if provider.kind in {"openai", "openai_compatible"}:
            is_compat = provider.kind == "openai_compatible"
            headers = _build_headers(provider, base_url, session_id=session_id)
            kwargs = {
                "model": cleaned_model,
                "api_key": (api_key or _KEYLESS_PLACEHOLDER) if is_compat else api_key,
                "streaming": streaming,
                **_openai_thinking_kwargs(thinking, compatible=is_compat),
            }
            if single_attempt:
                kwargs["max_retries"] = 0
            if native_fallback:
                kwargs["http_async_client"] = httpx2.AsyncClient(follow_redirects=False)
            if base_url is not None:
                kwargs["base_url"] = base_url
            if temperature is not None:
                kwargs["temperature"] = temperature
            if headers:
                kwargs["default_headers"] = headers
            return ChatOpenAI(**kwargs)

        if provider.kind in {"anthropic", "anthropic_compatible"}:
            kwargs = {
                "model": cleaned_model,
                "api_key": api_key,
                "streaming": streaming,
                **_anthropic_thinking_kwargs(thinking),
            }
            if single_attempt:
                kwargs["max_retries"] = 0
            if native_fallback:
                kwargs["http_async_client"] = httpx2.AsyncClient(follow_redirects=False)
            if base_url is not None:
                normalized_base = base_url.rstrip("/")
                if normalized_base.endswith("/v1"):
                    normalized_base = normalized_base[:-3].rstrip("/")
                if normalized_base:
                    kwargs["base_url"] = normalized_base
            if temperature is not None:
                kwargs["temperature"] = temperature
            headers = _build_headers(provider, base_url, session_id=session_id)
            if headers:
                kwargs["default_headers"] = headers
            return ChatAnthropic(**kwargs)
    except ApiProblem:
        raise
    except Exception as exc:
        safe_msg = redact_secrets(str(exc), provider_secrets(provider))
        raise ApiProblem(
            400,
            "PROVIDER_VALIDATION_ERROR",
            f"Failed to configure model '{cleaned_model}' for provider '{provider.id}': {safe_msg}",
            provider_id=provider.id,
        ) from exc

    raise ApiProblem(
        400,
        "PROVIDER_VALIDATION_ERROR",
        f"Unsupported provider kind '{provider.kind}'.",
        provider_id=provider.id,
        field="kind",
    )
