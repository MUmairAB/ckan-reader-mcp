"""Raw protocol requests, as each generation of client sends them.

Tests that speak HTTP or stdio directly, without the SDK's client, use these
to check what a server does with a request before any client library has
interpreted the answer.
"""

from typing import Any

CURRENT_REVISION = "2026-07-28"
HANDSHAKE_REVISION = "2025-11-25"
CLIENT_NAME = "raw-request-test"

# Clients written for revisions up to 2025-11-25 open with this exchange.
INITIALIZE_REQUEST: dict[str, Any] = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": HANDSHAKE_REVISION,
        "capabilities": {},
        "clientInfo": {"name": CLIENT_NAME, "version": "0"},
    },
}
# Current clients send no handshake; every request names its revision.
DISCOVER_REQUEST: dict[str, Any] = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "server/discover",
    "params": {
        "_meta": {
            "io.modelcontextprotocol/protocolVersion": CURRENT_REVISION,
            "io.modelcontextprotocol/clientInfo": {"name": CLIENT_NAME, "version": "0"},
            "io.modelcontextprotocol/clientCapabilities": {},
        }
    },
}
# A current client's request for a stream of notices, which stays open until one side ends it.
LISTEN_REQUEST: tuple[dict[str, str], dict[str, Any]] = (
    {"MCP-Protocol-Version": CURRENT_REVISION, "Mcp-Method": "subscriptions/listen"},
    DISCOVER_REQUEST
    | {
        "method": "subscriptions/listen",
        "params": DISCOVER_REQUEST["params"] | {"notifications": {"toolsListChanged": True}},
    },
)
ACCEPT_HEADERS = {"Accept": "application/json, text/event-stream"}
# The opening HTTP request of each generation: extra headers and body.
OPENING_REQUESTS: dict[str, tuple[dict[str, str], dict[str, Any]]] = {
    "current": (
        {"MCP-Protocol-Version": CURRENT_REVISION, "Mcp-Method": "server/discover"},
        DISCOVER_REQUEST,
    ),
    "handshake": ({}, INITIALIZE_REQUEST),
}


def server_name_in(answer: dict[str, Any]) -> str:
    """Read the server's name from the answer to either opening request."""
    result = answer["result"]
    if "serverInfo" in result:
        return result["serverInfo"]["name"]
    return result["_meta"]["io.modelcontextprotocol/serverInfo"]["name"]
