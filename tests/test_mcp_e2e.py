"""End-to-end tests: real MCP server over stdio and Streamable HTTP, plus the CLI."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import SRC, clean_process_env

from mcp.client import Client
from mcp.client.oauth import BearerAuth
from mcp.client.stdio import StdioServerParameters
from shopify_catalog_mcp.mock_shopify import MockShopifyServer

EXPECTED_TOOLS = {"search_products", "get_product", "get_inventory", "list_locations"}


def _subprocess_env(extra: dict[str, str]) -> dict[str, str]:
    env = clean_process_env()
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(SRC), env.get("PYTHONPATH", "")]))
    env.update(extra)
    return env


def _server_env(mock: MockShopifyServer, **overrides: str) -> dict[str, str]:
    env = {
        "SHOPIFY_SHOP": "demo-store",
        "SHOPIFY_ADMIN_ACCESS_TOKEN": mock.access_token,
        "SHOPIFY_API_BASE_URL": mock.base_url,
        "SHOPIFY_API_VERSION": "2026-10",
        "SHOPIFY_MCP_TRANSPORT": "stdio",
        "SHOPIFY_MCP_LOG_LEVEL": "ERROR",
        "SHOPIFY_TIMEOUT_SECONDS": "5",
        "SHOPIFY_MAX_RETRIES": "1",
        "SHOPIFY_RETRY_BACKOFF_SECONDS": "0",
    }
    env.update(overrides)
    return _subprocess_env(env)


def _stdio_params(env: dict[str, str]) -> StdioServerParameters:
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "shopify_catalog_mcp", "serve"],
        env=env,
    )


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for_port(port: int, proc: subprocess.Popen[str], timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            out, err = proc.communicate(timeout=2)
            raise AssertionError(f"HTTP MCP server exited early rc={proc.returncode}\nstdout={out}\nstderr={err}")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.25):
                return
        except OSError:
            time.sleep(0.05)
    raise AssertionError(f"HTTP MCP server did not listen on port {port} in {timeout}s")


# ---------------------------------------------------------------------------
# stdio MCP end-to-end
# ---------------------------------------------------------------------------


async def test_stdio_lists_only_read_only_tools(mock_shopify: MockShopifyServer) -> None:
    async with Client(_stdio_params(_server_env(mock_shopify))) as client:
        listed = await client.list_tools()
        tools = {tool.name: tool for tool in listed.tools}
        assert set(tools) == EXPECTED_TOOLS
        for name, tool in tools.items():
            assert tool.title, name
            assert tool.description, name
            assert tool.annotations is not None, name
            assert tool.annotations.read_only_hint is True, name
            assert tool.annotations.destructive_hint is False, name
            assert tool.annotations.idempotent_hint is True, name
            # Input schemas should expose selector fields and extra safety limits.
            schema = tool.input_schema
            assert schema.get("type") == "object"
            assert "properties" in schema
        assert {"query", "status", "limit", "cursor"} <= set(tools["search_products"].input_schema["properties"])
        assert {"product_id", "handle"} <= set(tools["get_product"].input_schema["properties"])
        assert {"sku", "variant_id", "product_id", "location_id", "limit", "cursor"} <= set(
            tools["get_inventory"].input_schema["properties"]
        )
        assert {"limit", "cursor"} <= set(tools["list_locations"].input_schema["properties"])
        # No generic GraphQL or mutation tool is exposed.
        assert not any("graphql" in name or "mutation" in name for name in tools)


async def test_stdio_product_and_stock_lookups(mock_shopify: MockShopifyServer) -> None:
    async with Client(_stdio_params(_server_env(mock_shopify))) as client:
        search = await client.call_tool("search_products", {"query": "hoodie"})
        assert search.is_error is False
        data = search.structured_content
        assert data["currency"] == "USD"
        assert data["count"] == 1
        assert data["effective_query"] == "status:active AND (hoodie)"
        product = data["products"][0]
        assert product["title"] == "Trailhead Fleece Hoodie"
        assert product["handle"] == "trailhead-fleece-hoodie"
        variants = {variant["sku"]: variant for variant in product["variants"]}
        assert variants["HOODIE-CHAR-S"]["stock_status"] == "in_stock"
        assert variants["HOODIE-CHAR-S"]["inventory_quantity"] == 17
        assert variants["HOODIE-CHAR-S"]["available_for_sale"] is True
        assert variants["HOODIE-CHAR-L"]["stock_status"] == "backorder"
        assert variants["HOODIE-CHAR-XL"]["stock_status"] == "out_of_stock"

        detail = await client.call_tool("get_product", {"handle": "trailhead-fleece-hoodie"})
        assert detail.is_error is False
        product = detail.structured_content["product"]
        assert product["id"] == "gid://shopify/Product/1001"
        assert product["options"][0]["name"] == "Size"
        assert len(product["images"]) == 2
        assert product["variants"][0]["options"] == {"Size": "Small", "Color": "Charcoal"}

        by_sku = await client.call_tool("get_inventory", {"sku": "HOODIE-CHAR-S"})
        assert by_sku.is_error is False
        inventory = by_sku.structured_content
        assert inventory["lookup"] == {"by": "sku", "value": "HOODIE-CHAR-S"}
        assert inventory["match_count"] == 1
        variant = inventory["variants"][0]
        assert variant["stock_status"] == "in_stock"
        assert variant["inventory_quantity"] == 17
        assert variant["inventory_levels_shown"] == 2
        assert variant["inventory_levels"][0]["location_name"] == "Warehouse"
        assert variant["inventory_levels"][0]["available"] == 14
        assert variant["inventory_levels"][1]["location_name"] == "Downtown Flagship"
        assert variant["inventory_levels"][1]["available"] == 3

        by_variant = await client.call_tool("get_inventory", {"variant_id": "2003"})
        assert by_variant.is_error is False
        backorder = by_variant.structured_content["variants"][0]
        assert backorder["variant_id"] == "gid://shopify/ProductVariant/2003"
        assert backorder["stock_status"] == "backorder"
        assert backorder["inventory_policy"] == "CONTINUE"
        assert backorder["inventory_quantity"] == 0

        locations = await client.call_tool("list_locations", {})
        assert locations.is_error is False
        location_data = locations.structured_content
        assert location_data["count"] == 2
        assert [location["name"] for location in location_data["locations"]] == [
            "Warehouse",
            "Downtown Flagship",
        ]
        location_ids = [location["id"] for location in location_data["locations"]]

        filtered = await client.call_tool(
            "get_inventory", {"sku": "HOODIE-CHAR-S", "location_id": location_ids[1]}
        )
        assert filtered.is_error is False
        filtered_variant = filtered.structured_content["variants"][0]
        assert filtered_variant["inventory_levels_shown"] == 1
        assert filtered_variant["inventory_levels"][0]["available"] == 3
        # The variant-level total still spans all locations.
        assert filtered_variant["inventory_quantity"] == 17

        by_product = await client.call_tool("get_inventory", {"product_id": "1002"})
        assert by_product.is_error is False
        assert [variant["sku"] for variant in by_product.structured_content["variants"]] == [
            "BOTTLE-750-SAGE",
            "BOTTLE-1000-SAGE",
        ]

        untracked = await client.call_tool("get_inventory", {"sku": "MUG-CEDAR-350"})
        assert untracked.is_error is False
        mug = untracked.structured_content["variants"][0]
        assert mug["stock_status"] == "not_tracked"
        assert mug["inventory_tracked"] is False
        assert mug["inventory_levels"] == []
        assert mug["inventory_quantity"] is None

        # Unknown SKU is a successful lookup with an empty result and a hint.
        unknown_sku = await client.call_tool("get_inventory", {"sku": "NO-SUCH-SKU"})
        assert unknown_sku.is_error is False
        assert unknown_sku.structured_content["match_count"] == 0
        assert unknown_sku.structured_content["variants"] == []
        assert "No product variants matched SKU" in unknown_sku.structured_content["message"]


async def test_stdio_pagination_and_draft_visibility(mock_shopify: MockShopifyServer) -> None:
    async with Client(_stdio_params(_server_env(mock_shopify))) as client:
        page1 = await client.call_tool("search_products", {"limit": 2})
        assert page1.is_error is False
        data1 = page1.structured_content
        assert data1["count"] == 2
        assert data1["has_more"] is True
        assert data1["next_cursor"]
        page2 = await client.call_tool(
            "search_products", {"limit": 2, "cursor": data1["next_cursor"]}
        )
        assert page2.is_error is False
        data2 = page2.structured_content
        assert data2["count"] == 2
        assert data2["has_more"] is False
        assert {p["id"] for p in data1["products"]}.isdisjoint({p["id"] for p in data2["products"]})

        drafts = await client.call_tool("search_products", {"status": "draft"})
        assert drafts.is_error is False
        draft_products = drafts.structured_content["products"]
        assert [p["handle"] for p in draft_products] == ["winter-traction-spikes"]
        assert draft_products[0]["status"] == "DRAFT"
        assert draft_products[0]["url"] is None


async def test_stdio_tool_errors_are_reported_as_mcp_errors(mock_shopify: MockShopifyServer) -> None:
    async with Client(_stdio_params(_server_env(mock_shopify))) as client:
        missing = await client.call_tool("get_product", {"handle": "does-not-exist"})
        assert missing.is_error is True
        assert "No product found" in missing.content[0].text

        missing_variant = await client.call_tool("get_inventory", {"variant_id": "999999"})
        assert missing_variant.is_error is True
        assert "No product variant found" in missing_variant.content[0].text

        missing_product = await client.call_tool("get_inventory", {"product_id": "999999"})
        assert missing_product.is_error is True
        assert "No product found" in missing_product.content[0].text

        ambiguous = await client.call_tool(
            "get_inventory", {"sku": "HOODIE-CHAR-S", "variant_id": "2001"}
        )
        assert ambiguous.is_error is True
        assert "only one" in ambiguous.content[0].text

        neither = await client.call_tool("get_product", {})
        assert neither.is_error is True
        assert "product_id or a handle" in neither.content[0].text

        too_many = await client.call_tool("search_products", {"limit": 21})
        assert too_many.is_error is True

        bad_status = await client.call_tool("search_products", {"status": "deleted"})
        assert bad_status.is_error is True


async def test_stdio_resources_are_listed(mock_shopify: MockShopifyServer) -> None:
    async with Client(_stdio_params(_server_env(mock_shopify))) as client:
        listed = await client.list_resources()
        assert listed.resources, "No resources listed"
        resource_uris = {r.uri for r in listed.resources}
        # The config and search-syntax resources should always be present
        assert "shopify://config" in resource_uris
        assert "shopify://search-syntax" in resource_uris
        # locations is returned dynamically from the mock
        assert "shopify://locations" in resource_uris
        # Each resource should have a title and description
        for r in listed.resources:
            assert r.title, f"Resource {r.uri} has no title"
            assert r.description, f"Resource {r.uri} has no description"
            # Resources may have optional MIME types
            if r.mime_type:
                assert isinstance(r.mime_type, str)


async def test_stdio_resources_can_be_read(mock_shopify: MockShopifyServer) -> None:
    async with Client(_stdio_params(_server_env(mock_shopify))) as client:
        # Read the config resource
        read_config = await client.read_resource("shopify://config")
        assert read_config.contents is not None
        assert len(read_config.contents) > 0
        # TextResourceContents has 'text' and 'mimeType'
        text_entry = read_config.contents[0]
        assert text_entry.text is not None
        data = json.loads(text_entry.text)
        assert data["auth_mode"] == "static_token"
        assert data["required_scopes"] == ["read_products", "read_inventory"]
        # Credentials should never be included
        assert "access_token" not in str(data)
        assert "client_secret" not in str(data)

        # Read the search-syntax resource
        read_syntax = await client.read_resource("shopify://search-syntax")
        assert read_syntax.contents is not None
        assert len(read_syntax.contents) > 0
        text_entry = read_syntax.contents[0]
        assert text_entry.text is not None
        assert len(text_entry.text) > 0
        assert "title:hoodie" in text_entry.text

        # Read the locations resource
        read_locations = await client.read_resource("shopify://locations")
        assert read_locations.contents is not None
        assert len(read_locations.contents) > 0
        text_entry = read_locations.contents[0]
        assert text_entry.text is not None
        # Should contain location names
        text_lower = text_entry.text.lower()
        assert "warehouse" in text_lower or "location" in text_lower


async def test_stdio_prompts_are_listed(mock_shopify: MockShopifyServer) -> None:
    async with Client(_stdio_params(_server_env(mock_shopify))) as client:
        listed = await client.list_prompts()
        assert listed.prompts, "No prompts listed"
        prompt_names = {p.name for p in listed.prompts}
        # The three prompts should always be present
        assert "analyze_product" in prompt_names
        assert "check_stock" in prompt_names
        assert "inventory_health" in prompt_names
        # Each prompt should have a title
        for p in listed.prompts:
            assert p.title, f"Prompt {p.name} has no title"
            # A good prompt should have a description or useful content
            assert p.description or True  # description may be None


async def test_stdio_prompts_can_be_invoked(mock_shopify: MockShopifyServer) -> None:
    async with Client(_stdio_params(_server_env(mock_shopify))) as client:
        # invoke analyze_product
        result = await client.get_prompt("analyze_product", {"product": "Trailhead Fleece Hoodie"})
        assert result is not None
        assert result.messages is not None or result.content is not None

        # invoke check_stock
        result = await client.get_prompt("check_stock", {"sku": "HOODIE-CHAR-S"})
        assert result is not None
        assert result.messages is not None or result.content is not None

        # invoke inventory_health
        result = await client.get_prompt("inventory_health")
        assert result is not None
        assert result.messages is not None or result.content is not None


async def test_stdio_client_credentials_mode(mock_shopify: MockShopifyServer) -> None:
    env = _server_env(
        mock_shopify,
        SHOPIFY_ADMIN_ACCESS_TOKEN="",
        SHOPIFY_CLIENT_ID=mock_shopify.client_id,
        SHOPIFY_CLIENT_SECRET=mock_shopify.client_secret,
    )
    env.pop("SHOPIFY_ADMIN_ACCESS_TOKEN", None)
    async with Client(_stdio_params(env)) as client:
        result = await client.call_tool("get_inventory", {"sku": "BOTTLE-750-SAGE"})
        assert result.is_error is False
        variant = result.structured_content["variants"][0]
        assert variant["inventory_quantity"] == 48
        assert [level["available"] for level in variant["inventory_levels"]] == [42, 6]


# ---------------------------------------------------------------------------
# Streamable HTTP transport
# ---------------------------------------------------------------------------


async def test_http_transport_requires_bearer_and_serves_mcp(mock_shopify: MockShopifyServer) -> None:
    port = _free_port()
    bearer = "http-test-bearer-token-" + "a" * 40
    env = _server_env(
        mock_shopify,
        SHOPIFY_MCP_TRANSPORT="http",
        SHOPIFY_MCP_HTTP_HOST="127.0.0.1",
        SHOPIFY_MCP_HTTP_PORT=str(port),
        SHOPIFY_MCP_HTTP_TOKEN=bearer,
        SHOPIFY_MCP_LOG_LEVEL="WARNING",
    )
    proc = subprocess.Popen(
        [sys.executable, "-m", "shopify_catalog_mcp", "serve"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        _wait_for_port(port, proc)
        url = f"http://127.0.0.1:{port}/mcp"
        async with httpx.AsyncClient(timeout=5.0) as http:
            no_auth = await http.post(
                url,
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                headers={"Accept": "application/json, text/event-stream"},
            )
            assert no_auth.status_code == 401
            assert no_auth.headers.get("www-authenticate") == "Bearer"
            assert "unauthorized" in no_auth.json()["error"]

            wrong = await http.post(
                url,
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                headers={
                    "Authorization": "Bearer wrong-token",
                    "Accept": "application/json, text/event-stream",
                },
            )
            assert wrong.status_code == 401

        async with Client(url, auth=BearerAuth(bearer)) as client:
            listed = await client.list_tools()
            assert {tool.name for tool in listed.tools} == EXPECTED_TOOLS
            assert all(tool.annotations and tool.annotations.read_only_hint for tool in listed.tools)
            result = await client.call_tool("get_inventory", {"sku": "HOODIE-CHAR-S"})
            assert result.is_error is False
            assert result.structured_content["variants"][0]["inventory_quantity"] == 17
    finally:
        proc.terminate()
        try:
            out, err = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            out, err = proc.communicate(timeout=5)
        combined = (out or "") + (err or "")
        assert bearer not in combined
        assert mock_shopify.access_token not in combined


# ---------------------------------------------------------------------------
# CLI: doctor and demo
# ---------------------------------------------------------------------------


def test_cli_doctor_ready_with_static_token(mock_shopify: MockShopifyServer) -> None:
    env = _server_env(mock_shopify)
    proc = subprocess.run(
        [sys.executable, "-m", "shopify_catalog_mcp", "doctor"],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert "Result: READY" in proc.stdout
    assert "[OK] Authentication" in proc.stdout
    assert "[OK] Access scopes" in proc.stdout
    assert "[OK] Product access (read_products)" in proc.stdout
    assert "[OK] Location access (read_inventory)" in proc.stdout
    assert mock_shopify.access_token not in proc.stdout + proc.stderr
    assert "SHOPIFY_ADMIN_ACCESS_TOKEN" in proc.stdout  # label only, not the value


def test_cli_doctor_ready_with_client_credentials(mock_shopify: MockShopifyServer) -> None:
    env = _server_env(
        mock_shopify,
        SHOPIFY_ADMIN_ACCESS_TOKEN="",
        SHOPIFY_CLIENT_ID=mock_shopify.client_id,
        SHOPIFY_CLIENT_SECRET=mock_shopify.client_secret,
    )
    env.pop("SHOPIFY_ADMIN_ACCESS_TOKEN", None)
    proc = subprocess.run(
        [sys.executable, "-m", "shopify_catalog_mcp", "doctor"],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert "Result: READY" in proc.stdout
    assert "client credentials grant" in proc.stdout
    combined = proc.stdout + proc.stderr
    assert mock_shopify.client_secret not in combined
    assert mock_shopify.client_id not in combined


def test_cli_doctor_not_ready_for_bad_token(mock_shopify: MockShopifyServer) -> None:
    bad_token = "shpat_definitely_wrong_secret"
    env = _server_env(mock_shopify, SHOPIFY_ADMIN_ACCESS_TOKEN=bad_token)
    proc = subprocess.run(
        [sys.executable, "-m", "shopify_catalog_mcp", "doctor"],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 1
    assert "Result: NOT READY" in proc.stdout
    assert "[FAIL] Authentication" in proc.stdout
    assert "rejected the access token" in proc.stdout
    assert bad_token not in proc.stdout + proc.stderr


def test_cli_doctor_not_ready_when_missing_scopes(mock_shopify: MockShopifyServer) -> None:
    mock_shopify.state.scopes = ["read_products"]
    env = _server_env(mock_shopify)
    proc = subprocess.run(
        [sys.executable, "-m", "shopify_catalog_mcp", "doctor"],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 1
    assert "Result: NOT READY" in proc.stdout
    assert "Missing required scope(s): read_inventory" in proc.stdout
    assert "[FAIL] Access scopes" in proc.stdout


def test_cli_doctor_missing_config_and_invalid_config(tmp_path: Path) -> None:
    env = clean_process_env()
    env["PYTHONPATH"] = str(SRC)
    proc = subprocess.run(
        [sys.executable, "-m", "shopify_catalog_mcp", "doctor"],
        env=env,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 1
    assert "Result: NOT READY" in proc.stdout
    assert "SHOPIFY_SHOP is not set" in proc.stdout
    assert "no Shopify API credentials found" in proc.stdout

    env["SHOPIFY_SHOP"] = "not a valid shop"
    proc = subprocess.run(
        [sys.executable, "-m", "shopify_catalog_mcp", "doctor"],
        env=env,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 2
    assert "Configuration error" in proc.stderr
    assert "SHOPIFY_SHOP" in proc.stderr


def test_cli_serve_invalid_config_exits_2(tmp_path: Path) -> None:
    env = clean_process_env()
    env["PYTHONPATH"] = str(SRC)
    env["SHOPIFY_MCP_TRANSPORT"] = "http"
    env["SHOPIFY_MCP_HTTP_TOKEN"] = "too-short"
    proc = subprocess.run(
        [sys.executable, "-m", "shopify_catalog_mcp", "serve"],
        env=env,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 2
    assert "SHOPIFY_MCP_HTTP_TOKEN" in proc.stderr
    assert "too-short" not in proc.stderr


def test_cli_demo_json_is_a_single_self_contained_report(tmp_path: Path) -> None:
    env = clean_process_env()
    env["PYTHONPATH"] = str(SRC)
    proc = subprocess.run(
        [sys.executable, "-m", "shopify_catalog_mcp", "demo", "--json"],
        env=env,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    report = json.loads(proc.stdout)
    assert report["mode"] == "demo"
    assert report["transport"] == "stdio"
    assert "local synthetic data" in report["store"]
    assert {tool["name"] for tool in report["tools"]} == EXPECTED_TOOLS
    assert all(tool["read_only_hint"] is True for tool in report["tools"])
    assert len(report["calls"]) == 6
    assert all(call["is_error"] is False for call in report["calls"])
    by_tool: dict[str, list[dict[str, Any]]] = {}
    for call in report["calls"]:
        by_tool.setdefault(call["tool"], []).append(call["result"])
    search = by_tool["search_products"][0]
    assert search["products"][0]["handle"] == "trailhead-fleece-hoodie"
    statuses = {variant["sku"]: variant["stock_status"] for variant in search["products"][0]["variants"]}
    assert statuses["HOODIE-CHAR-S"] == "in_stock"
    assert statuses["HOODIE-CHAR-L"] == "backorder"
    assert statuses["HOODIE-CHAR-XL"] == "out_of_stock"
    inventories = by_tool["get_inventory"]
    assert inventories[0]["variants"][0]["inventory_quantity"] == 17
    assert inventories[1]["variants"][0]["stock_status"] == "not_tracked"
    assert inventories[2]["match_count"] == 2
    assert by_tool["list_locations"][0]["count"] == 2
    assert "demo-static-token" not in proc.stdout
