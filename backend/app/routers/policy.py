"""REST endpoints for editable application response, timing, and compaction policy."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.application_policy import load_application_policy, update_application_policy
from app.routers.common import get_db_path

router = APIRouter(prefix="/api/settings", tags=["settings"])


class OrdinaryAnswerPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    min_words: int | None = Field(default=None, ge=1, le=10_000)
    max_words: int | None = Field(default=None, ge=1, le=10_000)


class WorkedExamplePolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_words: int | None = Field(default=None, ge=1, le=10_000)


class ResponsePolicyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ordinary_answer: OrdinaryAnswerPolicy | None = None
    worked_example: WorkedExamplePolicy | None = None


class StudyTimePolicyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_credited_interval_seconds: float | None = Field(default=None, gt=0, le=86_400)


class CompactionPolicyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    trigger_input_tokens: int | None = Field(default=None, ge=1_000)
    reserved_output_tokens: int | None = Field(default=None, ge=128)
    keep_recent_turns: int | None = Field(default=None, ge=0, le=50)
    summary_max_tokens: int | None = Field(default=None, ge=1, le=1_000_000)


class ApplicationPolicyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    response: ResponsePolicyUpdate | None = None
    study_time: StudyTimePolicyUpdate | None = None
    compaction: CompactionPolicyUpdate | None = None

    @model_validator(mode="after")
    def _require_fields(self) -> "ApplicationPolicyUpdate":
        if not self.model_fields_set:
            raise ValueError("At least one policy section is required.")
        return self


def _clean_dict(value: BaseModel | None) -> dict[str, Any] | None:
    if value is None:
        return None
    data = value.model_dump(exclude_none=True)
    return data if data else None


def _updates_from_payload(payload: ApplicationPolicyUpdate) -> dict[str, dict[str, Any]]:
    updates: dict[str, dict[str, Any]] = {}
    response = _clean_dict(payload.response)
    if response is not None:
        nested: dict[str, Any] = {}
        for section, value in response.items():
            if isinstance(value, dict):
                cleaned = {k: v for k, v in value.items() if v is not None}
                if cleaned:
                    nested[section] = cleaned
        if nested:
            updates["response"] = nested
    study_time = _clean_dict(payload.study_time)
    if study_time is not None:
        updates["study_time"] = study_time
    compaction = _clean_dict(payload.compaction)
    if compaction is not None:
        updates["compaction"] = compaction
    return updates


@router.get("/policy")
def get_policy(db_path: Path = Depends(get_db_path)) -> dict[str, Any]:
    return load_application_policy(db_path)


def _put_policy(
    payload: ApplicationPolicyUpdate,
    db_path: Path,
) -> dict[str, Any]:
    updates = _updates_from_payload(payload)
    if not updates:
        raise ValueError("At least one policy value is required.")
    return update_application_policy(db_path, updates)


@router.put("/policy")
def put_policy(
    payload: ApplicationPolicyUpdate,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    return _put_policy(payload, db_path)


@router.patch("/policy")
def patch_policy(
    payload: ApplicationPolicyUpdate,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    return _put_policy(payload, db_path)
