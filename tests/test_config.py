"""Tests for configuration loading and validation."""

from __future__ import annotations

import os

import pytest

from shopify_catalog_mcp.config import (
    DEFAULT_API_VERSION,
    Settings,
    load_env,
    normalize_api_base_url,
    normalize_api_version,
    normalize_shop,
    normalize_transport,
)
from shopify_catalog_mcp.errors import ConfigError

SECRET = "shpat_this_is_a_secret_token_value_1234567890"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("my-store", "my-store"),
        ("my-store.myshopify.com", "my-store"),
        ("My-Store.MyShopify.com", "my-store"),
        ("https://my-store.myshopify.com", "my-store"),
        ("https://my-store.myshopify.com/admin", "my-store"),
        ("my-store/", "my-store"),
        ("https://my-store.myshopify.com/", "my-store"),
        ("a", "a"),
        ("a1-b2-c3", "a1-b2-c3"),
    ],
)
def test_normalize_shop_accepts_store_identifiers(raw: str, expected: str) -> None:
    assert normalize_shop(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "-leading",
        "trailing-",
        "has space",
        "has_underscore",
        "shop.example.com",
        "https://shop.example.com",
        "shop.myshopify.com.evil.example",
        "https://shop.myshopify.com.evil.example",
        "a" * 64,
        "shop\nother",
    ],
)
def test_normalize_shop_rejects_invalid_values(raw: str) -> None:
    with pytest.raises(ConfigError):
        normalize_shop(raw)


def test_normalize_api_version() -> None:
    assert normalize_api_version("") == DEFAULT_API_VERSION
    assert normalize_api_version("2026-10") == "2026-10"
    assert normalize_api_version(" 2025-01 ") == "2025-01"
    for bad in ("2026-1", "2026-13", "2026-11", "latest", "unstable", "2026-10-01"):
        with pytest.raises(ConfigError):
            normalize_api_version(bad)


def test_normalize_transport() -> None:
    assert normalize_transport("") == "stdio"
    assert normalize_transport("stdio") == "stdio"
    assert normalize_transport("HTTP") == "http"
    assert normalize_transport("streamable-http") == "http"
    assert normalize_transport("streamable_http") == "http"
    with pytest.raises(ConfigError):
        normalize_transport("sse")


def test_normalize_api_base_url_defaults_to_shop_domain() -> None:
    assert normalize_api_base_url("", "my-store") == "https://my-store.myshopify.com"
    assert normalize_api_base_url("  ", "my-store") == "https://my-store.myshopify.com"
    assert normalize_api_base_url("", "") == ""


def test_normalize_api_base_url_allows_https_and_loopback_http() -> None:
    assert normalize_api_base_url("https://proxy.example.com/", "my-store") == "https://proxy.example.com"
    assert normalize_api_base_url("https://proxy.example.com:8443", "my-store") == "https://proxy.example.com:8443"
    assert normalize_api_base_url("http://127.0.0.1:9000/", "my-store") == "http://127.0.0.1:9000"
    assert normalize_api_base_url("http://localhost:9000", "") == "http://localhost:9000"
    assert normalize_api_base_url("http://[::1]:9000", "") == "http://[::1]:9000"


@pytest.mark.parametrize(
    "raw",
    [
        "http://my-store.myshopify.com",
        "http://10.0.0.5:9000",
        "ftp://my-store.myshopify.com",
        "https://user:pass@my-store.myshopify.com",
        "https://my-store.myshopify.com/admin",
        "https://my-store.myshopify.com?x=1",
        "https://my-store.myshopify.com#frag",
        "https://",
        "my-store.myshopify.com",
        "https://my-store.myshopify.com:99999",
    ],
)
def test_normalize_api_base_url_rejects_unsafe_or_malformed_values(raw: str) -> None:
    with pytest.raises(ConfigError):
        normalize_api_base_url(raw, "my-store")


def test_settings_static_token_and_urls() -> None:
    settings = Settings.from_env(
        {
            "SHOPIFY_SHOP": "My-Store.myshopify.com",
            "SHOPIFY_ADMIN_ACCESS_TOKEN": SECRET,
            "SHOPIFY_API_VERSION": "2026-10",
        }
    )
    assert settings.shop == "my-store"
    assert settings.shop_domain == "my-store.myshopify.com"
    assert settings.auth_mode == "static_token"
    assert settings.graphql_url == "https://my-store.myshopify.com/admin/api/2026-10/graphql.json"
    assert settings.token_url == "https://my-store.myshopify.com/admin/oauth/access_token"
    assert settings.missing_config() == []
    assert settings.transport == "stdio"


def test_settings_client_credentials_and_static_precedence() -> None:
    env = {
        "SHOPIFY_SHOP": "my-store",
        "SHOPIFY_CLIENT_ID": "client-id",
        "SHOPIFY_CLIENT_SECRET": "client-secret",
    }
    settings = Settings.from_env(env)
    assert settings.auth_mode == "client_credentials"
    assert settings.missing_config() == []

    env["SHOPIFY_ADMIN_ACCESS_TOKEN"] = SECRET
    assert Settings.from_env(env).auth_mode == "static_token"


def test_settings_reports_incomplete_or_missing_credentials() -> None:
    assert Settings.from_env({}).missing_config() == [
        "SHOPIFY_SHOP is not set",
        "no Shopify API credentials found: set SHOPIFY_ADMIN_ACCESS_TOKEN, or set both "
        "SHOPIFY_CLIENT_ID and SHOPIFY_CLIENT_SECRET",
    ]
    incomplete = Settings.from_env({"SHOPIFY_SHOP": "my-store", "SHOPIFY_CLIENT_ID": "only-id"})
    assert incomplete.missing_config() == [
        "client credentials are incomplete: set both SHOPIFY_CLIENT_ID and SHOPIFY_CLIENT_SECRET"
    ]
    settings = Settings.from_env({"SHOPIFY_SHOP": "my-store", "SHOPIFY_CLIENT_ID": "only-id"})
    with pytest.raises(ConfigError, match="doctor"):
        settings.require_credentials()


def test_settings_repr_never_contains_secrets() -> None:
    secret = "shpat_super_secret_static_token"
    client_secret = "shpss_super_secret_client_secret"
    http_token = "bearer-super-secret-token-that-is-long-enough"
    settings = Settings.from_env(
        {
            "SHOPIFY_SHOP": "my-store",
            "SHOPIFY_ADMIN_ACCESS_TOKEN": secret,
            "SHOPIFY_CLIENT_ID": "client-id",
            "SHOPIFY_CLIENT_SECRET": client_secret,
            "SHOPIFY_MCP_TRANSPORT": "http",
            "SHOPIFY_MCP_HTTP_TOKEN": http_token,
        }
    )
    rendered = repr(settings)
    for value in (secret, client_secret, http_token):
        assert value not in rendered
    assert "client-id" not in rendered


def test_settings_control_characters_in_secrets_rejected() -> None:
    with pytest.raises(ConfigError, match="control characters"):
        Settings.from_env({"SHOPIFY_ADMIN_ACCESS_TOKEN": "abc\ndef"})


def test_http_transport_requires_long_bearer_token() -> None:
    base = {
        "SHOPIFY_SHOP": "my-store",
        "SHOPIFY_ADMIN_ACCESS_TOKEN": SECRET,
        "SHOPIFY_MCP_TRANSPORT": "http",
    }
    with pytest.raises(ConfigError, match="SHOPIFY_MCP_HTTP_TOKEN"):
        Settings.from_env(base)
    with pytest.raises(ConfigError, match="SHOPIFY_MCP_HTTP_TOKEN"):
        Settings.from_env({**base, "SHOPIFY_MCP_HTTP_TOKEN": "too-short"})
    token = "x" * 32
    settings = Settings.from_env({**base, "SHOPIFY_MCP_HTTP_TOKEN": token})
    assert settings.transport == "http"
    assert settings.http_token == token
    assert settings.http_host == "127.0.0.1"
    assert settings.http_port == 8765


def test_stdio_transport_ignores_short_http_token() -> None:
    settings = Settings.from_env({"SHOPIFY_MCP_HTTP_TOKEN": "short"})
    assert settings.transport == "stdio"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("SHOPIFY_MCP_HTTP_PORT", "0"),
        ("SHOPIFY_MCP_HTTP_PORT", "65536"),
        ("SHOPIFY_MCP_HTTP_PORT", "abc"),
        ("SHOPIFY_MAX_RETRIES", "-1"),
        ("SHOPIFY_MAX_RETRIES", "7"),
        ("SHOPIFY_MAX_RETRIES", "1.5"),
        ("SHOPIFY_TIMEOUT_SECONDS", "0.2"),
        ("SHOPIFY_TIMEOUT_SECONDS", "121"),
        ("SHOPIFY_TIMEOUT_SECONDS", "nan"),
        ("SHOPIFY_RETRY_BACKOFF_SECONDS", "-1"),
        ("SHOPIFY_RETRY_BACKOFF_SECONDS", "inf"),
        ("SHOPIFY_MCP_LOG_LEVEL", "verbose"),
        ("SHOPIFY_MCP_HTTP_HOST", "bad\nhost"),
    ],
)
def test_settings_reject_out_of_range_values(name: str, value: str) -> None:
    with pytest.raises(ConfigError):
        Settings.from_env({name: value, "SHOPIFY_API_BASE_URL": "https://my-store.myshopify.com"})


def test_settings_numeric_overrides_and_log_level() -> None:
    settings = Settings.from_env(
        {
            "SHOPIFY_MCP_HTTP_PORT": "9001",
            "SHOPIFY_MAX_RETRIES": "0",
            "SHOPIFY_TIMEOUT_SECONDS": "12.5",
            "SHOPIFY_RETRY_BACKOFF_SECONDS": "0",
            "SHOPIFY_MCP_LOG_LEVEL": "debug",
            "SHOPIFY_MCP_HTTP_HOST": "localhost",
        }
    )
    assert settings.http_port == 9001
    assert settings.max_retries == 0
    assert settings.request_timeout == 12.5
    assert settings.retry_backoff == 0.0
    assert settings.log_level == "DEBUG"
    assert settings.http_host == "localhost"


def test_load_env_explicit_file_does_not_override_exported_vars(
    tmp_path: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pathlib import Path

    assert isinstance(tmp_path, Path)
    env_file = tmp_path / "custom.env"
    env_file.write_text("SHOPIFY_SHOP=from-file\nSHOPIFY_API_VERSION=2025-07\n", encoding="utf-8")
    monkeypatch.delenv("SHOPIFY_SHOP", raising=False)
    monkeypatch.delenv("SHOPIFY_API_VERSION", raising=False)
    monkeypatch.setenv("SHOPIFY_MCP_ENV_FILE", str(env_file))
    monkeypatch.setenv("SHOPIFY_API_VERSION", "2026-10")

    loaded = load_env()

    assert loaded == [env_file]
    assert os.environ["SHOPIFY_SHOP"] == "from-file"
    assert os.environ["SHOPIFY_API_VERSION"] == "2026-10"


def test_load_env_missing_explicit_file_errors(monkeypatch: pytest.MonkeyPatch, tmp_path: object) -> None:
    from pathlib import Path

    assert isinstance(tmp_path, Path)
    monkeypatch.setenv("SHOPIFY_MCP_ENV_FILE", str(tmp_path / "missing.env"))
    with pytest.raises(ConfigError, match="does not exist"):
        load_env()


def test_load_env_prefers_cwd_dotenv(monkeypatch: pytest.MonkeyPatch, tmp_path: object) -> None:
    from pathlib import Path

    assert isinstance(tmp_path, Path)
    monkeypatch.delenv("SHOPIFY_MCP_ENV_FILE", raising=False)
    monkeypatch.delenv("SHOPIFY_TEST_ONLY_VALUE", raising=False)
    (tmp_path / ".env").write_text("SHOPIFY_TEST_ONLY_VALUE=from-cwd\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    loaded = load_env()

    assert tmp_path / ".env" in loaded
    assert os.environ["SHOPIFY_TEST_ONLY_VALUE"] == "from-cwd"
    monkeypatch.delenv("SHOPIFY_TEST_ONLY_VALUE", raising=False)
