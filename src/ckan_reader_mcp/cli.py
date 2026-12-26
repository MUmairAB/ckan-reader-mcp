"""Command-line entry point: choose the portals and a transport, and run the server."""

import argparse
import logging
import signal
import socket
import sys
from collections.abc import Generator, Sequence
from contextlib import AbstractAsyncContextManager, contextmanager, nullcontext
from pathlib import Path

import anyio
import uvicorn
from starlette.applications import Starlette

from ckan_reader_mcp import __version__
from ckan_reader_mcp.config import (
    BUILT_IN_PORTALS,
    DEFAULT_PORTAL,
    PortalConfigurationError,
    PortalSettings,
    portal_from_text,
    with_added,
)
from ckan_reader_mcp.portals import Clients, live_clients, snapshot_clients
from ckan_reader_mcp.server import (
    HTTP_PATH,
    LOOPBACK_HOSTS,
    NonLoopbackHostError,
    build_http_app,
    build_server,
    http_transport_options,
)
from ckan_reader_mcp.upstream.snapshot import SnapshotError

DEFAULT_HTTP_HOST = "127.0.0.1"
DEFAULT_HTTP_PORT = 8000
HIGHEST_PORT = 65535
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
EXIT_USAGE = 2
# What a shell reports for a command stopped with Ctrl-C.
EXIT_INTERRUPTED = 130


def parse_port(text: str) -> int:
    """Read a TCP port number; 0 asks the system for any free port."""
    try:
        port = int(text)
    except ValueError:
        port = -1
    if not 0 <= port <= HIGHEST_PORT:
        raise argparse.ArgumentTypeError(f"must be a number from 0 to {HIGHEST_PORT}, got {text!r}")
    return port


def parse_host(text: str) -> str:
    """Read the address to bind to, which must be one of this machine only."""
    try:
        http_transport_options(text)
    except NonLoopbackHostError as error:
        raise argparse.ArgumentTypeError(str(error)) from None
    return text


def parse_portal(text: str) -> PortalSettings:
    """Read a portal to add, written as NAME=ADDRESS."""
    try:
        return portal_from_text(text)
    except PortalConfigurationError as error:
        raise argparse.ArgumentTypeError(str(error)) from None


def build_parser() -> argparse.ArgumentParser:
    """Describe the command line."""
    parser = argparse.ArgumentParser(
        prog="ckan-reader-mcp",
        description="Read-only MCP server for CKAN open-data portals.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    source = parser.add_mutually_exclusive_group()
    source.add_argument(
        "--portal",
        action="append",
        default=[],
        type=parse_portal,
        metavar="NAME=ADDRESS",
        help="add a CKAN portal by the HTTPS address of its site; can be given more than once. "
        f"Built in: {', '.join(portal.key for portal in BUILT_IN_PORTALS)} "
        f"(default: {DEFAULT_PORTAL})",
    )
    source.add_argument(
        "--snapshot",
        type=Path,
        metavar="DIRECTORY",
        help="serve a recorded copy of a portal from this directory and contact none",
    )
    parser.add_argument(
        "--transport",
        choices=("stdio", "http"),
        default="stdio",
        help="stdio (default) for a client that starts the server; http to serve on loopback",
    )
    parser.add_argument(
        "--host",
        type=parse_host,
        help=f"HTTP bind address: {', '.join(LOOPBACK_HOSTS)} (default: {DEFAULT_HTTP_HOST})",
    )
    parser.add_argument(
        "--port",
        type=parse_port,
        help=f"HTTP port; 0 picks a free one (default: {DEFAULT_HTTP_PORT})",
    )
    parser.add_argument(
        "--log-level",
        choices=LOG_LEVELS,
        default="WARNING",
        help="log verbosity on standard error (default: %(default)s). "
        "DEBUG and INFO are for troubleshooting and may include request text",
    )
    return parser


def configure_logging(level: str) -> None:
    """Send log lines to standard error; standard output belongs to the stdio transport."""
    logging.basicConfig(
        level=level, stream=sys.stderr, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )


def http_address(host: str, port: int) -> str:
    """Return the address a client connects to."""
    authority = f"[{host}]" if ":" in host else host
    return f"http://{authority}:{port}{HTTP_PATH}"


class _AnnouncedServer(uvicorn.Server):
    """A web server that says where it is once it is up.

    By then it takes connections, and Ctrl-C reaches it. An interrupt that
    came before uvicorn handles signals would end the process with a traceback.
    """

    def __init__(self, config: uvicorn.Config, address: str) -> None:
        super().__init__(config)
        self._address = address

    async def startup(self, sockets: list[socket.socket] | None = None) -> None:
        await super().startup(sockets)
        print(f"ckan-reader-mcp: serving on {self._address}", file=sys.stderr, flush=True)


async def serve_http(app: Starlette, host: str, port: int) -> None:
    """Serve `app` until the process stops, announcing the address once it takes connections."""
    # Without `log_config=None` uvicorn installs its own log handlers, one of
    # which writes to standard output.
    config = uvicorn.Config(app, host=host, port=port, log_config=None)
    listener = config.bind_socket()
    address = http_address(host, listener.getsockname()[1])
    await _AnnouncedServer(config, address).serve(sockets=[listener])


async def serve(
    opening: AbstractAsyncContextManager[Clients], transport: str, host: str, port: int
) -> None:
    """Open the portals, serve them over a transport, and close them at the end."""
    async with opening as clients:
        server = build_server(clients)
        if transport == "stdio":
            await server.run_stdio_async()
        else:
            await serve_http(build_http_app(server, host), host, port)


@contextmanager
def ended_by_interrupt() -> Generator[None]:
    """Let Ctrl-C end the process at once instead of raising `KeyboardInterrupt`.

    The SDK reads standard input in a thread that cannot be interrupted. After
    an exception the process would wait for the client to close the input. An
    interrupt that the process was started to ignore stays ignored.
    """
    if signal.getsignal(signal.SIGINT) is not signal.default_int_handler:
        yield
        return
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, signal.default_int_handler)


def main(argv: Sequence[str] | None = None) -> int:
    """Run the server until the client disconnects or the process is stopped."""
    parser = build_parser()
    arguments = parser.parse_args(argv)
    if arguments.transport == "stdio" and (arguments.host, arguments.port) != (None, None):
        parser.error("--host and --port apply only with --transport http")
    host = DEFAULT_HTTP_HOST if arguments.host is None else arguments.host
    port = DEFAULT_HTTP_PORT if arguments.port is None else arguments.port
    try:
        opening = (
            nullcontext(snapshot_clients(arguments.snapshot))
            if arguments.snapshot is not None
            else live_clients(with_added(arguments.portal))
        )
    except (PortalConfigurationError, SnapshotError) as error:
        parser.error(str(error))
    configure_logging(arguments.log_level)
    try:
        # Over HTTP, uvicorn ends its open requests first and then raises the interrupt.
        with ended_by_interrupt() if arguments.transport == "stdio" else nullcontext():
            anyio.run(serve, opening, arguments.transport, host, port)
    except KeyboardInterrupt:
        return EXIT_INTERRUPTED
    return 0
