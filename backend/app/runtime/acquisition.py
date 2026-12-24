"""Source acquisition tools: HTTP-to-Markdown fetcher, local document reader, and web search."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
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

SEARCH_ERROR_CODES: frozenset[str] = frozenset(
    {"auth_error", "quota_exceeded", "network_error", "missing_key"}
)
SETTINGS_SEARCH_URL = "#/settings/search"
DEFAULT_MAX_CHARS = 24_000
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
    return (
        ip_obj.is_loopback
        or ip_obj.is_private
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def validate_public_fetch_url(url: str) -> str:
    """Validate an HTTP(S) URL and reject loopback, private, link-local, multicast, and reserved IPs."""
    try:
        validated_url = validate_http_url(url)
    except ValueError as exc:
        raise AcquisitionError("network_error", f"Invalid URL '{url}': {exc}") from exc

    parsed = urlparse(validated_url)
    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        raise AcquisitionError("network_error", f"Invalid URL '{url}': missing hostname.")
    if hostname == "localhost" or hostname.endswith(".localhost"):
        raise AcquisitionError(
            "auth_error",
            f"Blocked fetch to restricted host '{hostname}'.",
        )

    # Check literal IP first before DNS resolution.
    try:
        literal_ip = ipaddress.ip_address(hostname)
    except ValueError:
        literal_ip = None

    if literal_ip is not None:
        if _is_blocked_ip(literal_ip):
            raise AcquisitionError(
                "auth_error",
                f"Blocked fetch to non-public IP address '{literal_ip}'.",
            )
        return validated_url

    port = parsed.port or (443 if parsed.scheme == "https" else 80)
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


def _validate_target_url(url: str, *, enforce_public_ip: bool) -> str:
    if enforce_public_ip:
        return validate_public_fetch_url(url)
    try:
        return validate_http_url(url)
    except ValueError as exc:
        raise AcquisitionError("network_error", f"Invalid URL '{url}': {exc}") from exc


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
    enforce_public_ip = http_transport is None
    try:
        initial_url = _validate_target_url(url, enforce_public_ip=enforce_public_ip)
    except AcquisitionError as exc:
        raise AcquisitionError(
            exc.code,
            exc.message,
            provider="fetch",
            status_code=exc.status_code,
            settings_url=None,
        ) from exc
    current_url = initial_url
    byte_truncated = False
    raw_ct = ""
    raw_chunks: list[bytes] = []
    charset = "utf-8"

    try:
        async with httpx.AsyncClient(
            transport=http_transport,
            timeout=timeout,
            follow_redirects=False,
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
                        next_url = urljoin(current_url, location)
                        try:
                            current_url = _validate_target_url(
                                next_url, enforce_public_ip=enforce_public_ip
                            )
                        except AcquisitionError as exc:
                            raise AcquisitionError(
                                exc.code,
                                exc.message,
                                provider="fetch",
                                status_code=exc.status_code,
                                settings_url=None,
                            ) from exc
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
                    if response.status_code >= 400:
                        raise AcquisitionError(
                            "network_error",
                            f"Failed to fetch '{current_url}' (HTTP {response.status_code}).",
                            provider="fetch",
                            status_code=response.status_code,
                            settings_url=None,
                        )

                    raw_ct = response.headers.get("content-type", "")
                    charset = response.charset_encoding or "utf-8"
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
    except httpx.RequestError as exc:
        raise AcquisitionError(
            "network_error",
            f"Failed to fetch '{current_url}': {exc}",
            provider="fetch",
            settings_url=None,
        ) from exc

    content_type = raw_ct.split(";", 1)[0].strip().lower() or "text/plain"
    raw_bytes = b"".join(raw_chunks)
    try:
        body = raw_bytes.decode(charset, errors="replace")
    except LookupError:
        body = raw_bytes.decode("utf-8", errors="replace")

    if content_type in {"text/html", "application/xhtml+xml"} or (
        not content_type.startswith("text/") and "<html" in body[:500].lower()
    ):
        title, markdown = html_to_markdown(body, base_url=current_url)
    else:
        markdown = body.strip()
        title = _extract_markdown_title(markdown)

    markdown, char_truncated = _truncate_text(markdown, max_chars)
    return {
        "url": current_url,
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
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Mark source entries read and mirror read excerpts onto URL-equivalent source IDs."""
    read_list = [dict(item) for item in read_sources if isinstance(item, dict)]
    read_ids = {
        str(item.get("source_id") or item.get("id")).strip()
        for item in read_list
        if str(item.get("source_id") or item.get("id") or "").strip()
    }
    read_urls = {
        str(item.get("url")).strip()
        for item in read_list
        if isinstance(item.get("url"), str) and item.get("url").strip()
    }
    marked_sources: list[dict[str, Any]] = []
    for source in sources:
        if not isinstance(source, dict):
            continue
        entry = dict(source)
        sid = str(entry.get("id") or "").strip()
        url = str(entry.get("url") or "").strip()
        entry["read"] = bool((sid and sid in read_ids) or (url and url in read_urls))
        marked_sources.append(entry)

    by_url = {
        str(item.get("url")).strip(): item
        for item in read_list
        if isinstance(item.get("url"), str) and item.get("url").strip()
    }
    seen_ids = {
        str(item.get("source_id") or item.get("id")).strip()
        for item in read_list
        if str(item.get("source_id") or item.get("id") or "").strip()
    }
    for entry in marked_sources:
        if not entry.get("read"):
            continue
        sid = str(entry.get("id") or "").strip()
        url = str(entry.get("url") or "").strip()
        if not sid or sid in seen_ids:
            continue
        read_entry = by_url.get(url)
        if not read_entry:
            continue
        mirrored = dict(read_entry)
        mirrored["id"] = sid
        mirrored["source_id"] = sid
        mirrored["title"] = entry.get("title") or read_entry.get("title") or sid
        read_list.append(mirrored)
        seen_ids.add(sid)
    return marked_sources, read_list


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
    excerpt_chars: int = 4_000,
    http_transport: httpx.AsyncBaseTransport | None = None,
    allowed_roots: Sequence[str | Path] | None = None,
    include_context_sections: bool = False,
    local_source_status: str = "draft",
    on_tool_activity: Callable[..., Awaitable[None]] | None = None,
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
    discovered_urls: list[str] = []
    context_sections: list[str] = []
    read_sources: list[dict[str, Any]] = []
    search_errors: list[dict[str, Any]] = []
    # A keyed primary search only counts as successful when it actually ran and
    # returned without a primary error. Skipped/fallback/local searches do not.
    primary_ok = False
    search_provider: str | None = None
    used_fallback = False

    cleaned_query = (query or "").strip()
    search_attempted = bool(use_web_search and cleaned_query)
    if search_attempted:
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
            primary_ok = not bool(primary_error)
            search_provider = str(outcome.get("provider") or "") or None
            used_fallback = bool(outcome.get("used_fallback"))
            if primary_error:
                if isinstance(primary_error, Mapping):
                    search_errors.append(dict(primary_error))
            raw_results = outcome.get("results") or []
            seen_ids = set(existing_ids)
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
                sid = f"{source_id_prefix}{slug}"
                if sid in seen_ids:
                    sid = f"{sid}-{idx + 1}"
                seen_ids.add(sid)
                known_urls.add(url)
                discovered_urls.append(url)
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
                if include_context_sections and snippet:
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
            primary_ok = False
            err_dict = exc.to_dict()
            search_errors.append(err_dict)
            await tool_event(
                phase="end",
                call_id=call_id,
                name="search_web",
                output_data=err_dict,
                status="error",
            )

    for raw_path in local_paths or []:
        call_id = f"local-{uuid.uuid4().hex[:8]}"
        await tool_event(
            phase="start",
            call_id=call_id,
            name="read_local_doc",
            input_data={"path": raw_path},
        )
        try:
            doc = read_local_document(raw_path, allowed_roots=allowed_roots)
            local_src_id = f"local-{slugify(Path(doc['path']).stem, 'doc')}"
            existing = next((src for src in sources if src.get("id") == local_src_id), None)
            if existing is None:
                sources.append(
                    {
                        "id": local_src_id,
                        "title": doc["title"],
                        "url": None,
                        "local_path": doc["path"],
                        "authority_type": "reference",
                        "evidence_quality": "reference",
                        "status": local_source_status,
                        "read": True,
                    }
                )
            else:
                existing["title"] = doc["title"] or existing.get("title")
                existing["local_path"] = doc["path"]
                existing["read"] = True
            excerpt = doc["text"][:excerpt_chars]
            if include_context_sections:
                context_sections.append(
                    f"### Local Document: {doc['title']} ({local_src_id})\n{excerpt}"
                )
            if doc["text"].strip():
                read_sources.append(
                    {
                        "id": local_src_id,
                        "source_id": local_src_id,
                        "title": doc["title"],
                        "url": None,
                        "local_path": doc["path"],
                        "kind": "local_document",
                        "excerpt": excerpt,
                    }
                )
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

    def dedupe_urls(urls: Iterable[str]) -> list[str]:
        chosen: list[str] = []
        for url in urls:
            if url and url not in chosen:
                chosen.append(url)
        return chosen

    source_url_by_id = {
        str(src.get("id") or "").strip(): str(src.get("url") or "").strip()
        for src in sources
        if str(src.get("id") or "").strip()
        and str(src.get("url") or "").strip().startswith(("http://", "https://"))
    }
    priority_urls: list[str] = []
    for source_id in priority_source_ids:
        url = source_url_by_id.get(str(source_id).strip())
        if url and url not in priority_urls:
            priority_urls.append(url)
    registered_urls = [str(src.get("url") or "").strip() for src in sources if str(src.get("url") or "").strip() in seed_urls]
    if discovered_urls:
        seed_quota = 1
    else:
        seed_quota = max_fetch_urls
    urls_to_fetch: list[str] = []
    for url in priority_urls:
        if len(urls_to_fetch) >= max_fetch_urls:
            break
        if url not in urls_to_fetch:
            urls_to_fetch.append(url)
    for url in dedupe_urls(registered_urls)[:seed_quota]:
        if len(urls_to_fetch) >= max_fetch_urls:
            break
        if url not in urls_to_fetch:
            urls_to_fetch.append(url)
    for url in dedupe_urls(discovered_urls):
        if len(urls_to_fetch) >= max_fetch_urls:
            break
        if url not in urls_to_fetch:
            urls_to_fetch.append(url)
    for url in dedupe_urls(registered_urls):
        if len(urls_to_fetch) >= max_fetch_urls:
            break
        if url not in urls_to_fetch:
            urls_to_fetch.append(url)

    source_id_by_url: dict[str, str] = {}
    for src in sources:
        src_url = str(src.get("url") or "").strip()
        src_id = str(src.get("id") or "").strip()
        if src_url and src_id and src_url not in source_id_by_url:
            source_id_by_url[src_url] = src_id

    for url in urls_to_fetch:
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
            heading = page.get("title") or url
            excerpt = str(page.get("markdown") or "")[:excerpt_chars]
            if include_context_sections:
                context_sections.append(f"### Web Page: {heading} ({url})\n{excerpt}")
            source_id = source_id_by_url.get(url)
            if excerpt.strip():
                for src in sources:
                    if src.get("id") == source_id or str(src.get("url") or "").strip() == url:
                        src["read"] = True
                if source_id:
                    read_sources.append(
                        {
                            "id": source_id,
                            "source_id": source_id,
                            "title": heading,
                            "url": page.get("url") or url,
                            "kind": "web_page",
                            "excerpt": excerpt,
                        }
                    )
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
        except AcquisitionError as exc:
            err_dict = exc.to_dict()
            err_dict["provider"] = err_dict.get("provider") or "fetch"
            err_dict["settings_url"] = None
            search_errors.append(err_dict)
            await tool_event(
                phase="end",
                call_id=call_id,
                name="fetch_url",
                output_data=err_dict,
                status="error",
            )

    marked_sources, mirrored_read_sources = apply_read_provenance(sources, read_sources)
    local_read = any(
        isinstance(item, Mapping) and item.get("kind") == "local_document"
        for item in mirrored_read_sources
    )
    read_ids = {
        str(item.get("source_id") or item.get("id") or "").strip()
        for item in mirrored_read_sources
        if isinstance(item, Mapping)
    }
    read_urls = {
        str(item.get("url") or "").strip()
        for item in mirrored_read_sources
        if isinstance(item, Mapping)
        and isinstance(item.get("url"), str)
        and str(item.get("url") or "").strip()
    }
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
    if include_context_sections:
        result["gathered_context"] = "\n\n".join(context_sections)
    return result
