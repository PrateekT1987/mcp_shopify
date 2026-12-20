"""Tests for Shopify auth providers, HTTP/GraphQL retries, and the query allowlist."""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from shopify_catalog_mcp.auth import (
    ClientCredentialsTokenProvider,
    StaticTokenProvider,
    build_token_provider,
)
from shopify_catalog_mcp.client import (
    ShopifyClient,
    _format_graphql_errors,
    _parse_retry_after,
)
from shopify_catalog_mcp.config import Settings
from shopify_catalog_mcp.errors import (
    ConfigError,
    ShopifyAPIError,
    ShopifyAuthError,
    ShopifyRateLimitError,
)
from shopify_catalog_mcp.queries import QUERIES

STATIC_TOKEN = "shpat_test_static_token_abc123"
CLIENT_SECRET = "shpss_test_client_secret_xyz789"
CLIENT_ID = "test-client-id"
API_BASE = "https://my-store.myshopify.com"


def make_settings(**overrides: Any) -> Settings:
    env = {
        "SHOPIFY_SHOP": "my-store",
        "SHOPIFY_ADMIN_ACCESS_TOKEN": STATIC_TOKEN,
        "SHOPIFY_MAX_RETRIES": "2",
        "SHOPIFY_RETRY_BACKOFF_SECONDS": "0.5",
    }
    env.update({key: str(value) for key, value in overrides.items()})
    return Settings.from_env(env)


def make_http(handler: Any, settings: Settings | None = None) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        timeout=(settings.request_timeout if settings else 5.0),
        follow_redirects=False,
    )


def json_response(payload: Any, status: int = 200, headers: dict[str, str] | None = None) -> httpx.Response:
    return httpx.Response(status, json=payload, headers=headers)


# ---------------------------------------------------------------------------
# Token providers
# ---------------------------------------------------------------------------


async def test_client_credentials_exchange_form_cache_and_refresh() -> None:
    requests: list[httpx.Request] = []
    now = [1000.0]

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.url == httpx.URL(f"{API_BASE}/admin/oauth/access_token")
        assert request.headers["content-type"] == "application/x-www-form-urlencoded"
        form = parse_qs(request.content.decode("utf-8"))
        assert form == {
            "grant_type": ["client_credentials"],
            "client_id": [CLIENT_ID],
            "client_secret": [CLIENT_SECRET],
        }
        return json_response(
            {"access_token": f"token-{len(requests)}", "scope": "read_products,read_inventory", "expires_in": 86399}
        )

    http = make_http(handler)
    try:
        provider = ClientCredentialsTokenProvider(
            token_url=f"{API_BASE}/admin/oauth/access_token",
            client_id=CLIENT_ID,
            client_secret=CLIENT_SECRET,
            http_client=http,
            clock=lambda: now[0],
        )
        assert provider.can_refresh is True
        assert provider.scope is None
        assert await provider.get_token() == "token-1"
        assert provider.scope == "read_products,read_inventory"
        # Cached while comfortably before expiry.
        now[0] += 3600
        assert await provider.get_token() == "token-1"
        assert len(requests) == 1
        # Within the refresh margin (120s) it fetches a new token.
        now[0] += 86399 - 3600 - 30
        assert await provider.get_token() == "token-2"
        assert len(requests) == 2
        # Force refresh bypasses cache.
        assert await provider.get_token(force_refresh=True) == "token-3"
        assert len(requests) == 3
    finally:
        await http.aclose()


async def test_client_credentials_clamps_short_expiry_margin() -> None:
    calls = 0
    now = [50.0]

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return json_response({"access_token": f"short-{calls}", "expires_in": 10})

    http = make_http(handler)
    try:
        provider = ClientCredentialsTokenProvider(
            token_url=f"{API_BASE}/admin/oauth/access_token",
            client_id=CLIENT_ID,
            client_secret=CLIENT_SECRET,
            http_client=http,
            refresh_margin=120.0,
            clock=lambda: now[0],
        )
        assert await provider.get_token() == "short-1"
        # expires_in was clamped to 60 and margin to 20% (12s), so refresh at 98.
        assert provider._refresh_at == pytest.approx(50.0 + 60.0 - 12.0)
        now[0] = 97.0
        assert await provider.get_token() == "short-1"
        now[0] = 98.5
        assert await provider.get_token() == "short-2"
    finally:
        await http.aclose()


@pytest.mark.parametrize(
    ("status", "payload", "needle"),
    [
        (400, {"error": "shop_not_permitted", "error_description": "Shop is not permitted"}, "same Shopify organization"),
        (403, {"error": "app_not_installed", "error_description": "App not installed"}, "Install the app"),
        (401, {"error": "application_cannot_be_found"}, "SHOPIFY_CLIENT_ID"),
        (401, {"error": "invalid_client", "error_description": "Client authentication failed"}, "invalid_client"),
        (500, {"oops": "boom"}, "HTTP 500"),
        (200, {"unexpected": True}, "rejected"),
        (200, ["not", "a", "dict"], "rejected"),
    ],
)
async def test_client_credentials_exchange_errors_are_friendly_and_secret_free(
    status: int, payload: Any, needle: str
) -> None:
    http = make_http(lambda request: json_response(payload, status=status))
    try:
        provider = ClientCredentialsTokenProvider(
            token_url=f"{API_BASE}/admin/oauth/access_token",
            client_id=CLIENT_ID,
            client_secret=CLIENT_SECRET,
            http_client=http,
        )
        with pytest.raises(ShopifyAuthError) as excinfo:
            await provider.get_token()
        message = str(excinfo.value)
        assert needle in message
        assert CLIENT_SECRET not in message
        assert CLIENT_ID not in message or "SHOPIFY_CLIENT_ID" in message
        assert "invalid_client_hint" not in message
    finally:
        await http.aclose()


async def test_client_credentials_network_errors() -> None:
    def raise_connect(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    http = make_http(raise_connect)
    try:
        provider = ClientCredentialsTokenProvider(
            token_url=f"{API_BASE}/admin/oauth/access_token",
            client_id=CLIENT_ID,
            client_secret=CLIENT_SECRET,
            http_client=http,
        )
        with pytest.raises(ShopifyAuthError, match="Could not reach"):
            await provider.get_token()
    finally:
        await http.aclose()

    def raise_timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("too slow", request=request)

    http = make_http(raise_timeout)
    try:
        provider = ClientCredentialsTokenProvider(
            token_url=f"{API_BASE}/admin/oauth/access_token",
            client_id=CLIENT_ID,
            client_secret=CLIENT_SECRET,
            http_client=http,
        )
        with pytest.raises(ShopifyAuthError, match="Timed out"):
            await provider.get_token()
    finally:
        await http.aclose()


async def test_static_provider_and_selection() -> None:
    provider = StaticTokenProvider("abc")
    assert provider.can_refresh is False
    assert await provider.get_token() == "abc"
    assert await provider.get_token(force_refresh=True) == "abc"

    settings = make_settings()
    http = make_http(lambda request: json_response({}))
    try:
        built = build_token_provider(settings, http_client=http)
        assert isinstance(built, StaticTokenProvider)
        creds = make_settings(SHOPIFY_ADMIN_ACCESS_TOKEN="", SHOPIFY_CLIENT_ID=CLIENT_ID, SHOPIFY_CLIENT_SECRET=CLIENT_SECRET)
        assert isinstance(build_token_provider(creds, http_client=http), ClientCredentialsTokenProvider)
        with pytest.raises(ConfigError):
            build_token_provider(make_settings(SHOPIFY_ADMIN_ACCESS_TOKEN=""), http_client=http)
    finally:
        await http.aclose()


# ---------------------------------------------------------------------------
# Client: allowlist, request shape, retries, errors
# ---------------------------------------------------------------------------


def test_query_allowlist_contains_only_read_only_documents() -> None:
    assert set(QUERIES) == {
        "SearchProducts",
        "GetProduct",
        "GetProductByHandle",
        "FindInventoryBySku",
        "GetVariantInventory",
        "GetProductInventory",
        "ListLocations",
        "CheckShop",
        "CheckScopes",
        "CheckProducts",
        "CheckLocations",
    }
    for name, document in QUERIES.items():
        assert document.lstrip().startswith("fragment") or "query " in document, name
        assert "mutation" not in document.lower(), name
        lowered = document.lower()
        for forbidden in (
            "productcreate",
            "productupdate",
            "productdelete",
            "inventoryadjustquantities",
            "inventorysetquantities",
            "ordercreate",
            "orderupdate",
            "ordercancel",
        ):
            assert forbidden not in lowered, (name, forbidden)


async def test_client_rejects_operations_outside_allowlist_without_sending() -> None:
    sent = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal sent
        sent += 1
        return json_response({"data": {}})

    settings = make_settings()
    client = ShopifyClient(settings, http_client=make_http(handler, settings), sleep=_no_sleep)
    with pytest.raises(ValueError, match="Unsupported Shopify operation"):
        await client.query("ProductUpdate", {"input": {}})
    with pytest.raises(ValueError, match="Unsupported Shopify operation"):
        await client.query("mutation { productDelete(input: {id: \"x\"}) { deletedProductId } }")
    assert sent == 0


async def test_client_requires_credentials_before_sending() -> None:
    sent = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal sent
        sent += 1
        return json_response({"data": {}})

    settings = make_settings(SHOPIFY_ADMIN_ACCESS_TOKEN="", SHOPIFY_SHOP="")
    client = ShopifyClient(settings, http_client=make_http(handler, settings), sleep=_no_sleep)
    with pytest.raises(ConfigError, match="not configured"):
        await client.query("CheckShop")
    assert sent == 0


async def test_static_query_request_shape_and_operation_name() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return json_response({"data": {"shop": {"name": "Test Store"}}})

    settings = make_settings(SHOPIFY_API_VERSION="2026-07")
    client = ShopifyClient(settings, http_client=make_http(handler, settings), sleep=_no_sleep)
    data = await client.query("CheckShop")
    assert data == {"shop": {"name": "Test Store"}}
    assert len(captured) == 1
    request = captured[0]
    assert str(request.url) == f"{API_BASE}/admin/api/2026-07/graphql.json"
    assert request.method == "POST"
    assert request.headers["X-Shopify-Access-Token"] == STATIC_TOKEN
    assert request.headers["Content-Type"] == "application/json"
    body = json.loads(request.content)
    assert body == {"query": QUERIES["CheckShop"], "variables": {}, "operationName": "CheckShop"}


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, None),
        ("", None),
        ("3", 3.0),
        (" 1.5 ", 1.5),
        ("-2", 0.0),
        ("garbage", None),
    ],
)
def test_parse_retry_after_seconds(raw: str | None, expected: float | None) -> None:
    assert _parse_retry_after(raw) == expected


def test_parse_retry_after_http_date_in_past_or_future() -> None:
    assert _parse_retry_after("Wed, 21 Oct 2015 07:28:00 GMT") == 0.0
    assert _parse_retry_after("Sun, 20 Dec 2099 00:00:00 GMT") is not None
    assert _parse_retry_after("Sun, 20 Dec 2099 00:00:00 GMT") > 0


def test_format_graphql_errors_summarizes_codes() -> None:
    summary, codes = _format_graphql_errors(
        [{"message": "Too many requests", "extensions": {"code": "THROTTLED"}}, {"message": "second"}]
    )
    assert summary == "Too many requests (THROTTLED); second"
    assert codes == ["THROTTLED"]
    summary, codes = _format_graphql_errors({"message": "Bad"})
    assert summary == "Bad"
    assert codes == []
    summary, codes = _format_graphql_errors(None)
    assert summary == "Unknown Shopify GraphQL error"
    assert codes == []


async def test_retries_429_with_retry_after_then_succeeds() -> None:
    sleeps: list[float] = []
    responses = [
        json_response({"errors": "throttled"}, status=429, headers={"Retry-After": "1"}),
        json_response({"errors": "throttled"}, status=429, headers={"Retry-After": "0.25"}),
        json_response({"data": {"shop": {"name": "ok"}}}),
    ]
    client = ShopifyClient(
        make_settings(SHOPIFY_MAX_RETRIES=2),
        http_client=make_http(lambda request: responses.pop(0)),
        sleep=_recording_sleep(sleeps),
        rng=lambda: 0.0,
    )
    assert await client.query("CheckShop") == {"shop": {"name": "ok"}}
    assert sleeps == [1.0, 0.25]


async def test_retries_5xx_with_exponential_backoff_then_succeeds() -> None:
    sleeps: list[float] = []
    responses = [
        httpx.Response(503, text="unavailable"),
        httpx.Response(500, text="oops"),
        json_response({"data": {"shop": {"name": "ok"}}}),
    ]
    client = ShopifyClient(
        make_settings(SHOPIFY_MAX_RETRIES=2),
        http_client=make_http(lambda request: responses.pop(0)),
        sleep=_recording_sleep(sleeps),
        rng=lambda: 0.0,
    )
    assert await client.query("CheckShop") == {"shop": {"name": "ok"}}
    assert sleeps == [0.5, 1.0]


async def test_retry_after_is_capped_at_maximum() -> None:
    sleeps: list[float] = []
    responses = [
        httpx.Response(429, headers={"Retry-After": "3600"}),
        json_response({"data": {"ok": True}}),
    ]
    client = ShopifyClient(
        make_settings(SHOPIFY_MAX_RETRIES=1),
        http_client=make_http(lambda request: responses.pop(0)),
        sleep=_recording_sleep(sleeps),
        rng=lambda: 0.0,
    )
    assert await client.query("CheckShop") == {"ok": True}
    assert sleeps == [8.0]


async def test_exhausted_429_raises_rate_limit_error() -> None:
    sleeps: list[float] = []
    client = ShopifyClient(
        make_settings(SHOPIFY_MAX_RETRIES=2),
        http_client=make_http(lambda request: httpx.Response(429, headers={"Retry-After": "1"})),
        sleep=_recording_sleep(sleeps),
        rng=lambda: 0.0,
    )
    with pytest.raises(ShopifyRateLimitError, match="rate limit"):
        await client.query("CheckShop")
    assert sleeps == [1.0, 1.0]


async def test_exhausted_5xx_raises_api_error() -> None:
    sleeps: list[float] = []
    client = ShopifyClient(
        make_settings(SHOPIFY_MAX_RETRIES=2),
        http_client=make_http(lambda request: httpx.Response(503, text="down")),
        sleep=_recording_sleep(sleeps),
        rng=lambda: 0.0,
    )
    with pytest.raises(ShopifyAPIError, match="temporarily unavailable"):
        await client.query("CheckShop")
    assert sleeps == [0.5, 1.0]


async def test_retries_timeout_then_succeeds() -> None:
    sleeps: list[float] = []
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ReadTimeout("timed out", request=request)
        return json_response({"data": {"shop": {"name": "ok"}}})

    client = ShopifyClient(
        make_settings(SHOPIFY_MAX_RETRIES=1),
        http_client=make_http(handler),
        sleep=_recording_sleep(sleeps),
        rng=lambda: 0.0,
    )
    assert await client.query("CheckShop") == {"shop": {"name": "ok"}}
    assert sleeps == [0.5]


async def test_network_error_exhaustion_and_timeout_exhaustion() -> None:
    sleeps: list[float] = []
    calls = 0

    def connect_error(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ConnectError("refused", request=request)

    client = ShopifyClient(
        make_settings(SHOPIFY_MAX_RETRIES=1),
        http_client=make_http(connect_error),
        sleep=_recording_sleep(sleeps),
        rng=lambda: 0.0,
    )
    with pytest.raises(ShopifyAPIError, match="Could not reach Shopify"):
        await client.query("CheckShop")
    assert calls == 2
    assert sleeps == [0.5]

    sleeps.clear()

    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    client = ShopifyClient(
        make_settings(SHOPIFY_MAX_RETRIES=1),
        http_client=make_http(timeout),
        sleep=_recording_sleep(sleeps),
        rng=lambda: 0.0,
    )
    with pytest.raises(ShopifyAPIError, match="did not respond in time"):
        await client.query("CheckShop")
    assert sleeps == [0.5]


async def test_static_401_and_403_are_auth_errors_without_leaking_token() -> None:
    for status, needle in ((401, "rejected the access token"), (403, "refused the request")):
        calls = 0

        def handler(request: httpx.Request, status: int = status) -> httpx.Response:
            nonlocal calls
            calls += 1
            return json_response({"errors": "denied"}, status=status)

        client = ShopifyClient(
            make_settings(),
            http_client=make_http(handler),
            sleep=_no_sleep,
        )
        with pytest.raises(ShopifyAuthError, match=needle) as excinfo:
            await client.query("CheckShop")
        assert calls == 1
        assert STATIC_TOKEN not in str(excinfo.value)


async def test_other_http_error_raises_api_error() -> None:
    client = ShopifyClient(
        make_settings(),
        http_client=make_http(lambda request: json_response({"error": "Not found"}, status=404)),
        sleep=_no_sleep,
    )
    with pytest.raises(ShopifyAPIError, match="HTTP 404"):
        await client.query("CheckShop")


async def test_client_credentials_flow_caches_token_and_refreshes_on_401() -> None:
    token_calls: list[str] = []
    graphql_tokens: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/admin/oauth/access_token":
            token = f"client-token-{len(token_calls) + 1}"
            token_calls.append(token)
            return json_response({"access_token": token, "scope": "read_products,read_inventory", "expires_in": 86399})
        assert request.url.path == "/admin/api/2026-10/graphql.json"
        supplied = request.headers["X-Shopify-Access-Token"]
        graphql_tokens.append(supplied)
        if supplied == "client-token-1":
            return httpx.Response(401, json={"errors": "Invalid API key or access token"})
        assert supplied == "client-token-2"
        return json_response({"data": {"shop": {"name": "ok"}}})

    settings = make_settings(
        SHOPIFY_ADMIN_ACCESS_TOKEN="",
        SHOPIFY_CLIENT_ID=CLIENT_ID,
        SHOPIFY_CLIENT_SECRET=CLIENT_SECRET,
    )
    client = ShopifyClient(settings, http_client=make_http(handler, settings), sleep=_no_sleep)
    assert await client.query("CheckShop") == {"shop": {"name": "ok"}}
    # Token is cached for the next query.
    assert await client.query("CheckShop") == {"shop": {"name": "ok"}}
    assert token_calls == ["client-token-1", "client-token-2"]
    assert graphql_tokens == ["client-token-1", "client-token-2", "client-token-2"]


async def test_client_credentials_401_twice_does_not_loop() -> None:
    token_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal token_calls
        if request.url.path == "/admin/oauth/access_token":
            token_calls += 1
            return json_response({"access_token": f"token-{token_calls}", "expires_in": 86399})
        return httpx.Response(401, json={"errors": "nope"})

    settings = make_settings(
        SHOPIFY_ADMIN_ACCESS_TOKEN="",
        SHOPIFY_CLIENT_ID=CLIENT_ID,
        SHOPIFY_CLIENT_SECRET=CLIENT_SECRET,
    )
    client = ShopifyClient(settings, http_client=make_http(handler, settings), sleep=_no_sleep)
    with pytest.raises(ShopifyAuthError):
        await client.query("CheckShop")
    assert token_calls == 2
    for secret in (CLIENT_SECRET, CLIENT_ID, "token-1", "token-2"):
        try:
            await client.query("CheckShop")
        except ShopifyAuthError as exc:
            assert secret not in str(exc)
            break


async def test_client_credentials_token_endpoint_failure_is_auth_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return json_response(
            {"error": "shop_not_permitted", "error_description": "Store is not in the same organization"},
            status=400,
        )

    settings = make_settings(
        SHOPIFY_ADMIN_ACCESS_TOKEN="",
        SHOPIFY_CLIENT_ID=CLIENT_ID,
        SHOPIFY_CLIENT_SECRET=CLIENT_SECRET,
    )
    client = ShopifyClient(settings, http_client=make_http(handler, settings), sleep=_no_sleep)
    with pytest.raises(ShopifyAuthError, match="same Shopify organization") as excinfo:
        await client.query("CheckShop")
    assert CLIENT_SECRET not in str(excinfo.value)


async def test_graphql_throttled_error_is_retried_then_succeeds() -> None:
    sleeps: list[float] = []
    responses = [
        json_response({"errors": [{"message": "Throttled", "extensions": {"code": "THROTTLED"}}]}),
        json_response({"data": {"shop": {"name": "ok"}}}),
    ]
    client = ShopifyClient(
        make_settings(SHOPIFY_MAX_RETRIES=1),
        http_client=make_http(lambda request: responses.pop(0)),
        sleep=_recording_sleep(sleeps),
        rng=lambda: 0.0,
    )
    assert await client.query("CheckShop") == {"shop": {"name": "ok"}}
    assert sleeps == [0.5]


async def test_graphql_throttled_error_exhaustion() -> None:
    sleeps: list[float] = []
    body = {"errors": [{"message": "Throttled", "extensions": {"code": "THROTTLED"}}]}
    client = ShopifyClient(
        make_settings(SHOPIFY_MAX_RETRIES=1),
        http_client=make_http(lambda request: json_response(body)),
        sleep=_recording_sleep(sleeps),
        rng=lambda: 0.0,
    )
    with pytest.raises(ShopifyRateLimitError):
        await client.query("CheckShop")
    assert sleeps == [0.5]


@pytest.mark.parametrize(
    "error",
    [
        {"message": "Access denied for products field.", "extensions": {"code": "ACCESS_DENIED"}},
        {"message": "Access denied for products field."},
        {"message": "This app is not approved to access the products object."},
        {"message": "Missing access scope: read_products"},
    ],
)
async def test_graphql_scope_and_access_errors_become_auth_errors(error: dict[str, Any]) -> None:
    client = ShopifyClient(
        make_settings(),
        http_client=make_http(lambda request: json_response({"errors": [error]})),
        sleep=_no_sleep,
    )
    with pytest.raises(ShopifyAuthError, match="read_products"):
        await client.query("CheckProducts")


async def test_graphql_generic_error_becomes_api_error() -> None:
    client = ShopifyClient(
        make_settings(),
        http_client=make_http(
            lambda request: json_response(
                {"errors": [{"message": "Product does not exist", "extensions": {"code": "BAD_USER_INPUT"}}]}
            )
        ),
        sleep=_no_sleep,
    )
    with pytest.raises(ShopifyAPIError, match="Product does not exist"):
        await client.query("GetProduct", {"id": "gid://shopify/Product/1"})


@pytest.mark.parametrize(
    ("response", "needle"),
    [
        (httpx.Response(200, text="<html>not json</html>"), "not valid JSON"),
        (httpx.Response(200, json=["unexpected"]), "unexpected response format"),
        (httpx.Response(200, json={"extensions": {}}), "no data"),
    ],
)
async def test_malformed_responses_raise_api_error(response: httpx.Response, needle: str) -> None:
    client = ShopifyClient(make_settings(), http_client=make_http(lambda request: response), sleep=_no_sleep)
    with pytest.raises(ShopifyAPIError, match=needle):
        await client.query("CheckShop")


async def test_http_client_is_closed_when_owned(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = make_settings()
    client = ShopifyClient(settings, sleep=_no_sleep)
    http = client._http
    await client.aclose()
    assert http.is_closed

    external = make_http(lambda request: json_response({"data": {}}), settings)
    client = ShopifyClient(settings, http_client=external, sleep=_no_sleep)
    await client.aclose()
    assert not external.is_closed
    await external.aclose()


def _no_sleep(seconds: float) -> Any:
    async def _finish() -> None:
        return None

    return _finish()


def _recording_sleep(record: list[float]) -> Any:
    def sleep(seconds: float) -> Any:
        record.append(seconds)

        async def _finish() -> None:
            return None

        return _finish()

    return sleep
