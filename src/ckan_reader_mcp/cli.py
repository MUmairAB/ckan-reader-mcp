"""Command-line entry point: choose a transport and run the server."""

import argparse
import logging
import sys
from collections.abc import Sequence

import uvicorn
from starlette.applications import Starlette

from ckan_reader_mcp import __version__
from ckan_reader_mcp.server import (
    HTTP_PATH,
    LOOPBACK_HOSTS,
    NonLoopbackHostError,
    build_http_app,
    build_server,
)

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


def build_parser() -> argparse.ArgumentParser:
    """Describe the command line."""
    parser = argparse.ArgumentParser(
        prog="ckan-reader-mcp",
        description="Read-only MCP server for CKAN open-data portals.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--transport",
        choices=("stdio", "http"),
        default="stdio",
        help="stdio (default) for a client that starts the server; http to serve on loopback",
    )
    parser.add_argument(
        "--host",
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


def serve_http(app: Starlette, host: str, port: int) -> None:
    """Serve `app` until the process stops, announcing the address once it takes connections."""
    # Without `log_config=None` uvicorn installs its own log handlers, one of
    # which writes to standard output.
    config = uvicorn.Config(app, host=host, port=port, log_config=None)
    listener = config.bind_socket()
    # A bound socket refuses connections until it listens, and uvicorn would
    # start listening only after the announcement. Listening first lets a
    # client connect as soon as it reads the address; the system holds the
    # connection until the server accepts it.
    listener.listen(config.backlog)
    address = http_address(host, listener.getsockname()[1])
    print(f"ckan-reader-mcp: serving on {address}", file=sys.stderr, flush=True)
    uvicorn.Server(config).run(sockets=[listener])


def main(argv: Sequence[str] | None = None) -> int:
    """Run the server until the client disconnects or the process is stopped."""
    parser = build_parser()
    arguments = parser.parse_args(argv)
    configure_logging(arguments.log_level)
    server = build_server()
    try:
        if arguments.transport == "stdio":
            if arguments.host is not None or arguments.port is not None:
                parser.error("--host and --port apply only with --transport http")
            server.run("stdio")
            return 0
        host = DEFAULT_HTTP_HOST if arguments.host is None else arguments.host
        port = DEFAULT_HTTP_PORT if arguments.port is None else arguments.port
        try:
            app = build_http_app(server, host)
        except NonLoopbackHostError as error:
            print(f"ckan-reader-mcp: {error}", file=sys.stderr)
            return EXIT_USAGE
        serve_http(app, host, port)
    except KeyboardInterrupt:
        return EXIT_INTERRUPTED
    return 0
