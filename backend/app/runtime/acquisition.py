"""Source acquisition tools: HTTP-to-Markdown fetcher, local document reader, and web search."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from contextlib import suppress
from html.parser import HTMLParser
import ipaddress
from pathlib import Path
import re
import socket
from typing import Any, Awaitable, Callable, Mapping
from urllib.parse import parse_qs, urljoin, urlparse

import httpx
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from app.db import utc_now_iso
from app.domain.providers import (
    SEARCH_DEFAULT_BASE_URLS,
    SEARCH_PROVIDERS,
    get_search_settings_record,
    redact_secrets,
    validate_base_url,
    validate_http_url,
)
from app.errors import ApiProblem
from app.runtime._llm_json import slugify
from app.runtime.model_discovery import extract_upstream_error_detail
from app.runtime.source_identity import (
    read_passage_id,
    read_provenance_maps,
    read_record_for_source,
    usable_read_excerpt,
)

SEARCH_ERROR_CODES: frozenset[str] = frozenset(
    {"auth_error", "quota_exceeded", "network_error", "missing_key"}
)
SETTINGS_SEARCH_URL = "#/settings/search"
DEFAULT_MAX_CHARS = 24_000
_EXCERPT_CHAR_LIMIT = 4_000
MAX_HTTP_RESPONSE_BYTES = 2_000_000
MAX_LOCAL_FILE_BYTES = 10_000_000
MAX_REDIRECT_HOPS = 5
_REDIRECT_STATUS_CODES: frozenset[int] = frozenset({301, 302, 303, 307, 308})
DEFAULT_TIMEOUT_SECONDS = 15.0
DUCKDUCKGO_HTML_URL = "https://html.duckduckgo.com/html/"
_SUPPORTED_TEXT_EXTS: frozenset[str] = frozenset({".txt", ".md", ".markdown"})
_SUPPORTED_DOC_EXTS: frozenset[str] = _SUPPORTED_TEXT_EXTS | {".pdf"}
_QUOTA_KEYWORDS: tuple[str, ...] = (
    "quota",
    "rate limit",
    "rate_limit",
    "too many requests",
    "credit",
    "insufficient",
    "billing",
    "limit exceeded",
)

_IGNORED_TAGS: frozenset[str] = frozenset(
    {"script", "style", "noscript", "svg", "nav", "footer"}
)
_VOID_TAGS: frozenset[str] = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
)
_HEADING_LEVELS: dict[str, int] = {f"h{i}": i for i in range(1, 7)}
_LANG_CLASS_RE = re.compile(r"(?:language|lang)-([a-zA-Z0-9_+-]+)")
_MULTI_BLANK_RE = re.compile(r"\n{3,}")
_INLINE_WS_RE = re.compile(r"[ \t\r\n]+")
_MD_HEADING_RE = re.compile(r"^\s{0,3}#+\s+(.+?)\s*$", re.MULTILINE)


class AcquisitionError(Exception):
    """Structured acquisition/search error safe to surface to UI and LLM tools."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        provider: str | None = None,
        status_code: int | None = None,
        settings_url: str | None = SETTINGS_SEARCH_URL,
        secrets: Iterable[str | None] = (),
    ) -> None:
        safe_message = redact_secrets(message, secrets).strip() or code
        super().__init__(safe_message)
        self.code = code
        self.message = safe_message
        self.provider = provider
        self.status_code = status_code
        self.settings_url = settings_url

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "provider": self.provider,
            "status_code": self.status_code,
            "message": self.message,
            "settings_url": self.settings_url,
        }


def _extract_markdown_title(text: str, fallback: str = "") -> str:
    match = _MD_HEADING_RE.search(text)
    if match:
        return match.group(1).strip()
    return fallback


class _HtmlToMarkdownParser(HTMLParser):
    """Lightweight stdlib HTML-to-Markdown converter preserving technical doc structure."""

    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self._skip_depth = 0
        self._in_title = False
        self._title_parts: list[str] = []
        self._in_pre = False
        self._in_code = False
        self._code_lang = ""
        self._pre_parts: list[str] = []
        self._list_stack: list[list[Any]] = []  # [tag, counter]
        self._link_stack: list[tuple[str | None, list[str]]] = []
        self._out: list[str] = []

    def _emit(self, text: str) -> None:
        if self._link_stack:
            self._link_stack[-1][1].append(text)
        else:
            self._out.append(text)

    def _ensure_block_break(self, count: int = 2) -> None:
        if self._link_stack or not self._out:
            return
        tail = "".join(self._out[-4:])
        newlines = len(tail) - len(tail.rstrip("\n"))
        if newlines < count:
            self._out.append("\n" * (count - newlines))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}

        if tag == "title" and self._skip_depth == 0:
            self._in_title = True
            return

        if tag in _IGNORED_TAGS:
            if tag not in _VOID_TAGS:
                self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return

        if tag in _HEADING_LEVELS:
            self._ensure_block_break(2)
            self._emit("#" * _HEADING_LEVELS[tag] + " ")
        elif tag == "p":
            self._ensure_block_break(2)
        elif tag == "br":
            self._emit("\n" if self._in_pre else "  \n")
        elif tag == "hr":
            self._ensure_block_break(2)
            self._emit("---\n\n")
        elif tag == "blockquote":
            self._ensure_block_break(2)
            self._emit("> ")
        elif tag in {"ul", "ol"}:
            self._ensure_block_break(2 if not self._list_stack else 1)
            self._list_stack.append([tag, 0])
        elif tag == "li":
            self._ensure_block_break(1)
            indent = "  " * max(0, len(self._list_stack) - 1)
            if self._list_stack and self._list_stack[-1][0] == "ol":
                self._list_stack[-1][1] += 1
                marker = f"{self._list_stack[-1][1]}. "
            else:
                marker = "- "
            self._emit(f"{indent}{marker}")
        elif tag == "pre":
            self._ensure_block_break(2)
            self._in_pre = True
            self._code_lang = ""
            self._pre_parts = []
        elif tag == "code":
            if self._in_pre:
                class_attr = attr_map.get("class", "")
                match = _LANG_CLASS_RE.search(class_attr)
                if match:
                    self._code_lang = match.group(1)
            else:
                self._in_code = True
                self._emit("`")
        elif tag == "a":
            href = attr_map.get("href", "").strip()
            resolved: str | None = None
            if href and not href.startswith(("#", "javascript:", "mailto:")):
                resolved = urljoin(self.base_url, href)
            self._link_stack.append((resolved, []))

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "title" and self._in_title:
            self._in_title = False
            return

        if tag in _IGNORED_TAGS:
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if self._skip_depth > 0:
            return

        if tag in _HEADING_LEVELS or tag == "p" or tag == "blockquote":
            self._ensure_block_break(2)
        elif tag in {"ul", "ol"}:
            if self._list_stack:
                self._list_stack.pop()
            self._ensure_block_break(2 if not self._list_stack else 1)
        elif tag == "li":
            self._ensure_block_break(1)
        elif tag == "code":
            if not self._in_pre and self._in_code:
                self._in_code = False
                self._emit("`")
        elif tag == "pre":
            if self._in_pre:
                self._in_pre = False
                code_text = "".join(self._pre_parts).strip("\n")
                self._emit(f"```{self._code_lang}\n{code_text}\n```")
                self._ensure_block_break(2)
                self._pre_parts = []
                self._code_lang = ""
        elif tag == "a" and self._link_stack:
            href, parts = self._link_stack.pop()
            label = _INLINE_WS_RE.sub(" ", "".join(parts)).strip()
            if href and label:
                self._emit(f"[{label}]({href})")
            elif label:
                self._emit(label)

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._title_parts.append(data)
            return
        if self._skip_depth > 0:
            return
        if self._in_pre:
            self._pre_parts.append(data)
            return
        if self._in_code:
            self._emit(data)
            return
        normalized = _INLINE_WS_RE.sub(" ", data)
        if not normalized.strip():
            # Preserve single inter-word space inside text runs, skip leading whitespace after newlines.
            if self._out and not self._out[-1].endswith((" ", "\n")) and not self._link_stack:
                self._out.append(" ")
            elif self._link_stack and self._link_stack[-1][1] and not self._link_stack[-1][1][-1].endswith(" "):
                self._link_stack[-1][1].append(" ")
            return
        if self._out and self._out[-1].endswith("\n"):
            normalized = normalized.lstrip(" ")
        self._emit(normalized)

    def get_result(self) -> tuple[str, str]:
        title = _INLINE_WS_RE.sub(" ", "".join(self._title_parts)).strip()
        raw = "".join(self._out)
        cleaned_lines = [line.rstrip() for line in raw.splitlines()]
        markdown = _MULTI_BLANK_RE.sub("\n\n", "\n".join(cleaned_lines)).strip()
        return title, markdown


def html_to_markdown(html: str, *, base_url: str = "") -> tuple[str, str]:
    """Convert HTML string into (title, markdown) using stdlib html.parser."""
    parser = _HtmlToMarkdownParser(base_url=base_url)
    parser.feed(html)
    parser.close()
    return parser.get_result()


def _truncate_text(text: str, max_chars: int) -> tuple[str, bool]:
    if max_chars > 0 and len(text) > max_chars:
        return text[:max_chars], True
    return text, False


def _is_blocked_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return not ip_obj.is_global or ip_obj.is_multicast or ip_obj.is_reserved


def validate_public_fetch_url(url: str) -> str:
    """Validate an HTTP(S) URL and reject loopback, private, link-local, multicast, and reserved IPs."""
    return _validate_target_url(url, resolve_dns=True)


def _validate_target_url(url: str, *, resolve_dns: bool) -> str:
    try:
        validated_url = validate_http_url(url)
        parsed = urlparse(validated_url)
        hostname = (parsed.hostname or "").lower().rstrip(".")
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        if parsed.username is not None or parsed.password is not None or "\\" in parsed.netloc:
            raise ValueError("URL authority must not contain credentials or backslashes.")
    except ValueError as exc:
        raise AcquisitionError("network_error", "Invalid HTTP fetch URL.") from exc
    if hostname == "localhost" or hostname.endswith(".localhost"):
        raise AcquisitionError("auth_error", "Blocked fetch to a restricted host.")
    literal_ip = None
    with suppress(ValueError):
        literal_ip = ipaddress.ip_address(hostname)
    if literal_ip is not None and _is_blocked_ip(literal_ip):
        raise AcquisitionError("auth_error", "Blocked fetch to a non-public IP address.")
    if literal_ip is not None or not resolve_dns:
        return validated_url
    try:
        infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise AcquisitionError(
            "network_error",
            f"Could not resolve hostname '{hostname}': {exc}",
        ) from exc

    if not infos:
        raise AcquisitionError(
            "network_error",
            f"Could not resolve hostname '{hostname}'.",
        )

    for info in infos:
        sockaddr = info[4]
        raw_ip = sockaddr[0]
        try:
            ip_obj = ipaddress.ip_address(raw_ip)
        except ValueError as exc:
            raise AcquisitionError(
                "auth_error",
                f"Blocked fetch to invalid resolved address '{raw_ip}'.",
            ) from exc
        if _is_blocked_ip(ip_obj):
            raise AcquisitionError(
                "auth_error",
                f"Blocked fetch to non-public IP address '{ip_obj}' for host '{hostname}'.",
            )

    return validated_url


async def fetch_url_markdown(
    url: str,
    *,
    http_transport: httpx.AsyncBaseTransport | None = None,
    max_chars: int = DEFAULT_MAX_CHARS,
    max_bytes: int = MAX_HTTP_RESPONSE_BYTES,
    max_redirects: int = MAX_REDIRECT_HOPS,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Fetch an http/https URL safely and return cleaned markdown with truncation metadata."""
    def validate_target(target: str) -> str:
        if http_transport is None:
            return validate_public_fetch_url(target)
        return _validate_target_url(target, resolve_dns=False)

    try:
        initial_url = validate_target(url)
    except AcquisitionError as exc:
        raise AcquisitionError(
            exc.code,
            exc.message,
            provider="fetch",
            status_code=exc.status_code,
            settings_url=None,
        ) from exc
    current_url = initial_url
    observed_urls = [initial_url]
    byte_truncated = False
    raw_ct = ""
    raw_chunks: list[bytes] = []
    charset = "utf-8"
    version: str | None = None

    try:
        async with httpx.AsyncClient(
            transport=http_transport,
            timeout=timeout,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            for hop in range(max_redirects + 1):
                async with client.stream(
                    "GET",
                    current_url,
                    headers={"User-Agent": "CoreStudyWorkbench/1.0"},
                ) as response:
                    if response.status_code in _REDIRECT_STATUS_CODES:
                        location = (response.headers.get("location") or "").strip()
                        if not location:
                            raise AcquisitionError(
                                "network_error",
                                f"Redirect response (HTTP {response.status_code}) missing Location header.",
                                provider="fetch",
                                status_code=response.status_code,
                                settings_url=None,
                            )
                        if hop >= max_redirects:
                            raise AcquisitionError(
                                "network_error",
                                f"Too many redirects fetching '{initial_url}' (max {max_redirects}).",
                                provider="fetch",
                                status_code=response.status_code,
                                settings_url=None,
                            )
                        try:
                            current_url = validate_target(urljoin(current_url, location))
                        except ValueError as exc:
                            raise AcquisitionError(
                                "network_error", "Invalid redirect destination.",
                                provider="fetch", settings_url=None,
                            ) from exc
                        except AcquisitionError as exc:
                            raise AcquisitionError(
                                exc.code,
                                exc.message,
                                provider="fetch",
                                status_code=exc.status_code,
                                settings_url=None,
                            ) from exc
                        observed_urls.append(current_url)
                        continue

                    if response.status_code in {401, 403}:
                        raise AcquisitionError(
                            "access_denied",
                            f"Access denied fetching '{current_url}' (HTTP {response.status_code}).",
                            provider="fetch",
                            status_code=response.status_code,
                            settings_url=None,
                        )
                    if response.status_code == 429:
                        raise AcquisitionError(
                            "quota_exceeded",
                            f"Rate limited fetching '{current_url}' (HTTP 429).",
                            provider="fetch",
                            status_code=429,
                            settings_url=None,
                        )
                    if not response.is_success or response.status_code == 206:
                        raise AcquisitionError(
                            "network_error",
                            f"Failed to fetch '{current_url}' (HTTP {response.status_code}).",
                            provider="fetch",
                            status_code=response.status_code,
                            settings_url=None,
                        )

                    raw_ct = response.headers.get("content-type", "")
                    charset = response.charset_encoding or "utf-8"
                    version = response.headers.get("etag") or response.headers.get("last-modified")
                    total_bytes = 0
                    async for chunk in response.aiter_bytes():
                        if not chunk:
                            continue
                        remaining = max_bytes - total_bytes
                        if remaining <= 0:
                            byte_truncated = True
                            break
                        if len(chunk) > remaining:
                            raw_chunks.append(chunk[:remaining])
                            total_bytes += remaining
                            byte_truncated = True
                            break
                        raw_chunks.append(chunk)
                        total_bytes += len(chunk)
                    break
    except httpx.TimeoutException as exc:
        raise AcquisitionError(
            "network_error",
            f"Timed out fetching '{current_url}': {exc}",
            provider="fetch",
            settings_url=None,
        ) from exc
    except (httpx.RequestError, httpx.InvalidURL) as exc:
        raise AcquisitionError(
            "network_error",
            f"Failed to fetch '{current_url}': {exc}",
            provider="fetch",
            settings_url=None,
        ) from exc

    content_type = raw_ct.split(";", 1)[0].strip().lower() or "text/plain"
    raw_bytes = b"".join(raw_chunks)
    if b"\x00" in raw_bytes or not (
        content_type.startswith("text/") or content_type == "application/xhtml+xml"
    ):
        raise AcquisitionError(
            "read_failed", "The response was not a readable text document.",
            provider="fetch", settings_url=None,
        )
    try:
        body = raw_bytes.decode(charset, errors="replace")
    except LookupError:
        body = raw_bytes.decode("utf-8", errors="replace")

    if content_type in {"text/html", "application/xhtml+xml"}:
        title, markdown = html_to_markdown(body, base_url=current_url)
    else:
        markdown = body.strip()
        title = _extract_markdown_title(markdown)

    markdown, char_truncated = _truncate_text(markdown, max_chars)
    return {
        "url": current_url,
        "observed_urls": observed_urls,
        "version": version,
        "title": title,
        "markdown": markdown,
        "content_type": content_type,
        "truncated": char_truncated or byte_truncated,
    }


def _resolve_local_path(
    path: str | Path,
    allowed_roots: Sequence[str | Path] | None,
) -> Path:
    raw = str(path).strip()
    if not raw or "\x00" in raw:
        raise AcquisitionError("network_error", "Local document path must be non-empty.")

    resolved = Path(raw).expanduser().resolve()
    if allowed_roots is not None:
        roots = [Path(root).expanduser().resolve() for root in allowed_roots]
        if not any(resolved.is_relative_to(root) for root in roots):
            raise AcquisitionError(
                "auth_error",
                f"Path '{raw}' is outside the allowed document directories.",
                settings_url=None,
            )
    if not resolved.exists() or not resolved.is_file():
        raise AcquisitionError(
            "network_error",
            f"Local document '{raw}' was not found.",
        )
    return resolved


def read_local_document(
    path: str | Path,
    *,
    allowed_roots: Sequence[str | Path] | None = None,
    max_chars: int = DEFAULT_MAX_CHARS,
    max_file_bytes: int = MAX_LOCAL_FILE_BYTES,
) -> dict[str, Any]:
    """Read a local .txt, .md, .markdown, or .pdf file with optional root confinement."""
    resolved = _resolve_local_path(path, allowed_roots)
    suffix = resolved.suffix.lower()
    if suffix not in _SUPPORTED_DOC_EXTS:
        allowed = ", ".join(sorted(_SUPPORTED_DOC_EXTS))
        raise AcquisitionError(
            "network_error",
            f"Unsupported document extension '{suffix or '<none>'}'. Supported: {allowed}.",
        )

    file_size = resolved.stat().st_size
    if file_size > max_file_bytes:
        raise AcquisitionError(
            "network_error",
            f"Local document '{resolved.name}' exceeds maximum allowed size ({max_file_bytes} bytes).",
        )

    page_count: int | None = None
    title = resolved.stem

    if suffix == ".pdf":
        try:
            reader = PdfReader(str(resolved))
            page_count = len(reader.pages)
            meta_title = (reader.metadata.title if reader.metadata else None) or ""
            if isinstance(meta_title, str) and meta_title.strip():
                title = meta_title.strip()
            pages = [(page.extract_text() or "").strip() for page in reader.pages]
            text = "\n\n".join(p for p in pages if p)
        except (PdfReadError, OSError, ValueError) as exc:
            raise AcquisitionError(
                "network_error",
                f"Failed to read PDF '{resolved.name}': {exc}",
            ) from exc
    else:
        raw_bytes = resolved.read_bytes()
        if b"\x00" in raw_bytes:
            raise AcquisitionError(
                "network_error",
                f"File '{resolved.name}' appears to be binary rather than UTF-8 text.",
            )
        try:
            text = raw_bytes.decode("utf-8").strip()
        except UnicodeDecodeError as exc:
            raise AcquisitionError(
                "network_error",
                f"File '{resolved.name}' is not valid UTF-8 text.",
            ) from exc
        if suffix in {".md", ".markdown"}:
            title = _extract_markdown_title(text, fallback=resolved.stem)

    text, truncated = _truncate_text(text, max_chars)
    return {
        "path": str(resolved),
        "title": title,
        "text": text,
        "page_count": page_count,
        "truncated": truncated,
    }


def _build_search_request(
    provider: str,
    api_key: str,
    base_url: str | None,
    query: str,
    max_results: int,
) -> tuple[str, str, dict[str, str], dict[str, str], dict[str, Any] | None]:
    if provider == "tavily":
        base = (base_url or SEARCH_DEFAULT_BASE_URLS["tavily"]).rstrip("/")
        url = base if base.endswith("/search") else f"{base}/search"
        return (
            "POST",
            url,
            {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            {},
            {"query": query, "search_depth": "basic", "max_results": max_results},
        )
    if provider == "brave":
        base = (base_url or SEARCH_DEFAULT_BASE_URLS["brave"]).rstrip("/")
        url = base if base.endswith("/web/search") else f"{base}/res/v1/web/search"
        return (
            "GET",
            url,
            {"Accept": "application/json", "X-Subscription-Token": api_key},
            {"q": query, "count": str(max_results)},
            None,
        )
    if provider == "serper":
        base = (base_url or SEARCH_DEFAULT_BASE_URLS["serper"]).rstrip("/")
        url = base if base.endswith("/search") else f"{base}/search"
        return (
            "POST",
            url,
            {"X-API-KEY": api_key, "Content-Type": "application/json"},
            {},
            {"q": query, "num": max_results},
        )
    if provider == "exa":
        base = (base_url or SEARCH_DEFAULT_BASE_URLS["exa"]).rstrip("/")
        url = base if base.endswith("/search") else f"{base}/search"
        return (
            "POST",
            url,
            {"x-api-key": api_key, "Content-Type": "application/json"},
            {},
            {"query": query, "type": "auto", "numResults": max_results},
        )
    allowed = ", ".join(SEARCH_PROVIDERS)
    raise AcquisitionError(
        "network_error",
        f"Unsupported search provider '{provider}'. Allowed values: {allowed}.",
        provider=provider,
    )


def _normalize_search_results(
    provider: str,
    payload: Any,
    max_results: int,
) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        return []
    raw_items: Any = []
    if provider in {"tavily", "exa"}:
        raw_items = payload.get("results") or []
    elif provider == "brave":
        web = payload.get("web")
        raw_items = web.get("results") if isinstance(web, dict) else []
    elif provider == "serper":
        raw_items = payload.get("organic") or []

    results: list[dict[str, Any]] = []
    if not isinstance(raw_items, list):
        return results
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or item.get("link") or "").strip()
        title = str(item.get("title") or url).strip()
        snippet = str(
            item.get("content")
            or item.get("description")
            or item.get("snippet")
            or item.get("text")
            or ""
        ).strip()
        if not url:
            continue
        entry: dict[str, Any] = {
            "title": title,
            "url": url,
            "snippet": snippet,
        }
        if item.get("score") is not None:
            entry["score"] = item["score"]
        results.append(entry)
        if len(results) >= max_results:
            break
    return results


def _classify_http_search_error(
    provider: str,
    response: httpx.Response,
    secrets: Iterable[str | None],
) -> AcquisitionError:
    status = response.status_code
    detail = extract_upstream_error_detail(response, secrets)
    suffix = f" ({detail})" if detail else ""
    lowered = detail.lower()
    if status in {401, 403}:
        return AcquisitionError(
            "auth_error",
            f"Authentication failed for search provider '{provider}' (HTTP {status}){suffix}.",
            provider=provider,
            status_code=status,
            secrets=secrets,
        )
    if status in {402, 429} or any(kw in lowered for kw in _QUOTA_KEYWORDS):
        return AcquisitionError(
            "quota_exceeded",
            f"Quota or rate limit exceeded for search provider '{provider}' (HTTP {status}){suffix}.",
            provider=provider,
            status_code=status,
            secrets=secrets,
        )
    return AcquisitionError(
        "network_error",
        f"Search provider '{provider}' returned HTTP {status}{suffix}.",
        provider=provider,
        status_code=status,
        secrets=secrets,
    )


def _decode_ddg_url(href: str) -> str:
    raw = href.strip()
    if raw.startswith("//"):
        raw = f"https:{raw}"
    parsed = urlparse(raw)
    if "duckduckgo.com" in parsed.netloc and parsed.path.startswith("/l/"):
        uddg = parse_qs(parsed.query).get("uddg", [])
        if uddg:
            return uddg[0]
    return raw


class _DuckDuckGoHtmlParser(HTMLParser):
    """Minimal parser for DuckDuckGo HTML search results."""

    def __init__(self, max_results: int) -> None:
        super().__init__(convert_charrefs=True)
        self.max_results = max_results
        self.results: list[dict[str, Any]] = []
        self._in_title = False
        self._in_snippet = False
        self._cur_url = ""
        self._cur_title: list[str] = []
        self._cur_snippet: list[str] = []

    def _flush_current(self) -> None:
        if self._cur_url and len(self.results) < self.max_results:
            title = _INLINE_WS_RE.sub(" ", "".join(self._cur_title)).strip() or self._cur_url
            snippet = _INLINE_WS_RE.sub(" ", "".join(self._cur_snippet)).strip()
            self.results.append({"title": title, "url": self._cur_url, "snippet": snippet})
        self._cur_url = ""
        self._cur_title = []
        self._cur_snippet = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        classes = set(attr_map.get("class", "").split())
        if tag == "a" and "result__a" in classes:
            if self._cur_url:
                self._flush_current()
            candidate = _decode_ddg_url(attr_map.get("href", ""))
            if candidate.startswith(("http://", "https://")):
                self._cur_url = candidate
                self._in_title = True
        elif "result__snippet" in classes and self._cur_url:
            self._in_snippet = True

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "a" and self._in_title:
            self._in_title = False
        elif self._in_snippet and tag in {"a", "div", "span"}:
            self._in_snippet = False

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._cur_title.append(data)
        elif self._in_snippet:
            self._cur_snippet.append(data)

    def finalize(self) -> list[dict[str, Any]]:
        if self._cur_url:
            self._flush_current()
        return self.results


async def _duckduckgo_fallback_search(
    query: str,
    *,
    max_results: int,
    http_transport: httpx.AsyncBaseTransport | None,
    timeout: float,
) -> list[dict[str, Any]]:
    try:
        async with httpx.AsyncClient(
            transport=http_transport,
            timeout=timeout,
            follow_redirects=True,
        ) as client:
            response = await client.post(
                DUCKDUCKGO_HTML_URL,
                data={"q": query},
                headers={"User-Agent": "CoreStudyWorkbench/1.0"},
            )
    except httpx.TimeoutException as exc:
        raise AcquisitionError(
            "network_error",
            f"Timed out contacting DuckDuckGo fallback search: {exc}",
            provider="duckduckgo",
        ) from exc
    except httpx.RequestError as exc:
        raise AcquisitionError(
            "network_error",
            f"DuckDuckGo fallback search failed: {exc}",
            provider="duckduckgo",
        ) from exc

    if response.status_code >= 400:
        raise AcquisitionError(
            "network_error",
            f"DuckDuckGo fallback search returned HTTP {response.status_code}.",
            provider="duckduckgo",
            status_code=response.status_code,
        )

    parser = _DuckDuckGoHtmlParser(max_results=max_results)
    parser.feed(response.text)
    parser.close()
    return parser.finalize()


async def _run_primary_search(
    *,
    provider: str,
    api_key: str,
    base_url: str | None,
    query: str,
    max_results: int,
    http_transport: httpx.AsyncBaseTransport | None,
    timeout: float,
) -> list[dict[str, Any]]:
    try:
        validated_base_url = validate_base_url(
            base_url,
            required=False,
            error_code="SEARCH_VALIDATION_ERROR",
        )
    except ApiProblem as exc:
        raise AcquisitionError(
            "network_error",
            f"Invalid search base_url for '{provider}': {exc.message}",
            provider=provider,
        ) from exc

    secrets = (api_key,)
    method, url, headers, params, json_body = _build_search_request(
        provider,
        api_key,
        validated_base_url,
        query,
        max_results,
    )
    try:
        async with httpx.AsyncClient(
            transport=http_transport,
            timeout=timeout,
        ) as client:
            response = await client.request(
                method,
                url,
                headers=headers,
                params=params,
                json=json_body,
            )
    except httpx.TimeoutException as exc:
        raise AcquisitionError(
            "network_error",
            f"Timed out contacting search provider '{provider}': {exc}",
            provider=provider,
            secrets=secrets,
        ) from exc
    except httpx.RequestError as exc:
        raise AcquisitionError(
            "network_error",
            f"Could not reach search provider '{provider}': {exc}",
            provider=provider,
            secrets=secrets,
        ) from exc

    if response.status_code >= 400:
        raise _classify_http_search_error(provider, response, secrets)

    try:
        payload = response.json()
    except ValueError as exc:
        raise AcquisitionError(
            "network_error",
            f"Search provider '{provider}' returned a non-JSON response.",
            provider=provider,
            secrets=secrets,
        ) from exc

    return _normalize_search_results(provider, payload, max_results)


async def web_search(
    query: str,
    *,
    db_path: Path,
    max_results: int = 5,
    http_transport: httpx.AsyncBaseTransport | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Run web search via configured provider, optionally falling back to DuckDuckGo HTML."""
    cleaned_query = (query or "").strip()
    if not cleaned_query:
        raise AcquisitionError("network_error", "Search query must not be blank.")
    limit = max(1, min(int(max_results), 20))

    settings = get_search_settings_record(db_path)
    provider = settings.provider if settings is not None else "tavily"
    fallback_enabled = settings.fallback_enabled if settings is not None else False
    api_key = (settings.api_key or "").strip() if settings is not None else ""
    primary_error: AcquisitionError | None = None

    if settings is None or not settings.is_enabled or not api_key:
        reason = (
            f"Search provider '{provider}' is disabled. Enable it in Settings or turn on fallback."
            if settings is not None and not settings.is_enabled
            else f"No API key configured for search provider '{provider}'. Add one in Settings."
        )
        primary_error = AcquisitionError("missing_key", reason, provider=provider)
    else:
        try:
            results = await _run_primary_search(
                provider=provider,
                api_key=api_key,
                base_url=settings.base_url,
                query=cleaned_query,
                max_results=limit,
                http_transport=http_transport,
                timeout=timeout,
            )
            return {
                "provider": provider,
                "query": cleaned_query,
                "results": results,
                "used_fallback": False,
                "primary_error": None,
            }
        except AcquisitionError as exc:
            primary_error = exc

    if not fallback_enabled:
        raise primary_error

    fallback_results = await _duckduckgo_fallback_search(
        cleaned_query,
        max_results=limit,
        http_transport=http_transport,
        timeout=timeout,
    )
    return {
        "provider": "duckduckgo",
        "query": cleaned_query,
        "results": fallback_results,
        "used_fallback": True,
        "primary_error": primary_error.to_dict(),
    }


def apply_read_provenance(
    sources: Iterable[dict[str, Any]],
    read_sources: Iterable[dict[str, Any]],
    *,
    matched_only: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Project captures onto compatible IDs, retaining unassigned reads for later matching."""
    captures = list(read_sources)
    read_by_id, read_by_url = read_provenance_maps(captures)
    marked_sources: list[dict[str, Any]] = []
    matched_reads: list[dict[str, Any]] = []
    for source in sources:
        if not isinstance(source, dict):
            continue
        entry = dict(source)
        record = read_record_for_source(entry, read_by_id, read_by_url)
        entry["read"] = record is not None
        marked_sources.append(entry)
        if record is not None and (sid := str(entry.get("id") or "").strip()):
            matched_reads.append({**record, "id": sid, "source_id": sid})
    return marked_sources, matched_reads if matched_only else dedupe_read_sources([*captures, *matched_reads])


def dedupe_read_sources(
    read_sources: Iterable[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Deduplicate read provenance entries by source id/url while preserving order."""
    deduped: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    for item in read_sources:
        if not isinstance(item, Mapping):
            continue
        key = str(
            item.get("source_id") or item.get("id") or item.get("url") or ""
        ).strip()
        if key and key in seen_keys:
            continue
        if key:
            seen_keys.add(key)
        deduped.append(dict(item))
    return deduped


def source_authority_rank(source: Mapping[str, Any]) -> int:
    """Use curated metadata; search snippets cannot confer authority."""
    authority = source.get("authority_type")
    quality = source.get("evidence_quality")
    if source.get("community") or quality in {"anecdote", "aggregator"} or authority in {"anecdote", "aggregator"}:
        return 0
    if quality == "primary" or authority in {"primary_standard", "primary_documentation", "licence_documentation"}:
        return 3
    if authority in {"authoritative_textbook", "peer_reviewed", "company_guidance"}:
        return 2
    return 1


def _topic_terms(text: str) -> set[str]:
    terms = set(re.findall(r"\w[\w+#]*", text.casefold()))
    return terms - {"and", "or", "of", "the", "for", "to", "vs", "with"}


async def acquire_sources(
    *,
    db_path: Path,
    query: str | None,
    use_web_search: bool = True,
    local_paths: Sequence[str] | None = None,
    seed_sources: Sequence[Mapping[str, Any]] = (),
    priority_source_ids: Sequence[str] = (),
    source_id_prefix: str = "WEB-",
    max_search_results: int = 5,
    max_fetch_urls: int = 3,
    excerpt_chars: int = _EXCERPT_CHAR_LIMIT,
    http_transport: httpx.AsyncBaseTransport | None = None,
    allowed_roots: Sequence[str | Path] | None = None,
    local_source_status: str = "draft",
    on_tool_activity: Callable[..., Awaitable[None]] | None = None,
    stop_on_search_failure: bool = False,
    coverage_targets: Mapping[str, str] | None = None,
    max_fetch_attempts: int | None = None,
) -> dict[str, Any]:
    """Shared search, local read, URL fetch, provenance marking, and grounding gate."""
    import asyncio
    import uuid

    async def tool_event(**kwargs: Any) -> None:
        if on_tool_activity is not None:
            await on_tool_activity(**kwargs)

    sources: list[dict[str, Any]] = [
        dict(src)
        for src in seed_sources
        if isinstance(src, Mapping) and str(src.get("id") or "").strip()
    ]
    seed_urls = {
        str(src.get("url") or "").strip()
        for src in sources
        if isinstance(src.get("url"), str)
        and str(src.get("url") or "").strip().startswith(("http://", "https://"))
    }
    known_urls = set(seed_urls)
    existing_ids = {str(src.get("id") or "").strip() for src in sources}
    read_sources: list[dict[str, Any]] = []
    search_errors: list[dict[str, Any]] = []
    # A keyed primary search only counts as successful when it actually ran and
    # returned without a primary error. Skipped/fallback/local searches do not.
    primary_ok = False
    search_provider: str | None = None
    used_fallback = False
    search_attempted = False

    target_terms = {sid: _topic_terms(title) for sid, title in (coverage_targets or {}).items()}
    passages_by_target: dict[str, list[str]] = {sid: [] for sid in target_terms}

    def missing_targets() -> list[str]:
        return [sid for sid, passages in passages_by_target.items() if not passages]

    def add_read(read: dict[str, Any], source: Mapping[str, Any]) -> str:
        excerpt = read["excerpt"]
        passage_id = read_passage_id(excerpt)
        rank = source_authority_rank(source)
        read_sources.append({
            **read, "passage_id": passage_id, "fetched_at": utc_now_iso(), "authority_rank": rank,
        })
        if rank != 0:
            # This screens for material on the topic; it does not judge claim support.
            terms = _topic_terms(excerpt)
            for sid, required in target_terms.items():
                if required and required <= terms and passage_id not in passages_by_target[sid]:
                    passages_by_target[sid].append(passage_id)
        return passage_id

    async def discover(cleaned_query: str) -> None:
        nonlocal search_attempted, primary_ok, search_provider, used_fallback
        search_attempted = True
        call_id = f"search-{uuid.uuid4().hex[:8]}"
        await tool_event(
            phase="start",
            call_id=call_id,
            name="search_web",
            input_data={"query": cleaned_query, "max_results": max_search_results},
        )
        try:
            outcome = await web_search(
                cleaned_query,
                db_path=db_path,
                max_results=max_search_results,
                http_transport=http_transport,
            )
            primary_error = outcome.get("primary_error")
            primary_ok = primary_ok or not bool(primary_error)
            search_provider = str(outcome.get("provider") or "") or None
            used_fallback = used_fallback or bool(outcome.get("used_fallback"))
            if primary_error:
                if isinstance(primary_error, Mapping):
                    search_errors.append(dict(primary_error))
            raw_results = outcome.get("results") or []
            for idx, item in enumerate(raw_results):
                if not isinstance(item, Mapping):
                    continue
                url = str(item.get("url") or "").strip()
                title = str(item.get("title") or url).strip()
                if not url or not url.startswith(("http://", "https://")):
                    continue
                if url in known_urls:
                    continue
                slug = slugify(title, str(idx + 1), max_len=32)
                if source_id_prefix[:-1].isupper():
                    slug = slug.upper()
                base_id = f"{source_id_prefix}{slug}"
                sid = base_id
                suffix = 2
                while sid in existing_ids:
                    sid = f"{base_id}-{suffix}"
                    suffix += 1
                existing_ids.add(sid)
                known_urls.add(url)
                entry: dict[str, Any] = {
                    "id": sid,
                    "title": title,
                    "url": url,
                    "authority_type": "reference",
                    "evidence_quality": "reference",
                    "status": "draft",
                    "read": False,
                }
                snippet = str(item.get("snippet") or "").strip()
                if coverage_targets and snippet:
                    entry["snippet"] = snippet
                sources.append(entry)
            await tool_event(
                phase="end",
                call_id=call_id,
                name="search_web",
                output_data={
                    "provider": outcome.get("provider"),
                    "used_fallback": bool(outcome.get("used_fallback")),
                    "result_count": len(raw_results),
                    "primary_error": primary_error,
                },
                status="ok",
            )
        except AcquisitionError as exc:
            err_dict = exc.to_dict()
            search_errors.append(err_dict)
            await tool_event(
                phase="end",
                call_id=call_id,
                name="search_web",
                output_data=err_dict,
                status="error",
            )

    local_candidates = dict.fromkeys([
        *(local_paths or []),
        *(str(source["local_path"]) for source in sources if source.get("local_path") and not source.get("url")),
    ])
    for raw_path in local_candidates:
        call_id = f"local-{uuid.uuid4().hex[:8]}"
        await tool_event(
            phase="start",
            call_id=call_id,
            name="read_local_doc",
            input_data={"path": raw_path},
        )
        try:
            doc = read_local_document(raw_path, allowed_roots=allowed_roots)
            excerpt = usable_read_excerpt(doc["text"], excerpt_chars)
            if not excerpt:
                raise AcquisitionError("read_failed", "The local document contains no usable text.")
            existing = next((src for src in sources if src.get("local_path") == doc["path"] and not src.get("url")), None)
            if existing is None:
                base_id = f"local-{slugify(Path(doc['path']).stem, 'doc')}"
                local_src_id = base_id
                suffix = 2
                while local_src_id in existing_ids:
                    local_src_id = f"{base_id}-{suffix}"
                    suffix += 1
                existing_ids.add(local_src_id)
                existing = {
                    "id": local_src_id, "title": doc["title"], "url": None,
                    "local_path": doc["path"], "authority_type": "reference",
                    "evidence_quality": "reference", "status": local_source_status,
                }
                sources.append(existing)
            local_src_id = existing["id"]
            add_read({
                "id": local_src_id, "source_id": local_src_id, "title": doc["title"],
                "url": None, "local_path": doc["path"], "kind": "local_document", "excerpt": excerpt,
            }, existing)
            await tool_event(
                phase="end",
                call_id=call_id,
                name="read_local_doc",
                output_data={
                    "source_id": local_src_id,
                    "title": doc["title"],
                    "chars": len(doc["text"]),
                },
                status="ok",
            )
        except AcquisitionError as exc:
            err_dict = exc.to_dict()
            err_dict["provider"] = "local_document"
            err_dict["settings_url"] = None
            search_errors.append(err_dict)
            await tool_event(
                phase="end",
                call_id=call_id,
                name="read_local_doc",
                output_data=err_dict,
                status="error",
            )

    async def fetch(source: dict[str, Any], url: str) -> tuple[list[str], str | None]:
        call_id = f"fetch-{uuid.uuid4().hex[:8]}"
        await tool_event(
            phase="start",
            call_id=call_id,
            name="fetch_url",
            input_data={"url": url},
        )
        try:
            page = await fetch_url_markdown(
                url,
                http_transport=http_transport,
                max_chars=excerpt_chars,
            )
            excerpt = usable_read_excerpt(page.get("markdown"), excerpt_chars)
            if not excerpt:
                raise AcquisitionError("read_failed", "The source page contains no usable text.")
            source_id = source["id"]
            # A cross-host redirect does not transfer the original publisher's authority.
            same_host = urlparse(url).hostname == urlparse(page["url"]).hostname
            authority = source if same_host or source_authority_rank(source) == 0 else {}
            passage_id = add_read({
                "id": source_id, "source_id": source_id, "title": page.get("title") or url,
                "url": page["url"], "observed_urls": page["observed_urls"], "version": page["version"],
                "local_path": source.get("local_path"),
                "kind": "web_page", "excerpt": excerpt,
            }, authority)
            await tool_event(
                phase="end",
                call_id=call_id,
                name="fetch_url",
                output_data={
                    "url": page.get("url") or url,
                    "title": page.get("title") or "",
                    "chars": len(page.get("markdown") or ""),
                    "truncated": bool(page.get("truncated")),
                },
                status="ok",
            )
            return page["observed_urls"], passage_id
        except AcquisitionError as exc:
            err_dict = exc.to_dict()
            err_dict["provider"] = err_dict.get("provider") or "fetch"
            err_dict["settings_url"] = None
            err_dict["url"] = url
            search_errors.append(err_dict)
            await tool_event(
                phase="end",
                call_id=call_id,
                name="fetch_url",
                output_data=err_dict,
                status="error",
            )
            return [], None

    cleaned_query = (query or "").strip()
    if use_web_search and cleaned_query and (not coverage_targets or missing_targets()):
        first_targets = [(coverage_targets or {})[sid] for sid in missing_targets()[:2]]
        await discover(" ".join([cleaned_query, *first_targets]))

    def candidates() -> dict[str, dict[str, Any]]:
        by_url: dict[str, dict[str, Any]] = {}
        for source in sources:
            url = str(source.get("url") or "").strip()
            if url in known_urls and (
                not coverage_targets or source.get("status") not in {"quarantined", "deprecated", "superseded"}
            ):
                previous = by_url.get(url)
                if previous is None or source_authority_rank(source) > source_authority_rank(previous):
                    by_url[url] = source
        return by_url

    def next_candidate(
        pending: dict[str, dict[str, Any]], missing: list[str],
    ) -> tuple[str, dict[str, Any]]:
        if coverage_targets:
            def rank(item: tuple[str, dict[str, Any]]) -> tuple[bool, bool, int]:
                _, source = item
                terms = _topic_terms(f"{source.get('title', '')} {source.get('snippet', '')}")
                applicable = sum(bool(target_terms[sid] and target_terms[sid] <= terms) for sid in missing)
                authority = source_authority_rank(source)
                return authority > 0, bool(applicable), authority

            return max(pending.items(), key=rank)
        for source_id in priority_source_ids:
            for url, source in pending.items():
                if source["id"] == source_id:
                    return url, source
        # Keep the existing one-registered-then-discovered ordering for callers
        # that do not request target coverage.
        if tried:
            for url, source in pending.items():
                if url not in seed_urls:
                    return url, source
        return next(iter(pending.items()))

    tried: set[str] = set()
    fetch_attempts = 0
    searched_targets: set[str] = set()
    non_improving_reads = 0
    seen_passages = {record["passage_id"] for record in read_sources}
    web_passages: set[str] = set()
    attempt_limit = max_fetch_urls if max_fetch_attempts is None else max_fetch_attempts
    stop_reason = "candidate_exhausted"
    while not (stop_on_search_failure and search_attempted and not (primary_ok or used_fallback)):
        missing = missing_targets()
        if coverage_targets and not missing:
            stop_reason = "sufficient"
            break
        if non_improving_reads >= 3:
            stop_reason = "diminishing_returns"
            break
        if fetch_attempts >= attempt_limit or len(web_passages) >= max_fetch_urls:
            stop_reason = "read_limit"
            break
        pending = {url: source for url, source in candidates().items() if url not in tried}
        if not pending:
            next_target = next((sid for sid in missing if sid not in searched_targets), None)
            if next_target and search_attempted and (primary_ok or used_fallback) and len(searched_targets) < 2:
                searched_targets.add(next_target)
                await discover(f"{cleaned_query} {(coverage_targets or {})[next_target]} primary documentation")
                continue
            break
        url, source = next_candidate(pending, missing)
        fetch_attempts += 1
        tried.add(url)
        observed, passage_id = await fetch(source, url)
        tried.update(observed)
        if passage_id is not None:
            web_passages.add(passage_id)
            if missing and len(missing_targets()) < len(missing):
                non_improving_reads = 0
            elif missing and passage_id not in seen_passages:
                non_improving_reads += 1
            seen_passages.add(passage_id)

    marked_sources, mirrored_read_sources = apply_read_provenance(sources, read_sources, matched_only=True)
    local_read = any(
        isinstance(item, Mapping) and item.get("kind") == "local_document"
        for item in mirrored_read_sources
    )
    # ``grounding_ready`` tracks whether readable research material exists
    # (including approved local/registered material for Research and factual
    # edits). AI creation additionally requires ``search_primary_ok`` for the
    # latest scope; fallback or local-only reads cannot satisfy that gate.
    grounding_ready = bool(mirrored_read_sources) and (primary_ok or local_read)
    result: dict[str, Any] = {
        "sources": marked_sources,
        "read_sources": mirrored_read_sources,
        "search_errors": search_errors,
        "search_primary_ok": bool(primary_ok),
        "grounding_ready": bool(grounding_ready),
        "search_attempted": search_attempted,
        "provider": search_provider,
        "used_fallback": used_fallback,
    }
    if coverage_targets is not None:
        result["evidence_coverage"] = {
            "stop_reason": stop_reason,
            "missing_target_ids": missing_targets(),
            "passages_by_target": passages_by_target,
        }
    return result
