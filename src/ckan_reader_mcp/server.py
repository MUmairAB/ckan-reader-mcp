"""Build the MCP server and the settings its HTTP transport runs with."""

from typing import Any

from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

from ckan_reader_mcp import __version__

SERVER_NAME = "ckan-reader-mcp"
SERVER_TITLE = "CKAN Reader"
HTTP_PATH = "/mcp"
# The HTTP transport has no authentication, so it is offered on loopback only.
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")


class NonLoopbackHostError(ValueError):
    """The HTTP transport was asked to bind somewhere other than loopback."""


def build_server() -> MCPServer:
    """Create the server.

    Logging is left to the caller (`log_level=None`), so the command-line entry
    point decides where log lines go and standard output stays free for the
    stdio transport.
    """
    return MCPServer(SERVER_NAME, title=SERVER_TITLE, version=__version__, log_level=None)


def http_transport_options(host: str) -> dict[str, Any]:
    """Return the options the HTTP transport must run with on `host`.

    The Host and Origin allowlists are stated here, not left to the SDK's
    defaults, because those defaults apply only to hosts the SDK recognises
    and silently accept every Host and Origin otherwise.
    """
    if host not in LOOPBACK_HOSTS:
        raise NonLoopbackHostError(
            f"The HTTP transport binds to loopback only ({', '.join(LOOPBACK_HOSTS)}) "
            "because this server has no authentication."
        )
    return {
        "streamable_http_path": HTTP_PATH,
        "json_response": True,
        "stateless_http": True,
        "transport_security": TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=["127.0.0.1:*", "localhost:*", "[::1]:*"],
            allowed_origins=["http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*"],
        ),
    }
