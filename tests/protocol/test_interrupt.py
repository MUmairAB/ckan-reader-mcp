"""Ctrl-C ends the real command, also while a client is connected."""

import json
import re
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Generator
from contextlib import contextmanager

import httpx2
import pytest

from ckan_reader_mcp.cli import SECONDS_BEFORE_THE_END
from tests.support.offline import REPOSITORY_ROOT, child_command
from tests.support.raw_requests import ACCEPT_HEADERS, INITIALIZE_REQUEST, LISTEN_REQUEST

STARTUP_TIMEOUT_SECONDS = 60
EXIT_TIMEOUT_SECONDS = 15
OVER_HTTP = ("--transport", "http", "--port", "0")

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="an interrupt cannot be sent to one process"
)


@contextmanager
def running_command(*arguments: str) -> Generator[tuple[subprocess.Popen[str], str]]:
    """Run the command and yield it with its first line, which says that it is up."""
    # A process started in the background of a script ignores interrupts, and
    # so do the processes it starts, unless it handles them.
    before = signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        process = subprocess.Popen(
            child_command("ckan_reader_mcp", *arguments),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            cwd=REPOSITORY_ROOT,
        )
    finally:
        signal.signal(signal.SIGINT, before)
    watchdog = threading.Timer(STARTUP_TIMEOUT_SECONDS, process.kill)
    watchdog.start()
    try:
        assert process.stdin is not None
        assert process.stdout is not None
        assert process.stderr is not None
        process.stdin.write(json.dumps(INITIALIZE_REQUEST) + "\n")
        process.stdin.flush()
        # An answer over stdio, the address over HTTP.
        started = (process.stderr if arguments else process.stdout).readline()
        watchdog.cancel()
        assert started
        yield process, started
    finally:
        watchdog.cancel()
        process.kill()
        process.communicate()


def stopped(process: subprocess.Popen[str], sent: signal.Signals) -> tuple[int, str]:
    """Send a signal once; return the exit status and what was said on standard error."""
    process.send_signal(sent)
    status = process.wait(EXIT_TIMEOUT_SECONDS)
    assert process.stderr is not None
    return status, process.stderr.read()


@pytest.mark.parametrize("arguments", [(), OVER_HTTP], ids=["stdio", "http"])
def test_an_interrupt_ends_a_server_whose_input_stays_open(arguments: tuple[str, ...]) -> None:
    with running_command(*arguments) as (process, _):
        before = time.monotonic()
        # Ended by the signal itself, which a shell reports as status 130.
        assert stopped(process, signal.SIGINT) == (-signal.SIGINT, "")
        # Not before `uvx`, which gets the same Ctrl-C, has looked for the process.
        assert time.monotonic() - before >= SECONDS_BEFORE_THE_END > 0


@pytest.mark.parametrize("sent", [signal.SIGINT, signal.SIGTERM])
def test_an_http_server_ends_while_a_client_holds_a_stream_open(sent: signal.Signals) -> None:
    headers, body = LISTEN_REQUEST
    with running_command(*OVER_HTTP) as (process, announcement):
        address = re.search(r"http://\S+", announcement)
        assert address
        with httpx2.stream(
            "POST", address[0], json=body, headers=ACCEPT_HEADERS | headers
        ) as answer:
            # Kept in a variable: once nothing refers to it, the client closes the stream.
            lines = answer.iter_lines()
            acknowledged = next(line for line in lines if line.startswith("data:"))
            ended = stopped(process, sent)

    assert "notifications/subscriptions/acknowledged" in acknowledged
    assert ended == (-sent, "")
