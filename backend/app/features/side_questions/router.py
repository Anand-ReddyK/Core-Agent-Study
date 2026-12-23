"""Settings endpoint for the optional Side Question title helper model."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.domain.providers import get_provider_record, validate_usable_provider
from app.errors import ApiProblem
from app.features.side_questions.groups import (
    get_side_question_title_settings,
    set_side_question_title_settings,
)
from app.routers.common import get_db_path

router = APIRouter(prefix="/api/settings", tags=["settings"])


class SideQuestionTitleSettingsUpdate(BaseModel):
    provider_id: str | None = None
    model_id: str | None = None


@router.get("/side-question-title")
def get_side_question_title_model(
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    return get_side_question_title_settings(db_path)


@router.put("/side-question-title")
def update_side_question_title_model(
    payload: SideQuestionTitleSettingsUpdate,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    provider_id = (payload.provider_id or "").strip() or None
    model_id = (payload.model_id or "").strip() or None
    if provider_id is None:
        if model_id is not None:
            raise ApiProblem(
                400,
                "SIDE_QUESTION_TITLE_SETTING_INVALID",
                "Choose a provider together with a model, or clear both fields.",
                field="provider_id",
            )
        return set_side_question_title_settings(db_path, provider_id=None, model_id=None)
    provider = validate_usable_provider(
        get_provider_record(db_path, provider_id),
        provider_id=provider_id,
    )
    resolved_model = model_id or (provider.default_model or "").strip() or None
    if resolved_model is None:
        raise ApiProblem(
            400,
            "MODEL_NOT_SPECIFIED",
            f"No model specified for title provider '{provider.id}'. Choose a title model.",
            provider_id=provider.id,
            field="model_id",
        )
    return set_side_question_title_settings(
        db_path,
        provider_id=provider.id,
        model_id=resolved_model,
    )
