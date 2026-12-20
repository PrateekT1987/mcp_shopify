"""Exception hierarchy for the Shopify catalog MCP server."""


class ShopifyMCPError(Exception):
    """Base class for every anticipated error surfaced to the MCP client."""


class ConfigError(ShopifyMCPError):
    """The server or Shopify credentials are not configured correctly."""


class InputError(ShopifyMCPError):
    """A tool argument is missing or invalid."""


class NotFoundError(ShopifyMCPError):
    """A requested product or variant does not exist in the store."""


class ShopifyAuthError(ShopifyMCPError):
    """Shopify rejected the credentials, scopes, or token request."""


class ShopifyAPIError(ShopifyMCPError):
    """Shopify returned an error or could not be reached."""


class ShopifyRateLimitError(ShopifyAPIError):
    """Shopify's rate limit was still active after all retries."""
