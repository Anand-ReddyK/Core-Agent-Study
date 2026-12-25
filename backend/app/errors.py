"""Structured API error helpers shared across routers."""

from typing import Any

from fastapi.responses import JSONResponse


class ApiProblem(Exception):
    """Structured API error carrying HTTP status, machine code, and detail message."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        provider_id: str | None = None,
        field: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.provider_id = provider_id
        self.field = field
        self.extra = extra


def api_error_response(
    status_code: int,
    code: str,
    message: str,
    *,
    provider_id: str | None = None,
    field: str | None = None,
    extra: dict[str, Any] | None = None,
) -> JSONResponse:
    error: dict[str, Any] = {"code": code, "message": message}
    if provider_id is not None:
        error["provider_id"] = provider_id
    if field is not None:
        error["field"] = field
    payload: dict[str, Any] = {"detail": message, "error": error}
    if extra:
        payload.update(extra)
    return JSONResponse(status_code=status_code, content=payload)
