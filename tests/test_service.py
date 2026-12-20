"""Tests for read-only catalog/inventory shaping and lookups against the mock store."""

from __future__ import annotations

import json
from typing import Any

import pytest
from conftest import client_credentials_settings, static_settings

from shopify_catalog_mcp import service as service_module
from shopify_catalog_mcp.client import ShopifyClient
from shopify_catalog_mcp.errors import InputError, NotFoundError, ShopifyAPIError
from shopify_catalog_mcp.mock_shopify import MockShopifyServer
from shopify_catalog_mcp.service import (
    CatalogService,
    _clean_cursor,
    _clean_sku,
    _clean_text,
    _normalize_gid,
    _normalize_handle,
    _quote_search_value,
    _validate_limit,
    build_product_search_query,
    derive_stock_status,
)


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tracked", "available", "quantity", "policy", "expected"),
    [
        (False, True, None, None, "not_tracked"),
        (False, False, 0, "DENY", "not_tracked"),
        (True, True, 5, "DENY", "in_stock"),
        (True, True, 1, "DENY", "in_stock"),
        (True, True, 0, "CONTINUE", "backorder"),
        (True, True, 0, "DENY", "backorder"),
        (True, True, None, "CONTINUE", "backorder"),
        (True, False, 0, "DENY", "out_of_stock"),
        (True, False, 5, "DENY", "out_of_stock"),
        (True, False, None, "CONTINUE", "out_of_stock"),
    ],
)
def test_derive_stock_status(
    tracked: bool, available: bool, quantity: int | None, policy: str | None, expected: str
) -> None:
    assert (
        derive_stock_status(
            tracked=tracked,
            available_for_sale=available,
            inventory_quantity=quantity,
            inventory_policy=policy,
        )
        == expected
    )


def test_build_product_search_query() -> None:
    assert build_product_search_query(None, "active") == "status:active"
    assert build_product_search_query("hoodie", "active") == "status:active AND (hoodie)"
    assert build_product_search_query("title:hoodie AND vendor:Northwind", "draft") == (
        "status:draft AND (title:hoodie AND vendor:Northwind)"
    )
    assert build_product_search_query("hoodie", "all") == "(hoodie)"
    assert build_product_search_query(None, "all") is None


def test_quote_search_value_escapes_quotes_and_backslashes() -> None:
    assert _quote_search_value("ABC-123") == '"ABC-123"'
    assert _quote_search_value('A"B\\C') == '"A\\"B\\\\C"'


def test_clean_text_flattens_control_characters_and_whitespace() -> None:
    assert _clean_text("  fleece\n\thoodie\t ", "query", max_len=50) == "fleece hoodie"
    assert _clean_text("a\x00b", "query", max_len=50) == "a b"
    assert _clean_text("   ", "query", max_len=50) is None
    assert _clean_text(None, "query", max_len=50) is None
    with pytest.raises(InputError, match="must not be empty"):
        _clean_text("  ", "query", max_len=50, required=True)
    with pytest.raises(InputError, match="must be a string"):
        _clean_text(123, "query", max_len=50)
    with pytest.raises(InputError, match="at most 5"):
        _clean_text("123456", "query", max_len=5)


def test_clean_sku_validation() -> None:
    assert _clean_sku("  ABC-123  ") == "ABC-123"
    for bad in ("", "   ", "A\nB", 123):
        with pytest.raises(InputError):
            _clean_sku(bad)
    with pytest.raises(InputError, match="at most 100"):
        _clean_sku("x" * 101)


def test_clean_cursor_validation() -> None:
    assert _clean_cursor(None) is None
    assert _clean_cursor("   ") is None
    assert _clean_cursor("cursor:10") == "cursor:10"
    for bad in ("has space", "bad!", 123, "x" * 1025):
        with pytest.raises(InputError):
            _clean_cursor(bad)


def test_validate_limit() -> None:
    assert _validate_limit(None, field="limit", maximum=10, default=5) == 5
    assert _validate_limit(10, field="limit", maximum=10, default=5) == 10
    for bad in (0, 11, -1, True, "5", 1.5):
        with pytest.raises(InputError, match="limit"):
            _validate_limit(bad, field="limit", maximum=10, default=5)


def test_normalize_gid() -> None:
    assert _normalize_gid("1001", "Product", "product_id") == "gid://shopify/Product/1001"
    for bad in (
        "",
        "abc",
        "gid://shopify/Product/abc",
        "gid://shopify/Product/",
        "gid://shopify/Variant/1",
        1001,
        "1001\n",
    ):
        with pytest.raises(InputError):
            _normalize_gid(bad, "Product", "product_id")


def test_normalize_handle_accepts_storefront_urls_and_mixed_case() -> None:
    assert _normalize_handle("Trailhead-Fleece-Hoodie") == "trailhead-fleece-hoodie"
    assert _normalize_handle("/trailhead-fleece-hoodie/") == "trailhead-fleece-hoodie"
    assert (
        _normalize_handle("https://my-store.myshopify.com/products/trailhead-fleece-hoodie?utm_source=x")
        == "trailhead-fleece-hoodie"
    )
    assert (
        _normalize_handle("https://my-store.myshopify.com/collections/all/products/trailhead-fleece-hoodie")
        == "trailhead-fleece-hoodie"
    )
    assert _normalize_handle("/products/trailhead-fleece-hoodie") == "trailhead-fleece-hoodie"
    for bad in ("", "   ", "bad handle", "under_score", "a/b", 123, "x" * 256):
        with pytest.raises(InputError):
            _normalize_handle(bad)


# ---------------------------------------------------------------------------
# search_products
# ---------------------------------------------------------------------------


async def test_search_products_default_active_catalog(catalog_service: CatalogService) -> None:
    result = await catalog_service.search_products()

    assert result["currency"] == "USD"
    assert result["query"] is None
    assert result["effective_query"] == "status:active"
    assert result["status_filter"] == "active"
    assert result["count"] == 4
    assert result["has_more"] is False
    assert result["next_cursor"] is None
    assert [product["id"] for product in result["products"]] == [
        "gid://shopify/Product/1001",
        "gid://shopify/Product/1002",
        "gid://shopify/Product/1003",
        "gid://shopify/Product/1004",
    ]

    hoodie = result["products"][0]
    assert hoodie["title"] == "Trailhead Fleece Hoodie"
    assert hoodie["handle"] == "trailhead-fleece-hoodie"
    assert hoodie["status"] == "ACTIVE"
    assert hoodie["vendor"] == "Northwind Supply"
    assert hoodie["product_type"] == "Outerwear"
    assert hoodie["tags"] == ["hoodie", "fleece", "winter", "layering"]
    assert hoodie["url"] == "https://demo-store.myshopify.com/products/trailhead-fleece-hoodie"
    assert hoodie["image"]["url"] == "https://cdn.example.com/demo/trailhead-fleece-hoodie-front.jpg"
    assert hoodie["total_inventory"] == 19
    assert hoodie["tracks_inventory"] is True
    assert hoodie["variants_total"] == 4
    assert hoodie["variants_truncated"] is False
    variants = {variant["sku"]: variant for variant in hoodie["variants"]}
    assert set(variants) == {"HOODIE-CHAR-S", "HOODIE-CHAR-M", "HOODIE-CHAR-L", "HOODIE-CHAR-XL"}
    small = variants["HOODIE-CHAR-S"]
    assert small["id"] == "gid://shopify/ProductVariant/2001"
    assert small["title"] == "Small / Charcoal"
    assert small["price"] == "68.00"
    assert small["compare_at_price"] == "80.00"
    assert small["available_for_sale"] is True
    assert small["stock_status"] == "in_stock"
    assert small["inventory_quantity"] == 17
    assert small["sellable_online_quantity"] == 17
    assert small["inventory_policy"] == "DENY"
    assert small["inventory_tracked"] is True
    assert "options" not in small
    assert variants["HOODIE-CHAR-L"]["stock_status"] == "backorder"
    assert variants["HOODIE-CHAR-L"]["inventory_policy"] == "CONTINUE"
    assert variants["HOODIE-CHAR-XL"]["stock_status"] == "out_of_stock"
    assert variants["HOODIE-CHAR-XL"]["available_for_sale"] is False


async def test_search_products_with_text_status_and_description_truncation(
    catalog_service: CatalogService, mock_shopify: MockShopifyServer
) -> None:
    result = await catalog_service.search_products(query="  hoodie  ")
    assert result["query"] == "hoodie"
    assert result["effective_query"] == "status:active AND (hoodie)"
    assert result["count"] == 1
    assert result["products"][0]["handle"] == "trailhead-fleece-hoodie"
    # The search document asks Shopify to truncate descriptions at 280 chars.
    assert len(result["products"][0]["description"]) <= 280

    # Make a long description to prove the mock applies the truncation via the
    # document's requested argument; the real parser just passes through strings.
    product = next(p for p in mock_shopify.state.catalog["products"] if p["handle"] == "cedar-camp-mug")
    product["description"] = "x" * 500
    result = await catalog_service.search_products(query="cedar")
    assert result["count"] == 1
    assert len(result["products"][0]["description"]) == 280
    assert result["products"][0]["description"].endswith("…")

    draft = await catalog_service.search_products(query="traction", status="draft")
    assert draft["effective_query"] == "status:draft AND (traction)"
    assert draft["count"] == 1
    spike = draft["products"][0]
    assert spike["status"] == "DRAFT"
    assert spike["url"] is None
    assert spike["image"] is None
    assert spike["variants"][0]["sku"] == "SPIKES-STD"
    assert spike["variants"][0]["stock_status"] == "in_stock"


async def test_search_products_all_statuses_and_empty_result(catalog_service: CatalogService) -> None:
    everything = await catalog_service.search_products(status="all")
    assert everything["effective_query"] is None
    assert everything["count"] == 5

    empty = await catalog_service.search_products(query="traction")
    assert empty["count"] == 0
    assert empty["products"] == []
    assert empty["has_more"] is False
    assert "No products matched" in empty["message"]

    empty_query = await catalog_service.search_products(query="does-not-exist", status="all")
    assert empty_query["count"] == 0
    assert "status='all'" in empty_query["message"]


async def test_search_products_pagination(catalog_service: CatalogService) -> None:
    first = await catalog_service.search_products(limit=2)
    assert first["count"] == 2
    assert first["has_more"] is True
    assert first["next_cursor"] == "cursor:2"

    second = await catalog_service.search_products(limit=2, cursor=first["next_cursor"])
    assert second["count"] == 2
    assert second["has_more"] is False
    assert second["next_cursor"] is None
    assert {p["id"] for p in first["products"]}.isdisjoint({p["id"] for p in second["products"]})


async def test_search_products_applies_default_and_max_limits(catalog_service: CatalogService) -> None:
    default = await catalog_service.search_products()
    assert default["count"] == 4
    with pytest.raises(InputError, match="limit"):
        await catalog_service.search_products(limit=21)
    with pytest.raises(InputError, match="limit"):
        await catalog_service.search_products(limit=0)
    with pytest.raises(InputError, match="status"):
        await catalog_service.search_products(status="deleted")  # type: ignore[arg-type]


async def test_search_products_normalizes_control_chars_and_rejects_long_query(
    catalog_service: CatalogService,
) -> None:
    result = await catalog_service.search_products(query="fleece\n\thoodie")
    assert result["query"] == "fleece hoodie"
    assert result["effective_query"] == "status:active AND (fleece hoodie)"
    with pytest.raises(InputError, match="at most 200"):
        await catalog_service.search_products(query="x" * 201)
    with pytest.raises(InputError, match="cursor"):
        await catalog_service.search_products(cursor="not valid!")


# ---------------------------------------------------------------------------
# get_product
# ---------------------------------------------------------------------------


async def test_get_product_by_numeric_id_shape(catalog_service: CatalogService) -> None:
    result = await catalog_service.get_product(product_id="1001")

    assert result["currency"] == "USD"
    product = result["product"]
    assert product["id"] == "gid://shopify/Product/1001"
    assert product["title"] == "Trailhead Fleece Hoodie"
    assert product["handle"] == "trailhead-fleece-hoodie"
    assert product["status"] == "ACTIVE"
    assert product["created_at"] == "2026-08-12T14:05:00Z"
    assert product["updated_at"] == "2026-11-02T09:30:00Z"
    assert product["published_at"] == "2026-08-12T14:10:00Z"
    assert product["total_inventory"] == 19
    assert product["tracks_inventory"] is True
    assert product["variants_total"] == 4
    assert product["variants_truncated"] is False
    assert product["url"] == "https://demo-store.myshopify.com/products/trailhead-fleece-hoodie"
    assert product["image"]["alt_text"] == "Charcoal fleece hoodie on a wooden bench"
    assert [image["url"] for image in product["images"]] == [
        "https://cdn.example.com/demo/trailhead-fleece-hoodie-front.jpg",
        "https://cdn.example.com/demo/trailhead-fleece-hoodie-detail.jpg",
    ]
    assert product["options"] == [
        {"name": "Size", "values": ["Small", "Medium", "Large", "X-Large"]},
        {"name": "Color", "values": ["Charcoal"]},
    ]
    variants = {variant["sku"]: variant for variant in product["variants"]}
    small = variants["HOODIE-CHAR-S"]
    assert small["options"] == {"Size": "Small", "Color": "Charcoal"}
    assert small["inventory_item_id"] == "gid://shopify/InventoryItem/2001"
    assert small["stock_status"] == "in_stock"
    assert variants["HOODIE-CHAR-M"]["stock_status"] == "in_stock"
    assert variants["HOODIE-CHAR-L"]["stock_status"] == "backorder"
    assert variants["HOODIE-CHAR-XL"]["stock_status"] == "out_of_stock"


async def test_get_product_by_handle_and_storefront_url(catalog_service: CatalogService) -> None:
    by_handle = await catalog_service.get_product(handle="Ridgeline-Insulated-Bottle")
    assert by_handle["product"]["id"] == "gid://shopify/Product/1002"
    assert by_handle["product"]["options"] == [
        {"name": "Size", "values": ["750ml", "1L"]},
        {"name": "Color", "values": ["Sage"]},
    ]

    by_url = await catalog_service.get_product(
        handle="https://demo-store.myshopify.com/products/cedar-camp-mug?variant=2020"
    )
    product = by_url["product"]
    assert product["id"] == "gid://shopify/Product/1003"
    assert product["variants"][0]["sku"] == "MUG-CEDAR-350"
    assert product["variants"][0]["inventory_tracked"] is False
    assert product["variants"][0]["stock_status"] == "not_tracked"
    assert product["variants"][0]["inventory_quantity"] is None


async def test_get_product_draft_has_no_storefront_url_or_images(catalog_service: CatalogService) -> None:
    result = await catalog_service.get_product(handle="winter-traction-spikes")
    product = result["product"]
    assert product["status"] == "DRAFT"
    assert product["url"] is None
    assert product["image"] is None
    assert product["images"] == []
    assert product["published_at"] is None
    assert product["variants"][0]["sku"] == "SPIKES-STD"


async def test_get_product_gid_and_errors(catalog_service: CatalogService) -> None:
    by_gid = await catalog_service.get_product(product_id="gid://shopify/Product/1004")
    assert by_gid["product"]["title"] == "Alpine Daypack 22L"
    assert [variant["sku"] for variant in by_gid["product"]["variants"]] == ["PACK-SLATE-22", "PACK-OCHRE-22"]

    with pytest.raises(NotFoundError, match="No product found for product_id=gid://shopify/Product/9999"):
        await catalog_service.get_product(product_id="9999")
    with pytest.raises(NotFoundError, match="No product found for handle=missing-product"):
        await catalog_service.get_product(handle="missing-product")
    with pytest.raises(InputError, match="product_id or a handle"):
        await catalog_service.get_product()
    with pytest.raises(InputError, match="not both"):
        await catalog_service.get_product(product_id="1001", handle="trailhead-fleece-hoodie")
    with pytest.raises(InputError, match="product_id"):
        await catalog_service.get_product(product_id="not-an-id")
    with pytest.raises(InputError, match="handle"):
        await catalog_service.get_product(handle="bad handle")


# ---------------------------------------------------------------------------
# get_inventory
# ---------------------------------------------------------------------------


async def test_get_inventory_by_sku(catalog_service: CatalogService) -> None:
    result = await catalog_service.get_inventory(sku="HOODIE-CHAR-S")

    assert result["currency"] == "USD"
    assert result["lookup"] == {"by": "sku", "value": "HOODIE-CHAR-S"}
    assert result["location_filter"] is None
    assert result["match_count"] == 1
    assert result["has_more"] is False
    assert result["next_cursor"] is None
    assert result["inventory_levels_matched"] == 2
    assert "message" not in result

    variant = result["variants"][0]
    assert variant["variant_id"] == "gid://shopify/ProductVariant/2001"
    assert variant["variant_title"] == "Small / Charcoal"
    assert variant["sku"] == "HOODIE-CHAR-S"
    assert variant["product_id"] == "gid://shopify/Product/1001"
    assert variant["product_title"] == "Trailhead Fleece Hoodie"
    assert variant["product_handle"] == "trailhead-fleece-hoodie"
    assert variant["product_status"] == "ACTIVE"
    assert variant["price"] == "68.00"
    assert variant["compare_at_price"] == "80.00"
    assert variant["options"] == {"Size": "Small", "Color": "Charcoal"}
    assert variant["available_for_sale"] is True
    assert variant["stock_status"] == "in_stock"
    assert variant["inventory_tracked"] is True
    assert variant["inventory_policy"] == "DENY"
    assert variant["inventory_quantity"] == 17
    assert variant["sellable_online_quantity"] == 17
    assert variant["inventory_item_id"] == "gid://shopify/InventoryItem/2001"
    assert variant["locations_total"] == 2
    assert variant["locations_truncated"] is False
    assert variant["inventory_levels_shown"] == 2
    assert variant["inventory_levels"] == [
        {
            "location_id": "gid://shopify/Location/1",
            "location_name": "Warehouse",
            "available": 14,
            "on_hand": 18,
            "committed": 4,
            "incoming": 20,
        },
        {
            "location_id": "gid://shopify/Location/2",
            "location_name": "Downtown Flagship",
            "available": 3,
            "on_hand": 4,
            "committed": 1,
            "incoming": 0,
        },
    ]


@pytest.mark.parametrize(
    ("sku", "status", "policy", "quantity", "available", "levels"),
    [
        ("HOODIE-CHAR-M", "in_stock", "DENY", 2, True, 2),
        ("HOODIE-CHAR-L", "backorder", "CONTINUE", 0, True, 2),
        ("HOODIE-CHAR-XL", "out_of_stock", "DENY", 0, False, 2),
        ("MUG-CEDAR-350", "not_tracked", "DENY", None, True, 0),
        ("HOODIE-CHAR-S", "in_stock", "DENY", 17, True, 2),
    ],
)
async def test_get_inventory_stock_status_variants(
    catalog_service: CatalogService,
    sku: str,
    status: str,
    policy: str,
    quantity: int | None,
    available: bool,
    levels: int,
) -> None:
    result = await catalog_service.get_inventory(sku=f"  {sku}  ")
    variant = result["variants"][0]
    assert variant["stock_status"] == status
    assert variant["inventory_policy"] == policy
    assert variant["inventory_quantity"] == quantity
    assert variant["available_for_sale"] is available
    assert len(variant["inventory_levels"]) == levels
    assert result["lookup"]["value"] == sku


async def test_get_inventory_unknown_sku_is_empty_result_not_error(catalog_service: CatalogService) -> None:
    result = await catalog_service.get_inventory(sku="hoodie-char-s")  # case mismatch
    assert result["match_count"] == 0
    assert result["variants"] == []
    assert result["inventory_levels_matched"] == 0
    assert "No product variants matched SKU" in result["message"]

    quotes = await catalog_service.get_inventory(sku='A"B\\C')
    assert quotes["match_count"] == 0
    assert "No product variants matched SKU" in quotes["message"]


async def test_get_inventory_by_variant_id(catalog_service: CatalogService) -> None:
    result = await catalog_service.get_inventory(variant_id="2002")
    assert result["lookup"] == {"by": "variant_id", "value": "gid://shopify/ProductVariant/2002"}
    assert result["match_count"] == 1
    assert result["has_more"] is False
    variant = result["variants"][0]
    assert variant["sku"] == "HOODIE-CHAR-M"
    assert variant["stock_status"] == "in_stock"
    assert variant["inventory_quantity"] == 2
    assert len(variant["inventory_levels"]) == 2

    bo = await catalog_service.get_inventory(variant_id="gid://shopify/ProductVariant/2003")
    assert bo["variants"][0]["stock_status"] == "backorder"

    with pytest.raises(NotFoundError, match="No product variant found"):
        await catalog_service.get_inventory(variant_id="999999")
    with pytest.raises(InputError, match="cursor is only supported"):
        await catalog_service.get_inventory(variant_id="2002", cursor="cursor:1")
    with pytest.raises(InputError, match="variant_id"):
        await catalog_service.get_inventory(variant_id="gid://shopify/Product/2002")


async def test_get_inventory_by_product_id(catalog_service: CatalogService) -> None:
    result = await catalog_service.get_inventory(product_id="1002")
    assert result["lookup"] == {"by": "product_id", "value": "gid://shopify/Product/1002"}
    assert result["match_count"] == 2
    assert result["has_more"] is False
    assert result["inventory_levels_matched"] == 4
    first, second = result["variants"]
    assert first["variant_id"] == "gid://shopify/ProductVariant/2010"
    assert first["sku"] == "BOTTLE-750-SAGE"
    assert first["stock_status"] == "in_stock"
    assert first["inventory_quantity"] == 48
    assert second["variant_id"] == "gid://shopify/ProductVariant/2011"
    assert second["sku"] == "BOTTLE-1000-SAGE"
    assert second["stock_status"] == "out_of_stock"
    assert second["available_for_sale"] is False
    assert second["inventory_quantity"] == 0

    with pytest.raises(NotFoundError, match="No product found with product_id"):
        await catalog_service.get_inventory(product_id="9999")
    with pytest.raises(InputError, match="product_id"):
        await catalog_service.get_inventory(product_id="bad id")


async def test_get_inventory_product_pagination(catalog_service: CatalogService) -> None:
    first = await catalog_service.get_inventory(product_id="1002", limit=1)
    assert first["match_count"] == 1
    assert first["has_more"] is True
    assert first["next_cursor"] == "cursor:1"
    assert first["variants"][0]["sku"] == "BOTTLE-750-SAGE"

    second = await catalog_service.get_inventory(product_id="1002", limit=1, cursor=first["next_cursor"])
    assert second["match_count"] == 1
    assert second["has_more"] is False
    assert second["next_cursor"] is None
    assert second["variants"][0]["sku"] == "BOTTLE-1000-SAGE"


async def test_get_inventory_sku_pagination_when_multiple_variants_share_sku(
    mock_shopify: MockShopifyServer,
) -> None:
    bottle = next(p for p in mock_shopify.state.catalog["products"] if p["id"].endswith("/1002"))
    bottle["variants"][1]["sku"] = "BOTTLE-750-SAGE"
    client = ShopifyClient(static_settings(mock_shopify))
    try:
        service = CatalogService(client)
        first = await service.get_inventory(sku="BOTTLE-750-SAGE", limit=1)
        assert first["match_count"] == 1
        assert first["has_more"] is True
        assert first["next_cursor"] == "cursor:1"
        second = await service.get_inventory(sku="BOTTLE-750-SAGE", limit=1, cursor=first["next_cursor"])
        assert second["match_count"] == 1
        assert second["has_more"] is False
        assert {first["variants"][0]["variant_id"], second["variants"][0]["variant_id"]} == {
            "gid://shopify/ProductVariant/2010",
            "gid://shopify/ProductVariant/2011",
        }
        assert second["variants"][0]["inventory_quantity"] == 0
    finally:
        await client.aclose()


async def test_get_inventory_location_filter(catalog_service: CatalogService) -> None:
    downtown = await catalog_service.get_inventory(sku="HOODIE-CHAR-S", location_id="2")
    assert downtown["location_filter"] == "gid://shopify/Location/2"
    assert downtown["inventory_levels_matched"] == 1
    variant = downtown["variants"][0]
    # Summary totals still cover every location...
    assert variant["inventory_quantity"] == 17
    assert variant["locations_total"] == 2
    # ...while inventory_levels is filtered to the requested location.
    assert variant["inventory_levels_shown"] == 1
    assert variant["inventory_levels"] == [
        {
            "location_id": "gid://shopify/Location/2",
            "location_name": "Downtown Flagship",
            "available": 3,
            "on_hand": 4,
            "committed": 1,
            "incoming": 0,
        }
    ]

    warehouse = await catalog_service.get_inventory(
        variant_id="2001", location_id="gid://shopify/Location/1"
    )
    assert warehouse["variants"][0]["inventory_levels"][0]["available"] == 14
    assert warehouse["variants"][0]["inventory_quantity"] == 17

    unmatched = await catalog_service.get_inventory(sku="HOODIE-CHAR-S", location_id="gid://shopify/Location/3")
    assert unmatched["match_count"] == 1
    assert unmatched["inventory_levels_matched"] == 0
    assert unmatched["variants"][0]["inventory_levels"] == []
    assert unmatched["variants"][0]["inventory_quantity"] == 17
    assert "No inventory levels matched location_filter" in unmatched["message"]
    assert "list_locations" in unmatched["message"]

    # Untracked variants have no levels, so a location filter "matches" nothing
    # without there being anything wrong.
    untracked = await catalog_service.get_inventory(sku="MUG-CEDAR-350", location_id="1")
    assert untracked["inventory_levels_matched"] == 0
    assert untracked["variants"][0]["inventory_levels"] == []
    assert "message" not in untracked

    with pytest.raises(InputError, match="location_id"):
        await catalog_service.get_inventory(sku="HOODIE-CHAR-S", location_id="warehouse")


async def test_get_inventory_selector_validation(catalog_service: CatalogService) -> None:
    with pytest.raises(InputError, match="exactly one"):
        await catalog_service.get_inventory()
    with pytest.raises(InputError, match="only one"):
        await catalog_service.get_inventory(sku="A", variant_id="1")
    with pytest.raises(InputError, match="only one"):
        await catalog_service.get_inventory(sku="A", product_id="1")
    with pytest.raises(InputError, match="only one"):
        await catalog_service.get_inventory(variant_id="1", product_id="1")
    with pytest.raises(InputError, match="limit"):
        await catalog_service.get_inventory(sku="A", limit=11)
    with pytest.raises(InputError, match="cursor"):
        await catalog_service.get_inventory(sku="A", cursor="bad cursor")
    with pytest.raises(InputError, match="at most 100"):
        await catalog_service.get_inventory(sku="x" * 101)
    # Whitespace-only strings count as "not provided".
    with pytest.raises(InputError, match="exactly one"):
        await catalog_service.get_inventory(sku="   ")


async def test_get_inventory_truncates_locations_beyond_ten(mock_shopify: MockShopifyServer) -> None:
    catalog = mock_shopify.state.catalog
    hoodie = next(p for p in catalog["products"] if p["id"].endswith("/1001"))
    small = next(v for v in hoodie["variants"] if v["sku"] == "HOODIE-CHAR-S")
    extra_ids: list[str] = []
    for index in range(12):
        location_id = f"gid://shopify/Location/{100 + index}"
        extra_ids.append(location_id)
        location = {
            "id": location_id,
            "name": f"Extra Location {index + 1}",
            "isActive": True,
            "fulfillsOnlineOrders": index % 2 == 0,
            "hasActiveInventory": True,
            "shipsInventory": True,
            "isFulfillmentService": False,
            "address": {
                "address1": f"{index + 1} Test Ave",
                "address2": None,
                "city": "Bend",
                "province": "Oregon",
                "provinceCode": "OR",
                "country": "United States",
                "countryCode": "US",
                "zip": "97701",
            },
        }
        catalog["locations"].append(location)
        mock_shopify.state.locations_by_id[location_id] = location
        small["levels"][location_id] = {"available": 0, "on_hand": 0, "committed": 0, "incoming": 0}

    client = ShopifyClient(static_settings(mock_shopify))
    try:
        service = CatalogService(client)
        result = await service.get_inventory(sku="HOODIE-CHAR-S")
        variant = result["variants"][0]
        assert variant["locations_total"] == 14
        assert variant["locations_truncated"] is True
        assert variant["inventory_levels_shown"] == 10
        assert len(variant["inventory_levels"]) == 10
        assert result["inventory_levels_matched"] == 10
        # locationsCount covers all locations; the returned levels only cover 10.
        returned_ids = {level["location_id"] for level in variant["inventory_levels"]}
        assert extra_ids[-1] not in returned_ids

        truncated_filter = await service.get_inventory(sku="HOODIE-CHAR-S", location_id=extra_ids[-1])
        assert truncated_filter["inventory_levels_matched"] == 0
        assert truncated_filter["variants"][0]["locations_truncated"] is True
        assert "not returned for at least one variant" in truncated_filter["message"]
    finally:
        await client.aclose()


# ---------------------------------------------------------------------------
# list_locations
# ---------------------------------------------------------------------------


async def test_list_locations(catalog_service: CatalogService) -> None:
    result = await catalog_service.list_locations()
    assert result["count"] == 2
    assert result["has_more"] is False
    assert result["next_cursor"] is None
    warehouse, downtown = result["locations"]
    assert warehouse == {
        "id": "gid://shopify/Location/1",
        "name": "Warehouse",
        "is_active": True,
        "fulfills_online_orders": True,
        "has_active_inventory": True,
        "ships_inventory": True,
        "is_fulfillment_service": False,
        "address": {
            "address1": "100 Distribution Way",
            "address2": None,
            "city": "Bend",
            "province": "Oregon",
            "province_code": "OR",
            "country": "United States",
            "country_code": "US",
            "zip": "97701",
        },
    }
    assert downtown["id"] == "gid://shopify/Location/2"
    assert downtown["name"] == "Downtown Flagship"
    assert downtown["ships_inventory"] is False
    assert downtown["address"]["address2"] == "Suite 2"


async def test_list_locations_pagination_and_validation(catalog_service: CatalogService) -> None:
    first = await catalog_service.list_locations(limit=1)
    assert first["count"] == 1
    assert first["has_more"] is True
    assert first["next_cursor"] == "cursor:1"
    second = await catalog_service.list_locations(limit=1, cursor=first["next_cursor"])
    assert second["count"] == 1
    assert second["has_more"] is False
    assert second["locations"][0]["name"] == "Downtown Flagship"

    with pytest.raises(InputError, match="limit"):
        await catalog_service.list_locations(limit=51)
    with pytest.raises(InputError, match="cursor"):
        await catalog_service.list_locations(cursor="bad cursor")


# ---------------------------------------------------------------------------
# health_check
# ---------------------------------------------------------------------------


async def test_health_check_static_token_success(mock_shopify: MockShopifyServer) -> None:
    settings = static_settings(mock_shopify)
    client = ShopifyClient(settings)
    try:
        report = await CatalogService(client).health_check()
    finally:
        await client.aclose()
    assert report["ok"] is True
    assert report["auth_mode"] == "static_token"
    assert report["shop_domain"] == "demo-store.myshopify.com"
    assert report["graphql_url"] == f"{mock_shopify.base_url}/admin/api/2026-10/graphql.json"
    assert report["shop"] == {
        "name": "Demo Outdoor Supply",
        "myshopify_domain": "demo-store.myshopify.com",
        "currency": "USD",
    }
    assert report["granted_scopes"] == ["read_products", "read_inventory"]
    assert report["missing_scopes"] == []
    assert report["errors"] == []
    for key in ("config", "identity", "scopes", "products", "locations"):
        assert report["checks"][key]["ok"] is True, key
    assert "1 active location" in report["checks"]["locations"]["detail"]
    serialized = json.dumps(report)
    assert mock_shopify.access_token not in serialized


async def test_health_check_client_credentials_success(mock_shopify: MockShopifyServer) -> None:
    settings = client_credentials_settings(mock_shopify)
    client = ShopifyClient(settings)
    try:
        report = await CatalogService(client).health_check()
    finally:
        await client.aclose()
    assert report["ok"] is True
    assert report["auth_mode"] == "client_credentials"
    assert mock_shopify.client_secret not in json.dumps(report)


async def test_health_check_bad_token_fails_without_leaking_secret(mock_shopify: MockShopifyServer) -> None:
    settings = static_settings(mock_shopify, SHOPIFY_ADMIN_ACCESS_TOKEN="shpat_wrong_secret_token")
    client = ShopifyClient(settings)
    try:
        report = await CatalogService(client).health_check()
    finally:
        await client.aclose()
    assert report["ok"] is False
    assert report["checks"]["config"]["ok"] is True
    assert report["checks"]["identity"]["ok"] is False
    assert "rejected the access token" in report["checks"]["identity"]["detail"]
    assert report["errors"]
    assert "shpat_wrong_secret_token" not in json.dumps(report)


async def test_health_check_missing_config(mock_shopify: MockShopifyServer) -> None:
    settings = static_settings(mock_shopify, SHOPIFY_SHOP="", SHOPIFY_ADMIN_ACCESS_TOKEN="")
    client = ShopifyClient(settings)
    try:
        report = await CatalogService(client).health_check()
    finally:
        await client.aclose()
    assert report["ok"] is False
    assert report["checks"]["config"]["ok"] is False
    assert "doctor" in report["checks"]["config"]["detail"]
    assert report["shop"] is None
    assert report["granted_scopes"] is None


async def test_health_check_missing_scopes_fails(mock_shopify: MockShopifyServer) -> None:
    mock_shopify.state.scopes = ["read_products"]
    settings = static_settings(mock_shopify)
    client = ShopifyClient(settings)
    try:
        report = await CatalogService(client).health_check()
    finally:
        await client.aclose()
    assert report["ok"] is False
    assert report["granted_scopes"] == ["read_products"]
    assert report["missing_scopes"] == ["read_inventory"]
    assert report["checks"]["scopes"]["ok"] is False
    assert "read_inventory" in report["checks"]["scopes"]["detail"]
    assert report["checks"]["identity"]["ok"] is True
    assert report["checks"]["products"]["ok"] is True


class _FakeClient:
    def __init__(self, settings: Any, *, fail: set[str]) -> None:
        self.settings = settings
        self.fail = fail
        self.operations: list[str] = []

    async def query(self, operation_name: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        self.operations.append(operation_name)
        if operation_name in self.fail:
            raise ShopifyAPIError(f"{operation_name} failed")
        if operation_name == "CheckShop":
            return {"shop": {"name": "Fake", "myshopifyDomain": "fake.myshopify.com", "currencyCode": "USD"}}
        if operation_name == "CheckScopes":
            return {"currentAppInstallation": {"accessScopes": [{"handle": "read_products"}, {"handle": "read_inventory"}]}}
        if operation_name == "CheckProducts":
            return {"products": {"nodes": [{"id": "gid://shopify/Product/1"}], "pageInfo": {"hasNextPage": False}}}
        if operation_name == "CheckLocations":
            return {"locations": {"nodes": [{"id": "gid://shopify/Location/1"}], "pageInfo": {"hasNextPage": False}}}
        raise AssertionError(operation_name)


async def test_health_check_scope_listing_failure_is_a_warning_not_fatal(mock_shopify: MockShopifyServer) -> None:
    fake = _FakeClient(static_settings(mock_shopify), fail={"CheckScopes"})
    report = await CatalogService(fake).health_check()  # type: ignore[arg-type]
    assert report["ok"] is True
    assert report["checks"]["identity"]["ok"] is True
    assert report["checks"]["scopes"]["ok"] is False
    assert "Could not list granted scopes" in report["checks"]["scopes"]["detail"]
    assert report["missing_scopes"] == []
    assert fake.operations == ["CheckShop", "CheckScopes", "CheckProducts", "CheckLocations"]


@pytest.mark.parametrize("failing", ["CheckProducts", "CheckLocations"])
async def test_health_check_product_or_location_failure_not_ready(
    mock_shopify: MockShopifyServer, failing: str
) -> None:
    fake = _FakeClient(static_settings(mock_shopify), fail={failing})
    report = await CatalogService(fake).health_check()  # type: ignore[arg-type]
    assert report["ok"] is False
    key = "products" if failing == "CheckProducts" else "locations"
    assert report["checks"][key]["ok"] is False
    assert report["errors"] == [f"{failing} failed"]
    assert report["checks"]["identity"]["ok"] is True


async def test_health_check_empty_store_reports_ok(mock_shopify: MockShopifyServer) -> None:
    mock_shopify.state.catalog["products"] = []
    mock_shopify.state.catalog["locations"] = []
    client = ShopifyClient(static_settings(mock_shopify))
    try:
        report = await CatalogService(client).health_check()
    finally:
        await client.aclose()
    assert report["ok"] is True
    assert report["checks"]["products"]["ok"] is True
    assert "no products yet" in report["checks"]["products"]["detail"]
    assert report["checks"]["locations"]["ok"] is True
    assert "no active locations" in report["checks"]["locations"]["detail"]


def test_service_module_exposes_expected_limits() -> None:
    assert service_module.SEARCH_DEFAULT_LIMIT == 10
    assert service_module.SEARCH_MAX_LIMIT == 20
    assert service_module.INVENTORY_DEFAULT_LIMIT == 10
    assert service_module.INVENTORY_MAX_LIMIT == 10
    assert service_module.LOCATIONS_DEFAULT_LIMIT == 25
    assert service_module.LOCATIONS_MAX_LIMIT == 50
