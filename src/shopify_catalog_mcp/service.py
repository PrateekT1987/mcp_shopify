"""Catalog and inventory lookup logic (read-only).

GraphQL responses are reshaped into compact, model-friendly dictionaries with
stable snake_case keys. Shopify IDs stay in global-ID form
(``gid://shopify/Product/123``); numeric legacy IDs are accepted as input.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import unquote, urlsplit

from .client import ShopifyClient
from .config import Settings
from .errors import ConfigError, InputError, NotFoundError, ShopifyMCPError

REQUIRED_SCOPES = ("read_products", "read_inventory")

SEARCH_DEFAULT_LIMIT = 10
SEARCH_MAX_LIMIT = 20
INVENTORY_DEFAULT_LIMIT = 10
INVENTORY_MAX_LIMIT = 10
LOCATIONS_DEFAULT_LIMIT = 25
LOCATIONS_MAX_LIMIT = 50

STATUS_FILTERS = ("active", "draft", "archived", "unlisted", "all")
_CURSOR_RE = re.compile(r"^[A-Za-z0-9+/=_.:-]+$")
_HANDLE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,254}$")


# ---------------------------------------------------------------------------
# Input validation helpers
# ---------------------------------------------------------------------------

def _clean_text(value: Any, field: str, *, max_len: int, required: bool = False) -> str | None:
    if value is None:
        if required:
            raise InputError(f"{field} is required.")
        return None
    if not isinstance(value, str):
        raise InputError(f"{field} must be a string.")
    flattened = "".join(" " if (ord(ch) < 32 or ord(ch) == 127) else ch for ch in value)
    cleaned = " ".join(flattened.split())
    if not cleaned:
        if required:
            raise InputError(f"{field} must not be empty.")
        return None
    if len(cleaned) > max_len:
        raise InputError(f"{field} must be at most {max_len} characters.")
    return cleaned


def _clean_sku(value: Any) -> str:
    if not isinstance(value, str):
        raise InputError("sku must be a string.")
    if len(value) > 500:
        raise InputError("sku must be at most 100 characters.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise InputError("sku must not contain control characters.")
    cleaned = value.strip()
    if not cleaned:
        raise InputError("sku must not be empty.")
    if len(cleaned) > 100:
        raise InputError("sku must be at most 100 characters.")
    return cleaned


def _clean_cursor(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise InputError("cursor must be a string.")
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > 1024 or not _CURSOR_RE.fullmatch(cleaned):
        raise InputError("cursor is not valid. Pass the next_cursor value returned by a previous call.")
    return cleaned


def _validate_limit(value: Any, *, field: str, maximum: int, default: int) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise InputError(f"{field} must be an integer between 1 and {maximum}.")
    if not 1 <= value <= maximum:
        raise InputError(f"{field} must be between 1 and {maximum}.")
    return value


def _normalize_gid(value: Any, kind: str, field: str) -> str:
    if not isinstance(value, str):
        raise InputError(f"{field} must be a numeric Shopify {kind} ID or a gid://shopify/{kind}/<number> ID.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise InputError(f"{field} must not contain control characters.")
    cleaned = value.strip()
    if len(cleaned) > 256:
        raise InputError(f"{field} is too long.")
    if cleaned.isdigit():
        return f"gid://shopify/{kind}/{cleaned}"
    if re.fullmatch(rf"gid://shopify/{kind}/\d+", cleaned):
        return cleaned
    raise InputError(
        f"{field} must be a numeric Shopify {kind} ID or a gid://shopify/{kind}/<number> ID."
    )


def _normalize_handle(value: Any) -> str:
    if not isinstance(value, str):
        raise InputError("handle must be a string.")
    raw = value.strip()
    if not raw:
        raise InputError("handle must not be empty.")
    if len(raw) > 500:
        raise InputError("handle is too long.")
    if "/" in raw:
        path = urlsplit(raw).path if "://" in raw else raw
        match = re.search(r"/products/([^/?#]+)", path)
        if match:
            raw = unquote(match.group(1))
    raw = raw.strip().strip("/").lower()
    if not _HANDLE_RE.fullmatch(raw):
        raise InputError(
            "handle must be a Shopify product handle (lowercase letters, digits and hyphens), "
            "for example 'trailhead-fleece-hoodie'."
        )
    return raw


def _provided(value: Any) -> bool:
    return value is not None and not (isinstance(value, str) and not value.strip())


def build_product_search_query(text: str | None, status: str) -> str | None:
    clauses: list[str] = []
    if status != "all":
        clauses.append(f"status:{status}")
    if text:
        clauses.append(f"({text})")
    return " AND ".join(clauses) if clauses else None


def _quote_search_value(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


# ---------------------------------------------------------------------------
# Response shaping helpers
# ---------------------------------------------------------------------------

def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _sequence(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _int_or_none(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _currency(data: dict[str, Any]) -> str | None:
    value = _mapping(data.get("shop")).get("currencyCode")
    return value if isinstance(value, str) else None


def derive_stock_status(
    *,
    tracked: bool,
    available_for_sale: bool,
    inventory_quantity: int | None,
    inventory_policy: str | None,
) -> str:
    """Translate Shopify flags into a compact stock status.

    ``not_tracked``: Shopify does not track inventory for the variant, so the
    quantity is unknown and availability follows ``available_for_sale``.
    ``backorder``: Shopify reports the variant as available for sale even
    though total sellable quantity is zero or negative (for example
    ``inventory_policy`` is ``CONTINUE``).
    """
    if not tracked:
        return "not_tracked"
    if available_for_sale:
        if isinstance(inventory_quantity, int) and inventory_quantity > 0:
            return "in_stock"
        return "backorder"
    return "out_of_stock"


def _image(media: Any) -> dict[str, Any] | None:
    image = _mapping(_mapping(media).get("image"))
    url = image.get("url")
    if not isinstance(url, str) or not url:
        return None
    return {
        "url": url,
        "alt_text": image.get("altText"),
        "width": image.get("width"),
        "height": image.get("height"),
    }


def _options_map(variant: dict[str, Any]) -> dict[str, str]:
    options: dict[str, str] = {}
    for item in _sequence(variant.get("selectedOptions")):
        entry = _mapping(item)
        name, value = entry.get("name"), entry.get("value")
        if isinstance(name, str):
            options[name] = value if isinstance(value, str) else ""
    return options


def _levels_from_inventory_item(
    inventory_item: dict[str, Any],
) -> tuple[list[dict[str, Any]], bool, int | None]:
    connection = _mapping(inventory_item.get("inventoryLevels"))
    levels: list[dict[str, Any]] = []
    for raw_node in _sequence(connection.get("nodes")):
        node = _mapping(raw_node)
        location = _mapping(node.get("location"))
        quantities: dict[str, Any] = {}
        for raw_quantity in _sequence(node.get("quantities")):
            entry = _mapping(raw_quantity)
            name = entry.get("name")
            if isinstance(name, str):
                quantities[name] = entry.get("quantity")
        levels.append(
            {
                "location_id": location.get("id"),
                "location_name": location.get("name"),
                "available": quantities.get("available"),
                "on_hand": quantities.get("on_hand"),
                "committed": quantities.get("committed"),
                "incoming": quantities.get("incoming"),
            }
        )
    truncated = bool(_mapping(connection.get("pageInfo")).get("hasNextPage"))
    total = _int_or_none(_mapping(inventory_item.get("locationsCount")).get("count"))
    return levels, truncated, total


def _variant_summary(variant: dict[str, Any], *, include_options: bool = False) -> dict[str, Any]:
    inventory_item = _mapping(variant.get("inventoryItem"))
    tracked = bool(inventory_item.get("tracked"))
    available_for_sale = bool(variant.get("availableForSale"))
    inventory_quantity = _int_or_none(variant.get("inventoryQuantity"))
    inventory_policy = variant.get("inventoryPolicy")
    if not isinstance(inventory_policy, str):
        inventory_policy = None
    summary: dict[str, Any] = {
        "id": variant.get("id"),
        "title": variant.get("title"),
        "sku": variant.get("sku"),
        "price": variant.get("price"),
        "compare_at_price": variant.get("compareAtPrice"),
        "available_for_sale": available_for_sale,
        "stock_status": derive_stock_status(
            tracked=tracked,
            available_for_sale=available_for_sale,
            inventory_quantity=inventory_quantity,
            inventory_policy=inventory_policy,
        ),
        "inventory_quantity": inventory_quantity,
        "sellable_online_quantity": _int_or_none(variant.get("sellableOnlineQuantity")),
        "inventory_policy": inventory_policy,
        "inventory_tracked": tracked,
    }
    if include_options:
        summary["options"] = _options_map(variant)
        summary["inventory_item_id"] = inventory_item.get("id")
    return summary


def _variants_connection_summary(connection: Any, *, limit: int | None = None) -> tuple[list[dict[str, Any]], bool]:
    conn = _mapping(connection)
    nodes = [_mapping(node) for node in _sequence(conn.get("nodes"))]
    if limit is not None:
        nodes = nodes[:limit]
    variants = [_variant_summary(node) for node in nodes if node.get("id")]
    return variants, bool(_mapping(conn.get("pageInfo")).get("hasNextPage"))


def _product_summary(product: dict[str, Any]) -> dict[str, Any]:
    variants_conn = _mapping(product.get("variants"))
    variants, variants_truncated = _variants_connection_summary(variants_conn)
    variants_total = _int_or_none(_mapping(product.get("variantsCount")).get("count"))
    tags = [tag for tag in _sequence(product.get("tags")) if isinstance(tag, str)]
    return {
        "id": product.get("id"),
        "title": product.get("title"),
        "handle": product.get("handle"),
        "status": product.get("status"),
        "vendor": product.get("vendor"),
        "product_type": product.get("productType"),
        "tags": tags,
        "description": product.get("description"),
        "url": product.get("onlineStoreUrl"),
        "image": _image(product.get("featuredMedia")),
        "total_inventory": _int_or_none(product.get("totalInventory")),
        "tracks_inventory": bool(product.get("tracksInventory")),
        "variants_total": variants_total if variants_total is not None else len(variants),
        "variants_truncated": variants_truncated or (variants_total is not None and variants_total > len(variants)),
        "variants": variants,
    }


def _product_detail(product: dict[str, Any]) -> dict[str, Any]:
    variants_conn = _mapping(product.get("variants"))
    # Re-shape variants with option maps and inventory item IDs for the detail view.
    detail_variants: list[dict[str, Any]] = []
    for raw in _sequence(variants_conn.get("nodes")):
        node = _mapping(raw)
        if node.get("id"):
            detail_variants.append(_variant_summary(node, include_options=True))
    variants_truncated = bool(_mapping(variants_conn.get("pageInfo")).get("hasNextPage"))
    variants_total = _int_or_none(_mapping(product.get("variantsCount")).get("count"))

    images: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    featured = _image(product.get("featuredMedia"))
    candidates = [product.get("featuredMedia")] + [
        node for node in _sequence(_mapping(product.get("media")).get("nodes"))
    ]
    for candidate in candidates:
        image = _image(candidate)
        if image and image["url"] not in seen_urls:
            seen_urls.add(image["url"])
            images.append(image)

    options: list[dict[str, Any]] = []
    for raw_option in _sequence(product.get("options")):
        option = _mapping(raw_option)
        values = [
            value
            for value in (
                _mapping(item).get("name") for item in _sequence(option.get("optionValues"))
            )
            if isinstance(value, str)
        ]
        options.append({"name": option.get("name"), "values": values})

    tags = [tag for tag in _sequence(product.get("tags")) if isinstance(tag, str)]
    return {
        "id": product.get("id"),
        "title": product.get("title"),
        "handle": product.get("handle"),
        "status": product.get("status"),
        "vendor": product.get("vendor"),
        "product_type": product.get("productType"),
        "tags": tags,
        "description": product.get("description"),
        "url": product.get("onlineStoreUrl"),
        "created_at": product.get("createdAt"),
        "updated_at": product.get("updatedAt"),
        "published_at": product.get("publishedAt"),
        "image": featured,
        "images": images,
        "options": options,
        "total_inventory": _int_or_none(product.get("totalInventory")),
        "tracks_inventory": bool(product.get("tracksInventory")),
        "variants_total": variants_total if variants_total is not None else len(detail_variants),
        "variants_truncated": variants_truncated or (variants_total is not None and variants_total > len(detail_variants)),
        "variants": detail_variants,
    }


def _inventory_variant(
    variant: dict[str, Any],
    *,
    product: dict[str, Any] | None,
    location_filter: str | None,
) -> dict[str, Any]:
    inventory_item = _mapping(variant.get("inventoryItem"))
    tracked = bool(inventory_item.get("tracked"))
    available_for_sale = bool(variant.get("availableForSale"))
    inventory_quantity = _int_or_none(variant.get("inventoryQuantity"))
    inventory_policy = variant.get("inventoryPolicy")
    if not isinstance(inventory_policy, str):
        inventory_policy = None
    levels, truncated, locations_total = _levels_from_inventory_item(inventory_item)
    if location_filter:
        levels = [level for level in levels if level.get("location_id") == location_filter]
    source_product = product if product is not None else _mapping(variant.get("product"))
    return {
        "variant_id": variant.get("id"),
        "variant_title": variant.get("title"),
        "sku": variant.get("sku"),
        "product_id": source_product.get("id"),
        "product_title": source_product.get("title"),
        "product_handle": source_product.get("handle"),
        "product_status": source_product.get("status"),
        "price": variant.get("price"),
        "compare_at_price": variant.get("compareAtPrice"),
        "options": _options_map(variant),
        "available_for_sale": available_for_sale,
        "stock_status": derive_stock_status(
            tracked=tracked,
            available_for_sale=available_for_sale,
            inventory_quantity=inventory_quantity,
            inventory_policy=inventory_policy,
        ),
        "inventory_tracked": tracked,
        "inventory_policy": inventory_policy,
        "inventory_quantity": inventory_quantity,
        "sellable_online_quantity": _int_or_none(variant.get("sellableOnlineQuantity")),
        "inventory_item_id": inventory_item.get("id"),
        "locations_total": locations_total,
        "locations_truncated": truncated,
        "inventory_levels_shown": len(levels),
        "inventory_levels": levels,
    }


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

class CatalogService:
    """Read-only catalog and inventory lookups backed by ``ShopifyClient``."""

    def __init__(self, client: ShopifyClient) -> None:
        self._client = client
        self._settings = client.settings

    @property
    def settings(self) -> Settings:
        """Runtime settings (secret fields are never included by callers)."""
        return self._settings

    async def search_products(
        self,
        *,
        query: str | None = None,
        status: str = "active",
        limit: int = SEARCH_DEFAULT_LIMIT,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        if not isinstance(status, str) or status.strip().lower() not in STATUS_FILTERS:
            raise InputError(f"status must be one of: {', '.join(STATUS_FILTERS)}.")
        status_clean = status.strip().lower()
        limit_clean = _validate_limit(limit, field="limit", maximum=SEARCH_MAX_LIMIT, default=SEARCH_DEFAULT_LIMIT)
        cursor_clean = _clean_cursor(cursor)
        text = _clean_text(query, "query", max_len=200)
        effective_query = build_product_search_query(text, status_clean)

        data = await self._client.query(
            "SearchProducts",
            {
                "first": limit_clean,
                "after": cursor_clean,
                "query": effective_query,
                "sortKey": "RELEVANCE" if text else None,
            },
        )
        connection = _mapping(data.get("products"))
        page_info = _mapping(connection.get("pageInfo"))
        has_more = bool(page_info.get("hasNextPage"))
        products = [_product_summary(_mapping(node)) for node in _sequence(connection.get("nodes")) if isinstance(node, dict)]
        products = [product for product in products if product.get("id")]
        result: dict[str, Any] = {
            "currency": _currency(data),
            "query": text,
            "effective_query": effective_query,
            "status_filter": status_clean,
            "count": len(products),
            "has_more": has_more,
            "next_cursor": page_info.get("endCursor") if has_more else None,
            "products": products,
        }
        if not products:
            result["message"] = (
                "No products matched. Try broader or fewer search terms, or use status='all' to include "
                "draft, archived and unlisted products."
            )
        return result

    async def get_product(
        self,
        *,
        product_id: str | None = None,
        handle: str | None = None,
    ) -> dict[str, Any]:
        has_id = _provided(product_id)
        has_handle = _provided(handle)
        if has_id and has_handle:
            raise InputError("Provide either product_id or handle, not both.")
        if not has_id and not has_handle:
            raise InputError("Provide a product_id or a handle.")

        if has_id:
            gid = _normalize_gid(product_id, "Product", "product_id")
            data = await self._client.query("GetProduct", {"id": gid})
            product = data.get("product")
            identifier = f"product_id={gid}"
        else:
            handle_clean = _normalize_handle(handle)
            data = await self._client.query("GetProductByHandle", {"handle": handle_clean})
            product = data.get("productByIdentifier")
            identifier = f"handle={handle_clean}"

        if not isinstance(product, dict) or not product.get("id"):
            raise NotFoundError(
                f"No product found for {identifier}. Use search_products to find products that exist in the store."
            )
        return {"currency": _currency(data), "product": _product_detail(product)}

    async def get_inventory(
        self,
        *,
        sku: str | None = None,
        variant_id: str | None = None,
        product_id: str | None = None,
        location_id: str | None = None,
        limit: int = INVENTORY_DEFAULT_LIMIT,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        has_sku = _provided(sku)
        has_variant = _provided(variant_id)
        has_product = _provided(product_id)
        selectors = int(has_sku) + int(has_variant) + int(has_product)
        if selectors == 0:
            raise InputError("Provide exactly one of sku, variant_id, or product_id.")
        if selectors > 1:
            raise InputError("Provide only one of sku, variant_id, or product_id.")

        limit_clean = _validate_limit(
            limit, field="limit", maximum=INVENTORY_MAX_LIMIT, default=INVENTORY_DEFAULT_LIMIT
        )
        cursor_clean = _clean_cursor(cursor)
        location_filter = (
            _normalize_gid(location_id, "Location", "location_id") if _provided(location_id) else None
        )

        has_more = False
        next_cursor: str | None = None
        variants: list[dict[str, Any]] = []
        result: dict[str, Any]

        if has_sku:
            sku_clean = _clean_sku(sku)
            search_query = f"sku:{_quote_search_value(sku_clean)}"
            data = await self._client.query(
                "FindInventoryBySku", {"first": limit_clean, "after": cursor_clean, "query": search_query}
            )
            connection = _mapping(data.get("productVariants"))
            page_info = _mapping(connection.get("pageInfo"))
            has_more = bool(page_info.get("hasNextPage"))
            next_cursor = page_info.get("endCursor") if has_more else None
            for raw in _sequence(connection.get("nodes")):
                node = _mapping(raw)
                if not node.get("id"):
                    continue
                product = _mapping(node.get("product"))
                variants.append(_inventory_variant(node, product=product, location_filter=location_filter))
            result = {
                "currency": _currency(data),
                "lookup": {"by": "sku", "value": sku_clean},
                "location_filter": location_filter,
                "match_count": len(variants),
                "has_more": has_more,
                "next_cursor": next_cursor,
            }
            if not variants:
                result["message"] = (
                    f"No product variants matched SKU {sku_clean!r}. SKU matching is exact; "
                    "use search_products to browse products and their SKUs."
                )

        elif has_variant:
            if cursor_clean:
                raise InputError("cursor is only supported with sku or product_id lookups, not variant_id.")
            gid = _normalize_gid(variant_id, "ProductVariant", "variant_id")
            data = await self._client.query("GetVariantInventory", {"id": gid})
            node = data.get("productVariant")
            if not isinstance(node, dict) or not node.get("id"):
                raise NotFoundError(f"No product variant found with variant_id={gid}.")
            variants.append(
                _inventory_variant(node, product=_mapping(node.get("product")), location_filter=location_filter)
            )
            result = {
                "currency": _currency(data),
                "lookup": {"by": "variant_id", "value": gid},
                "location_filter": location_filter,
                "match_count": 1,
                "has_more": False,
                "next_cursor": None,
            }

        else:
            gid = _normalize_gid(product_id, "Product", "product_id")
            data = await self._client.query(
                "GetProductInventory", {"id": gid, "first": limit_clean, "after": cursor_clean}
            )
            product = data.get("product")
            if not isinstance(product, dict) or not product.get("id"):
                raise NotFoundError(f"No product found with product_id={gid}.")
            connection = _mapping(product.get("variants"))
            page_info = _mapping(connection.get("pageInfo"))
            has_more = bool(page_info.get("hasNextPage"))
            next_cursor = page_info.get("endCursor") if has_more else None
            for raw in _sequence(connection.get("nodes")):
                node = _mapping(raw)
                if not node.get("id"):
                    continue
                variants.append(_inventory_variant(node, product=product, location_filter=location_filter))
            result = {
                "currency": _currency(data),
                "lookup": {"by": "product_id", "value": gid},
                "location_filter": location_filter,
                "match_count": len(variants),
                "has_more": has_more,
                "next_cursor": next_cursor,
            }
            if not variants:
                result["message"] = "This product has no variants."

        result["variants"] = variants
        levels_matched = sum(len(variant["inventory_levels"]) for variant in variants)
        result["inventory_levels_matched"] = levels_matched
        if location_filter and levels_matched == 0:
            tracked_variants = [variant for variant in variants if variant["inventory_tracked"]]
            if tracked_variants:
                truncated = any(variant["locations_truncated"] for variant in tracked_variants)
                note = (
                    "No inventory levels matched location_filter in the returned levels."
                    if not truncated
                    else "No inventory levels matched location_filter in the returned levels; some locations were "
                    "not returned for at least one variant (see locations_truncated)."
                )
                result["message"] = note + " Check location_id with list_locations."
        return result

    async def list_locations(
        self,
        *,
        limit: int = LOCATIONS_DEFAULT_LIMIT,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        limit_clean = _validate_limit(
            limit, field="limit", maximum=LOCATIONS_MAX_LIMIT, default=LOCATIONS_DEFAULT_LIMIT
        )
        cursor_clean = _clean_cursor(cursor)
        data = await self._client.query("ListLocations", {"first": limit_clean, "after": cursor_clean})
        connection = _mapping(data.get("locations"))
        page_info = _mapping(connection.get("pageInfo"))
        has_more = bool(page_info.get("hasNextPage"))
        locations: list[dict[str, Any]] = []
        for raw in _sequence(connection.get("nodes")):
            node = _mapping(raw)
            if not node.get("id"):
                continue
            address = _mapping(node.get("address"))
            locations.append(
                {
                    "id": node.get("id"),
                    "name": node.get("name"),
                    "is_active": bool(node.get("isActive")),
                    "fulfills_online_orders": bool(node.get("fulfillsOnlineOrders")),
                    "has_active_inventory": bool(node.get("hasActiveInventory")),
                    "ships_inventory": bool(node.get("shipsInventory")),
                    "is_fulfillment_service": bool(node.get("isFulfillmentService")),
                    "address": {
                        "address1": address.get("address1"),
                        "address2": address.get("address2"),
                        "city": address.get("city"),
                        "province": address.get("province"),
                        "province_code": address.get("provinceCode"),
                        "country": address.get("country"),
                        "country_code": address.get("countryCode"),
                        "zip": address.get("zip"),
                    },
                }
            )
        return {
            "count": len(locations),
            "has_more": has_more,
            "next_cursor": page_info.get("endCursor") if has_more else None,
            "locations": locations,
        }

    async def health_check(self) -> dict[str, Any]:
        """Verify credentials, scopes and read access to products and locations."""
        report: dict[str, Any] = {
            "ok": False,
            "auth_mode": self._settings.auth_mode,
            "shop_domain": self._settings.shop_domain or None,
            "api_version": self._settings.api_version,
            "graphql_url": self._settings.graphql_url or None,
            "shop": None,
            "granted_scopes": None,
            "missing_scopes": [],
            "checks": {},
            "errors": [],
        }
        try:
            self._settings.require_credentials()
        except ConfigError as exc:
            report["checks"]["config"] = {"ok": False, "detail": str(exc)}
            report["errors"].append(str(exc))
            return report
        report["checks"]["config"] = {"ok": True, "detail": f"Auth mode: {self._settings.auth_mode}."}

        try:
            data = await self._client.query("CheckShop")
        except ShopifyMCPError as exc:
            report["checks"]["identity"] = {"ok": False, "detail": str(exc)}
            report["errors"].append(str(exc))
            return report
        shop = _mapping(data.get("shop"))
        report["shop"] = {
            "name": shop.get("name"),
            "myshopify_domain": shop.get("myshopifyDomain"),
            "currency": shop.get("currencyCode"),
        }
        report["checks"]["identity"] = {
            "ok": True,
            "detail": f"Authenticated with {shop.get('myshopifyDomain')} ({shop.get('name')}).",
        }

        try:
            scope_data = await self._client.query("CheckScopes")
            scopes = [
                handle
                for handle in (
                    _mapping(scope).get("handle")
                    for scope in _sequence(
                        _mapping(scope_data.get("currentAppInstallation")).get("accessScopes")
                    )
                )
                if isinstance(handle, str)
            ]
            report["granted_scopes"] = scopes
            report["missing_scopes"] = [scope for scope in REQUIRED_SCOPES if scope not in scopes]
            if report["missing_scopes"]:
                report["checks"]["scopes"] = {
                    "ok": False,
                    "detail": "Missing required scope(s): " + ", ".join(report["missing_scopes"]),
                }
            else:
                report["checks"]["scopes"] = {
                    "ok": True,
                    "detail": f"{len(scopes)} scopes granted; all required scopes are present.",
                }
        except ShopifyMCPError as exc:
            # Access is still proven by the product/location queries below.
            report["checks"]["scopes"] = {"ok": False, "detail": f"Could not list granted scopes: {exc}"}

        try:
            product_data = await self._client.query("CheckProducts")
            nodes = _sequence(_mapping(product_data.get("products")).get("nodes"))
            report["checks"]["products"] = {
                "ok": True,
                "detail": "Products are readable." if nodes else "Products query works; the store has no products yet.",
            }
        except ShopifyMCPError as exc:
            report["checks"]["products"] = {"ok": False, "detail": str(exc)}
            report["errors"].append(str(exc))

        try:
            location_data = await self._client.query("CheckLocations")
            nodes = _sequence(_mapping(location_data.get("locations")).get("nodes"))
            report["checks"]["locations"] = {
                "ok": True,
                "detail": (
                    f"Locations are readable; {len(nodes)} active location found."
                    if nodes
                    else "Locations query works; no active locations were returned."
                ),
            }
        except ShopifyMCPError as exc:
            report["checks"]["locations"] = {"ok": False, "detail": str(exc)}
            report["errors"].append(str(exc))

        report["ok"] = (
            report["checks"].get("identity", {}).get("ok") is True
            and report["checks"].get("products", {}).get("ok") is True
            and report["checks"].get("locations", {}).get("ok") is True
            and not report["missing_scopes"]
        )
        return report
