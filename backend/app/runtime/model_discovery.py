"""Provider /models discovery, SQLite caching, manual model management, and connection testing."""

from contextlib import closing
from pathlib import Path
import re
import time
from typing import Any, Literal
from urllib.parse import quote, quote_plus

import httpx

from app.db import connect_db, utc_now_iso
from app.domain.providers import (
    BASE_URL_REQUIRED_KINDS,
    KEY_REQUIRED_KINDS,
    ProviderRecord,
    validate_base_url,
)
from app.errors import ApiProblem
from app.routers.common import dump_json, load_json

DiscoveryStatus = Literal["ok", "cached", "unsupported", "error"]

DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
DEFAULT_ANTHROPIC_BASE_URL = "https://api.anthropic.com"
DEFAULT_GOOGLE_BASE_URL = "https://generativelanguage.googleapis.com"
ANTHROPIC_VERSION = "2023-06-01"
DISCOVERY_TIMEOUT_SECONDS = 15.0
UNSUPPORTED_STATUS_CODES: frozenset[int] = frozenset({404, 405, 501})

_QUERY_KEY_RE = re.compile(r"([?&]key=)[^&\s\"']+", re.IGNORECASE)
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-~+/=]+", re.IGNORECASE)


def sanitize_upstream_text(text: str, secret: str | None) -> str:
    """Strip raw/encoded API keys and key query params from upstream error messages."""
    sanitized = _QUERY_KEY_RE.sub(r"\1[REDACTED]", text)
    if secret:
        for variant in (secret, quote(secret, safe=""), quote_plus(secret)):
            if variant:
                sanitized = sanitized.replace(variant, "[REDACTED]")
    sanitized = _BEARER_RE.sub(r"\1[REDACTED]", sanitized)
    return sanitized.strip()


def _extract_upstream_error_detail(response: httpx.Response, secret: str | None) -> str:
    detail = ""
    try:
        payload = response.json()
    except ValueError:
        payload = None

    if isinstance(payload, dict):
        err = payload.get("error")
        if isinstance(err, dict):
            detail = str(err.get("message") or err.get("detail") or "")
        elif isinstance(err, str):
            detail = err
        elif payload.get("message"):
            detail = str(payload["message"])
        elif payload.get("detail"):
            detail = str(payload["detail"])
    if not detail:
        detail = response.text[:300]
    sanitized = sanitize_upstream_text(detail, secret)
    return sanitized[:240]


def _build_discovery_request(
    provider: ProviderRecord,
) -> tuple[str, dict[str, str], dict[str, str]]:
    """Build (url, headers, params) for a provider's /models endpoint."""
    api_key = (provider.api_key or "").strip() or None
    base_url = validate_base_url(
        provider.base_url,
        required=(provider.kind in BASE_URL_REQUIRED_KINDS),
        provider_id=provider.id,
    )
    extra = dict(provider.extra_headers)
    extra_lower = {k.lower() for k in extra}

    if provider.kind == "openai":
        base = (base_url or DEFAULT_OPENAI_BASE_URL).rstrip("/")
        url = base if base.endswith("/models") else f"{base}/models"
        headers = dict(extra)
        if api_key and "authorization" not in extra_lower:
            headers["Authorization"] = f"Bearer {api_key}"
        return url, headers, {}

    if provider.kind == "openai_compatible":
        assert base_url is not None
        base = base_url.rstrip("/")
        url = base if base.endswith("/models") else f"{base}/models"
        headers = dict(extra)
        if api_key and "authorization" not in extra_lower:
            headers["Authorization"] = f"Bearer {api_key}"
        return url, headers, {}

    if provider.kind in {"anthropic", "anthropic_compatible"}:
        base = (base_url or DEFAULT_ANTHROPIC_BASE_URL).rstrip("/")
        if base.endswith("/v1/models") or base.endswith("/models"):
            url = base
        elif base.endswith("/v1"):
            url = f"{base}/models"
        else:
            url = f"{base}/v1/models"
        headers = dict(extra)
        if api_key and "x-api-key" not in extra_lower:
            headers["x-api-key"] = api_key
        if "anthropic-version" not in extra_lower:
            headers["anthropic-version"] = ANTHROPIC_VERSION
        return url, headers, {}

    if provider.kind == "google":
        base = (base_url or DEFAULT_GOOGLE_BASE_URL).rstrip("/")
        if base.endswith("/v1beta/models"):
            url = base
        elif base.endswith("/v1beta"):
            url = f"{base}/models"
        else:
            url = f"{base}/v1beta/models"
        params = {"key": api_key} if api_key else {}
        return url, extra, params

    raise ApiProblem(
        400,
        "PROVIDER_VALIDATION_ERROR",
        f"Unsupported provider kind '{provider.kind}'.",
        provider_id=provider.id,
        field="kind",
    )


def _parse_models_payload(
    kind: str,
    payload: Any,
) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        raise ValueError("Expected JSON object from /models endpoint.")

    models: list[dict[str, Any]] = []
    seen: set[str] = set()

    if kind == "google":
        items = payload.get("models")
        if not isinstance(items, list):
            raise ValueError("Expected 'models' list in Google /models response.")
        for item in items:
            if not isinstance(item, dict):
                continue
            methods = item.get("supportedGenerationMethods")
            if isinstance(methods, list) and "generateContent" not in methods:
                continue
            raw_name = str(item.get("name") or "").strip()
            model_id = raw_name.removeprefix("models/").strip()
            if not model_id or model_id in seen:
                continue
            seen.add(model_id)
            display_name = str(item.get("displayName") or model_id).strip() or model_id
            capabilities: dict[str, Any] = (
                {"supported_generation_methods": methods}
                if isinstance(methods, list)
                else {}
            )
            models.append(
                {
                    "model_id": model_id,
                    "display_name": display_name,
                    "capabilities": capabilities,
                }
            )
        return models

    items = payload.get("data")
    if not isinstance(items, list):
        raise ValueError("Expected 'data' list in /models response.")
    for item in items:
        if not isinstance(item, dict):
            continue
        model_id = str(item.get("id") or "").strip()
        if not model_id or model_id in seen:
            continue
        seen.add(model_id)
        display_name = (
            str(item.get("display_name") or item.get("name") or model_id).strip()
            or model_id
        )
        models.append(
            {
                "model_id": model_id,
                "display_name": display_name,
                "capabilities": {},
            }
        )
    return models


def _list_stored_model_rows(db_path: Path, provider_id: str) -> list[dict[str, Any]]:
    with closing(connect_db(db_path)) as con:
        rows = con.execute(
            """
            SELECT model_id, display_name, source, capabilities_json, fetched_at
            FROM provider_models
            WHERE provider_id = ?
            ORDER BY model_id ASC, source ASC
            """,
            (provider_id,),
        ).fetchall()
    return [
        {
            "model_id": row["model_id"],
            "display_name": row["display_name"] or row["model_id"],
            "source": row["source"],
            "capabilities": load_json(row["capabilities_json"], {}),
            "fetched_at": row["fetched_at"],
        }
        for row in rows
    ]


def replace_discovered_models(
    db_path: Path,
    provider_id: str,
    models: list[dict[str, Any]],
    fetched_at: str,
) -> None:
    """Replace only source='discovered' rows for a provider; preserve source='manual' rows."""
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute(
                "DELETE FROM provider_models WHERE provider_id = ? AND source = 'discovered'",
                (provider_id,),
            )
            con.executemany(
                """
                INSERT INTO provider_models (
                    provider_id, model_id, display_name, source, capabilities_json, fetched_at
                ) VALUES (?, ?, ?, 'discovered', ?, ?)
                """,
                [
                    (
                        provider_id,
                        item["model_id"],
                        item["display_name"],
                        dump_json(item.get("capabilities", {})),
                        fetched_at,
                    )
                    for item in models
                ],
            )


def upsert_manual_model(
    db_path: Path,
    provider_id: str,
    model_id: str,
    display_name: str | None = None,
) -> dict[str, Any]:
    cleaned_id = model_id.strip()
    if not cleaned_id:
        raise ApiProblem(
            400,
            "PROVIDER_VALIDATION_ERROR",
            "model_id must not be blank.",
            provider_id=provider_id,
            field="model_id",
        )
    cleaned_display = (display_name or "").strip() or cleaned_id
    fetched_at = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute(
                """
                INSERT INTO provider_models (
                    provider_id, model_id, display_name, source, capabilities_json, fetched_at
                ) VALUES (?, ?, ?, 'manual', '{}', ?)
                ON CONFLICT(provider_id, model_id, source) DO UPDATE SET
                    display_name = excluded.display_name,
                    fetched_at = excluded.fetched_at
                """,
                (provider_id, cleaned_id, cleaned_display, fetched_at),
            )
    return {
        "model_id": cleaned_id,
        "display_name": cleaned_display,
        "source": "manual",
        "capabilities": {},
        "fetched_at": fetched_at,
    }


def delete_manual_model(db_path: Path, provider_id: str, model_id: str) -> None:
    cleaned_id = model_id.strip()
    with closing(connect_db(db_path)) as con:
        with con:
            cur = con.execute(
                """
                DELETE FROM provider_models
                WHERE provider_id = ? AND model_id = ? AND source = 'manual'
                """,
                (provider_id, cleaned_id),
            )
            if cur.rowcount == 0:
                raise ApiProblem(
                    404,
                    "MODEL_NOT_FOUND",
                    f"Manual model '{cleaned_id}' not found for provider '{provider_id}'.",
                    provider_id=provider_id,
                    field="model_id",
                )


def _compose_models_response(
    provider_id: str,
    rows: list[dict[str, Any]],
    *,
    discovery_status: DiscoveryStatus,
    error: dict[str, Any] | None = None,
) -> dict[str, Any]:
    discovered_rows = [row for row in rows if row["source"] == "discovered"]
    manual_rows = [row for row in rows if row["source"] == "manual"]

    # Deduplicate by model_id while preferring manual entries when both exist.
    merged: dict[str, dict[str, Any]] = {}
    for row in discovered_rows:
        merged[row["model_id"]] = row
    for row in manual_rows:
        merged[row["model_id"]] = row

    models = [merged[key] for key in sorted(merged)]
    fetched_candidates = [row["fetched_at"] for row in discovered_rows] or [
        row["fetched_at"] for row in rows
    ]
    fetched_at = max(fetched_candidates) if fetched_candidates else None

    return {
        "provider_id": provider_id,
        "models": models,
        "discovered_count": len(discovered_rows),
        "manual_count": len(manual_rows),
        "discovery_status": discovery_status,
        "error": error,
        "fetched_at": fetched_at,
    }


async def _fetch_upstream_models(
    provider: ProviderRecord,
    *,
    http_transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[DiscoveryStatus, list[dict[str, Any]] | None, int | None, dict[str, Any] | None]:
    """Query a provider's /models endpoint.

    Returns (status, parsed_models_or_none, failure_http_status_or_none, error_dict_or_none).
    """
    api_key = (provider.api_key or "").strip() or None
    if not provider.is_enabled:
        return (
            "error",
            None,
            400,
            {
                "code": "PROVIDER_DISABLED",
                "message": f"Provider '{provider.id}' is disabled.",
                "provider_id": provider.id,
            },
        )
    if provider.kind in KEY_REQUIRED_KINDS and not api_key:
        return (
            "error",
            None,
            400,
            {
                "code": "MISSING_API_KEY",
                "message": f"Provider '{provider.id}' requires an API key.",
                "provider_id": provider.id,
                "field": "api_key",
            },
        )

    try:
        url, headers, params = _build_discovery_request(provider)
    except ApiProblem as exc:
        err: dict[str, Any] = {
            "code": exc.code,
            "message": exc.message,
            "provider_id": provider.id,
        }
        if exc.field is not None:
            err["field"] = exc.field
        return "error", None, exc.status_code, err

    try:
        async with httpx.AsyncClient(
            transport=http_transport,
            timeout=DISCOVERY_TIMEOUT_SECONDS,
        ) as client:
            response = await client.get(url, headers=headers, params=params)
    except httpx.TimeoutException as exc:
        detail = sanitize_upstream_text(str(exc), api_key)
        return (
            "error",
            None,
            502,
            {
                "code": "ENDPOINT_UNREACHABLE",
                "message": f"Timed out contacting provider '{provider.id}': {detail or 'request timed out'}.",
                "provider_id": provider.id,
            },
        )
    except httpx.RequestError as exc:
        detail = sanitize_upstream_text(str(exc), api_key)
        return (
            "error",
            None,
            502,
            {
                "code": "ENDPOINT_UNREACHABLE",
                "message": f"Could not reach provider '{provider.id}': {detail or 'connection error'}.",
                "provider_id": provider.id,
            },
        )

    if response.status_code in UNSUPPORTED_STATUS_CODES:
        return "unsupported", None, None, None

    if response.status_code in {401, 403}:
        detail = _extract_upstream_error_detail(response, api_key)
        suffix = f" ({detail})" if detail else ""
        return (
            "error",
            None,
            401,
            {
                "code": "INVALID_API_KEY",
                "message": f"Authentication failed for provider '{provider.id}' (HTTP {response.status_code}){suffix}.",
                "provider_id": provider.id,
                "field": "api_key",
            },
        )

    if response.status_code == 429:
        detail = _extract_upstream_error_detail(response, api_key)
        suffix = f" ({detail})" if detail else ""
        return (
            "error",
            None,
            429,
            {
                "code": "RATE_LIMITED",
                "message": f"Provider '{provider.id}' rate-limited the request (HTTP 429){suffix}.",
                "provider_id": provider.id,
            },
        )

    if response.status_code >= 400:
        detail = _extract_upstream_error_detail(response, api_key)
        suffix = f" ({detail})" if detail else ""
        return (
            "error",
            None,
            502,
            {
                "code": "ENDPOINT_UNREACHABLE",
                "message": f"Provider '{provider.id}' returned HTTP {response.status_code}{suffix}.",
                "provider_id": provider.id,
            },
        )

    try:
        parsed = _parse_models_payload(provider.kind, response.json())
    except (ValueError, TypeError) as exc:
        detail = sanitize_upstream_text(str(exc), api_key)
        return (
            "error",
            None,
            502,
            {
                "code": "ENDPOINT_UNREACHABLE",
                "message": f"Provider '{provider.id}' returned an unexpected /models response: {detail}.",
                "provider_id": provider.id,
            },
        )

    return "ok", parsed, None, None


async def discover_provider_models(
    db_path: Path,
    provider: ProviderRecord,
    *,
    refresh: bool = False,
    http_transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Return cached+manual models or refresh discovered models from the upstream endpoint."""
    stored_rows = _list_stored_model_rows(db_path, provider.id)
    has_discovered = any(row["source"] == "discovered" for row in stored_rows)

    if not refresh and (has_discovered or not provider.is_enabled):
        return _compose_models_response(
            provider.id,
            stored_rows,
            discovery_status="cached",
            error=None,
        )

    status, parsed, _http_status, error = await _fetch_upstream_models(
        provider,
        http_transport=http_transport,
    )
    if status == "ok" and parsed is not None:
        replace_discovered_models(db_path, provider.id, parsed, utc_now_iso())
        updated_rows = _list_stored_model_rows(db_path, provider.id)
        return _compose_models_response(
            provider.id,
            updated_rows,
            discovery_status="ok",
            error=None,
        )

    return _compose_models_response(
        provider.id,
        stored_rows,
        discovery_status=status,
        error=error,
    )


async def test_provider_connection(
    db_path: Path,
    provider: ProviderRecord,
    *,
    http_transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[int, dict[str, Any]]:
    """Test provider credentials and reachability via /models, returning (http_status, body)."""
    started = time.monotonic()
    status, parsed, failure_status, error = await _fetch_upstream_models(
        provider,
        http_transport=http_transport,
    )
    latency_ms = int((time.monotonic() - started) * 1000)

    if status == "ok" and parsed is not None:
        replace_discovered_models(db_path, provider.id, parsed, utc_now_iso())
        count = len(parsed)
        return (
            200,
            {
                "ok": True,
                "provider_id": provider.id,
                "latency_ms": latency_ms,
                "model_count": count,
                "detail": f"Connected ({count} models discovered).",
                "error": None,
            },
        )

    if status == "unsupported":
        return (
            200,
            {
                "ok": True,
                "provider_id": provider.id,
                "latency_ms": latency_ms,
                "model_count": 0,
                "detail": "Endpoint responded, though /models discovery is unsupported by this provider.",
                "error": None,
            },
        )

    assert error is not None
    return (
        failure_status or 502,
        {
            "ok": False,
            "provider_id": provider.id,
            "latency_ms": latency_ms,
            "model_count": None,
            "detail": error["message"],
            "error": error,
        },
    )
