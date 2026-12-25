"""Build the MCP server and the application its HTTP transport serves."""

from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, InputRequiredResult
from starlette.applications import Starlette

from ckan_reader_mcp import __version__
from ckan_reader_mcp.portals import Clients
from ckan_reader_mcp.tools import add_tools, unknown_tool, usable_arguments

SERVER_NAME = "ckan-reader-mcp"
SERVER_TITLE = "CKAN Reader"
HTTP_PATH = "/mcp"
# The HTTP transport has no authentication, so it is offered on loopback only.
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")
# Values of the Host header a request may carry. `:*` stands for any port; the
# bare forms are what a client sends when the server runs on port 80.
ALLOWED_HOSTS = ("127.0.0.1", "127.0.0.1:*", "localhost", "localhost:*", "[::1]", "[::1]:*")
# A browser page may call the server only if it was itself served from this
# machine. Requests without an Origin header come from clients that are not
# browsers and are accepted.
ALLOWED_ORIGINS = tuple(f"http://{host}" for host in ALLOWED_HOSTS)


class NonLoopbackHostError(ValueError):
    """The HTTP transport was asked to bind somewhere other than loopback."""


class _ReaderServer(MCPServer):
    """A server that looks at a call before the SDK does."""

    async def call_tool(
        self, name: str, arguments: dict[str, Any], context: Context[Any, Any] | None = None
    ) -> CallToolResult | InputRequiredResult:
        """Call a tool with its arguments as `usable_arguments` leaves them."""
        schemas = {tool.name: tool.input_schema for tool in await self.list_tools()}
        if name not in schemas:
            raise unknown_tool(name, schemas)
        try:
            arguments = usable_arguments(schemas[name], arguments)
        except ToolError as error:
            # The way the SDK begins what a tool says about a failed call.
            raise ToolError(f"Error executing tool {name}: {error}") from None
        return await super().call_tool(name, arguments, context)


def build_server(clients: Clients) -> MCPServer:
    """Create the server over its portals, the first of which is the default.

    Logging is left to the caller (`log_level=None`), so the command-line entry
    point decides where log lines go and standard output stays free for the
    stdio transport.
    """
    server = _ReaderServer(SERVER_NAME, title=SERVER_TITLE, version=__version__, log_level=None)
    add_tools(server, clients)
    return server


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
            allowed_hosts=list(ALLOWED_HOSTS),
            allowed_origins=list(ALLOWED_ORIGINS),
        ),
    }


def build_http_app(server: MCPServer, host: str) -> Starlette:
    """Return the application that serves `server` over HTTP when bound to `host`."""
    app = server.streamable_http_app(host=host, **http_transport_options(host))
    # The Host header is checked when a request reaches the endpoint. A
    # redirect from `/mcp/` to `/mcp` would be built from that header before
    # the check, so the router does not offer one.
    app.router.redirect_slashes = False
    return app
