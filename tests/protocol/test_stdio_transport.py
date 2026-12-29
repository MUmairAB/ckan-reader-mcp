"""On stdio, standard output carries protocol messages and nothing else."""

import json
import subprocess
import threading
from typing import Any

from ckan_reader_mcp.server import SERVER_NAME
from scripts.tool_reference import EXAMPLES, REFUSED
from tests.support.offline import REPOSITORY_ROOT, child_command
from tests.support.raw_requests import INITIALIZE_REQUEST
from tests.support.recorded_answers import SNAPSHOT_DIRECTORY

EXIT_TIMEOUT_SECONDS = 30
MARKER = "marker-7f3a91"


def run_server_with_input(text: str, *arguments: str) -> subprocess.CompletedProcess[str]:
    """Start the server, send `text` on standard input, close it and collect the output."""
    return subprocess.run(
        child_command("ckan_reader_mcp", *arguments),
        input=text,
        capture_output=True,
        encoding="utf-8",
        timeout=EXIT_TIMEOUT_SECONDS,
        cwd=REPOSITORY_ROOT,
        check=False,
    )


def test_standard_output_holds_only_protocol_messages() -> None:
    # A valid request, then a line that is not JSON at all. Debug logging is on,
    # so anything the server logs about either would show up if it went to
    # standard output.
    completed = run_server_with_input(
        json.dumps(INITIALIZE_REQUEST) + "\nthis is not json\n", "--log-level", "DEBUG"
    )

    lines = [line for line in completed.stdout.splitlines() if line.strip()]
    messages = [json.loads(line) for line in lines]
    assert all(message.get("jsonrpc") == "2.0" for message in messages)
    answers = [message for message in messages if message.get("id") == 1]
    assert len(answers) == 1
    assert answers[0]["result"]["serverInfo"]["name"] == SERVER_NAME


def test_tool_calls_write_nothing_else_to_standard_output() -> None:
    calls = {
        number: {"name": name, "arguments": given}
        for number, (name, given) in enumerate([*EXAMPLES.items(), *REFUSED], start=2)
    }
    requests: list[dict[str, Any]] = [
        INITIALIZE_REQUEST,
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        *(
            {"jsonrpc": "2.0", "id": number, "method": "tools/call", "params": call}
            for number, call in calls.items()
        ),
    ]
    process = subprocess.Popen(
        child_command("ckan_reader_mcp", "--snapshot", str(SNAPSHOT_DIRECTORY)),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        encoding="utf-8",
        cwd=REPOSITORY_ROOT,
    )
    # Reading blocks; a server that does not answer is stopped, so that the read ends.
    watchdog = threading.Timer(EXIT_TIMEOUT_SECONDS, process.kill)
    watchdog.start()
    messages = []
    try:
        assert process.stdin is not None
        assert process.stdout is not None
        process.stdin.write("".join(json.dumps(request) + "\n" for request in requests))
        process.stdin.flush()
        # The input stays open until every call is answered: closing it ends the server.
        waiting = {1, *calls}
        while waiting and (line := process.stdout.readline()):
            messages.append(json.loads(line))
            waiting.discard(messages[-1].get("id"))
        rest, _ = process.communicate(timeout=EXIT_TIMEOUT_SECONDS)
    finally:
        watchdog.cancel()
        process.kill()

    assert not waiting
    assert rest == ""
    assert all(message["jsonrpc"] == "2.0" for message in messages)
    results = {message["id"]: message["result"] for message in messages if message["id"] in calls}
    are_refused = [results[number]["isError"] for number in calls]
    assert are_refused == [False] * len(EXAMPLES) + [True] * len(REFUSED)


def test_request_text_stays_out_of_the_log_at_the_default_level() -> None:
    malformed_request = f"{MARKER} is not json\n"

    # Debug logging does repeat malformed input, which is what makes the
    # default-level check below mean something.
    assert MARKER in run_server_with_input(malformed_request, "--log-level", "DEBUG").stderr
    assert MARKER not in run_server_with_input(malformed_request).stderr


def test_server_exits_cleanly_when_standard_input_closes() -> None:
    completed = run_server_with_input("")
    assert completed.returncode == 0
    assert completed.stdout == ""
