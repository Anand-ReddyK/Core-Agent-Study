"""Authorization and safe recovery details for Learn's alternate model."""

from contextvars import ContextVar
from typing import Any, TypedDict

from pydantic import ValidationError

from app.domain.providers import COMPATIBLE_KINDS, ProviderRecord
from app.errors import ApiProblem
from app.schemas import LearnProviderFallback

FALLBACK_INTERRUPT = "provider_fallback"
FALLBACK_ERROR = "PROVIDER_FALLBACK_UNAVAILABLE"
FALLBACK_CAPABILITIES = frozenset({"tool_calling", "structured_output"})
active_fallback_grant: ContextVar[LearnProviderFallback | None] = ContextVar("active_fallback_grant", default=None)


class FallbackChoice(TypedDict):
    provider_id: str
    model_id: str
    reason: str


class FallbackDenied(ApiProblem):
    def __init__(self, constraint: str, detail: str) -> None:
        super().__init__(
            400, FALLBACK_ERROR,
            f"{detail} Check Settings, then retry the selected model or authorize a corrected fallback for this run.",
        )
        self.constraint = constraint
        self.primary_code: str | None = None


def load_fallback_grant(envelope: dict[str, Any] | None) -> LearnProviderFallback | None:
    raw = (envelope or {}).get("provider_fallback")
    if raw is None:
        return None
    try:
        return LearnProviderFallback.model_validate(raw)
    except ValidationError:
        raise FallbackDenied("authorization", "The saved fallback authorization is invalid.") from None


def check_fallback_recipient(record: ProviderRecord | None, grant: LearnProviderFallback) -> None:
    if record is None or record.id != grant.provider_id or not record.is_enabled:
        raise FallbackDenied("recipient_unavailable", "The authorized provider is missing or disabled.")
    if record.updated_at != grant.provider_updated_at:
        raise FallbackDenied("recipient_revision", "The authorized provider profile changed.")
    if record.kind in COMPATIBLE_KINDS or record.base_url:
        raise FallbackDenied("recipient_endpoint", "Fallback requires a native provider endpoint.")


def check_fallback_capabilities(model: Any, grant: LearnProviderFallback) -> None:
    if not FALLBACK_CAPABILITIES.issubset(grant.capabilities):
        raise FallbackDenied("capability_authorization", "Authorize both tool calling and structured output.")
    profile = getattr(model, "profile", None) or {}
    if any(profile.get(capability) is not True for capability in FALLBACK_CAPABILITIES):
        raise FallbackDenied("model_capabilities", "Tool calling and structured output could not both be verified.")
