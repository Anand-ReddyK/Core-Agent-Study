"""REST endpoints for LLM provider profiles and web search API settings."""

from contextlib import closing
from datetime import timedelta
from pathlib import Path
import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, model_validator

from app.db import connect_db, parse_iso_utc, utc_now_iso
from app.domain.providers import (
    SEARCH_PROVIDERS,
    ProviderKind,
    SearchProvider,
    list_provider_records,
    mask_secret,
    merge_headers_for_update,
    normalize_api_key,
    normalize_provider_id,
    provider_record_to_out,
    row_to_provider_record,
    validate_base_url,
    validate_extra_headers,
    validate_provider_config,
)
from app.errors import ApiProblem
from app.routers.common import dump_json, get_db_path, require_provider
from app.runtime.search_test import test_search_connection
from app.schemas import _reject_explicit_nulls

router = APIRouter(tags=["providers"])
_PROVIDER_REVISION_KEY = "provider_revision_high_water_mark"


def _advance_provider_revision(con: sqlite3.Connection, now_iso: str, previous: str | None = None) -> str:
    """A grant's revision must never be reissued, even after deleting a profile."""
    row = con.execute("SELECT value FROM meta WHERE key = ?", (_PROVIDER_REVISION_KEY,)).fetchone()
    revision_time = parse_iso_utc(now_iso)
    assert revision_time is not None
    for prior in (parse_iso_utc(row["value"]) if row else None, parse_iso_utc(previous)):
        if prior is not None and revision_time <= prior:
            revision_time = prior + timedelta(microseconds=1)
    revision = revision_time.isoformat(timespec="microseconds").replace("+00:00", "Z")
    con.execute(
        """
        INSERT INTO meta (key, value, updated_at) VALUES (?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
        """,
        (_PROVIDER_REVISION_KEY, revision, now_iso),
    )
    return revision


class ProviderCreate(BaseModel):
    id: str | None = None
    name: str = Field(min_length=1, max_length=160)
    kind: ProviderKind
    base_url: str | None = None
    api_key: str | None = None
    extra_headers: dict[str, Any] = Field(default_factory=dict)
    default_model: str | None = None
    is_enabled: bool = True


class ProviderUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    kind: ProviderKind | None = None
    base_url: str | None = None
    api_key: str | None = None
    extra_headers: dict[str, Any] | None = None
    default_model: str | None = None
    is_enabled: bool | None = None

    @model_validator(mode="after")
    def _reject_nulls(self) -> "ProviderUpdate":
        return _reject_explicit_nulls(self, ("name", "kind", "extra_headers", "is_enabled"))


class ProviderOut(BaseModel):
    id: str
    name: str
    kind: ProviderKind
    base_url: str | None
    has_key: bool
    api_key_masked: str | None
    extra_headers: dict[str, str]
    default_model: str | None
    is_enabled: bool
    created_at: str
    updated_at: str


class SearchSettingsUpdate(BaseModel):
    # Accept raw str so invalid providers return structured 400 SEARCH_VALIDATION_ERROR.
    provider: str | None = None
    base_url: str | None = None
    api_key: str | None = None
    is_enabled: bool | None = None
    fallback_enabled: bool | None = None

    @model_validator(mode="after")
    def _reject_nulls(self) -> "SearchSettingsUpdate":
        return _reject_explicit_nulls(self, ("provider", "is_enabled", "fallback_enabled"))


class SearchSettingsOut(BaseModel):
    provider: SearchProvider
    base_url: str | None
    has_key: bool
    api_key_masked: str | None
    is_enabled: bool
    fallback_enabled: bool
    updated_at: str


def _default_search_out() -> dict[str, Any]:
    return {
        "provider": "tavily",
        "base_url": None,
        "has_key": False,
        "api_key_masked": None,
        "is_enabled": True,
        "fallback_enabled": False,
        "updated_at": utc_now_iso(),
    }


def _search_row_to_out(row: sqlite3.Row | None) -> dict[str, Any]:
    if row is None:
        return _default_search_out()
    raw_key = row["api_key"]
    return {
        "provider": row["provider"],
        "base_url": row["base_url"],
        "has_key": bool(raw_key),
        "api_key_masked": mask_secret(raw_key),
        "is_enabled": bool(row["is_enabled"]),
        "fallback_enabled": bool(row["fallback_enabled"]),
        "updated_at": row["updated_at"],
    }


@router.get("/api/providers", response_model=list[ProviderOut])
def list_providers(db_path: Path = Depends(get_db_path)) -> list[dict[str, Any]]:
    return [provider_record_to_out(rec) for rec in list_provider_records(db_path)]


@router.post(
    "/api/providers",
    response_model=ProviderOut,
    status_code=status.HTTP_201_CREATED,
)
def create_provider(
    payload: ProviderCreate,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    name = payload.name.strip()
    if not name:
        raise ApiProblem(
            400,
            "PROVIDER_VALIDATION_ERROR",
            "Provider name must not be blank.",
            field="name",
        )
    provider_id = normalize_provider_id(payload.id, name)
    api_key = normalize_api_key(payload.api_key)
    base_url = validate_provider_config(
        kind=payload.kind,
        base_url=payload.base_url,
        api_key=api_key,
        is_enabled=payload.is_enabled,
        provider_id=provider_id,
    )
    extra_headers = validate_extra_headers(
        payload.extra_headers,
        provider_id=provider_id,
        keep_empty=False,
    )
    default_model = normalize_api_key(payload.default_model)
    created_at = utc_now_iso()

    try:
        with closing(connect_db(db_path)) as con:
            with con:
                con.execute("BEGIN IMMEDIATE")
                revision = _advance_provider_revision(con, utc_now_iso(precise=True))
                row = con.execute(
                    """
                    INSERT INTO provider_profiles (
                        id, name, kind, base_url, api_key, extra_headers_json,
                        default_model, is_enabled, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    RETURNING *
                    """,
                    (
                        provider_id,
                        name,
                        payload.kind,
                        base_url,
                        api_key,
                        dump_json(extra_headers),
                        default_model,
                        1 if payload.is_enabled else 0,
                        created_at,
                        revision,
                    ),
                ).fetchone()
    except sqlite3.IntegrityError as exc:
        raise ApiProblem(
            409,
            "PROVIDER_DUPLICATE",
            f"Provider '{provider_id}' already exists.",
            provider_id=provider_id,
            field="id",
        ) from exc

    return provider_record_to_out(row_to_provider_record(row))


@router.get("/api/providers/{provider_id}", response_model=ProviderOut)
def get_provider(
    provider_id: str,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    return provider_record_to_out(require_provider(db_path, provider_id))


@router.patch("/api/providers/{provider_id}", response_model=ProviderOut)
def update_provider(
    provider_id: str,
    payload: ProviderUpdate,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    existing = require_provider(db_path, provider_id)

    fields = payload.model_fields_set
    if "name" in fields:
        name = (payload.name or "").strip()
        if not name:
            raise ApiProblem(
                400,
                "PROVIDER_VALIDATION_ERROR",
                "Provider name must not be blank.",
                provider_id=provider_id,
                field="name",
            )
    else:
        name = existing.name

    kind = payload.kind if "kind" in fields and payload.kind is not None else existing.kind
    raw_base_url = payload.base_url if "base_url" in fields else existing.base_url

    # api_key: omitted or null preserves existing key; "" clears it; non-empty trimmed replaces it.
    if "api_key" in fields and payload.api_key is not None:
        api_key = normalize_api_key(payload.api_key)
    else:
        api_key = existing.api_key

    is_enabled = (
        bool(payload.is_enabled)
        if "is_enabled" in fields and payload.is_enabled is not None
        else existing.is_enabled
    )

    base_url = validate_provider_config(
        kind=kind,
        base_url=raw_base_url,
        api_key=api_key,
        is_enabled=is_enabled,
        provider_id=provider_id,
    )

    if "extra_headers" in fields and payload.extra_headers is not None:
        validated_incoming = validate_extra_headers(
            payload.extra_headers,
            provider_id=provider_id,
            keep_empty=True,
        )
        extra_headers = merge_headers_for_update(existing.extra_headers, validated_incoming)
    else:
        extra_headers = existing.extra_headers

    default_model = (
        normalize_api_key(payload.default_model)
        if "default_model" in fields
        else existing.default_model
    )
    endpoint_changed = base_url != existing.base_url or kind != existing.kind
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute("BEGIN IMMEDIATE")
            revision = _advance_provider_revision(con, utc_now_iso(precise=True), existing.updated_at)
            row = con.execute(
                """
                UPDATE provider_profiles
                SET name = ?, kind = ?, base_url = ?, api_key = ?,
                    extra_headers_json = ?, default_model = ?, is_enabled = ?,
                    updated_at = ?
                WHERE id = ? AND updated_at = ?
                RETURNING *
                """,
                (
                    name,
                    kind,
                    base_url,
                    api_key,
                    dump_json(extra_headers),
                    default_model,
                    1 if is_enabled else 0,
                    revision,
                    provider_id,
                    existing.updated_at,
                ),
            ).fetchone()
            if row is None:
                raise ApiProblem(
                    409,
                    "PROVIDER_CHANGED",
                    f"Provider '{provider_id}' changed. Reload Settings and try again.",
                    provider_id=provider_id,
                )
            if endpoint_changed:
                # Preserve manual models while clearing stale discovered rows from the old endpoint.
                con.execute(
                    "DELETE FROM provider_models WHERE provider_id = ? AND source = 'discovered'",
                    (provider_id,),
                )

    return provider_record_to_out(row_to_provider_record(row))


@router.delete("/api/providers/{provider_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_provider(
    provider_id: str,
    db_path: Path = Depends(get_db_path),
) -> Response:
    with closing(connect_db(db_path)) as con:
        with con:
            row = con.execute(
                "DELETE FROM provider_profiles WHERE id = ? RETURNING updated_at",
                (provider_id,),
            ).fetchone()
            if row is None:
                raise ApiProblem(
                    404,
                    "PROVIDER_NOT_FOUND",
                    f"Provider '{provider_id}' not found.",
                    provider_id=provider_id,
                )
            _advance_provider_revision(con, utc_now_iso(precise=True), row["updated_at"])
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/api/settings/search", response_model=SearchSettingsOut)
def get_search_settings(db_path: Path = Depends(get_db_path)) -> dict[str, Any]:
    with closing(connect_db(db_path)) as con:
        row = con.execute("SELECT * FROM search_settings WHERE id = 1").fetchone()
    return _search_row_to_out(row)


@router.put("/api/settings/search", response_model=SearchSettingsOut)
def upsert_search_settings(
    payload: SearchSettingsUpdate,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    fields = payload.model_fields_set
    if "provider" in fields and payload.provider not in SEARCH_PROVIDERS:
        allowed = ", ".join(SEARCH_PROVIDERS)
        raise ApiProblem(
            400,
            "SEARCH_VALIDATION_ERROR",
            f"Unsupported search provider. Allowed values: {allowed}.",
            field="provider",
        )

    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            existing = con.execute("SELECT * FROM search_settings WHERE id = 1").fetchone()
            provider = (
                payload.provider
                if "provider" in fields and payload.provider is not None
                else (existing["provider"] if existing is not None else "tavily")
            )
            raw_base_url = (
                payload.base_url
                if "base_url" in fields
                else (existing["base_url"] if existing is not None else None)
            )
            base_url = validate_base_url(
                raw_base_url,
                required=False,
                error_code="SEARCH_VALIDATION_ERROR",
            )
            if "api_key" in fields and payload.api_key is not None:
                api_key = normalize_api_key(payload.api_key)
            else:
                api_key = existing["api_key"] if existing is not None else None
            is_enabled = (
                bool(payload.is_enabled)
                if "is_enabled" in fields and payload.is_enabled is not None
                else (bool(existing["is_enabled"]) if existing is not None else True)
            )
            fallback_enabled = (
                bool(payload.fallback_enabled)
                if "fallback_enabled" in fields and payload.fallback_enabled is not None
                else (bool(existing["fallback_enabled"]) if existing is not None else False)
            )
            con.execute(
                """
                INSERT INTO search_settings (
                    id, provider, base_url, api_key, is_enabled, fallback_enabled, updated_at
                ) VALUES (1, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    provider = excluded.provider,
                    base_url = excluded.base_url,
                    api_key = excluded.api_key,
                    is_enabled = excluded.is_enabled,
                    fallback_enabled = excluded.fallback_enabled,
                    updated_at = excluded.updated_at
                """,
                (
                    provider,
                    base_url,
                    api_key,
                    1 if is_enabled else 0,
                    1 if fallback_enabled else 0,
                    now_iso,
                ),
            )
            row = con.execute("SELECT * FROM search_settings WHERE id = 1").fetchone()
    return _search_row_to_out(row)


class SearchSettingsTestRequest(BaseModel):
    provider: str | None = None
    base_url: str | None = None
    api_key: str | None = None


@router.post("/api/settings/search/test")
async def test_search_settings(
    request: Request,
    payload: SearchSettingsTestRequest | None = None,
    db_path: Path = Depends(get_db_path),
) -> JSONResponse:
    with closing(connect_db(db_path)) as con:
        existing = con.execute("SELECT * FROM search_settings WHERE id = 1").fetchone()

    body = payload or SearchSettingsTestRequest()
    fields = body.model_fields_set
    provider = (
        body.provider
        if "provider" in fields and body.provider is not None
        else (existing["provider"] if existing is not None else "tavily")
    )
    base_url = (
        body.base_url
        if "base_url" in fields
        else (existing["base_url"] if existing is not None else None)
    )
    raw_key = (
        normalize_api_key(body.api_key)
        if "api_key" in fields and body.api_key is not None and body.api_key.strip()
        else (existing["api_key"] if existing is not None else None)
    )
    http_transport = getattr(request.app.state, "http_transport", None)
    http_status, result = await test_search_connection(
        provider=provider,
        api_key=raw_key,
        base_url=base_url,
        http_transport=http_transport,
    )
    return JSONResponse(status_code=http_status, content=result)


@router.delete("/api/settings/search", response_model=SearchSettingsOut)
def clear_search_settings_key(db_path: Path = Depends(get_db_path)) -> dict[str, Any]:
    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            existing = con.execute("SELECT * FROM search_settings WHERE id = 1").fetchone()
            if existing is None:
                return _default_search_out()
            con.execute(
                "UPDATE search_settings SET api_key = NULL, updated_at = ? WHERE id = 1",
                (now_iso,),
            )
            row = con.execute("SELECT * FROM search_settings WHERE id = 1").fetchone()
    return _search_row_to_out(row)
