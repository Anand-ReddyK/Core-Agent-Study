from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app


def _make_client() -> TestClient:
    return TestClient(create_app())


def test_provider_crud_across_all_five_kinds_and_secret_masking(
    temp_db_paths: dict[str, Path],
) -> None:
    raw_keys = {
        "google": "AIzaSySecretGoogleKey9876",
        "openai": "sk-proj-secret-openai-1234",
        "anthropic": "sk-ant-api03-secret-5678",
        "openai_compatible": "sk-compat-abcd",
        "anthropic_compatible": "sk-ant-compat-wxyz",
    }
    raw_header_secret = "Bearer super-secret-token-4321"

    with _make_client() as client:
        assert client.get("/api/providers").json() == []

        specs = [
            {
                "name": "Google Gemini",
                "kind": "google",
                "api_key": raw_keys["google"],
                "default_model": "gemini-2.5-flash",
            },
            {
                "id": "openai",
                "name": "OpenAI",
                "kind": "openai",
                "api_key": raw_keys["openai"],
                "default_model": "gpt-4o-mini",
            },
            {
                "id": "anthropic",
                "name": "Anthropic",
                "kind": "anthropic",
                "api_key": raw_keys["anthropic"],
                "default_model": "claude-sonnet-4-5",
            },
            {
                "id": "custom-oai",
                "name": "Custom OpenAI Compat",
                "kind": "openai_compatible",
                "base_url": "https://example.test/v1",
                "api_key": raw_keys["openai_compatible"],
                "extra_headers": {
                    "Authorization": raw_header_secret,
                    "X-Custom-Tag": "study",
                },
            },
            {
                "id": "custom-ant",
                "name": "Custom Anthropic Compat",
                "kind": "anthropic_compatible",
                "base_url": "https://ant.example.test",
                "api_key": raw_keys["anthropic_compatible"],
            },
        ]

        created_ids: list[str] = []
        for payload in specs:
            resp = client.post("/api/providers", json=payload)
            assert resp.status_code == 201, resp.text
            body = resp.json()
            assert body["kind"] == payload["kind"]
            assert body["has_key"] is True
            assert body["api_key_masked"] == f"••••{payload['api_key'][-4:]}"
            assert "api_key" not in body
            assert payload["api_key"] not in resp.text
            created_ids.append(body["id"])

        assert created_ids[0] == "google-gemini"

        listed = client.get("/api/providers")
        assert listed.status_code == 200
        assert len(listed.json()) == 5
        for raw_key in raw_keys.values():
            assert raw_key not in listed.text
        assert raw_header_secret not in listed.text

        fetched = client.get("/api/providers/custom-oai")
        assert fetched.status_code == 200
        fbody = fetched.json()
        assert fbody["extra_headers"] == {
            "Authorization": "••••4321",
            "X-Custom-Tag": "study",
        }
        assert raw_header_secret not in fetched.text
        assert raw_keys["openai_compatible"] not in fetched.text

        # Delete one provider and confirm 204 + gone
        deleted = client.delete("/api/providers/custom-ant")
        assert deleted.status_code == 204
        missing = client.get("/api/providers/custom-ant")
        assert missing.status_code == 404
        assert missing.json()["error"]["code"] == "PROVIDER_NOT_FOUND"
        assert missing.json()["detail"]


def test_mask_secret_and_slugify_boundaries() -> None:
    from app.domain.providers import mask_secret, slugify_provider_id
    from app.errors import ApiProblem
    import pytest

    assert mask_secret(None) is None
    assert mask_secret("") is None
    assert mask_secret("a") == "••••"
    assert mask_secret("abcd") == "••••"
    assert mask_secret("abcde") == "••••de"
    assert mask_secret("1234567") == "••••67"
    assert mask_secret("12345678") == "••••5678"

    assert slugify_provider_id("  My Local Ollama!! ") == "my-local-ollama"
    long_slug = slugify_provider_id("A" * 80)
    assert len(long_slug) == 64
    assert long_slug == "a" * 64
    with pytest.raises(ApiProblem) as exc_info:
        slugify_provider_id("!!!")
    assert exc_info.value.code == "PROVIDER_VALIDATION_ERROR"


def test_provider_patch_key_and_sensitive_header_semantics(
    temp_db_paths: dict[str, Path],
) -> None:
    from app.domain.providers import get_provider_record

    db_path = temp_db_paths["workbench_db"]
    raw_key_1 = "sk-first-secret-1111"
    raw_key_2 = "sk-second-secret-2222"
    raw_headers = {
        "Authorization": "Bearer secret-auth-1001",
        "API-Key": "secret-api-1002",
        "X-Api-Key": "secret-xapi-1003",
        "Token": "secret-tok-1004",
        "Secret": "secret-sec-1005",
        "Proxy-Authorization": "Basic secret-proxy-1006",
        "X-Tenant": "team-a",
    }

    with _make_client() as client:
        created = client.post(
            "/api/providers",
            json={
                "id": "compat",
                "name": "Compat Gateway",
                "kind": "openai_compatible",
                "base_url": "https://gateway.example.test/v1",
                "api_key": raw_key_1,
                "extra_headers": raw_headers,
                "default_model": "model-a",
            },
        )
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["extra_headers"] == {
            "Authorization": "••••1001",
            "API-Key": "••••1002",
            "X-Api-Key": "••••1003",
            "Token": "••••1004",
            "Secret": "••••1005",
            "Proxy-Authorization": "••••1006",
            "X-Tenant": "team-a",
        }
        for val in raw_headers.values():
            if val != "team-a":
                assert val not in created.text

        # Omitting api_key and extra_headers preserves both
        p1 = client.patch("/api/providers/compat", json={"name": "Compat Gateway v2"})
        assert p1.status_code == 200, p1.text
        assert p1.json()["has_key"] is True
        assert p1.json()["api_key_masked"] == "••••1111"
        assert raw_key_1 not in p1.text

        # Passing null api_key preserves existing key
        p2 = client.patch("/api/providers/compat", json={"api_key": None})
        assert p2.status_code == 200, p2.text
        rec = get_provider_record(db_path, "compat")
        assert rec is not None
        assert rec.api_key == raw_key_1
        assert rec.extra_headers == raw_headers

        # Echoing masked sensitive headers preserves stored secrets; "" clears a sensitive header
        p3 = client.patch(
            "/api/providers/compat",
            json={
                "api_key": f"  {raw_key_2}  ",
                "extra_headers": {
                    "authorization": "••••1001",
                    "API-Key": "",
                    "X-Api-Key": "••••1003",
                    "Token": "••••1004",
                    "Secret": "••••1005",
                    "Proxy-Authorization": "••••1006",
                    "X-Tenant": "team-b",
                },
            },
        )
        assert p3.status_code == 200, p3.text
        assert raw_key_2 not in p3.text
        assert p3.json()["api_key_masked"] == "••••2222"
        rec = get_provider_record(db_path, "compat")
        assert rec is not None
        assert rec.api_key == raw_key_2
        assert rec.extra_headers == {
            "authorization": "Bearer secret-auth-1001",
            "X-Api-Key": "secret-xapi-1003",
            "Token": "secret-tok-1004",
            "Secret": "secret-sec-1005",
            "Proxy-Authorization": "Basic secret-proxy-1006",
            "X-Tenant": "team-b",
        }

        # Clearing api_key with "" clears it for keyless openai_compatible
        p4 = client.patch(
            "/api/providers/compat",
            json={"api_key": "", "default_model": None},
        )
        assert p4.status_code == 200, p4.text
        assert p4.json()["has_key"] is False
        assert p4.json()["api_key_masked"] is None
        assert p4.json()["default_model"] is None

        # Explicit null on non-nullable fields rejected via Pydantic validation
        for bad_patch in (
            {"name": None},
            {"kind": None},
            {"extra_headers": None},
            {"is_enabled": None},
        ):
            r = client.patch("/api/providers/compat", json=bad_patch)
            assert r.status_code == 422, f"{bad_patch}: {r.status_code} {r.text}"

        # Missing provider returns 404 structured error
        miss = client.patch("/api/providers/does-not-exist", json={"name": "Nope"})
        assert miss.status_code == 404
        assert miss.json()["error"]["code"] == "PROVIDER_NOT_FOUND"
        assert miss.json()["detail"] == miss.json()["error"]["message"]


def test_provider_validation_errors_and_keyless_ollama(
    temp_db_paths: dict[str, Path],
) -> None:
    with _make_client() as client:
        # Keyless enabled openai_compatible (Ollama) is allowed
        ollama = client.post(
            "/api/providers",
            json={
                "id": "ollama",
                "name": "Local Ollama",
                "kind": "openai_compatible",
                "base_url": "http://localhost:11434/v1",
                "is_enabled": True,
            },
        )
        assert ollama.status_code == 201, ollama.text
        assert ollama.json()["has_key"] is False

        # Duplicate id -> 409 PROVIDER_DUPLICATE
        dup = client.post(
            "/api/providers",
            json={
                "id": "ollama",
                "name": "Duplicate Ollama",
                "kind": "openai_compatible",
                "base_url": "http://localhost:11434/v1",
            },
        )
        assert dup.status_code == 409
        dbody = dup.json()
        assert dbody["detail"] == dbody["error"]["message"]
        assert dbody["error"]["code"] == "PROVIDER_DUPLICATE"

        # Missing base_url for compatible kinds -> 400 PROVIDER_VALIDATION_ERROR
        for kind in ("openai_compatible", "anthropic_compatible"):
            r = client.post(
                "/api/providers",
                json={
                    "name": f"Missing URL {kind}",
                    "kind": kind,
                    "api_key": "sk-test-1234",
                },
            )
            assert r.status_code == 400, r.text
            assert r.json()["error"]["code"] == "PROVIDER_VALIDATION_ERROR"
            assert r.json()["error"]["field"] == "base_url"

        # Invalid URL schemes rejected
        for bad_url in ("ftp://example.test/v1", "javascript:alert(1)", "not-a-url", "http://"):
            r = client.post(
                "/api/providers",
                json={
                    "name": "Bad URL",
                    "kind": "openai_compatible",
                    "base_url": bad_url,
                },
            )
            assert r.status_code == 400, f"{bad_url}: {r.status_code} {r.text}"
            assert r.json()["error"]["code"] == "PROVIDER_VALIDATION_ERROR"

        # Missing key when enabled fails for google/openai/anthropic/anthropic_compatible
        for kind in ("google", "openai", "anthropic", "anthropic_compatible"):
            payload = {"id": f"no-key-{kind}", "name": kind, "kind": kind, "is_enabled": True}
            if kind == "anthropic_compatible":
                payload["base_url"] = "https://ant.example.test"
            r = client.post("/api/providers", json=payload)
            assert r.status_code == 400, f"{kind}: {r.status_code} {r.text}"
            body = r.json()
            assert body["error"]["code"] == "MISSING_API_KEY"
            assert body["error"]["field"] == "api_key"
            assert body["detail"] == body["error"]["message"]

            # Saving disabled without a key IS allowed
            payload["is_enabled"] = False
            ok = client.post("/api/providers", json=payload)
            assert ok.status_code == 201, ok.text
            assert ok.json()["has_key"] is False

            # Enabling without adding a key fails with MISSING_API_KEY
            en = client.patch(f"/api/providers/no-key-{kind}", json={"is_enabled": True})
            assert en.status_code == 400
            assert en.json()["error"]["code"] == "MISSING_API_KEY"

        # Header CRLF and non-string rejection without leaking header value
        secret_crlf = "Bearer topsecret-9999\r\nX-Injected: evil"
        crlf = client.post(
            "/api/providers",
            json={
                "id": "bad-hdr-crlf",
                "name": "Bad Header",
                "kind": "openai_compatible",
                "base_url": "https://example.test/v1",
                "extra_headers": {"Authorization": secret_crlf},
            },
        )
        assert crlf.status_code == 400
        assert crlf.json()["error"]["code"] == "PROVIDER_VALIDATION_ERROR"
        assert "topsecret-9999" not in crlf.text

        non_str = client.post(
            "/api/providers",
            json={
                "id": "bad-hdr-type",
                "name": "Bad Header Type",
                "kind": "openai_compatible",
                "base_url": "https://example.test/v1",
                "extra_headers": {"X-Num": 42},
            },
        )
        assert non_str.status_code == 400
        assert non_str.json()["error"]["code"] == "PROVIDER_VALIDATION_ERROR"

        # Switching keyless enabled ollama to openai fails with MISSING_API_KEY
        sw = client.patch("/api/providers/ollama", json={"kind": "openai"})
        assert sw.status_code == 400
        assert sw.json()["error"]["code"] == "MISSING_API_KEY"

        # Clearing base_url on openai_compatible fails
        clr = client.patch("/api/providers/ollama", json={"base_url": None})
        assert clr.status_code == 400
        assert clr.json()["error"]["code"] == "PROVIDER_VALIDATION_ERROR"


def test_search_settings_crud_masking_and_validation(
    temp_db_paths: dict[str, Path],
) -> None:
    raw_search_key_1 = "tvly-secret-search-1111"
    raw_search_key_2 = "brv-secret-search-2222"

    with _make_client() as client:
        # Unconfigured default payload
        initial = client.get("/api/settings/search")
        assert initial.status_code == 200, initial.text
        ibody = initial.json()
        assert ibody["provider"] == "tavily"
        assert ibody["base_url"] is None
        assert ibody["has_key"] is False
        assert ibody["api_key_masked"] is None
        assert ibody["is_enabled"] is True
        assert ibody["fallback_enabled"] is False
        assert ibody["updated_at"]

        # PUT creates singleton row and masks key
        put1 = client.put(
            "/api/settings/search",
            json={
                "provider": "tavily",
                "api_key": raw_search_key_1,
                "base_url": "https://api.tavily.com",
                "is_enabled": True,
            },
        )
        assert put1.status_code == 200, put1.text
        assert raw_search_key_1 not in put1.text
        assert put1.json()["has_key"] is True
        assert put1.json()["api_key_masked"] == "••••1111"

        # GET returns masked key
        got = client.get("/api/settings/search")
        assert got.status_code == 200
        assert raw_search_key_1 not in got.text
        assert got.json()["api_key_masked"] == "••••1111"

        # PUT with omitted or null api_key preserves existing key
        put2 = client.put(
            "/api/settings/search",
            json={"provider": "brave", "api_key": None, "fallback_enabled": True},
        )
        assert put2.status_code == 200, put2.text
        assert put2.json()["provider"] == "brave"
        assert put2.json()["has_key"] is True
        assert put2.json()["api_key_masked"] == "••••1111"
        assert put2.json()["fallback_enabled"] is True

        # Omitting fallback_enabled preserves existing setting
        put2b = client.put("/api/settings/search", json={"provider": "brave"})
        assert put2b.status_code == 200
        assert put2b.json()["fallback_enabled"] is True

        # PUT replaces key (trimmed)
        put3 = client.put("/api/settings/search", json={"api_key": f"  {raw_search_key_2}  "})
        assert put3.status_code == 200
        assert raw_search_key_2 not in put3.text
        assert put3.json()["api_key_masked"] == "••••2222"

        # PUT with "" clears key
        put4 = client.put("/api/settings/search", json={"api_key": ""})
        assert put4.status_code == 200
        assert put4.json()["has_key"] is False
        assert put4.json()["api_key_masked"] is None

        # Restore key then DELETE clears key and returns masked SearchSettingsOut
        client.put("/api/settings/search", json={"api_key": raw_search_key_1})
        deleted = client.delete("/api/settings/search")
        assert deleted.status_code == 200
        assert raw_search_key_1 not in deleted.text
        assert deleted.json()["provider"] == "brave"
        assert deleted.json()["has_key"] is False
        assert deleted.json()["api_key_masked"] is None

        # Invalid provider & base_url return structured SEARCH_VALIDATION_ERROR
        bad_provider = client.put("/api/settings/search", json={"provider": "duckduckgo"})
        assert bad_provider.status_code == 400
        assert bad_provider.json()["error"]["code"] == "SEARCH_VALIDATION_ERROR"
        assert bad_provider.json()["error"]["field"] == "provider"

        bad_url = client.put("/api/settings/search", json={"base_url": "ftp://bad.test"})
        assert bad_url.status_code == 400
        assert bad_url.json()["error"]["code"] == "SEARCH_VALIDATION_ERROR"
        assert bad_url.json()["error"]["field"] == "base_url"

        # Explicit null on non-nullable fields rejected via Pydantic validation
        for bad in ({"provider": None}, {"is_enabled": None}, {"fallback_enabled": None}):
            r = client.put("/api/settings/search", json=bad)
            assert r.status_code == 422


def test_first_run_env_seeding_and_no_resurrection_after_delete(
    temp_db_paths: dict[str, Path],
    monkeypatch,
) -> None:
    for var in (
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "OPENCODE_API_KEY",
        "OPENCODE_BASE_URL",
        "GROQ_API_KEY",
        "OPENROUTER_API_KEY",
        "TAVILY_API_KEY",
        "BRAVE_API_KEY",
        "SERPER_API_KEY",
        "EXA_API_KEY",
    ):
        monkeypatch.delenv(var, raising=False)

    env_file = temp_db_paths["tmp_path"] / ".env"
    env_file.write_text(
        "\n".join(
            [
                "GEMINI_API_KEY=gemini-seed-1001",
                "OPENAI_API_KEY=openai-seed-1002",
                "ANTHROPIC_API_KEY=anthropic-seed-1003",
                "OPENCODE_API_KEY=opencode-seed-1004",
                "GROQ_API_KEY=groq-seed-1005",
                "OPENROUTER_API_KEY=openrouter-seed-1006",
                "BRAVE_API_KEY=brave-seed-2002",
                "SERPER_API_KEY=serper-seed-2003",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("WORKBENCH_SEED_FROM_ENV", "1")
    monkeypatch.setenv("WORKBENCH_ENV_FILE", str(env_file))
    # Environ overlays .env file
    monkeypatch.setenv("OPENAI_API_KEY", "openai-env-override-9999")
    monkeypatch.setenv("OPENCODE_BASE_URL", "https://custom-opencode.example.test/v1")

    with _make_client() as client:
        resp = client.get("/api/providers")
        assert resp.status_code == 200
        by_id = {item["id"]: item for item in resp.json()}
        assert set(by_id.keys()) == {
            "google",
            "openai",
            "anthropic",
            "opencode-zen",
            "groq",
            "openrouter",
        }
        assert by_id["google"]["api_key_masked"] == "••••1001"
        assert by_id["openai"]["api_key_masked"] == "••••9999"
        assert by_id["anthropic"]["api_key_masked"] == "••••1003"
        assert by_id["opencode-zen"]["base_url"] == "https://custom-opencode.example.test/v1"
        assert by_id["groq"]["base_url"] == "https://api.groq.com/openai/v1"
        assert by_id["openrouter"]["base_url"] == "https://openrouter.ai/api/v1"
        assert "openai-seed-1002" not in resp.text
        assert "openai-env-override-9999" not in resp.text

        # Search picks first present (BRAVE before SERPER)
        search = client.get("/api/settings/search")
        assert search.status_code == 200
        assert search.json()["provider"] == "brave"
        assert search.json()["api_key_masked"] == "••••2002"
        assert "brave-seed-2002" not in search.text

        # Delete a seeded provider and clear search key
        assert client.delete("/api/providers/groq").status_code == 204
        assert client.delete("/api/settings/search").status_code == 200

    # Restart app with same DB and .env — deleted provider and cleared key must NOT resurrect
    with _make_client() as client2:
        ids_after = {item["id"] for item in client2.get("/api/providers").json()}
        assert "groq" not in ids_after
        assert "openai" in ids_after
        search_after = client2.get("/api/settings/search").json()
        assert search_after["has_key"] is False


def test_search_settings_test_endpoint_all_providers_and_errors(temp_db_paths) -> None:
    import json
    import httpx
    from app.main import create_app

    seen: list[tuple[str, str, dict[str, str], str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(
            (
                request.method,
                str(request.url),
                {k.lower(): v for k, v in request.headers.items()},
                request.content.decode("utf-8") if request.content else "",
            )
        )
        host = request.url.host
        if host == "api.tavily.com":
            return httpx.Response(200, json={"results": [{"url": "https://example.com"}]})
        if host == "api.search.brave.com":
            return httpx.Response(200, json={"web": {"results": [{"url": "https://example.com"}]}})
        if host == "google.serper.dev":
            return httpx.Response(200, json={"organic": [{"link": "https://example.com"}]})
        if host == "api.exa.ai":
            return httpx.Response(200, json={"results": [{"id": "1"}, {"id": "2"}]})
        if host == "bad-key.example.test":
            body_text = request.headers.get("authorization", "")
            return httpx.Response(401, json={"error": f"Invalid token {body_text}"})
        if host == "rate-limit.example.test":
            return httpx.Response(429, json={"error": "Too many requests"})
        raise httpx.ConnectError("refused")

    app = create_app()
    app.state.http_transport = httpx.MockTransport(handler)
    with TestClient(app) as client:
        # Missing key when unconfigured
        missing = client.post("/api/settings/search/test")
        assert missing.status_code == 400
        assert missing.json()["ok"] is False
        assert missing.json()["error"]["code"] == "MISSING_API_KEY"

        # Invalid provider
        bad_provider = client.post(
            "/api/settings/search/test",
            json={"provider": "unknown", "api_key": "k-12345678"},
        )
        assert bad_provider.status_code == 400
        assert bad_provider.json()["error"]["code"] == "SEARCH_VALIDATION_ERROR"

        # Saved tavily key tested without passing api_key in body
        client.put(
            "/api/settings/search",
            json={"provider": "tavily", "api_key": "tvly-secret-9999"},
        )
        res_tavily = client.post("/api/settings/search/test")
        assert res_tavily.status_code == 200
        assert res_tavily.json()["ok"] is True
        assert res_tavily.json()["result_count"] == 1
        assert seen[-1][0] == "POST"
        assert seen[-1][1] == "https://api.tavily.com/search"
        assert seen[-1][2]["authorization"] == "Bearer tvly-secret-9999"
        assert json.loads(seen[-1][3])["max_results"] == 1

        # Draft probes for brave, serper, exa
        res_brave = client.post(
            "/api/settings/search/test",
            json={"provider": "brave", "api_key": "brave-draft-1111"},
        )
        assert res_brave.status_code == 200
        assert res_brave.json()["result_count"] == 1
        assert seen[-1][0] == "GET"
        assert seen[-1][1].startswith("https://api.search.brave.com/res/v1/web/search?")
        assert seen[-1][2]["x-subscription-token"] == "brave-draft-1111"

        res_serper = client.post(
            "/api/settings/search/test",
            json={"provider": "serper", "api_key": "serper-draft-2222"},
        )
        assert res_serper.status_code == 200
        assert res_serper.json()["result_count"] == 1
        assert seen[-1][2]["x-api-key"] == "serper-draft-2222"

        res_exa = client.post(
            "/api/settings/search/test",
            json={"provider": "exa", "api_key": "exa-draft-3333"},
        )
        assert res_exa.status_code == 200
        assert res_exa.json()["result_count"] == 2
        assert seen[-1][2]["x-api-key"] == "exa-draft-3333"

        # Error cases with redaction
        secret = "tvly-leak-check-7777"
        res_401 = client.post(
            "/api/settings/search/test",
            json={
                "provider": "tavily",
                "base_url": "https://bad-key.example.test",
                "api_key": secret,
            },
        )
        assert res_401.status_code == 401
        assert res_401.json()["ok"] is False
        assert res_401.json()["error"]["code"] == "INVALID_API_KEY"
        assert secret not in res_401.text

        res_429 = client.post(
            "/api/settings/search/test",
            json={
                "provider": "tavily",
                "base_url": "https://rate-limit.example.test",
                "api_key": secret,
            },
        )
        assert res_429.status_code == 429
        assert res_429.json()["error"]["code"] == "RATE_LIMITED"

        res_down = client.post(
            "/api/settings/search/test",
            json={
                "provider": "tavily",
                "base_url": "https://down.example.test",
                "api_key": secret,
            },
        )
        assert res_down.status_code == 502
        assert res_down.json()["error"]["code"] == "ENDPOINT_UNREACHABLE"
        assert secret not in res_down.text

        # Saved search key was never overwritten by draft tests
        assert client.get("/api/settings/search").json()["api_key_masked"] == "••••9999"


