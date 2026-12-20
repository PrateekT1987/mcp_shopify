# Contributing to Shopify Catalog MCP

Thank you for considering contributing! This project is a read-only Model Context Protocol (MCP) server for Shopify product catalog and inventory lookups. Contributions are welcome, but please note the following guidelines to keep the project focused and secure.

## Development workflow

1. **Fork and clone** the repository.
2. **Create a virtual environment** and install dependencies:

   ```bash
   python3 -m venv .venv
   . .venv/bin/activate
   uv pip install --upgrade pip
   uv pip install -e ".[dev]"
   ```

3. **Run the existing tests** to make sure everything passes:

   ```bash
   .venv/bin/python -m pytest -q
   ```

4. **Make your changes** in a new branch. Keep the following in mind:

   - **Read-only is mandatory.** No new mutation tools, documents, or code paths are allowed.
   - **All new tools must be annotated** `readOnlyHint: true`, `destructiveHint: false`.
   - **All GraphQL documents must be in the `QUERIES` allowlist** in `queries.py`; nonew generic pass-through tools.
   - **Secret fields must use `repr=False`** in the `Settings` class; never print credentials in output/logs.
   - **Test your changes** with the offline demo: `.venv/bin/shopify-catalog-mcp demo`.
   - **Run `doctor`** after any config change: `.venv/bin/shopify-catalog-mcp doctor`.

5. **Commit** with a clear description. Add or update tests as needed.
6. **Push** and open a pull request against the `main` branch.

## Adding new tools, resources, or prompts

- **Tools:** Add the GraphQL document to `queries.py`, the shaper in `service.py`, and the `@mcp.tool` decorator in `server.py`. Annotate with the read-only hints. Register the operation name in `QUERIES`.
- **Resources:** Use the `@mcp.resource("resource://...")` decorator in `server.py`. Register the URI with a meaningful name, title, description, and MIME type.
- **Prompts:** Use the `@mcp.prompt()` decorator in `server.py`. Define arguments with `Annotated[... , Field(...)]` and return a list of user messages.

## Authentication modes

- **Option A (client credentials):** Dev Dashboard app + `read_products` + `read_inventory` scopes. The app and store must be in the same Shopify organization.
- **Option B (static token):** Legacy admin-created custom app token (`shpat_...`). New admin-created custom apps can no longer be created.

If you need OAuth authorization-code flow for stores in different organizations, this is outside the current scope. Open an issue to discuss.

## Licensing changes

This project is licensed under the MIT License. All new contributions must be compatible with this license. Do not add files with incompatible licenses.

## Questions or issues

- Open a GitHub issue for bugs or feature requests.
- Do **not** share `.env` contents, API tokens, or credentials in issues or pull requests.