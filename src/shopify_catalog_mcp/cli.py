"""Command line entry point: serve, doctor, and the offline demo."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

from .client import ShopifyClient
from .config import Settings, load_env
from .errors import ConfigError
from .mock_shopify import MockShopifyServer
from .server import build_server, create_http_app
from .service import CatalogService

_BANNER = "Shopify Catalog MCP (read-only)"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="shopify-catalog-mcp",
        description="Read-only Shopify product catalog and inventory MCP server.",
    )
    sub = parser.add_subparsers(dest="command")

    serve = sub.add_parser("serve", help="Run the MCP server (default command).")
    serve.add_argument("--transport", choices=["stdio", "http"], default=None, help="Override SHOPIFY_MCP_TRANSPORT.")
    serve.add_argument("--host", default=None, help="Override SHOPIFY_MCP_HTTP_HOST (http transport only).")
    serve.add_argument("--port", type=int, default=None, help="Override SHOPIFY_MCP_HTTP_PORT (http transport only).")

    sub.add_parser("doctor", help="Check Shopify credentials, scopes, and read access.")

    demo = sub.add_parser(
        "demo",
        help="Run product and stock lookups end-to-end against a local synthetic store.",
    )
    demo.add_argument("--json", action="store_true", help="Print raw MCP tool results as JSON.")
    return parser


def _configure_logging(level_name: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level_name, logging.WARNING),
        stream=sys.stderr,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        force=True,
    )


def _auth_mode_label(mode: str | None) -> str:
    if mode == "static_token":
        return "static Admin API token (SHOPIFY_ADMIN_ACCESS_TOKEN)"
    if mode == "client_credentials":
        return "client credentials grant (token cached and auto-refreshed)"
    return "not configured"


async def _serve(args: argparse.Namespace) -> int:
    env = dict(os.environ)
    if args.transport:
        env["SHOPIFY_MCP_TRANSPORT"] = args.transport
    if args.host:
        env["SHOPIFY_MCP_HTTP_HOST"] = args.host
    if args.port is not None:
        env["SHOPIFY_MCP_HTTP_PORT"] = str(args.port)
    try:
        settings = Settings.from_env(env)
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2
    _configure_logging(settings.log_level)

    client = ShopifyClient(settings)
    service = CatalogService(client)
    server = build_server(service)
    try:
        if settings.transport == "stdio":
            await server.run_stdio_async()
            return 0

        import uvicorn

        if not settings.http_token:
            print("Configuration error: HTTP transport requires SHOPIFY_MCP_HTTP_TOKEN.", file=sys.stderr)
            return 2
        app = create_http_app(server, token=settings.http_token, host=settings.http_host)
        if settings.http_host not in ("127.0.0.1", "localhost", "::1"):
            logging.getLogger(__name__).warning(
                "HTTP MCP transport is listening on non-loopback host %s. Put it behind a TLS-terminating "
                "reverse proxy and keep SHOPIFY_MCP_HTTP_TOKEN secret.",
                settings.http_host,
            )
        config = uvicorn.Config(
            app,
            host=settings.http_host,
            port=settings.http_port,
            log_level=settings.log_level.lower(),
        )
        await uvicorn.Server(config).serve()
        return 0
    finally:
        await client.aclose()


def format_doctor_report(report: dict[str, Any]) -> list[str]:
    lines = ["", f"{_BANNER} - connection check", ""]
    lines.append(f"  Auth mode      : {_auth_mode_label(report.get('auth_mode'))}")
    lines.append(f"  Shop domain    : {report.get('shop_domain') or '(not set)'}")
    lines.append(f"  API version    : {report.get('api_version') or '(not set)'}")
    lines.append(f"  GraphQL URL    : {report.get('graphql_url') or '(not set)'}")
    shop = report.get("shop")
    if isinstance(shop, dict):
        lines.append(
            f"  Store          : {shop.get('name')} ({shop.get('myshopify_domain')}, currency {shop.get('currency')})"
        )
    scopes = report.get("granted_scopes")
    if isinstance(scopes, list):
        lines.append(f"  Granted scopes : {', '.join(scopes) if scopes else '(none reported)'}")
    lines.append("")

    labels = (
        ("config", "Configuration"),
        ("identity", "Authentication"),
        ("scopes", "Access scopes"),
        ("products", "Product access (read_products)"),
        ("locations", "Location access (read_inventory)"),
    )
    for key, label in labels:
        check = report.get("checks", {}).get(key)
        if not isinstance(check, dict):
            continue
        if check.get("ok"):
            mark = "OK"
        elif key == "scopes" and report.get("ok"):
            mark = "WARN"
        else:
            mark = "FAIL"
        lines.append(f"  [{mark}] {label}: {check.get('detail')}")

    missing = report.get("missing_scopes") or []
    if missing:
        lines.append("")
        lines.append("  Missing required scope(s): " + ", ".join(missing))
        lines.append(
            "  Fix: add these scopes to the app in Shopify (Dev Dashboard app version scopes, or the custom "
            "app's Admin API access scopes), release/update the app, and approve the change on the store."
        )
    lines.append("")
    if report.get("ok"):
        lines.append("  Result: READY - credentials work and the server can read products and inventory.")
    else:
        lines.append("  Result: NOT READY - resolve the FAIL items above, then run 'shopify-catalog-mcp doctor' again.")
    return lines


async def _doctor() -> int:
    try:
        settings = Settings.from_env()
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2
    client = ShopifyClient(settings)
    service = CatalogService(client)
    try:
        report = await service.health_check()
    finally:
        await client.aclose()
    print("\n".join(format_doctor_report(report)))
    return 0 if report.get("ok") else 1


def _variant_price(variant: dict[str, Any], currency: str | None) -> str:
    price = variant.get("price")
    text = f"{price} {currency}" if currency else f"{price}"
    compare_at = variant.get("compare_at_price")
    if compare_at:
        text += f" (compare at {compare_at})"
    return text


def _print_demo_result(name: str, arguments: dict[str, Any], result: Any) -> None:
    args_text = ", ".join(f"{key}={value!r}" for key, value in arguments.items()) or "no arguments"
    print(f"\n> {name}({args_text})")
    text_content = result.content[0].text if getattr(result, "content", None) else ""
    if getattr(result, "is_error", False):
        print(f"  ERROR: {text_content}")
        return
    data = result.structured_content or {}
    if name == "search_products":
        print(
            f"  {data.get('count', 0)} product(s) returned for effective query "
            f"{data.get('effective_query')!r} (has_more={data.get('has_more')})"
        )
        for product in data.get("products", []):
            print(f"  - {product['title']} | handle={product['handle']} | status={product['status']} | id={product['id']}")
            print(f"    url={product.get('url')} | total_inventory={product.get('total_inventory')}")
            for variant in product.get("variants", []):
                print(
                    f"      * {variant['title']} | SKU {variant['sku']} | {_variant_price(variant, data.get('currency'))} "
                    f"| stock_status={variant['stock_status']} | available_for_sale={variant['available_for_sale']} "
                    f"| sellable_qty={variant['inventory_quantity']}"
                )
    elif name == "get_product":
        product = data.get("product") or {}
        print(f"  {product.get('title')} | handle={product.get('handle')} | status={product.get('status')}")
        print(f"  id={product.get('id')} | url={product.get('url')} | variants={product.get('variants_total')}")
        print(f"  description: {product.get('description')}")
        for variant in product.get("variants", []):
            print(
                f"      * {variant['title']} | SKU {variant['sku']} | {_variant_price(variant, data.get('currency'))} "
                f"| stock_status={variant['stock_status']} | sellable_qty={variant['inventory_quantity']}"
            )
    elif name == "get_inventory":
        lookup = data.get("lookup", {})
        print(
            f"  lookup by {lookup.get('by')}={lookup.get('value')} | variants={data.get('match_count')} "
            f"| has_more={data.get('has_more')} | levels matched={data.get('inventory_levels_matched')}"
        )
        if data.get("message"):
            print(f"  note: {data['message']}")
        for variant in data.get("variants", []):
            print(
                f"  - {variant['product_title']} / {variant['variant_title']} | SKU {variant['sku']} "
                f"| id={variant['variant_id']}"
            )
            print(
                f"    stock_status={variant['stock_status']} | available_for_sale={variant['available_for_sale']} "
                f"| inventory_tracked={variant['inventory_tracked']} | policy={variant['inventory_policy']} "
                f"| total_sellable={variant['inventory_quantity']}"
            )
            for level in variant.get("inventory_levels", []):
                print(
                    f"      @ {level['location_name']} ({level['location_id']}): available={level['available']} "
                    f"on_hand={level['on_hand']} committed={level['committed']} incoming={level['incoming']}"
                )
    elif name == "list_locations":
        print(f"  {data.get('count', 0)} location(s), has_more={data.get('has_more')}")
        for location in data.get("locations", []):
            address = location.get("address") or {}
            city = ", ".join(part for part in (address.get("city"), address.get("province"), address.get("country")) if part)
            print(
                f"  - {location['name']} | id={location['id']} | fulfills_online_orders={location['fulfills_online_orders']}"
                + (f" | {city}" if city else "")
            )
    else:
        print(json.dumps(data, indent=2))


async def _run_demo(env: dict[str, str], *, json_output: bool) -> int:
    from mcp.client import Client
    from mcp.client.stdio import StdioServerParameters

    calls: list[tuple[str, dict[str, Any]]] = [
        ("search_products", {"query": "hoodie"}),
        ("get_product", {"handle": "trailhead-fleece-hoodie"}),
        ("get_inventory", {"sku": "HOODIE-CHAR-S"}),
        ("get_inventory", {"sku": "MUG-CEDAR-350"}),
        ("get_inventory", {"product_id": "gid://shopify/Product/1002"}),
        ("list_locations", {}),
    ]
    params = StdioServerParameters(command=sys.executable, args=["-m", "shopify_catalog_mcp", "serve"], env=env)
    failures = 0
    call_results: list[dict[str, Any]] = []
    if not json_output:
        print("DEMO MODE - local synthetic store (Demo Outdoor Supply), not your Shopify data.")
        print("Starting the real MCP server over stdio and calling its tools through the MCP client...\n")
    async with Client(params) as client:
        listed = await client.list_tools()
        tools = listed.tools
        if not json_output:
            print(
                "Connected. Tools: "
                + ", ".join(
                    f"{tool.name} [readOnlyHint={tool.annotations.read_only_hint if tool.annotations else None}]"
                    for tool in tools
                )
            )
        for name, arguments in calls:
            result = await client.call_tool(name, arguments)
            failed = bool(getattr(result, "is_error", False))
            failures += int(failed)
            if json_output:
                call_results.append(
                    {
                        "tool": name,
                        "arguments": arguments,
                        "is_error": failed,
                        "result": result.structured_content if not failed else None,
                        "error": result.content[0].text if failed and result.content else None,
                    }
                )
            else:
                _print_demo_result(name, arguments, result)
    if json_output:
        print(
            json.dumps(
                {
                    "mode": "demo",
                    "store": "Demo Outdoor Supply (local synthetic data, not a real Shopify store)",
                    "transport": "stdio",
                    "server": listed.meta.get("io.modelcontextprotocol/serverInfo") if listed.meta else None,
                    "tools": [
                        {
                            "name": tool.name,
                            "title": tool.title,
                            "read_only_hint": tool.annotations.read_only_hint if tool.annotations else None,
                        }
                        for tool in tools
                    ],
                    "calls": call_results,
                },
                indent=2,
            )
        )
    else:
        print(f"\nDemo finished: {len(calls) - failures}/{len(calls)} tool calls succeeded.")
    return 0 if failures == 0 else 1


def _demo(*, json_output: bool) -> int:
    env = {key: value for key, value in os.environ.items() if not key.startswith("SHOPIFY_")}
    package_parent = str(Path(__file__).resolve().parent.parent)
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [package_parent, env.get("PYTHONPATH", "")]))
    env["SHOPIFY_MCP_LOG_LEVEL"] = "ERROR"
    env["SHOPIFY_MCP_TRANSPORT"] = "stdio"
    with MockShopifyServer() as mock:
        env.update(
            {
                "SHOPIFY_SHOP": "demo-store",
                "SHOPIFY_ADMIN_ACCESS_TOKEN": mock.access_token,
                "SHOPIFY_API_BASE_URL": mock.base_url,
                "SHOPIFY_API_VERSION": "2026-10",
            }
        )
        return asyncio.run(_run_demo(env, json_output=json_output))


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    command = args.command or "serve"

    if command == "demo":
        return _demo(json_output=bool(getattr(args, "json", False)))

    try:
        load_env()
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2

    if command == "doctor":
        return asyncio.run(_doctor())
    if command == "serve":
        return asyncio.run(_serve(args))

    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
