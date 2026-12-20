"""Async Shopify Admin GraphQL client (read-only, with retries)."""

from __future__ import annotations

import asyncio
import random
import re
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from .auth import TokenProvider, build_token_provider
from .config import Settings
from .errors import ShopifyAPIError, ShopifyAuthError, ShopifyRateLimitError
from .queries import QUERIES

USER_AGENT = "shopify-catalog-mcp/0.1.0"
MAX_RETRY_SLEEP_SECONDS = 8.0
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _shorten(text: str, limit: int = 300) -> str:
    cleaned = _CONTROL_RE.sub(" ", " ".join(str(text).split()))
    return cleaned if len(cleaned) <= limit else cleaned[: limit - 1] + "…"


def _format_graphql_errors(errors: Any) -> tuple[str, list[str]]:
    """Return (human-readable summary, list of extension codes)."""
    codes: list[str] = []
    messages: list[str] = []
    items = errors if isinstance(errors, list) else [errors]
    for item in items[:5]:
        if isinstance(item, dict):
            message = item.get("message")
            extensions = item.get("extensions")
            code = extensions.get("code") if isinstance(extensions, dict) else None
            if isinstance(code, str) and code:
                codes.append(code)
            text = str(message) if message else "Unknown Shopify GraphQL error"
            if isinstance(code, str) and code:
                text = f"{text} ({code})"
            messages.append(_shorten(text))
        elif item is not None:
            messages.append(_shorten(str(item)))
    return "; ".join(messages[:3]) or "Unknown Shopify GraphQL error", codes


def _parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    raw = value.strip()
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())


def _response_detail(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        payload = None
    if isinstance(payload, dict):
        errors = payload.get("errors")
        if errors:
            summary, _ = _format_graphql_errors(errors)
            return summary
        for key in ("error_description", "error", "message"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                return _shorten(value)
    text = response.text if response.text else ""
    return _shorten(text, 200) if text else f"HTTP {response.status_code}"


class ShopifyClient:
    """Minimal read-only Shopify Admin GraphQL client.

    Only operation names present in :data:`shopify_catalog_mcp.queries.QUERIES`
    can be executed. Failed requests are retried for network errors, HTTP
    429/5xx responses, and Shopify ``THROTTLED`` GraphQL errors.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        http_client: httpx.AsyncClient | None = None,
        sleep: Callable[[float], Awaitable[Any]] | None = None,
        rng: Callable[[], float] | None = None,
    ) -> None:
        self._settings = settings
        self._owns_http = http_client is None
        self._http = http_client or httpx.AsyncClient(
            timeout=httpx.Timeout(settings.request_timeout, connect=min(5.0, settings.request_timeout)),
            follow_redirects=False,
            limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
            headers={"User-Agent": USER_AGENT},
        )
        self._sleep = sleep or asyncio.sleep
        self._rng = rng or random.random
        self._provider: TokenProvider | None = None
        self._provider_lock = asyncio.Lock()

    @property
    def settings(self) -> Settings:
        return self._settings

    async def aclose(self) -> None:
        if self._owns_http:
            await self._http.aclose()

    async def _token_provider(self) -> TokenProvider:
        if self._provider is None:
            async with self._provider_lock:
                if self._provider is None:
                    self._provider = build_token_provider(self._settings, http_client=self._http)
        return self._provider

    def _retry_delay(self, response: httpx.Response | None, attempt: int) -> float:
        """Delay before retry number ``attempt`` (1-based)."""
        retry_after = _parse_retry_after(response.headers.get("Retry-After")) if response is not None else None
        if retry_after is not None:
            return min(retry_after, MAX_RETRY_SLEEP_SECONDS)
        base = self._settings.retry_backoff * (2 ** (attempt - 1))
        base = min(base, MAX_RETRY_SLEEP_SECONDS)
        jitter = self._rng() * 0.25 * base if base > 0 else 0.0
        return min(base + jitter, MAX_RETRY_SLEEP_SECONDS)

    async def query(self, operation_name: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        """Execute one allowlisted read-only operation and return its ``data``."""
        if operation_name not in QUERIES:
            raise ValueError(f"Unsupported Shopify operation: {operation_name!r}. Only read-only catalog queries are allowed.")

        # Raises ConfigError with actionable text when credentials are missing.
        if self._settings.missing_config():
            self._settings.require_credentials()
        provider = await self._token_provider()

        payload = {"query": QUERIES[operation_name], "variables": variables or {}, "operationName": operation_name}
        url = self._settings.graphql_url
        retries_left = self._settings.max_retries
        auth_retried = False
        force_refresh = False

        while True:
            token = await provider.get_token(force_refresh=force_refresh)
            force_refresh = False
            headers = {
                "Content-Type": "application/json",
                "Accept": "application/json",
                "X-Shopify-Access-Token": token,
                "User-Agent": USER_AGENT,
            }
            try:
                response = await self._http.post(url, json=payload, headers=headers, timeout=self._settings.request_timeout)
            except httpx.TimeoutException as exc:
                if retries_left > 0:
                    retries_left -= 1
                    await self._sleep(self._retry_delay(None, self._settings.max_retries - retries_left))
                    continue
                raise ShopifyAPIError("Shopify did not respond in time. Try again in a moment.") from exc
            except httpx.HTTPError as exc:
                if retries_left > 0:
                    retries_left -= 1
                    await self._sleep(self._retry_delay(None, self._settings.max_retries - retries_left))
                    continue
                raise ShopifyAPIError(
                    f"Could not reach Shopify ({type(exc).__name__}). Check network connectivity and SHOPIFY_SHOP."
                ) from exc

            if response.status_code == 401 and not auth_retried and getattr(provider, "can_refresh", False):
                # Client-credentials tokens last 24h and may have been revoked or
                # expired early; fetch a fresh one once and replay the request.
                auth_retried = True
                force_refresh = True
                continue

            if response.status_code == 429 or response.status_code >= 500:
                if retries_left > 0:
                    retries_left -= 1
                    await self._sleep(self._retry_delay(response, self._settings.max_retries - retries_left))
                    continue
                if response.status_code == 429:
                    raise ShopifyRateLimitError(
                        "Shopify rate limit was still active after retries. Wait a few seconds and try again."
                    )
                raise ShopifyAPIError(
                    f"Shopify is temporarily unavailable (HTTP {response.status_code}). "
                    "Try again shortly; if it persists, check the Shopify status page."
                )

            if response.status_code in (401, 403):
                if response.status_code == 401:
                    message = (
                        "Shopify rejected the access token (HTTP 401). Check that SHOPIFY_ADMIN_ACCESS_TOKEN is a "
                        "current Admin API access token for this store, or switch to client credentials."
                    )
                else:
                    message = (
                        "Shopify refused the request (HTTP 403). Make sure the app is installed and has the "
                        "read_products and read_inventory scopes granted."
                    )
                raise ShopifyAuthError(f"{message} Details: {_response_detail(response)}")

            if response.status_code >= 400:
                raise ShopifyAPIError(
                    f"Shopify returned HTTP {response.status_code}: {_response_detail(response)}"
                )

            try:
                body = response.json()
            except ValueError as exc:
                raise ShopifyAPIError("Shopify returned a response that was not valid JSON.") from exc
            if not isinstance(body, dict):
                raise ShopifyAPIError("Shopify returned an unexpected response format.")

            errors = body.get("errors")
            if errors:
                summary, codes = _format_graphql_errors(errors)
                throttled = "THROTTLED" in codes
                if throttled and retries_left > 0:
                    retries_left -= 1
                    await self._sleep(self._retry_delay(response, self._settings.max_retries - retries_left))
                    continue
                lowered = summary.lower()
                if any(code in {"ACCESS_DENIED", "UNAUTHORIZED", "FORBIDDEN"} for code in codes) or (
                    "access denied" in lowered or "access scope" in lowered or "not approved" in lowered
                ):
                    raise ShopifyAuthError(
                        f"Shopify denied access: {summary} Ensure the app is installed with the read_products and "
                        "read_inventory scopes, release/update the app version after changing scopes, and approve the "
                        "change on the store."
                    )
                if throttled:
                    raise ShopifyRateLimitError(
                        "Shopify rate limit was still active after retries. Wait a few seconds and try again."
                    )
                raise ShopifyAPIError(f"Shopify GraphQL error: {summary}")

            data = body.get("data")
            if not isinstance(data, dict):
                raise ShopifyAPIError("Shopify returned no data for the request.")
            return data
