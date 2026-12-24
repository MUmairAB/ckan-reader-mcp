"""Connect the SDK's client to a server in each way a real client can."""

from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager

from mcp import Client, StdioServerParameters
from mcp.server import MCPServer

from ckan_reader_mcp.server import HTTP_PATH, build_http_app
from tests.support.loopback import serve_on_loopback
from tests.support.offline import REPOSITORY_ROOT, child_command
from tests.support.raw_requests import CURRENT_REVISION, HANDSHAKE_REVISION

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


@asynccontextmanager
async def connect(
    connection: str,
    build_server: Callable[[], MCPServer],
    stdio_module: str,
    *stdio_arguments: str,
) -> AsyncGenerator[Client]:
    """Yield a connected client.

    `build_server` supplies the server for in-process and HTTP connections;
    `stdio_module` is the module that, run as a script, serves the same server
    over stdio with these arguments. It is started under the offline guard.
    """
    mode = "legacy" if connection.endswith("handshake") else "auto"
    transport = connection.split()[0]
    if transport == "in-process":
        async with Client(build_server(), mode=mode) as client:
            yield client
    elif transport == "stdio":
        command, *arguments = child_command(stdio_module, *stdio_arguments)
        parameters = StdioServerParameters(
            command=command, args=arguments, cwd=str(REPOSITORY_ROOT)
        )
        async with Client(parameters, mode=mode) as client:
            yield client
    elif transport == "http":
        async with (
            serve_on_loopback(build_http_app(build_server(), "127.0.0.1")) as base_address,
            Client(f"{base_address}{HTTP_PATH}", mode=mode) as client,
        ):
            yield client
    else:
        raise ValueError(f"unknown connection: {connection}")
