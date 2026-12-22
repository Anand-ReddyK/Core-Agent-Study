"""Web search provider connectivity and credential testing."""

import time
from typing import Any

import httpx

from app.domain.providers import (
    SEARCH_PROVIDERS,
    redact_secrets,
    validate_base_url,
)
from app.errors import ApiProblem
from app.runtime.model_discovery import (
    DISCOVERY_TIMEOUT_SECONDS,
    extract_upstream_error_detail,
)

DEFAULT_TAVILY_BASE_URL = "https://api.tavily.com"
DEFAULT_BRAVE_BASE_URL = "https://api.search.brave.com"
DEFAULT_SERPER_BASE_URL = "https://google.serper.dev"
DEFAULT_EXA_BASE_URL = "https://api.exa.ai"


def _build_search_test_request(
    provider: str,
    api_key: str,
    base_url: str | None,
) -> tuple[str, str, dict[str, str], dict[str, str], dict[str, Any] | None]:
    """Return (method, url, headers, params, json_body) for a minimal search probe."""
    if provider == "tavily":
        base = (base_url or DEFAULT_TAVILY_BASE_URL).rstrip("/")
        url = base if base.endswith("/search") else f"{base}/search"
        return (
            "POST",
            url,
            {
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            {},
            {"query": "test", "search_depth": "basic", "max_results": 1},
        )

    if provider == "brave":
        base = (base_url or DEFAULT_BRAVE_BASE_URL).rstrip("/")
        url = base if base.endswith("/web/search") else f"{base}/res/v1/web/search"
        return (
            "GET",
            url,
            {
                "Accept": "application/json",
                "X-Subscription-Token": api_key,
            },
            {"q": "test", "count": "1"},
            None,
        )

    if provider == "serper":
        base = (base_url or DEFAULT_SERPER_BASE_URL).rstrip("/")
        url = base if base.endswith("/search") else f"{base}/search"
        return (
            "POST",
            url,
            {
                "X-API-KEY": api_key,
                "Content-Type": "application/json",
            },
            {},
            {"q": "test", "num": 1},
        )

    if provider == "exa":
        base = (base_url or DEFAULT_EXA_BASE_URL).rstrip("/")
        url = base if base.endswith("/search") else f"{base}/search"
        return (
            "POST",
            url,
            {
                "x-api-key": api_key,
                "Content-Type": "application/json",
            },
            {},
            {"query": "test", "type": "auto", "numResults": 1},
        )

    allowed = ", ".join(SEARCH_PROVIDERS)
    raise ApiProblem(
        400,
        "SEARCH_VALIDATION_ERROR",
        f"Unsupported search provider. Allowed values: {allowed}.",
        field="provider",
    )


def _count_search_results(provider: str, payload: Any) -> int | None:
    if not isinstance(payload, dict):
        return None
    if provider in {"tavily", "exa"}:
        items = payload.get("results")
        return len(items) if isinstance(items, list) else None
    if provider == "brave":
        web = payload.get("web")
        items = web.get("results") if isinstance(web, dict) else None
        return len(items) if isinstance(items, list) else None
    if provider == "serper":
        items = payload.get("organic")
        return len(items) if isinstance(items, list) else None
    return None


def _error_body(
    provider: str,
    code: str,
    message: str,
    *,
    latency_ms: int | None = None,
    field: str | None = None,
) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if field is not None:
        error["field"] = field
    return {
        "ok": False,
        "provider": provider,
        "latency_ms": latency_ms,
        "result_count": None,
        "detail": message,
        "error": error,
    }


async def test_search_connection(
    *,
    provider: str,
    api_key: str | None,
    base_url: str | None,
    http_transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[int, dict[str, Any]]:
    """Probe a web search provider API key and endpoint, returning (http_status, body)."""
    if provider not in SEARCH_PROVIDERS:
        allowed = ", ".join(SEARCH_PROVIDERS)
        return (
            400,
            _error_body(
                provider,
                "SEARCH_VALIDATION_ERROR",
                f"Unsupported search provider. Allowed values: {allowed}.",
                field="provider",
            ),
        )

    try:
        validated_url = validate_base_url(
            base_url,
            required=False,
            error_code="SEARCH_VALIDATION_ERROR",
        )
    except ApiProblem as exc:
        return (
            exc.status_code,
            _error_body(provider, exc.code, exc.message, field=exc.field),
        )

    cleaned_key = (api_key or "").strip()
    if not cleaned_key:
        return (
            400,
            _error_body(
                provider,
                "MISSING_API_KEY",
                f"Web search provider '{provider}' requires an API key.",
                field="api_key",
            ),
        )

    secrets = (cleaned_key,)
    method, url, headers, params, json_body = _build_search_test_request(
        provider,
        cleaned_key,
        validated_url,
    )

    started = time.monotonic()
    try:
        async with httpx.AsyncClient(
            transport=http_transport,
            timeout=DISCOVERY_TIMEOUT_SECONDS,
        ) as client:
            response = await client.request(
                method,
                url,
                headers=headers,
                params=params,
                json=json_body,
            )
    except httpx.TimeoutException as exc:
        detail = redact_secrets(str(exc), secrets).strip()
        return (
            502,
            _error_body(
                provider,
                "ENDPOINT_UNREACHABLE",
                f"Timed out contacting search provider '{provider}': {detail or 'request timed out'}.",
                latency_ms=int((time.monotonic() - started) * 1000),
            ),
        )
    except httpx.RequestError as exc:
        detail = redact_secrets(str(exc), secrets).strip()
        return (
            502,
            _error_body(
                provider,
                "ENDPOINT_UNREACHABLE",
                f"Could not reach search provider '{provider}': {detail or 'connection error'}.",
                latency_ms=int((time.monotonic() - started) * 1000),
            ),
        )

    latency_ms = int((time.monotonic() - started) * 1000)

    if response.status_code in {401, 403}:
        detail = extract_upstream_error_detail(response, secrets)
        suffix = f" ({detail})" if detail else ""
        return (
            401,
            _error_body(
                provider,
                "INVALID_API_KEY",
                f"Authentication failed for search provider '{provider}' (HTTP {response.status_code}){suffix}.",
                latency_ms=latency_ms,
                field="api_key",
            ),
        )

    if response.status_code == 429:
        detail = extract_upstream_error_detail(response, secrets)
        suffix = f" ({detail})" if detail else ""
        return (
            429,
            _error_body(
                provider,
                "RATE_LIMITED",
                f"Search provider '{provider}' rate-limited the request (HTTP 429){suffix}.",
                latency_ms=latency_ms,
            ),
        )

    if response.status_code >= 400:
        detail = extract_upstream_error_detail(response, secrets)
        suffix = f" ({detail})" if detail else ""
        return (
            502,
            _error_body(
                provider,
                "ENDPOINT_UNREACHABLE",
                f"Search provider '{provider}' returned HTTP {response.status_code}{suffix}.",
                latency_ms=latency_ms,
            ),
        )

    try:
        payload = response.json()
    except ValueError:
        return (
            502,
            _error_body(
                provider,
                "ENDPOINT_UNREACHABLE",
                f"Search provider '{provider}' returned a non-JSON response.",
                latency_ms=latency_ms,
            ),
        )

    result_count = _count_search_results(provider, payload)
    summary = (
        f"Connected ({result_count} sample {'result' if result_count == 1 else 'results'})."
        if result_count is not None
        else "Connected."
    )
    return (
        200,
        {
            "ok": True,
            "provider": provider,
            "latency_ms": latency_ms,
            "result_count": result_count,
            "detail": summary,
            "error": None,
        },
    )
