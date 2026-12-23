"""Tests for the multi-provider LangChain model factory and /models discovery."""

from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_anthropic import ChatAnthropic
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openai import ChatOpenAI

from app.domain.providers import ProviderRecord
from app.errors import ApiProblem
from app.main import create_app


def _make_provider(
    *,
    id: str = "test-provider",
    name: str = "Test Provider",
    kind: str = "openai",
    base_url: str | None = None,
    api_key: str | None = "sk-test-secret-1234",
    extra_headers: dict[str, str] | None = None,
    default_model: str | None = None,
    is_enabled: bool = True,
) -> ProviderRecord:
    return ProviderRecord(
        id=id,
        name=name,
        kind=kind,  # type: ignore[arg-type]
        base_url=base_url,
        api_key=api_key,
        extra_headers=extra_headers or {},
        default_model=default_model,
        is_enabled=is_enabled,
        created_at="2026-01-01T00:00:00Z",
        updated_at="2026-01-01T00:00:00Z",
    )


def test_build_chat_model_all_five_provider_kinds() -> None:
    from app.runtime.model_factory import build_chat_model

    google = build_chat_model(
        _make_provider(
            id="google",
            kind="google",
            api_key="AIzaGoogleKey9999",
            extra_headers={"X-Google-Trace": "trace-1"},
        ),
        "gemini-2.5-flash",
        temperature=0.3,
        thinking={"enabled": True, "thinking_budget": 1024},
        streaming=True,
    )
    assert isinstance(google, ChatGoogleGenerativeAI)
    assert google.model == "gemini-2.5-flash"
    assert google.google_api_key.get_secret_value() == "AIzaGoogleKey9999"
    assert google.temperature == 0.3
    assert google.include_thoughts is True
    assert google.thinking_budget == 1024
    assert google.streaming is True
    assert google.additional_headers == {"X-Google-Trace": "trace-1"}

    openai = build_chat_model(
        _make_provider(
            id="openai",
            kind="openai",
            api_key="sk-openai-9999",
            extra_headers={"X-Org": "study"},
        ),
        "gpt-4o-mini",
        temperature=0.2,
        thinking=True,
        streaming=True,
    )
    assert isinstance(openai, ChatOpenAI)
    assert openai.model_name == "gpt-4o-mini"
    assert openai.openai_api_key.get_secret_value() == "sk-openai-9999"
    assert openai.temperature == 0.2
    assert openai.reasoning == {"effort": "medium"}
    assert openai.default_headers == {"X-Org": "study"}
    assert openai.streaming is True

    anthropic = build_chat_model(
        _make_provider(
            id="anthropic",
            kind="anthropic",
            api_key="sk-ant-9999",
            extra_headers={"X-Anthropic-Tag": "bench"},
        ),
        "claude-sonnet-4-20250514",
        temperature=0.5,
        thinking={"enabled": True, "budget_tokens": 2048},
        streaming=False,
    )
    assert isinstance(anthropic, ChatAnthropic)
    assert anthropic.model == "claude-sonnet-4-20250514"
    assert anthropic.anthropic_api_key.get_secret_value() == "sk-ant-9999"
    assert anthropic.temperature == 0.5
    assert anthropic.thinking == {"type": "enabled", "budget_tokens": 2048}
    assert anthropic.default_headers == {"X-Anthropic-Tag": "bench"}
    assert anthropic.streaming is False

    ollama = build_chat_model(
        _make_provider(
            id="ollama",
            kind="openai_compatible",
            base_url="http://localhost:11434/v1",
            api_key=None,
        ),
        "llama3.2",
        streaming=True,
    )
    assert isinstance(ollama, ChatOpenAI)
    assert ollama.model_name == "llama3.2"
    assert ollama.openai_api_base == "http://localhost:11434/v1"
    assert ollama.openai_api_key.get_secret_value() == "not-needed"

    opencode = build_chat_model(
        _make_provider(
            id="opencode-zen",
            kind="openai_compatible",
            base_url="https://opencode.ai/zen/v1",
            api_key="sk-opencode-1234",
            extra_headers={"X-Custom": "ok"},
        ),
        "claude-sonnet-4",
        session_id="sess-abc-123",
    )
    assert isinstance(opencode, ChatOpenAI)
    assert opencode.openai_api_base == "https://opencode.ai/zen/v1"
    assert opencode.default_headers == {
        "X-Custom": "ok",
        "x-opencode-session": "sess-abc-123",
    }

    opencode_by_url = build_chat_model(
        _make_provider(
            id="my-gateway",
            kind="openai_compatible",
            base_url="https://opencode.ai/zen/v1",
            api_key="sk-opencode-5678",
        ),
        "gpt-4o",
        session_id="sess-url-456",
    )
    assert isinstance(opencode_by_url, ChatOpenAI)
    assert opencode_by_url.default_headers == {"x-opencode-session": "sess-url-456"}

    anthropic_compat = build_chat_model(
        _make_provider(
            id="ant-proxy",
            kind="anthropic_compatible",
            base_url="https://proxy.example.test",
            api_key="sk-proxy-9999",
            extra_headers={"X-Proxy-Auth": "token"},
        ),
        "claude-opus-4",
        thinking=False,
    )
    assert isinstance(anthropic_compat, ChatAnthropic)
    assert anthropic_compat.anthropic_api_url == "https://proxy.example.test"
    assert anthropic_compat.anthropic_api_key.get_secret_value() == "sk-proxy-9999"
    assert anthropic_compat.default_headers == {"X-Proxy-Auth": "token"}
    assert anthropic_compat.thinking == {"type": "disabled"}


def test_build_chat_model_thinking_normalization() -> None:
    from app.runtime.model_factory import build_chat_model

    g_off = build_chat_model(
        _make_provider(kind="google", api_key="AIzaKey"),
        "gemini-2.5-flash",
        thinking=False,
    )
    assert g_off.include_thoughts is False
    assert g_off.thinking_budget == 0

    g_on = build_chat_model(
        _make_provider(kind="google", api_key="AIzaKey"),
        "gemini-2.5-flash",
        thinking=True,
    )
    assert g_on.include_thoughts is True

    g_level = build_chat_model(
        _make_provider(kind="google", api_key="AIzaKey"),
        "gemini-2.5-pro",
        thinking={"thinking_level": "low"},
    )
    assert g_level.reasoning_effort == "low"

    o_dict = build_chat_model(
        _make_provider(kind="openai", api_key="sk-oai"),
        "o3-mini",
        thinking={"effort": "high", "summary": "auto"},
    )
    assert o_dict.reasoning == {"effort": "high", "summary": "auto"}

    o_off = build_chat_model(
        _make_provider(kind="openai", api_key="sk-oai"),
        "gpt-4o",
        thinking=False,
    )
    assert o_off.reasoning is None

    a_on = build_chat_model(
        _make_provider(kind="anthropic", api_key="sk-ant"),
        "claude-sonnet-4-20250514",
        thinking=True,
    )
    assert a_on.thinking == {"type": "enabled", "budget_tokens": 1024}


def test_build_chat_model_validation_errors_and_no_secret_leak() -> None:
    from app.runtime.model_factory import build_chat_model

    with pytest.raises(ApiProblem) as disabled_exc:
        build_chat_model(_make_provider(is_enabled=False), "gpt-4o")
    assert disabled_exc.value.status_code == 400
    assert disabled_exc.value.code == "PROVIDER_DISABLED"

    with pytest.raises(ApiProblem) as blank_model_exc:
        build_chat_model(_make_provider(), "   ")
    assert blank_model_exc.value.status_code == 400
    assert blank_model_exc.value.code == "MODEL_NOT_SPECIFIED"

    for kind, base_url in (
        ("google", None),
        ("openai", None),
        ("anthropic", None),
        ("anthropic_compatible", "https://proxy.example.test"),
    ):
        with pytest.raises(ApiProblem) as missing_key_exc:
            build_chat_model(
                _make_provider(id=f"no-key-{kind}", kind=kind, base_url=base_url, api_key=None),
                "some-model",
            )
        assert missing_key_exc.value.status_code == 400
        assert missing_key_exc.value.code == "MISSING_API_KEY"

    with pytest.raises(ApiProblem) as missing_url_exc:
        build_chat_model(
            _make_provider(kind="openai_compatible", base_url=None, api_key=None),
            "llama3",
        )
    assert missing_url_exc.value.status_code == 400
    assert missing_url_exc.value.code == "PROVIDER_VALIDATION_ERROR"

    # Constructor failure (invalid temperature) must not leak the raw API key.
    raw_secret = "AIzaSuperSecretDoNotLeak1234"
    with pytest.raises(ApiProblem) as ctor_exc:
        build_chat_model(
            _make_provider(kind="google", api_key=raw_secret),
            "gemini-2.5-flash",
            temperature=99.0,
        )
    assert ctor_exc.value.status_code == 400
    assert raw_secret not in ctor_exc.value.message


def test_build_chat_model_strips_v1_suffix_for_anthropic_only() -> None:
    from app.runtime.model_factory import build_chat_model

    for url in (
        "https://api.commandcode.ai/provider/v1",
        "https://api.commandcode.ai/provider/v1/",
    ):
        ant = build_chat_model(
            _make_provider(
                id="command-code",
                kind="anthropic_compatible",
                base_url=url,
                api_key="sk-cc-1234",
            ),
            "claude-sonnet-4-20250514",
        )
        assert isinstance(ant, ChatAnthropic)
        assert ant.anthropic_api_url == "https://api.commandcode.ai/provider"

    ant_plain = build_chat_model(
        _make_provider(
            id="ant-plain",
            kind="anthropic_compatible",
            base_url="https://proxy.example.test",
            api_key="sk-proxy-1234",
        ),
        "claude-sonnet-4-20250514",
    )
    assert isinstance(ant_plain, ChatAnthropic)
    assert ant_plain.anthropic_api_url == "https://proxy.example.test"

    oai = build_chat_model(
        _make_provider(
            id="command-code-oai",
            kind="openai_compatible",
            base_url="https://api.commandcode.ai/provider/v1",
            api_key="sk-cc-1234",
        ),
        "gpt-4o",
    )
    assert isinstance(oai, ChatOpenAI)
    assert oai.openai_api_base == "https://api.commandcode.ai/provider/v1"


def _make_app_with_transport(transport: httpx.AsyncBaseTransport | None = None):
    app = create_app()
    app.state.http_transport = transport
    return app


def test_discovery_openai_and_caching(temp_db_paths: dict[str, Path]) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        assert request.method == "GET"
        assert str(request.url) == "https://api.openai.com/v1/models"
        assert request.headers["authorization"] == "Bearer sk-openai-discovery-1234"
        assert request.headers["x-trace"] == "abc"
        return httpx.Response(
            200,
            json={
                "object": "list",
                "data": [
                    {"id": "gpt-4o", "object": "model"},
                    {"id": "gpt-4o-mini", "object": "model"},
                    {"id": "gpt-4o", "object": "model"},  # duplicate ignored
                ],
            },
        )

    with TestClient(_make_app_with_transport(httpx.MockTransport(handler))) as client:
        resp = client.post(
            "/api/providers",
            json={
                "id": "openai",
                "name": "OpenAI",
                "kind": "openai",
                "api_key": "sk-openai-discovery-1234",
                "extra_headers": {"X-Trace": "abc"},
            },
        )
        assert resp.status_code == 201

        # First call with refresh=false discovers because cache is empty.
        first = client.get("/api/providers/openai/models?refresh=false")
        assert first.status_code == 200, first.text
        body = first.json()
        assert body["provider_id"] == "openai"
        assert body["discovery_status"] == "ok"
        assert body["error"] is None
        assert body["discovered_count"] == 2
        assert body["manual_count"] == 0
        assert [m["model_id"] for m in body["models"]] == ["gpt-4o", "gpt-4o-mini"]
        assert body["fetched_at"] is not None
        assert len(calls) == 1

        # Subsequent call with refresh=false serves from cache with 0 extra HTTP requests.
        cached = client.get("/api/providers/openai/models?refresh=false")
        assert cached.status_code == 200
        cbody = cached.json()
        assert cbody["discovery_status"] == "cached"
        assert cbody["discovered_count"] == 2
        assert len(calls) == 1

        # refresh=true forces upstream call.
        refreshed = client.get("/api/providers/openai/models?refresh=true")
        assert refreshed.status_code == 200
        assert refreshed.json()["discovery_status"] == "ok"
        assert len(calls) == 2


def test_discovery_openai_compatible_avoids_double_models_and_preserves_manual(
    temp_db_paths: dict[str, Path],
) -> None:
    seen_urls: list[str] = []
    seen_auth: list[str | None] = []
    round_num = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal round_num
        round_num += 1
        seen_urls.append(str(request.url))
        seen_auth.append(request.headers.get("authorization"))
        if round_num == 1:
            return httpx.Response(
                200,
                json={"data": [{"id": "old-model"}, {"id": "shared-model"}]},
            )
        return httpx.Response(
            200,
            json={"data": [{"id": "new-model"}, {"id": "shared-model"}]},
        )

    with TestClient(_make_app_with_transport(httpx.MockTransport(handler))) as client:
        assert (
            client.post(
                "/api/providers",
                json={
                    "id": "ollama",
                    "name": "Ollama",
                    "kind": "openai_compatible",
                    "base_url": "http://localhost:11434/v1/",
                },
            ).status_code
            == 201
        )
        assert (
            client.post(
                "/api/providers",
                json={
                    "id": "custom-models-url",
                    "name": "Custom Models URL",
                    "kind": "openai_compatible",
                    "base_url": "https://example.test/v1/models/",
                    "api_key": "sk-compat-key-9999",
                },
            ).status_code
            == 201
        )

        # Add manual models including one containing '/' and one overlapping discovered ID.
        m1 = client.post(
            "/api/providers/ollama/models",
            json={
                "model_id": "meta-llama/llama-3.3-70b-instruct",
                "display_name": "Llama 3.3 70B",
            },
        )
        assert m1.status_code == 201
        assert m1.json()["source"] == "manual"
        assert m1.json()["display_name"] == "Llama 3.3 70B"

        m2 = client.post(
            "/api/providers/ollama/models",
            json={"model_id": "shared-model", "display_name": "Pinned Shared"},
        )
        assert m2.status_code == 201

        # Refresh discovers old-model + shared-model while keeping manual models.
        first = client.get("/api/providers/ollama/models?refresh=true")
        assert first.status_code == 200
        fbody = first.json()
        assert fbody["discovered_count"] == 2
        assert fbody["manual_count"] == 2
        by_id = {m["model_id"]: m for m in fbody["models"]}
        assert set(by_id.keys()) == {
            "old-model",
            "shared-model",
            "meta-llama/llama-3.3-70b-instruct",
        }
        # Manual entry wins deduplication for overlapping model_id.
        assert by_id["shared-model"]["source"] == "manual"
        assert by_id["shared-model"]["display_name"] == "Pinned Shared"
        assert seen_urls[0] == "http://localhost:11434/v1/models"
        assert seen_auth[0] is None  # keyless local server omits Authorization

        # Second refresh replaces discovered rows (old-model gone, new-model present) while preserving manual.
        second = client.get("/api/providers/ollama/models?refresh=true")
        assert second.status_code == 200
        sbody = second.json()
        assert sbody["discovered_count"] == 2
        assert sbody["manual_count"] == 2
        s_ids = {m["model_id"] for m in sbody["models"]}
        assert "old-model" not in s_ids
        assert "new-model" in s_ids
        assert "meta-llama/llama-3.3-70b-instruct" in s_ids
        assert seen_urls[1] == "http://localhost:11434/v1/models"

        # Base URL already ending in /models must not double to /models/models.
        custom = client.get("/api/providers/custom-models-url/models?refresh=true")
        assert custom.status_code == 200
        assert seen_urls[2] == "https://example.test/v1/models"
        assert seen_auth[2] == "Bearer sk-compat-key-9999"

        # Deleting manual model with '/' in ID works; deleting again returns 404 MODEL_NOT_FOUND.
        deleted = client.delete(
            "/api/providers/ollama/models/meta-llama/llama-3.3-70b-instruct"
        )
        assert deleted.status_code == 204
        missing = client.delete(
            "/api/providers/ollama/models/meta-llama/llama-3.3-70b-instruct"
        )
        assert missing.status_code == 404
        assert missing.json()["error"]["code"] == "MODEL_NOT_FOUND"

        # Blank manual model_id is rejected with 400.
        bad = client.post("/api/providers/ollama/models", json={"model_id": "   "})
        assert bad.status_code == 400
        assert bad.json()["error"]["code"] == "PROVIDER_VALIDATION_ERROR"


def test_discovery_anthropic_and_anthropic_compatible_v1_urls(
    temp_db_paths: dict[str, Path],
) -> None:
    seen: list[tuple[str, str | None, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(
            (
                str(request.url),
                request.headers.get("x-api-key"),
                request.headers.get("anthropic-version"),
            )
        )
        return httpx.Response(
            200,
            json={
                "data": [
                    {"id": "claude-sonnet-4-20250514", "display_name": "Claude Sonnet 4"}
                ]
            },
        )

    with TestClient(_make_app_with_transport(httpx.MockTransport(handler))) as client:
        assert (
            client.post(
                "/api/providers",
                json={
                    "id": "anthropic",
                    "name": "Anthropic",
                    "kind": "anthropic",
                    "api_key": "sk-ant-default-1234",
                },
            ).status_code
            == 201
        )
        assert (
            client.post(
                "/api/providers",
                json={
                    "id": "ant-v1",
                    "name": "Anthropic Proxy v1",
                    "kind": "anthropic_compatible",
                    "base_url": "https://proxy.example.test/v1/",
                    "api_key": "sk-ant-proxy-5678",
                },
            ).status_code
            == 201
        )
        assert (
            client.post(
                "/api/providers",
                json={
                    "id": "ant-root",
                    "name": "Anthropic Proxy Root",
                    "kind": "anthropic_compatible",
                    "base_url": "https://root.example.test/",
                    "api_key": "sk-ant-root-9999",
                },
            ).status_code
            == 201
        )

        r1 = client.get("/api/providers/anthropic/models?refresh=true")
        r2 = client.get("/api/providers/ant-v1/models?refresh=true")
        r3 = client.get("/api/providers/ant-root/models?refresh=true")
        assert r1.status_code == 200
        assert r2.status_code == 200
        assert r3.status_code == 200
        assert r1.json()["models"][0]["display_name"] == "Claude Sonnet 4"

        assert seen == [
            ("https://api.anthropic.com/v1/models", "sk-ant-default-1234", "2023-06-01"),
            ("https://proxy.example.test/v1/models", "sk-ant-proxy-5678", "2023-06-01"),
            ("https://root.example.test/v1/models", "sk-ant-root-9999", "2023-06-01"),
        ]


def test_discovery_google_filters_generate_content_and_strips_prefix(
    temp_db_paths: dict[str, Path],
) -> None:
    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        return httpx.Response(
            200,
            json={
                "models": [
                    {
                        "name": "models/gemini-2.5-flash",
                        "displayName": "Gemini 2.5 Flash",
                        "supportedGenerationMethods": ["generateContent", "countTokens"],
                    },
                    {
                        "name": "models/text-embedding-004",
                        "displayName": "Text Embedding 004",
                        "supportedGenerationMethods": ["embedContent"],
                    },
                    {
                        "name": "models/gemini-no-methods",
                        "displayName": "Gemini Legacy",
                    },
                ]
            },
        )

    with TestClient(_make_app_with_transport(httpx.MockTransport(handler))) as client:
        assert (
            client.post(
                "/api/providers",
                json={
                    "id": "google",
                    "name": "Google Gemini",
                    "kind": "google",
                    "api_key": "AIzaGoogleSecret1234",
                },
            ).status_code
            == 201
        )
        assert (
            client.post(
                "/api/providers",
                json={
                    "id": "google-custom",
                    "name": "Google Custom",
                    "kind": "google",
                    "base_url": "https://gemini-proxy.test/v1beta/",
                    "api_key": "AIzaCustomSecret5678",
                },
            ).status_code
            == 201
        )

        r1 = client.get("/api/providers/google/models?refresh=true")
        assert r1.status_code == 200
        body = r1.json()
        assert body["discovery_status"] == "ok"
        assert [m["model_id"] for m in body["models"]] == [
            "gemini-2.5-flash",
            "gemini-no-methods",
        ]
        assert body["models"][0]["display_name"] == "Gemini 2.5 Flash"
        assert seen_urls[0] == (
            "https://generativelanguage.googleapis.com/v1beta/models?key=AIzaGoogleSecret1234"
        )

        r2 = client.get("/api/providers/google-custom/models?refresh=true")
        assert r2.status_code == 200
        assert seen_urls[1] == (
            "https://gemini-proxy.test/v1beta/models?key=AIzaCustomSecret5678"
        )


@pytest.mark.parametrize("status_code", [404, 405, 501])
def test_discovery_unsupported_status_falls_back_gracefully(
    temp_db_paths: dict[str, Path],
    status_code: int,
) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code, json={"error": "not supported"})

    with TestClient(_make_app_with_transport(httpx.MockTransport(handler))) as client:
        assert (
            client.post(
                "/api/providers",
                json={
                    "id": "compat",
                    "name": "Compat",
                    "kind": "openai_compatible",
                    "base_url": "https://compat.example.test/v1",
                },
            ).status_code
            == 201
        )
        assert (
            client.post(
                "/api/providers/compat/models",
                json={"model_id": "custom-local-model"},
            ).status_code
            == 201
        )

        resp = client.get("/api/providers/compat/models?refresh=true")
        assert resp.status_code == 200
        body = resp.json()
        assert body["discovery_status"] == "unsupported"
        assert body["error"] is None
        assert [m["model_id"] for m in body["models"]] == ["custom-local-model"]


def test_discovery_error_codes_preserve_manual_models_and_redact_key(
    temp_db_paths: dict[str, Path],
) -> None:
    google_secret = "AIzaLeakedInErrorBody9876"
    mode = "401"

    def handler(request: httpx.Request) -> httpx.Response:
        if mode == "401":
            return httpx.Response(
                401,
                json={"error": {"message": f"Invalid key {google_secret} at {request.url}"}},
            )
        if mode == "403":
            return httpx.Response(403, text=f"Forbidden for {google_secret}")
        if mode == "429":
            return httpx.Response(429, text="Rate limit exceeded")
        raise httpx.ConnectError(f"Connection refused for {request.url}", request=request)

    with TestClient(_make_app_with_transport(httpx.MockTransport(handler))) as client:
        assert (
            client.post(
                "/api/providers",
                json={
                    "id": "google",
                    "name": "Google",
                    "kind": "google",
                    "api_key": google_secret,
                },
            ).status_code
            == 201
        )
        assert (
            client.post(
                "/api/providers/google/models",
                json={"model_id": "manual-gemini"},
            ).status_code
            == 201
        )

        for current_mode, expected_code in (
            ("401", "INVALID_API_KEY"),
            ("403", "INVALID_API_KEY"),
            ("429", "RATE_LIMITED"),
            ("connect", "ENDPOINT_UNREACHABLE"),
        ):
            mode = current_mode
            resp = client.get("/api/providers/google/models?refresh=true")
            assert resp.status_code == 200
            body = resp.json()
            assert body["discovery_status"] == "error"
            assert body["error"]["code"] == expected_code
            assert google_secret not in resp.text
            assert [m["model_id"] for m in body["models"]] == ["manual-gemini"]

        # Disabled provider with missing key still lists manual models on refresh=false.
        assert (
            client.post(
                "/api/providers",
                json={
                    "id": "disabled-openai",
                    "name": "Disabled OpenAI",
                    "kind": "openai",
                    "is_enabled": False,
                },
            ).status_code
            == 201
        )
        assert (
            client.post(
                "/api/providers/disabled-openai/models",
                json={"model_id": "saved-manual-model"},
            ).status_code
            == 201
        )
        disabled_list = client.get("/api/providers/disabled-openai/models?refresh=false")
        assert disabled_list.status_code == 200
        assert disabled_list.json()["discovery_status"] == "cached"
        assert [m["model_id"] for m in disabled_list.json()["models"]] == [
            "saved-manual-model"
        ]


def test_provider_test_endpoint_success_and_failure_statuses(
    temp_db_paths: dict[str, Path],
) -> None:
    import sqlite3

    google_secret = "AIzaTestEndpointSecret4321"
    mode = "ok"

    def handler(request: httpx.Request) -> httpx.Response:
        if mode == "ok":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": "models/gemini-2.5-flash",
                            "displayName": "Gemini 2.5 Flash",
                            "supportedGenerationMethods": ["generateContent"],
                        }
                    ]
                },
            )
        if mode == "404":
            return httpx.Response(404, json={"error": "not implemented"})
        if mode == "401":
            return httpx.Response(
                401,
                json={"error": {"message": f"Bad API key {google_secret}"}},
            )
        if mode == "429":
            return httpx.Response(429, text="Too many requests")
        if mode == "timeout":
            raise httpx.ReadTimeout(f"Read timed out for {request.url}", request=request)
        raise httpx.ConnectError(f"Unreachable {request.url}", request=request)

    with TestClient(_make_app_with_transport(httpx.MockTransport(handler))) as client:
        missing = client.post("/api/providers/nonexistent/test")
        assert missing.status_code == 404
        assert missing.json()["error"]["code"] == "PROVIDER_NOT_FOUND"

        assert (
            client.post(
                "/api/providers",
                json={
                    "id": "google",
                    "name": "Google",
                    "kind": "google",
                    "api_key": google_secret,
                },
            ).status_code
            == 201
        )

        # Success caches discovered models and reports latency + count.
        ok = client.post("/api/providers/google/test")
        assert ok.status_code == 200
        obody = ok.json()
        assert obody["ok"] is True
        assert obody["provider_id"] == "google"
        assert isinstance(obody["latency_ms"], int) and obody["latency_ms"] >= 0
        assert obody["model_count"] == 1
        assert obody["error"] is None
        assert "1 models discovered" in obody["detail"]

        # Unsupported /models returns 502 MODEL_DISCOVERY_UNSUPPORTED on /test.
        mode = "404"
        unsupported = client.post("/api/providers/google/test")
        assert unsupported.status_code == 502
        ubody = unsupported.json()
        assert ubody["ok"] is False
        assert ubody["model_count"] is None
        assert ubody["error"]["code"] == "MODEL_DISCOVERY_UNSUPPORTED"
        assert ubody["error"]["field"] == "base_url"
        assert "base_url" in ubody["detail"]

        for current_mode, expected_status, expected_code in (
            ("401", 401, "INVALID_API_KEY"),
            ("429", 429, "RATE_LIMITED"),
            ("timeout", 502, "ENDPOINT_UNREACHABLE"),
            ("connect", 502, "ENDPOINT_UNREACHABLE"),
        ):
            mode = current_mode
            resp = client.post("/api/providers/google/test")
            assert resp.status_code == expected_status
            body = resp.json()
            assert body["ok"] is False
            assert body["provider_id"] == "google"
            assert body["model_count"] is None
            assert body["error"]["code"] == expected_code
            assert body["detail"] == body["error"]["message"]
            assert google_secret not in resp.text

        # Disabled provider -> 400 PROVIDER_DISABLED on /test and error on /models?refresh=true.
        assert (
            client.post(
                "/api/providers",
                json={
                    "id": "disabled-ant",
                    "name": "Disabled Anthropic",
                    "kind": "anthropic",
                    "is_enabled": False,
                },
            ).status_code
            == 201
        )
        disabled_test = client.post("/api/providers/disabled-ant/test")
        assert disabled_test.status_code == 400
        assert disabled_test.json()["ok"] is False
        assert disabled_test.json()["error"]["code"] == "PROVIDER_DISABLED"

        disabled_refresh = client.get("/api/providers/disabled-ant/models?refresh=true")
        assert disabled_refresh.status_code == 200
        assert disabled_refresh.json()["discovery_status"] == "error"
        assert disabled_refresh.json()["error"]["code"] == "PROVIDER_DISABLED"

        # Enabled key-required provider missing key in DB -> 400 on /test, 200 w/ manual fallback on /models.
        con = sqlite3.connect(temp_db_paths["workbench_db"])
        con.execute(
            """
            INSERT INTO provider_profiles (
                id, name, kind, base_url, api_key, extra_headers_json,
                default_model, is_enabled, created_at, updated_at
            ) VALUES (
                'no-key-openai', 'OpenAI Missing Key', 'openai', NULL, NULL, '{}',
                NULL, 1, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'
            )
            """
        )
        con.commit()
        con.close()
        assert (
            client.post(
                "/api/providers/no-key-openai/models",
                json={"model_id": "manual-fallback"},
            ).status_code
            == 201
        )
        mk_models = client.get("/api/providers/no-key-openai/models?refresh=false")
        assert mk_models.status_code == 200
        assert mk_models.json()["discovery_status"] == "error"
        assert mk_models.json()["error"]["code"] == "MISSING_API_KEY"
        assert [m["model_id"] for m in mk_models.json()["models"]] == [
            "manual-fallback"
        ]

        mk_test = client.post("/api/providers/no-key-openai/test")
        assert mk_test.status_code == 400
        assert mk_test.json()["ok"] is False
        assert mk_test.json()["error"]["code"] == "MISSING_API_KEY"


def test_openai_compatible_reasoning_keeps_chat_completions_mode() -> None:
    from app.runtime.model_factory import build_chat_model

    compat = build_chat_model(
        _make_provider(
            id="groq",
            kind="openai_compatible",
            base_url="https://api.groq.com/openai/v1",
            api_key="sk-groq-test",
        ),
        "llama-3.3-70b-versatile",
        thinking={"effort": "high"},
    )
    assert isinstance(compat, ChatOpenAI)
    assert compat.reasoning_effort == "high"
    assert compat.reasoning is None
    assert compat._use_responses_api({}) is False

    compat_bool = build_chat_model(
        _make_provider(
            id="openrouter",
            kind="openai_compatible",
            base_url="https://openrouter.ai/api/v1",
            api_key="sk-or-test",
        ),
        "deepseek/deepseek-r1",
        thinking=True,
    )
    assert compat_bool.reasoning_effort == "medium"
    assert compat_bool._use_responses_api({}) is False


def test_patch_provider_invalidates_discovered_cache_on_endpoint_or_kind_change(
    temp_db_paths: dict[str, Path],
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        return httpx.Response(200, json={"data": [{"id": f"model-from-{host}"}]})

    with TestClient(_make_app_with_transport(httpx.MockTransport(handler))) as client:
        assert (
            client.post(
                "/api/providers",
                json={
                    "id": "compat",
                    "name": "Compat",
                    "kind": "openai_compatible",
                    "base_url": "https://old.example.test/v1",
                    "api_key": "sk-compat-1234",
                },
            ).status_code
            == 201
        )
        assert (
            client.post(
                "/api/providers/compat/models",
                json={"model_id": "pinned-manual"},
            ).status_code
            == 201
        )

        # Populate discovered cache from old host.
        first = client.get("/api/providers/compat/models?refresh=true")
        assert first.status_code == 200
        assert {m["model_id"] for m in first.json()["models"]} == {
            "model-from-old.example.test",
            "pinned-manual",
        }

        # Changing display name preserves discovered cache.
        client.patch("/api/providers/compat", json={"name": "Compat Renamed"})
        kept = client.get("/api/providers/compat/models?refresh=false")
        assert kept.json()["discovery_status"] == "cached"
        assert "model-from-old.example.test" in {m["model_id"] for m in kept.json()["models"]}

        # Changing base_url clears discovered cache while preserving manual rows,
        # so the next refresh=false re-discovers from the new host.
        client.patch("/api/providers/compat", json={"base_url": "https://new.example.test/v1"})
        reloaded = client.get("/api/providers/compat/models?refresh=false")
        assert reloaded.json()["discovery_status"] == "ok"
        assert {m["model_id"] for m in reloaded.json()["models"]} == {
            "model-from-new.example.test",
            "pinned-manual",
        }

        # Changing kind also clears discovered rows while preserving manual rows.
        client.patch("/api/providers/compat", json={"kind": "anthropic_compatible"})
        after_kind = client.get("/api/providers/compat/models?refresh=false")
        assert after_kind.json()["discovery_status"] == "ok"
        assert "pinned-manual" in {m["model_id"] for m in after_kind.json()["models"]}


def test_discovery_redacts_sensitive_extra_headers_and_short_secrets(
    temp_db_paths: dict[str, Path],
) -> None:
    from app.domain.providers import redact_secrets

    # Shared redactor catches raw, URL-encoded, ?key=, Bearer, and short keys (< 4 chars).
    raw = "abc"
    sample = "url=https://x?key=AIza%2BTest%2FKey%3D9&hdr=Bearer sk-tok-999&short=abc"
    cleaned = redact_secrets(sample, [raw, "AIza+Test/Key=9"])
    assert "AIza%2BTest%2FKey%3D9" not in cleaned
    assert "sk-tok-999" not in cleaned
    assert "short=abc" not in cleaned

    extra_secret = "my-non-bearer-extra-secret-9876"

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            json={"error": {"message": f"Rejected X-Api-Key {extra_secret}"}},
        )

    with TestClient(_make_app_with_transport(httpx.MockTransport(handler))) as client:
        assert (
            client.post(
                "/api/providers",
                json={
                    "id": "hdr-compat",
                    "name": "Header Compat",
                    "kind": "openai_compatible",
                    "base_url": "https://hdr.example.test/v1",
                    "extra_headers": {"X-Api-Key": extra_secret},
                },
            ).status_code
            == 201
        )
        res = client.get("/api/providers/hdr-compat/models?refresh=true")
        assert res.status_code == 200
        assert res.json()["error"]["code"] == "INVALID_API_KEY"
        assert extra_secret not in res.text

        test_res = client.post("/api/providers/hdr-compat/test")
        assert test_res.status_code == 401
        assert extra_secret not in test_res.text


def test_preview_provider_models_without_db_mutation_and_saved_key_fallback(
    temp_db_paths: dict[str, Path],
) -> None:
    seen_auth: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_auth.append(request.headers.get("authorization", ""))
        if request.headers.get("authorization") == "Bearer sk-bad-draft-key":
            return httpx.Response(
                401,
                json={"error": {"message": "Bad key sk-bad-draft-key"}},
            )
        if request.url.host == "generativelanguage.googleapis.com":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": "models/gemini-2.5-flash",
                            "displayName": "Gemini 2.5 Flash",
                            "supportedGenerationMethods": ["generateContent"],
                        },
                        {
                            "name": "models/gemini-2.5-pro",
                            "displayName": "Gemini 2.5 Pro",
                            "supportedGenerationMethods": ["generateContent"],
                        },
                    ]
                },
            )
        return httpx.Response(200, json={"data": [{"id": "preview-model-a"}]})

    with TestClient(_make_app_with_transport(httpx.MockTransport(handler))) as client:
        # Preview before saving provider does not write to provider_profiles
        res = client.post(
            "/api/providers/preview-models",
            json={"kind": "google", "api_key": "AIza-draft-preview-1234"},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["discovery_status"] == "ok"
        assert [m["model_id"] for m in body["models"]] == [
            "gemini-2.5-flash",
            "gemini-2.5-pro",
        ]
        assert client.get("/api/providers").json() == []

        # 401 preview returns error and redacts secret
        bad = client.post(
            "/api/providers/preview-models",
            json={"kind": "openai", "api_key": "sk-bad-draft-key"},
        )
        assert bad.status_code == 200
        assert bad.json()["discovery_status"] == "error"
        assert bad.json()["error"]["code"] == "INVALID_API_KEY"
        assert "sk-bad-draft-key" not in bad.text

        # Falls back to saved provider key when provider_id is supplied without api_key
        assert (
            client.post(
                "/api/providers",
                json={
                    "id": "saved-openai",
                    "name": "Saved OpenAI",
                    "kind": "openai",
                    "api_key": "sk-saved-preview-8888",
                },
            ).status_code
            == 201
        )
        fb = client.post(
            "/api/providers/preview-models",
            json={
                "provider_id": "saved-openai",
                "kind": "openai_compatible",
                "base_url": "https://alt.example.test/v1",
            },
        )
        assert fb.status_code == 200
        assert [m["model_id"] for m in fb.json()["models"]] == ["preview-model-a"]
        assert seen_auth[-1] == "Bearer sk-saved-preview-8888"


def test_build_chat_model_scopes_provider_affinity_headers() -> None:
    from app.runtime.model_factory import build_chat_model

    # Command Code requires CommandCode-Session-Id on its /provider/v1 routes for both compat kinds.
    cc_openai = build_chat_model(
        _make_provider(
            id="command-code-oai",
            kind="openai_compatible",
            base_url="https://api.commandcode.ai/provider/v1",
            api_key="sk-cc-openai-1234",
        ),
        "gpt-4o",
        session_id="sess-stable-1",
    )
    assert isinstance(cc_openai, ChatOpenAI)
    assert cc_openai.default_headers["CommandCode-Session-Id"] == "sess-stable-1"

    # Background compaction requests preserve the main conversation's affinity identity.
    cc_compaction = build_chat_model(
        _make_provider(
            id="command-code-oai",
            kind="openai_compatible",
            base_url="https://api.commandcode.ai/provider/v1",
            api_key="sk-cc-openai-1234",
        ),
        "gpt-4o",
        session_id="sess-stable-1:compaction",
    )
    assert isinstance(cc_compaction, ChatOpenAI)
    assert cc_compaction.default_headers["CommandCode-Session-Id"] == "sess-stable-1"

    for suffix in (":verification", ":title", ":summary", ":visualize"):
        background = build_chat_model(
            _make_provider(
                id="command-code-oai",
                kind="openai_compatible",
                base_url="https://api.commandcode.ai/provider/v1",
                api_key="sk-cc-openai-1234",
            ),
            "gpt-4o",
            session_id=f"sess-stable-1{suffix}",
        )
        assert isinstance(background, ChatOpenAI)
        assert background.default_headers["CommandCode-Session-Id"] == "sess-stable-1"

    cc_anthropic = build_chat_model(
        _make_provider(
            id="command-code-ant",
            kind="anthropic_compatible",
            base_url="https://api.commandcode.ai/provider/v1",
            api_key="sk-cc-ant-1234",
        ),
        "claude-sonnet-4-20250514",
        session_id="sess-stable-1",
    )
    assert isinstance(cc_anthropic, ChatAnthropic)
    assert cc_anthropic.default_headers["CommandCode-Session-Id"] == "sess-stable-1"

    # Existing case-insensitive user header is replaced with the stable session id, not duplicated.
    cc_override = build_chat_model(
        _make_provider(
            id="command-code-oai",
            kind="openai_compatible",
            base_url="https://api.commandcode.ai/provider/v1",
            api_key="sk-cc-openai-1234",
            extra_headers={"commandcode-session-id": "stale", "X-Custom": "ok"},
        ),
        "gpt-4o",
        session_id="sess-stable-2",
    )
    assert isinstance(cc_override, ChatOpenAI)
    assert cc_override.default_headers == {
        "X-Custom": "ok",
        "CommandCode-Session-Id": "sess-stable-2",
    }

    # xAI direct Grok routes use documented x-grok-conv-id affinity.
    xai = build_chat_model(
        _make_provider(
            id="xai",
            kind="openai_compatible",
            base_url="https://api.x.ai/v1",
            api_key="xai-key-1234",
        ),
        "grok-4",
        session_id="sess-grok-9",
    )
    assert isinstance(xai, ChatOpenAI)
    assert xai.default_headers == {"x-grok-conv-id": "sess-grok-9"}

    # Those affinity identifiers are never forwarded to unrelated providers.
    for provider, model_id in (
        (
            _make_provider(
                id="groq",
                kind="openai_compatible",
                base_url="https://api.groq.com/openai/v1",
                api_key="sk-groq-1234",
            ),
            "llama-3.3-70b-versatile",
        ),
        (
            _make_provider(
                id="openrouter",
                kind="openai_compatible",
                base_url="https://openrouter.ai/api/v1",
                api_key="sk-or-1234",
            ),
            "x-ai/grok-4",
        ),
        (
            _make_provider(
                id="generic",
                kind="openai_compatible",
                base_url="https://gateway.example.test/v1",
                api_key="sk-generic-1234",
            ),
            "gpt-4o",
        ),
        (
            _make_provider(id="openai", kind="openai", api_key="sk-oai-1234"),
            "gpt-4o",
        ),
        (
            _make_provider(id="anthropic", kind="anthropic", api_key="sk-ant-1234"),
            "claude-sonnet-4-20250514",
        ),
        (
            _make_provider(id="google", kind="google", api_key="AIzaKey1234"),
            "gemini-2.5-flash",
        ),
    ):
        built = build_chat_model(provider, model_id, session_id="sess-should-not-leak")
        headers = getattr(built, "default_headers", None) or getattr(built, "additional_headers", {}) or {}
        assert not any(
            key.lower() in {
                "commandcode-session-id",
                "x-grok-conv-id",
                "x-opencode-session",
            }
            for key in headers
        ), f"unexpected affinity header for provider {provider.id}: {headers}"


def test_build_chat_model_preserves_opencode_session_header_behavior() -> None:
    from app.runtime.model_factory import build_chat_model

    built = build_chat_model(
        _make_provider(
            id="opencode-zen",
            kind="openai_compatible",
            base_url="https://opencode.ai/zen/v1",
            api_key="sk-opencode-1234",
        ),
        "claude-sonnet-4",
        session_id="sess-side-1",
    )
    assert isinstance(built, ChatOpenAI)
    assert built.default_headers == {"x-opencode-session": "sess-side-1"}
