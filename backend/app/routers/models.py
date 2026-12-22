"""REST endpoints for provider model discovery, manual models, and connection tests."""

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.domain.providers import ProviderRecord, get_provider_record
from app.errors import ApiProblem
from app.routers.common import get_db_path
from app.runtime.model_discovery import (
    DiscoveryStatus,
    delete_manual_model,
    discover_provider_models,
    test_provider_connection,
    upsert_manual_model,
)

router = APIRouter(tags=["models"])


class ManualModelCreate(BaseModel):
    model_id: str
    display_name: str | None = None


class ProviderModelOut(BaseModel):
    model_id: str
    display_name: str
    source: str
    capabilities: dict[str, Any]
    fetched_at: str


class ProviderModelsResponse(BaseModel):
    provider_id: str
    models: list[ProviderModelOut]
    discovered_count: int
    manual_count: int
    discovery_status: DiscoveryStatus
    error: dict[str, Any] | None
    fetched_at: str | None


def _require_provider(db_path: Path, provider_id: str) -> ProviderRecord:
    provider = get_provider_record(db_path, provider_id)
    if provider is None:
        raise ApiProblem(
            404,
            "PROVIDER_NOT_FOUND",
            f"Provider '{provider_id}' not found.",
            provider_id=provider_id,
        )
    return provider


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
    provider = _require_provider(db_path, provider_id)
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
    _require_provider(db_path, provider_id)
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
    _require_provider(db_path, provider_id)
    delete_manual_model(db_path, provider_id, model_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/api/providers/{provider_id}/test")
async def test_provider(
    provider_id: str,
    request: Request,
    db_path: Path = Depends(get_db_path),
) -> JSONResponse:
    provider = _require_provider(db_path, provider_id)
    http_transport = getattr(request.app.state, "http_transport", None)
    http_status, body = await test_provider_connection(
        db_path,
        provider,
        http_transport=http_transport,
    )
    return JSONResponse(status_code=http_status, content=body)
