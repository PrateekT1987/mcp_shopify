"""Shared fixtures for the Shopify catalog MCP test-suite."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Iterator

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from shopify_catalog_mcp.client import ShopifyClient
from shopify_catalog_mcp.config import Settings
from shopify_catalog_mcp.mock_shopify import MockShopifyServer
from shopify_catalog_mcp.service import CatalogService


def clean_process_env() -> dict[str, str]:
    """A copy of the environment with no SHOPIFY_* variables."""
    return {key: value for key, value in os.environ.items() if not key.startswith("SHOPIFY_")}


@pytest.fixture()
def mock_shopify() -> Iterator[MockShopifyServer]:
    with MockShopifyServer() as server:
        yield server


def static_settings(mock: MockShopifyServer, **overrides: Any) -> Settings:
    env = {
        "SHOPIFY_SHOP": "demo-store",
        "SHOPIFY_ADMIN_ACCESS_TOKEN": mock.access_token,
        "SHOPIFY_API_BASE_URL": mock.base_url,
        "SHOPIFY_MAX_RETRIES": "1",
        "SHOPIFY_RETRY_BACKOFF_SECONDS": "0",
        "SHOPIFY_TIMEOUT_SECONDS": "5",
    }
    env.update({key: str(value) for key, value in overrides.items()})
    return Settings.from_env(env)


def client_credentials_settings(mock: MockShopifyServer, **overrides: Any) -> Settings:
    env = {
        "SHOPIFY_SHOP": "demo-store",
        "SHOPIFY_CLIENT_ID": mock.client_id,
        "SHOPIFY_CLIENT_SECRET": mock.client_secret,
        "SHOPIFY_API_BASE_URL": mock.base_url,
        "SHOPIFY_MAX_RETRIES": "1",
        "SHOPIFY_RETRY_BACKOFF_SECONDS": "0",
        "SHOPIFY_TIMEOUT_SECONDS": "5",
    }
    env.update({key: str(value) for key, value in overrides.items()})
    return Settings.from_env(env)


@pytest.fixture()
async def catalog_service(mock_shopify: MockShopifyServer) -> Any:
    client = ShopifyClient(static_settings(mock_shopify))
    try:
        yield CatalogService(client)
    finally:
        await client.aclose()
