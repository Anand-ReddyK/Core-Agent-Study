"""REST endpoints for diagnostics settings and opening Learn/Revise prompt inspection."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, model_validator

from app.errors import ApiProblem
from app.features.live_study.diagnostics import (
    get_diagnostics_settings,
    get_opening_prompt_capture,
    update_diagnostics_settings,
)
from app.routers.common import get_db_path

router = APIRouter(tags=["diagnostics"])


class DiagnosticsSettingsUpdate(BaseModel):
    debug_mode: bool | None = None
    prompt_capture_enabled: bool | None = None

    @model_validator(mode="after")
    def _no_nulls(self) -> "DiagnosticsSettingsUpdate":
        for name in ("debug_mode", "prompt_capture_enabled"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"Field '{name}' cannot be null")
        return self


@router.get("/api/settings/diagnostics")
def get_diagnostics(db_path: Path = Depends(get_db_path)) -> dict[str, Any]:
    return get_diagnostics_settings(db_path)


def _update_diagnostics_endpoint(
    payload: DiagnosticsSettingsUpdate,
    db_path: Path,
) -> dict[str, Any]:
    fields = payload.model_fields_set
    return update_diagnostics_settings(
        db_path,
        debug_mode=payload.debug_mode if "debug_mode" in fields else None,
        prompt_capture_enabled=(
            payload.prompt_capture_enabled if "prompt_capture_enabled" in fields else None
        ),
    )


@router.put("/api/settings/diagnostics")
def put_diagnostics(
    payload: DiagnosticsSettingsUpdate,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    return _update_diagnostics_endpoint(payload, db_path)


@router.patch("/api/settings/diagnostics")
def patch_diagnostics(
    payload: DiagnosticsSettingsUpdate,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    return _update_diagnostics_endpoint(payload, db_path)


@router.get("/api/sessions/{session_id}/opening-prompt")
def get_session_opening_prompt(
    session_id: str,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    response = get_opening_prompt_capture(db_path, session_id)
    if response is None:
        raise ApiProblem(404, "SESSION_NOT_FOUND", f"Session '{session_id}' not found.")
    return response
