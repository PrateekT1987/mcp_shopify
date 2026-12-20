"""Shopify access-token providers.

Two credential styles are supported:

* ``SHOPIFY_ADMIN_ACCESS_TOKEN``: a static Admin API access token from a custom
  app (sent as-is in ``X-Shopify-Access-Token``).
* ``SHOPIFY_CLIENT_ID`` + ``SHOPIFY_CLIENT_SECRET``: the OAuth client
  credentials grant for apps installed on stores in the same Shopify
  organization. Tokens live for 24 hours and are cached/refreshed in memory.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import Any, Protocol

import httpx

from .config import Settings
from .errors import ConfigError, ShopifyAuthError


class TokenProvider(Protocol):
    can_refresh: bool

    async def get_token(self, *, force_refresh: bool = False) -> str: ...


class StaticTokenProvider:
    """Return a static Admin API access token."""

    can_refresh = False

    def __init__(self, token: str) -> None:
        self._token = token

    async def get_token(self, *, force_refresh: bool = False) -> str:
        return self._token


class ClientCredentialsTokenProvider:
    """Exchange client ID/secret for 24-hour Admin API tokens and cache them."""

    can_refresh = True

    def __init__(
        self,
        *,
        token_url: str,
        client_id: str,
        client_secret: str,
        http_client: httpx.AsyncClient,
        timeout: float = 20.0,
        refresh_margin: float = 120.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._token_url = token_url
        self._client_id = client_id
        self._client_secret = client_secret
        self._http = http_client
        self._timeout = timeout
        self._refresh_margin = refresh_margin
        self._clock = clock
        self._token: str | None = None
        self._refresh_at = 0.0
        self._scope: str | None = None
        self._lock = asyncio.Lock()

    @property
    def scope(self) -> str | None:
        return self._scope

    async def get_token(self, *, force_refresh: bool = False) -> str:
        async with self._lock:
            now = self._clock()
            if not force_refresh and self._token and now < self._refresh_at:
                return self._token
            await self._exchange(now)
            assert self._token is not None
            return self._token

    async def _exchange(self, now: float) -> None:
        form = {
            "grant_type": "client_credentials",
            "client_id": self._client_id,
            "client_secret": self._client_secret,
        }
        try:
            response = await self._http.post(
                self._token_url,
                data=form,
                headers={
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Accept": "application/json",
                },
                timeout=self._timeout,
            )
        except httpx.TimeoutException as exc:
            raise ShopifyAuthError(
                "Timed out while requesting a Shopify access token with the client credentials grant."
            ) from exc
        except httpx.HTTPError as exc:
            raise ShopifyAuthError(
                f"Could not reach the Shopify token endpoint ({type(exc).__name__})."
            ) from exc

        payload: Any = None
        try:
            payload = response.json()
        except ValueError:
            payload = None

        token = payload.get("access_token") if isinstance(payload, dict) else None
        if response.status_code >= 400 or not isinstance(token, str) or not token:
            detail = _oauth_error_detail(payload, response.status_code)
            raise ShopifyAuthError(f"Shopify rejected the client credentials token request: {detail}")

        try:
            expires_in = float(payload.get("expires_in", 86399))
        except (TypeError, ValueError):
            expires_in = 86399.0
        expires_in = max(60.0, min(expires_in, 86400.0))
        margin = min(self._refresh_margin, expires_in * 0.2)

        scope = payload.get("scope")
        self._token = token
        self._scope = scope if isinstance(scope, str) else None
        self._refresh_at = now + expires_in - margin


def _oauth_error_detail(payload: Any, status_code: int) -> str:
    """Build a short, secret-free description of a failed token request."""
    parts: list[str] = []
    if isinstance(payload, dict):
        for key in ("error", "error_description", "message"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                parts.append(" ".join(value.split())[:200])
    detail = " - ".join(dict.fromkeys(parts)) if parts else f"HTTP {status_code}"
    lowered = detail.lower()
    if "shop_not_permitted" in lowered:
        detail += (
            " (The client credentials grant only works when the app and the store belong "
            "to the same Shopify organization.)"
        )
    elif "app_not_installed" in lowered:
        detail += " (Install the app on this store from the Dev Dashboard, then check SHOPIFY_SHOP.)"
    elif "application_cannot_be_found" in lowered:
        detail += " (Check that SHOPIFY_CLIENT_ID is the app's Client ID from Dev Dashboard > Settings.)"
    return detail


def build_token_provider(settings: Settings, *, http_client: httpx.AsyncClient) -> TokenProvider:
    if settings.access_token:
        return StaticTokenProvider(settings.access_token)
    if settings.client_id and settings.client_secret:
        return ClientCredentialsTokenProvider(
            token_url=settings.token_url,
            client_id=settings.client_id,
            client_secret=settings.client_secret,
            http_client=http_client,
            timeout=settings.request_timeout,
        )
    raise ConfigError("Shopify API credentials are not configured.")
