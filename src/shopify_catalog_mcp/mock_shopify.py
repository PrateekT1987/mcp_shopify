"""A tiny local stand-in for Shopify's OAuth token endpoint and Admin GraphQL API.

It implements just enough of the read-only schema used by this server so the
real MCP server (stdio, HTTP client, auth, query shaping) can be exercised
end-to-end without a Shopify store. Query cost, throttling and real Shopify
semantics are approximated; never point production config at this server.
"""

from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

from .demo_data import REQUIRED_SCOPES, build_demo_catalog

_DEFAULT_SCOPES = list(REQUIRED_SCOPES)
_QUANTITY_NAMES = ("available", "committed", "on_hand", "incoming")
_MOCK_API_VERSION = "2026-10"


class _MockGraphQLError(Exception):
    pass


def _truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _variant_metrics(variant: dict[str, Any]) -> dict[str, Any]:
    tracked = bool(variant.get("tracked"))
    policy = variant.get("inventory_policy") or "DENY"
    levels = variant.get("levels") or {}
    if tracked:
        total_available = sum(int(level.get("available", 0)) for level in levels.values())
        return {
            "tracked": True,
            "inventory_quantity": total_available,
            "sellable_online_quantity": max(total_available, 0),
            "available_for_sale": total_available > 0 or policy == "CONTINUE",
        }
    return {
        "tracked": False,
        "inventory_quantity": None,
        "sellable_online_quantity": 0,
        "available_for_sale": True,
    }


def _variant_node(
    variant: dict[str, Any],
    *,
    locations_by_id: dict[str, dict[str, Any]],
    with_levels: bool,
    level_limit: int = 10,
) -> dict[str, Any]:
    metrics = _variant_metrics(variant)
    numeric_id = str(variant["id"]).rsplit("/", 1)[-1]
    inventory_item: dict[str, Any] = {
        "id": f"gid://shopify/InventoryItem/{numeric_id}",
        "tracked": metrics["tracked"],
    }
    if with_levels:
        level_nodes: list[dict[str, Any]] = []
        for location_id, quantities in (variant.get("levels") or {}).items():
            location = locations_by_id.get(location_id)
            if not location or not location.get("isActive"):
                continue
            level_nodes.append(
                {
                    "location": {"id": location["id"], "name": location["name"]},
                    "quantities": [
                        {"name": name, "quantity": int(quantities.get(name, 0))} for name in _QUANTITY_NAMES
                    ],
                }
            )
        inventory_item["locationsCount"] = {"count": len(level_nodes)}
        inventory_item["inventoryLevels"] = {
            "nodes": level_nodes[:level_limit],
            "pageInfo": {"hasNextPage": len(level_nodes) > level_limit},
        }
    return {
        "id": variant["id"],
        "title": variant["title"],
        "sku": variant["sku"],
        "price": variant["price"],
        "compareAtPrice": variant.get("compare_at_price"),
        "availableForSale": metrics["available_for_sale"],
        "inventoryQuantity": metrics["inventory_quantity"],
        "sellableOnlineQuantity": metrics["sellable_online_quantity"],
        "inventoryPolicy": variant.get("inventory_policy") or "DENY",
        "selectedOptions": [
            {"name": option["name"], "value": option["value"]} for option in variant.get("options", [])
        ],
        "inventoryItem": inventory_item,
    }


def _media_node(image: dict[str, Any]) -> dict[str, Any]:
    return {
        "image": {
            "url": image.get("url"),
            "altText": image.get("alt_text"),
            "width": image.get("width"),
            "height": image.get("height"),
        }
    }


def _featured_media(product: dict[str, Any]) -> dict[str, Any] | None:
    images = product.get("images") or []
    return _media_node(images[0]) if images else None


def _product_total_inventory(product: dict[str, Any]) -> int:
    total = 0
    for variant in product.get("variants", []):
        quantity = _variant_metrics(variant)["inventory_quantity"]
        if isinstance(quantity, int):
            total += quantity
    return total


def _product_tracks_inventory(product: dict[str, Any]) -> bool:
    return any(bool(variant.get("tracked")) for variant in product.get("variants", []))


def _search_product_node(product: dict[str, Any], locations_by_id: dict[str, dict[str, Any]]) -> dict[str, Any]:
    variants = product.get("variants", [])
    return {
        "id": product["id"],
        "title": product["title"],
        "handle": product["handle"],
        "status": product["status"],
        "vendor": product["vendor"],
        "productType": product["product_type"],
        "tags": list(product.get("tags", [])),
        "description": _truncate(product["description"], 280),
        "onlineStoreUrl": product.get("online_store_url"),
        "totalInventory": _product_total_inventory(product),
        "tracksInventory": _product_tracks_inventory(product),
        "variantsCount": {"count": len(variants)},
        "featuredMedia": _featured_media(product),
        "variants": {
            "nodes": [
                _variant_node(variant, locations_by_id=locations_by_id, with_levels=False)
                for variant in variants[:10]
            ],
            "pageInfo": {"hasNextPage": len(variants) > 10},
        },
    }


def _product_detail_node(product: dict[str, Any], locations_by_id: dict[str, dict[str, Any]]) -> dict[str, Any]:
    variants = product.get("variants", [])
    options: list[dict[str, Any]] = []
    for option_name in product.get("options", []):
        values: list[str] = []
        for variant in variants:
            for option in variant.get("options", []):
                if option["name"] == option_name and option["value"] not in values:
                    values.append(option["value"])
        options.append({"name": option_name, "optionValues": [{"name": value} for value in values]})
    return {
        "id": product["id"],
        "title": product["title"],
        "handle": product["handle"],
        "status": product["status"],
        "vendor": product["vendor"],
        "productType": product["product_type"],
        "tags": list(product.get("tags", [])),
        "description": product["description"],
        "onlineStoreUrl": product.get("online_store_url"),
        "createdAt": product.get("created_at"),
        "updatedAt": product.get("updated_at"),
        "publishedAt": product.get("published_at"),
        "totalInventory": _product_total_inventory(product),
        "tracksInventory": _product_tracks_inventory(product),
        "variantsCount": {"count": len(variants)},
        "featuredMedia": _featured_media(product),
        "media": {"nodes": [_media_node(image) for image in (product.get("images") or [])[:6]]},
        "options": options,
        "variants": {
            "nodes": [
                _variant_node(variant, locations_by_id=locations_by_id, with_levels=False)
                for variant in variants[:100]
            ],
            "pageInfo": {"hasNextPage": len(variants) > 100},
        },
    }


def _extract_terms(query: str) -> list[str]:
    """Simplified Shopify search filtering used only by the mock."""
    q = re.sub(r'\b(?:status|handle):(?:"[^"]*"|[^\s()]+)', " ", query)
    q = re.sub(r"\b(?:AND|OR|NOT)\b", " ", q)
    terms: list[str] = [phrase.lower() for phrase in re.findall(r'"([^"]+)"', q)]
    q = re.sub(r'"[^"]+"', " ", q)
    for raw in re.findall(r"[^\s()]+", q):
        token = raw.lstrip("-")
        if ":" in token:
            prefix, _, rest = token.partition(":")
            if prefix in {"title", "vendor", "product_type", "tag", "tags", "sku", "barcode", "variant_title"} and rest:
                token = rest
            elif prefix in {"status", "handle"}:
                continue
        if token:
            terms.append(token.lower())
    return terms


def _cursor_offset(after: Any) -> int:
    if after is None or after == "":
        return 0
    match = re.fullmatch(r"cursor:(\d+)", str(after))
    if not match:
        raise _MockGraphQLError("Invalid cursor provided to the mock Shopify server.")
    return int(match.group(1))


def _first_value(variables: dict[str, Any], *, default: int = 10, maximum: int = 250) -> int:
    first = variables.get("first", default)
    if isinstance(first, bool) or not isinstance(first, int) or not 1 <= first <= maximum:
        raise _MockGraphQLError(f"first must be between 1 and {maximum}.")
    return first


class _MockState:
    def __init__(
        self,
        *,
        catalog: dict[str, Any],
        access_token: str,
        client_id: str,
        client_secret: str,
        scopes: list[str],
    ) -> None:
        self.catalog = catalog
        self.access_token = access_token
        self.client_id = client_id
        self.client_secret = client_secret
        self.scopes = list(scopes)
        self.locations_by_id = {location["id"]: location for location in catalog.get("locations", [])}
        self.operations = {
            "SearchProducts": self._search_products,
            "GetProduct": self._get_product,
            "GetProductByHandle": self._get_product_by_handle,
            "FindInventoryBySku": self._find_inventory_by_sku,
            "GetVariantInventory": self._get_variant_inventory,
            "GetProductInventory": self._get_product_inventory,
            "ListLocations": self._list_locations,
            "CheckShop": self._check_shop,
            "CheckScopes": self._check_scopes,
            "CheckProducts": self._check_products,
            "CheckLocations": self._check_locations,
        }

    def execute(self, operation: str, variables: dict[str, Any]) -> dict[str, Any]:
        handler = self.operations.get(operation)
        if handler is None:
            raise _MockGraphQLError(f"Unknown mock operation: {operation!r}.")
        return handler(variables)

    # -- products ---------------------------------------------------------

    def _product_by_gid(self, value: Any) -> dict[str, Any] | None:
        for product in self.catalog["products"]:
            if product["id"] == value:
                return product
        return None

    def _search_products(self, variables: dict[str, Any]) -> dict[str, Any]:
        first = _first_value(variables)
        start = _cursor_offset(variables.get("after"))
        query = variables.get("query") or ""
        status_filter: set[str] | None = None
        match = re.search(r"status:([a-z,]+)", query)
        if match:
            status_filter = {part.strip() for part in match.group(1).split(",") if part.strip()}
        handle_filter: str | None = None
        match = re.search(r'handle:(?:"([^"]+)"|([^\s()]+))', query)
        if match:
            handle_filter = (match.group(1) or match.group(2) or "").lower()
        terms = _extract_terms(query)

        matched: list[dict[str, Any]] = []
        for product in self.catalog["products"]:
            if status_filter is not None and product["status"].lower() not in status_filter:
                continue
            if handle_filter is not None and product["handle"].lower() != handle_filter:
                continue
            haystack_parts = [
                product["title"],
                product["handle"],
                product["description"],
                product["vendor"],
                product["product_type"],
                " ".join(product.get("tags", [])),
            ]
            for variant in product.get("variants", []):
                haystack_parts.extend(
                    [variant["title"], variant["sku"], " ".join(o["value"] for o in variant.get("options", []))]
                )
            haystack = " \n ".join(haystack_parts).lower()
            if all(term in haystack for term in terms):
                matched.append(product)

        page = matched[start : start + first]
        return {
            "shop": self.catalog["shop"],
            "products": {
                "nodes": [_search_product_node(product, self.locations_by_id) for product in page],
                "pageInfo": {
                    "hasNextPage": start + first < len(matched),
                    "endCursor": f"cursor:{start + len(page)}",
                },
            },
        }

    def _get_product(self, variables: dict[str, Any]) -> dict[str, Any]:
        product = self._product_by_gid(variables.get("id"))
        return {
            "shop": self.catalog["shop"],
            "product": _product_detail_node(product, self.locations_by_id) if product else None,
        }

    def _get_product_by_handle(self, variables: dict[str, Any]) -> dict[str, Any]:
        handle = str(variables.get("handle") or "").lower()
        product = next((p for p in self.catalog["products"] if p["handle"].lower() == handle), None)
        return {
            "shop": self.catalog["shop"],
            "productByIdentifier": _product_detail_node(product, self.locations_by_id) if product else None,
        }

    # -- inventory --------------------------------------------------------

    def _inventory_node(self, product: dict[str, Any], variant: dict[str, Any]) -> dict[str, Any]:
        node = _variant_node(variant, locations_by_id=self.locations_by_id, with_levels=True)
        node["product"] = {
            "id": product["id"],
            "title": product["title"],
            "handle": product["handle"],
            "status": product["status"],
        }
        return node

    def _find_inventory_by_sku(self, variables: dict[str, Any]) -> dict[str, Any]:
        first = _first_value(variables, default=10, maximum=50)
        start = _cursor_offset(variables.get("after"))
        query = str(variables.get("query") or "")
        match = re.search(r'sku:"((?:[^"\\]|\\.)*)"', query) or re.search(r"sku:([^\s()]+)", query)
        if not match:
            raise _MockGraphQLError("FindInventoryBySku requires a sku:<value> filter.")
        sku = match.group(1).replace('\\"', '"').replace("\\\\", "\\")

        matches: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for product in self.catalog["products"]:
            for variant in product.get("variants", []):
                if variant["sku"] == sku:
                    matches.append((product, variant))

        page = matches[start : start + first]
        return {
            "shop": self.catalog["shop"],
            "productVariants": {
                "nodes": [self._inventory_node(product, variant) for product, variant in page],
                "pageInfo": {
                    "hasNextPage": start + first < len(matches),
                    "endCursor": f"cursor:{start + len(page)}",
                },
            },
        }

    def _get_variant_inventory(self, variables: dict[str, Any]) -> dict[str, Any]:
        variant_gid = variables.get("id")
        for product in self.catalog["products"]:
            for variant in product.get("variants", []):
                if variant["id"] == variant_gid:
                    return {"shop": self.catalog["shop"], "productVariant": self._inventory_node(product, variant)}
        return {"shop": self.catalog["shop"], "productVariant": None}

    def _get_product_inventory(self, variables: dict[str, Any]) -> dict[str, Any]:
        first = _first_value(variables, default=10, maximum=50)
        start = _cursor_offset(variables.get("after"))
        product = self._product_by_gid(variables.get("id"))
        if product is None:
            return {"shop": self.catalog["shop"], "product": None}
        variants = product.get("variants", [])
        page = variants[start : start + first]
        return {
            "shop": self.catalog["shop"],
            "product": {
                "id": product["id"],
                "title": product["title"],
                "handle": product["handle"],
                "status": product["status"],
                "totalInventory": _product_total_inventory(product),
                "tracksInventory": _product_tracks_inventory(product),
                "variantsCount": {"count": len(variants)},
                "variants": {
                    "nodes": [
                        _variant_node(variant, locations_by_id=self.locations_by_id, with_levels=True)
                        for variant in page
                    ],
                    "pageInfo": {
                        "hasNextPage": start + first < len(variants),
                        "endCursor": f"cursor:{start + len(page)}",
                    },
                },
            },
        }

    # -- locations and checks --------------------------------------------

    def _list_locations(self, variables: dict[str, Any]) -> dict[str, Any]:
        first = _first_value(variables, default=25, maximum=50)
        start = _cursor_offset(variables.get("after"))
        active = [location for location in self.catalog["locations"] if location.get("isActive")]
        page = active[start : start + first]
        return {
            "locations": {
                "nodes": [dict(location) for location in page],
                "pageInfo": {
                    "hasNextPage": start + first < len(active),
                    "endCursor": f"cursor:{start + len(page)}",
                },
            }
        }

    def _check_shop(self, variables: dict[str, Any]) -> dict[str, Any]:
        return {"shop": self.catalog["shop"]}

    def _check_scopes(self, variables: dict[str, Any]) -> dict[str, Any]:
        return {
            "currentAppInstallation": {
                "accessScopes": [{"handle": scope, "description": f"Mock {scope} scope"} for scope in self.scopes]
            }
        }

    def _check_products(self, variables: dict[str, Any]) -> dict[str, Any]:
        products = self.catalog["products"]
        return {"products": {"nodes": [{"id": products[0]["id"]}] if products else [], "pageInfo": {"hasNextPage": False}}}

    def _check_locations(self, variables: dict[str, Any]) -> dict[str, Any]:
        active = [location for location in self.catalog["locations"] if location.get("isActive")]
        return {"locations": {"nodes": [{"id": active[0]["id"]}] if active else [], "pageInfo": {"hasNextPage": False}}}


class _MockHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "MockShopify/1.0"
    state: _MockState

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - stdlib signature
        return

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def do_POST(self) -> None:  # noqa: N802 - stdlib naming
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length < 0 or length > 2_000_000:
            self._send_json(413, {"error": "Request body too large"})
            return
        raw = self.rfile.read(length) if length else b""
        path = urlsplit(self.path).path

        if path == "/admin/oauth/access_token":
            self._handle_token(raw)
            return

        match = re.fullmatch(r"/admin/api/([^/]+)/graphql\.json", path)
        if not match:
            self._send_json(404, {"error": "Not found"})
            return
        if match.group(1) != _MOCK_API_VERSION:
            self._send_json(404, {"errors": f"Unsupported mock API version {match.group(1)}"})
            return
        if self.headers.get("X-Shopify-Access-Token") != self.state.access_token:
            self._send_json(401, {"errors": "[API] Invalid API key or access token (unrecognized login or wrong password)"})
            return
        try:
            payload = json.loads(raw.decode("utf-8") if raw else "{}")
        except (UnicodeDecodeError, ValueError):
            self._send_json(400, {"errors": [{"message": "Invalid JSON body"}]})
            return
        if not isinstance(payload, dict):
            self._send_json(400, {"errors": [{"message": "JSON body must be an object"}]})
            return

        operation = payload.get("operationName")
        if not operation:
            match = re.search(r"\b(?:query|mutation)\s+(\w+)", str(payload.get("query") or ""))
            operation = match.group(1) if match else ""
        variables = payload.get("variables") or {}
        if not isinstance(variables, dict):
            self._send_json(200, {"errors": [{"message": "variables must be an object"}]})
            return
        try:
            data = self.state.execute(str(operation), variables)
        except _MockGraphQLError as exc:
            self._send_json(200, {"errors": [{"message": str(exc), "extensions": {"code": "BAD_USER_INPUT"}}]})
            return
        self._send_json(200, {"data": data})

    def _handle_token(self, raw: bytes) -> None:
        try:
            form = parse_qs(raw.decode("utf-8"), keep_blank_values=True)
        except UnicodeDecodeError:
            form = {}

        def value(key: str) -> str:
            values = form.get(key) or [""]
            return values[0]

        if value("grant_type") != "client_credentials":
            self._send_json(400, {"error": "unsupported_grant_type", "error_description": "grant_type must be client_credentials"})
            return
        if value("client_id") != self.state.client_id or value("client_secret") != self.state.client_secret:
            self._send_json(401, {"error": "invalid_client", "error_description": "Client authentication failed"})
            return
        self._send_json(
            200,
            {
                "access_token": self.state.access_token,
                "scope": ",".join(self.state.scopes),
                "expires_in": 86399,
            },
        )


class MockShopifyServer:
    """Threaded local HTTP server emulating read-only Shopify endpoints."""

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 0,
        access_token: str = "demo-static-token",
        client_id: str = "demo-client-id",
        client_secret: str = "demo-client-secret",
        scopes: list[str] | None = None,
        catalog: dict[str, Any] | None = None,
    ) -> None:
        self.state = _MockState(
            catalog=catalog or build_demo_catalog(),
            access_token=access_token,
            client_id=client_id,
            client_secret=client_secret,
            scopes=scopes if scopes is not None else list(_DEFAULT_SCOPES),
        )
        handler = type("MockHandler", (_MockHandler,), {"state": self.state})
        self._httpd = ThreadingHTTPServer((host, port), handler)
        self._httpd.daemon_threads = True
        self._thread = threading.Thread(target=self._httpd.serve_forever, kwargs={"poll_interval": 0.05}, name="mock-shopify", daemon=True)
        self._started = False

    @property
    def access_token(self) -> str:
        return self.state.access_token

    @property
    def client_id(self) -> str:
        return self.state.client_id

    @property
    def client_secret(self) -> str:
        return self.state.client_secret

    @property
    def base_url(self) -> str:
        host, port = self._httpd.server_address[:2]
        return f"http://{host}:{port}"

    @property
    def host(self) -> str:
        return str(self._httpd.server_address[0])

    @property
    def port(self) -> int:
        return int(self._httpd.server_address[1])

    def start(self) -> "MockShopifyServer":
        if not self._started:
            self._thread.start()
            self._started = True
        return self

    def stop(self) -> None:
        if self._started:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._thread.join(timeout=5)
            self._started = False

    def __enter__(self) -> "MockShopifyServer":
        return self.start()

    def __exit__(self, *exc_info: object) -> None:
        self.stop()
