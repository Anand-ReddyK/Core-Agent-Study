"""REST endpoints for provider model discovery, manual models, and connection tests."""

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.db import utc_now_iso
from app.domain.providers import (
    ProviderKind,
    ProviderRecord,
    get_provider_record,
    merge_headers_for_update,
    normalize_api_key,
    validate_extra_headers,
)
from app.routers.common import get_db_path, require_provider
from app.runtime.model_discovery import (
    DiscoveryStatus,
    delete_manual_model,
    discover_provider_models,
    fetch_upstream_models,
    test_provider_connection,
    upsert_manual_model,
)

router = APIRouter(tags=["models"])


class ApiErrorDetail(BaseModel):
    code: str
    message: str
    provider_id: str | None = None
    field: str | None = None


class ManualModelCreate(BaseModel):
    model_id: str
    display_name: str | None = None


class ProviderModelsPreviewRequest(BaseModel):
    provider_id: str | None = None
    kind: ProviderKind
    base_url: str | None = None
    api_key: str | None = None
    extra_headers: dict[str, Any] = Field(default_factory=dict)


class ProviderModelOut(BaseModel):
    model_id: str
    display_name: str | None = None
    source: str
    capabilities: dict[str, Any]
    fetched_at: str


class ProviderModelsResponse(BaseModel):
    provider_id: str
    models: list[ProviderModelOut]
    discovered_count: int
    manual_count: int
    discovery_status: DiscoveryStatus
    error: ApiErrorDetail | None = None
    fetched_at: str | None


@router.post(
    "/api/providers/preview-models",
    response_model=ProviderModelsResponse,
)
async def preview_provider_models(
    payload: ProviderModelsPreviewRequest,
    request: Request,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    """Fetch models from draft provider credentials without modifying the DB cache."""
    existing = (
        get_provider_record(db_path, payload.provider_id)
        if payload.provider_id
        else None
    )
    api_key = normalize_api_key(payload.api_key)
    if api_key is None and existing is not None:
        api_key = existing.api_key

    validated_headers = validate_extra_headers(
        payload.extra_headers,
        provider_id=payload.provider_id,
        keep_empty=existing is not None,
    )
    headers = (
        merge_headers_for_update(existing.extra_headers, validated_headers)
        if existing is not None and "extra_headers" in payload.model_fields_set
        else (existing.extra_headers if existing is not None else validated_headers)
    )
    now_iso = utc_now_iso()
    probe = ProviderRecord(
        id=payload.provider_id or "preview",
        name=existing.name if existing is not None else "Preview",
        kind=payload.kind,
        base_url=payload.base_url,
        api_key=api_key,
        extra_headers=headers,
        default_model=None,
        is_enabled=True,
        created_at=now_iso,
        updated_at=now_iso,
    )
    http_transport = getattr(request.app.state, "http_transport", None)
    status_value, parsed, _http_status, error = await fetch_upstream_models(
        probe,
        http_transport=http_transport,
    )
    models = [
        {
            "model_id": item["model_id"],
            "display_name": item["display_name"],
            "source": "discovered",
            "capabilities": item.get("capabilities", {}),
            "fetched_at": now_iso,
        }
        for item in (parsed or [])
    ]
    models.sort(key=lambda m: m["model_id"])
    return {
        "provider_id": probe.id,
        "models": models,
        "discovered_count": len(models),
        "manual_count": 0,
        "discovery_status": status_value,
        "error": error,
        "fetched_at": now_iso if status_value == "ok" else None,
    }


@router.get(
    "/api/providers/{provider_id}/models",
    response_model=ProviderModelsResponse,
)
async def list_provider_models(
    provider_id: str,
    request: Request,
    refresh: bool = Query(default=False),
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    provider = require_provider(db_path, provider_id)
    http_transport = getattr(request.app.state, "http_transport", None)
    return await discover_provider_models(
        db_path,
        provider,
        refresh=refresh,
        http_transport=http_transport,
    )


@router.post(
    "/api/providers/{provider_id}/models",
    response_model=ProviderModelOut,
    status_code=status.HTTP_201_CREATED,
)
def add_manual_model(
    provider_id: str,
    payload: ManualModelCreate,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    require_provider(db_path, provider_id)
    return upsert_manual_model(
        db_path,
        provider_id,
        payload.model_id,
        payload.display_name,
    )


@router.delete(
    "/api/providers/{provider_id}/models/{model_id:path}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def remove_manual_model(
    provider_id: str,
    model_id: str,
    db_path: Path = Depends(get_db_path),
) -> Response:
    require_provider(db_path, provider_id)
    delete_manual_model(db_path, provider_id, model_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/api/providers/{provider_id}/test")
async def test_provider(
    provider_id: str,
    request: Request,
    db_path: Path = Depends(get_db_path),
) -> JSONResponse:
    provider = require_provider(db_path, provider_id)
    http_transport = getattr(request.app.state, "http_transport", None)
    http_status, body = await test_provider_connection(
        db_path,
        provider,
        http_transport=http_transport,
    )
    return JSONResponse(status_code=http_status, content=body)
