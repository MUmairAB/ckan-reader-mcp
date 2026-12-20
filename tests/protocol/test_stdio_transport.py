"""On stdio, standard output carries protocol messages and nothing else."""

import json
import subprocess
import sys

from tests.support.connections import REPOSITORY_ROOT

INITIALIZE_REQUEST = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-11-25",
        "capabilities": {},
        "clientInfo": {"name": "raw-stdio-test", "version": "0"},
    },
}
EXIT_TIMEOUT_SECONDS = 30


def run_server_with_input(text: str) -> subprocess.CompletedProcess[str]:
    """Start the server, send `text` on standard input, close it and collect the output."""
    return subprocess.run(
        [sys.executable, "-m", "ckan_reader_mcp", "--log-level", "DEBUG"],
        input=text,
        capture_output=True,
        text=True,
        timeout=EXIT_TIMEOUT_SECONDS,
        cwd=REPOSITORY_ROOT,
        check=False,
    )


def test_standard_output_holds_only_protocol_messages() -> None:
    # A valid request, then a line that is not JSON at all. Debug logging is on,
    # so anything the server logs about either would show up if it went to
    # standard output.
    completed = run_server_with_input(json.dumps(INITIALIZE_REQUEST) + "\nthis is not json\n")

    lines = [line for line in completed.stdout.splitlines() if line.strip()]
    messages = [json.loads(line) for line in lines]
    assert all(message.get("jsonrpc") == "2.0" for message in messages)
    answers = [message for message in messages if message.get("id") == 1]
    assert len(answers) == 1
    assert answers[0]["result"]["serverInfo"]["name"] == "ckan-reader-mcp"


def test_server_exits_cleanly_when_standard_input_closes() -> None:
    completed = run_server_with_input("")
    assert completed.returncode == 0
    assert completed.stdout == ""
