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
