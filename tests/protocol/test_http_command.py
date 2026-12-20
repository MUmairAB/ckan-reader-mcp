"""The real command, started as a process and serving over HTTP."""

import re
import subprocess
import threading
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass

import httpx2

from ckan_reader_mcp.server import SERVER_NAME
from tests.support.offline import REPOSITORY_ROOT, child_command
from tests.support.raw_requests import ACCEPT_HEADERS, CLIENT_NAME, OPENING_REQUESTS, server_name_in

STARTUP_TIMEOUT_SECONDS = 60
EXIT_TIMEOUT_SECONDS = 30


@dataclass
class HttpCommand:
    """A running server process; the output fields are filled in when it has stopped."""

    endpoint: str
    standard_output: str = ""
    standard_error: str = ""


@contextmanager
def running_http_command() -> Generator[HttpCommand]:
    """Run `ckan-reader-mcp --transport http` on a free port until the block ends."""
    process = subprocess.Popen(
        child_command("ckan_reader_mcp", "--transport", "http", "--port", "0"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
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
