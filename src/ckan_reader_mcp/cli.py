"""Command-line entry point: choose a transport and run the server."""

import argparse
import logging
import sys
from collections.abc import Sequence

from ckan_reader_mcp import __version__
from ckan_reader_mcp.server import (
    LOOPBACK_HOSTS,
    NonLoopbackHostError,
    build_server,
    http_transport_options,
)

DEFAULT_HTTP_HOST = "127.0.0.1"
DEFAULT_HTTP_PORT = 8000
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
EXIT_USAGE = 2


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
        default=DEFAULT_HTTP_HOST,
        help=f"HTTP bind address, one of {', '.join(LOOPBACK_HOSTS)} (default: %(default)s)",
    )
    parser.add_argument(
        "--port", type=int, default=DEFAULT_HTTP_PORT, help="HTTP port (default: %(default)s)"
    )
    parser.add_argument(
        "--log-level",
        choices=LOG_LEVELS,
        default="WARNING",
        help="log verbosity on standard error (default: %(default)s)",
    )
    return parser


def configure_logging(level: str) -> None:
    """Send log lines to standard error; standard output belongs to the stdio transport."""
    logging.basicConfig(
        level=level, stream=sys.stderr, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Run the server until the client disconnects or the process is stopped."""
    arguments = build_parser().parse_args(argv)
    configure_logging(arguments.log_level)
    server = build_server()
    if arguments.transport == "stdio":
        server.run("stdio")
        return 0
    try:
        options = http_transport_options(arguments.host)
    except NonLoopbackHostError as error:
        print(f"ckan-reader-mcp: {error}", file=sys.stderr)
        return EXIT_USAGE
    server.run("streamable-http", host=arguments.host, port=arguments.port, **options)
    return 0
