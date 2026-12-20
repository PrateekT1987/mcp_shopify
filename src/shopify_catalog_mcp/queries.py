"""Read-only Shopify Admin GraphQL documents (API version 2026-10).

This module is the *entire* set of GraphQL operations the server can send.
There are no mutations here, and ``ShopifyClient.query`` only accepts the
operation names in ``QUERIES``, so no tool argument can reach a write API.
"""

from __future__ import annotations

INVENTORY_LEVEL_FIELDS = """
fragment InventoryLevelFields on InventoryLevel {
  location { id name }
  quantities(names: ["available", "committed", "on_hand", "incoming"]) {
    name
    quantity
  }
}
"""

VARIANT_SUMMARY_FIELDS = """
fragment VariantSummaryFields on ProductVariant {
  id
  title
  sku
  price
  compareAtPrice
  availableForSale
  inventoryQuantity
  sellableOnlineQuantity
  inventoryPolicy
  selectedOptions { name value }
  inventoryItem { id tracked }
}
"""

INVENTORY_VARIANT_FIELDS = """
fragment InventoryVariantFields on ProductVariant {
  id
  title
  sku
  price
  compareAtPrice
  availableForSale
  inventoryQuantity
  sellableOnlineQuantity
  inventoryPolicy
  selectedOptions { name value }
  inventoryItem {
    id
    tracked
    locationsCount { count }
    inventoryLevels(first: 10) {
      nodes { ...InventoryLevelFields }
      pageInfo { hasNextPage }
    }
  }
}
"""

PRODUCT_DETAIL_FIELDS = """
fragment ProductDetailFields on Product {
  id
  title
  handle
  status
  vendor
  productType
  tags
  description
  onlineStoreUrl
  createdAt
  updatedAt
  publishedAt
  totalInventory
  tracksInventory
  variantsCount { count }
  featuredMedia {
    ... on MediaImage { image { url altText width height } }
  }
  media(first: 6) {
    nodes {
      ... on MediaImage { image { url altText width height } }
    }
  }
  options { name optionValues { name } }
  variants(first: 100) {
    nodes { ...VariantSummaryFields }
    pageInfo { hasNextPage }
  }
}
"""

SEARCH_PRODUCTS = (
    VARIANT_SUMMARY_FIELDS
    + """
query SearchProducts(
  $first: Int!
  $after: String
  $query: String
  $sortKey: ProductSortKeys
) {
  shop { currencyCode }
  products(first: $first, after: $after, query: $query, sortKey: $sortKey) {
    nodes {
      id
      title
      handle
      status
      vendor
      productType
      tags
      description(truncateAt: 280)
      onlineStoreUrl
      totalInventory
      tracksInventory
      variantsCount { count }
      featuredMedia {
        ... on MediaImage { image { url altText width height } }
      }
      variants(first: 10) {
        nodes { ...VariantSummaryFields }
        pageInfo { hasNextPage }
      }
    }
    pageInfo { hasNextPage endCursor }
  }
}
"""
)

GET_PRODUCT = (
    VARIANT_SUMMARY_FIELDS
    + PRODUCT_DETAIL_FIELDS
    + """
query GetProduct($id: ID!) {
  shop { currencyCode }
  product(id: $id) { ...ProductDetailFields }
}
"""
)

GET_PRODUCT_BY_HANDLE = (
    VARIANT_SUMMARY_FIELDS
    + PRODUCT_DETAIL_FIELDS
    + """
query GetProductByHandle($handle: String!) {
  shop { currencyCode }
  productByIdentifier(identifier: { handle: $handle }) { ...ProductDetailFields }
}
"""
)

FIND_INVENTORY_BY_SKU = (
    INVENTORY_LEVEL_FIELDS
    + INVENTORY_VARIANT_FIELDS
    + """
query FindInventoryBySku($first: Int!, $after: String, $query: String!) {
  shop { currencyCode }
  productVariants(first: $first, after: $after, query: $query) {
    nodes {
      ...InventoryVariantFields
      product { id title handle status }
    }
    pageInfo { hasNextPage endCursor }
  }
}
"""
)

GET_VARIANT_INVENTORY = (
    INVENTORY_LEVEL_FIELDS
    + INVENTORY_VARIANT_FIELDS
    + """
query GetVariantInventory($id: ID!) {
  shop { currencyCode }
  productVariant(id: $id) {
    ...InventoryVariantFields
    product { id title handle status }
  }
}
"""
)

GET_PRODUCT_INVENTORY = (
    INVENTORY_LEVEL_FIELDS
    + INVENTORY_VARIANT_FIELDS
    + """
query GetProductInventory($id: ID!, $first: Int!, $after: String) {
  shop { currencyCode }
  product(id: $id) {
    id
    title
    handle
    status
    totalInventory
    tracksInventory
    variantsCount { count }
    variants(first: $first, after: $after) {
      nodes { ...InventoryVariantFields }
      pageInfo { hasNextPage endCursor }
    }
  }
}
"""
)

LIST_LOCATIONS = """
query ListLocations($first: Int!, $after: String) {
  locations(first: $first, after: $after) {
    nodes {
      id
      name
      isActive
      fulfillsOnlineOrders
      hasActiveInventory
      shipsInventory
      isFulfillmentService
      address { address1 address2 city province provinceCode country countryCode zip }
    }
    pageInfo { hasNextPage endCursor }
  }
}
"""

CHECK_SHOP = """
query CheckShop {
  shop { name myshopifyDomain currencyCode }
}
"""

CHECK_SCOPES = """
query CheckScopes {
  currentAppInstallation { accessScopes { handle description } }
}
"""

CHECK_PRODUCTS = """
query CheckProducts {
  products(first: 1) { nodes { id } pageInfo { hasNextPage } }
}
"""

CHECK_LOCATIONS = """
query CheckLocations {
  locations(first: 1) { nodes { id } pageInfo { hasNextPage } }
}
"""

# The complete allowlist of operations this server may execute.
QUERIES: dict[str, str] = {
    "SearchProducts": SEARCH_PRODUCTS,
    "GetProduct": GET_PRODUCT,
    "GetProductByHandle": GET_PRODUCT_BY_HANDLE,
    "FindInventoryBySku": FIND_INVENTORY_BY_SKU,
    "GetVariantInventory": GET_VARIANT_INVENTORY,
    "GetProductInventory": GET_PRODUCT_INVENTORY,
    "ListLocations": LIST_LOCATIONS,
    "CheckShop": CHECK_SHOP,
    "CheckScopes": CHECK_SCOPES,
    "CheckProducts": CHECK_PRODUCTS,
    "CheckLocations": CHECK_LOCATIONS,
}
