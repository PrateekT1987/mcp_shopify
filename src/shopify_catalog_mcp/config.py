"""Configuration loading for the Shopify catalog MCP server.

All secrets come from environment variables (optionally populated from a local
``.env`` file that is never committed). Nothing in this module ever logs a
secret value.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv

from .errors import ConfigError

DEFAULT_API_VERSION = "2026-10"
DEFAULT_HTTP_PORT = 8765
DEFAULT_SHOPIFY_TIMEOUT = 20.0
DEFAULT_MAX_RETRIES = 3
DEFAULT_RETRY_BACKOFF = 0.5
MIN_HTTP_TOKEN_LENGTH = 32

_API_VERSION_RE = re.compile(r"^\d{4}-(01|04|07|10)$")
_SHOP_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_TRANSPORT_ALIASES = {"stdio": "stdio", "http": "http", "streamable-http": "http", "streamable_http": "http"}
_LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}
_SECRET_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def normalize_shop(raw: str) -> str:
    """Return the bare ``myshopify.com`` subdomain for a store identifier."""
    value = (raw or "").strip().lower()
    if not value:
        raise ConfigError("SHOPIFY_SHOP is not set.")
    if "://" in value:
        parsed = urlsplit(value)
        value = parsed.hostname or ""
    else:
        value = value.split("/", 1)[0]
    if value.endswith(".myshopify.com"):
        value = value[: -len(".myshopify.com")]
    if not _SHOP_RE.fullmatch(value):
        raise ConfigError(
            "SHOPIFY_SHOP must be your store's myshopify.com subdomain, for example "
            "'my-store' or 'my-store.myshopify.com' (no paths or other domains)."
        )
    return value


def normalize_api_version(raw: str) -> str:
    value = (raw or "").strip()
    if not value:
        return DEFAULT_API_VERSION
    if not _API_VERSION_RE.fullmatch(value):
        raise ConfigError(
            "SHOPIFY_API_VERSION must be a stable quarterly version such as "
            f"'{DEFAULT_API_VERSION}' (format YYYY-MM where MM is 01, 04, 07 or 10)."
        )
    return value


def normalize_transport(raw: str) -> str:
    value = (raw or "stdio").strip().lower()
    if value not in _TRANSPORT_ALIASES:
        raise ConfigError("SHOPIFY_MCP_TRANSPORT must be 'stdio' (default) or 'http'.")
    return _TRANSPORT_ALIASES[value]


def normalize_api_base_url(raw: str, shop: str) -> str:
    """Validate an optional API origin override; HTTPS only except loopback."""
    value = (raw or "").strip()
    if not value:
        if not shop:
            return ""
        return f"https://{shop}.myshopify.com"
    if value.endswith("/"):
        value = value.rstrip("/")
    parsed = urlsplit(value)
    if parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path:
        raise ConfigError(
            "SHOPIFY_API_BASE_URL must be a bare origin such as https://my-store.myshopify.com "
            "(no path, query, or embedded credentials)."
        )
    try:
        parsed.port
    except ValueError as exc:
        raise ConfigError("SHOPIFY_API_BASE_URL contains an invalid port.") from exc
    host = parsed.hostname or ""
    if parsed.scheme == "https" and host:
        return f"https://{parsed.netloc}"
    if parsed.scheme == "http" and host in _LOOPBACK_HOSTS:
        return f"http://{parsed.netloc}"
    raise ConfigError(
        "SHOPIFY_API_BASE_URL must use https://. Plain http:// is accepted only for "
        "localhost/127.0.0.1/::1 so the local demo and tests can run without TLS."
    )


def _clean_secret(env: Mapping[str, str], name: str) -> str | None:
    raw = env.get(name)
    if raw is None:
        return None
    value = raw.strip()
    if not value:
        return None
    if _SECRET_CONTROL_RE.search(value):
        raise ConfigError(f"{name} contains invalid control characters.")
    return value


def _env_int(env: Mapping[str, str], name: str, default: int, *, minimum: int, maximum: int) -> int:
    raw = (env.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer between {minimum} and {maximum}.") from exc
    if not minimum <= value <= maximum:
        raise ConfigError(f"{name} must be between {minimum} and {maximum}.")
    return value


def _env_float(env: Mapping[str, str], name: str, default: float, *, minimum: float, maximum: float) -> float:
    raw = (env.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number between {minimum} and {maximum}.") from exc
    if value != value or not minimum <= value <= maximum:  # NaN or out of range
        raise ConfigError(f"{name} must be between {minimum} and {maximum}.")
    return value


@dataclass(frozen=True)
class Settings:
    """Runtime configuration. Secret fields are excluded from ``repr``."""

    shop: str = ""
    api_version: str = DEFAULT_API_VERSION
    access_token: str | None = field(default=None, repr=False)
    client_id: str | None = field(default=None, repr=False)
    client_secret: str | None = field(default=None, repr=False)
    api_base_url: str = ""
    transport: str = "stdio"
    http_host: str = "127.0.0.1"
    http_port: int = DEFAULT_HTTP_PORT
    http_token: str | None = field(default=None, repr=False)
    request_timeout: float = DEFAULT_SHOPIFY_TIMEOUT
    max_retries: int = DEFAULT_MAX_RETRIES
    retry_backoff: float = DEFAULT_RETRY_BACKOFF
    log_level: str = "WARNING"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Settings":
        source = os.environ if env is None else env

        raw_shop = (source.get("SHOPIFY_SHOP") or "").strip()
        shop = normalize_shop(raw_shop) if raw_shop else ""
        api_version = normalize_api_version(source.get("SHOPIFY_API_VERSION") or "")
        api_base_url = normalize_api_base_url(source.get("SHOPIFY_API_BASE_URL") or "", shop)

        access_token = _clean_secret(source, "SHOPIFY_ADMIN_ACCESS_TOKEN")
        client_id = _clean_secret(source, "SHOPIFY_CLIENT_ID")
        client_secret = _clean_secret(source, "SHOPIFY_CLIENT_SECRET")

        transport = normalize_transport(source.get("SHOPIFY_MCP_TRANSPORT") or "stdio")
        http_host = (source.get("SHOPIFY_MCP_HTTP_HOST") or "127.0.0.1").strip()
        if not http_host or _SECRET_CONTROL_RE.search(http_host):
            raise ConfigError("SHOPIFY_MCP_HTTP_HOST must be a hostname or IP address.")
        http_port = _env_int(source, "SHOPIFY_MCP_HTTP_PORT", DEFAULT_HTTP_PORT, minimum=1, maximum=65535)
        http_token = _clean_secret(source, "SHOPIFY_MCP_HTTP_TOKEN")

        if transport == "http":
            if not http_token or len(http_token) < MIN_HTTP_TOKEN_LENGTH:
                raise ConfigError(
                    "SHOPIFY_MCP_HTTP_TOKEN must be set to a random secret of at least "
                    f"{MIN_HTTP_TOKEN_LENGTH} characters when SHOPIFY_MCP_TRANSPORT=http "
                    "(for example: python -c 'import secrets; print(secrets.token_urlsafe(32))')."
                )

        log_level = (source.get("SHOPIFY_MCP_LOG_LEVEL") or "WARNING").strip().upper()
        if log_level not in _LOG_LEVELS:
            raise ConfigError(f"SHOPIFY_MCP_LOG_LEVEL must be one of {', '.join(sorted(_LOG_LEVELS))}.")

        request_timeout = _env_float(
            source, "SHOPIFY_TIMEOUT_SECONDS", DEFAULT_SHOPIFY_TIMEOUT, minimum=1.0, maximum=120.0
        )
        max_retries = _env_int(source, "SHOPIFY_MAX_RETRIES", DEFAULT_MAX_RETRIES, minimum=0, maximum=6)
        retry_backoff = _env_float(
            source, "SHOPIFY_RETRY_BACKOFF_SECONDS", DEFAULT_RETRY_BACKOFF, minimum=0.0, maximum=10.0
        )

        return cls(
            shop=shop,
            api_version=api_version,
            access_token=access_token,
            client_id=client_id,
            client_secret=client_secret,
            api_base_url=api_base_url,
            transport=transport,
            http_host=http_host,
            http_port=http_port,
            http_token=http_token,
            request_timeout=request_timeout,
            max_retries=max_retries,
            retry_backoff=retry_backoff,
            log_level=log_level,
        )

    @property
    def shop_domain(self) -> str:
        return f"{self.shop}.myshopify.com" if self.shop else ""

    @property
    def graphql_url(self) -> str:
        if not self.shop or not self.api_base_url:
            return ""
        return f"{self.api_base_url}/admin/api/{self.api_version}/graphql.json"

    @property
    def token_url(self) -> str:
        if not self.shop or not self.api_base_url:
            return ""
        return f"{self.api_base_url}/admin/oauth/access_token"

    @property
    def auth_mode(self) -> str | None:
        if self.access_token:
            return "static_token"
        if self.client_id and self.client_secret:
            return "client_credentials"
        return None

    def missing_config(self) -> list[str]:
        """Return human-readable problems that prevent Shopify API calls."""
        problems: list[str] = []
        if not self.shop:
            problems.append("SHOPIFY_SHOP is not set")
        if not self.access_token:
            if self.client_id and self.client_secret:
                pass
            elif self.client_id or self.client_secret:
                problems.append("client credentials are incomplete: set both SHOPIFY_CLIENT_ID and SHOPIFY_CLIENT_SECRET")
            else:
                problems.append(
                    "no Shopify API credentials found: set SHOPIFY_ADMIN_ACCESS_TOKEN, "
                    "or set both SHOPIFY_CLIENT_ID and SHOPIFY_CLIENT_SECRET"
                )
        return problems

    def require_credentials(self) -> None:
        problems = self.missing_config()
        if problems:
            raise ConfigError(
                "Shopify MCP is not configured: "
                + "; ".join(problems)
                + ". Copy .env.example to .env, fill it in, and run 'shopify-catalog-mcp doctor'."
            )


def load_env(env: Mapping[str, str] | None = None) -> list[Path]:
    """Load ``.env`` into ``os.environ`` without overriding existing variables.

    Search order: ``SHOPIFY_MCP_ENV_FILE`` if set, otherwise ``./.env`` and the
    project root ``.env``. Explicitly exported environment variables always win.
    """
    source = os.environ if env is None else env
    explicit = (source.get("SHOPIFY_MCP_ENV_FILE") or "").strip()
    loaded: list[Path] = []
    if explicit:
        path = Path(explicit).expanduser()
        if not path.is_file():
            raise ConfigError(f"SHOPIFY_MCP_ENV_FILE points to a file that does not exist: {path}")
        load_dotenv(path, override=False)
        loaded.append(path)
        return loaded

    seen: set[Path] = set()
    for candidate in (Path.cwd() / ".env", PROJECT_ROOT / ".env"):
        try:
            resolved = candidate.resolve()
        except OSError:
            resolved = candidate
        if resolved in seen:
            continue
        seen.add(resolved)
        if candidate.is_file():
            load_dotenv(candidate, override=False)
            loaded.append(candidate)
    return loaded
