# Shopify Catalog MCP (read-only)

A small, security-focused [Model Context Protocol](https://modelcontextprotocol.io/) server that lets an AI assistant answer questions about a Shopify store's **product catalog** and **stock levels**, without any ability to change store data.

It speaks to the Shopify **Admin GraphQL API** using a fixed set of four read-only tools. There is no generic GraphQL tool, no mutation document in the codebase, and no order, customer, or checkout access.

## Contents

- [What you get](#what-you-get)
- [Quick start: verify it works offline](#quick-start-verify-it-works-offline)
- [1. Set up Shopify Admin API access](#1-set-up-shopify-admin-api-access)
- [2. Configure `.env`](#2-configure-env)
- [3. Run `doctor` against your store](#3-run-doctor-against-your-store)
- [4. Connect your MCP client](#4-connect-your-mcp-client)
- [5. Test with product and stock lookups](#5-test-with-product-and-stock-lookups)
- [Tool reference](#tool-reference)
- [Stock status rules](#stock-status-rules)
- [Optional: Streamable HTTP transport](#optional-streamable-http-transport)
- [Security model](#security-model)
- [Configuration reference](#configuration-reference)
- [Testing](#testing)
- [Troubleshooting](#troubleshooting)
- [API versions and maintenance](#api-versions-and-maintenance)
- [Project layout](#project-layout)

## What you get

| Tool | Purpose |
| --- | --- |
| `search_products` | Find products by text or Shopify search syntax; see variants, SKUs, prices, and stock summary. |
| `get_product` | Full details for one product by ID or handle: description, images, options, variants. |
| `get_inventory` | Per-location stock for a SKU, variant ID, or product ID. |
| `list_locations` | Active inventory locations and their IDs. |

- **Read-only by construction:** only the allowlisted queries in `src/shopify_catalog_mcp/queries.py` can be sent, and every tool is annotated `readOnlyHint: true`, `destructiveHint: false`.
- **Minimal Shopify scopes:** `read_products` and `read_inventory` only. `read_inventory` also covers inventory locations, so no other scope is needed.
- **Two authentication modes:** client credentials for a Dev Dashboard app (recommended; tokens cached and refreshed automatically) or a static Admin API token from an existing legacy admin-created custom app.
- **No credentials required to try it:** `demo` starts a synthetic local Shopify-compatible store, launches the real MCP server over stdio, and calls its tools through the MCP client.

The project is already installed in editable mode in this workspace at `/data/freelancers/mcp_shopify/.venv`. The notes below use the commands:

```bash
cd /data/freelancers/mcp_shopify
.venv/bin/shopify-catalog-mcp --help
```

If you move the project or create a fresh environment:

```bash
python3 -m venv .venv
uv pip install --python .venv/bin/python -e ".[dev]"
```

(Python 3.11 or newer is required. Plain pip also works: `.venv/bin/python -m pip install -e ".[dev]"`.)

## Quick start: verify it works offline

```bash
cd /data/freelancers/mcp_shopify
.venv/bin/shopify-catalog-mcp demo
```

Expected: the real MCP server is spawned over stdio, lists four tools with `readOnlyHint=True`, and runs six lookups against the synthetic "Demo Outdoor Supply" store:

- `search_products(query='hoodie')` → Trailhead Fleece Hoodie with four variants (`in_stock`, `backorder`, `out_of_stock`)
- `get_product(handle='trailhead-fleece-hoodie')`
- `get_inventory(sku='HOODIE-CHAR-S')` → 17 available across Warehouse (14) and Downtown Flagship (3)
- `get_inventory(sku='MUG-CEDAR-350')` → `not_tracked` (inventory isn't tracked for that variant)
- `get_inventory(product_id='gid://shopify/Product/1002')`
- `list_locations()`

It finishes with `Demo finished: 6/6 tool calls succeeded.` No Shopify credentials or network access are used. Demo data is synthetic; image URLs use `cdn.example.com`.

`demo --json` prints one JSON document with the tools and all six tool results, useful for scripts or inspection.

You can also run the test suite without any store credentials:

```bash
.venv/bin/python -m pytest
```

## 1. Set up Shopify Admin API access

You need permission to install apps and approve scopes on the store. Shopify's current app setup (as of December 2026) no longer allows **creating new** admin-created custom apps; new apps are created in the [Shopify Dev Dashboard](https://dev.shopify.com/dashboard/). Use one of these two paths.

### Option A — New setup: Dev Dashboard app + client credentials (recommended)

The server exchanges the app's Client ID and Client secret for 24-hour Admin API tokens automatically; no token copying is needed.

1. Open the [Dev Dashboard](https://dev.shopify.com/dashboard/) and select **Apps** → **Create app** → **Start from Dev Dashboard**. Name the app (for example, `Catalog MCP Read Only`) and select **Create**.
2. Open the app's **Versions** page and select **Create version**. Configure:
   - **App URL:** keep the default (the app is not embedded in the Shopify admin). For example, Shopify's suggested `https://shopify.dev/apps/default-app-home`.
   - **Allowed redirection URL(s):** leave empty (not used by the client credentials grant).
   - **Webhooks API version:** leave at the default; it does not change the Admin GraphQL version this server uses.
   - **Scopes:** add exactly `read_products` and `read_inventory`. Do **not** add `write_products`, `write_inventory`, or any order scope.
   - Select **Release**.
3. Install the app on your store: open the app in the Dev Dashboard and select **Install app** (or use the action menu) → choose your store → **Install**. If prompted, approve the two read scopes.
   If your store does not appear in the install flow, it belongs to a different Shopify organization than the app; see [Troubleshooting](#troubleshooting) before continuing.
4. In the Dev Dashboard, open the app's **Settings** and copy the **Client ID** and **Client secret**.

You will put these in `.env` as `SHOPIFY_CLIENT_ID` and `SHOPIFY_CLIENT_SECRET`.

> **Shopify requirement:** the client credentials grant only works when the app and the store are in the **same Shopify organization**. The `doctor` command will tell you if this is the problem (`shop_not_permitted`). For a single merchant's own store this is normally the case.

Reference: [Create apps using the Dev Dashboard](https://shopify.dev/docs/apps/build/dev-dashboard/create-apps-using-dev-dashboard) and [Authenticate an app for stores in your organization](https://shopify.dev/docs/apps/build/authentication-authorization/client-credentials-grant).

### Option B — Existing legacy admin-created custom app + static token

Use this only if you already have an admin-created custom app (these can no longer be created new; existing ones keep working).

1. In the Shopify admin, go to **Settings** → **Apps and sales channels** → **Develop apps** and open the app.
2. On the app's configuration page, ensure the Admin API access scopes include **only** `read_products` and `read_inventory`, then save.
   If the app has moved to the Dev Dashboard, change scopes there instead: manage scopes → **Create version** with the two scopes → **Release** → back in the Shopify admin, use **Review access** → **Update** to approve them.
3. On the app's **API credentials** page, reveal the **Admin API access token** and copy it (it normally starts with `shpat_`).

You will put this in `.env` as `SHOPIFY_ADMIN_ACCESS_TOKEN`. Treat it like a password: it is valid until the app is uninstalled or the token is replaced.

Reference: [Maintain admin-created custom apps](https://shopify.dev/docs/apps/build/authentication-authorization/legacy/admin-custom-apps).

> If both a static token and client credentials are configured, the static token is used. Leave the unused method blank/commented in `.env`.

## 2. Configure `.env`

Create a local `.env` from the template and restrict its permissions:

```bash
cd /data/freelancers/mcp_shopify
cp .env.example .env
chmod 600 .env
```

Edit `.env`. For **Option A (client credentials)**:

```dotenv
SHOPIFY_SHOP=your-store
SHOPIFY_CLIENT_ID=your-client-id
SHOPIFY_CLIENT_SECRET=your-client-secret
```

For **Option B (existing legacy static token)**:

```dotenv
SHOPIFY_SHOP=your-store
SHOPIFY_ADMIN_ACCESS_TOKEN=shpat_your_token_here
```

Notes:

- `SHOPIFY_SHOP` is your store's `myshopify.com` subdomain, for example `your-store` (or `your-store.myshopify.com`). It is **not** your custom domain and must not include `https://` or a path.
- `.env` is listed in `.gitignore` and must never be committed or shared.
- Variables already exported in the environment override `.env`.
- The server looks for `./.env` in its working directory and the project's `.env`. When launched by an MCP client with an arbitrary working directory, set `SHOPIFY_MCP_ENV_FILE=/data/freelancers/mcp_shopify/.env` in the client config's `env` block (or in the environment).

## 3. Run `doctor` against your store

```bash
.venv/bin/shopify-catalog-mcp doctor
```

This is read-only. It checks, in order:

1. **Configuration** — required settings are present and valid.
2. **Authentication** — exchanges credentials if needed and queries the shop's name/domain/currency.
3. **Access scopes** — lists the scopes actually granted to the installation and checks for `read_products` and `read_inventory`.
4. **Product access** — runs a one-product `products` query (the store may be empty).
5. **Location access** — runs a one-location `locations` query (the store may have no active locations).

A ready store ends with:

```text
  Result: READY - credentials work and the server can read products and inventory.
```

Exit codes: `0` ready, `1` not ready (fix the `FAIL` items), `2` invalid configuration. Secrets and tokens are never printed. If the scope-list check itself cannot run, it is shown as `WARN` as long as product and location reads prove access.

## 4. Connect your MCP client

### stdio (default, recommended)

Add a server entry to your MCP client's configuration. This `mcpServers` shape is used by Claude Desktop, Cursor, Windsurf, and most compatible clients (check your client's docs for its exact file location):

```json
{
  "mcpServers": {
    "shopify-catalog": {
      "command": "/data/freelancers/mcp_shopify/.venv/bin/shopify-catalog-mcp",
      "args": ["serve"],
      "env": {
        "SHOPIFY_MCP_ENV_FILE": "/data/freelancers/mcp_shopify/.env",
        "SHOPIFY_MCP_LOG_LEVEL": "WARNING"
      }
    }
  }
}
```

Replace `/data/freelancers/mcp_shopify` if you moved the project. The `env` block contains only the path to the secrets file, not the secrets themselves. Restart or reload your MCP client, then confirm the server `shopify-catalog` is connected and lists `search_products`, `get_product`, `get_inventory`, and `list_locations`.

No HTTP port is opened in stdio mode. The server logs to stderr only; stdout carries MCP protocol messages.

### Streamable HTTP (optional)

If your client or setup needs a URL instead of a subprocess, see [Optional: Streamable HTTP transport](#optional-streamable-http-transport).

## 5. Test with product and stock lookups

Once connected, ask the assistant in plain language. For example:

| Ask | Tool the assistant should call |
| --- | --- |
| "Search my Shopify catalog for hoodies." | `search_products({"query": "hoodie"})` |
| "List my draft products." | `search_products({"status": "draft"})` |
| "Show me full details, options, and variants for `trailhead-fleece-hoodie`." | `get_product({"handle": "trailhead-fleece-hoodie"})` |
| "What's the stock for SKU `HOODIE-CHAR-S`?" | `get_inventory({"sku": "HOODIE-CHAR-S"})` |
| "How much of SKU `HOODIE-CHAR-S` is available at Warehouse?" | `list_locations({})`, then `get_inventory({"sku": "HOODIE-CHAR-S", "location_id": "<Warehouse location id>"})` |
| "Check inventory for all variants of product 1002." | `get_inventory({"product_id": "1002"})` |
| "What locations does my store have?" | `list_locations({})` |

Replace the example values with your own store's handles, SKUs, and IDs (get them from a `search_products` call first). A typical `get_inventory` result looks like this:

```json
{
  "currency": "USD",
  "lookup": {"by": "sku", "value": "HOODIE-CHAR-S"},
  "location_filter": null,
  "match_count": 1,
  "has_more": false,
  "next_cursor": null,
  "inventory_levels_matched": 2,
  "variants": [
    {
      "variant_id": "gid://shopify/ProductVariant/2001",
      "variant_title": "Small / Charcoal",
      "sku": "HOODIE-CHAR-S",
      "product_id": "gid://shopify/Product/1001",
      "product_title": "Trailhead Fleece Hoodie",
      "product_handle": "trailhead-fleece-hoodie",
      "product_status": "ACTIVE",
      "price": "68.00",
      "compare_at_price": "80.00",
      "options": {"Size": "Small", "Color": "Charcoal"},
      "available_for_sale": true,
      "stock_status": "in_stock",
      "inventory_tracked": true,
      "inventory_policy": "DENY",
      "inventory_quantity": 17,
      "sellable_online_quantity": 17,
      "inventory_item_id": "gid://shopify/InventoryItem/2001",
      "locations_total": 2,
      "locations_truncated": false,
      "inventory_levels_shown": 2,
      "inventory_levels": [
        {
          "location_id": "gid://shopify/Location/1",
          "location_name": "Warehouse",
          "available": 14,
          "on_hand": 18,
          "committed": 4,
          "incoming": 20
        },
        {
          "location_id": "gid://shopify/Location/2",
          "location_name": "Downtown Flagship",
          "available": 3,
          "on_hand": 4,
          "committed": 1,
          "incoming": 0
        }
      ]
    }
  ]
}
```

This is synthetic demo output; your store's structure will be the same with your own data.

## Tool reference

All tools return structured JSON content in `snake_case`. Shopify global IDs are preserved (for example `gid://shopify/Product/1001` and `gid://shopify/Location/1`). Numeric IDs are accepted as input for convenience and converted to global IDs. Invalid input or missing products/variants produce a normal MCP tool error whose text explains the problem.

### `search_products`

Search or browse the product catalog. **Read-only.**

| Argument | Type | Default | Notes |
| --- | --- | --- | --- |
| `query` | string, max 200 chars | none | Free text (for example `fleece hoodie`) or Shopify search syntax (for example `title:hoodie AND vendor:Northwind`, `tag:winter`, `sku:HOODIE-CHAR-S`). |
| `status` | `active`, `draft`, `archived`, `unlisted`, `all` | `active` | Draft, archived, and unlisted products are hidden unless requested. |
| `limit` | integer 1–20 | 10 | Page size. |
| `cursor` | string | none | Pass `next_cursor` from a previous result to get the next page. |

The effective Shopify query is returned as `effective_query`, for example `status:active AND (hoodie)`. Each product includes its first 10 variants (as a summary), `variants_total`, and `variants_truncated`. Descriptions are truncated at about 280 characters in search results; use `get_product` for full text. If nothing matches, the call succeeds with `count: 0` and a `message` hint.

### `get_product`

Get one product with full details. **Read-only.**

| Argument | Type | Notes |
| --- | --- | --- |
| `product_id` | string | Numeric ID or `gid://shopify/Product/...`. Provide exactly one of `product_id` or `handle`. |
| `handle` | string | Product handle, for example `trailhead-fleece-hoodie`. A storefront URL containing `/products/<handle>` is also accepted. |

Returns title, handle, status, vendor, product type, tags, full description, online store URL, timestamps, images (the featured media plus up to 6 media images, deduplicated), product options and option values, `total_inventory`, `tracks_inventory`, and up to 100 variants. Each variant includes `id`, `title`, `sku`, `price`, `compare_at_price`, `options` (name → value), `available_for_sale`, `stock_status`, `inventory_quantity`, `sellable_online_quantity`, `inventory_policy`, `inventory_tracked`, and `inventory_item_id`. `variants_total` and `variants_truncated` report if more variants exist than the 100 returned.

A missing product is reported as a tool error (`No product found...`). For per-location stock, pass the product ID to `get_inventory`.

### `get_inventory`

Look up current stock for a SKU, a variant, or every variant of a product. **Read-only.**

| Argument | Type | Default | Notes |
| --- | --- | --- | --- |
| `sku` | string, max 100 chars | none | Exact, case-sensitive SKU match. Provide **exactly one** of `sku`, `variant_id`, or `product_id`. |
| `variant_id` | string | none | Numeric ID or `gid://shopify/ProductVariant/...`. |
| `product_id` | string | none | Numeric ID or `gid://shopify/Product/...`. |
| `location_id` | string | none | Optional `Location` ID from `list_locations`. Filters the returned `inventory_levels` to that location. Summary quantities such as `inventory_quantity` still cover all locations. |
| `limit` | integer 1–10 | 10 | Maximum variants per page for `sku` and `product_id` lookups (not used for `variant_id`). |
| `cursor` | string | none | Pass `next_cursor` from a previous `sku` or `product_id` lookup to get the next page. Not supported with `variant_id`. |

Each returned variant includes product identity (`product_id`, `product_title`, `product_handle`, `product_status`), SKU, price, compare-at price, option values, availability and stock flags, totals (`inventory_quantity`, `sellable_online_quantity`), `inventory_item_id`, location counts (`locations_total`, `locations_truncated`, `inventory_levels_shown`), and `inventory_levels`: up to **10** locations per variant, each with `location_id`, `location_name`, `available`, `on_hand`, `committed`, and `incoming`.

Behaviour to know:

- **Unknown SKU:** returns a successful empty result (`match_count: 0`, `variants: []`) with a `message`. SKU matching is exact; use `search_products` to discover SKUs.
- **Unknown variant or product ID:** tool error (`No product variant found...` / `No product found...`).
- **`locations_truncated: true`:** the variant has more than 10 inventory locations; only the first 10 levels are returned. `locations_total` is the true count. A `location_id` filter only sees the returned levels.
- **Untracked inventory:** `inventory_tracked: false`, `inventory_quantity: null`, `stock_status: "not_tracked"`, and no location levels.
- **Pagination:** `has_more` and `next_cursor` apply to the list of variants for `sku`/`product_id` lookups.

### `list_locations`

List active inventory locations. **Read-only.**

| Argument | Type | Default | Notes |
| --- | --- | --- | --- |
| `limit` | integer 1–50 | 25 | Page size. |
| `cursor` | string | none | Pass `next_cursor` from the previous page. |

Returns each location's `id`, `name`, `is_active`, `fulfills_online_orders`, `has_active_inventory`, `ships_inventory`, `is_fulfillment_service`, and address fields (`address1`, `address2`, `city`, `province`, `province_code`, `country`, `country_code`, `zip`). Use the location's `id` as `location_id` in `get_inventory`.

## Resources

This server exposes three [MCP resources](https://modelcontextprotocol.io/specification/2024-11-05#resources) that clients can browse or read for contextual information:

| Resource URI | Title | Description |
| --- | --- | --- |
| `shopify://config` | shop-config | Non-secret summary of this server's Shopify connection: store domain, API version, auth mode, required scopes, and available tools. Credentials are never included. |
| `shopify://search-syntax` | search-syntax | Product search syntax guide: how to write `search_products` queries using free text and Shopify search filters, with examples. |
| `shopify://locations` | store-locations | Current active inventory locations (ID, name, address, capabilities). Read-only. |

### `shopify://config`

Returns a JSON object with the server name, version, transport mode, store domain (without credentials), auth mode (`static_token` or `client_credentials`), required scopes (`read_products`, `read_inventory`), available tools, and a read-only note. This is the primary resource for client discovery.

### `shopify://search-syntax`

Returns a Markdown document (`text/markdown`) with the Shopify product search syntax guide: free text searches, filter syntax (`title:...`, `product_type:...`, `vendor:...`, `tag:...`, `sku:...`, `handle:...`, `variant_title:...`), quoting rules, prefix matching, and links to Shopify documentation.

### `shopify://locations`

Returns the same active-inventory-location data that the `list_locations` tool returns, in JSON format. Clients can read this resource to discover location IDs without calling the tool.

## Prompts

This server exposes three [MCP prompts](https://modelcontextprotocol.io/specification/2024-11-05#prompts) that guide the AI assistant through common read-only workflows. Each prompt returns a sequence of user messages that describe which tools to call and how to interpret the results.

### `analyze_product`

Guides a full read-only analysis of one product: details, variants, pricing, and per-location stock. The assistant should:

1. Call `get_product` with the product ID or handle.
2. Call `get_inventory` with the product's ID to get per-location stock for its variants.
3. Summarize: product description, price range and compare-at prices, which variants are `in_stock` / `out_of_stock` / `backorder` / `not_tracked` (with quantities), how stock is spread across locations, and anything unusual (missing descriptions or images, variant count, etc.).

### `check_stock`

Guides a stock lookup for one SKU: totals, per-location breakdown, and restock signals. The assistant should:

1. Call `get_inventory` with that SKU to get its total sellable quantity, `stock_status`, and per-location levels.
2. If no exact match is found, say so and use `search_products` with `sku:<value>` or free text to suggest the closest real SKUs.
3. Report: total available, whether it is `in_stock` / `out_of_stock` / `backorder` / `not_tracked`, the per-location breakdown (`available`, `on_hand`, `committed`, `incoming`), and whether incoming stock suggests a restock is on the way.

### `inventory_health`

Guides a store-wide inventory review: surface out-of-stock, low-stock, and backordered variants. The assistant should:

1. Call `list_locations` to see where stock is held.
2. Call `search_products` with `status='active'` (use pagination to cover the catalog) and note each variant's `stock_status` and `inventory_quantity`.
3. For variants that look `out_of_stock` or `backordered`, call `get_inventory` on the product for the per-location breakdown and any incoming quantities.
4. Summarize: which products/variants are out of stock or low (quantities and locations), which are on backorder, which have incoming restocks, and which locations hold most of the stock. Highlight anything urgent.

## Client Handoff

This section is for the client who will set up and run the MCP server. If you are a developer, skip to the "Quick start" section.

### Prerequisites

- A [Shopify store](https://www.shopify.com/) where you have admin access.
- A [Shopify Dev Dashboard](https://dev.shopify.com/dashboard/) account (for Option A) or access to an existing [legacy admin-created custom app](https://shopify.dev/docs/apps/build/authentication-authorization/legacy/admin-custom-apps) on the store (for Option B).

### Step-by-step setup

#### Option A — Dev Dashboard app + client credentials (recommended)

1. Open the [Dev Dashboard](https://dev.shopify.com/dashboard/) and select **Apps** → **Create app** → **Start from Dev Dashboard**. Name the app (for example, `Catalog MCP Read Only`) and select **Create**.
2. Open the app's **Versions** page and select **Create version**. Configure:
   - **App URL:** keep the default (the app is not embedded in the Shopify admin). For example, Shopify's suggested `https://shopify.dev/apps/default-app-home`.
   - **Allowed redirection URL(s):** leave empty (not used by the client credentials grant).
   - **Webhooks API version:** leave at the default; it does not change the Admin GraphQL version this server uses.
   - **Scopes:** add exactly `read_products` and `read_inventory`. Do **not** add `write_products`, `write_inventory`, or any order scope.
   - Select **Release**.
3. Install the app on your store: open the app in the Dev Dashboard and select **Install app** (or use the action menu) → choose your store → **Install**. If prompted, approve the two read scopes.
   If your store does not appear in the install flow, it belongs to a different Shopify organization than the app; see the "Troubleshooting" section before continuing.
4. In the Dev Dashboard, open the app's **Settings** and copy the **Client ID** and **Client secret**.

#### Option B — Existing legacy admin-created custom app + static token

Use this only if you already have an admin-created custom app on the store (these can no longer be created new; existing ones keep working).

1. In the Shopify admin, go to **Settings** → **Apps and sales channels** → **Develop apps** and open the app.
2. On the app's configuration page, ensure the Admin API access scopes include **only** `read_products` and `read_inventory`, then save.
   If the app has moved to the Dev Dashboard, change scopes there instead: manage scopes → **Create version** with the two scopes → **Release** → back in the Shopify admin, use **Review access** → **Update** to approve them.
3. On the app's **API credentials** page, reveal the **Admin API access token** and copy it (it normally starts with `shpat_`).

### Configure `.env`

```bash
cd /data/freelancers/mcp_shopify
cp .env.example .env
chmod 600 .env
```

Edit `.env`. For **Option A (client credentials)**:

```dotenv
SHOPIFY_SHOP=your-store
SHOPIFY_CLIENT_ID=your-client-id
SHOPIFY_CLIENT_SECRET=your-client-secret
```

For **Option B (existing legacy static token)**:

```dotenv
SHOPIFY_SHOP=your-store
SHOPIFY_ADMIN_ACCESS_TOKEN=shpat_your_token_here
```

- `SHOPIFY_SHOP` is your store's `myshopify.com` subdomain, for example `your-store` (or `your-store.myshopify.com`). It is **not** your custom domain and must not include `https://` or a path.
- `.env` is listed in `.gitignore` and must never be committed or shared.
- Variables already exported in the environment override `.env`.
- When launched by an MCP client from a different working directory, set `SHOPIFY_MCP_ENV_FILE=/data/freelancers/mcp_shopify/.env` in the client config's `env` block (or in the environment).

### Connect the MCP client

#### stdio (default, recommended)

Add a server entry to your MCP client's configuration. This `mcpServers` shape is used by Claude Desktop, Cursor, Windsurf, and most compatible clients:

```json
{
  "mcpServers": {
    "shopify-catalog": {
      "command": "/data/freelancers/mcp_shopify/.venv/bin/shopify-catalog-mcp",
      "args": ["serve"],
      "env": {
        "SHOPIFY_MCP_ENV_FILE": "/data/freelancers/mcp_shopify/.env",
        "SHOPIFY_MCP_LOG_LEVEL": "WARNING"
      }
    }
  }
}
```

Replace `/data/freelancers/mcp_shopify` if you moved the project. The `env` block contains only the path to the secrets file, not the secrets themselves. Restart or reload your MCP client, then confirm the server `shopify-catalog` is connected and lists `search_products`, `get_product`, `get_inventory`, and `list_locations`.

#### Streamable HTTP (optional)

If your client or setup needs a URL instead of a subprocess:

1. Generate a bearer token of at least 32 characters:

   ```bash
   python3 -c "import secrets; print(secrets.token_urlsafe(32))"
   ```

2. Set these in `.env` (or the environment):

   ```dotenv
   SHOPIFY_MCP_TRANSPORT=http
   SHOPIFY_MCP_HTTP_HOST=127.0.0.1
   SHOPIFY_MCP_HTTP_PORT=8765
   SHOPIFY_MCP_HTTP_TOKEN=your-generated-token
   ```

3. Start the server:

   ```bash
   .venv/bin/shopify-catalog-mcp serve
   ```

   The MCP endpoint is `http://127.0.0.1:8765/mcp`. Every request must send `Authorization: Bearer <token>`; missing or incorrect tokens get HTTP `401`. The server will refuse to start in HTTP mode without a token of at least 32 characters.

4. Point an HTTP-capable MCP client at the URL with that header. Client configuration keys vary; the essential parts are:

   ```json
   {
     "mcpServers": {
       "shopify-catalog": {
         "url": "http://127.0.0.1:8765/mcp",
         "headers": {
           "Authorization": "Bearer your-generated-token"
         }
       }
     }
   }
   ```

   If your client uses a different key for URL servers (for example `"type": "http"` or `"streamableHttp"`), follow its documentation and keep the URL and header authoritative.

**Do not expose this HTTP endpoint directly to the internet.** It speaks plain HTTP and has no TLS. For remote access, keep `SHOPIFY_MCP_HTTP_HOST=127.0.0.1` and put a TLS-terminating reverse proxy in front of it, or tunnel over SSH/VPN. Use a distinct random bearer token, keep it secret, and rotate it if exposed. With a non-loopback bind host, the server logs a warning for this reason.

### Verify everything works

```bash
cd /data/freelancers/mcp_shopify
# 1. Check configuration and auth (read-only; never prints secrets)
.venv/bin/shopify-catalog-mcp doctor
# Expected: "Result: READY - credentials work and the server can read products and inventory."
# Exit code: 0 means READY; 1 means fix the FAIL items; 2 means invalid configuration.

# 2. Run the offline demo (no Shopify credentials needed)
.venv/bin/shopify-catalog-mcp demo
# Expected: "Demo finished: 6/6 tool calls succeeded."
# Spawns a real MCP server over stdio, calls its tools through the MCP client,
# against a synthetic "Demo Outdoor Supply" store.

# 3. Run the full test suite (offline, no store needed)
.venv/bin/python -m pytest
# Expected: 180 tests passed (configuration, auth, catalog logic, and MCP end-to-end).
```

### Design notes

- **No write capability by design.** This server can look up products and inventory but cannot create, update, delete, publish, or archive products; change prices, variants, or inventory; create or modify orders, draft orders, fulfillments, refunds, or customers; access themes, discounts, or analytics. If you later add a write-capable app or token, that is outside this server's scope and protections.
- **Least-privilege Shopify access.** Only `read_products` and `read_inventory` scopes are requested. Shopify enforces these server-side: even if someone extracted the token, it cannot write products, adjust inventory, or touch orders.
- **Secrets stay out of output.** Credentials are loaded only from environment/`.env`. Settings fields holding secrets use `repr=False`; `doctor` and error messages never print tokens or client secrets; only variable names appear in hints. The test suite checks output/logs for leaks.
- **Offline demo.** `demo` discards all `SHOPIFY_*` variables before starting, uses a local mock server on a random loopback port, and never contacts Shopify. The mock only accepts two endpoints with fixed synthetic data.

## Stock status rules

Each variant gets a compact `stock_status` derived from Shopify's fields:

| `stock_status` | Meaning |
| --- | --- |
| `in_stock` | Inventory is tracked, the variant is available for sale, and `inventory_quantity > 0`. |
| `backorder` | Inventory is tracked and the variant is available for sale, but `inventory_quantity <= 0` (for example, `inventory_policy` is `CONTINUE`). Shopify still offers it for purchase, though a restock date isn't guaranteed. |
| `out_of_stock` | Inventory is tracked and the variant is not available for sale (`available_for_sale: false`). |
| `not_tracked` | Shopify does not track inventory for this variant (`inventory_tracked: false`). Quantity is unknown (`inventory_quantity: null`); rely on `available_for_sale`. |

`available_for_sale`, `inventory_quantity`, `sellable_online_quantity`, `inventory_policy`, and per-location raw quantities are returned alongside the derived status so the assistant can explain the underlying data. `inventory_quantity` is Shopify's total sellable quantity for the variant across all locations; `inventory_levels` shows how it breaks down by location.

## Optional: Streamable HTTP transport

stdio is the default and recommended transport because it exposes no network port and keeps credentials on the local process. HTTP is available for clients that require a URL.

1. Generate a bearer token of at least 32 characters:

   ```bash
   python3 -c "import secrets; print(secrets.token_urlsafe(32))"
   ```

2. Set these in `.env` (or the environment):

   ```dotenv
   SHOPIFY_MCP_TRANSPORT=http
   SHOPIFY_MCP_HTTP_HOST=127.0.0.1
   SHOPIFY_MCP_HTTP_PORT=8765
   SHOPIFY_MCP_HTTP_TOKEN=your-generated-token
   ```

3. Start the server:

   ```bash
   .venv/bin/shopify-catalog-mcp serve
   ```

   The MCP endpoint is `http://127.0.0.1:8765/mcp`. Every request must send `Authorization: Bearer <token>`; missing or incorrect tokens get HTTP `401`. The server will refuse to start in HTTP mode without a token of at least 32 characters.

4. Point an HTTP-capable MCP client at the URL with that header. Client configuration keys vary; the essential parts are:

   ```json
   {
     "mcpServers": {
       "shopify-catalog": {
         "url": "http://127.0.0.1:8765/mcp",
         "headers": {
           "Authorization": "Bearer your-generated-token"
         }
       }
     }
   }
   ```

   If your client uses a different key for URL servers (for example `"type": "http"` or `"streamableHttp"`), follow its documentation and keep the URL and header authoritative.

**Do not expose this HTTP endpoint directly to the internet.** It speaks plain HTTP and has no TLS. For remote access, keep `SHOPIFY_MCP_HTTP_HOST=127.0.0.1` and put a TLS-terminating reverse proxy in front of it, or tunnel over SSH/VPN. Use a distinct random bearer token, keep it secret, and rotate it if exposed. With a non-loopback bind host, the server logs a warning for this reason.

## Security model

- **No mutation capability.** `ShopifyClient.query()` accepts only operation names in the `QUERIES` allowlist (11 documents: 7 lookups + 4 health checks), and every document in `queries.py` is a `query` or fragment. There is no mutation document, no generic GraphQL pass-through tool, and no order/customer code. Tests assert the allowlist contains only read-only operations.
- **Least-privilege Shopify access.** Request only `read_products` and `read_inventory`. Shopify enforces these server-side: even if someone extracted the token, it cannot write products, adjust inventory, or touch orders. Avoid adding write scopes.
- **MCP read-only annotations.** All four tools advertise `readOnlyHint: true`, `destructiveHint: false`, `idempotentHint: true`. MCP clients can use these for permission prompts.
- **Secrets stay out of output.** Credentials are loaded only from environment/`.env`. Settings fields holding secrets use `repr=False`; `doctor` and error messages never print tokens or client secrets; only variable names appear in hints. The test suite checks output/logs for leaks.
- **Bounded inputs and outputs.** Limits are capped (20 products, 100 variants per product, 10 variants per inventory page, 10 location levels per variant, 50 locations), query text is limited to 200 characters, and control characters are stripped or rejected. This keeps accidental query cost and response size predictable.
- **Network hygiene.** Shopify requests go to `https://<shop>.myshopify.com`, don't follow redirects, use explicit timeouts, and retry only idempotent reads on network errors, HTTP 429/5xx, and GraphQL `THROTTLED` with capped backoff. `SHOPIFY_API_BASE_URL` must be HTTPS; plain HTTP is allowed only for loopback addresses (used by the local demo and tests).
- **Local-only default.** stdio transport spawns no listener. HTTP requires a bearer token and defaults to `127.0.0.1`.
- **Offline demo.** `demo` discards all `SHOPIFY_*` variables before starting, uses a local mock server on a random loopback port, and never contacts Shopify. The mock only accepts two endpoints with fixed synthetic data.

What this server **cannot** do: create, update, delete, publish, or archive products; change prices, variants, or inventory; create or modify orders, draft orders, fulfillments, refunds, or customers; access themes, discounts, or analytics. If you later add a write-capable app or token, that is outside this server's scope and protections.

Secrets handling checklist for you:

- Keep `.env` permissioned (`chmod 600 .env`) and out of version control.
- Protect your MCP client config if you put the HTTP bearer token in it.
- If a secret leaks, rotate the client secret in the Dev Dashboard (and reinstall/reissue tokens as Shopify requires) or replace the legacy static token; review the app's granted scopes.

## Configuration reference

All settings are optional unless noted; valid values are enforced at startup.

| Variable | Default | Description |
| --- | --- | --- |
| `SHOPIFY_SHOP` | none (required for real use) | Store's `myshopify.com` subdomain, for example `my-store` or `my-store.myshopify.com`. |
| `SHOPIFY_CLIENT_ID` | none | Dev Dashboard app Client ID (client credentials mode). |
| `SHOPIFY_CLIENT_SECRET` | none | Dev Dashboard app Client secret (client credentials mode). |
| `SHOPIFY_ADMIN_ACCESS_TOKEN` | none | Static token from an existing legacy admin-created custom app. Takes precedence over client credentials if both are set. |
| `SHOPIFY_API_VERSION` | `2026-10` | Stable quarterly Admin API version (`YYYY-01`, `-04`, `-07`, or `-10`). |
| `SHOPIFY_API_BASE_URL` | `https://<shop>.myshopify.com` | Override API origin for testing/proxy. HTTPS only, except loopback HTTP; no path, query, fragment, or embedded credentials. |
| `SHOPIFY_MCP_TRANSPORT` | `stdio` | `stdio` or `http` (`streamable-http` / `streamable_http` are accepted aliases). |
| `SHOPIFY_MCP_HTTP_HOST` | `127.0.0.1` | Bind host for HTTP transport. |
| `SHOPIFY_MCP_HTTP_PORT` | `8765` | Bind port for HTTP transport (1–65535). |
| `SHOPIFY_MCP_HTTP_TOKEN` | none | Required when transport is `http`; must be at least 32 characters. Clients must send it as a Bearer token. |
| `SHOPIFY_TIMEOUT_SECONDS` | `20` | Per-request timeout for Shopify and token calls (1–120). |
| `SHOPIFY_MAX_RETRIES` | `3` | Retries after the first failed attempt (0–6), for network errors, HTTP 429/5xx, and GraphQL `THROTTLED`. |
| `SHOPIFY_RETRY_BACKOFF_SECONDS` | `0.5` | Base exponential backoff in seconds (0–10), capped at 8 seconds, with up to 25% jitter. `Retry-After` is honored when present. |
| `SHOPIFY_MCP_LOG_LEVEL` | `WARNING` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, or `CRITICAL` (logs go to stderr). |
| `SHOPIFY_MCP_ENV_FILE` | none | Absolute or `~` path to a specific env file. When set, only that file is loaded (and it must exist). |

Environment loading behavior: variables already set in the process environment win over `.env` values. Without `SHOPIFY_MCP_ENV_FILE`, the server checks `./.env` in the current working directory and then the project `.env`, if those files exist.

CLI commands:

```text
shopify-catalog-mcp [serve] [--transport stdio|http] [--host HOST] [--port PORT]
shopify-catalog-mcp doctor
shopify-catalog-mcp demo [--json]
```

`serve` is the default when no subcommand is given. Use `--transport`, `--host`, and `--port` to override the corresponding environment values for a single run.

## Testing

```bash
cd /data/freelancers/mcp_shopify
.venv/bin/python -m pytest
.venv/bin/shopify-catalog-mcp demo
.venv/bin/shopify-catalog-mcp demo --json
```

The suite (180 tests as checked in) is fully offline and covers:

- **Configuration** (`tests/test_config.py`): shop/domain normalization, URL and version validation, credential modes, secret redaction from `repr`, transport/token rules, numeric bounds, env-file precedence.
- **Auth and client** (`tests/test_auth_client.py`): client-credentials token exchange/form encoding/caching/expiry refresh; static tokens; token endpoint error hints; operation allowlist; request shape and headers; retries for 429/5xx/network/timeout/GraphQL `THROTTLED` with backoff and `Retry-After`; 401 refresh-once for client credentials; friendly 401/403/scope errors; malformed response handling; no token leaks; no mutation documents.
- **Catalog logic** (`tests/test_service.py`): stock-status rules, input validation, pagination, status and text search, product details, SKU/variant/product inventory lookups, location filtering, 10-level truncation and warnings, unknown SKU vs. missing product/variant, and all health-check outcomes.
- **End-to-end MCP** (`tests/test_mcp_e2e.py`): real server over stdio and Streamable HTTP, tool list and read-only annotations, lookup flows, pagination, tool errors, client-credentials mode, HTTP 401/bearer auth, `doctor` exit codes and scope failures, and `demo --json`.

The tests never contact a real Shopify store; they use `httpx.MockTransport` and the local mock server in `mock_shopify.py`. `doctor` is the check that validates your real store.

If you have access to a development store, we strongly recommend running:

```bash
.venv/bin/shopify-catalog-mcp doctor
```

and sharing the `"Result: READY"` output (with any sensitive data redacted) as proof the server works against a live store. This builds client confidence and confirms the `read_products`/`read_inventory` scopes are properly granted.

## Troubleshooting

Run `doctor` first; its messages include the likely fix.

| Symptom | Likely cause and fix |
| --- | --- |
| `SHOPIFY_SHOP is not set` / invalid shop error | Set `SHOPIFY_SHOP` to the `myshopify.com` subdomain only, for example `my-store` or `my-store.myshopify.com`. Not your custom domain, not a URL with a path. |
| `no Shopify API credentials found` or `client credentials are incomplete` | Fill `SHOPIFY_CLIENT_ID` **and** `SHOPIFY_CLIENT_SECRET`, or `SHOPIFY_ADMIN_ACCESS_TOKEN`. Make sure the MCP client can find `.env` (use `SHOPIFY_MCP_ENV_FILE`). |
| HTTP 401 `Invalid API key or access token` | Static token is wrong, revoked, or from another store; or the app was uninstalled/reinstalled and the token changed. Copy the current token again. Client-credentials tokens refresh automatically; if using client credentials, recheck Client ID/secret. |
| HTTP 403 or GraphQL `ACCESS_DENIED` / "Access denied for products field" | The installation doesn't have the scope. In the Dev Dashboard create a version with `read_products` and `read_inventory`, release it, then in the Shopify admin approve the **New access requested** banner (Review access → Update). For first install, scopes are approved during install. |
| `shop_not_permitted` from the token endpoint | The client credentials grant only works when the app and store are in the same Shopify organization. Verify both appear under the same org in the [Dev Dashboard](https://dev.shopify.com/dashboard/). Dev stores must be created from the Dev Dashboard's **Dev stores** page, not elsewhere. For a store in a different organization, client credentials cannot be used; this server does not implement the authorization code/OAuth flow needed for that case. An existing legacy admin-created custom app token can still be used as `SHOPIFY_ADMIN_ACCESS_TOKEN` if you have one. |
| `app_not_installed` from the token endpoint | Install the app on the store from the Dev Dashboard (**Install app**), then retry. |
| `application_cannot_be_found` from the token endpoint | `SHOPIFY_CLIENT_ID` is wrong or belongs to a different app. Copy the **Client ID** from the app's **Settings** in the Dev Dashboard (not the numeric app ID from the URL). |
| `doctor` says missing scope `read_inventory` or `read_products` | The new app version hasn't been approved on the store, or the app isn't installed. Release the version with both scopes and approve the access request in the Shopify admin (or reinstall if the app wasn't installed). |
| Legacy app stops working after ~180 days of no API activity | Shopify pauses admin-created custom apps after 180 days without API activity. Open the app in the Dev Dashboard and select **Reactivate API access**; the existing token works again. |
| `Shopify GraphQL error: ... THROTTLED` or rate-limit error after retries | Shopify rate limit stayed active through the configured retries. Wait a few seconds and retry; reduce request frequency. |
| `Shopify did not respond in time` / `Could not reach Shopify` | Network, DNS, firewall, or a slow store. Check connectivity to `https://<shop>.myshopify.com`; raise `SHOPIFY_TIMEOUT_SECONDS` or `SHOPIFY_MAX_RETRIES` if needed. |
| `SHOPIFY_API_BASE_URL` error | Leave it unset for normal use. If you use a proxy, it must be a bare `https://` origin (HTTP is only allowed for loopback testing). |
| HTTP transport exits with a token error | Set `SHOPIFY_MCP_HTTP_TOKEN` to at least 32 random characters, or switch `SHOPIFY_MCP_TRANSPORT=stdio`. |
| HTTP client gets 401 although the token is set | Send the header exactly as `Authorization: Bearer <token>`, with no extra whitespace or quotes; make sure client config and `.env` use the same token. |
| Server connects but has no Shopify tools / config not found when launched by MCP client | MCP clients may use a different working directory. Set `SHOPIFY_MCP_ENV_FILE` to the absolute `.env` path in the client config, or pass credentials in the `env` block. |
| `SHOPIFY_MCP_ENV_FILE points to a file that does not exist` | Fix the path or unset it. Use an absolute path (or `~`). |

## API versions and maintenance

- The default and latest stable Admin API version at the time of writing is **`2026-10`**. All GraphQL documents in `queries.py` were validated against the live `2026-10` Admin schema (queries and fragments parse and validate; no mutation root was used).
- Shopify releases a stable quarterly version (`YYYY-01`, `-04`, `-07`, `-10`) and supports each for about a year. Set `SHOPIFY_API_VERSION` to move to a newer stable version.
- On upgrade, rerun `pytest` and `doctor`, then exercise `search_products`, `get_product`, `get_inventory`, and `list_locations` against a real store. Deprecated fields are avoided (for example, product images are read through `featuredMedia`/`media`, not the removed `images` field; variant barcodes/images are not queried).
- When you see deprecation notices from Shopify, update `queries.py` and the shapers in `service.py`, updating tests alongside.

## Project layout

```text
.
├── .env.example                 # configuration template (no secrets)
├── .gitignore                   # ignores .env and build/test artifacts
├── LICENSE                      # see below
├── CONTRIBUTING.md              # see below
├── pyproject.toml               # package metadata, dependencies, pytest config
├── README.md
├── src/shopify_catalog_mcp/
│   ├── __init__.py              # version
│   ├── __main__.py              # python -m shopify_catalog_mcp
│   ├── cli.py                   # serve, doctor, demo
│   ├── config.py                # env settings, validation, .env loading
│   ├── errors.py                # error hierarchy
│   ├── auth.py                  # static token + client-credentials provider
│   ├── queries.py               # the allowlisted read-only GraphQL documents
│   ├── client.py                # HTTP/GraphQL client, retries, error mapping
│   ├── service.py               # input validation and response shaping
│   ├── server.py                # MCP server, four tools, HTTP bearer middleware
│   ├── mock_shopify.py          # local synthetic Shopify token/GraphQL server
│   └── demo_data.py             # synthetic demo catalog
└── tests/
    ├── conftest.py
    ├── test_config.py
    ├── test_auth_client.py
    ├── test_service.py
    └── test_mcp_e2e.py
```

Each variant gets a compact `stock_status` derived from Shopify's fields:

| `stock_status` | Meaning |
| --- | --- |
| `in_stock` | Inventory is tracked, the variant is available for sale, and `inventory_quantity > 0`. |
| `backorder` | Inventory is tracked and the variant is available for sale, but `inventory_quantity <= 0` (for example, `inventory_policy` is `CONTINUE`). Shopify still offers it for purchase, though a restock date isn't guaranteed. |
| `out_of_stock` | Inventory is tracked and the variant is not available for sale (`available_for_sale: false`). |
| `not_tracked` | Shopify does not track inventory for this variant (`inventory_tracked: false`). Quantity is unknown (`inventory_quantity: null`); rely on `available_for_sale`. |

`available_for_sale`, `inventory_quantity`, `sellable_online_quantity`, `inventory_policy`, and per-location raw quantities are returned alongside the derived status so the assistant can explain the underlying data. `inventory_quantity` is Shopify's total sellable quantity for the variant across all locations; `inventory_levels` shows how it breaks down by location.

## Optional: Streamable HTTP transport

stdio is the default and recommended transport because it exposes no network port and keeps credentials on the local process. HTTP is available for clients that require a URL.

1. Generate a bearer token of at least 32 characters:

   ```bash
   python3 -c "import secrets; print(secrets.token_urlsafe(32))"
   ```

2. Set these in `.env` (or the environment):

   ```dotenv
   SHOPIFY_MCP_TRANSPORT=http
   SHOPIFY_MCP_HTTP_HOST=127.0.0.1
   SHOPIFY_MCP_HTTP_PORT=8765
   SHOPIFY_MCP_HTTP_TOKEN=your-generated-token
   ```

3. Start the server:

   ```bash
   .venv/bin/shopify-catalog-mcp serve
   ```

   The MCP endpoint is `http://127.0.0.1:8765/mcp`. Every request must send `Authorization: Bearer <token>`; missing or incorrect tokens get HTTP `401`. The server will refuse to start in HTTP mode without a token of at least 32 characters.

4. Point an HTTP-capable MCP client at the URL with that header. Client configuration keys vary; the essential parts are:

   ```json
   {
     "mcpServers": {
       "shopify-catalog": {
         "url": "http://127.0.0.1:8765/mcp",
         "headers": {
           "Authorization": "Bearer your-generated-token"
         }
       }
     }
   }
   ```

   If your client uses a different key for URL servers (for example `"type": "http"` or `"streamableHttp"`), follow its documentation and keep the URL and header authoritative.

**Do not expose this HTTP endpoint directly to the internet.** It speaks plain HTTP and has no TLS. For remote access, keep `SHOPIFY_MCP_HTTP_HOST=127.0.0.1` and put a TLS-terminating reverse proxy in front of it, or tunnel over SSH/VPN. Use a distinct random bearer token, keep it secret, and rotate it if exposed. With a non-loopback bind host, the server logs a warning for this reason.

## Security model

- **No mutation capability.** `ShopifyClient.query()` accepts only operation names in the `QUERIES` allowlist (11 documents: 7 lookups + 4 health checks), and every document in `queries.py` is a `query` or fragment. There is no mutation document, no generic GraphQL pass-through tool, and no order/customer code. Tests assert the allowlist contains only read-only operations.
- **Least-privilege Shopify access.** Request only `read_products` and `read_inventory`. Shopify enforces these server-side: even if someone extracted the token, it cannot write products, adjust inventory, or touch orders. Avoid adding write scopes.
- **MCP read-only annotations.** All four tools advertise `readOnlyHint: true`, `destructiveHint: false`, `idempotentHint: true`. MCP clients can use these for permission prompts.
- **Secrets stay out of output.** Credentials are loaded only from environment/`.env`. Settings fields holding secrets use `repr=False`; `doctor` and error messages never print tokens or client secrets; only variable names appear in hints. The test suite checks output/logs for leaks.
- **Bounded inputs and outputs.** Limits are capped (20 products, 100 variants per product, 10 variants per inventory page, 10 location levels per variant, 50 locations), query text is limited to 200 characters, and control characters are stripped or rejected. This keeps accidental query cost and response size predictable.
- **Network hygiene.** Shopify requests go to `https://<shop>.myshopify.com`, don't follow redirects, use explicit timeouts, and retry only idempotent reads on network errors, HTTP 429/5xx, and GraphQL `THROTTLED` with capped backoff. `SHOPIFY_API_BASE_URL` must be HTTPS; plain HTTP is allowed only for loopback addresses (used by the local demo and tests).
- **Local-only default.** stdio transport spawns no listener. HTTP requires a bearer token and defaults to `127.0.0.1`.
- **Offline demo.** `demo` discards all `SHOPIFY_*` variables before starting, uses a local mock server on a random loopback port, and never contacts Shopify. The mock only accepts two endpoints with fixed synthetic data.

What this server **cannot** do: create, update, delete, publish, or archive products; change prices, variants, or inventory; create or modify orders, draft orders, fulfillments, refunds, or customers; access themes, discounts, or analytics. If you later add a write-capable app or token, that is outside this server's scope and protections.

Secrets handling checklist for you:

- Keep `.env` permissioned (`chmod 600 .env`) and out of version control.
- Protect your MCP client config if you put the HTTP bearer token in it.
- If a secret leaks, rotate the client secret in the Dev Dashboard (and reinstall/reissue tokens as Shopify requires) or replace the legacy static token; review the app's granted scopes.

## Configuration reference

All settings are optional unless noted; valid values are enforced at startup.

| Variable | Default | Description |
| --- | --- | --- |
| `SHOPIFY_SHOP` | none (required for real use) | Store's `myshopify.com` subdomain, for example `my-store` or `my-store.myshopify.com`. |
| `SHOPIFY_CLIENT_ID` | none | Dev Dashboard app Client ID (client credentials mode). |
| `SHOPIFY_CLIENT_SECRET` | none | Dev Dashboard app Client secret (client credentials mode). |
| `SHOPIFY_ADMIN_ACCESS_TOKEN` | none | Static token from an existing legacy admin-created custom app. Takes precedence over client credentials if both are set. |
| `SHOPIFY_API_VERSION` | `2026-10` | Stable quarterly Admin API version (`YYYY-01`, `-04`, `-07`, or `-10`). |
| `SHOPIFY_API_BASE_URL` | `https://<shop>.myshopify.com` | Override API origin for testing/proxy. HTTPS only, except loopback HTTP; no path, query, fragment, or embedded credentials. |
| `SHOPIFY_MCP_TRANSPORT` | `stdio` | `stdio` or `http` (`streamable-http` / `streamable_http` are accepted aliases). |
| `SHOPIFY_MCP_HTTP_HOST` | `127.0.0.1` | Bind host for HTTP transport. |
| `SHOPIFY_MCP_HTTP_PORT` | `8765` | Bind port for HTTP transport (1–65535). |
| `SHOPIFY_MCP_HTTP_TOKEN` | none | Required when transport is `http`; must be at least 32 characters. Clients must send it as a Bearer token. |
| `SHOPIFY_TIMEOUT_SECONDS` | `20` | Per-request timeout for Shopify and token calls (1–120). |
| `SHOPIFY_MAX_RETRIES` | `3` | Retries after the first failed attempt (0–6), for network errors, HTTP 429/5xx, and GraphQL `THROTTLED`. |
| `SHOPIFY_RETRY_BACKOFF_SECONDS` | `0.5` | Base exponential backoff in seconds (0–10), capped at 8 seconds, with up to 25% jitter. `Retry-After` is honored when present. |
| `SHOPIFY_MCP_LOG_LEVEL` | `WARNING` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, or `CRITICAL` (logs go to stderr). |
| `SHOPIFY_MCP_ENV_FILE` | none | Absolute or `~` path to a specific env file. When set, only that file is loaded (and it must exist). |

Environment loading behavior: variables already set in the process environment win over `.env` values. Without `SHOPIFY_MCP_ENV_FILE`, the server checks `./.env` in the current working directory and then the project `.env`, if those files exist.

CLI commands:

```text
shopify-catalog-mcp [serve] [--transport stdio|http] [--host HOST] [--port PORT]
shopify-catalog-mcp doctor
shopify-catalog-mcp demo [--json]
```

`serve` is the default when no subcommand is given. Use `--transport`, `--host`, and `--port` to override the corresponding environment values for a single run.

## Testing

```bash
cd /data/freelancers/mcp_shopify
.venv/bin/python -m pytest
.venv/bin/shopify-catalog-mcp demo
.venv/bin/shopify-catalog-mcp demo --json
```

The suite (172 tests as checked in) is fully offline and covers:

- **Configuration** (`tests/test_config.py`): shop/domain normalization, URL and version validation, credential modes, secret redaction from `repr`, transport/token rules, numeric bounds, env-file precedence.
- **Auth and client** (`tests/test_auth_client.py`): client-credentials token exchange/form encoding/caching/expiry refresh; static tokens; token endpoint error hints; operation allowlist; request shape and headers; retries for 429/5xx/network/timeout/GraphQL `THROTTLED` with backoff and `Retry-After`; 401 refresh-once for client credentials; friendly 401/403/scope errors; malformed response handling; no token leaks; no mutation documents.
- **Catalog logic** (`tests/test_service.py`): stock-status rules, input validation, pagination, status and text search, product details, SKU/variant/product inventory lookups, location filtering, 10-level truncation and warnings, unknown SKU vs. missing product/variant, and all health-check outcomes.
- **End-to-end MCP** (`tests/test_mcp_e2e.py`): real server over stdio and Streamable HTTP, tool list and read-only annotations, lookup flows, pagination, tool errors, client-credentials mode, HTTP 401/bearer auth, `doctor` exit codes and scope failures, and `demo --json`.

The tests never contact a real Shopify store; they use `httpx.MockTransport` and the local mock server in `mock_shopify.py`. `doctor` is the check that validates your real store.

If you have access to a development store, we strongly recommend running:

```bash
.venv/bin/shopify-catalog-mcp doctor
```

and sharing the `"Result: READY"` output (with any sensitive data redacted) as proof the server works against a live store. This builds client confidence and confirms the `read_products`/`read_inventory` scopes are properly granted.

## Troubleshooting

Run `doctor` first; its messages include the likely fix.

| Symptom | Likely cause and fix |
| --- | --- |
| `SHOPIFY_SHOP is not set` / invalid shop error | Set `SHOPIFY_SHOP` to the `myshopify.com` subdomain only, for example `my-store` or `my-store.myshopify.com`. Not your custom domain, not a URL with a path. |
| `no Shopify API credentials found` or `client credentials are incomplete` | Fill `SHOPIFY_CLIENT_ID` **and** `SHOPIFY_CLIENT_SECRET`, or `SHOPIFY_ADMIN_ACCESS_TOKEN`. Make sure the MCP client can find `.env` (use `SHOPIFY_MCP_ENV_FILE`). |
| HTTP 401 `Invalid API key or access token` | Static token is wrong, revoked, or from another store; or the app was uninstalled/reinstalled and the token changed. Copy the current token again. Client-credentials tokens refresh automatically; if using client credentials, recheck Client ID/secret. |
| HTTP 403 or GraphQL `ACCESS_DENIED` / "Access denied for products field" | The installation doesn't have the scope. In the Dev Dashboard create a version with `read_products` and `read_inventory`, release it, then in the Shopify admin approve the **New access requested** banner (Review access → Update). For first install, scopes are approved during install. |
| `shop_not_permitted` from the token endpoint | The client credentials grant only works when the app and store are in the same Shopify organization. Verify both appear under the same org in the [Dev Dashboard](https://dev.shopify.com/dashboard/). Dev stores must be created from the Dev Dashboard's **Dev stores** page, not elsewhere. For a store in a different organization, client credentials cannot be used; this server does not implement the authorization code/OAuth flow needed for that case. An existing legacy admin-created custom app token can still be used as `SHOPIFY_ADMIN_ACCESS_TOKEN` if you have one. |
| `app_not_installed` from the token endpoint | Install the app on the store from the Dev Dashboard (**Install app**), then retry. |
| `application_cannot_be_found` from the token endpoint | `SHOPIFY_CLIENT_ID` is wrong or belongs to a different app. Copy the **Client ID** from the app's **Settings** in the Dev Dashboard (not the numeric app ID from the URL). |
| `doctor` says missing scope `read_inventory` or `read_products` | The new app version hasn't been approved on the store, or the app isn't installed. Release the version with both scopes and approve the access request in the Shopify admin (or reinstall if the app wasn't installed). |
| Legacy app stops working after ~180 days of no API activity | Shopify pauses admin-created custom apps after 180 days without API activity. Open the app in the Dev Dashboard and select **Reactivate API access**; the existing token works again. |
| `Shopify GraphQL error: ... THROTTLED` or rate-limit error after retries | Shopify rate limit stayed active through the configured retries. Wait a few seconds and retry; reduce request frequency. |
| `Shopify did not respond in time` / `Could not reach Shopify` | Network, DNS, firewall, or a slow store. Check connectivity to `https://<shop-shop>.myshopify.com`; raise `SHOPIFY_TIMEOUT_SECONDS` or `SHOPIFY_MAX_RETRIES` if needed. |
| `SHOPIFY_API_BASE_URL` error | Leave it unset for normal use. If you use a proxy, it must be a bare `https://` origin (HTTP is only allowed for loopback testing). |
| HTTP transport exits with a token error | Set `SHOPIFY_MCP_HTTP_TOKEN` to at least 32 random characters, or switch `SHOPIFY_MCP_TRANSPORT=stdio`. |
| HTTP client gets 401 although the token is set | Send the header exactly as `Authorization: Bearer <token>`, with no extra whitespace or quotes; make sure client config and `.env` use the same token. |
| Server connects but has no Shopify tools / config not found when launched by MCP client | MCP clients may use a different working directory. Set `SHOPIFY_MCP_ENV_FILE` to the absolute `.env` path in the client config, or pass credentials in the `env` block. |
| `SHOPIFY_MCP_ENV_FILE points to a file that does not exist` | Fix the path or unset it. Use an absolute path (or `~`). |

## API versions and maintenance

- The default and latest stable Admin API version at the time of writing is **`2026-10`**. All GraphQL documents in `queries.py` were validated against the live `2026-10` Admin schema (queries and fragments parse and validate; no mutation root was used).
- Shopify releases a stable quarterly version (`YYYY-01`, `-04`, `-07`, `-10`) and supports each for about a year. Set `SHOPIFY_API_VERSION` to move to a newer stable version.
- On upgrade, rerun `pytest` and `doctor`, then exercise `search_products`, `get_product`, `get_inventory`, and `list_locations` against a real store. Deprecated fields are avoided (for example, product images are read through `featuredMedia`/`media`, not the removed `images` field; variant barcodes/images are not queried).
- When you see deprecation notices from Shopify, update `queries.py` and the shapers in `service.py`, updating tests alongside.

## Project layout

```text
.
├── .env.example                 # configuration template (no secrets)
├── .gitignore                   # ignores .env and build/test artifacts
├── pyproject.toml               # package metadata, dependencies, pytest config
├── README.md
├── src/shopify_catalog_mcp/
│   ├── __init__.py              # version
│   ├── __main__.py              # python -m shopify_catalog_mcp
│   ├── cli.py                   # serve, doctor, demo
│   ├── config.py                # env settings, validation, .env loading
│   ├── errors.py                # error hierarchy
│   ├── auth.py                  # static token + client-credentials provider
│   ├── queries.py               # the allowlisted read-only GraphQL documents
│   ├── client.py                # HTTP/GraphQL client, retries, error mapping
│   ├── service.py               # input validation and response shaping
│   ├── server.py                # MCP server, four tools, HTTP bearer middleware
│   ├── mock_shopify.py          # local synthetic Shopify token/GraphQL server
│   └── demo_data.py             # synthetic demo catalog
└── tests/
    ├── conftest.py
    ├── test_config.py
    ├── test_auth_client.py
    ├── test_service.py
    └── test_mcp_e2e.py
```
