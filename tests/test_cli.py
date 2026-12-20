"""The command line chooses a transport and refuses unsafe settings."""

import socket
from typing import Any

import pytest
import uvicorn
from mcp.server import MCPServer
from starlette.applications import Starlette

from ckan_reader_mcp import __version__, cli
from ckan_reader_mcp.cli import (
    DEFAULT_HTTP_PORT,
    EXIT_INTERRUPTED,
    EXIT_USAGE,
    http_address,
    main,
    serve_http,
)

CONNECT_TIMEOUT_SECONDS = 10


@pytest.fixture
def recorded_runs(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, ...]]:
    """Replace the two blocking ways of serving with recorders."""
    runs: list[tuple[Any, ...]] = []

    def record_stdio(_server: MCPServer, transport: str = "stdio", **options: Any) -> None:
        runs.append((transport, options))

    def record_http(_app: Any, host: str, port: int) -> None:
        runs.append(("http", host, port))

    monkeypatch.setattr(MCPServer, "run", record_stdio)
    monkeypatch.setattr(cli, "serve_http", record_http)
    return runs


def test_stdio_is_the_default_transport(recorded_runs: list[tuple[Any, ...]]) -> None:
    assert main([]) == 0
    assert recorded_runs == [("stdio", {})]


def test_http_serves_on_loopback_by_default(recorded_runs: list[tuple[Any, ...]]) -> None:
    assert main(["--transport", "http"]) == 0
    assert recorded_runs == [("http", "127.0.0.1", DEFAULT_HTTP_PORT)]


@pytest.mark.parametrize(
    ("arguments", "host", "port"),
    [
        (["--host", "::1", "--port", "9000"], "::1", 9000),
        (["--host", "localhost"], "localhost", DEFAULT_HTTP_PORT),
        (["--port", "0"], "127.0.0.1", 0),
        (["--port", "65535"], "127.0.0.1", 65535),
    ],
)
def test_host_and_port_reach_the_http_server(
    recorded_runs: list[tuple[Any, ...]], arguments: list[str], host: str, port: int
) -> None:
    assert main(["--transport", "http", *arguments]) == 0
    assert recorded_runs == [("http", host, port)]


def test_non_loopback_host_is_refused_before_anything_is_served(
    recorded_runs: list[tuple[Any, ...]], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--transport", "http", "--host", "0.0.0.0"]) == EXIT_USAGE
    assert recorded_runs == []
    captured = capsys.readouterr()
    assert "loopback only" in captured.err
    assert captured.out == ""


@pytest.mark.parametrize("port", ["70000", "65536", "-1", "99999999999", "abc", "8000.5", ""])
def test_port_that_is_not_a_port_number_is_a_usage_error(
    recorded_runs: list[tuple[Any, ...]], capsys: pytest.CaptureFixture[str], port: str
) -> None:
    with pytest.raises(SystemExit) as stopped:
        main(["--transport", "http", "--port", port])
    assert stopped.value.code == EXIT_USAGE
    assert recorded_runs == []
    assert "must be a number from 0 to 65535" in capsys.readouterr().err


@pytest.mark.parametrize("arguments", [["--host", "127.0.0.1"], ["--port", "8000"]])
def test_http_settings_without_the_http_transport_are_a_usage_error(
    recorded_runs: list[tuple[Any, ...]], capsys: pytest.CaptureFixture[str], arguments: list[str]
) -> None:
    # Accepting them silently would let someone believe an HTTP server had started.
    with pytest.raises(SystemExit) as stopped:
        main(arguments)
    assert stopped.value.code == EXIT_USAGE
    assert recorded_runs == []
    assert "apply only with --transport http" in capsys.readouterr().err


@pytest.mark.parametrize("arguments", [[], ["--transport", "http"]])
def test_interrupt_ends_the_command_without_a_traceback(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], arguments: list[str]
) -> None:
    def interrupt(*_args: Any, **_options: Any) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(MCPServer, "run", interrupt)
    monkeypatch.setattr(cli, "serve_http", interrupt)

    assert main(arguments) == EXIT_INTERRUPTED
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize(
    ("host", "address"),
    [
        ("127.0.0.1", "http://127.0.0.1:8000/mcp"),
        ("localhost", "http://localhost:8000/mcp"),
        ("::1", "http://[::1]:8000/mcp"),
    ],
)
def test_announced_address_is_one_a_client_can_use(host: str, address: str) -> None:
    assert http_address(host, 8000) == address


def test_the_announced_address_already_accepts_connections(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    connected_to: list[int] = []

    def connect_instead_of_serving(_server: uvicorn.Server, sockets: list[socket.socket]) -> None:
        # Nothing has been accepted yet: the connection succeeds only if the
        # socket was already listening when the address was announced.
        with sockets[0] as listener, socket.socket(listener.family) as client:
            client.settimeout(CONNECT_TIMEOUT_SECONDS)
            client.connect(listener.getsockname())
            connected_to.append(client.getpeername()[1])

    monkeypatch.setattr(uvicorn.Server, "run", connect_instead_of_serving)

    serve_http(Starlette(), "127.0.0.1", 0)

    assert len(connected_to) == 1
    assert capsys.readouterr().err == (
        f"ckan-reader-mcp: serving on http://127.0.0.1:{connected_to[0]}/mcp\n"
    )


def test_version_flag_prints_the_package_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        main(["--version"])
    assert stopped.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_unknown_transport_is_a_usage_error(recorded_runs: list[tuple[Any, ...]]) -> None:
    with pytest.raises(SystemExit) as stopped:
        main(["--transport", "websocket"])
    assert stopped.value.code == EXIT_USAGE
    assert recorded_runs == []
