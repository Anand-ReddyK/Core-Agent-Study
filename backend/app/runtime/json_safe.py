"""Shared JSON-safe serializer for streaming, diagnostics, and compaction payloads."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime
from typing import Any


def json_safe(value: Any) -> Any:
    """Convert arbitrary values into a JSON-safe shape consistently across paths."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [json_safe(item) for item in value]
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        try:
            return json_safe(model_dump())
        except Exception:
            pass
    if hasattr(value, "content") and not isinstance(value, type):
        try:
            return json_safe(getattr(value, "content"))
        except Exception:
            pass
    return str(value)
