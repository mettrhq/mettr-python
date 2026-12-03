"""What every mettr SDK shares: the app's resources/sdk-contract.json, copied
to this repository's sdk-contract.json (tests/test_contract.py holds the two
together)."""

from __future__ import annotations

import re

DEFAULT_ENDPOINT = "https://mettr.app"

PATHS = {
    "events": "/api/v1/events",
    "import": "/api/v1/import",
    "subscriptions": "/api/v1/subscriptions",
    "annotations": "/api/v1/annotations",
    "script": "/script.js",
}

BATCH = 100
IMPORT_BATCH = 1000
SUBSCRIPTIONS_BATCH = 100
MAX_PROPS = 30
MAX_PROP_LENGTH = 500

SUBSCRIPTION_STATUSES = ("active", "trialing", "past_due", "paused", "canceled")
SUBSCRIPTION_INTERVALS = ("day", "week", "month", "year")

PROXY_PATH = "_live"
PROXY_MAX_BYTES = 65536
PROXY_MAX_EVENTS = 20
PROXY_TYPES = ("pageview", "event", "engagement", "vital", "presence")
PROXY_FIELDS = ("type", "name", "url", "referrer", "props", "automated")
SCRIPT_CACHE_SECONDS = 3600
SCRIPT_RETRY_SECONDS = 60

TIMEOUT_SECONDS = 3
RESPONSE_TIME_SAMPLE = 0.05

# Calls to the app's own MCP server (mettr.mcp): the event of each JSON-RPC
# method recorded, the props sent, how a call may end, how much of an
# error's message is kept when asked, and where a request since MCP
# 2026-07-28 names its client and protocol.
MCP_METHODS = {
    "initialize": "mcp.connect",
    "server/discover": "mcp.connect",
    "tools/call": "mcp.tool",
    "resources/read": "mcp.resource",
    "prompts/get": "mcp.prompt",
}
MCP_PROPS = (
    "tool", "resource", "prompt", "client", "client_version", "protocol",
    "outcome", "status", "duration_ms", "error_code", "error", "session",
)  # fmt: skip
MCP_OUTCOMES = ("ok", "tool_error", "error", "sign_in", "forbidden", "throttled", "failed")
MCP_ERROR_LENGTH = 200
MCP_META_CLIENT_INFO = "io.modelcontextprotocol/clientInfo"
MCP_META_PROTOCOL_VERSION = "io.modelcontextprotocol/protocolVersion"
MCP_SESSION_HEADER = "Mcp-Session-Id"

CRAWLER_PATTERN = re.compile(
    "bot|crawl|spider|slurp|facebookexternalhit|facebookcatalog|embedly|iframely|whatsapp|perplexity|chatgpt"
    "|claude|anthropic|cohere|diffbot|bytespider|meta-external|uptime|pingdom|statuscake|site24x7|checkly"
    "|screaming frog",
    re.IGNORECASE,
)

# Cloudflare's addresses, from cloudflare.com/ips (October 2026).
CLOUDFLARE = (
    "173.245.48.0/20", "103.21.244.0/22", "103.22.200.0/22", "103.31.4.0/22", "141.101.64.0/18",
    "108.162.192.0/18", "190.93.240.0/20", "188.114.96.0/20", "197.234.240.0/22", "198.41.128.0/17",
    "162.158.0.0/15", "104.16.0.0/13", "104.24.0.0/14", "172.64.0.0/13", "131.0.72.0/22",
    "2400:cb00::/32", "2606:4700::/32", "2803:f800::/32", "2405:b500::/32", "2405:8100::/32",
    "2a06:98c0::/29", "2c0f:f248::/32",
)  # fmt: skip
