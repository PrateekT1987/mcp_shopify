"""Synthetic catalog used by the local demo and the test-suite.

None of this is real store data. URLs use reserved example domains.
"""

from __future__ import annotations

import copy
from typing import Any

WAREHOUSE = "gid://shopify/Location/1"
DOWNTOWN = "gid://shopify/Location/2"
POPUP = "gid://shopify/Location/3"

_DEMO_CATALOG: dict[str, Any] = {
    "shop": {
        "name": "Demo Outdoor Supply",
        "myshopifyDomain": "demo-store.myshopify.com",
        "currencyCode": "USD",
    },
    "locations": [
        {
            "id": WAREHOUSE,
            "name": "Warehouse",
            "isActive": True,
            "fulfillsOnlineOrders": True,
            "hasActiveInventory": True,
            "shipsInventory": True,
            "isFulfillmentService": False,
            "address": {
                "address1": "100 Distribution Way",
                "address2": None,
                "city": "Bend",
                "province": "Oregon",
                "provinceCode": "OR",
                "country": "United States",
                "countryCode": "US",
                "zip": "97701",
            },
        },
        {
            "id": DOWNTOWN,
            "name": "Downtown Flagship",
            "isActive": True,
            "fulfillsOnlineOrders": True,
            "hasActiveInventory": True,
            "shipsInventory": False,
            "isFulfillmentService": False,
            "address": {
                "address1": "42 Main Street",
                "address2": "Suite 2",
                "city": "Bend",
                "province": "Oregon",
                "provinceCode": "OR",
                "country": "United States",
                "countryCode": "US",
                "zip": "97703",
            },
        },
        {
            "id": POPUP,
            "name": "Summer Pop-up (closed)",
            "isActive": False,
            "fulfillsOnlineOrders": False,
            "hasActiveInventory": False,
            "shipsInventory": False,
            "isFulfillmentService": False,
            "address": {
                "address1": "7 Riverfront Plaza",
                "address2": None,
                "city": "Bend",
                "province": "Oregon",
                "provinceCode": "OR",
                "country": "United States",
                "countryCode": "US",
                "zip": "97701",
            },
        },
    ],
    "products": [
        {
            "id": "gid://shopify/Product/1001",
            "title": "Trailhead Fleece Hoodie",
            "handle": "trailhead-fleece-hoodie",
            "status": "ACTIVE",
            "vendor": "Northwind Supply",
            "product_type": "Outerwear",
            "tags": ["hoodie", "fleece", "winter", "layering"],
            "description": (
                "A midweight recycled-fleece hoodie for cool mornings on the trail. Brushed interior, "
                "zip hand pockets, and a three-panel hood that layers under a rain shell."
            ),
            "online_store_url": "https://demo-store.myshopify.com/products/trailhead-fleece-hoodie",
            "created_at": "2026-08-12T14:05:00Z",
            "updated_at": "2026-11-02T09:30:00Z",
            "published_at": "2026-08-12T14:10:00Z",
            "images": [
                {
                    "url": "https://cdn.example.com/demo/trailhead-fleece-hoodie-front.jpg",
                    "alt_text": "Charcoal fleece hoodie on a wooden bench",
                    "width": 1200,
                    "height": 1200,
                },
                {
                    "url": "https://cdn.example.com/demo/trailhead-fleece-hoodie-detail.jpg",
                    "alt_text": "Close-up of the brushed fleece interior",
                    "width": 1200,
                    "height": 1200,
                },
            ],
            "options": ["Size", "Color"],
            "variants": [
                {
                    "id": "gid://shopify/ProductVariant/2001",
                    "title": "Small / Charcoal",
                    "sku": "HOODIE-CHAR-S",
                    "price": "68.00",
                    "compare_at_price": "80.00",
                    "options": [{"name": "Size", "value": "Small"}, {"name": "Color", "value": "Charcoal"}],
                    "inventory_policy": "DENY",
                    "tracked": True,
                    "levels": {
                        WAREHOUSE: {"available": 14, "on_hand": 18, "committed": 4, "incoming": 20},
                        DOWNTOWN: {"available": 3, "on_hand": 4, "committed": 1, "incoming": 0},
                    },
                },
                {
                    "id": "gid://shopify/ProductVariant/2002",
                    "title": "Medium / Charcoal",
                    "sku": "HOODIE-CHAR-M",
                    "price": "68.00",
                    "compare_at_price": "80.00",
                    "options": [{"name": "Size", "value": "Medium"}, {"name": "Color", "value": "Charcoal"}],
                    "inventory_policy": "DENY",
                    "tracked": True,
                    "levels": {
                        WAREHOUSE: {"available": 0, "on_hand": 0, "committed": 0, "incoming": 12},
                        DOWNTOWN: {"available": 2, "on_hand": 2, "committed": 0, "incoming": 0},
                    },
                },
                {
                    "id": "gid://shopify/ProductVariant/2003",
                    "title": "Large / Charcoal",
                    "sku": "HOODIE-CHAR-L",
                    "price": "68.00",
                    "compare_at_price": "80.00",
                    "options": [{"name": "Size", "value": "Large"}, {"name": "Color", "value": "Charcoal"}],
                    "inventory_policy": "CONTINUE",
                    "tracked": True,
                    "levels": {
                        WAREHOUSE: {"available": 0, "on_hand": 0, "committed": 0, "incoming": 0},
                        DOWNTOWN: {"available": 0, "on_hand": 0, "committed": 0, "incoming": 0},
                    },
                },
                {
                    "id": "gid://shopify/ProductVariant/2004",
                    "title": "X-Large / Charcoal",
                    "sku": "HOODIE-CHAR-XL",
                    "price": "68.00",
                    "compare_at_price": "80.00",
                    "options": [{"name": "Size", "value": "X-Large"}, {"name": "Color", "value": "Charcoal"}],
                    "inventory_policy": "DENY",
                    "tracked": True,
                    "levels": {
                        WAREHOUSE: {"available": 0, "on_hand": 0, "committed": 0, "incoming": 0},
                        DOWNTOWN: {"available": 0, "on_hand": 0, "committed": 0, "incoming": 0},
                    },
                },
            ],
        },
        {
            "id": "gid://shopify/Product/1002",
            "title": "Ridgeline Insulated Bottle",
            "handle": "ridgeline-insulated-bottle",
            "status": "ACTIVE",
            "vendor": "Northwind Supply",
            "product_type": "Drinkware",
            "tags": ["bottle", "hydration", "insulated"],
            "description": (
                "Double-wall vacuum insulated stainless steel bottle that keeps drinks cold for 24 hours "
                "or hot for 12. Leakproof lid with a hinged carry loop."
            ),
            "online_store_url": "https://demo-store.myshopify.com/products/ridgeline-insulated-bottle",
            "created_at": "2026-07-01T10:00:00Z",
            "updated_at": "2026-10-20T16:45:00Z",
            "published_at": "2026-07-01T10:05:00Z",
            "images": [
                {
                    "url": "https://cdn.example.com/demo/ridgeline-insulated-bottle.jpg",
                    "alt_text": "Sage green insulated bottle on a granite rock",
                    "width": 1200,
                    "height": 1200,
                }
            ],
            "options": ["Size", "Color"],
            "variants": [
                {
                    "id": "gid://shopify/ProductVariant/2010",
                    "title": "750ml / Sage",
                    "sku": "BOTTLE-750-SAGE",
                    "price": "32.00",
                    "compare_at_price": None,
                    "options": [{"name": "Size", "value": "750ml"}, {"name": "Color", "value": "Sage"}],
                    "inventory_policy": "DENY",
                    "tracked": True,
                    "levels": {
                        WAREHOUSE: {"available": 42, "on_hand": 50, "committed": 8, "incoming": 0},
                        DOWNTOWN: {"available": 6, "on_hand": 8, "committed": 2, "incoming": 0},
                    },
                },
                {
                    "id": "gid://shopify/ProductVariant/2011",
                    "title": "1L / Sage",
                    "sku": "BOTTLE-1000-SAGE",
                    "price": "36.00",
                    "compare_at_price": "40.00",
                    "options": [{"name": "Size", "value": "1L"}, {"name": "Color", "value": "Sage"}],
                    "inventory_policy": "DENY",
                    "tracked": True,
                    "levels": {
                        WAREHOUSE: {"available": 0, "on_hand": 0, "committed": 0, "incoming": 0},
                        DOWNTOWN: {"available": 0, "on_hand": 0, "committed": 0, "incoming": 0},
                    },
                },
            ],
        },
        {
            "id": "gid://shopify/Product/1003",
            "title": "Cedar Camp Mug",
            "handle": "cedar-camp-mug",
            "status": "ACTIVE",
            "vendor": "Cedar & Co",
            "product_type": "Drinkware",
            "tags": ["mug", "camp", "enamel"],
            "description": "A lightweight enamel camp mug with a rolled rim. Made to order in small batches.",
            "online_store_url": "https://demo-store.myshopify.com/products/cedar-camp-mug",
            "created_at": "2026-09-05T08:15:00Z",
            "updated_at": "2026-09-05T08:15:00Z",
            "published_at": "2026-09-06T09:00:00Z",
            "images": [
                {
                    "url": "https://cdn.example.com/demo/cedar-camp-mug.jpg",
                    "alt_text": "Cream enamel camp mug with a cedar-green rim",
                    "width": 1200,
                    "height": 1200,
                }
            ],
            "options": ["Size"],
            "variants": [
                {
                    "id": "gid://shopify/ProductVariant/2020",
                    "title": "350ml",
                    "sku": "MUG-CEDAR-350",
                    "price": "18.50",
                    "compare_at_price": None,
                    "options": [{"name": "Size", "value": "350ml"}],
                    "inventory_policy": "DENY",
                    "tracked": False,
                    "levels": {},
                }
            ],
        },
        {
            "id": "gid://shopify/Product/1004",
            "title": "Alpine Daypack 22L",
            "handle": "alpine-daypack-22l",
            "status": "ACTIVE",
            "vendor": "Summit Works",
            "product_type": "Bags",
            "tags": ["pack", "daypack", "hiking"],
            "description": (
                "A 22-litre daypack with a padded laptop sleeve, stretch side pockets, and a breathable "
                "back panel. Light enough for summit days, tough enough for daily commutes."
            ),
            "online_store_url": "https://demo-store.myshopify.com/products/alpine-daypack-22l",
            "created_at": "2026-06-18T12:00:00Z",
            "updated_at": "2026-11-15T11:20:00Z",
            "published_at": "2026-06-18T12:05:00Z",
            "images": [
                {
                    "url": "https://cdn.example.com/demo/alpine-daypack-slate.jpg",
                    "alt_text": "Slate blue 22 litre daypack propped against a pine tree",
                    "width": 1200,
                    "height": 1200,
                }
            ],
            "options": ["Color", "Capacity"],
            "variants": [
                {
                    "id": "gid://shopify/ProductVariant/2030",
                    "title": "Slate / 22L",
                    "sku": "PACK-SLATE-22",
                    "price": "94.00",
                    "compare_at_price": None,
                    "options": [{"name": "Color", "value": "Slate"}, {"name": "Capacity", "value": "22L"}],
                    "inventory_policy": "DENY",
                    "tracked": True,
                    "levels": {
                        WAREHOUSE: {"available": 7, "on_hand": 9, "committed": 2, "incoming": 0},
                        DOWNTOWN: {"available": 1, "on_hand": 1, "committed": 0, "incoming": 0},
                    },
                },
                {
                    "id": "gid://shopify/ProductVariant/2031",
                    "title": "Ochre / 22L",
                    "sku": "PACK-OCHRE-22",
                    "price": "94.00",
                    "compare_at_price": "110.00",
                    "options": [{"name": "Color", "value": "Ochre"}, {"name": "Capacity", "value": "22L"}],
                    "inventory_policy": "DENY",
                    "tracked": True,
                    "levels": {
                        WAREHOUSE: {"available": 0, "on_hand": 0, "committed": 0, "incoming": 0},
                        DOWNTOWN: {"available": 4, "on_hand": 4, "committed": 0, "incoming": 0},
                    },
                },
            ],
        },
        {
            "id": "gid://shopify/Product/1005",
            "title": "Winter Traction Spikes (Coming Soon)",
            "handle": "winter-traction-spikes",
            "status": "DRAFT",
            "vendor": "Summit Works",
            "product_type": "Accessories",
            "tags": ["winter", "traction", "ice"],
            "description": "Draft product: removable stainless steel traction spikes for icy trail runs.",
            "online_store_url": None,
            "created_at": "2026-11-20T09:00:00Z",
            "updated_at": "2026-12-01T10:00:00Z",
            "published_at": None,
            "images": [],
            "options": ["Size"],
            "variants": [
                {
                    "id": "gid://shopify/ProductVariant/2040",
                    "title": "One Size",
                    "sku": "SPIKES-STD",
                    "price": "24.00",
                    "compare_at_price": None,
                    "options": [{"name": "Size", "value": "One Size"}],
                    "inventory_policy": "DENY",
                    "tracked": True,
                    "levels": {
                        WAREHOUSE: {"available": 30, "on_hand": 30, "committed": 0, "incoming": 0},
                    },
                }
            ],
        },
    ],
}

REQUIRED_SCOPES = ["read_products", "read_inventory"]


def build_demo_catalog() -> dict[str, Any]:
    """Return a fresh deep copy so callers can freely mutate it."""
    return copy.deepcopy(_DEMO_CATALOG)
