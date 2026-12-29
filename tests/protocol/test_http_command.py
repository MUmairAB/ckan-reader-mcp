"""The real command, started as a process and serving over HTTP."""

import re
import socket
import subprocess
import threading
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass

import httpx2
import pytest
from mcp import Client

from ckan_reader_mcp import cli
from ckan_reader_mcp.server import SERVER_NAME
from tests.support.offline import REPOSITORY_ROOT, child_command
from tests.support.raw_requests import ACCEPT_HEADERS, CLIENT_NAME, OPENING_REQUESTS, server_name_in
from tests.support.recorded_answers import SNAPSHOT_DIRECTORY

STARTUP_TIMEOUT_SECONDS = 60
EXIT_TIMEOUT_SECONDS = 30


@dataclass
class HttpCommand:
    """A running server process; the output fields are filled in when it has stopped."""

    endpoint: str
    standard_output: str = ""
    standard_error: str = ""


@contextmanager
def running_http_command(*arguments: str) -> Generator[HttpCommand]:
    """Run `ckan-reader-mcp --transport http` on a free port until the block ends."""
    process = subprocess.Popen(
        child_command("ckan_reader_mcp", "--transport", "http", "--port", "0", *arguments),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
        cwd=REPOSITORY_ROOT,
    )
    # Reading the first line blocks; a server that never announces itself is
    # stopped so that the read ends and the test fails instead of hanging.
    watchdog = threading.Timer(STARTUP_TIMEOUT_SECONDS, process.kill)
    watchdog.start()
    try:
        assert process.stderr is not None
        announcement = process.stderr.readline()
        watchdog.cancel()
        address = re.search(r"serving on (http://\S+)", announcement)
        assert address, f"the server did not announce its address: {announcement!r}"
        command = HttpCommand(endpoint=address[1])
        yield command
    finally:
        watchdog.cancel()
        process.terminate()
        output, errors = process.communicate(timeout=EXIT_TIMEOUT_SECONDS)
    command.standard_output = output
    command.standard_error = announcement + errors


def test_command_serves_on_the_announced_loopback_address() -> None:
    headers, body = OPENING_REQUESTS["current"]
    with running_http_command() as command:
        answered = httpx2.post(command.endpoint, json=body, headers=ACCEPT_HEADERS | headers)
        refused = httpx2.post(
            command.endpoint,
            json=body,
            headers=ACCEPT_HEADERS | headers | {"Origin": "https://attacker.example"},
        )

    assert httpx2.URL(command.endpoint).host == "127.0.0.1"
    assert answered.status_code == 200
    assert server_name_in(answered.json()) == SERVER_NAME
    assert refused.status_code == 403
    assert command.standard_output == ""
    # The request body named the client; at the default level no log line repeats it.
    assert CLIENT_NAME not in command.standard_error


@pytest.mark.anyio
async def test_command_serves_a_recorded_portal_over_http() -> None:
    with running_http_command("--snapshot", str(SNAPSHOT_DIRECTORY)) as command:
        async with Client(command.endpoint) as client:
            found = await client.call_tool("search_datasets", {"query": "drinking fountains"})

    assert found.is_error is False
    assert found.structured_content is not None
    assert found.structured_content["datasets"]
    assert command.standard_output == ""


@pytest.mark.parametrize(
    ("arguments", "address"),
    [([], "127.0.0.1"), (["--host", "localhost"], "127.0.0.1"), (["--host", "::1"], "::1")],
)
def test_the_socket_listens_on_loopback_and_not_only_the_announcement(
    monkeypatch: pytest.MonkeyPatch, arguments: list[str], address: str
) -> None:
    listening = []

    async def note(_server: object, sockets: list[socket.socket]) -> None:
        for each in sockets:
            listening.append(each.getsockname()[0])
            each.close()

    monkeypatch.setattr(cli._AnnouncedServer, "serve", note)

    snapshot = ["--snapshot", str(SNAPSHOT_DIRECTORY)]
    assert cli.main(["--transport", "http", "--port", "0", *snapshot, *arguments]) == 0
    assert listening == [address]
