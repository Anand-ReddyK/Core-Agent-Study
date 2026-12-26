"""Settings endpoint for the stateless Resource Agent model role."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.domain.providers import get_provider_record, validate_usable_provider
from app.errors import ApiProblem
from app.routers.common import get_db_path
from app.runtime.resource_agent import (
    get_resource_agent_model_settings,
    set_resource_agent_model_settings,
)

router = APIRouter(prefix="/api/settings", tags=["settings"])


class ResourceAgentModelSettingsUpdate(BaseModel):
    provider_id: str | None = None
    model_id: str | None = None


def _get_route(db_path: Path) -> dict[str, Any]:
    return get_resource_agent_model_settings(db_path)


def _put_route(
    payload: ResourceAgentModelSettingsUpdate,
    db_path: Path,
) -> dict[str, Any]:
    provider_id = (payload.provider_id or "").strip() or None
    model_id = (payload.model_id or "").strip() or None
    if provider_id is None:
        if model_id is not None:
            raise ApiProblem(
                400,
                "RESOURCE_AGENT_MODEL_SETTING_INVALID",
                "Choose a provider together with a model, or clear both fields.",
                field="provider_id",
            )
        return set_resource_agent_model_settings(db_path, provider_id=None, model_id=None)
    provider = validate_usable_provider(
        get_provider_record(db_path, provider_id),
        provider_id=provider_id,
    )
    resolved_model = model_id or (provider.default_model or "").strip() or None
    if resolved_model is None:
        raise ApiProblem(
            400,
            "MODEL_NOT_SPECIFIED",
            f"No model specified for Resource Agent provider '{provider.id}'. Choose a model.",
            provider_id=provider.id,
            field="model_id",
        )
    return set_resource_agent_model_settings(
        db_path,
        provider_id=provider.id,
        model_id=resolved_model,
    )


@router.get("/resource-agent")
def get_resource_agent_model(db_path: Path = Depends(get_db_path)) -> dict[str, Any]:
    return _get_route(db_path)


@router.get("/resource-agent-model")
def get_resource_agent_model_alias(db_path: Path = Depends(get_db_path)) -> dict[str, Any]:
    return _get_route(db_path)


@router.put("/resource-agent")
def update_resource_agent_model(
    payload: ResourceAgentModelSettingsUpdate,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    return _put_route(payload, db_path)


@router.put("/resource-agent-model")
def update_resource_agent_model_alias(
    payload: ResourceAgentModelSettingsUpdate,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    return _put_route(payload, db_path)
