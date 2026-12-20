"""Connect the SDK's client to a server in each way a real client can."""

import sys
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from pathlib import Path

from mcp import Client, StdioServerParameters
from mcp.server import MCPServer

from ckan_reader_mcp.server import HTTP_PATH, http_transport_options
from tests.support.loopback import serve_on_loopback

CURRENT_REVISION = "2026-07-28"
HANDSHAKE_REVISION = "2025-11-25"
# Each way of connecting, with the protocol revision the client ends up using.
# "handshake" forces the `initialize` exchange that clients written for
# revisions up to 2025-11-25 still send.
CONNECTIONS = {
    "in-process": CURRENT_REVISION,
    "in-process handshake": HANDSHAKE_REVISION,
    "stdio": CURRENT_REVISION,
    "stdio handshake": HANDSHAKE_REVISION,
    "http": CURRENT_REVISION,
    "http handshake": HANDSHAKE_REVISION,
}
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


@asynccontextmanager
async def connect(
    connection: str,
    build_server: Callable[[], MCPServer],
    stdio_arguments: list[str],
) -> AsyncGenerator[Client]:
    """Yield a connected client.

    `build_server` supplies the server for in-process and HTTP connections;
    `stdio_arguments` are the interpreter arguments that start the same server
    as a subprocess.
    """
    mode = "legacy" if connection.endswith("handshake") else "auto"
    transport = connection.split()[0]
    if transport == "in-process":
        async with Client(build_server(), mode=mode) as client:
            yield client
    elif transport == "stdio":
        parameters = StdioServerParameters(
            command=sys.executable, args=stdio_arguments, cwd=str(REPOSITORY_ROOT)
        )
        async with Client(parameters, mode=mode) as client:
            yield client
    elif transport == "http":
        app = build_server().streamable_http_app(
            host="127.0.0.1", **http_transport_options("127.0.0.1")
        )
        async with (
            serve_on_loopback(app) as base_address,
            Client(f"{base_address}{HTTP_PATH}", mode=mode) as client,
        ):
            yield client
    else:
        raise ValueError(f"unknown connection: {connection}")
