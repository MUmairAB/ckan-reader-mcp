"""The command line chooses a transport and refuses unsafe settings."""

import io
import signal
import socket
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlsplit

import anyio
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
    serve,
    serve_http,
)
from ckan_reader_mcp.portals import Clients, snapshot_clients
from ckan_reader_mcp.upstream.frozen import FrozenPortal
from ckan_reader_mcp.upstream.transport import LivePortal
from tests.support.recorded_answers import SNAPSHOT_DIRECTORY

CONNECT_TIMEOUT_SECONDS = 10


@pytest.fixture
def recorded_runs(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, ...]]:
    """Replace the two blocking ways of serving with recorders."""
    runs: list[tuple[Any, ...]] = []

    async def record_stdio(_server: MCPServer) -> None:
        runs.append(("stdio",))

    async def record_http(_app: Any, host: str, port: int) -> None:
        runs.append(("http", host, port))

    monkeypatch.setattr(MCPServer, "run_stdio_async", record_stdio)
    monkeypatch.setattr(cli, "serve_http", record_http)
    return runs


def test_stdio_is_the_default_transport(recorded_runs: list[tuple[Any, ...]]) -> None:
    assert main([]) == 0
    assert recorded_runs == [("stdio",)]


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
    with pytest.raises(SystemExit) as stopped:
        main(["--transport", "http", "--host", "0.0.0.0"])
    assert stopped.value.code == EXIT_USAGE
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


def test_an_interrupt_over_http_ends_the_command_without_a_traceback(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def interrupt(*_args: Any) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "serve_http", interrupt)

    assert main(["--transport", "http"]) == EXIT_INTERRUPTED
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize(
    ("before", "while_serving"),
    [(signal.default_int_handler, signal.SIG_DFL), (signal.SIG_IGN, signal.SIG_IGN)],
)
def test_over_stdio_an_interrupt_is_left_to_the_system_while_serving(
    monkeypatch: pytest.MonkeyPatch, before: Any, while_serving: Any
) -> None:
    """That it then ends the process is tested with a real one, in `test_interrupt.py`."""
    seen: list[Any] = []

    async def note(_server: MCPServer) -> None:
        seen.append(signal.getsignal(signal.SIGINT))

    monkeypatch.setattr(MCPServer, "run_stdio_async", note)
    of_the_test_run = signal.signal(signal.SIGINT, before)
    try:
        assert main([]) == 0
        seen.append(signal.getsignal(signal.SIGINT))
    finally:
        signal.signal(signal.SIGINT, of_the_test_run)

    assert seen == [while_serving, before]


@pytest.mark.parametrize("transport", ["stdio", "http"])
def test_the_portals_are_open_while_serving_and_closed_after(
    monkeypatch: pytest.MonkeyPatch, transport: str
) -> None:
    happened: list[str] = []

    @asynccontextmanager
    async def opening() -> AsyncGenerator[Clients]:
        happened.append("opened")
        yield snapshot_clients(SNAPSHOT_DIRECTORY)
        happened.append("closed")

    async def note(*_args: Any) -> None:
        happened.append("served")

    monkeypatch.setattr(MCPServer, "run_stdio_async", note)
    monkeypatch.setattr(cli, "serve_http", note)

    anyio.run(serve, opening(), transport, "127.0.0.1", 0)

    assert happened == ["opened", "served", "closed"]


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


def test_the_server_is_up_when_it_announces_its_address(monkeypatch: pytest.MonkeyPatch) -> None:
    announced: list[str] = []
    handlers: list[Any] = []

    class ClientAtOnce(io.StringIO):
        """What a client may do as soon as it reads the address."""

        def write(self, text: str) -> int:
            if "serving on" in text:
                announced.append(text)
                handlers.append(signal.getsignal(signal.SIGINT))
                port = urlsplit(text.split()[-1]).port
                socket.create_connection(("127.0.0.1", port), CONNECT_TIMEOUT_SECONDS).close()
            return len(text)

    async def stop_at_once(_server: uvicorn.Server) -> None:
        """Take the place of serving until the process is stopped."""

    monkeypatch.setattr(uvicorn.Server, "main_loop", stop_at_once)
    monkeypatch.setattr("sys.stderr", ClientAtOnce())

    anyio.run(serve_http, Starlette(), "127.0.0.1", 0)

    assert len(announced) == 1
    assert announced[0].startswith("ckan-reader-mcp: serving on http://127.0.0.1:")
    (handler,) = handlers
    assert getattr(handler, "__func__", None) is uvicorn.Server.handle_exit


def test_a_server_that_does_not_start_announces_nothing(
    capsys: pytest.CaptureFixture[str],
) -> None:
    @asynccontextmanager
    async def failing(_app: Starlette) -> AsyncGenerator[None]:
        raise RuntimeError("no start")
        yield

    with pytest.raises(SystemExit):
        anyio.run(serve_http, Starlette(lifespan=failing), "127.0.0.1", 0)

    assert "serving on" not in capsys.readouterr().err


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


@pytest.fixture
def served(monkeypatch: pytest.MonkeyPatch) -> list[Clients]:
    """Replace the server with one that only notes which portals it was given."""
    given: list[Clients] = []

    class NotingServer:
        async def run_stdio_async(self) -> None:
            pass

    def note(clients: Clients) -> NotingServer:
        given.append(clients)
        return NotingServer()

    monkeypatch.setattr(cli, "build_server", note)
    return given


def test_the_built_in_portals_are_served_with_toronto_first(served: list[Clients]) -> None:
    assert main([]) == 0

    (clients,) = served
    assert list(clients) == ["toronto", "canada"]
    assert all(isinstance(client._portal, LivePortal) for client in clients.values())


def test_added_portals_come_after_the_built_in_ones(served: list[Clients]) -> None:
    added = ["--portal", "one=https://one.example.org", "--portal", "two=https://two.example.org/x"]

    assert main(added) == 0

    (clients,) = served
    assert list(clients) == ["toronto", "canada", "one", "two"]
    assert clients["two"].settings.api_base == "https://two.example.org/x/api/3/action"


def test_a_snapshot_is_served_alone_and_from_disk(served: list[Clients]) -> None:
    assert main(["--snapshot", str(SNAPSHOT_DIRECTORY)]) == 0

    (clients,) = served
    assert list(clients) == ["toronto"]
    assert isinstance(clients["toronto"]._portal, FrozenPortal)


@pytest.mark.parametrize(
    ("arguments", "reason"),
    [
        (["--portal", "toronto=https://data.example.org"], "same name"),
        (["--portal", "a=https://a.example.org", "--portal", "a=https://b.example.org"], "same"),
        (["--portal", "My Portal=https://data.example.org"], "lower-case letters"),
        (["--portal", "data.example.org"], "a portal is added as NAME=ADDRESS"),
        (["--portal", "a=http://data.example.org"], "over HTTPS"),
        (["--portal", "a=https://127.0.0.1"], "public host name"),
        (["--portal", "a=https://user:secret@data.example.org"], "user name"),
        (["--snapshot", "no-such-directory"], "no snapshot found"),
        (["--snapshot", "x", "--portal", "a=https://data.example.org"], "not allowed with"),
    ],
)
def test_portals_that_cannot_be_served_are_a_usage_error(
    served: list[Clients],
    capsys: pytest.CaptureFixture[str],
    arguments: list[str],
    reason: str,
) -> None:
    with pytest.raises(SystemExit) as stopped:
        main(arguments)

    assert stopped.value.code == EXIT_USAGE
    assert served == []
    assert reason in capsys.readouterr().err
