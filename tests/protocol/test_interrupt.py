"""Ctrl-C ends the real command, also while a client is connected."""

import json
import signal
import subprocess
import sys
import threading

import pytest

from ckan_reader_mcp.cli import EXIT_INTERRUPTED
from tests.support.offline import REPOSITORY_ROOT, child_command
from tests.support.raw_requests import INITIALIZE_REQUEST

STARTUP_TIMEOUT_SECONDS = 60
EXIT_TIMEOUT_SECONDS = 15


@pytest.mark.skipif(sys.platform == "win32", reason="an interrupt cannot be sent to one process")
@pytest.mark.parametrize(
    ("arguments", "status"),
    [
        # Ended by the signal itself, which a shell reports as the same number.
        ([], -signal.SIGINT),
        (["--transport", "http", "--port", "0"], EXIT_INTERRUPTED),
    ],
)
def test_an_interrupt_ends_a_server_whose_input_stays_open(
    arguments: list[str], status: int
) -> None:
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
        # The first line says that the server is up: an answer, or its address.
        started = (process.stderr if arguments else process.stdout).readline()
        watchdog.cancel()
        process.send_signal(signal.SIGINT)
        ended_with = process.wait(EXIT_TIMEOUT_SECONDS)
        said_at_the_end = process.stderr.read()
    finally:
        watchdog.cancel()
        process.kill()
        process.communicate()

    assert started
    assert ended_with == status
    assert said_at_the_end == ""
