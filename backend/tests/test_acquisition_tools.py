"""Tests for source acquisition tools (HTTP-to-Markdown, local docs, web search, LangChain tools)."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from app.db import init_db, utc_now_iso, connect_db
from app.runtime.acquisition import (
    SEARCH_ERROR_CODES,
    AcquisitionError,
    fetch_url_markdown,
    read_local_document,
    web_search,
)


HTML_FIXTURE = """<!doctype html>
<html>
  <head>
    <title>PostgreSQL MVCC Guide</title>
    <style>.hidden { display: none; }</style>
    <script>console.log("tracking");</script>
  </head>
  <body>
    <nav><a href="/home">Home</a> | <a href="/docs">Docs</a></nav>
    <main>
      <h1>Multiversion Concurrency Control</h1>
      <p>Read the <a href="https://example.test/isolation">isolation levels</a> doc and use <code>READ COMMITTED</code> carefully.</p>
      <h2>Key Rules</h2>
      <ul>
        <li>Readers do not block writers.</li>
        <li>Writers do not block readers.</li>
      </ul>
      <ol>
        <li>Start a transaction.</li>
        <li>Inspect snapshot visibility.</li>
      </ol>
      <pre><code class="language-sql">SELECT * FROM accounts WHERE id = 1;</code></pre>
      <noscript>Enable JavaScript</noscript>
      <svg><text>SVG Noise</text></svg>
    </main>
    <footer>Copyright 2026 Example Corp</footer>
  </body>
</html>
"""


@pytest.mark.asyncio
async def test_fetch_url_markdown_extracts_clean_markdown_and_strips_noise() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://docs.example.test/mvcc"
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=HTML_FIXTURE,
        )

    result = await fetch_url_markdown(
        "https://docs.example.test/mvcc",
        http_transport=httpx.MockTransport(handler),
    )

    assert result["url"] == "https://docs.example.test/mvcc"
    assert result["title"] == "PostgreSQL MVCC Guide"
    assert result["content_type"] == "text/html"
    assert result["truncated"] is False

    md = result["markdown"]
    assert "# Multiversion Concurrency Control" in md
    assert "## Key Rules" in md
    assert "[isolation levels](https://example.test/isolation)" in md
    assert "`READ COMMITTED`" in md
    assert "- Readers do not block writers." in md
    assert "- Writers do not block readers." in md
    assert "1. Start a transaction." in md
    assert "2. Inspect snapshot visibility." in md
    assert "```sql\nSELECT * FROM accounts WHERE id = 1;\n```" in md

    for noise in ("console.log", ".hidden", "Copyright 2026", "Home", "Enable JavaScript", "SVG Noise"):
        assert noise not in md


@pytest.mark.asyncio
async def test_fetch_url_markdown_handles_plain_text_truncation_and_errors() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/plain":
            return httpx.Response(
                200,
                headers={"content-type": "text/markdown; charset=utf-8"},
                text="# Plain Heading\n\n" + ("word " * 40),
            )
        if request.url.path == "/not-found":
            return httpx.Response(404, text="missing page")
        raise httpx.ConnectError("connection refused")

    transport = httpx.MockTransport(handler)

    plain = await fetch_url_markdown(
        "https://docs.example.test/plain",
        http_transport=transport,
        max_chars=50,
    )
    assert plain["content_type"] == "text/markdown"
    assert plain["truncated"] is True
    assert len(plain["markdown"]) == 50
    assert plain["title"] == "Plain Heading"

    with pytest.raises(AcquisitionError) as bad_scheme:
        await fetch_url_markdown("ftp://docs.example.test/file", http_transport=transport)
    assert bad_scheme.value.code == "network_error"

    with pytest.raises(AcquisitionError) as not_found:
        await fetch_url_markdown("https://docs.example.test/not-found", http_transport=transport)
    assert not_found.value.code == "network_error"
    assert not_found.value.status_code == 404
    assert not_found.value.provider == "fetch"
    assert not_found.value.to_dict()["settings_url"] is None

    with pytest.raises(AcquisitionError) as conn_err:
        await fetch_url_markdown("https://docs.example.test/down", http_transport=transport)
    assert conn_err.value.code == "network_error"
    assert SEARCH_ERROR_CODES == frozenset(
        {"auth_error", "quota_exceeded", "network_error", "missing_key"}
    )


def _build_minimal_pdf(text: str, *, title: str | None = None) -> bytes:
    """Create a valid minimal single-page PDF readable by pypdf."""
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("latin-1")
    objects: list[bytes] = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>\nendobj\n",
        f"4 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode("latin-1")
        + stream
        + b"\nendstream\nendobj\n",
        b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
    ]
    info_ref = b""
    if title:
        esc_title = title.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        objects.append(f"6 0 obj\n<< /Title ({esc_title}) >>\nendobj\n".encode("latin-1"))
        info_ref = b" /Info 6 0 R"

    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n".encode("latin-1"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    out.extend(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R{info_ref.decode('latin-1')} >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "latin-1"
        )
    )
    return bytes(out)


def test_read_local_document_txt_md_and_pdf(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()

    txt_file = docs / "notes.txt"
    txt_file.write_text("TCP uses a three-way handshake.\n", encoding="utf-8")
    txt_res = read_local_document(txt_file, allowed_roots=[docs])
    assert txt_res["title"] == "notes"
    assert "three-way handshake" in txt_res["text"]
    assert txt_res["page_count"] is None
    assert txt_res["truncated"] is False

    md_file = docs / "indexes.md"
    md_file.write_text("# B-Tree Indexes\n\n" + ("alpha " * 30), encoding="utf-8")
    md_res = read_local_document(md_file, allowed_roots=[docs], max_chars=40)
    assert md_res["title"] == "B-Tree Indexes"
    assert md_res["truncated"] is True
    assert len(md_res["text"]) == 40
    assert md_res["page_count"] is None

    pdf_file = docs / "acid.pdf"
    pdf_file.write_bytes(_build_minimal_pdf("ACID transactions guarantee atomicity.", title="ACID Spec"))
    pdf_res = read_local_document(pdf_file, allowed_roots=[docs])
    assert pdf_res["title"] == "ACID Spec"
    assert "ACID transactions guarantee atomicity." in pdf_res["text"]
    assert pdf_res["page_count"] == 1
    assert pdf_res["truncated"] is False


def test_read_local_document_rejects_traversal_missing_unsupported_and_binary(tmp_path: Path) -> None:
    allowed = tmp_path / "allowed"
    outside = tmp_path / "outside"
    allowed.mkdir()
    outside.mkdir()

    secret_file = outside / "secret.txt"
    secret_file.write_text("top secret", encoding="utf-8")

    with pytest.raises(AcquisitionError):
        read_local_document(allowed / ".." / "outside" / "secret.txt", allowed_roots=[allowed])

    with pytest.raises(AcquisitionError):
        read_local_document(allowed / "missing.md", allowed_roots=[allowed])

    bad_ext = allowed / "script.exe"
    bad_ext.write_text("nope", encoding="utf-8")
    with pytest.raises(AcquisitionError):
        read_local_document(bad_ext, allowed_roots=[allowed])

    binary_txt = allowed / "corrupt.txt"
    binary_txt.write_bytes(b"\x80\x81\x00\xff\xfe\x00binary")
    with pytest.raises(AcquisitionError):
        read_local_document(binary_txt, allowed_roots=[allowed])

    bad_pdf = allowed / "broken.pdf"
    bad_pdf.write_bytes(b"not actually a pdf")
    with pytest.raises(AcquisitionError):
        read_local_document(bad_pdf, allowed_roots=[allowed])


DDG_HTML_FIXTURE = """<!doctype html>
<html>
  <body>
    <div class="results">
      <div class="result">
        <a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fdocs.python.org%2F3%2Flibrary%2Fasyncio.html&rut=abc">
          asyncio — Asynchronous I/O
        </a>
        <a class="result__snippet">Official Python documentation for <b>asyncio</b> event loops and tasks.</a>
      </div>
      <div class="result">
        <a class="result__a" href="https://peps.python.org/pep-0492/">PEP 492</a>
        <a class="result__snippet">Coroutines with async and await syntax.</a>
      </div>
    </div>
  </body>
</html>
"""


def _configure_search(
    db_path: Path,
    *,
    provider: str = "tavily",
    api_key: str | None = "tvly-test-secret-1234",
    base_url: str | None = None,
    is_enabled: bool = True,
    fallback_enabled: bool = False,
) -> None:
    init_db(db_path)
    with connect_db(db_path) as con:
        with con:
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
                    utc_now_iso(),
                ),
            )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("provider", "expected_url_prefix", "header_key", "payload"),
    [
        (
            "tavily",
            "https://api.tavily.com/search",
            "authorization",
            {
                "results": [
                    {
                        "title": "Tavily Hit",
                        "url": "https://example.test/t",
                        "content": "Tavily snippet",
                        "score": 0.91,
                    }
                ]
            },
        ),
        (
            "brave",
            "https://api.search.brave.com/res/v1/web/search",
            "x-subscription-token",
            {
                "web": {
                    "results": [
                        {
                            "title": "Brave Hit",
                            "url": "https://example.test/b",
                            "description": "Brave snippet",
                        }
                    ]
                }
            },
        ),
        (
            "serper",
            "https://google.serper.dev/search",
            "x-api-key",
            {
                "organic": [
                    {
                        "title": "Serper Hit",
                        "link": "https://example.test/s",
                        "snippet": "Serper snippet",
                    }
                ]
            },
        ),
        (
            "exa",
            "https://api.exa.ai/search",
            "x-api-key",
            {
                "results": [
                    {
                        "title": "Exa Hit",
                        "url": "https://example.test/e",
                        "text": "Exa snippet",
                        "score": 0.88,
                    }
                ]
            },
        ),
    ],
)
async def test_web_search_supports_all_configured_providers(
    tmp_path: Path,
    provider: str,
    expected_url_prefix: str,
    header_key: str,
    payload: dict,
) -> None:
    db_path = tmp_path / f"{provider}.db"
    secret = f"{provider}-key-9999"
    _configure_search(db_path, provider=provider, api_key=secret)
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json=payload)

    res = await web_search(
        "python asyncio",
        db_path=db_path,
        max_results=3,
        http_transport=httpx.MockTransport(handler),
    )

    assert len(captured) == 1
    assert str(captured[0].url).startswith(expected_url_prefix)
    assert secret in captured[0].headers[header_key]
    assert res["provider"] == provider
    assert res["query"] == "python asyncio"
    assert res["used_fallback"] is False
    assert res["primary_error"] is None
    assert len(res["results"]) == 1
    assert res["results"][0]["title"].endswith("Hit")
    assert res["results"][0]["url"].startswith("https://example.test/")
    assert res["results"][0]["snippet"].endswith("snippet")


@pytest.mark.asyncio
async def test_web_search_classifies_errors_redacts_secrets_and_respects_fallback(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "errors.db"
    secret = "tvly-top-secret-8888"

    # 1. Missing key (no row) with fallback disabled -> missing_key
    init_db(db_path)
    with pytest.raises(AcquisitionError) as exc_missing:
        await web_search("raft consensus", db_path=db_path)
    assert exc_missing.value.code == "missing_key"
    assert exc_missing.value.to_dict()["settings_url"] == "#/settings/search"

    # 2. Disabled search settings -> missing_key
    _configure_search(db_path, api_key=secret, is_enabled=False, fallback_enabled=False)
    with pytest.raises(AcquisitionError) as exc_disabled:
        await web_search("raft consensus", db_path=db_path)
    assert exc_disabled.value.code == "missing_key"

    # 3. 401 -> auth_error with secret redacted
    _configure_search(db_path, api_key=secret, is_enabled=True, fallback_enabled=False)

    def auth_fail(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": f"Bad key {secret}"})

    with pytest.raises(AcquisitionError) as exc_auth:
        await web_search("raft", db_path=db_path, http_transport=httpx.MockTransport(auth_fail))
    assert exc_auth.value.code == "auth_error"
    assert exc_auth.value.status_code == 401
    assert secret not in exc_auth.value.message
    assert secret not in json.dumps(exc_auth.value.to_dict())

    # 4. 429 -> quota_exceeded
    def quota_fail(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": "Monthly quota exceeded"})

    with pytest.raises(AcquisitionError) as exc_quota:
        await web_search("raft", db_path=db_path, http_transport=httpx.MockTransport(quota_fail))
    assert exc_quota.value.code == "quota_exceeded"
    assert exc_quota.value.status_code == 429

    # 5. Transport failure -> network_error
    def net_fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"boom {secret}")

    with pytest.raises(AcquisitionError) as exc_net:
        await web_search("raft", db_path=db_path, http_transport=httpx.MockTransport(net_fail))
    assert exc_net.value.code == "network_error"
    assert secret not in exc_net.value.message

    # 6. fallback_enabled=True falls back to DuckDuckGo HTML on primary failure
    _configure_search(db_path, api_key=secret, is_enabled=True, fallback_enabled=True)

    def fallback_handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.tavily.com":
            return httpx.Response(429, json={"error": "Rate limit hit"})
        if request.url.host == "html.duckduckgo.com":
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text=DDG_HTML_FIXTURE,
            )
        raise AssertionError(f"Unexpected host: {request.url.host}")

    fb_res = await web_search(
        "python asyncio",
        db_path=db_path,
        max_results=5,
        http_transport=httpx.MockTransport(fallback_handler),
    )
    assert fb_res["provider"] == "duckduckgo"
    assert fb_res["used_fallback"] is True
    assert fb_res["primary_error"]["code"] == "quota_exceeded"
    assert fb_res["primary_error"]["settings_url"] == "#/settings/search"
    assert len(fb_res["results"]) == 2
    assert fb_res["results"][0]["url"] == "https://docs.python.org/3/library/asyncio.html"
    assert fb_res["results"][0]["title"] == "asyncio — Asynchronous I/O"
    assert "Official Python documentation" in fb_res["results"][0]["snippet"]
    assert fb_res["results"][1]["url"] == "https://peps.python.org/pep-0492/"


@pytest.mark.asyncio
async def test_fetch_url_blocks_ssrf_loopback_private_and_caps_bytes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.runtime.acquisition import validate_public_fetch_url

    # Direct loopback and private IP literals blocked
    for blocked in (
        "http://127.0.0.1/secret",
        "http://localhost:8000/api/health",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/internal",
        "http://192.168.1.10/admin",
        "http://[::1]/loopback",
    ):
        with pytest.raises(AcquisitionError) as exc_info:
            validate_public_fetch_url(blocked)
        assert exc_info.value.code == "auth_error"

    # DNS resolving to private IP blocked
    monkeypatch.setattr(
        "app.runtime.acquisition.socket.getaddrinfo",
        lambda host, port, type=0: [(2, 1, 6, "", ("10.20.30.40", port))],
    )
    with pytest.raises(AcquisitionError) as dns_exc:
        validate_public_fetch_url("https://evil.example.test/data")
    assert dns_exc.value.code == "auth_error"

    # Redirect loop capped at max_redirects
    def redirect_handler(request: httpx.Request) -> httpx.Response:
        hop = int(request.url.path.strip("/") or "0")
        return httpx.Response(302, headers={"location": f"https://docs.example.test/{hop + 1}"})

    with pytest.raises(AcquisitionError) as redir_exc:
        await fetch_url_markdown(
            "https://docs.example.test/0",
            http_transport=httpx.MockTransport(redirect_handler),
            max_redirects=2,
        )
    assert redir_exc.value.code == "network_error"
    assert "redirect" in redir_exc.value.message.lower()

    # Byte cap truncates streaming response cleanly
    def big_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/plain"},
            content=b"a" * 5_000,
        )

    capped = await fetch_url_markdown(
        "https://docs.example.test/big",
        http_transport=httpx.MockTransport(big_handler),
        max_bytes=128,
        max_chars=10_000,
    )
    assert capped["truncated"] is True
    assert len(capped["markdown"]) == 128

    # Redirect to non-HTTP scheme rejected even with mock transport
    def evil_redir(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "file:///etc/passwd"})

    with pytest.raises(AcquisitionError) as scheme_exc:
        await fetch_url_markdown(
            "https://docs.example.test/start",
            http_transport=httpx.MockTransport(evil_redir),
        )
    assert scheme_exc.value.code == "network_error"

    # Local file size cap enforced before reading
    large_file = tmp_path / "huge.txt"
    large_file.write_text("x" * 2048, encoding="utf-8")
    with pytest.raises(AcquisitionError) as size_exc:
        read_local_document(large_file, allowed_roots=[tmp_path], max_file_bytes=256)
    assert size_exc.value.code == "network_error"
    assert "size" in size_exc.value.message.lower()
