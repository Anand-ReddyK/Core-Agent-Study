"""Domain helpers for LLM provider profiles, secret masking, and validation."""

from collections.abc import Iterable, Mapping
from contextlib import closing
from dataclasses import dataclass
import json
from pathlib import Path
import os
import re
import sqlite3
from typing import Any, Literal
from urllib.parse import quote, quote_plus, urlparse

from dotenv import dotenv_values

from app.db import connect_db, utc_now_iso
from app.errors import ApiProblem

ProviderKind = Literal[
    "google",
    "openai",
    "anthropic",
    "openai_compatible",
    "anthropic_compatible",
]
SearchProvider = Literal["tavily", "brave", "serper", "exa"]

PROVIDER_KINDS: tuple[ProviderKind, ...] = (
    "google",
    "openai",
    "anthropic",
    "openai_compatible",
    "anthropic_compatible",
)
SEARCH_PROVIDERS: tuple[SearchProvider, ...] = ("tavily", "brave", "serper", "exa")
SEARCH_DEFAULT_BASE_URLS: dict[SearchProvider, str] = {
    "tavily": "https://api.tavily.com",
    "brave": "https://api.search.brave.com",
    "serper": "https://google.serper.dev",
    "exa": "https://api.exa.ai",
}

SLUG_PATTERN = r"^[a-z0-9][a-z0-9_-]{0,63}$"
COMPATIBLE_KINDS: frozenset[str] = frozenset(
    {"openai_compatible", "anthropic_compatible"}
)
BASE_URL_REQUIRED_KINDS: frozenset[str] = COMPATIBLE_KINDS
KEY_REQUIRED_KINDS: frozenset[str] = frozenset(
    {"google", "openai", "anthropic", "anthropic_compatible"}
)
SENSITIVE_HEADER_NAMES: frozenset[str] = frozenset(
    {
        "authorization",
        "api-key",
        "x-api-key",
        "token",
        "secret",
        "proxy-authorization",
    }
)
PROVIDER_ID_RE = re.compile(SLUG_PATTERN)
_QUERY_KEY_RE = re.compile(r"([?&]key=)[^&\s\"']+", re.IGNORECASE)
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-~+/=]+", re.IGNORECASE)
SEED_META_KEY = "providers_env_seeded_v1"
DEFAULT_OPENCODE_BASE_URL = "https://opencode.ai/zen/v1"
GROQ_BASE_URL = "https://api.groq.com/openai/v1"
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
SEARCH_ENV_KEYS: tuple[tuple[str, SearchProvider], ...] = (
    ("TAVILY_API_KEY", "tavily"),
    ("BRAVE_API_KEY", "brave"),
    ("SERPER_API_KEY", "serper"),
    ("EXA_API_KEY", "exa"),
)


@dataclass(frozen=True)
class ProviderRecord:
    """Internal provider record carrying raw credentials; never serialize directly."""

    id: str
    name: str
    kind: ProviderKind
    base_url: str | None
    api_key: str | None
    extra_headers: dict[str, str]
    default_model: str | None
    is_enabled: bool
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class SearchSettingsRecord:
    """Internal web search settings carrying raw api_key; never serialize directly."""

    provider: SearchProvider
    base_url: str | None
    api_key: str | None
    is_enabled: bool
    fallback_enabled: bool
    updated_at: str


def mask_secret(secret: str | None) -> str | None:
    if not secret:
        return None
    length = len(secret)
    if length <= 4:
        return "••••"
    if length <= 7:
        return f"••••{secret[-2:]}"
    return f"••••{secret[-4:]}"


def is_sensitive_header(name: str) -> bool:
    return name.strip().lower() in SENSITIVE_HEADER_NAMES


def provider_secrets(provider: ProviderRecord | None) -> tuple[str, ...]:
    """Collect non-empty API key and sensitive extra header values for redaction."""
    if provider is None:
        return ()
    values: list[str] = []
    seen: set[str] = set()
    for candidate in (
        provider.api_key,
        *(v for k, v in provider.extra_headers.items() if is_sensitive_header(k)),
    ):
        cleaned = (candidate or "").strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            values.append(cleaned)
    return tuple(values)


def redact_secrets(text: str, secrets: Iterable[str | None] = ()) -> str:
    """Redact raw/URL-encoded secrets (even short keys), ?key=, and Bearer tokens."""
    variants: list[str] = []
    seen: set[str] = set()
    for secret in secrets:
        if not secret:
            continue
        for candidate in (secret, quote(secret, safe=""), quote_plus(secret)):
            if candidate and candidate not in seen:
                seen.add(candidate)
                variants.append(candidate)
    # Replace longest variants first so encoded forms are redacted before shorter substrings.
    variants.sort(key=len, reverse=True)
    redacted = text
    for variant in variants:
        redacted = redacted.replace(variant, "[REDACTED]")
    redacted = _QUERY_KEY_RE.sub(r"\1[REDACTED]", redacted)
    redacted = _BEARER_RE.sub(r"\1[REDACTED]", redacted)
    return redacted


def mask_headers(headers: Mapping[str, str]) -> dict[str, str]:
    masked: dict[str, str] = {}
    for key, value in headers.items():
        if is_sensitive_header(key):
            masked[key] = mask_secret(value) or ""
        else:
            masked[key] = value
    return masked


def merge_headers_for_update(
    existing: Mapping[str, str],
    incoming: Mapping[str, str],
) -> dict[str, str]:
    existing_by_lower = {key.lower(): value for key, value in existing.items()}
    merged: dict[str, str] = {}
    for key, value in incoming.items():
        if not value:
            # Empty string clears/deletes both sensitive and regular headers.
            continue
        if is_sensitive_header(key):
            prior = existing_by_lower.get(key.lower())
            if prior and value == mask_secret(prior):
                merged[key] = prior
                continue
        merged[key] = value
    return merged


def slugify_provider_id(name: str) -> str:
    slug = re.sub(r"[^a-z0-9_-]+", "-", name.strip().lower()).strip("-_")
    slug = slug[:64].rstrip("-_")
    if not slug or not PROVIDER_ID_RE.match(slug):
        raise ApiProblem(
            400,
            "PROVIDER_VALIDATION_ERROR",
            "Cannot derive a valid provider id from name; please supply an explicit id matching [a-z0-9][a-z0-9_-]*.",
            field="id",
        )
    return slug


def normalize_provider_id(provider_id: str | None, name: str) -> str:
    if provider_id is None:
        return slugify_provider_id(name)
    cleaned = provider_id.strip()
    if not PROVIDER_ID_RE.match(cleaned):
        raise ApiProblem(
            400,
            "PROVIDER_VALIDATION_ERROR",
            "Provider id must match ^[a-z0-9][a-z0-9_-]{0,63}$.",
            field="id",
        )
    return cleaned


def validate_http_url(url: str) -> str:
    """Validate that url is a single-line http:// or https:// URL with a hostname."""
    if any(ch in url for ch in ("\r", "\n", "\x00")):
        raise ValueError("URL must be a valid http:// or https:// URL.")
    stripped = url.strip()
    parsed = urlparse(stripped)
    if (
        parsed.scheme.lower() not in {"http", "https"}
        or not parsed.netloc
        or not parsed.hostname
        or any(ch.isspace() for ch in stripped)
    ):
        raise ValueError("URL must be a valid http:// or https:// URL.")
    return stripped


def validate_base_url(
    base_url: str | None,
    *,
    required: bool = False,
    error_code: str = "PROVIDER_VALIDATION_ERROR",
    provider_id: str | None = None,
) -> str | None:
    if base_url is None or not base_url.strip():
        if required:
            raise ApiProblem(
                400,
                error_code,
                "base_url is required for this provider kind.",
                provider_id=provider_id,
                field="base_url",
            )
        return None
    try:
        return validate_http_url(base_url)
    except ValueError as exc:
        raise ApiProblem(
            400,
            error_code,
            "base_url must be a valid http:// or https:// URL.",
            provider_id=provider_id,
            field="base_url",
        ) from exc


def validate_extra_headers(
    headers: Mapping[str, Any] | None,
    *,
    provider_id: str | None = None,
    keep_empty: bool = False,
) -> dict[str, str]:
    if headers is None:
        return {}
    if not isinstance(headers, Mapping):
        raise ApiProblem(
            400,
            "PROVIDER_VALIDATION_ERROR",
            "extra_headers must be an object mapping header names to string values.",
            provider_id=provider_id,
            field="extra_headers",
        )
    cleaned: dict[str, str] = {}
    for raw_key, raw_value in headers.items():
        if not isinstance(raw_key, str) or not isinstance(raw_value, str):
            raise ApiProblem(
                400,
                "PROVIDER_VALIDATION_ERROR",
                "extra_headers keys and values must be strings.",
                provider_id=provider_id,
                field="extra_headers",
            )
        if any(ch in raw_key for ch in ("\r", "\n", "\x00", ":")) or any(
            ch in raw_value for ch in ("\r", "\n", "\x00")
        ):
            raise ApiProblem(
                400,
                "PROVIDER_VALIDATION_ERROR",
                "extra_headers must not contain CR/LF, NUL, or ':' characters in header names.",
                provider_id=provider_id,
                field="extra_headers",
            )
        key = raw_key.strip()
        if not key or any(ch.isspace() for ch in key):
            raise ApiProblem(
                400,
                "PROVIDER_VALIDATION_ERROR",
                "extra_headers keys must be non-empty header names without whitespace.",
                provider_id=provider_id,
                field="extra_headers",
            )
        value = raw_value.strip()
        if not value and not keep_empty:
            continue
        cleaned[key] = value
    return cleaned


def validate_usable_provider(
    provider: ProviderRecord | None,
    provider_id: str | None = None,
) -> ProviderRecord:
    """Verify a provider exists, is enabled, and has an API key when required."""
    if provider is None:
        missing_id = provider_id or "unknown"
        raise ApiProblem(
            400,
            "PROVIDER_NOT_FOUND",
            f"Provider '{missing_id}' was not found.",
            provider_id=provider_id,
            field="provider_id",
        )
    if not provider.is_enabled:
        raise ApiProblem(
            400,
            "PROVIDER_DISABLED",
            f"Provider '{provider.id}' is disabled. Enable it in Settings or pick another provider.",
            provider_id=provider.id,
            field="provider_id",
        )
    if provider.kind in KEY_REQUIRED_KINDS and not normalize_api_key(provider.api_key):
        raise ApiProblem(
            400,
            "MISSING_API_KEY",
            f"Provider '{provider.id}' requires an API key. Add one in Settings before using it.",
            provider_id=provider.id,
            field="api_key",
        )
    return provider


def validate_provider_config(
    *,
    kind: ProviderKind,
    base_url: str | None,
    api_key: str | None,
    is_enabled: bool,
    provider_id: str | None = None,
) -> str | None:
    normalized_url = validate_base_url(
        base_url,
        required=(kind in COMPATIBLE_KINDS),
        provider_id=provider_id,
    )
    if is_enabled and kind in KEY_REQUIRED_KINDS and not normalize_api_key(api_key):
        raise ApiProblem(
            400,
            "MISSING_API_KEY",
            f"Provider kind '{kind}' requires an api_key when enabled. Provide an api_key or set is_enabled=false.",
            provider_id=provider_id,
            field="api_key",
        )
    return normalized_url


def normalize_api_key(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _parse_headers(raw_json: str | None) -> dict[str, str]:
    if not raw_json:
        return {}
    try:
        loaded = json.loads(raw_json)
    except json.JSONDecodeError:
        return {}
    if not isinstance(loaded, dict):
        return {}
    return {
        str(k): str(v)
        for k, v in loaded.items()
        if isinstance(k, str) and isinstance(v, str)
    }


def _row_to_provider_record(row: sqlite3.Row) -> ProviderRecord:
    return ProviderRecord(
        id=row["id"],
        name=row["name"],
        kind=row["kind"],
        base_url=row["base_url"],
        api_key=row["api_key"],
        extra_headers=_parse_headers(row["extra_headers_json"]),
        default_model=row["default_model"],
        is_enabled=bool(row["is_enabled"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def get_provider_record(db_path: Path, provider_id: str) -> ProviderRecord | None:
    with closing(connect_db(db_path)) as con:
        row = con.execute(
            "SELECT * FROM provider_profiles WHERE id = ?",
            (provider_id,),
        ).fetchone()
    return _row_to_provider_record(row) if row is not None else None


def list_provider_records(db_path: Path) -> list[ProviderRecord]:
    with closing(connect_db(db_path)) as con:
        rows = con.execute(
            "SELECT * FROM provider_profiles ORDER BY id ASC"
        ).fetchall()
    return [_row_to_provider_record(row) for row in rows]


def get_search_settings_record(db_path: Path) -> SearchSettingsRecord | None:
    with closing(connect_db(db_path)) as con:
        row = con.execute("SELECT * FROM search_settings WHERE id = 1").fetchone()
    if row is None:
        return None
    return SearchSettingsRecord(
        provider=row["provider"],
        base_url=row["base_url"],
        api_key=row["api_key"],
        is_enabled=bool(row["is_enabled"]),
        fallback_enabled=bool(row["fallback_enabled"]),
        updated_at=row["updated_at"],
    )


def provider_record_to_out(rec: ProviderRecord) -> dict[str, Any]:
    return {
        "id": rec.id,
        "name": rec.name,
        "kind": rec.kind,
        "base_url": rec.base_url,
        "has_key": bool(rec.api_key),
        "api_key_masked": mask_secret(rec.api_key),
        "extra_headers": mask_headers(rec.extra_headers),
        "default_model": rec.default_model,
        "is_enabled": rec.is_enabled,
        "created_at": rec.created_at,
        "updated_at": rec.updated_at,
    }


def _env_get(env: Mapping[str, str], key: str) -> str | None:
    raw = env.get(key)
    if raw is None:
        return None
    stripped = raw.strip()
    return stripped or None


def seed_providers_from_env(
    db_path: Path,
    *,
    env_file: Path | None = None,
    seed_from_env: bool = True,
    environ: Mapping[str, str] | None = None,
) -> None:
    if not seed_from_env:
        return

    with closing(connect_db(db_path)) as con:
        with con:
            seeded_row = con.execute(
                "SELECT value FROM meta WHERE key = ?",
                (SEED_META_KEY,),
            ).fetchone()
            if seeded_row is not None and seeded_row["value"] == "1":
                return

            merged: dict[str, str] = {}
            if env_file is not None and env_file.is_file():
                for key, val in dotenv_values(env_file).items():
                    if val is not None:
                        merged[key] = val
            source_env = environ if environ is not None else os.environ
            for key, val in source_env.items():
                if val is not None:
                    merged[key] = val

            now_iso = utc_now_iso()
            opencode_base = _env_get(merged, "OPENCODE_BASE_URL") or DEFAULT_OPENCODE_BASE_URL
            candidates: tuple[tuple[str, str, ProviderKind, str | None, str | None], ...] = (
                (
                    "google",
                    "Google Gemini",
                    "google",
                    None,
                    _env_get(merged, "GEMINI_API_KEY") or _env_get(merged, "GOOGLE_API_KEY"),
                ),
                ("openai", "OpenAI", "openai", None, _env_get(merged, "OPENAI_API_KEY")),
                ("anthropic", "Anthropic", "anthropic", None, _env_get(merged, "ANTHROPIC_API_KEY")),
                (
                    "opencode-zen",
                    "OpenCode Zen",
                    "openai_compatible",
                    opencode_base,
                    _env_get(merged, "OPENCODE_API_KEY"),
                ),
                (
                    "groq",
                    "Groq",
                    "openai_compatible",
                    GROQ_BASE_URL,
                    _env_get(merged, "GROQ_API_KEY"),
                ),
                (
                    "openrouter",
                    "OpenRouter",
                    "openai_compatible",
                    OPENROUTER_BASE_URL,
                    _env_get(merged, "OPENROUTER_API_KEY"),
                ),
            )
            for provider_id, name, kind, base_url, api_key in candidates:
                if not api_key:
                    continue
                con.execute(
                    """
                    INSERT OR IGNORE INTO provider_profiles (
                        id, name, kind, base_url, api_key, extra_headers_json,
                        default_model, is_enabled, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, '{}', NULL, 1, ?, ?)
                    """,
                    (provider_id, name, kind, base_url, api_key, now_iso, now_iso),
                )

            existing_search = con.execute(
                "SELECT api_key FROM search_settings WHERE id = 1"
            ).fetchone()
            has_existing_search_key = bool(
                existing_search is not None and (existing_search["api_key"] or "").strip()
            )
            if not has_existing_search_key:
                for env_var, search_provider in SEARCH_ENV_KEYS:
                    search_key = _env_get(merged, env_var)
                    if not search_key:
                        continue
                    con.execute(
                        """
                        INSERT INTO search_settings (
                            id, provider, base_url, api_key, is_enabled, updated_at
                        ) VALUES (1, ?, NULL, ?, 1, ?)
                        ON CONFLICT(id) DO UPDATE SET
                            provider = excluded.provider,
                            api_key = excluded.api_key,
                            is_enabled = 1,
                            updated_at = excluded.updated_at
                        """,
                        (search_provider, search_key, now_iso),
                    )
                    break

            con.execute(
                """
                INSERT INTO meta (key, value, updated_at) VALUES (?, '1', ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = '1',
                    updated_at = excluded.updated_at
                """,
                (SEED_META_KEY, now_iso),
            )
