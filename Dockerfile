FROM python:3.13-slim

# Install system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

# Create app user
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
WORKDIR /app

# Install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy project source
COPY . .

# Expose the default HTTP port (optional — stdio is default)
EXPOSE 8765

# Default: run in stdio mode (no network port needed)
# To use HTTP transport, set SHOPIFY_MCP_TRANSPORT=http and provide SHOPIFY_MCP_HTTP_TOKEN
CMD ["shopify-catalog-mcp", "serve"]