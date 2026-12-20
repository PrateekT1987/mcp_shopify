"""MCP server exposing the read-only Shopify catalog tools."""

from __future__ import annotations

import hmac
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from . import __version__
from .errors import ShopifyMCPError
from .service import (
    INVENTORY_DEFAULT_LIMIT,
    INVENTORY_MAX_LIMIT,
    LOCATIONS_DEFAULT_LIMIT,
    LOCATIONS_MAX_LIMIT,
    SEARCH_DEFAULT_LIMIT,
    SEARCH_MAX_LIMIT,
    CatalogService,
)

EXPECTED_TOOLS = ("search_products", "get_product", "get_inventory", "list_locations")

SERVER_INSTRUCTIONS = """\
Read-only Shopify catalog and inventory lookup for this store.

Use these tools to answer questions about products and stock:
- search_products: find products by free text or Shopify search filters.
- get_product: full details for one product (by product_id or handle).
- get_inventory: per-location stock for a SKU, variant ID, or product ID.
- list_locations: active inventory locations and their IDs.

This server never creates, updates, or cancels products, inventory, orders, or
any other Shopify resource. Prices are decimal strings in the `currency` shown
on each result. Variant `stock_status` is one of: in_stock, out_of_stock,
backorder, or not_tracked (inventory is not tracked, so rely on
`available_for_sale`)."""

SEARCH_SYNTAX_GUIDE = """\
# Shopify product search syntax (search_products `query`)

Free text searches match title, description, tags, and more, for example:
    hoodie
    fleece hoodie

Shopify search filters can be combined with AND / OR / NOT and parentheses:

- title:...        product title, e.g. title:hoodie
- product_type:...  e.g. product_type:"Water bottle"
- vendor:...       e.g. vendor:Northwind
- tag:...           e.g. tag:winter
- sku:...          exact variant SKU, e.g. sku:HOODIE-CHAR-S
- handle:...       product handle, e.g. handle:trailhead-fleece-hoodie
- variant_title:...  e.g. variant_title:"Small"

Tips:
- Quote values containing spaces: tag:"snow gear".
- Combine filters and text: title:hoodie AND tag:winter.
- Prefix matching uses a trailing asterisk: title:hood*.
- Search is case-insensitive for filter values.
- The `status` argument (active/draft/archived/unlisted/all) is applied
  separately from this query; `status:active` is added automatically unless
  you choose otherwise.

Reference: https://shopify.dev/docs/api/admin-graphql/latest/queries/products
"""

_READ_ONLY = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=True,
)


async def _call(awaitable: Any) -> Any:
    """Convert anticipated service errors into MCP tool errors."""
    try:
        return await awaitable
    except ShopifyMCPError as exc:
        raise ToolError(str(exc)) from None


def build_server(service: CatalogService) -> MCPServer:
    """Create the MCPServer instance with the four read-only catalog tools."""
    mcp = MCPServer(
        name="shopify-catalog",
        title="Shopify Catalog (read-only)",
        version=__version__,
        instructions=SERVER_INSTRUCTIONS,
    )

    @mcp.tool(title="Search products", annotations=_READ_ONLY)
    async def search_products(
        query: Annotated[
            str | None,
            Field(
                description=(
                    "Free-text search such as 'fleece hoodie', or Shopify search syntax such as "
                    "'title:hoodie AND vendor:Northwind', 'tag:winter', or 'sku:HOODIE-CHAR-S'. "
                    "Omit to browse products."
                ),
                max_length=200,
            ),
        ] = None,
        status: Annotated[
            Literal["active", "draft", "archived", "unlisted", "all"],
            Field(
                description=(
                    "Product status filter. Defaults to 'active' (the products a storefront normally shows). "
                    "Use 'all' to include draft, archived and unlisted products."
                )
            ),
        ] = "active",
        limit: Annotated[
            int,
            Field(description="Maximum number of products to return (1-20).", ge=1, le=SEARCH_MAX_LIMIT),
        ] = SEARCH_DEFAULT_LIMIT,
        cursor: Annotated[
            str | None,
            Field(
                description="Pagination cursor (the next_cursor from a previous search_products result).",
                max_length=1024,
            ),
        ] = None,
    ) -> dict[str, Any]:
        """Search the Shopify product catalog (read-only).

        Returns matching products with status, handle, storefront URL, price,
        variants, SKUs, stock summary, and each variant's `stock_status`
        (in_stock, out_of_stock, backorder, not_tracked). Only active products
        are returned unless `status` says otherwise. If `has_more` is true, call
        again with `cursor=next_cursor` for the next page. This tool cannot
        change any data.
        """
        return await _call(
            service.search_products(query=query, status=status, limit=limit, cursor=cursor)
        )

    @mcp.tool(title="Get product details", annotations=_READ_ONLY)
    async def get_product(
        product_id: Annotated[
            str | None,
            Field(
                description=(
                    "Shopify product ID: numeric (for example '1001') or global "
                    "('gid://shopify/Product/1001')."
                ),
                max_length=256,
            ),
        ] = None,
        handle: Annotated[
            str | None,
            Field(
                description=(
                    "Product handle, for example 'trailhead-fleece-hoodie' (a product URL containing "
                    "/products/<handle> is also accepted)."
                ),
                max_length=500,
            ),
        ] = None,
    ) -> dict[str, Any]:
        """Get full details for one Shopify product (read-only).

        Provide exactly one of `product_id` or `handle`. Returns title, status,
        description, storefront URL, images, options, and variants with SKU,
        price, compare-at price, and stock summary (`available_for_sale`,
        `stock_status`, `inventory_quantity`). For per-location quantities call
        get_inventory with a variant ID, a SKU, or the returned product ID.
        """
        return await _call(service.get_product(product_id=product_id, handle=handle))

    @mcp.tool(title="Get inventory / stock levels", annotations=_READ_ONLY)
    async def get_inventory(
        sku: Annotated[
            str | None,
            Field(
                description="Exact SKU / variant SKU to look up (case-sensitive, up to 100 characters).",
                max_length=100,
            ),
        ] = None,
        variant_id: Annotated[
            str | None,
            Field(
                description=(
                    "Shopify product variant ID: numeric or 'gid://shopify/ProductVariant/...'."
                ),
                max_length=256,
            ),
        ] = None,
        product_id: Annotated[
            str | None,
            Field(
                description=(
                    "Shopify product ID: numeric or 'gid://shopify/Product/...'. Returns inventory "
                    "for the product's variants, paged with limit/cursor."
                ),
                max_length=256,
            ),
        ] = None,
        location_id: Annotated[
            str | None,
            Field(
                description=(
                    "Optional location ID from list_locations. Filters the returned inventory_levels "
                    "to that location; summary quantities such as inventory_quantity still cover all locations."
                ),
                max_length=256,
            ),
        ] = None,
        limit: Annotated[
            int,
            Field(
                description="Maximum variants per page for sku/product_id lookups (1-10).",
                ge=1,
                le=INVENTORY_MAX_LIMIT,
            ),
        ] = INVENTORY_DEFAULT_LIMIT,
        cursor: Annotated[
            str | None,
            Field(
                description="Pagination cursor (next_cursor from a previous sku or product_id lookup).",
                max_length=1024,
            ),
        ] = None,
    ) -> dict[str, Any]:
        """Look up current inventory levels for a SKU, variant, or product (read-only).

        Provide exactly one of `sku`, `variant_id`, or `product_id`. Each return
        variant includes SKU, price, `available_for_sale`, `stock_status`
        (in_stock, out_of_stock, backorder, not_tracked), `inventory_tracked`,
        `inventory_policy` (DENY or CONTINUE), `inventory_quantity` (total
        sellable quantity across all locations), and `inventory_levels`: up to 10
        location records with `available`, `on_hand`, `committed`, and `incoming`
        quantities. If `locations_truncated` is true, only the first 10 levels
        were returned. For sku/product_id lookups, if `has_more` is true call
        again with `cursor=next_cursor` for the next page of variants. Use
        `location_id` to focus on one location. This tool cannot change stock.
        """
        return await _call(
            service.get_inventory(
                sku=sku,
                variant_id=variant_id,
                product_id=product_id,
                location_id=location_id,
                limit=limit,
                cursor=cursor,
            )
        )

    @mcp.tool(title="List inventory locations", annotations=_READ_ONLY)
    async def list_locations(
        limit: Annotated[
            int,
            Field(description="Maximum number of locations to return (1-50).", ge=1, le=LOCATIONS_MAX_LIMIT),
        ] = LOCATIONS_DEFAULT_LIMIT,
        cursor: Annotated[
            str | None,
            Field(description="Pagination cursor (next_cursor from a previous list_locations result).", max_length=1024),
        ] = None,
    ) -> dict[str, Any]:
        """List active Shopify inventory locations (read-only).

        Returns each location's ID, name, address, and flags such as whether it
        fulfills online orders or holds active inventory. Pass a location's `id`
        as `location_id` to get_inventory to filter stock to that location.
        """
        return await _call(service.list_locations(limit=limit, cursor=cursor))

    # ------------------------------------------------------------------
    # Resources (read-only context the client can browse or attach)
    # ------------------------------------------------------------------

    @mcp.resource(
        "shopify://config",
        name="shop-config",
        title="Shop connection configuration",
        description=(
            "Non-secret summary of this server's Shopify connection: store domain, "
            "API version, auth mode, required scopes, and available tools. "
            "Credentials are never included."
        ),
        mime_type="application/json",
    )
    async def shop_config() -> dict[str, Any]:
        """Current store connection details, without any secrets."""
        settings = service.settings
        return {
            "server": {
                "name": "shopify-catalog",
                "version": __version__,
                "transport": settings.transport,
                "read_only": True,
            },
            "store": {
                "shop_domain": settings.shop_domain or None,
                "api_version": settings.api_version,
                "credentials_configured": settings.auth_mode is not None,
            },
            "auth_mode": settings.auth_mode,
            "required_scopes": ["read_products", "read_inventory"],
            "tools": sorted(EXPECTED_TOOLS),
            "resources": ["shopify://config", "shopify://search-syntax", "shopify://locations"],
            "notes": (
                "This server is read-only: it can look up products and stock but cannot "
                "create or modify products, inventory, orders, or any other Shopify resource."
            ),
        }

    @mcp.resource(
        "shopify://search-syntax",
        name="search-syntax",
        title="Product search syntax guide",
        description="How to write search_products queries: free text, Shopify search filters, and examples.",
        mime_type="text/markdown",
    )
    async def search_syntax() -> str:
        """Search syntax reference for the search_products tool."""
        return SEARCH_SYNTAX_GUIDE

    @mcp.resource(
        "shopify://locations",
        name="store-locations",
        title="Active inventory locations",
        description="Current active inventory locations (ID, name, address, capabilities). Read-only.",
        mime_type="application/json",
    )
    async def store_locations() -> dict[str, Any]:
        """Active inventory locations, same data as the list_locations tool."""
        return await _call(service.list_locations(limit=LOCATIONS_MAX_LIMIT))

    # ------------------------------------------------------------------
    # Prompts (guided workflows for common store questions)
    # ------------------------------------------------------------------

    @mcp.prompt(
        title="Analyze a product",
        description="Guide a full read-only analysis of one product: details, variants, pricing, and per-location stock.",
    )
    def analyze_product(
        product: Annotated[
            str,
            Field(
                description=(
                    "Product ID (numeric or gid://shopify/Product/...), handle, or a storefront "
                    "URL containing /products/<handle>."
                ),
                max_length=500,
            ),
        ],
    ) -> list[dict[str, str]]:
        """Analyze one product end to end (read-only)."""
        return [
            {
                "role": "user",
                "content": (
                    f"Analyze the Shopify product identified by '{product}'.\n\n"
                    "1. Call get_product with that product (by product_id or handle) to get its "
                    "details, description, options, images, and variants.\n"
                    "2. Call get_inventory with the product's ID to get per-location stock for its variants.\n"
                    "3. Summarize: what the product is, its price range and compare-at prices, "
                    "which variants are in_stock / out_of_stock / backorder / not_tracked (with "
                    "quantities), how stock is spread across locations, and anything unusual "
                    "(missing descriptions or images, variant count, etc.).\n"
                    "Use only the read-only lookup tools; do not modify anything."
                ),
            }
        ]

    @mcp.prompt(
        title="Check stock for a SKU",
        description="Guide a stock lookup for one SKU: totals, per-location breakdown, and restock signals.",
    )
    def check_stock(
        sku: Annotated[
            str,
            Field(description="Exact SKU to look up, for example HOODIE-CHAR-S.", max_length=100),
        ],
    ) -> list[dict[str, str]]:
        """Check current stock for one SKU (read-only)."""
        return [
            {
                "role": "user",
                "content": (
                    f"Check the current stock for SKU '{sku}' in this Shopify store.\n\n"
                    "1. Call get_inventory with that SKU to get its total sellable quantity, "
                    "stock_status, and per-location levels.\n"
                    "2. If no exact match is found, say so and use search_products with "
                    "sku:<value> or free text to suggest the closest real SKUs.\n"
                    "3. Report: total available, whether it is in_stock / out_of_stock / "
                    "backorder / not_tracked, the per-location breakdown (available, on_hand, "
                    "committed, incoming), and whether incoming stock suggests a restock is on "
                    "the way.\n"
                    "Use only the read-only lookup tools; do not modify anything."
                ),
            }
        ]

    @mcp.prompt(
        title="Inventory health check",
        description="Guide a store-wide inventory review: surface out-of-stock, low-stock, and backordered variants.",
    )
    def inventory_health() -> list[dict[str, str]]:
        """Review overall inventory health (read-only)."""
        return [
            {
                "role": "user",
                "content": (
                    "Run an inventory health check on this Shopify store.\n\n"
                    "1. Call list_locations to see where stock is held.\n"
                    "2. Call search_products with status 'active' (use pagination to cover the "
                    "catalog) and note each variant's stock_status and inventory_quantity.\n"
                    "3. For variants that look out_of_stock or backordered, call get_inventory "
                    "on the product for the per-location breakdown and any incoming quantities.\n"
                    "4. Summarize: which products/variants are out of stock or low (quantities "
                    "and locations), which are on backorder, which have incoming restocks, and "
                    "which locations hold most of the stock. Highlight anything urgent.\n"
                    "Use only the read-only lookup tools; do not modify anything."
                ),
            }
        ]

    return mcp


class _BearerAuthMiddleware:
    """Require ``Authorization: Bearer <token>`` on every HTTP request."""

    def __init__(self, app: Any, *, token: str) -> None:
        self.app = app
        self._expected = f"Bearer {token}".encode("utf-8")

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") in ("http", "websocket"):
            raw_headers = scope.get("headers") or []
            supplied = b""
            for key, value in raw_headers:
                if key.lower() == b"authorization":
                    supplied = value
                    break
            if not hmac.compare_digest(supplied, self._expected):
                if scope.get("type") == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                    return
                body = b'{"error":"unauthorized","message":"Missing or invalid bearer token."}'
                await send(
                    {
                        "type": "http.response.start",
                        "status": 401,
                        "headers": [
                            (b"content-type", b"application/json"),
                            (b"content-length", str(len(body)).encode("ascii")),
                            (b"www-authenticate", b"Bearer"),
                        ],
                    }
                )
                await send({"type": "http.response.body", "body": body})
                return
        await self.app(scope, receive, send)


def create_http_app(server: MCPServer, *, token: str, host: str = "127.0.0.1") -> Any:
    """Build the Streamable HTTP app with bearer-token authentication."""
    if not token:
        raise ValueError("A non-empty bearer token is required for the HTTP transport.")
    app = server.streamable_http_app(streamable_http_path="/mcp", host=host)
    app.add_middleware(_BearerAuthMiddleware, token=token)
    return app
